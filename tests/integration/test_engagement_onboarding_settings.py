"""The unfinished sign-up / address / checkout reminder knobs on the admin Settings page (spec 2026-12-13, group
`engagement`), driven for real.

Each test saves through `PATCH /api/v1/admin/settings` with an admin role-claim token, the way the Settings page does,
then runs the consumer's own entry point: the hourly onboarding sweep and its send task, the nudge-tap endpoint the
bot calls, and the backend's "is an address form still open" check. With no rows saved every knob reads today's
value; a value the sweep itself would refuse (`knob_error`, the rule `NudgeConfig.from_mapping` applies) or a ladder
or window that makes no schedule is refused on save. The customer bot's side (the ladder's times, the Later floor, the
reminder hours) is driven in tests/telegram_bot/test_registration_reminder_taps.py and
tests/unit/test_send_windows.py.
"""

from datetime import time, timedelta

import pytest

from business_app.models.app_setting import AppSetting
from business_app.models.customer_nudge import CustomerNudge
from business_app.services.onboarding_reminders.config import NudgeConfig, current_nudge_config
from business_app.services.onboarding_reminders.eligibility import address_form_open
from business_app.utils.timezone_utils import ensure_utc
from shared import business_config
from shared.business_config import ladder_open_bound_hours
from shared.send_windows import OUTBOUND, SendWindow, in_conversation_window, into_window
from shared.settings import get_setting
from tests.integration.nudge_builders import NOW, make_nudge, ok_data
from tests.integration.nudge_builders import nudge_clock_fixture  # noqa: F401  (fixture)
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    only_nudge,
    published_fixture,
)
from tests.integration.reorder_reminder_builders import customer_headers, link, make_customer
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)
from tests.integration.test_nudge_taps_api import TAPS, T

pytestmark = pytest.mark.integration

# Each key of this chunk whose default is the business_config value (env-read, today's truth in every environment).
FROM_BUSINESS_CONFIG = (
    "NUDGE_REGISTRATION_CLOSED_MODE",
    "NUDGE_ADDRESS_MODE",
    "NUDGE_CART_MODE",
    "NUDGE_CART_MAX_AGE_HOURS",
    "NUDGE_HOLDOUT_PERCENT",
    "NUDGE_HOLDOUT_UNTIL",
    "ADDRESS_REMINDER_OFFSETS_HOURS",
    "ADDRESS_FORM_CLOSE_HOURS",
    "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS",
    "ADDRESS_REMINDER_MIN_GAP_HOURS",
    "ADDRESS_REMINDER_WINDOW_START",
    "ADDRESS_REMINDER_WINDOW_END",
    "ADDRESS_REMINDER_NIGHT_SEND",
    "REGISTRATION_REMINDER_MODE",
)


def _json(value):
    return list(value) if isinstance(value, tuple) else value


# ------------------------------------------------------------------------------------------ zero rows


def test_with_nothing_saved_every_knob_reads_todays_value(app, db, admin):  # noqa: F811
    rows = _rows(app, admin)

    for key in FROM_BUSINESS_CONFIG:
        today = getattr(business_config, key)
        assert rows[key]["group"] == "engagement", key
        assert (rows[key]["default_value"], rows[key]["effective_value"]) == (_json(today), _json(today)), key
        assert get_setting(key) == today, key
    floor = rows["REMINDER_LATER_FLOOR_HOURS"]
    assert (floor["default_value"], floor["effective_value"], get_setting("REMINDER_LATER_FLOOR_HOURS")) == (24,) * 3
    # The sweep's config, the ladder bound and the reminder hours are what they were before the page existed.
    assert current_nudge_config() == NudgeConfig.from_mapping(business_config.NUDGE_DEFAULTS)
    assert ladder_open_bound_hours() == 96
    assert in_conversation_window() == SendWindow(time(9, 0), time(21, 0), time(10, 0))
    assert rows["NUDGE_CART_MODE"]["choices"] == list(business_config.REMINDER_MODES)
    assert rows["REGISTRATION_REMINDER_MODE"]["choices"] == ["on", "off"]


