"""The address-form ladder tells the backend what happens to the form, and the reminder carries Stop (spec
2026-12-10 §3, C2): `opened` on entry, `may_send` before and `sent` after each reminder, `closed` (with its reason)
when the form ends. The reports are fire-and-forget: a backend that is down never stops a reminder.

Every test drives the real `Application` (tests/telegram_bot/ptb_harness.py) and the bot's own sweep on a frozen
clock; only Telegram, the backend and the bot's SQL are faked.
"""

import dataclasses
import logging
from datetime import datetime, timedelta

import pytest
from telegram.ext import CallbackContext

import address_reminders
import reminder_ladder
from address_reminders import ACTIVITY_KEY, ADDRESS_SPEC
from handlers.conversation_states import ADDRESS_APARTMENT
from shared.settings import get_setting
from tests.settings_overrides import push_settings
from tests.telegram_bot.ptb_harness import backend_failure, build_bot_harness
from shared.business_config import ADDRESS_FORM_CLOSE_HOURS

from tests.telegram_bot import test_manual_address_entry_journey as address_form
from tests.telegram_bot.ladder_helpers import NOON, LadderBackend, frozen_ladder_clock, run_sweep, settle_background
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID
from tests.telegram_bot.test_address_reminder_journey import (
    REMINDER,
    REMINDER_HOURS,
    harnesses,  # noqa: F401  (fixture)
    walk_to_the_apartment_prompt,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

HOUR = timedelta(hours=1)
TRANSLATIONS = {
    **address_form.UZ,
    "telegram.address.reminder_unfinished": REMINDER,
    "telegram.main_menu": "ASOSIY-MENYU",
    "telegram.nudge.stopped": "TO'XTATILDI",
    "telegram.nudge.btn.stop": "TO'XTATISH",
    "telegram.error.generic": "XATO",
}


def body(action, last_answer_at, reason=None):
    return {"telegram_id": str(DEFAULT_USER_ID), "action": action, "ladder": "address_form",
            "last_answer_at": last_answer_at.isoformat() if last_answer_at else None, "reason": reason}


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)


@pytest.fixture
def clock(monkeypatch):
    return frozen_ladder_clock(monkeypatch, NOON)


@pytest.fixture
async def bot(monkeypatch, clock, harnesses):  # noqa: F811
    harness = await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS)
    harnesses.append(harness)
    return harness


@pytest.fixture
def user(bot):
    return bot.updates()


@pytest.fixture
def ladder(bot):
    return LadderBackend(bot)


def address_state(bot):
    return bot.conversation_state("address_conversation")


async def test_entering_the_form_reports_opened_once(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    assert ladder.bodies == [body("opened", NOON)]


async def test_each_reminder_asks_may_send_first_then_reports_sent(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    sent = await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    assert sent and ladder.bodies == [body("may_send", None), body("sent", NOON)]


@pytest.mark.parametrize("reason", ["stopped", None])
async def test_may_send_no_keeps_the_form_open_until_its_normal_close_then_reports_the_backends_reason(
    bot, user, clock, reason,
):
    """Owner decision 4 (2026-12-11), narrowed by owner decision 6: a "no" other than `blocked` (the Stop switch, or
    a "no" with no reason) sends nothing and does NOT close the form; the form stays open (the customer can still
    finish it) with every remaining reminder skipped, the backend is asked once, and the normal close reports
    `closed` with the backend's reason (`expired` when it gave none)."""
    ladder = LadderBackend(bot, send=False, reason=reason)
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()

    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR) == []
    await settle_background()
    assert address_state(bot) == ADDRESS_APARTMENT
    assert ladder.bodies == [body("may_send", None)], "no close reported at the refused reminder"
    record = bot.application.user_data[DEFAULT_USER_ID][ACTIVITY_KEY]
    assert (record["declined"], record["declined_reason"], record["reminders_sent"]) == (True, reason, 0)

    for hours in (*REMINDER_HOURS[1:], ADDRESS_FORM_CLOSE_HOURS - 1):
        assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + hours * HOUR) == [], f"sent at +{hours} h"
        await settle_background()
        assert address_state(bot) == ADDRESS_APARTMENT, f"closed early at +{hours} h"
    assert ladder.bodies == [body("may_send", None)], "may_send asked again, or a report before the close"

    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR) == []
    await settle_background()
    assert address_state(bot) is None
    assert ACTIVITY_KEY not in bot.application.user_data[DEFAULT_USER_ID]
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, reason or "expired")]


