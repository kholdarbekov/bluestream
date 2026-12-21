"""What a person still holds (spec 2026-12-16 §5.2, §5.3): the one reader behind the Deactivate warning and the removal.

- A **block** is company goods or money the office must settle first.
- A **settle** is a leftover the removal clears by itself.
- A **note** is only shown.

`StaffHoldings.report` writes and locks nothing, and never asks who the person is: someone already switched off, a
driver or an agent with no profile row and a customer all get whatever they hold. Every rule belongs to the service
that owns the item and is read from there.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import or_

from business_app import db
from business_app.models.bottle import DriverBottleTransfer
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.driver_expense import DriverCashExpense
from business_app.models.order import Order
from business_app.models.payment import DriverCashSession
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.sales_pay import SalesPayPenalty
from business_app.models.tryout import TryoutTask
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.driver_reconciliation_service import CashFigures, DriverReconciliationService
from business_app.services.eta_plan.scope import driver_held_rows_filter
from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService
from business_app.services.sales.outlet_service import OutletService
from business_app.services.sales.pay_statement_service import SalesPayStatementService
from business_app.services.sales.visit_service import VisitService
from business_app.services.sales.work_calendar import WorkCalendarService
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from business_app.services.van_stock_service import VanStockService
from business_app.utils.exceptions import NotFoundError
from business_app.utils.local_windows import local_date
from business_app.utils.user_types import customer_type_without_staff, has_legacy_staff_type
from shared.enums import DeliveryStatus, DriverBottleTransferStatus, DriverCashSessionStatus, UserType

# The codes, in the order the rows are listed. For the blocks it is the order that works: a waiting claim refuses every
# office action on its cash session, and resolving a bottle dispute can open a new trip in the person's name.
BLOCK_CODES = (
    "stops_in_progress",
    "claims_pending",
    "cash_in_hand",
    "cash_unchecked",
    "bottle_transfer_open",
    "trip_open",
    "stock_transfer_pending",
    "van_stock_held",
    "recount_pending",
    "stock_case_open",
    "customer_type_linked",
)
SETTLE_CODES = (
    "stops_assigned",
    "tryout_tasks",
    "co_trip",
    "cash_session_empty",
    "open_visit",
    "outlets",
    "employment",
    "profiles",
)
PAY_OWED = "pay_owed"
NOTE_CODES = (PAY_OWED, "penalties_undecided", "agent_orders_waiting", "stock_answers_waiting")


@dataclass(frozen=True)
class Holding:
    """One row: `count` things of one kind, their `ids` ascending (what an id names depends on the code), and the
    money in them when the row is about money."""

    code: str
    count: int
    amount: Optional[Decimal]
    ids: List[int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "count": self.count,
            "amount": None if self.amount is None else float(self.amount),
            "ids": self.ids,
        }


@dataclass(frozen=True)
class HoldingsReport:
    """Everything the person holds. A kind he holds none of has no row."""

    blocks: List[Holding]
    settles: List[Holding]
    notes: List[Holding]

    def to_dict(self, *, show_pay: bool) -> Dict[str, List[Dict[str, Any]]]:
        """The rows as published. Every pay figure is an admin's only, so `show_pay=False` drops the `pay_owed` rows."""
        notes = [note for note in self.notes if show_pay or note.code != PAY_OWED]
        return {
            "blocks": [block.to_dict() for block in self.blocks],
            "settles": [settle.to_dict() for settle in self.settles],
            "notes": [note.to_dict() for note in notes],
        }


def _row(
    code: str, ids: Iterable[int] = (), *, count: Optional[int] = None, amount: Optional[Decimal] = None
) -> List[Holding]:
    """The row, or nothing when there is nothing to list. `count` is the number of ids unless the row counts something
    else."""
    ids = sorted(ids)
    count = len(ids) if count is None else count
    return [Holding(code, count, amount, ids)] if count else []


def _ids(column, *criteria) -> List[int]:
    return [found for (found,) in db.session.query(column).filter(*criteria)]


class StaffHoldings:
    """Reads what a person still holds. Never commits, flushes or locks."""

    @staticmethod
    def report(user_id: int) -> HoldingsReport:
        user = db.session.get(User, user_id)
        if user is None:
            raise NotFoundError("User not found")
        rows = [
            *_stops(user.id),
            *_cash(user.id),
            *_bottles(user.id),
            *_van_stock(user.id),
            *_account(user),
            *_sales(user.id),
        ]

        def listed(codes: Tuple[str, ...]) -> List[Holding]:
            return [holding for code in codes for holding in rows if holding.code == code]

        return HoldingsReport(blocks=listed(BLOCK_CODES), settles=listed(SETTLE_CODES), notes=listed(NOTE_CODES))


