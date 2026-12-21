"""
Staff notification Celery tasks.
Handles sending notifications to staff bot via internal webhooks.
"""

import logging
import requests
import os
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4
from celery import shared_task

from business_app.tasks.secret_arguments import personal, secret_arguments

logger = logging.getLogger(__name__)

STAFF_BOT_WEBHOOK_URL = os.environ.get("STAFF_BOT_WEBHOOK_URL", "http://staff_bot:8081")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")


def _get_webhook_headers():
    """Build webhook headers with HMAC signature."""

    return {
        "Content-Type": "application/json",
    }


def _send_staff_webhook(endpoint: str, data: dict, timeout: int = 10) -> bool:
    """Send webhook to staff bot's internal server."""
    url = f"{STAFF_BOT_WEBHOOK_URL}{endpoint}"
    try:
        payload = dict(data or {})
        payload.setdefault("event_id", f"{endpoint.strip('/').replace('/', '_')}:{uuid4().hex}")
        payload.setdefault("event_timestamp", datetime.now(timezone.utc).isoformat())

        # Build HMAC signature
        import hmac
        import hashlib
        import json

        body = json.dumps(payload).encode("utf-8")
        # Dedicated staff_bot HMAC secret only. No JWT_SECRET_KEY fallback —
        # that's the auth-token trust boundary, not the webhook one.
        secret = WEBHOOK_SECRET
        if not secret:
            logger.error(
                "WEBHOOK_SECRET is not configured; refusing to send unsigned webhook for endpoint %s",
                endpoint,
            )
            return False

        signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

        headers = {
            "Content-Type": "application/json",
            "X-Bot-Webhook-Signature": signature,
        }

        response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        if response.status_code == 200:
            logger.info(f"Staff webhook sent successfully: {endpoint}")
            return True
        else:
            logger.warning(f"Staff webhook failed: {endpoint} -> {response.status_code}: {response.text}")
            return False
    except requests.exceptions.ConnectionError:
        logger.warning(f"Staff bot not reachable at {url} - notification skipped")
        return False
    except Exception as e:
        logger.error(f"Error sending staff webhook {endpoint}: {e}")
        return False


def _recipient_accept_block(delivery, user_id: int):
    """One recipient's `accept_block` for the new-order push. A recipient whose refusal cannot be worked out gets the
    push without one (the accept itself still refuses what it must) instead of stopping the push for every driver."""
    from business_app.services.delivery_assignment_service import DeliveryAssignmentService

    try:
        return DeliveryAssignmentService.accept_block(delivery, user_id)
    except Exception as exc:
        logger.warning(
            "new-order push: accept block for user %s on delivery %s could not be read, sent without one: %s",
            user_id,
            delivery.id,
            exc,
        )
        return None


