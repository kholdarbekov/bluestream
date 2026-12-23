"""The stock ledger (spec 2026-11-18 §6.12): the one writer of accessory stock, and the balances it is read by.

Every accessory unit is in one place. `warehouse` and `vehicle` keep a balance (`StockHolding`, never below zero);
`transit` and `case` are derived from pending transfer lines and open cases, never stored; `order`, `outside`,
`written_off` and `unplaced` are only the far end of a movement. `StockLedger.move` writes one append-only row per
change, moves the two balances, and keeps `Product.stock_quantity` of an accessory equal to its projection
(warehouse + vans + in transit). Nothing else writes accessory stock.

**The caller holds the product row.** Every stock action takes its products through
`InventoryService.lock_product_rows` (the one product-lock helper, spec §6.20 step 2) before calling `move`. The
locking read notes each row it returned on the session, for this transaction only; `move` refuses, when the app runs
in debug or testing, a product this transaction has not locked. Production does not pay for the check and never
fails on it.
"""

from typing import Dict, Iterable, Optional, Tuple
from uuid import uuid4

from flask import current_app
from sqlalchemy import event, func
from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.order import Order, OrderItem
from business_app.models.product import Product
from business_app.models.van_stock import StockCase, StockHolding, StockMovement, StockTransfer, StockTransferLine
from business_app.services.inventory_service import InventoryService
from business_app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from business_app.utils.integrity import violated_constraint
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from shared.enums import StockCaseKind, StockCaseStatus, StockMovementType, StockPlace, StockTransferStatus

# The places that keep a balance row; every other place is the far end of a movement.
_HOLDING_PLACES = frozenset({StockPlace.WAREHOUSE, StockPlace.VEHICLE})

# The case kinds whose units sit in the case while it is open (spec §6.16 "Units while open"); the others hold none.
CASE_KINDS_HOLDING_UNITS = (
    StockCaseKind.VAN_SHORT.value,
    StockCaseKind.TRANSFER_SHORT.value,
    StockCaseKind.WAREHOUSE_SHORT.value,
)


# --- The lock check: which product rows this transaction locked ---------------------------------------------------

_LOCKED_KEY = "van_stock_locked_product_ids"


def _is_locking_read(context) -> bool:
    statement = getattr(getattr(context, "compile_state", None), "select_statement", None)
    return getattr(statement, "_for_update_arg", None) is not None


def _note_locked_row(target: Product, context, *_attrs) -> None:
    """A product row returned by a `SELECT ... FOR ...` is held by this transaction until it ends."""
    if not _is_locking_read(context):
        return
    session = context.session
    transaction = session.get_transaction()
    held = session.info.get(_LOCKED_KEY)
    if held is None or held[0] is not transaction:
        held = (transaction, set())
        session.info[_LOCKED_KEY] = held
    held[1].add(target.id)


event.listen(Product, "load", _note_locked_row)
event.listen(Product, "refresh", _note_locked_row)


def _holds_product_row(product_id: int) -> bool:
    session = db.session()  # the request's own Session behind the scoped proxy
    held = session.info.get(_LOCKED_KEY)
    return held is not None and held[0] is session.get_transaction() and product_id in held[1]


def _assert_product_row_held(product_id: int) -> None:
    if (current_app.debug or current_app.testing) and not _holds_product_row(product_id):
        raise AssertionError(
            f"StockLedger.move(product {product_id}) without the product row lock: "
            "take it with InventoryService.lock_product_rows first"
        )


# --- Balances -------------------------------------------------------------------------------------------------------


def _sums(query, product_ids: Iterable[int]) -> Dict[int, int]:
    """`{product id: sum}` for every asked id, 0 where the query has no row."""
    ids = sorted(set(product_ids))
    if not ids:
        return {}
    found = dict(query.all())
    return {product_id: int(found.get(product_id) or 0) for product_id in ids}


