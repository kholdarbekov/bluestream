"""`POST /api/v1/bot/reminder-ladder`: the customer bot's sign-up / address-form ladder reports (spec 2026-12-10;
contract C-8). The bot signs the exact bytes it sends, so these tests do too."""

from datetime import UTC, datetime, timedelta

import pytest

from business_app.models.customer_nudge import CustomerNudge
from business_app.models.loyalty import LoyaltyProgram
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.onboarding_reminders.ladder_reports import LadderReportService
from business_app.services.reorder_reminders.settings import ACTOR_ADMIN, ACTOR_CUSTOMER, ReorderReminderSettingsService
from business_app.utils.timezone_utils import ensure_utc
from shared.business_config import ladder_open_bound_hours
from tests.integration.nudge_builders import (  # noqa: F401
    NOW,
    event_tuples,
    make_nudge,
    nudge_clock_fixture,
    nudge_state,
    ok_data,
    signed_post,
)
from tests.integration.reorder_reminder_builders import link, make_customer

pytestmark = pytest.mark.integration

LAST = "2026-12-11T10:58:00+05:00"
INVALID = "REMINDER_LADDER_REPORT_INVALID"
NOW_UTC = NOW.astimezone(UTC)


def _report(user, action, ladder, **fields):
    return {"telegram_id": user.telegram_id, "action": action, "ladder": ladder, **fields}


def test_may_send_for_an_unknown_telegram_id_is_a_neutral_yes(app, client, db):
    body = {"telegram_id": "999", "action": "may_send", "ladder": "registration"}
    assert ok_data(signed_post(app, client, body)) == {"send": True, "reason": None, "welcome_coins": None}


@pytest.mark.parametrize("off_by", [ACTOR_CUSTOMER, ACTOR_ADMIN])
def test_may_send_is_no_when_the_stop_switch_is_off_on_any_linked_account(app, client, db, off_by):
    user = make_customer(db, telegram=True)
    sibling = make_customer(db, telegram=True)
    link(db, user, sibling)
    via = "telegram_settings" if off_by == ACTOR_CUSTOMER else "admin_ui"
    reason = "asked by phone" if off_by == ACTOR_ADMIN else None
    ReorderReminderSettingsService.set(sibling.id, False, actor_kind=off_by, via=via, reason=reason)
    data = ok_data(signed_post(app, client, _report(user, "may_send", "registration")))
    assert data == {"send": False, "reason": "stopped", "welcome_coins": None}


def test_may_send_is_no_when_this_row_blocked_the_bot(app, client, db):
    user = make_customer(db, blocked_at=NOW - timedelta(days=1))
    data = ok_data(signed_post(app, client, _report(user, "may_send", "address_form")))
    assert data == {"send": False, "reason": "blocked", "welcome_coins": None}


def test_may_send_carries_the_unspent_welcome_coins(app, client, db):
    user = make_customer(db, telegram=True)
    db.session.add(LoyaltyProgram(name="Aqua Club", is_active=True, is_default=True, signup_bonus=200, points_expiry_days=365))
    db.session.commit()
    LoyaltyService().grant_welcome_bonus(user.id)
    data = ok_data(signed_post(app, client, _report(user, "may_send", "registration")))
    assert data == {"send": True, "reason": None, "welcome_coins": 200}


def test_opened_opens_one_address_form_row_and_stores_the_answer_time(app, client, db, nudge_clock):
    user = make_customer(db, telegram=True)
    nudge_clock(NOW)
    data = ok_data(signed_post(app, client, _report(user, "opened", "address_form", last_answer_at=LAST)))
    row = db.session.get(CustomerNudge, data["nudge_id"])
    assert (row.user_id, row.kind, row.step, row.status, row.touches_sent, row.is_dry_run) == (
        user.id,
        "address_form",
        "address",
        "open",
        0,
        False,
    )
    assert (ensure_utc(row.anchor_at), ensure_utc(row.last_activity_at)) == (
        NOW_UTC,
        datetime(2026, 12, 11, 5, 58, tzinfo=UTC),
    )
    assert event_tuples(row) == [("opened", None, None, None)]
    again = ok_data(
        signed_post(app, client, _report(user, "opened", "address_form", last_answer_at="2026-12-11T11:20:00+05:00"))
    )
    assert again["nudge_id"] == row.id
    db.session.expire_all()
    assert ensure_utc(db.session.get(CustomerNudge, row.id).last_activity_at) == datetime(2026, 12, 11, 6, 20, tzinfo=UTC)


def test_sent_opens_the_row_if_none_and_counts_each_touch(app, client, db, nudge_clock):
    user = make_customer(db, telegram=True)
    nudge_clock(NOW)
    first = ok_data(signed_post(app, client, _report(user, "sent", "registration", last_answer_at=LAST)))
    second_at = "2026-12-12T10:00:00+05:00"
    nudge_clock(NOW + timedelta(days=1))
    second = ok_data(signed_post(app, client, _report(user, "sent", "registration", last_answer_at=second_at)))
    assert first["nudge_id"] == second["nudge_id"]
    row = db.session.get(CustomerNudge, first["nudge_id"])
    db.session.refresh(row)
    assert (row.step, row.touches_sent, row.status) == ("phone", 2, "open")
    assert event_tuples(row) == [("reminder_sent", None, 1, "telegram"), ("reminder_sent", None, 2, "telegram")]
    assert ensure_utc(row.last_activity_at) == datetime(2026, 12, 12, 5, 0, tzinfo=UTC)
    assert CustomerNudge.query.count() == 1


