"""Task 10: the One Stop switch reaches the nudges, and a reminder's Need help question closes its series (C-9).

Every case drives the real endpoints the bot calls: `POST /api/v1/reorder-reminders/stop` with the bodies
the bot sends (an id for a backend nudge, a ladder name for a bot ladder) and `POST /api/v1/support/messages`
with the bodies the bot's support capture sends (a reminder's Need help question carries its `nudge_id`; any other
Support message carries none and closes nothing, owner decision 2026-12-11).
"""

from datetime import timedelta

import pytest
from sqlalchemy.exc import OperationalError

from business_app.models.customer_nudge import BACKEND_NUDGE_KINDS, BOT_LADDER_KINDS, NUDGE_KINDS, CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.support import SupportMessage
from business_app.services.onboarding_reminders import taps
from business_app.services.onboarding_reminders.eligibility import Never, evaluate
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.utils.timezone_utils import ensure_utc
from tests.integration.nudge_builders import (  # noqa: F401
    NOW,
    cart_lines,
    event_tuples,
    make_nudge,
    nudge_clock_fixture,
    nudge_state,
    ok_data,
    signed_post,
)
from tests.integration.reorder_reminder_builders import customer_headers, link, make_customer

pytestmark = pytest.mark.integration

STOP = "/api/v1/reorder-reminders/stop"
SUPPORT = "/api/v1/support/messages"


def _person_at_step(db, kind):
    """A customer stuck at the step `kind` reminds about, so no earlier §7.3 rule closes the row first."""
    if kind in ("registration", "registration_closed"):
        return make_customer(db, telegram=True, phone=None)
    holder = make_customer(db, telegram=True)
    if kind == "cart":
        cart_lines(db, holder, at=NOW - timedelta(hours=1))
    return holder


@pytest.mark.parametrize("kind", NUDGE_KINDS)
def test_stop_on_linked_sibling_silences_every_kind(app, client, db, nudge_clock, kind):
    nudge_clock(NOW)
    holder = _person_at_step(db, kind)
    tapper = make_customer(db, telegram=True)
    link(db, holder, tapper)
    row = make_nudge(
        db,
        holder,
        kind,
        touches_sent=1,
        last_activity_at=NOW - timedelta(hours=1) if kind in BOT_LADDER_KINDS else None,
    )
    body = {"nudge_id": row.id} if kind in BACKEND_NUDGE_KINDS else {}
    response = client.post(STOP, headers=customer_headers(app, tapper), json=body)
    assert response.status_code == 200
    assert response.get_json()["data"]["reorder_reminders"]["enabled"] is False
    stop = ReorderReminderEvent.query.filter_by(kind="stop").one()
    assert (stop.user_id, stop.episode_id, stop.detail, stop.actor_user_id) == (
        tapper.id,
        None,
        "telegram_button",
        tapper.id,
    )
    assert (stop.nudge_id, stop.step) == ((row.id, 1) if kind in BACKEND_NUDGE_KINDS else (None, None))
    if kind in BACKEND_NUDGE_KINDS:
        assert evaluate(holder, kind, NOW, nudge=row) == Never("stopped")
    else:
        data = ok_data(signed_post(app, client, {"telegram_id": holder.telegram_id, "action": "may_send", "ladder": kind}))
        assert data == {"send": False, "reason": "stopped", "welcome_coins": None}


def test_stop_by_ladder_links_the_callers_open_ladder_row(app, client, db, nudge_clock):
    nudge_clock(NOW)
    user = make_customer(db, telegram=True, phone=None)
    make_nudge(db, user, "registration", status="closed", touches_sent=1, anchor_at=NOW - timedelta(days=9))
    open_row = make_nudge(db, user, "registration", touches_sent=2, last_activity_at=NOW - timedelta(hours=1))
    response = client.post(STOP, headers=customer_headers(app, user), json={"ladder": "registration"})
    assert response.status_code == 200
    stop = ReorderReminderEvent.query.filter_by(kind="stop").one()
    assert (stop.nudge_id, stop.step) == (open_row.id, 2)


