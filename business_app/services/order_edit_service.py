"""Admin order-edit orchestrator.

Coordinates the cascade of side-effects when an admin retroactively edits a
placed order: line items, totals, inventory, corporate ledger, customer
bottle balance, driver bottle session (with reopen if closed), cash
prepayment refund (for cash-paid post-delivery decreases), loyalty
clawback/award, and the OrderEditHistory audit row.

Notification dispatch and the AuditEventType.ORDER_EDITED log are emitted
**post-commit** by the API edge so a rollback never fires stale events.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from flask import current_app
from sqlalchemy.orm import joinedload

from business_app import db
from business_app.models.bottle import (
    BottleLedger,
    DriverBottleSession,
    DriverBottleSessionOrder,
    DriverBottleSessionUnit,
)
from business_app.models.order import Order, OrderEditHistory, OrderItem, is_free_reward_item
from business_app.models.payment import Payment
from business_app.models.product import Product
from business_app.services.basket_rules import cash_only_products, method_allowed_for_basket, paid_products
from business_app.services.stock_ownership import stock_owner
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.inventory_service import PRODUCT_ROW_LOCK, InventoryService
from business_app.services.loyalty_service import LoyaltyService, tier_discount_for_rail
from business_app.services.payment_fiscalization_service import PaymentFiscalizationService
from business_app.utils.exceptions import NotFoundError, ValidationError
from business_app.utils.line_money import LineMoney, line_money
from business_app.utils.order_totals import compute_order_total
from business_app.utils.payment_projection import (
    extra_payable_by_other_money,
    grown_extra_is_cash,
    has_open_receivable,
    net_open_receivable_amount,
)
from business_app.utils.timezone_utils import ensure_utc
from business_app.utils.transactions import atomic_transaction
from shared.enums import (
    BottleLedgerEventType,
    CashCollectionSource,
    DriverBottleSessionStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
)

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# Input / output dataclasses
# -------------------------------------------------------------------------

EDITABLE_STATUSES = {
    OrderStatus.PENDING,
    OrderStatus.CONFIRMED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
}

POST_DELIVERY_STATUSES = {OrderStatus.DELIVERED}

# Default 72h window for editing delivered orders, overridable via env.
DEFAULT_EDIT_WINDOW_HOURS = 72

# W5 (spec 2026-11-18 §6.5): the remedy published beside `cash_only_needs_cash_order`. Moving an unpaid Click order
# onto cash is out of scope (spec §8, [C23]), so the office sells the accessory on its own cash order.
CASH_ONLY_NEEDS_CASH_ORDER_REMEDY = "cash_only_needs_cash_order_remedy: add the accessory as a separate cash order"


def door_cash_addition_allowed(order: Order) -> bool:
    """Whether a cash-only product may be added at the door to this non-cash order (spec 2026-11-18 §6.5 W5, [C15]):
    its Click receipt is filed (`PaymentFiscalizationService.click_receipt_filed`, the one definition).

    It reads that record only, never `payment.status`: an earlier door addition leaves the payment PARTIALLY_PAID
    while the receipt stays filed, and a COMPLETED payment's receipt may still be in flight. Once the receipt is
    filed it is never re-filed (W9: `queue_click_fiscalization` keeps a filed Click receipt), so the added line is
    collected in cash on the order's open receivable and is never fiscalized. A business-account record becomes a
    Click receipt once the Click filing relabels it (`click_receipt_filed`, B5)."""
    payment = order.payment
    return PaymentFiscalizationService.click_receipt_filed(payment.fiscalization if payment is not None else None)


@dataclass
class OrderEditItemSpec:
    """One desired final-state line for the edit.

    ``order_item_id is None`` ⇒ this is a new line item to insert.
    ``quantity == 0`` ⇒ remove the existing line item.
    Otherwise ⇒ update the quantity of the existing line item.
    Unit price is always snapshotted from the current Product (no manual
    overrides in v1).
    """

    product_id: int
    quantity: int
    order_item_id: Optional[int] = None


@dataclass
class _ItemChange:
    """Internal representation of a single line-item delta in the plan."""

    product_id: int
    product: Product
    old_quantity: int
    new_quantity: int
    delta: int  # new - old
    unit_price: Decimal
    existing_item: Optional[OrderItem]
    direction: str  # "add" | "remove" | "increase" | "decrease" | "unchanged"
    contract_id: Optional[int] = None
    contract_product_price_id: Optional[int] = None
    # The price-change courtesy this line keeps after the edit (spec 2026-11-16 §5.7): the stored pair
    # clamped to the new quantity for an existing line, None for a new line, a removed line, or a line
    # that never had one.
    courtesy_quantity: Optional[int] = None
    courtesy_unit_price: Optional[Decimal] = None

    def money(self) -> LineMoney:
        """The line's discount, total and regular unit count after the edit (the one line-money formula)."""
        return line_money(self.unit_price, self.new_quantity, self.courtesy_quantity, self.courtesy_unit_price)


def _courtesy_after_edit(item: Optional[OrderItem], new_quantity: int) -> Tuple[Optional[int], Optional[Decimal]]:
    """The courtesy pair a line keeps when its quantity becomes `new_quantity`.

    Raising adds units at the line's `unit_price`, so the courtesy count stays; lowering shrinks it with the
    line. 0 units, a removed line, a new line or a line that never had a courtesy keep none.
    Removing a courtesy line never gives the courtesy back; only a cancellation does.
    """
    if item is None or item.courtesy_quantity is None or new_quantity <= 0:
        return None, None
    return min(int(item.courtesy_quantity), new_quantity), Decimal(str(item.courtesy_unit_price))


@dataclass
class OrderEditPlan:
    """Immutable plan derived from validation + diff computation.

    The plan is used by both the preview endpoint (no DB writes) and the
    apply endpoint. ``cascade_summary`` is the same shape persisted to
    ``OrderEditHistory.diff.cascade_summary``.
    """

    order_id: int
    is_post_delivery: bool
    items_before: List[Dict[str, Any]]
    items_after: List[Dict[str, Any]]
    item_changes: List[_ItemChange]
    totals_before: Dict[str, Any]
    totals_after: Dict[str, Any]
    blocking_reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    cascade_summary: Dict[str, Any] = field(default_factory=dict)
    # What the van of the order's driver lacks for the edited lines (`VanStockService.van_shortfall`, spec 2026-11-18
    # §6.14): `[{product_id, product_name, needed, free}]`, the dispatch row's shape; each line also warns
    # `van_short: <product>`.
    van_shortfall: List[Dict[str, Any]] = field(default_factory=list)
    # The apply's money of an order whose payment holds money (`_paid_edit_money`), computed once by `_cascade_cash`
    # under the payment's lock and read by `_recompute_totals`; None on an unpaid order and on the preview.
    paid_money: Optional["PaidEditMoney"] = None


@dataclass
class OrderEditResult:
    order_id: int
    history_id: int
    cascade_summary: Dict[str, Any]
    warnings: List[str]
    van_shortfall: List[Dict[str, Any]] = field(default_factory=list)
    # Telegram notifications are queued for dispatch by the edge. We surface
    # the queue here so the route can call .delay() *after* commit succeeds.
    post_commit_dispatch: List[Tuple[str, Tuple, Dict]] = field(default_factory=list)


@dataclass(frozen=True)
class PaidEditMoney:
    """The money of an edit to an order whose payment already holds money (`OrderEditService._paid_edit_money`, the
    one place this arithmetic lives; the preview and the apply both read it). Spec 2026-12-04 §3.2.

    * ``balance_returned``: the customer's balance (and any door cash) on a grown card order's extra that an edit
      down hands back, each allocation to its own event.
    * ``kept``: what the payment keeps of the money collected on it once that hand-back is done.
    * ``rebooked``: what the order already gave back as credit (its live ``order_edit_refund`` events,
      `CashCollectionService.rebooked_credit_for_order`): money ``kept`` still counts but that no longer pays for it.
    * ``card_held``: the money still paying for the order (``kept - rebooked``: the paid card part, or the cash a
      paid or part-paid cash order took), never more than the order's total before the edit.
    * ``payment_amount``: the payment's amount after the edit. Where the grown extra is a cash amount
      (`grown_extra_is_cash`), ``kept`` plus what the new total needs over ``card_held``, so an edit up after an edit
      down is billed; on a business account, ``max(new total, kept)`` (owner Q1).
    * ``credit_back``: what the order no longer needs of ``card_held``, booked as an ``order_edit_refund`` credit.
    * ``owed``: ``payment_amount - kept``, the extra the edit leaves to pay, a cash amount (owner rule 3).
    * ``covered``: the part of ``owed`` the customer's balance pays at the edit (`credit_may_pay`).
    * ``to_pay``: the rest, collected at the door or left as a debt.

    ``kept``, ``rebooked`` and ``payment_amount`` are internals: `summary` never publishes them.
    """

    card_held: Decimal
    balance_returned: Decimal
    credit_back: Decimal
    owed: Decimal
    covered: Decimal
    to_pay: Decimal
    kept: Decimal
    rebooked: Decimal
    payment_amount: Decimal

    @property
    def balance_spent(self) -> Decimal:
        """What the edit takes from the customer's balance, net: what it covers minus what it first hands back. An
        edit down of a grown order hands the extra's balance back and re-covers the smaller extra from it, so the
        balance can go UP; then this is zero. What the customer message and the admin preview name as "from your
        balance", so neither ever says the balance paid when it gained."""
        return max(Decimal("0.00"), self.covered - self.balance_returned)

    @property
    def balance_gained(self) -> Decimal:
        """The twin of `balance_spent`: what the edit adds to the customer's balance, net, when it hands back more
        than it re-covers (an edit down of a grown order). The admin preview names it as "returned to the balance"
        instead of "paid from the balance: 0". The order-edit refund (``credit_back``) is not in it: the summary's
        ``prepayment_amount`` carries that."""
        return max(Decimal("0.00"), self.balance_returned - self.covered)

    def summary(self) -> Dict[str, float]:
        """The keys the preview (`cascade_summary["payment"]`) and the apply (`cascade_summary["cash"]`) both write."""
        return {
            "additional_charge": float(self.owed),
            "prepayment_credit_applied": float(self.covered),
            "additional_cash_required": float(self.to_pay),
            "balance_returned": float(self.balance_returned),
            "balance_spent": float(self.balance_spent),
            "balance_gained": float(self.balance_gained),
            "prepayment_amount": float(self.balance_returned + self.credit_back),
        }


class TripEffect(NamedTuple):
    """What an edit changes on the trip its order is bound to (`OrderEditService._trip_effect`): 18.9 L bottles and
    one-way units ({product_id: delta}). The preview shows it and the apply books it, so the two never disagree."""

    session: Optional[DriverBottleSession]
    bottles: Decimal
    units: Dict[int, int]

    @property
    def any(self) -> bool:
        return self.bottles != 0 or any(v != 0 for v in self.units.values())

    @property
    def reopens(self) -> bool:
        """The edit reopens the trip: it changes something on it, and the trip is closed."""
        return (
            self.any
            and self.session is not None
            and self.session.status in (DriverBottleSessionStatus.CLOSED, DriverBottleSessionStatus.FORCE_CLOSED)
        )


# -------------------------------------------------------------------------
# Service
# -------------------------------------------------------------------------