# ------------------------------------------------------------------------- refused on save


@pytest.mark.parametrize(
    "changes, key, message",
    [
        ({"NUDGE_HOLDOUT_PERCENT": 101}, "NUDGE_HOLDOUT_PERCENT", "Must be a whole number from 0 to 100"),
        ({"NUDGE_CART_MAX_AGE_HOURS": 0}, "NUDGE_CART_MAX_AGE_HOURS", "Must be a whole number of hours, at least 1"),
        (
            {"NUDGE_HOLDOUT_UNTIL": "24.03.2027"},
            "NUDGE_HOLDOUT_UNTIL",
            "Must be a date as YYYY-MM-DD, or empty for no end date",
        ),
        ({"REGISTRATION_REMINDER_MODE": "dry_run"}, "REGISTRATION_REMINDER_MODE", "Must be one of ['on', 'off']"),
        (
            {"ADDRESS_REMINDER_OFFSETS_HOURS": [24, 3]},
            "ADDRESS_REMINDER_OFFSETS_HOURS",
            "The reminder hours must rise, for example 3, 24, 48",
        ),
        # A save of the offsets alone re-checks the form close it now passes (72 h).
        (
            {"ADDRESS_REMINDER_OFFSETS_HOURS": [3, 24, 80]},
            "ADDRESS_REMINDER_OFFSETS_HOURS",
            "The form must close after the last reminder: more than 80 hours",
        ),
        (
            {"ADDRESS_FORM_CLOSE_HOURS": 48},
            "ADDRESS_FORM_CLOSE_HOURS",
            "The form must close after the last reminder: more than 48 hours",
        ),
        (
            {"ADDRESS_REMINDER_MIN_GAP_HOURS": 22},
            "ADDRESS_REMINDER_MIN_GAP_HOURS",
            "The minimum gap between reminders must be at most 21 hours, the smallest step between them",
        ),
        (
            {"ADDRESS_REMINDER_WINDOW_END": "08:00"},
            "ADDRESS_REMINDER_WINDOW_END",
            "The reminder hours must start before they end, within one day",
        ),
        (
            {"ADDRESS_REMINDER_NIGHT_SEND": "22:00"},
            "ADDRESS_REMINDER_NIGHT_SEND",
            "The night-time send time must fall inside the reminder hours, from 09:00 to before 21:00",
        ),
    ],
)
def test_a_value_that_makes_no_schedule_is_refused_and_nothing_is_written(  # noqa: F811
    app, db, admin, changes, key, message  # noqa: F811
):
    response = _patch(app, admin, changes)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"][key] == message
    assert AppSetting.query.count() == 0