class StockBalances:
    """Where an accessory's units are: one grouped statement per term, each `{product id: units}`."""

    @staticmethod
    def held(product_ids: Iterable[int], place: StockPlace) -> Dict[int, int]:
        """The warehouse's balance, or the sum over every van's (`StockPlace.VEHICLE`)."""
        ids = sorted(set(product_ids))
        return _sums(
            db.session.query(StockHolding.product_id, func.sum(StockHolding.quantity))
            .filter(StockHolding.product_id.in_(ids), StockHolding.place == place.value)
            .group_by(StockHolding.product_id),
            ids,
        )

    @staticmethod
    def on_vehicle(product_ids: Iterable[int], vehicle_id: int) -> Dict[int, int]:
        """One van's balance."""
        ids = sorted(set(product_ids))
        return _sums(
            db.session.query(StockHolding.product_id, StockHolding.quantity).filter(
                StockHolding.product_id.in_(ids),
                StockHolding.place == StockPlace.VEHICLE.value,
                StockHolding.vehicle_id == vehicle_id,
            ),
            ids,
        )

    @staticmethod
    def in_transit(product_ids: Iterable[int]) -> Dict[int, int]:
        """Units sent between two vans whose receiver has not answered yet: the pending transfers' lines."""
        ids = sorted(set(product_ids))
        return _sums(
            db.session.query(StockTransferLine.product_id, func.sum(StockTransferLine.sent))
            .join(StockTransfer, StockTransfer.id == StockTransferLine.transfer_id)
            .filter(
                StockTransferLine.product_id.in_(ids),
                StockTransfer.status == StockTransferStatus.PENDING.value,
            )
            .group_by(StockTransferLine.product_id),
            ids,
        )

    @staticmethod
    def in_cases(product_ids: Iterable[int]) -> Dict[int, int]:
        """Units an open case holds (`CASE_KINDS_HOLDING_UNITS`). Never available to sell."""
        ids = sorted(set(product_ids))
        return _sums(
            db.session.query(StockCase.product_id, func.sum(StockCase.quantity))
            .filter(
                StockCase.product_id.in_(ids),
                StockCase.status == StockCaseStatus.OPEN.value,
                StockCase.kind.in_(CASE_KINDS_HOLDING_UNITS),
            )
            .group_by(StockCase.product_id),
            ids,
        )

    @staticmethod
    def on_open_orders(product_ids: Iterable[int], exclude_order_id: Optional[int] = None) -> Dict[int, int]:
        """Units on orders in `ACTIVE_ORDER_STATUSES` (future-dated included), every line summed."""
        ids = sorted(set(product_ids))
        query = (
            db.session.query(OrderItem.product_id, func.sum(OrderItem.quantity))
            .join(Order, Order.id == OrderItem.order_id)
            .filter(OrderItem.product_id.in_(ids), Order.status.in_(ACTIVE_ORDER_STATUSES))
        )
        if exclude_order_id is not None:
            query = query.filter(Order.id != exclude_order_id)
        return _sums(query.group_by(OrderItem.product_id), ids)

    @staticmethod
    def on_orders(product_ids: Iterable[int], orders) -> Dict[int, int]:
        """Units on the orders an `Order` query selects (each order once, every line summed)."""
        ids = sorted(set(product_ids))
        return _sums(
            db.session.query(OrderItem.product_id, func.sum(OrderItem.quantity))
            .filter(OrderItem.product_id.in_(ids), OrderItem.order_id.in_(orders.with_entities(Order.id).statement))
            .group_by(OrderItem.product_id),
            ids,
        )

    @staticmethod
    def places(product_ids: Iterable[int]) -> Dict[int, Dict[str, int]]:
        """`{product id: {on_hand, warehouse, on_vans, in_transit}}`: where the units on hand are, and their sum."""
        ids = sorted(set(product_ids))
        warehouse = StockBalances.held(ids, StockPlace.WAREHOUSE)
        vans = StockBalances.held(ids, StockPlace.VEHICLE)
        transit = StockBalances.in_transit(ids)
        return {
            product_id: {
                "on_hand": warehouse[product_id] + vans[product_id] + transit[product_id],
                "warehouse": warehouse[product_id],
                "on_vans": vans[product_id],
                "in_transit": transit[product_id],
            }
            for product_id in ids
        }

    @staticmethod
    def on_hand(product_ids: Iterable[int]) -> Dict[int, int]:
        """Warehouse + every van + in transit: the projection `Product.stock_quantity` holds for an accessory, and
        what `VanStockService.sellable` takes open orders from."""
        return {product_id: places["on_hand"] for product_id, places in StockBalances.places(product_ids).items()}


# --- The writer -----------------------------------------------------------------------------------------------------


def _check_place(place: StockPlace, vehicle_id: Optional[int]) -> None:
    """A `vehicle` end names its van; no other end does (a programming error, never a person's input)."""
    if (place == StockPlace.VEHICLE) != (vehicle_id is not None):
        rule = "needs" if vehicle_id is None else "takes no"
        raise ValueError(f"a '{place.value}' end of a movement {rule} vehicle_id")


