"""Removing a person from staff, and bringing them back: who may do it, what a removal would do, the removal itself, the
return, and the list of those who left (spec 2026-12-16 §5.1, §5.9, §6.3, §6.6).

Each permission rule answers a reason code, or None when the actor may. It reads only: the caller decides the lock and
the HTTP status.
"""

import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import partial
from typing import AbstractSet, Any, Callable, Dict, List, Optional, Sequence, Tuple

import redis
from sqlalchemy.orm import contains_eager, joinedload

from business_app import db
from business_app.models.delivery import Delivery
from business_app.models.payment import DriverCashSession
from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_visits import Visit
from business_app.models.staff import StaffActivityLog
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.services.admin_account_guard import is_not_an_admin, last_active_admin_id
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.delivery_service import DeliveryService
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.services.reorder_reminders.settings import (
    ACTOR_ADMIN,
    FORMER_STAFF_REASON,
    ReorderReminderSettingsService,
    SettingWrite,
)
from business_app.services.sales.agent_account_service import SalesAgentAccountService
from business_app.services.sales.outlet_service import OutletService
from business_app.services.sales.pay_terms_service import EmploymentEnd, ReopenedEmployment, SalesPayTermsService
from business_app.services.sales.visit_service import VisitService
from business_app.services.session_revocation_service import REVOKED_BY_ROLE_CHANGE, SessionRevocationService
from business_app.services.staff_departure import locks
from business_app.services.staff_departure.former import open_departure, return_refused
from business_app.services.staff_departure.holdings import Holding, HoldingsReport, StaffHoldings
from business_app.services.staff_departure.locks import DepartureBusy, LockedStaff, is_busy
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from business_app.tasks.staff_tasks import push_staff_access_ended
from business_app.utils import local_windows
from business_app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from business_app.utils.transactions import atomic_transaction, best_effort_step
from business_app.utils.user_search import build_user_search_filter
from business_app.utils.user_types import customer_type_without_staff, has_legacy_staff_type
from shared.enums import DeliveryStatus, UserRole, UserStatus, UserType
from shared.staff_constants import STAFF_ACTIONS, STAFF_BOT_ROLES, STAFF_ROLES

# Every code `may_remove` gives, in the order it asks.
REMOVAL_REFUSALS = ("not_staff", "self", "last_admin", "admin_only")

# A person who holds, or held, one of these roles is an admin's decision.
_ADMIN_ONLY_ROLES = (UserRole.ADMIN.value, UserRole.MANAGER.value)

# How often a removal is tried while somebody else is changing one of the rows, and the first pause between two tries;
# each next pause is twice as long (0.2, 0.4, 0.8 seconds).
ATTEMPTS = 4
_FIRST_PAUSE_S = 0.2

# Why the settling steps did what they did, on the rows that keep a reason.
_REMOVED = "Removed from staff"
# The reason a return leaves on the reminder setting it switches on again.
_RETURNED = "Returned to staff"


def _holds_admin_only_role(role: Any, staff_roles: Any) -> bool:
    return StaffService._normalize_role_value(role) in _ADMIN_ONLY_ROLES or bool(
        StaffService._normalize_staff_roles_input(staff_roles, allowed=_ADMIN_ONLY_ROLES)
    )


def _iso(day: Optional[date]) -> Optional[str]:
    return None if day is None else day.isoformat()


def _pause(attempt: int) -> None:
    """Wait before attempt `attempt + 1`. Called after the rollback, holding nothing."""
    time.sleep(_FIRST_PAUSE_S * 2**attempt)


def _busy(reason: str) -> ConflictError:
    return ConflictError(
        "This could not be done right now. Nothing was changed. Try again",
        error_code="STAFF_DEPARTURE_BUSY",
        details={"reason": reason},
    )


def _removal_refused(reason: str) -> ForbiddenError:
    return ForbiddenError(
        "You cannot remove this person from staff", error_code="STAFF_DEPARTURE_REFUSED", details={"reason": reason}
    )


def _or_not_found(user: Optional[User]) -> User:
    if user is None:
        raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")
    return user


