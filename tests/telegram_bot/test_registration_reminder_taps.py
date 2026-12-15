"""A sign-up reminder's "What stopped you?" reasons and Stop, tapped while sign-up is still open (spec 2026-12-10 §3,
§8; contract C-12 `NudgeHandlers.registration_why` / `registration_stop`).

The registration conversation claims `nudge_why_reg_*` and `rem_stop_reg` itself (group -2 fallbacks), so a reason
moves the ladder record (`later` -> `not_before`, `just_looking` -> `declined`) and Stop ends sign-up quietly.

Every tap goes in through the real PTB `Application` (tests/telegram_bot/ptb_harness.py) and the sweep is the one the
bot's JobQueue runs, on a frozen ladder clock. Only Telegram, the backend and the bot's SQL are faked.
"""

import asyncio
from datetime import timedelta

import pytest

from i18n import i18n
from nudge_copy import reason_reply_key, stopped_text
from handlers.profile import (
    LINK_ACCOUNT_CONFIRM,
    PENDING_LINK_NAME_KEY,
    PHONE,
    REGISTRATION_FLOW_KEYS,
    WEB_LINK_GREETING_KEY,
)
from registration_reminders import REGISTRATION_ACTIVITY_KEY, REGISTRATION_SPEC

from tests.settings_overrides import push_settings
from tests.bot_dispatcher_harness import reject
from tests.telegram_bot.ladder_helpers import LADDER, NOON, frozen_ladder_clock, run_sweep
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID, backend_failure
from tests.telegram_bot.test_nudge_assist_buttons import STOP, stop_bodies
from tests.telegram_bot.test_nudge_continue_router import taps
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    bot,
    has_contact_button,
    make_bot,
    posts,
    reach_language_step,
    reach_link_confirm_step,
    reach_phone_step,
    state,
    texts,
    toasts,
    user,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

HOUR, MINUTE = timedelta(hours=1), timedelta(minutes=1)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)


@pytest.fixture
def clock(monkeypatch):
    return frozen_ladder_clock(monkeypatch, NOON)


@pytest.fixture(autouse=True)
def ladder_route(bot):
    def _answer(call):
        if call.data["action"] == "may_send":
            return {"data": {"send": True, "reason": None, "welcome_coins": None}}
        return {"data": {"nudge_id": 31}}

    bot.backend.route("POST", LADDER, _answer)


def user_data(bot):
    return bot.application.user_data[DEFAULT_USER_ID]


def ladder_reports(bot, action):
    return [c.data for c in posts(bot, LADDER) if c.data["action"] == action]


async def drain():
    """Let `reminder_ladder.report`'s background tasks finish."""
    for _ in range(5):
        await asyncio.sleep(0)


async def sweep_at(bot, clock, when):
    return await run_sweep(bot, REGISTRATION_SPEC, clock, when)


async def test_later_delays_the_48h_reminder_by_a_day_from_the_tap(bot, user, clock):
    await reach_phone_step(bot, user)                                       # last answer at NOON
    await sweep_at(bot, clock, NOON + 3 * HOUR); await sweep_at(bot, clock, NOON + 24 * HOUR)
    clock.now = NOON + 25 * HOUR
    await bot.send(user.tap("nudge_why_reg_later"))
    record = user_data(bot)[REGISTRATION_ACTIVITY_KEY]
    assert record["not_before"] == (NOON + 25 * HOUR + 24 * HOUR).isoformat()  # REMINDER_LATER_FLOOR_HOURS, unsaved
    assert record["reminders_sent"] == 2 and record["last_answer_at"] == NOON.isoformat()   # no restart
    assert state(bot) == PHONE and has_contact_button(bot)
    shown = texts(bot)                                       # the reason's answer, then the phone prompt under it
    reply = i18n.get(reason_reply_key("later"), "uz")
    assert reply in shown and shown.index(reply) < len(shown) - 1 and has_contact_button(bot)
    assert taps(bot) == [{"action": "reason_given", "ladder": "registration", "reason": "later"},
                         {"action": "later", "ladder": "registration"}]
    assert await sweep_at(bot, clock, NOON + 48 * HOUR) == []
    assert await sweep_at(bot, clock, NOON + 49 * HOUR + 10 * MINUTE)       # reminder 3, after the floor


