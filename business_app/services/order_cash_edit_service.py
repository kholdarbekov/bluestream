"""Admin order-level correction of driver-collected cash (72h window).

Order-scoped façade over CashCollectionService.adjust_event_amount: an admin
corrects the cash recorded for a delivered COD order; the correction cascades
through the existing event ledger (void + replace), payment projection,
customer prepayment credit, the driver cash session, and the denormalized
mirrors. Only the order-level event resolution, the 72h window guard, the
closed/verified-session reopen, and the preview are new here.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from flask import current_app

from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, DriverCashSession
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.driver_reconciliation_service import CashFigures, DriverReconciliationService
from business_app.utils.audit_logger import AuditEventType, AuditSeverity, audit_logger
from business_app.utils.cod_cap import cod_cap_reached
from business_app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from business_app.utils.order_timing import delivered_at_utc
from business_app.utils.payment_projection import net_open_receivable_amount
from business_app.utils.transactions import atomic_transaction
from shared.enums import CashCollectionSource, OrderStatus, PaymentMethod

DEFAULT_CASH_EDIT_WINDOW_HOURS = 72

# Statuses the admin order-edit path can adjust directly (no reopen). Wider than
# CashCollectionService.ADJUSTABLE_SESSION_STATUSES because the common same-day
# case is an OPEN session, and a reopened verified/resolved session is OPEN too.
_DIRECT_ADJUSTABLE = frozenset({"open", "submitted", "partial", "mismatch", "overdue"})
# Finalized statuses we auto-reopen (-> open) before adjusting.
_REOPEN_REQUIRED = frozenset({"verified", "resolved"})
# Status set passed to adjust_event_amount (post-reopen everything is in here).
_ADMIN_ADJUSTABLE = _DIRECT_ADJUSTABLE


@dataclass
class CashEditPlan:
    order_id: int
    current_collected: Decimal
    new_amount: Decimal
    order_total: Decimal
    applied_to_order: Decimal
    projected_outstanding: Decimal
    projected_payment_status: str
    customer_credit_delta: Decimal
    session_id: Optional[int]
    session_status: Optional[str]
    session_will_reopen: bool
    blocking_reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def is_editable(self) -> bool:
        return not self.blocking_reasons

    def to_summary(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "current_collected": float(self.current_collected),
            "new_amount": float(self.new_amount),
            "order_total": float(self.order_total),
            "applied_to_order": float(self.applied_to_order),
            "projected_outstanding": float(self.projected_outstanding),
            "projected_payment_status": self.projected_payment_status,
            "customer_credit_delta": float(self.customer_credit_delta),
            "session_id": self.session_id,
            "session_status": self.session_status,
            "session_will_reopen": self.session_will_reopen,
            "is_editable": self.is_editable,
            "blocking_reasons": self.blocking_reasons,
            "warnings": self.warnings,
        }


@dataclass
class CashEditResult:
    order_id: int
    replacement_event_id: int
    summary: Dict[str, Any]
    warnings: List[str]
    post_commit_dispatch: List[Tuple[str, Tuple, Dict]] = field(default_factory=list)


class OrderCashEditService:
    """Order-level admin correction of driver-collected cash."""

    def __init__(
        self,
        *,
        cash_service: Optional[CashCollectionService] = None,
        recon_service: Optional[DriverReconciliationService] = None,
    ) -> None:
        self.cash_service = cash_service or CashCollectionService()
        self.recon_service = recon_service or DriverReconciliationService()

    # ---- window ----
    def _window_hours(self) -> int:
        return int(
            current_app.config.get("CASH_EDIT_WINDOW_HOURS", DEFAULT_CASH_EDIT_WINDOW_HOURS)
            or DEFAULT_CASH_EDIT_WINDOW_HOURS
        )

    # ---- event resolution ----
    def _event_query(self, order_id: int):
        return CashCollectionEvent.query.filter(
            CashCollectionEvent.order_id == order_id,
            CashCollectionEvent.source == CashCollectionSource.DELIVERY_COMPLETION,
            CashCollectionEvent.voided_at.is_(None),
        )

    def _resolve_event(self, order: Order, reasons: List[str]) -> Optional[CashCollectionEvent]:
        events = self._event_query(order.id).all()
        if len(events) == 0:
            reasons.append("no_cash_collection_recorded")
            return None
        if len(events) > 1:
            reasons.append("multiple_cash_events - use the cash reconciliation tool to adjust the specific event")
            return None
        return events[0]

    # ---- gating metadata for the order-detail screen ----
    def get_edit_metadata(self, order: Order) -> Dict[str, Any]:
        """The order detail's "Edit collected cash" flags.

        ``collected_cash_edit_block_code`` says why an edit that would otherwise be open is not:
        ``event_funds_prepayment_return`` when a live prepayment return drew on the order's cash event
        (§4.3a, the same ``live_payout_ids_for_event`` read every correction guard uses), so the screen can
        say "undo the return first". None otherwise, including when the window or the event count already
        rules the edit out: undoing the return would not bring it back then.

        ``collected_cash_edit_min_amount`` is the lowest amount the edit accepts while a claim waits on the event's
        trip (``expense_floor``), so the dialog can say so before the preview refuses; None when any amount from 0
        goes. A correction upwards is always allowed, so it never sets the block code.
        """
        is_cod = order.payment_method == PaymentMethod.CASH
        delivered = order.status == OrderStatus.DELIVERED
        if not (is_cod and delivered):
            return {
                "is_collected_cash_editable": False,
                "collected_cash_edit_block_code": None,
                "collected_cash_edit_window_remaining_hours": None,
                "collected_cash_event_amount": None,
                "collected_cash_edit_min_amount": None,
            }
        remaining: Optional[float] = None
        editable = True
        block_code: Optional[str] = None
        delivered_at = delivered_at_utc(order)
        if delivered_at is not None:
            age = (datetime.now(timezone.utc) - delivered_at).total_seconds() / 3600.0
            remaining = max(0.0, self._window_hours() - age)
            editable = age <= self._window_hours()
        events = self._event_query(order.id).all()
        if len(events) != 1:
            editable = False
        elif editable and self.cash_service.live_payout_ids_for_event(events[0].id):
            editable = False
            block_code = "event_funds_prepayment_return"
        return {
            "is_collected_cash_editable": bool(editable),
            "collected_cash_edit_block_code": block_code,
            "collected_cash_edit_window_remaining_hours": (round(remaining, 1) if remaining is not None else None),
            # The edit adjusts this event; payment.amount_collected may be funded from
            # another source (card transfer, prepaid credit) and would seed a wrong figure.
            "collected_cash_event_amount": (float(events[0].amount) if len(events) == 1 else None),
            "collected_cash_edit_min_amount": (self._min_corrected_amount(events[0]) if len(events) == 1 else None),
        }

    def _min_corrected_amount(self, event: CashCollectionEvent) -> Optional[float]:
        """The lowest amount ``event`` may be corrected to without taking its trip's on hand below ``expense_floor``,
        or None when the trip has no floor."""
        session = event.driver_cash_session
        floor = self.recon_service.expense_floor(session) if session is not None else None
        if floor is None:
            return None
        zero = Decimal("0.00")
        headroom = max(zero, CashFigures.from_session(session).on_hand - floor)
        return float(max(zero, self.cash_service._to_decimal(event.amount) - headroom))

    # ---- preview (read-only) ----
    def preview(self, *, order_id: int, new_amount: Any) -> CashEditPlan:
        order = Order.query.get(order_id)
        if not order:
            raise NotFoundError("Order not found")

        to_dec = self.cash_service._to_decimal
        new_dec = to_dec(new_amount)
        blocking: List[str] = []
        warnings: List[str] = []

        if order.status != OrderStatus.DELIVERED:
            blocking.append(f"order_not_delivered: status is '{getattr(order.status, 'value', order.status)}'")
        if order.payment_method != PaymentMethod.CASH:
            blocking.append("order_not_cash")
        if new_dec < Decimal("0.00"):
            # 0 is valid: the admin can correct a bogus collection down to
            # "no cash collected". Only a negative amount is nonsensical.
            blocking.append("new_amount_cannot_be_negative")

        delivered_at = delivered_at_utc(order)
        if delivered_at is None:
            warnings.append("delivery_timestamp_missing - treating window as unlimited")
        else:
            age = (datetime.now(timezone.utc) - delivered_at).total_seconds() / 3600.0
            if age > self._window_hours():
                blocking.append(
                    f"cash_edit_window_expired: delivered {age:.1f}h ago, window is {self._window_hours()}h"
                )

        event = self._resolve_event(order, blocking)

        order_total = to_dec(order.total_amount)
        current_collected = to_dec(event.amount) if event else Decimal("0.00")

        session: Optional[DriverCashSession] = None
        session_id: Optional[int] = None
        session_status: Optional[str] = None
        session_will_reopen = False
        if event and event.driver_cash_session_id:
            session = DriverCashSession.query.get(event.driver_cash_session_id)
            if session:
                session_id = session.id
                session_status = getattr(session.status, "value", session.status)
                if session_status in _REOPEN_REQUIRED:
                    session_will_reopen = True
                    conflict = self.recon_service.active_session_conflict(session)
                    if conflict:
                        blocking.append(
                            f"cash_session_active_conflict: driver has another active session "
                            f"(id={conflict.id}); submit & verify it first"
                        )
                elif session_status not in _DIRECT_ADJUSTABLE:
                    blocking.append(f"session_not_adjustable: status '{session_status}'")

        # Project against what the allocator will actually do, not against the order total:
        # a payment already settled from another source has nothing left to apply to, so the
        # whole entry becomes customer credit.
        if event is not None:
            projection = self.cash_service.simulate_event_amount_change(
                event=event, new_amount=new_dec, order_id=order.id
            )
            if projection["funding_payout_ids"]:
                blocking.append(
                    f"event_funds_prepayment_return: prepayment return(s) {projection['funding_payout_ids']} "
                    "drew on this collection; undo the return first"
                )
            if session is not None:
                # A hint read without the lock; adjust_event_amount decides again under the session lock.
                below_floor = self.recon_service.correction_below_expense_floor(
                    session, change=new_dec - current_collected
                )
                if below_floor is not None:
                    blocking.append(f"event_funds_driver_expense: {below_floor}")
            applied_to_order = projection["applied_to_order"]
            projected_outstanding = projection["order_outstanding_after"]
            customer_credit_delta = projection["credit_after"] - projection["credit_before"]
            order_settled_elsewhere = projection["order_outstanding_before"] <= Decimal("0.00")
            payment_amount = projection["order_amount"] or order_total
        else:
            applied_to_order = Decimal("0.00")
            projected_outstanding = max(Decimal("0.00"), order_total - new_dec)
            customer_credit_delta = Decimal("0.00")
            order_settled_elsewhere = False
            payment_amount = order_total

        if projected_outstanding <= Decimal("0.00"):
            projected_status = "completed"
        elif payment_amount - projected_outstanding > Decimal("0.00"):
            projected_status = "partially_paid"
        else:
            projected_status = "pending"

        if event and projected_outstanding > Decimal("0.00"):
            warnings.append(
                "collected_below_order_total - order will not be fully paid; loyalty may need manual review"
            )
        if event and order_settled_elsewhere and new_dec > Decimal("0.00"):
            warnings.append(
                "order_already_settled_by_other_source - this order is already paid (card transfer "
                "or prepaid credit), so nothing applies to it and the full amount becomes customer credit"
            )
        if event and customer_credit_delta > Decimal("0.00"):
            warnings.append("surplus_credited_to_customer - auto-applies to the customer's other unpaid orders if any")

        if event is not None:
            from business_app.services.allocation_scope import AllocationScope

            # The correction replays the event's FROZEN scope (spec 5.6), so the
            # "other unpaid orders" the corrected cash may land on are the
            # scope's — a coworker's or a linked sibling's debt included. Reading
            # the single account here told the admin "no other unpaid orders"
            # while the correction went on to settle someone else's order first.
            stored_scope = AllocationScope.from_event(event)
            other_active = [
                p for p in self.cash_service.get_active_cod_payments_for_scope(stored_scope) if p.order_id != order.id
            ]
            if other_active:
                warnings.append(
                    "customer_has_other_unpaid_cod_orders: corrected cash settles the "
                    "scope's oldest unpaid order first, so the per-order figures above "
                    "are approximate"
                )

            # Spec 5.6: a correction that pushes the cluster or place back over
            # the COD cap does not block — the cash really was miscounted and the
            # books must say so — but the preview carries a warning flag so the
            # admin knows the customer will not be able to order COD afterwards.
            #
            # Unlike the replay above this reads CURRENT topology on purpose: the
            # cap is a forward-looking gate on the NEXT order (the same reason
            # ring 3 is carved out of the frozen replay), so it must be evaluated
            # against the cluster and place that exist now.
            if projected_outstanding > Decimal("0.00"):
                order_payment = order.payment
                # Already-open debts are inside the counts below; only an order
                # that is settled TODAY and re-opens adds one.
                becomes_open_debt = order_payment is not None and to_dec(order_payment.outstanding_amount) <= Decimal(
                    "0.00"
                )
                ctx = self.cash_service.get_cod_restriction_context(
                    order.user_id, delivery_address_id=order.delivery_address_id
                )
                # A COD-exempt or grocery cluster can never actually be capped
                # (get_cod_restriction_context returns cod_restricted=False
                # outright for both), so warning off the raw debt counts here
                # would tell the admin the customer will be locked out of COD
                # when they never were. Read the exemption straight off the
                # context this service already computed — never re-derive it.
                if not ctx["cod_exempt"] and not ctx["is_grocery_store"]:
                    extra = 1 if becomes_open_debt else 0
                    # The cap has an AMOUNT arm as well as a count arm, so the
                    # projection has to move money too: this order's contribution
                    # to its scope's NET open receivable changes from what it owes
                    # now to what it will owe after the correction. Both scope
                    # totals are read off the context that already gated on them
                    # — never re-derived here.
                    delta = projected_outstanding - net_open_receivable_amount(order_payment)
                    cluster_total = max(Decimal("0.00"), to_dec(ctx["cluster_net_open_cod_debt_total"]) + delta)
                    projected_cluster = ctx["active_cod_debt_count"] + extra

                    place_count = ctx.get("place_active_cod_debt_count")
                    place_total_now = ctx.get("place_net_open_cod_debt_total")
                    projected_place = (place_count + extra) if place_count is not None else None
                    place_total = (
                        max(Decimal("0.00"), to_dec(place_total_now) + delta) if place_total_now is not None else None
                    )

                    if cod_cap_reached(projected_cluster, cluster_total) or (
                        projected_place is not None
                        and place_total is not None
                        and cod_cap_reached(projected_place, place_total)
                    ):
                        warnings.append(
                            "correction_pushes_cod_over_cap - the customer's cluster or this "
                            "place will be at/over the COD active-debt limit after this edit"
                        )

        return CashEditPlan(
            order_id=order.id,
            current_collected=current_collected,
            new_amount=new_dec,
            order_total=order_total,
            applied_to_order=applied_to_order,
            projected_outstanding=projected_outstanding,
            projected_payment_status=projected_status,
            customer_credit_delta=customer_credit_delta,
            session_id=session_id,
            session_status=session_status,
            session_will_reopen=session_will_reopen,
            blocking_reasons=blocking,
            warnings=warnings,
        )

    def _lock_settlement_orders(self, order_id: int) -> None:
        """The edit's entry rows, before anything else it locks (`CashCollectionService.lock_settlement_entry`; THE
        lock order is the block above `CashCollectionService.lock_order_rows`): the Delivery of the order's one cash
        event, which the correction's projections write (the stop's `cash_collected`), then this order's row and every
        Order row the correction (`adjust_event_amount` of that event: its reversal and its replay) writes
        (`CashCollectionService.adjustment_order_ids`). The order is then re-read under its own lock. The rows are read
        unlocked; a no-op on SQLite."""
        unlocked = Order.query.get(order_id)
        if unlocked is None:
            return
        event = self._resolve_event(unlocked, [])
        adjusted = self.cash_service.adjustment_order_ids(event.id) if event is not None else []
        self.cash_service.lock_settlement_entry(
            [order_id, *adjusted], delivery_ids=[event.delivery_id if event is not None else None]
        )

    # ---- apply (transactional) ----
    def apply_edit(self, *, order_id: int, new_amount: Any, reason: str, actor_user_id: int) -> CashEditResult:
        reason = (reason or "").strip()
        if len(reason) < 5:
            raise ValidationError("reason must be at least 5 characters")

        self._lock_settlement_orders(order_id)
        # Re-read: the row was loaded unlocked just above. FOR NO KEY UPDATE (`key_share=True`), no stronger than the
        # entry lock, so an insert naming the order (its foreign-key check: FOR KEY SHARE) never waits on the edit.
        order = Order.query.with_for_update(key_share=True).populate_existing().get(order_id)
        if not order:
            raise NotFoundError("Order not found")

        plan = self.preview(order_id=order_id, new_amount=new_amount)
        if any(reason.startswith("cash_session_active_conflict") for reason in plan.blocking_reasons):
            raise ConflictError("; ".join(plan.blocking_reasons), error_code="CASH_SESSION_ACTIVE_CONFLICT")
        if any(blocked.startswith("event_funds_driver_expense") for blocked in plan.blocking_reasons):
            raise ValidationError("; ".join(plan.blocking_reasons), error_code="EVENT_FUNDS_DRIVER_EXPENSE")
        if plan.blocking_reasons:
            raise ValidationError("; ".join(plan.blocking_reasons))

        event = self._resolve_event(order, [])
        if event is None:  # defensive; preview already guaranteed exactly one
            raise ValidationError("no_cash_collection_recorded")

        post_commit: List[Tuple[str, Tuple, Dict]] = []
        with atomic_transaction():
            if plan.session_will_reopen and plan.session_id is not None:
                session = DriverCashSession.query.get(plan.session_id)
                self.recon_service.reopen_session(
                    session_id=plan.session_id,
                    actor_user_id=actor_user_id,
                    reason=f"Collected-cash correction for order {order.order_number}: {reason}",
                    commit=False,
                )
                post_commit.append(
                    (
                        "notify_driver_session_reopened",
                        (session.driver_user_id, plan.session_id, order.id),
                        {},
                    )
                )

            replacement = self.cash_service.adjust_event_amount(
                event.id,
                new_amount=plan.new_amount,
                adjusted_by_user_id=actor_user_id,
                reason=reason,
                commit=False,
                allowed_session_statuses=_ADMIN_ADJUSTABLE,
            )

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="order_collected_cash_edited",
            severity=AuditSeverity.HIGH,
            resource_type="order",
            resource_id=str(order.id),
            additional_data={
                "actor_user_id": actor_user_id,
                "original_amount": float(plan.current_collected),
                "new_amount": float(plan.new_amount),
                "replacement_event_id": replacement.id,
                "session_reopened": plan.session_will_reopen,
                "reason": reason,
            },
        )

        return CashEditResult(
            order_id=order.id,
            replacement_event_id=replacement.id,
            summary=plan.to_summary(),
            warnings=plan.warnings,
            post_commit_dispatch=post_commit,
        )