@shared_task(
    name="staff.notify_new_order",
    bind=True,
    max_retries=2,
    default_retry_delay=30,
    **secret_arguments(order_info=personal),
)
def notify_staff_new_order(self, order_id: int, order_info: dict = None, exclude_driver_user_id: int = None):
    """
    Notify delivery persons about a new order available for pickup.

    Args:
        order_id: ID of the new order
        order_info: Pre-built order info dict (order_number, district, etc.)
        exclude_driver_user_id: driver who already received the targeted
            diversion offer for this order (route-UX plan 2026-08-11 §7,
            Task 13) — must not get a second Accept button.
    """
    try:
        # Celery's ContextTask already runs this task inside app.app_context()
        # (see tasks/celery_app.py); do NOT build a second app with create_app()
        # here — it re-ran env validation per order and was pure overhead.
        from business_app.models.delivery import Delivery, DeliveryPerson
        from business_app.models.user import User
        from business_app.services.bottle_tracking_service import BottleTrackingService
        from business_app.services.staff_service import StaffService

        # Read the delivery when the broadcast SENDS, not when it was queued. It
        # waits behind the diversion evaluator (and create_delivery's fallback),
        # and in that gap the order can be claimed, cancelled or moved to a later
        # day -- a RESCHEDULED row is driverless but not claimable (R3). Every
        # Accept on such a card could only be refused. No row at all means the
        # order was never released to drivers.
        delivery = Delivery.query.filter_by(order_id=order_id).first()
        if delivery is None or not StaffService.is_delivery_claimable(delivery):
            logger.info(
                "new-order broadcast skipped for order %s: delivery %s is not claimable (status=%s)",
                order_id,
                getattr(delivery, "id", None),
                getattr(getattr(delivery, "status", None), "value", None),
            )
            return

        # Every driver working now (THE active-driver rule: role, account and profile switch, so a person taken off
        # driving gets no customer's name and address) who has a profile and has not muted notifications.
        query = (
            BottleTrackingService.active_drivers_query()
            .filter(DeliveryPerson.notifications_muted.is_(False), User.telegram_id.isnot(None))
            .with_entities(User.id, User.telegram_id)
        )
        if exclude_driver_user_id is not None:
            query = query.filter(User.id != exclude_driver_user_id)
        delivery_persons = query.all()

        recipients = [dp for dp in delivery_persons if dp.telegram_id]
        telegram_ids = [dp.telegram_id for dp in recipients]

        if not telegram_ids:
            logger.info(f"No delivery persons to notify for order {order_id}")
            return

        # B-14: each recipient's Accept refusal (`accept_block`), so the bot draws the remedy instead of an Accept
        # that can only be refused. `joinable` is one answer for all: only a driver with no trip is refused for one,
        # and for them any open trip is joinable.
        accept_block_codes = {str(dp.telegram_id): _recipient_accept_block(delivery, dp.id) for dp in recipients}
        session_refused = next(
            (dp.id for dp in recipients if accept_block_codes[str(dp.telegram_id)] == "BOTTLE_SESSION_REQUIRED"), None
        )
        joinable = session_refused is not None and BottleTrackingService().any_joinable_for(session_refused)

        # Build order info if not provided. We need delivery_id so the
        # bot can render Accept/Decline buttons that route through the
        # standard accept flow.
        if not order_info:
            from business_app.models.order import Order
            from business_app.utils.address_helpers import get_address_line
            from business_app.utils.delivery_window import format_delivery_window

            order = Order.query.get(order_id)
            if not order:
                logger.warning(f"Order {order_id} not found for notification")
                return

            addr = order.delivery_address

            customer_name = f"{order.user.first_name} {order.user.last_name or ''}".strip() if order.user else ""
            items = [
                {
                    "product_name": oi.product.name if oi.product else "",
                    "quantity": oi.quantity,
                }
                for oi in (order.order_items or [])
            ]

            order_info = {
                "order_id": order_id,
                "delivery_id": delivery.id,
                "order_number": order.order_number,
                "customer_name": customer_name,
                "total_amount": float(order.total_amount) if order.total_amount else 0,
                "payment_method": order.payment_method.value if order.payment_method else "cash",
                "item_count": len(order.order_items) if order.order_items else 0,
                "items": items,
                "district": addr.district if addr else "",
                "address": get_address_line(addr),
                # `delivery_window` is the structured {start,end,kind,label}
                # payload staff_bot renders locally (see
                # staff_bot/utils/formatters.py:format_delivery_window_line).
                # The legacy `time_slot` shim it replaced is gone — Task 13
                # converted the last staff_bot reader.
                "delivery_window": format_delivery_window(order.delivery_window_start, order.delivery_window_end),
            }

        data = {
            "event_id": f"new_order:{self.request.id}",
            "order_id": order_id,
            "delivery_person_telegram_ids": telegram_ids,
            "order_info": order_info,
            "accept_block_codes": accept_block_codes,
            "joinable": joinable,
        }

        _send_staff_webhook("/internal/new-order", data)

    except Exception as e:
        logger.error(f"Error in notify_staff_new_order: {e}")
        raise self.retry(exc=e)