async def test_later_waits_the_admins_floor_and_the_ladder_follows_the_admins_times(bot, user, clock, monkeypatch):
    """The bot's Settings-page values, as its sync job pushes them (no pull loader in a bot process): the Later tap
    holds the next reminder REMINDER_LATER_FLOOR_HOURS after the tap, and the sweep uses the admin's reminder times."""
    push_settings(
        monkeypatch,
        REMINDER_LATER_FLOOR_HOURS=36,
        ADDRESS_REMINDER_OFFSETS_HOURS=[2, 30],
        REMINDER_LADDER_REPORT_RETRY_DELAY_S=0,
    )

    await reach_phone_step(bot, user)                                       # last answer at NOON
    assert await sweep_at(bot, clock, NOON + 2 * HOUR)                      # reminder 1 at the admin's 2 h, not 3 h
    clock.now = NOON + 3 * HOUR
    await bot.send(user.tap("nudge_why_reg_later"))
    record = user_data(bot)[REGISTRATION_ACTIVITY_KEY]
    assert record["not_before"] == (NOON + 3 * HOUR + 36 * HOUR).isoformat()
    assert await sweep_at(bot, clock, NOON + 30 * HOUR) == []              # 30 h is due, but Later holds it
    # The floor ends at 03:00, outside the reminder hours: the reminder goes at the next 10:00 (NOON + 46 h).
    assert await sweep_at(bot, clock, NOON + 45 * HOUR) == []
    assert await sweep_at(bot, clock, NOON + 46 * HOUR + 10 * MINUTE)       # reminder 2 (the last)


async def test_just_looking_stops_the_reminders_but_the_quiet_close_still_runs(bot, user, clock):
    await reach_phone_step(bot, user); await sweep_at(bot, clock, NOON + 3 * HOUR)
    await bot.send(user.tap("nudge_why_reg_just_looking")); await drain()
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["declined"] is True
    assert ladder_reports(bot, "closed") == [{"telegram_id": str(DEFAULT_USER_ID), "action": "closed",
        "ladder": "registration", "last_answer_at": NOON.isoformat(), "reason": "declined"}]
    assert await sweep_at(bot, clock, NOON + 24 * HOUR) == [] and await sweep_at(bot, clock, NOON + 48 * HOUR) == []
    await sweep_at(bot, clock, NOON + 72 * HOUR)
    assert state(bot) is None


async def test_stop_inside_signup_closes_ladder_and_conversation_quietly(bot, user, clock):
    await reach_phone_step(bot, user); await sweep_at(bot, clock, NOON + 3 * HOUR)
    await bot.send(user.tap("rem_stop_reg")); await drain()
    assert state(bot) is None and REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert stop_bodies(bot) == [{"ladder": "registration"}]
    assert [r["reason"] for r in ladder_reports(bot, "closed")] == ["stopped"]          # no "cancelled" too
    assert not any("flow_timed_out" in t for t in texts(bot))
    assert await sweep_at(bot, clock, NOON + 24 * HOUR) == []


async def test_a_stop_the_backend_did_not_record_still_ends_signup_and_reports_it_cancelled(bot, user, clock):
    """Like the address form's Stop: the backend never hears `stopped` for a Stop it did not record."""
    await reach_phone_step(bot, user)
    bot.backend.route("POST", STOP, lambda _c: backend_failure("boom", 500))
    await bot.send(user.tap("rem_stop_reg")); await drain()
    assert state(bot) is None and REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert [r["reason"] for r in ladder_reports(bot, "closed")] == ["cancelled"]
    assert toasts(bot)[-1] in bot.error_texts                               # the generic error, not "stopped"


async def test_stop_on_the_link_question_drops_the_other_accounts_phone_and_name(bot, user, clock):
    """A Stop at LINK_ACCOUNT_CONFIRM ends sign-up like every other sign-up teardown: no other account's phone or
    masked name is left in the persisted `user_data`."""
    assert await reach_link_confirm_step(bot, user) == LINK_ACCOUNT_CONFIRM
    assert user_data(bot).get("pending_link_phone") and user_data(bot).get(PENDING_LINK_NAME_KEY)
    await bot.send(user.tap("rem_stop_reg")); await drain()
    assert state(bot) is None
    left = set(user_data(bot)) & {*REGISTRATION_FLOW_KEYS, REGISTRATION_ACTIVITY_KEY}
    assert left == set()
    assert [r["reason"] for r in ladder_reports(bot, "closed")] == ["stopped"]


