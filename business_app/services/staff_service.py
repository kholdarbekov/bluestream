"""
Staff service for the Water Business Platform.
Handles staff bot operations: authentication, delivery management,
operator actions, and staff analytics.
"""

import json
import math
from datetime import date, datetime, timezone, timedelta
from typing import TYPE_CHECKING, Dict, Any, Iterable, NamedTuple, Optional, List, Sequence, Tuple
from flask import current_app
import redis
from sqlalchemy import and_, or_, func
from sqlalchemy.orm import joinedload
from decimal import Decimal

from business_app.models.user import User, UserAddress
from business_app.models.order import Order, OrderItem, OrderStatusHistory
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
from business_app.models.staff import StaffActivityLog
from business_app.services.cod_collect_ceiling import (
    collectible_cod_total,
    place_widening_applies,
    resolve_collect_scope,
)
from business_app.services.address_guard_service import assert_not_duplicate
from business_app.services.admin_account_guard import (
    check_leaves_an_active_admin,
    check_may_change_account,
    is_not_an_admin,
    lock_account_rows,
)
from business_app.services.basket_rules import assert_method_allowed_for_basket, paid_products
from business_app.services.session_revocation_service import SessionRevocationService
from business_app.services.staff_departure.former import (
    is_former_staff,
    left_role_clause,
    refuse_former_staff,
    return_refused,
)
from business_app.utils.address_helpers import get_address_line
from business_app.utils.constants import ORDER_SOURCE_SALES_AGENT
from business_app.utils.delivery_window import window_slot_label
from business_app.utils.exceptions import ValidationError, NotFoundError, ForbiddenError, ConflictError
from business_app.utils.line_money import line_money
from business_app.utils.timezone_utils import get_utc_now
from business_app.utils.transactions import atomic_transaction, best_effort_step
from business_app.utils.order_totals import compute_order_total
from business_app.utils.geo_validation import (
    ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
    address_in_delivery_zone,
    ensure_address_in_delivery_zone,
    ensure_within_delivery_zone,
)
from business_app.utils.user_search import build_name_match_clause
from business_app.utils.payment_projection import (
    is_ledger_receivable,
    net_open_receivable_amount,
    paid_amount,
    reserved_prepayment_amount,
)
from business_app.utils.state_validators import (
    ACTIVE_ORDER_STATUSES,
    DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES,
    DELIVERY_POOL_UNASSIGNED_STATES,
    assert_order_address_for_status,
    assert_order_creator_for_source,
    assert_unassigned_for_pool_status,
)
from shared.enums import UserRole, UserStatus, OrderStatus, DeliveryStatus, PaymentMethod, UserType
from shared.payment_methods import UnknownPaymentMethodError, normalize_payment_method
from shared.staff_constants import (
    ADDRESS_BOUND_DELIVERY_STATUSES,
    PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED,
    STAFF_BOT_ROLES,
    STAFF_ROLES,
    STAFF_ACTIONS,
    DELIVERY_STATUS_TRANSITIONS,
    DELIVERY_TO_ORDER_STATUS_SYNC,
    FAILED_DELIVERY_REASONS,
)
from shared.redis_keyspace import RedisKeyspace
from shared.status_transitions import DRIVER_DELIVERY_STATUS_TRANSITIONS
from shared.validators import is_deliverable_email
from shared.settings import get_setting
from business_app import db

if TYPE_CHECKING:  # pragma: no cover - typing only
    from sqlalchemy.sql.elements import ColumnElement

    from business_app.services.bottle_tracking_service import DriverTripState
    from business_app.services.order_schedule_service import RescheduleResult
    from business_app.services.sales.pay_terms_service import ReopenedEmployment
    from business_app.services.van_stock_service import VanState


class ProgressBlock(NamedTuple):
    """The refusal a stop's next forward step would get (`StaffService.progress_block`): its code and, for
    `STOCK_NOT_ON_BOARD`, the refusal's `{reason, lines}`; `(None, None)` when nothing would refuse it."""

    code: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


class StaffRolesChange(NamedTuple):
    """What a Roles-tab save did (`StaffService.update_staff_roles`): the real roles after it, and whether they differ
    from the ones before. They are the ones asked for: a drop that would not last is refused."""

    user: User
    staff_roles: List[str]
    changed: bool