def _holding(product_id: int, place: StockPlace, vehicle_id: Optional[int]) -> Optional[StockHolding]:
    """The balance row of a holding place, re-read under the product lock; None when it has none yet."""
    query = StockHolding.query.filter_by(product_id=product_id, place=place.value)
    query = query.filter_by(vehicle_id=vehicle_id) if place == StockPlace.VEHICLE else query
    return query.populate_existing().one_or_none()


# The longest key a movement can carry: the column's own length.
IDEMPOTENCY_KEY_MAX_LENGTH = StockMovement.__table__.c.idempotency_key.type.length


def _key_reused() -> ConflictError:
    """The refusal of a movement key already used for another movement: found by `move`'s replay read, or met at its
    flush when a concurrent writer committed the key after that read (`uq_stock_movements_idempotency_key`)."""
    return ConflictError(
        "This key was already used for another stock movement",
        details={"block_code": "idempotency_key_reused"},
        error_code="STOCK_ACTION_BLOCKED",
    )


def _product_not_found(product_id: int) -> NotFoundError:
    return NotFoundError(
        "Product not found",
        details={"product_id": product_id},
        resource_type="Product",
        resource_id=str(product_id),
        error_code="STOCK_PRODUCT_NOT_FOUND",
    )


def _accountable_driver_id(from_vehicle_id: Optional[int], to_vehicle_id: Optional[int]) -> Optional[int]:
    """The accountable driver of the van this movement touches, a fact of the moment (`accountable_driver`).

    The sending van when both ends are vans (a van-to-van correction); None when no end is a van.
    """
    from business_app.services.van_stock_service import VanStockService  # that module imports this one

    vehicle_id = from_vehicle_id if from_vehicle_id is not None else to_vehicle_id
    return VanStockService.accountable_driver(vehicle_id) if vehicle_id is not None else None