def test_closed_closes_the_open_row_with_its_reason(app, client, db, nudge_clock):
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "registration", touches_sent=1)
    nudge_clock(NOW)
    data = ok_data(signed_post(app, client, _report(user, "closed", "registration", last_answer_at=LAST, reason="stopped")))
    assert data == {"nudge_id": row.id}
    assert nudge_state(row) == ("closed", "stopped", NOW_UTC)
    db.session.refresh(row)
    assert ensure_utc(row.last_activity_at) == datetime(2026, 12, 11, 5, 58, tzinfo=UTC)
    assert event_tuples(row) == [("closed", "stopped", None, None)]


def test_closed_with_no_open_row_answers_no_nudge(app, client, db):
    user = make_customer(db, telegram=True)
    data = ok_data(signed_post(app, client, _report(user, "closed", "registration", last_answer_at=LAST, reason="stopped")))
    assert data == {"nudge_id": None}
    assert ReorderReminderEvent.query.count() == 0


def test_reports_for_an_unknown_telegram_id_write_nothing(app, client, db):
    body = {"telegram_id": "999", "action": "sent", "ladder": "registration", "last_answer_at": LAST}
    assert ok_data(signed_post(app, client, body)) == {"nudge_id": None}
    assert CustomerNudge.query.count() == 0 and ReorderReminderEvent.query.count() == 0


@pytest.mark.parametrize(
    "body",
    [
        {"action": "sent", "ladder": "registration"},
        {"action": "closed", "ladder": "registration", "last_answer_at": LAST},
        {"action": "opened", "ladder": "registration", "last_answer_at": LAST},
        {"action": "sent", "ladder": "registration", "last_answer_at": "2026-12-11T10:58:00"},
        {"action": "snoozed", "ladder": "registration"},
        {"action": "closed", "ladder": "registration", "last_answer_at": LAST, "reason": "superseded"},
    ],
)
def test_a_report_the_bot_cannot_use_is_refused_and_writes_nothing(app, client, db, body):
    user = make_customer(db, telegram=True)
    response = signed_post(app, client, {"telegram_id": user.telegram_id, **body})
    assert response.status_code == 400
    assert response.get_json()["data"]["error_code"] == INVALID
    assert CustomerNudge.query.count() == 0 and ReorderReminderEvent.query.count() == 0


def test_an_unsigned_report_is_refused(client, db):
    response = client.post("/api/v1/bot/reminder-ladder", json={"telegram_id": "1", "action": "may_send", "ladder": "registration"})
    assert response.status_code == 401
    assert response.get_json() == {"success": False, "message": "Missing webhook signature"}


def test_stale_open_ladder_rows_close_expired(db):
    u1, u2, u3 = (make_customer(db, telegram=True) for _ in range(3))
    bound = timedelta(hours=ladder_open_bound_hours())
    stale = make_nudge(db, u1, "registration", touches_sent=1, last_activity_at=NOW - bound - timedelta(hours=1))
    fresh = make_nudge(db, u2, "address_form", last_activity_at=NOW - bound + timedelta(hours=1))
    backend = make_nudge(db, u3, "cart", anchor_at=NOW - timedelta(days=30))
    assert LadderReportService.close_stale_ladder_rows(NOW_UTC) == 1
    assert nudge_state(stale) == ("closed", "expired", NOW_UTC)
    assert event_tuples(stale) == [("closed", "expired", None, None)]
    assert nudge_state(fresh)[0] == "open"
    assert nudge_state(backend)[0] == "open"


@pytest.mark.parametrize(
    "reason, closed_after",
    [("stopped", timedelta(hours=72)), ("blocked", timedelta(hours=3))],
    ids=["stopped-at-the-normal-close", "blocked-at-once"],
)
def test_a_may_send_no_then_the_bots_close_closes_the_row_with_the_backends_reason(
    app, client, db, nudge_clock, reason, closed_after
):
    """What the bot reports after a `may_send` "no", as the bot sends it. `stopped` (owner decision 4, 2026-12-11):
    the bot keeps the form open and reports `closed` only at the form's normal close, 72 h after the last answer;
    the row is still open then (the stale closer's bound is longer), so that late report closes it `stopped`, not
    `expired`. `blocked` (owner decision 6, 2026-12-11): the bot closes the form at once, so the row closes
    `blocked` at the refused reminder's time."""
    blocked_at = NOW - timedelta(hours=1) if reason == "blocked" else None
    user = make_customer(db, telegram=True, blocked_at=blocked_at)
    if reason == "stopped":
        ReorderReminderSettingsService.set(user.id, False, actor_kind=ACTOR_CUSTOMER, via="telegram_settings")
    nudge_clock(NOW)
    opened = ok_data(signed_post(app, client, _report(user, "opened", "address_form", last_answer_at=LAST)))
    nudge_clock(NOW + timedelta(hours=3))
    assert ok_data(signed_post(app, client, _report(user, "may_send", "address_form")))["reason"] == reason

    close_at = NOW + closed_after
    assert LadderReportService.close_stale_ladder_rows(close_at.astimezone(UTC)) == 0
    frozen = nudge_clock(close_at)
    data = ok_data(
        signed_post(app, client, _report(user, "closed", "address_form", last_answer_at=LAST, reason=reason))
    )
    row = db.session.get(CustomerNudge, opened["nudge_id"])
    assert data == {"nudge_id": row.id}
    assert nudge_state(row) == ("closed", reason, frozen)
    assert event_tuples(row) == [("opened", None, None, None), ("closed", reason, None, None)]
