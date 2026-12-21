"""Every row a removal from staff writes, locked before it writes any, without waiting for one (spec 2026-12-16 §6.3).

No fixed order is safe for it: an order edit locks the driver and then the orders, a cancel the orders and then the
driver. So every lock here is NOWAIT. A row somebody else holds raises `DepartureBusy`, the caller rolls back and starts
again, and a transaction that never waits cannot be part of a deadlock. Every other path keeps THE lock order (the
block above `CashCollectionService.lock_order_rows`).

The settling cores ask for some of these rows again with a plain lock. They hold them already, so they do not wait.

This module never commits and never rolls back: the caller owns the transaction.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import or_, text

from business_app import db
from business_app.models.bottle import (
    DriverBottleSession,
    DriverBottleSessionOrder,
    DriverBottleTransfer,
    DriverSessionMembership,
)
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute
from business_app.models.order import Order
from business_app.models.payment import DriverCashSession
from business_app.models.reorder_reminder import SUSPENDABLE_EPISODE_STATUSES, ReorderReminderEpisode
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.sales_pay import SalesPayPeriod
from business_app.models.sales_visits import Visit
from business_app.models.tryout import ProductTryout, TryoutTask
from business_app.models.user import User, UserSession
from business_app.services.admin_account_guard import lock_account_rows
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.services.eta_plan.scope import driver_held_rows_filter
from business_app.services.inventory_service import InventoryService
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.services.route_optimization_service import _driver_day_start_utc
from business_app.services.sales.outlet_service import OutletService
from business_app.services.staff_departure.holdings import HoldingsReport
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from business_app.services.van_stock_service import VanStockService
from business_app.utils.exceptions import NotFoundError
from business_app.utils.local_windows import month_start
from shared.enums import (
    DriverBottleSessionStatus,
    DriverBottleTransferStatus,
    DriverCashSessionStatus,
    DriverSessionMembershipStatus,
    UserRole,
)

# Only a backstop, for the locks PostgreSQL takes by itself (a foreign key, a unique index). Even a short wait can make
# somebody else the victim of a deadlock, so every row a settling step writes belongs in `_lock_all`.
LOCK_TIMEOUT_MS = 200

_LOCK_NOT_AVAILABLE = "55P03"  # NOWAIT, and `lock_timeout`
_DEADLOCK_DETECTED = "40P01"
_UNIQUE_VIOLATION = "23505"
# The rows a removal may be the first to insert, by the constraint another first insert breaks. Inserted by somebody
# else meanwhile (the customer's own switch writes their first reminder setting), the next attempt finds and holds it.
_INSERTED_MEANWHILE = frozenset({"pk_reorder_reminder_settings"})

_FOR_UPDATE = {"nowait": True}
_FOR_NO_KEY_UPDATE = {"nowait": True, "key_share": True}
_FOR_KEY_SHARE = {"nowait": True, "read": True, "key_share": True}


class DepartureBusy(Exception):
    """Something of theirs is being changed right now: roll back and start again.

    Not a `ConflictError`: `ExceptionMapper` maps an exception by its exact type, so a subclass would answer 500."""


def is_busy(exc: BaseException) -> bool:
    """Whether PostgreSQL refused because another transaction was in the way: a lock it could not have, or a first
    insert of a row in `_INSERTED_MEANWHILE` that another transaction made first. Any other duplicate is a real error.
    Also true of an owner's own error that carries the database's one as `.orig`
    (`BottleTrackingService._raise_scope_busy`)."""
    error = getattr(exc, "orig", None)
    code = getattr(error, "pgcode", None)
    if code == _UNIQUE_VIOLATION:
        return getattr(getattr(error, "diag", None), "constraint_name", None) in _INSERTED_MEANWHILE
    return code in (_LOCK_NOT_AVAILABLE, _DEADLOCK_DETECTED)


@dataclass(frozen=True)
class LockedStaff:
    """The person, and what of theirs the caller now holds."""

    user: User
    profile: Optional[DeliveryPerson]
    agent_profile: Optional[SalesAgentProfile]
    visit: Optional[Visit]
    deliveries: Dict[int, Delivery]
    tryout_task_ids: Set[int]
    outlet_ids: Set[int]

    def covers(self, report: HoldingsReport) -> bool:
        """Whether every stop, try-out task, shop and open visit of a `report` read after the locks is held here. One
        that appeared in between is not: the caller starts again."""
        held = {
            "stops_assigned": set(self.deliveries),
            "tryout_tasks": self.tryout_task_ids,
            "outlets": self.outlet_ids,
            "open_visit": set() if self.visit is None else {self.visit.id},
        }
        return all(held[settle.code].issuperset(settle.ids) for settle in report.settles if settle.code in held)


def lock_for_departure(user_id: int, *, outlets_to: Optional[int] = None) -> LockedStaff:
    """Lock every row the removal of `user_id` writes until the caller's transaction ends, waiting for none.

    `outlets_to` is the agent who gets the shops, if one does. A no-op lock on SQLite.

    Raises:
        DepartureBusy: somebody else holds one of the rows, or the person became an admin or a driver meanwhile.
        NotFoundError: STAFF_USER_NOT_FOUND, no such account.
    """
    if db.session.get_bind().dialect.name == "postgresql":
        db.session.execute(text(f"SET LOCAL lock_timeout = '{int(LOCK_TIMEOUT_MS)}ms'"))
    try:
        return _lock_all(user_id, outlets_to)
    except Exception as exc:
        if is_busy(exc):
            raise DepartureBusy("Something of theirs is being changed right now") from exc
        raise


def _lock_all(user_id: int, outlets_to: Optional[int]) -> LockedStaff:
    user = db.session.get(User, user_id, populate_existing=True)
    if user is None:
        raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")
    chosen_for = every_admin, products = _wider_rows(user)

    visit = _open_visit(user_id)
    outlet_ids = _lock_outlets(user_id, visit)
    tryout_task_ids = _lock_tryouts(user_id)
    deliveries = _held_deliveries(user_id)
    _lock_orders(deliveries, visit)
    if products:
        InventoryService.lock_product_rows([product.id for product in VanStockService.count_products()], nowait=True)
    profile = (
        DeliveryPerson.query.filter_by(user_id=user_id)
        # FOR UPDATE: what a bottle send, a try-out task and a collection take of this row is FOR KEY SHARE.
        .with_for_update(**_FOR_UPDATE)
        .populate_existing()
        .one_or_none()
    )
    user = _lock_user(user_id, every_admin=every_admin)
    if user is None or _wider_rows(user) != chosen_for:
        raise DepartureBusy("The account was changed while its rows were being locked")
    agent_profile = _lock_agent_profiles(user_id, outlets_to)
    _lock_pay_periods(agent_profile)
    _lock_trips(user_id)
    _lock_route(user_id)
    _lock_cash_session(user_id)
    _lock_reminders(user_id)
    _lock_logins(user_id)
    return LockedStaff(
        user=user,
        profile=profile,
        agent_profile=agent_profile,
        visit=visit,
        deliveries=deliveries,
        tryout_task_ids=tryout_task_ids,
        outlet_ids=outlet_ids,
    )


def _wider_rows(user: User) -> Tuple[bool, bool]:
    """Whether the removal also takes every admin's row (one admin must stay), and the accessories' product rows (what
    a van-stock send, load or count takes first). Asked again under the locks: a role given meanwhile widens the set."""
    drives = UserRole.DELIVERY_DRIVER.value in StaffService._extract_staff_roles(user)
    has_profile = db.session.query(DeliveryPerson.query.filter_by(user_id=user.id).exists()).scalar()
    return user.is_admin, drives or has_profile


def _open_visit(user_id: int) -> Optional[Visit]:
    return (
        Visit.query.filter_by(agent_user_id=user_id, status="in_progress")
        .with_for_update(**_FOR_UPDATE)
        .populate_existing()
        .one_or_none()
    )


def _lock_outlets(user_id: int, visit: Optional[Visit]) -> Set[int]:
    """The shops they leave, and the one their open visit is at, whoever owns it."""
    wanted = [OutletService.leaving_agent_filter(user_id)]
    if visit is not None:
        wanted.append(Outlet.id == visit.outlet_id)
    rows = db.session.query(Outlet.id).filter(or_(*wanted)).order_by(Outlet.id).with_for_update(**_FOR_UPDATE)
    return {outlet_id for (outlet_id,) in rows}


def _lock_tryouts(user_id: int) -> Set[int]:
    """The try-outs of their open tasks: every write of a task takes its try-out's row. Returns the tasks."""
    rows = (
        db.session.query(TryoutTask.id)
        .join(ProductTryout, TryoutTask.tryout_id == ProductTryout.id)
        .filter(TryoutTask.assigned_driver_user_id == user_id, TryoutTask.status.in_(TryoutService.OPEN_TASK_STATUSES))
        .order_by(ProductTryout.id, TryoutTask.id)
        .with_for_update(of=ProductTryout, **_FOR_NO_KEY_UPDATE)
    )
    return {task_id for (task_id,) in rows}


