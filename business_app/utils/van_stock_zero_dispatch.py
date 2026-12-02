"""The one publisher of `van_stock.alert_sellable_zero` (spec 2026-11-18 §6.21: Slack at once when an accessory's
availability reaches 0, once per product per Tashkent day).

Availability (`VanStockService.sellable`) = warehouse + every van + in transit - units on open orders. A commit can
lower it in two ways only, and this module watches both, whatever route wrote them (the customer bot and web
checkout, the operator's phone order, the admin create, the sales agent's visit order, the admin order edit, a
write-off, a short count's or a short transfer's `to_case`, a case decision's correction):

- **Units promised**: an `OrderItem` of an accessory inserted, its quantity raised (or moved to an accessory), and an
  order moved back into `ACTIVE_ORDER_STATUSES` (a Returned order back to pending, spec §6.20) with accessory lines.
- **Units leaving what is held**: a `StockMovement` from a place that counts (warehouse, a van, in transit) to one that
  does not (a case, written off, outside). Every other movement keeps availability: a load, a return, a transfer's
  send or answer move units between places that count, a receipt or a found adds, and a delivery takes units off a
  van as the order leaves the open statuses.

- The detector. One `before_flush` listener collects the accessory product ids of those writes into the session's
  transaction (`session.info[PENDING_KEY]`, a set). It reads attribute history only; whether a product is an
  accessory is read from the rows already loaded (the product and its category), and only a product neither of
  which is loaded costs one `SELECT` for that flush. A water order flags nothing. A failure inside it is logged,
  never raised into the write: that flush flags nothing (the daily digest still lists the product).
- The drain. One `after_commit` listener publishes one `alert_sellable_zero(product_id)` per flagged product, through
  `VanStockAlerts.sellable_zero`, which logs and never raises. The task judges availability and the day's Redis key
  itself, so a publish for a product still available posts nothing. A rollback drops the set; a SAVEPOINT release or
  rollback is not the transaction. It runs no SQL. Modelled on `category_cache_dispatch` and `indexnow_dispatch`.

Eager mode. When the Celery app current at the commit runs tasks eagerly (`DevelopmentConfig`), a publish would run
the task inline, inside the after-commit hook, which cannot run SQL. Such a commit publishes nothing and logs; the
digest lists the product. This module never imports `business_app.tasks.celery_app` (see `eta_recompute_dispatch`).
"""

import logging
from typing import Iterable, Optional, Set

from celery import current_app as current_celery_app
from sqlalchemy import event, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm.base import NO_VALUE
from sqlalchemy.orm.util import identity_key

from business_app.models.order import Order, OrderItem
from business_app.models.product import Product, ProductCategory
from business_app.models.van_stock import StockMovement
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES, _coerce_order_status
from shared.enums import StockPlace

logger = logging.getLogger(__name__)

# The session.info key of a transaction that lowered an accessory's availability: the set of those product ids.
PENDING_KEY = "pending_van_stock_zero_checks"

# Guard so repeated create_app() calls (tests) don't stack duplicate listeners.
_REGISTERED = False

# Where units count toward availability (`StockBalances.on_hand`), and where units leaving them are no longer sold.
_COUNTED_PLACES = frozenset({StockPlace.WAREHOUSE.value, StockPlace.VEHICLE.value, StockPlace.TRANSIT.value})
_UNSOLD_PLACES = frozenset({StockPlace.CASE.value, StockPlace.WRITTEN_OFF.value, StockPlace.OUTSIDE.value})


def lowers_availability(movement: StockMovement) -> bool:
    """A movement takes units out of what is held toward a place they are never sold from."""
    return movement.from_place in _COUNTED_PLACES and movement.to_place in _UNSOLD_PLACES


def _loaded(instance, key):
    """An attribute's value as loaded, or NO_VALUE: reading it never runs SQL."""
    return sa_inspect(instance).attrs[key].loaded_value


def _item_product_id(item: OrderItem) -> Optional[int]:
    product_id = _loaded(item, "product_id")
    if product_id not in (None, NO_VALUE):
        return product_id
    product = _loaded(item, "product")
    return None if product in (None, NO_VALUE) else product.id


def _raised(item: OrderItem) -> bool:
    """The line's units went up, or it now names another product. An old value never loaded counts as raised."""
    attrs = sa_inspect(item).attrs
    if attrs.product_id.history.has_changes() or attrs.product.history.has_changes():
        return True
    history = attrs.quantity.history
    if not history.added:
        return False
    before = history.deleted[0] if history.deleted else None
    return before is None or (history.added[0] or 0) > before