def _stops(uid: int) -> List[Holding]:
    """Delivery stops of live orders, and try-out tasks."""
    held = (
        db.session.query(Delivery.id, Delivery.status)
        .join(Order, Delivery.order_id == Order.id)
        .filter(driver_held_rows_filter(), Delivery.delivery_person_id == uid)
        .all()
    )
    tasks = _ids(
        TryoutTask.id,
        TryoutTask.assigned_driver_user_id == uid,
        TryoutTask.status.in_(TryoutService.OPEN_TASK_STATUSES),
    )
    return [
        *_row("stops_in_progress", [i for i, status in held if status in StaffService.IN_PROGRESS_DELIVERY_STATUSES]),
        *_row("stops_assigned", [i for i, status in held if status == DeliveryStatus.ASSIGNED]),
        *_row("tryout_tasks", tasks),
    ]


def _cash(uid: int) -> List[Holding]:
    """Expense claims and cash sessions. `cash_in_hand` is what he still has to hand in, net of his waiting claims, and
    is below zero when he handed in too much."""
    claims = (
        db.session.query(DriverCashExpense.id, DriverCashExpense.amount)
        .filter(DriverCashExpense.driver_user_id == uid, DriverCashExpense.status == DriverCashExpense.PENDING)
        .all()
    )
    unchecked = (
        db.session.query(DriverCashSession.id, DriverCashSession.declared_cash)
        .filter(
            DriverCashSession.driver_user_id == uid,
            DriverCashSession.status.in_([DriverCashSessionStatus.SUBMITTED, DriverCashSessionStatus.MISMATCH]),
        )
        .all()
    )
    rows = [
        *_row("claims_pending", [i for i, _ in claims], amount=sum(amount for _, amount in claims)),
        *_row("cash_unchecked", [i for i, _ in unchecked], amount=sum(declared or 0 for _, declared in unchecked)),
    ]
    reconciliation = DriverReconciliationService()
    session = reconciliation.find_active_session(uid)
    if session is None:
        return rows
    if CashFigures.from_session(session).is_empty:
        return [*rows, *_row("cash_session_empty", [session.id])]
    return [*rows, *_row("cash_in_hand", [session.id], amount=reconciliation.cash_held_now(session))]


def _bottles(uid: int) -> List[Holding]:
    """Bottle transfers, his own trip, and the colleague's trip he rides on."""
    transfers = _ids(
        DriverBottleTransfer.id,
        or_(DriverBottleTransfer.sender_driver_id == uid, DriverBottleTransfer.receiver_driver_id == uid),
        DriverBottleTransfer.status.in_([DriverBottleTransferStatus.PENDING, DriverBottleTransferStatus.DISPUTED]),
    )
    tracking = BottleTrackingService()
    trip = tracking.get_open_session(uid)
    ride = tracking.get_active_membership(uid)
    return [
        *_row("bottle_transfer_open", transfers),
        *_row("trip_open", [trip.id] if trip else []),
        *_row("co_trip", [ride.session_id] if ride else []),
    ]


def _van_stock(uid: int) -> List[Holding]:
    """Van stock. `van_stock_held` lists the vans and counts the units on them; `stock_answers_waiting` counts the loads
    too, but lists only the counts: a load has no admin page."""
    business = VanStockService.driver_stock_business(uid)
    waiting = len(business.waiting_count_ids) + len(business.waiting_load_ids)
    return [
        *_row("stock_transfer_pending", business.transfer_ids),
        *_row("van_stock_held", business.held_vehicle_ids, count=business.held_units),
        *_row("recount_pending", business.recount_ids),
        *_row("stock_case_open", business.case_ids),
        *_row("stock_answers_waiting", business.waiting_count_ids, count=waiting),
    ]


def _account(user: User) -> List[Holding]:
    """The customer type the account falls back to, and the staff profiles that are on (two tables, so no ids)."""
    becomes_linked_entity = (
        has_legacy_staff_type(user)
        and customer_type_without_staff(user) == UserType.ENTITY.value
        and CustomerLinkService.is_linked_or_grouped(user)
    )
    profiles = sum(
        model.query.filter(model.user_id == user.id, model.is_active.is_(True)).count()
        for model in (DeliveryPerson, SalesAgentProfile)
    )
    return [
        *_row("customer_type_linked", [user.id] if becomes_linked_entity else []),
        *_row("profiles", count=profiles),
    ]


def _sales(uid: int) -> List[Holding]:
    """A sales agent's visit, outlets, employment and pay. Pay the company owes him and what he owes are two rows, never
    netted."""
    visit = VisitService.current(uid)
    start, end = WorkCalendarService.employment(uid)
    employed = start is not None and (end is None or end > local_date())
    unpaid = SalesPayStatementService.unpaid_statements(uid)
    owing = SalesPayStatementService.outstanding_owed(uid)
    return [
        *_row("open_visit", [visit.id] if visit else []),
        *_row("outlets", _ids(Outlet.id, OutletService.leaving_agent_filter(uid))),
        *_row("employment", count=int(employed)),
        *_row(PAY_OWED, [statement.id for statement in unpaid], amount=sum(s.total_amount for s in unpaid)),
        *(_row(PAY_OWED, [owing.id], amount=-owing.owed_amount) if owing else []),
        *_row(
            "penalties_undecided",
            _ids(SalesPayPenalty.id, SalesPayPenalty.agent_user_id == uid, SalesPayPenalty.status == "proposed"),
        ),
        *_row("agent_orders_waiting", AgentOrderApprovalService.pending_order_ids(uid)),
    ]
