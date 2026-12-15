"""
Subscription Celery tasks.

The daily job creates every subscription order the lead before its delivery, and the order for a
first delivery (or the first after a resume) inside the lead window is created at once by
`create_subscription_delivery_task`. The rule itself lives in `SubscriptionService.create_next_order`
and `business_app/services/subscription_schedule.py` (spec 2026-10-23 §4.3). The customer is told by
`send_subscription_notice_task`, published after each commit (§9).
"""

from celery import shared_task
from celery.utils.log import get_task_logger

from business_app.services.subscription_service import SubscriptionService
from business_app.utils.exceptions import ValidationError

logger = get_task_logger(__name__)


@shared_task(bind=True, max_retries=3, time_limit=600, soft_time_limit=540)
def create_subscription_delivery_task(self, subscription_id: int):
    """Create the order for a first delivery inside the lead window, at creation or resume (§4.3, §4.6).

    The DELIVERY is NOT created here. Delivery creation belongs to the
    CONFIRMED status transition (order_service._handle_status_change_actions),
    exactly as it does for an ordinary order, and a dated order is held until
    its day by OrderScheduleService.
    """
    try:
        result = SubscriptionService().create_next_order(subscription_id)
    except ValidationError as exc:  # paused or cancelled in the meantime: nothing to create
        logger.info("Subscription %s: no first order: %s", subscription_id, exc)
        return {"success": False, "subscription_id": subscription_id, "error": str(exc)}
    except Exception as exc:
        logger.error(f"Failed to create the first order of subscription {subscription_id}: {exc}")
        raise self.retry(exc=exc)
    logger.info("Subscription %s first order: %s", subscription_id, result)
    return result


@shared_task(bind=True, max_retries=3, default_retry_delay=60, time_limit=120, soft_time_limit=100)
def send_subscription_notice_task(self, log_id: int):
    """Send the notice one committed `SubscriptionLog` row owes (spec 2026-10-23 §9). Published by
    `subscription_notices.deliver` only after the row's transaction committed. A bot failure retries; the bot
    keeps it one message per notice id. Email is one attempt, never retried."""
    from business_app.services import customer_notices, subscription_notices

    try:
        return subscription_notices.send(log_id)
    except customer_notices.RetryableNoticeError as exc:
        logger.warning("Subscription notice for log %s will be retried: %s", log_id, exc)
        raise self.retry(exc=exc)


@shared_task(time_limit=600, soft_time_limit=540)
def process_daily_subscription_billing():
    """The daily job (SCHEDULE_SUBSCRIPTION_BILLING_TIME, 09:00 by default): create every subscription order whose
    delivery is due by the lead (§4.3)."""
    try:
        results = SubscriptionService().create_due_orders()
        logger.info(
            "Daily subscription orders: %s created, %s deliveries skipped, %s failed",
            results["successful"],
            results["skipped"],
            results["failed"],
        )
        return results
    except Exception as e:
        logger.error(f"Failed to process daily subscription orders: {e}")
        return {"error": str(e)}