def _held_deliveries(user_id: int) -> Dict[int, Delivery]:
    rows = (
        Delivery.query.join(Order, Delivery.order_id == Order.id)
        .filter(driver_held_rows_filter(), Delivery.delivery_person_id == user_id)
        .order_by(Delivery.id)
        # Without `of` the orders would be taken FOR UPDATE with them.
        .with_for_update(of=Delivery, **_FOR_UPDATE)
        .populate_existing()
    )
    return {delivery.id: delivery for delivery in rows}


def _lock_orders(deliveries: Dict[int, Delivery], visit: Optional[Visit]) -> None:
    """The orders of their stops with their trip bindings, and the order placed on the open visit."""
    stop_order_ids = [delivery.order_id for delivery in deliveries.values()]
    visit_order_ids: List[int] = []
    if visit is not None:
        visit_order_ids = [order_id for (order_id,) in db.session.query(Order.id).filter(Order.visit_id == visit.id)]
    CashCollectionService.lock_order_rows([*stop_order_ids, *visit_order_ids], nowait=True)
    # A colleague closing the trip deletes a binding under his trip's row only.
    (
        db.session.query(DriverBottleSessionOrder.id)
        .filter(DriverBottleSessionOrder.order_id.in_(stop_order_ids))
        .order_by(DriverBottleSessionOrder.id)
        .with_for_update(**_FOR_UPDATE)
        .all()
    )


