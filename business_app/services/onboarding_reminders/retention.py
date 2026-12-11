"""D21: a recorded "What stopped you?" reason is kept for REASON_RETENTION_DAYS and then deleted.

Only the `reason_given` events go; every other nudge event is the audit trail and stays.
"""

from datetime import datetime, timedelta

from business_app import db
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.onboarding_reminders.config import REASON_RETENTION_DAYS
from business_app.utils.timezone_utils import ensure_utc


def purge_reason_events(now: datetime) -> int:
    """Delete the `reason_given` events older than the retention window, returning how many went.

    One bulk DELETE, committed here. `now` is taken as an instant (any zone), so the cutoff compares in UTC like the
    stored `created_at` values.
    """
    cutoff = ensure_utc(now) - timedelta(days=REASON_RETENTION_DAYS)
    deleted = ReorderReminderEvent.query.filter(
        ReorderReminderEvent.kind == "reason_given",
        ReorderReminderEvent.created_at < cutoff,
    ).delete(synchronize_session=False)
    db.session.commit()
    return deleted
