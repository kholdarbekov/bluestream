"""The reorder-reminder knobs on the admin Settings page (spec 2026-12-13, group `engagement`), driven for real.

Each test saves through `PATCH /api/v1/admin/settings` with an admin role-claim token, the way the Settings page
does, then exercises the consumer's own entry point: the customer bot's *Remind me later* route (the snooze and the
tap budget), the email's Undo page, the unsubscribe routes' Flask-Limiter limit, the reminder payload and the bot's
composer, and the beat entry of the daily run. With no rows saved every knob reads today's value, and a value the
run itself would refuse (`knob_error`, the rule `ReminderConfig.from_mapping` applies) is refused on save.
"""

from datetime import time

import pytest
from celery.schedules import crontab
from flask_limiter.util import get_qualified_name
from limits import parse as parse_rate_limit

from business_app import limiter
from business_app.models.app_setting import AppSetting
from business_app.services.reorder_reminders import messaging
from business_app.services.reorder_reminders.config import ReminderConfig, current_config, knob_error
from shared import business_config, reorder_reminder_copy
from shared.settings import REGISTRY, get_setting

# Fixtures and helpers of the suites these tests extend: the admin token and PATCH, beat's restart, the
# unsubscribe pages, the reorder ladder and the reminder payload.
from tests.integration.reorder_reminder_builders import (  # noqa: F401  (fixtures)
    at,
    clock_fixture,
    customer_headers,
    day,
    only_lapse,
    sends_fixture,
)
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)
from tests.integration.test_beat_settings_reload import celery_module, scheduler, BeatExited  # noqa: F401
from tests.integration.test_reorder_reminder_customer_api import _after_reminder_one, _later
from tests.integration.test_reorder_reminder_telegram_send import (  # noqa: F401  (fixture)
    TODAY,
    _facts,
    telegram_customer,
)
from tests.integration.test_reorder_reminder_unsubscribe_pages import (  # noqa: F401  (fixtures)
    _page,
    _submit,
    _unsubscribe,
    page_copy,
    token_clock,
)

pytestmark = pytest.mark.integration

CHUNK_KEYS = (
    "REORDER_REMINDERS_MODE",
    "REORDER_REMINDER_FALLBACK_DAYS",
    "REORDER_REMINDER_RATIO",
    "REORDER_REMINDER_MIN_DELIVERIES",
    "REORDER_REMINDER_MAX_PER_EPISODE",
    "REORDER_REMINDER_GAP_DAYS",
    "REORDER_REMINDER_SNOOZE_DAYS",
    "REORDER_REMINDER_ESCALATE_AFTER_DAYS",
    "REORDER_REMINDER_FRESH_DAYS",
    "REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS",
    "REORDER_REMINDER_LOCAL_TIME",
)
# The literals that moved from a module constant into the def: their value before the move.
MOVED_LITERALS = {
    "REORDER_REMINDER_MAX_ITEMS": 2,
    "REORDER_REMINDER_DIGEST_TOP": 5,
    "REORDER_REMINDER_LATER_TAPS_PER_HOUR": 20,
    "REMINDERS_UNSUBSCRIBE_RATE_LIMIT": "120/hour",
    "REMINDERS_UNSUBSCRIBE_UNDO_HOURS": 24,
}
UNSUBSCRIBE_ENDPOINTS = ("reminders_unsubscribe", "reminders_unsubscribe_post", "reminders_unsubscribe_undo")


# ------------------------------------------------------------------------------------------ zero rows


def test_with_nothing_saved_every_knob_reads_todays_value(app, db, admin):  # noqa: F811
    rows = _rows(app, admin)

    for key in CHUNK_KEYS:
        assert rows[key]["group"] == "engagement", key
        assert rows[key]["default_value"] == getattr(business_config, key), key
        assert rows[key]["effective_value"] == app.config[key], key
    for key, before in MOVED_LITERALS.items():
        assert (rows[key]["default_value"], rows[key]["effective_value"], get_setting(key)) == (before,) * 3, key
    # The run's config is exactly what it was built from before the page existed.
    assert current_config() == ReminderConfig.from_mapping(dict(app.config))
    assert rows["REORDER_REMINDERS_MODE"]["choices"] == list(business_config.REMINDER_MODES)
    assert REGISTRY["REORDER_REMINDER_LOCAL_TIME"].beat_reload