class StaffService:
    """Service for staff bot operations"""

    # A stop under way: the driver has the order on the truck or is at the door (Picked up, On the way, Arrived).
    IN_PROGRESS_DELIVERY_STATUSES = (
        DeliveryStatus.PICKED_UP,
        DeliveryStatus.IN_TRANSIT,
        DeliveryStatus.ARRIVED,
    )
    ACTIVE_DELIVERY_STATUSES = (DeliveryStatus.ASSIGNED, *IN_PROGRESS_DELIVERY_STATUSES)

    # Where the dispatch map's "Return to pool" may start from: a stop a driver
    # holds. Anything else is refused with STAFF_DELIVERY_NOT_POOLABLE.
    # SCHEDULED/PENDING are in the pool already, and a RESCHEDULED row is
    # waiting for its new day: a board drawn before the reschedule must not drag
    # it into today's pool (R22). A FAILED row leaves `failed` only through a
    # reschedule to a new date, or by cancelling its order (F2): pooling it put
    # the stop back in today's pool with no new date and no customer notice.
    POOL_RETURNABLE_DELIVERY_STATUSES = ACTIVE_DELIVERY_STATUSES

    # Statuses an unassigned delivery may be in while sitting in the pool waiting
    # to be claimed. Only these can be accepted by a driver — accepting anything
    # else (in-progress, delivered, failed, cancelled, returned, or held for a
    # later day) is invalid and must go through the admin/operator re-dispatch
    # flow instead. Derived from the pool-status SSOT the driverless CHECK is
    # built on, never listed again; sorted only so the tuple is stable (every
    # reader uses `in`).
    CLAIMABLE_DELIVERY_STATUSES = tuple(sorted(DELIVERY_POOL_UNASSIGNED_STATES, key=lambda s: s.value))

    # The orders the drivers' pool lists: confirmed or preparing. Every mode of `get_delivery_pool` applies this gate
    # (`pool_order_gate`), `pool_filters` carries it for the ETA engine's demand, the stale-pool re-enqueue reads it,
    # and a pull-back restores an order into it.
    POOL_ORDER_STATUSES = (OrderStatus.CONFIRMED, OrderStatus.PREPARING)

    @staticmethod
    def is_delivery_claimable(delivery: Delivery) -> bool:
        """Can a driver claim this delivery right now?

        The ONE answer every driver-facing reader uses: the pool card's
        `is_claimable`, the new-order broadcast and the diversion evaluator.
        "Has no driver" alone was never the test. A RESCHEDULED delivery is
        driverless on purpose and still not claimable: it is waiting for its
        new day (reschedule spec R3).
        """
        return delivery.status in StaffService.CLAIMABLE_DELIVERY_STATUSES and delivery.delivery_person_id is None

    @staticmethod
    def next_forward_status(status: DeliveryStatus) -> Optional[DeliveryStatus]:
        """The forward step a driver's stop draws next: the first move of the shared driver transition table
        (`DRIVER_DELIVERY_STATUS_TRANSITIONS`) that is not FAILED, or None. ASSIGNED → PICKED_UP → IN_TRANSIT →
        ARRIVED → DELIVERED. Read from the table the bot draws its buttons from, never restated."""
        return next(
            (nxt for nxt in DRIVER_DELIVERY_STATUS_TRANSITIONS.get(status, []) if nxt is not DeliveryStatus.FAILED),
            None,
        )

    @staticmethod
    def progress_block(
        delivery: Delivery, *, state: Optional["DriverTripState"] = None, van: Optional["VanState"] = None
    ) -> ProgressBlock:
        """The refusal the stop's next forward step (`next_forward_status`) would get, or `(None, None)`: the active
        row's `progress_block_code` and `progress_block_details` (B-21). `state` is the driver's `DriverTripState` and
        `van` his `VanState`, shared by every row of one request so the trip and the van are each read once.

        * The trip guard first (`BottleTrackingService.progress_block`): BOTTLE_SESSION_REQUIRED or
          BOTTLE_SESSION_CAPACITY_EXCEEDED, no details.
        * When the next step is Delivered, the van-stock booking (spec 2026-11-18 §6.14): STOCK_NOT_ON_BOARD with
          `VanStockBooking.book_block`'s `{reason, lines}`, the same rule `book_delivered` refuses from, read unlocked.
        """
        from business_app.services.bottle_tracking_service import BottleTrackingService
        from business_app.services.van_stock.booking import VanStockBooking

        next_status = StaffService.next_forward_status(delivery.status)
        if next_status is None:
            return ProgressBlock()
        code = BottleTrackingService().progress_block(delivery, next_status, state=state)
        if code is not None:
            return ProgressBlock(code)
        if next_status == DeliveryStatus.DELIVERED and delivery.order is not None:
            block = VanStockBooking.book_block(delivery.order, delivery.delivery_person_id, van=van)
            if block is not None:
                return ProgressBlock("STOCK_NOT_ON_BOARD", block)
        return ProgressBlock()

    @staticmethod
    def _normalize_role_value(value: Any) -> Optional[str]:
        """Normalize Enum/string role values to canonical string."""
        if value is None:
            return None
        if hasattr(value, "value"):
            return value.value
        if isinstance(value, str):
            return value
        return str(value)

    @staticmethod
    def _normalize_staff_roles_input(raw_roles: Any, allowed: Sequence[str] = STAFF_BOT_ROLES) -> List[str]:
        """Normalize arbitrary role payloads into valid unique staff roles.

        `allowed` defaults to the staff-bot roles (the bot gate, staff login, session revocation and the
        promotion writers). `is_staff` passes `STAFF_ROLES`.
        """
        if raw_roles is None:
            return []
        if isinstance(raw_roles, str):
            try:
                raw_roles = json.loads(raw_roles)
            except (TypeError, ValueError):
                raw_roles = [raw_roles]
        if not isinstance(raw_roles, list):
            return []

        normalized: List[str] = []
        for role in raw_roles:
            if isinstance(role, str) and role in allowed and role not in normalized:
                normalized.append(role)
        return normalized

    @staticmethod
    def _set_name_from_full_name(user: User, full_name: Optional[str]) -> None:
        """Update first/last names from a full name string."""
        if not full_name or not isinstance(full_name, str):
            return
        parts = [p for p in full_name.strip().split() if p]
        if not parts:
            return
        user.first_name = parts[0]
        user.last_name = " ".join(parts[1:]) if len(parts) > 1 else None

    @staticmethod
    def lock_account(user_id: int) -> Optional[User]:
        """Lock a person's account for a change of their staff roles, and read it again: their driver profile's row if
        they have one, then the users row, both FOR NO KEY UPDATE, until the caller's transaction ends. Returns the
        fresh user, or None when there is no such account.

        It waits for whoever holds them (a removal, a staff-bot login, another role change). The fresh read discards
        pending edits of both rows, so call it before the first write. A no-op lock on SQLite.

        An admin's account is locked with every admin's row, in THE order of `lock_account_rows`: the caller may then
        ask `check_leaves_an_active_admin`, which takes them all (E33, E35). Whether they are an admin is read just
        before the lock; somebody made an admin in that instant is locked alone, and that guard takes the rest after.
        """
        profile = DeliveryPerson.query.filter_by(user_id=user_id)
        profile.with_for_update(key_share=True).populate_existing().one_or_none()
        subject = db.session.get(User, user_id, populate_existing=True)
        if subject is None:
            return None
        return lock_account_rows(user_id, every_admin=subject.is_admin)

    @staticmethod
    def grant_role(user: User, role: str, *, actor_id: Optional[int]) -> "Optional[ReopenedEmployment]":
        """Give `user` one staff-bot role (`STAFF_BOT_ROLES`) with a profile that works: the one they had is switched
        back on, its old notification mute cleared, or a missing one is created. An operator has none. `users.role` is
        left as it is. The pay of a sales agent whose employment had ended goes on from today (`reopen_employment`):
        that is what comes back, for `SalesPayTermsService.audit_reopened` after the commit, else None.

        The caller holds `lock_account`, commits, and ends the logins. Flushes.

        Raises:
            ValidationError: STAFF_PHONE_REQUIRED, a new driver without a phone.
            ForbiddenError: STAFF_RETURN_REFUSED, `admin_only`: a sales agent with a pay set-up, and the actor is not
                an admin.
            ConflictError: STAFF_RETURN_REFUSED, `pay_month_approved` (`details.months`): a sales agent with pay terms,
                and a month their pay would change in is approved or paid.
        """
        reopened = None
        if role == UserRole.DELIVERY_DRIVER.value:
            StaffService._switch_on_driver_profile(user)
        elif role == UserRole.SALES_AGENT.value:
            reopened = StaffService._switch_on_agent_profile(user, actor_id=actor_id)
        held = StaffService._extract_staff_roles(user)
        if role not in held:
            user.staff_roles = [*held, role]  # a new list: the JSON column does not see an append
        db.session.flush()
        return reopened

    @staticmethod
    def _add_staff_roles(user: User, roles_after: List[str], *, actor_id: Optional[int]) -> "List[ReopenedEmployment]":
        """Give current staff the roles of `roles_after` they do not hold now, each as `grant_role` does, with its
        refusals. A role they hold is not touched: a profile the office switched off stays off. Returns the pay that
        was reopened, for `_audit_reopened` after the commit.

        The caller holds `lock_account`, ends the logins and commits, in one `atomic_transaction`: this flushes, so a
        refusal or a failure after it must be rolled back.
        """
        held = StaffService._extract_staff_roles(user)
        granted = [StaffService.grant_role(user, role, actor_id=actor_id) for role in roles_after if role not in held]
        return [reopened for reopened in granted if reopened is not None]

    @staticmethod
    def _audit_reopened(user_id: int, reopened: "List[ReopenedEmployment]") -> None:
        """The audit rows of the pay `_add_staff_roles` reopened. After the commit; a failure is logged and undoes
        nothing."""
        from business_app.services.sales.pay_terms_service import SalesPayTermsService

        for employment in reopened:
            best_effort_step(
                "staff_role_added_post_commit_failed",
                user_id,
                "employment_audit",
                SalesPayTermsService.audit_reopened,
                employment,
            )

    @staticmethod
    def _switch_on_driver_profile(user: User) -> None:
        profile = DeliveryPerson.query.filter_by(user_id=user.id).one_or_none()
        if profile is None:
            if not user.phone:
                raise ValidationError("A driver needs a phone number", error_code="STAFF_PHONE_REQUIRED")
            profile = DeliveryPerson(
                user_id=user.id, full_name=user.full_name or user.phone, phone=user.phone, email=user.email
            )
            db.session.add(profile)
        profile.is_active = profile.is_available = True
        profile.notifications_muted = False

    @staticmethod
    def _switch_on_agent_profile(user: User, *, actor_id: Optional[int]) -> "Optional[ReopenedEmployment]":
        from business_app.models.sales import SalesAgentProfile
        from business_app.services.sales.pay_terms_service import SalesPayTermsService

        if is_not_an_admin(actor_id) and SalesPayTermsService.has_sales_pay_setup(user.id):
            raise return_refused("admin_only")
        profile = SalesAgentProfile.query.filter_by(user_id=user.id).one_or_none()
        if profile is None:
            profile = SalesAgentProfile(user_id=user.id, districts=[], created_by_user_id=actor_id)
            db.session.add(profile)
        profile.is_active = True
        try:
            return SalesPayTermsService.reopen_employment(user.id, actor_id=actor_id)
        except ConflictError as exc:
            if exc.error_code != "SALES_PAY_MONTH_LOCKED":
                raise
            raise return_refused("pay_month_approved", months=exc.details["months"]) from exc

    @staticmethod
    def set_account_role(user: User, new_role: str, *, had_staff_bot_access: bool = False) -> Optional[str]:
        """Set `users.role` and end the account's logins, for the caller to commit (with Redis down this raises).

        Becoming an admin also disconnects the Telegram of an account with a staff-bot role: whoever opened its invite
        earlier, maybe not its owner, would sign in to the staff bot as an admin. They link again with an invite, which
        only an admin can make now. Without a staff-bot role there was no invite, and none can be made to link again,
        so the Telegram stays. `had_staff_bot_access` says the account had such a role that is no longer on it: a former
        staff member returning as an admin.

        Returns the Telegram id it disconnected, read under the lock, else None. After its commit the caller hands it to
        `tell_staff_bot_disconnected`, which clears that chat; nothing is queued here, as nothing is committed here.

        The only active admin keeps the role (409 `LAST_ADMIN`). The account's users row is then locked FOR NO KEY
        UPDATE and read again: a staff-bot login may just have linked a Telegram or written `staff_roles`, and the
        logins must end after that login was saved. The fresh read discards pending edits of `user`, so call this
        before any other write to it.
        """
        if new_role != UserRole.ADMIN.value:
            check_leaves_an_active_admin(user)
        db.session.get(User, user.id, with_for_update={"key_share": True}, populate_existing=True)
        roles_before = SessionRevocationService.roles_of(user)
        may_have_an_invite = had_staff_bot_access or bool(StaffService._extract_staff_roles(user))
        disconnected = None
        if new_role == UserRole.ADMIN.value and not user.is_admin and may_have_an_invite:
            disconnected = user.telegram_id
            user.telegram_id = None
            user.telegram_username = None
        user.role = UserRole(new_role)
        SessionRevocationService.revoke_on_role_change(user, roles_before)
        return disconnected

    @staticmethod
    def tell_staff_bot_disconnected(user_id: int, telegram_id: Optional[str]) -> None:
        """After the commit of a `set_account_role` that disconnected `telegram_id`: have the staff bot clear that chat
        (owner, 2026-12-17). Nothing when no Telegram was disconnected. A broker that is down undoes nothing; it is
        logged."""
        if not telegram_id:
            return
        from business_app.tasks.staff_tasks import push_staff_telegram_disconnected

        best_effort_step(
            "staff_promotion_post_commit_failed",
            user_id,
            "end_staff_bot_session",
            push_staff_telegram_disconnected.delay,
            int(telegram_id),
            user_id,
        )

    @staticmethod
    def _extract_staff_roles(user: User) -> List[str]:
        """Build normalized staff roles list for staff bot auth checks."""
        normalized = StaffService._normalize_staff_roles_input(user.staff_roles)
        role_value = StaffService._normalize_role_value(user.role)
        if role_value in STAFF_BOT_ROLES and role_value not in normalized:
            normalized.append(role_value)

        return normalized

    @staticmethod
    def kept_roles(user: User, requested: Any) -> List[str]:
        """The real roles a saved edit left although it did not ask for them: the operator role on an operator's own
        form, which always keeps it. Any other drop that would not last is refused (`_refuse_dropped_roles`). Empty
        when the edit sent no roles (`requested` is None). Ask after the save."""
        if requested is None:
            return []
        asked_for = StaffService._normalize_staff_roles_input(requested)
        return [role for role in StaffService._extract_staff_roles(user) if role not in asked_for]

    @staticmethod
    def is_staff(user: Optional[User]) -> bool:
        """The one Python staff rule: ``users.role`` or ``staff_roles`` holds a role in `STAFF_ROLES`.

        It never reads ``user_type``: the stored type does not decide staff-ness (spec §5.1 rule 2, D13).

        ``bool(_extract_staff_roles(u)) ⇒ is_staff(u)``. The difference is admin and manager: they are
        staff, but `_extract_staff_roles` is the staff-bot role list and leaves them out.

        The SQL twin is `staff_member_clause`. Stored shapes no writer produces can make the twins disagree
        (every writer stores `_normalize_staff_roles_input` output, an exact lowercase list of role strings),
        for example:

        - a list double-encoded inside a JSON string (Python parses it, the SQL ``ILIKE`` does not match it);
        - a role in another letter case (``ILIKE`` matches it, Python does not);
        - the ``ILIKE`` ``_`` wildcard: ``["delivery-driver"]`` matches ``delivery_driver`` in SQL, not in Python;
        - non-list JSON that holds a quoted role, such as ``{"x":"admin"}`` or ``[["admin"]]`` (SQL matches the
          quoted text, Python finds no role string in a list).
        """
        if user is None:
            return False
        if StaffService._normalize_role_value(user.role) in STAFF_ROLES:
            return True
        return bool(StaffService._normalize_staff_roles_input(user.staff_roles, allowed=STAFF_ROLES))

    @staticmethod
    def staff_role_member_filter(role: str, model=User) -> "ColumnElement[bool]":
        """SQL predicate: users holding ``role`` via users.role or the staff_roles JSON list.

        The single definition of "holds staff role X" for queries. Admin's operator
        listings, the sales-agent roster and the sales notification fan-out all read
        this one predicate; a hand-rolled copy is how a staff_roles-only operator
        disappears from one surface while still appearing on another.

        Two-valued: a SQL-NULL `staff_roles` or a NULL `role` reads false, never NULL, so a negation
        keeps the row. `model` takes an alias.
        """
        from sqlalchemy import String, cast, false

        return func.coalesce(
            or_(model.role == UserRole(role), cast(model.staff_roles, String).ilike(f'%"{role}"%')),
            false(),
        )

    @staticmethod
    def former_driver_clause() -> "ColumnElement[bool]":
        """SQL predicate on `User`: a former driver, as the driver list means it (`left_role_clause`)."""
        return left_role_clause(DeliveryPerson, UserRole.DELIVERY_DRIVER.value)

    @staticmethod
    def staff_member_clause(model=User) -> "ColumnElement[bool]":
        """SQL twin of `is_staff`: the OR of `staff_role_member_filter` over `STAFF_ROLES`.

        Two-valued because each term is. Callers never negate it; they use `non_staff_clause`.
        """
        return or_(*(StaffService.staff_role_member_filter(r, model) for r in STAFF_ROLES))

    @staticmethod
    def non_staff_clause(model=User) -> "ColumnElement[bool]":
        """The one published negation of `staff_member_clause`: every row that is not staff, SQL-NULL
        `staff_roles` and NULL `role` included."""
        from sqlalchemy import not_

        return not_(StaffService.staff_member_clause(model))

    @staticmethod
    def customer_or_ordering_staff_clause(has_ordered, model=User) -> "ColumnElement[bool]":
        """Who an admin customer screen lists (the customer map, Inactive customers): every account that is
        not staff, and a staff member only once `has_ordered` holds (owner decision D13: staff ordering at home
        are shown). `has_ordered` is the screen's own activity test over the same query: the map passes "has a
        non-cancelled order", Inactive customers "has a delivery in the cluster". It must be two-valued (an
        `IS NOT NULL` test); `non_staff_clause` is, so the result is too."""
        return or_(StaffService.non_staff_clause(model), has_ordered)

    @staticmethod
    def active_admin_manager_recipients() -> List[User]:
        """Every ACTIVE admin and manager with a deliverable email, by id (reorder-reminders §9.2).

        "Holds admin or manager" is `staff_role_member_filter`, the one role-membership predicate
        (users.role OR the staff_roles list); "active" is ``users.status``; "deliverable" is
        `shared.validators.is_deliverable_email`, the one rule, which also drops the placeholder
        addresses (``…@bluestream.local``, ``…@bot.internal``) and merge tombstones, so a
        Telegram-only staff account never reaches the email provider. An account that holds both
        roles is one row. Each recipient reads the digest in their own ``preferred_language``,
        which the send resolves (`EmailTemplateService.resolve_language`); nothing here does.
        """
        candidates = (
            User.query.filter(
                or_(
                    StaffService.staff_role_member_filter(UserRole.ADMIN.value),
                    StaffService.staff_role_member_filter(UserRole.MANAGER.value),
                ),
                User.status == UserStatus.ACTIVE,
            )
            .order_by(User.id.asc())
            .all()
        )
        return [user for user in candidates if is_deliverable_email(user.email)]

    @staticmethod
    def assert_delivery_person_active(user: User) -> None:
        """Raise if the user is a delivery person an admin has deactivated.

        Keys off ``DeliveryPerson.is_active`` — the flag the admin "Delivery
        Persons" page toggles. No-op for staff with no delivery-person record
        (e.g. operators), so only drivers are gated by this control. Never reads
        or writes ``User.status``, so a deactivated driver keeps full customer-bot
        access.
        """
        delivery_person = DeliveryPerson.query.filter_by(user_id=user.id).first()
        if delivery_person is not None and not delivery_person.is_active:
            raise StaffService._delivery_account_deactivated()

    @staticmethod
    def _delivery_account_deactivated() -> ForbiddenError:
        return ForbiddenError("Your delivery account has been deactivated", error_code="STAFF_ACCOUNT_DEACTIVATED")

    @staticmethod
    def assert_delivery_person_active_by_user_id(user_id) -> None:
        """Resolve a user by id and assert their delivery-person account is active.

        For callers that only hold a JWT identity (e.g. the staff refresh
        endpoint) and should not reach into the model layer directly. No-op if
        the user does not exist (the caller's own auth handles that case).
        """
        user = User.query.get(user_id)
        if user is not None:
            StaffService.assert_delivery_person_active(user)

    @staticmethod
    def assert_staff_active(user: User) -> None:
        """Block staff-bot access for a deactivated staff profile of a role the person holds.

        DeliveryPerson.is_active (drivers) and SalesAgentProfile.is_active (sales
        agents) are the role-specific switches; User.status is deliberately NOT
        consulted here so a deactivated agent keeps their customer-bot account.
        A profile outlives its role, so one left over from a role no longer held
        blocks nothing. A held role's switched-off profile blocks the whole staff
        bot, the person's other roles included. No-op for a held role with no
        profile row.
        """
        from business_app.models.sales import SalesAgentProfile

        held = StaffService._extract_staff_roles(user)
        if UserRole.DELIVERY_DRIVER.value in held:
            StaffService.assert_delivery_person_active(user)
        if UserRole.SALES_AGENT.value not in held:
            return
        profile = SalesAgentProfile.query.filter_by(user_id=user.id).first()
        if profile is not None and not profile.is_active:
            raise ForbiddenError(
                "Your sales agent account has been deactivated",
                error_code="STAFF_ACCOUNT_DEACTIVATED",
            )

    @staticmethod
    def assert_holds_staff_role(account, *required_roles: str) -> List[str]:
        """The staff-bot door's first two questions, in its order: is the account active (STAFF_ACCOUNT_INACTIVE), and
        does it hold one of `required_roles` (STAFF_NO_ROLE; none given: not asked). Returns the roles it holds.

        `account` is a User, or a row with its `status`, `role` and `staff_roles`.
        """
        if StaffService._normalize_role_value(account.status) != UserStatus.ACTIVE.value:
            raise ForbiddenError("Staff account is not active", error_code="STAFF_ACCOUNT_INACTIVE")
        held = StaffService._extract_staff_roles(account)
        if required_roles and not any(role in held for role in required_roles):
            raise ForbiddenError("User does not have a staff role", error_code="STAFF_NO_ROLE")
        return held

    @staticmethod
    def assert_may_use_staff_bot(user: User, *required_roles: str) -> List[str]:
        """The whole staff-bot door, as `require_staff_roles` asks it: `assert_holds_staff_role`, then no held role's
        profile an admin has deactivated (`assert_staff_active`). Returns the roles the person holds."""
        held = StaffService.assert_holds_staff_role(user, *required_roles)
        StaffService.assert_staff_active(user)
        return held

    @staticmethod
    def may_use_staff_bot_as(user: Optional[User], role: str) -> bool:
        """Whether the staff bot would let this person work as `role` right now: the yes/no form of
        `require_staff_roles(role)`."""
        if user is None:
            return False
        try:
            StaffService.assert_may_use_staff_bot(user, role)
        except ForbiddenError:
            return False
        return True

    @staticmethod
    def staff_push_chat_id(user: Optional[User]) -> Optional[int]:
        """The chat a driver's staff push goes to (bottle, van-stock and reopened-session messages), or None: no user,
        no Telegram id, or former staff now (`is_former_staff`, ruling 18: they hear nothing). Nothing else counts: a
        driver whose profile an admin switched off, or one back in another role, is still told. An id that is not a
        number is logged and skipped, so one bad row costs only its own message."""
        if user is None or not user.telegram_id or is_former_staff(user.id):
            return None
        try:
            return int(user.telegram_id)
        except (TypeError, ValueError):
            current_app.logger.warning("staff push: user %s has an unusable telegram_id %r", user.id, user.telegram_id)
            return None

    @staticmethod
    def assert_driver_still_active(user_id: int) -> None:
        """The staff-bot door's answer, asked again for a driver's OWN tap once his row is locked: he passed the door
        (`require_staff_roles`) before the lock, and may have been removed or deactivated while it waited.

        Returns when he is an active driver (`BottleTrackingService.is_active_driver`). Otherwise ForbiddenError with
        the door's code and text, in its order: STAFF_ACCOUNT_INACTIVE, STAFF_NO_ROLE, STAFF_ACCOUNT_DEACTIVATED. Reads
        columns, never the account the door loaded into this session before the lock. Never for a third party: the
        staff bot takes these codes as the caller's own refusal.
        """
        from business_app.services.bottle_tracking_service import BottleTrackingService

        if BottleTrackingService.is_active_driver(user_id):
            return
        account = db.session.query(User.status, User.role, User.staff_roles).filter(User.id == int(user_id)).one()
        StaffService.assert_holds_staff_role(account, UserRole.DELIVERY_DRIVER.value)
        raise StaffService._delivery_account_deactivated()

    @staticmethod
    def assert_staff_active_by_user_id(user_id) -> None:
        user = User.query.get(user_id)
        if user is not None:
            StaffService.assert_staff_active(user)

    @staticmethod
    def get_active_delivery_statuses() -> Tuple[DeliveryStatus, ...]:
        """Return statuses counted as active driver workload."""
        return StaffService.ACTIVE_DELIVERY_STATUSES

    @staticmethod
    def get_cod_collection_projection(order: Optional[Order]) -> Dict[str, Optional[float]]:
        """Compute the cash-collection projection for driver-facing workflows.

        RAIL-AGNOSTIC since 2026-08-08 (plan 2026-08-08-open-receivable-ssot).

        This used to early-return the FULL order total for any non-CASH order.
        That was harmless only because every bot surface hid the value behind
        `payment_method == 'cash'`. Now that the bot shows it, returning the
        total would make a driver collect the whole order from a customer who
        had already paid most of it by card — strictly worse than the invisible
        receivable it replaces. `net_open_receivable_amount` is the single
        decision behind `expected_cash_to_collect`, on every rail. The one
        rail-dependent figure is `cash_settlement_amount`: the cash quote for an
        unpaid electronic order settled at the door (`_cash_settlement_amount`,
        spec 2026-10-09 §6.3), None for every other order.
        """
        total_amount = Decimal(str(getattr(order, "total_amount", 0) or 0))
        if not order:
            return {
                "cod_reserved_prepayment_amount": 0.0,
                "expected_cash_to_collect": float(total_amount),
                "amount_paid": 0.0,
                "cash_settlement_amount": None,
            }

        payment = getattr(order, "payment", None)
        if payment is None:
            # No payment row yet — the whole order is due. Same fallback the
            # CASH arm has always used.
            return {
                "cod_reserved_prepayment_amount": 0.0,
                "expected_cash_to_collect": float(total_amount),
                "amount_paid": 0.0,
                "cash_settlement_amount": None,
            }

        # The clamp and the subtraction live in payment_projection so this
        # screen, the admin order modal, the COD statement and every allocator
        # quote one number. This used to hand-roll both.
        return {
            "cod_reserved_prepayment_amount": float(reserved_prepayment_amount(payment)),
            "expected_cash_to_collect": float(net_open_receivable_amount(payment)),
            "amount_paid": float(paid_amount(payment)),
            "cash_settlement_amount": StaffService._cash_settlement_amount(order, payment),
        }

    @staticmethod
    def _cash_settlement_amount(order: Order, payment) -> Optional[float]:
        """What the driver collects if this unpaid electronic order is settled in cash.

        Converting re-prices the order onto the cash rail (`rail_pricing.reprice_order_for_rail`),
        so the door figure is the cash QUOTE, not the Click receivable (spec 2026-10-09 §6.3).
        None for every other order: `expected_cash_to_collect` already is the figure there.
        """
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.rail_pricing import quote_order_for_rail

        if not CashCollectionService.is_offline_settleable_electronic(order):
            return None
        quote = quote_order_for_rail(order, PaymentMethod.CASH)
        return float(max(Decimal("0.00"), quote.total - paid_amount(payment)))

    @staticmethod
    def get_active_delivery_counts(
        delivery_person_ids: List[int], statuses: Optional[Tuple[DeliveryStatus, ...]] = None
    ) -> Dict[int, int]:
        """Return live active-delivery counts keyed by delivery-person user ID: over `ACTIVE_DELIVERY_STATUSES`, or
        over `statuses` when given (the trip auto-close counts only `IN_PROGRESS_DELIVERY_STATUSES`)."""
        person_ids = sorted({int(person_id) for person_id in delivery_person_ids if person_id})
        if not person_ids:
            return {}

        counts = {person_id: 0 for person_id in person_ids}
        rows = (
            db.session.query(
                Delivery.delivery_person_id,
                func.count(Delivery.id),
            )
            .filter(
                Delivery.delivery_person_id.in_(person_ids),
                Delivery.status.in_(statuses or StaffService.get_active_delivery_statuses()),
            )
            .group_by(Delivery.delivery_person_id)
            .all()
        )

        for delivery_person_id, active_count in rows:
            counts[int(delivery_person_id)] = int(active_count)

        return counts

    @staticmethod
    def get_active_delivery_count(delivery_person_id: int) -> int:
        """Return the live active-delivery count for one delivery person."""
        if not delivery_person_id:
            return 0
        return StaffService.get_active_delivery_counts([delivery_person_id]).get(int(delivery_person_id), 0)

    @staticmethod
    def lock_driver_counter_rows(user_ids: Iterable[int]) -> Dict[int, DeliveryPerson]:
        """THE lock of every writer of a driver's counters (`current_active_deliveries`, `total_deliveries`,
        `successful_deliveries`): his DeliveryPerson rows, in user-id order, FOR NO KEY UPDATE (the strength the
        counter UPDATE takes itself), re-read (`populate_existing`), keyed by user id. A driver with no profile has
        nothing to lock and nothing to write, and is left out.

        Taken whatever the count turns out to be: an unchanged count emits no UPDATE and so took no lock, and a
        writer that counted or read before another committed wrote its stale value over the other's (spec 2026-12-04
        O8). Its place in THE lock order (the block above `CashCollectionService.lock_order_rows`) is rung 6, before
        a route row, a trip row or a credit event: a cancel, a Returned and a Delivered of the same driver (which
        writes this row, then the customer's credit, then his route row) queue on this row instead of meeting in a
        cycle (40P01). A path that already holds the row (an assignment's FOR UPDATE) re-requests it."""
        ids = sorted({int(user_id) for user_id in user_ids if user_id})
        if not ids:
            return {}
        rows = (
            DeliveryPerson.query.filter(DeliveryPerson.user_id.in_(ids))
            .order_by(DeliveryPerson.user_id)
            .with_for_update(key_share=True)
            .populate_existing()
            .all()
        )
        return {row.user_id: row for row in rows}

    @staticmethod
    def sync_active_delivery_counters(delivery_person_ids: List[int]) -> None:
        """Write each driver's cached `current_active_deliveries` from his live count. His row is locked first
        (`lock_driver_counter_rows`), so the count, a new statement, sees every stop another writer committed."""
        profiles = StaffService.lock_driver_counter_rows(delivery_person_ids)
        if not profiles:
            return

        live_counts = StaffService.get_active_delivery_counts(list(profiles))
        for user_id, profile in profiles.items():
            profile.current_active_deliveries = live_counts.get(user_id, 0)

    @staticmethod
    def create_delivery_person(staff_data: Dict[str, Any], created_by: Optional[int] = None) -> DeliveryPerson:
        """
        Create delivery person profile (and user when needed) for admin panel.
        """
        from business_app.utils.helpers import format_phone_number
        from business_app.utils.password_security import hash_password
        import secrets

        staff_data = staff_data or {}
        user_id = staff_data.get("user_id")
        full_name = (staff_data.get("full_name") or "").strip()
        phone = staff_data.get("phone")
        employee_id = (staff_data.get("employee_id") or "").strip() or None

        if not user_id and (not full_name or not phone):
            raise ValidationError(
                "full_name and phone are required when user_id is not provided",
                error_code="STAFF_FULL_NAME_PHONE_REQUIRED",
            )

        user: Optional[User] = None
        creating_new_user = False

        if user_id:
            user = User.query.get(user_id)
            if not user:
                raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")
        else:
            formatted_phone = format_phone_number(phone)
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            user = User.query.filter_by(phone=formatted_phone).first()
            if not user:
                StaffService._refuse_taken_employee_id(employee_id)
                creating_new_user = True
                user = User(
                    phone=formatted_phone,
                    email=(staff_data.get("email") or "").strip() or None,
                    password_hash=hash_password(secrets.token_urlsafe(32)),
                    role=UserRole.DELIVERY_DRIVER,
                    status=UserStatus.ACTIVE,
                    registration_source="admin",
                    preferred_language=staff_data.get("preferred_language", "uz") or "uz",
                )
                StaffService._set_name_from_full_name(user, full_name)
                db.session.add(user)
                db.session.flush()

        if not creating_new_user:
            user = StaffService.lock_account(user.id)
            check_may_change_account(user, created_by)  # before the first write to `user`
            refuse_former_staff(user)
            StaffService._refuse_taken_employee_id(employee_id)

        if DeliveryPerson.query.filter_by(user_id=user.id).first():
            raise ConflictError(
                "Delivery person profile already exists for this user", error_code="STAFF_DELIVERY_PERSON_EXISTS"
            )

        if phone and user.phone:
            formatted_phone = format_phone_number(phone)
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            if formatted_phone != user.phone:
                duplicate_phone = User.query.filter(
                    User.phone == formatted_phone,
                    User.id != user.id,
                ).first()
                if duplicate_phone:
                    raise ConflictError("Phone is already used by another user", error_code="STAFF_PHONE_EXISTS")
                user.phone = formatted_phone

        if not user.phone:
            if not phone:
                raise ValidationError("phone is required", error_code="STAFF_PHONE_REQUIRED")
            user.phone = format_phone_number(phone)

        if full_name:
            StaffService._set_name_from_full_name(user, full_name)

        if staff_data.get("email") is not None:
            email_value = (staff_data.get("email") or "").strip() or None
            if email_value:
                duplicate_email = User.query.filter(
                    User.email == email_value,
                    User.id != user.id,
                ).first()
                if duplicate_email:
                    raise ConflictError("Email is already used by another user", error_code="STAFF_EMAIL_EXISTS")
            user.email = email_value

        roles_before = SessionRevocationService.roles_of(user)
        roles = StaffService._extract_staff_roles(user)
        if UserRole.DELIVERY_DRIVER.value not in roles:
            roles.append(UserRole.DELIVERY_DRIVER.value)

        with atomic_transaction():
            # The driver role is given here, not by `_add_staff_roles`: its profile is built from the form below.
            user.staff_roles = roles
            provided_roles = StaffService._normalize_staff_roles_input(staff_data.get("staff_roles"))
            reopened = StaffService._add_staff_roles(user, provided_roles, actor_id=created_by)
            if creating_new_user:
                user.role = UserRole.DELIVERY_DRIVER
                user.status = UserStatus.ACTIVE
            else:  # an account that already existed may be signed in with its old roles
                SessionRevocationService.revoke_on_role_change(user, roles_before)

            profile_full_name = full_name or user.full_name or user.phone

            delivery_person = DeliveryPerson(
                user_id=user.id,
                full_name=profile_full_name,
                phone=user.phone,
                email=user.email,
                employee_id=employee_id,
                vehicle_type=(staff_data.get("vehicle_type") or "").strip() or None,
                vehicle_number=(staff_data.get("vehicle_number") or "").strip() or None,
                vehicle_capacity_kg=(
                    float(staff_data.get("vehicle_capacity_kg") or 0)
                    if staff_data.get("vehicle_capacity_kg") is not None
                    else 0.0
                ),
                working_hours_start=(staff_data.get("working_hours_start") or "09:00"),
                working_hours_end=(staff_data.get("working_hours_end") or "18:00"),
                working_days=staff_data.get("working_days")
                or ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday"],
                is_active=bool(staff_data.get("is_active", True)),
                is_available=bool(staff_data.get("is_available", True)),
                notifications_muted=bool(staff_data.get("notifications_muted", False)),
                emergency_contact_name=(staff_data.get("emergency_contact_name") or "").strip() or None,
                emergency_contact_phone=(staff_data.get("emergency_contact_phone") or "").strip() or None,
            )

            db.session.add(delivery_person)
        StaffService._audit_reopened(user.id, reopened)

        actor_id = created_by or user.id
        StaffService._log_activity(
            user_id=actor_id,
            action=STAFF_ACTIONS["USER_CREATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"staff_role": UserRole.DELIVERY_DRIVER.value, "delivery_person_id": delivery_person.id},
        )

        return delivery_person

    @staticmethod
    def _refuse_taken_employee_id(employee_id: Optional[str], *, exclude_profile_id: Optional[int] = None) -> None:
        """Refuse an employee number another driver profile has, and name who holds it: a former driver keeps his, and
        he is not on the drivers list (spec 2026-12-16 §10)."""
        if not employee_id:
            return
        taken = DeliveryPerson.query.filter(DeliveryPerson.employee_id == employee_id)
        if exclude_profile_id is not None:
            taken = taken.filter(DeliveryPerson.id != exclude_profile_id)
        holder = taken.first()
        if holder is not None:
            raise ConflictError(
                f"Employee ID already exists: {holder.user.person_label}", error_code="STAFF_EMPLOYEE_ID_EXISTS"
            )

    @staticmethod
    def update_delivery_person(
        person_id: int, updates: Dict[str, Any], updated_by: Optional[int] = None
    ) -> DeliveryPerson:
        """
        Update delivery person profile and linked user fields for admin panel.

        Never touches the person's staff roles: a profile outlives the role, and saving one must not hand it back.
        """
        from business_app.utils.helpers import format_phone_number

        updates = updates or {}
        delivery_person = DeliveryPerson.query.options(joinedload(DeliveryPerson.user)).get(person_id)
        if not delivery_person:
            raise NotFoundError("Delivery person not found", error_code="STAFF_DELIVERY_PERSON_NOT_FOUND")

        if not delivery_person.user:
            raise ValidationError(
                "Delivery person is missing linked user", error_code="STAFF_DELIVERY_PERSON_LINK_MISSING"
            )

        # Under the lock, read again: a removal that commits in between is seen, never overwritten (E37).
        user = StaffService.lock_account(delivery_person.user_id)
        check_may_change_account(user, updated_by)  # before any write
        refuse_former_staff(user)
        if "is_active" in updates and not bool(updates.get("is_active")):
            StaffService.assert_driver_can_be_deactivated(user.id)  # before any write

        if "full_name" in updates and isinstance(updates.get("full_name"), str):
            full_name = updates.get("full_name", "").strip()
            if not full_name:
                raise ValidationError("full_name cannot be empty", error_code="STAFF_FULL_NAME_EMPTY")
            delivery_person.full_name = full_name
            StaffService._set_name_from_full_name(user, full_name)

        if "phone" in updates and updates.get("phone") is not None:
            formatted_phone = format_phone_number(updates.get("phone"))
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            duplicate_phone = User.query.filter(
                User.phone == formatted_phone,
                User.id != user.id,
            ).first()
            if duplicate_phone:
                raise ConflictError("Phone is already used by another user", error_code="STAFF_PHONE_EXISTS")
            user.phone = formatted_phone
            delivery_person.phone = formatted_phone

        if "email" in updates:
            email_value = (updates.get("email") or "").strip() or None
            if email_value:
                duplicate_email = User.query.filter(
                    User.email == email_value,
                    User.id != user.id,
                ).first()
                if duplicate_email:
                    raise ConflictError("Email is already used by another user", error_code="STAFF_EMAIL_EXISTS")
            user.email = email_value
            delivery_person.email = email_value

        if "employee_id" in updates:
            employee_id = (updates.get("employee_id") or "").strip() or None
            StaffService._refuse_taken_employee_id(employee_id, exclude_profile_id=delivery_person.id)
            delivery_person.employee_id = employee_id

        if "vehicle_type" in updates:
            delivery_person.vehicle_type = (updates.get("vehicle_type") or "").strip() or None
        if "vehicle_number" in updates:
            delivery_person.vehicle_number = (updates.get("vehicle_number") or "").strip() or None
        if "vehicle_capacity_kg" in updates:
            delivery_person.vehicle_capacity_kg = float(updates.get("vehicle_capacity_kg") or 0)
        if "working_hours_start" in updates and updates.get("working_hours_start"):
            delivery_person.working_hours_start = str(updates.get("working_hours_start"))
        if "working_hours_end" in updates and updates.get("working_hours_end"):
            delivery_person.working_hours_end = str(updates.get("working_hours_end"))
        if "working_days" in updates and isinstance(updates.get("working_days"), list):
            delivery_person.working_days = updates.get("working_days")
        if "is_active" in updates:
            delivery_person.is_active = bool(updates.get("is_active"))
        if "is_available" in updates:
            delivery_person.is_available = bool(updates.get("is_available"))
        if "notifications_muted" in updates:
            delivery_person.notifications_muted = bool(updates.get("notifications_muted"))
        if "emergency_contact_name" in updates:
            delivery_person.emergency_contact_name = (updates.get("emergency_contact_name") or "").strip() or None
        if "emergency_contact_phone" in updates:
            delivery_person.emergency_contact_phone = (updates.get("emergency_contact_phone") or "").strip() or None

        db.session.commit()

        StaffService._log_activity(
            user_id=updated_by or user.id,
            action=STAFF_ACTIONS["DELIVERY_STATUS_UPDATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"delivery_person_id": delivery_person.id, "operation": "admin_update_profile"},
        )

        return delivery_person

    @staticmethod
    def _requested_status(staff_data: Dict[str, Any]) -> Optional[str]:
        """The status an admin edit asks for, validated once (400 `STAFF_INVALID_STATUS`), or None when it sends
        none."""
        if not staff_data.get("status"):
            return None
        status_value = str(staff_data.get("status")).lower()
        if status_value not in [UserStatus.ACTIVE.value, UserStatus.INACTIVE.value, UserStatus.BANNED.value]:
            raise ValidationError("Invalid status value", error_code="STAFF_INVALID_STATUS")
        return status_value

    @staticmethod
    def _create_or_attach_staff_user(
        staff_data: Dict[str, Any], role: UserRole, *, actor_id: Optional[int]
    ) -> Tuple[User, bool]:
        """Find (by user_id or phone) or create the User behind a non-driver staff member,
        then apply the profile fields every staff kind shares. Returns (user, created).

        Shared by create_operator / create_sales_agent / update_sales_agent so the
        phone/email uniqueness and name rules exist once. Does NOT commit.
        """
        from business_app.utils.helpers import format_phone_number
        from business_app.utils.password_security import hash_password
        import secrets

        staff_data = staff_data or {}
        user_id = staff_data.get("user_id")
        phone = staff_data.get("phone")
        if not user_id and not phone:
            raise ValidationError("phone is required when user_id is not provided", error_code="STAFF_PHONE_REQUIRED")

        user: Optional[User] = None
        creating_new_user = False
        if user_id:
            user = User.query.get(user_id)
            if not user:
                raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")
        else:
            formatted_phone = format_phone_number(phone)
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            user = User.query.filter_by(phone=formatted_phone).first()
            if not user:
                creating_new_user = True
                user = User(
                    phone=formatted_phone,
                    password_hash=hash_password(secrets.token_urlsafe(32)),
                    role=role,
                    status=UserStatus.ACTIVE,
                    registration_source="admin",
                    preferred_language=staff_data.get("preferred_language", "uz") or "uz",
                )
                db.session.add(user)
                db.session.flush()

        if not creating_new_user:
            user = StaffService.lock_account(user.id)
            check_may_change_account(user, actor_id)  # before the first write to `user`
            refuse_former_staff(user)

        new_status = StaffService._requested_status(staff_data)
        if new_status is not None and not creating_new_user:
            if new_status != UserStatus.ACTIVE.value:
                check_leaves_an_active_admin(user)
            StaffService.assert_driver_may_leave(user, new_status=new_status)  # before the first write to `user`

        if "phone" in staff_data and staff_data.get("phone") and not creating_new_user:
            formatted_phone = format_phone_number(staff_data.get("phone"))
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            if formatted_phone != user.phone:
                if User.query.filter(User.phone == formatted_phone, User.id != user.id).first():
                    raise ConflictError("Phone is already used by another user", error_code="STAFF_PHONE_EXISTS")
                user.phone = formatted_phone
        if staff_data.get("first_name") is not None:
            user.first_name = (staff_data.get("first_name") or "").strip() or None
        if staff_data.get("last_name") is not None:
            user.last_name = (staff_data.get("last_name") or "").strip() or None
        if staff_data.get("full_name"):
            StaffService._set_name_from_full_name(user, staff_data.get("full_name"))
        if "email" in staff_data:
            email_value = (staff_data.get("email") or "").strip() or None
            # An explicit null CLEARS the column (the `_validated_payload` ruling), but only when
            # the caller named this person: `user_id` from the edit door, or an account this call
            # just created. When a phone typed into a CREATE form matched somebody who already
            # existed, we silently attached to their account -- blanking an email they never saw
            # locked an admin out of the panel, because `login_user` resolves the account by email
            # before it ever reaches `_verify_password`.
            attached_to_a_stranger = not user_id and not creating_new_user
            if email_value is not None or not attached_to_a_stranger:
                if email_value and User.query.filter(User.email == email_value, User.id != user.id).first():
                    raise ConflictError("Email is already used by another user", error_code="STAFF_EMAIL_EXISTS")
                user.email = email_value
        if new_status is not None:
            user.status = UserStatus(new_status)
        return user, creating_new_user

    @staticmethod
    def create_operator(staff_data: Dict[str, Any], created_by: Optional[int] = None) -> User:
        """
        Create operator account (or grant operator role to an existing user).
        """
        staff_data = staff_data or {}
        user, creating_new_user = StaffService._create_or_attach_staff_user(
            staff_data, UserRole.OPERATOR, actor_id=created_by
        )

        roles_before = SessionRevocationService.roles_of(user)
        roles = StaffService._extract_staff_roles(user)
        if UserRole.OPERATOR.value not in roles:
            roles.append(UserRole.OPERATOR.value)

        provided_roles = StaffService._normalize_staff_roles_input(staff_data.get("staff_roles"))
        for role in provided_roles:
            if role not in roles:
                roles.append(role)

        with atomic_transaction():
            reopened = StaffService._add_staff_roles(user, roles, actor_id=created_by)
            user.staff_roles = roles
            if creating_new_user:
                user.role = UserRole.OPERATOR
            else:  # an account that already existed may be signed in with its old roles
                SessionRevocationService.revoke_on_role_change(user, roles_before)
        StaffService._audit_reopened(user.id, reopened)

        StaffService._log_activity(
            user_id=created_by or user.id,
            action=STAFF_ACTIONS["USER_CREATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"staff_role": UserRole.OPERATOR.value},
        )

        return user

    @staticmethod
    def assert_driver_can_be_deactivated(user_id: int) -> None:
        """THE driver-deactivation guard (spec 2026-11-18 §6.22): every path that takes a driver out of service (the
        profile's `is_active`, the account's status, his driver role) calls it BEFORE writing, and no path checks
        van stock beside it. A person who is not an active driver now (`BottleTrackingService.active_drivers_query`)
        is not being deactivated, so nothing is refused. Raises 409 `STAFF_DRIVER_HOLDS_STOCK` while he still answers
        for a van that holds units or has a pending transfer, has a pending transfer of his own, or an open case
        names him (`VanStockService.holds_stock`). Not staff facing: only admin routes reach it."""
        from business_app.services.bottle_tracking_service import BottleTrackingService
        from business_app.services.van_stock_service import VanStockService

        with db.session.no_autoflush:  # the caller's pending edits must not make him look already deactivated
            active = BottleTrackingService.active_drivers_query().filter(User.id == user_id).first()
            if active is None or not VanStockService.holds_stock(user_id):
                return
        raise ConflictError(
            "This driver still has van stock business (units on his van, a pending transfer or an open case)",
            error_code="STAFF_DRIVER_HOLDS_STOCK",
        )

    @staticmethod
    def assert_driver_may_leave(
        user: User,
        *,
        new_status: Optional[str] = None,
        staff_roles: Optional[List[str]] = None,
        new_role: Optional[str] = None,
    ) -> None:
        """The guard for an edit that may set the account's status (`new_status`, None = untouched), its staff roles
        (`staff_roles`, None = untouched) and its `users.role` (`new_role`, None = untouched): called when the account
        stops being ACTIVE or no longer holds the driver role, through either place `staff_role_member_filter` reads."""
        roles = StaffService._normalize_staff_roles_input(user.staff_roles) if staff_roles is None else staff_roles
        role = StaffService._normalize_role_value(user.role if new_role is None else new_role)
        keeps_driver_role = role == UserRole.DELIVERY_DRIVER.value or UserRole.DELIVERY_DRIVER.value in roles
        stops_being_active = new_status is not None and new_status != UserStatus.ACTIVE.value
        if stops_being_active or not keeps_driver_role:
            StaffService.assert_driver_can_be_deactivated(user.id)

    @staticmethod
    def _refuse_dropped_roles(user: User, roles_after: List[str]) -> None:
        """Refuse (409 `STAFF_ROLE_NEEDS_REMOVAL`, `details.roles`) an edit that drops a role only Remove from staff
        takes away: driver and sales agent, which leave work, cash or shops behind, and the one `users.role` holds,
        which would come straight back. An operator role that was only ticked can be unticked."""
        needs_removal = (
            UserRole.DELIVERY_DRIVER.value,
            UserRole.SALES_AGENT.value,
            StaffService._normalize_role_value(user.role),
        )
        refused = [
            role
            for role in StaffService._extract_staff_roles(user)
            if role in needs_removal and role not in roles_after
        ]
        if refused:
            raise ConflictError(
                "This role cannot be taken away here. Use Remove from staff",
                error_code="STAFF_ROLE_NEEDS_REMOVAL",
                details={"roles": refused},
            )

    @staticmethod
    def _operator_roles_after(roles: List[str], updates: Dict[str, Any]) -> List[str]:
        """The staff roles an operator edit asks for: the ones sent (or his current `roles`), plus operator."""
        provided_roles = updates.get("staff_roles")
        if provided_roles is not None:
            roles = StaffService._normalize_staff_roles_input(provided_roles)
        roles = list(roles)
        if UserRole.OPERATOR.value not in roles:
            roles.append(UserRole.OPERATOR.value)
        return roles

    @staticmethod
    def update_operator(user_id: int, updates: Dict[str, Any], updated_by: Optional[int] = None) -> User:
        """
        Update operator profile and roles.
        """
        from business_app.utils.helpers import format_phone_number

        updates = updates or {}
        user = StaffService.lock_account(user_id)
        if not user:
            raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

        check_may_change_account(user, updated_by)  # before any write
        refuse_former_staff(user)
        roles = StaffService._extract_staff_roles(user)
        if UserRole.OPERATOR.value not in roles:
            raise ValidationError("User does not have operator role", error_code="STAFF_OPERATOR_ROLE_REQUIRED")

        final_roles = StaffService._operator_roles_after(roles, updates)
        StaffService._refuse_dropped_roles(user, final_roles)
        new_status = StaffService._requested_status(updates)
        if new_status not in (None, UserStatus.ACTIVE.value):
            check_leaves_an_active_admin(user)
        StaffService.assert_driver_may_leave(user, new_status=new_status, staff_roles=final_roles)  # before any write

        if "first_name" in updates and updates.get("first_name") is not None:
            user.first_name = (updates.get("first_name") or "").strip() or None
        if "last_name" in updates and updates.get("last_name") is not None:
            user.last_name = (updates.get("last_name") or "").strip() or None
        if "full_name" in updates and updates.get("full_name"):
            StaffService._set_name_from_full_name(user, updates.get("full_name"))
        if "phone" in updates and updates.get("phone") is not None:
            formatted_phone = format_phone_number(updates.get("phone"))
            if not formatted_phone:
                raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")
            duplicate_phone = User.query.filter(
                User.phone == formatted_phone,
                User.id != user.id,
            ).first()
            if duplicate_phone:
                raise ConflictError("Phone is already used by another user", error_code="STAFF_PHONE_EXISTS")
            user.phone = formatted_phone
        if "email" in updates:
            email_value = (updates.get("email") or "").strip() or None
            if email_value:
                duplicate_email = User.query.filter(
                    User.email == email_value,
                    User.id != user.id,
                ).first()
                if duplicate_email:
                    raise ConflictError("Email is already used by another user", error_code="STAFF_EMAIL_EXISTS")
            user.email = email_value
        if new_status is not None:
            user.status = UserStatus(new_status)

        roles_before = SessionRevocationService.roles_of(user)
        with atomic_transaction():
            # After the fields above: a new driver profile takes the name and phone saved here.
            reopened = StaffService._add_staff_roles(user, final_roles, actor_id=updated_by)
            user.staff_roles = final_roles
            SessionRevocationService.revoke_on_role_change(user, roles_before)
        StaffService._audit_reopened(user.id, reopened)

        StaffService._log_activity(
            user_id=updated_by or user.id,
            action=STAFF_ACTIONS["DELIVERY_STATUS_UPDATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"operation": "admin_update_operator"},
        )

        return user

    @staticmethod
    def _validate_districts(raw: Any) -> List[str]:
        """Normalize a district list, preserving the order the admin chose.

        Deduplicates but does NOT sort: the list is shown back to the admin as
        entered, and re-ordering it on save reads as data loss.
        """
        from shared.constants import TASHKENT_DISTRICTS

        districts: List[str] = []
        for value in raw or []:
            if not value:
                continue
            district = str(value)
            if district not in districts:
                districts.append(district)
        unknown = [d for d in districts if d not in TASHKENT_DISTRICTS]
        if unknown:
            raise ValidationError(f"Unknown district(s): {', '.join(unknown)}", error_code="SALES_DISTRICT_INVALID")
        return districts

    @staticmethod
    def _validate_employment_type(raw: Any) -> Optional[str]:
        from business_app.models.sales import EMPLOYMENT_TYPES

        if raw in (None, ""):
            return None
        if raw not in EMPLOYMENT_TYPES:
            raise ValidationError("Invalid employment_type", error_code="STAFF_INVALID_EMPLOYMENT_TYPE")
        return raw

    @staticmethod
    def create_sales_agent(staff_data: Dict[str, Any], created_by: Optional[int] = None) -> User:
        """Create a sales agent (User + SalesAgentProfile), or grant the role to an existing user."""
        from business_app.models.sales import SalesAgentProfile

        staff_data = staff_data or {}
        user, creating_new_user = StaffService._create_or_attach_staff_user(
            staff_data, UserRole.SALES_AGENT, actor_id=created_by
        )
        if SalesAgentProfile.query.filter_by(user_id=user.id).first():
            raise ConflictError(
                "Sales agent profile already exists for this user", error_code="STAFF_SALES_AGENT_EXISTS"
            )

        profile = SalesAgentProfile(
            user_id=user.id,
            is_active=True,
            districts=StaffService._validate_districts(staff_data.get("districts")),
            weekly_new_outlet_target=staff_data.get("weekly_new_outlet_target"),
            employment_type=StaffService._validate_employment_type(staff_data.get("employment_type")),
            notes=(staff_data.get("notes") or "").strip() or None,
            created_by_user_id=created_by,
        )
        db.session.add(profile)

        roles_before = SessionRevocationService.roles_of(user)
        roles = StaffService._extract_staff_roles(user)
        if UserRole.SALES_AGENT.value not in roles:
            roles.append(UserRole.SALES_AGENT.value)
        user.staff_roles = roles
        if creating_new_user:
            user.role = UserRole.SALES_AGENT
        else:  # an account that already existed may be signed in with its old roles
            SessionRevocationService.revoke_on_role_change(user, roles_before)

        db.session.commit()

        StaffService._log_activity(
            user_id=created_by or user.id,
            action=STAFF_ACTIONS["USER_CREATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"staff_role": UserRole.SALES_AGENT.value},
        )

        return user

    @staticmethod
    def update_sales_agent(user_id: int, updates: Dict[str, Any], updated_by: Optional[int] = None) -> User:
        """Edit a sales agent's user fields and profile (districts, target, employment, notes, is_active).

        Never touches the person's staff roles: a profile outlives the role, and saving one must not hand it back.
        """
        from business_app.models.sales import SalesAgentProfile

        updates = dict(updates or {})
        profile = SalesAgentProfile.query.filter_by(user_id=user_id).first()
        if profile is None:
            raise ValidationError("User is not a sales agent", error_code="SALES_AGENT_PROFILE_REQUIRED")

        updates["user_id"] = user_id
        user, _ = StaffService._create_or_attach_staff_user(updates, UserRole.SALES_AGENT, actor_id=updated_by)
        if "districts" in updates:
            profile.districts = StaffService._validate_districts(updates.get("districts"))
        if "weekly_new_outlet_target" in updates:
            profile.weekly_new_outlet_target = updates.get("weekly_new_outlet_target")
        if "employment_type" in updates:
            profile.employment_type = StaffService._validate_employment_type(updates.get("employment_type"))
        if "notes" in updates:
            profile.notes = (updates.get("notes") or "").strip() or None
        if "is_active" in updates:
            profile.is_active = bool(updates.get("is_active"))

        db.session.commit()

        StaffService._log_activity(
            user_id=updated_by or user.id,
            action=STAFF_ACTIONS["DELIVERY_STATUS_UPDATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"operation": "admin_update_sales_agent"},
        )

        return user

    @staticmethod
    def update_staff_roles(user_id: int, staff_roles: Any, updated_by: Optional[int] = None) -> StaffRolesChange:
        """
        Set a person's staff roles. A role only Remove from staff takes away cannot be dropped here
        (`_refuse_dropped_roles`). One they did not hold comes with a working profile, or is refused (`grant_role`).
        """
        user = StaffService.lock_account(user_id)
        if not user:
            raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

        check_may_change_account(user, updated_by)  # before any write
        refuse_former_staff(user)
        normalized_roles = StaffService._normalize_staff_roles_input(staff_roles)
        if not normalized_roles:
            raise ValidationError("At least one staff role is required", error_code="STAFF_ROLE_REQUIRED")

        StaffService._refuse_dropped_roles(user, normalized_roles)  # before any write

        roles_before = SessionRevocationService.roles_of(user)
        with atomic_transaction():
            reopened = StaffService._add_staff_roles(user, normalized_roles, actor_id=updated_by)
            user.staff_roles = normalized_roles
            changed = SessionRevocationService.roles_of(user) != roles_before
            SessionRevocationService.revoke_on_role_change(user, roles_before)
        StaffService._audit_reopened(user.id, reopened)

        StaffService._log_activity(
            user_id=updated_by or user.id,
            action=STAFF_ACTIONS["DELIVERY_STATUS_UPDATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"operation": "admin_update_roles", "staff_roles": normalized_roles},
        )

        return StaffRolesChange(
            user=user,
            staff_roles=StaffService._extract_staff_roles(user),
            changed=changed,
        )

    @staticmethod
    def _consume_invite_payload(invite_token: str) -> Dict[str, Any]:
        """
        Validate and consume a one-time invite token from Redis.
        Token key format: staff_bot:invite:<token>
        """
        redis_url = current_app.config.get("REDIS_URL")
        if not redis_url:
            raise ValidationError(
                "Invite token flow is unavailable: REDIS_URL is not configured",
                error_code="STAFF_INVITE_REDIS_UNAVAILABLE",
            )

        redis_client = redis.from_url(redis_url, decode_responses=True)
        key = RedisKeyspace.staff_bot_invite(invite_token)

        try:
            if hasattr(redis_client, "getdel"):
                payload_json = redis_client.getdel(key)
            else:
                payload_json = redis_client.get(key)
                if payload_json:
                    redis_client.delete(key)
        except redis.RedisError as exc:
            raise ValidationError(f"Invite token store unavailable: {exc}", error_code="STAFF_INVITE_STORE_UNAVAILABLE")
        finally:
            try:
                redis_client.close()
            except Exception:
                pass

        if not payload_json:
            raise ForbiddenError(
                "Invite token is invalid, expired, or already used", error_code="STAFF_INVALID_INVITE_TOKEN"
            )

        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            raise ValidationError("Invite token payload is malformed", error_code="STAFF_INVITE_PAYLOAD_MALFORMED")

        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def authenticate_and_link_staff(telegram_id: str, invite_token: Optional[str] = None) -> Dict[str, Any]:
        """
        Authenticate a staff member by pre-bound Telegram ID or one-time invite token.
        Issues a JWT token for subsequent API calls.

        The account's users row is locked FOR NO KEY UPDATE and read again before anything is decided on it: this
        writes `staff_roles` back, so a login racing a removal or a promotion must see what that committed.

        Args:
            telegram_id: Telegram user ID to link
            invite_token: Optional one-time invite token for first-time Telegram binding

        Returns:
            Dict with user info and access token

        Raises:
            ValidationError: If payload is invalid
            ForbiddenError: If Telegram account is not pre-approved and no valid invite token provided
            ConflictError: If telegram_id is linked to a different staff account
        """
        if not telegram_id:
            raise ValidationError("telegram_id is required", error_code="STAFF_TELEGRAM_ID_REQUIRED")

        telegram_id = str(telegram_id)
        auth_method = "prebound"

        # Path A: Telegram ID already pre-linked by admin.
        user = User.query.filter_by(telegram_id=telegram_id).first()
        if user:
            user = db.session.get(User, user.id, with_for_update={"key_share": True}, populate_existing=True)
            # Disconnected while this login waited: a promotion to admin, or an unlink.
            if user is None or user.telegram_id != telegram_id:
                raise ForbiddenError(
                    "This Telegram account is not approved for staff bot access",
                    error_code="STAFF_TELEGRAM_NOT_APPROVED",
                )

        # Path B: First-time binding using one-time invite token.
        else:
            if not invite_token:
                raise ForbiddenError(
                    "This Telegram account is not approved for staff bot access",
                    error_code="STAFF_TELEGRAM_NOT_APPROVED",
                )

            auth_method = "invite_token"
            payload = StaffService._consume_invite_payload(invite_token)
            invited_user_id = payload.get("user_id")

            if not invited_user_id:
                raise ValidationError(
                    "Invite token payload must include user_id", error_code="STAFF_INVITE_PAYLOAD_USER_ID_REQUIRED"
                )

            # Before `telegram_id` is set below: the fresh read would discard it.
            user = db.session.get(User, invited_user_id, with_for_update={"key_share": True}, populate_existing=True)
            if not user:
                raise NotFoundError("Staff account from invite token was not found", error_code="STAFF_USER_NOT_FOUND")
            # Asked again here: the account may have become an admin's after a manager made the link.
            if user.is_admin and is_not_an_admin(payload.get("issued_by")):
                raise ForbiddenError("Invite token is no longer valid", error_code="STAFF_INVALID_INVITE_TOKEN")

            existing = User.query.filter(
                User.telegram_id == telegram_id,
                User.id != user.id,
            ).first()
            if existing:
                raise ConflictError(
                    "This Telegram account is already linked to another user",
                    error_code="STAFF_TELEGRAM_ALREADY_LINKED",
                )

            user.telegram_id = telegram_id

        staff_roles_list = StaffService._extract_staff_roles(user)
        if not staff_roles_list:
            raise ForbiddenError("User does not have a staff role", error_code="STAFF_NO_ROLE")

        # Block staff-bot access for staff an admin has deactivated.
        StaffService.assert_staff_active(user)

        # Keep normalized staff_roles persisted so staff bot can use it as role source.
        if user.staff_roles != staff_roles_list:
            user.staff_roles = staff_roles_list

        now = datetime.now(timezone.utc)
        user.last_login = now

        # Generate JWT token
        from business_app.services.token_service import TokenService

        token_service = TokenService()
        tokens = token_service.generate_tokens(user, additional_claims={"staff_roles": staff_roles_list})
        db.session.commit()

        # Log the authentication
        StaffService._log_activity(
            user_id=user.id,
            action=STAFF_ACTIONS["STAFF_LOGIN"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"telegram_id": telegram_id, "auth_method": auth_method},
        )

        current_app.logger.info(
            "Staff user %s authenticated via %s flow (telegram_id=%s)",
            user.id,
            auth_method,
            telegram_id,
        )

        role_value = user.role.value if hasattr(user.role, "value") else user.role
        delivery_person = DeliveryPerson.query.filter_by(user_id=user.id).first()

        from business_app.models.sales import SalesAgentProfile

        sales_agent_profile = SalesAgentProfile.query.filter_by(user_id=user.id).first()

        return {
            "user": {
                "id": user.id,
                "phone": user.phone,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "full_name": user.full_name,
                "role": role_value,
                "staff_roles": staff_roles_list,
                "preferred_language": user.preferred_language,
                "delivery_person_id": delivery_person.id if delivery_person else None,
                "sales_agent_profile_id": sales_agent_profile.id if sales_agent_profile else None,
            },
            "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token"),
            "expires_in": tokens.get("expires_in", 3600),
        }

    @staticmethod
    def pool_order_gate():
        """The pool's order gate as a bare SQL clause: the order in `POOL_ORDER_STATUSES`. Every mode of
        `get_delivery_pool` applies it, through `pool_filters` or alone; the caller has `orders` in FROM."""
        return Order.status.in_(StaffService.POOL_ORDER_STATUSES)

    @staticmethod
    def pool_filters():
        """The drivers' pool as a bare SQL clause: the order gate (`pool_order_gate`), a delivery with no driver, in
        `CLAIMABLE_DELIVERY_STATUSES`. The default branch of `get_delivery_pool`, and the ETA engine's pool demand.

        The caller must already have `orders` AND `deliveries` in FROM through an explicit join, as
        `get_delivery_pool` has. The `delivery_id`/`order_id` lookups of `get_delivery_pool` keep the order gate alone.
        """
        return and_(
            StaffService.pool_order_gate(),
            Delivery.delivery_person_id.is_(None),
            Delivery.status.in_(StaffService.CLAIMABLE_DELIVERY_STATUSES),
        )

    @staticmethod
    def pool_order_by():
        """The order drivers see the pool in. Deadline first: an order with an explicit "until HH:MM" is a promise with
        a clock on it, so it outranks the open-ended ones regardless of age. NULLS LAST keeps anytime/after orders (no
        end time) behind the deadlines; created_at then preserves the old FIFO among equals, and the delivery id makes
        an exact tie stable, for the driver and for the ETA engine that ranks the pool the same way (R18).

        The same columns as `pool_filters`: `orders` and `deliveries` are joined by the caller.
        """
        return (
            Order.delivery_window_end.asc().nullslast(),
            Order.created_at.asc(),
            Delivery.id.asc(),
        )

    @staticmethod
    def get_delivery_pool(filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Get deliveries available for pickup in staff order pool.

        Default behavior returns unassigned deliveries whose orders are in
        confirmed/preparing statuses.

        Optional `order_id` filter can fetch a single pool item by order id.
        This mode may include assigned deliveries so stale order cards can still
        show current assignee/status to operators.

        Args:
            filters: Optional dict with 'page', 'per_page', 'order_id', 'delivery_id',
                'include_assigned' keys

        Returns:
            Dict with Delivery items and pagination info
        """
        filters = filters or {}
        page = filters.get("page", 1)
        per_page = filters.get("per_page", 20)
        order_id = filters.get("order_id")
        delivery_id = filters.get("delivery_id")
        include_assigned = bool(filters.get("include_assigned", False))

        query = Delivery.query.join(Order, Delivery.order_id == Order.id).options(
            joinedload(Delivery.order).joinedload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Delivery.order).joinedload(Order.delivery_address),
            joinedload(Delivery.order).joinedload(Order.user),
            joinedload(Delivery.order).joinedload(Order.payment),
            joinedload(Delivery.delivery_person),
        )

        if delivery_id is not None:
            query = query.filter(StaffService.pool_order_gate(), Delivery.id == delivery_id)
            if not include_assigned:
                query = query.filter(Delivery.delivery_person_id.is_(None))
        elif order_id is not None:
            query = query.filter(StaffService.pool_order_gate(), Order.id == order_id)
            if not include_assigned:
                query = query.filter(Delivery.delivery_person_id.is_(None))
        else:
            query = query.filter(StaffService.pool_filters())

        query = query.order_by(*StaffService.pool_order_by())

        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        return {
            "items": pagination.items,
            "pagination": {
                "page": pagination.page,
                "per_page": pagination.per_page,
                "total": pagination.total,
                "pages": pagination.pages,
            },
        }

    @staticmethod
    def accept_order(delivery_id: int, delivery_person_id: int) -> Delivery:
        """
        Accept a delivery assignment using row-level locking to prevent race conditions.

        Args:
            delivery_id: ID of the delivery to accept
            delivery_person_id: ID of the delivery person accepting

        Returns:
            Updated Delivery object

        Raises:
            NotFoundError: If delivery not found
            ValidationError: If delivery already assigned or person at max capacity
        """
        from business_app.services.delivery_assignment_service import DeliveryAssignmentService
        from shared.enums import AssignmentSource

        result = DeliveryAssignmentService.assign_driver(
            delivery_id,
            driver_user_id=delivery_person_id,
            actor_id=delivery_person_id,
            source=AssignmentSource.BOT_SELF_ACCEPT,
            note="Accepted via staff bot",
            require_session=True,
        )
        delivery = result.delivery
        history_id = result.history_id

        # Post-commit side-effects specific to bot self-accept.
        if result.changed and history_id is not None:
            try:
                from business_app.tasks.notification_tasks import send_delivery_update_task

                send_delivery_update_task.delay(history_id)
            except Exception as notify_exc:
                current_app.logger.warning(
                    "Failed to enqueue assigned-delivery notification for delivery %s: %s",
                    delivery.id,
                    notify_exc,
                )
            StaffService._log_activity(
                user_id=delivery_person_id,
                action=STAFF_ACTIONS["DELIVERY_ACCEPTED"],
                entity_type="delivery",
                entity_id=delivery.id,
                metadata_={"order_id": delivery.order_id},
            )
            # His route card redraws with the stop, silently, as on every other assign path: the
            # re-plan `assign_driver` queued pushes nothing while he has never shared a location.
            from business_app.services.route_edit_service import RouteEditService

            RouteEditService.refresh_route_card(delivery_person_id)
        current_app.logger.info(f"Delivery {delivery_id} accepted by delivery person {delivery_person_id}")
        return delivery

    @staticmethod
    def return_delivery_to_pool(
        delivery_id: int,
        actor_id: int,
        *,
        reason: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Delivery:
        """Return a delivery a driver holds to the unassigned pool.

        The dispatch map's "Return to pool". A failed delivery is refused (F2):
        it is re-dated through ``OrderScheduleService.reschedule`` (the admin
        Reschedule, or the operator's redispatch_failed_delivery), never pooled.
        The work itself is ``pool_held_delivery``; this wrapper adds the lock
        and the commit.

        Refuses with 409 (``ConflictError``):
        - ``STAFF_DELIVERY_NOT_POOLABLE`` unless the delivery is in
          ``POOL_RETURNABLE_DELIVERY_STATUSES``;
        - ``STAFF_ORDER_NOT_ACTIVE`` when the order already left the active
          lifecycle.

        Raises:
            NotFoundError: If delivery not found.
            ConflictError: STAFF_DELIVERY_NOT_POOLABLE / STAFF_ORDER_NOT_ACTIVE.
        """
        # `populate_existing` is load-bearing. `RouteEditService.return_stop_to_pool`
        # has already loaded this delivery unlocked, and `with_for_update` alone
        # would hand that instance back with its pre-lock status (see
        # `OrderScheduleService.ensure_delivery_if_due`). The refusals below
        # must judge the row as it is now.
        delivery = db.session.get(Delivery, delivery_id, with_for_update=True, populate_existing=True)
        if not delivery:
            raise NotFoundError("Delivery not found", error_code="STAFF_DELIVERY_NOT_FOUND")

        old_status, old_driver_id = StaffService.pool_held_delivery(delivery, actor_id, reason=reason, notes=notes)
        db.session.commit()

        current_app.logger.info(
            f"Delivery {delivery_id} returned to pool by user {actor_id} "
            f"(was {old_status.value if old_status else None}, driver {old_driver_id})"
        )

        return delivery

    @staticmethod
    def pool_held_delivery(
        delivery: Delivery,
        actor_id: int,
        *,
        reason: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Tuple[DeliveryStatus, Optional[int]]:
        """The non-committing core of ``return_delivery_to_pool``: its two refusals, the pull-back and an unpaid online
        order's fresh payment window (``PaymentService.reopen_click_payment_window``, as the reschedule opens one).

        The caller must hold the delivery's row lock, read with ``populate_existing``, and owns the commit. The
        pull-back also takes the driver's DeliveryPerson row and his route row, and may write the order: a caller that
        must not wait holds those too. The driver's re-plan it queues is published after that commit, and dropped on a
        rollback.

        Returns ``(old_status, old_driver_user_id)``.

        Raises:
            ConflictError: STAFF_DELIVERY_NOT_POOLABLE / STAFF_ORDER_NOT_ACTIVE.
        """
        if delivery.status not in StaffService.POOL_RETURNABLE_DELIVERY_STATUSES:
            if delivery.status == DeliveryStatus.FAILED:
                # The dispatch map toasts this sentence, so it names the way out.
                message = (
                    f"Delivery {delivery.id} failed, so it cannot go back to the pool. "
                    "Reschedule the order to a new date instead."
                )
            else:
                message = (
                    f"Delivery {delivery.id} is {delivery.status.value}; only a stop a driver holds "
                    "can be returned to the pool."
                )
            raise ConflictError(message, error_code="STAFF_DELIVERY_NOT_POOLABLE")

        # The order and its delivery are not kept in lockstep: an order can
        # leave the active lifecycle while its delivery still reads as held by
        # a driver (the Orders-page "Returned" does not pull the delivery back).
        # Refuse to pool a delivery whose order already left the active
        # lifecycle instead of forcing it back to CONFIRMED underneath that
        # order.
        if delivery.order is not None and delivery.order.status not in ACTIVE_ORDER_STATUSES:
            raise ConflictError(
                f"Order {delivery.order.order_number} is {delivery.order.status.value}; "
                "only an active order's delivery can be returned to the pool.",
                error_code="STAFF_ORDER_NOT_ACTIVE",
            )

        pulled_back_from = StaffService._pull_back_delivery(
            delivery,
            actor_id,
            target_status=DeliveryStatus.SCHEDULED,
            reason=reason,
            notes=notes or "Returned to delivery pool for re-dispatch",
        )
        if delivery.order is not None:
            # Back in the pool, an unpaid online order gets a fresh payment window from now (owner ruling 2026-11-02):
            # no deadline bound it while the driver held it, and the one it had has passed.
            from business_app.services.payment_service import PaymentService

            PaymentService.reopen_click_payment_window(delivery.order)
        db.session.flush()
        return pulled_back_from

    @staticmethod
    def _pull_back_delivery(
        delivery: Delivery,
        actor_id: int,
        *,
        target_status: DeliveryStatus,
        reason: Optional[str] = None,
        notes: Optional[str] = None,
        restore_order: bool = True,
    ) -> Tuple[DeliveryStatus, Optional[int]]:
        """Take a delivery off its driver and park it driverless. Never commits.

        The one body behind "return to pool" (target SCHEDULED) and the admin
        reschedule (target SCHEDULED, or RESCHEDULED while its new day has not
        started). The caller must already hold the row lock, read with
        ``populate_existing``, and owns the commit. That way the pull-back and
        whatever the caller writes beside it (the reschedule's new dates) land
        or roll back together.

        - Clears the driver and the stale failure reason (``delivery_attempts``
          is kept as the running counter), then asserts the driverless invariant.
        - With ``restore_order`` (the default), moves the order back to
          CONFIRMED when it is not CONFIRMED/PREPARING, with NO free-text note.
          The customer bot prints order-history notes on its Track screen, so
          the note and the reason live on DeliveryStatusHistory and in the
          caller's audit event instead. The reschedule passes
          ``restore_order=False`` unless the order is OUT_FOR_DELIVERY: a
          reschedule never confirms an order (R23), because a PENDING order
          would go through ``update_order_status`` and its CONFIRMED side
          effects. With ``restore_order=False`` the order is not touched.
        - Records DeliveryStatusHistory only when the status really changes:
          re-dating a row that is already RESCHEDULED is not a transition.
        - Unbinds the order from the old bottle session, resyncs the old
          driver's counters and takes the stop off their planned route.
        - Leaves ``scheduled_date`` and the ETA alone; restamping them is the
          caller's job (``DeliveryService.stamp_schedule``).

        Returns ``(old_status, old_driver_user_id)``.
        """
        if target_status not in (DeliveryStatus.SCHEDULED, DeliveryStatus.RESCHEDULED):
            raise ValueError(f"_pull_back_delivery cannot park a delivery in {target_status}")

        now = datetime.now(timezone.utc)
        old_status = delivery.status
        old_driver_id = delivery.delivery_person_id

        delivery.delivery_person_id = None
        delivery.status = target_status
        # Clear the stale failure reason so the next driver doesn't inherit it;
        # delivery_attempts is intentionally preserved as the running counter.
        delivery.failed_delivery_reason = None
        delivery.updated_at = now

        # Enforce the driverless invariant on the row we just produced.
        assert_unassigned_for_pool_status(delivery, target_status)

        # The pool only lists deliveries whose order is CONFIRMED/PREPARING; an
        # out-for-delivery order would keep the delivery hidden once released.
        # The caller decides whether the order may move at all (R23).
        order = delivery.order
        if restore_order and order is not None and order.status not in StaffService.POOL_ORDER_STATUSES:
            StaffService._restore_order_to_pool_eligible(order, actor_id, notes=None)

        if old_status != target_status:
            db.session.add(
                DeliveryStatusHistory(
                    delivery_id=delivery.id,
                    old_status=old_status,
                    new_status=target_status,
                    changed_by=actor_id,
                    changed_at=now,
                    notes=notes,
                    reason=reason,
                )
            )

        # The delivery no longer has a driver, so its order must not keep a stale
        # bottle-session binding — otherwise the next driver to accept it hits a
        # cross-session ConflictError in bind_order_to_session. The order rebinds
        # when it is re-accepted/re-assigned.
        if order is not None:
            from business_app.services.bottle_tracking_service import BottleTrackingService

            BottleTrackingService().unbind_order(order.id)

        # The previous driver lost a delivery — refresh their cached workload,
        # and take the stop off their planned sequence. Without the second half
        # the delivery was simultaneously offered in the unassigned pool (which
        # reads live ownership) and numbered as a stop on that driver's route
        # (which read `optimized_order`), so assigning it from the pool looked
        # like a duplicate rather than a move. Same transaction as the rest of
        # the pull-back, and the same SSOT `DeliveryAssignmentService` uses.
        if old_driver_id:
            from business_app.services.route_optimization_service import (
                PULLED_BACK_TRIGGER,
                RouteOptimizationService,
            )

            StaffService.sync_active_delivery_counters([old_driver_id])
            # Re-planned only when the stop was still on his live route. A Failed
            # stop already left it at the Failed tap, which re-planned then, and
            # its redispatch must not touch that driver (R16).
            RouteOptimizationService.drop_from_route(
                old_driver_id,
                delivery.id,
                replan=PULLED_BACK_TRIGGER if old_status in StaffService.ACTIVE_DELIVERY_STATUSES else None,
            )

        return old_status, old_driver_id

    @staticmethod
    def _restore_order_to_pool_eligible(order: Order, actor_id: int, *, notes: Optional[str]) -> None:
        """Move ``order`` back to CONFIRMED so its pulled-back delivery is pool-eligible.

        Routes through the ``OrderService.update_order_status`` SSOT whenever
        CONFIRMED is a transition-table-legal move from the order's current
        status (e.g. PENDING -> CONFIRMED). OUT_FOR_DELIVERY -> CONFIRMED is
        not part of that forward-only table — the same reason
        ``AdminDeliveryService._apply_status_update`` writes RETURNED directly
        for its own out-of-band admin transition — so that case still writes
        the field directly, but always pairs it with an explicit
        ``OrderStatusHistory`` row so the move is never invisible to the audit
        trail the way the bug this replaces was.

        ``notes`` is written VERBATIM on both branches, and ``None`` means no
        note. The customer bot prints every order-history note on its Track
        screen (telegram_bot/handlers/orders.py), so the old default ("Returned
        to pool for re-dispatch") reached customers in English. Staff wording
        belongs on DeliveryStatusHistory.
        """
        from shared.status_transitions import is_valid_order_transition

        old_status = order.status

        if is_valid_order_transition(old_status, OrderStatus.CONFIRMED):
            from business_app.services.order_service import OrderService

            OrderService().update_order_status(
                order.id,
                OrderStatus.CONFIRMED,
                actor_id,
                notes=notes,
                commit=False,
            )
            return

        now = datetime.now(timezone.utc)
        order.status = OrderStatus.CONFIRMED
        order.updated_at = now
        db.session.add(
            OrderStatusHistory(
                order_id=order.id,
                old_status=old_status,
                new_status=OrderStatus.CONFIRMED,
                changed_by=actor_id,
                changed_at=now,
                notes=notes,
            )
        )

    @staticmethod
    def redispatch_block_code(delivery: Delivery) -> Optional[str]:
        """Why ``delivery`` cannot be re-dispatched now, or None if it can.

        The ONE statement of the re-dispatch rule (R18): its order awaits a new
        date (`OrderScheduleService.awaiting_new_date`, F1 of
        docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md)
        and its address is inside the delivery zone (`address_in_delivery_zone`, owner
        2026-12-14 decision 5: a re-dispatch is a reschedule, refused until the order's
        address is changed). A refusal keeps its code: a row that is not FAILED names
        the delivery, a FAILED row awaiting a new date at an address the zone refuses gets
        ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE (asked inside the awaiting-new-date answer,
        which would otherwise accept it), and a FAILED row whose order left the active
        lifecycle gets `reschedule_block_code`'s answer (ORDER_NOT_RESCHEDULABLE: the
        order's own status is the reason an admin can act on, as `reschedule_block_code`
        orders it).

        `get_failed_deliveries` lists by the awaiting-new-date SQL twin, which cannot test
        the polygon: it is None-iff-listed for in-zone rows only. Out-of-zone rows stay
        listed and every card publishes this code (`failed_delivery_card`), so the bot,
        the one-row read (`get_failed_delivery`), `redispatch_failed_delivery` and the
        admin Delivery page's `can_redispatch` give one answer. `reschedule` re-checks
        everything on the locked row.
        """
        if delivery.status != DeliveryStatus.FAILED:
            return "STAFF_DELIVERY_NOT_REDISPATCHABLE"
        from business_app.services.order_schedule_service import OrderScheduleService

        order = delivery.order
        if OrderScheduleService.awaiting_new_date(order):
            return None if address_in_delivery_zone(order.delivery_address) else ORDER_ADDRESS_OUTSIDE_ZONE_CODE
        return OrderScheduleService.reschedule_block_code(order)

    @staticmethod
    def get_failed_delivery(delivery_id: int) -> Delivery:
        """The delivery ``delivery_id``, while it still awaits a new date (F12).

        The operator's one-row read (``GET /staff/delivery/failed/<id>``) and the first
        step of ``redispatch_failed_delivery``. The bot therefore draws a date step only
        for a delivery the re-dispatch would still take, and the read refuses with the
        same code the re-dispatch would. Read unlocked: ``reschedule`` re-checks on the
        row it locks.

        Raises:
            NotFoundError: STAFF_DELIVERY_NOT_FOUND.
            ValidationError: ``redispatch_block_code``'s code. STAFF_DELIVERY_NOT_REDISPATCHABLE
                means the delivery is no longer FAILED (a colleague re-dated it first).
                ORDER_NOT_RESCHEDULABLE means its order left the active lifecycle.
                ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE means its address is outside the
                delivery zone (change the order's address first).
        """
        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            raise NotFoundError("Delivery not found", error_code="STAFF_DELIVERY_NOT_FOUND")
        block_code = StaffService.redispatch_block_code(delivery)
        if block_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE:
            from business_app.services.order_schedule_service import reschedule_outside_zone_error

            raise reschedule_outside_zone_error()
        if block_code == "STAFF_DELIVERY_NOT_REDISPATCHABLE":
            raise ValidationError(
                f"Only failed deliveries can be re-dispatched (current status: {delivery.status.value})",
                error_code=block_code,
            )
        if block_code is not None:
            raise ValidationError(
                f"Order {delivery.order.order_number} is {delivery.order.status.value}; "
                "its delivery can no longer be re-dispatched.",
                error_code=block_code,
            )
        return delivery

    @staticmethod
    def redispatch_failed_delivery(
        delivery_id: int,
        actor_id: int,
        *,
        reason: Optional[str] = None,
        delivery_date: Optional[date] = None,
    ) -> Tuple[Delivery, "RescheduleResult"]:
        """Re-date a FAILED delivery: reschedule its order to ``delivery_date`` (R18, F12).

        ``delivery_date`` is the day the operator tapped. None means local today, which
        is all a bot from before the date step sends.

        This is the operator staff-bot flow's entry point. The admin Delivery page re-dates
        the same rows through the Orders page's Reschedule modal (F13). It is a reschedule
        with the customer's window unchanged, so a re-dispatch and an admin Reschedule are
        one code path
        (``OrderScheduleService.reschedule``). They cannot disagree on the unassign,
        history, bottle unbind, route and counter cleanup, the order's date, the date
        rule, or who is told. The date is judged there, on the locked order (F10). The
        bot draws its buttons from the bounds ``get_failed_delivery`` publishes. A card
        drawn before local midnight and tapped after it therefore carries a date that is
        in the past by then, and is refused with ORDER_RESCHEDULE_DATE_IN_PAST.

        ``get_failed_delivery`` (`redispatch_block_code`: FAILED, on an order that still
        awaits a new date) is a FAST PATH only, read unlocked so the common mistake is
        refused without taking a lock. ``expected_delivery_status`` makes ``reschedule``
        re-check FAILED on the row it has locked, and that check is the one that counts.

        The landing follows R5:
        - A later day, or today before its release, lands ``rescheduled`` until that
          day's first shift starts (``redispatch_release_at`` says when).
        - Today after its release lands ``scheduled``, offered to drivers at once.
        - A still-PENDING order's row is held until the order is confirmed. That has no
          instant to quote, so ``redispatch_release_at`` is None for it.

        The window is passed through as it is. It is the customer's own preference, not
        new input, and ``reschedule`` judges a window only when the caller changes it
        (F10), so a morning window that has already ended does not block a re-dispatch
        to today.

        Returns ``(delivery, result)``: the re-dated row, and the ``RescheduleResult``
        whose customer-notice decision was made under the locks. The operator's reply is
        built from ``result``. See ``RescheduleResult`` for why nobody may recompute it.

        Raises:
            NotFoundError: If the delivery is not found.
            ValidationError: STAFF_DELIVERY_NOT_REDISPATCHABLE (not FAILED, here or
                under the lock), ORDER_NOT_RESCHEDULABLE (the order left the active
                lifecycle, here or under the lock), ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE
                (the order's address is outside the delivery zone), a date ``reschedule`` refuses
                (ORDER_RESCHEDULE_DATE_IN_PAST, ORDER_RESCHEDULE_BEYOND_HORIZON,
                ORDER_RESCHEDULE_PAST_CONTRACT_END), or any other ``reschedule`` refusal.
        """
        # Fast path on an unlocked read; `reschedule` re-checks under the lock.
        delivery = StaffService.get_failed_delivery(delivery_id)

        from business_app.services.order_schedule_service import OrderScheduleService
        from business_app.utils import delivery_window

        order = delivery.order
        result = OrderScheduleService.reschedule(
            order.id,
            delivery_date=delivery_date if delivery_date is not None else delivery_window.local_now().date(),
            window_start=order.delivery_window_start,
            window_end=order.delivery_window_end,
            actor_user_id=actor_id,
            reason=reason,
            expected_delivery_status=DeliveryStatus.FAILED,
        )
        return result.order.delivery, result

    @staticmethod
    def redispatch_release_at(delivery: Delivery) -> Optional[datetime]:
        """When drivers will see a re-dispatched delivery, or None if there is no such instant (R25).

        A re-dispatch made before today's first shift lands ``rescheduled`` and is held
        until that shift starts (R5/R18). The operator re-dispatch endpoint publishes
        this instant, so the operator is told when instead of "a driver can now re-claim
        it". It asks ``OrderScheduleService.published_release_at``, the answer
        ``order_schedule_fields`` publishes as ``release_at``, so a row held only
        because its order is still PENDING (R23 corollary) quotes no instant that
        has already passed.
        """
        from business_app.services.order_schedule_service import OrderScheduleService

        return OrderScheduleService.published_release_at(delivery.order)

    @staticmethod
    def _awaiting_new_date_deliveries():
        """Deliveries whose order awaits a new date, joined the way the SQL twin requires.

        `awaiting_new_date_filter` is the SQL form of `redispatch_block_code(delivery)
        is None` for an order whose address the delivery zone accepts, so the operator list
        and its count offer exactly those rows. It cannot test the polygon: a FAILED row at
        an address the zone refuses is still listed (it still awaits a new date, and an
        admin must act on it), and each card carries `redispatch_block_code` (the zone code,
        `failed_delivery_card`), so the bot draws it with the reason and no date button.
        Pinned by tests/unit/test_awaiting_new_date_predicate.py.
        """
        from business_app.services.order_schedule_service import OrderScheduleService

        return Delivery.query.join(Order, Delivery.order_id == Order.id).filter(
            OrderScheduleService.awaiting_new_date_filter()
        )

    @staticmethod
    def get_failed_deliveries(limit: int = 25) -> List[Delivery]:
        """List recent deliveries awaiting a new date (operator re-dispatch), newest first.

        Excludes deliveries whose order already left the active lifecycle
        (cancelled / delivered / returned) independently of the delivery — a
        FAILED delivery can outlive its order by months, and such a row must
        never surface as a redispatch candidate (the re-dispatch itself refuses
        it with ORDER_NOT_RESCHEDULABLE, see OrderScheduleService.reschedule).

        The driver comes with the page: the failed branch keeps
        `delivery_person_id`, so it names who attempted the door on every card."""
        return (
            StaffService._awaiting_new_date_deliveries()
            .options(
                joinedload(Delivery.delivery_person),
                joinedload(Delivery.order).joinedload(Order.order_items).joinedload(OrderItem.product),
                joinedload(Delivery.order).joinedload(Order.delivery_address),
                joinedload(Delivery.order).joinedload(Order.user),
            )
            .order_by(Delivery.updated_at.desc())
            .limit(limit)
            .all()
        )

    @staticmethod
    def count_failed_deliveries() -> int:
        """How many deliveries await a new date: the whole set `get_failed_deliveries` pages.

        The operator list says "showing 15 of N" (F9). N is this, never the length
        of the capped page.
        """
        return StaffService._awaiting_new_date_deliveries().count()

    @staticmethod
    def failed_delivery_card(delivery: Delivery) -> Dict[str, Any]:
        """Who and where, for a failed delivery: the fields every staff card of it shows.

        The operator's failed list (`api/staff.py::_failed_delivery_row`) and the
        delivery-failed alert (`staff_tasks.notify_delivery_failed`) both start from this,
        so the alert and the list card never name different people.
        - `driver_name` is the delivery's own driver: the failed branch keeps
          `delivery_person_id`. It is never whoever marked the failure, who is an admin
          when the Delivery page did it. `""` when the row has no driver.
        - `customer_name` is `User.full_name`, so a customer with one name on file reads
          as that name, not "None".
        - `redispatch_block_code` is `redispatch_block_code(delivery)`, the backend's answer
          to "may this row be re-dispatched now". The operator list cannot filter out a row
          whose address the delivery zone refuses (the SQL twin cannot test the polygon), so
          the bot draws such a card with the reason and no date button from this field.

        A delivery always has its order (`deliveries.order_id` is NOT NULL).
        """
        order = delivery.order
        customer = order.user
        driver = delivery.delivery_person
        return {
            "delivery_id": delivery.id,
            "order_id": order.id,
            "order_number": order.order_number,
            "customer_name": customer.full_name if customer else "",
            "customer_phone": customer.phone if customer else "",
            "address": get_address_line(order.delivery_address),
            "driver_name": driver.full_name if driver else "",
            "redispatch_block_code": StaffService.redispatch_block_code(delivery),
        }

    @staticmethod
    def update_delivery_status(
        delivery_id: int,
        new_status: str,
        staff_user_id: int,
        metadata: Optional[Dict[str, Any]] = None,
        *,
        acting_driver_id: Optional[int] = None,
        expected_address_id: Optional[int] = None,
        enforce_bottle_capacity: bool = True,
        actor_role: Optional[str] = None,
        override_missing_units: bool = False,
    ) -> Delivery:
        """
        Update delivery status with transition validation and order status sync.

        Args:
            delivery_id: ID of the delivery
            new_status: New status string (e.g. 'picked_up', 'in_transit', 'delivered', 'failed')
            staff_user_id: ID of the staff user making the update
            metadata: Optional metadata (e.g. fail_reason, cash_collected, notes)
            acting_driver_id: The driver's users.id when the driver endpoint
                (``PUT /staff/delivery/<id>/status``) is the caller. The delivery
                must be assigned to exactly that user, or nothing is written
                (R20). The admin Delivery page calls this method too and passes
                nothing, because an admin may move any driver's delivery.
            expected_address_id: The order's ``delivery_address_id`` the driver's
                screen was drawn with (R10 of the admin-order-address-change spec).
                Checked only on the driver endpoint and only for
                ``ADDRESS_BOUND_DELIVERY_STATUSES``. None (an older bot build, or a
                flow the driver left) is not checked.
            enforce_bottle_capacity: False on the admin Delivery page (spec A9):
                the move skips the free-full-bottle count, but the driver must
                still be on a bottle trip. The driver's own taps keep the count.
            actor_role: The admin Delivery page's role claim, passed on to
                ``OrderService.update_order_status`` (a Delivered refused for
                accessories publishes ``can_override`` from it). The driver's own
                route passes None.
            override_missing_units: The admin Delivery page's "Mark delivered anyway" (see
                ``OrderService.update_order_status``). The driver's own route and the bot never set it.

        Returns:
            Updated Delivery object

        Raises:
            NotFoundError: If delivery not found
            ConflictError: STAFF_DELIVERY_NOT_OWNED, when ``acting_driver_id`` is not
                the delivery's current driver; STAFF_DELIVERY_ADDRESS_CHANGED (R10),
                when ``expected_address_id`` is no longer the order's address
            ValidationError: If status transition is invalid
        """
        metadata = metadata or {}
        # Locked and re-read, whoever calls. A reschedule, reassign or return to
        # the pool can commit between the driver drawing this card and tapping
        # it. Each of them locks the Delivery first and moves
        # `delivery_person_id`. Without the lock, a "Failed" tap that is in
        # flight as a reschedule commits would write FAILED over the driverless
        # row. A customer's own cancel (`OrderService.cancel_order_as_customer`,
        # allowed until pickup since 2026-10-21) also locks the Delivery first, so
        # a pickup and a cancel queue on this row and each decides on what the
        # other committed. The admin Delivery page already holds this lock from its
        # own entry read; taking it again in the same transaction is a no-op. Without
        # `populate_existing`, the lock would be taken on a row whose
        # already-loaded values are never refreshed (see
        # OrderScheduleService.ensure_delivery_if_due).
        delivery = Delivery.query.filter_by(id=delivery_id).with_for_update().populate_existing().one_or_none()
        if not delivery:
            raise NotFoundError("Delivery not found", error_code="STAFF_DELIVERY_NOT_FOUND")

        # users.id against users.id. `delivery_person_id` references users.id,
        # and so does the JWT identity. A DeliveryPerson.id is a different id
        # space that only coincides by accident.
        if acting_driver_id is not None and delivery.delivery_person_id != acting_driver_id:
            raise ConflictError(
                "This order is no longer assigned to you",
                error_code="STAFF_DELIVERY_NOT_OWNED",
            )

        # R10: the tap answers for the address its screen was drawn with. A column
        # read sees the committed FK, not the session's loaded order. The admin
        # address change takes this delivery lock first (`lock_delivery_then_order`),
        # so the two serialise.
        if (
            acting_driver_id is not None
            and expected_address_id is not None
            and new_status in ADDRESS_BOUND_DELIVERY_STATUSES
        ):
            current_address_id = (
                db.session.query(Order.delivery_address_id).filter(Order.id == delivery.order_id).scalar()
            )
            if current_address_id != expected_address_id:
                raise ConflictError(
                    "The address of this order changed",
                    error_code="STAFF_DELIVERY_ADDRESS_CHANGED",
                )

        # A Delivered's entry and product rows, right after the Delivery lock (spec 2026-11-18 §6.20): the Order row,
        # its lines re-read, then the product rows (`OrderService.lock_for_delivered`). Before the progress guard, the
        # DeliveryPerson write, `_capture_arrival_position` and the settlement batch below, so this path never takes a
        # product row after a DeliveryPerson or Payment row: an edit of this customer's order holds the Order and the
        # product rows and then writes a payment of her settlement batch, and a trip open on a van locks the accessory
        # rows and then the DeliveryPerson rows. Every check below reads the order as committed under these locks.
        if new_status == "delivered" and delivery.order_id is not None:
            from business_app.services.order_service import OrderService

            OrderService.lock_for_delivered(delivery.order_id)

        cash_collection_service = None
        pre_cod_restricted = None
        is_cash_order = bool(delivery.order and delivery.order.payment_method == PaymentMethod.CASH)

        # Detect unsettled electronic orders: driver may collect cash at the door
        # even when the customer's online payment never completed.
        # _OFFLINE_SETTLEABLE_STATUSES is the canonical set; reuse it (DRY).
        from business_app.services.cash_collection_service import CashCollectionService as _CCS

        order = delivery.order
        order_payment = order.payment if order else None
        # THE shared predicate (CashCollectionService.is_offline_settleable_electronic): EITHER rail,
        # not just the order's. The gates below read the order's method while the allocator reads
        # the payment's; when they disagree the driver's cash would post as customer credit.
        is_unsettled_electronic = _CCS.is_offline_settleable_electronic(order)
        _raw_cash = metadata.get("cash_collected") if metadata else None
        try:
            driver_collected_cash = Decimal(str(_raw_cash)) > Decimal("0.00") if _raw_cash is not None else False
        except Exception:
            # Non-numeric / unparseable value → treat as "no cash" (safe coercion)
            driver_collected_cash = False
        settle_electronic_as_cash = new_status == "delivered" and is_unsettled_electronic and driver_collected_cash

        # THIRD SETTLEMENT SHAPE (plan 2026-08-08-open-receivable-ssot). A
        # successfully-settled electronic order whose total was edited upward at
        # the door owes the delta in cash. It is neither `is_cash_order` (the
        # rail is CLICK) nor `settle_electronic_as_cash` (the payment is
        # PARTIALLY_PAID, which is not in _OFFLINE_SETTLEABLE_STATUSES), so
        # before this arm existed the driver's cash was silently discarded and
        # the endpoint still returned 200 OK — prod order 961.
        #
        # No conversion happens here: the money is allocated onto the ELECTRONIC
        # payment so the card-paid portion keeps its fiscal record.
        # 🔴 THE RAIL CHECK IS LOAD-BEARING, not defensive tidiness.
        # `_validate_collection_context` permits a DELIVERY_COMPLETION against a
        # non-CASH order ONLY for `_ELECTRONIC_METHODS`. Without the same
        # restriction here, a BUSINESS_ACCOUNT (contract-billed) or
        # LOYALTY_POINTS order edited upward at the door would enter this arm,
        # hit that validator, raise, and the driver could not mark the delivery
        # delivered AT ALL — a hard field blocker, not a money bug. Contract
        # billing settles against the corporate contract, never as door cash.
        settle_receivable_in_place = bool(
            new_status == "delivered"
            and driver_collected_cash
            and not is_cash_order
            and not settle_electronic_as_cash
            and order is not None
            and order.payment_method in _CCS._ELECTRONIC_METHODS
            # `is_ledger_receivable`, not `has_open_receivable`: this must be the
            # SAME predicate `_validate_collection_context` applies downstream,
            # or this arm fires and post_collection then refuses — which would
            # block the driver from completing the delivery at all.
            and is_ledger_receivable(order_payment)
        )

        # This Delivered posts a cash collection in the acting user's name. One answer for everything that follows from
        # it: his row's lock, the settlement batch, the name the order's own steps get, and the post itself.
        posts_collection = new_status == "delivered" and (
            is_cash_order or settle_electronic_as_cash or settle_receivable_in_place
        )

        if posts_collection:
            from business_app.services.cash_collection_service import CashCollectionService

            cash_collection_service = CashCollectionService()
            if is_cash_order:
                # Pre-STATE only for true CASH orders; used for the debt-limit
                # breach notification below (which must not fire for
                # just-converted orders).
                #
                # `is_customer_cod_restricted`, NOT a raw debt count: the message
                # tells a customer their cash rail has closed, so it must ask the
                # exact question the engine answers — the cluster-wide cap, BOTH
                # its arms, and the admin/grocery exemptions. The old raw-count
                # form skipped the exemption check the other five cap sites
                # apply, so an exempt or grocery-store customer was told their
                # COD was restricted when it never was.
                pre_cod_restricted = cash_collection_service.is_customer_cod_restricted(delivery.order.user_id)

        old_status_value = delivery.status.value if hasattr(delivery.status, "value") else delivery.status

        # Validate transition against allowed transitions
        allowed = DELIVERY_STATUS_TRANSITIONS.get(old_status_value, [])
        if new_status not in allowed:
            raise ValidationError(
                f"Cannot transition from '{old_status_value}' to '{new_status}'. " f"Allowed transitions: {allowed}",
                # The staff bot treats a refused "delivered" as an already-
                # recorded replay ONLY when the delivery really is delivered;
                # a cancelled/failed one must be reported, not celebrated.
                details={"current_status": old_status_value, "requested_status": new_status},
                error_code="STAFF_INVALID_STATUS_TRANSITION",
            )

        # Validate failed delivery reason
        if new_status == "failed":
            fail_reason = metadata.get("fail_reason")
            if fail_reason and fail_reason not in FAILED_DELIVERY_REASONS:
                raise ValidationError(
                    f"Invalid failure reason. Must be one of: {FAILED_DELIVERY_REASONS}",
                    error_code="STAFF_INVALID_FAIL_REASON",
                )

        # Map string to enum
        new_status_enum = DeliveryStatus(new_status)
        old_status_enum = delivery.status

        # Bottle-session continuity guard. For any post-assignment transition
        # on an order that carries returnable bottles, the driver's effective
        # session must still match the session the order was bound to at
        # accept time, and Picked up / On the way must find enough free full
        # bottles on it (spec A6, A8). Strict mode raises; legacy mode logs a warning.
        # "failed" is deliberately excluded: a failed attempt delivers no
        # bottles (nothing to tally), so it needs no session continuity — and
        # the failed branch below releases the binding outright. Running the
        # guard on "failed" would only re-bind the order moments before we
        # unbind it (and could even block marking-failed under strict mode).
        if new_status in ("picked_up", "in_transit", "arrived", "delivered"):
            from business_app.services.bottle_tracking_service import BottleTrackingService

            BottleTrackingService().assert_driver_can_progress_delivery(
                delivery, to_status=new_status_enum, enforce_capacity=enforce_bottle_capacity
            )

        cod_debt_limit_breached = False

        try:
            # Update delivery status
            delivery.status = new_status_enum
            delivery.updated_at = datetime.now(timezone.utc)

            # Handle status-specific fields
            now = datetime.now(timezone.utc)
            if new_status == "picked_up":
                delivery.route_data = delivery.route_data or {}
                delivery.route_data["picked_up_at"] = now.isoformat()
            elif new_status == "in_transit":
                delivery.route_data = delivery.route_data or {}
                delivery.route_data["in_transit_at"] = now.isoformat()
            elif new_status == "arrived":
                delivery.route_data = delivery.route_data or {}
                delivery.route_data["arrived_at"] = now.isoformat()
            elif new_status == "delivered":
                delivery.delivered_at = now
                delivery.actual_delivery_time = now
                # The stop's driver and whoever marks it (the office, on the admin Delivery page): two rows, in one
                # statement, so they cannot cross a trip open that locks both. Only the stop's driver gets the counters.
                dp = StaffService.lock_driver_counter_rows([delivery.delivery_person_id, staff_user_id]).get(
                    delivery.delivery_person_id
                )
                if posts_collection:
                    # The collector's own row, for the collection posted below (the Delivered exception of THE lock
                    # order, rung 3). With a profile it is held already; without one this is his users row, taken here
                    # because his join and his bottle count take that row and then the trip row, which
                    # `update_order_status` locks before the collection is posted.
                    from business_app.services.bottle_tracking_service import BottleTrackingService

                    BottleTrackingService._lock_delivery_persons([staff_user_id], key_share=True)
                if dp:
                    dp.total_deliveries = (dp.total_deliveries or 0) + 1
                    dp.successful_deliveries = (dp.successful_deliveries or 0) + 1
            elif new_status == "failed":
                delivery.failed_delivery_reason = metadata.get("fail_reason", "other")
                delivery.delivery_attempts = (delivery.delivery_attempts or 0) + 1
                dp = StaffService.lock_driver_counter_rows([delivery.delivery_person_id]).get(
                    delivery.delivery_person_id
                )
                if dp:
                    dp.total_deliveries = (dp.total_deliveries or 0) + 1
                # A failed attempt ends this trip for the order: release its
                # bottle-session binding so it stops counting as an "open" order
                # and the driver can close their session (the prod session-72
                # lockup — BOTTLE_SESSION_HAS_OPEN_ORDERS — came from this gap).
                # The order's status is not changed at failure. The delivery
                # stays FAILED until someone reschedules it (it re-binds when a
                # driver accepts it again), or the order is cancelled. Mirrors
                # return_delivery_to_pool's unbind.
                if delivery.order_id:
                    from business_app.services.bottle_tracking_service import BottleTrackingService

                    BottleTrackingService().unbind_order(delivery.order_id)

            # Create status history
            history = DeliveryStatusHistory(
                delivery_id=delivery.id,
                old_status=old_status_enum,
                new_status=new_status_enum,
                changed_by=staff_user_id,
                changed_at=now,
                notes=metadata.get("notes", f"Status updated via staff bot to {new_status}"),
                reason=metadata.get("fail_reason"),
            )
            db.session.add(history)
            # On ARRIVED / DELIVERED, stamp the destination coords onto the
            # history row and, on the driver's own tap, move the driver there.
            # Same helper is used by DeliveryService.mark_delivery_arrived; we call it via
            # an instance because this method is a @staticmethod.
            if new_status in ("arrived", "delivered"):
                from business_app.services.delivery_service import DeliveryService

                DeliveryService()._capture_arrival_position(delivery, history)
            db.session.flush()
            history_id = history.id

            # Take the id-ordered candidate batch for the whole settlement BEFORE
            # anything in this transaction writes a single payment row.
            #
            # BOTH settlement shapes need it, not just the conversion:
            #   * settle_electronic_as_cash — convert_electronic_order_to_cash
            #     returns a ROW-LOCKED payment;
            #   * plain CASH — update_order_status(..., DELIVERED) reaches
            #     consume_reserved_prepayment_for_payment and
            #     apply_customer_prepaid_credit_to_payment, which write
            #     payment.amount_collected and so take a ROW EXCLUSIVE lock on the
            #     target at the next autoflush.
            # Either way a lone row lock ahead of the batch is the inversion that
            # deadlocks against a concurrent post walking the batch in id order:
            # T1 holds P_target then requests {P_older, P_target}; T2 holds
            # P_older and blocks on P_target. Cluster-fungible credit makes this
            # likelier still — a SIBLING's over-collection now also triggers the
            # pre-batch write. The abort is worse than a 500: _allocate_to_payment
            # may already have enqueued send_payment_confirmation_task, which does
            # not roll back, so the customer is told a rolled-back payment was
            # confirmed. Holding the batch first makes every later single-row lock
            # a re-request of a row we already own.
            if posts_collection:
                cash_collection_service.lock_order_settlement_candidates(
                    delivery.order,
                    source="delivery_completion",
                )

            # Sync order status per DELIVERY_TO_ORDER_STATUS_SYNC
            order_status_str = DELIVERY_TO_ORDER_STATUS_SYNC.get(new_status)
            if order_status_str and delivery.order:
                if order_status_str == OrderStatus.DELIVERED.value:
                    current_order_status = (
                        delivery.order.status.value
                        if hasattr(delivery.order.status, "value")
                        else delivery.order.status
                    )
                    if current_order_status != OrderStatus.DELIVERED.value:
                        # Flush delivery updates first so OrderService can apply
                        # delivery-linked business logic (inventory, loyalty) safely.
                        db.session.flush()
                        from business_app.services.order_service import OrderService

                        OrderService().update_order_status(
                            order_id=delivery.order_id,
                            new_status=OrderStatus.DELIVERED,
                            updated_by=staff_user_id,
                            notes=metadata.get("notes", "Delivered via staff bot"),
                            bottles_returned=metadata.get("bottles_returned"),
                            commit=False,
                            # The shared-place question goes to the driver at the door. The admin Delivery
                            # page passes no acting driver, so its moves never ask one (spec 2026-11-10 §4.1).
                            asked_driver_id=acting_driver_id,
                            actor_role=actor_role,
                            override_missing_units=override_missing_units,
                            # The cash collection below names the acting user as the collector.
                            cash_collector_user_id=staff_user_id if posts_collection else None,
                        )
                else:
                    from business_app.services.order_service import OrderService

                    # Its own history row, so the customer's timeline moves on with the status. Not through
                    # update_order_status, which refuses CONFIRMED -> OUT_FOR_DELIVERY: that is no admin transition.
                    # No notes: the customer reads them on Track.
                    if delivery.order.status != OrderStatus(order_status_str):
                        OrderService.record_status_history(
                            delivery.order_id,
                            delivery.order.status,
                            OrderStatus(order_status_str),
                            updated_by=staff_user_id,
                        )
                    delivery.order.status = OrderStatus(order_status_str)
                    delivery.order.updated_at = now

            if delivery.delivery_person_id:
                db.session.flush()
                StaffService.sync_active_delivery_counters([delivery.delivery_person_id])

            # Cash collection runs in the same transaction as the status update so
            # a downstream failure rolls the delivery state back rather than
            # leaving the system half-applied.
            if posts_collection:
                # For unsuccessful electronic orders, convert to CASH first so the
                # existing delivery_completion collection can post against a CASH payment.
                if settle_electronic_as_cash:
                    # The id-ordered batch is already held (see above), so the
                    # ROW-LOCKED payment this conversion returns is a re-request
                    # of a row we already own rather than a new lock order.
                    cash_collection_service.convert_electronic_order_to_cash(
                        delivery.order,
                        actor_user_id=staff_user_id,
                        reason="cash_collected_at_delivery",
                    )

                cash_amount = metadata.get("cash_collected")
                if cash_amount is None:
                    cash_amount = Decimal("0.00")
                collection_notes = metadata.get("notes")
                if Decimal(str(cash_amount)) <= Decimal("0.00") and not collection_notes:
                    collection_notes = "No cash collected at delivery"

                cash_collection_service.post_collection(
                    customer_id=delivery.order.user_id,
                    amount=cash_amount,
                    source="delivery_completion",
                    collector_user_id=staff_user_id,
                    recorded_by_user_id=staff_user_id,
                    order_id=delivery.order_id,
                    delivery_id=delivery.id,
                    notes=collection_notes,
                    proof_data={
                        "delivery_status_history_id": history_id,
                        "status_metadata": metadata,
                    },
                    occurred_at=delivery.delivered_at or now,
                    commit=False,
                )

                # Debt-limit breach notification only applies to true CASH orders
                # (pre_cod_restricted was captured only for those). It is an EDGE
                # — not-restricted becoming restricted — so an already-capped
                # customer is not warned a second time.
                if is_cash_order:
                    post_cod_restricted = cash_collection_service.is_customer_cod_restricted(delivery.order.user_id)
                    cod_debt_limit_breached = pre_cod_restricted is False and post_cod_restricted is True

            # A stop that has reached a terminal status is no longer part of
            # the driver's active set, so it must leave their planned sequence
            # too — inside this transaction, and regardless of whether the
            # re-optimize enqueued below ever runs. That enqueue is the wrong
            # place to rely on: it is best-effort, it skips FAILED entirely,
            # and `optimize_for_driver` bails without writing anything when the
            # driver has no shared location. Membership is not something to
            # leave to an optimiser that is allowed to decline.
            #
            # The drop also queues the re-plan of the stops that are left, for
            # after the commit, Failed included and an admin's tap included
            # (route audit 2026-12-12, B7).
            if delivery.delivery_person_id and delivery.status not in StaffService.ACTIVE_DELIVERY_STATUSES:
                from business_app.services.route_optimization_service import RouteOptimizationService

                by_driver = str(staff_user_id) == str(delivery.delivery_person_id)
                RouteOptimizationService.drop_from_route(
                    delivery.delivery_person_id,
                    delivery.id,
                    replan=RouteOptimizationService.exit_replan_trigger(delivery.status, by_driver=by_driver),
                    name_stop=not by_driver,
                )

            db.session.commit()
        except Exception:
            db.session.rollback()
            raise

        if new_status == "delivered":
            from business_app.services.van_stock.booking import VanStockBooking

            VanStockBooking.announce_opened_cases()

        if new_status == "delivered" and is_cash_order and cod_debt_limit_breached:
            StaffService._notify_customer_cod_debt_limit(delivery.order.user_id)

        # Notify customer about delivery status updates (post-commit so a
        # rolled-back transition does not fire a stale notification).
        try:
            from business_app.tasks.notification_tasks import send_delivery_update_task

            send_delivery_update_task.delay(history_id)
        except Exception as notify_exc:
            current_app.logger.warning(
                "Failed to enqueue delivery-status notification for delivery %s: %s",
                delivery.id,
                notify_exc,
            )

        # The staff alert (F7), in its own guard. `failed` is terminal, so a broker
        # outage that turned this committed failure into a 500 would leave the
        # driver a re-tap the backend only refuses. On the driver route
        # `staff_user_id` is the JWT identity, a str; the task takes the users.id.
        if new_status == "failed":
            try:
                from business_app.tasks.staff_tasks import notify_delivery_failed

                notify_delivery_failed.delay(delivery.id, int(staff_user_id))
            except Exception as exc:  # noqa: BLE001 — best-effort; the transition is already committed
                current_app.logger.warning(
                    "Failed to enqueue delivery-failed alert for delivery %s: %s",
                    delivery.id,
                    exc,
                )

        # Re-optimize on the transitions that MOVE the anchor:
        #  - picked_up / in_transit: the driver just committed to a stop —
        #    the tail re-anchors on it (silent: driver-initiated, spec §5.2).
        #  - delivered / failed: the stop left the route above, and that drop
        #    queued the re-plan for after the commit (`route_replan_dispatch`).
        #  - arrived stays deliberately trigger-free (Task 2, spec §5.3).
        if new_status in ("picked_up", "in_transit") and delivery.delivery_person_id:
            try:
                from business_app.tasks.delivery_tasks import optimize_driver_route_task

                optimize_driver_route_task.delay(delivery.delivery_person_id, new_status)
            except Exception as exc:  # noqa: BLE001 — non-critical
                current_app.logger.warning(
                    "post-%s route optimization enqueue failed for driver=%s: %s",
                    new_status,
                    delivery.delivery_person_id,
                    exc,
                )

        # Log activity
        StaffService._log_activity(
            user_id=staff_user_id,
            action=STAFF_ACTIONS["DELIVERY_STATUS_UPDATED"],
            entity_type="delivery",
            entity_id=delivery.id,
            metadata_={
                "old_status": old_status_value,
                "new_status": new_status,
                "order_id": delivery.order_id,
                **metadata,
            },
        )

        current_app.logger.info(
            f"Delivery {delivery_id} status updated: {old_status_value} -> {new_status} "
            f"by staff user {staff_user_id}"
        )

        return delivery

    @staticmethod
    def _notify_customer_cod_debt_limit(user_id: int) -> None:
        user = User.query.get(user_id)
        if not user or not getattr(user, "telegram_id", None):
            return

        try:
            from types import SimpleNamespace

            from business_app.services.cash_collection_service import CashCollectionService
            from business_app.services.notification_service import NotificationService
            from business_app.utils.constants import NotificationChannel, NotificationType
            from business_app.utils.translations import get_translation

            # The cap is configuration, not copy — read the Settings value the
            # engine enforces (cod_cap.py) so the message can never claim another.
            # The caller only tracked the COUNT crossing the cluster-wide limit
            # (a single delivery can take the whole cluster past it), but the
            # cap has a second arm: the NET total must also clear
            # COD_DEBT_AMOUNT_THRESHOLD. Re-read the live restriction context
            # here rather than trust that flag — a count crossing with the
            # amount still under the floor is not an actual restriction, and
            # this message must never claim one that isn't real.
            context = CashCollectionService().get_cod_restriction_context(user_id)
            if not context["cod_restricted"] or context["restriction_scope"] != "person":
                return

            # Same sentence as the bot's checkout notice for the same restriction, minus the card clause (the push has
            # no order or menu beside it); same figures (thousands-separated whole so'm). NotificationService passes
            # the customer's language to `get_translated`, so the subject and body are read in the language they
            # read the bot in.
            params = {
                "net_debt_total": f"{context['cluster_net_open_cod_debt_total']:,.0f}",
                "threshold": f"{get_setting('COD_DEBT_AMOUNT_THRESHOLD'):,.0f}",
            }
            template = SimpleNamespace(
                subject=get_translation("telegram.orders.cod_restricted_subject", "en"),
                content=get_translation("telegram.orders.cod_restricted_push", "en", **params),
                get_translated=lambda field_name, language: (
                    get_translation("telegram.orders.cod_restricted_subject", language)
                    if field_name == "subject"
                    else get_translation("telegram.orders.cod_restricted_push", language, **params)
                ),
            )
            NotificationService().send_notification(
                user_id,
                NotificationType.SYSTEM,
                channels=[NotificationChannel.TELEGRAM],
                template_data={},
                template_override=template,
            )
        except Exception as exc:
            current_app.logger.warning(
                "Failed to send COD debt-limit Telegram warning for user %s: %s",
                user_id,
                exc,
            )

    @staticmethod
    def driver_location_nudge(user_id: int, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Decide whether the staff bot should remind this driver to share their location.

        Due only when the driver is on shift, has no stop under way (Picked up / On the way / Arrived: live
        location or the in-transit flow already covers them) and their last fix is older than
        `DRIVER_LOCATION_NUDGE_SECONDS` (never shared counts as stale). Assigned-only drivers are still due.
        Returns `{"due", "reason", "interval_seconds"}`; the interval is published here so the bot keeps no copy.
        """
        from business_app.utils import timezone_utils

        interval = int(current_app.config["DRIVER_LOCATION_NUDGE_SECONDS"])
        now = now or timezone_utils.get_utc_now()

        def verdict(due: bool, reason: str) -> Dict[str, Any]:
            return {"due": due, "reason": reason, "interval_seconds": interval}

        profile = DeliveryPerson.query.filter_by(user_id=user_id).first()
        if profile is None:
            return verdict(False, "no_driver_profile")
        if not profile.is_working_now:
            return verdict(False, "off_shift")
        in_progress = StaffService.get_active_delivery_counts([user_id], StaffService.IN_PROGRESS_DELIVERY_STATUSES)
        if in_progress.get(int(user_id), 0) > 0:
            return verdict(False, "in_progress")
        last_fix = profile.last_location_update
        if last_fix is not None and timezone_utils.ensure_utc(last_fix) >= now - timedelta(seconds=interval):
            return verdict(False, "fresh")
        return verdict(True, "due")

    @staticmethod
    def update_driver_location(
        user_id: int,
        lat: float,
        lng: float,
        accuracy_m: Optional[float] = None,
    ) -> DeliveryPerson:
        """
        Update the driver's own current location (driver-level, not tied to a
        specific delivery). Use this when the driver shares a one-shot or
        live location for route optimization purposes — no in-progress
        delivery is required.

        `accuracy_m` is the client-reported uncertainty radius in metres
        (Telegram's `Location.horizontal_accuracy`). It is OPTIONAL: `None`
        means the client did not report one and is accepted, because not every
        Telegram client sends it and a driver must not be blocked by their app
        version. A reported accuracy WORSE than the configured maximum is
        refused and nothing is written — the previous fix, however old, is a
        better routing origin than a known-bad one. A non-finite value (NaN or
        +/-infinity) is refused outright rather than treated as "not reported":
        `nan < 0` and `nan > max_accuracy` are both `False` in Python, so
        without an explicit `math.isfinite` check a broken reading would slip
        past both the negative-value guard and the coarse-fix guard and get
        persisted (and `jsonify` would later emit the non-standard `NaN`
        token). A client sending NaN is reporting a broken measurement, not
        omitting the field — it must not masquerade as a good fix.

        The rule lives here rather than in the endpoint so every caller
        inherits it (CLAUDE.md: service layer first).

        Side effect (owner decision 2026-11-17): after the location is saved, a share at the door of the driver's
        nearest in-transit stop (within AUTO_ARRIVAL_RADIUS_METERS, accuracy known and within
        AUTO_ARRIVAL_MAX_ACCURACY_METERS) marks that stop arrived and messages its customer, as the Arrived button
        does (`DeliveryService.mark_arrived_from_driver_location`). It never fails the share.

        Returns the updated DeliveryPerson.
        """
        if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
            raise ValidationError("Invalid coordinates", error_code="STAFF_INVALID_COORDINATES")

        if accuracy_m is not None:
            if not math.isfinite(accuracy_m):
                raise ValidationError(
                    "horizontal_accuracy must be a finite number",
                    error_code="STAFF_INVALID_ACCURACY",
                )
            if accuracy_m < 0:
                raise ValidationError(
                    "horizontal_accuracy must not be negative",
                    error_code="STAFF_INVALID_ACCURACY",
                )
            # A fix this uncertain would re-sort the route around a point that may be far from the driver, which
            # is worse than keeping the older precise fix: refused, so the previous position survives.
            max_accuracy = get_setting("DRIVER_LOCATION_MAX_ACCURACY_METERS")
            if accuracy_m > max_accuracy:
                raise ValidationError(
                    f"Location accuracy {accuracy_m}m exceeds the {max_accuracy}m " "maximum for route optimization",
                    error_code="LOCATION_TOO_COARSE",
                )

        dp = DeliveryPerson.query.filter_by(user_id=user_id).first()
        if not dp:
            raise NotFoundError("Delivery person profile not found", error_code="STAFF_DELIVERY_PERSON_NOT_FOUND")

        dp.current_location_lat = lat
        dp.current_location_lng = lng
        dp.location_accuracy_m = accuracy_m
        dp.last_location_update = datetime.now(timezone.utc)

        db.session.commit()

        # Owner decision 2026-11-17: a share at a stop's door marks it arrived. The location is already committed,
        # so nothing the arrival does may fail the share.
        try:
            from business_app.services.delivery_service import DeliveryService

            DeliveryService().mark_arrived_from_driver_location(user_id, lat, lng, accuracy_m)
        except Exception:  # noqa: BLE001 -- non-critical
            db.session.rollback()
            current_app.logger.exception("auto-arrival from location failed for driver=%s", user_id)
        return dp

    @staticmethod
    def anchor_driver_at_warehouse(driver_user_id: int) -> Optional[DeliveryPerson]:
        """Stamp the depot as the driver's current position.

        Called by the driver actions that can only physically happen AT the
        single warehouse — loading bottles onto the van and returning them.
        Those are as real a position fix as a shared pin, and a far better
        routing origin than the reading the driver left behind yesterday.

        Three deliberate choices:

        * `location_accuracy_m` is cleared (via the model's `update_location`,
          whose `accuracy_m` default is `None` and is written unconditionally).
          This position is DERIVED from a config constant, not measured, so
          leaving the previous fix's radius attached would advertise GPS
          precision for a point no GPS produced.
        * `last_location_update` moves to now, which makes the anchor "fresh"
          for DRIVER_LOCATION_FRESH_SECONDS. That is the point: a driver who
          just loaded up no longer gets 412 LOCATION_REQUIRED on their first
          Optimize tap, and auto-optimization stops skipping a driver who has
          never shared a pin today.
        * It does NOT commit. Callers run inside `@transactional` service
          methods, so the anchor must live or die with the session write that
          justified it — a rejected load must not teleport the driver.

        Returns the row it wrote, or None when the user has no delivery-person
        profile. A missing profile is not an error here: this is a side effect
        of the action the driver actually asked for, and it must never be the
        reason that action fails.
        """
        from business_app.utils.helpers import get_warehouse_coordinates

        dp = DeliveryPerson.query.filter_by(user_id=driver_user_id).first()
        if dp is None:
            current_app.logger.debug(
                "[LOCATION] warehouse anchor skipped: no delivery-person profile for user=%s",
                driver_user_id,
            )
            return None

        lat, lng = get_warehouse_coordinates()
        dp.update_location(lat, lng)
        current_app.logger.info("[LOCATION] driver=%s anchored at warehouse", driver_user_id)
        return dp

    @staticmethod
    def update_delivery_location(delivery_id: int, lat: float, lng: float, *, acting_driver_id: int) -> Delivery:
        """
        Update delivery and delivery person's current location.

        Only the ASSIGNED driver may write: the coordinates are mirrored onto
        the assigned driver's DeliveryPerson row, so accepting any caller let
        one driver poison another driver's start point and location freshness
        (route-UX plan 2026-08-11, Task 1). 404 — not 403 — so the endpoint
        is not an existence oracle for other drivers' delivery ids.
        """
        if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
            raise ValidationError("Invalid coordinates", error_code="STAFF_INVALID_COORDINATES")

        delivery = Delivery.query.get(delivery_id)
        if not delivery or delivery.delivery_person_id != acting_driver_id:
            raise NotFoundError("Delivery not found or not assigned", error_code="STAFF_DELIVERY_NOT_FOUND")

        now = datetime.now(timezone.utc)
        delivery.current_location_lat = lat
        delivery.current_location_lng = lng
        delivery.last_location_update = now

        # Also update delivery person's location
        if delivery.delivery_person_id:
            dp = DeliveryPerson.query.filter_by(user_id=delivery.delivery_person_id).first()
            if dp:
                dp.current_location_lat = lat
                dp.current_location_lng = lng
                dp.last_location_update = now

        db.session.commit()

        return delivery

    @staticmethod
    def get_active_deliveries(delivery_person_id: int) -> List[Delivery]:
        """
        Get deliveries currently assigned to a delivery person with active statuses.

        Args:
            delivery_person_id: User ID of the delivery person

        Returns:
            List of active Delivery objects
        """
        deliveries = (
            Delivery.query.filter(
                Delivery.delivery_person_id == delivery_person_id,
                Delivery.status.in_(StaffService.get_active_delivery_statuses()),
            )
            .options(
                joinedload(Delivery.order).joinedload(Order.order_items).joinedload(OrderItem.product),
                joinedload(Delivery.order).joinedload(Order.delivery_address),
                joinedload(Delivery.order).joinedload(Order.user),
                joinedload(Delivery.order).joinedload(Order.payment),
            )
            .order_by(Delivery.created_at.asc())
            .all()
        )

        return deliveries

    @staticmethod
    def get_delivery_history(delivery_person_id: int, page: int = 1, per_page: int = 20) -> Dict[str, Any]:
        """
        Get paginated delivery history for a delivery person.

        Args:
            delivery_person_id: User ID of the delivery person
            page: Page number
            per_page: Items per page

        Returns:
            Dict with items and pagination info
        """
        completed_statuses = [DeliveryStatus.DELIVERED, DeliveryStatus.FAILED]

        query = (
            Delivery.query.filter(
                Delivery.delivery_person_id == delivery_person_id, Delivery.status.in_(completed_statuses)
            )
            .options(
                joinedload(Delivery.order).joinedload(Order.user),
                joinedload(Delivery.order).joinedload(Order.delivery_address),
                joinedload(Delivery.order).joinedload(Order.payment),
            )
            .order_by(Delivery.updated_at.desc())
        )

        pagination = query.paginate(page=page, per_page=per_page, error_out=False)

        return {
            "items": pagination.items,
            "pagination": {
                "page": pagination.page,
                "per_page": pagination.per_page,
                "total": pagination.total,
                "pages": pagination.pages,
            },
        }

    @staticmethod
    def get_delivery_stats(user_id: int, period: str = "month") -> Dict[str, Any]:
        """
        Get delivery performance stats for a staff member.

        Args:
            user_id: User ID of the delivery person
            period: 'day', 'week', or 'month'

        Returns:
            Dict with performance metrics
        """
        now = datetime.now(timezone.utc)
        if period == "day":
            start_date = now - timedelta(days=1)
        elif period == "week":
            start_date = now - timedelta(weeks=1)
        else:  # month
            start_date = now - timedelta(days=30)

        # Base query for the period. A cancelled delivery is not one of the driver's.
        base_query = Delivery.query.filter(
            Delivery.delivery_person_id == user_id,
            Delivery.updated_at >= start_date,
            Delivery.status.notin_(DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES),
        )

        total_deliveries = base_query.count()
        delivered_count = base_query.filter(Delivery.status == DeliveryStatus.DELIVERED).count()
        failed_count = base_query.filter(Delivery.status == DeliveryStatus.FAILED).count()

        # Total cash collected in period
        cash_sum = (
            db.session.query(func.coalesce(func.sum(Delivery.cash_collected), 0))
            .filter(
                Delivery.delivery_person_id == user_id,
                Delivery.updated_at >= start_date,
                Delivery.status == DeliveryStatus.DELIVERED,
            )
            .scalar()
        )

        # Average delivery time (assigned to delivered)
        avg_time_result = (
            db.session.query(func.avg(func.extract("epoch", Delivery.delivered_at - Delivery.created_at)))
            .filter(
                Delivery.delivery_person_id == user_id,
                Delivery.updated_at >= start_date,
                Delivery.status == DeliveryStatus.DELIVERED,
                Delivery.delivered_at.isnot(None),
            )
            .scalar()
        )

        avg_delivery_minutes = round(avg_time_result / 60, 1) if avg_time_result else None

        # Average rating
        avg_rating = (
            db.session.query(func.avg(Delivery.customer_rating))
            .filter(
                Delivery.delivery_person_id == user_id,
                Delivery.updated_at >= start_date,
                Delivery.customer_rating.isnot(None),
            )
            .scalar()
        )

        success_rate = round((delivered_count / total_deliveries) * 100, 1) if total_deliveries > 0 else 0.0

        return {
            "period": period,
            "total_deliveries": total_deliveries,
            "delivered": delivered_count,
            "failed": failed_count,
            "success_rate": success_rate,
            "total_cash_collected": float(cash_sum) if cash_sum else 0.0,
            "avg_delivery_time_minutes": avg_delivery_minutes,
            "avg_rating": round(float(avg_rating), 2) if avg_rating else None,
        }

    @staticmethod
    def preparing_needs_claim(staff_roles) -> bool:
        """Whether "Mark preparing" asks the caller to be able to claim the order: a driver who is not also an
        operator. The driver's only 🛠️ is on a pool card, next to Accept; an operator marks any confirmed order."""
        roles = set(staff_roles or ())
        return "delivery_driver" in roles and "operator" not in roles

    @staticmethod
    def preparing_refusal(
        order: Order, *, needs_claim: bool = False, delivery: Optional[Delivery] = None
    ) -> Optional[ValidationError]:
        """The first reason "Mark preparing" would be refused for this order, or None (B-17).

        The single home of every rule: it must be `confirmed`, it must not be waiting for a new date (F18), and, when
        `needs_claim` (`preparing_needs_claim`: a driver), its delivery must still be claimable
        (`is_delivery_claimable`), so a stale pool card cannot prepare an order moved to a later day or taken by
        another driver. `delivery` is the order's delivery when the caller already holds it, else it is read.
        `mark_order_preparing` raises what this returns; `can_mark_preparing` (the pool rows) reads it as a bool.
        """
        status_value = order.status.value if hasattr(order.status, "value") else order.status
        if status_value != OrderStatus.CONFIRMED.value:
            return ValidationError(
                f"Order must be in 'confirmed' status to mark as preparing. " f"Current status: {status_value}",
                error_code="STAFF_ORDER_STATUS_INVALID_FOR_PREPARING",
            )
        from business_app.services.order_schedule_service import OrderScheduleService

        try:
            OrderScheduleService.assert_can_advance(order)
        except ValidationError as exc:
            return exc
        if needs_claim:
            if delivery is None:
                delivery = Delivery.query.filter_by(order_id=order.id).first()
            if delivery is None or not StaffService.is_delivery_claimable(delivery):
                return ValidationError(
                    "A driver can only mark an order preparing while they can still accept it",
                    error_code="STAFF_PREPARING_NOT_CLAIMABLE",
                )
        return None

    @staticmethod
    def can_mark_preparing(order: Order, *, needs_claim: bool = False, delivery: Optional[Delivery] = None) -> bool:
        """Whether "Mark preparing" would be accepted for this order (B-17): no `preparing_refusal`."""
        return StaffService.preparing_refusal(order, needs_claim=needs_claim, delivery=delivery) is None

    @staticmethod
    def mark_order_preparing(order_id: int, staff_user_id: int, *, needs_claim: bool = False) -> Order:
        """
        Mark an order as 'preparing'.

        Args:
            order_id: ID of the order
            staff_user_id: ID of the staff member

        Returns:
            Updated Order object

        Raises:
            NotFoundError: If order not found
            ValidationError: If order is not in a valid state for this transition
        """
        # Locked and re-read before the `confirmed` check. A customer may cancel a confirmed
        # order a driver has accepted (F5, amended 2026-10-21): an unlocked read taken before
        # that cancel committed wrote PREPARING over it and queued a "being prepared" notice for
        # a cancelled order. Under the lock it meets the cancel and is refused below.
        # The ORDER, then the driver's DeliveryPerson row (the counter sync below, which always takes it:
        # `StaffService.lock_driver_counter_rows`), and nothing else: this method writes the order and only
        # reads the delivery, so it meets every cancel (Delivery, then Order, then DeliveryPerson) in a
        # queue, not a cycle. The order is held FOR NO KEY UPDATE, THE lock order's strength for an Order
        # row: a FOR UPDATE here also held off the FOR KEY SHARE of a foreign key naming the order, so an
        # assignment holding the driver's row and binding this order to a trip waited on it while it waited
        # on that driver's row (40P01). THE lock order: the block above `CashCollectionService.lock_order_rows`.
        order = db.session.get(Order, order_id, with_for_update={"key_share": True}, populate_existing=True)
        if not order:
            raise NotFoundError("Order not found", error_code="STAFF_ORDER_NOT_FOUND")

        # Refused before the write (F18 included).
        refusal = StaffService.preparing_refusal(order, needs_claim=needs_claim)
        if refusal is not None:
            raise refusal

        order.status = OrderStatus.PREPARING
        order.updated_at = datetime.now(timezone.utc)
        delivery = Delivery.query.filter_by(order_id=order.id).first()
        if delivery and delivery.delivery_person_id:
            db.session.flush()
            StaffService.sync_active_delivery_counters([delivery.delivery_person_id])

        db.session.commit()

        # Log activity
        StaffService._log_activity(
            user_id=staff_user_id,
            action=STAFF_ACTIONS["ORDER_PREPARING"],
            entity_type="order",
            entity_id=order.id,
            metadata_={"old_status": OrderStatus.CONFIRMED.value, "new_status": "preparing"},
        )

        current_app.logger.info(f"Order {order_id} marked as preparing by staff user {staff_user_id}")

        return order

    @staticmethod
    def create_client_user(operator_id: int, user_data: Dict[str, Any]) -> User:
        """
        Create a new customer user (used by operator from staff bot).

        Args:
            operator_id: ID of the operator creating the user
            user_data: Dict with 'phone', 'first_name', optional 'last_name'

        Returns:
            Created User object

        Raises:
            ValidationError: If required fields missing or phone already exists
        """
        phone = user_data.get("phone")
        first_name = user_data.get("first_name")

        if not phone or not first_name:
            raise ValidationError("Phone and first_name are required", error_code="STAFF_PHONE_FIRST_NAME_REQUIRED")

        # Check if phone already registered
        from business_app.utils.helpers import format_phone_number

        formatted_phone = format_phone_number(phone)
        if not formatted_phone:
            raise ValidationError("Invalid phone number format", error_code="STAFF_PHONE_INVALID")

        existing = User.query.filter_by(phone=formatted_phone).first()
        if existing:
            raise ConflictError("A user with this phone number already exists", error_code="STAFF_PHONE_EXISTS")

        # Create user with a random secure password (cannot login via password)
        import secrets
        from business_app.utils.password_security import hash_password

        random_password = secrets.token_urlsafe(32)

        user = User(
            phone=formatted_phone,
            first_name=first_name.strip(),
            last_name=user_data.get("last_name", "").strip() if user_data.get("last_name") else None,
            email=None,
            password_hash=hash_password(random_password),
            user_type=UserType.INDIVIDUAL,
            role=UserRole.CUSTOMER.value,
            status=UserStatus.ACTIVE.value,
            is_verified=False,
            registration_source="staff_bot",
            preferred_language=user_data.get("preferred_language", "uz"),
        )

        db.session.add(user)
        db.session.commit()

        # Log activity
        StaffService._log_activity(
            user_id=operator_id,
            action=STAFF_ACTIONS["USER_CREATED"],
            entity_type="user",
            entity_id=user.id,
            metadata_={"phone": formatted_phone, "created_by_operator": operator_id},
        )

        current_app.logger.info(f"Client user {user.id} created by operator {operator_id}")

        return user

    @staticmethod
    def price_phone_order(
        client_id: int,
        order_data: Dict[str, Any],
        *,
        payment_method: Optional[str] = None,
        order_source: str,
        claim: bool = False,
        delivery_address: Optional[Dict[str, Any]] = None,
        refuse_unavailable: bool = True,
    ) -> Dict[str, Any]:
        """🔴 THE ONE PLACE A PHONE ORDER IS PRICED. Do not grow a second one.

        Prices for the **CLIENT**, never for the caller. That distinction is the
        whole reason this function exists as a callable rather than as a loop
        inlined in :meth:`create_phone_order`:

        ``GET /api/v1/products/`` resolves ``pricing.current_price`` for whoever
        holds the JWT (``business_app/api/products.py:100-111`` ->
        ``serialize_product(..., user=current_user)``), and on the operator's
        order screen that is the OPERATOR. For a client on a corporate contract
        the operator therefore read the GENERIC price down the phone while this
        loop charged the CONTRACT price — measured 45 000 shown against 27 000
        charged (``tests/integration/test_operator_order_price_parity.py``).
        (``product_serializers.calculate_product_price`` also once applied a
        hardcoded VIP / loyalty-tier discount to the CALLER — a discounted
        operator would have leaked their own rate into every quote. That table
        has been deleted: tier rates come from ``LoyaltyTierConfig``, are read
        live, and reduce the ORDER TOTAL, never a catalogue price.)

        The estimate endpoint
        (``POST /staff/operator/users/<id>/order-estimate`` ->
        :meth:`estimate_phone_order`) and :meth:`create_phone_order` both enter
        HERE. The figure quoted and the figure charged are the same expression
        by construction; two expressions that agree today desynchronise on the
        next edit.

        Returns a dict of ``items`` (the exact rows ``OrderItem`` is built from),
        ``subtotal``, ``delivery_fee`` and ``total_amount``, all ``Decimal``, and
        ``courtesy_entry``: the price-change courtesy entry that lowered a line, else None.

        The courtesy (spec 2026-11-16 §5.6) is applied after the lines are priced and before the subtotal and the
        tier quote. ``claim=True`` is order creation: ``apply_courtesy`` locks the person's entries, so the caller
        hands ``courtesy_entry`` to ``mark_used`` in the same transaction with no commit between. ``claim=False``
        (the estimate, the coverage call) writes and locks nothing. The lines are priced afresh on every call, so a
        claim never runs on lines a preview already lowered.

        ``payment_method`` is OPTIONAL because not every caller knows the rail yet: the
        operator's order screen quotes a basket before the rail is picked, so it passes
        nothing and gets today's answer unchanged. A caller that DOES know it (the sales
        agent's confirm screen, where the rail was chosen a screen earlier) gets the tier
        discount the same decision ``create_order`` charges with gives — see below.

        Raises:
            NotFoundError: a requested product does not exist.
            ValidationError: contract pricing for a line is ambiguous.

        ``payment_method`` prices every line through THE contract rule (spec 2026-10-09 §4.1):
        bank-transfer price on business_account, cash price on cash, the catalogue otherwise or
        while the method is still unknown. ``order_source`` is the channel of the order being
        priced (``phone`` for the operator, ``sales_agent`` for the agent's confirm screen); the
        tier discount is `quote_tier_discount`'s answer for it, which for every staff channel is
        none (spec 2026-10-23), so the quote equals the charge by the rule, not by a hard-coded zero.

        The delivery fee is the payload's ``delivery_fee`` (the operator's phone order: quoted and charged
        here alike, 0 when none is sent), unless ``delivery_address`` is given. That is the quote of an
        order ``OrderService.create_order`` will charge (the sales agent's): its fee is then
        ``DeliveryService.order_delivery_fee`` for that address, the call ``price_order`` charges with.
        """
        from business_app.models.product import Product
        from business_app.services.corporate_contract_service import CorporateContractService
        from business_app.services.price_change.courtesy import apply_courtesy

        corporate_service = CorporateContractService()
        contract = StaffService.phone_order_contract(client_id, order_data, delivery_address)
        order_items: List[Dict[str, Any]] = []

        for item in order_data.get("items") or []:
            product_id = item.get("product_id")
            quantity = item.get("quantity", 1)

            product = Product.query.get(product_id)
            if not product:
                raise NotFoundError(
                    f"Product {product_id} not found",
                    error_code="STAFF_PRODUCT_NOT_FOUND",
                )

            fallback_price = Decimal(str(product.calculate_price(quantity=quantity)))
            resolution = corporate_service.resolve_contract_pricing_for_product(
                product_id, fallback_price, contract=contract, payment_method=payment_method
            )
            unit_price = Decimal(str(resolution["unit_price"]))
            money = line_money(unit_price, quantity)

            order_items.append(
                {
                    "product_id": product_id,
                    "product_name": product.name,
                    "contract_id": resolution["contract"].id if resolution["contract"] else None,
                    "contract_product_price_id": (
                        resolution["contract_price_row"].id if resolution["contract_price_row"] else None
                    ),
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "discount_amount": money.discount_amount,
                    "total_price": money.total_price,
                    "is_reward_item": False,
                    "pricing_source": resolution["pricing_source"],
                    "contract_price_at_checkout": bool(resolution["contract_price_at_checkout"]),
                }
            )

        # What the order this prices cannot take now. The quote refuses what the order would: the sales agent's
        # order on `create_order`'s own stock gate (`create_order_refusals`), the operator's phone order on
        # `phone_order_refusals` (in `create_phone_order` the claim call runs under the accessory row locks, so there
        # this is the decisive check). `refuse_unavailable=False` is the operator's price list
        # (`estimate_phone_order`), which publishes the answer per line instead.
        if order_source == ORDER_SOURCE_SALES_AGENT:
            refused = StaffService.create_order_refusals(order_data.get("items") or [], payment_method=payment_method)
        else:
            refused = StaffService.phone_order_refusals(order_data.get("items") or [])
        if refused and refuse_unavailable:
            StaffService._raise_phone_order_refusal(refused)

        courtesy_entry = apply_courtesy(
            order_items, user_id=client_id, at=get_utc_now(), is_subscription_order=False, claim=claim
        )
        subtotal = sum((row["total_price"] for row in order_items), Decimal("0"))

        if delivery_address is not None:
            from business_app.services.delivery_service import DeliveryService

            delivery_fee = DeliveryService().order_delivery_fee(delivery_address, subtotal)
        else:
            delivery_fee = Decimal(str(order_data.get("delivery_fee", 0)))

        # Phone orders carried NO discount term at all until the total was
        # collapsed onto `compute_order_total` (design spec §4.6). The three
        # discount fields are published as explicit zeros rather than omitted so
        # the operator quote, `create_phone_order` and a self-service order all
        # describe a basket with the SAME set of fields — and so the loyalty-tier
        # discount has one place to be filled in, not three.
        discount_amount = Decimal("0.00")
        loyalty_discount = Decimal("0.00")
        tier_discount = Decimal("0.00")
        if payment_method is not None:
            # The SAME expression `create_order` charges with (order_service.py, the
            # `quote_tier_discount` + `clamp_tier_discount` pair), not a second one: whether the
            # tier applies is that one decision's to make, so a quote that hard-coded its own answer
            # could tell the customer one total while the order took another. Only reached when the
            # caller named the rail.
            from business_app.services.loyalty_service import LoyaltyService, clamp_tier_discount

            client = User.query.get(client_id)
            tier_discount = clamp_tier_discount(
                LoyaltyService()
                .quote_tier_discount(
                    client,
                    LoyaltyService.tier_discount_basis(order_items),
                    payment_method,
                    order_source=order_source,
                    is_subscription_order=False,
                )
                .amount,
                subtotal=subtotal,
                discount_amount=discount_amount,
                loyalty_discount=loyalty_discount,
            )

        return {
            "items": order_items,
            "contract": contract,
            "refused_product_ids": [result.product_id for result in refused],
            "courtesy_entry": courtesy_entry,
            "subtotal": subtotal,
            "delivery_fee": delivery_fee,
            "discount_amount": discount_amount,
            "loyalty_discount": loyalty_discount,
            "tier_discount": tier_discount,
            "total_amount": compute_order_total(
                subtotal=subtotal,
                discount_amount=discount_amount,
                delivery_fee=delivery_fee,
                loyalty_discount=loyalty_discount,
                tier_discount=tier_discount,
            ),
        }

    @staticmethod
    def phone_order_contract(
        client_id: int, order_data: Dict[str, Any], delivery_address: Optional[Dict[str, Any]] = None
    ) -> Optional[Any]:
        """The contract a staff-placed order is priced and charged under: the one bound to its delivery address
        (spec 2026-12-07 §3). The sales agent's order names the outlet's address in ``delivery_address``; the
        operator's carries ``delivery_address_id`` in the payload. No address, no contract."""
        from business_app.services.corporate_contract_service import CorporateContractService

        address_id = (delivery_address or {}).get("delivery_address_id") or order_data.get("delivery_address_id")
        return CorporateContractService().contract_for_delivery(client_id, address_id)

    @staticmethod
    def phone_order_refusals(items: List[Dict[str, Any]]) -> List[Any]:
        """🔴 THE rule a phone order refuses a product on (spec 2026-11-18 §6.20, [C20]): the products of ``items``
        that cannot go on a phone order now, every line of one product summed, in first-seen order, as the
        ``InventoryCheckResult`` that refused each.

        A product not for sale is refused whatever it is; an accessory when less is left to sell than asked (the
        ``check_product_availability`` answer ``create_order`` gets too). Water's stock is never checked on the
        phone [C20]. :meth:`price_phone_order` refuses the operator's phone order on this (the sales agent's order is
        placed through ``create_order``, so its quote refuses on :meth:`create_order_refusals`); the operator's price
        list publishes it per line (``phone_orderable``), so the screen and the refusal cannot disagree.
        """
        from business_app.models.product import Product
        from business_app.services.inventory_service import get_inventory_service
        from business_app.services.stock_ownership import is_van_stock_owned

        needs: Dict[int, int] = {}
        for item in items or []:
            product_id = int(item["product_id"])
            needs[product_id] = needs.get(product_id, 0) + int(item.get("quantity", 1))
        products = {product.id: product for product in Product.query.filter(Product.id.in_(needs)).all()}
        inventory = get_inventory_service()
        refused = []
        for product_id, quantity in needs.items():
            product = products.get(product_id)
            if product is None or (product.is_active and not is_van_stock_owned(product)):
                continue
            result = inventory.check_product_availability(product_id, quantity)
            if not result.is_available:
                refused.append(result)
        return refused

    @staticmethod
    def create_order_refusals(items: List[Dict[str, Any]], *, payment_method: Optional[str]) -> List[Any]:
        """🔴 What ``OrderService.create_order`` refuses this basket on, for the quote of an order it will place (the
        sales agent's, spec 2026-11-18 §6.20): its stock gate, ``OrderService.stock_availability`` on the rail's
        ``is_cash`` (tracked water at 0; a marking-code product's empty pool on a non-cash rail), and a product not
        for sale whatever the rail (``phone_order_refusals``' answer for it, which ``create_order`` refuses too). One
        ``InventoryCheckResult`` per refused product.

        ``payment_method`` None (a quote before the rail step) is judged on cash, the rail that gates the fewest lines:
        the answer the visit's ``is_in_stock`` marks publish (``VisitService.stock_availability``).
        """
        from business_app.services.order_service import OrderService

        lines = [{"product_id": int(item["product_id"]), "quantity": int(item.get("quantity", 1))} for item in items]
        is_cash = payment_method is None or payment_method == PaymentMethod.CASH.value
        refused = {
            result.product_id: result
            for result in OrderService().stock_availability(lines, is_cash=is_cash)
            if not result.is_available
        }
        for result in StaffService.phone_order_refusals(lines):
            refused.setdefault(result.product_id, result)
        return list(refused.values())

    @staticmethod
    def _raise_phone_order_refusal(refused: List[Any]) -> None:
        """Raise the refusal for ``phone_order_refusals``' answer: not for sale first (``ORDER_PRODUCT_UNAVAILABLE``,
        the code ``create_order`` uses), else every short product (``ORDER_STOCK_UNAVAILABLE``)."""
        from business_app.models.product import Product

        products = {p.id: p for p in Product.query.filter(Product.id.in_([r.product_id for r in refused])).all()}
        inactive = next((products[r.product_id] for r in refused if not products[r.product_id].is_active), None)
        if inactive is not None:
            raise ValidationError(
                f"Product {inactive.name} is not available",
                details={"product_id": inactive.id, "product_name": inactive.name},
                error_code="ORDER_PRODUCT_UNAVAILABLE",
            )
        from business_app.services.order_service import inventory_check_failed_message

        raise ValidationError(
            inventory_check_failed_message([f"{products[r.product_id].name}: {r.reason}" for r in refused]),
            error_code="ORDER_STOCK_UNAVAILABLE",
            details={
                "products": [
                    {"product_id": r.product_id, "requested": r.requested_quantity, "available": r.available_quantity}
                    for r in refused
                ]
            },
        )

    @staticmethod
    def parse_phone_order_method(raw: Any) -> Optional[PaymentMethod]:
        """THE one parse of a phone order's payment method, for the operator's quote and the order alike.

        Case, whitespace and the legacy ``card`` alias fold through ``normalize_payment_method``, so
        "Cash" is cash on both halves. Anything else (an unknown word, a JSON list, dict or number)
        is None: the quote prices it as "no method yet", and :meth:`create_phone_order` gives an
        explicit but unrecognised value no business-account default.
        """
        if not isinstance(raw, str):
            return None
        try:
            return normalize_payment_method(raw)
        except UnknownPaymentMethodError:
            return None

    @staticmethod
    def estimate_phone_order(
        client_id: int,
        order_data: Dict[str, Any],
        *,
        payment_method: Optional[str] = None,
        order_source: str,
        delivery_address: Optional[Dict[str, Any]] = None,
        price_list: bool = False,
    ) -> Dict[str, Any]:
        """READ-ONLY client-scoped quote for a phone-order basket.

        ``price_list=True`` is the operator's product list: one line per product, and a product that cannot go on
        a phone order now (:meth:`phone_order_refusals`) is published on its line as ``phone_orderable: false``
        instead of refusing the whole list. Every other quote refuses it, as the order would.

        The operator screen's money surface. It writes NOTHING — no order, no
        item, no reservation, no activity log — it only replays
        :meth:`price_phone_order`, the same call :meth:`create_phone_order`
        makes, so what the operator reads out and what the customer is charged
        cannot diverge.

        Deliberately NOT re-checked here: the delivery-address ownership guard
        and the COD cap. Those decide whether an order may be PLACED, not what
        it costs, and running them on a quote would make a read-only endpoint
        reject baskets the operator is still building.

        ``delivery_address`` is for a quote of an order ``create_order`` charges (the sales
        agent's): see :meth:`price_phone_order`. The operator's quote leaves it out.
        """
        client = User.query.get(client_id)
        if not client:
            raise NotFoundError("Client user not found", error_code="STAFF_CLIENT_NOT_FOUND")

        items_data = order_data.get("items") or []
        if not items_data:
            raise ValidationError("Order must contain at least one item", error_code="STAFF_ORDER_ITEMS_REQUIRED")

        from business_app.serializers.price_courtesy_serializers import (
            serialize_courtesy_status,
            serialize_price_courtesy,
        )
        from business_app.services.corporate_contract_service import PRICING_SOURCE_FALLBACK
        from business_app.services.price_change.courtesy import courtesy_status
        from business_app.services.price_change.publication import upcoming_price_block

        def _money(value):
            return None if value is None else float(value)

        def _upcoming(row):
            # Before a method is chosen a contract line is told nothing (the contract price may apply);
            # on a chosen method the line's own `pricing_source` decides (Click charges the catalogue).
            if payment_method is None:
                return upcoming_price_block(
                    row["product_id"], contract_price_at_checkout=row["contract_price_at_checkout"]
                )
            return upcoming_price_block(row["product_id"], pricing_source=row["pricing_source"])

        pricing = StaffService.price_phone_order(
            client_id,
            order_data,
            payment_method=payment_method,
            order_source=order_source,
            delivery_address=delivery_address,
            refuse_unavailable=not price_list,
        )
        refused = set(pricing["refused_product_ids"])
        # A quote on a chosen method refuses what the order would (spec 2026-11-18 §6.5 W2); before the method is
        # picked the basket is quoted as today.
        if payment_method is not None:
            assert_method_allowed_for_basket(payment_method, paid_products(pricing["items"]))

        return {
            "client_id": client_id,
            "currency": "UZS",
            "items": [
                {
                    "product_id": row["product_id"],
                    "product_name": row["product_name"],
                    "quantity": row["quantity"],
                    "unit_price": float(row["unit_price"]),
                    "discount_amount": _money(row.get("discount_amount")),
                    "courtesy_quantity": row.get("courtesy_quantity"),
                    "courtesy_unit_price": _money(row.get("courtesy_unit_price")),
                    "regular_quantity": row.get("regular_quantity"),
                    "total_price": float(row["total_price"]),
                    "is_contract_price": row["pricing_source"] != PRICING_SOURCE_FALLBACK,
                    "upcoming_price": _upcoming(row),
                    **({"phone_orderable": row["product_id"] not in refused} if price_list else {}),
                }
                for row in pricing["items"]
            ],
            "subtotal": float(pricing["subtotal"]),
            "delivery_fee": float(pricing["delivery_fee"]),
            "discount_amount": float(pricing["discount_amount"]),
            "loyalty_discount": float(pricing["loyalty_discount"]),
            "tier_discount": float(pricing["tier_discount"]),
            "total_amount": float(pricing["total_amount"]),
            "price_courtesy": serialize_price_courtesy(pricing["courtesy_entry"]),
            "courtesy_status": serialize_courtesy_status(courtesy_status(client_id, at=get_utc_now())),
        }

    @staticmethod
    def resolve_phone_order_method(
        client: User, order_data: Dict[str, Any], coverage: Dict[str, Any]
    ) -> Optional[PaymentMethod]:
        """THE method a phone order is charged on: the explicit parse; when no method was sent at all,
        ``BUSINESS_ACCOUNT`` for a qualifying workplace. An explicit but unrecognised method stays None.
        ``coverage`` is the method-less `price_phone_order` answer (its lines and the address's contract)."""
        from business_app.services.corporate_contract_service import CorporateContractService

        raw = order_data.get("payment_method")
        payment_method = StaffService.parse_phone_order_method(raw)
        if payment_method is None and not raw:
            if CorporateContractService().order_qualifies_for_business_account(
                user=client, order_items=coverage["items"], contract=coverage["contract"]
            ):
                return PaymentMethod.BUSINESS_ACCOUNT
        return payment_method

    @staticmethod
    def requote_phone_order(client_id: int, order_data: Dict[str, Any]) -> Dict[str, Any]:
        """The quote a refused phone order is redrawn with: priced on the method the retry is charged on (the
        default a qualifying workplace gets included), so posting its total back is accepted."""
        client = User.query.get(client_id)
        if not client:
            raise NotFoundError("Client user not found", error_code="STAFF_CLIENT_NOT_FOUND")
        coverage = StaffService.price_phone_order(client_id, order_data, order_source="phone")
        payment_method = StaffService.resolve_phone_order_method(client, order_data, coverage)
        return StaffService.estimate_phone_order(
            client_id,
            order_data,
            payment_method=payment_method.value if payment_method is not None else None,
            order_source="phone",
        )

    @staticmethod
    def create_phone_order(operator_id: int, client_id: int, order_data: Dict[str, Any]) -> Order:
        """
        Create an order on behalf of a client (phone order by operator).

        Args:
            operator_id: ID of the operator creating the order
            client_id: ID of the client user
            order_data: Dict with order details (items, delivery_address_id, etc.)

        Returns:
            Created Order object

        Raises:
            NotFoundError: If client not found
            ValidationError: If order data is invalid
        """
        from business_app.services.price_change.honest_confirm import assert_expected_total, parse_expected_total

        expected_total = parse_expected_total(order_data.get("expected_total"))

        client = User.query.get(client_id)
        if not client:
            raise NotFoundError("Client user not found", error_code="STAFF_CLIENT_NOT_FOUND")

        items_data = order_data.get("items", [])
        if not items_data:
            raise ValidationError("Order must contain at least one item", error_code="STAFF_ORDER_ITEMS_REQUIRED")

        delivery_address_id = order_data.get("delivery_address_id")

        # Five of the six order-creation paths re-check that the delivery
        # address belongs to the order's user; this one did not. The FK
        # guarantees the row exists, not who owns it, and
        # `assert_order_address_for_status` checks PRESENCE only
        # (business_app/utils/state_validators.py:101-126). Unreachable from the
        # operator's own screen — which only lists this client's addresses — but
        # reachable by a direct API call or a script, and an order carrying
        # someone else's address silently breaks place-scoped COD collection
        # (plan Q5/E16). Same predicate as
        # OrderService.get_user_and_address_for_order (order_service.py:547-553).
        # MUST run before the COD cap call below: an unowned address must never
        # seed the place arm of validate_customer_can_use_cod.
        if delivery_address_id is not None:
            owned_address = UserAddress.query.filter_by(
                id=delivery_address_id,
                user_id=client_id,
            ).first()
            if owned_address is None:
                raise ValidationError(
                    "Delivery address does not belong to this client",
                    error_code="STAFF_INVALID_DELIVERY_ADDRESS",
                )
            # The delivery zone (owner 2026-12-14, decisions 1 and 6): a phone order is never placed for an address
            # the zone refuses. Before the COD cap, pricing, the courtesy claim and any row, so nothing is written.
            ensure_address_in_delivery_zone(owned_address)

        from business_app.services.corporate_contract_service import CorporateContractService

        corporate_service = CorporateContractService()
        # Coverage first (spec 2026-10-09 §4.2): the business-account default and its validator
        # read each line's contract_id / contract_product_price_id, which do not depend on the method.
        coverage = StaffService.price_phone_order(client_id, order_data, order_source="phone")
        coverage_lines = coverage["items"]

        # The basket's accessory rows, before the courtesy claim and the order rows (spec §6.20, lock order step 2):
        # the claim pricing below re-checks availability under them, and the commit releases them.
        from business_app.services.inventory_service import InventoryService

        InventoryService.lock_accessory_rows(items_data)

        # Map payment method: the SAME parse the operator's order-estimate route makes.
        payment_method_str = order_data.get("payment_method")
        payment_method = StaffService.parse_phone_order_method(payment_method_str)
        if payment_method == PaymentMethod.CASH:
            from business_app.services.cash_collection_service import CashCollectionService

            # Two-armed cap (spec 5.5): the client's cluster AND the destination
            # place group. `delivery_address_id` is resolved above from
            # order_data; None / ungrouped degrades to the person arm.
            CashCollectionService().validate_customer_can_use_cod(client_id, delivery_address_id=delivery_address_id)
        if payment_method == PaymentMethod.BUSINESS_ACCOUNT:
            corporate_service.validate_business_account_order(
                user=client,
                order_items=coverage_lines,
                contract=coverage["contract"],
            )

        # The method the order is charged on: the explicit choice, else the qualifying workplace's default.
        payment_method = StaffService.resolve_phone_order_method(client, order_data, coverage)
        # The basket's rule (spec 2026-11-18 §6.5 W2): a basket holding a cash-only product takes only the cash rail.
        assert_method_allowed_for_basket(payment_method, paid_products(coverage_lines))

        # Then the price, on the method the order will carry. The pricing lives in
        # `price_phone_order`, the SAME call the operator's order-estimate endpoint makes (with the
        # same order_source="phone"), so the figure quoted on the phone and the figure charged
        # here are one expression. Do NOT re-inline this loop.
        pricing = StaffService.price_phone_order(
            client_id,
            order_data,
            payment_method=payment_method.value if payment_method is not None else None,
            order_source="phone",
            claim=True,
        )
        # The honest confirm: the total the operator read out is the total this order charges. A refusal rolls the
        # whole write back (the claim's locks with it).
        assert_expected_total(expected_total, pricing["total_amount"])
        order_items = pricing["items"]
        subtotal = pricing["subtotal"]
        delivery_fee = pricing["delivery_fee"]
        total_amount = pricing["total_amount"]
        # Written onto the row rather than left to the column default, so the
        # order states the same breakdown the operator was quoted.
        discount_amount = pricing["discount_amount"]
        loyalty_discount = pricing["loyalty_discount"]
        tier_discount = pricing["tier_discount"]

        # ARCH-006: phone orders open as CONFIRMED, so the address + staff
        # creator invariants must hold before insert.
        assert_order_creator_for_source(
            order_source="phone",
            created_by_staff_id=operator_id,
        )

        # Create order
        order = Order(
            user_id=client_id,
            status=OrderStatus.CONFIRMED,
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            discount_amount=discount_amount,
            loyalty_discount=loyalty_discount,
            tier_discount=tier_discount,
            total_amount=total_amount,
            delivery_address_id=delivery_address_id,
            contract_id=pricing["contract"].id if pricing["contract"] is not None else None,
            payment_method=payment_method,
            delivery_notes=order_data.get("delivery_notes"),
            order_source="phone",
            created_by_staff_id=operator_id,
        )
        assert_order_address_for_status(order, OrderStatus.CONFIRMED)

        db.session.add(order)
        db.session.flush()

        # Add order items
        for item_data in order_items:
            order_item = OrderItem.from_priced_line(order.id, item_data)
            db.session.add(order_item)
        db.session.flush()

        # The courtesy the pricing claimed is this order's now, in the claim's own transaction.
        if pricing["courtesy_entry"] is not None:
            from business_app.services.price_change.courtesy import mark_used

            mark_used(pricing["courtesy_entry"], order)

        # Ensure order pool/accept flows always have a delivery record.
        delivery = Delivery(
            order_id=order.id,
            delivery_person_id=None,
            status=DeliveryStatus.SCHEDULED,
            scheduled_date=order.delivery_date or datetime.now(timezone.utc),
            scheduled_time_slot=window_slot_label(order.delivery_window_start, order.delivery_window_end),
        )
        db.session.add(delivery)

        # Reserve corporate prepayment units on order creation.
        CorporateContractService().reserve_for_order(order.id, actor_user_id=operator_id)

        db.session.commit()

        from business_app.services.payment_service import PaymentService

        PaymentService().initialize_order_payment(order.id, actor_user_id=operator_id)
        db.session.refresh(order)

        # A try-out customer's first order picks up their trial bottles (spec 2026-12-08 §1.2). It never raises.
        from business_app.services.tryout_service import TryoutService

        TryoutService.on_order_placed(order.id)

        # Log activity
        StaffService._log_activity(
            user_id=operator_id,
            action=STAFF_ACTIONS["ORDER_CREATED"],
            entity_type="order",
            entity_id=order.id,
            metadata_={
                "client_id": client_id,
                "order_source": "phone",
                "total_amount": float(total_amount),
            },
        )

        current_app.logger.info(f"Phone order {order.id} created by operator {operator_id} for client {client_id}")

        return order

    @staticmethod
    def get_recent_operator_orders(operator_id: int, limit: int = 20) -> List[Order]:
        """
        Get recent orders created by an operator.

        Args:
            operator_id: Staff operator user id
            limit: Max orders to return

        Returns:
            List of Order models ordered by newest first
        """
        return (
            Order.query.options(
                joinedload(Order.user),
            )
            .filter_by(created_by_staff_id=operator_id)
            .order_by(Order.created_at.desc())
            .limit(limit)
            .all()
        )

    @staticmethod
    def add_client_address(
        user_id: int, address_data: Dict[str, Any], *, confirm_duplicate: bool = False
    ) -> UserAddress:
        """
        Add an address for a customer user. A point within the duplicate radius of one of the customer's saved
        addresses is refused with a 409 naming it, unless `confirm_duplicate` (there is no Move offer for staff).

        Args:
            user_id: Target customer user id
            address_data: Address payload from staff bot/API
            confirm_duplicate: The operator confirmed the duplicate question

        Returns:
            Created UserAddress model
        """
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

        # Enforce the delivery-zone SSOT before persisting any coordinate.
        ensure_within_delivery_zone(address_data.get("latitude"), address_data.get("longitude"))
        assert_not_duplicate(
            user_id,
            address_data.get("latitude"),
            address_data.get("longitude"),
            apartment_number=address_data.get("apartment_number"),
            confirmed=confirm_duplicate,
        )

        address = UserAddress(
            user_id=user_id,
            title=address_data.get("title", "Home"),
            full_address=address_data.get("full_address", ""),
            street_address=address_data.get("street_address", ""),
            city=address_data.get("city", "Tashkent"),
            district=address_data.get("district"),
            latitude=address_data.get("latitude"),
            longitude=address_data.get("longitude"),
            delivery_instructions=address_data.get("delivery_notes", address_data.get("delivery_instructions")),
        )

        db.session.add(address)
        db.session.commit()
        return address

    @staticmethod
    def get_client_addresses(user_id: int) -> List[UserAddress]:
        """
        Return all addresses for a customer user.

        Args:
            user_id: Target customer user id

        Returns:
            List of address models
        """
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

        return UserAddress.query.filter_by(user_id=user_id).all()

    @staticmethod
    def phone_order_block(user: User) -> Optional[str]:
        """Why an operator cannot place a phone order for this customer, or None when one can be placed.

        `"entity_subtype_unassigned"`: an entity customer with no subtype (the admin assigns it first).
        `get_client_payment_methods` branches on this, and the operator search publishes it, so the button
        and the refusal read one rule: `OrderService.entity_subtype_unassigned`, the predicate the order write's
        `customer_order_refusal` raises on.
        """
        from business_app.services.order_service import OrderService

        if OrderService.entity_subtype_unassigned(user):
            return PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED
        return None

    @staticmethod
    def get_client_payment_methods(
        user_id: int,
        delivery_address_id: Optional[int] = None,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Return debt-aware payment methods for an operator-created customer order.

        ``delivery_address_id`` is optional: supply the destination address and
        the COD cap's PLACE arm is evaluated too (spec 5.5), so the operator's
        menu matches what ``create_phone_order`` will actually accept. Omitted
        (or ungrouped) ⇒ person arm only, exactly as before, and no Bank Transfer (spec 2026-12-15 D18).

        ``items`` is the basket being built (``parse_basket_items_query``): the
        basket rule narrows the menu last (spec 2026-11-18 §6.4), and
        ``basket_restricted`` says it took a method off, so the bot can blame
        an empty menu on the basket (``no_rails_basket``).

        The static rows (cash, click) are
        ``shared/payment_methods.CUSTOMER_SELECTABLE_METHODS`` minus
        ``business_account``, which is added below only when the address is bound.
        """
        from business_app.services.basket_rules import filter_menu_for_items

        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.corporate_contract_service import CorporateContractService

        entity_subtype_value = (
            user.entity_subtype.value
            if user.entity_subtype is not None and hasattr(user.entity_subtype, "value")
            else user.entity_subtype
        )

        # Entity users with no subtype assigned cannot place orders. Surface a
        # clear restriction flag so admin UI can show "assign subtype first".
        if StaffService.phone_order_block(user) == PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED:
            return {
                "customer_id": user_id,
                "entity_subtype": None,
                "available_methods": [],
                "payment_restrictions": {
                    "cod_restricted": True,
                    "cod_restriction_reason": PHONE_ORDER_BLOCK_ENTITY_SUBTYPE_UNASSIGNED,
                    "requires_subtype_assignment": True,
                    "active_cod_debt_count": 0,
                    "available_prepayment_balance": 0.0,
                },
                "has_business_account": False,
                "basket_restricted": False,  # the menu is empty before any basket
            }

        methods = [
            {
                "method": PaymentMethod.CASH.value,
                "name": "Cash on Delivery",
                "description": "Pay with cash when the order is delivered",
            },
            {
                "method": PaymentMethod.CLICK.value,
                "name": "Click",
                "description": "Pay with Click wallet or linked card",
            },
        ]

        # Business Account availability — single source of truth.
        corporate_balances = CorporateContractService().get_business_account_balances(
            user, delivery_address_id=delivery_address_id
        )
        if corporate_balances:
            methods.append(
                {
                    "method": PaymentMethod.BUSINESS_ACCOUNT.value,
                    "name": "Business Account",
                    "description": "Charge the active corporate prepayment balance",
                    "is_default": True,
                }
            )

        cod_context = CashCollectionService().get_cod_restriction_context(
            user_id, delivery_address_id=delivery_address_id
        )
        # Grocery stores are exempt from the COD restriction cap (already
        # enforced in get_cod_restriction_context).
        if cod_context["cod_restricted"]:
            methods = [method for method in methods if method["method"] != PaymentMethod.CASH.value]
        methods, basket_restricted = filter_menu_for_items(methods, items)

        return {
            "customer_id": user_id,
            "entity_subtype": entity_subtype_value,
            "available_methods": methods,
            "payment_restrictions": cod_context,
            "has_business_account": bool(corporate_balances),
            "basket_restricted": basket_restricted,
        }

    @staticmethod
    def search_users(query_text: str, search_type: str = "phone") -> List[User]:
        """
        Search users by phone or name.

        Args:
            query_text: Search query
            search_type: 'phone' or 'name'

        Returns:
            List of matching User objects (max 20 results)
        """
        if not query_text or len(query_text) < 2:
            raise ValidationError(
                "Search query must be at least 2 characters", error_code="STAFF_SEARCH_QUERY_TOO_SHORT"
            )

        if search_type == "phone":
            users = (
                User.query.filter(User.phone.ilike(f"%{query_text}%"), User.role == UserRole.CUSTOMER).limit(20).all()
            )
        elif search_type == "name":
            users = (
                User.query.filter(
                    or_(User.first_name.ilike(f"%{query_text}%"), User.last_name.ilike(f"%{query_text}%")),
                    User.role == UserRole.CUSTOMER,
                )
                .limit(20)
                .all()
            )
        else:
            raise ValidationError("search_type must be 'phone' or 'name'", error_code="STAFF_SEARCH_TYPE_INVALID")

        return users

    @staticmethod
    def search_cod_collection_users(query_text: str, search_type: str = "phone") -> List[User]:
        """Search COD collection targets by phone or name without role restrictions.

        Phone search uses ILIKE substring on the canonical phone column (typing
        ``9012`` matches ``+998901234567``). Name search expands the query into
        Latin↔Cyrillic variants via the ``transliterate`` package so a staff
        member typing ``Aziz`` matches a customer stored as ``Азиз`` and vice
        versa. ILIKE is case-insensitive in PostgreSQL.
        """
        normalized_query = (query_text or "").strip()
        if not normalized_query:
            raise ValidationError(
                "Search query must be at least 2 characters", error_code="STAFF_SEARCH_QUERY_TOO_SHORT"
            )
        # Short numeric queries (1–3 digits) are unambiguously user-ID lookups
        # for direct service / admin callers. The bot's `detect_search_type`
        # routes ≥4-digit numeric input to phone substring search via the
        # `search_type='phone'` branch below, so this short-circuit only fires
        # for callers passing tiny numeric strings — matching the behavior
        # asserted by `test_cod_collection_search_accepts_single_digit_user_id_query`.
        if normalized_query.isdigit() and len(normalized_query) < 4:
            return User.query.filter(User.id == int(normalized_query)).limit(20).all()
        if len(normalized_query) < 2:
            raise ValidationError(
                "Search query must be at least 2 characters", error_code="STAFF_SEARCH_QUERY_TOO_SHORT"
            )

        if search_type == "phone":
            users = (
                User.query.filter(
                    User.phone.ilike(f"%{normalized_query}%"),
                )
                .limit(20)
                .all()
            )
        elif search_type == "name":
            # Multi-word + Latin↔Cyrillic matching is owned by
            # business_app/utils/user_search.py so the admin UI's user search
            # resolves a typed name exactly the way this does.
            name_clause = build_name_match_clause(normalized_query)
            if name_clause is None:
                return []
            users = User.query.filter(name_clause).limit(20).all()
        else:
            raise ValidationError("search_type must be 'phone' or 'name'", error_code="STAFF_SEARCH_TYPE_INVALID")

        return users

    @staticmethod
    def search_customers_for_cod_collection(
        query_text: str,
        search_type: str = "phone",
        *,
        only_with_open_cod: bool = True,
    ) -> List[Dict[str, Any]]:
        """Search users and attach COD debt summary for collection workflows.

        🔴 THE ROW IS THE COLLECT SCOPE (A6/R-A, R-B). This search feeds the
        ADMIN cash-collection modal's customer dropdown
        (``api/admin.py:12243``) as well as the staff bot, so the same rule that
        governs the driver's debtor list governs it: the figure a row advertises
        must be the figure collecting from that row settles.

        Before this, every row was built from the RAW per-account statement and
        filtered on the person's OWN ``active_cod_debt_count`` — the exact
        per-person gate Plan E R1 removed everywhere else. Two measured
        consequences on the A6 rows:

        * Alice's row read ``(2 debts, 25 000)`` where the collection settles
          ``(3, 45 000)``;
        * a debt-free coworker standing at an indebted workplace returned **zero
          rows**, so the admin could not select the very person holding the
          office's cash.

        Both halves now come from :func:`resolve_collect_scope` — the one
        decision the admin modal itself posts with. Gate OFF ⇒ the raw engine
        figures, verbatim (plan C0).
        """
        users = StaffService.search_cod_collection_users(query_text, search_type)

        from business_app.services.bottle_tracking_service import BottleTrackingService
        from business_app.services.cash_collection_service import CashCollectionService

        cash_collection_service = CashCollectionService()
        gate_on = bool(current_app.config.get("PLACE_COD_COLLECTION_ENABLED"))
        staff_service = StaffService()
        bottles_out = BottleTrackingService.customer_bottles_out([user.id for user in users])
        items: List[Dict[str, Any]] = []
        for user in users:
            if gate_on:
                statement = staff_service.get_customer_cod_statement_for_admin(user.id)
                scope = statement["collect_scope"]
                debt_count = scope["debt_count"]
                outstanding = scope["amount"]
            else:
                statement = cash_collection_service.get_customer_cod_statement(user.id)
                debt_count = statement["active_cod_debt_count"]
                outstanding = statement["total_outstanding_amount"]
            if only_with_open_cod and debt_count <= 0:
                continue

            items.append(
                {
                    "id": user.id,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "phone": user.phone,
                    "address_count": len(user.addresses) if hasattr(user, "addresses") and user.addresses else 0,
                    "order_count": len(user.orders) if hasattr(user, "orders") and user.orders else 0,
                    "active_cod_debt_count": debt_count,
                    "total_outstanding_amount": outstanding,
                    "cod_restricted": statement["cod_restricted"],
                    "bottle_place_balance": bottles_out[user.id],
                }
            )

        return items

    def get_customer_cod_statement_for_staff(self, customer_id: int) -> Dict[str, Any]:
        """The engine's COD statement, plus THE collect ceiling for each place.

        🔴 A6/R-B — THE OTHER END OF THE ROW==CEILING SEAM. Do not inline this
        arithmetic into the staff bot.

        The driver's debtor row is composed by
        :meth:`paginate_cod_debtors_for_staff` as the person's own cluster debt
        UNION their place's debt. The staff bot cannot reproduce that union from
        the raw engine statement: ``places[].place_open_cod_debt_total`` is the
        place's WHOLE debt, and nothing in the payload says how much of it the
        cluster already owns — so the bot combined the two figures with a
        ``max``, and ``max(25k, 25k, 35k)`` is 35 000 where the row (and the
        settlement) is 45 000. This method publishes the union itself, computed
        by the SAME :func:`collectible_cod_total` the row calls, so the bot has
        a figure to READ instead of one to recompose.

        ``place_collect_ceiling_amount`` is what one standalone collection
        posted by this customer AT that place can settle: ring 1 (the place, any
        owner) ∪ ring 2 (their own cluster) —
        ``cash_collection_service.py:3503-3511``. Anything above it is a genuine
        surplus, which is what makes the driver's overpayment copy true.

        🔴 A PLACE IS ONLY PUBLISHED WHEN THE ENGINE WILL HONOUR IT. The ceiling
        above is the union a PLACE-scoped post settles, so it may only be
        published for a place the engine actually resolves to PLACE scope for
        this customer. It does not for a grocery account, whose contract-mirrored
        cash is forced to personal scope — and the union was published for it
        anyway, which is instance #4 of the show-vs-settle defect (see
        :func:`place_widening_applies`, which is the one call both display halves
        now gate on).

        Gate OFF ⇒ the engine's payload is returned untouched, so the rollback
        path is a true no-op (plan C0). The engine itself is never opened
        (plan C1): ``get_customer_cod_statement`` and ``get_place_cod_statement``
        are public readers and this is a composition over them.
        """
        from business_app.services.cash_collection_service import CashCollectionService

        cash_service = CashCollectionService()
        statement = cash_service.get_customer_cod_statement(customer_id)
        if not current_app.config.get("PLACE_COD_COLLECTION_ENABLED"):
            return statement
        return self._publish_place_ceilings(cash_service, customer_id, statement, {})

    @staticmethod
    def _publish_place_ceilings(
        cash_service: Any,
        customer_id: int,
        payload: Dict[str, Any],
        place_statement_cache: Dict[int, Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Write THE collect ceiling onto each of ``payload["places"]`` the engine will honour; returns ``payload``.

        ``payload`` is a customer statement or its ``CashCollectionService.get_cluster_collect_basis`` subset (the
        loop reads only those keys). ``place_statement_cache`` maps ``place_group_id`` to its
        ``get_place_cod_statement`` — the place's debt is the same whoever asks, so a caller resolving several
        customers in one request (:meth:`prior_debt_by_customer`) reads each place once. The caller honours
        ``PLACE_COD_COLLECTION_ENABLED``.
        """
        from business_app.services.customer_link_service import CustomerLinkService

        places = payload.get("places") or []
        if not places:
            return payload

        cluster_ids = CustomerLinkService().get_cluster_user_ids(customer_id)
        # Both halves of the person's OWN debt, cluster-wide and DELIVERED-only —
        # the identical definition the debtor row is collapsed from
        # (cash_collection_service.py:1544-1561 vs :1935-1944 / :1995).
        cluster_total = float(payload.get("cluster_delivered_outstanding_amount") or 0)
        cluster_count = int(payload.get("active_cod_debt_count") or 0)
        for place in places:
            group_id = place.get("place_group_id")
            # 🔴 ASK THE ENGINE FIRST (:func:`place_widening_applies`). A grocery
            # account is FORCED to personal scope, so a post at this very address
            # settles only its own debt; publishing a place ceiling for it would
            # advertise a coworker's debt no lap can ever pay. Publishing NOTHING
            # is how this payload already spells "degrade": its one consumer,
            # :func:`resolve_collect_scope` (published to the bot as
            # `collectible_now` / `collect_scope_address_id` and to the admin as
            # `collect_scope`), treats an absent ceiling as "cluster-scoped, no
            # address", dropping the figure and the address TOGETHER. So the fix
            # needs no new key and no new branch anywhere.
            if not place_widening_applies(cash_service, customer_id, place.get("address_id")):
                continue
            place_items = []
            if group_id:
                if int(group_id) not in place_statement_cache:
                    place_statement_cache[int(group_id)] = cash_service.get_place_cod_statement(int(group_id))
                place_items = place_statement_cache[int(group_id)]["items"]
            ceiling, ceiling_count = collectible_cod_total(
                cluster_total=cluster_total,
                cluster_debt_count=cluster_count,
                place_items=place_items,
                cluster_user_ids=cluster_ids,
            )
            place["place_collect_ceiling_amount"] = ceiling
            place["place_collect_ceiling_debt_count"] = ceiling_count
        return payload

    def prior_debt_by_customer(self, customer_ids: Iterable[Optional[int]]) -> Dict[Optional[int], Dict[str, Any]]:
        """What 💸 Collect would offer each customer now — the driver card's prior-debt line (spec 2026-12-11 §1).

        ``{customer_id: {"amount": float, "debt_count": int, "scope_type": "place" | "cluster"}}``, each the
        :func:`resolve_collect_scope` answer the collect screen publishes as ``collectible_now``
        (:meth:`get_customer_cod_statement_with_collect_scope`), composed from the same basis and the same
        :meth:`_publish_place_ceilings` under the same ``PLACE_COD_COLLECTION_ENABLED`` gate — so the card can never
        name a figure Collect would not offer. DELIVERED-only, so a stop's own order is never in it. Computed once per
        distinct customer, with one place-statement cache for the whole call. A ``None`` id (a row with no order)
        maps to the no-debt answer.
        """
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.cod_collect_ceiling import resolve_collect_scope

        cash_service = CashCollectionService()
        places_enabled = current_app.config.get("PLACE_COD_COLLECTION_ENABLED")
        place_statement_cache: Dict[int, Dict[str, Any]] = {}
        result: Dict[Optional[int], Dict[str, Any]] = {}
        for customer_id in dict.fromkeys(customer_ids):
            basis = None
            if customer_id is not None:
                basis = cash_service.get_cluster_collect_basis(customer_id)
                if places_enabled:
                    basis = self._publish_place_ceilings(cash_service, customer_id, basis, place_statement_cache)
            scope = resolve_collect_scope(basis)
            result[customer_id] = {
                "amount": scope["amount"],
                "debt_count": scope["debt_count"],
                "scope_type": scope["scope_type"],
            }
        return result

    def get_customer_cod_statement_with_collect_scope(self, customer_id: int) -> Dict[str, Any]:
        """The staff statement plus what Collect may offer now: `collectible_now` and `collect_scope_address_id`.

        Both come from `resolve_collect_scope`, the one decision the admin modal's `collect_scope` also publishes,
        so the driver's Collect button, the full and custom collect flows and the receipt read the figure and the
        scope the collection settles (a PENDING-only debt is listed in the statement and is 0 here). The bot
        derives no ceiling of its own (`CashCollectionHandler._collect_offer` reads these two fields).
        """
        from business_app.services.cod_collect_ceiling import resolve_collect_scope

        statement = self.get_customer_cod_statement_for_staff(customer_id)
        scope = resolve_collect_scope(statement)
        statement["collectible_now"] = scope["amount"]
        statement["collect_scope_address_id"] = scope["delivery_address_id"]
        return statement

    def get_customer_cod_statement_for_admin(self, customer_id: int) -> Dict[str, Any]:
        """The staff statement, plus the RESOLVED ``collect_scope`` the admin
        cash-collection modal must both DISPLAY and POST.

        🔴 THIRD INSTANCE OF ONE ROOT DEFECT. The admin modal decided its two
        halves in two places that never met: it posted
        ``places[0].address_id`` (``DeliveryReports.js:1310``) ⇒ PLACE scope,
        settling ring 1 ∪ ring 2, while displaying the RAW per-account
        ``total_outstanding_amount`` (``:1361``). The route behind it
        (``api/admin.py``) called the engine's ``get_customer_cod_statement``
        directly, so ``place_collect_ceiling_amount`` — composed only in
        :meth:`get_customer_cod_statement_for_staff` — never reached the admin
        at all. Measured on the A6 rows: shown **25 000**, posted address 2,
        true ceiling **45 000**; the admin collects the 25 000 they were shown,
        Alice still owes 10 000 and 10 000 of BOB's debt is paid. With a PENDING
        order present the displayed figure was 95 000 against the same 45 000.

        The fix is one resolution, :func:`resolve_collect_scope`, returning the
        posting scope and the offer together and published server-side: as ONE
        dict here for the admin, and as ``collectible_now`` /
        ``collect_scope_address_id`` for the staff bot
        (:meth:`get_customer_cod_statement_with_collect_scope`). The UI reads
        it — it does not recompose either half.

        WHY THIS IS A SEPARATE METHOD FROM THE STAFF ONE. The staff payload is
        pinned: gate OFF must be a verbatim pass-through with **no new fields**
        (plan C0, ``test_gate_off_leaves_the_row_and_the_ceiling_un_widened``);
        the staff route adds its two fields beside it
        (:meth:`get_customer_cod_statement_with_collect_scope`). The admin takes
        the same resolution as one ``collect_scope`` dict, its scope derived from
        "exactly one grouped place" — and it is published in BOTH gate states,
        because with the gate off the modal
        must still show the figure a cluster-scoped post settles rather than the
        PENDING-inclusive per-account headline.

        The engine is never opened (plan C1) — this is a composition over public
        readers, the technique task 4 and the P0 ceiling fix both used.
        """
        statement = self.get_customer_cod_statement_for_staff(customer_id)
        statement["collect_scope"] = resolve_collect_scope(statement)
        return statement

    def paginate_cod_debtors_for_staff(self, *, page: int = 1, per_page: int = 10) -> Dict[str, Any]:
        """The driver's COD debtor list: **USER ROWS ONLY**, each carrying the
        debt of the grouped places they belong to (plan E14 / owner rule 3).

        🔴 OWNER RULING A7 — NO PLACE ROW. Verbatim: *"in staff bot there won't
        be any 'office' row in debtors list. The debtors list only shows the
        users, and the office debt is included in each coworker's debt."* The
        engine's own paginator still emits a 🏢 row per indebted group
        (``paginate_users_with_open_cod_debts``) and is left byte-identical
        (plan C1); this staff-facing composition simply does not carry that
        family through, in EITHER gate state. Emitting it here while the bot has
        no handler for ``staff_cod_place_<id>`` would ship a dead button and
        inflate the pagination block with rows the driver can never see.

        Why the removal is capability-neutral: A7/R-F — the office's debt is
        collectible THROUGH A PERSON. Half 1 puts it on every existing
        coworker's row and half 2 synthesises a row for a coworker who owes
        nothing personally, so every doorway the 🏢 row offered has a person-row
        equivalent that leads to the SAME place-scoped settlement (ring 1 ∪
        ring 2). With the gate off the 🏢 row was navigation only — its buttons
        opened each member's own statement, which the list already lists.

        WHY THIS LIVES HERE AND NOT IN CashCollectionService: the allocation
        engine is frozen for Plan E (plan C1). Every input below is an existing
        PUBLIC reader, so the rule is expressible as a composition and the
        engine stays byte-identical. Do not "simplify" this by moving it into
        cash_collection_service.py.

        The rule: a debt at a shared workplace is EVERY coworker's (plan R3), so
        it must appear on every coworker's row. A member's OWN debt is already in
        their person row, so only items whose ``owner_user_id`` falls outside
        their cluster are added; otherwise the office order they placed
        themselves would be counted twice.

        Gate off => no widening and no synthesis: the engine's own person rows,
        in the engine's own order, so the rollback path is a true money no-op.

        TWO HALVES, and half 2 is the one that makes the rule real:
          1. widen the person rows that already exist;
          2. SYNTHESISE a row for a place member who owes nothing personally.
             Without (2) a driver who meets Bob, when only Alice owes, has no
             Bob row to tap and cannot collect the office's debt from him --
             which is the exact scenario R3 exists for.
        """
        from business_app.services.cash_collection_service import CashCollectionService

        cash_service = CashCollectionService()
        safe_page = max(1, int(page or 1))
        safe_per_page = max(1, min(int(per_page or 10), 100))

        # The same person-row set, in the same order, that the engine's own
        # paginator builds (cash_collection_service.py:1815) — one public reader,
        # so gate-on and gate-off can never disagree about who is on the list.
        person_rows = cash_service.list_users_with_open_cod_debts(limit=1000)
        if not current_app.config.get("PLACE_COD_COLLECTION_ENABLED"):
            return self._paginate_rows(person_rows, safe_page, safe_per_page)

        # NOT a list row any more (A7) — purely the set of indebted groups whose
        # debt the person rows must absorb. limit MUST match the engine's default
        # (cash_collection_service.py:1816) or the widened set would diverge from
        # the engine's own place set above 200 groups.
        place_rows = cash_service.get_place_cod_debtor_rows()

        # One statement fetch per indebted group, reused across every member.
        statements = {
            int(r["place_group_id"]): cash_service.get_place_cod_statement(int(r["place_group_id"])) for r in place_rows
        }
        if statements:
            groups_by_user = self._address_group_ids_by_user(list(statements.keys()))

            # ---- ONE definition of "person", shared by BOTH halves ---------
            # (invariant 3c) An earlier draft discovered half 1's groups through
            # row["member_user_ids"], which holds only the cluster members that
            # carry their OWN debt. A person whose only group-owning account is
            # the debt-free sibling therefore discovered no group in half 1 AND
            # was skipped as "already covered" in half 2, and the office's debt
            # vanished for them. Both halves now ask the same question.
            place_member_ids = {int(uid) for uid in groups_by_user}
            row_member_ids = {int(m) for r in person_rows for m in (r.get("member_user_ids") or [r["id"]])}
            all_ids = sorted(place_member_ids | row_member_ids)
            # Same ("c"/"u") key shape as the engine's own collapse
            # (cash_collection_service.py:1766-1768), so a person the engine
            # collapses into one row is one person here too. Plain FK select on
            # `users` -- C9 does not apply (no orders/payments join).
            canonical_by_user: Dict[int, Any] = {}
            if all_ids:
                canonical_by_user = {
                    int(r[0]): r[1]
                    for r in db.session.query(User.id, User.canonical_customer_id).filter(User.id.in_(all_ids)).all()
                }

            def _cluster_key(uid: int):
                canonical = canonical_by_user.get(int(uid))
                return ("c", int(canonical)) if canonical is not None else ("u", int(uid))

            place_members_by_key: Dict[Any, List[int]] = {}
            for uid in sorted(place_member_ids):
                place_members_by_key.setdefault(_cluster_key(uid), []).append(uid)

            # ---- the E7 seam: never advertise a total the collect flow refuses
            # A person row is a doorway to ONE screen, and that screen resolves
            # ONE place. `get_customer_cod_statement` puts every grouped address
            # of the cluster into `places` (cash_collection_service.py:1948-1952)
            # and `_resolve_scope_address_id` returns None whenever there is more
            # than one — since A7 removed the place screen, nothing can name a
            # place for the driver any more, so two places is always ambiguous.
            # With no address `_resolved_place` yields 0.0: the ceiling collapses
            # back to the person's own cluster debt, and a debt-free member gets
            # no Collect button at all. So for a cluster owning two or more
            # places we widen NOTHING and synthesise NOTHING. This is decision E7
            # ("ambiguity must not be guessed"), applied one screen earlier.
            #
            # ⚠️ A7 CONSEQUENCE, RECORDED RATHER THAN PAPERED OVER. This guard
            # used to be free: the 🏢 place row was still a route to that debt,
            # and tapping it set the place explicitly. That row is gone, so a
            # place ALL of whose members own a second grouped address is no
            # longer collectible from the staff bot at all — it must be settled
            # from the admin surface (`get_customer_cod_statement_for_admin`,
            # which resolves its own scope) or the second grouping removed.
            # Widening anyway would re-open the exact show-vs-settle split A6
            # and A7 exist to close, so the guard stays.
            owned_groups_by_key = self._owned_place_group_ids_by_cluster(canonical_by_user)

            def _place_is_unambiguous(key) -> bool:
                return len(owned_groups_by_key.get(key, ())) == 1

            # 🔴 ONE GATE, BOTH HALVES. `_place_items` is the only door either
            # half reaches a place's debt through, so gating it here is what
            # makes "never advertise a total the collect flow refuses" true by
            # construction rather than by two call sites remembering to ask.
            widening_gate: Dict[tuple, bool] = {}

            def _may_widen(customer_id: int, address_id: int) -> bool:
                """Memoised :func:`place_widening_applies` — the debtor list asks
                the same (person, place) question once per row and once per
                synthesised row, and each answer costs the engine a handful of
                SELECTs."""
                key = (int(customer_id), int(address_id))
                if key not in widening_gate:
                    widening_gate[key] = place_widening_applies(cash_service, customer_id, address_id)
                return widening_gate[key]

            def _place_items(customer_id: int, cluster: set) -> List[Dict[str, Any]]:
                """Every open-debt item at the indebted places this cluster
                belongs to, each group visited once — restricted to the places
                the ENGINE will actually settle from ``customer_id``.

                ``customer_id`` is the account the row is KEYED on, i.e. the one
                the collect flow posts as ``customer_id``, so the question asked
                here is byte-for-byte the one ``post_collection`` answers. It is
                not a property of the cluster: grocery-ness lives on the account
                (``User.is_grocery_store``), so a grocery member and an
                individual sibling of one person get different answers, and each
                row must ask for itself.
                """
                items: List[Dict[str, Any]] = []
                seen_groups = set()
                for member_id in sorted(cluster):
                    for group_id, address_id in (groups_by_user.get(member_id) or {}).items():
                        if group_id in seen_groups or group_id not in statements:
                            continue
                        seen_groups.add(group_id)
                        if not _may_widen(customer_id, address_id):
                            continue
                        items.extend(statements[group_id]["items"])
                return items

            def _foreign(customer_id: int, cluster: set) -> tuple:
                """(amount, count) of debt at this cluster's groups that is NOT
                already theirs — :func:`collectible_cod_total` with an empty own
                half. Excluding `owner_user_id in cluster` is the whole
                anti-double-count argument: a member's own office order is
                ALREADY in their person row (it is their Payment.user_id).

                Returns ``(0.0, 0)`` for an account the engine forces to personal
                scope, because `_place_items` hands it nothing — which is exactly
                what drops a grocery's synthesised row (half 2 skips a zero)."""
                return collectible_cod_total(
                    cluster_total=0.0,
                    cluster_debt_count=0,
                    place_items=_place_items(customer_id, cluster),
                    cluster_user_ids=cluster,
                )

            # ---- half 1: widen the rows that exist -------------------------
            for row in person_rows:
                if not _place_is_unambiguous(_cluster_key(row["id"])):
                    continue
                seed = {int(m) for m in (row.get("member_user_ids") or [row["id"]])}
                # The FULL cluster, not just the accounts carrying debt: a
                # debt-free linked sibling may be the ONLY account that OWNS the
                # office address, and without them this row discovers no group.
                cluster = set(seed)
                for uid in seed:
                    cluster.update(place_members_by_key.get(_cluster_key(uid), ()))
                # 🔴 A6/R-B: THE SAME FUNCTION the staff bot's collect ceiling
                # calls, via `get_customer_cod_statement_for_staff`. The row and
                # the ceiling are one calculation, not two that agree — two
                # agreeing expressions (a union here, a `max` there) is exactly
                # what shipped 45 000 on the row and refused it in the flow.
                row["total_outstanding_amount"], row["active_cod_debt_count"] = collectible_cod_total(
                    cluster_total=float(row["total_outstanding_amount"]),
                    cluster_debt_count=int(row["active_cod_debt_count"]),
                    place_items=_place_items(row["id"], cluster),
                    cluster_user_ids=cluster,
                )

            # ---- half 2: give the debt-free coworkers a row ----------------
            # Same `_cluster_key`, so a sibling half 1 has just widened through
            # is `covered` here and does NOT also get a row of her own.
            covered_keys = {_cluster_key(uid) for uid in row_member_ids}
            person_rows.extend(
                self._synthesise_debt_free_place_member_rows(
                    cash_service,
                    {
                        k: ids
                        for k, ids in place_members_by_key.items()
                        if k not in covered_keys and _place_is_unambiguous(k)
                    },
                    _foreign,
                )
            )

            # Widening AND synthesis move people up the list; re-sort ONCE,
            # after both, so the coworker holding the office's cash is not
            # stranded on page 3.
            person_rows.sort(key=lambda r: r["total_outstanding_amount"], reverse=True)

        return self._paginate_rows(person_rows, safe_page, safe_per_page)

    @staticmethod
    def _paginate_rows(rows: List[Dict[str, Any]], page: int, per_page: int) -> Dict[str, Any]:
        """In-memory page slice in the engine's own shape
        (``cash_collection_service.py:1818-1830``), shared by both gate states so
        ``total``/``pages`` can never describe a different list than ``items``.
        Inputs are already clamped by the caller."""
        total = len(rows)
        pages = (total + per_page - 1) // per_page
        start = (page - 1) * per_page
        return {
            "items": rows[start : start + per_page],
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total": total,
                "pages": pages,
            },
        }

    @staticmethod
    def _address_group_ids_by_user(group_ids: List[int]) -> Dict[int, Dict[int, int]]:
        """``{user_id: {address_group_id: address_id}}`` for the given groups.

        The ADDRESS rides along with the group because the widening gate
        (:func:`place_widening_applies`) asks the engine what scope a post at a
        concrete address resolves to — ``resolve_allocation_scope`` takes a
        ``delivery_address_id``, not a group. Carrying it here keeps that one
        extra column on the query the caller already issues instead of adding a
        second round trip. Iterating a value still yields group ids, which is all
        the arithmetic below needs.

        A user may own several addresses in one group; the lowest id wins, so the
        gate asks the same question twice for the same world.

        `addresses` has a SINGLE FK to `users`, so this join is unambiguous —
        the multi-FK gotcha (plan C9) applies to `orders`/`payments`, not here.
        """
        rows = (
            db.session.query(UserAddress.user_id, UserAddress.address_group_id, UserAddress.id)
            .filter(UserAddress.address_group_id.in_(group_ids))
            .distinct()
            .all()
        )
        out: Dict[int, Dict[int, int]] = {}
        for user_id, group_id, address_id in rows:
            by_group = out.setdefault(int(user_id), {})
            existing = by_group.get(int(group_id))
            if existing is None or int(address_id) < existing:
                by_group[int(group_id)] = int(address_id)
        return out

    @staticmethod
    def _owned_place_group_ids_by_cluster(canonical_by_user: Dict[int, Any]) -> Dict[Any, set]:
        """``{cluster_key: {address_group_id, ...}}`` — every place a cluster
        OWNS an address in, indebted or not.

        This is deliberately a DIFFERENT question from
        :meth:`_address_group_ids_by_user`, which answers "which of the INDEBTED
        groups does this account own an address in?" and feeds the arithmetic.
        This one answers "how many places will the driver's next screen have to
        choose between?", and the screen counts them ALL: `statement["places"]`
        is built from every grouped address of the cluster with no debt filter
        (``cash_collection_service.py:1948-1952``). A single debt-free second
        group is therefore enough to make the place ambiguous, so counting only
        the indebted ones here would silently re-open the mismatch the caller's
        guard exists to close.

        THE CLUSTER IS EXPANDED TO ITS FULL MEMBERSHIP FIRST. `canonical_by_user`
        covers only the accounts already in play — the debtors and the members of
        indebted groups — but the statement is built over
        ``CustomerLinkService.get_cluster_user_ids`` (`:1934`), i.e. every account
        sharing the canonical customer. A linked sibling who owns an address in a
        second, debt-free group appears in neither input set and would be missed,
        yet she is exactly what makes her own person's screen ambiguous.

        `users` → `addresses` is a SINGLE FK, so this join is unambiguous; the
        multi-FK gotcha (plan C9) is about `orders`/`payments`.
        """
        seeds = sorted(int(uid) for uid in canonical_by_user)
        if not seeds:
            return {}
        conditions = [User.id.in_(seeds)]
        canonicals = sorted({int(c) for c in canonical_by_user.values() if c is not None})
        if canonicals:
            conditions.append(User.canonical_customer_id.in_(canonicals))

        rows = (
            db.session.query(User.id, User.canonical_customer_id, UserAddress.address_group_id)
            .join(UserAddress, UserAddress.user_id == User.id)
            .filter(UserAddress.address_group_id.isnot(None), or_(*conditions))
            .distinct()
            .all()
        )
        out: Dict[Any, set] = {}
        for user_id, canonical, group_id in rows:
            # Same ("c"/"u") shape as the caller's `_cluster_key` and the
            # engine's own collapse (cash_collection_service.py:1766-1768).
            key = ("c", int(canonical)) if canonical is not None else ("u", int(user_id))
            out.setdefault(key, set()).add(int(group_id))
        return out

    @staticmethod
    def _synthesise_debt_free_place_member_rows(cash_service, pending, foreign) -> List[Dict[str, Any]]:
        """Rows for coworkers who owe NOTHING of their own at an indebted place.

        Owner rule 3 is "the debt is ALL the coworkers' debt". A coworker with no
        personal debt never enters `_open_cod_debtors_query`
        (cash_collection_service.py:1552-1561 filters on their OWN
        Payment.outstanding_amount > 0), so widening alone leaves them off the
        list entirely -- and a driver standing in front of them cannot collect
        the office's debt. This is the row that makes them tappable.

        `pending` is ``{cluster_key: [user_id, ...]}`` -- the place members whose
        cluster carries NO existing person row, already collapsed with the SAME
        `_cluster_key` the caller widens half 1 with (invariant 3c). Two
        debt-free members of one person therefore produce ONE row, and a
        debt-free sibling of an existing debtor produces NONE because half 1 has
        already put that place's debt on the sibling's row. `foreign` is half 1's
        own ``(customer_id, cluster) -> (amount, count)`` reducer, PASSED IN
        rather than re-implemented here, so the two halves can never disagree
        about what a place owes — nor about whether the engine will settle it.

        Their statement is already correct once tapped: Task 3's widened
        can_collect and ceiling use place_open_cod_debt_total, and
        resolve_allocation_scope grants PLACE scope because they genuinely own
        an address in the group (cash_collection_service.py:621) — unless it
        refuses them one, which is why `foreign` asks it. An account forced to
        personal scope reduces to 0 here and gets no row: offering a doorway to a
        settlement the engine will not perform is the whole defect this list has
        now been fixed for four times.
        """
        if not pending:
            return []

        missing_ids = sorted({uid for ids in pending.values() for uid in ids})
        # Plain FK select on `users` — C9 does not apply (no orders/payments join).
        users = {u.id: u for u in User.query.filter(User.id.in_(missing_ids)).all()}
        flags = cash_service.get_cod_restricted_flags(missing_ids)

        synthesised: List[Dict[str, Any]] = []
        for cluster_ids in pending.values():
            identity = users.get(cluster_ids[0])
            if identity is None:
                continue
            # `cluster_ids[0]` is the account this row will be KEYED on, so it is
            # the account the collect flow posts and therefore the one `foreign`
            # must ask the engine about (invariant 3c: both halves ask the same
            # question of the same person).
            amount, count = foreign(int(identity.id), set(cluster_ids))
            # Normally non-zero (an indebted group has items and none is theirs),
            # but a zero-debt entry on a DEBTORS list would be noise — and it is
            # exactly zero for an account the engine forces to personal scope, so
            # a grocery who owes nothing personally is never offered a coworker's
            # debt it cannot settle.
            if count == 0 or amount <= 0:
                continue
            role_value = identity.role.value if hasattr(identity.role, "value") else identity.role
            type_value = identity.user_type.value if hasattr(identity.user_type, "value") else identity.user_type
            synthesised.append(
                {
                    # EXACTLY the shape _serialize_open_cod_debtor_row emits
                    # (cash_collection_service.py:1581-1594) plus the two collapse
                    # keys. `id` in particular is what makes the row RENDERABLE:
                    # DeliveryKeyboards.cod_debtor_list skips any row without one
                    # (staff_bot/keyboards/delivery.py:247) — a row missing it is
                    # silently invisible to the driver.
                    "id": int(identity.id),
                    "first_name": identity.first_name,
                    "last_name": identity.last_name,
                    "phone": identity.phone,
                    "role": role_value,
                    "user_type": type_value,
                    "active_cod_debt_count": count,
                    "total_outstanding_amount": float(amount),  # C6: float on the wire
                    "cod_restricted": bool(flags.get(int(identity.id), False)),
                    "row_type": "person",
                    "member_user_ids": sorted(int(i) for i in cluster_ids),
                    # ⚠️ SAME key, SAME type, DIFFERENT population -- deliberately.
                    # On an engine row this counts the cluster's DEBTOR accounts
                    # (cash_collection_service.py:1786-1788); this cluster HAS none
                    # (that is why the row is synthesised), so it counts its PLACE
                    # MEMBERS. Both are honest for the only consumer, the 👥xN
                    # marker (staff_bot/keyboards/delivery.py:253-259) = "one person,
                    # several phone accounts". Do NOT "make them match": 0 or 1 here
                    # drops the marker for a real two-account human. Invariant 3b.
                    "cluster_member_count": len(cluster_ids),
                }
            )
        return synthesised

    @staticmethod
    def get_staff_overview() -> Dict[str, Any]:
        """
        Get dashboard overview data for staff.

        Returns:
            Dict with overview metrics
        """
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        # Today's order counts
        orders_today = Order.query.filter(Order.created_at >= today_start).count()

        pending_orders = Order.query.filter(Order.status.in_([OrderStatus.PENDING, OrderStatus.CONFIRMED])).count()

        preparing_orders = Order.query.filter(Order.status == OrderStatus.PREPARING).count()

        # Delivery stats
        active_deliveries = Delivery.query.filter(
            Delivery.status.in_(
                [
                    DeliveryStatus.ASSIGNED,
                    DeliveryStatus.PICKED_UP,
                    DeliveryStatus.IN_TRANSIT,
                    DeliveryStatus.ARRIVED,
                ]
            )
        ).count()

        unassigned_deliveries = Delivery.query.filter(
            Delivery.delivery_person_id.is_(None),
            Delivery.status.in_(StaffService.CLAIMABLE_DELIVERY_STATUSES),
        ).count()

        deliveries_today = Delivery.query.filter(
            Delivery.status == DeliveryStatus.DELIVERED, Delivery.delivered_at >= today_start
        ).count()

        # Active delivery persons
        active_drivers = (
            DeliveryPerson.query.join(User, DeliveryPerson.user_id == User.id)
            .filter(DeliveryPerson.is_active == True, User.status == UserStatus.ACTIVE)  # noqa: E712
            .count()
        )

        return {
            "orders_today": orders_today,
            "pending_orders": pending_orders,
            "preparing_orders": preparing_orders,
            "active_deliveries": active_deliveries,
            "unassigned_deliveries": unassigned_deliveries,
            "deliveries_completed_today": deliveries_today,
            "active_drivers": active_drivers,
        }

    @staticmethod
    def mute_notifications(user_id: int, muted: bool) -> bool:
        """
        Toggle notification muting for a delivery person.

        Args:
            user_id: User ID of the delivery person
            muted: True to mute, False to unmute

        Returns:
            True if updated successfully

        Raises:
            NotFoundError: If delivery person profile not found
            ConflictError: STAFF_FORMER, the person was removed from staff
        """
        dp = DeliveryPerson.query.filter_by(user_id=user_id).first()
        if not dp:
            raise NotFoundError("Delivery person profile not found", error_code="STAFF_DELIVERY_PERSON_NOT_FOUND")

        refuse_former_staff(dp.user)
        dp.notifications_muted = muted
        db.session.commit()

        current_app.logger.info(
            f"Notifications {'muted' if muted else 'unmuted'} for delivery person user_id={user_id}"
        )

        return True

    @staticmethod
    def _log_activity(
        user_id: int, action: str, entity_type: str = None, entity_id: int = None, metadata_: Dict[str, Any] = None
    ):
        """
        Log a staff activity to StaffActivityLog.

        Args:
            user_id: ID of the staff user
            action: Action type string
            entity_type: Type of entity ('order', 'delivery', 'user')
            entity_id: ID of the entity
            metadata_: Additional context data
        """
        try:
            log_entry = StaffActivityLog(
                user_id=user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata_=metadata_ or {},
            )
            db.session.add(log_entry)
            db.session.commit()
        except Exception:
            current_app.logger.exception("Failed to log staff activity")
            # Don't fail the main operation due to logging failure
            db.session.rollback()
