"""
Product Service for the Water Business Platform
Handles all product-related business logic including querying, filtering, pricing, and analytics
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, UTC
from decimal import Decimal, InvalidOperation
from typing import List, Dict, Any, Iterable, Optional, Tuple
from flask import current_app
from sqlalchemy import or_, func, desc, literal, exists
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import selectinload

from business_app.models.corporate import CorporateContract, CorporateContractProductPrice
from business_app.models.product import Product, ProductCategory, PriceRule
from business_app.models.user import User
from business_app.models.order import Order, OrderItem
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.inventory_service import PRODUCT_ROW_LOCK
from business_app.services.stock_ownership import (
    marking_codes_owned_clause,
    refuse_van_stock_write,
    stock_status_clause,
)
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from business_app.utils.decorators import invalidate_cache
from business_app.utils.exceptions import ConflictError, ValidationError, NotFoundError
from business_app.utils.service_logging import log_service_call, log_database_query
from business_app import db
from shared.enums import (
    LIVE_SUBSCRIPTION_STATUSES,
    PaymentMethod,
    ProductCategoryKind,
    SubscriptionStatus,
)
from shared.settings import get_setting

logger = logging.getLogger(__name__)


class ProductFieldError(ValidationError):
    """A refusal of the admin product form in its long-standing shape (`validation_error_response`: a message or a
    field -> message map, and an optional `data.error_code`). The routes answer it with that response, so a water
    product's refusals are byte-identical to what they were before the save moved into `ProductService.save_product`."""

    def __init__(self, errors, *, error_code: Optional[str] = None):
        super().__init__("Validation failed", error_code=error_code)
        self.field_errors = errors


@dataclass(frozen=True)
class ProductFactsBefore:
    """What a saved product was before the save: the two facts the fact-change guards compare with (spec §6.1)."""

    is_accessory: bool
    cash_only: bool


@dataclass(frozen=True)
class FactChangeBlock:
    """What stops a product's facts changing: `reason` (`details.reason` of PRODUCT_FACT_CHANGE_BLOCKED) and the
    details that name the holder (`contracts` for a contract reason), merged into the refusal's `details`."""

    reason: str
    details: dict = field(default_factory=dict)


# Keys the form sends that are copied as they are, on create and on update alike.
_PLAIN_PRODUCT_FIELDS = (
    "description",
    "short_description",
    "sku",
    "discount_price",
    "volume",
    "volume_unit",
    "weight",
    "weight_unit",
    "is_featured",
    "requires_prescription",
    "track_inventory",
    "is_tryout_eligible",
    "cash_only",
    "suggest_at_checkout",
    "expire_days",
    "min_stock_level",
    "max_stock_level",
    "images",
    "nutrition_facts",
    "ingredients",
    "barcode",
    "slug",
    "meta_title",
    "meta_description",
)

_FISCAL_PAYLOAD_KEYS = frozenset(
    {
        "barcode",
        "spic",
        "package_code",
        "units",
        "vat_percent",
        "fiscalization_enabled",
        "requires_marking_codes",
        "fiscal_extra_data",
    }
)


def _stock_is_derived(product: Product, data: Dict[str, Any]) -> bool:
    """Does the marking-code pool own `stock_quantity` once this payload is applied? Reads the value the request is
    establishing, not the one it replaces: a payload that turns marking codes off frees the field in that submit."""
    from business_app.services.product_fiscal_service import ProductFiscalService

    return ProductFiscalService.is_stock_derived(product, requires_marking_codes=data.get("requires_marking_codes"))


def resolve_returnable_bottle_config(data, *, current_tracks=False, current_per_unit=0):
    """Normalise the two returnable-bottle columns into ONE coherent pair.

    They are two halves of a single fact -- "is this SKU in the swap pool, and at what rate" -- and the admin form
    writes them from independent keys, so without this every incoherent combination was storable. That is not
    academic: a 10 L SKU carrying `tracks=True, per_unit=1.00` is what booked seven bottles onto a customer for an
    order of three (TG_000095_26), and the mirror state (`tracks=False, per_unit=1.00`) kept
    `OrderEditService._cascade_bottle` writing ledger rows for a product an admin believed they had switched off.

    Returns ``(tracks, per_unit)`` to write, or raises ``ValueError`` with an operator-readable message. Turning the
    flag off zeroes the number with it, so the off switch leaves nothing live behind it.
    """
    tracks = data["tracks_returnable_bottles"] if "tracks_returnable_bottles" in data else current_tracks
    tracks = tracks in (True, "true", "True", 1, "1")

    if "returnable_bottles_per_unit" in data:
        raw = data["returnable_bottles_per_unit"]
        try:
            per_unit = Decimal(str(raw if raw is not None else 0))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("returnable_bottles_per_unit must be a number")
    else:
        per_unit = Decimal(str(current_per_unit or 0))

    if per_unit < 0:
        raise ValueError("returnable_bottles_per_unit cannot be negative")
    if tracks and per_unit <= 0:
        raise ValueError(
            "returnable_bottles_per_unit must be greater than 0 when " "tracks_returnable_bottles is enabled"
        )
    if not tracks:
        # No live number behind an off switch.
        per_unit = Decimal("0.00")
    return tracks, per_unit


def clear_cached_product_lists() -> None:
    """THE clear of the cached featured and popular product lists (`cache_response` on GET /products/featured and
    /products/popular), in every language and query, so neither shows a product as it was before a save (owner rule:
    public prices always live). Called after an admin or scheduled product write commits: the admin product save
    (create and update), the admin delete, the bulk product actions, the admin stock edit and inventory adjustment, and
    the price-change switch. Stock moved by orders or derived from marking codes does not clear: the lists' own
    lifetime bounds that. Best effort: a Redis failure is logged by `invalidate_cache` and the entries expire on their
    own lifetime."""
    prefix = current_app.config["API_PREFIX"]
    invalidate_cache(f"response:*:{prefix}/products/featured*")
    invalidate_cache(f"response:*:{prefix}/products/popular*")