def test_stop_by_ladder_falls_back_to_the_latest_closed_row(app, client, db):
    user = make_customer(db, telegram=True, phone=None)
    make_nudge(db, user, "registration", status="closed", touches_sent=1, anchor_at=NOW - timedelta(days=9))
    latest = make_nudge(db, user, "registration", status="closed", touches_sent=3, anchor_at=NOW - timedelta(days=5))
    assert client.post(STOP, headers=customer_headers(app, user), json={"ladder": "registration"}).status_code == 200
    stop = ReorderReminderEvent.query.filter_by(kind="stop").one()
    assert (stop.nudge_id, stop.step) == (latest.id, 3)


def test_stop_by_ladder_with_no_row_still_switches_off(app, client, db):
    user = make_customer(db, telegram=True)
    response = client.post(STOP, headers=customer_headers(app, user), json={"ladder": "address_form"})
    assert response.status_code == 200
    assert response.get_json()["data"]["reorder_reminders"]["enabled"] is False
    stop = ReorderReminderEvent.query.filter_by(kind="stop").one()
    assert (stop.nudge_id, stop.step) == (None, None)


def test_stop_naming_someone_elses_nudge_switches_off_only_the_caller(app, client, db):
    owner = make_customer(db, telegram=True)
    caller = make_customer(db, telegram=True)
    row = make_nudge(db, owner, "cart", touches_sent=1)
    response = client.post(STOP, headers=customer_headers(app, caller), json={"nudge_id": row.id})
    assert response.status_code == 200
    assert response.get_json()["data"]["reorder_reminders"]["enabled"] is False
    assert ReorderReminderEvent.query.filter_by(kind="stop").one().nudge_id is None
    assert ReorderReminderSettingsService.effective_for([owner.id]).enabled is True


def test_stop_naming_a_dry_run_nudge_links_nothing(app, client, db):
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "cart", is_dry_run=True)
    assert client.post(STOP, headers=customer_headers(app, user), json={"nudge_id": row.id}).status_code == 200
    stop = ReorderReminderEvent.query.filter_by(kind="stop").one()
    assert (stop.nudge_id, stop.step) == (None, None)


@pytest.mark.parametrize(
    "body",
    [
        {"episode_id": 1, "nudge_id": 2},
        {"nudge_id": 2, "ladder": "registration"},
        {"episode_id": 1, "ladder": "address_form"},
        {"ladder": "cart"},
        {"nudge_id": "7"},
    ],
)
def test_stop_refuses_a_body_naming_two_links_or_an_unknown_one(app, client, db, body):
    response = client.post(STOP, headers=customer_headers(app, make_customer(db, telegram=True)), json=body)
    assert response.status_code == 400
    assert ReorderReminderEvent.query.count() == 0


def _open_series(db, user, kind, **kwargs):
    """An open live backend series of `kind` with its next touch due two hours from `NOW`."""
    return make_nudge(db, user, kind, touches_sent=1, next_due_at=NOW + timedelta(hours=2), **kwargs)


def _series(row):
    """`(status, close_reason, next_due_at as UTC, event kinds)` of the row, re-read from the database."""
    fresh = CustomerNudge.query.filter_by(id=row.id).populate_existing().one()
    due = ensure_utc(fresh.next_due_at) if fresh.next_due_at else None
    return fresh.status, fresh.close_reason, due, [e[0] for e in event_tuples(row)]


# An `_open_series` row nothing has touched: open, unclosed, its next touch where it was.
STILL_DUE = ("open", None, NOW + timedelta(hours=2), [])


def test_a_plain_support_message_closes_no_reminder_series(app, client, db, nudge_clock):
    """Owner decision 2026-12-11: a Support message typed anywhere but a reminder's Need help changes nothing. The
    body is the one the bot's plain capture sends (`support_capture.build_support_payload`, no `nudge_id`)."""
    nudge_clock(NOW)
    holder = make_customer(db, telegram=True)
    writer = make_customer(db, telegram=True)
    link(db, holder, writer)
    rows = [_open_series(db, holder, kind) for kind in ("registration_closed", "address", "cart")]
    own = _open_series(db, writer, "cart")
    body = {"message_type": "text", "content": "Which day do you deliver?"}
    response = client.post(SUPPORT, json=body, headers=customer_headers(app, writer))
    assert response.status_code == 200
    assert SupportMessage.query.filter_by(content="Which day do you deliver?").count() == 1
    assert [_series(row) for row in (*rows, own)] == [STILL_DUE] * 4


