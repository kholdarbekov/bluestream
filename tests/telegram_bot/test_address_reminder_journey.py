"""An idle address form is reminded, then closed quietly (spec 2026-12-08 §5, owner decisions D13, D14).

The form has no idle timeout. A customer who leaves it gets up to three reminders (3 h, 24 h, 48 h after the last
answer, by day only); each is a new message saying the address is not saved yet, with Cancel, followed by the step's
own prompt and keyboard so a tap or an answer carries on. With no reaction the form closes and nothing is sent.
A bot the customer blocked closes the form at once.

Every test drives the real `Application` (tests/telegram_bot/ptb_harness.py) and calls the sweep the bot's JobQueue
runs (`address_reminders.sweep_address_forms`) on a frozen clock. Only Telegram, the backend and the bot's SQL are
faked; the restart test runs on real Redis.
"""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from telegram.ext import CallbackContext

import address_reminders
import reminder_ladder
from address_reminders import ACTIVITY_KEY
from flow_conversation import FLOW_TIMERS_KEY
from handlers.conversation_states import (
    ADDRESS_APARTMENT,
    ADDRESS_BUILDING,
    ADDRESS_FLOOR,
    ADDRESS_LOCATION,
    ADDRESS_TITLE,
)
from reminder_ladder import fresh_activity
from shared.settings import get_setting
from shared.business_config import (
    ADDRESS_FORM_CLOSE_HOURS,
    ADDRESS_REMINDER_NIGHT_SEND,
    ADDRESS_REMINDER_OFFSETS_HOURS,
    ADDRESS_REMINDER_WINDOW_START,
)
from shared.constants import DISPLAY_TIMEZONE

from keyboards import orders_page_callback

from tests.settings_overrides import push_settings
from tests.telegram_bot import test_manual_address_entry_journey as address_form
from tests.telegram_bot.ladder_helpers import LadderBackend, settle_background
from tests.telegram_bot.ptb_harness import backend_failure
from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID
from tests.telegram_bot.test_address_form_lifetime import PIN_LAT, PIN_LNG, name_a_pin
from tests.telegram_bot.test_flows_survive_restart import (  # noqa: F401  (fixtures)
    namespace,
    restart,
    store,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ADDRESS = "address_conversation"
KEY = (DEFAULT_CHAT_ID, DEFAULT_USER_ID)
REMINDER = "MANZIL-HALI-SAQLANMADI"
MAIN_MENU = "ASOSIY-MENYU"
TRANSLATIONS = {
    **address_form.UZ,
    "telegram.address.reminder_unfinished": REMINDER,
    "telegram.main_menu": MAIN_MENU,
}
# A weekday noon in Tashkent: every reminder of the period falls inside the day window as it is due.
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=ZoneInfo(DISPLAY_TIMEZONE))
HOUR = timedelta(hours=1)
REMINDER_HOURS = ADDRESS_REMINDER_OFFSETS_HOURS


class Clock:
    def __init__(self, now: datetime):
        self.now = now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock(NOON)
    monkeypatch.setattr(reminder_ladder, "_now", lambda: clock.now)
    return clock


@pytest.fixture
async def harnesses():
    """Every harness a test builds, shut down at the end (an Application left open leaks its connections)."""
    built = []
    yield built
    for harness in built:
        await harness.application.shutdown()


@pytest.fixture
async def bot(monkeypatch, clock, harnesses):
    harness = await address_form.build_address_bot(monkeypatch, translations=TRANSLATIONS)
    harnesses.append(harness)
    return harness


@pytest.fixture
def user(bot):
    return bot.updates()


def state(bot):
    return bot.conversation_state(ADDRESS)


def user_data(bot):
    return bot.application.user_data.get(DEFAULT_USER_ID, {})