def _lock_user(user_id: int, *, every_admin: bool) -> Optional[User]:
    """Their account, read again under its lock, with every admin's in the same statement when they are one. Never FOR
    UPDATE: the audit row of ending their logins is written by another connection and points at this row."""
    return lock_account_rows(user_id, every_admin=every_admin, nowait=True)


def _lock_agent_profiles(user_id: int, outlets_to: Optional[int]) -> Optional[SalesAgentProfile]:
    """Their sales profile, then the one of the agent who gets the shops. That agent's own removal holds it FOR UPDATE,
    so two removals at once cannot give shops to somebody who is leaving."""
    own = (
        SalesAgentProfile.query.filter_by(user_id=user_id)
        .with_for_update(**_FOR_UPDATE)
        .populate_existing()
        .one_or_none()
    )
    if outlets_to is not None:
        (
            db.session.query(SalesAgentProfile.id)
            .filter_by(user_id=outlets_to)
            .with_for_update(**_FOR_KEY_SHARE)
            .one_or_none()
        )
    return own


def _lock_pay_periods(agent_profile: Optional[SalesAgentProfile]) -> None:
    """The months their employment can touch: ending it freezes closed ones again."""
    if agent_profile is None or agent_profile.employment_start_date is None:
        return
    (
        db.session.query(SalesPayPeriod.id)
        .filter(SalesPayPeriod.month_start >= month_start(agent_profile.employment_start_date))
        .order_by(SalesPayPeriod.id)
        .with_for_update(**_FOR_UPDATE)
        .all()
    )