async def test_may_send_blocked_closes_the_form_at_once_and_reports_blocked(bot, user, clock):
    """Owner decision 6 (2026-12-11): a customer who blocked the bot cannot use the form, so the backend's `blocked`
    closes it at the reminder's time, as before decision 4: nothing is sent, the form and its record are gone, and
    the one close reported is `closed` / `blocked` (the backend's held-open row would otherwise hold their address
    and cart emails back until the form's normal close)."""
    ladder = LadderBackend(bot, send=False, reason="blocked")
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()

    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR) == []
    await settle_background()
    assert address_state(bot) is None
    assert ACTIVITY_KEY not in bot.application.user_data[DEFAULT_USER_ID]
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, "blocked")]

    for hours in (*REMINDER_HOURS[1:], ADDRESS_FORM_CLOSE_HOURS):
        assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + hours * HOUR) == [], f"sent at +{hours} h"
    await settle_background()
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, "blocked")], "asked or reported again"


async def test_may_send_blocked_at_the_location_step_still_tries_to_put_the_menu_back(bot, user, clock):
    """The close is the pre-decision-4 one (`unreachable=False`): the backend's blocked flag is not a refused send,
    so at the location step the bottom keyboard is put back (silently), as at any normal close there."""
    ladder = LadderBackend(bot, send=False, reason="blocked")
    await bot.send(user.tap("add_new_address"))
    await settle_background()
    ladder.bodies.clear()

    (menu,) = await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    assert (menu.method, menu.text, menu.params.get("disable_notification")) == ("sendMessage", "ASOSIY-MENYU", True)
    assert menu.reply_markup.get("keyboard"), "the share-location keyboard was left on screen"
    assert address_state(bot) is None
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, "blocked")]


async def test_an_answer_after_a_may_send_no_starts_a_fresh_series_without_the_old_reason(bot, user, clock):
    """The customer answers the form the backend said no for: a fresh series (no `declined`, no remembered reason),
    whose first due reminder asks the backend again."""
    ladder = LadderBackend(bot, send=False, reason="stopped")
    await walk_to_the_apartment_prompt(bot, user)
    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR) == []
    await settle_background()

    answered_at = NOON + 5 * HOUR
    clock.now = answered_at
    await bot.send(user.text("45"))
    assert bot.application.user_data[DEFAULT_USER_ID][ACTIVITY_KEY] == reminder_ladder.fresh_activity(answered_at)
    await settle_background()
    ladder.bodies.clear()

    ladder.send = True  # the customer switched reminders back on meanwhile
    sent = await run_sweep(bot, ADDRESS_SPEC, clock, answered_at + 3 * HOUR)
    await settle_background()
    assert sent and sent[0].text == REMINDER
    assert ladder.bodies == [body("may_send", None), body("sent", answered_at)]


async def test_a_ladder_switched_off_reports_expired_unless_the_backend_said_no_first(bot, user, clock):
    ladder = LadderBackend(bot)
    quiet = dataclasses.replace(ADDRESS_SPEC, enabled=lambda: False)
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    for hours in REMINDER_HOURS:
        assert await run_sweep(bot, quiet, clock, NOON + hours * HOUR) == []
    await run_sweep(bot, quiet, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)
    await settle_background()
    assert ladder.bodies == [body("closed", NOON, "expired")]


async def test_a_ladder_switched_off_after_a_may_send_no_still_reports_the_backends_reason(bot, user, clock):
    ladder = LadderBackend(bot, send=False, reason="stopped")
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR) == []
    quiet = dataclasses.replace(ADDRESS_SPEC, enabled=lambda: False)
    await run_sweep(bot, quiet, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, "stopped")]