async def sweep_at(bot, clock, when: datetime) -> list:
    """Run the bot's sweep at `when`; return what it sent."""
    clock.now = when
    bot.telegram.reset()
    await address_reminders.sweep_address_forms(CallbackContext(bot.application))
    return [call for call in bot.telegram.calls if call.method != "getMe"]


async def walk_to_the_apartment_prompt(bot, user):
    await address_form.walk_to_the_street_prompt(bot, user)
    await bot.send(user.text("Bunyodkor"))
    await bot.send(user.text("15"))
    assert state(bot) == ADDRESS_APARTMENT


def assert_reminder(sent, prompt_text, prompt_callback):
    """The reminder line with its Cancel and Stop, then the step's own prompt with its keyboard."""
    line, prompt = sent
    assert (line.method, line.text, line.callback_data()) == ("sendMessage", REMINDER, ["cancel_address_creation", "rem_stop_addr"])
    assert prompt.method == "sendMessage" and prompt.text == prompt_text
    assert prompt_callback in prompt.callback_data()
    assert int(line.params["chat_id"]) == int(prompt.params["chat_id"]) == DEFAULT_CHAT_ID


async def remind_three_times(bot, clock, start: datetime) -> None:
    for hours in REMINDER_HOURS:
        assert await sweep_at(bot, clock, start + hours * HOUR), f"no reminder at +{hours} h"


# ---------------------------------------------------------------------------
# The schedule, end to end
# ---------------------------------------------------------------------------


