"""Task 12: the nudge tap endpoint (contract C-9).

Every case drives the real endpoint the bot calls, `POST /api/v1/onboarding/nudge-taps`, with the bodies the bot sends.
"""

from datetime import datetime, timedelta

import pytest

from business_app.models.customer_nudge import CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.utils.timezone_utils import ensure_utc
from shared.settings import get_setting
from tests.integration.nudge_builders import (  # noqa: F401
    NOW,
    event_tuples,
    make_nudge,
    nudge_clock_fixture,
    nudge_events,
    nudge_state,
    ok_data,
)
from tests.integration.reorder_reminder_builders import TASHKENT, customer_headers, make_customer

pytestmark = pytest.mark.integration

TAPS = "/api/v1/onboarding/nudge-taps"


def T(d, h, m=0):
    """A local instant in December 2026."""
    return datetime(2026, 12, d, h, m, tzinfo=TASHKENT)


@pytest.fixture(name="user")
def user_fixture(db):
    return make_customer(db, telegram=True)


def tap(app, client, user, **body):
    return client.post(TAPS, headers=customer_headers(app, user), json=body)


@pytest.mark.parametrize(
    "body, event",
    [
        ({"action": "continued"}, ("continued", None, 1)),
        ({"action": "help_requested"}, ("help_requested", None, 1)),
        ({"action": "reason_given", "reason": "delivery_time"}, ("reason_given", "delivery_time", 1)),
        ({"action": "later"}, ("later", None, 1)),
    ],
)
def test_each_tap_by_nudge_id_writes_its_event(app, client, db, nudge_clock, user, body, event):
    nudge_clock(T(10, 12))
    row = make_nudge(db, user, "cart", touches_sent=1, next_due_at=T(13, 9))
    data = ok_data(tap(app, client, user, nudge_id=row.id, **body))
    assert data["recorded"] is True and data["nudge_id"] == row.id
    assert [(e.kind, e.detail, e.step, e.actor_user_id) for e in nudge_events(row)] == [(*event, user.id)]


@pytest.mark.parametrize(
    "tap_at, due_before, due_after",
    [
        (T(10, 16, 30), T(11, 10), "2026-12-11T11:30:00+00:00"),
        (T(10, 20), T(11, 10), "2026-12-12T04:00:00+00:00"),
        (T(10, 20), T(13, 9), "2026-12-13T04:00:00+00:00"),
    ],
)
def test_later_moves_a_backend_touch_to_at_least_a_day_after_the_tap(
    app, client, db, nudge_clock, user, tap_at, due_before, due_after
):
    nudge_clock(tap_at)
    row = make_nudge(db, user, "address", touches_sent=1, next_due_at=due_before)
    assert ok_data(tap(app, client, user, action="later", nudge_id=row.id))["next_due_at"] == due_after
    assert ensure_utc(db.session.get(CustomerNudge, row.id).next_due_at).isoformat() == due_after


def test_later_with_no_touch_left_only_acknowledges(app, client, db, nudge_clock, user):
    nudge_clock(T(10, 12))
    row = make_nudge(db, user, "cart", touches_sent=2, next_due_at=None)
    data = ok_data(tap(app, client, user, action="later", nudge_id=row.id))
    assert data == {"recorded": True, "nudge_id": row.id, "next_due_at": None}
    assert db.session.get(CustomerNudge, row.id).next_due_at is None
    assert [t[0] for t in event_tuples(row)] == ["later"]