class ProductService:
    """
    Service for managing products, categories, pricing, and product-related business logic

    Responsibilities:
    - Product querying with complex filters
    - Dynamic pricing calculation
    - Product recommendations
    - Search and autocomplete
    - Category management
    - Inventory awareness
    - Analytics tracking
    """

    def __init__(self):
        self.max_per_page = 100

    @staticmethod
    def facts_before(product: Product) -> ProductFactsBefore:
        """The two facts of a saved product as they stand, taken before a save changes any field."""
        return ProductFactsBefore(is_accessory=bool(product.is_accessory), cash_only=bool(product.cash_only))

    @staticmethod
    def check_product_save(
        product: Product,
        *,
        before: Optional[ProductFactsBefore] = None,
        fiscalization_enabled: Optional[bool] = None,
        requires_marking_codes: Optional[bool] = None,
    ) -> None:
        """THE check of an admin product save, run after every field is set (spec 2026-11-18 §6.1, §6.8, 2026-11-25 Q1).

        It judges the product as it WILL be saved, category, returnability, the trip setting and `cash_only`
        together, never one field against the old row. In this order it refuses:

        1. a returnable bottle counted on the bottle trip (400 TRIP_UNIT_ON_RETURNABLE);
        2. an accessory on the returnable trip line (400 PRODUCT_ACCESSORY_RETURNABLE), and an accessory on a one-way
           trip line, which would count it on the trip and on the van (400 PRODUCT_COUNTED_TWICE); both read
           `Product.driver_trip_line_kind`, so there is one rule;
        3. an accessory that is try-out eligible (400 PRODUCT_ACCESSORY_TRYOUT);
        3b. an accessory that is not stock-tracked or that requires marking codes (409
           PRODUCT_STOCK_MANAGED_BY_VAN_STOCK, `stock_ownership`): its number is the van-stock ledger's alone;
        4. a product entering Accessories (created there, or moved) with stock other than 0 or a line on an open order
           (409 PRODUCT_STOCK_NOT_ZERO), or moved there while an active free-product reward names it (409
           PRODUCT_NAMED_BY_REWARD);
        5. a fact change (409 PRODUCT_FACT_CHANGE_BLOCKED, `details.reason`): `cash_only` turned on, or a move into
           Accessories, while the product is on a live or trial subscription (`live_subscription`), a contract's
           bank-transfer price (`contract_bank_price`) or prepayment line (`contract_prepayment_line`), both with
           `details.contracts`, an open non-cash order (`open_non_cash_order`) or a pending price change
           (`pending_price_change`); and `cash_only` turned off (or an accessory saved without it) while
           fiscalization is off (`fiscalization_off`);
        6. while any trip is open, a save that changes `Product.driver_trip_line_kind` through
           `counted_on_bottle_trip` or either returnability field (409 TRIP_UNIT_SETTING_BLOCKED,
           `details.open_trips`): open trips hold the product's numbers in the bottle columns or a one-way line, so
           taking it off or putting it on the trip strands them, and so does switching it between the two kinds of
           line while it stays on the trip. A save that keeps its line kind (a new per-unit number on a returnable
           product, a price) never asks about trips. Transfers are never read. On a change it locks the product row,
           then the trips table in SHARE mode, until the save commits or rolls back.

        `before` is `facts_before(product)` taken before the fields were set; a saved product without it skips the
        fact-change rules (4 and 5 compare with it), a new product never needs one. `fiscalization_enabled` is the
        value the save establishes (the form's key, else the stored profile); so is `requires_marking_codes`.

        A saved product is compared with the snapshot `Product._driver_trip_line_kind_at_load` (models/product.py),
        not the attribute history, which the route's `set_translations` autoflush has already reset; a product without
        one compares equal, so it is never blocked. The snapshot goes stale if one instance is committed and then
        saved again in one session (it is taken at load, and at refresh only when absent); every admin route uses a
        per-request session. A new product changes when it is on the trip at all.
        """
        state = sa_inspect(product)
        is_new = state.transient or state.pending
        kind = product.driver_trip_line_kind
        if is_new:
            changed = kind is not None
        else:
            changed = getattr(product, "_driver_trip_line_kind_at_load", kind) != kind

        if product.is_trip_one_way_unit is False and product.counted_on_bottle_trip:
            raise ValidationError(
                "Turn off the trip setting before making a product counted on the trip returnable.",
                error_code="TRIP_UNIT_ON_RETURNABLE",
            )
        if product.is_accessory:
            if kind == "returnable":
                raise ValidationError(
                    "An accessory cannot track returnable bottles.", error_code="PRODUCT_ACCESSORY_RETURNABLE"
                )
            if kind == "one_way":
                raise ValidationError(
                    "An accessory is counted on the van; it cannot also be counted on the bottle trip.",
                    error_code="PRODUCT_COUNTED_TWICE",
                )
            if product.is_tryout_eligible:
                raise ValidationError("An accessory cannot be a try-out.", error_code="PRODUCT_ACCESSORY_TRYOUT")
            if not product.track_inventory:
                refuse_van_stock_write(product, "track_inventory")
            marked = product.requires_marking_codes if requires_marking_codes is None else requires_marking_codes
            if marked:
                refuse_van_stock_write(product, "requires_marking_codes")
        ProductService._check_product_facts(product, is_new, before, fiscalization_enabled)

        if not changed:
            return
        if not is_new:
            # Product row first, FOR NO KEY UPDATE; no populate_existing, so the values this save set stay on it.
            db.session.get(Product, product.id, with_for_update=PRODUCT_ROW_LOCK)
        BottleTrackingService.lock_trip_table("SHARE")
        open_trips = BottleTrackingService.open_trip_owners()
        if open_trips:
            raise ConflictError(
                "Close every open bottle trip before changing whether this product is counted on the trip.",
                error_code="TRIP_UNIT_SETTING_BLOCKED",
                details={"open_trips": open_trips},
            )

    @staticmethod
    def _check_product_facts(
        product: Product, is_new: bool, before: Optional[ProductFactsBefore], fiscalization_enabled: Optional[bool]
    ) -> None:
        """Rules 4 and 5 of `check_product_save`: what entering Accessories and changing `cash_only` need."""
        fiscal_on = product.fiscalization_enabled if fiscalization_enabled is None else bool(fiscalization_enabled)
        had = before is not None and not is_new
        entering_accessories = bool(product.is_accessory) and (is_new or (had and not before.is_accessory))
        cash_only_on = bool(product.cash_only) and had and not before.cash_only
        cash_only_off = not product.cash_only and had and before.cash_only

        if entering_accessories:
            if (product.stock_quantity or 0) != 0:
                raise ConflictError(
                    "Set the stock to 0 before moving a product into Accessories; the Van stock page records "
                    "receipts.",
                    error_code="PRODUCT_STOCK_NOT_ZERO",
                    details={"reason": "stock", "stock_quantity": product.stock_quantity},
                )
            if had and ProductService._on_open_order(product.id, non_cash_only=False):
                raise ConflictError(
                    "A product on an open order cannot be moved into Accessories.",
                    error_code="PRODUCT_STOCK_NOT_ZERO",
                    details={"reason": "open_order"},
                )
            from business_app.services.loyalty_service import LoyaltyService

            if had and LoyaltyService.product_named_by_live_reward(product.id):
                # A free-product reward cannot name an accessory (§6.8 [C22]); the reward routes hold the other end.
                raise ConflictError(
                    "An active free-product reward names this product, so it cannot be moved into Accessories.",
                    error_code="PRODUCT_NAMED_BY_REWARD",
                )
        if had and (cash_only_on or entering_accessories):
            # The writer half of the fact pairing (`hold_product_facts`): the product row FOR NO KEY UPDATE before the
            # blockers are read, so a contract price save or a subscription item write that holds the row FOR SHARE
            # is waited for (and then seen), and one that comes second waits and reads this save's facts. No
            # populate_existing, so the values this save set stay on it (the trip-line lock below re-requests it).
            db.session.get(Product, product.id, with_for_update=PRODUCT_ROW_LOCK)
            block = ProductService._fact_change_blocker(product.id)
            if block:
                raise ConflictError(
                    "This product's facts cannot change while it is on a subscription, a contract's bank-transfer "
                    "price or prepayment line, an open non-cash order or a pending price change.",
                    error_code="PRODUCT_FACT_CHANGE_BLOCKED",
                    details={"reason": block.reason, **block.details},
                )
        # The end state, never one field against the old row (§6.1, C17): an accessory sold on the card rails needs
        # fiscalization, whether it is created so, moved in so, or loses its fiscalization in this save; and water
        # may not drop `cash_only` while fiscalization is off.
        accessory_not_cash = bool(product.is_accessory) and not product.cash_only
        if (accessory_not_cash or cash_only_off) and not fiscal_on:
            raise ConflictError(
                "A cash-only product, and every accessory, stays cash only until fiscalization is on.",
                error_code="PRODUCT_FACT_CHANGE_BLOCKED",
                details={"reason": "fiscalization_off"},
            )

    @staticmethod
    def _on_open_order(product_id: int, *, non_cash_only: bool) -> bool:
        """Is there a line of the product on an order that is not over (and, if asked, not paid in cash)?"""
        query = (
            db.session.query(OrderItem.id)
            .join(Order, Order.id == OrderItem.order_id)
            .filter(OrderItem.product_id == product_id, Order.status.in_(ACTIVE_ORDER_STATUSES))
        )
        if non_cash_only:
            # Mirrors `shared.payment_methods.is_cod_rail` negated: CASH is the only cash rail, so a NULL or unknown
            # rail is non-cash too.
            query = query.filter(or_(Order.payment_method.is_(None), Order.payment_method != PaymentMethod.CASH))
        return query.first() is not None

    @staticmethod
    def _contracts_holding(product_id: int, row_condition) -> list:
        """The contracts with a price row of the product meeting `row_condition`, as `{"id", "contract_number"}` in
        contract id order. Any row, whatever its `is_active` or the contract's status or dates: the mirror of the
        contract side's guard (`CorporateContractService.upsert_contract_prices`), which judges `cash_only` alone."""
        rows = (
            db.session.query(CorporateContract.id, CorporateContract.contract_number)
            .join(CorporateContractProductPrice, CorporateContractProductPrice.contract_id == CorporateContract.id)
            .filter(CorporateContractProductPrice.product_id == product_id, row_condition)
            .distinct()
            .order_by(CorporateContract.id)
            .all()
        )
        return [{"id": contract_id, "contract_number": number} for contract_id, number in rows]

    @staticmethod
    def _fact_change_blocker(product_id: int) -> Optional[FactChangeBlock]:
        """The first thing that stops a product's facts changing (PRODUCT_FACT_CHANGE_BLOCKED), in this order: a live
        or trial subscription; a contract's bank-transfer price; a contract line paid from its prepayment (owner
        default Q-B7, spec 2026-12-02 §5; the column defaults to true, so any product listed on a contract is held
        until prepayment is unticked there); an open non-cash order; a pending price change."""
        from business_app.services.price_change.schedule import PriceChangeService

        live = LIVE_SUBSCRIPTION_STATUSES | {SubscriptionStatus.TRIAL}
        on_subscription = (
            db.session.query(SubscriptionItem.id)
            .join(Subscription, Subscription.id == SubscriptionItem.subscription_id)
            .filter(SubscriptionItem.product_id == product_id, Subscription.status.in_(live))
            .first()
        )
        if on_subscription is not None:
            return FactChangeBlock("live_subscription")
        contract_reasons = (
            ("contract_bank_price", CorporateContractProductPrice.business_account_unit_price.isnot(None)),
            ("contract_prepayment_line", CorporateContractProductPrice.is_prepayment_eligible.is_(True)),
        )
        for reason, row_condition in contract_reasons:
            contracts = ProductService._contracts_holding(product_id, row_condition)
            if contracts:
                return FactChangeBlock(reason, {"contracts": contracts})
        if ProductService._on_open_order(product_id, non_cash_only=True):
            return FactChangeBlock("open_non_cash_order")
        if PriceChangeService().blocks_direct_price_edit(product_id):
            return FactChangeBlock("pending_price_change")
        return None

    @staticmethod
    def hold_product_facts(product_ids: Iterable[int]) -> Dict[int, Product]:
        """Hold these products' facts (`cash_only`, the category) for the rest of the transaction and re-read them:
        `{product id: Product}`, `{}` for no ids.

        The reader half of the fact pairing (lock audit L8): a write that judges a product by those facts (a contract
        price save's bank price and prepayment line, a subscription item write's `_ensure_subscribable`) takes this
        first, and a product save that changes them takes the row FOR NO KEY UPDATE before its `_fact_change_blocker`
        (`_check_product_facts`): whichever comes second waits and reads what the first committed, so a cash-only
        product never gains a bank price, a prepayment line or a live subscription.

        FOR SHARE conflicts with every FOR NO KEY UPDATE on the row, not only that save's: every `PRODUCT_ROW_LOCK`
        holder (`InventoryService.lock_product_rows`: the Delivered, the order edit, the trip open, the van-stock
        ledger, the try-out hand-over) queues it and is queued by it. It is compatible only with another FOR SHARE and
        with a foreign-key check (FOR KEY SHARE), so a price row's or an item's insert never waits on it. Its place
        in THE lock order: the block above `CashCollectionService.lock_order_rows`. One statement, ascending ids (two
        writers listing products in opposite orders cannot cross); `populate_existing`, so the facts read after the
        lock are the last committed ones. A no-op on SQLite."""
        ids = {product_id for product_id in product_ids if product_id}  # a missing id is its caller's refusal
        if not ids:
            return {}
        products = (
            Product.query.filter(Product.id.in_(ids))
            .order_by(Product.id)
            .with_for_update(read=True)
            .populate_existing()
            .all()
        )
        return {product.id: product for product in products}

    @staticmethod
    def save_product(data: Dict[str, Any], *, product: Optional[Product], actor_user_id) -> Product:
        """THE admin product save: create (`product` is None) and update, one method (spec 2026-11-18 §6.8).

        Resolves the category (`category_id`, else `category` as an id or a name), applies the form's fields, gives a
        new accessory its defaults (`cash_only`, no size, no try-out, stock 0; the form's own values still win and the
        guards then judge them), runs `check_product_save` on the end state, writes the fiscal profile and commits.
        Raises `ProductFieldError` for the form's long-standing refusals and the codes of `check_product_save`; the
        session is rolled back here, so the route need not (a `ConflictError` is rolled back by `handle_api_exception`).
        """
        try:
            return ProductService._save_product(data, product=product, actor_user_id=actor_user_id)
        except ProductFieldError:
            db.session.rollback()
            raise

    @staticmethod
    def _save_product(data: Dict[str, Any], *, product: Optional[Product], actor_user_id) -> Product:
        is_new = product is None
        facts = None
        if is_new:
            ProductService._require_create_fields(data)
        else:
            facts = ProductService.facts_before(product)
            ProductService._guard_update_payload(product, data)

        category = ProductService._resolve_product_category(data)
        if is_new and category is None:
            raise ProductFieldError({"missing_fields": ["category"]})

        if is_new:
            product = ProductService._new_product(data, category)
        stock_is_derived = False if is_new else _stock_is_derived(product, data)
        ProductService._apply_product_fields(product, data, is_new=is_new, stock_is_derived=stock_is_derived)
        if category is not None and (is_new or category.id != product.category_id):
            product.category = category
            product.category_id = category.id

        if not is_new and product.is_accessory and not facts.is_accessory and "is_tryout_eligible" not in data:
            # An accessory is never a try-out; a form that moves a product in and says nothing about it means off.
            product.is_tryout_eligible = False

        if "translations" in data and not is_new:
            product.set_translations(data["translations"])
        # check_product_save compares with the product's at-load snapshot, so the set_translations autoflush above
        # cannot hide a flip.
        ProductService.check_product_save(
            product,
            before=facts,
            fiscalization_enabled=data["fiscalization_enabled"] if "fiscalization_enabled" in data else None,
            requires_marking_codes=data["requires_marking_codes"] if "requires_marking_codes" in data else None,
        )

        if is_new:
            db.session.add(product)
            db.session.flush()
        if any(key in data for key in _FISCAL_PAYLOAD_KEYS):
            from business_app.services.product_fiscal_service import ProductFiscalService

            ProductFiscalService().update_product_fiscal_profile(product, data, actor_user_id=actor_user_id)
        if not is_new:
            product.updated_at = datetime.now(UTC)
        db.session.commit()

        if is_new and "translations" in data:
            product.set_translations(data["translations"])
            db.session.commit()
        clear_cached_product_lists()
        return product

    @staticmethod
    def _require_create_fields(data: Dict[str, Any]) -> None:
        missing = [field for field in ["name"] if not data.get(field)]
        if missing:
            raise ProductFieldError({"missing_fields": missing})
        if not (data.get("price") or data.get("base_price")):
            raise ProductFieldError({"missing_fields": ["price"]})
        if not (data.get("category_id") or data.get("category")):
            raise ProductFieldError({"missing_fields": ["category"]})

    @staticmethod
    def _guard_update_payload(product: Product, data: Dict[str, Any]) -> None:
        """The two refusals an update makes before it touches a field: a price held by a pending price change
        (spec 2026-11-16 §5.2) and a hand-typed stock for a product whose stock is the marking-code pool."""
        from business_app.services.price_change.schedule import (
            PRICE_LOCKED_MESSAGE,
            PRODUCT_PRICE_LOCKED_BY_PRICE_CHANGE,
            PriceChangeService,
            price_fields_changed,
        )
        from business_app.services.product_fiscal_service import ProductFiscalService

        # The modal echoes `price` on every save, so only an ACTUAL change is refused.
        if price_fields_changed(product, data) and PriceChangeService().blocks_direct_price_edit(product.id):
            raise ProductFieldError({"price": PRICE_LOCKED_MESSAGE}, error_code=PRODUCT_PRICE_LOCKED_BY_PRICE_CHANGE)
        # Only an ACTUAL change is refused: the modal echoes the published value (the pool count), and the stored
        # column is tolerated too, because it is never written for a derived product anyway.
        # An accessory's number is the ledger's: the echoed value passes, a changed one is refused.
        if "stock_quantity" in data and data["stock_quantity"] not in (
            product.stock_quantity,
            product.stock_quantity or 0,
        ):
            refuse_van_stock_write(product, "stock_quantity")
        if _stock_is_derived(product, data) and "stock_quantity" in data:
            unchanged_values = (ProductFiscalService.published_stock_quantity(product), product.stock_quantity)
            if data["stock_quantity"] not in unchanged_values:
                raise ProductFieldError(ProductFiscalService.STOCK_DERIVED_MESSAGE)

    @staticmethod
    def _resolve_product_category(data: Dict[str, Any]) -> Optional[ProductCategory]:
        """The category a form names: `category_id`, else `category` (an id, a digit string or a name). None when it
        names none, or (an update) a name that matches nothing, which keeps the product where it is."""
        if data.get("category_id") not in (None, ""):
            category = db.session.get(ProductCategory, data["category_id"])
            if category is None:
                raise ProductFieldError({"category_id": "Category not found"})
            return category
        raw = data.get("category")
        if raw in (None, ""):
            return None
        if isinstance(raw, int) or (isinstance(raw, str) and raw.strip().isdigit()):
            category = db.session.get(ProductCategory, int(raw))
            if category is not None:
                return category
        if isinstance(raw, str):
            return ProductCategory.query.filter(func.lower(ProductCategory.name) == raw.strip().lower()).first()
        return None

    @staticmethod
    def _new_product(data: Dict[str, Any], category: ProductCategory) -> Product:
        """A product with every create default; the form's values are applied over it by `_apply_product_fields`."""
        accessory = category.kind == ProductCategoryKind.ACCESSORY.value
        return Product(
            name=data["name"],
            base_price=data.get("price") or data.get("base_price"),
            category=category,
            category_id=category.id,
            volume_unit="L",
            weight_unit="kg",
            is_active=True,
            is_featured=False,
            requires_prescription=False,
            track_inventory=True,
            # An accessory is sold for cash, has no bottle size, no try-out and no stock but the van-stock ledger's.
            is_tryout_eligible=not accessory,
            cash_only=accessory,
            suggest_at_checkout=False,
            in_sales_stock_check=False,
            tracks_returnable_bottles=False,
            returnable_bottles_per_unit=Decimal("0.00"),
            counted_on_bottle_trip=False,
            stock_quantity=0,
            min_stock_level=0,
            max_stock_level=get_setting("PRODUCT_DEFAULT_MAX_STOCK_LEVEL"),
            min_order_quantity=1,
            images=[],
            nutrition_facts={},
            expire_days=None,
            size=None if accessory else ProductService._size_from_name(data["name"]),
        )

    @staticmethod
    def _size_from_name(name: str):
        """A water product's default size when the form sends none: read off the name, else 18.9 L."""
        from business_app.models.product import ProductSizeEnum

        lowered = name.lower()
        if "19" in lowered or "19л" in lowered:
            return ProductSizeEnum.SIZE_19L
        if "10" in lowered or "10л" in lowered:
            return ProductSizeEnum.SIZE_10L
        if "5" in lowered or "5л" in lowered:
            return ProductSizeEnum.SIZE_5L
        return ProductSizeEnum.SIZE_19L

    @staticmethod
    def _apply_product_fields(product: Product, data: Dict[str, Any], *, is_new: bool, stock_is_derived: bool) -> None:
        """Copy the form's keys onto the product (create and update share every rule but the three marked)."""
        from business_app.models.product import ProductSizeEnum

        if "name" in data:
            product.name = data["name"]
        # The form sends `price`; the column is `base_price`.
        if is_new:
            product.base_price = data.get("price") or data.get("base_price")
        elif "price" in data:
            product.base_price = data["price"]
        elif "base_price" in data:
            product.base_price = data["base_price"]
        for key in _PLAIN_PRODUCT_FIELDS:
            if key in data:
                setattr(product, key, data[key])

        if "size" in data:
            size = data["size"]
            if size in (None, "") and is_new:
                pass  # a new product keeps the size its name or category gave it
            elif isinstance(size, str):
                try:
                    product.size = ProductSizeEnum(size)
                except ValueError:
                    if is_new:
                        raise ProductFieldError({"size": f"Size must be one of: {[e.value for e in ProductSizeEnum]}"})
                    # An update keeps the existing size for an unknown one.
            else:
                product.size = size

        # The form sends `status` ('active'/'inactive'); an API client sends `is_active`.
        if "status" in data:
            product.is_active = data["status"] in ["active", True, "true", 1]
        elif "is_active" in data:
            product.is_active = data["is_active"]

        # bool() because the edit modal echoes the listing row back and older payloads may carry 0/1 or null.
        if "in_sales_stock_check" in data:
            product.in_sales_stock_check = bool(data["in_sales_stock_check"])
        if "counted_on_bottle_trip" in data:
            product.counted_on_bottle_trip = bool(data["counted_on_bottle_trip"])
        # Resolved as a PAIR even when only one key was sent: clearing the flag has to zero the number with it, and
        # raising the number on a product whose flag is off must not quietly re-arm the bottle cascade.
        if "tracks_returnable_bottles" in data or "returnable_bottles_per_unit" in data:
            try:
                product.tracks_returnable_bottles, product.returnable_bottles_per_unit = (
                    resolve_returnable_bottle_config(
                        data,
                        current_tracks=product.tracks_returnable_bottles,
                        current_per_unit=product.returnable_bottles_per_unit,
                    )
                )
            except ValueError as exc:
                raise ProductFieldError({"returnable_bottles_per_unit": str(exc)})
        # The marking-code pool owns the column for a derived product; this save never writes it.
        if "stock_quantity" in data and not stock_is_derived:
            product.stock_quantity = data["stock_quantity"]
        # An explicit number under 1 is refused on create as on update (spec 2026-12-02 §7); a blank field on create
        # gives 1, on update it is refused.
        if "min_order_quantity" in data and data["min_order_quantity"] is not None:
            raw_min = data["min_order_quantity"]
            min_qty = 1 if (is_new and raw_min == "") else int(raw_min or 0)
            if min_qty < 1:
                raise ProductFieldError({"min_order_quantity": "Must be at least 1"})
            product.min_order_quantity = min_qty

    @log_service_call(operation_type="product_query", track_performance=True)
    @log_database_query(query_type="SELECT", entity_type="product")
    def get_products_with_filters(
        self,
        page: int = 1,
        per_page: int = 20,
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        sort_by: str = "name",
        sort_order: str = "asc",
        is_featured: Optional[bool] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        in_stock_only: bool = False,
        current_user: Optional[User] = None,
        language: str = "uz",
    ) -> Tuple[List[Product], dict]:
        """
        Get products with advanced filtering and pagination

        Args:
            page: Page number (1-indexed)
            per_page: Items per page
            category_id: Filter by category
            search: Search term (name, description, SKU)
            sort_by: Field to sort by (name, price, rating, popularity)
            sort_order: Sort direction (asc, desc)
            is_featured: Filter featured products
            min_price: Minimum price filter
            max_price: Maximum price filter
            in_stock_only: Only show in-stock products
            current_user: User for personalized pricing
            language: Language for translations

        Returns:
            Tuple of (products list, pagination metadata)

        Raises:
            ValidationError: If filter parameters are invalid
        """
        # Validate pagination
        per_page = min(per_page, self.max_per_page)
        if page < 1:
            raise ValidationError("Page number must be >= 1")
        if per_page < 1:
            raise ValidationError("Per page must be >= 1")

        # Build base query
        query = Product.query.options(selectinload(Product.category)).filter_by(is_active=True)

        # Apply filters
        if category_id:
            query = query.filter_by(category_id=category_id)

        if search:
            search_term = f"%{search.strip()}%"
            query = query.filter(self._build_search_expression().ilike(search_term))

        if is_featured is not None:
            query = query.filter_by(is_featured=is_featured)

        if min_price is not None:
            query = query.filter(Product.base_price >= min_price)

        if max_price is not None:
            query = query.filter(Product.base_price <= max_price)

        if in_stock_only:
            # The one rule (`stock_status_clause`). A marking-code product keeps its exemption (its stock is the code
            # pool, which gates only orders that draw a code, so it stays findable for a cash shopper at an empty
            # pool): `stock_status` does not cover that, it is the customer-surface override of
            # `is_product_in_stock`, spelled with the owner's own SQL twin (`marking_codes_owned_clause`).
            query = query.filter(or_(~stock_status_clause("out_of_stock"), marking_codes_owned_clause()))

        # Apply sorting
        order_field = self._get_sort_field(sort_by)
        if sort_order == "desc":
            order_field = order_field.desc()

        query = query.order_by(order_field)

        # Execute paginated query
        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        # Track analytics if search was performed
        if search:
            self._track_search_analytics(search, len(pagination.items), current_user)

        # Prepare metadata
        filters_applied = {
            "category_id": category_id,
            "search": search,
            "is_featured": is_featured,
            "min_price": min_price,
            "max_price": max_price,
            "in_stock_only": in_stock_only,
            "sort_by": sort_by,
            "sort_order": sort_order,
        }

        metadata = {
            "filters": {k: v for k, v in filters_applied.items() if v is not None},
            "total_results": pagination.total,
        }

        return pagination.items, pagination.total, page, per_page, metadata

    @log_service_call(operation_type="product_fetch", track_performance=True)
    def get_product_by_id(
        self, product_id: int, current_user_id: Optional[int] = None, language: str = "uz"
    ) -> Product:
        """
        Get product by ID with user-specific pricing

        Args:
            product_id: Product ID
            current_user: User for personalized pricing
            language: Language for translations

        Returns:
            Product object

        Raises:
            NotFoundError: If product not found
        """
        product = Product.query.options(selectinload(Product.category)).filter_by(id=product_id, is_active=True).first()

        if not product:
            raise NotFoundError(f"Product with ID {product_id} not found")

        # Track product view
        self._track_product_view(product_id, current_user_id)

        return product

    @log_service_call(operation_type="pricing", track_performance=True)
    def calculate_product_price(
        self, product_id: int, quantity: int = 1, user: Optional[User] = None, promo_code: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Calculate product price with all applicable discounts

        Args:
            product_id: Product ID
            quantity: Order quantity
            user: User for personalized pricing
            promo_code: Promotional code

        Returns:
            Dictionary with pricing breakdown

        Raises:
            NotFoundError: If product not found
            ValidationError: If quantity is invalid
        """
        if quantity < 1:
            raise ValidationError("Quantity must be >= 1")

        product = Product.query.filter_by(id=product_id, is_active=True).first()
        if not product:
            raise NotFoundError(f"Product with ID {product_id} not found")

        # Base price
        base_price = float(product.base_price)
        discount_price = float(product.discount_price) if product.discount_price else None

        # Start from what an order is charged for one unit (the discount price when one is set)
        unit_price = float(product.catalogue_unit_price)

        # Apply price rules (volume discounts, customer type discounts, etc.)
        price_rule_discount = self._calculate_price_rule_discount(product, quantity, user)

        # Apply promotional code discount
        promo_discount = 0.0
        if promo_code:
            promo_discount = self._calculate_promo_discount(product, quantity, promo_code, user)

        # Calculate final prices
        total_discount = price_rule_discount + promo_discount
        final_unit_price = max(unit_price - total_discount, 0)
        subtotal = final_unit_price * quantity

        return {
            "product_id": product_id,
            "quantity": quantity,
            "base_price": base_price,
            "discount_price": discount_price,
            "price_rule_discount": price_rule_discount,
            "promo_discount": promo_discount,
            "total_discount": total_discount,
            "unit_price": final_unit_price,
            "subtotal": subtotal,
            "savings": (base_price - final_unit_price) * quantity,
        }

    @log_service_call(operation_type="category_query", track_performance=True)
    def get_categories(self, include_inactive: bool = False, language: str = "uz") -> List[ProductCategory]:
        """
        Get all product categories

        Args:
            include_inactive: Include inactive categories
            language: Language for translations

        Returns:
            List of ProductCategory objects
        """
        query = ProductCategory.query

        if not include_inactive:
            query = query.filter_by(is_active=True)

        categories = query.order_by(ProductCategory.sort_order, ProductCategory.name).all()

        return categories

    @log_service_call(operation_type="category_query", track_performance=True)
    def get_customer_categories(self) -> List[Tuple[ProductCategory, bool]]:
        """The active categories a customer browses, in display order, each with whether it holds at least one active
        product: one statement, an EXISTS per row (never a query per category). `GET /api/v1/products/categories`
        publishes it as `has_active_products`; the customer bot shows an accessory category only when it is True."""
        has_active_products = (
            exists()
            .where(Product.category_id == ProductCategory.id, Product.is_active.is_(True))
            .label("has_active_products")
        )
        rows = (
            db.session.query(ProductCategory, has_active_products)
            .filter(ProductCategory.is_active.is_(True))
            .order_by(ProductCategory.sort_order, ProductCategory.name)
            .all()
        )
        return [(category, bool(has_active)) for category, has_active in rows]

    @log_service_call(operation_type="category_fetch", track_performance=True)
    def get_category_by_id(
        self, category_id: int, language: str = "uz", include_inactive: bool = False
    ) -> ProductCategory:
        """
        Get category by ID

        Args:
            category_id: Category ID
            language: Language for translations
            include_inactive: Include inactive categories

        Returns:
            ProductCategory object

        Raises:
            NotFoundError: If category not found
        """
        query = ProductCategory.query.filter_by(id=category_id)

        if not include_inactive:
            query = query.filter_by(is_active=True)

        category = query.first()

        if not category:
            raise NotFoundError(f"Category with ID {category_id} not found")

        return category

    @staticmethod
    def category_kind_locked(category: ProductCategory) -> bool:
        """Is this category's kind fixed (spec 2026-11-18 §6.8)? Yes once it holds ANY product, active or not, because
        every product in it derives `is_accessory` from it; an unsaved category holds none. `apply_category_kind`
        refuses on it, and the admin category row publishes it (`kind_locked`), so the page never counts for itself."""
        if category.id is None:
            return False
        return db.session.query(Product.query.filter(Product.category_id == category.id).exists()).scalar()

    @staticmethod
    def apply_category_kind(category: ProductCategory, kind: str) -> None:
        """Set what a category sells (spec 2026-11-18 §6.8): a known kind, and fixed once the category holds products,
        because every product in it derives `is_accessory` (and with it its stock, rails and subscriptions) from it.
        Raises 400 for an unknown kind and 409 PRODUCT_CATEGORY_KIND_LOCKED for a change on a category with products."""
        if kind not in {k.value for k in ProductCategoryKind}:
            raise ValidationError(
                f"Category kind must be one of: {sorted(k.value for k in ProductCategoryKind)}",
                details={"kind": kind},
            )
        current = category.kind or ProductCategoryKind.WATER.value
        if kind == current:
            category.kind = kind
            return
        if ProductService.category_kind_locked(category):
            raise ConflictError(
                "A category's kind cannot change once it holds products.",
                error_code="PRODUCT_CATEGORY_KIND_LOCKED",
                details={"kind": current},
            )
        category.kind = kind

    @log_service_call(operation_type="create_category", track_performance=True)
    def create_category(
        self,
        name: str,
        description: str = None,
        icon_url: str = None,
        sort_order: int = 0,
        is_active: bool = True,
        kind: str = ProductCategoryKind.WATER.value,
    ) -> ProductCategory:
        """
        Create a new product category

        Args:
            name: Category name
            description: Category description
            icon_url: URL to category icon
            sort_order: Sort order for display
            is_active: Whether category is active
            kind: What it sells (`ProductCategoryKind`: water or accessory)

        Returns:
            Created ProductCategory object

        Raises:
            ValidationError: If validation fails
        """
        from business_app.utils.exceptions import ConflictError

        if not name or len(name.strip()) == 0:
            raise ValidationError("Category name is required")

        # Check if category with same name already exists
        existing = ProductCategory.query.filter_by(name=name.strip()).first()
        if existing:
            raise ConflictError(f"Category with name '{name}' already exists")

        category = ProductCategory(
            name=name.strip(), description=description, icon_url=icon_url, sort_order=sort_order, is_active=is_active
        )
        ProductService.apply_category_kind(category, kind)

        db.session.add(category)
        db.session.commit()

        logger.info(f"Created category: {category.name} (ID: {category.id})")

        return category

    @log_service_call(operation_type="update_category", track_performance=True)
    def update_category(
        self,
        category_id: int,
        name: str = None,
        description: str = None,
        icon_url: str = None,
        sort_order: int = None,
        is_active: bool = None,
        kind: str = None,
    ) -> ProductCategory:
        """
        Update a product category

        Args:
            category_id: Category ID
            name: New category name
            description: New category description
            icon_url: New icon URL
            sort_order: New sort order
            is_active: New active status

        Returns:
            Updated ProductCategory object

        Raises:
            NotFoundError: If category not found
            ValidationError: If validation fails
        """
        from business_app.utils.exceptions import ConflictError

        category = self.get_category_by_id(category_id, include_inactive=True)

        if name is not None:
            name = name.strip()
            if len(name) == 0:
                raise ValidationError("Category name cannot be empty")

            # Check if another category with same name exists
            existing = ProductCategory.query.filter(
                ProductCategory.name == name, ProductCategory.id != category_id
            ).first()
            if existing:
                raise ConflictError(f"Category with name '{name}' already exists")

            category.name = name

        if description is not None:
            category.description = description

        if icon_url is not None:
            category.icon_url = icon_url

        if sort_order is not None:
            category.sort_order = sort_order

        if is_active is not None:
            category.is_active = is_active

        if kind is not None:
            ProductService.apply_category_kind(category, kind)

        db.session.commit()

        logger.info(f"Updated category: {category.name} (ID: {category.id})")

        return category

    @log_service_call(operation_type="delete_category", track_performance=True)
    def delete_category(self, category_id: int) -> bool:
        """
        Delete a product category (soft delete by setting is_active=False)

        Args:
            category_id: Category ID

        Returns:
            True if successful

        Raises:
            NotFoundError: If category not found
            ValidationError: If category has products
        """
        category = self.get_category_by_id(category_id, include_inactive=True)

        # Check if category has products
        product_count = Product.query.filter_by(category_id=category_id).count()
        if product_count > 0:
            raise ValidationError(
                f"Cannot delete category with {product_count} products. "
                "Please reassign or delete the products first."
            )

        # Soft delete
        category.is_active = False
        db.session.commit()

        logger.info(f"Deleted category: {category.name} (ID: {category.id})")

        return True

    @log_service_call(operation_type="search_suggestions", track_performance=True)
    def get_search_suggestions(self, query: str, limit: int = 10, language: str = "uz") -> List[Dict[str, Any]]:
        """
        Get search suggestions/autocomplete for products

        Args:
            query: Search query
            limit: Maximum suggestions to return
            language: Language for translations

        Returns:
            List of product suggestions
        """
        if not query or len(query) < 2:
            return []

        search_term = f"%{query.strip()}%"

        products = (
            Product.query.filter(
                Product.is_active == True, or_(Product.name.ilike(search_term), Product.sku.ilike(search_term))
            )
            .order_by(Product.is_featured.desc(), Product.name)
            .limit(limit)
            .all()
        )

        suggestions = []
        for product in products:
            suggestions.append(
                {
                    "id": product.id,
                    "name": product.get_translated("name", language),
                    "sku": product.sku,
                    "price": float(product.catalogue_unit_price),
                    "image": product.images[0] if product.images else None,
                }
            )

        return suggestions

    @log_service_call(operation_type="featured_products", track_performance=True)
    def get_featured_products(self, limit: int = 10, language: str = "uz") -> List[Product]:
        """
        Get featured products

        Args:
            limit: Maximum products to return
            language: Language for translations

        Returns:
            List of featured Product objects
        """
        products = (
            Product.query.filter_by(is_active=True, is_featured=True)
            .order_by(Product.created_at.desc())
            .limit(limit)
            .all()
        )

        return products

    @log_service_call(operation_type="popular_products", track_performance=True)
    def get_popular_products(
        self, period_days: int = 30, limit: int = 10, language: str = "uz"
    ) -> List[Dict[str, Any]]:
        """
        Get popular products based on sales

        Args:
            period_days: Period to analyze (days)
            limit: Maximum products to return
            language: Language for translations

        Returns:
            List of popular products with sales data
        """
        start_date = datetime.now(UTC) - timedelta(days=period_days)

        # Query top-selling products
        popular = (
            db.session.query(
                OrderItem.product_id,
                func.sum(OrderItem.quantity).label("total_quantity"),
                func.count(OrderItem.id).label("order_count"),
                func.sum(OrderItem.total_price).label("total_revenue"),
            )
            .join(Order)
            .filter(Order.created_at >= start_date, Order.status.in_(["confirmed", "delivered"]))
            .group_by(OrderItem.product_id)
            .order_by(desc("total_quantity"))
            .limit(limit)
            .all()
        )

        results = []
        for item in popular:
            product = Product.query.get(item.product_id)
            if product and product.is_active:
                results.append(
                    {
                        "product": product,
                        "total_sold": item.total_quantity,
                        "order_count": item.order_count,
                        "revenue": float(item.total_revenue),
                    }
                )

        return results

    # Private helper methods

    def _get_sort_field(self, sort_by: str):
        """Get SQLAlchemy field for sorting"""
        sort_fields = {
            "name": Product.name,
            "price": Product.base_price,
            "rating": Product.id,  # Will be average_rating when review system is integrated
            "popularity": Product.id,  # Will be total_sold when integrated
            "created": Product.created_at,
        }
        return sort_fields.get(sort_by, Product.name)

    def _build_search_expression(self):
        """Build a normalized search expression compatible with PostgreSQL and SQLite."""
        return func.trim(
            func.coalesce(Product.name, "")
            + literal(" ")
            + func.coalesce(Product.description, "")
            + literal(" ")
            + func.coalesce(Product.sku, "")
        )

    def _calculate_price_rule_discount(self, product: Product, quantity: int, user: Optional[User]) -> float:
        """Calculate discount from price rules"""
        # Query applicable price rules
        query = PriceRule.query.filter_by(product_id=product.id, is_active=True)

        # Filter by validity dates
        now = datetime.now(UTC)
        query = query.filter(
            or_(PriceRule.valid_from == None, PriceRule.valid_from <= now),
            or_(PriceRule.valid_until == None, PriceRule.valid_until >= now),
        )

        # Filter by quantity
        query = query.filter(
            PriceRule.min_quantity <= quantity, or_(PriceRule.max_quantity == None, PriceRule.max_quantity >= quantity)
        )

        # Filter by customer type if user provided
        if user:
            customer_type = "vip" if getattr(user, "is_premium", False) else "regular"
            query = query.filter(or_(PriceRule.customer_type == None, PriceRule.customer_type == customer_type))

        # Get best discount
        price_rules = query.all()
        best_discount = 0.0

        for rule in price_rules:
            discount_value = float(rule.discount_value)

            if rule.discount_type == "percentage":
                discount = float(product.base_price) * (discount_value / 100)
            else:  # fixed
                discount = discount_value

            best_discount = max(best_discount, discount)

        return best_discount

    def _calculate_promo_discount(
        self, product: Product, quantity: int, promo_code: str, user: Optional[User]
    ) -> float:
        """Calculate discount from promotional code"""
        # This will integrate with promotional campaign system
        # For now, return 0 - will be implemented when needed
        return 0.0

    def _track_product_view(self, product_id: int, user_id: Optional[int]) -> None:
        """Track product view for analytics"""
        try:
            from business_app.utils.service_factory import get_analytics_service

            analytics = get_analytics_service()

            analytics.track_product_view(product_id=product_id, user_id=user_id)
        except Exception as e:
            logger.warning(f"Failed to track product view: {e}")

    def _track_search_analytics(self, search_term: str, results_count: int, user: Optional[User]) -> None:
        """Track search for analytics"""
        try:
            from business_app.utils.service_factory import get_analytics_service

            analytics = get_analytics_service()

            analytics.track_search(
                search_term=search_term, results_count=results_count, user_id=user.id if user else None
            )
        except Exception as e:
            logger.warning(f"Failed to track search analytics: {e}")


# Singleton instance
_product_service = None


def get_product_service() -> ProductService:
    """Get or create ProductService singleton instance"""
    global _product_service
    if _product_service is None:
        _product_service = ProductService()
    return _product_service


# Export
__all__ = ["ProductService", "get_product_service"]
