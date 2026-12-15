"""
Order-related Celery tasks for the Water Business Platform
This file should be placed in business_app/tasks/order_tasks.py
"""

from celery import shared_task
from celery.utils.log import get_task_logger
from datetime import datetime, timezone, timedelta
from flask import current_app

from business_app.models.order import Order
from business_app.models.user import User
from business_app.services.order_service import PAYMENT_DEADLINE_STATUSES, OrderService
from business_app.services.order_zone_service import OrderZoneService
from business_app.services.notification_service import NotificationService
from business_app.utils.payment_projection import is_online_rail
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus, UserRole, UserStatus
from business_app.utils.timezone_utils import get_utc_now
from business_app import db
from shared.settings import get_setting

logger = get_task_logger(__name__)

# The stored rails `cancel_abandoned_orders` looks at: those a customer's Pay opens a checkout for
# (`payment_projection.is_online_rail`, the one expression of "online"), so its query cannot drift from the rule.
_ONLINE_METHODS = [method for method in PaymentMethod if is_online_rail(method)]


@shared_task(time_limit=600, soft_time_limit=540)
def auto_confirm_pending_orders():
    """Confirm the paid or cash orders still Pending ORDER_AUTO_CONFIRM_AFTER_MINUTES after they were placed (Settings
    page, group Orders; how often this runs is the beat setting SCHEDULE_AUTO_CONFIRM_ORDERS_EVERY_MINUTES).

    A paid or cash order the delivery zone holds (`OrderZoneService.zone_hold`: its address is outside the zone and it
    has no Delivery row, owner decision 2 of 2026-12-14) is skipped quietly, counted in `zone_held_count` and flagged
    to an admin once a week (`OrderZoneService.alert_once`); no confirm is tried, so no ERROR repeats every tick.
    Once an admin moves its address into the zone, the next run confirms it."""
    try:
        logger.info("Auto-confirming pending orders")

        cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=get_setting("ORDER_AUTO_CONFIRM_AFTER_MINUTES"))

        # Local import: the service imports the tasks package for its push hook.
        from business_app.services.sales.agent_order_confirmation_service import AgentOrderConfirmationService

        pending_orders = Order.query.filter(
            Order.status == OrderStatus.PENDING,
            Order.created_at < cutoff_time,
            # D5: an order a sales agent placed on a store's behalf belongs to the
            # store until it answers or the request expires. Confirming it here would
            # make the Confirm/Decline buttons already sitting in the store's chat a
            # lie, and `sales.expire_agent_order_confirmations` owns the fallback.
            AgentOrderConfirmationService.pending_request_filter(),
        ).all()

        order_service = OrderService()
        confirmed_count = 0
        failed_count = 0
        zone_held_count = 0

        for order in pending_orders:
            try:
                # Check if payment is completed or cash on delivery
                if (order.payment and order.payment.status == PaymentStatus.COMPLETED) or (
                    order.payment and order.payment.payment_method.value == "cash"
                ):
                    if OrderZoneService.zone_hold(order):
                        zone_held_count += 1
                        OrderZoneService.alert_once(order, stage="pending")
                        logger.info("Order %s not auto-confirmed: its address is outside the delivery zone", order.id)
                        continue

                    order_service.update_order_status(
                        order.id, OrderStatus.CONFIRMED, notes="Auto-confirmed - payment verified"
                    )
                    # Defence in depth: surface the silent failure mode where
                    # the order is committed as CONFIRMED but delivery creation
                    # fails inside _handle_status_change_actions.
                    #
                    # "No delivery after confirmation" used to mean something
                    # broke. For a future-dated order it is now the CORRECT
                    # expected state -- the release sweep creates the delivery
                    # on its morning -- so the release gate is consulted before
                    # crying wolf. This feature's stated risk is that "nothing
                    # was due" and "the sweep is broken" look identical from
                    # outside; an ERROR per scheduled order would poison the one
                    # channel that has to stay meaningful.
                    from business_app.services.order_schedule_service import OrderScheduleService

                    db.session.refresh(order)
                    if not order.delivery and not OrderScheduleService.is_awaiting_release(order):
                        logger.error(
                            "Order %s auto-confirmed but delivery was NOT created — address_id=%s, delivery_date=%s",
                            order.id,
                            order.delivery_address_id,
                            order.delivery_date,
                        )
                    confirmed_count += 1
                    logger.info(f"Auto-confirmed order {order.id}")

            except Exception as e:
                # Roll back so a poisoned session doesn't cascade into the next iteration.
                db.session.rollback()
                failed_count += 1
                logger.exception(f"Failed to auto-confirm order {order.id}: {e}")
                continue

        logger.info(
            f"Auto-confirmed {confirmed_count} pending orders ({failed_count} failed, "
            f"{zone_held_count} held outside the delivery zone)"
        )
        return {"confirmed_count": confirmed_count, "failed_count": failed_count, "zone_held_count": zone_held_count}

    except Exception as e:
        logger.error(f"Failed to auto-confirm pending orders: {e}")
        return {"error": str(e)}