# ------------------------------------------------------------------------- the run's own range rules


@pytest.mark.parametrize(
    "key, value, message",
    [
        ("REORDER_REMINDER_GAP_DAYS", 31, "Must be from 1 to 30 days"),  # the send claim lives 31 days
        ("REORDER_REMINDER_SNOOZE_DAYS", 0, "Must be from 1 to 30 days"),
        ("REORDER_REMINDER_RATIO", 1, "Must be greater than 1"),
        ("REORDER_REMINDER_MAX_PER_EPISODE", 3, "Must be from 1 to 2 reminders"),
        ("REORDER_REMINDER_MIN_DELIVERIES", 1, "Must be at least 2 deliveries"),
        ("REORDER_REMINDER_FALLBACK_DAYS", 0, "Must be at least 1 day"),
        ("REORDER_REMINDER_FRESH_DAYS", -1, "Must be 0 days or more"),
        ("REORDER_REMINDER_LOCAL_TIME", "17:00", "Must be a time from 09:00 to 15:59"),
        (
            "REMINDERS_UNSUBSCRIBE_RATE_LIMIT",
            "lots",
            'Must be a rate limit such as "10/minute" or "10/minute;100/hour"',
        ),
    ],
)
def test_a_value_the_run_would_refuse_is_refused_on_save(app, db, admin, key, value, message):  # noqa: F811
    response = _patch(app, admin, {key: value})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"] == {key: message}
    if key.startswith("REORDER_REMINDER"):
        assert knob_error(key, value) == message, "the page and the run share one rule"
    assert AppSetting.query.count() == 0


@pytest.mark.parametrize(
    "key, field", [("REORDER_REMINDER_GAP_DAYS", "gap_days"), ("REORDER_REMINDER_SNOOZE_DAYS", "snooze_days")]
)
def test_the_runs_still_honour_an_env_step_wait_above_the_page_cap(app, db, monkeypatch, key, field):
    """Zero rows behave as before: an .env value over 30 days (the page's cap) is read as it always was, not
    replaced by the default; only a Settings-page save is held to the cap (owner question)."""
    monkeypatch.setitem(app.config, key, 45)

    assert getattr(current_config(), field) == 45
    assert knob_error(key, 45) == "Must be from 1 to 30 days"
    assert knob_error(key, 30) is None


def test_an_unknown_mode_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"REORDER_REMINDERS_MODE": "loud"})

    assert response.status_code == 400
    assert list(response.get_json()["data"]["errors"]) == ["REORDER_REMINDERS_MODE"]


def test_saved_knobs_are_what_the_run_reads(app, db, admin):  # noqa: F811
    saved = _patch(
        app,
        admin,
        {"REORDER_REMINDERS_MODE": "dry_run", "REORDER_REMINDER_RATIO": 1.25, "REORDER_REMINDER_FRESH_DAYS": 0},
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)

    cfg = current_config()
    assert (cfg.mode, cfg.ratio, cfg.fresh_days) == ("dry_run", 1.25, 0)
    assert cfg.row_set_is_dry_run


# --------------------------------------------------------------------------- the customer's buttons


def test_the_saved_snooze_is_what_remind_me_later_answers_and_applies(
    app, client, db, admin, sends, clock  # noqa: F811
):
    assert _patch(app, admin, {"REORDER_REMINDER_SNOOZE_DAYS": 10}).status_code == 200
    ali, orders, row = _after_reminder_one(db)
    clock(at(11, 10, 30))

    response = client.post(_later(row.id), headers=customer_headers(app, ali))

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"] == {"snooze_days": 10}  # the bot's confirmation quotes it
    assert only_lapse(orders[-1]).next_action_on == day(21)  # day 11 + 10, past reminder 2's day 18