@pytest.mark.parametrize("kind", BACKEND_NUDGE_KINDS)
def test_a_need_help_question_closes_only_that_series(app, client, db, nudge_clock, kind):
    """The question filed through a reminder's Need help carries that reminder's id (the bot's
    `handlers/nudges.py` help capture): it closes that series `support`, written by a linked account too, and every
    other open series of the person keeps its next touch."""
    nudge_clock(NOW)
    holder = make_customer(db, telegram=True)
    writer = make_customer(db, telegram=True)
    link(db, holder, writer)
    tapped = _open_series(db, holder, kind)
    others = [_open_series(db, holder, other) for other in BACKEND_NUDGE_KINDS if other != kind]
    content = f"[Reminder: #{tapped.id} · address] Where do I type it?"
    body = {"message_type": "text", "content": content, "nudge_id": tapped.id}
    response = client.post(SUPPORT, json=body, headers=customer_headers(app, writer))
    assert response.status_code == 200
    assert SupportMessage.query.filter_by(content=body["content"]).count() == 1
    assert nudge_state(tapped) == ("closed", "support", NOW)
    assert event_tuples(tapped)[-1] == ("closed", "support", None, None)
    closed = ReorderReminderEvent.query.filter_by(nudge_id=tapped.id, kind="closed").one()
    assert closed.actor_user_id == writer.id
    assert [_series(row) for row in others] == [STILL_DUE] * len(others)


@pytest.mark.parametrize("named", ["foreign", "closed", "dry_run", "bot_ladder", "missing"])
def test_a_need_help_question_naming_no_open_series_of_theirs_closes_nothing(app, client, db, nudge_clock, named):
    """An id that is another customer's, closed, dry-run, a bot ladder's or gone closes nothing; the question is still
    captured and the caller's own open series keeps its next touch."""
    nudge_clock(NOW)
    caller = make_customer(db, telegram=True)
    stranger = make_customer(db, telegram=True)
    own = _open_series(db, caller, "cart")
    target = {
        "foreign": lambda: _open_series(db, stranger, "cart"),
        "closed": lambda: make_nudge(db, caller, "address", status="closed", close_reason="stopped"),
        "dry_run": lambda: _open_series(db, caller, "address", is_dry_run=True),
        "bot_ladder": lambda: make_nudge(db, caller, "address_form", last_activity_at=NOW - timedelta(hours=1)),
        "missing": lambda: None,
    }[named]()
    before = nudge_state(target) if target is not None else None
    nudge_id = target.id if target is not None else 999999
    body = {"message_type": "text", "content": "[Reminder: #9 · address] hello", "nudge_id": nudge_id}
    response = client.post(SUPPORT, json=body, headers=customer_headers(app, caller))
    assert response.status_code == 200
    assert SupportMessage.query.filter_by(content=body["content"]).count() == 1
    assert _series(own) == STILL_DUE
    if target is not None:
        assert nudge_state(target) == before
        assert [e for e in event_tuples(target) if e[0] == "closed"] == []


def test_a_failing_nudge_hook_never_costs_the_support_message(app, client, db, monkeypatch):
    user = make_customer(db, telegram=True)
    row = _open_series(db, user, "cart")

    def unreadable(self, user_id):
        raise OperationalError("SELECT users", {}, Exception("db hiccup"))

    monkeypatch.setattr(taps.CustomerLinkService, "get_cluster_user_ids", unreadable)
    response = client.post(SUPPORT, json={"content": "hi", "nudge_id": row.id}, headers=customer_headers(app, user))
    assert response.status_code == 200
    assert SupportMessage.query.filter_by(content="hi").count() == 1
    assert nudge_state(row)[0] == "open"