@shared_task(time_limit=600, soft_time_limit=540)
def cancel_abandoned_orders():
    """Cancel unpaid online orders whose payment deadline has passed (spec 2026-10-27 §4.4; 2026-10-23 §4.5).

    It cancels exactly the orders whose Pay is refused as DEADLINE_PASSED (`payment_projection.pay_refusal`, the one
    Pay rule, asked at this run's instant), so Pay disappears and the sweep cancels at the same deadline
    (`OrderService.payment_deadline`: CLICK_PAYMENT_WINDOW_HOURS from when the order became payable on Click, later
    for a subscription order still inside its delivery window). That one check also spares a paid order, one
    holding money, a cash or business-account order and one the driver has.

    The candidate query is only a cheap superset, read without locks: online orders that are pending, confirmed or
    preparing, whose payment window opened at least CLICK_PAYMENT_WINDOW_HOURS ago and that no store or staff
    answer still owns. Each candidate is then decided and cancelled in its own transaction, on its rows locked and
    re-read (`OrderService.cancel_unpaid_order_past_deadline`): a Click payment or a driver's pickup that committed
    after the candidate read is seen there, and one that arrives later waits for the cancel. The customer is told
    "not paid by <deadline>" by `send_payment_expired_notice_task`, published after the cancel committed, instead of
    the generic "status changed: cancelled" message."""
    try:
        logger.info("Cancelling abandoned orders")

        now = get_utc_now()
        cutoff_time = now - timedelta(hours=get_setting("CLICK_PAYMENT_WINDOW_HOURS"))

        # Local import: the service imports the tasks package for its push hook.
        from business_app.services.sales.agent_order_confirmation_service import AgentOrderConfirmationService
        from business_app.services.order_schedule_service import OrderScheduleService

        candidate_ids = [
            order_id
            for (order_id,) in db.session.query(Order.id)
            .filter(
                Order.status.in_(PAYMENT_DEADLINE_STATUSES),
                Order.payment_method.in_(_ONLINE_METHODS),
                # `<=`: Pay closes AT the deadline, so an order whose window opened exactly 24 h ago is a candidate.
                Order.payment_window_start <= cutoff_time,
                # D5, the SAME clause `auto_confirm_pending_orders` applies: an order a sales
                # agent placed on a store's behalf belongs to the store until it answers or the
                # request expires. This sweep does not confirm, it CANCELS, releasing the
                # prepayment and telling the shop "no payment received" about an order it was
                # never asked to pay online.
                AgentOrderConfirmationService.pending_request_filter(),
                # F1 (docs/superpowers/specs/2026-09-25-failed-delivery-awaits-new-date-design.md):
                # a failed delivery never ends its order. One that waits for a new date is
                # staff's to re-date or close, never this sweep's, however old. The predicate's
                # SQL twin, correlated to this order through its delivery.
                ~Order.delivery.has(OrderScheduleService.awaiting_new_date_filter()),
            )
            .order_by(Order.id)
            .all()
        ]
        # End the read. No lock is held from one order's transaction into the next.
        db.session.rollback()

        order_service = OrderService()
        cancelled_count = 0

        for order_id in candidate_ids:
            try:
                # Decides on the order's locked rows and commits the cancel; False when the order no longer qualifies
                # (paid, holding money, with the driver, inside its deadline) or another writer holds it.
                cancelled = order_service.cancel_unpaid_order_past_deadline(order_id, now=now)
            except Exception:
                # A deadlock or any other failure leaves the session unusable until it is rolled back; without
                # this, every later order in the run would fail too.
                db.session.rollback()
                logger.exception("Failed to cancel abandoned order %s", order_id)
                continue
            if not cancelled:
                continue

            cancelled_count += 1
            logger.info(f"Cancelled abandoned order {order_id}")
            try:
                send_payment_expired_notice_task.delay(order_id)
            except Exception:  # noqa: BLE001 - the cancel stands; only the notice is lost
                logger.exception("Failed to publish the payment-deadline notice for order %s", order_id)

        logger.info(f"Cancelled {cancelled_count} abandoned orders")
        return {"cancelled_count": cancelled_count}

    except Exception as e:
        db.session.rollback()
        logger.error(f"Failed to cancel abandoned orders: {e}")
        return {"error": str(e)}