async def test_backend_down_the_address_ladder_still_sends_and_logs_the_dropped_report(bot, user, clock, caplog):
    caplog.set_level(logging.WARNING, logger="bot")
    ladder = LadderBackend(bot, down=True)
    await walk_to_the_apartment_prompt(bot, user)
    sent = await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    assert sent[0].text == REMINDER
    assert [b["action"] for b in ladder.bodies].count("sent") == get_setting("REMINDER_LADDER_REPORT_ATTEMPTS")
    assert any("ladder report dropped" in r.getMessage() for r in caplog.records if r.levelname == "WARNING")


async def test_the_report_tries_are_the_admins_settings_value(bot, user, clock, monkeypatch):
    """REMINDER_LADDER_REPORT_ATTEMPTS is read per report: the admin's 5 tries against a backend that is down."""
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_ATTEMPTS=5, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)
    ladder = LadderBackend(bot, down=True)
    await walk_to_the_apartment_prompt(bot, user)
    await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    assert [b["action"] for b in ladder.bodies].count("sent") == 5


async def test_the_quiet_close_reports_expired(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    for hours in REMINDER_HOURS:
        assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + hours * HOUR)
    await settle_background()
    ladder.bodies.clear()
    await run_sweep(bot, ADDRESS_SPEC, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "expired")]


async def test_a_blocked_bot_reports_blocked(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    bot.telegram.fail("sendMessage", "Forbidden: bot was blocked by the user", status=403)
    await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("may_send", None), body("closed", NOON, "blocked")]


async def test_a_saved_form_reports_completed(bot, user, clock, ladder):
    await address_form.walk_to_the_geocode_confirmation(bot, user)
    await bot.send(user.tap("confirm_geocode"))
    await settle_background()
    ladder.bodies.clear()
    await bot.send(user.tap("addr_title_home"))
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "completed")]
    assert ACTIVITY_KEY not in bot.application.user_data[DEFAULT_USER_ID]


async def test_cancel_reports_cancelled(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    await bot.send(user.tap("cancel_address_creation"))
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "cancelled")]


async def test_the_reminder_line_carries_cancel_and_stop(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    line, _prompt = await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    assert line.callback_data() == ["cancel_address_creation", "rem_stop_addr"]


async def test_stop_on_the_reminder_stops_reminders_and_closes_the_form(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    ladder.bodies.clear()
    await bot.send(user.tap("rem_stop_addr"))
    await settle_background()
    (stop,) = [c for c in bot.backend.calls if c.endpoint == "/api/v1/reorder-reminders/stop"]
    assert stop.data == {"ladder": "address_form"} and stop.user_token
    assert address_state(bot) is None
    assert "temp_address_data" not in bot.application.user_data[DEFAULT_USER_ID]
    assert ladder.bodies == [body("closed", NOON, "stopped")]
    assert TRANSLATIONS["telegram.nudge.stopped"] in bot.telegram.texts()


async def test_a_ladder_tap_does_not_restamp_the_address_record(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    record = dict(bot.application.user_data[DEFAULT_USER_ID][ACTIVITY_KEY])
    tap = user.tap("nudge_help_addr")
    context = CallbackContext.from_update(tap, bot.application)
    clock.now = NOON + HOUR
    address_reminders.stamp_activity(tap, context, ADDRESS_APARTMENT)
    assert bot.application.user_data[DEFAULT_USER_ID][ACTIVITY_KEY] == record


async def test_an_exit_gesture_mid_form_reports_cancelled_and_leaves_no_stale_state(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    address_form.let_the_dedup_window_lapse()
    await bot.send(user.command("menu"))
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "cancelled")]
    assert ACTIVITY_KEY not in bot.application.user_data[DEFAULT_USER_ID]
    assert not [k for k in bot.application.user_data[DEFAULT_USER_ID] if "closed_activity" in k]


async def test_a_later_update_never_reports_a_stale_close(bot, user, clock, ladder):
    await walk_to_the_apartment_prompt(bot, user)
    address_form.let_the_dedup_window_lapse()
    await bot.send(user.command("menu"))
    await settle_background()
    ladder.bodies.clear()
    tap = user.text("hello")
    address_reminders.stamp_activity(tap, CallbackContext.from_update(tap, bot.application), None)
    await settle_background()
    assert ladder.bodies == []


@pytest.mark.parametrize("tap", ["nudge_help_42", "rem_stop_42", "nudge_why_42_later"])
async def test_a_backend_reminder_tap_mid_form_reports_the_close_once(bot, user, clock, ladder, tap):
    """Need help, Stop or a reason tapped on a backend reminder while the form is open: `FlowExitHandler` ends the
    form as other activity (its `on_handled` sees `state=None` for a ladder-shaped tap), and the backend still hears
    the close exactly once, so its `address_form` row never stays open to defer the backend kinds."""
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()
    address_form.let_the_dedup_window_lapse()
    await bot.send(user.tap(tap))
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "cancelled")]
    assert ACTIVITY_KEY not in bot.application.user_data[DEFAULT_USER_ID]


