"""Who owns a product's `stock_quantity` (spec 2026-11-18 §6.22): the one answer every writer asks.

An accessory's number is a projection the van-stock ledger writes (`StockLedger`); a marking-code product's is the
available-code pool; any other product's is typed by hand. A writer that is not the owner leaves the number alone.
"""

from typing import Dict, Iterable, Literal, Optional, Tuple

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.sql.elements import ColumnElement

from business_app.models.order import Order, OrderItem
from business_app.models.product import Product, ProductFiscalProfile, ProductMarkingCode
from business_app.models.van_stock import StockHolding, StockTransfer, StockTransferLine
from business_app.utils.exceptions import ConflictError
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from shared.enums import MarkingCodeStatus, StockTransferStatus

StockOwner = Literal["van_stock", "marking_codes", "manual"]
StockStatus = Literal["not_tracked", "out_of_stock", "low_stock", "in_stock"]


def stock_owner(product: Product) -> StockOwner:
    """Van stock wins: an accessory is never a marking-code product, whatever its fiscal profile says."""
    if product.is_accessory:
        return "van_stock"
    if product.requires_marking_codes:
        return "marking_codes"
    return "manual"


def is_van_stock_owned(product: Product) -> bool:
    return stock_owner(product) == "van_stock"


def accessory_needs(lines: Iterable[Tuple[Optional[Product], int]]) -> Dict[int, int]:
    """`{product id: units}` of the accessories among `lines` (`[(product, quantity)]`), a product on two lines summed:
    what an order needs from a van. Water lines and lines without a product are left out."""
    needs: Dict[int, int] = {}
    for product, quantity in lines:
        if product is not None and is_van_stock_owned(product):
            needs[product.id] = needs.get(product.id, 0) + int(quantity)
    return needs


def holds_accessory(lines: Iterable[Tuple[Optional[Product], int]]) -> bool:
    """Whether `lines` carry at least one accessory unit: a stop `VanStockService.stops_under_way` counts once it is
    On the way or Arrived, and whose move there takes the crew's lock (`assert_driver_can_progress_delivery`)."""
    return any(units > 0 for units in accessory_needs(lines).values())


def refuse_van_stock_write(product: Product, what: str) -> None:
    """Raise 409 PRODUCT_STOCK_MANAGED_BY_VAN_STOCK when `product` is an accessory.

    The one refusal every admin writer shares (product PUT, stock PUT, bulk, adjust, marking codes, `track_inventory`
    off); `what` names the attempted write in `details.attempted`.
    """
    if is_van_stock_owned(product):
        raise ConflictError(
            "An accessory's stock is managed on the Van stock page; record a receipt, a load or a count there.",
            error_code="PRODUCT_STOCK_MANAGED_BY_VAN_STOCK",
            details={"attempted": what, "product_id": product.id},
        )


def customer_stock_quantity(product: Product) -> Optional[int]:
    """The stock number a customer surface publishes, the cap of its quantity stepper; None when stock caps nothing.

    An accessory's is what is left to sell (`VanStockService.sellable`, spec 2026-11-18 §6.20), never below 0 (an
    over-promised product is simply out); its stored projection still counts the units on open orders. A marking-code
    product's stock is the code pool, which constrains only orders that will draw a code: the customer surfaces do not
    know the rail, so they are told the stock does not cap the purchase, and create_order applies the rail-aware gate.
    An untracked product's caps nothing either.
    """
    owner = stock_owner(product)
    if owner == "van_stock":
        from business_app.services.van_stock_service import VanStockService

        return max(0, VanStockService.sellable(product.id))
    if owner == "marking_codes" or not product.track_inventory:
        return None
    return product.stock_quantity


# --- Low or out (spec 2026-11-18 §6.22): the one rule every reader asks ----------------------------------------------


