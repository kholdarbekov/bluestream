"""D21: a recorded "What stopped you?" reason is deleted once it is older than NUDGE_REASON_RETENTION_DAYS; the other
nudge events are kept (spec 2026-12-10 §10; contract C-10)."""

from datetime import timedelta

import pytest

from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.onboarding_reminders.retention import purge_reason_events
from business_app.services.reorder_reminders.events import record_event_at
from shared.settings import get_setting
from tests.integration.nudge_builders import NOW, make_nudge
from tests.integration.reorder_reminder_builders import _utc, make_customer

pytestmark = pytest.mark.integration


def test_reason_codes_older_than_a_year_are_deleted(db):
    retention_days = get_setting("NUDGE_REASON_RETENTION_DAYS")  # 365 with nothing saved
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "cart", touches_sent=1, next_due_at=NOW)
    old = record_event_at(
        _utc(NOW - timedelta(days=retention_days + 1)),
        user_id=user.id,
        kind="reason_given",
        nudge=row,
        detail="price",
    )
    young = record_event_at(
        _utc(NOW - timedelta(days=retention_days - 1)),
        user_id=user.id,
        kind="reason_given",
        nudge=row,
        detail="delivery_time",
    )
    other = record_event_at(
        _utc(NOW - timedelta(days=500)),
        user_id=user.id,
        kind="continued",
        nudge=row,
    )
    db.session.commit()
    old_id, young_id, other_id = old.id, young.id, other.id

    assert purge_reason_events(NOW) == 1

    assert {e.id for e in ReorderReminderEvent.query} == {young_id, other_id}
    assert db.session.get(ReorderReminderEvent, old_id) is None