def _find_user(user_id: int) -> User:
    return _or_not_found(db.session.get(User, user_id))


def _office_actor(actor_id: int) -> Optional[User]:
    """Who is acting, read again, or None when they are no longer an active manager or admin. The route read their
    login before the locks, and they may have been removed or switched off while it waited. Call it under the locks,
    before the first write: the fresh read discards pending edits of that account."""
    actor = db.session.get(User, actor_id, populate_existing=True)
    if actor is None or actor.status not in (UserStatus.ACTIVE, UserStatus.ACTIVE.value):
        return None
    return actor if StaffService._normalize_role_value(actor.role) in _ADMIN_ONLY_ROLES else None


def _settle_row(report: HoldingsReport, code: str) -> Optional[Holding]:
    return next((settle for settle in report.settles if settle.code == code), None)


@dataclass(frozen=True)
class _Settled:
    """What the settling steps did, in plain values that outlive the transaction. `outlets_to` and
    `released_outlet_ids` are None and empty when there was no shop; `cash_closed` is `(session id, its old status)`."""

    visit_id: Optional[int]
    outlets_to: Optional[int]
    released_outlet_ids: List[int]
    pooled_delivery_ids: List[int]
    cash_closed: Optional[Tuple[int, str]]
    employment: EmploymentEnd


@dataclass(frozen=True)
class _Removal:
    """One committed removal: what `_run_post_commit` needs of it."""

    departure_id: int
    actor_id: int
    user_id: int
    settled: _Settled
    reminders: Optional[SettingWrite]


@dataclass(frozen=True)
class _Return:
    """One committed return: what there is to audit."""

    reminders: Optional[SettingWrite]
    employment: Optional[ReopenedEmployment]


