"""
Comprehensive Inventory Management Service for the BlueStream Platform
Provides proper inventory checks, reservations, and audit logging
"""

import logging
from typing import Dict, Iterable, List, Any, Optional
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from enum import Enum


from business_app import db
from business_app.models.product import Product
from business_app.models.order import Order, OrderItem
from business_app.services.stock_ownership import (
    StockOwner,
    available_stock,
    is_van_stock_owned,
    refuse_van_stock_write,
    stock_owner,
    stock_status,
)
from business_app.utils.exceptions import ConflictError, NotFoundError
from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity
from shared.enums import PaymentMethod
from shared.redis_keyspace import RedisKeyspace

logger = logging.getLogger(__name__)

# How a product's row is locked on the bottle-trip paths (`with_for_update` flags): FOR NO KEY UPDATE. Product writers
# (the admin save of the trip setting, a Delivered's or an order edit's stock step) still queue behind one another. A
# trip-line or transfer-line insert made under the trips-table or trip lock only takes FOR KEY SHARE on the product
# (its foreign-key check), and that never waits on this lock. FOR UPDATE would deadlock the setting save (product row,
# then the trips table) against a trip open (trips table, then a trip line's foreign-key check on the product).
PRODUCT_ROW_LOCK = {"key_share": True}


def _as_id(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class InventoryOperationType(Enum):
    """Types of inventory operations"""

    RESERVE = "reserve"
    RELEASE = "release"
    CONFIRM_RESERVATION = "confirm_reservation"
    MANUAL_ADJUSTMENT = "manual_adjustment"
    RESTOCK = "restock"
    DAMAGE_WRITE_OFF = "damage_write_off"
    RETURN_RESTOCK = "return_restock"


@dataclass
class InventoryReservation:
    """Represents an inventory reservation"""

    product_id: int
    quantity: int
    order_id: Optional[int] = None
    user_id: Optional[int] = None
    expires_at: Optional[datetime] = None
    reason: str = "order_placement"


@dataclass
class InventoryCheckResult:
    """Result of inventory availability check"""

    product_id: int
    requested_quantity: int
    available_quantity: int
    reserved_quantity: int
    is_available: bool
    reason: str = ""
    # The most units one order can take of this product now (None: uncounted, no ceiling). `is_available` is
    # `requested_quantity <= max_orderable`; the sales basket reads it to judge a line by its quantity (spec O21j).
    max_orderable: Optional[int] = None


class InventoryService:
    """Comprehensive inventory management service"""

    def __init__(self):
        self.redis_client = None
        self._reservation_ttl = None
        self._min_stock_level_percentage = None

        # Redis client and config will be initialized lazily

    @property
    def reservation_ttl(self):
        """Get reservation TTL with lazy initialization"""
        if self._reservation_ttl is None:
            try:
                from flask import current_app

                self._reservation_ttl = current_app.config.get("INVENTORY_RESERVATION_TTL", 1800)  # 30 minutes
            except RuntimeError:
                self._reservation_ttl = 1800  # Default fallback
        return self._reservation_ttl

    @property
    def min_stock_level_percentage(self):
        """Get low stock threshold with lazy initialization"""
        if self._min_stock_level_percentage is None:
            try:
                from flask import current_app

                self._min_stock_level_percentage = current_app.config.get("min_stock_level_PERCENTAGE", 10)
            except RuntimeError:
                self._min_stock_level_percentage = 10  # Default fallback
        return self._min_stock_level_percentage

    def _get_redis_client(self):
        """Get Redis client with lazy initialization"""
        if self.redis_client is None:
            try:
                from business_app.utils.service_factory import get_auth_service

                auth_service = get_auth_service()
                self.redis_client = auth_service.redis_client
            except Exception as e:
                logger.warning(f"Redis not available for inventory reservations: {e}")
        return self.redis_client

    def check_product_availability(
        self, product_id: int, requested_quantity: int, exclude_order_id: Optional[int] = None
    ) -> InventoryCheckResult:
        """
        Check if a product has sufficient inventory for the requested quantity

        Args:
            product_id: Product ID to check
            requested_quantity: Quantity requested
            exclude_order_id: Order ID to exclude from reservation calculations

        Returns:
            InventoryCheckResult with availability information
        """
        product = Product.query.get(product_id)
        if not product:
            raise NotFoundError(f"Product {product_id} not found")

        if not product.is_active:
            return InventoryCheckResult(
                product_id=product_id,
                requested_quantity=requested_quantity,
                available_quantity=0,
                reserved_quantity=0,
                is_available=False,
                reason="Product is not active",
                max_orderable=0,
            )

        if is_van_stock_owned(product):
            return self._accessory_availability(product_id, requested_quantity, exclude_order_id)

        # track_inventory=False means "this product is not counted". Every other
        # layer already honours it -- serialize_product, Product.stock_caps_purchase,
        # CartService._check_product_quantity_availability -- so answering from the
        # column here made the page invite, the cart accept and the checkout preview
        # pass, and only POST /api/v1/orders/ refuse with "Insufficient stock".
        # Preview and apply have to give the same answer.
        if not product.track_inventory:
            return InventoryCheckResult(
                product_id=product_id,
                requested_quantity=requested_quantity,
                # Untracked stock is unbounded; report the request as satisfiable
                # rather than inventing a ceiling from an uncounted column.
                available_quantity=requested_quantity,
                reserved_quantity=0,
                is_available=True,
                reason="Available",
                max_orderable=None,
            )

        # For a marking-code product the pool IS the stock, and stock_quantity is
        # only a projection of it that can be stale between marking-code events.
        # `available_stock` asks the pool, so the gate answers with the fact.
        owner = stock_owner(product)
        stock_is_derived = owner == "marking_codes"
        current_stock = available_stock(product)

        reserved_quantity = self._held_quantity(product, owner, exclude_order_id)

        # Calculate available quantity
        available_quantity = max(0, current_stock - reserved_quantity)

        # The ceiling one order can take: what is free, less the "Alert at" reserve it keeps back. A minimum-stock
        # reserve is meaningless for a pool of legal codes: there is no "keep some back" quantity to hold.
        reserve = product.min_stock_level if product.min_stock_level and not stock_is_derived else 0
        max_orderable = max(0, available_quantity - reserve)
        is_available = requested_quantity <= max_orderable
        if is_available:
            reason = "Available"
        elif available_quantity < requested_quantity:
            reason = "Insufficient stock"
        else:
            reason = f"Would breach minimum stock level ({product.min_stock_level})"

        return InventoryCheckResult(
            product_id=product_id,
            requested_quantity=requested_quantity,
            available_quantity=available_quantity,
            reserved_quantity=reserved_quantity,
            is_available=is_available,
            reason=reason,
            max_orderable=max_orderable,
        )

    @staticmethod
    def _accessory_availability(
        product_id: int, requested_quantity: int, exclude_order_id: Optional[int]
    ) -> InventoryCheckResult:
        """An accessory's answer (spec 2026-11-18 §6.20): what is left to sell is `VanStockService.sellable`, and the
        units on open orders are its only reservations. No Redis hold and no "Alert at" (`min_stock_level`) reserve:
        Alert at only alerts. Asked before `track_inventory`, which an accessory never turns off."""
        from business_app.services.van_stock.ledger import StockBalances
        from business_app.services.van_stock_service import VanStockService

        available = VanStockService.sellable(product_id, exclude_order_id)
        is_available = requested_quantity <= available
        return InventoryCheckResult(
            product_id=product_id,
            requested_quantity=requested_quantity,
            available_quantity=max(0, available),
            reserved_quantity=StockBalances.on_open_orders([product_id], exclude_order_id)[product_id],
            is_available=is_available,
            reason="Available" if is_available else "Insufficient stock",
            max_orderable=max(0, available),
        )

    @staticmethod
    def accessory_ids(product_ids: Iterable[Any]) -> List[int]:
        """The accessories among `product_ids` (`stock_ownership.is_van_stock_owned`), in id order. An id that is not
        a number names no product, so it names no accessory either."""
        ids = {_as_id(value) for value in product_ids} - {None}
        if not ids:
            return []
        products = Product.query.filter(Product.id.in_(ids)).order_by(Product.id).all()
        return [product.id for product in products if is_van_stock_owned(product)]

    @classmethod
    def lock_accessory_rows(cls, items: List[Dict[str, Any]]) -> List[int]:
        """Lock the accessory rows of a basket being ordered (spec §6.20, lock order step 2): one `lock_product_rows`
        statement, so the availability check the order makes before its commit is decisive. Water takes no lock here.
        Returns the accessory ids (empty, and nothing locked, for a water-only basket)."""
        accessory_ids = cls.accessory_ids(item.get("product_id") for item in items)
        cls.lock_product_rows(accessory_ids)
        return accessory_ids

    def check_multiple_products_availability(
        self, items: List[Dict[str, Any]], exclude_order_id: Optional[int] = None
    ) -> List[InventoryCheckResult]:
        """
        Check availability for multiple products at once

        Args:
            items: List of items with 'product_id' and 'quantity' keys
            exclude_order_id: Order ID to exclude from calculations

        Returns:
            List of InventoryCheckResult objects
        """
        results = []

        # Group by product to handle multiple items of same product
        product_quantities = {}
        for item in items:
            product_id = item["product_id"]
            quantity = item["quantity"]
            product_quantities[product_id] = product_quantities.get(product_id, 0) + quantity

        for product_id, total_quantity in product_quantities.items():
            result = self.check_product_availability(product_id, total_quantity, exclude_order_id)
            results.append(result)

        return results

    def reserve_inventory(
        self, order_id: int, items: List[Dict[str, Any]], user_id: Optional[int] = None, ttl: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Reserve inventory for an order

        Args:
            order_id: Order ID
            items: List of items to reserve
            user_id: User making the reservation
            ttl: Time to live for reservations in seconds

        Returns:
            Dictionary with reservation details
        """
        if not self.redis_client:
            self.redis_client = self._get_redis_client()

        ttl = ttl or self.reservation_ttl
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)

        # Check availability for all items first — EXCLUDING this order's own hold. Counting
        # the units an order already holds as rival demand refuses it its own stock whenever
        # free stock is under twice the line. A brand-new order holds nothing, so the argument
        # changes nothing on the `create_order` path; it matters to any caller that reserves
        # for an order twice. (Lengthening an existing hold is NOT such a caller — that is
        # `extend_reservations`, which never rolls back and so cannot destroy the hold.)
        availability_results = self.check_multiple_products_availability(items, exclude_order_id=order_id)

        unavailable_items = [result for result in availability_results if not result.is_available]
        if unavailable_items:
            reasons = [f"Product {r.product_id}: {r.reason}" for r in unavailable_items]
            return {"success": False, "reason": "Insufficient inventory", "details": reasons}

        # Reserve the lines that take a hold (`_takes_a_hold`, the rule `_held_quantity` reads back). An accessory
        # holds no Redis key: its open order is its reservation (spec §6.20), and a key would lapse while a
        # future-dated order still holds the unit. A marking-code line holds none either: its codes leave the pool
        # when they are drawn, and nothing would read the key (O2).
        hold_ids = self._hold_taking_ids(item["product_id"] for item in items)
        reservations = []
        try:
            for item in items:
                product_id = item["product_id"]
                quantity = item["quantity"]
                if _as_id(product_id) not in hold_ids:
                    continue

                reservation_key = RedisKeyspace.inventory_reservation(order_id, product_id)
                details_key = RedisKeyspace.reservation_details(order_id, product_id)
                reservation_data = {
                    "order_id": order_id,
                    "product_id": product_id,
                    "quantity": quantity,
                    "user_id": user_id,
                    "expires_at": expires_at.isoformat(),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }

                redis_client = self._get_redis_client()
                if redis_client:
                    redis_client.setex(reservation_key, ttl, str(quantity))
                    redis_client.hset(details_key, mapping=reservation_data)
                    redis_client.expire(details_key, ttl)

                reservations.append(reservation_data)

                # Log reservation
                audit_logger.log_event(
                    event_type=AuditEventType.INVENTORY_UPDATED,
                    action="inventory_reserved",
                    severity=AuditSeverity.MEDIUM,
                    resource_type="product_inventory",
                    resource_id=str(product_id),
                    description=f"Reserved {quantity} units for order {order_id}",
                    additional_data={
                        "order_id": order_id,
                        "product_id": product_id,
                        "quantity": quantity,
                        "expires_at": expires_at.isoformat(),
                    },
                )

            logger.info(f"Reserved inventory for order {order_id}: {len(reservations)} items")
            return {"success": True, "reservations": reservations, "expires_at": expires_at.isoformat()}

        except Exception as e:
            # Rollback reservations on error
            self.release_reservations(order_id)
            logger.exception("Failed to reserve inventory for order %s", order_id)
            return {"success": False, "reason": f"Reservation failed: {str(e)}"}

    def release_reservations(self, order_id: int) -> Dict[str, Any]:
        """
        Release all inventory reservations for an order

        Args:
            order_id: Order ID to release reservations for

        Returns:
            Dictionary with release details
        """
        # Obtain the client through the lazy getter: an instance that never reserved in this process
        # (a fresh one, or the singleton in a worker that only cancels) has `self.redis_client` unset.
        redis_client = self._get_redis_client()
        if not redis_client:
            return {"success": False, "reason": "Reservation system not available"}

        try:
            released_items = []

            # Find all reservation keys for this order
            reservation_pattern = RedisKeyspace.inventory_reservation_pattern(order_id)
            reservation_keys = redis_client.keys(reservation_pattern)

            details_pattern = RedisKeyspace.reservation_details_pattern(order_id)
            details_keys = redis_client.keys(details_pattern)

            # Delete all reservations
            if reservation_keys:
                redis_client.delete(*reservation_keys)
            if details_keys:
                redis_client.delete(*details_keys)

            # Extract product IDs for logging
            for key in reservation_keys:
                key_str = key.decode("utf-8") if isinstance(key, bytes) else key
                parts = key_str.split(":")
                if len(parts) >= 3:
                    product_id = parts[2]
                    released_items.append(product_id)

            # Log release
            if released_items:
                audit_logger.log_event(
                    event_type=AuditEventType.INVENTORY_UPDATED,
                    action="inventory_reservation_released",
                    severity=AuditSeverity.MEDIUM,
                    resource_type="order_inventory",
                    resource_id=str(order_id),
                    description=f"Released inventory reservations for order {order_id}",
                    additional_data={"order_id": order_id, "released_products": released_items},
                )

            logger.info(f"Released {len(released_items)} inventory reservations for order {order_id}")
            return {"success": True, "released_items": len(released_items)}

        except Exception as e:
            logger.exception("Failed to release reservations for order %s", order_id)
            return {"success": False, "reason": f"Release failed: {str(e)}"}

    def extend_reservations(self, order_id: int, items: List[Dict[str, Any]], ttl: int) -> Dict[str, Any]:
        """Push out the expiry of the reservation keys this order ALREADY holds.

        `reserve_inventory` is the wrong tool for lengthening a hold and cannot be made
        into the right one cheaply: its failure path is an order-scoped blanket delete
        (`release_reservations` → `KEYS inventory_reservation:{order_id}:*` → `DEL`), which
        cannot tell the keys it has just written from the ones the order already owned. A
        fault between two of its writes therefore destroyed the hold instead of extending
        it (C00). This method cannot do that: it never deletes, and a fault part-way
        through leaves every key it has not reached exactly as it found it.

        No availability check. WHETHER these units may be held was answered when they were
        reserved, and the keys' continued existence IS that answer — re-asking it here
        would only invent a way to refuse an extension over stock the order is already
        holding.

        `EXPIRE` rather than a read-then-`SETEX`: Redis refuses it on a key that does not
        exist, so "touch only what is already held" is a property of the operation instead
        of a read we would then be racing. A line whose hold has already lapsed is skipped
        and reported, never re-created.

        The details hash's `expires_at` moves WITH the TTL (compensation spec §4.18.4, S-34).
        `cleanup_expired_reservations` reads that stored field, not the TTL, so a hold
        stretched by EXPIRE alone still carried `reserve_inventory`'s 30-minute expiry on
        paper. It is written only after the hash's own EXPIRE succeeded, so a lapsed hash is
        never re-created without a TTL.
        """
        redis_client = self._get_redis_client()
        if not redis_client:
            return {"success": False, "reason": "Reservation system not available"}

        extended = []
        lapsed = []
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
        for item in items:
            product_id = item["product_id"]
            if redis_client.expire(RedisKeyspace.inventory_reservation(order_id, product_id), ttl):
                details_key = RedisKeyspace.reservation_details(order_id, product_id)
                if redis_client.expire(details_key, ttl):
                    redis_client.hset(details_key, "expires_at", expires_at)
                extended.append(product_id)
            else:
                lapsed.append(product_id)

        logger.info(
            "Extended %s inventory reservations for order %s to %ss (%s already lapsed)",
            len(extended),
            order_id,
            ttl,
            len(lapsed),
        )
        return {"success": True, "extended_products": extended, "lapsed_products": lapsed}

    @staticmethod
    def lock_product_rows(product_ids: Iterable[int]) -> Dict[int, Product]:
        """Lock these products' rows and re-read them: `{product id: Product}`.

        How a bottle-trip path takes product rows (spec 2026-11-18 §6.2): before any trip row, never after it, in one
        statement ordered by id, so two such paths cannot take them in crossing order. `PRODUCT_ROW_LOCK`, the mode
        every trip path uses, so a later lock on a row held here re-requests what this transaction already holds.
        `populate_existing` because the rows are usually loaded before the lock: the stock read after it is what the
        last writer committed.
        """
        ids = sorted(set(product_ids))
        if not ids:
            return {}
        products = (
            Product.query.filter(Product.id.in_(ids))
            .order_by(Product.id)
            .with_for_update(**PRODUCT_ROW_LOCK)
            .populate_existing()
            .all()
        )
        return {product.id: product for product in products}

    @staticmethod
    def lock_rows_for_delivered(order: Order) -> None:
        """A Delivered's one product-lock pass (spec 2026-11-18 §6.20, lock order step 2), in one id-ordered
        `lock_product_rows` statement:

        * the order's accessory rows, whatever its payment method: the driver's hand-over books them;
        * a `PaymentMethod.CASH` order's water rows: its stock is taken at Delivered (`confirm_reservations`, after the
          trip tally). Any other order's water stock was taken at CONFIRMED, so its water rows are not locked.

        Called by `OrderService.lock_for_delivered`, right after the Delivery and Order rows and before any Payment
        row, credit event, DeliveryPerson write or trip row, so a Delivered goes Delivery -> Order -> product -> the
        rest, and every later product lock of the transaction re-requests a row held here. The lines are read from the
        database under the Order lock, not from the loaded order: an edit may have committed after it was loaded.
        """
        line_products = [
            product_id
            for (product_id,) in db.session.query(OrderItem.product_id).filter(OrderItem.order_id == order.id)
        ]
        if order.payment_method == PaymentMethod.CASH:
            InventoryService.lock_product_rows(line_products)
        else:
            InventoryService.lock_product_rows(InventoryService.accessory_ids(line_products))

    def confirm_reservations(self, order_id: int) -> Dict[str, Any]:
        """
        Confirm reservations by actually reducing stock quantities

        Args:
            order_id: Order ID to confirm reservations for

        Returns:
            Dictionary with confirmation details
        """
        try:
            order = Order.query.get(order_id)
            if not order:
                raise NotFoundError(f"Order {order_id} not found")

            confirmed_items = []

            # Every row the order takes stock from, locked before any is written: one statement in product-id order
            # (`lock_product_rows`), so two confirmations whose orders list the same products in opposite order cannot
            # each hold one row and wait for the other's. In the trip paths' mode: a cash Delivered locked these rows
            # before anything else it writes (`lock_rows_for_delivered`), so this re-requests rows already held, and
            # FOR UPDATE here would upgrade that lock after the trip row. Re-read under the lock, so each decrement
            # starts from the last committed stock. An accessory's row is not asked for: no order moves its number
            # (below), and a confirmation at CONFIRMED must not take an accessory lock its order does not hold.
            accessory_lines = {
                item.product_id
                for item in order.order_items
                if item.product is not None and is_van_stock_owned(item.product)
            }
            products = self.lock_product_rows(
                item.product_id for item in order.order_items if item.product_id not in accessory_lines
            )

            # Process inventory updates without explicit transaction management
            # The calling code (payment processing) manages the transaction
            for item in order.order_items:
                product = item.product if item.product_id in accessory_lines else products.get(item.product_id)

                if not product:
                    logger.error(f"Product {item.product_id} not found during confirmation")
                    continue

                # Only a manual product's stock_quantity is an order's to decrement (`stock_ownership`). An accessory's
                # is the van-stock ledger's projection, which moves when the driver hands the unit over; a
                # marking-code product's IS the available-code pool (ProductFiscalService.sync_stock_from_marking_codes
                # owns it), and an order-driven decrement would double-count a card order's reserved code or invent a
                # depletion a cash order never caused. Record the skip, move on.
                owner = stock_owner(product)
                if owner != "manual":
                    confirmed_items.append(
                        {
                            "product_id": product.id,
                            "product_name": product.name,
                            "quantity_reduced": 0,
                            "old_stock": product.stock_quantity,
                            "new_stock": product.stock_quantity,
                            "skipped_owner": owner,
                        }
                    )
                    continue

                old_stock = product.stock_quantity

                # Reduce stock
                if product.stock_quantity is not None:
                    new_stock = max(0, product.stock_quantity - item.quantity)
                    product.stock_quantity = new_stock
                    product.updated_at = datetime.now(timezone.utc)

                    # Update stock status
                    if new_stock == 0:
                        product.is_in_stock = False

                    confirmed_items.append(
                        {
                            "product_id": product.id,
                            "product_name": product.name,
                            "quantity_reduced": item.quantity,
                            "old_stock": old_stock,
                            "new_stock": new_stock,
                        }
                    )

                    # Check for low stock
                    if stock_status(product) in ("low_stock", "out_of_stock") and product.min_stock_level:
                        self._send_low_stock_alert(product)

            # Release Redis reservations (this doesn't affect DB transaction)
            self.release_reservations(order_id)

            logger.info(f"Confirmed inventory for order {order_id}: {len(confirmed_items)} items")

            # Log inventory confirmation after all items processed
            # Note: audit_logger.log_event does its own commit, so we call it outside the main flow
            for item_info in confirmed_items:
                skipped_owner = item_info.get("skipped_owner")
                audit_logger.log_event(
                    event_type=AuditEventType.INVENTORY_UPDATED,
                    action=(
                        "inventory_confirmed_and_reduced"
                        if skipped_owner is None
                        else f"inventory_skipped_{skipped_owner}"
                    ),
                    severity=AuditSeverity.HIGH if skipped_owner is None else AuditSeverity.LOW,
                    resource_type="product_inventory",
                    resource_id=str(item_info["product_id"]),
                    description=(
                        f"Confirmed reservation and reduced stock for order {order_id}"
                        if skipped_owner is None
                        else f"Confirmed reservation for order {order_id}; stock left to {skipped_owner}"
                    ),
                    old_values={"stock_quantity": item_info["old_stock"]},
                    new_values={"stock_quantity": item_info["new_stock"]},
                    additional_data={
                        "order_id": order_id,
                        "quantity_reduced": item_info["quantity_reduced"],
                        "product_name": item_info["product_name"],
                    },
                )

            return {"success": True, "confirmed_items": confirmed_items}

        except Exception as e:
            logger.exception("Failed to confirm inventory for order %s", order_id)
            return {"success": False, "reason": f"Confirmation failed: {str(e)}"}

    def adjust_inventory(
        self,
        product_id: int,
        quantity_change: int,
        operation_type: InventoryOperationType,
        reason: str,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Manually adjust inventory levels

        Args:
            product_id: Product ID
            quantity_change: Change in quantity (positive for increase, negative for decrease)
            operation_type: Type of operation
            reason: Reason for adjustment
            user_id: User making the adjustment

        Returns:
            Dictionary with adjustment details
        """
        try:
            product = db.session.query(Product).with_for_update().filter_by(id=product_id).first()

            if not product:
                raise NotFoundError(f"Product {product_id} not found")

            refuse_van_stock_write(product, "adjust_inventory")
            old_stock = product.stock_quantity or 0
            new_stock = max(0, old_stock + quantity_change)

            product.stock_quantity = new_stock
            product.updated_at = datetime.now(timezone.utc)
            product.is_in_stock = new_stock > 0

            # Commit the inventory change
            db.session.commit()

            # Log adjustment after commit (audit logger does its own commit)
            audit_logger.log_event(
                event_type=AuditEventType.INVENTORY_UPDATED,
                action=f"inventory_{operation_type.value}",
                severity=AuditSeverity.HIGH,
                resource_type="product_inventory",
                resource_id=str(product_id),
                description=f"Manual inventory adjustment: {reason}",
                old_values={"stock_quantity": old_stock},
                new_values={"stock_quantity": new_stock},
                additional_data={
                    "quantity_change": quantity_change,
                    "operation_type": operation_type.value,
                    "reason": reason,
                    "adjusted_by_user_id": user_id,
                },
            )

            logger.info(f"Adjusted inventory for product {product_id}: {old_stock} → {new_stock} ({reason})")
            return {
                "success": True,
                "product_id": product_id,
                "old_stock": old_stock,
                "new_stock": new_stock,
                "quantity_change": quantity_change,
            }

        except ConflictError:
            db.session.rollback()
            raise
        except Exception as e:
            db.session.rollback()
            logger.exception("Failed to adjust inventory for product %s", product_id)
            return {"success": False, "reason": f"Adjustment failed: {str(e)}"}

    def get_inventory_status(self, product_id: int) -> Dict[str, Any]:
        """
        Get comprehensive inventory status for a product

        Args:
            product_id: Product ID

        Returns:
            Dictionary with inventory status
        """
        product = Product.query.get(product_id)
        if not product:
            raise NotFoundError(f"Product {product_id} not found")

        owner = stock_owner(product)
        if owner == "van_stock":
            # An accessory's units are on vans and the warehouse; what is left to sell is the van-stock answer, and
            # units on open orders are its reservations (no Redis hold).
            from business_app.services.van_stock.ledger import StockBalances
            from business_app.services.van_stock_service import VanStockService

            current_stock = StockBalances.on_hand([product_id])[product_id]
            reserved_quantity = StockBalances.on_open_orders([product_id])[product_id]
            judged = VanStockService.sellable(product_id)
            available_quantity = max(0, judged)
        else:
            # A marking-code product's stock is its live code pool (`available_stock`, B17), never the stale stored
            # column; what is held against it is `_held_quantity`'s answer. An untracked product has no judged
            # number: its column is reported as it stands.
            current_stock = available_stock(product)
            if current_stock is None:
                current_stock = product.stock_quantity or 0
            reserved_quantity = self._held_quantity(product, owner)
            available_quantity = max(0, current_stock - reserved_quantity)
            judged = current_stock

        # Low / out is `stock_status`'s answer on the number read above, never a second copy of the rule.
        status = stock_status(product, available=judged)
        is_in_stock = status != "out_of_stock"
        is_low_stock = status == "low_stock"
        is_out_of_stock = status == "out_of_stock"

        return {
            "product_id": product_id,
            "product_name": product.name,
            "current_stock": current_stock,
            "reserved_quantity": reserved_quantity,
            "available_quantity": available_quantity,
            "min_stock_level": product.min_stock_level,
            "max_stock_level": product.max_stock_level,
            "is_in_stock": is_in_stock,
            "is_low_stock": is_low_stock,
            "is_out_of_stock": is_out_of_stock,
            "last_updated": product.updated_at.isoformat() if product.updated_at else None,
        }

    @staticmethod
    def _takes_a_hold(owner: StockOwner) -> bool:
        """The one rule for Redis holds (spec 2026-12-04 §4.2, O2): only a manual product's `stock_quantity` is held
        against by `create_order`'s Redis hold. A marking-code product's stock is its pool of AVAILABLE codes, and an
        order's codes leave that pool when they are drawn (the order route's pre-utilisation, or Click PREPARE), so a
        hold as well would count those units twice; an unpaid card order whose codes are not drawn yet holds nothing
        against another buyer (owner, Q3). An accessory's open order is its reservation (spec §6.20).
        `reserve_inventory` writes a hold, and `_held_quantity` reads one, only where this says so."""
        return owner == "manual"

    @classmethod
    def _hold_taking_ids(cls, product_ids: Iterable[Any]) -> set:
        """The products among `product_ids` whose lines take a Redis hold (`_takes_a_hold`)."""
        ids = {_as_id(value) for value in product_ids} - {None}
        if not ids:
            return set()
        products = Product.query.filter(Product.id.in_(ids)).all()
        return {product.id for product in products if cls._takes_a_hold(stock_owner(product))}

    def _held_quantity(self, product: Product, owner: StockOwner, exclude_order_id: Optional[int] = None) -> int:
        """What is held against a water product's stock: the Redis holds on it where `_takes_a_hold`, else 0.
        `check_product_availability` and `get_inventory_status` both ask this, so they publish one number."""
        if not self._takes_a_hold(owner):
            return 0
        return self._get_reserved_quantity(product.id, exclude_order_id)

    def _get_reserved_quantity(self, product_id: int, exclude_order_id: Optional[int] = None) -> int:
        """Get total reserved quantity for a product"""
        if not self.redis_client:
            self.redis_client = self._get_redis_client()
        if not self.redis_client:
            return 0

        try:
            pattern = RedisKeyspace.inventory_reservation_by_product_pattern(product_id)
            keys = self.redis_client.keys(pattern)

            total_reserved = 0
            for key in keys:
                key_str = key.decode("utf-8") if isinstance(key, bytes) else key

                # Skip if this is the excluded order
                if exclude_order_id:
                    parts = key_str.split(":")
                    if len(parts) >= 2 and parts[1] == str(exclude_order_id):
                        continue

                quantity = self.redis_client.get(key)
                if quantity:
                    total_reserved += int(quantity.decode("utf-8") if isinstance(quantity, bytes) else quantity)

            return total_reserved

        except Exception:
            logger.exception("Failed to get reserved quantity for product %s", product_id)
            return 0

    def _send_low_stock_alert(self, product: Product):
        """Send low stock alert for a product"""
        try:
            from business_app.tasks.inventory_tasks import send_low_stock_alert_task

            send_low_stock_alert_task.delay(product.id)
        except Exception:
            logger.exception("Failed to send low stock alert for product %s", product.id)

    def cleanup_expired_reservations(self) -> Dict[str, Any]:
        """
        Cleanup expired reservations (usually called by scheduled task)

        Returns:
            Dictionary with cleanup results
        """
        redis_client = self._get_redis_client()
        if not redis_client:
            return {"success": False, "reason": "Redis not available"}

        try:
            cleaned_count = 0

            # Redis TTL should handle most cleanup, but this is a safety net
            pattern = RedisKeyspace.all_reservation_details_pattern()
            keys = redis_client.keys(pattern)

            current_time = datetime.now(timezone.utc)

            for key in keys:
                try:
                    details = redis_client.hgetall(key)
                    # The client returns bytes (no decode_responses), so the field name is b"expires_at".
                    raw_expires_at = (details or {}).get(b"expires_at", (details or {}).get("expires_at"))
                    if raw_expires_at:
                        if isinstance(raw_expires_at, bytes):
                            raw_expires_at = raw_expires_at.decode("utf-8")
                        expires_at = datetime.fromisoformat(raw_expires_at)
                        if current_time > expires_at:
                            # Extract order_id and product_id from key
                            key_str = key.decode("utf-8") if isinstance(key, bytes) else key
                            parts = key_str.split(":")
                            if len(parts) >= 3:
                                order_id, product_id = parts[1], parts[2]

                                # Delete expired reservation
                                redis_client.delete(key)
                                redis_client.delete(RedisKeyspace.inventory_reservation(order_id, product_id))
                                cleaned_count += 1

                except Exception:
                    logger.exception("Error cleaning reservation key %s", key)
                    continue

            logger.info(f"Cleaned up {cleaned_count} expired inventory reservations")
            return {"success": True, "cleaned_count": cleaned_count}

        except Exception as e:
            logger.exception("Failed to cleanup expired reservations")
            return {"success": False, "reason": f"Cleanup failed: {str(e)}"}


# Global inventory service instance - lazy initialization
_inventory_service = None


def get_inventory_service():
    """Get the global inventory service instance with lazy initialization"""
    global _inventory_service
    if _inventory_service is None:
        _inventory_service = InventoryService()
    return _inventory_service
