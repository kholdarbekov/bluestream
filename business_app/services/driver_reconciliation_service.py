"""Service for driver COD reconciliation sessions and reporting."""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import case, func, or_
from sqlalchemy.orm import joinedload

from business_app import db
from business_app.models.driver_expense import DriverCashExpense
from business_app.models.payment import (
    CashCollectionAllocation,
    CashCollectionEvent,
    CustomerCreditPayout,
    DriverCashHandoff,
    DriverCashSession,
    Payment,
)
from business_app.models.user import User
from business_app.services.staff_departure.former import is_former_staff
from business_app.utils.audit_logger import AuditEventType, AuditSeverity, audit_logger
from business_app.utils.constants import (
    NotificationChannel,
    NotificationType,
)
from shared.enums import (
    DriverCashSessionStatus,
    UserRole,
)
from shared.settings import get_setting
from shared.staff_constants import RECONCILIATION_RISK_FLAGS
from business_app.utils.exceptions import ConflictError, NotFoundError, StateChangedError, ValidationError
from business_app.utils.local_windows import parse_date_range
from business_app.utils.validation_helpers import parse_money_amount


class CashFigures(NamedTuple):
    """A driver cash session's money, the one set of figures every reader and the close rule share.

    ``gross`` is what the driver collected (``expected_cash``), ``on_hand`` what he still holds after the
    prepayment he handed back from this trip and the expenses the office approved on it
    (``expected_cash_on_hand``), ``handed_in`` what he has handed in (unvoided handoffs, ``declared_cash``).
    A claim still waiting changes none of them; it lowers only "Hand in now" (``cash_held_now``).
    """

    gross: Decimal
    on_hand: Decimal
    handed_in: Decimal

    @property
    def remaining_to_hand_in(self) -> Decimal:
        """What the driver still owes the office, before the claims waiting on the trip (``cash_held_now`` nets
        those). Negative when he handed in more than he holds (unclamped)."""
        return self.on_hand - self.handed_in

    @property
    def handed_back(self) -> Decimal:
        """What left the driver's pocket out of this trip's cash (live current-trip payouts and approved
        expenses): gross − on hand."""
        return self.gross - self.on_hand

    @property
    def is_empty(self) -> bool:
        """Nothing was collected, is held or was handed in: each figure is zero, not just what remains to hand in."""
        return not (self.gross or self.on_hand or self.handed_in)

    @classmethod
    def from_session(cls, session: DriverCashSession) -> "CashFigures":
        """The figures as ``refresh_expected_cash`` last stored them on the row."""
        to_decimal = DriverReconciliationService._to_decimal
        return cls(
            gross=to_decimal(session.expected_cash),
            on_hand=to_decimal(session.expected_cash_on_hand),
            handed_in=to_decimal(session.declared_cash or 0),
        )


class ExpenseTotals(NamedTuple):
    """A trip's expense claims in money: ``waiting`` (pending claims, at the amount claimed) and ``approved``
    (approved claims, at the amount approved)."""

    waiting: Decimal
    approved: Decimal