def test_later_on_a_ladder_is_recorded_only(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    row = make_nudge(db, user, "registration", touches_sent=1, last_activity_at=NOW - timedelta(hours=1))
    data = ok_data(tap(app, client, user, action="later", ladder="registration"))
    assert data == {"recorded": True, "nudge_id": row.id, "next_due_at": None}
    assert nudge_state(row) == ("open", None, None)
    assert [t[0] for t in event_tuples(row)] == ["later"]


def test_declined_closes_the_episode(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    row = make_nudge(db, user, "cart", touches_sent=2, next_due_at=None)
    ok_data(tap(app, client, user, action="declined", nudge_id=row.id))
    assert nudge_state(row) == ("closed", "declined", NOW)
    assert [t[:2] for t in event_tuples(row)] == [("closed", "declined")]


def test_declined_on_an_open_address_row_closes_it(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    row = make_nudge(db, user, "address", touches_sent=1, next_due_at=None)
    ok_data(tap(app, client, user, action="declined", nudge_id=row.id))
    assert nudge_state(row) == ("closed", "declined", NOW)
    assert [t[:2] for t in event_tuples(row)] == [("closed", "declined")]


def test_declined_on_an_already_closed_row_writes_no_second_closed_event(app, client, db, nudge_clock, user):
    # closed is terminal: the first close stands, a later tap neither re-closes nor re-reports it
    nudge_clock(NOW)
    row = make_nudge(db, user, "cart", touches_sent=2, next_due_at=None)
    ok_data(tap(app, client, user, action="declined", nudge_id=row.id))
    before = (nudge_state(row), event_tuples(row))
    nudge_clock(NOW + timedelta(hours=2))
    data = ok_data(tap(app, client, user, action="declined", nudge_id=row.id))
    assert data["recorded"] is True and data["nudge_id"] == row.id
    assert (nudge_state(row), event_tuples(row)) == before
    assert [t[0] for t in event_tuples(row)].count("closed") == 1


def test_declined_on_a_registration_row_leaves_it_open(app, client, db, nudge_clock, user):
    # spec 10.6: the tap closes backend kinds only; the ladder closes its own row with its closed/declined report
    nudge_clock(NOW)
    row = make_nudge(db, user, "registration", touches_sent=1, last_activity_at=NOW - timedelta(hours=1))
    assert ok_data(tap(app, client, user, action="declined", ladder="registration"))["nudge_id"] == row.id
    assert nudge_state(row) == ("open", None, None)
    assert [t[:2] for t in event_tuples(row)] == [("closed", "declined")]


def test_ladder_resolves_the_callers_open_row_else_the_latest(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    closed = make_nudge(db, user, "address_form", status="closed", touches_sent=1)
    assert ok_data(tap(app, client, user, action="continued", ladder="address_form"))["nudge_id"] == closed.id
    opened = make_nudge(
        db, user, "address_form", touches_sent=1, anchor_at=NOW - timedelta(hours=3), last_activity_at=NOW - timedelta(hours=1)
    )
    assert ok_data(tap(app, client, user, action="continued", ladder="address_form"))["nudge_id"] == opened.id


def test_ladder_with_no_row_records_on_the_caller_only(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    data = ok_data(tap(app, client, user, action="help_requested", ladder="registration"))
    assert data == {"recorded": True, "nudge_id": None, "next_due_at": None}
    (event,) = ReorderReminderEvent.query.filter_by(user_id=user.id).all()
    assert (event.kind, event.nudge_id, event.episode_id, event.is_dry_run) == ("help_requested", None, None, False)


@pytest.mark.parametrize("foreign", ["other_person", "deleted_in_merge"])
def test_tap_with_foreign_nudge_id_records_caller_only(app, client, db, nudge_clock, user, foreign):
    nudge_clock(T(10, 12))
    owner = make_customer(db, telegram=True)
    row = make_nudge(db, owner, "cart", touches_sent=1, next_due_at=T(11, 10))
    target_id = row.id if foreign == "other_person" else row.id + 1000
    for body in ({"action": "later"}, {"action": "declined"}, {"action": "reason_given", "reason": "price"}):
        response = tap(app, client, user, nudge_id=target_id, **body)
        assert response.status_code == 200
        assert response.get_json()["data"] == {"recorded": True, "nudge_id": None, "next_due_at": None}
    events = ReorderReminderEvent.query.filter_by(user_id=user.id).order_by(ReorderReminderEvent.id)
    assert [(e.kind, e.nudge_id) for e in events] == [("later", None), ("closed", None), ("reason_given", None)]
    row = db.session.get(CustomerNudge, row.id)
    assert (row.status, ensure_utc(row.next_due_at)) == ("open", T(11, 10))
    assert ReorderReminderEvent.query.filter_by(user_id=owner.id).count() == 0


@pytest.mark.parametrize(
    "body",
    [
        {"action": "continued"},
        {"action": "continued", "nudge_id": 1, "ladder": "registration"},
        {"action": "reason_given", "nudge_id": 1},
        {"action": "later", "nudge_id": 1, "reason": "price"},
        {"action": "reason_given", "nudge_id": 1, "reason": "too_far"},
        {"action": "snooze", "nudge_id": 1},
        {"action": "continued", "ladder": "cart"},
    ],
)
def test_a_tap_the_bot_never_sends_is_refused(app, client, db, user, body):
    assert tap(app, client, user, **body).status_code == 400
    assert ReorderReminderEvent.query.count() == 0


def test_taps_are_limited_per_customer(app, client, db, nudge_clock, user):
    nudge_clock(NOW)
    other = make_customer(db, telegram=True)
    assert get_setting("ONBOARDING_NUDGE_TAPS_PER_HOUR") == 30  # the literal the route held
    for _ in range(30):
        assert tap(app, client, user, action="continued", ladder="registration").status_code == 200
    over = tap(app, client, user, action="continued", ladder="registration")
    assert over.status_code == 429
    assert over.get_json()["error"] == "RATE_LIMIT_EXCEEDED"
    assert tap(app, client, other, action="continued", ladder="registration").status_code == 200


def test_a_tap_needs_a_login(app, db):
    response = app.test_client().post(TAPS, json={"action": "continued", "ladder": "registration"})
    assert response.status_code == 401
    assert ReorderReminderEvent.query.count() == 0