def _push_driver_event(task, route: str, telegram_id: int, event: str, payload: dict) -> dict:
    """Post one event to one driver's chat through the staff bot's ``/internal/<route>``; a send it did not take is
    retried.

    Keyed like `sales.push_sales_event`: Celery keeps `request.id` across `task.retry()`, so a retry collapses to one
    message in the staff bot's dedup. NOT a fixed per-request id: the bot holds an id for 24h, which would silently
    swallow a genuine repeat (a re-request after a decline, a second decision after an undo).
    """
    data = {"telegram_id": telegram_id, "event": event, "payload": payload}
    if task.request.id:
        data["event_id"] = f"{route}:{task.request.id}"
    if not _send_staff_webhook(f"/internal/{route}", data):
        raise task.retry(exc=RuntimeError(f"{route} webhook failed for {event}"))
    return {"success": True, "event": event, "telegram_id": telegram_id}


@shared_task(
    name="staff.push_bottle_event",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    **secret_arguments(payload=personal),
)
def push_bottle_event(self, telegram_id: int, event: str, payload: dict):
    """Push one bottle event (transfer waiting, join request, its answer) to one driver."""
    return _push_driver_event(self, "bottle-event", telegram_id, event, payload)


@shared_task(
    name="staff.push_expense_event",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    **secret_arguments(payload=personal),
)
def push_expense_event(self, telegram_id: int, event: str, payload: dict):
    """Push one decision on a driver's expense claim (approved, approved for less, rejected, approval undone) to him."""
    return _push_driver_event(self, "expense-event", telegram_id, event, payload)


@shared_task(
    name="staff.push_stock_event",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    **secret_arguments(payload=personal),
)
def push_stock_event(self, telegram_id: int, event: str, payload: dict):
    """Push one van-stock event (`shared.staff_constants.STOCK_EVENTS`: a count or load to answer, a case to
    explain, a decision, a transfer) to one driver."""
    return _push_driver_event(self, "stock-event", telegram_id, event, payload)


# A push that clears a staff-bot chat (a removal, a promotion to admin) keeps trying for about an hour: the chat still
# shows customers' addresses, and a staff bot that is restarting is down for minutes. Doubling from one minute, at most
# 15 minutes apart: 60 + 120 + 240 + 480 + 3 x 900 = 3600 seconds over its 7 retries. Both pushes are idempotent.
CHAT_CLEARING_MAX_RETRIES = 7
_CHAT_CLEARING_FIRST_DELAY = 60
_CHAT_CLEARING_LONGEST_DELAY = 15 * 60


def _retry_chat_clearing(task, message: str):
    """The retry of a chat-clearing push, with its backoff. The caller raises what this returns."""
    countdown = min(_CHAT_CLEARING_FIRST_DELAY * 2**task.request.retries, _CHAT_CLEARING_LONGEST_DELAY)
    return task.retry(exc=RuntimeError(message), countdown=countdown)


@shared_task(name="staff.push_staff_access_ended", bind=True, max_retries=CHAT_CLEARING_MAX_RETRIES)
def push_staff_access_ended(self, departure_id: int) -> dict:
    """Tell the staff bot that a person was removed from staff, so it ends their session there.

    The departure is read on every run: somebody who came back while the push waited keeps their session. Keyed on the
    departure, not on `request.id` as `_push_driver_event` is: one removal is one message, and a second removal of the
    same person is another row.
    """
    from business_app import db
    from business_app.models.staff_departure import StaffDeparture
    from business_app.services.staff_departure.service import StaffDepartureService

    departure = db.session.get(StaffDeparture, departure_id)
    if departure is None:
        return {"success": True, "skipped": "departure not found"}
    if departure.returned_at is not None:
        return {"success": True, "skipped": "returned to staff"}
    if not departure.user.telegram_id:
        return {"success": True, "skipped": "no telegram"}
    if not StaffDepartureService.had_staff_bot_access(departure):
        return {"success": True, "skipped": "never used the staff bot"}

    telegram_id = int(departure.user.telegram_id)
    data = {
        "telegram_id": telegram_id,
        "user_id": departure.user_id,
        "event_id": f"staff-access-ended:{departure.id}",
    }
    if not _send_staff_webhook("/internal/staff-access-ended", data):
        raise _retry_chat_clearing(self, f"staff-access-ended webhook failed for departure {departure.id}")
    return {"success": True, "telegram_id": telegram_id}