def _lock_trips(user_id: int) -> None:
    """Their unfinished bottle transfers, their ride on a colleague's trip, and both trips."""
    (
        db.session.query(DriverBottleTransfer.id)
        .filter(
            or_(DriverBottleTransfer.sender_driver_id == user_id, DriverBottleTransfer.receiver_driver_id == user_id),
            DriverBottleTransfer.status.in_([DriverBottleTransferStatus.PENDING, DriverBottleTransferStatus.DISPUTED]),
        )
        .order_by(DriverBottleTransfer.id)
        .with_for_update(**_FOR_UPDATE)
        .all()
    )
    rides = (
        db.session.query(DriverSessionMembership.session_id)
        .filter_by(member_driver_id=user_id, status=DriverSessionMembershipStatus.ACTIVE)
        .with_for_update(**_FOR_NO_KEY_UPDATE)
        .all()
    )
    (
        db.session.query(DriverBottleSession.id)
        .filter(
            or_(
                DriverBottleSession.id.in_([session_id for (session_id,) in rides]),
                (DriverBottleSession.driver_user_id == user_id)
                & (DriverBottleSession.status == DriverBottleSessionStatus.OPEN),
            )
        )
        .order_by(DriverBottleSession.id)
        .with_for_update(**_FOR_NO_KEY_UPDATE)
        .all()
    )


def _lock_route(user_id: int) -> None:
    """Every route row of theirs today, so the one pooling a stop takes it off (the newest, `current_route(lock=True)`)
    is held whichever it is. Not only the newest when this ran: the settling steps ask for the newest again."""
    (
        db.session.query(DeliveryRoute.id)
        .filter(DeliveryRoute.delivery_person_id == user_id, DeliveryRoute.route_date >= _driver_day_start_utc())
        .order_by(DeliveryRoute.id)
        .with_for_update(**_FOR_UPDATE)
        .all()
    )


def _lock_cash_session(user_id: int) -> None:
    active = [DriverCashSessionStatus(status) for status in DriverReconciliationService.ACTIVE_STATUSES]
    (
        db.session.query(DriverCashSession.id)
        .filter(DriverCashSession.driver_user_id == user_id, DriverCashSession.status.in_(active))
        .order_by(DriverCashSession.id)
        .with_for_update(**_FOR_NO_KEY_UPDATE)
        .all()
    )


def _lock_logins(user_id: int) -> None:
    """Their open login rows, which ending their logins writes last. Held by somebody else, the removal is busy here,
    before the cut-off ends any login (E20)."""
    (
        db.session.query(UserSession.id)
        .filter(UserSession.user_id == user_id, UserSession.is_active.is_(True))
        .order_by(UserSession.id)
        .with_for_update(**_FOR_NO_KEY_UPDATE)
        .all()
    )


def _lock_reminders(user_id: int) -> None:
    """Their reorder-reminder setting and the lapses switching it off suspends, over their linked accounts. Not held, a
    customer's own Stop could be overwritten here and undone by a return."""
    member_ids = CustomerLinkService().get_cluster_user_ids(user_id)
    ReorderReminderSettingsService.lock_settings(member_ids, nowait=True)
    (
        db.session.query(ReorderReminderEpisode.id)
        .filter(
            ReorderReminderEpisode.user_id.in_(member_ids),
            ReorderReminderEpisode.status.in_(SUSPENDABLE_EPISODE_STATUSES),
        )
        .order_by(ReorderReminderEpisode.id)
        .with_for_update(**_FOR_NO_KEY_UPDATE)
        .all()
    )
