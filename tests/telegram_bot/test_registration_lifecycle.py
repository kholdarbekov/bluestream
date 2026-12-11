"""Registration's lifecycle (spec 2026-12-10 §3, C-12): a seven-day backstop instead of a three-hour timeout, an
activity record every answer restarts, `last_bot_interaction` touched for every handled update, and one `closed`
report when sign-up ends — `completed`, `cancelled`, or `expired` at the backstop, which ends it without a word.

Every test drives the real `Application` (tests/telegram_bot/ptb_harness.py); only Telegram, the backend and the
bot's SQL are faked.
"""

import re
from datetime import datetime, timedelta, timezone

import pytest
from telegram.ext import ConversationHandler

import flow_persistence
import registration_reminders
import reminder_ladder
from flow_conversation import settle_restored_flows
from flow_timeouts import REGISTRATION_BACKSTOP_S, WEB_LINK_CARD_TIMEOUT_S
from handlers.conversation_states import HELP_CAPTURE, WEB_LINK_CONFIRM
from handlers.profile import PHONE, REGISTRATION_FLOW_KEYS, WEB_LINK_PENDING_KEY
from registration_reminders import REGISTRATION_ACTIVITY_KEY
from reminder_ladder import fresh_activity
from shared.business_config import REMINDER_LATER_FLOOR_HOURS
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS

from tests.telegram_bot import test_registration_journey_dispatcher as registration
from tests.telegram_bot.ladder_helpers import LADDER, NOON, LadderBackend, frozen_ladder_clock, settle_background
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID
from tests.telegram_bot.test_flow_conversation import KEY, record_for, restore
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    bot,
    make_bot,
    texts,
    user,
)
from tests.telegram_bot.test_web_link_journey_dispatcher import TOKEN, copy, link_bot  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

TOUCH = "SET last_bot_interaction = CURRENT_TIMESTAMP WHERE telegram_id"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(reminder_ladder, "REPORT_RETRY_DELAY_S", 0)


@pytest.fixture
def clock(monkeypatch):
    return frozen_ladder_clock(monkeypatch, NOON)


def user_data(bot):
    return bot.application.user_data[DEFAULT_USER_ID]


def touches(bot):
    return [q for q in bot.database.executed if TOUCH in " ".join(q.split())]


async def test_registration_keeps_a_seven_day_backstop_and_the_ten_minute_card(bot):
    conv = bot.conversation("registration")
    assert conv is registration_reminders.registration_conversation(bot.application)
    assert conv.conversation_timeout == REGISTRATION_BACKSTOP_S == flow_persistence.USER_DATA_TTL_SECONDS
    assert conv.timeout_for(WEB_LINK_CONFIRM) == WEB_LINK_CARD_TIMEOUT_S
    assert conv._on_handled is registration_reminders.on_handled


async def test_each_answer_stamps_the_registration_record(bot, user, clock):
    await registration.reach_phone_step(bot, user)
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY] == fresh_activity(clock.now)

    clock.now += timedelta(hours=1)
    await bot.send(user.text("salom"))

    assert registration.state(bot) == PHONE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] == clock.now.isoformat()


async def test_a_need_help_tap_inside_signup_never_restamps_the_ladder_record(bot, user, clock):
    """A tap is not an answer (spec 10.6): Need help moves the flow to HELP_CAPTURE and leaves `last_answer_at` alone."""
    bot.backend.route("POST", LADDER, lambda _c: {"data": {"nudge_id": 31}})
    await registration.reach_phone_step(bot, user)
    answered_at = user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"]

    clock.now += timedelta(hours=2)
    await bot.send(user.tap("nudge_help_reg"))

    assert registration.state(bot) == HELP_CAPTURE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] == answered_at


async def test_each_handled_update_touches_last_bot_interaction(make_bot):
    bot = await make_bot()
    user = bot.updates()

    await registration.reach_phone_step(bot, user)  # /start, the language tap: two handled updates
    await settle_background()

    assert len(touches(bot)) == 2


async def test_a_ladder_tap_does_not_restamp_the_registration_record(bot, user, clock):
    await registration.reach_phone_step(bot, user)
    record = dict(user_data(bot)[REGISTRATION_ACTIVITY_KEY])
    clock.now += timedelta(hours=1)

    await bot.send(user.tap("nudge_why_reg_later"))  # handled by the registration conversation (its fallback)
    await settle_background()

    assert registration.state(bot) == PHONE
    later = (clock.now + timedelta(hours=REMINDER_LATER_FLOOR_HOURS)).isoformat()
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY] == {**record, "not_before": later}, "only the tap's own field"
    assert len(touches(bot)) == 3, "a tap is activity too"