@shared_task(name="staff.push_staff_telegram_disconnected", bind=True, max_retries=CHAT_CLEARING_MAX_RETRIES)
def push_staff_telegram_disconnected(self, telegram_id: int, user_id: int) -> dict:
    """Tell the staff bot that a promotion to admin disconnected this Telegram from the account
    (`StaffService.set_account_role`), so it clears the chat as for a removal: the last route card shows customers'
    addresses. The bot leaves alone a chat that is linked to a staff account again by then.

    Queued by the caller after its commit. Keyed like `_push_driver_event`, on the Celery request a retry keeps: a
    second promotion of the same person is another message. The Telegram id stays readable in what Celery prints, as
    every Telegram id does (owner answer Q9-a, shared/personal_data.py).
    """
    data = {"telegram_id": telegram_id, "user_id": user_id, "reason": "promoted"}
    if self.request.id:
        data["event_id"] = f"staff-access-ended:{self.request.id}"
    if not _send_staff_webhook("/internal/staff-access-ended", data):
        raise _retry_chat_clearing(self, f"staff-access-ended webhook failed for the promotion of user {user_id}")
    return {"success": True, "telegram_id": telegram_id}


@shared_task(name="staff.notify_order_cancelled", bind=True, **secret_arguments(order_info=personal))
def notify_staff_order_cancelled(self, telegram_id: str, order_info: dict):
    """Notify delivery person that an assigned order was cancelled."""
    if not telegram_id:
        return
    _send_staff_webhook(
        "/internal/order-cancelled",
        {
            "event_id": f"order_cancelled:{self.request.id}",
            "telegram_id": telegram_id,
            "order_info": order_info,
        },
    )


def _delivery_awaiting_new_date(delivery_id: int):
    """The delivery, read now, while it still awaits a new date (F1); otherwise None.

    Both alert tasks ask this every time they run. A queued alert can wait behind a
    re-date or an order cancel, and a card asking for a date that was already given
    only sends an operator to a refusal.
    """
    from business_app import db
    from business_app.models.delivery import Delivery
    from business_app.services.order_schedule_service import OrderScheduleService

    delivery = db.session.get(Delivery, delivery_id)
    if delivery is None or delivery.order is None or not OrderScheduleService.awaiting_new_date(delivery.order):
        return None
    return delivery


def _alert_chat_id(user) -> Optional[int]:
    """The chat the staff bot addresses `user` at, or None for a Telegram id that holds no
    number. Logged and skipped, so one bad row costs only its own alert."""
    try:
        return int(user.telegram_id)
    except (TypeError, ValueError):
        logger.warning("delivery-failed alert: user %s has an unusable telegram_id %r", user.id, user.telegram_id)
        return None