def _reactivated(order: Order) -> bool:
    """The order moved into the open statuses (back from Returned, say). An old status never loaded counts."""
    history = sa_inspect(order).attrs.status.history
    if not history.added or _coerce_order_status(history.added[0]) not in ACTIVE_ORDER_STATUSES:
        return False
    return not history.deleted or _coerce_order_status(history.deleted[0]) not in ACTIVE_ORDER_STATUSES


def _order_product_ids(session, order: Order) -> Set[int]:
    lines = _loaded(order, "order_items")
    if lines is not NO_VALUE:
        return {pid for pid in (_item_product_id(line) for line in lines) if pid is not None}
    return set(session.execute(select(OrderItem.product_id).where(OrderItem.order_id == order.id)).scalars())


def _is_accessory_as_loaded(session, product_id: int) -> Optional[bool]:
    """`Product.is_accessory` (the one rule, its instance side) when every row it reads is already in this session, so
    asking runs no SQL: the product, and its category (from the relationship, or the identity map by `category_id`)
    with its columns loaded, or no category at all. None when asking would load a row: the caller asks SQL instead."""
    product = session.identity_map.get(identity_key(Product, product_id))
    if product is None:
        return None
    category = _loaded(product, "category")
    if category is NO_VALUE:
        category_id = _loaded(product, "category_id")
        if category_id is NO_VALUE:
            return None
        if category_id is not None:
            # A many-to-one by primary key: the lazy load answers from the identity map, without SQL.
            category = session.identity_map.get(identity_key(ProductCategory, category_id))
            if category is None:
                return None
    if category is not None and sa_inspect(category).expired_attributes:
        return None
    return bool(product.is_accessory)


def _accessory_ids(session, product_ids: Iterable[int]) -> Set[int]:
    """The accessories among `product_ids`: from the loaded rows, and one SELECT for the ones they do not settle."""
    accessories, unsettled = set(), set()
    for product_id in set(product_ids):
        verdict = _is_accessory_as_loaded(session, product_id)
        if verdict is None:
            unsettled.add(product_id)
        elif verdict:
            accessories.add(product_id)
    if unsettled:
        accessories |= set(
            session.execute(select(Product.id).where(Product.id.in_(unsettled), Product.is_accessory)).scalars()
        )
    return accessories


def _lowered_product_ids(session) -> Set[int]:
    """The accessory ids whose availability this flush lowers (see the module docstring)."""
    moved, promised = set(), set()
    for instance in session.new:
        if isinstance(instance, StockMovement) and lowers_availability(instance):
            moved.add(instance.product_id)  # the ledger writes accessories only
        elif isinstance(instance, OrderItem):
            promised.add(_item_product_id(instance))
    for instance in session.dirty:
        if isinstance(instance, OrderItem) and _raised(instance):
            promised.add(_item_product_id(instance))
        elif isinstance(instance, Order) and _reactivated(instance):
            promised |= _order_product_ids(session, instance)
    promised.discard(None)
    return moved | (_accessory_ids(session, promised - moved) if promised - moved else set())


def register_van_stock_zero_dispatch(db) -> None:
    """Attach the detector (before_flush) and the drain (after_commit / after_rollback) to db.session once."""
    global _REGISTERED
    if _REGISTERED:
        return

    session_cls = db.session

    @event.listens_for(session_cls, "before_flush")
    def _detect_lowered_availability(session, flush_context, instances):  # noqa: ANN001
        try:
            lowered = _lowered_product_ids(session)
        except Exception:  # noqa: BLE001 - never fail the write; the digest lists the product
            logger.warning("van stock: the zero-alert detector failed; this flush flags nothing", exc_info=True)
            return
        if lowered:
            session.info.setdefault(PENDING_KEY, set()).update(lowered)

    @event.listens_for(session_cls, "after_commit")
    def _publish_on_commit(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT release: the transaction has not committed yet
        product_ids = session.info.pop(PENDING_KEY, None)
        if not product_ids:
            return
        if current_celery_app.conf.task_always_eager:
            logger.info("van_stock_zero_alert_skipped: Celery runs tasks eagerly here (products %s)", product_ids)
            return
        # Imported here: the alerts module reads services that import the models this module is loaded beside.
        from business_app.services.van_stock.alerts import VanStockAlerts

        VanStockAlerts.sellable_zero(sorted(product_ids))

    @event.listens_for(session_cls, "after_rollback")
    def _discard_on_rollback(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT rollback: the outer transaction may still commit what was flagged before it
        session.info.pop(PENDING_KEY, None)

    _REGISTERED = True