def available_stock(product: Product, *, pool: Optional[int] = None) -> Optional[int]:
    """The number `stock_status` judges, per owner (spec 2026-12-02 §11, B17): an accessory's is what can still be sold
    (`VanStockService.sellable`, below 0 when over-promised); a marking-code product's is its live pool of AVAILABLE
    codes (`ProductFiscalService.published_stock_quantity`, or `pool` when the caller already counted it), never the
    stored column, a projection that goes stale between marking-code events; a tracked manual product's is its
    `stock_quantity`; an untracked manual product has none (None)."""
    owner = stock_owner(product)
    if owner == "van_stock":
        from business_app.services.van_stock_service import VanStockService

        return VanStockService.sellable(product.id)
    if owner == "marking_codes":
        if pool is not None:
            return pool
        from business_app.services.product_fiscal_service import ProductFiscalService

        return ProductFiscalService.published_stock_quantity(product)
    if not product.track_inventory:
        return None
    return product.stock_quantity or 0


def stock_status(product: Product, *, available: Optional[int] = None) -> StockStatus:
    """The one answer to "is it low, or out of stock?".

    A product that is not an accessory with `track_inventory` off is `not_tracked` (asked before any number is read);
    otherwise its `available_stock` (or `available`, when the caller already read it) is out at 0 (or below), low up
    to and including "Alert at" (`min_stock_level`), else in stock. An accessory is always tracked. Out wins over low.
    """
    if not is_van_stock_owned(product) and not product.track_inventory:
        return "not_tracked"
    if available is None:
        available = available_stock(product)
    if available <= 0:
        return "out_of_stock"
    if available <= (product.min_stock_level or 0):
        return "low_stock"
    return "in_stock"


def marking_codes_owned_clause() -> ColumnElement:
    """SQL twin of `stock_owner(product) == "marking_codes"`: not an accessory, and a fiscal profile that requires
    marking codes."""
    requires_codes = (
        select(ProductFiscalProfile.id)
        .where(ProductFiscalProfile.product_id == Product.id, ProductFiscalProfile.requires_marking_codes.is_(True))
        .correlate(Product)
        .exists()
    )
    return and_(~Product.is_accessory, requires_codes)


def _pool_sql() -> ColumnElement:
    """The live pool of `Product.id` as a correlated expression: its AVAILABLE marking codes."""
    return (
        select(func.count(ProductMarkingCode.id))
        .where(ProductMarkingCode.product_id == Product.id, ProductMarkingCode.status == MarkingCodeStatus.AVAILABLE)
        .correlate(Product)
        .scalar_subquery()
    )


def _sellable_sql() -> ColumnElement:
    """`VanStockService.sellable` for `Product.id` as a correlated expression: every holding + pending transfer lines
    - units on open orders (units in open cases are not available)."""
    held = (
        select(func.coalesce(func.sum(StockHolding.quantity), 0))
        .where(StockHolding.product_id == Product.id)
        .correlate(Product)
        .scalar_subquery()
    )
    in_transit = (
        select(func.coalesce(func.sum(StockTransferLine.sent), 0))
        .join(StockTransfer, StockTransfer.id == StockTransferLine.transfer_id)
        .where(StockTransferLine.product_id == Product.id, StockTransfer.status == StockTransferStatus.PENDING.value)
        .correlate(Product)
        .scalar_subquery()
    )
    promised = (
        select(func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.product_id == Product.id, Order.status.in_(ACTIVE_ORDER_STATUSES))
        .correlate(Product)
        .scalar_subquery()
    )
    return held + in_transit - promised


def stock_status_clause(status: StockStatus) -> ColumnElement:
    """SQL twin of `stock_status`: a filter selecting the products whose status is `status`."""
    accessory = Product.is_accessory
    available = case(
        (accessory, _sellable_sql()),
        (marking_codes_owned_clause(), _pool_sql()),
        else_=func.coalesce(Product.stock_quantity, 0),
    )
    alert = func.coalesce(Product.min_stock_level, 0)
    tracked = or_(accessory, Product.track_inventory.is_(True))
    if status == "not_tracked":
        return ~tracked
    if status == "out_of_stock":
        return and_(tracked, available <= 0)
    if status == "low_stock":
        return and_(tracked, available > 0, available <= alert)
    if status == "in_stock":
        return and_(tracked, available > alert)
    raise ValueError(f"Unknown stock status {status!r}")