class OrderEditService:
    """Apply an admin-driven edit to an existing order and cascade side-effects."""

    def __init__(
        self,
        *,
        bottle_service: Optional[BottleTrackingService] = None,
        cash_service: Optional[CashCollectionService] = None,
        corporate_service: Optional[CorporateContractService] = None,
        inventory_service: Optional[InventoryService] = None,
        loyalty_service: Optional[LoyaltyService] = None,
    ) -> None:
        self.bottle_service = bottle_service or BottleTrackingService()
        self.cash_service = cash_service or CashCollectionService()
        self.corporate_service = corporate_service or CorporateContractService()
        self.inventory_service = inventory_service or InventoryService()
        self.loyalty_service = loyalty_service or LoyaltyService()

    # ---------------------------------------------------------------------
    # Public entry points
    # ---------------------------------------------------------------------

    def preview(
        self,
        *,
        order_id: int,
        items: List[OrderEditItemSpec],
    ) -> OrderEditPlan:
        """Compute the cascade plan + impact summary without writing anything."""
        order = self._load_order(order_id)
        return self._build_plan(order, items)

    def get_edit_history(self, order_id: int) -> Dict[str, Any]:
        """Return the newest-first list of OrderEditHistory rows for an order.

        Raises NotFoundError if the order does not exist.
        """
        order = Order.query.get(order_id)
        if not order:
            raise NotFoundError(f"Order {order_id} not found")
        entries = OrderEditHistory.query.filter_by(order_id=order_id).order_by(OrderEditHistory.edited_at.desc()).all()
        return {
            "order_id": order_id,
            "entries": [entry.to_dict() for entry in entries],
            "total": len(entries),
        }

    def get_edit_metadata(self, order: Order) -> Dict[str, Any]:
        """Compute edit-affordance metadata for an order detail payload.

        Returns ``{is_editable, edit_window_remaining_hours, edit_history_count}``
        so the admin UI can decide whether to render the "Edit Items" CTA.
        ``edit_window_remaining_hours`` is None for non-delivered orders
        (no window) and a float for delivered orders inside the window.
        """
        edit_window_hours = int(
            current_app.config.get("ORDER_EDIT_WINDOW_HOURS", DEFAULT_EDIT_WINDOW_HOURS) or DEFAULT_EDIT_WINDOW_HOURS
        )
        is_editable = order.status in EDITABLE_STATUSES
        remaining_hours: Optional[float] = None
        if is_editable and order.status == OrderStatus.DELIVERED:
            delivered_at = self._delivered_at(order)
            if delivered_at is not None:
                age_hours = (datetime.now(timezone.utc) - delivered_at).total_seconds() / 3600.0
                remaining_hours = max(0.0, edit_window_hours - age_hours)
                if remaining_hours <= 0:
                    is_editable = False
        return {
            "is_editable": is_editable,
            "edit_window_remaining_hours": remaining_hours,
            "edit_history_count": OrderEditHistory.query.filter_by(order_id=order.id).count(),
        }

    def apply_edit(
        self,
        *,
        order_id: int,
        items: List[OrderEditItemSpec],
        reason: str,
        actor_user_id: int,
    ) -> OrderEditResult:
        """Validate, plan, and apply the edit inside a single transaction.

        Raises:
            ValidationError: blocking reasons in plan (status, window, etc.).
        """
        if not reason or len(reason.strip()) < 3:
            raise ValidationError("Reason is required and must be at least 3 characters")

        result_holder: Dict[str, Any] = {}

        with atomic_transaction():
            self._lock_bound_driver(order_id)
            self._lock_settlement_orders(order_id)
            order = self._load_order(order_id, for_update=True)
            plan = self._build_plan(order, items)
            if plan.blocking_reasons:
                raise ValidationError(
                    "; ".join(plan.blocking_reasons),
                    error_code="ORDER_EDIT_BLOCKED",
                )

            # Product rows before anything the edit writes (spec 2026-11-18 §6.20, lock order step 2).
            self._lock_product_rows(order, plan)
            # The cash step can complete a delivered order's payment while the order still carries its old total, so
            # its purchase award waits for `_cascade_loyalty_earnings`, which counts the edited order.
            from business_app.services.order_service import OrderService

            with OrderService.purchase_award_deferred(order.id):
                # Snapshot items_before BEFORE we mutate (already captured by plan).
                self._apply_items(order, plan, actor_user_id)
                self._cascade_inventory(order, plan)
                self._cascade_corporate(order, plan, actor_user_id)
                # Payments, then bottle scope and trip, then credit events (THE lock order: the block above
                # `CashCollectionService.lock_order_rows`, rungs 6, 7, 8), the order a Delivered takes them in.
                # * `_lock_payment_rows` first: the bottle scope row is a PLACE-wide lock shared by every member, so
                #   it must be taken AFTER every payment lock, as the delivery path holds its id-ordered settlement
                #   batch first (spec section 5.2). Pinned by test_bottle_place_lock_order.py.
                # * `_cascade_bottle` before `_cascade_cash` and `_recompute_totals`: the hand-back, the refund post
                #   and the credit spend write the customer's credit events, which a Delivered writes after its trip
                #   tally. The other way round the edit took credit -> trip against the Delivered's trip -> credit
                #   (40P01). Pinned by test_order_edit_trip_credit_order_pg_e2e.py.
                self._lock_payment_rows(order, plan)
                self._cascade_bottle(order, plan, actor_user_id)
                self._cascade_cash(order, plan, actor_user_id)
                self._cascade_loyalty(order, plan)
                self._recompute_totals(order, plan, actor_user_id)
            # After the money, as a Delivered awards after its payment and credit writes.
            self._cascade_loyalty_earnings(order, plan)

            history = OrderEditHistory(
                order_id=order.id,
                edited_by_user_id=actor_user_id,
                edited_at=datetime.now(timezone.utc),
                reason=reason.strip(),
                diff={
                    "items_before": plan.items_before,
                    "items_after": plan.items_after,
                    "totals_before": plan.totals_before,
                    "totals_after": plan.totals_after,
                    "cascade_summary": plan.cascade_summary,
                    "warnings": plan.warnings,
                },
                is_post_delivery=plan.is_post_delivery,
            )
            db.session.add(history)
            db.session.flush()

            result_holder["history_id"] = history.id
            result_holder["cascade_summary"] = plan.cascade_summary
            result_holder["warnings"] = plan.warnings
            result_holder["van_shortfall"] = plan.van_shortfall
            result_holder["order_id"] = order.id
            result_holder["customer_id"] = order.user_id
            result_holder["driver_session_ids"] = plan.cascade_summary.get("session_reopened", {})

        # ---- Post-commit dispatch is the caller's responsibility ----------
        # The edge (admin endpoint) should fire telegram notification +
        # audit log AFTER the transaction commits. We return the dispatch
        # payload so the route can do that.
        post_commit_dispatch: List[Tuple[str, Tuple, Dict]] = [
            (
                "send_order_edited_notification_task",
                (result_holder["order_id"], result_holder["history_id"]),
                {},
            ),
        ]
        # Notify the affected driver if their bottle session was reopened,
        # so they know to expect a re-close cycle.
        bottle_driver_user_id = (
            result_holder["cascade_summary"].get("session_reopened", {}).get("bottle_driver_user_id")
        )
        bottle_session_id = result_holder["cascade_summary"].get("session_reopened", {}).get("bottle_session_id")
        if bottle_driver_user_id is not None and bottle_session_id is not None:
            post_commit_dispatch.append(
                (
                    "notify_driver_session_reopened",
                    (bottle_driver_user_id, bottle_session_id, result_holder["order_id"]),
                    {},
                )
            )

        return OrderEditResult(
            order_id=result_holder["order_id"],
            history_id=result_holder["history_id"],
            cascade_summary=result_holder["cascade_summary"],
            warnings=result_holder["warnings"],
            van_shortfall=result_holder["van_shortfall"],
            post_commit_dispatch=post_commit_dispatch,
        )

    # ---------------------------------------------------------------------
    # Plan construction (validation + diff)
    # ---------------------------------------------------------------------

    @staticmethod
    def _lock_bound_driver(order_id: int) -> None:
        """The apply's first lock: the DeliveryPerson row of the driver whose trip a post-delivery edit of this order
        may reopen, before the Order row. A DeliveryPerson row comes before Order rows only FOR KEY SHARE, as here
        (the global lock order is stated at `CashCollectionService.lock_order_rows`).

        A reopen makes the trip his open trip again once `reopen_conflict` has found him on no other trip. His own open
        (Load) and his join of another driver's trip queue on that row, so neither can slip between that check and the
        reopen: whichever comes second waits for the first and is refused for it. Only a delivered order's binding is
        followed (an edit before delivery never touches the trip), read before any lock: a delivered order's binding
        no longer moves. A no-op on SQLite.

        FOR KEY SHARE (`key_share=True`): his open and his join take the row FOR UPDATE, so they still queue on it,
        while a plain UPDATE of the row does not. A debt payment he records and a cancel of one of his stops write his
        counters after locking the customer's open debts, which include this order's payment, written here later
        (`_recompute_totals`); FOR UPDATE here made each wait for the edit while the edit waited for it (40P01).
        """
        driver_user_id = (
            db.session.query(DriverBottleSession.driver_user_id)
            .join(DriverBottleSessionOrder, DriverBottleSessionOrder.session_id == DriverBottleSession.id)
            .join(Order, Order.id == DriverBottleSessionOrder.order_id)
            .filter(DriverBottleSessionOrder.order_id == order_id, Order.status == OrderStatus.DELIVERED)
            .scalar()
        )
        if driver_user_id is not None:
            BottleTrackingService._lock_delivery_persons([driver_user_id], key_share=True)

    def _lock_settlement_orders(self, order_id: int) -> None:
        """The apply's Order rows, right after the bound driver's row and before the order is loaded under its own
        lock: this order's row and the rows of the batch its cash cascade may settle (a refund of a paid order posts
        an ADMIN_ADJUSTMENT credit that pays the customer's oldest debts, writing their Order rows), in one ascending
        statement (`CashCollectionService.settlement_order_ids` and `lock_order_rows`, THE settlement lock order:
        Orders before products and Payments). Taking this order's row first and a debt's only at the cascade, after
        the product rows, deadlocked with a Delivered or a collection holding that debt's row. `_load_order` then
        re-requests this order's row at the same strength (FOR NO KEY UPDATE). The batch is read unlocked. A no-op on
        SQLite."""
        unlocked = db.session.get(Order, order_id)
        if unlocked is None:
            return
        self.cash_service.lock_order_rows(
            self.cash_service.settlement_order_ids(unlocked, source=CashCollectionSource.ADMIN_ADJUSTMENT)
        )

    def _load_order(self, order_id: int, *, for_update: bool = False) -> Order:
        query = Order.query.options(
            joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Order.user),
            joinedload(Order.payment),
            joinedload(Order.delivery),
        )
        if for_update:
            # Re-read under the lock, its lines too: an order already in the session (loaded before the lock) keeps
            # its stale values otherwise, and a Delivered or an edit that committed while this one waited is missed.
            # FOR NO KEY UPDATE (`key_share=True`), no stronger than the entry lock `_lock_settlement_orders` holds,
            # so an insert naming the order (its foreign-key check: FOR KEY SHARE) never waits on the edit.
            query = query.with_for_update(of=Order, key_share=True).populate_existing()
        order = query.get(order_id)
        if not order:
            raise NotFoundError(f"Order {order_id} not found")
        return order

    def _build_plan(self, order: Order, items: List[OrderEditItemSpec]) -> OrderEditPlan:
        plan = OrderEditPlan(
            order_id=order.id,
            is_post_delivery=order.status == OrderStatus.DELIVERED,
            items_before=[self._snapshot_item(item) for item in order.order_items],
            items_after=[],
            item_changes=[],
            totals_before=self._snapshot_totals(order),
            totals_after={},
        )

        # ---- Status gate ----
        if order.status not in EDITABLE_STATUSES:
            plan.blocking_reasons.append(
                f"order_status_not_editable: status='{order.status.value}' is not in "
                "{pending, confirmed, preparing, out_for_delivery, delivered}"
            )

        # ---- Time-window gate (delivered only) ----
        if plan.is_post_delivery:
            window_hours = int(
                current_app.config.get("ORDER_EDIT_WINDOW_HOURS", DEFAULT_EDIT_WINDOW_HOURS)
                or DEFAULT_EDIT_WINDOW_HOURS
            )
            delivered_at = self._delivered_at(order)
            if delivered_at is None:
                plan.warnings.append("delivery_timestamp_missing — treating window as unlimited")
            else:
                age = (datetime.now(timezone.utc) - delivered_at).total_seconds() / 3600.0
                if age > window_hours:
                    plan.blocking_reasons.append(
                        f"edit_window_expired: order delivered {age:.1f}h ago, " f"window is {window_hours}h"
                    )

        # ---- Build the item-change list ----
        plan.item_changes = self._compute_item_changes(order, items, plan)
        # ---- Accessories (spec 2026-11-18 §6.14): raised here, before any product lock, so preview and apply agree --
        if plan.is_post_delivery:
            if self._changed_accessories(plan):
                plan.blocking_reasons.append("accessory_after_delivery")
        else:
            plan.blocking_reasons.extend(self._stock_unavailable_reasons(order, plan))
            plan.van_shortfall = self._van_shortfall(order, plan)
            plan.warnings.extend(f"van_short: {line['product_name']}" for line in plan.van_shortfall)
        # ---- W5 (spec 2026-11-18 §6.5): a cash-only addition to a non-cash order, also before any lock ----
        cash_only_reason = self._cash_only_addition_reason(order, plan)
        if cash_only_reason is not None:
            plan.blocking_reasons.append(cash_only_reason)
            plan.warnings.append(CASH_ONLY_NEEDS_CASH_ORDER_REMEDY)
        plan.items_after = self._project_items_after(order, plan.item_changes)
        plan.totals_after = self._project_totals_after(order, plan.item_changes)

        # ---- Payment-method × direction warnings (no longer blocking) ----
        # Golden rule: once we submit utilisation to Tax Committee / fiscalize
        # via Click, we NEVER revert. Card-paid edits in either direction
        # therefore use the prepayment-trick on our side:
        #   - decrease → customer credit (cash-only-usable)
        #   - increase → admin collects the delta in cash
        # Marking codes are left intact regardless of direction.
        payment_method = order.payment_method
        is_card = payment_method in (
            PaymentMethod.CARD,
            PaymentMethod.CLICK,
            PaymentMethod.PAYME,
        )
        total_delta_preview = Decimal(str(plan.totals_after["total_amount"])) - Decimal(
            str(plan.totals_before["total_amount"])
        )
        # Anchored on `is_paid` OR an open receivable, not on `is_paid` alone.
        # `_recompute_totals` flips `order.is_paid` to False on the FIRST upward
        # edit, so an is_paid-only anchor silently stopped warning on every
        # SUBSEQUENT edit of the same order — exactly when the accumulated debt
        # is largest (plan 2026-08-08-open-receivable-ssot).
        #
        # FISCALIZATION POLICY (owner ruling 2026-08-08): we fiscalize strictly
        # what the customer paid BY CARD. Items added at the door and paid in
        # cash are deliberately NOT fiscalized and get no marking code — that is
        # intended behaviour, not a gap to close. It is also why the cash for
        # those items is settled IN PLACE against the electronic payment rather
        # than by converting the order to CASH: conversion would move the whole
        # payment off the card rail, when only the added items were paid in cash.
        # The filed receipt of the card-paid portion is kept either way:
        # `queue_click_fiscalization` never re-queues a filed Click receipt nor
        # rewrites a COMPLETED record to NOT_REQUIRED, and a forced re-file
        # refuses an order with a cash-only line
        # (spec 2026-11-18 §6.5 W9). A cash-only addition is allowed only once
        # that receipt is filed (W5, `door_cash_addition_allowed`).
        card_settlement_pending = is_card and (bool(order.is_paid) or has_open_receivable(order.payment))
        if card_settlement_pending:
            # The figures of a paid order are the apply's (`_paid_edit_money`): what goes back as credit, and what is
            # still to collect once the customer's balance paid its part (no warning when nothing is). An order still
            # waiting for its gateway is only re-priced, so it quotes the change.
            new_total = Decimal(str(plan.totals_after["total_amount"]))
            money = self._paid_edit_money(order, new_total) if self._settled_before_edit(order, new_total) else None
            credit_back = money.credit_back if money is not None else -total_delta_preview
            to_pay = money.to_pay if money is not None else total_delta_preview
            if total_delta_preview < 0 and credit_back > 0:
                plan.warnings.append(
                    "card_paid_decrease_creates_prepayment: card payment will NOT be "
                    f"refunded; {credit_back} UZS becomes customer prepayment "
                    "credit usable on future cash orders only."
                )
            elif total_delta_preview > 0 and to_pay > 0:
                plan.warnings.append(
                    "card_paid_increase_requires_cash: the additional "
                    f"{to_pay} UZS must be collected in CASH — either by "
                    "the driver at the door, or via the Record Personal Card Payment "
                    "flow on this order. The card will not be re-charged and the "
                    "existing fiscal receipt is left intact."
                )

        # ---- Marking codes: golden rule notice ----
        # We never revert marking codes once submitted (USED / UTILISED) or
        # even once RESERVED on a paid card order. The plan-side "release
        # RESERVED" branch was dropped in favour of a simpler universal rule.
        # Same anchor as the cash warning above: a repriced card order has
        # is_paid == False but its marking codes are just as unrevertible.
        if card_settlement_pending:
            for change in plan.item_changes:
                if change.direction in {"decrease", "remove"} and change.existing_item:
                    allocs = change.existing_item.marking_code_allocations or []
                    if allocs:
                        plan.warnings.append(
                            f"marking_codes_preserved: product_id={change.product_id} "
                            f"has {len(allocs)} marking code allocation(s); none will "
                            "be reverted (Tax Committee receipt stands). Value of the "
                            "removed quantity goes to customer prepayment."
                        )
        elif plan.is_post_delivery:
            for change in plan.item_changes:
                if change.direction in {"decrease", "remove"} and change.existing_item:
                    consumed_count = sum(
                        1
                        for a in (change.existing_item.marking_code_allocations or [])
                        if str(getattr(a.action, "value", a.action)).lower() in {"used", "utilised"}
                    )
                    if consumed_count > 0:
                        plan.warnings.append(
                            f"marking_codes_consumed: product_id={change.product_id} "
                            f"has {consumed_count} marking codes already declared to "
                            "Tax Committee — they will NOT be reversed; the value of "
                            "the removed quantity becomes customer prepayment."
                        )

        # ---- Build the preview cascade_summary (without writes) ----
        plan.cascade_summary = self._compute_cascade_preview(order, plan)
        return plan

    def _compute_item_changes(
        self,
        order: Order,
        items: List[OrderEditItemSpec],
        plan: OrderEditPlan,
    ) -> List[_ItemChange]:
        if not items:
            plan.blocking_reasons.append("empty_items: at least one item required")
            return []

        existing_by_id = {item.id: item for item in order.order_items}
        existing_by_product = {item.product_id: item for item in order.order_items}
        seen_existing_ids: set = set()
        seen_new_product_ids: set = set()
        changes: List[_ItemChange] = []

        for spec in items:
            if spec.quantity < 0:
                plan.blocking_reasons.append(f"negative_quantity: product_id={spec.product_id} qty={spec.quantity}")
                continue

            existing_item: Optional[OrderItem] = None
            if spec.order_item_id is not None:
                existing_item = existing_by_id.get(spec.order_item_id)
                if existing_item is None:
                    plan.blocking_reasons.append(f"order_item_not_found: id={spec.order_item_id}")
                    continue
                if existing_item.product_id != spec.product_id:
                    plan.blocking_reasons.append(
                        f"product_id_mismatch: order_item={spec.order_item_id} expected "
                        f"product_id={existing_item.product_id}, got {spec.product_id}"
                    )
                    continue
                if existing_item.id in seen_existing_ids:
                    # A product-path (null order_item_id) spec earlier in the payload
                    # already bound to this same line by product, or another id-path
                    # spec already claimed it (e.g. the admin's minus button appends a
                    # {order_item_id, quantity: 0} removal AFTER an "Add Item" row that
                    # re-adds the same product with no id, which binds to this line —
                    # see the product-path duplicate check below). Without this guard,
                    # the plan would hold two changes for one line (set qty, then
                    # remove), and preview/apply would silently honour only one.
                    plan.blocking_reasons.append(
                        f"duplicate_product: product_id={spec.product_id} appears "
                        f"in multiple specs for order_item_id={existing_item.id}"
                    )
                    continue
                seen_existing_ids.add(existing_item.id)
            else:
                existing_item = existing_by_product.get(spec.product_id)
                if existing_item is not None:
                    if existing_item.id in seen_existing_ids:
                        plan.blocking_reasons.append(
                            f"duplicate_product: product_id={spec.product_id} appears "
                            "in both an existing-item spec and a new-item spec"
                        )
                        continue
                    seen_existing_ids.add(existing_item.id)
                else:
                    if spec.product_id in seen_new_product_ids:
                        plan.blocking_reasons.append(
                            f"duplicate_new_product: product_id={spec.product_id} " "appears twice in the new-item list"
                        )
                        continue
                    seen_new_product_ids.add(spec.product_id)

            product = existing_item.product if existing_item is not None else Product.query.get(spec.product_id)
            if product is None:
                plan.blocking_reasons.append(f"product_not_found: id={spec.product_id}")
                continue

            old_qty = int(existing_item.quantity) if existing_item else 0
            new_qty = int(spec.quantity)
            delta = new_qty - old_qty

            if existing_item is None:
                direction = "add" if new_qty > 0 else "noop"
                if direction == "noop":
                    # qty=0 on a non-existing line is a no-op
                    continue
            elif new_qty == 0:
                direction = "remove"
            elif delta == 0:
                direction = "unchanged"
            elif delta > 0:
                direction = "increase"
            else:
                direction = "decrease"

            # Unit price snapshot: existing items keep their snapshotted price
            # (so a price change in the catalog doesn't retroactively re-price
            # an existing line). New items use current product price.
            contract_id = None
            contract_product_price_id = None
            if existing_item is not None:
                unit_price = Decimal(str(existing_item.unit_price))
            else:
                # A NEW line is priced the way the order would have priced it: THE contract rule on
                # the order's payment method (spec 2026-10-09 §5.5), never the contract-blind
                # catalogue alone. Coverage is recorded on the line as at creation.
                resolution = CorporateContractService().resolve_contract_pricing_for_user_product(
                    user_id=order.user_id,
                    product_id=product.id,
                    fallback_price=Decimal(str(product.calculate_price(quantity=new_qty))),
                    payment_method=order.payment_method,
                    effective_at=order.created_at,
                )
                unit_price = resolution["unit_price"]
                row = resolution["contract_price_row"]
                contract_id = row.contract_id if row is not None else None
                contract_product_price_id = row.id if row is not None else None

            courtesy_quantity, courtesy_unit_price = _courtesy_after_edit(existing_item, new_qty)
            changes.append(
                _ItemChange(
                    product_id=product.id,
                    product=product,
                    old_quantity=old_qty,
                    new_quantity=new_qty,
                    delta=delta,
                    unit_price=unit_price,
                    existing_item=existing_item,
                    direction=direction,
                    contract_id=contract_id,
                    contract_product_price_id=contract_product_price_id,
                    courtesy_quantity=courtesy_quantity,
                    courtesy_unit_price=courtesy_unit_price,
                )
            )

        # Existing items not mentioned in the spec are implicitly unchanged.
        for item in order.order_items:
            if item.id in seen_existing_ids:
                continue
            changes.append(
                _ItemChange(
                    product_id=item.product_id,
                    product=item.product,
                    old_quantity=int(item.quantity),
                    new_quantity=int(item.quantity),
                    delta=0,
                    unit_price=Decimal(str(item.unit_price)),
                    existing_item=item,
                    direction="unchanged",
                    courtesy_quantity=item.courtesy_quantity,
                    courtesy_unit_price=(
                        Decimal(str(item.courtesy_unit_price)) if item.courtesy_unit_price is not None else None
                    ),
                )
            )

        # Reject no-op edits (nothing actually changed)
        if all(c.direction in {"unchanged", "noop"} for c in changes):
            plan.blocking_reasons.append("no_changes: the proposed items match the current order")

        return changes

    def _project_items_after(self, order: Order, changes: List[_ItemChange]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for change in changes:
            if change.direction == "remove":
                continue
            money = change.money()
            out.append(
                {
                    "order_item_id": change.existing_item.id if change.existing_item else None,
                    "product_id": change.product_id,
                    "product_name": change.product.name if change.product else None,
                    "quantity": change.new_quantity,
                    "unit_price": float(change.unit_price),
                    "total_price": float(money.total_price),
                    "discount_amount": float(money.discount_amount),
                    "courtesy_quantity": change.courtesy_quantity,
                    "courtesy_unit_price": (
                        float(change.courtesy_unit_price) if change.courtesy_unit_price is not None else None
                    ),
                    "regular_quantity": money.regular_quantity,
                }
            )
        return out

    @staticmethod
    def _projected_lines(changes: List[_ItemChange]) -> List[Dict[str, Any]]:
        """The lines the order holds after the edit, as the basket rules and `tier_discount_basis` read them:
        ``{"product", "is_reward_item", "total_price"}`` for every change that is not a removal."""
        return [
            {
                "product": change.product,
                "is_reward_item": change.existing_item is not None and is_free_reward_item(change.existing_item),
                "total_price": change.money().total_price,
            }
            for change in changes
            if change.direction != "remove"
        ]

    def _project_totals_after(self, order: Order, changes: List[_ItemChange]) -> Dict[str, Any]:
        lines = self._projected_lines(changes)
        subtotal = sum((line["total_price"] for line in lines), Decimal("0.00"))
        discount = Decimal(str(order.discount_amount or 0))
        delivery_fee = Decimal(str(order.delivery_fee or 0))
        # Loyalty POINTS are rewards-only: they are NEVER converted to a UZS
        # order discount, so no redemption clamp or refund is projected and
        # loyalty_points_used is left unchanged.
        #
        # `order.loyalty_discount` is a different thing: a REDEEMED REWARD
        # already persisted on the row, which `_recompute_totals` ->
        # `Order.calculate_total()` keeps. Projecting 0.0 here (as this method
        # used to) understated the discount on every reward order — the preview
        # the admin confirmed and the total the apply wrote were two numbers.
        loyalty_discount = Decimal(str(order.loyalty_discount or 0))
        # The tier discount is re-quoted for the edited lines (decision batch 2026-12-02, B6): the SSOT every
        # existing-order re-price uses, with the order's own channel and the live tier, so an order edited down to an
        # accessory loses water's discount and a staff-placed or non-cash order never gains one. `_recompute_totals`
        # writes this figure, so preview and apply agree.
        tier_discount = tier_discount_for_rail(
            order,
            basis=LoyaltyService.tier_discount_basis(lines),
            subtotal=subtotal,
            discount_amount=discount,
            loyalty_discount=loyalty_discount,
            payment_method=order.payment_method,
        )
        total = compute_order_total(
            subtotal=subtotal,
            discount_amount=discount,
            delivery_fee=delivery_fee,
            loyalty_discount=loyalty_discount,
            tier_discount=tier_discount,
        )
        return {
            "subtotal": float(subtotal),
            "discount_amount": float(discount),
            "delivery_fee": float(delivery_fee),
            "loyalty_discount": float(loyalty_discount),
            "tier_discount": float(tier_discount),
            "loyalty_points_used": int(order.loyalty_points_used or 0),
            "loyalty_points_refunded": 0,
            "total_amount": float(total),
        }

    def _snapshot_totals(self, order: Order) -> Dict[str, Any]:
        return {
            "subtotal": float(order.subtotal or 0),
            "discount_amount": float(order.discount_amount or 0),
            "delivery_fee": float(order.delivery_fee or 0),
            "loyalty_discount": float(order.loyalty_discount or 0),
            "tier_discount": float(order.tier_discount or 0),
            "total_amount": float(order.total_amount or 0),
        }

    def _snapshot_item(self, item: OrderItem) -> Dict[str, Any]:
        """JSON-safe snapshot of an existing OrderItem.

        OrderItem.to_dict() returns Decimal values for unit_price /
        discount_amount / total_price, which PostgreSQL's JSON serializer
        cannot encode. The line's money comes from `order_item_split`, the one
        publisher of a stored line (floats, read as stored), so the dict
        round-trips through the OrderEditHistory.diff JSONB column.
        """
        from business_app.serializers.order_serializers import order_item_split

        return {
            "id": item.id,
            "product_id": item.product_id,
            "product_name": item.product.name if item.product else None,
            "contract_id": item.contract_id,
            "quantity": int(item.quantity),
            **order_item_split(item),
        }

    def _delivered_at(self, order: Order) -> Optional[datetime]:
        from business_app.utils.order_timing import delivered_at_utc

        return delivered_at_utc(order)

    @staticmethod
    def _bottle_skip_reason(order: Order) -> Optional[str]:
        """Why an edit of this order books nothing on bottles (the customer's balance, the trip), or None.

        Before delivery the Delivered books the order's quantities as they are then, so an edit now would count its
        delta twice. With no address there is nothing to book, as at the Delivered (`_record_delivery_bottles`).
        """
        if not order.delivery_address_id:
            return "no_address"
        if order.status != OrderStatus.DELIVERED:
            return "not_delivered"
        return None

    def _trip_effect(self, order: Order, plan: OrderEditPlan, *, lock: bool = False) -> TripEffect:
        """What this edit changes on the trip the order is bound to: THE reader of the preview and the apply.

        Nothing without a bound trip or when the edit books no bottles (`_bottle_skip_reason`). A trip counts a product
        exactly when it has a line for it (spec 2026-11-18 §6.2), so a unit delta follows the trip's line, not today's
        product setting: a product the bound trip had a line for when the order was delivered (the line made at or
        before the delivery, `_lines_at_delivery`) is corrected on that line, whatever the setting says now (the office
        may have unticked it since; the setting only decides which lines new trips get), and is left out of the bottle
        sum. Every other line goes through the one bottle sum (`trip_units_for_lines`): its 18.9 L bottles count, and a
        unit it counts today was never on this trip's line, so it is none of this trip's business. With no delivery
        time that cannot be told, so no line counts and the unit part is skipped and logged.

        `lock` (the apply): when the edit changes something on the trip, the trip's row is locked and re-read
        (`_lock_session`) before its status decides `reopens`. A driver's close (or an office force-close) that
        committed while this waited is then seen, so the tally never lands on a trip sealed after the status was read
        without its reopen; a trip another edit reopened meanwhile is seen open and tallied, not reopened twice. Lock
        order: the caller holds the Order, product, bottle-scope and balance rows (its ledger loop), so the trip row
        comes last, as at a Delivered (balance -> trip). The preview reads the trip without a lock.
        """
        binding = DriverBottleSessionOrder.query.filter_by(order_id=order.id).first()
        session = DriverBottleSession.query.get(binding.session_id) if binding is not None else None
        if session is None or self._bottle_skip_reason(order) is not None:
            return TripEffect(session, Decimal("0.00"), {})
        delivered_at = order.delivery.delivered_at if order.delivery is not None else None
        on_lines = self._lines_at_delivery(session, delivered_at)
        units: Dict[int, int] = {}
        rest = []
        for change in plan.item_changes:
            if change.product is not None and change.product.id in on_lines:
                units[change.product.id] = units.get(change.product.id, 0) + int(change.delta)
            else:
                rest.append((change.product, change.delta))
        moved = BottleTrackingService.trip_units_for_lines(rest)
        if moved.units and delivered_at is None:
            logger.warning(
                "[BOTTLE] order=%s has no delivery time; units %s not put on trip=%s", order.id, moved.units, session.id
            )
        effect = TripEffect(session, moved.bottles, {product_id: n for product_id, n in units.items() if n != 0})
        if lock and effect.any:
            effect = effect._replace(session=BottleTrackingService._lock_session(session.id))
        return effect

    @staticmethod
    def _lines_at_delivery(session: DriverBottleSession, delivered_at: Optional[datetime]) -> Set[int]:
        """The products `session` had a line for when the order was delivered (line made at or before
        `delivered_at`): what that trip counted the order's units on. Empty without a delivery time."""
        if delivered_at is None:
            return set()
        lines = DriverBottleSessionUnit.query.filter(DriverBottleSessionUnit.session_id == session.id)
        return {line.product_id for line in lines if ensure_utc(line.created_at) <= ensure_utc(delivered_at)}

    def _trip_effect_summary(self, effect: TripEffect, plan: OrderEditPlan) -> Dict[str, Any]:
        """The trip effect as the Orders page reads it (`cascade_summary.trip_effect`), for the preview and the apply.

        Products are named only for the units the effect moves: each came from a change whose product row was read
        (`trip_units_for_lines` skips a line with none), so a line whose product row is gone is never asked its name.
        A refusal to reopen is shown, never added to `blocking_reasons`: the apply answers it with its own 409 and code.
        """
        names = {
            change.product.id: change.product.name
            for change in plan.item_changes
            if change.product is not None and change.product.id in effect.units
        }
        units = [
            {"product_id": product_id, "product_name": names[product_id], "delta": delta}
            for product_id, delta in sorted(effect.units.items())
        ]
        lines: List[Dict[str, Any]] = []
        if effect.bottles != 0:
            head = BottleTrackingService.returnable_line_head()
            lines.append(
                {"product_id": head.product_id, "product_name": head.product_name, "delta": float(effect.bottles)}
            )
        return {
            "session_id": effect.session.id if effect.session is not None else None,
            "bottles": float(effect.bottles),
            "units": units,
            "lines": lines + units,
            "reopens": effect.reopens,
            "reopen_refusal": self.bottle_service.reopen_conflict(effect.session) if effect.reopens else None,
        }

    def _settled_before_edit(self, order: Order, new_total: Decimal) -> bool:
        """Does the order's payment already hold money an edit to `new_total` must account for? The order is paid,
        or it is a non-cash order that grew after it was paid (its payment PARTIALLY_PAID: the card part in, the extra
        a cash amount). Not `order.is_paid` alone: the first edit up of a paid card order clears it, and a second edit
        of that order must still see the card money. Only the rails whose grown extra other money may pay
        (`extra_payable_by_other_money`, the predicate `credit_may_pay` and the ledger read): a part-paid
        business-account order keeps the unpaid branch exactly as before (owner Q1).

        A part-paid CASH order (part of it collected) joins when the edit takes its total to or below the money still
        paying for it (`_paid_edit_money`'s ``card_held``): the surplus, if any, becomes the customer's credit and the
        order is paid, the same rule as a paid order (owner rule 2026-12-07). It also joins whatever the new total when
        it already gave money back as credit (``rebooked``: a paid order edited down, then up past its money): its
        payment holds that credit too (amount = total + rebooked), so only the paid branch bills the real extra and the
        debt survives every later edit (O6/B4: an edit up after an edit down is billed, money never counted twice).
        Any other edit of a part-paid cash order keeps the unpaid branch: it only re-prices the payment."""
        if order.is_paid:
            return True
        payment = order.payment
        if payment is None or payment.status != PaymentStatus.PARTIALLY_PAID:
            return False
        if extra_payable_by_other_money(payment.payment_method):
            return True
        if payment.payment_method != PaymentMethod.CASH:
            return False
        money = self._paid_edit_money(order, new_total)
        return new_total <= money.card_held or money.rebooked > 0

    def _paid_edit_money(self, order: Order, new_total: Decimal) -> PaidEditMoney:
        """THE money arithmetic of an edit to an order whose payment holds money (`_settled_before_edit`), read by
        the preview (`_compute_cascade_preview`, the warnings) and the apply (`_cascade_cash`, `_recompute_totals`),
        so the two agree. Read before the apply writes anything.

        An edit down of a non-cash order first hands back the money on its extra (`balance_returned`: every live
        non-reservation allocation, `money_allocations_on_payment`), so the payment `kept` only the card part; any
        other edit keeps all collected money. A paid order edited down keeps its payment at what was paid (audit)
        while the difference is booked back as credit, so what still pays for the order (`card_held`) subtracts what
        the order already gave back (`rebooked`, the same sum a cancel nets) and is never more than the order's total
        before the edit: the money is never counted twice, and an edit up after an edit down is billed.

        Where the grown extra is a cash amount (`grown_extra_is_cash`: CASH, Click, Payme, card) the payment's amount
        becomes `kept` plus what the new total needs over `card_held`, so after every edit it is the order's total
        plus `rebooked`. On a business account (and legacy points) it stays `max(new total, kept)` (owner Q1).

        Lock note: the preview reads this unlocked. The apply (`_cascade_cash`) calls it once, after re-reading the
        payment under `_lock_payment_to_write`, and stores it as `plan.paid_money`; the hand-back re-reads the
        allocations under the same lock.
        """
        payment = order.payment
        zero = Decimal("0.00")
        old_total = Decimal(str(order.total_amount or 0))
        collected = Decimal(str(payment.amount_collected or 0)) if payment is not None else zero
        returned = zero
        if payment is not None and payment.payment_method != PaymentMethod.CASH and new_total < old_total:
            returned = sum(
                (
                    Decimal(str(allocation.allocated_amount))
                    for allocation in self.cash_service.money_allocations_on_payment(payment.id)
                ),
                zero,
            )
        kept = collected - returned
        rebooked = self.cash_service.rebooked_credit_for_order(order.id)
        card_held = min(kept - rebooked, old_total)
        if payment is not None and grown_extra_is_cash(payment.payment_method):
            payment_amount = kept + max(zero, new_total - card_held)
        else:
            payment_amount = max(new_total, kept)
        owed = payment_amount - kept
        covered = zero
        if owed > zero and self.cash_service.credit_may_pay(payment):
            covered = min(owed, self.cash_service.estimate_settleable_credit_for_order(order) + returned)
        return PaidEditMoney(
            card_held=card_held,
            balance_returned=returned,
            credit_back=max(zero, card_held - new_total),
            owed=owed,
            covered=covered,
            to_pay=owed - covered,
            kept=kept,
            rebooked=rebooked,
            payment_amount=payment_amount,
        )

    @staticmethod
    def _paid_edit_action(money: PaidEditMoney, *, preview: bool) -> Optional[str]:
        """The action word of a paid order's edit, from its money (the existing vocabulary: the preview's words and
        the apply's differ for the same case)."""
        if money.owed > 0:
            if money.covered > 0 and money.to_pay <= 0:
                return "covered_by_prepayment_credit"
            if money.covered > 0:
                return "partially_covered_by_prepayment_credit"
            return "manual_cash_collection_required" if preview else "additional_cash_collection_required"
        if money.balance_returned + money.credit_back > 0:
            return "create_prepayment_credit" if preview else "prepayment_created"
        return "totals_only" if preview else "no_payment_adjustment_needed"

    def _compute_cascade_preview(self, order: Order, plan: OrderEditPlan) -> Dict[str, Any]:
        """Project per-cascade impacts for the preview screen — read-only."""
        total_delta = Decimal(str(plan.totals_after["total_amount"])) - Decimal(str(plan.totals_before["total_amount"]))

        # Payment side
        payment_summary: Dict[str, Any] = {
            "total_delta": float(total_delta),
            "direction": "increase" if total_delta > 0 else "decrease" if total_delta < 0 else "neutral",
            "action": None,
            "payment_method_original": (order.payment_method.value if order.payment_method else None),
        }
        new_total = Decimal(str(plan.totals_after["total_amount"]))
        if not self._settled_before_edit(order, new_total):
            # An unpaid order: the edit just re-prices the payment row; no cash event.
            payment_summary["action"] = "totals_only"
        else:
            # Even when the total does not move: a grown card order may still owe its extra, and the apply pays it
            # from balance the customer gained since (`_recompute_totals`), so the preview says so.
            # The money already on the order (`_paid_edit_money`, the apply's own arithmetic): an edit down
            # books credit back (a card is never refunded to the card) and hands back the balance on a grown
            # card order's extra; an edit up is a cash amount the customer's balance pays first (owner rule 3),
            # the rest collected at the door.
            money = self._paid_edit_money(order, new_total)
            payment_summary.update(money.summary())
            payment_summary["action"] = self._paid_edit_action(money, preview=True)

        # Loyalty side (preview): the purchase AquaCoins the edited order is counted on, by the award's own rule over
        # the projected lines and total (`_cascade_loyalty_earnings` reads the same off the stored order).
        old_earned = int(order.loyalty_points_earned or 0)
        new_earned_estimate = self._estimate_points_for_edited_order(order, plan)
        loyalty_summary = {
            "old_points_earned": old_earned,
            "new_points_earned": new_earned_estimate,
            "diff": old_earned - new_earned_estimate,
        }

        # Bottle side — only meaningful once the order is DELIVERED, to an
        # address (`_bottle_skip_reason`, the apply's gate too). Pre-delivery
        # edits make no balance change (the delivery flow credits the live
        # quantity), so the preview must show no bottle impact either.
        bottle_changes: List[Dict[str, Any]] = []
        if self._bottle_skip_reason(order) is None:
            for change in plan.item_changes:
                # Through the SSOT, not `returnable_bottles_per_unit` alone.
                # Reading the number by itself meant a product turned off via
                # `tracks_returnable_bottles` (the flag an admin actually
                # toggles) kept cascading here, so correcting a mis-flagged SKU
                # in the products table did not stop the bleeding on edits.
                if change.delta == 0 or change.product is None:
                    continue
                delta_bottles = change.product.returnable_bottles_for(change.delta)
                if delta_bottles == 0:
                    continue
                bottle_changes.append(
                    {
                        "product_id": change.product_id,
                        "product_name": change.product.name,
                        "delta_bottles": float(delta_bottles),
                    }
                )

        # The driver's trip: what the apply will book on it, from the apply's own reader.
        trip_effect = self._trip_effect_summary(self._trip_effect(order, plan), plan)

        # Corporate side (only meaningful for users with contracts)
        corporate_summary: Dict[str, Any] = {}
        if any(
            change.existing_item is not None and change.existing_item.contract_id is not None
            for change in plan.item_changes
        ):
            corporate_summary["adjustment_required"] = True

        return {
            "payment": payment_summary,
            "loyalty": loyalty_summary,
            "bottle_balance": {"changes": bottle_changes},
            "trip_effect": trip_effect,
            "corporate": corporate_summary,
            "session_reopened": {},  # populated during apply
        }

    def _estimate_points_for_edited_order(self, order: Order, plan: OrderEditPlan) -> int:
        try:
            eligible_amount = self.corporate_service.loyalty_eligible_amount(
                [
                    # An existing line keeps the contract it was booked under; a new one carries its own.
                    (
                        change.existing_item.contract_id if change.existing_item is not None else change.contract_id,
                        change.money().total_price,
                    )
                    for change in plan.item_changes
                    if change.direction != "remove"
                ],
                plan.totals_after["total_amount"],
            )
            return int(self.loyalty_service.calculate_points_for_purchase(order.user_id, int(eligible_amount)))
        except Exception:
            logger.exception("Failed to estimate loyalty points for preview")
            return 0

    # ---------------------------------------------------------------------
    # Cascade — apply
    # ---------------------------------------------------------------------

    def _apply_items(self, order: Order, plan: OrderEditPlan, actor_user_id: int) -> None:
        """Insert/update/delete OrderItem rows according to the plan.

        Deletion of OrderItems with active corporate-prepayment ledger rows
        would violate the non-cascading FK on ``corporate_prepayment_ledger
        .order_item_id``. We pre-flight check and null out those FKs (the
        audit trail is preserved via ``order_id``).
        """
        from business_app.models.corporate import CorporatePrepaymentLedger

        for change in plan.item_changes:
            if change.direction == "unchanged":
                continue
            if change.direction == "remove":
                # Null out FKs from CorporatePrepaymentLedger to allow the
                # delete; the ledger rows retain order_id for the audit trail.
                CorporatePrepaymentLedger.query.filter_by(order_item_id=change.existing_item.id).update(
                    {"order_item_id": None}, synchronize_session=False
                )
                # Through the loaded collection, not a bare `session.delete`: `_recompute_totals` sums
                # `order.order_items`, and a deleted row stays in a loaded collection until it expires,
                # so the stored total would still count the removed line. delete-orphan still deletes
                # the row (and its marking-code allocations) at the next flush.
                order.order_items.remove(change.existing_item)
                continue
            if change.direction == "add":
                money = change.money()
                new_item = OrderItem.from_priced_line(
                    order.id,
                    {
                        "product_id": change.product_id,
                        "quantity": change.new_quantity,
                        "unit_price": change.unit_price,
                        "discount_amount": money.discount_amount,
                        "total_price": money.total_price,
                        "contract_id": change.contract_id,
                        "contract_product_price_id": change.contract_product_price_id,
                        "courtesy_quantity": change.courtesy_quantity,
                        "courtesy_unit_price": change.courtesy_unit_price,
                    },
                )
                # Through the loaded collection, not a bare `session.add`: `_recompute_totals`
                # sums `order.order_items`, which already holds the pre-edit lines and would
                # never see a row only the session knows about, so the stored total would
                # leave the new line out.
                order.order_items.append(new_item)
                db.session.flush()
                change.existing_item = new_item
                continue
            # increase / decrease
            money = change.money()
            change.existing_item.quantity = change.new_quantity
            change.existing_item.discount_amount = money.discount_amount
            change.existing_item.total_price = money.total_price
            change.existing_item.courtesy_quantity = change.courtesy_quantity
            change.existing_item.courtesy_unit_price = change.courtesy_unit_price
        db.session.flush()

    @staticmethod
    def _stock_taken(order: Order) -> bool:
        """Whether the order's water stock is already off the shelf: a non-cash order's from CONFIRMED on, a cash
        order's at DELIVERED. Only then does an edit move it (`_cascade_inventory`)."""
        if order.payment_method == PaymentMethod.CASH:
            return order.status == OrderStatus.DELIVERED
        return order.status != OrderStatus.PENDING

    def _lock_product_rows(self, order: Order, plan: OrderEditPlan) -> None:
        """The edit's one product-lock pass (spec 2026-11-18 §6.20, lock order step 2), right after the Order row and
        the plan's blocking reasons, before `_apply_items` and every cascade: one id-ordered `lock_product_rows`
        statement over the rows the plan changes (delta != 0), then the availability of the accessories raised is asked
        again (`_stock_unavailable_reasons`, the plan's own rule) and a shortfall refuses the edit.

        * Every accessory row the plan changes, so the availability an accessory's stock gives is re-decided under its
          lock, serialized with a Delivered or a stock action on it. An accessory line the edit leaves as it is takes
          no lock: a trip open on a van locks the accessory rows before the driver's DeliveryPerson row, which this
          edit may already hold FOR KEY SHARE (`_lock_bound_driver`), so locking an unchanged pump would deadlock
          against it (preflight F1).
        * The water rows whose stock `_cascade_inventory` moves, only when it moves any (`_stock_taken`): water takes
          no lock it did not take before, only earlier.

        Taken before any Payment row, credit event, bottle scope or trip row, as every Delivered takes its own.
        """
        changed = {change.product_id for change in plan.item_changes if change.delta != 0}
        accessories = self._changed_accessories(plan)
        water = changed - accessories if self._stock_taken(order) else set()
        InventoryService.lock_product_rows(accessories | water)
        # The decisive check: the plan's was made before the lock, so it is made again now the rows are held.
        reasons = self._stock_unavailable_reasons(order, plan)
        if reasons:
            raise ValidationError("; ".join(reasons), error_code="ORDER_EDIT_BLOCKED")

    def _stock_unavailable_reasons(self, order: Order, plan: OrderEditPlan) -> List[str]:
        """`stock_unavailable: <product>` for every accessory the edit raises beyond what is sellable to this order
        (`check_product_availability`, the order's own units left out of the count): THE rule the plan (preview and
        apply) and the apply's re-check under the product lock all read. A line the edit lowers or keeps asks for
        nothing."""
        raised = [c for c in plan.item_changes if c.delta > 0]
        accessory_ids = set(InventoryService.accessory_ids(c.product_id for c in raised))
        wanted: Dict[int, int] = {}
        names: Dict[int, str] = {}
        for change in raised:
            if change.product_id in accessory_ids:
                wanted[change.product_id] = wanted.get(change.product_id, 0) + change.new_quantity
                names[change.product_id] = change.product.name
        return [
            f"stock_unavailable: {names[product_id]}"
            for product_id, quantity in wanted.items()
            if not self.inventory_service.check_product_availability(product_id, quantity, order.id).is_available
        ]

    @staticmethod
    def _van_shortfall(order: Order, plan: OrderEditPlan) -> List[Dict[str, Any]]:
        """Every accessory line, after the edit, that the free units of the van of the order's driver do not cover:
        `VanStockService.van_shortfall` over the edited lines (spec 2026-11-18 §6.14), `[{product_id, product_name,
        needed, free}]`. A warning, never a block: the office loads the van or moves the stop. [] for an order with no
        driver."""
        from business_app.services.van_stock_service import VanStockService

        delivery = order.delivery
        driver_id = delivery.delivery_person_id if delivery is not None else None
        lines = [(change.product, change.new_quantity) for change in plan.item_changes if change.direction != "remove"]
        return VanStockService.van_shortfall(driver_id, order, lines=lines)

    @staticmethod
    def _cash_only_addition_reason(order: Order, plan: OrderEditPlan) -> Optional[str]:
        """`cash_only_needs_cash_order: <products>` when the edit adds a cash-only product to a non-cash order, or
        raises one, and `door_cash_addition_allowed(order)` is False (spec 2026-11-18 §6.5 W5). The basket rule
        (`basket_rules`) decides which raised lines need the cash rail and whether the order's method is one; a
        line the edit lowers, removes or keeps asks for nothing. After delivery the accessories are left out: the plan
        already refuses them (`accessory_after_delivery`), so a raised pump is refused once, while any other cash-only
        line keeps W5 (spec 2026-12-04 O20, Q2)."""
        changes = [change for change in plan.item_changes if change.delta > 0]
        if plan.is_post_delivery:
            accessories = OrderEditService._changed_accessories(plan)
            changes = [change for change in changes if change.product_id not in accessories]
        raised = OrderEditService._projected_lines(changes)
        products = paid_products(raised)
        if method_allowed_for_basket(order.payment_method, products) or door_cash_addition_allowed(order):
            return None
        return f"cash_only_needs_cash_order: {', '.join(p.name for p in cash_only_products(products))}"

    @staticmethod
    def _changed_accessories(plan: OrderEditPlan) -> Set[int]:
        """The accessories among the products the plan changes (delta != 0)."""
        return set(InventoryService.accessory_ids(change.product_id for change in plan.item_changes if change.delta))

    def _cascade_inventory(self, order: Order, plan: OrderEditPlan) -> None:
        """Adjust Product.stock_quantity for confirmed/delivered orders.

        Pre-confirmed orders keep their Redis reservations — we leave those
        alone since they expire on TTL and won't affect DB stock. For orders
        already past CONFIRMED (non-cash) or DELIVERED (cash), DB stock was
        deducted; we apply the delta now.
        """
        adjustments: List[Dict[str, Any]] = []
        if not self._stock_taken(order):
            plan.cascade_summary["inventory"] = {"adjustments": [], "deferred": True}
            return

        # We bypass InventoryService.adjust_inventory (decorated with its own
        # commit) to stay inside the orchestrator's atomic boundary. Stock
        # delta is applied directly with row-level lock; the audit row is the
        # OrderEditHistory we write at the end of the transaction.
        #
        # Every water row below is already held, locked and re-read by `_lock_product_rows` before the edit wrote
        # anything, so the stock below is what the last writer committed (a Delivered that took this product's stock
        # while the edit waited included). The loop re-requests those rows in the same mode, so nothing upgrades a
        # product lock between these and the trip's. An accessory's number is the van-stock ledger's (spec 2026-11-18
        # §6.22): no order delta moves it, so its row is not asked for here.
        accessories = self._changed_accessories(plan)
        for change in plan.item_changes:
            if change.delta == 0 or change.product_id in accessories:
                continue
            product = (
                Product.query.with_for_update(**PRODUCT_ROW_LOCK).get(change.product_id)
                if change.product is None
                else Product.query.with_for_update(**PRODUCT_ROW_LOCK).get(change.product.id)
            )
            if product is None:
                raise ValidationError(f"product_not_found during inventory adjust: id={change.product_id}")
            # A marking-code product's stock is the code pool, which no order
            # delta may move. Skipping BEFORE the insufficiency test below is
            # deliberate: testing first would refuse a legitimate edit at zero
            # pool, and preview() never runs this method, so the refusal would
            # only surface on apply.
            if stock_owner(product) != "manual":
                continue
            stock_delta = -change.delta  # qty up → stock down, and vice versa
            new_stock = (product.stock_quantity or 0) + stock_delta
            if new_stock < 0:
                raise ValidationError(f"insufficient_stock: product {change.product_id} would go to {new_stock}")
            product.stock_quantity = new_stock
            if hasattr(product, "is_in_stock"):
                product.is_in_stock = new_stock > 0
            adjustments.append(
                {
                    "product_id": change.product_id,
                    "qty_delta": change.delta,
                    "stock_delta": stock_delta,
                    "new_stock": new_stock,
                }
            )
        db.session.flush()
        plan.cascade_summary["inventory"] = {"adjustments": adjustments}

    def _cascade_corporate(self, order: Order, plan: OrderEditPlan, actor_user_id: int) -> None:
        """Release old corporate-prepayment reserves and re-reserve / consume.

        Strategy: release_for_order() clears reserves still in RESERVE state
        (idempotent on already-released or already-consumed entries — they
        are skipped). After items are applied we call reserve_for_order()
        again, which keys on the NEW order_item.id and so will not double-up
        on still-existing reserves (skipped via existing-idempotency-key).
        For DELIVERED orders the corporate consume already happened; v1
        does NOT attempt to reverse consume entries — instead it records a
        warning that the consume snapshot is now stale.
        """
        has_corporate_lines = any(
            (change.existing_item is not None and change.existing_item.contract_id is not None)
            or (change.direction == "add" and change.contract_id is not None)
            for change in plan.item_changes
        )
        summary: Dict[str, Any] = {"adjusted": False}
        if not has_corporate_lines:
            plan.cascade_summary["corporate"] = summary
            return

        if plan.is_post_delivery:
            plan.warnings.append(
                "corporate_consume_stale: delivered order had corporate CONSUME entries "
                "that will NOT be reversed automatically in v1 — finance must reconcile manually."
            )
            summary["adjusted"] = False
            summary["manual_reconciliation_required"] = True
        else:
            released = self.corporate_service.release_for_order(
                order_id=order.id,
                reason=f"Order edit by user {actor_user_id}",
                actor_user_id=actor_user_id,
            )
            reserved = self.corporate_service.reserve_for_order(
                order_id=order.id,
                actor_user_id=actor_user_id,
            )
            summary["adjusted"] = True
            summary["released_count"] = len(released or [])
            summary["reserved_count"] = len(reserved or [])
        plan.cascade_summary["corporate"] = summary

    @staticmethod
    def _frozen_bottle_scope(order: Order):
        """The scope the DELIVERY this edit corrects was booked to — FROZEN.

        A correction belongs to the EPISODE it corrects, not to today's
        geography. Re-resolving the place live means an edit to an already
        DELIVERED order books into whatever place the address belongs to NOW: if
        the address joined a shared place after the delivery, the correction
        lands in the coworkers' pool; if it left one, the correction lands in
        the departed address's own scope while the original delivery stays in
        the place. Either way the `+n` and the `-n` of one physical handover sit
        in two different ledgers.

        This is the same policy `bottle_fines` has always had (frozen at issue
        time), and the two are now consistent: the lifecycle CARRIES frozen
        references — `absorb_address_into_group` and
        `release_group_history_to_address` re-stamp `bottle_fines` alongside
        `bottle_ledger` — so freezing does not strand anything a live place
        still owns.

        Returns None when the order has no `delivery:{id}` ledger row (an edit
        to an order whose delivery booked no bottles). There is then no episode
        to belong to, and the caller resolves live.

        THE ARM THAT USED TO BE UNBOOKABLE — a frozen scope whose group has since
        DISSOLVED onto a DIFFERENT survivor — now FOLLOWS the place's history
        instead of refusing. The delivery row still carries a group whose balance
        row was deleted, and booking THERE would re-mint the orphan §7.3's
        dissolve exists to eliminate; `address_groups.dissolved_onto_address_id`
        records which address that place was released onto, so
        `resolve_frozen_scope_for_write` re-resolves that address's LIVE scope —
        the scope that actually holds the crates — and the correction lands where
        the delivery's bottles went. RUNG 1 comes with it, on both addresses in
        one ascending statement, which is why this is called BEFORE
        `_cascade_bottle`'s own acquisition rather than after it.

        THE REFUSAL STAYS for the case that genuinely has no destination: a place
        that dissolved before the pointer column existed and whose audit row
        could not be backfilled, or one whose survivor address has since been
        deleted (the FK is ON DELETE SET NULL). Inventing a scope for those would
        be the silent corruption the refusal was introduced to replace.
        """
        entry = (
            BottleLedger.query.filter_by(idempotency_key=f"delivery:{order.id}").order_by(BottleLedger.id.asc()).first()
        )
        if entry is None:
            return None
        target = BottleTrackingService.resolve_frozen_scope_for_write(entry.address_id, entry.address_group_id)
        if target.unreachable:
            raise ValidationError(
                f"Order #{order.id} was delivered to a place that has since been "
                "dissolved with no forwarding address; its bottle correction has "
                "nowhere to be booked",
                error_code="BOTTLE_CORRECTION_SCOPE_NOT_LIVE",
            )
        return target

    def _cascade_bottle(self, order: Order, plan: OrderEditPlan, actor_user_id: int) -> None:
        """Apply forward-dated customer-balance adjustments + the trip's re-tally.

        For each product that affects bottle count and has a non-zero delta:
          1. Compute bottle delta = `Product.returnable_bottles_for(qty_delta)`.
          2. Write a BottleLedger ADMIN_ADJUSTMENT entry for the customer.
        Then the trip the order is bound to, by what the edit changes on it (`_trip_effect`, the preview's reader):
        a CLOSED/FORCE_CLOSED trip is reopened (BottleTrackingService.reopen_session), and its 18.9 L and unit lines'
        Delivered tallies are added to, both only when that change is not zero. The trip is then ready for the driver
        to re-close and admin to verify. An edit that changes nothing on the trip neither reopens it nor is refused.
        """
        # The customer's bottle balance and the trip must only move when the
        # order is actually DELIVERED. For pre-delivery edits (PENDING/CONFIRMED/
        # PREPARING/OUT_FOR_DELIVERY) the delivery flow
        # (OrderService._handle_status_change_actions → record_bottles_delivered)
        # credits calculate_bottles_for_order(order), which reads the *live*
        # (already-edited) item quantities. Adjusting here would double-count
        # the delta.
        skipped = self._bottle_skip_reason(order)
        if skipped is not None:
            plan.cascade_summary["bottle"] = {"adjustments": [], "skipped": skipped}
            return

        # RUNG 1 of the bottle ladder, taken HERE — at the start of the bottle
        # work — and never at the top of `apply_edit`. Hoisting it above
        # `_lock_payment_rows` builds a brand-new cross-resource deadlock against
        # the delivery path; see the comment in `apply_edit` and the pins in
        # tests/integration/test_bottle_place_lock_order.py.
        #
        # THE FUNNEL GOES FIRST, and the order is load-bearing. When the frozen
        # place has DISSOLVED, `resolve_frozen_scope_for_write` must lock THIS
        # address and the dissolve's SURVIVOR in ONE ascending statement (spec
        # §5.2). Taking `addresses(anchor)` here and letting the funnel take
        # `addresses(survivor)` afterwards is a textbook ABBA against the
        # lifecycle, which takes its whole member set ascending — it deadlocks
        # for real the moment `survivor_id < anchor_id`. `_frozen_bottle_scope`
        # already takes rung 1 on the anchor on every arm that returns a target,
        # so the explicit acquisition below is for the ONE arm that returns None
        # (an order whose delivery booked no bottles, hence no frozen episode
        # and nothing for the funnel to resolve).
        target = self._frozen_bottle_scope(order)
        if target is None:
            self.bottle_service.resolve_scope_for_write(order.delivery_address_id)

        # UNWRAP the funnel's answer. `FrozenScopeTarget` carries a scope AND an
        # attribution address, and they are ONE fact, not two: an address scope's
        # ledger predicate is `address_id = X AND address_group_id IS NULL`, so
        # writing the survivor's scope while attributing the row to the anchor
        # would put the entry and the balance it moves in two different scopes.
        # `audit()` keeps the door the episode actually came through — empty
        # unless the write was forwarded past a dissolve.
        frozen_scope = target.scope if target is not None else None
        booking_address_id = target.address_id if target is not None else order.delivery_address_id
        forwarding_audit = target.audit() if target is not None else {}

        adjustments: List[Dict[str, Any]] = []

        for change in plan.item_changes:
            # Same SSOT as the preview above and as the delivery-time booking,
            # so a line that previewed "no bottle impact" cannot write a ledger
            # row on apply.
            if change.delta == 0 or change.product is None:
                continue
            bottle_delta = change.product.returnable_bottles_for(change.delta)
            if bottle_delta == 0:
                continue
            # The customer's balance moves by +bottle_delta when we deliver
            # more bottles (they now hold more bottles), and -bottle_delta
            # when we deliver fewer. We write the ADMIN_ADJUSTMENT entry via
            # the internal _create_ledger_entry helper — the public
            # admin_adjust_balance is decorated with @transactional and would
            # commit prematurely inside our orchestrator's atomic boundary.
            try:
                ledger_entry = self.bottle_service._create_ledger_entry(
                    user_id=order.user_id,
                    address_id=booking_address_id,
                    event_type=BottleLedgerEventType.ADMIN_ADJUSTMENT,
                    quantity=bottle_delta,
                    actor_user_id=actor_user_id,
                    order_id=order.id,
                    notes=(
                        f"Order #{order.id} edit: product {change.product_id} qty "
                        f"{change.old_quantity} → {change.new_quantity}"
                    ),
                    scope=frozen_scope,
                    metadata={
                        "source": "order_edit",
                        "product_id": change.product_id,
                        **forwarding_audit,
                    },
                )
            except ValidationError:
                raise
            except Exception as exc:
                logger.exception("Bottle adjust failed for order edit")
                raise ValidationError(f"Bottle adjust failed for product {change.product_id}: {exc}") from exc

            adjustments.append(
                {
                    "product_id": change.product_id,
                    "bottle_delta": float(bottle_delta),
                    "ledger_id": getattr(ledger_entry, "id", None),
                }
            )

        # The trip, after the customer's ledger: its row is locked here, when the edit changes it, after the balance
        # row the ledger loop locked, as a Delivered goes (balance -> trip; the other way round the two deadlocked).
        # What the apply does to the trip is decided on that locked read; the plan's copy was read before the lock.
        # `reopen_session` refuses (409 BOTTLE_SESSION_ACTIVE_CONFLICT) while the driver is on another trip, the
        # preview's `reopen_refusal`.
        effect = self._trip_effect(order, plan, lock=True)
        plan.cascade_summary["trip_effect"] = self._trip_effect_summary(effect, plan)
        session = effect.session
        if effect.reopens:
            self.bottle_service.reopen_session(
                session_id=session.id,
                actor_user_id=actor_user_id,
                reason=f"Order #{order.id} edit cascade",
                commit=False,
            )
            plan.cascade_summary["session_reopened"]["bottle_session_id"] = session.id
            plan.cascade_summary["session_reopened"]["bottle_driver_user_id"] = session.driver_user_id
        if effect.any:
            # One tally of the whole effect: a negative delta gives bottles or units back (never below 0). Added in
            # SQL, like every Delivered: the trip may be taking a crew member's delivery right now.
            self.bottle_service.add_to_session_tallies(session, delivered=int(effect.bottles), units=effect.units)

        plan.cascade_summary["bottle"] = {
            "adjustments": adjustments,
            "affected_session_id": session.id if session is not None else None,
        }

        # Also reopen the driver's CASH session if closed AND this is a
        # delivered cash order whose total changed — the cash collection
        # event for the prepayment refund (cascade_cash) writes into the
        # session. We handle the actual reopen + audit there to keep the
        # responsibility per-cascade.

    @staticmethod
    def _edit_number(order: Order) -> int:
        """Which history row of the order this apply writes at its end: the n-th. It names the apply in its refund
        credit's idempotency key, so a second edit that lowers the order by the same amount books its own credit (a
        key of order and amount handed it the first edit's), while the same apply always computes the same key.

        Counted under the order row lock every apply takes before it plans, so the previous apply's row is committed
        and counted; history rows are only ever added (an address change adds one too), so no later apply of this
        order gets the same number.
        """
        return OrderEditHistory.query.filter_by(order_id=order.id).count() + 1

    def _cascade_cash(self, order: Order, plan: OrderEditPlan, actor_user_id: int) -> None:
        """Apply cash-side changes for an order whose payment holds money (`_settled_before_edit`). The figures are
        `_paid_edit_money`'s, the preview's own, computed once here under the payment's lock and kept as
        `plan.paid_money` for `_recompute_totals`:

          - an edit down of a grown card order first hands the balance (and door cash) on its extra back, each
            allocation to its own event, newest first; every edit that hands money back (that hand-back or the refund
            below) then re-prices the payment to `payment_amount`, so the refund finds nothing owed on its own order;
            then
          - what the order no longer needs of the money it holds becomes a customer prepayment credit
            ``CashCollectionEvent(amount=credit_back, source=ADMIN_ADJUSTMENT, driver_cash_session_id=None)``,
            flow ``order_edit_refund``. Future cash orders auto-apply it. Card payments are NOT refunded to the
            original card (the Tax Committee / marking-code golden rule: we do the trick on our side, not at the
            gateway);
          - an edit up writes only the summary here: `_recompute_totals` re-prices the payment to `payment_amount`
            (an edit up after an edit down bills what the new total needs over the money the order did not give
            back) and pays the extra from the customer's balance first (owner rule 3); the rest is collected at the
            door, or stays a debt once delivered.

        For unpaid orders (PENDING / CONFIRMED pre-payment), there's no
        collected cash to reconcile against — the Payment.amount is
        re-priced in ``_recompute_totals`` and we exit here as a no-op.
        """
        cash_summary: Dict[str, Any] = {"action": None}
        total_delta = Decimal(str(plan.totals_after["total_amount"])) - Decimal(str(plan.totals_before["total_amount"]))

        new_total = Decimal(str(plan.totals_after["total_amount"]))
        # Unpaid pre-delivery edits are handled by simply re-pricing Payment.amount in _recompute_totals.
        if not self._settled_before_edit(order, new_total):
            if total_delta != 0:
                cash_summary["action"] = "no_payment_adjustment_needed"
                cash_summary["amount"] = float(total_delta)
            plan.cascade_summary["cash"] = cash_summary
            return
        # A settled order is accounted even when its total does not move: a grown card order may still owe its
        # extra, which `_recompute_totals` pays from balance gained since, so the summary must carry it.

        # The Order rows (`_lock_settlement_orders`) and the payment (`_lock_payment_rows`) are already held: this
        # re-reads the payment under its lock (a re-request), so the money below is computed from the row as it is.
        payment = self._lock_payment_to_write(order.payment) if order.payment is not None else None
        money = self._paid_edit_money(order, new_total)
        plan.paid_money = money
        cash_summary.update(money.summary())
        cash_summary["action"] = self._paid_edit_action(money, preview=False)
        cash_summary["amount"] = float(money.credit_back if total_delta < 0 else total_delta)

        if money.balance_returned > 0:
            # Each reversal writes its event row (`_add_unapplied`), so they go in the order events are locked
            # everywhere (`_lock_credit_events_by_ids`: event id ascending); every allocation is reversed, so the
            # order changes nothing else.
            allocations = self.cash_service.money_allocations_on_payment(payment.id)
            for allocation in sorted(allocations, key=lambda row: (row.cash_collection_event_id, row.id)):
                self.cash_service.reverse_allocation_to_payment(
                    allocation.id,
                    reversed_by_user_id=actor_user_id,
                    reason=f"Order {order.order_number} edited down; handed back to the customer's balance",
                    commit=False,
                )
        completes_part_paid_cash = (
            payment is not None
            and payment.payment_method == PaymentMethod.CASH
            and payment.status == PaymentStatus.PARTIALLY_PAID
        )
        if money.balance_returned > 0 or money.credit_back > 0 or completes_part_paid_cash:
            # Re-priced BEFORE the refund is posted, on every edit that hands money back: the refund event must find
            # nothing owed on its own order. A grown card order whose extra is still owed would otherwise take the
            # refund onto its own stale extra (the allocator pays the current order's receivable first), and a held
            # one would be refused as a collection paying a held order. The payment row is already held
            # (`_lock_payment_to_write` above), so this takes no new lock; `_recompute_totals` writes the same amount.
            # A part-paid cash order edited to or below its collected money completes here (the exact-amount edit
            # hands nothing back but still completes), so its collector is stamped; one that gave credit back and still
            # owes is re-priced to the extra it really owes.
            payment.amount = money.payment_amount
            self.cash_service.sync_repriced_payment_projection(payment, fallback_collector_user_id=actor_user_id)
            db.session.flush()
            if completes_part_paid_cash:
                # A balance reservation held since booking may now exceed what the order still owes (nothing, once
                # it is paid): what no longer fits goes back to the customer's free balance, as on an unpaid edit
                # (`_recompute_totals`). Credit events are written after the trip (THE lock order, rung 8).
                self.cash_service.trim_reserved_prepayment_to_capacity(payment, actor_user_id=actor_user_id)

        if money.credit_back > 0:
            # The driver's cash session is NOT touched: the original collection is settled history (reflected in
            # existing CashCollectionAllocation rows that we leave intact). For card-paid orders we also leave the
            # card gateway transaction alone — the customer credit lives purely on our side, usable on future CASH
            # orders.
            refund_amount = money.credit_back
            try:
                event = self.cash_service.post_collection(
                    customer_id=order.user_id,
                    amount=refund_amount,
                    source=CashCollectionSource.ADMIN_ADJUSTMENT,
                    recorded_by_user_id=actor_user_id,
                    order_id=order.id,
                    driver_cash_session_id=None,
                    notes=(
                        f"Order #{order.id} edit refund: total dropped by "
                        f"{refund_amount} (payment_method={order.payment_method.value
                                                           if order.payment_method
                                                           else 'unknown'
                                                           })"
                    ),
                    # THE FLOW MARKER, not decoration. This event is money the
                    # business already holds being re-booked as customer credit,
                    # so two surfaces must be able to recognise it:
                    # `CashCollectionService.credit_customer_for_dead_order_prepayment`
                    # nets it out (or a later cancel pays the customer twice),
                    # and the financial summary excludes its allocations from
                    # cash revenue (or the same money counts twice in
                    # `total_revenue`). See CUSTOMER_CREDIT_REBOOK_FLOWS.
                    proof_data={
                        "flow": "order_edit_refund",
                        "payment_id": order.payment.id if order.payment else None,
                        "order_id": order.id,
                    },
                    idempotency_key=f"order_edit_refund:{order.id}:edit:{self._edit_number(order)}",
                    commit=False,
                )
            except Exception as exc:
                logger.exception("post_collection failed during order edit cash cascade")
                raise ValidationError(f"Cash prepayment write failed: {exc}") from exc
            cash_summary["event_id"] = getattr(event, "id", None)

        if total_delta < 0:
            cash_summary["payment_method_original"] = order.payment_method.value if order.payment_method else None
        if money.to_pay > 0:
            plan.warnings.append(
                f"additional_cash_collection_required: customer owes {money.to_pay} extra"
                + (f" after applying {money.covered} prepayment credit" if money.covered > 0 else "")
                + " — settle it at the door or via the Record Personal Card Payment / cash-collection flow."
            )
        plan.cascade_summary["cash"] = cash_summary

    def _cascade_loyalty(self, order: Order, plan: OrderEditPlan) -> None:
        """The redeemed side of the loyalty cascade (``loyalty_points_used``): if the new subtotal can no longer absorb
        the original redemption, return the unused portion to the customer's wallet as an ADJUSTMENT credit. Runs
        before `_recompute_totals`, which writes the new count. The earned side is `_cascade_loyalty_earnings`."""
        loyalty_summary: Dict[str, Any] = {"applied": False}

        # --- Redemption side ---
        # Loyalty is rewards-only, so the projection never reduces
        # loyalty_points_used and this refund is inert (points_to_refund == 0).
        # Kept defensively for any legacy order carrying a non-zero redemption.
        old_points_used = int(order.loyalty_points_used or 0)
        new_points_used = int(plan.totals_after.get("loyalty_points_used", old_points_used))
        points_to_refund = old_points_used - new_points_used
        if points_to_refund > 0:
            # Credit the user's wallet with the unused redemption. We use
            # reverse_earnings with new=0 in award direction by passing
            # old/new flipped — but simpler: create an ADJUSTMENT credit via
            # the same primitive, treating it as "old=0 → new=N" award.
            refund_result = self.loyalty_service.reverse_earnings(
                user_id=order.user_id,
                order_id=order.id,
                old_points_earned=0,
                new_points_earned=points_to_refund,
                clamp=False,
                description=f"Order #{order.id} edit: refund of unused redeemed points",
                commit=False,
            )
            loyalty_summary["redemption_refund"] = {
                "points_refunded": points_to_refund,
                "old_points_used": old_points_used,
                "new_points_used": new_points_used,
                "transaction_id": refund_result.get("transaction_id"),
            }

        plan.cascade_summary["loyalty"] = loyalty_summary

    def _cascade_loyalty_earnings(self, order: Order, plan: OrderEditPlan) -> None:
        """The earned side of the loyalty cascade, on the edited order (after `_recompute_totals`, outside
        `OrderService.purchase_award_deferred`):

        - an order that earned its purchase AquaCoins before this edit is re-quoted by the award's own rule
          (`CorporateContractService.get_loyalty_eligible_amount_for_order`) and the difference clamp-clawed back or
          granted, silently: the customer was told the award once;
        - any other order goes through the award's guard (`OrderService.maybe_award_purchase_points`): one this edit
          left delivered and fully paid earns now, on its edited total, and is told that number once; one that is not
          yet both earns later, on the edge that completes it.
        """
        loyalty_summary: Dict[str, Any] = plan.cascade_summary.setdefault("loyalty", {"applied": False})
        # Earned before this edit: its purchase award, or AquaCoins an earlier edit granted as an ADJUSTMENT (an
        # edit before D1 re-quoted a paid order that never earned from 0). Only the award and this re-quote write
        # `loyalty_points_earned`, so a positive figure is AquaCoins the customer holds for this order.
        if not (self.loyalty_service.has_purchase_award(order.id) or int(order.loyalty_points_earned or 0) > 0):
            from business_app.services.order_service import OrderService

            OrderService().maybe_award_purchase_points(order, commit=False)
            if self.loyalty_service.has_purchase_award(order.id):
                awarded = int(order.loyalty_points_earned or 0)
                loyalty_summary["applied"] = True
                loyalty_summary["earnings"] = {
                    "applied": True,
                    "awarded": True,
                    "old_points_earned": 0,
                    "new_points_earned": awarded,
                    "award": awarded,
                }
            else:
                loyalty_summary["earnings"] = {"applied": False, "deferred": True}
            return

        old_points = int(order.loyalty_points_earned or 0)
        eligible_amount = self.corporate_service.get_loyalty_eligible_amount_for_order(order)
        new_points = self.loyalty_service.calculate_points_for_purchase(order.user_id, int(eligible_amount))

        result = self.loyalty_service.reverse_earnings(
            user_id=order.user_id,
            order_id=order.id,
            old_points_earned=old_points,
            new_points_earned=int(new_points),
            clamp=True,
            commit=False,
        )
        order.loyalty_points_earned = int(new_points)
        loyalty_summary["applied"] = True
        loyalty_summary["earnings"] = {
            "applied": True,
            "old_points_earned": old_points,
            "new_points_earned": int(new_points),
            "clawback": result.get("clawback", 0),
            "uncollectible": result.get("uncollectible", 0),
            "award": result.get("award", 0),
            "transaction_id": result.get("transaction_id"),
        }
        plan.cascade_summary["loyalty"] = loyalty_summary

    def _lock_payment_rows(self, order: Order, plan: OrderEditPlan) -> None:
        """The Payment rows the cash cascade and `_recompute_totals` of an order whose payment holds money
        (`_settled_before_edit`) may write, before `_cascade_bottle` takes the bottle scope and the trip: the refund's
        batch (`lock_order_settlement_candidates` with ADMIN_ADJUSTMENT, the batch `_cascade_cash`'s refund post walks,
        this order's own payment in it), in one id-ordered statement. Every later lock of these rows (the hand-back's,
        the refund post's, the re-price's) is then a re-request. An unpaid order's payment is locked by
        `_recompute_totals` alone, after the trip, under this order's row held since the entry. A no-op on SQLite."""
        if order.payment is not None and self._settled_before_edit(
            order, Decimal(str(plan.totals_after["total_amount"]))
        ):
            self.cash_service.lock_order_settlement_candidates(order, source=CashCollectionSource.ADMIN_ADJUSTMENT)

    @staticmethod
    def _lock_payment_to_write(payment: Payment) -> Payment:
        """Re-read the edited order's payment under its row lock, where `_recompute_totals` writes it.

        `_load_order` read the payment in the statement that locked the order row, and that statement may have
        waited: a debt payment allocated to this order holds the order row (its allocation's foreign-key check takes
        FOR KEY SHARE) until it commits. The statement then returns the payment as it was before that commit, so a
        figure computed from it re-bills what the driver just collected. `populate_existing` makes the lock refresh
        the object the order already holds. Taken by `_cascade_cash` on every order whose payment holds money, before
        it computes the apply's money (a re-request of the row `_lock_payment_rows` took before the trip), and by
        `_recompute_totals` when the edit re-prices the payment (an unpaid order whose total changed, where that
        UPDATE took the row's lock); an unpaid order's edit that leaves the row alone locks nothing new.
        FOR NO KEY UPDATE (`key_share=True`), the mode that UPDATE takes: a plain FOR UPDATE would also block the
        foreign-key checks of rows inserted under this payment (allocations, transactions, fiscalizations).
        """
        return (
            Payment.query.filter_by(id=payment.id).with_for_update(of=Payment, key_share=True).populate_existing().one()
        )

    def _recompute_totals(self, order: Order, plan: OrderEditPlan, actor_user_id: int) -> None:
        """Recompute order.subtotal and total_amount from current items.

        Also applies the clamped ``loyalty_points_used`` from the plan
        (so the projected total matches what gets persisted) and updates
        the Payment row's amount / outstanding_amount where appropriate.
        """
        # Apply the (possibly clamped-down) redemption count before calling
        # calculate_total — otherwise calculate_total uses the stale old
        # value and the total can go negative.
        if "loyalty_points_used" in plan.totals_after:
            order.loyalty_points_used = int(plan.totals_after["loyalty_points_used"])
        # The re-quoted tier discount the admin confirmed (`_project_totals_after`), not the stored one.
        order.tier_discount = Decimal(str(plan.totals_after["tier_discount"]))

        db.session.flush()
        order.calculate_total()

        payment: Optional[Payment] = order.payment
        if payment is None:
            db.session.flush()
            return

        new_total = Decimal(str(order.total_amount or 0))
        # The payment already holds money: `_cascade_cash` computed the apply's money (the anchor the preview reads,
        # `_settled_before_edit`) and kept it; an unpaid order has none.
        money = plan.paid_money
        settled = money is not None
        # An unpaid order's re-price writes its row: read it again, fresh, under that write's lock. On a settled order
        # `_cascade_cash` already re-read it under that lock, so this is a re-request of a row the edit holds.
        unlocked_collected = Decimal(str(payment.amount_collected or 0))
        reprices = (
            money.payment_amount > unlocked_collected or money.payment_amount != Decimal(str(payment.amount or 0))
            if settled
            else new_total != Decimal(str(payment.amount or 0))
        )
        if reprices:
            payment = self._lock_payment_to_write(payment)
        collected = Decimal(str(payment.amount_collected or 0))

        # Unpaid (PENDING / CONFIRMED before payment): payment hasn't been
        # collected yet, so we can freely re-price the row to the new total.
        if not settled:
            payment.amount = new_total
            payment.outstanding_amount = max(Decimal("0.00"), new_total - collected)
            # Keep the de-dup identity in sync with the new attempt scope —
            # a stale key would let a later create_payment miss this row.
            if payment.user_id is not None and payment.payment_method is not None:
                payment.idempotency_key = Payment.compute_idempotency_key(
                    order_id=payment.order_id,
                    user_id=payment.user_id,
                    amount=new_total,
                    payment_method=payment.payment_method,
                )
            db.session.flush()
            # A live prepaid_reservation may now exceed what this order can
            # still absorb (edited DOWN below the reserved amount). Trim it to
            # the new capacity so the excess goes back to the customer's
            # available balance instead of staying locked, invisible, against
            # an order too small to ever consume it.
            self.cash_service.trim_reserved_prepayment_to_capacity(payment, actor_user_id=actor_user_id)
            self.cash_service.settle_reserved_prepayment_if_covered(payment, actor_user_id=actor_user_id)
            db.session.flush()
            return

        # The payment holds money (paid cash post-delivery, a card-paid order in any status, a card order that
        # grew after it was paid, or a part-paid cash order edited to or below the money it took, or that already gave
        # credit back):
        #   - the payment's amount is `_paid_edit_money`'s `payment_amount`: an edit down keeps it at what it holds
        #     (audit trail; the credit `_cascade_cash` booked carries the difference), and an edit up adds what the
        #     new total needs over the money the order did not give back (on a business account: the new total,
        #     never below what it holds, owner Q1);
        #   - whatever that leaves outstanding is the extra, a cash amount (owner rule 3): settle it from the
        #     customer's own credit first (available prepayment + this order's own over-collection reserved
        #     elsewhere; `credit_may_pay` says which payments it may pay). Any uncovered remainder stays
        #     outstanding for the door or the cash flow. We do NOT re-charge the card gateway, and the card part
        #     and its fiscal record are untouched (an allocation raises `amount_collected` only).
        collected_before = collected
        payment.amount = money.payment_amount
        db.session.flush()
        # sync_payment_projection is the SSOT for outstanding/status/is_paid: re-derive them for the new amount (so a
        # still-unpaid remainder no longer reads as a "paid" order with a positive outstanding).
        self.cash_service.sync_payment_projection(payment)
        if Decimal(str(payment.outstanding_amount or 0)) > 0:
            self.cash_service.settle_payment_from_customer_credit(payment, actor_user_id=actor_user_id)
        # The apply's truth replaces the estimate `_cascade_cash` wrote from `_paid_edit_money`: what the balance
        # really paid and what is really left to collect (they match unless the balance moved in between). The
        # extra and the action word are re-derived from the same truth, so the row never reads "covered" with
        # nothing applied.
        cash_summary = plan.cascade_summary.get("cash")
        if cash_summary and "prepayment_credit_applied" in cash_summary:
            covered = max(Decimal("0.00"), Decimal(str(payment.amount_collected or 0)) - collected_before)
            to_pay = net_open_receivable_amount(payment)
            balance_returned = Decimal(str(cash_summary["balance_returned"]))
            truth = PaidEditMoney(
                card_held=collected_before,
                balance_returned=balance_returned,
                credit_back=Decimal(str(cash_summary["prepayment_amount"])) - balance_returned,
                owed=covered + to_pay,
                covered=covered,
                to_pay=to_pay,
                kept=money.kept,
                rebooked=money.rebooked,
                payment_amount=money.payment_amount,
            )
            cash_summary.update(truth.summary())
            cash_summary["action"] = self._paid_edit_action(truth, preview=False)

        db.session.flush()