async def test_stop_after_a_web_link_yes_drops_the_deferred_greeting(bot, user, clock):
    """After a web-link Yes the flow waits at PHONE with the greeting deferred; a Stop there drops it, so the next
    completed sign-up does not end with that stale greeting."""
    await reach_phone_step(bot, user)
    user_data(bot)[WEB_LINK_GREETING_KEY] = {"name": "Kamola", "language": "uz"}
    await bot.send(user.tap("rem_stop_reg")); await drain()
    assert state(bot) is None and WEB_LINK_GREETING_KEY not in user_data(bot)


async def test_a_reason_tap_is_handled_by_the_conversation_not_group_zero(bot, user):
    await reach_phone_step(bot, user)
    groups = [g for g, _h in bot.handlers_matching(user.tap("nudge_why_reg_price"))]
    assert groups[0] == -2                                                  # the registration fallback claims it


async def test_a_reason_tapped_at_the_link_question_is_answered_and_the_question_stays(bot, user):
    assert await reach_link_confirm_step(bot, user) == LINK_ACCOUNT_CONFIRM
    before = len(texts(bot))
    await bot.send(user.tap("nudge_why_reg_later"))
    assert texts(bot)[before:] == [i18n.get(reason_reply_key("later"), "uz")]   # no phone prompt at this step
    assert state(bot) == LINK_ACCOUNT_CONFIRM
    assert not set(texts(bot)) & bot.error_texts


async def test_a_refused_phone_prompt_after_a_reason_says_the_generic_error_and_keeps_the_step(bot, user):
    await reach_phone_step(bot, user)
    reject(bot, "sendMessage", "Forbidden: bot was blocked by the user",
           when=lambda params: "request_contact" in str(params.get("reply_markup")))
    await bot.send(user.tap("nudge_why_reg_price"))
    shown = texts(bot)
    assert i18n.get(reason_reply_key("price"), "uz") in shown
    assert i18n.get("telegram.error_occurred", "uz") in shown
    assert state(bot) == PHONE


async def test_the_language_cards_bare_stop_ends_signup_quietly_and_reports_nothing(bot, user):
    """C3: at the language step there is no account and nothing was reported, so the bare Stop ends sign-up, drops
    its record and keys, takes the card's buttons down, and the backend hears nothing (no Stop, no `closed`)."""
    await reach_language_step(bot, user)
    groups = [g for g, _h in bot.handlers_matching(user.tap("rem_stop"))]
    assert groups[0] == -2                                                  # the registration fallback claims it
    await bot.send(user.tap("rem_stop")); await drain()
    assert state(bot) is None and REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert stop_bodies(bot) == [] and posts(bot, LADDER) == []
    assert [c.method for c in bot.telegram.calls if c.method == "editMessageReplyMarkup"] == ["editMessageReplyMarkup"]


@pytest.mark.parametrize("reach", [reach_phone_step, reach_link_confirm_step], ids=["phone", "link_question"])
async def test_an_old_language_cards_stop_at_a_later_step_is_a_signup_stop(bot, user, reach):
    """The language card's bare Stop tapped after the language was picked: the account exists now, so it is the
    sign-up Stop (`stop_and_report` + the sign-up teardown), never a silent close that drops the record unreported."""
    await reach(bot, user)
    await bot.send(user.tap("rem_stop")); await drain()
    assert state(bot) is None
    assert set(user_data(bot)) & {*REGISTRATION_FLOW_KEYS, REGISTRATION_ACTIVITY_KEY} == set()
    assert stop_bodies(bot) == [{"ladder": "registration"}]
    assert [r["reason"] for r in ladder_reports(bot, "closed")] == ["stopped"]
    assert texts(bot)[-1].endswith(stopped_text("uz", has_menu=False))      # no menu yet to name


async def test_the_bare_stop_after_signup_ended_is_answered_quietly(bot, user):
    await reach_phone_step(bot, user)
    await bot.send(user.command("/cancel")); await drain()
    assert state(bot) is None
    before = len(posts(bot, LADDER))
    await bot.send(user.tap("rem_stop")); await drain()
    assert stop_bodies(bot) == [] and len(posts(bot, LADDER)) == before
    assert not set(texts(bot)) & bot.error_texts