async def test_stop_with_the_stop_endpoint_failing_still_closes_the_form_and_says_so(bot, user, clock, ladder):
    bot.backend.route("POST", "/api/v1/reorder-reminders/stop", lambda call: backend_failure("down", 503))
    await walk_to_the_apartment_prompt(bot, user)
    await run_sweep(bot, ADDRESS_SPEC, clock, NOON + 3 * HOUR)
    await settle_background()
    ladder.bodies.clear()
    await bot.send(user.tap("rem_stop_addr"))
    await settle_background()
    assert address_state(bot) is None
    assert "temp_address_data" not in bot.application.user_data[DEFAULT_USER_ID]
    # The backend did not record the Stop, so it never hears `stopped` (reminder_ladder.stop_and_report).
    assert ladder.bodies == [body("closed", NOON, "cancelled")]
    assert TRANSLATIONS["telegram.error.generic"] in bot.telegram.texts()
    assert TRANSLATIONS["telegram.nudge.stopped"] not in bot.telegram.texts()


async def test_the_zero_address_checkout_prompt_reports_nothing(monkeypatch, harnesses):  # noqa: F811
    """§7.2: the zero-address checkout prompt arms the pin keyboard without entering the address form, so it is not
    the form: it reports nothing (an `opened` here would make the sweep defer R-CART for exactly the D14 group).
    Driven through the real `checkout_handler` on the checkout journey's bot."""
    from tests.telegram_bot import test_checkout_journey_dispatcher as checkout

    harness = await build_bot_harness(monkeypatch, translations=checkout.TRANSLATIONS)
    harnesses.append(harness)
    checkout.Shop(harness.backend, monkeypatch)
    user = harness.updates()
    ladder = LadderBackend(harness)
    await checkout.fill_cart(harness, user, checkout.BOTTLE_19L, quantity=3)
    await harness.send(user.tap("cart_view"))
    await harness.send(user.tap("cart_checkout"))
    await settle_background()

    assert harness.telegram.last_shown().text == "No address prompt"   # the zero-address prompt is on screen
    assert harness.conversation_state("address_conversation") is None
    assert ladder.bodies == []


async def test_address_reminders_switched_off_on_the_settings_page_send_nothing_but_the_form_still_closes(
    bot, user, clock, ladder, monkeypatch,
):
    """ADDRESS_REMINDER_MODE=off (Settings page, pushed to the bot): no reminder and no `may_send` at any reminder
    time; the form still closes quietly at the form-close time and reports `closed` / `expired`. With nothing saved
    the switch is on (every other test here)."""
    assert get_setting("ADDRESS_REMINDER_MODE") == "on"
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0, ADDRESS_REMINDER_MODE="off")
    await walk_to_the_apartment_prompt(bot, user)
    await settle_background()
    ladder.bodies.clear()

    for hours in REMINDER_HOURS:
        assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + hours * HOUR) == [], f"sent at +{hours} h"
        await settle_background()
        assert address_state(bot) == ADDRESS_APARTMENT, f"closed early at +{hours} h"
    assert ladder.bodies == []

    assert await run_sweep(bot, ADDRESS_SPEC, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR) == []
    await settle_background()
    assert address_state(bot) is None
    assert ladder.bodies == [body("closed", NOON, "expired")]
