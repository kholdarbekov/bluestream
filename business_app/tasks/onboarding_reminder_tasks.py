"""Celery entry points for the unfinished sign-up/address/checkout reminders (spec 2026-12-10 §10; contract C-10).

Registered in tasks/celery_app.py `include`. Both are NAMED tasks with no route, so they run on the default `celery`
queue every prod worker consumes; `onboarding.send_touch` is rate-limited in `task_annotations`.
"""

import logging

from celery import shared_task

from business_app import db, redis_client
from business_app.utils.run_lock import run_lock
from business_app.utils.timezone_utils import get_utc_now
from shared.redis_keyspace import RedisKeyspace

logger = logging.getLogger(__name__)

# The beat entry's time_limit: a crashed run never holds the lock longer than a run may last.
RUN_LOCK_SECONDS = 1800
# Telegram retries back off 60 s, 120 s, 240 s (as `reminders.send_reminder`'s).
SEND_RETRY_BASE_SECONDS = 60


@shared_task(name="onboarding.run_hourly")
def run_hourly_onboarding_reminders() -> dict:
    """The hourly sweep (`engine.run_hourly`) behind a Redis lock, returning its summary.

    The lock only keeps two runs from doing the same work twice: the unique indexes and the send task's own checks
    keep the rows right. Without Redis the run is skipped (fail closed, TIER_RELIABILITY); the next hour's run
    picks the work up.
    """
    from business_app.services.onboarding_reminders import engine

    with run_lock(
        redis_client,
        RedisKeyspace.onboarding_reminders_run_lock(),
        ttl=RUN_LOCK_SECONDS,
        logger=logger,
        log_prefix="onboarding_reminders",
    ) as skipped:
        if skipped:
            return skipped
        return engine.run_hourly()


@shared_task(name="onboarding.purge_reasons")
def purge_onboarding_reasons() -> int:
    """Delete the "What stopped you?" reasons past their retention window (D21), returning how many went."""
    from business_app.services.onboarding_reminders import retention

    return retention.purge_reason_events(get_utc_now())


@shared_task(name="onboarding.send_touch", bind=True, max_retries=3, default_retry_delay=SEND_RETRY_BASE_SECONDS)
def send_onboarding_touch(self, nudge_id: int, touch: int) -> str:
    """Send one touch after re-checking everything at send time (`messaging.send_touch`), returning its outcome.

    Published after the run's commit, expiring when the send window ends. A bot that could not be reached retries
    with backoff under the one notice id the bot sends once; nothing was recorded, so once the retries are spent the
    touch is still due and the next hourly run publishes it again.
    """
    from business_app.services.customer_notices import RetryableNoticeError
    from business_app.services.onboarding_reminders import messaging

    try:
        return messaging.send_touch(nudge_id, touch)
    except RetryableNoticeError as exc:
        db.session.rollback()  # ends the transaction holding the row lock; nothing was written
        if self.request.retries >= self.max_retries:
            logger.warning(
                "onboarding.send_touch nudge %s touch %s: the bot stayed unreachable: %s", nudge_id, touch, exc
            )
            return "failed:bot_unreachable"
        raise self.retry(exc=exc, countdown=SEND_RETRY_BASE_SECONDS * 2**self.request.retries)