@shared_task(name="staff.notify_delivery_failed")
def notify_delivery_failed(delivery_id: int, actor_user_id: Optional[int]):
    """Alert the staff who can give a failed delivery a new date (F7).

    Queued by `StaffService.update_delivery_status` once a failure commits, from the
    driver bot and from the admin Delivery page alike. The admin panel has no push
    channel, so the staff bot is the only one that reaches a person.

    Recipients: operators the staff bot would let in, and active admins and managers,
    each with a Telegram id. A person who holds both is one recipient and counts as an
    operator, so they get the date buttons. The person who marked the failure already
    knows and is left out. Each recipient gets one `push_delivery_failed`, in their own
    language. Each recipient is isolated: a Telegram id that holds no number, or a publish
    the broker drops, loses that person's alert and nobody else's.

    The card carries no date bounds. The bot fetches them for the one delivery when an
    operator taps.
    """
    from business_app.models.user import User
    from business_app.services.staff_service import StaffService
    from business_app.utils.exceptions import ForbiddenError
    from shared.enums import UserRole

    delivery = _delivery_awaiting_new_date(delivery_id)
    if delivery is None:
        logger.info("delivery-failed alert skipped for delivery %s: it no longer awaits a new date", delivery_id)
        return {"success": False, "reason": "not_awaiting_new_date", "delivery_id": delivery_id}

    # telegram_id -> (user, is_operator). Operators go first, so a manager who is also
    # an operator keeps the operator's card.
    recipients = {}
    operators = (
        User.query.filter(
            StaffService.staff_role_member_filter(UserRole.OPERATOR.value),
            User.status == "active",
            User.telegram_id.isnot(None),
        )
        .order_by(User.id)
        .all()
    )
    for operator in operators:
        try:
            # The staff bot's own door: an operator it refuses could not open the card.
            StaffService.assert_staff_active(operator)
        except ForbiddenError:
            continue
        chat_id = _alert_chat_id(operator)
        if chat_id is not None:
            recipients.setdefault(chat_id, (operator, True))
    supervisors = (
        User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]),
            User.status == "active",
            User.telegram_id.isnot(None),
        )
        .order_by(User.id)
        .all()
    )
    for supervisor in supervisors:
        chat_id = _alert_chat_id(supervisor)
        if chat_id is not None:
            recipients.setdefault(chat_id, (supervisor, False))

    attempts = delivery.delivery_attempts or 0
    alert = {
        # Who and where, from the builder the operator's failed list uses too.
        **StaffService.failed_delivery_card(delivery),
        # A code: the staff bot words it in the reader's language.
        "reason": delivery.failed_delivery_reason,
        "attempts": attempts,
    }
    queued = 0
    for telegram_id, (recipient, is_operator) in recipients.items():
        if recipient.id == actor_user_id:
            continue
        try:
            push_delivery_failed.delay(
                delivery.id,
                attempts,
                telegram_id,
                {
                    **alert,
                    # One id per failure and person. A retry collapses in the staff bot's
                    # dedup, and a failure after a re-date alerts again.
                    "event_id": f"delivery-failed:{delivery.id}:{attempts}:{telegram_id}",
                    "telegram_id": telegram_id,
                    "is_operator": is_operator,
                    "language": recipient.preferred_language or "uz",
                },
            )
        except Exception as exc:  # noqa: BLE001 -- one recipient must not cost the rest their alert
            logger.warning(
                "delivery-failed alert for delivery %s not queued for user %s: %s", delivery.id, recipient.id, exc
            )
            continue
        queued += 1
    return {"success": True, "delivery_id": delivery_id, "recipients": queued}


@shared_task(
    name="staff.push_delivery_failed",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    **secret_arguments(payload=personal),
)
def push_delivery_failed(self, delivery_id: int, attempts: int, telegram_id: int, payload: dict):
    """Send one delivery-failed alert to one staff member's chat (F7).

    Modelled on `sales.push_sales_event`: a send the staff bot did not take is
    retried. Celery replays the same arguments, so the retry carries the same
    `event_id`, and the staff bot's dedup collapses it if the first send did land.

    Re-checked on every run, retries included. Once the delivery has been re-dated,
    its order closed, or it failed again, this alert is stale. A second failure queues
    its own alert, with the new attempt count. A stale run sends nothing and is not
    retried.
    """
    delivery = _delivery_awaiting_new_date(delivery_id)
    if delivery is None or (delivery.delivery_attempts or 0) != attempts:
        logger.info("delivery-failed alert for delivery %s, attempt %s, not sent: it is stale", delivery_id, attempts)
        return {"success": False, "reason": "stale", "delivery_id": delivery_id}
    if not _send_staff_webhook("/internal/delivery-failed", payload):
        raise self.retry(exc=RuntimeError(f"delivery-failed webhook failed for delivery {delivery_id}"))
    return {"success": True, "delivery_id": delivery_id}