async def test_idle_form_gets_three_reminders_then_closes_quietly(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    apartment = TRANSLATIONS["telegram.address.enter_apartment"]

    assert await sweep_at(bot, clock, NOON + (REMINDER_HOURS[0] - 1) * HOUR) == [], "reminded before it was due"
    for number, hours in enumerate(REMINDER_HOURS, start=1):
        sent = await sweep_at(bot, clock, NOON + hours * HOUR)
        assert_reminder(sent, apartment, "skip_apartment")
        assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == number
        assert state(bot) == ADDRESS_APARTMENT
        assert await sweep_at(bot, clock, NOON + hours * HOUR + 10 * timedelta(minutes=1)) == [], "reminded twice"

    sent = await sweep_at(bot, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)

    assert sent == [], "the close is quiet"
    assert state(bot) is None
    for key in ("temp_address_data", ACTIVITY_KEY):
        assert key not in user_data(bot), key
    assert ADDRESS not in user_data(bot).get(FLOW_TIMERS_KEY, {})
    assert await sweep_at(bot, clock, NOON + 2 * ADDRESS_FORM_CLOSE_HOURS * HOUR) == []


async def test_answer_after_reminder_continues_and_resets_count(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 1

    clock.now = NOON + REMINDER_HOURS[0] * HOUR + HOUR
    await bot.send(user.text("45"))

    assert state(bot) == ADDRESS_FLOOR
    assert bot.telegram.last_shown().text == TRANSLATIONS["telegram.address.enter_floor"]
    assert user_data(bot)["temp_address_data"]["apartment_number"] == "45"
    assert user_data(bot)[ACTIVITY_KEY] == fresh_activity(clock.now)
    # The clock starts again from that answer.
    assert await sweep_at(bot, clock, clock.now + (REMINDER_HOURS[0] - 1) * HOUR) == []


async def test_reminder_button_carries_the_form_on(bot, user, clock):
    """A tap on the reminder's own step keyboard is an ordinary answer to the open form."""
    await walk_to_the_apartment_prompt(bot, user)
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    address_form.let_the_dedup_window_lapse()

    await bot.send(user.tap("skip_apartment"))

    assert state(bot) == ADDRESS_FLOOR
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 0


async def test_reminder_cancel_deletes_pin_address(bot, user, clock):
    address_id = await name_a_pin(bot, user)
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    address_form.let_the_dedup_window_lapse()

    await bot.send(user.tap("cancel_address_creation"))

    assert state(bot) is None
    assert address_form.deletes(bot) == [address_id]
    assert address_id not in bot.backend.addresses
    assert ACTIVITY_KEY not in user_data(bot)


async def test_closing_a_pin_branch_form_keeps_its_address(bot, user, clock):
    """Only Cancel means "I do not want this address": the quiet close keeps the row the title step created."""
    address_id = await name_a_pin(bot, user)
    await remind_three_times(bot, clock, NOON)

    await sweep_at(bot, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)

    assert state(bot) is None
    assert address_form.deletes(bot) == []
    assert address_id in bot.backend.addresses


async def test_blocked_bot_closes_the_form(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    bot.telegram.fail("sendMessage", "Forbidden: bot was blocked by the user", status=403)

    sent = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert [call.method for call in sent] == ["sendMessage"], "the step prompt went after a refused reminder"
    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot)
    bot.telegram.clear_failures()
    assert await sweep_at(bot, clock, NOON + REMINDER_HOURS[1] * HOUR) == [], "retried a blocked chat"


async def test_a_network_failure_is_retried_at_the_next_sweep(bot, user, clock, caplog):
    """Anything but Forbidden is not the customer's answer: the form stays, nothing is counted, the next sweep
    sends it."""
    caplog.set_level(logging.WARNING, logger="bot")  # in a mixed run the "bot" logger's level is not ours to assume
    await walk_to_the_apartment_prompt(bot, user)
    bot.telegram.fail("sendMessage", "Bad Gateway", status=502)

    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert state(bot) == ADDRESS_APARTMENT
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 0
    assert any(r.levelname == "WARNING" and "reminder" in r.getMessage().lower() for r in caplog.records)
    bot.telegram.clear_failures()
    sent = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR + 10 * timedelta(minutes=1))
    assert_reminder(sent, TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment")


async def test_a_reminder_line_that_keeps_failing_closes_the_form_quietly(bot, user, clock):
    """A refusal that never clears (BadRequest "chat not found") is not retried for ever: after
    `REMINDER_LINE_FAILURES_TO_CLOSE` failed sweeps in a row the form is closed quietly, as for a blocked bot."""
    await walk_to_the_apartment_prompt(bot, user)
    bot.telegram.fail("sendMessage", "Bad Request: chat not found", status=400)
    due = NOON + REMINDER_HOURS[0] * HOUR
    sweeps = [due + index * get_setting("REMINDER_LADDER_SWEEP_INTERVAL_SECONDS") * timedelta(seconds=1)
              for index in range(get_setting("REMINDER_LINE_FAILURES_TO_CLOSE"))]

    for when in sweeps[:-1]:
        await sweep_at(bot, clock, when)
        assert state(bot) == ADDRESS_APARTMENT
        assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 0

    sent = await sweep_at(bot, clock, sweeps[-1])

    assert [call.method for call in sent] == ["sendMessage"], "something besides the refused line was sent"
    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot) and ACTIVITY_KEY not in user_data(bot)


async def test_the_failures_that_close_the_form_are_the_admins_settings_value(bot, user, clock, monkeypatch):
    """REMINDER_LINE_FAILURES_TO_CLOSE is read at each failed send: the admin's 1 closes the form at the first
    refusal, where today's 3 would try again at the next sweep."""
    await walk_to_the_apartment_prompt(bot, user)
    bot.telegram.fail("sendMessage", "Bad Request: chat not found", status=400)
    push_settings(monkeypatch, REMINDER_LINE_FAILURES_TO_CLOSE=1, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)

    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert state(bot) is None
    assert "temp_address_data" not in user_data(bot) and ACTIVITY_KEY not in user_data(bot)


async def test_a_delivered_reminder_resets_the_failure_count(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    first = NOON + REMINDER_HOURS[0] * HOUR
    step = get_setting("REMINDER_LADDER_SWEEP_INTERVAL_SECONDS") * timedelta(seconds=1)
    bot.telegram.fail("sendMessage", "Bad Request: chat not found", status=400)
    for index in range(get_setting("REMINDER_LINE_FAILURES_TO_CLOSE") - 1):
        await sweep_at(bot, clock, first + index * step)
    bot.telegram.clear_failures()
    delivered = first + (get_setting("REMINDER_LINE_FAILURES_TO_CLOSE") - 1) * step
    assert_reminder(
        await sweep_at(bot, clock, delivered), TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment",
    )

    bot.telegram.fail("sendMessage", "Bad Request: chat not found", status=400)
    second = NOON + REMINDER_HOURS[1] * HOUR
    for index in range(get_setting("REMINDER_LINE_FAILURES_TO_CLOSE") - 1):
        await sweep_at(bot, clock, second + index * step)

    assert state(bot) == ADDRESS_APARTMENT, "failures before the delivered reminder were still counted"
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 1


async def test_one_customers_failure_does_not_stop_the_sweep(bot, user, clock, monkeypatch, caplog):
    from i18n import i18n

    caplog.set_level(logging.WARNING, logger="bot")

    other_id = DEFAULT_USER_ID + 1
    other = bot.updates(user_id=other_id, chat_id=other_id)
    await walk_to_the_apartment_prompt(bot, user)
    await bot.send(other.tap("add_new_address"))
    assert bot.conversation_state(ADDRESS, other_id, other_id) == ADDRESS_LOCATION
    real_language = i18n.get_user_language

    async def language(user_id):  # the first customer's reminder hits something nobody expected
        if user_id == DEFAULT_USER_ID:
            raise RuntimeError("bot database unreachable")
        return await real_language(user_id)

    monkeypatch.setattr(i18n, "get_user_language", language)

    sent = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert {int(call.params["chat_id"]) for call in sent if call.method == "sendMessage"} == {other_id}
    assert sent[0].text == REMINDER
    assert bot.application.user_data[other_id][ACTIVITY_KEY]["reminders_sent"] == 1
    assert state(bot) == ADDRESS_APARTMENT and user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 0
    assert any("sweep failed" in r.getMessage() for r in caplog.records)


async def test_no_reminder_at_night(bot, user, clock):
    evening = NOON.replace(hour=20)
    clock.now = evening
    await walk_to_the_apartment_prompt(bot, user)
    due = evening + REMINDER_HOURS[0] * HOUR
    assert due.hour == 23

    assert await sweep_at(bot, clock, due + 10 * timedelta(minutes=1)) == []

    hour, minute = (int(part) for part in ADDRESS_REMINDER_NIGHT_SEND.split(":"))
    morning = (evening + timedelta(days=1)).replace(hour=hour, minute=minute)
    assert await sweep_at(bot, clock, morning - timedelta(minutes=1)) == []
    assert_reminder(
        await sweep_at(bot, clock, morning), TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment",
    )


async def test_a_form_opened_before_reminders_shipped_starts_its_clock_at_the_first_sweep(bot, user, clock):
    await walk_to_the_apartment_prompt(bot, user)
    del bot.application.user_data[DEFAULT_USER_ID][ACTIVITY_KEY]
    first_sweep = NOON + 5 * HOUR

    assert await sweep_at(bot, clock, first_sweep) == []
    assert user_data(bot)[ACTIVITY_KEY]["last_answer_at"] == first_sweep.isoformat()
    assert await sweep_at(bot, clock, first_sweep + REMINDER_HOURS[0] * HOUR)


async def test_a_reminder_due_before_21_is_not_sent_after_it(bot, user, clock):
    """The window holds at send time too: due at 20:55, the 21:05 sweep holds it until the next morning's."""
    start = NOON.replace(hour=17, minute=55)
    clock.now = start
    await walk_to_the_apartment_prompt(bot, user)
    due = start + REMINDER_HOURS[0] * HOUR
    assert (due.hour, due.minute) == (20, 55)

    assert await sweep_at(bot, clock, due + 10 * timedelta(minutes=1)) == []

    hour, minute = (int(part) for part in ADDRESS_REMINDER_NIGHT_SEND.split(":"))
    assert_reminder(
        await sweep_at(bot, clock, (start + timedelta(days=1)).replace(hour=hour, minute=minute)),
        TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment",
    )


async def test_after_an_overnight_outage_nothing_is_sent_at_night(bot, user, clock):
    """Due at 15:00, the bot down until 03:00: the 03:00 sweep sends nothing; the first one in the window does."""
    await walk_to_the_apartment_prompt(bot, user)
    night = (NOON + timedelta(days=1)).replace(hour=3)

    assert await sweep_at(bot, clock, night) == []
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 0

    window_start = night.replace(hour=int(ADDRESS_REMINDER_WINDOW_START.split(":")[0]))
    assert await sweep_at(bot, clock, window_start - timedelta(minutes=1)) == []
    assert_reminder(
        await sweep_at(bot, clock, window_start), TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment",
    )


async def test_a_prompt_that_cannot_be_drawn_logs_an_error_and_still_counts(bot, user, clock, monkeypatch, caplog):
    """The line went out, so the reminder counts; a programming error drawing the step is an ERROR (Sentry), not a
    WARNING."""
    import handlers.address_flow as address_flow_module

    caplog.set_level(logging.WARNING, logger="bot")
    await walk_to_the_apartment_prompt(bot, user)

    async def broken(*_args, **_kwargs):
        raise KeyError("a step the table lost")

    monkeypatch.setattr(address_flow_module, "render_prompt", broken)

    sent = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert [call.text for call in sent] == [REMINDER]
    assert user_data(bot)[ACTIVITY_KEY]["reminders_sent"] == 1
    assert state(bot) == ADDRESS_APARTMENT
    errors = [r for r in caplog.records if r.levelname == "ERROR" and "step prompt" in r.getMessage()]
    assert errors and errors[0].exc_info is not None, [r.getMessage() for r in caplog.records]


async def test_a_reminder_at_the_duplicate_step_draws_the_duplicate_prompt_again(bot, user, clock):
    """No dangling "continue where you stopped": the duplicate prompt comes back with its buttons, and they work."""
    from tests.telegram_bot.test_address_duplicate_prompt_journey import reach_the_prompt_from_a_pin

    await reach_the_prompt_from_a_pin(bot, user)
    old_prompt = bot.telegram.last_shown()

    sent = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    line, prompt = [call for call in sent if call.method == "sendMessage"]
    assert (line.text, line.callback_data()) == (REMINDER, ["cancel_address_creation", "rem_stop_addr"])
    assert prompt.text == old_prompt.text
    assert prompt.callback_data() == ["adup_use_63", "adup_move_63", "adup_new", "cancel_address_creation"]
    # One live prompt: the older copy loses its buttons.
    assert [call.method for call in sent if call.method != "sendMessage"] == ["editMessageReplyMarkup"]
    address_form.let_the_dedup_window_lapse()

    await bot.send(user.tap("adup_new"))

    assert state(bot) == ADDRESS_APARTMENT
    assert [c.data.get("confirm_duplicate") for c in address_form.creates(bot)][-1] is True


# ---------------------------------------------------------------------------
# A customer's update in flight for the same chat
# ---------------------------------------------------------------------------


async def test_a_sweep_waits_for_the_customers_update_in_flight(monkeypatch, clock, harnesses):
    """The sweep takes the chat's update lock (`PerChatSerialUpdateProcessor.holding`): started while the customer's
    answer is mid-handler, it waits, then reads the form as that answer left it. No reminder for the step just
    answered, no stale record written over the fresh one, no form closed under the handler."""
    import asyncio

    from shared.telegram_update_processor import PerChatSerialUpdateProcessor

    bot = await address_form.build_address_bot(
        monkeypatch, translations=TRANSLATIONS, update_processor=PerChatSerialUpdateProcessor(4),
    )
    harnesses.append(bot)
    user = bot.updates()
    await walk_to_the_apartment_prompt(bot, user)
    clock.now = NOON + REMINDER_HOURS[0] * HOUR  # reminder 1 is due

    # Hold the customer's handler mid-flight: its floor prompt waits until released.
    entered, release = asyncio.Event(), asyncio.Event()
    transport_request = bot.telegram.do_request

    async def gated(url, method, request_data=None, **kwargs):
        params = dict(request_data.parameters) if request_data is not None else {}
        if params.get("text") == TRANSLATIONS["telegram.address.enter_floor"]:
            entered.set()
            await release.wait()
        return await transport_request(url, method, request_data, **kwargs)

    monkeypatch.setattr(bot.telegram, "do_request", gated)
    bot.telegram.reset()
    answer = user.text("45")
    processor = bot.application.update_processor
    handling = asyncio.create_task(processor.process_update(answer, bot.application.process_update(answer)))
    await asyncio.wait_for(entered.wait(), 5)

    sweeping = asyncio.create_task(address_reminders.sweep_address_forms(CallbackContext(bot.application)))
    await asyncio.sleep(0.05)
    assert not sweeping.done(), "the sweep did not wait for the update in flight"
    assert REMINDER not in bot.telegram.texts()

    release.set()
    await asyncio.wait_for(asyncio.gather(handling, sweeping), 5)

    assert REMINDER not in bot.telegram.texts(), "reminded about the step the customer had just answered"
    assert state(bot) == ADDRESS_FLOOR
    assert user_data(bot)["temp_address_data"]["apartment_number"] == "45"
    assert user_data(bot)[ACTIVITY_KEY] == fresh_activity(clock.now)
    assert processor._locks == {}


# ---------------------------------------------------------------------------
# The location step: its reply keyboard
# ---------------------------------------------------------------------------


async def test_location_step_reminder_rearms_the_pin(bot, user, clock):
    await bot.send(user.tap("add_new_address"))
    assert state(bot) == ADDRESS_LOCATION
    for key in ("awaiting_location", "awaiting_location_at"):
        bot.application.user_data[DEFAULT_USER_ID].pop(key, None)

    line, prompt = await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    assert (line.text, line.callback_data()) == (REMINDER, ["cancel_address_creation", "rem_stop_addr"])
    assert prompt.text == TRANSLATIONS["telegram.address.location_prompt_enhanced"]
    assert prompt.params.get("parse_mode") == "Markdown"
    request_location = [b for row in prompt.reply_markup["keyboard"] for b in row if b.get("request_location")]
    assert request_location, "the share-location button is not on the reminder's keyboard"
    assert user_data(bot)["awaiting_location"] is True

    await bot.send(user.location(PIN_LAT, PIN_LNG))
    assert state(bot) == ADDRESS_TITLE


async def test_a_reminder_at_the_location_step_does_not_mark_the_customer_active(bot, user, clock):
    """Re-arming the pin writes bot_state, but the customer did nothing: `last_bot_interaction` (the 180-day
    inactivity sweep and the admin UI's "Last Bot Interaction") must not move."""
    await bot.send(user.tap("add_new_address"))
    bot.database.executed.clear()

    assert await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)

    writes = [query for query in bot.database.executed if "bot_state" in query]
    assert writes, "the reminder did not re-arm the pin durably, so this proves nothing"
    assert [query for query in writes if "last_bot_interaction" in query] == []


async def test_reminder_cancel_at_location_step_puts_menu_back(bot, user, clock):
    """The reminder's inline Cancel is the first inline Cancel the location step ever shows: ending the form there
    must take the share-location keyboard down too, or a later pin from it lands in the Support Inbox."""
    await bot.send(user.tap("add_new_address"))
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    address_form.let_the_dedup_window_lapse()
    bot.telegram.reset()

    await bot.send(user.tap("cancel_address_creation"))

    assert state(bot) is None
    menus = [call for call in bot.telegram.of("sendMessage") if call.reply_markup.get("keyboard")]
    assert [(call.text, call.params.get("disable_notification")) for call in menus] == [(MAIN_MENU, True)]


async def test_reminder_cancel_at_a_later_step_sends_no_menu(bot, user, clock):
    await address_form.start_manual_entry(bot, user)
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    address_form.let_the_dedup_window_lapse()
    bot.telegram.reset()

    await bot.send(user.tap("cancel_address_creation"))

    assert state(bot) is None
    assert [call for call in bot.telegram.of("sendMessage") if call.reply_markup.get("keyboard")] == []


async def test_closing_at_location_step_puts_menu_back(bot, user, clock):
    await bot.send(user.tap("add_new_address"))
    await remind_three_times(bot, clock, NOON)

    sent = await sweep_at(bot, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)

    assert state(bot) is None
    (menu,) = sent
    assert (menu.method, menu.text, menu.params.get("disable_notification")) == ("sendMessage", MAIN_MENU, True)
    assert menu.reply_markup.get("keyboard"), "the share-location keyboard was left on screen"
    assert "awaiting_location" not in user_data(bot)


async def test_closing_at_a_later_step_sends_nothing(bot, user, clock):
    """Past the location step the bottom keyboard is already up: the close is silent."""
    await address_form.start_manual_entry(bot, user)
    await remind_three_times(bot, clock, NOON)

    assert await sweep_at(bot, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR) == []
    assert state(bot) is None


# ---------------------------------------------------------------------------
# Across a restart
# ---------------------------------------------------------------------------


async def test_reminder_counts_survive_restart(monkeypatch, clock, store, harnesses):  # noqa: F811
    def build(database=None):
        return address_form.build_address_bot(
            monkeypatch, persistence=store(), translations=TRANSLATIONS, database=database,
        )

    old = await build()
    user = old.updates()
    await walk_to_the_apartment_prompt(old, user)
    # PTB's periodic save has run since the customer's last answer: what the sweep changes next is saved only if
    # the sweep says so (a job has no user of its own).
    await old.application.update_persistence()
    assert await sweep_at(old, clock, NOON + REMINDER_HOURS[0] * HOUR)

    new = await restart(old, lambda: build(database=old.database), user)
    harnesses.append(new)

    assert state(new) == ADDRESS_APARTMENT
    assert user_data(new)[ACTIVITY_KEY]["reminders_sent"] == 1
    assert await sweep_at(new, clock, NOON + REMINDER_HOURS[0] * HOUR + 10 * timedelta(minutes=1)) == [], (
        "reminder 1 was sent again after the restart"
    )
    assert_reminder(
        await sweep_at(new, clock, NOON + REMINDER_HOURS[1] * HOUR),
        TRANSLATIONS["telegram.address.enter_apartment"], "skip_apartment",
    )
    assert user_data(new)[ACTIVITY_KEY]["reminders_sent"] == 2


async def test_a_close_is_saved_across_a_restart(monkeypatch, clock, store, harnesses):  # noqa: F811
    def build(database=None):
        return address_form.build_address_bot(
            monkeypatch, persistence=store(), translations=TRANSLATIONS, database=database,
        )

    old = await build()
    user = old.updates()
    await walk_to_the_apartment_prompt(old, user)
    await old.application.update_persistence()
    await remind_three_times(old, clock, NOON)
    await sweep_at(old, clock, NOON + ADDRESS_FORM_CLOSE_HOURS * HOUR)
    assert state(old) is None

    new = await restart(old, lambda: build(database=old.database), user)
    harnesses.append(new)

    assert state(new) is None
    assert "temp_address_data" not in user_data(new)


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


async def test_the_address_conversation_stamps_activity(bot):
    assert bot.conversation(ADDRESS)._on_handled is address_reminders.stamp_activity


def test_the_activity_record_is_an_address_flow_key():
    from flow_exit import ADDRESS_FLOW_KEYS

    assert ACTIVITY_KEY in ADDRESS_FLOW_KEYS


def test_the_reminder_clock_is_the_display_timezone_and_aware():
    assert reminder_ladder.next_action(fresh_activity(NOON), NOON)[1].tzinfo == ZoneInfo(DISPLAY_TIMEZONE)
    assert reminder_ladder._now().tzinfo is not None


# ---------------------------------------------------------------------------
# What the backend is told when the form ends (spec 2026-12-10 section 5: one `opened`, one `closed` per form)
# ---------------------------------------------------------------------------

STOP = "/api/v1/reorder-reminders/stop"


def ladder_reports(ladder):
    return [(b["action"], b["reason"], b["last_answer_at"]) for b in ladder.bodies if b["action"] != "may_send"]


async def test_leaving_the_form_by_another_menu_action_reports_one_close_and_a_new_form_reports_its_own_open(
    bot, user, clock, monkeypatch,
):
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)
    ladder = LadderBackend(bot)
    await address_form.walk_to_the_street_prompt(bot, user)
    first_answer = NOON.isoformat()
    clock.now = NOON + HOUR

    address_form.let_the_dedup_window_lapse()
    await bot.send(user.tap(orders_page_callback(1)))
    await settle_background()

    assert state(bot) is None
    assert ACTIVITY_KEY not in user_data(bot)
    assert ladder_reports(ladder) == [("opened", None, first_answer), ("closed", "cancelled", first_answer)]

    clock.now = NOON + 2 * HOUR
    address_form.let_the_dedup_window_lapse()
    await address_form.walk_to_the_street_prompt(bot, user)
    await settle_background()

    assert user_data(bot)[ACTIVITY_KEY]["last_answer_at"] == clock.now.isoformat()
    assert ladder_reports(ladder) == [
        ("opened", None, first_answer),
        ("closed", "cancelled", first_answer),
        ("opened", None, clock.now.isoformat()),
    ]