class StockLedger:
    @staticmethod
    def lock_products(product_ids: Iterable[int]) -> Dict[int, Product]:
        """`InventoryService.lock_product_rows`, refusing an id that names no product (404 `STOCK_PRODUCT_NOT_FOUND`).

        The door for every stock action that takes product ids from a request, so an unknown id is the same 404 in
        debug and in production and never reaches `move` unlocked.
        """
        ids = sorted(set(product_ids))
        products = InventoryService.lock_product_rows(ids)
        for product_id in ids:
            if product_id not in products:
                raise _product_not_found(product_id)
        return products

    @staticmethod
    def move(
        product_id: int,
        quantity: int,
        type: StockMovementType,
        *,
        from_place: StockPlace,
        to_place: StockPlace,
        from_vehicle_id: Optional[int] = None,
        to_vehicle_id: Optional[int] = None,
        actor_user_id: Optional[int],
        idempotency_key: Optional[str] = None,
        order_id: Optional[int] = None,
        delivery_id: Optional[int] = None,
        delivering_driver_id: Optional[int] = None,
        count_id: Optional[int] = None,
        case_id: Optional[int] = None,
        transfer_id: Optional[int] = None,
        load_id: Optional[int] = None,
        reverses_movement_id: Optional[int] = None,
        reason: Optional[str] = None,
        unit_price=None,
        notes: Optional[str] = None,
        flagged_self: bool = False,
    ) -> StockMovement:
        """Move `quantity` units of one accessory from one place to another, as one movement row.

        The caller holds the product row (`InventoryService.lock_product_rows`) and owns the transaction. A known
        `idempotency_key` returns the movement it already wrote and changes nothing, when that movement is the same
        product, quantity and type; a key reused for anything else is refused (`STOCK_ACTION_BLOCKED`,
        `idempotency_key_reused`, `_key_reused`); so is a key another product's movement committed after the replay
        read (the product lock does not cover it), met at the flush, the transaction rolled back. With no key the
        movement gets a fresh one. Refused, before anything is written: a
        product that does not exist (`STOCK_PRODUCT_NOT_FOUND`) or is not an accessory
        (`STOCK_PRODUCT_NOT_ACCESSORY`), and a balance that would go below zero (`STOCK_ACTION_BLOCKED`,
        `balance_below_zero`). A transfer's lines and status are written before its movement, so the projection
        read here sees them.
        """
        if idempotency_key is not None and len(idempotency_key) > IDEMPOTENCY_KEY_MAX_LENGTH:
            raise ValueError(f"an idempotency key is at most {IDEMPOTENCY_KEY_MAX_LENGTH} characters")
        product = db.session.get(Product, product_id)
        if product is None:
            raise _product_not_found(product_id)
        _assert_product_row_held(product_id)
        if idempotency_key is not None:
            replayed = StockMovement.query.filter_by(idempotency_key=idempotency_key).one_or_none()
            if replayed is not None:
                asked = (product_id, quantity, type.value)
                if (replayed.product_id, replayed.quantity, replayed.movement_type) != asked:
                    raise _key_reused()
                return replayed
        if quantity <= 0:
            raise ValueError("a movement moves at least one unit")
        _check_place(from_place, from_vehicle_id)
        _check_place(to_place, to_vehicle_id)

        if not product.is_accessory:
            raise ValidationError(
                "Only an accessory is kept as van stock",
                details={"product_id": product_id},
                error_code="STOCK_PRODUCT_NOT_ACCESSORY",
            )

        source = _holding(product_id, from_place, from_vehicle_id) if from_place in _HOLDING_PLACES else None
        if from_place in _HOLDING_PLACES and (source is None or source.quantity < quantity):
            raise ConflictError(
                "There are not that many units there",
                details={"block_code": "balance_below_zero", "product_id": product_id},
                error_code="STOCK_ACTION_BLOCKED",
            )
        if to_place in _HOLDING_PLACES:
            target = _holding(product_id, to_place, to_vehicle_id)
            if target is None:
                target = StockHolding(product_id=product_id, place=to_place.value, vehicle_id=to_vehicle_id, quantity=0)
                db.session.add(target)
            target.quantity += quantity
        if source is not None:
            source.quantity -= quantity

        movement = StockMovement(
            product_id=product_id,
            quantity=quantity,
            movement_type=type.value,
            from_place=from_place.value,
            from_vehicle_id=from_vehicle_id,
            to_place=to_place.value,
            to_vehicle_id=to_vehicle_id,
            accountable_driver_id=_accountable_driver_id(from_vehicle_id, to_vehicle_id),
            delivering_driver_id=delivering_driver_id,
            order_id=order_id,
            delivery_id=delivery_id,
            count_id=count_id,
            case_id=case_id,
            transfer_id=transfer_id,
            load_id=load_id,
            reverses_movement_id=reverses_movement_id,
            actor_user_id=actor_user_id,
            flagged_self=flagged_self,
            reason=reason,
            unit_price=unit_price,
            notes=notes,
            idempotency_key=idempotency_key or f"auto:{uuid4().hex}",
        )
        db.session.add(movement)
        try:
            db.session.flush()
        except IntegrityError as exc:
            db.session.rollback()
            if violated_constraint(exc) != "uq_stock_movements_idempotency_key":
                raise
            raise _key_reused() from exc
        product.stock_quantity = StockBalances.on_hand([product_id])[product_id]
        return movement

    @staticmethod
    def found_and_deliver_unplaced(
        product_id: int,
        quantity: int,
        *,
        actor_user_id: Optional[int],
        order_id: int,
        delivery_id: int,
        delivering_driver_id: Optional[int],
        found_key: str,
        delivery_key: str,
        reason: str,
    ) -> Tuple[StockMovement, StockMovement]:
        """The admin override for a driver on no van (spec §6.14): `found` outside -> unplaced, then `delivery`
        unplaced -> order, both with no van, in one call. `unplaced` keeps no balance, so the two cancel out: the
        units never sat on a holding, and the order is delivered. The caller holds the product row."""
        found = StockLedger.move(
            product_id,
            quantity,
            StockMovementType.FOUND,
            from_place=StockPlace.OUTSIDE,
            to_place=StockPlace.UNPLACED,
            actor_user_id=actor_user_id,
            idempotency_key=found_key,
            order_id=order_id,
            reason=reason,
        )
        delivery = StockLedger.move(
            product_id,
            quantity,
            StockMovementType.DELIVERY,
            from_place=StockPlace.UNPLACED,
            to_place=StockPlace.ORDER,
            actor_user_id=actor_user_id,
            idempotency_key=delivery_key,
            order_id=order_id,
            delivery_id=delivery_id,
            delivering_driver_id=delivering_driver_id,
        )
        return found, delivery