def _pin_moved_since(address, payload: dict) -> bool:
    """Whether the address's pin is no longer the point the alert names (`lat`/`lng`): the guard's own
    `pin_changed`, and a point missing on either side counts as moved."""
    from business_app.services.address_guard_service import as_point, pin_changed

    sent = {"latitude": payload["lat"], "longitude": payload.get("lng")}
    return address is None or as_point(sent["latitude"], sent["longitude"]) is None or pin_changed(address, sent)


@shared_task(
    name="staff.notify_order_address_changed",
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    **secret_arguments(payload=personal),
)
def notify_order_address_changed(self, delivery_id: int, driver_id: int, payload: dict) -> dict:
    """Tell the driver on a stop that its address changed (the only loud push of the change): an admin
    moved the order to another address, or the address's own pin moved.

    Re-read on every run, retries included. When the delivery is gone, another driver holds the stop
    now, or the order's address or that address's pin is no longer the one this alert was built for,
    the alert is stale: the newer change queued its own. A stale run sends nothing and is not retried.
    The event id is built from the task id, which a retry keeps, so the staff bot's dedup collapses a
    send that did land.
    """
    from business_app.models.delivery import Delivery
    from business_app.services.order_schedule_service import OrderScheduleService

    delivery = Delivery.query.get(delivery_id)
    order = delivery.order if delivery is not None else None
    if (
        order is None
        or OrderScheduleService.driver_holding_stop(delivery) != driver_id
        or order.delivery_address_id != payload["delivery_address_id"]
        or ("lat" in payload and _pin_moved_since(order.delivery_address, payload))
    ):
        logger.info("order-address-changed alert for delivery %s not sent: it is stale", delivery_id)
        return {"success": False, "reason": "stale", "delivery_id": delivery_id}
    if not _send_staff_webhook(
        "/internal/order-address-changed", {**payload, "event_id": f"order_address_changed:{self.request.id}"}
    ):
        raise self.retry(exc=RuntimeError(f"order-address-changed webhook failed for delivery {delivery_id}"))
    return {"success": True, "delivery_id": delivery_id}


@shared_task(name="staff.alert_driver_expense_claimed")
def alert_driver_expense_claimed(expense_id: int) -> bool:
    """Post one Slack alert for a new driver expense claim. Returns whether Slack accepted it; never retried, so a
    refusal costs one missed post and never a second one."""
    from business_app.models.driver_expense import DriverCashExpense
    from business_app.services.driver_expense.alerts import DriverExpenseAlerts
    from business_app.utils import slack_alerts

    expense = DriverCashExpense.query.get(expense_id)
    if expense is None:
        logger.warning("driver-expense alert not sent: claim %s is gone", expense_id)
        return False
    return slack_alerts.send_slack_alert(DriverExpenseAlerts.claim_text(expense))


@shared_task(name="staff.driver_expense_digest")
def driver_expense_digest() -> int:
    """Once a day, list the claims still waiting after ``DRIVER_EXPENSE_DIGEST_AFTER_HOURS`` (setting), oldest first.

    Posts nothing and returns 0 when none wait. Returns the number of claims listed."""
    from datetime import timedelta

    from business_app.models.driver_expense import DriverCashExpense
    from business_app.services.driver_expense.alerts import DriverExpenseAlerts
    from business_app.utils import slack_alerts
    from shared.settings import get_setting

    now = datetime.now(timezone.utc)
    after_hours = get_setting("DRIVER_EXPENSE_DIGEST_AFTER_HOURS")
    waiting = (
        DriverCashExpense.query.filter(
            DriverCashExpense.status == DriverCashExpense.PENDING,
            DriverCashExpense.submitted_at <= now - timedelta(hours=after_hours),
        )
        .order_by(DriverCashExpense.submitted_at, DriverCashExpense.id)
        .all()
    )
    if not waiting:
        return 0
    slack_alerts.send_slack_alert(DriverExpenseAlerts.digest_text(waiting, now=now, after_hours=after_hours))
    return len(waiting)