@shared_task(bind=True, max_retries=3, default_retry_delay=60, time_limit=120, soft_time_limit=100)
def send_payment_expired_notice_task(self, order_id: int):
    """Tell the customer their order was cancelled because it was not paid by its deadline (spec 2026-10-23
    §4.5, §9): the customer bot's notice route, else email. A bot failure retries; email is one attempt."""
    from business_app.services import customer_notices

    try:
        return customer_notices.send_payment_expired(order_id)
    except customer_notices.RetryableNoticeError as exc:
        logger.warning("Payment-deadline notice for order %s will be retried: %s", order_id, exc)
        raise self.retry(exc=exc)


@shared_task(time_limit=600, soft_time_limit=540)
def monitor_order_anomalies():
    """Monitor for unusual order patterns that might indicate issues"""
    try:
        logger.info("Monitoring order anomalies")

        # Check for unusual patterns in the last hour
        one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)

        recent_orders = Order.query.filter(Order.created_at >= one_hour_ago).all()

        anomalies = []

        # Check for duplicate orders from same user
        user_order_counts = {}
        for order in recent_orders:
            user_order_counts[order.user_id] = user_order_counts.get(order.user_id, 0) + 1

        max_orders_per_hour = get_setting("ORDER_ANOMALY_MAX_ORDERS_PER_HOUR")
        for user_id, count in user_order_counts.items():
            if count > max_orders_per_hour:
                user = User.query.get(user_id)
                anomalies.append(
                    {
                        "type": "excessive_orders",
                        "description": f"User {user.email if user else user_id} placed {count} orders in 1 hour",
                        "severity": "medium",
                    }
                )

        # Check for unusually large orders
        large_order_threshold = current_app.config["LARGE_ORDER_THRESHOLD_UZS"]
        for order in recent_orders:
            if order.total_amount > large_order_threshold:
                anomalies.append(
                    {
                        "type": "large_order",
                        "description": (
                            f"Order {order.order_number} has unusually large amount: {order.total_amount} UZS"
                        ),
                        "severity": "low",
                    }
                )

        # Check for orders with no items
        for order in recent_orders:
            if len(order.order_items) == 0:
                anomalies.append(
                    {
                        "type": "empty_order",
                        "description": f"Order {order.order_number} has no items",
                        "severity": "high",
                    }
                )

        # Send alerts for high severity anomalies
        high_severity_anomalies = [a for a in anomalies if a["severity"] == "high"]

        if high_severity_anomalies:
            admin_users = User.query.filter(
                User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
            ).all()

            notification_service = NotificationService()

            for admin in admin_users:
                notification_service.send_notification(
                    admin.id,
                    "order_anomaly_alert",
                    template_data={"anomaly_count": len(high_severity_anomalies), "anomalies": high_severity_anomalies},
                )

        logger.info(f"Order anomaly monitoring completed: {len(anomalies)} anomalies detected")
        return {
            "total_anomalies": len(anomalies),
            "high_severity": len(high_severity_anomalies),
            "anomalies": anomalies,
        }

    except Exception as e:
        logger.error(f"Failed to monitor order anomalies: {e}")
        return {"error": str(e)}