async def _stop_tap_after_a_reminder(bot, user, clock, stop_answer):
    ladder = LadderBackend(bot)
    bot.backend.route("POST", STOP, stop_answer)
    await address_form.walk_to_the_street_prompt(bot, user)
    await sweep_at(bot, clock, NOON + REMINDER_HOURS[0] * HOUR)
    await settle_background()
    ladder.bodies.clear()
    await bot.send(user.tap("rem_stop_addr"))
    await settle_background()
    return ladder


async def test_stop_on_the_reminder_reports_stopped_once_the_backend_recorded_it(bot, user, clock, monkeypatch):
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)
    ladder = await _stop_tap_after_a_reminder(bot, user, clock, lambda call: {"data": {}})

    assert state(bot) is None and ACTIVITY_KEY not in user_data(bot)
    assert ladder_reports(ladder) == [("closed", "stopped", NOON.isoformat())]
    assert [c.data for c in bot.backend.calls if c.endpoint == STOP] == [{"ladder": reminder_ladder.LADDER_ADDRESS_FORM}]


async def test_a_failed_stop_is_not_reported_as_stopped(bot, user, clock, monkeypatch):
    """The backend recorded no Stop and the customer is told so: the form still closes, but as `cancelled`."""
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)
    ladder = await _stop_tap_after_a_reminder(bot, user, clock, lambda call: backend_failure("unavailable", 503))

    assert state(bot) is None and ACTIVITY_KEY not in user_data(bot)
    assert ladder_reports(ladder) == [("closed", "cancelled", NOON.isoformat())]


async def test_reporting_for_an_unknown_customer_creates_no_user_data_entry(bot):
    reminder_ladder.report(bot.application, address_reminders.ADDRESS_SPEC, 987654321, "closed", reason="cancelled")
    await settle_background()

    assert 987654321 not in bot.application.user_data