class DriverReconciliationService:
    """Driver cash reconciliation workflow service."""

    VERIFY_REASON_CODES = {
        "cash_count_matched",
        "cash_count_short",
        "cash_count_excess",
        "manual_override",
        "evidence_reviewed",
    }
    RESOLUTION_REASON_CODES = {
        "manager_approved_adjustment",
        "cash_recovered_later",
        "clerical_correction",
        "other",
    }
    VERIFY_ALLOWED_STATUSES = {
        DriverCashSessionStatus.OPEN.value,
        DriverCashSessionStatus.PARTIAL.value,
        DriverCashSessionStatus.SUBMITTED.value,
        DriverCashSessionStatus.OVERDUE.value,
        DriverCashSessionStatus.MISMATCH.value,
    }
    RESOLUTION_ALLOWED_STATUSES = {
        DriverCashSessionStatus.MISMATCH.value,
        DriverCashSessionStatus.OVERDUE.value,
    }
    ACTIVE_STATUSES = {
        DriverCashSessionStatus.OPEN.value,
        DriverCashSessionStatus.PARTIAL.value,
        DriverCashSessionStatus.OVERDUE.value,
    }
    FORCE_CLOSE_ALLOWED_STATUSES = {
        DriverCashSessionStatus.OPEN.value,
        DriverCashSessionStatus.PARTIAL.value,
        DriverCashSessionStatus.OVERDUE.value,
    }
    # The office's three actions on a trip and the statuses each may act on: the one home of these sets, which
    # ``office_action_block`` (and through it every route and every published ``can_*`` flag) reads.
    OFFICE_ACTION_STATUSES = {
        "verify": VERIFY_ALLOWED_STATUSES,
        "resolve": RESOLUTION_ALLOWED_STATUSES,
        "force_close": FORCE_CLOSE_ALLOWED_STATUSES,
    }
    REOPEN_ALLOWED_STATUSES = {
        DriverCashSessionStatus.SUBMITTED.value,
        DriverCashSessionStatus.VERIFIED.value,
        DriverCashSessionStatus.MISMATCH.value,
        DriverCashSessionStatus.RESOLVED.value,
        DriverCashSessionStatus.OVERDUE.value,
        DriverCashSessionStatus.FORCE_CLOSED.value,
    }
    # The sessions the hourly reminder run messages a driver about.
    REMINDED_STATUSES = (DriverCashSessionStatus.OPEN, DriverCashSessionStatus.OVERDUE)

    @staticmethod
    def _to_decimal(value: Any) -> Decimal:
        if value is None:
            return Decimal("0.00")
        return Decimal(str(value)).quantize(Decimal("0.01"))

    @staticmethod
    def _coerce_date(value: Optional[Any]) -> Optional[date]:
        if value is None:
            return None
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value))

    @staticmethod
    def _status_value(status: Any) -> str:
        return status.value if hasattr(status, "value") else str(status or "")

    @staticmethod
    def _now_utc() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def _as_aware_utc(value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _warning_days(self) -> int:
        return int(current_app.config["COD_RECONCILIATION_WARNING_DAYS"])  # Settings > Payments, 1-60

    def _build_warning_due_at(self, session_started_at: Optional[datetime]) -> datetime:
        started_at = self._as_aware_utc(session_started_at) or self._now_utc()
        return started_at + timedelta(days=self._warning_days())

    def _session_has_cash_activity(self, session: DriverCashSession) -> bool:
        return self._to_decimal(session.gross_cash_collected) > Decimal("0.00")

    def _session_age_days(
        self,
        session: DriverCashSession,
        *,
        reference_time: Optional[datetime] = None,
    ) -> int:
        started_at = self._as_aware_utc(session.session_started_at or session.created_at)
        if not started_at:
            return 0
        reference = self._as_aware_utc(reference_time) or self._now_utc()
        return max(0, (reference - started_at).days)

    def _is_warning_due(
        self,
        session: DriverCashSession,
        *,
        reference_time: Optional[datetime] = None,
    ) -> bool:
        if not self._session_has_cash_activity(session):
            return False
        due_at = self._as_aware_utc(session.warning_due_at)
        if not due_at:
            due_at = self._build_warning_due_at(session.session_started_at)
            session.warning_due_at = due_at
        reference = self._as_aware_utc(reference_time) or self._now_utc()
        return reference >= due_at and not session.submitted_at

    def _build_risk_flags(self, session: DriverCashSession) -> List[str]:
        """Flags shown to the DRIVER, so every value must be translatable.

        The staff bot renders each one through `staff.delivery.risk_flag.<flag>`;
        a flag added here without a matching seed prints the bare snake_case
        identifier onto the cash screen in all three languages. The assertion
        below keeps the producer honest against the shared list the translation
        catalog and the bot's required-key set are both built from.
        """
        flags: List[str] = []
        warning_threshold = self._to_decimal(current_app.config["COD_CASH_WARNING_THRESHOLD_UZS"])
        escalation_threshold = self._to_decimal(current_app.config["COD_CASH_ESCALATION_THRESHOLD_UZS"])

        on_hand = self._to_decimal(session.expected_cash_on_hand)
        if on_hand >= escalation_threshold:
            flags.append("cash_on_hand_escalation")
        elif on_hand >= warning_threshold:
            flags.append("cash_on_hand_warning")

        # "Repeated mismatches": this many MISMATCH trips started within the window (admin settings).
        rolling_window_start = self._now_utc() - timedelta(days=get_setting("DRIVER_CASH_MISMATCH_WINDOW_DAYS"))
        mismatch_count = (
            db.session.query(func.count(DriverCashSession.id))
            .filter(
                DriverCashSession.driver_user_id == session.driver_user_id,
                DriverCashSession.session_started_at >= rolling_window_start,
                DriverCashSession.status == DriverCashSessionStatus.MISMATCH,
            )
            .scalar()
            or 0
        )
        if mismatch_count >= get_setting("DRIVER_CASH_MISMATCH_MIN_SESSIONS"):
            flags.append("repeated_mismatch_pattern")

        if self._status_value(session.status) == DriverCashSessionStatus.OVERDUE.value:
            flags.append("submission_overdue")

        if self._is_warning_due(session):
            flags.append("reconciliation_warning_due")

        unknown = sorted(set(flags) - set(RECONCILIATION_RISK_FLAGS))
        if unknown:
            raise ValueError(
                f"Risk flags {unknown} are not in shared.staff_constants."
                "RECONCILIATION_RISK_FLAGS, so the staff bot would print them "
                "untranslated. Add them there and to RISK_FLAG_TRANSLATIONS in "
                "scripts/seed_staff_translations.py."
            )

        return sorted(set(flags))

    @staticmethod
    def awaits_office_only(held_now: Decimal, waiting: Decimal) -> bool:
        """Only the office can act now: claims wait on the trip and nothing is left to hand in.

        The one answer for the bot's ``await_expense_decision``, the hand-in default and the reminder skip."""
        zero = Decimal("0.00")
        return waiting > zero and held_now <= zero

    def office_action_block(self, session: DriverCashSession, operation: str, *, waiting: Decimal) -> Optional[str]:
        """Why the office may not ``operation`` (``verify``, ``resolve`` or ``force_close``) the trip now, or None.

        ``session_status`` when its status is not in the operation's set (checked first), ``expenses_pending`` when
        claims still wait on it (``waiting``, the caller's ``_sum_waiting_expenses`` read). The ONE rule: each office
        action refuses by it, and every session read publishes it as ``can_<operation>`` / ``<operation>_block_code``.
        """
        if self._status_value(session.status) not in self.OFFICE_ACTION_STATUSES[operation]:
            return "session_status"
        if waiting > Decimal("0.00"):
            return "expenses_pending"
        return None

    def _refuse_office_action(self, session: DriverCashSession, operation: str, *, waiting: Decimal) -> None:
        """Raise ``office_action_block``'s refusal: each action's own status refusal (verify and resolve a
        ``ValidationError``, force-close ``CASH_SESSION_NOT_FORCE_CLOSEABLE``), or ``CASH_SESSION_EXPENSES_PENDING``."""
        code = self.office_action_block(session, operation, waiting=waiting)
        if code == "session_status":
            status = self._status_value(session.status)
            if operation == "force_close":
                raise ConflictError(
                    f"Session is {status}, cannot force close",
                    error_code="CASH_SESSION_NOT_FORCE_CLOSEABLE",
                )
            raise ValidationError(f"Cannot {operation} session with current status '{status}'")
        if code == "expenses_pending":
            raise ConflictError(
                "Decide the driver's waiting expenses on this trip first",
                error_code="CASH_SESSION_EXPENSES_PENDING",
                details={"expenses_waiting_total": float(waiting)},
            )

    def _build_next_actions(self, session: DriverCashSession, *, held_now: Decimal, waiting: Decimal) -> List[str]:
        status = self._status_value(session.status)
        actions: List[str] = []
        if status in {
            DriverCashSessionStatus.OPEN.value,
            DriverCashSessionStatus.PARTIAL.value,
            DriverCashSessionStatus.OVERDUE.value,
        }:
            actions.append(
                "await_expense_decision" if self.awaits_office_only(held_now, waiting) else "submit_reconciliation"
            )
        if status == DriverCashSessionStatus.SUBMITTED.value:
            actions.append("await_admin_verification")
        if self.office_action_block(session, "resolve", waiting=waiting) is None:
            actions.append("resolve_session")
        return actions

    def _serialize_session(
        self,
        session: DriverCashSession,
        *,
        include_events: bool = False,
        event_stats: Optional[Dict[str, Any]] = None,
        expense_totals: Optional[ExpenseTotals] = None,
    ) -> Dict[str, Any]:
        """The session as every screen reads it. ``remaining_cash_to_submit`` is "Hand in now" (``cash_held_now``,
        never below 0). ``can_<action>`` / ``<action>_block_code`` are ``office_action_block`` for verify, resolve
        and force_close: the screen's buttons. ``expense_totals`` is a list's batched read
        (``expense_totals_for_sessions``); without it the session reads its own."""
        payload = session.to_dict()
        driver = session.driver_user
        events = list(session.cash_collection_events or []) if include_events else []
        stats = event_stats or {}
        figures = CashFigures.from_session(session)
        cumulative_declared = figures.handed_in
        if expense_totals is None:
            expense_totals = self.expense_totals_for_sessions([session.id])[session.id]
        waiting = expense_totals.waiting
        held_now = self.cash_held_now(session, waiting=waiting)
        remaining = max(Decimal("0.00"), held_now)
        payload.update(
            {
                "driver_name": driver.full_name if driver else None,
                "driver_phone": driver.phone if driver else None,
                "event_count": int(stats.get("event_count", len(events))),
                "delivery_count": int(stats.get("delivery_count", 0)),
                "total_cash_collected": float(session.gross_cash_collected or 0),
                "session_age_days": self._session_age_days(session),
                "is_warning_due": self._is_warning_due(session),
                "next_actions": self._build_next_actions(session, held_now=held_now, waiting=waiting),
                "cumulative_declared_cash": float(cumulative_declared),
                "remaining_cash_to_submit": float(remaining),
                "expenses_waiting_total": float(waiting),
                "expenses_approved_total": float(expense_totals.approved),
                "declared_variance_net": float(self.declared_variance_net(session, waiting)),
            }
        )
        for operation in self.OFFICE_ACTION_STATUSES:
            block_code = self.office_action_block(session, operation, waiting=waiting)
            payload[f"can_{operation}"] = block_code is None
            payload[f"{operation}_block_code"] = block_code
        if include_events and "delivery_count" not in stats:
            payload["delivery_count"] = len({event.delivery_id for event in events if event.delivery_id})
        if include_events:
            group_label_cache: Dict[int, Optional[str]] = {}
            payload["events"] = [
                self._serialize_collection_event(event, group_label_cache=group_label_cache) for event in events
            ]
            payload["handoffs"] = [
                handoff.to_dict() for handoff in (session.handoffs or []) if handoff.voided_at is None
            ]
            payload["voided_handoffs"] = [
                handoff.to_dict() for handoff in (session.handoffs or []) if handoff.voided_at is not None
            ]
            claims = (
                DriverCashExpense.query.filter(DriverCashExpense.driver_cash_session_id == session.id)
                .order_by(DriverCashExpense.submitted_at.desc(), DriverCashExpense.id.desc())
                .all()
            )
            payload["expenses"] = [
                {
                    "id": claim.id,
                    "category": claim.category,
                    "amount": float(claim.amount),
                    "approved_amount": float(claim.approved_amount) if claim.approved_amount is not None else None,
                    "status": claim.status,
                    "submitted_at": claim.submitted_at.isoformat() if claim.submitted_at else None,
                }
                for claim in claims
            ]
        return payload

    def _serialize_collection_event(
        self,
        event: CashCollectionEvent,
        *,
        group_label_cache: Optional[Dict[int, Optional[str]]] = None,
    ) -> Dict[str, Any]:
        """Enrich a collection event with customer/order identity and a
        per-order settlement breakdown for the admin session-detail modal.

        ``group_label_cache`` is an optional per-render memo supplied by
        ``_serialize_session`` so a session full of place-scoped events costs
        one ``address_groups`` SELECT per DISTINCT group rather than one per
        event. It is deliberately caller-scoped, never instance state: a stale
        label must not survive a group rename between requests."""
        data = event.to_dict()
        customer = event.customer
        data["customer_name"] = customer.full_name if customer else None
        data["customer_phone"] = customer.phone if customer else None
        data["order_number"] = event.order.order_number if event.order else None

        # Scope attribution (Phase 2, spec §4/§5.1). This view is ADMIN-facing,
        # so nothing is redacted: an admin auditing a driver's cash must be able
        # to tell a shared-workplace (place) collection from personal cash, and
        # to see which group it settled. Personal/legacy events (scope_type NULL
        # or 'personal') degrade to today's meaning with a NULL group.
        scope_type = getattr(event, "scope_type", None) or "personal"
        snapshot = getattr(event, "scope_snapshot", None) or {}
        group_id = snapshot.get("group_id") if scope_type == "place" else None
        group_label = None
        if group_id is not None:
            cache = group_label_cache if group_label_cache is not None else {}
            if group_id in cache:
                group_label = cache[group_id]
            else:
                from business_app.models.customer_link import AddressGroup

                group = AddressGroup.query.get(group_id)
                group_label = group.label if group else None
                cache[group_id] = group_label
        data["scope_type"] = scope_type
        data["scope_group_id"] = group_id
        data["scope_group_label"] = group_label

        allocations: List[Dict[str, Any]] = []
        for alloc in event.allocations or []:
            payment = alloc.payment
            outstanding = None
            payment_status = None
            settlement = None
            if payment is not None:
                outstanding = self._to_decimal(payment.outstanding_amount)
                payment_status = payment.status.value if hasattr(payment.status, "value") else payment.status
                settlement = "fully" if outstanding <= Decimal("0.00") else "partial"

            order_number = None
            if alloc.order is not None:
                order_number = alloc.order.order_number
            elif payment is not None and payment.order is not None:
                order_number = payment.order.order_number

            allocations.append(
                {
                    "order_id": alloc.order_id,
                    "order_number": order_number,
                    "allocated_amount": float(alloc.allocated_amount or 0),
                    "allocation_mode": alloc.allocation_mode,
                    "reversed": alloc.reversed_at is not None,
                    "payment_status": payment_status,
                    "payment_outstanding_amount": (float(outstanding) if outstanding is not None else None),
                    "settlement": settlement,
                    # Dual audit stamps (spec §4.3): who paid -> whose debt it
                    # settled. NULL on pre-migration/personal rows by design.
                    "source_customer_id": getattr(alloc, "source_customer_id", None),
                    "beneficiary_user_id": getattr(alloc, "beneficiary_user_id", None),
                }
            )
        data["allocations"] = allocations
        return data

    def _assert_session_transition(self, session: DriverCashSession, *, operation: str) -> None:
        status = self._status_value(session.status)
        allowed = {
            "submit": {
                DriverCashSessionStatus.OPEN.value,
                DriverCashSessionStatus.PARTIAL.value,
                DriverCashSessionStatus.SUBMITTED.value,
                DriverCashSessionStatus.OVERDUE.value,
            },
        }.get(operation, set())
        if status not in allowed:
            raise ValidationError(f"Cannot {operation} session with current status '{status}'")

    def find_active_session(
        self,
        driver_user_id: int,
        *,
        for_update: bool = False,
    ) -> Optional[DriverCashSession]:
        """The driver's current not-yet-closed cash session (OPEN, PARTIAL or OVERDUE), or None. Creates nothing.

        ``for_update`` takes the session row lock every writer of an active session shares (FOR NO KEY
        UPDATE, re-read from the database): the driver's handoff, verify, resolve, force-close and a
        prepayment return from this trip's cash. It is the LAST lock in the payout's order (credit events →
        contract accounts → this row). The handoff, verify, resolve and force-close take only this one, so
        none of them can form a cycle with the payout.

        The collection engine CAN. ``CashCollectionService.post_collection`` (and ``reverse_collection_event``)
        locks this row (``lock_session``) to refresh it through ``refresh_expected_cash``, and only afterwards,
        in its ring-3 sweep, locks the customer cluster's credit events (``_locked_cluster_credit_events``): the
        payout's order reversed. A surplus collection from customer X by driver D that reserves against X's
        pending cash order, racing a return for X from D's current trip, can deadlock; Postgres then aborts
        one of the two (40P01, a 500 for that side). Money is safe: the aborted side rolls back whole. Rare and
        retryable; reordering the frozen engine is an open owner decision.

        A row this statement waited on and that the other writer then CLOSED no longer matches and is
        dropped (None), even though that writer may already have opened the driver's next session: this
        statement's snapshot predates it. ``get_or_create_session`` reads again before creating one.
        """
        query = DriverCashSession.query.filter(
            DriverCashSession.driver_user_id == driver_user_id,
            DriverCashSession.status.in_([DriverCashSessionStatus(status) for status in sorted(self.ACTIVE_STATUSES)]),
        ).order_by(DriverCashSession.session_started_at.desc(), DriverCashSession.id.desc())
        if for_update:
            query = query.with_for_update(key_share=True).populate_existing()
        return query.first()

    def active_session_conflict(self, session: DriverCashSession) -> Optional[DriverCashSession]:
        """The driver's other live session (open, overdue or partial) that reopening ``session`` would collide with,
        or None."""
        return (
            DriverCashSession.query.filter(
                DriverCashSession.driver_user_id == session.driver_user_id,
                DriverCashSession.id != session.id,
                DriverCashSession.status.in_(
                    [DriverCashSessionStatus(status) for status in sorted(self.ACTIVE_STATUSES)]
                ),
            )
            .order_by(DriverCashSession.session_started_at.desc(), DriverCashSession.id.desc())
            .first()
        )

    def lock_session(self, session_id: int) -> Optional[DriverCashSession]:
        """Session ``session_id`` under the same row lock as ``find_active_session(for_update=True)``, or None."""
        return (
            DriverCashSession.query.filter(DriverCashSession.id == session_id)
            .with_for_update(key_share=True)
            .populate_existing()
            .first()
        )

    def get_or_create_session(
        self,
        *,
        driver_user_id: int,
        for_update: bool = False,
        refresh: bool = True,
    ) -> DriverCashSession:
        """The driver's active session, created when he has none, with its figures refreshed.

        The refresh computes its sums under the session row lock (``lock_session``, or the caller's
        ``for_update`` read): sums read before a concurrent writer of this row commits (a prepayment return
        from this trip's cash) would be written back after it, storing a stale on hand. A session created
        here is new and invisible to everyone else, so it needs no lock. ``refresh=False`` is for
        ``post_collection``, which refreshes the session itself at its end, under that lock and after its
        payment locks: refreshing here would take the session lock ahead of them.
        """
        driver = User.query.get(driver_user_id)
        if not driver:
            raise NotFoundError("Driver not found")

        session = self.find_active_session(driver_user_id, for_update=for_update)
        if not session and for_update:
            # A locked read that waited on a session another writer then CLOSED drops that row on its re-check,
            # and its snapshot predates the next session that writer opened. A new statement sees that one;
            # creating a session from the stale read would collide with it (uq_driver_cash_sessions_driver_active).
            session = self.find_active_session(driver_user_id, for_update=True)
        # Read under the lock, or about to be our own INSERT, which no one else can see yet.
        locked = for_update or session is None
        if not session:
            started_at = self._now_utc()
            warning_due_at = self._build_warning_due_at(started_at)
            session = DriverCashSession(
                driver_user_id=driver_user_id,
                status=DriverCashSessionStatus.OPEN,
                session_started_at=started_at,
                submission_due_at=warning_due_at,
                warning_due_at=warning_due_at,
                reminder_stage="none",
            )
            db.session.add(session)
            db.session.flush()

        if refresh:
            if not locked:
                session = self.lock_session(session.id)
            self.refresh_expected_cash(session)
        return session

    def _sum_handoffs(self, session: DriverCashSession) -> Decimal:
        """Return the sum of unvoided handoff amounts for a session."""
        if session.id is None:
            return Decimal("0.00")
        total = (
            db.session.query(func.coalesce(func.sum(DriverCashHandoff.amount), 0))
            .filter(
                DriverCashHandoff.driver_cash_session_id == session.id,
                DriverCashHandoff.voided_at.is_(None),
            )
            .scalar()
        )
        return self._to_decimal(total)

    def _sum_live_payouts(self, session: DriverCashSession) -> Decimal:
        """Prepayment the driver handed back to customers out of THIS session's cash: the live
        ``driver_current_session`` payouts recorded against it."""
        if session.id is None:
            return Decimal("0.00")
        total = (
            db.session.query(func.coalesce(func.sum(CustomerCreditPayout.amount), 0))
            .filter(
                CustomerCreditPayout.driver_cash_session_id == session.id,
                CustomerCreditPayout.paid_by == CustomerCreditPayout.PAID_BY_DRIVER_CURRENT,
                CustomerCreditPayout.is_live,
            )
            .scalar()
        )
        return self._to_decimal(total)

    def _sum_approved_expenses(self, session: DriverCashSession) -> Decimal:
        """What the office approved out of THIS session's cash: ``approved_amount`` over its approved claims."""
        if session.id is None:
            return Decimal("0.00")
        return self.expense_totals_for_sessions([session.id])[session.id].approved

    def _sum_waiting_expenses(self, session: DriverCashSession) -> Decimal:
        """The claims still waiting on THIS session: ``amount`` over its pending claims."""
        if session.id is None:
            return Decimal("0.00")
        return self.expense_totals_for_sessions([session.id])[session.id].waiting

    def expense_totals_for_sessions(self, session_ids: List[int]) -> Dict[int, ExpenseTotals]:
        """Each session's ``ExpenseTotals`` in ONE grouped read over ``driver_cash_expenses``, so a list does not
        run a query per row. Every id asked for has an entry; a session without claims gets zeros."""
        zero = Decimal("0.00")
        totals = {session_id: ExpenseTotals(waiting=zero, approved=zero) for session_id in session_ids}
        if not session_ids:
            return totals
        rows = (
            db.session.query(
                DriverCashExpense.driver_cash_session_id,
                func.sum(
                    case(
                        (DriverCashExpense.status == DriverCashExpense.PENDING, DriverCashExpense.amount),
                        else_=0,
                    )
                ),
                func.sum(
                    case(
                        (DriverCashExpense.status == DriverCashExpense.APPROVED, DriverCashExpense.approved_amount),
                        else_=0,
                    )
                ),
            )
            .filter(
                DriverCashExpense.driver_cash_session_id.in_(session_ids),
                DriverCashExpense.status.in_([DriverCashExpense.PENDING, DriverCashExpense.APPROVED]),
            )
            .group_by(DriverCashExpense.driver_cash_session_id)
            .all()
        )
        for session_id, waiting, approved in rows:
            totals[session_id] = ExpenseTotals(waiting=self._to_decimal(waiting), approved=self._to_decimal(approved))
        return totals

    def cash_held_now(self, session: DriverCashSession, *, waiting: Optional[Decimal] = None) -> Decimal:
        """The trip's "Hand in now": what the driver still owes the office minus the claims waiting on it. Unclamped.

        The ONLY answer to "how much should he hand in now". It reads the STORED figures (every writer of an
        active trip refreshes them under the session lock) and never calls ``cash_figures``, so a handoff still
        runs one payout SUM per refresh. ``waiting`` is the caller's ``_sum_waiting_expenses`` read, when it has one.
        """
        if waiting is None:
            waiting = self._sum_waiting_expenses(session)
        return CashFigures.from_session(session).remaining_to_hand_in - waiting

    def expense_floor(self, session: DriverCashSession) -> Optional[Decimal]:
        """The lowest on hand a collected-cash correction may leave the trip at, or None for no floor (today's rule).

        While a claim waits on the trip, its cash stays with the driver until the office decides, so a correction may
        not take on hand below what he handed in plus the claims waiting: exactly "Hand in now" ≥ 0 (owner Q2,
        2026-11-18). With no claim waiting there is no floor; a closed trip never has one, as no claim waits on it.
        Reads the STORED figures, as ``cash_held_now`` does.
        """
        waiting = self._sum_waiting_expenses(session)
        if waiting <= Decimal("0.00"):
            return None
        return CashFigures.from_session(session).handed_in + waiting

    def correction_below_expense_floor(
        self, session: DriverCashSession, *, change: Decimal = Decimal("0.00")
    ) -> Optional[str]:
        """Why a collected-cash correction that moves the trip's collected cash by ``change`` is refused, or None.

        The ONE comparison against ``expense_floor``: the correction preview's hint, ``adjust_event_amount``'s
        unlocked pre-check, and its check under the session lock once the correction is applied and refreshed
        (``change`` 0) all ask it.
        """
        floor = self.expense_floor(session)
        if floor is None:
            return None
        after = CashFigures.from_session(session).on_hand + change
        if after >= floor:
            return None
        return (
            f"this correction would leave trip #{session.id} {after} on hand, below what the driver handed in plus "
            f"the expenses waiting ({floor}); decide the waiting expense first"
        )

    @staticmethod
    def declared_variance_net(session: DriverCashSession, waiting: Decimal) -> Decimal:
        """The declared variance shown while claims wait: handed in − on hand + waiting, so a driver who handed in
        exactly "Hand in now" shows 0. 0 while nothing is handed in, as the stored ``declared_variance``, which
        stays the raw audit figure."""
        if session.declared_cash is None:
            return Decimal("0.00")
        figures = CashFigures.from_session(session)
        return figures.handed_in - figures.on_hand + waiting

    def cash_figures(self, session: DriverCashSession) -> CashFigures:
        """The session's figures summed live from its rows. Mutates nothing (a preview may call it).

        on_hand = gross − live current-trip payouts − approved expenses: a prepayment handed back from the
        trip's cash, or an expense the office approved on it, leaves the driver's pocket, while what he
        collected stays what it was. A claim still waiting changes nothing here.
        """
        gross = self._to_decimal(
            db.session.query(func.coalesce(func.sum(CashCollectionEvent.amount), 0))
            .filter(
                CashCollectionEvent.driver_cash_session_id == session.id,
                CashCollectionEvent.voided_at.is_(None),
            )
            .scalar()
        )
        return CashFigures(
            gross=gross,
            on_hand=gross - self._sum_live_payouts(session) - self._sum_approved_expenses(session),
            handed_in=self._sum_handoffs(session),
        )

    @staticmethod
    def session_closes(*, handed_in: Decimal, on_hand: Decimal, has_live_payout: bool) -> bool:
        """THE close rule: a session closes once what was handed in covers what the driver holds.

        An empty session (nothing held, nothing handed in) stays open, unless a prepayment return from
        this trip's cash is what emptied it: then it closes at zero, because the driver has nothing left
        to submit. An expense the office approves out of the trip's cash counts the same way, so an approval
        can also empty the trip and close it. ``submit_session`` and ``apply_payout_effect`` both decide
        through this one rule.
        """
        zero = Decimal("0.00")
        return handed_in >= on_hand and (on_hand > zero or handed_in > zero or has_live_payout)

    def _refresh_and_closes(self, session: DriverCashSession) -> Tuple[CashFigures, bool]:
        """Refresh the session's stored figures, then (the figures, whether ``session_closes`` says it closes now).

        The ONE place a handoff and a prepayment return ask the close rule, so they cannot ask it differently.
        An approved expense asks it here too (``apply_payout_effect``), so the approval that empties a trip closes it.
        The live-payout test reads the stored figures (gross − on hand), so the payout SUM runs once, in the refresh.
        """
        self.refresh_expected_cash(session)
        figures = CashFigures.from_session(session)
        closes = self.session_closes(
            handed_in=figures.handed_in, on_hand=figures.on_hand, has_live_payout=figures.handed_back > Decimal("0.00")
        )
        return figures, closes

    def refresh_expected_cash(self, session: DriverCashSession) -> DriverCashSession:
        figures = self.cash_figures(session)
        gross = figures.gross
        on_hand = figures.on_hand
        last_cash_activity_at = (
            db.session.query(func.max(CashCollectionEvent.occurred_at))
            .filter(
                CashCollectionEvent.driver_cash_session_id == session.id,
                CashCollectionEvent.voided_at.is_(None),
                CashCollectionEvent.amount > 0,
            )
            .scalar()
        )

        session.expected_cash = gross
        session.gross_cash_collected = gross
        session.expected_cash_on_hand = on_hand
        session.last_cash_activity_at = last_cash_activity_at
        session.warning_due_at = session.warning_due_at or self._build_warning_due_at(session.session_started_at)
        session.submission_due_at = session.submission_due_at or session.warning_due_at

        # declared_cash is the running sum of unvoided handoffs. We keep the
        # column on the session row for fast reads and admin reports; this
        # method is the single source of truth that keeps it in sync.
        # Every variance is measured against what the driver HOLDS (on_hand), the
        # figure verify / resolve / force-close measure against too: measured
        # against gross, the next refresh would overwrite a verified variance.
        handoff_total = figures.handed_in
        session.declared_cash = handoff_total if handoff_total > Decimal("0.00") else None
        if session.declared_cash is not None:
            session.declared_variance = handoff_total - on_hand
        else:
            session.declared_variance = Decimal("0.00")
        if session.verified_cash is not None:
            session.verified_variance = self._to_decimal(session.verified_cash) - on_hand
        else:
            session.verified_variance = Decimal("0.00")

        session.risk_flags = self._build_risk_flags(session)
        return session

    @staticmethod
    def _refuse_a_hand_in_past_waiting_claims(
        declared: Optional[Decimal], basis: Any, *, held_now: Decimal, waiting: Decimal
    ) -> None:
        """While claims wait on the trip, a hand-in never goes past "Hand in now" (``held_now``): the cash a claim
        waits on stays with the driver until the office decides. With no claim waiting, nothing is refused here.

        A button carries ``basis``, the waiting total it was drawn with. One drawn on other claims (an unreadable
        basis counts as other), or whose amount no longer fits, is redrawn: ``StateChangedError`` with reason
        ``hand_in_changed``. A typed amount (no basis) above "Hand in now" is refused with the figure to hand in.
        """
        over = waiting > Decimal("0.00") and declared is not None and declared > held_now
        if basis is not None:
            try:
                drawn_on = parse_money_amount(basis, error_code="STATE_CHANGED", allow_zero=True)
            except ValidationError:
                drawn_on = None
            if over or drawn_on != waiting:
                raise StateChangedError(details={"reason": "hand_in_changed"})
        elif over:
            raise ConflictError(
                "Some of your cash is waiting for an expense decision; hand in at most the amount to hand in now",
                details={"hand_in_now": float(held_now), "expenses_waiting_total": float(waiting)},
                error_code="RECONCILIATION_EXPENSES_WAITING",
            )

    def submit_session(
        self,
        *,
        driver_user_id: int,
        declared_cash: Any = None,
        notes: Optional[str] = None,
        submitted_by_user_id: Optional[int] = None,
        session_id: Optional[int] = None,
        basis: Any = None,
    ) -> DriverCashSession:
        """Record a cash handoff toward closing the driver's active session.

        Each call inserts one ``DriverCashHandoff`` row. The session keeps
        ``status = PARTIAL`` (or ``OPEN`` until the first handoff) while the
        running total is below the expected on-hand amount; it transitions to
        ``SUBMITTED`` once the running total reaches or exceeds the expected
        amount. Over-submission closes the session with a positive declared
        variance and does **not** block the driver — the prior auto-MISMATCH
        on any non-zero driver variance was retired with the partial-handoff
        rollout because it masked legitimate over-payments and gave us no way
        to track legitimate under-payments separately.

        When ``declared_cash`` is ``None`` the call resolves to "Hand in now"
        (``cash_held_now``), so the "settle everything" button settles the
        remainder net of the claims waiting on the trip rather than re-stamping
        the full expected total. When claims wait and nothing is left to hand
        in, it is refused (``RECONCILIATION_NOTHING_TO_SUBMIT``), never finalized.

        While claims wait on the trip, a hand-in never goes past "Hand in now"
        (``_refuse_a_hand_in_past_waiting_claims``). ``session_id`` and ``basis``
        come from the Cash screen's button: the trip it was drawn on and the
        waiting total it was drawn with.

        It holds the session row lock (``for_update``) from the read to the
        commit, so a prepayment return from this trip's cash recorded at the same
        moment is either already in on_hand here or waits and sees this handoff.
        If the session the driver was settling closed while this call waited (a
        return that emptied it, his own earlier tap, an admin close), or the
        button was drawn on a trip that is no longer the active one, the handoff
        is refused (409 ``RECONCILIATION_SESSION_CHANGED``): his figure belongs
        to that trip, never to the one opened after it.
        """
        settling = self.find_active_session(driver_user_id)
        session = self.get_or_create_session(driver_user_id=driver_user_id, for_update=True)
        closed_under_tap = settling is not None and session.id != settling.id
        drawn_on_another_trip = session_id is not None and session_id != session.id
        if closed_under_tap or drawn_on_another_trip:
            raise ConflictError(
                "Your cash session closed while this handoff was being recorded; nothing was recorded",
                error_code="RECONCILIATION_SESSION_CHANGED",
            )
        self._assert_session_transition(session, operation="submit")

        now = self._now_utc()
        self.refresh_expected_cash(session)
        figures = CashFigures.from_session(session)
        prior_declared = figures.handed_in
        waiting = self._sum_waiting_expenses(session)
        held_now = self.cash_held_now(session, waiting=waiting)
        declared = None if declared_cash is None else self._to_decimal(declared_cash)
        self._refuse_a_hand_in_past_waiting_claims(declared, basis, held_now=held_now, waiting=waiting)

        target_amount = held_now if declared is None else declared

        recorder_id = submitted_by_user_id or driver_user_id
        handoff = None

        if target_amount <= Decimal("0.00"):
            # Nothing left to hand off. The "settle everything" button
            # (declared_cash is None) on a session that already carries handoffs
            # means "finalize me" — close it without recording an empty handoff —
            # unless claims still wait on the trip: then only the office can act
            # (awaits_office_only) and the trip stays open. A discrete manual
            # amount, or a session with no prior handoffs, is still an error (you
            # cannot record a zero/negative handoff, and an empty session has
            # nothing to reconcile).
            if declared is not None:
                raise ValidationError(
                    "Handoff amount must be positive", error_code="RECONCILIATION_AMOUNT_NOT_POSITIVE"
                )
            if prior_declared <= Decimal("0.00") or self.awaits_office_only(held_now, waiting):
                raise ValidationError("No cash to reconcile", error_code="RECONCILIATION_NOTHING_TO_SUBMIT")
        else:
            handoff = DriverCashHandoff(
                driver_cash_session_id=session.id,
                amount=target_amount,
                occurred_at=now,
                recorded_by_user_id=recorder_id,
                notes=notes,
            )
            db.session.add(handoff)
            if notes:
                session.notes = notes
            db.session.flush()

        # Recompute declared_cash / variance from the now-current handoff set.
        figures, closes_session = self._refresh_and_closes(session)
        expected_on_hand = figures.on_hand
        cumulative_declared = figures.handed_in

        next_session: Optional[DriverCashSession] = None

        if closes_session:
            next_session = self._close_session(session, actor_user_id=recorder_id, now=now)
        else:
            # Partial handoff: keep the session active so the driver can
            # continue to settle the balance. The first partial moves OPEN/
            # OVERDUE into PARTIAL; subsequent partials stay PARTIAL.
            session.status = DriverCashSessionStatus.PARTIAL
            # Do not stamp submitted_at / session_ended_at / submitted_by:
            # those mark the close event, which has not happened yet.
            session.risk_flags = self._build_risk_flags(session)
            db.session.flush()
            session._next_active_session = None

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action=("driver_cash_session_submitted" if closes_session else "driver_cash_handoff_recorded"),
            severity=AuditSeverity.MEDIUM,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": driver_user_id,
                "session_started_at": (session.session_started_at.isoformat() if session.session_started_at else None),
                "handoff_id": handoff.id if handoff else None,
                "handoff_amount": float(target_amount) if handoff else 0.0,
                "expected_cash": float(session.expected_cash or 0),
                "expected_cash_on_hand": float(expected_on_hand),
                "cumulative_declared_cash": float(cumulative_declared),
                "declared_variance": float(session.declared_variance or 0),
                "status": self._status_value(session.status),
                "blocked_from_cod": session.blocked_from_cod,
                "next_driver_cash_session_id": next_session.id if next_session else None,
            },
        )

        db.session.commit()
        return session

    def _close_session(self, session: DriverCashSession, *, actor_user_id: int, now: datetime) -> DriverCashSession:
        """Close ``session`` (SUBMITTED) and open the driver's next empty session, which it returns.

        The one close transition, for a handoff that covers what the driver holds and for a prepayment
        return that leaves him nothing to hand in. Flushes; never commits (the caller owns the transaction).
        """
        session.status = DriverCashSessionStatus.SUBMITTED
        session.submitted_at = now
        session.session_ended_at = now
        session.submitted_by_user_id = actor_user_id
        session.blocked_from_cod = False
        session.block_reason = None
        session.risk_flags = self._build_risk_flags(session)
        db.session.flush()

        next_session = self.get_or_create_session(driver_user_id=session.driver_user_id)
        session._next_active_session = next_session
        return next_session

    def apply_payout_effect(self, session: DriverCashSession, *, actor_user_id: int) -> Optional[DriverCashSession]:
        """After a cash-out from this trip (a prepayment return or an approved expense) was written against
        ``session`` (and flushed): lower what the driver holds, and close the session when, by
        ``session_closes``, nothing is left to hand in. Returns the driver's next session when it closed,
        else None. Never commits.

        The caller holds the session row lock (the payout planner's lock 3).
        """
        _, closes = self._refresh_and_closes(session)
        if closes:
            return self._close_session(session, actor_user_id=actor_user_id, now=self._now_utc())
        return None

    @staticmethod
    def audit_session_closed_by_cash_out(
        session: DriverCashSession,
        next_session: DriverCashSession,
        *,
        actor_user_id: int,
        cause: str,
        cause_id: int,
    ) -> None:
        """A cash-out from this trip (``cause``: ``payout`` or ``expense``) left the driver nothing to hand in,
        so it closed his trip's cash session. Audited after the commit, by one shape for every cause."""
        if cause not in ("payout", "expense"):
            raise ValueError(f"Unknown cash-out cause: {cause}")
        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action=f"driver_cash_session_closed_by_{cause}",
            severity=AuditSeverity.MEDIUM,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": session.driver_user_id,
                f"{cause}_id": cause_id,
                "actor_user_id": actor_user_id,
                "expected_cash": str(session.expected_cash),
                "expected_cash_on_hand": str(session.expected_cash_on_hand),
                "declared_cash": str(session.declared_cash) if session.declared_cash is not None else None,
                "declared_variance": str(session.declared_variance),
                "status": session.status.value,
                "next_driver_cash_session_id": next_session.id,
            },
        )

    def verify_session(
        self,
        *,
        session_id: int,
        verified_cash: Any,
        actor_user_id: int,
        reason_code: str,
        notes: Optional[str] = None,
    ) -> DriverCashSession:
        # The session row lock: a verify can act on an ACTIVE session a current-trip return also locks.
        session = self.lock_session(session_id)
        if not session:
            raise NotFoundError("Driver cash session not found")
        self._refuse_office_action(session, "verify", waiting=self._sum_waiting_expenses(session))
        if reason_code not in self.VERIFY_REASON_CODES:
            raise ValidationError("Invalid verify reason_code")

        self.refresh_expected_cash(session)
        session.verified_cash = self._to_decimal(verified_cash)
        session.verified_at = self._now_utc()
        session.verified_by_user_id = actor_user_id
        session.verification_notes = notes
        session.verification_reason_code = reason_code
        session.verified_variance = self._to_decimal(session.verified_cash) - self._to_decimal(
            session.expected_cash_on_hand
        )
        if session.verified_variance != Decimal("0.00") and not notes:
            raise ValidationError("Verification notes are required when verified cash differs from expected cash")

        if session.verified_variance == Decimal("0.00"):
            session.status = DriverCashSessionStatus.VERIFIED
            session.blocked_from_cod = False
            session.block_reason = None
        else:
            session.status = DriverCashSessionStatus.MISMATCH
            session.blocked_from_cod = True
            session.block_reason = "verified_cash_mismatch"

        session.risk_flags = self._build_risk_flags(session)

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="driver_cash_session_verified",
            severity=AuditSeverity.MEDIUM if not session.blocked_from_cod else AuditSeverity.HIGH,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": session.driver_user_id,
                "verified_by_user_id": actor_user_id,
                "verified_cash": float(session.verified_cash or 0),
                "expected_cash_on_hand": float(session.expected_cash_on_hand or 0),
                "verified_variance": float(session.verified_variance or 0),
                "blocked_from_cod": session.blocked_from_cod,
                "reason_code": reason_code,
            },
        )

        db.session.commit()
        return session

    def resolve_session(
        self,
        *,
        session_id: int,
        actor_user_id: int,
        reason_code: str,
        resolution_notes: str,
        verified_cash: Optional[Any] = None,
    ) -> DriverCashSession:
        # The session row lock: an OVERDUE session is still active, and a current-trip return locks it too.
        session = self.lock_session(session_id)
        if not session:
            raise NotFoundError("Driver cash session not found")
        self._refuse_office_action(session, "resolve", waiting=self._sum_waiting_expenses(session))
        if not resolution_notes:
            raise ValidationError("Resolution notes are required")
        if reason_code not in self.RESOLUTION_REASON_CODES:
            raise ValidationError("Invalid resolve reason_code")

        self.refresh_expected_cash(session)
        if verified_cash is not None:
            session.verified_cash = self._to_decimal(verified_cash)
            session.verified_variance = self._to_decimal(session.verified_cash) - self._to_decimal(
                session.expected_cash_on_hand
            )
        session.verified_by_user_id = actor_user_id
        session.verified_at = self._now_utc()
        session.status = DriverCashSessionStatus.RESOLVED
        session.blocked_from_cod = False
        session.block_reason = None
        session.resolution_notes = resolution_notes
        session.resolution_reason_code = reason_code
        session.resolution_metadata = {
            "resolved_by_user_id": actor_user_id,
            "reason_code": reason_code,
        }
        session.risk_flags = self._build_risk_flags(session)

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="driver_cash_session_resolved",
            severity=AuditSeverity.HIGH,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": session.driver_user_id,
                "resolved_by_user_id": actor_user_id,
                "resolution_notes": resolution_notes,
                "reason_code": reason_code,
            },
        )

        db.session.commit()
        return session

    def force_close_session(
        self,
        *,
        session_id: int,
        actor_user_id: int,
        reason: str,
        verified_cash: Optional[Any] = None,
    ) -> DriverCashSession:
        """Admin-only force-close of a stuck ACTIVE cash session.

        For an abandoned or unclosable OPEN/PARTIAL/OVERDUE session (e.g. the
        backing COD collections were voided, trapping a positive declared
        balance). Transitions straight to FORCE_CLOSED with a mandatory reason.
        The admin may optionally record the cash they physically counted, which
        stamps verified_cash / verified_variance the same way verify_session
        does. Existing handoffs and declared_cash are left intact. Refused
        while the driver's expense claims still wait on the trip
        (``office_action_block``), as verify and resolve are.

        It takes the session row lock first: the session is ACTIVE, so a
        prepayment return from this trip's cash may be changing on_hand.
        """
        session = self.lock_session(session_id)
        if not session:
            raise NotFoundError("Driver cash session not found")

        previous_status = self.apply_force_close(
            session, actor_user_id=actor_user_id, reason=reason, verified_cash=verified_cash
        )
        self.audit_force_close(session, actor_user_id=actor_user_id, previous_status=previous_status)

        db.session.commit()
        return session

    def apply_force_close(
        self,
        session: DriverCashSession,
        *,
        actor_user_id: int,
        reason: str,
        verified_cash: Optional[Any] = None,
    ) -> str:
        """The non-committing core of ``force_close_session``: its refusals, the fresh figures and the close itself.

        The caller must hold the session row lock (``lock_session``), and owns the commit and the audit event
        (``audit_force_close``). Returns the status the session had.
        """
        previous_status = self._status_value(session.status)
        self._refuse_office_action(session, "force_close", waiting=self._sum_waiting_expenses(session))
        if not reason or not reason.strip():
            raise ValidationError("A reason is required for force-closing a session")

        now = self._now_utc()
        self.refresh_expected_cash(session)

        if verified_cash is not None:
            session.verified_cash = self._to_decimal(verified_cash)
            session.verified_variance = self._to_decimal(session.verified_cash) - self._to_decimal(
                session.expected_cash_on_hand
            )
            session.verified_at = now
            session.verified_by_user_id = actor_user_id

        session.status = DriverCashSessionStatus.FORCE_CLOSED
        session.force_close_reason = reason.strip()
        session.session_ended_at = now
        session.submitted_at = now
        session.submitted_by_user_id = actor_user_id
        session.blocked_from_cod = False
        session.block_reason = None
        session.risk_flags = self._build_risk_flags(session)
        db.session.flush()
        return previous_status

    def close_empty_session(self, driver_user_id: int, *, actor_user_id: int, reason: str) -> Optional[Tuple[int, str]]:
        """Force-close the driver's active session when there is no money in it, and open no next one. Never commits.

        Returns the session's id and the status it had, which ``audit_force_close`` needs after the commit, or None
        when he has no active session. Refuses with 409 ``CASH_SESSION_NOT_EMPTY`` unless every one of its figures,
        summed live, is zero (``CashFigures.is_empty``).

        Flushes. It reads the session under its row lock (``find_active_session``), which waits: a caller that must
        not wait holds that lock already.
        """
        session = self.find_active_session(driver_user_id, for_update=True)
        if session is None:
            return None
        if not self.cash_figures(session).is_empty:
            raise ConflictError(
                "There is cash in the driver's session, so it cannot be closed as empty",
                error_code="CASH_SESSION_NOT_EMPTY",
            )
        return session.id, self.apply_force_close(session, actor_user_id=actor_user_id, reason=reason)

    @staticmethod
    def audit_force_close(session: DriverCashSession, *, actor_user_id: int, previous_status: str) -> None:
        """THE audit event of a force-closed cash session. ``audit_logger`` writes through its own session, so the row
        stays when the caller rolls back: a caller that still may, writes it after its commit."""
        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="driver_cash_session_force_closed",
            severity=AuditSeverity.HIGH,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": session.driver_user_id,
                "actor_user_id": actor_user_id,
                "previous_status": previous_status,
                "reason": session.force_close_reason,
                "expected_cash_on_hand": float(session.expected_cash_on_hand or 0),
                "declared_cash": float(session.declared_cash or 0),
                "declared_variance": float(session.declared_variance or 0),
                "verified_cash": (float(session.verified_cash) if session.verified_cash is not None else None),
                "verified_variance": float(session.verified_variance or 0),
            },
        )

    def reopen_session(
        self,
        *,
        session_id: int,
        actor_user_id: int,
        reason: str,
        commit: bool = True,
    ) -> DriverCashSession:
        """Reopen a closed cash session so order-edit cascades can re-tally.

        Used when an admin retroactively edits a delivered order whose cash
        session has already been submitted/verified/resolved. The session
        returns to OPEN; the driver re-submits and an admin re-verifies via
        the usual submit/verify flow. Verification fields are cleared so the
        re-verification starts from a clean slate.
        """
        if not reason or not reason.strip():
            raise ValidationError("A reason is required to reopen a cash session")

        session = DriverCashSession.query.get(session_id)
        if not session:
            raise NotFoundError("Driver cash session not found")

        status = self._status_value(session.status)
        if status not in self.REOPEN_ALLOWED_STATUSES:
            raise ValidationError(
                f"Cannot reopen session with current status '{status}'",
            )

        # The partial unique index uq_driver_cash_sessions_driver_active allows one open, overdue or
        # partial session per driver. If a newer one exists, the admin must first resolve it
        # (verify/resolve) so re-opening this older session does not collide.
        active_conflict = self.active_session_conflict(session)
        if active_conflict:
            raise ConflictError(
                f"Cannot reopen session {session.id}: driver has another active "
                f"session (id={active_conflict.id}, status={self._status_value(active_conflict.status)}). "
                "Submit and verify the active session first.",
                error_code="CASH_SESSION_ACTIVE_CONFLICT",
            )

        now = self._now_utc()
        session.status = DriverCashSessionStatus.OPEN
        session.reopened_at = now
        session.reopened_by_user_id = actor_user_id
        session.reopened_reason = reason.strip()
        session.reopen_count = (session.reopen_count or 0) + 1
        # Clear verification trail so the re-verification cycle is unambiguous.
        session.submitted_at = None
        session.submitted_by_user_id = None
        session.verified_at = None
        session.verified_by_user_id = None
        session.verification_notes = None
        session.verification_reason_code = None
        session.force_close_reason = None
        # Unblock driver: the prior block was tied to the now-stale variance.
        if session.blocked_from_cod:
            session.blocked_from_cod = False
            session.block_reason = None
        # session_ended_at must clear too, otherwise the session looks closed
        # to listings that filter on it.
        session.session_ended_at = None

        # Void all prior handoffs so the driver re-submits from scratch.
        # We preserve the rows (not delete) for audit; the running sum that
        # backs declared_cash filters out voided handoffs.
        for prior_handoff in session.handoffs:
            if prior_handoff.voided_at is None:
                prior_handoff.voided_at = now
                prior_handoff.voided_by_user_id = actor_user_id
                prior_handoff.void_reason = "session_reopened"

        self.refresh_expected_cash(session)

        audit_logger.log_event(
            event_type=AuditEventType.SESSION_REOPENED,
            action="driver_cash_session_reopened",
            severity=AuditSeverity.HIGH,
            resource_type="driver_cash_session",
            resource_id=str(session.id),
            additional_data={
                "driver_user_id": session.driver_user_id,
                "actor_user_id": actor_user_id,
                "previous_status": status,
                "reopen_count": session.reopen_count,
                "reason": session.reopened_reason,
            },
        )

        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return session

    def mark_overdue_sessions(
        self,
        *,
        reference_time: Optional[datetime] = None,
    ) -> int:
        reference_time = self._as_aware_utc(reference_time) or self._now_utc()
        updated = 0
        for session_id in self._session_ids_in((DriverCashSessionStatus.OPEN,)):
            # The session lock first (MONEY-3): the figures below are summed under it, so a prepayment return
            # from this trip's cash that commits meanwhile is not overwritten by a stale on hand. A session
            # another writer closed while this one waited is skipped. Each session's lock is released (commit)
            # before the next is taken, whether or not anything changed: the sweep holds one session row at a
            # time, and none once it returns, so a driver's cash tap never waits on the sweep for long and the
            # sweep never holds one session while it waits on another.
            session = self.lock_session(session_id)
            if session is not None and session.status == DriverCashSessionStatus.OPEN:
                self.refresh_expected_cash(session)
                if not session.submitted_at and self._is_warning_due(session, reference_time=reference_time):
                    self._mark_overdue(session)
                    updated += 1
            db.session.commit()
        return updated

    def _session_ids_in(self, statuses: Tuple[DriverCashSessionStatus, ...]) -> List[int]:
        """The ids of the sessions in ``statuses``, in id order: what a sweep walks, one session lock at a time."""
        rows = (
            db.session.query(DriverCashSession.id)
            .filter(DriverCashSession.status.in_(statuses))
            .order_by(DriverCashSession.id)
            .all()
        )
        return [session_id for (session_id,) in rows]

    def _mark_overdue(self, session: DriverCashSession) -> None:
        """An OPEN session past its warning becomes OVERDUE: visible to managers, never blocking the driver's COD."""
        session.status = DriverCashSessionStatus.OVERDUE
        session.blocked_from_cod = False
        if session.block_reason == "reconciliation_overdue":
            session.block_reason = None
        session.risk_flags = self._build_risk_flags(session)

    def get_sessions_due_for_reminder(
        self,
        *,
        reference_time: Optional[datetime] = None,
    ) -> List[Tuple[DriverCashSession, str]]:
        """The sessions whose driver is due a reminder now, each with its stage.

        Like ``mark_overdue_sessions``, it refreshes each session under its row lock (MONEY-3), marks a due OPEN
        one OVERDUE, and commits before it locks the next: it returns holding no session row, so the reminders
        are sent with none held.
        """
        reference_time = self._as_aware_utc(reference_time) or self._now_utc()
        interval_minutes = int(current_app.config["COD_REMINDER_INTERVAL_MINUTES"])

        due_sessions: List[Tuple[DriverCashSession, str]] = []
        for session_id in self._session_ids_in(self.REMINDED_STATUSES):
            session = self.lock_session(session_id)
            if session is not None and session.status in self.REMINDED_STATUSES:
                self.refresh_expected_cash(session)
                if self._reminder_due(session, reference_time=reference_time, interval_minutes=interval_minutes):
                    if session.status == DriverCashSessionStatus.OPEN:
                        self._mark_overdue(session)
                    # Everything he holds waits for the office: managers still see the session overdue, but there
                    # is nothing for him to hand in, so he is not reminded (the bot's ``await_expense_decision``).
                    # Nor is former staff, whose old session a correction can reopen (ruling 18, as
                    # `StaffService.staff_push_chat_id`; the reminder also has an in-app copy, so a missing Telegram
                    # id does not count here).
                    waiting = self._sum_waiting_expenses(session)
                    office_only = self.awaits_office_only(self.cash_held_now(session, waiting=waiting), waiting)
                    if not (office_only or is_former_staff(session.driver_user_id)):
                        due_sessions.append((session, "overdue"))
            db.session.commit()

        return due_sessions

    def _reminder_due(self, session: DriverCashSession, *, reference_time: datetime, interval_minutes: int) -> bool:
        """Not closed, not reminded within the last ``interval_minutes``, and past its warning."""
        if session.submitted_at:
            return False
        if session.last_reminder_at:
            elapsed = reference_time - self._as_aware_utc(session.last_reminder_at)
            if elapsed < timedelta(minutes=interval_minutes):
                return False
        return self._is_warning_due(session, reference_time=reference_time)

    def send_due_reconciliation_reminders(
        self,
        *,
        reference_time: Optional[datetime] = None,
    ) -> Dict[str, int]:
        reference_time = self._as_aware_utc(reference_time) or self._now_utc()
        pending = self.get_sessions_due_for_reminder(reference_time=reference_time)
        sent = 0
        failed = 0
        for session, stage in pending:
            # Read again: no lock is held across a send, so the driver may have handed in everything while the
            # messages before his were sent (each Telegram call can take 15 s). A closed trip gets no reminder.
            db.session.refresh(session)
            if session.status not in self.REMINDED_STATUSES or session.submitted_at:
                continue
            try:
                self._send_driver_reconciliation_reminder(session, stage=stage)
            except Exception:
                failed += 1
                continue
            session.last_reminder_at = reference_time
            session.reminder_stage = stage
            # Committed per driver: the stamp's UPDATE holds the row until commit, and the next driver's
            # Telegram call must not run under it. It writes these two columns only, never the cash figures.
            db.session.commit()
            sent += 1

        return {"sent": sent, "failed": failed}

    def _send_driver_reconciliation_reminder(self, session: DriverCashSession, *, stage: str) -> None:
        driver = session.driver_user or User.query.get(session.driver_user_id)
        if not driver:
            return

        from business_app.services.notification_service import NotificationService
        from business_app.utils.translations import get_translation

        # B-1: localize backend-emitted staff Telegram notifications.
        # The driver's preferred_language is the source of truth — falling
        # back to 'en' only when the column is null. Translation keys live
        # in scripts/seed_staff_translations.py and are seeded under the
        # 'staff_bot' category, so the same DB row backs both the staff bot
        # i18n.get(...) calls and these backend-side lookups.
        driver_language = getattr(driver, "preferred_language", None) or "en"
        body_key = (
            "staff.notification.reconciliation_reminder_overdue"
            if stage == "overdue"
            else "staff.notification.reconciliation_reminder_due"
        )
        body_args = {
            "date": session.session_started_at.date().isoformat(),
            "expected_cash": f"{float(session.expected_cash_on_hand or 0):,.0f}",
        }
        # While claims wait on the trip the reminder names what he can hand in now beside what waits. The key and
        # its arguments are decided ONCE: the Telegram text and the in-app notification both use this pair.
        waiting = self._sum_waiting_expenses(session)
        if waiting > Decimal("0.00"):
            body_key = "staff.notification.reconciliation_reminder_overdue_expenses_waiting"
            body_args["hand_in_now"] = f"{float(self.cash_held_now(session, waiting=waiting)):,.0f}"
            body_args["waiting"] = f"{float(waiting):,.0f}"
        body = get_translation(body_key, language=driver_language, **body_args)
        subject = get_translation(
            "staff.notification.subject.driver_cash_reconciliation",
            language=driver_language,
        )

        # The legacy `template_override.get_translated` lambda ignored its
        # `language` argument and always returned the pre-built string. We
        # now resolve per language so the in-app and Telegram surfaces both
        # honour the recipient's preference.
        def _get_translated(field_name, lang):
            target_lang = lang or driver_language
            if field_name == "subject":
                return get_translation(
                    "staff.notification.subject.driver_cash_reconciliation",
                    language=target_lang,
                )
            return get_translation(body_key, language=target_lang, **body_args)

        template = SimpleNamespace(
            subject=subject,
            content=body,
            get_translated=_get_translated,
        )

        notification_service = NotificationService()
        notification_service.send_notification(
            user_id=driver.id,
            notification_type=NotificationType.SYSTEM_ALERT,
            channels=[NotificationChannel.IN_APP],
            template_data={
                "session_started_at": (session.session_started_at.isoformat() if session.session_started_at else None),
                "expected_cash_on_hand": float(session.expected_cash_on_hand or 0),
                "reminder_stage": stage,
            },
            template_override=template,
        )

        if getattr(driver, "telegram_id", None):
            # Pass `language` explicitly so the Telegram path resolves in the
            # driver's language even if NotificationService falls back to
            # `user.preferred_language` lookup downstream.
            notification_service.send_staff_telegram_message(driver, body, language=driver_language)

    def notify_managers_about_exception_sessions(self) -> int:
        high_risk_sessions = DriverCashSession.query.filter(
            DriverCashSession.status.in_(
                [
                    DriverCashSessionStatus.OVERDUE,
                    DriverCashSessionStatus.MISMATCH,
                ]
            ),
        ).count()
        if not high_risk_sessions:
            return 0

        managers = User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]),
            User.status == "active",
        ).all()
        if not managers:
            return 0

        from business_app.services.notification_service import NotificationService
        from business_app.utils.translations import get_translation

        # B-1: each manager may speak a different language, so we can't
        # build the body once outside the loop the way the legacy code did.
        # The translation lookup is Redis-cached, so per-manager calls are
        # effectively free after the first warm read.
        notified = 0
        for manager in managers:
            try:
                manager_language = getattr(manager, "preferred_language", None) or "en"
                body = get_translation(
                    "staff.notification.manager_exception_summary",
                    language=manager_language,
                    count=high_risk_sessions,
                )

                def _get_translated(field_name, lang, _count=high_risk_sessions):
                    target_lang = lang or manager_language
                    if field_name == "subject":
                        return get_translation(
                            "staff.notification.subject.driver_cash_exceptions",
                            language=target_lang,
                        )
                    return get_translation(
                        "staff.notification.manager_exception_summary",
                        language=target_lang,
                        count=_count,
                    )

                template = SimpleNamespace(
                    subject=get_translation(
                        "staff.notification.subject.driver_cash_exceptions",
                        language=manager_language,
                    ),
                    content=body,
                    get_translated=_get_translated,
                )
                NotificationService().send_notification(
                    user_id=manager.id,
                    notification_type=NotificationType.SYSTEM_ALERT,
                    channels=[NotificationChannel.IN_APP],
                    template_data={
                        "high_risk_session_count": high_risk_sessions,
                    },
                    template_override=template,
                )
                notified += 1
            except Exception:
                continue
        return notified

    def is_driver_blocked_from_cod(self, driver_user_id: int) -> bool:
        blocked_session = DriverCashSession.query.filter(
            DriverCashSession.driver_user_id == driver_user_id,
            DriverCashSession.blocked_from_cod.is_(True),
        ).first()
        return blocked_session is not None

    def get_open_session_for_driver(self, driver_user_id: int) -> DriverCashSession:
        return self.get_or_create_session(driver_user_id=driver_user_id)

    def get_session_detail(self, session_id: int) -> Dict[str, Any]:
        session = DriverCashSession.query.options(
            joinedload(DriverCashSession.driver_user),
            joinedload(DriverCashSession.cash_collection_events).joinedload(CashCollectionEvent.customer),
            joinedload(DriverCashSession.cash_collection_events).joinedload(CashCollectionEvent.order),
            joinedload(DriverCashSession.cash_collection_events)
            .joinedload(CashCollectionEvent.allocations)
            .joinedload(CashCollectionAllocation.order),
            joinedload(DriverCashSession.cash_collection_events)
            .joinedload(CashCollectionEvent.allocations)
            .joinedload(CashCollectionAllocation.payment)
            .joinedload(Payment.order),
        ).get(session_id)
        if not session:
            raise NotFoundError("Driver cash session not found")
        self.refresh_expected_cash(session)
        return self._serialize_session(session, include_events=True)

    def _event_stats_for_sessions(self, session_ids: List[int]) -> Dict[int, Dict[str, int]]:
        if not session_ids:
            return {}
        rows = (
            db.session.query(
                CashCollectionEvent.driver_cash_session_id,
                func.count(CashCollectionEvent.id),
                func.count(func.distinct(CashCollectionEvent.delivery_id)),
            )
            .filter(
                CashCollectionEvent.driver_cash_session_id.in_(session_ids),
                CashCollectionEvent.voided_at.is_(None),
            )
            .group_by(CashCollectionEvent.driver_cash_session_id)
            .all()
        )
        return {
            session_id: {
                "event_count": int(event_count or 0),
                "delivery_count": int(delivery_count or 0),
            }
            for session_id, event_count, delivery_count in rows
        }

    def _apply_session_window_filters(self, query, *, start_date: Optional[Any], end_date: Optional[Any]):
        # Only genuinely active (open/partial/overdue) sessions count as "ongoing"
        # and stay visible in every window. Closed sessions use their real end
        # date — note session_ended_at is NULL for sessions verified/resolved
        # without a driver submission, so fall back through other close timestamps.
        is_active = DriverCashSession.status.in_(
            [
                DriverCashSessionStatus.OPEN,
                DriverCashSessionStatus.PARTIAL,
                DriverCashSessionStatus.OVERDUE,
            ]
        )
        effective_end = func.coalesce(
            DriverCashSession.session_ended_at,
            DriverCashSession.submitted_at,
            DriverCashSession.verified_at,
            DriverCashSession.last_cash_activity_at,
            DriverCashSession.updated_at,
        )
        # The window dates are operator-local (DISPLAY_TIMEZONE). Convert each
        # local day boundary to a UTC instant and compare the UTC timestamp
        # columns directly. Comparing func.date(col) (which yields the *UTC*
        # date) against a local date previously dropped early-local-morning
        # sessions (00:00-05:00 Tashkent = still the previous UTC day) from
        # "today" and leaked just-after-local-midnight sessions into it.
        tz = ZoneInfo(current_app.config.get("DISPLAY_TIMEZONE", "Asia/Tashkent"))
        if start_date:
            normalized_start = self._coerce_date(start_date)
            start_utc = datetime(
                normalized_start.year, normalized_start.month, normalized_start.day, tzinfo=tz
            ).astimezone(UTC)
            query = query.filter(
                or_(
                    is_active,
                    effective_end >= start_utc,
                )
            )
        if end_date:
            normalized_end = self._coerce_date(end_date)
            # Inclusive of the whole local end-day -> strictly before next local midnight.
            end_exclusive_utc = (
                datetime(normalized_end.year, normalized_end.month, normalized_end.day, tzinfo=tz) + timedelta(days=1)
            ).astimezone(UTC)
            query = query.filter(DriverCashSession.session_started_at < end_exclusive_utc)
        return query

    def _apply_warning_only_filter(self, query):
        now = self._now_utc()
        cutoff_started_at = now - timedelta(days=self._warning_days())
        return query.filter(
            DriverCashSession.status.in_(
                [
                    DriverCashSessionStatus.OPEN,
                    DriverCashSessionStatus.PARTIAL,
                    DriverCashSessionStatus.OVERDUE,
                ]
            ),
            DriverCashSession.blocked_from_cod.is_(False),
            DriverCashSession.submitted_at.is_(None),
            DriverCashSession.gross_cash_collected > 0,
            or_(
                DriverCashSession.warning_due_at <= now,
                DriverCashSession.warning_due_at.is_(None)
                & (DriverCashSession.session_started_at <= cutoff_started_at),
            ),
        )

    def list_sessions(
        self,
        *,
        page: int = 1,
        per_page: int = 20,
        status: Optional[str] = None,
        driver_user_id: Optional[int] = None,
        start_date: Optional[Any] = None,
        end_date: Optional[Any] = None,
        blocked_only: bool = False,
        warning_only: bool = False,
        min_session_age_days: Optional[int] = None,
    ) -> Dict[str, Any]:
        query = DriverCashSession.query.options(
            joinedload(DriverCashSession.driver_user),
        )

        if status:
            try:
                status_enum = DriverCashSessionStatus(status)
            except ValueError as exc:
                raise ValidationError("Invalid driver cash session status") from exc
            query = query.filter(DriverCashSession.status == status_enum)
        if driver_user_id:
            query = query.filter(DriverCashSession.driver_user_id == driver_user_id)
        query = self._apply_session_window_filters(query, start_date=start_date, end_date=end_date)
        if blocked_only:
            query = query.filter(DriverCashSession.blocked_from_cod.is_(True))
        if warning_only:
            query = self._apply_warning_only_filter(query)
        if min_session_age_days is not None:
            try:
                min_days = max(0, int(min_session_age_days))
            except (TypeError, ValueError) as exc:
                raise ValidationError("min_session_age_days must be an integer") from exc
            cutoff = self._now_utc() - timedelta(days=min_days)
            query = query.filter(DriverCashSession.session_started_at <= cutoff)

        pagination = query.order_by(
            DriverCashSession.session_started_at.desc(),
            DriverCashSession.id.desc(),
        ).paginate(page=page, per_page=min(per_page, 100), error_out=False)

        session_ids = [session.id for session in pagination.items]
        event_stats = self._event_stats_for_sessions(session_ids)
        expense_totals = self.expense_totals_for_sessions(session_ids)
        items = []
        for session in pagination.items:
            items.append(
                self._serialize_session(
                    session,
                    event_stats=event_stats.get(session.id),
                    expense_totals=expense_totals[session.id],
                )
            )

        return {
            "items": items,
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
        }

    def get_report(
        self,
        *,
        driver_user_id: Optional[int] = None,
        page: int = 1,
        per_page: int = 20,
        status: Optional[str] = None,
        blocked_only: bool = False,
        start_date: Optional[Any] = None,
        end_date: Optional[Any] = None,
        warning_only: bool = False,
        min_session_age_days: Optional[int] = None,
    ) -> Dict[str, Any]:
        # No dates = the last 7 local days, today included. No length cap.
        start_date, end_date = parse_date_range(start_date, end_date, capped=False)
        sessions_result = self.list_sessions(
            page=page,
            per_page=per_page,
            status=status,
            driver_user_id=driver_user_id,
            start_date=start_date,
            end_date=end_date,
            blocked_only=blocked_only,
            warning_only=warning_only,
            min_session_age_days=min_session_age_days,
        )

        report_query = DriverCashSession.query.options(
            joinedload(DriverCashSession.driver_user),
        )
        report_query = self._apply_session_window_filters(report_query, start_date=start_date, end_date=end_date)
        if status:
            try:
                status_enum = DriverCashSessionStatus(status)
            except ValueError as exc:
                raise ValidationError("Invalid driver cash session status") from exc
            report_query = report_query.filter(DriverCashSession.status == status_enum)
        if driver_user_id:
            report_query = report_query.filter(DriverCashSession.driver_user_id == driver_user_id)
        if blocked_only:
            report_query = report_query.filter(DriverCashSession.blocked_from_cod.is_(True))
        if warning_only:
            report_query = self._apply_warning_only_filter(report_query)
        if min_session_age_days is not None:
            try:
                min_days = max(0, int(min_session_age_days))
            except (TypeError, ValueError) as exc:
                raise ValidationError("min_session_age_days must be an integer") from exc
            report_query = report_query.filter(
                DriverCashSession.session_started_at <= self._now_utc() - timedelta(days=min_days)
            )

        sessions = report_query.order_by(
            DriverCashSession.session_started_at.desc(),
            DriverCashSession.id.desc(),
        ).all()

        driver_rows: Dict[int, Dict[str, Any]] = defaultdict(
            lambda: {
                "driver_id": None,
                "driver_name": None,
                "phone": None,
                "delivery_count": 0,
                "total_cash_collected": 0.0,
                "expected_cash": 0.0,
                "expected_cash_on_hand": 0.0,
                "declared_cash": 0.0,
                "verified_cash": 0.0,
                "declared_variance": 0.0,
                "verified_variance": 0.0,
                "expenses_approved_total": 0.0,
                "open_session_count": 0,
                "partial_session_count": 0,
                "submitted_session_count": 0,
                "verified_session_count": 0,
                "resolved_session_count": 0,
                "mismatch_session_count": 0,
                "overdue_session_count": 0,
                "warning_session_count": 0,
                "blocked_session_count": 0,
                "session_count": 0,
            }
        )
        summary = {
            "session_count": 0,
            "open_session_count": 0,
            "partial_session_count": 0,
            "submitted_session_count": 0,
            "verified_session_count": 0,
            "resolved_session_count": 0,
            "mismatch_session_count": 0,
            "overdue_session_count": 0,
            "warning_session_count": 0,
            "blocked_session_count": 0,
            "expected_cash_total": 0.0,
            "expected_cash_on_hand_total": 0.0,
            "declared_cash_total": 0.0,
            "verified_cash_total": 0.0,
            "declared_variance_total": 0.0,
            "verified_variance_total": 0.0,
            "expenses_approved_total": 0.0,
            "driver_count": 0,
        }

        event_stats = self._event_stats_for_sessions([session.id for session in sessions])
        expense_totals = self.expense_totals_for_sessions([session.id for session in sessions])
        for session in sessions:
            driver = session.driver_user
            row = driver_rows[session.driver_user_id]
            if row["driver_id"] is None:
                row["driver_id"] = session.driver_user_id
                row["driver_name"] = driver.full_name if driver else None
                row["phone"] = driver.phone if driver else None

            row["session_count"] += 1
            row["total_cash_collected"] += float(session.gross_cash_collected or 0)
            row["expected_cash"] += float(session.expected_cash or 0)
            row["expected_cash_on_hand"] += float(session.expected_cash_on_hand or 0)
            row["declared_cash"] += float(session.declared_cash or 0)
            row["verified_cash"] += float(session.verified_cash or 0)
            row["declared_variance"] += float(session.declared_variance or 0)
            row["verified_variance"] += float(session.verified_variance or 0)
            row["expenses_approved_total"] += float(expense_totals[session.id].approved)
            row["delivery_count"] += int(event_stats.get(session.id, {}).get("delivery_count", 0))
            if session.status == DriverCashSessionStatus.OPEN:
                row["open_session_count"] += 1
                summary["open_session_count"] += 1
            if session.status == DriverCashSessionStatus.PARTIAL:
                row["partial_session_count"] += 1
                summary["partial_session_count"] += 1
            if session.status == DriverCashSessionStatus.SUBMITTED:
                row["submitted_session_count"] += 1
                summary["submitted_session_count"] += 1
            if session.status == DriverCashSessionStatus.VERIFIED:
                row["verified_session_count"] += 1
                summary["verified_session_count"] += 1
            if session.status == DriverCashSessionStatus.RESOLVED:
                row["resolved_session_count"] += 1
                summary["resolved_session_count"] += 1
            if session.status == DriverCashSessionStatus.MISMATCH:
                row["mismatch_session_count"] += 1
                summary["mismatch_session_count"] += 1
            is_warning_session = (
                not session.blocked_from_cod
                and self._status_value(session.status)
                in {
                    DriverCashSessionStatus.OPEN.value,
                    DriverCashSessionStatus.PARTIAL.value,
                    DriverCashSessionStatus.OVERDUE.value,
                }
                and self._is_warning_due(session)
            )
            if session.status == DriverCashSessionStatus.OVERDUE:
                row["overdue_session_count"] += 1
                summary["overdue_session_count"] += 1
            if is_warning_session:
                row["warning_session_count"] += 1
                summary["warning_session_count"] += 1
            if session.blocked_from_cod:
                row["blocked_session_count"] += 1
                summary["blocked_session_count"] += 1

            summary["session_count"] += 1
            summary["expected_cash_total"] += float(session.expected_cash or 0)
            summary["expected_cash_on_hand_total"] += float(session.expected_cash_on_hand or 0)
            summary["declared_cash_total"] += float(session.declared_cash or 0)
            summary["verified_cash_total"] += float(session.verified_cash or 0)
            summary["declared_variance_total"] += float(session.declared_variance or 0)
            summary["verified_variance_total"] += float(session.verified_variance or 0)
            summary["expenses_approved_total"] += float(expense_totals[session.id].approved)

        summary["driver_count"] = len(driver_rows)
        report = sorted(
            driver_rows.values(),
            key=lambda item: ((item["blocked_session_count"] * -1), item["driver_name"] or ""),
        )

        return {
            "report": report,
            "sessions": sessions_result["items"],
            "summary": summary,
            "grand_total_cash": summary["expected_cash_total"],
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "page": sessions_result["page"],
            "per_page": sessions_result["per_page"],
            "total": sessions_result["total"],
        }