@shared_task(time_limit=300, soft_time_limit=240)
def release_due_scheduled_orders():
    """Hand every due future-dated order to the drivers.

    A future-dated order has NO delivery row, which is exactly what makes it
    invisible to every driver-facing surface. This sweep is what ends that.
    A row held in `rescheduled` (released once, then moved to a later day) is
    the other shape of "not yet due", and is picked up the same way: the gate
    flips it back to `scheduled` and offers it again.

    Query-driven rather than a per-order `apply_async(eta=...)`: an ETA is lost
    if the broker or worker restarts, whereas a sweep that matches
    `delivery_date <= today` self-heals — a day of downtime releases on the next
    tick instead of stranding orders forever.

    A Confirmed or Preparing order with no Delivery row whose address the zone
    refuses (`OrderZoneService.zone_hold`, owner decision 3 of 2026-12-14) is not
    released: it stays as it is, is counted in `zone_held` and flagged to an admin
    once a week (`OrderZoneService.alert_once`), with no retry and no ERROR. A held
    `rescheduled` row is never zone-held (it has a Delivery row) and keeps
    releasing (decision 4).
    """
    from business_app.models.delivery import Delivery
    from business_app.services.order_schedule_service import OrderScheduleService, get_utc_now
    from business_app.utils.timezone_utils import utc_to_local
    from shared.constants import DISPLAY_TIMEZONE

    # Imported from order_schedule_service (not timezone_utils directly) so
    # that patching `business_app.services.order_schedule_service.get_utc_now`
    # in tests governs this sweep's clock too — the same symbol the gate
    # itself reads, not a second independent binding of it.
    local_today = utc_to_local(get_utc_now(), DISPLAY_TIMEZONE).date()

    candidates = (
        Order.query.outerjoin(Delivery, Delivery.order_id == Order.id)
        .filter(
            OrderScheduleService.held_order_candidates_filter(),
            Order.delivery_date <= local_today,
        )
        .all()
    )

    released = failed = awaiting = zone_held = 0
    now = get_utc_now()
    # Released later than this past its release time means beat skipped ticks (Settings page, group `system`).
    late_after = timedelta(minutes=get_setting("SCHEDULED_RELEASE_LATE_WARNING_MINUTES"))
    for order in candidates:
        try:
            if OrderZoneService.zone_hold(order):
                zone_held += 1
                OrderZoneService.alert_once(order, stage="confirmed")
                logger.info("Order %s not released: its address is outside the delivery zone", order.id)
                continue
            # The gate owns the decision; this loop must not re-test
            # `release_at <= now` itself. A second copy of that comparison is
            # exactly the two-places-deciding-one-thing failure mode.
            if OrderScheduleService.ensure_delivery_if_due(order) is None:
                awaiting += 1
                continue
            # `released` is incremented last, after the late-warning check, so
            # the two counters stay disjoint by construction: an order only
            # ever lands in `released` once the entire try body — including
            # this lookup — has completed without raising. If this block ever
            # did raise, the order must land in `failed` alone, not both.
            release_at = OrderScheduleService.release_at(order)
            if release_at and now - release_at > late_after:
                logger.warning(
                    "Order %s released %.0f min late — check celery beat health",
                    order.id,
                    (now - release_at).total_seconds() / 60,
                )
            released += 1
        except Exception:
            db.session.rollback()
            failed += 1
            logger.exception("Failed to release scheduled order %s", order.id)

    # Logged on EVERY tick, including quiet ones. A future-dated order is
    # invisible by design, so "nothing happened" and "the sweep is broken" look
    # identical from the outside — this line is the only routine signal that
    # separates them, and it is what prod forensics query in Loki.
    logger.info(
        "scheduled_order_release released=%d failed=%d awaiting=%d zone_held=%d",
        released,
        failed,
        awaiting,
        zone_held,
    )
    return {"released": released, "failed": failed, "awaiting": awaiting, "zone_held": zone_held}
