"""Scheduled (future-dated) orders — when a delivery is allowed to exist.

The load-bearing idea: an order that is not yet due is invisible to drivers.
It has NO `Delivery` row, or a row held in `rescheduled` (released once, then
moved to a later day). Every driver-facing surface keys off a claimable
`Delivery`, so a held order is invisible by construction.
`ensure_delivery_if_due` is the only place that releases one.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any, Dict, FrozenSet, Iterable, Optional, Tuple
from zoneinfo import ZoneInfo

from flask import current_app, g, has_app_context
from sqlalchemy import and_, func, or_

# `Delivery` is imported alongside `DeliveryPerson` (same module, already on
# this file's import path) for the `ensure_delivery_if_due` return annotation
# and the reschedule's row lock; `DeliveryStatusHistory` for the width of its
# `reason` column. No new import-cycle risk: business_app/__init__.py's
# create_app() path already pulls this module in, and
# business_app.models.delivery does not import order_schedule_service back.
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.user import User
from business_app.utils.geo_validation import (
    ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
    address_in_delivery_zone,
    order_address_outside_zone_error,
)
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from business_app.utils.timezone_utils import get_utc_now
from shared.constants import DISPLAY_TIMEZONE, ORDER_DISPLAY_AWAITING_NEW_DATE
from shared.enums import DeliveryStatus, OrderStatus

logger = logging.getLogger(__name__)

# The statuses whose orders are real enough to hand a driver. PENDING is
# excluded deliberately: an unpaid card order is cancelled by
# cancel_abandoned_orders at 24h, exactly as it is today.
RELEASABLE_ORDER_STATUSES = (OrderStatus.CONFIRMED, OrderStatus.PREPARING)

# A reschedule's reason is stored on the delivery's history row (R9), whose
# `reason` column is String(100); a longer one is refused, never cut (R24).
# Read from the model, not restated, so a migration that widens the column
# widens this with it.
RESCHEDULE_REASON_MAX_LENGTH = DeliveryStatusHistory.__table__.c.reason.type.length

# The reschedule's own sentence for an order whose address the delivery zone refuses (owner 2026-12-14, decision 5),
# seeded in scripts/seed_backend_translations.py; the English fallback while the key is not seeded.
_RESCHEDULE_OUTSIDE_ZONE_KEY = "api.orders.error.reschedule_outside_delivery_zone"
_RESCHEDULE_OUTSIDE_ZONE_FALLBACK = (
    "This order's address is outside the delivery area. Change the order's address first, then reschedule."
)


def reschedule_outside_zone_error():
    """The refusal of a reschedule (or a staff re-dispatch) of an order whose address the zone refuses: THE coded
    `order_address_outside_zone_error` (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE, a plain 400 ValidationError), worded
    "change the order's address first"."""
    from business_app.utils.translations import get_translation

    message = get_translation(_RESCHEDULE_OUTSIDE_ZONE_KEY)
    if not message or message == _RESCHEDULE_OUTSIDE_ZONE_KEY:
        message = _RESCHEDULE_OUTSIDE_ZONE_FALLBACK
    return order_address_outside_zone_error(message)


@dataclass(frozen=True)
class RescheduleOutcome:
    """One committed reschedule, as its post-commit side effects need it.

    Captured under the locks and BEFORE the write: who held the stop is exactly
    what the commit replaces, and the notices go out after it.
    """

    order_id: int
    delivery_id: Optional[int]
    new_date: Optional[date]
    pre_status: Optional[DeliveryStatus]
    landed_status: Optional[DeliveryStatus]
    old_driver_user_id: Optional[int]
    # R16: a driver held the stop (`driver_holding_stop`), so the reschedule takes it off their
    # route and redraws their route card, silently (no message, owner 2026-12-11). Decided once,
    # here, and read by the post-commit steps.
    driver_loses_stop: bool
    notify_customer: bool
    customer_channel: Optional[str]
    audit: dict


@dataclass(frozen=True)
class RescheduleResult:
    """What `OrderScheduleService.reschedule` hands its caller: the order, and the customer notice.

    Both notice fields were decided under the locks, before the write. Never recompute them
    after the call returns. By then the row is `scheduled` or `rescheduled`, so the status half
    of R13 misses. The notice task has not marked anything sent yet either, so the other half
    misses too, and a recompute would answer False for every first re-date.
    """

    order: Order
    notify_customer: bool
    # "telegram" or "email". None when no notice goes out, or when the customer has neither
    # channel, in which case staff must contact them.
    customer_channel: Optional[str]


# `flask.g` attribute name for the request/app-context-scoped
# `earliest_shift_start()` cache. See that method's docstring for why.
_EARLIEST_SHIFT_START_CACHE_ATTR = "_order_schedule_earliest_shift_start"


class OrderScheduleService:
    # R2 (docs/superpowers/specs/2026-09-23-admin-order-reschedule-design.md):
    # a delivery can be moved from anywhere short of an end state. Pool rows,
    # a driver's live stops, a failed attempt and a row already waiting for its
    # new day all take the same pull-back.
    RESCHEDULABLE_DELIVERY_STATUSES: FrozenSet[DeliveryStatus] = frozenset(
        {
            DeliveryStatus.SCHEDULED,
            DeliveryStatus.PENDING,
            DeliveryStatus.ASSIGNED,
            DeliveryStatus.PICKED_UP,
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.ARRIVED,
            DeliveryStatus.FAILED,
            DeliveryStatus.RESCHEDULED,
        }
    )
    # R13, amended by F14 (docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md).
    # The customer must hear the new date when:
    # - the driver was already on the way, so they are expecting them today;
    # - an attempt failed. Nothing told them at the failure (F17), and the order
    #   has been waiting on a new date since, so this notice is their answer.
    CUSTOMER_NOTICE_DELIVERY_STATUSES: FrozenSet[DeliveryStatus] = frozenset(
        {DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED, DeliveryStatus.FAILED}
    )
    # R16: a driver holds the stop in these, so a reschedule takes it off their
    # route and tells them why.
    DRIVER_NOTICE_DELIVERY_STATUSES: FrozenSet[DeliveryStatus] = frozenset(
        {DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED}
    )

    @staticmethod
    def _local_tz() -> ZoneInfo:
        return ZoneInfo(current_app.config.get("DISPLAY_TIMEZONE", DISPLAY_TIMEZONE))

    @staticmethod
    def earliest_shift_start() -> time:
        """The moment the working day opens, as the earliest rostered shift.

        Filtered on `is_active` + `User.status == 'active'` only. `is_available`
        and `notifications_muted` are momentary toggles — one driver flipping
        unavailable at 07:00 must not move the release for every scheduled order
        that day. `working_days` is deliberately ignored: nothing else in the
        codebase reads it (`DeliveryPerson.is_working_now` does not), so making
        release its first consumer would let unvalidated data silently shift
        release times.

        Request/app-context-scoped cache: `is_awaiting_release`/`release_at`
        both resolve through here, and `serialize_order_admin` calls one or
        both **per order** in the paginated admin order-list's per-order loop
        (business_app/api/admin.py::get_orders) — an uncached call was one
        fresh `DeliveryPerson` roster query PER ORDER on that endpoint. The
        roster cannot meaningfully change mid-request and the release instant
        must not vary within a single response anyway, so caching the result
        on `flask.g` is both a real fix and semantically correct: `g` is torn
        down and rebuilt fresh on every new application context (one per
        HTTP request, and one per Celery task under `ContextTask` — see
        `celery_app.py`), so a stale roster can never leak from one request/
        task into the next. Outside any app context at all (there is none —
        a bare script, say) this simply recomputes on every call, exactly the
        old, uncached behaviour.
        """
        if has_app_context() and hasattr(g, _EARLIEST_SHIFT_START_CACHE_ATTR):
            return getattr(g, _EARLIEST_SHIFT_START_CACHE_ATTR)

        rows = (
            DeliveryPerson.query.join(User, User.id == DeliveryPerson.user_id)
            .filter(DeliveryPerson.is_active.is_(True), User.status == "active")
            .with_entities(DeliveryPerson.working_hours_start)
            .all()
        )
        starts = []
        for (raw,) in rows:
            if not raw:
                continue
            try:
                starts.append(time.fromisoformat(raw))
            except ValueError:
                logger.warning("Ignoring unparseable working_hours_start %r", raw)
        if starts:
            result = min(starts)
        else:
            # No driver rostered at all — fall back so an order can never strand.
            result = time.fromisoformat(current_app.config["DEFAULT_DISPATCH_OPEN_TIME"])

        if has_app_context():
            setattr(g, _EARLIEST_SHIFT_START_CACHE_ATTR, result)
        return result

    @classmethod
    def release_at(cls, order: Order) -> Optional[datetime]:
        """When this order becomes visible to drivers, in UTC.

        `None` means "no schedule" — release is immediate, i.e. today's
        behaviour for every order that carries no `delivery_date`.

        Tashkent has no DST, so combining the date with a local wall-clock time
        is unambiguous.
        """
        if order.delivery_date is None:
            return None
        local = datetime.combine(order.delivery_date, cls.earliest_shift_start(), tzinfo=cls._local_tz())
        return local.astimezone(timezone.utc)

    @classmethod
    def is_awaiting_release(cls, order: Order, *, now: Optional[datetime] = None) -> bool:
        """True when this order must stay invisible to drivers for now.

        Held means one of two shapes: no `Delivery` row yet, or a row parked in
        `rescheduled`, which was released once and then moved to a later day
        (R3/R5 of docs/superpowers/specs/2026-09-23-admin-order-reschedule-
        design.md). This stays the ONE place that answers, so the release
        gate, the Dispatch board's `scheduled` bucket and the Orders page's
        "Scheduled" tag cover a held row without a second copy of the rule.

        `now` is the instant to judge at. The ETA engine passes the one it
        plans for; every other caller leaves it out and gets the clock, read
        through this module's `get_utc_now` so a test or the release sweep can
        pin it in one place.
        """
        if order.delivery_date is None:
            return False
        delivery = order.delivery
        if delivery is not None and delivery.status != DeliveryStatus.RESCHEDULED:
            return False
        if order.status not in RELEASABLE_ORDER_STATUSES:
            return False
        release_at = cls.release_at(order)
        return release_at is not None and release_at > (now or get_utc_now())

    @classmethod
    def published_release_at(cls, order: Order) -> Optional[datetime]:
        """The release instant a payload may show: set only while the order is held.

        The ONE answer behind every published `release_at`: the admin order
        payloads (`order_schedule_fields`) and the operator re-dispatch response
        (`StaffService.redispatch_release_at`). Once the order is released, or
        when nothing will release it at a known instant (a PENDING order waits
        for its confirmation), there is no "drivers will see it at" to quote.

        Nor while the delivery zone holds it (`OrderZoneService.zone_hold`, owner 2026-12-14): the release sweep
        never gives such an order a Delivery row, so its date's morning releases nothing. The Dispatch board's
        `scheduled` bucket and the Orders drawer then show the red zone tag/alert instead of a release time.
        """
        # Lazy: order_zone_service imports this module (RELEASABLE_ORDER_STATUSES).
        from business_app.services.order_zone_service import OrderZoneService

        if not cls.is_awaiting_release(order) or OrderZoneService.zone_hold(order):
            return None
        return cls.release_at(order)

    @classmethod
    def withhold_reason(cls, order: Order) -> Optional[str]:
        """Why this order must NOT get a `Delivery` row yet, or None if it may.

        Two independent reasons, deliberately answered in ONE place so the
        gate's pre-lock and under-lock checks can never drift apart:

        * the order is not real enough to hand a driver at all
          (`RELEASABLE_ORDER_STATUSES`), whatever its date says;
        * the order is real, but its release morning has not arrived yet.

        `is_awaiting_release` cannot answer the first one, and must not be made
        to: its question is "is this order being HELD BACK?", and a PENDING or
        CANCELLED order is not held back -- it is simply not a release
        candidate, so False is the right answer there. The gate, however, asks
        the opposite question ("may I create the Delivery now?"), and reading
        that False as "yes, due now" is what let `reschedule` and the
        `assign_delivery` bulk action -- the two callers that pass unfiltered
        statuses -- fire `create_delivery` for an unpaid or outright cancelled
        order, putting an Accept button in front of every on-shift driver.
        """
        if order.status not in RELEASABLE_ORDER_STATUSES:
            status = getattr(order.status, "value", order.status)
            return f"status {status} is not releasable"
        if cls.is_awaiting_release(order):
            return f"held until {cls.release_at(order)}"
        return None

    @classmethod
    def reschedule_block_code(cls, order: Order) -> Optional[str]:
        """Why this order's delivery cannot be moved, or None when it can (R1, R2).

        The ONE answer to "may this be rescheduled". The admin list row, the
        detail payload and `reschedule` itself all ask here, so the button an
        admin sees and the write it sends cannot disagree. The order is checked
        first: for a delivered order, "this order is delivered" is the reason
        an admin can act on. Then the delivery zone (owner 2026-12-14, decision
        5): an order whose address `address_in_delivery_zone` refuses is never
        rescheduled, with or without a Delivery row, until its address is
        changed (ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE). The staff re-dispatch is a
        reschedule and meets the same answer.

        Reads `order.status`, `order.delivery` and `order.delivery_address`. The
        admin order list (`order_admin_detail` strategy), the admin Delivery page
        and the operator failed list eager-load both, so answering this for a
        whole page costs no query.
        """
        window = cls.schedule_window_block(order)
        if window == "order":
            return "ORDER_NOT_RESCHEDULABLE"
        if window == "delivery":
            return "DELIVERY_NOT_RESCHEDULABLE"
        if not address_in_delivery_zone(order.delivery_address):
            return ORDER_ADDRESS_OUTSIDE_ZONE_CODE
        return None

    @classmethod
    def schedule_window_block(cls, order: Order) -> Optional[str]:
        """Which part of the order closes the schedule window: "order", "delivery", or None while it is open.

        The status window the reschedule and the admin address change both read, so an
        order that may move to another day may also move to another address. Each caller
        maps the part to its own code. The order is checked first. Reads `order.status` and
        `order.delivery` only.
        """
        if order.status not in ACTIVE_ORDER_STATUSES:
            return "order"
        delivery = order.delivery
        if delivery is not None and delivery.status not in cls.RESCHEDULABLE_DELIVERY_STATUSES:
            return "delivery"
        return None

    @classmethod
    def driver_holding_stop(cls, delivery: Optional[Delivery]) -> Optional[int]:
        """The driver (a users.id) whose route still carries this stop, or None.

        A driver holds the stop while the delivery sits in `DRIVER_NOTICE_DELIVERY_STATUSES`.
        A FAILED row keeps its `delivery_person_id` but no longer holds the stop. The
        reschedule's `losing_stop` guard and the address change's driver notice ask here.
        """
        if (
            delivery is not None
            and delivery.delivery_person_id is not None
            and delivery.status in cls.DRIVER_NOTICE_DELIVERY_STATUSES
        ):
            return delivery.delivery_person_id
        return None

    @classmethod
    def awaiting_new_date(cls, order: Order) -> bool:
        """The delivery failed and the order is still live, so it waits for a new date (F1).

        F1 of docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md:
        a failure never changes the order's status, so this state is derived, and this
        is the ONE place that derives it. `awaiting_new_date_filter` is its SQL twin.
        The re-dispatch guard, the forward-move guard, the customer display and every
        flag staff see ask one of the two, so no screen holds a copy of the rule.

        Reads `order.status` and `order.delivery` only. The admin list and the customer
        lists eager-load the delivery, so a page of rows costs no query.
        """
        delivery = order.delivery
        return (
            delivery is not None and delivery.status == DeliveryStatus.FAILED and order.status in ACTIVE_ORDER_STATUSES
        )

    @classmethod
    def awaiting_new_date_filter(cls):
        """`awaiting_new_date` as a bare SQL clause, for lists and counts.

        The caller must already have `orders` AND `deliveries` in FROM through an
        explicit join. An eager `joinedload(Order.delivery)` does not count: it joins an
        anonymous alias, so this clause would pull a second, unjoined `deliveries` into
        FROM. `deliveries.order_id` is unique, so the join never repeats an order.
        """
        return and_(Delivery.status == DeliveryStatus.FAILED, Order.status.in_(ACTIVE_ORDER_STATUSES))

    @classmethod
    def held_order_candidates_filter(cls):
        """The orders that may be held for release, as a bare SQL clause: no `Delivery` row or one parked in
        `rescheduled`, a customer date, and a releasable status.

        The candidate shape alone. It does not say whether the date has come: `is_awaiting_release` judges that per
        order at an instant, and the release sweep adds its own `delivery_date <= today` cap. The sweep and the ETA
        engine's dated demand both select with this clause, so they cannot disagree about what is held.

        The caller must already have `orders` in FROM and `deliveries` OUTER-joined: an inner join would drop exactly
        the orders that have no row yet.
        """
        return and_(
            or_(Delivery.id.is_(None), Delivery.status == DeliveryStatus.RESCHEDULED),
            Order.delivery_date.isnot(None),
            Order.status.in_(RELEASABLE_ORDER_STATUSES),
        )

    @classmethod
    def customer_display_status(cls, order: Order) -> str:
        """The status a customer is shown (F15): the wait, or the order's own status.

        Every customer surface publishes this as `display_status`, so no template, page
        or bot works the wait out again. The order row keeps its real status either way.
        """
        if cls.awaiting_new_date(order):
            return ORDER_DISPLAY_AWAITING_NEW_DATE
        return order.status.value

    @classmethod
    def customer_delivery_expectation(cls, order: Order) -> Dict[str, Any]:
        """What the customer is told about WHEN, as `{"scheduled_for": date | None, "show_statement": bool}`.

        Read by the website's order-confirmation and order-tracking pages and, through
        `bot_message_shows_delivery_statement`, by the bot's order-placed screen and the payment-confirmation push,
        so none of them works it out again. First match wins:
        1. an order that is not live, or waits for a new date: neither (its delivery failed and nobody has set a
           new day, so the statement would read as a promise for a day that does not exist);
        2. an order dated after today: that date, no statement;
        3. otherwise (today, or no date): the statement, no date.

        This is not `is_awaiting_release`, which answers "is this order held back from drivers": that is False for
        an unpaid order dated next week and True for a today order placed before the first shift.
        """
        from business_app.utils.local_windows import local_date

        if order.status not in ACTIVE_ORDER_STATUSES or cls.awaiting_new_date(order):
            return {"scheduled_for": None, "show_statement": False}
        if order.delivery_date is not None and order.delivery_date > local_date():
            return {"scheduled_for": order.delivery_date, "show_statement": False}
        return {"scheduled_for": None, "show_statement": True}

    @classmethod
    def bot_message_shows_delivery_statement(cls, order: Order, *, rail: Any, payment_confirmed: bool) -> bool:
        """Does this bot message carry the delivery statement? The customer reads it once: an online rail's customer
        is sent to pay and never sees the order-placed screen, so the payment-confirmed message carries it; on every
        other rail the order-placed screen does. Neither does when the order gets no statement
        (`customer_delivery_expectation`).

        Published as `show_delivery_statement` in the order payload (`serialize_order`, the order-placed screen) and in
        the payment-confirmed push (`PaymentService.dispatch_payment_confirmation`)."""
        from business_app.utils.payment_projection import is_online_rail

        return is_online_rail(rail) == payment_confirmed and cls.customer_delivery_expectation(order)["show_statement"]

    @classmethod
    def can_advance(cls, order: Order) -> bool:
        """The non-raising twin of `assert_can_advance`: False while the order awaits a new date (F18)."""
        return not cls.awaiting_new_date(order)

    @classmethod
    def assert_can_advance(cls, order: Order) -> None:
        """Refuse to move an order that awaits a new date forward (F18).

        Operator "Mark preparing", the admin status route and bulk `process` call this
        before they write. Each of them queues a customer status message once it has
        written, and "preparing" for a delivery nobody has re-dated is a promise nobody
        keeps. `can_advance` is the non-raising twin the staff bot's buttons read.

        Raises ValidationError(ORDER_AWAITING_NEW_DATE).
        """
        if cls.can_advance(order):
            return
        from business_app.utils.exceptions import ValidationError

        raise ValidationError(
            f"Order {order.order_number}'s delivery failed and is waiting for a new date; "
            "reschedule it before moving the order forward",
            error_code="ORDER_AWAITING_NEW_DATE",
        )

    @classmethod
    def failed_at_by_delivery(cls, delivery_ids: Iterable[int]) -> Dict[int, datetime]:
        """When each delivery last failed, from its FAILED history rows, in one grouped query.

        The latest one: a delivery re-dated and failed again has waited since its second
        failure. A delivery with no FAILED row is absent, and the caller chooses its own
        fallback. The operator's failed list and the customer timeline both read this,
        so they quote one instant.
        """
        from business_app import db

        ids = list(delivery_ids)
        if not ids:
            return {}
        rows = (
            db.session.query(DeliveryStatusHistory.delivery_id, func.max(DeliveryStatusHistory.changed_at))
            .filter(
                DeliveryStatusHistory.delivery_id.in_(ids),
                DeliveryStatusHistory.new_status == DeliveryStatus.FAILED,
            )
            .group_by(DeliveryStatusHistory.delivery_id)
            .all()
        )
        return {delivery_id: failed_at for delivery_id, failed_at in rows}

    @classmethod
    def reschedule_date_bounds(cls, order: Order) -> Tuple[date, date]:
        """The first and last day this order may be moved to (R10, R11).

        Local today through the booking horizon (`schedule_date_bounds`, the
        same range create-order validates against), cut short at a grocery
        store's AMOUNT-contract end. The delivery charges that contract, and
        the charge refuses once it has ended. The end is a UTC instant; its
        LOCAL date is the last day allowed, which is also the date the admin
        sees on the contract. The active-contract lookup already drops a
        contract that has ended, so the cut never falls before today. A store
        with two active AMOUNT contracts gets no cut: the charge refuses on
        that same ambiguity, so it is fixed on the contracts, not here.
        """
        from business_app.utils.delivery_window import schedule_date_bounds
        from business_app.utils.local_windows import local_date

        min_date, max_date = schedule_date_bounds()
        customer = order.user
        if customer is not None and customer.is_grocery_store:
            from business_app.services.corporate_contract_service import get_corporate_contract_service
            from business_app.utils.exceptions import ValidationError

            try:
                contract = get_corporate_contract_service().get_active_amount_contract_for_user(customer.id)
            except ValidationError:
                # Raised only for more than one active AMOUNT contract. Failing
                # here would take the whole admin order detail down with it.
                logger.warning(
                    "Reschedule bounds for order %s: customer %s has more than one active AMOUNT contract; "
                    "no contract cap applied",
                    order.id,
                    customer.id,
                )
                contract = None
            if contract is not None and contract.end_date is not None:
                max_date = min(max_date, local_date(contract.end_date))
        return min_date, max_date

    @classmethod
    def customer_already_notified(cls, order: Order) -> bool:
        """Has this order's customer already been sent a `delivery_rescheduled` notice (R13)?

        Keyed on `is_sent`, never on `delivery_status`. When the customer opens
        their notifications, `mark_all_notifications_read` flips that one to
        'read', and a notice they have read is still a notice they got.
        """
        from business_app import db
        from business_app.models.notification import Notification
        from business_app.utils.constants import NotificationType

        return (
            db.session.query(Notification.id)
            .filter(
                Notification.notification_type == NotificationType.DELIVERY_RESCHEDULED.value,
                Notification.order_id == order.id,
                Notification.is_sent.is_(True),
            )
            .first()
            is not None
        )

    @classmethod
    def will_notify_customer(cls, order: Order) -> bool:
        """R13, amended by F14: a reschedule tells the customer when
        - the driver was already on the way;
        - an attempt failed, and the order has been waiting on a new date since; or
        - they were told about an earlier reschedule and are waiting on the date
          we gave them.

        Published as `reschedule_notifies_customer` AND read by `reschedule`
        itself, under its locks and before the write
        (`RescheduleResult.notify_customer`). So the modal's "the customer will
        be notified" and the notice that is actually queued are one expression.
        The status test runs first and short-circuits, so a delivery that is on
        its way or has failed costs no query.
        """
        delivery = order.delivery
        if delivery is not None and delivery.status in cls.CUSTOMER_NOTICE_DELIVERY_STATUSES:
            return True
        return cls.customer_already_notified(order)

    @staticmethod
    def customer_notice_channel(order: Order) -> Optional[str]:
        """The notice's channel: "telegram", "email", or None when the customer cannot be reached (R14).

        Resolved by the notification service's own rule, the one the send
        uses. The modal's `reschedule_customer_channel` and
        `RescheduleResult.customer_channel` both come from here, so neither
        the modal nor the operator's reply promises a channel the notice will
        not take. A staticmethod, called on the class: building a
        `NotificationService` would build its SMS client for a read-only answer.
        """
        from business_app.services.notification_service import NotificationService

        if order.user is None:
            return None
        channels = NotificationService._resolve_telegram_else_email(order.user)
        return channels[0].value if channels else None

    @classmethod
    def get_reschedule_metadata(cls, order: Order, *, detail: bool) -> Dict[str, Any]:
        """The reschedule answer the admin UI renders, published so no client re-derives it.

        List rows (`detail=False`) get the yes/no and its reason, read off the
        row: no query (see `reschedule_block_code`). The detail payload and the
        Reschedule modal also get what the reschedule would do. Each of those
        costs a lookup (notifications, the contract, the driver's user row), so
        only a single order pays for them.

        A blocked order promises nothing: no notice, no driver losing a stop.
        """
        block_code = cls.reschedule_block_code(order)
        metadata: Dict[str, Any] = {"can_reschedule": block_code is None, "reschedule_block_code": block_code}
        if not detail:
            return metadata

        reschedulable = block_code is None
        delivery = order.delivery
        losing_stop = None
        holder_id = cls.driver_holding_stop(delivery) if reschedulable else None
        if holder_id is not None:
            # `delivery_person_id` is a users.id; the name comes from that user.
            driver = delivery.delivery_person
            losing_stop = {"id": holder_id, "name": driver.full_name if driver is not None else ""}
        min_date, max_date = cls.reschedule_date_bounds(order)
        metadata.update(
            {
                "reschedule_notifies_customer": reschedulable and cls.will_notify_customer(order),
                "reschedule_customer_channel": cls.customer_notice_channel(order),
                "reschedule_driver_losing_stop": losing_stop,
                "reschedule_min_date": min_date.isoformat(),
                "reschedule_max_date": max_date.isoformat(),
            }
        )
        return metadata

    @classmethod
    def ensure_delivery_if_due(cls, order: Order) -> Optional[Delivery]:
        """The ONLY place that decides whether an order's delivery may exist yet.

        Every path that used to call `DeliveryService.create_delivery` directly
        goes through here instead. `create_delivery`'s behaviour is unchanged, so
        release fires exactly today's fan-out: pool row, diversion evaluator,
        broadcast, auto-assign timer. It has no order-status guard of its own,
        which is precisely why the status precondition lives here.

        It is also the one way out of `rescheduled`: a held row is flipped
        back into the pool here once its new day's release moment has come
        (`_release_held_delivery`).

        Returns the delivery, or None when the order may not have one yet.
        That includes a held row that is still waiting, so the release sweep
        counts it as `awaiting`, not `released`.
        """
        from business_app import db
        from business_app.services.delivery_service import DeliveryService

        # FIRST, and before the status check: an order that was released and
        # later cancelled still owns a real Delivery row, and every caller
        # expects it back rather than a None that pretends otherwise. The one
        # exception is a row held in `rescheduled`: it waits for its day
        # exactly like an order with no row, so it takes the same decision.
        delivery = order.delivery
        if delivery is not None and delivery.status != DeliveryStatus.RESCHEDULED:
            return delivery
        reason = cls.withhold_reason(order)
        if reason is not None:
            logger.info("Order %s not offered to drivers: %s", order.id, reason)
            return None
        if delivery is not None:
            return cls._release_held_delivery(order.id, delivery.id)

        # About to CREATE the Delivery. (A held row never gets here: it went to
        # `_release_held_delivery` above, which re-decides under its own locks.)
        # This is the branch that matters for the race between
        # `release_due_scheduled_orders` (whose candidate-select is a plain
        # unlocked query, order_tasks.py) and `OrderScheduleService.reschedule`
        # (which, for an order with no Delivery yet, holds the Order lock while
        # it commits a new `delivery_date`). `order` above may be exactly such
        # a stale, unlocked instance -- one queried before a concurrent
        # `reschedule()` committed.
        #
        # `populate_existing=True` is load-bearing, NOT decoration.
        # `with_for_update` alone does two things and only two: it skips the
        # identity-map shortcut so SQL is really emitted, and it appends FOR
        # UPDATE. It does NOT set `_populate_existing`, so when the loader
        # finds `order` already in the session it returns that same instance
        # with its STALE attribute values -- the row is locked, the decision
        # is still made on pre-lock data. Measured against the installed
        # SQLAlchemy 2.0.43: `with_for_update()` alone reports the old column
        # value and a `delivery` of None; `get(..., populate_existing=True)`
        # reports the committed value and the committed one-to-one. Autoflush
        # still runs first, so pending in-memory changes are flushed rather
        # than clobbered.
        #
        # No deadlock against `reschedule`: on this branch there is no Delivery
        # row to lock, so the Order is the only row either side locks. Do not
        # "optimise" this lock away: it is the entire fix for the
        # premature-Delivery race, not a defensive extra. Re-acquiring a lock
        # this transaction already holds is a harmless no-op in Postgres, so
        # no reentrancy guard is needed either.
        locked_order = db.session.get(Order, order.id, with_for_update=True, populate_existing=True)
        if locked_order is None:
            return None
        if locked_order.delivery is not None:
            return locked_order.delivery
        reason = cls.withhold_reason(locked_order)
        if reason is not None:
            logger.info(
                "Order %s not offered to drivers: %s (caught under lock)",
                locked_order.id,
                reason,
            )
            return None
        return DeliveryService().create_delivery(locked_order.id)

    @classmethod
    def _release_held_delivery(cls, order_id: int, delivery_id: int) -> Optional[Delivery]:
        """Flip a held (`rescheduled`) row back into the pool on its new day.

        Re-decided under lock, because the caller's "due" came from unlocked
        reads: the sweep's candidate select, or any caller's stale instance.
        The Delivery is locked first, then the Order, the order every other
        writer of a delivery takes (`lock_delivery_then_order`; the global lock
        order is stated once, above `CashCollectionService.lock_order_rows`).
        Confirming a PENDING order reaches here already holding the
        Order (its compare-and-set claim in `update_order_status`), so the
        Delivery is taken SKIP LOCKED and never waited for (lock audit L3): a
        row another writer holds is left as it is and this answers None, as
        for a row not yet due. That holder re-decides the row itself once the
        confirm commits (a reschedule of a now-CONFIRMED order lands it
        `scheduled` when due), or, when it does not (a notes edit, a writer
        refused after the confirm, e.g. a cancel that finds the order
        CONFIRMED), the release sweep `release_due_scheduled_orders` retries
        it within `SCHEDULED_RELEASE_SWEEP_MINUTES`. The strength is FOR NO
        KEY UPDATE, not `_lock_delivery`'s FOR UPDATE: the release writes no
        key column. Every real writer of the row takes FOR UPDATE, or FOR NO
        KEY UPDATE at a settlement entry
        (`CashCollectionService.lock_settlement_entry`); both conflict with
        this strength, so a row either holds is skipped, while a transaction
        that only inserts a child row naming the delivery (an FK check, FOR
        KEY SHARE) does not make it skip. Both reads use
        `populate_existing`, for the reason spelled out in
        `ensure_delivery_if_due`: without it the lock is taken and the
        decision is still made on the stale instances handed in.

        The status is written directly, the way `_pull_back_delivery` writes
        it. RESCHEDULED's only edge in DELIVERY_STATUS_TRANSITIONS is
        CANCELLED, so no status edit by a person can release a held row early
        (R3, R22). This is the system's one exit.
        """
        from business_app import db
        from business_app.services.delivery_service import DeliveryService
        from business_app.utils.state_validators import assert_unassigned_for_pool_status
        from business_app.utils.transactions import atomic_transaction

        delivery = (
            Delivery.query.filter_by(id=delivery_id)
            .with_for_update(skip_locked=True, key_share=True)
            .populate_existing()
            .one_or_none()
        )
        if delivery is None:
            if db.session.get(Delivery, delivery_id) is not None:
                logger.info("Held delivery %s for order %s busy; left for the release sweep", delivery_id, order_id)
            return None
        order = db.session.get(Order, order_id, with_for_update=True, populate_existing=True)
        if order is None:
            return None
        if delivery.status != DeliveryStatus.RESCHEDULED:
            # Moved while we were unlocked. A reschedule to today already put it
            # back in the pool, or the order-cancel cascade ended it. Either
            # way it is an ordinary row now, handed back like any other.
            return delivery
        reason = cls.withhold_reason(order)
        if reason is not None:
            logger.info("Order %s not offered to drivers: %s (caught under lock)", order_id, reason)
            return None

        now = get_utc_now()
        delivery_service = DeliveryService()
        with atomic_transaction():
            delivery.status = DeliveryStatus.SCHEDULED
            assert_unassigned_for_pool_status(delivery, DeliveryStatus.SCHEDULED)
            db.session.add(
                DeliveryStatusHistory(
                    delivery_id=delivery.id,
                    old_status=DeliveryStatus.RESCHEDULED,
                    new_status=DeliveryStatus.SCHEDULED,
                    changed_by=None,
                    changed_at=now,
                    automatic=True,
                    notes="Released to drivers on its rescheduled date",
                )
            )
            # After the status: `stamp_schedule` gives a `scheduled` row its
            # ETA, which a held row went without (no countdown for a held order).
            delivery_service.stamp_schedule(delivery, order, now=now)
        logger.info("Held delivery %s for order %s released to drivers", delivery.id, order_id)
        delivery_service.offer_to_drivers(delivery)
        return delivery

    @classmethod
    def reschedule(
        cls,
        order_id: int,
        *,
        delivery_date: Optional[date],
        window_start: Optional[time] = None,
        window_end: Optional[time] = None,
        actor_user_id: int,
        reason: Optional[str] = None,
        expected_delivery_status: Optional[DeliveryStatus] = None,
    ) -> RescheduleResult:
        """Move an order's delivery to another date and window. The ONE re-dater.

        The admin PATCH (the Orders page's Reschedule, and since F13 the Delivery
        page's too) and the staff-bot re-dispatch both come here (spec 2026-09-23
        §3.4), so eligibility, the unassign, the landing status and the notices
        cannot differ by screen.

        * No `Delivery` row yet: only the order's fields move, then the release
          gate runs, exactly as before.
        * A row in `RESCHEDULABLE_DELIVERY_STATUSES`: the driver, if any, is
          taken off it. It lands `scheduled` when its new release instant has
          passed (back in today's pool) or `rescheduled` (held until
          `release_due_scheduled_orders` offers it on the day). The row is
          never deleted: a delivery a driver touched has history children, and
          all five FKs into `deliveries` are NO ACTION.
        * The order's status moves only out_for_delivery -> confirmed (R6). A
          reschedule never confirms an order (R23), so a PENDING one stays
          PENDING, and its row is held even on a due date until the order is
          confirmed.
        * An unpaid online order gets a fresh 24-hour payment window from the
          re-date (`PaymentService.reopen_click_payment_window`, owner ruling
          2026-11-02).

        `reason` is stripped; longer than 100 characters is refused, never cut
        (R24). `expected_delivery_status` is the re-dispatch guard, and the admin
        modal's F11 same-day Save's. The caller saw a FAILED row on an unlocked read;
        this re-checks it on the locked one.

        The date and window are judged here, not by the callers (F10,
        docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md
        §3.5): today up to the booking horizon, cut at a grocery contract's end,
        and the window only when the caller changes it (`_refuse_disallowed_schedule`).

        Returns a `RescheduleResult`: the order, and the customer-notice decision
        made under the locks. See that class for why nobody may recompute it.

        Raises NotFoundError (ORDER_NOT_FOUND), or ValidationError with
        ORDER_NOT_RESCHEDULABLE, DELIVERY_NOT_RESCHEDULABLE,
        DELIVERY_DATE_REQUIRED, ORDER_RESCHEDULE_DATE_IN_PAST,
        ORDER_RESCHEDULE_BEYOND_HORIZON, ORDER_RESCHEDULE_PAST_CONTRACT_END,
        ORDER_RESCHEDULE_WINDOW_INVALID, ORDER_RESCHEDULE_WINDOW_PASSED,
        ORDER_RESCHEDULE_REASON_TOO_LONG or STAFF_DELIVERY_NOT_REDISPATCHABLE.
        Nothing is written when it raises.
        """
        from business_app import db

        outcome = cls._apply_reschedule(
            order_id,
            delivery_date=delivery_date,
            window_start=window_start,
            window_end=window_end,
            actor_user_id=actor_user_id,
            reason=cls._normalize_reason(reason),
            expected_delivery_status=expected_delivery_status,
        )
        logger.info(
            "order_rescheduled order=%s from=%s to=%s delivery_before=%s landed=%s driver_before=%s actor=%s",
            outcome.order_id,
            outcome.audit["from_delivery_date"],
            outcome.audit["to_delivery_date"],
            outcome.audit["delivery_status_before"],
            outcome.audit["landed_status"],
            outcome.old_driver_user_id,
            actor_user_id,
        )
        cls._run_post_commit(outcome)
        return RescheduleResult(
            order=db.session.get(Order, order_id),
            notify_customer=outcome.notify_customer,
            customer_channel=outcome.customer_channel,
        )

    @staticmethod
    def _normalize_reason(reason: Optional[str]) -> Optional[str]:
        """Blank is no reason; longer than the history column is refused, not cut.
        The strip-and-length step is shared with the admin cancel/return reason
        (`strip_reason`); only the code differs, and here the reason stays optional."""
        from business_app.utils.validation_helpers import strip_reason

        return strip_reason(
            reason, max_length=RESCHEDULE_REASON_MAX_LENGTH, error_code="ORDER_RESCHEDULE_REASON_TOO_LONG"
        )

    @staticmethod
    def _lock_delivery(order_id: int) -> Optional[Delivery]:
        """The order's delivery row, locked and re-read from the database.

        `populate_existing` is load-bearing for the reason spelled out in
        `ensure_delivery_if_due`: without it a copy already in the session comes
        back with its pre-lock values, and a driver's tap committed a moment ago
        would be invisible to the decision made under the lock.
        """
        return Delivery.query.filter_by(order_id=order_id).with_for_update().populate_existing().one_or_none()

    @classmethod
    def lock_delivery_then_order(
        cls, order_id: int, *, key_share: bool = False, also_order_ids: Iterable[int] = ()
    ) -> Tuple[Optional[Delivery], Order]:
        """The order's delivery (or None) and the order, both locked and re-read from the database.

        Delivery first, then Order (rung 3 of THE lock order, the block above
        `CashCollectionService.lock_order_rows`), so a driver's tap and a
        reschedule or an address change queue on the row instead of
        deadlocking. Call it inside the caller's transaction, which holds both
        locks until it ends.

        `key_share=True` takes the Order row FOR NO KEY UPDATE instead of FOR UPDATE: it still queues behind (and
        holds off) every FOR UPDATE and NO KEY UPDATE of the row, but not the FOR KEY SHARE a foreign-key check takes,
        so another transaction inserting a row that names the order does not wait for this one (a Delivered,
        `OrderService.lock_for_delivered`, whose claim UPDATE took the same strength).

        `also_order_ids`: other orders' rows this transaction will write (a Delivered's settlement batch), taken with
        this order's row in ONE ascending statement right after the Delivery row
        (`CashCollectionService.lock_order_rows`, FOR NO KEY UPDATE), so this order's row is never held while waiting
        for a lower one. The order is then re-read under the lock it already holds.

        Raises NotFoundError (ORDER_NOT_FOUND).
        """
        from business_app import db
        from business_app.utils.exceptions import NotFoundError

        delivery = cls._lock_delivery(order_id)
        if also_order_ids:
            from business_app.services.cash_collection_service import CashCollectionService

            CashCollectionService.lock_order_rows([order_id, *also_order_ids])
        order = db.session.get(
            Order, order_id, with_for_update={"key_share": True} if key_share else True, populate_existing=True
        )
        if order is None:
            raise NotFoundError("Order not found", error_code="ORDER_NOT_FOUND")
        if delivery is None:
            # A release may have committed after the first read and before
            # the Order lock. With the Order held, nothing else can create
            # the row, so this read is final. It takes the row lock after
            # the Order's -- the reverse order, but only for a row created
            # an instant ago, and Postgres aborts one side of a deadlock
            # rather than hanging.
            delivery = cls._lock_delivery(order_id)
        # `order.delivery` may still hold what an earlier read saw (None,
        # before that release). Expire it so the eligibility helpers the
        # caller runs next, which read it, get the row locked above.
        db.session.expire(order, ["delivery"])
        return delivery, order

    @classmethod
    def _refuse_disallowed_schedule(
        cls,
        order: Order,
        delivery_date: Optional[date],
        window_start: Optional[time],
        window_end: Optional[time],
    ) -> None:
        """The date and window rule of every re-date, as coded refusals (F10).

        Called under the locks, on the locked order. The clock is read once, so
        the date and the window are judged against the same moment. The rule is
        `schedule_error_codes`, the one create-order and checkout answer to. This
        maps its codes and never its English.

        The window is judged only when the caller changes it. An unchanged window
        is the customer's own, so moving a failed delivery to today after its
        morning window has ended is allowed. A re-dispatch passes the order's own
        window, so it never meets the window codes. An admin who changed the
        window meanwhile re-dated the row out of `failed`, and
        `expected_delivery_status` refuses first.
        """
        from business_app.utils.delivery_window import (
            SCHEDULE_BEYOND_HORIZON,
            SCHEDULE_DATE_IN_PAST,
            SCHEDULE_WINDOW_INVALID,
            SCHEDULE_WINDOW_PASSED,
            local_now,
            schedule_error_codes,
        )
        from business_app.utils.exceptions import ValidationError
        from shared.settings import get_setting

        codes = schedule_error_codes(delivery_date, window_start, window_end, now_local=local_now())
        if SCHEDULE_DATE_IN_PAST in codes:
            raise ValidationError("The new delivery date is in the past", error_code="ORDER_RESCHEDULE_DATE_IN_PAST")
        if SCHEDULE_BEYOND_HORIZON in codes:
            raise ValidationError(
                f"The new delivery date is more than {get_setting('MAX_SCHEDULE_HORIZON_DAYS')} days ahead",
                error_code="ORDER_RESCHEDULE_BEYOND_HORIZON",
            )
        # Within the horizon, only a grocery contract's end can still cut the date
        # short. `reschedule_date_bounds` reads the clock again, but a later read
        # can only widen its horizon half, which was judged above.
        if delivery_date is not None and delivery_date > cls.reschedule_date_bounds(order)[1]:
            raise ValidationError(
                "The new delivery date is after the customer's contract ends",
                error_code="ORDER_RESCHEDULE_PAST_CONTRACT_END",
            )
        if (window_start, window_end) == (order.delivery_window_start, order.delivery_window_end):
            return
        if SCHEDULE_WINDOW_INVALID in codes:
            raise ValidationError(
                "The delivery window must start before it ends", error_code="ORDER_RESCHEDULE_WINDOW_INVALID"
            )
        if SCHEDULE_WINDOW_PASSED in codes:
            raise ValidationError(
                "That delivery window has already ended today", error_code="ORDER_RESCHEDULE_WINDOW_PASSED"
            )

    @classmethod
    def _apply_reschedule(
        cls,
        order_id: int,
        *,
        delivery_date: Optional[date],
        window_start: Optional[time],
        window_end: Optional[time],
        actor_user_id: int,
        reason: Optional[str],
        expected_delivery_status: Optional[DeliveryStatus],
    ) -> RescheduleOutcome:
        """Lock, validate, write and commit one reschedule (spec §3.4 steps 1-5).

        The locks are `lock_delivery_then_order`'s, in its order. Everything
        after the locks reads only the two locked instances.

        The whole body is one transaction, so a refusal rolls back, lets go of
        both locks at once, and leaves nothing half-written.
        """
        from business_app.services.delivery_service import DeliveryService
        from business_app.services.payment_service import PaymentService
        from business_app.services.staff_service import StaffService
        from business_app.utils.delivery_window import format_delivery_window
        from business_app.utils.exceptions import ValidationError
        from business_app.utils.transactions import atomic_transaction

        with atomic_transaction():
            delivery, order = cls.lock_delivery_then_order(order_id)

            block_code = cls.reschedule_block_code(order)
            # First: a zone-held order may have no Delivery row, and the generic branch below reads its status.
            # Refused under the locks, before any write (so the Click payment window is never reopened).
            if block_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE:
                raise reschedule_outside_zone_error()
            if block_code == "ORDER_NOT_RESCHEDULABLE":
                raise ValidationError(
                    f"Order {order.order_number} is {order.status.value}; only an active order can be rescheduled",
                    error_code=block_code,
                )
            if block_code is not None:
                raise ValidationError(
                    f"This order's delivery is {delivery.status.value} and can no longer be rescheduled",
                    error_code=block_code,
                )
            pre_status = delivery.status if delivery is not None else None
            if expected_delivery_status is not None and pre_status != expected_delivery_status:
                current = pre_status.value if pre_status is not None else "none"
                raise ValidationError(
                    f"Only {expected_delivery_status.value} deliveries can be re-dispatched "
                    f"(current status: {current})",
                    error_code="STAFF_DELIVERY_NOT_REDISPATCHABLE",
                )
            if delivery is not None and delivery_date is None:
                raise ValidationError(
                    "A delivery date is required once the order has been released to drivers",
                    error_code="DELIVERY_DATE_REQUIRED",
                )
            # F10, judged here and nowhere else, on the locked order. It comes
            # after the re-dispatch guard, so a row a colleague already re-dated
            # reads as that, never as a date or window refusal.
            cls._refuse_disallowed_schedule(order, delivery_date, window_start, window_end)

            # The pre-write picture the post-commit notices need (step 4).
            old_driver_user_id = delivery.delivery_person_id if delivery is not None else None
            driver_loses_stop = cls.driver_holding_stop(delivery) is not None
            # R13, through the same call the detail payload publishes as
            # `reschedule_notifies_customer`, so the modal's promise and the
            # notice queued after the commit are one expression. Safe here:
            # `order.delivery` was expired above and resolves to the locked row,
            # still in its pre-reschedule status.
            notify_customer = cls.will_notify_customer(order)
            # Captured beside it for the same reason: after the write, nothing
            # can tell any more whether this re-date notified anyone.
            customer_channel = cls.customer_notice_channel(order) if notify_customer else None
            from_date = order.delivery_date
            from_start, from_end = order.delivery_window_start, order.delivery_window_end

            order.delivery_date = delivery_date
            order.delivery_window_start = window_start
            order.delivery_window_end = window_end

            now = get_utc_now()
            landed_status = None
            if delivery is not None:
                # R23: a reschedule never confirms an order. Its only order
                # move is R6's out_for_delivery -> confirmed (a direct write
                # plus history, no CONFIRMED side effects). A PENDING order
                # that owns a row stays PENDING: confirming it would go through
                # `update_order_status`, which deducts a non-cash order's stock
                # on CONFIRMED, for an order nobody has paid for.
                post_status = OrderStatus.CONFIRMED if order.status == OrderStatus.OUT_FOR_DELIVERY else order.status
                # R5, read off the NEW date: past its release instant -> back in
                # today's pool; otherwise held until that instant. Decided on
                # the status the order will have after the pull-back below.
                #
                # Whether that status may be offered to drivers is the release
                # gate's own constant, asked here rather than restated. So a
                # PENDING order's row is held even on a due date (R23's
                # corollary): `scheduled` would put an unpaid order in today's
                # pool and broadcast it. Confirming the order releases the held
                # row: CONFIRMED runs `ensure_delivery_if_due`, which hands it
                # to `_release_held_delivery`.
                landed_status = (
                    DeliveryStatus.SCHEDULED
                    if post_status in RELEASABLE_ORDER_STATUSES and cls.release_at(order) <= now
                    else DeliveryStatus.RESCHEDULED
                )
                StaffService._pull_back_delivery(
                    delivery,
                    actor_user_id,
                    target_status=landed_status,
                    reason=reason,
                    notes=f"Rescheduled to {delivery_date.isoformat()}",
                    restore_order=(post_status != order.status),
                )
                DeliveryService().stamp_schedule(delivery, order, now=now)
            # A staff re-date gives an unpaid online order a fresh payment window from now (owner ruling 2026-11-02),
            # also after a failed delivery or a driver's stop: no deadline bound it there, and the old one has passed.
            PaymentService.reopen_click_payment_window(order, now=now)
            delivery_id = delivery.id if delivery is not None else None

        return RescheduleOutcome(
            order_id=order_id,
            delivery_id=delivery_id,
            new_date=delivery_date,
            pre_status=pre_status,
            landed_status=landed_status,
            old_driver_user_id=old_driver_user_id,
            driver_loses_stop=driver_loses_stop,
            notify_customer=notify_customer,
            customer_channel=customer_channel,
            # JSON-safe values only: the audit row's column is JSON, and a
            # `date` in it is dropped with nothing but a log line.
            audit={
                "actor_user_id": actor_user_id,
                "from_delivery_date": from_date.isoformat() if from_date else None,
                "from_window": format_delivery_window(from_start, from_end),
                "to_delivery_date": delivery_date.isoformat() if delivery_date else None,
                "to_window": format_delivery_window(window_start, window_end),
                "delivery_status_before": pre_status.value if pre_status else None,
                "driver_before": old_driver_user_id,
                # The row status THIS transaction committed. An order with no
                # row reports None even when the release gate creates one
                # straight after.
                "landed_status": landed_status.value if landed_status else None,
                "reason": reason,
            },
        )

    @classmethod
    def _run_post_commit(cls, outcome: RescheduleOutcome) -> None:
        """The side effects of a committed reschedule (spec §3.4 step 6).

        Each step is isolated by `best_effort_step`, so a broker or webhook outage
        in one cannot swallow the others. The customer notice matters most
        when the driver's does not go out, and the reverse.
        """
        from business_app import db
        from business_app.utils.transactions import best_effort_step

        event = "order_reschedule_post_commit_failed"
        if outcome.landed_status == DeliveryStatus.SCHEDULED and outcome.pre_status != DeliveryStatus.SCHEDULED:
            # Newly in today's pool. A same-day edit of a row that was already
            # in the pool is not a new order to anyone, so it is not
            # re-broadcast. A PENDING order's row never lands `scheduled`
            # (R23's corollary), so an unpaid order is never offered here.
            best_effort_step(event, outcome.order_id, "offer_to_drivers", cls._offer_to_drivers, outcome.delivery_id)
        if outcome.delivery_id is None:
            # No row: only the order's date moved, so ask the release gate, as
            # before this feature. An undated or due-today order gets its
            # delivery now rather than at the next sweep tick; `create_delivery`
            # makes its own offer, which is why the branch above skips no-row
            # orders.
            best_effort_step(
                event,
                outcome.order_id,
                "release",
                lambda: cls.ensure_delivery_if_due(db.session.get(Order, outcome.order_id)),
            )
        if outcome.notify_customer:
            best_effort_step(event, outcome.order_id, "customer_notice", cls._notify_customer, outcome.order_id)
        if outcome.driver_loses_stop:
            best_effort_step(
                event,
                outcome.order_id,
                "route_refresh",
                cls._refresh_old_drivers_route,
                outcome.old_driver_user_id,
                outcome.delivery_id,
            )
        best_effort_step(event, outcome.order_id, "audit", cls._log_reschedule_audit, outcome)

    @staticmethod
    def _offer_to_drivers(delivery_id: int) -> None:
        """The same fan-out a brand-new delivery gets: the auto-assign timer,
        then the diversion evaluator, which itself broadcasts."""
        from business_app import db
        from business_app.services.delivery_service import DeliveryService

        DeliveryService().offer_to_drivers(db.session.get(Delivery, delivery_id))

    @staticmethod
    def _notify_customer(order_id: int) -> None:
        """Only the order id travels. The task re-reads the live order when it
        sends, so a quick second correction goes out with the corrected date."""
        from business_app.tasks.notification_tasks import send_delivery_rescheduled_notification_task

        send_delivery_rescheduled_notification_task.delay(order_id)

    @staticmethod
    def _refresh_old_drivers_route(driver_user_id: int, delivery_id: int) -> None:
        """The existing route-updated push, so the driver's route card redraws
        without the stop `_pull_back_delivery` took off their sequence. It names
        that stop, so a screen of it the driver has open gives way."""
        from business_app.services.route_edit_service import RouteEditService

        RouteEditService.refresh_route_card(driver_user_id, delivery_id=delivery_id)

    @staticmethod
    def _log_reschedule_audit(outcome: RescheduleOutcome) -> None:
        """After the commit, so only a reschedule that happened is ever recorded."""
        from business_app.utils.audit_logger import AuditEventType, AuditSeverity, audit_logger

        audit_logger.log_event(
            event_type=AuditEventType.ORDER_UPDATED,
            action="order_rescheduled",
            severity=AuditSeverity.HIGH,
            resource_type="order",
            resource_id=str(outcome.order_id),
            additional_data=outcome.audit,
        )