async def test_a_ladder_tap_that_ends_sign_up_drops_the_record_and_adds_no_close_report(bot, user, clock):
    ladder = LadderBackend(bot)
    await registration.reach_phone_step(bot, user)

    await bot.send(user.tap("rem_stop_reg"))
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert [b["reason"] for b in ladder.bodies] == ["stopped"], "the Stop's own report; no completed/cancelled"


@pytest.mark.parametrize("finish,reason", [("contact", "completed"), ("cancel", "cancelled")])
async def test_the_end_of_sign_up_drops_the_record_and_reports_its_close(bot, user, clock, finish, reason):
    ladder = LadderBackend(bot)
    await registration.reach_phone_step(bot, user)
    started = clock.now
    clock.now += timedelta(hours=2)

    await bot.send(
        user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT) if finish == "contact" else user.command("/cancel")
    )
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert ladder.bodies == [{"telegram_id": str(DEFAULT_USER_ID), "action": "closed", "ladder": "registration",
                              "last_answer_at": started.isoformat(), "reason": reason}]


async def test_start_from_a_registered_customer_reports_nothing(make_bot, clock):
    bot = await make_bot(row={
        "id": 4242, "telegram_id": str(DEFAULT_USER_ID), "first_name": "Kamola",
        "phone": registration.MY_PHONE_E164, "preferred_language": "ru", "role": "customer", "status": "active",
        "bot_state": "{}", "user_type": "individual",
    })
    ladder = LadderBackend(bot)

    await bot.send(bot.updates().command("/start"))
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert ladder.bodies == []
    assert len(touches(bot)) == 1


async def test_the_backstop_ends_sign_up_without_a_word(bot, user, clock):
    ladder = LadderBackend(bot)
    await registration.reach_register_otp_step(bot, user)
    answered = clock.now
    assert user_data(bot).get("pending_phone_verification"), "the half-finished sign-up the backstop must clear"
    bot.telegram.reset()

    result = await registration.fire_conversation_timeout(bot, "registration", user.text(registration.MY_PHONE_E164))
    await settle_background()

    assert result == ConversationHandler.END
    assert texts(bot) == [] and bot.telegram.shown == []
    assert not set(REGISTRATION_FLOW_KEYS) & set(user_data(bot))
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert [b for b in ladder.bodies if b["action"] == "closed"] == [
        {"telegram_id": str(DEFAULT_USER_ID), "action": "closed", "ladder": "registration",
         "last_answer_at": answered.isoformat(), "reason": "expired"},
    ]


async def test_an_overdue_restored_registration_closes_quietly(bot, user):
    """A flow open at the deploy keeps its old three-hour timer record (spec Deploy note 5): once overdue it closes
    at startup without a word, and with no ladder record there is nothing to report."""
    ladder = LadderBackend(bot)
    restore(
        bot, "registration", PHONE,
        record=record_for(user.text("salom"), datetime.now(timezone.utc) - timedelta(minutes=1)),
        user_data={"pending_phone": registration.MY_PHONE_E164, "pending_link_phone": registration.MY_PHONE_E164},
    )

    await settle_restored_flows(bot.application)
    await settle_background()

    assert texts(bot) == []
    assert registration.state(bot) is None
    assert not set(REGISTRATION_FLOW_KEYS) & set(user_data(bot))
    assert ladder.bodies == []
    assert bot.conversation("registration").timeout_jobs.get(KEY) is None


async def test_the_web_link_card_still_says_the_link_expired_at_ten_minutes(link_bot):
    bot = await link_bot()
    user = bot.updates()
    ladder = LadderBackend(bot)
    await bot.send(user.command(f"/start web_{TOKEN}"))
    assert registration.state(bot) == WEB_LINK_CONFIRM
    assert bot.conversation("registration").timeout_for(WEB_LINK_CONFIRM) == WEB_LINK_CARD_TIMEOUT_S
    bot.telegram.reset()

    result = await registration.fire_conversation_timeout(bot, "registration", user.command(f"/start web_{TOKEN}"))
    await settle_background()

    assert result == ConversationHandler.END
    assert texts(bot) == [copy("telegram.web_link.expired")]
    assert WEB_LINK_PENDING_KEY not in user_data(bot)
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot), "the card is a silent state: its record goes unreported"
    assert ladder.bodies == []


def test_the_expired_link_alert_is_kept_and_honest():
    copy_row = BACKEND_TRANSLATIONS["telegram.registration.flow_timed_out"]
    for language in ("en", "uz", "ru"):
        assert "/start" in copy_row[language]
        assert not re.search(
            r"timed out|Nothing was saved|vaqti tugadi|Hech narsa saqlanmadi|истекло|Ничего не сохранено",
            copy_row[language],
        )