def test_offsets_and_form_close_saved_together_are_checked_together(app, db, admin):  # noqa: F811
    response = _patch(
        app,
        admin,
        {
            "ADDRESS_REMINDER_OFFSETS_HOURS": [3, 24, 80],
            "ADDRESS_FORM_CLOSE_HOURS": 100,
            "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS": 30,
        },
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    assert get_setting("ADDRESS_REMINDER_OFFSETS_HOURS") == [3, 24, 80]
    assert ladder_open_bound_hours() == 134  # max(80 + 30, 100) + one night


# ------------------------------------------------------------------------- the consumers, for real


def test_the_saved_switch_and_holdout_drive_the_hourly_address_reminder(app, db, admin, bot, drive):  # noqa: F811
    ali = address_customer(db)

    drive(at(10, 10, 35))
    assert CustomerNudge.query.filter_by(user_id=ali.id).count() == 0  # off, nothing saved: the sweep does nothing

    saved = _patch(app, admin, {"NUDGE_ADDRESS_MODE": "on", "NUDGE_HOLDOUT_PERCENT": 0})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(ali, "address", is_dry_run=False)
    assert row.holdout is False
    assert [call["payload"]["touch"] for call in bot.calls] == [1]


def test_a_saved_holdout_of_100_holds_the_customer_back(app, db, admin, bot, drive):  # noqa: F811
    ali = address_customer(db)
    saved = _patch(app, admin, {"NUDGE_ADDRESS_MODE": "on", "NUDGE_HOLDOUT_PERCENT": 100})
    assert saved.status_code == 200, saved.get_data(as_text=True)

    drive(at(10, 10, 35))
    drive(at(11, 10, 35))

    assert only_nudge(ali, "address").holdout is True and bot.calls == []


def test_later_on_a_backend_reminder_waits_the_saved_floor(app, client, db, admin, nudge_clock):  # noqa: F811
    user = make_customer(db, telegram=True)
    tap_at = T(10, 16, 30)
    nudge_clock(tap_at)
    row = make_nudge(db, user, "address", touches_sent=1, next_due_at=T(11, 10))
    assert _patch(app, admin, {"REMINDER_LATER_FLOOR_HOURS": 48}).status_code == 200

    body = {"action": "later", "nudge_id": row.id}
    data = ok_data(client.post(TAPS, headers=customer_headers(app, user), json=body))

    expected = into_window(OUTBOUND, tap_at + timedelta(hours=48))  # 16:30 two days on: inside the window
    assert data["next_due_at"] == ensure_utc(expected).isoformat()
    assert ensure_utc(db.session.get(CustomerNudge, row.id).next_due_at) == ensure_utc(expected)


@pytest.mark.parametrize("age_hours, expected", [(-1, True), (+1, False)])
def test_the_backend_holds_an_address_form_open_for_the_saved_ladder(app, db, admin, age_hours, expected):  # noqa: F811
    a, b = make_customer(db, telegram=True), make_customer(db, telegram=True)
    link(db, a, b)
    ladder = {"ADDRESS_REMINDER_OFFSETS_HOURS": [3, 24, 60], "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS": 30}
    saved = _patch(app, admin, ladder)
    assert saved.status_code == 200, saved.get_data(as_text=True)
    bound = timedelta(hours=114)  # max(60 + 30, 72) + one night; 96 h with nothing saved

    make_nudge(db, b, "address_form", last_activity_at=NOW - bound - timedelta(hours=age_hours))

    assert address_form_open(sorted([a.id, b.id]), NOW) is expected


@pytest.mark.parametrize("age_hours, expected", [(100, True), (119, True), (121, False)])
def test_a_saved_later_floor_past_one_night_holds_the_address_form_open_for_it(  # noqa: F811
    app, db, admin, age_hours, expected  # noqa: F811
):
    """A "Later" tap just before the last bot reminder fell due holds that reminder the floor past the tap, and the
    form closes the close-after-last wait after it: so with a 48 h floor the backend keeps the form open for
    48 + 48 + 24 h, not the 96 h of a one-night hold. A floor of a night or less keeps today's bound."""
    a, b = make_customer(db, telegram=True), make_customer(db, telegram=True)
    link(db, a, b)
    assert _patch(app, admin, {"REMINDER_LATER_FLOOR_HOURS": 12}).status_code == 200
    assert ladder_open_bound_hours() == 96  # max(48 + one night + 24, 72 + one night): as with nothing saved

    saved = _patch(app, admin, {"REMINDER_LATER_FLOOR_HOURS": 48})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert ladder_open_bound_hours() == 120  # 48 + 48 + 24

    make_nudge(db, b, "address_form", last_activity_at=NOW - timedelta(hours=age_hours))

    assert address_form_open(sorted([a.id, b.id]), NOW) is expected


def test_a_later_floor_the_sign_up_backstop_cannot_cover_is_refused(app, db, admin):  # noqa: F811
    """The bot's sign-up backstop (bots group) must outlast the ladder a Later tap can stretch: saving the floor alone
    re-checks it, and the refusal names the backstop."""
    response = _patch(app, admin, {"REMINDER_LATER_FLOOR_HOURS": 168})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == {"REGISTRATION_BACKSTOP_S"}
    assert "Must be at least 865200 seconds" in response.get_json()["data"]["errors"]["REGISTRATION_BACKSTOP_S"]
    assert AppSetting.query.count() == 0