class StaffDepartureService:
    @staticmethod
    def preview(actor_id: int, user_id: int) -> Dict[str, Any]:
        """What removing `user_id` from staff would do, as the dialog shows it. A refusal is a field, not an error.

        Writes and locks nothing.

        Raises:
            NotFoundError: STAFF_USER_NOT_FOUND, no such account.
        """
        user = _find_user(user_id)
        actor = db.session.get(User, actor_id)
        return StaffDepartureService._preview(actor, user, StaffHoldings.report(user.id))

    @staticmethod
    def _preview(actor: User, user: User, report: HoldingsReport) -> Dict[str, Any]:
        """The published preview, built from a `report` the caller has read (under its locks, if it holds any)."""
        refusal = StaffDepartureService.may_remove(actor, user)
        show_pay = not is_not_an_admin(actor.id)
        return {
            "user": {
                "id": user.id,
                "full_name": user.full_name,
                "name": user.person_label,
                "phone": user.phone,
                "status": getattr(user.status, "value", user.status),
                "roles": StaffDepartureService.held_roles(user),
            },
            "refusal": refusal,
            "can_remove": refusal is None and not report.blocks,
            **report.to_dict(show_pay=show_pay),
            "outlets": StaffDepartureService._outlets_to_hand_over(user, report),
            "last_working_day": StaffDepartureService._last_working_day(user, show_pay=show_pay),
            "customer_type_after": StaffDepartureService._customer_type_after(user),
            "status_after": StaffDepartureService._status_after(user),
        }

    @staticmethod
    def _status_after(user: User) -> str:
        """Deactivate switches the whole account off, so an inactive one is switched on for the customer. A banned one
        stays banned (spec §5.5)."""
        status = getattr(user.status, "value", user.status)
        return UserStatus.ACTIVE.value if status == UserStatus.INACTIVE.value else status

    @staticmethod
    def held_roles(user: User) -> List[str]:
        """Every staff role in `role` or `staff_roles`, admin and manager included, in `STAFF_ROLES` order."""
        held = {
            *StaffService._normalize_staff_roles_input(
                [StaffService._normalize_role_value(user.role)], allowed=STAFF_ROLES
            ),
            *StaffService._normalize_staff_roles_input(user.staff_roles, allowed=STAFF_ROLES),
        }
        return [role for role in STAFF_ROLES if role in held]

    @staticmethod
    def _outlets_to_hand_over(user: User, report: HoldingsReport) -> Dict[str, Any]:
        """How many shops the person leaves, and the agents who can take them."""
        shops = _settle_row(report, "outlets")
        count = shops.count if shops else 0
        agents = SalesAgentAccountService.active_agents() if count else []
        return {
            "count": count,
            "agents": [
                {"user_id": agent.id, "full_name": agent.full_name, "name": agent.person_label}
                for agent in agents
                if agent.id != user.id
            ],
        }

    @staticmethod
    def _last_working_day(user: User, *, show_pay: bool) -> Dict[str, Any]:
        """The pay set-up's last working day. It is an admin's only, as pay figures are: with `show_pay=False` it is
        published as not needed, with no date. The removal never asks a manager for it: a manager may not remove a
        person with a pay set-up."""
        if not show_pay:
            return {"needed": False, "default": None, "earliest": None, "kept": None, "clears_start": None}
        leaving = SalesPayTermsService.employment_exit(user.id)
        return {
            "needed": leaving.needed,
            "default": _iso(leaving.default),
            "earliest": _iso(leaving.earliest),
            "kept": _iso(leaving.kept),
            "clears_start": _iso(leaving.clears_start),
        }

    @staticmethod
    def _customer_type_after(user: User) -> Dict[str, Any]:
        """The customer type the account gets (spec §5.5). An individual's company name and tax ID are shown, because
        the next save of an individual clears both."""
        user_type = customer_type_without_staff(user)
        individual = user_type == UserType.INDIVIDUAL.value
        return {
            "user_type": user_type,
            "company_name": (user.company_name or None) if individual else None,
            "tax_id": (user.tax_id or None) if individual else None,
        }

    @staticmethod
    def may_remove(actor: User, subject: User) -> Optional[str]:
        """Why `actor` may not remove `subject` from staff (one of `REMOVAL_REFUSALS`), or None."""
        return StaffDepartureService._removal_refusals(actor, [subject])[subject.id]

    @staticmethod
    def removal_refusals(actor_id: int, user_ids: Sequence[int]) -> Dict[int, Optional[str]]:
        """`may_remove` for a page of accounts, `{user id: code or None}`, in at most four queries. A hint for the
        Remove button: the preview and the removal ask again. An account deleted since the page was read (a phone
        link merged it away) has no entry: read it with `.get`, as no refusal (E44)."""
        subjects = User.query.filter(User.id.in_(user_ids)).all()
        return StaffDepartureService._removal_refusals(db.session.get(User, actor_id), subjects)

    @staticmethod
    def _removal_refusals(actor: User, subjects: Sequence[User]) -> Dict[int, Optional[str]]:
        """Reads the two facts the rule needs once for all `subjects`, and only when one of them can matter."""
        last_admin_id = last_active_admin_id() if any(subject.is_admin for subject in subjects) else None
        with_pay_setup = (
            set()
            if actor.is_admin
            else SalesPayTermsService.agents_with_pay_setup([subject.id for subject in subjects])
        )
        return {
            subject.id: StaffDepartureService._removal_refusal(
                actor, subject, last_admin_id=last_admin_id, with_pay_setup=with_pay_setup
            )
            for subject in subjects
        }

    @staticmethod
    def _removal_refusal(
        actor: User, subject: User, *, last_admin_id: Optional[int], with_pay_setup: AbstractSet[int]
    ) -> Optional[str]:
        """The rule itself, in the order of `REMOVAL_REFUSALS`."""
        if not StaffService.is_staff(subject):
            return "not_staff"
        if actor.id == subject.id:
            return "self"
        if subject.id == last_admin_id:
            return "last_admin"
        if not actor.is_admin and (
            _holds_admin_only_role(subject.role, subject.staff_roles) or subject.id in with_pay_setup
        ):
            return "admin_only"
        return None

    @staticmethod
    def may_return(actor: User, subject: User) -> Optional[str]:
        """Why `actor` may not bring `subject` back to staff (`not_former_staff`, `self`, `account_banned` or
        `admin_only`), or None. `admin_only` reads what the person was when they left, and their pay set-up, a start
        date the removal cleared included."""
        departure = open_departure(subject.id)
        if departure is None:
            return "not_former_staff"
        if actor.id == subject.id:
            return "self"
        if subject.status in (UserStatus.BANNED, UserStatus.BANNED.value):
            return "account_banned"
        if not actor.is_admin and (
            _holds_admin_only_role(departure.role_before, departure.staff_roles_before)
            or departure.settled.get("employment_start_cleared") is not None
            or SalesPayTermsService.has_sales_pay_setup(subject.id)
        ):
            return "admin_only"
        return None

    @staticmethod
    def remove(
        actor_id: int,
        user_id: int,
        *,
        reason: str,
        last_working_day: Optional[date],
        outlets_to: Optional[int],
        outlets_given: bool,
        stop_reminders: bool,
    ) -> StaffDeparture:
        """Remove `user_id` from staff: settle what is left over, make the account a customer, end its logins. All of
        it in one transaction, or nothing (spec §6.3).

        `outlets_to` is the agent who gets the shops, or None for nobody; `outlets_given` says whether the office chose
        at all. It never waits for a row somebody else is changing: it lets go of everything and starts again, up to
        `ATTEMPTS` tries in all.

        Raises:
            NotFoundError: STAFF_USER_NOT_FOUND.
            ForbiddenError: STAFF_DEPARTURE_REFUSED (`details.reason`, one of `REMOVAL_REFUSALS`; `admin_only` too for
                an actor who is no longer an active manager or admin under the locks), and
                SALES_PAY_SELF_DECISION, a manager giving the shops to himself.
            ConflictError: STAFF_DEPARTURE_BLOCKED (`details.departure`, the fresh preview), STAFF_DEPARTURE_BUSY
                (`details.reason`, "rows" or "sessions") and SALES_PAY_MONTH_LOCKED.
            ValidationError: STAFF_DEPARTURE_OUTLETS_REQUIRED (`details.count`), SALES_PAY_DATE_INVALID and
                SALES_AGENT_PROFILE_REQUIRED.
        """
        # Asked without locks first: somebody who may not remove an admin never locks the admins' rows.
        StaffDepartureService._refuse_unless_allowed(db.session.get(User, actor_id), _find_user(user_id))
        for attempt in range(ATTEMPTS):
            try:
                with atomic_transaction():
                    removal = StaffDepartureService._remove_once(
                        actor_id,
                        user_id,
                        reason=reason,
                        last_working_day=last_working_day,
                        outlets_to=outlets_to,
                        outlets_given=outlets_given,
                        stop_reminders=stop_reminders,
                    )
                break
            except redis.RedisError as exc:
                raise _busy("sessions") from exc
            except Exception as exc:
                if not (isinstance(exc, DepartureBusy) or is_busy(exc)):
                    raise
                if attempt == ATTEMPTS - 1:
                    raise _busy("rows") from exc
                _pause(attempt)
        StaffDepartureService._run_post_commit(removal)
        return db.session.get(StaffDeparture, removal.departure_id)

    @staticmethod
    def _refuse_unless_allowed(actor: User, user: User) -> None:
        refusal = StaffDepartureService.may_remove(actor, user)
        if refusal is not None:
            raise _removal_refused(refusal)

    @staticmethod
    def _remove_once(
        actor_id: int,
        user_id: int,
        *,
        reason: str,
        last_working_day: Optional[date],
        outlets_to: Optional[int],
        outlets_given: bool,
        stop_reminders: bool,
    ) -> _Removal:
        """One attempt, inside the caller's transaction. It starts from ids, because no row survives a rollback."""
        locked = locks.lock_for_departure(user_id, outlets_to=outlets_to)
        db.session.expire_all()  # everything below reads what is committed now
        user, actor = locked.user, _office_actor(actor_id)
        if actor is None:
            raise _removal_refused("admin_only")
        StaffDepartureService._refuse_unless_allowed(actor, user)  # the last admin, under every admin's lock

        report = StaffHoldings.report(user_id)
        if report.blocks:
            raise ConflictError(
                "This person still holds things the office must settle first",
                error_code="STAFF_DEPARTURE_BLOCKED",
                details={"departure": StaffDepartureService._preview(actor, user, report)},
            )
        if not locked.covers(report):
            raise DepartureBusy("Something of theirs appeared while their rows were being locked")
        shops = _settle_row(report, "outlets")
        if shops is not None and not outlets_given:
            raise ValidationError(
                "Choose who gets this person's shops",
                error_code="STAFF_DEPARTURE_OUTLETS_REQUIRED",
                details={"count": shops.count},
            )

        now = local_windows.local_now()
        roles = StaffDepartureService.held_roles(user)
        before = StaffDepartureService._account_before(user)

        settled = StaffDepartureService._settle(
            locked, report, actor=actor, last_working_day=last_working_day, outlets_to=outlets_to, now=now
        )
        for profile in (locked.profile, locked.agent_profile):
            if profile is not None:
                profile.is_active = False
        StaffDepartureService._become_customer(user)
        reminders = None
        if stop_reminders:
            reminders = ReorderReminderSettingsService.switch_off_for_departure(
                user_id, actor_user_id=actor_id, now=now
            )

        departure = StaffDeparture(
            user_id=user_id,
            left_at=now.astimezone(timezone.utc),
            left_by_user_id=actor_id,
            reason=reason,
            last_working_day=settled.employment.last_working_day,
            **before,
            settled={
                "items": [settle.to_dict() for settle in report.settles],
                "outlets_to": settled.outlets_to,
                "released_outlet_ids": settled.released_outlet_ids,
                "employment_start_cleared": _iso(settled.employment.cleared_start),
                "reminders_stopped": reminders is not None,
            },
        )
        db.session.add(departure)
        db.session.flush()
        # Not `StaffService._log_activity`: it commits.
        db.session.add(
            StaffActivityLog(
                user_id=actor_id,
                action=STAFF_ACTIONS["STAFF_REMOVED"],
                entity_type="user",
                entity_id=user_id,
                metadata_={"departure_id": departure.id, "roles": roles},
            )
        )
        db.session.flush()  # a lock or a constraint fails here, before a login is ended
        # Last. Not `revoke_on_role_change`: it does not see a manager held only in `staff_roles`.
        SessionRevocationService.revoke_all(user_id, reason=REVOKED_BY_ROLE_CHANGE)
        return _Removal(
            departure_id=departure.id, actor_id=actor_id, user_id=user_id, settled=settled, reminders=reminders
        )

    @staticmethod
    def _account_before(user: User) -> Dict[str, Any]:
        """The `*_before` columns: what the account is now."""
        after = StaffDepartureService._customer_type_after(user)
        legal_data = {"company_name": after["company_name"], "tax_id": after["tax_id"]}
        return {
            # A role column that was never set reads as a customer's.
            "role_before": StaffService._normalize_role_value(user.role) or UserRole.CUSTOMER.value,
            "staff_roles_before": StaffService._normalize_staff_roles_input(user.staff_roles, allowed=STAFF_ROLES),
            "status_before": getattr(user.status, "value", user.status),
            "user_type_before": getattr(user.user_type, "value", user.user_type),
            "legal_data_before": legal_data if any(legal_data.values()) else None,
        }

    @staticmethod
    def _settle(
        locked: LockedStaff,
        report: HoldingsReport,
        *,
        actor: User,
        last_working_day: Optional[date],
        outlets_to: Optional[int],
        now: datetime,
    ) -> _Settled:
        """Clear the leftovers of spec §5.3. The shops go while the agent profile is still on, and the ride after the
        stops: nobody leaves a trip with a stop of theirs on it."""
        user_id = locked.user.id
        if locked.visit is not None:
            VisitService.end_open_visit(locked.visit, at=now.astimezone(timezone.utc))
        hand_over = None
        if _settle_row(report, "outlets") is not None:
            hand_over = OutletService.hand_over_outlets(user_id, to_agent_id=outlets_to, actor_id=actor.id)
        TryoutService.open_driver_tasks(user_id)
        stops = _settle_row(report, "stops_assigned")
        pooled = stops.ids if stops else []
        for delivery_id in pooled:
            StaffService.pool_held_delivery(locked.deliveries[delivery_id], actor.id, reason=_REMOVED)
        BottleTrackingService().leave_trip_if_riding(user_id)
        cash_closed = DriverReconciliationService().close_empty_session(
            user_id, actor_user_id=actor.id, reason=_REMOVED
        )
        employment = SalesPayTermsService.end_employment(
            user_id, last_working_day=last_working_day, actor=actor, now=now
        )
        return _Settled(
            visit_id=locked.visit.id if locked.visit is not None else None,
            outlets_to=outlets_to if hand_over is not None else None,
            released_outlet_ids=hand_over.no_agent_ids if hand_over is not None else [],
            pooled_delivery_ids=pooled,
            cash_closed=cash_closed,
            employment=employment,
        )

    @staticmethod
    def _become_customer(user: User) -> None:
        """The account after the removal (spec §5.5). Every other column stays, `telegram_id` included: it is their
        customer login too."""
        user.status = StaffDepartureService._status_after(user)
        if has_legacy_staff_type(user):
            user.user_type = UserType(customer_type_without_staff(user))
        if user.registration_source == "admin":
            # Else somebody who never connected Telegram could not open the customer bot with their own phone number.
            user.registration_source = "admin_created"
        user.role = UserRole.CUSTOMER
        user.staff_roles = []

    @staticmethod
    def _run_post_commit(removal: _Removal) -> None:
        """What follows a committed removal. Each step is on its own: one that fails is logged and undoes nothing."""
        settled, actor_id = removal.settled, removal.actor_id

        def step(name: str, fn: Callable[..., Any], *args: Any) -> None:
            best_effort_step("staff_departure_post_commit_failed", removal.user_id, name, fn, *args)

        if settled.visit_id is not None:
            step("visit_log", _log_visit_end, settled.visit_id, actor_id)
        if settled.cash_closed is not None:
            step("cash_session_audit", _audit_cash_close, *settled.cash_closed, actor_id)
        if settled.employment.change is not None:
            step("employment_audit", SalesPayTermsService.audit_employment_change, settled.employment.change)
        if removal.reminders is not None:
            step("reminders_audit", partial(_audit_reminders, removal.reminders, enabled=False, actor_id=actor_id))
        for delivery_id in settled.pooled_delivery_ids:
            step("offer_to_drivers", _offer_to_drivers, delivery_id)
        # Last: a route update behind it would draw their route card again.
        step("end_staff_bot_session", push_staff_access_ended.delay, removal.departure_id)

    @staticmethod
    def had_staff_bot_access(departure: StaffDeparture) -> bool:
        """Did the person hold a staff-bot role when they left? A manager or an admin never used that bot."""
        return bool(StaffService._normalize_staff_roles_input([departure.role_before, *departure.staff_roles_before]))

    @staticmethod
    def assignable_roles(actor: User) -> List[str]:
        """The staff roles `actor` may give a person who returns, in `STAFF_ROLES` order: only an admin gives admin and
        manager."""
        return [role for role in STAFF_ROLES if actor.is_admin or role not in _ADMIN_ONLY_ROLES]

    @staticmethod
    def return_to_staff(actor_id: int, user_id: int, *, roles: List[str]) -> User:
        """Bring a former staff member back with `roles` (`STAFF_ROLES` values, admin and manager never together):
        close the departure, give each role with a working profile, end their logins. All of it in one transaction, or
        nothing (spec §5.9).

        Staff-bot roles go to `staff_roles` only, so `users.role` stays customer unless they return as manager or
        admin. A sales agent's pay goes on from today, the days away unpaid (`reopen_employment`). The shops they left
        and the profiles of roles not picked stay as they are. It waits for a row somebody else is changing.

        Raises:
            NotFoundError: STAFF_USER_NOT_FOUND.
            ForbiddenError, ConflictError: STAFF_RETURN_REFUSED (`details.reason`: `may_return`'s codes, and
                `admin_only` for a role the actor may not give, or an actor who lost the right while this waited;
                `pay_month_approved` with `details.months`, for a sales agent whose pay would change there).
            ConflictError: STAFF_DEPARTURE_BUSY (`details.reason` "sessions": their logins could not be ended).
            ValidationError: STAFF_PHONE_REQUIRED, a driver without a phone.
        """
        try:
            with atomic_transaction():
                returned = StaffDepartureService._return_once(actor_id, user_id, roles)
        except redis.RedisError as exc:
            raise _busy("sessions") from exc

        def step(name: str, fn: Callable[..., Any], *args: Any) -> None:
            best_effort_step("staff_return_post_commit_failed", user_id, name, fn, *args)

        if returned.employment is not None:
            step("employment_audit", SalesPayTermsService.audit_reopened, returned.employment)
        if returned.reminders is not None:
            step("reminders_audit", partial(_audit_reminders, returned.reminders, enabled=True, actor_id=actor_id))
        return _find_user(user_id)

    @staticmethod
    def _return_once(actor_id: int, user_id: int, roles: List[str]) -> _Return:
        """The return, inside the caller's transaction."""
        user = _or_not_found(StaffService.lock_account(user_id))
        actor = _office_actor(actor_id)
        if actor is None:
            raise return_refused("admin_only")
        refusal = StaffDepartureService.may_return(actor, user)
        if refusal is not None:
            raise return_refused(refusal)
        if not set(roles) <= set(StaffDepartureService.assignable_roles(actor)):
            raise return_refused("admin_only")

        now = local_windows.local_now()
        roles_before = SessionRevocationService.roles_of(user)
        # Closed before a role is written: while it is open, every writer of a role refuses a former staff member.
        departure = open_departure(user_id)
        departure.returned_at = now.astimezone(timezone.utc)
        departure.returned_by_user_id = actor_id
        db.session.flush()

        user.status = UserStatus(StaffDepartureService._status_after(user))
        employment = None
        for role in roles:
            if role in STAFF_BOT_ROLES:
                # Only the sales agent role reopens a pay.
                employment = StaffService.grant_role(user, role, actor_id=actor_id) or employment
        reminders = None
        if departure.settled.get("reminders_stopped"):
            reminders = StaffDepartureService._reminders_back_on(user_id, departure, actor_id=actor_id, now=now)
        # Not `StaffService._log_activity`: it commits.
        db.session.add(
            StaffActivityLog(
                user_id=actor_id,
                action=STAFF_ACTIONS["STAFF_RETURNED"],
                entity_type="user",
                entity_id=user_id,
                metadata_={"departure_id": departure.id, "roles": roles},
            )
        )
        # A constraint fails here, before a login is ended; and `set_account_role` reads the account again.
        db.session.flush()
        account_role = next((role for role in roles if role in _ADMIN_ONLY_ROLES), None)
        if account_role is None:
            SessionRevocationService.revoke_on_role_change(user, roles_before)
        else:
            # The Telegram id it may disconnect is not pushed: the removal's own push cleared that chat already.
            StaffService.set_account_role(
                user,
                account_role,
                had_staff_bot_access=StaffDepartureService.had_staff_bot_access(departure),
            )
        return _Return(reminders=reminders, employment=employment)

    @staticmethod
    def _reminders_back_on(
        user_id: int, departure: StaffDeparture, *, actor_id: int, now: datetime
    ) -> Optional[SettingWrite]:
        """Switch their customer reminders on again when the removal's own switch-off is still what counts. Anybody's
        later choice stays, one made on a linked account of theirs included, and so does a Stop the customer pressed
        after the removal, which changed no setting (E26). Read under the setting's lock, which a customer's Stop takes
        too: one made meanwhile is either seen here or waits and finds reminders on (E27)."""
        member_ids = CustomerLinkService().get_cluster_user_ids(user_id)
        ReorderReminderSettingsService.lock_settings(member_ids)
        setting = ReorderReminderSettingsService.effective_for(member_ids)
        if not (setting.admin_off and setting.reason == FORMER_STAFF_REASON and setting.source_user_id == user_id):
            return None
        if ReorderReminderSettingsService.customer_stopped_since(member_ids, departure.left_at):
            return None
        return ReorderReminderSettingsService.apply(
            user_id,
            True,
            actor_kind=ACTOR_ADMIN,
            via="admin_ui",
            reason=_RETURNED,
            actor_user_id=actor_id,
            now=now,
        )

    @staticmethod
    def list_former(
        actor_id: int, *, page: int, per_page: int, search: Optional[str]
    ) -> Tuple[List[Dict[str, Any]], int]:
        """One page of the former staff, the latest to leave first, and how many there are. `search` is a name, a
        phone or an email. Each row runs the whole holdings reader, so the caller keeps `per_page` small."""
        query = (
            StaffDeparture.query.join(StaffDeparture.user)
            .options(contains_eager(StaffDeparture.user), joinedload(StaffDeparture.left_by))
            .filter(StaffDeparture.returned_at.is_(None))
        )
        matches = build_user_search_filter(search or "", include_company=False)
        if matches is not None:
            query = query.filter(matches)
        found = query.order_by(StaffDeparture.left_at.desc(), StaffDeparture.id.desc()).paginate(
            page=page, per_page=per_page, error_out=False
        )
        with_agent_profile = {
            user_id
            for (user_id,) in db.session.query(SalesAgentProfile.user_id).filter(
                SalesAgentProfile.user_id.in_([departure.user_id for departure in found.items])
            )
        }
        actor = db.session.get(User, actor_id)
        rows = [
            StaffDepartureService._former_row(
                actor, departure, has_agent_profile=departure.user_id in with_agent_profile
            )
            for departure in found.items
        ]
        return rows, found.total

    @staticmethod
    def _former_row(actor: User, departure: StaffDeparture, *, has_agent_profile: bool) -> Dict[str, Any]:
        """One row of the Former staff list. `open_items` are things the office must settle that came back after the
        removal, as an order edit can do; they do not stop a return."""
        user, left_by = departure.user, departure.left_by
        account_role = [] if departure.role_before == UserRole.CUSTOMER.value else [departure.role_before]
        refusal = StaffDepartureService.may_return(actor, user)
        return {
            "user_id": user.id,
            "name": user.person_label,
            "phone": user.phone,
            "status": getattr(user.status, "value", user.status),
            "roles_before": list(dict.fromkeys([*account_role, *departure.staff_roles_before])),
            "left_at": departure.left_at.isoformat(),
            "left_by": {"id": left_by.id, "name": left_by.person_label},
            "reason": departure.reason,
            "last_working_day": _iso(departure.last_working_day),
            "open_items": [block.to_dict() for block in StaffHoldings.report(user.id).blocks],
            "can_return": refusal is None,
            "return_refusal": refusal,
            "has_agent_profile": has_agent_profile,
            "released_outlets": len(departure.settled.get("released_outlet_ids", [])),
        }


def _audit_reminders(write: SettingWrite, *, enabled: bool, actor_id: int) -> None:
    ReorderReminderSettingsService.audit_write(
        write, actor_kind=ACTOR_ADMIN, via="admin_ui", enabled=enabled, actor_user_id=actor_id, episode_id=None
    )


def _log_visit_end(visit_id: int, actor_id: int) -> None:
    VisitService.log_visit_end(db.session.get(Visit, visit_id), actor_id)


def _audit_cash_close(session_id: int, previous_status: str, actor_id: int) -> None:
    DriverReconciliationService.audit_force_close(
        db.session.get(DriverCashSession, session_id), actor_user_id=actor_id, previous_status=previous_status
    )


def _offer_to_drivers(delivery_id: int) -> None:
    """Unless somebody has taken or moved it since the commit."""
    delivery = db.session.get(Delivery, delivery_id)
    if delivery.status == DeliveryStatus.SCHEDULED:
        DeliveryService().offer_to_drivers(delivery)