def test_the_saved_tap_budget_refuses_the_next_later_tap(app, client, db, admin, sends, clock):  # noqa: F811
    assert _patch(app, admin, {"REORDER_REMINDER_LATER_TAPS_PER_HOUR": 2}).status_code == 200
    ali, _orders, row = _after_reminder_one(db)
    clock(at(11, 10, 30))

    answers = [client.post(_later(row.id), headers=customer_headers(app, ali)).status_code for _ in range(3)]

    assert answers == [200, 200, 429]


# ------------------------------------------------------------------------------- the email's links


def test_the_saved_undo_window_is_how_long_undo_works(
    app, client, db, admin, sample_user, page_copy, token_clock  # noqa: F811
):
    assert _patch(app, admin, {"REMINDERS_UNSUBSCRIBE_UNDO_HOURS": 2}).status_code == 200

    undo = _unsubscribe(client, sample_user)
    token_clock(2.5)
    assert _page(_submit(client, undo))[2] == "expired"  # the default day would still honour it

    token_clock(1.5)
    assert _page(_submit(client, undo))[2] == "undone"


def test_the_unsubscribe_routes_carry_the_saved_limit(app, db, admin):  # noqa: F811
    def route_limits():
        return {
            endpoint: [
                limit.limit
                for limit in limiter.limit_manager.decorated_limits(
                    get_qualified_name(app.view_functions[f"frontend.{endpoint}"])
                )
            ]
            for endpoint in UNSUBSCRIBE_ENDPOINTS
        }

    assert route_limits() == {endpoint: [parse_rate_limit("120/hour")] for endpoint in UNSUBSCRIBE_ENDPOINTS}

    assert _patch(app, admin, {"REMINDERS_UNSUBSCRIBE_RATE_LIMIT": "30/minute"}).status_code == 200

    assert route_limits() == {endpoint: [parse_rate_limit("30/minute")] for endpoint in UNSUBSCRIBE_ENDPOINTS}


# ------------------------------------------------------------------------------- the reminder itself


def _show_lines(key, **values):
    return f"{values['qty']} × {values['name']}" if "qty" in values else "water"


def test_the_saved_line_count_is_what_the_payload_and_the_bot_quote(app, db, admin, telegram_customer):  # noqa: F811
    def quoted():
        customer, evaluation, cfg = _facts(telegram_customer.user.id)
        items = messaging.telegram_payload(telegram_customer.episode, customer, evaluation, 1, cfg, today=TODAY)[
            "items"
        ]
        return len(items), reorder_reminder_copy.items_text(_show_lines, "en", items).count("×")

    assert quoted() == (2, 2)  # today's two lines

    assert _patch(app, admin, {"REORDER_REMINDER_MAX_ITEMS": 3}).status_code == 200
    assert quoted() == (3, 3)

    assert _patch(app, admin, {"REORDER_REMINDER_MAX_ITEMS": 1}).status_code == 200
    assert quoted() == (1, 1)


# ---------------------------------------------------------------------------------- the daily run


def test_a_saved_run_time_restarts_beat_which_schedules_the_run_then(
    app, db, admin, celery_module, scheduler  # noqa: F811
):
    entry = "reorder-reminders-daily"
    assert celery_module.make_celery(app).conf.beat_schedule[entry]["schedule"] == crontab(hour=10, minute=0)
    scheduler.sync()
    assert scheduler.exits == []

    saved = _patch(app, admin, {"REORDER_REMINDER_LOCAL_TIME": "11:30"})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == []

    with pytest.raises(BeatExited):
        scheduler.sync()
    rebuilt = celery_module.make_celery(app)
    assert rebuilt.conf.beat_schedule[entry]["schedule"] == crontab(hour=11, minute=30)
    assert current_config().local_time == time(11, 30)
