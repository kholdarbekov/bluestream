"""Need help on a sign-up reminder (spec 2026-12-10 §10.6, contract C-12 `NudgeHandlers.registration_help` /
`help_captured`, state `HELP_CAPTURE`).

The question typed after the tap goes to the Support Inbox (never read as a phone), the phone step comes back, and the
reminder ladder is not restarted by the tap. Every update goes in through the real PTB `Application`.
"""

import os
from datetime import timedelta

import pytest

from handlers import callback_dedup
from handlers.conversation_states import HELP_CAPTURE
from handlers.nudges import HELP_NUDGE_KEY
from handlers.profile import LINK_ACCOUNT_CONFIRM, PENDING_LINK_NAME_KEY, PHONE
from i18n import i18n
from nudge_copy import reason_reply_key
from registration_reminders import HELP_CAPTURED_KEY, REGISTRATION_ACTIVITY_KEY, REGISTRATION_SPEC, SILENT_STATES

from tests.settings_overrides import push_settings
from tests.telegram_bot.ladder_helpers import LADDER, NOON, frozen_ladder_clock, run_sweep
from tests.telegram_bot.ptb_harness import DEFAULT_CHAT_ID, DEFAULT_USER_ID, backend_failure
from tests.telegram_bot.test_flows_survive_restart import namespace, restart, store  # noqa: F401  (fixtures)
from tests.telegram_bot.test_nudge_assist_buttons import support_bodies
from tests.telegram_bot.test_nudge_continue_router import next_step_is, taps
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    CHECK_PHONE,
    MY_PHONE_AS_TELEGRAM_SENDS_IT,
    bot,
    has_contact_button,
    keyboard_of,
    make_bot,
    posts,
    reach_link_confirm_step,
    reach_phone_step,
    state,
    user,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

HOUR = timedelta(hours=1)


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


async def test_help_capture_is_appended_as_20(bot):
    assert HELP_CAPTURE == 20
    assert HELP_CAPTURE in SILENT_STATES


async def test_need_help_at_phone_files_the_question_and_returns_to_phone(bot, user):
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    assert state(bot) == HELP_CAPTURE
    assert taps(bot) == [{"action": "help_requested", "ladder": "registration"}]
    await bot.send(user.text("Why do you need my number?"))
    assert support_bodies(bot) == [
        {"message_type": "text", "content": "[Reminder: reg · phone] Why do you need my number?"}
    ]
    assert posts(bot, CHECK_PHONE) == []                                   # never read as a phone
    assert state(bot) == PHONE and has_contact_button(bot)


async def test_a_photo_at_help_capture_is_filed_too(bot, user):
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    await bot.send(user.photo())
    assert [b["message_type"] for b in support_bodies(bot)] == ["photo"]
    assert support_bodies(bot)[0]["content"] == "[Reminder: reg · phone]"
    assert state(bot) == PHONE and has_contact_button(bot)


async def test_sharing_the_contact_at_help_capture_still_signs_up(bot, user):
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    await bot.send(user.contact(MY_PHONE_AS_TELEGRAM_SENDS_IT))
    assert len(posts(bot, CHECK_PHONE)) == 1
    assert support_bodies(bot) == []


async def test_help_capture_is_never_reminded_and_closes_quietly(bot, user, clock):
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    for hours in (3, 24, 48):
        assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + hours * HOUR) == []
    assert state(bot) == HELP_CAPTURE
    await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + 72 * HOUR)
    assert state(bot) is None
    assert [c for c in bot.telegram.calls if c.method == "sendMessage"] == []


async def test_need_help_on_a_notice_while_signup_is_open_captures_the_question(bot, user):
    await reach_phone_step(bot, user)
    next_step_is(bot, "phone", ["phone", "address", "order"])
    answered_at = user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"]
    await bot.send(user.tap("nudge_help_11"))
    assert state(bot) == HELP_CAPTURE
    assert help_prompt_callbacks(bot) == ["nudge_help_cancel"]
    await bot.send(user.text("I have no smartphone contacts"))
    assert support_bodies(bot) == [
        {"message_type": "text", "content": "[Reminder: #11 · phone] I have no smartphone contacts", "nudge_id": 11}
    ]
    assert state(bot) == PHONE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] == answered_at
    assert HELP_NUDGE_KEY not in user_data(bot)


async def test_a_cancelled_notice_question_never_lends_its_reminder_to_a_later_one(bot, user):
    """A notice's Need help at sign-up, cancelled, then the sign-up reminder's own Need help: the question filed names
    no backend series (the cancelled one's id must not ride along and close it)."""
    await reach_phone_step(bot, user)
    next_step_is(bot, "phone", ["phone", "address", "order"])
    await bot.send(user.tap("nudge_help_11"))
    await bot.send(user.tap("nudge_help_cancel"))
    assert HELP_NUDGE_KEY not in user_data(bot)
    await bot.send(user.tap("nudge_help_11"))
    await bot.send(user.tap("nudge_help_reg"))
    await bot.send(user.text("Why the number?"))
    assert support_bodies(bot) == [{"message_type": "text", "content": "[Reminder: reg · phone] Why the number?"}]


def help_prompt_callbacks(bot):
    return [b.get("callback_data") for row in keyboard_of(bot.telegram.shown[-1]) for b in row]


async def test_cancel_at_help_capture_brings_the_phone_step_back(bot, user):
    """The sign-up help prompt carries its own Cancel (`nudge_help_cancel`, not Support's `support_cancel`, which stays
    top-level only): it drops the question and returns to PHONE."""
    await reach_phone_step(bot, user)
    answered_at = user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"]
    await bot.send(user.tap("nudge_help_reg"))
    assert help_prompt_callbacks(bot) == ["nudge_help_cancel"]
    assert state(bot) == HELP_CAPTURE

    await bot.send(user.tap("nudge_help_cancel"))

    assert state(bot) == PHONE
    assert "nudge_help_prefix" not in user_data(bot)
    assert has_contact_button(bot)
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] == answered_at
    await bot.send(user.text("not a question"))
    assert support_bodies(bot) == []


async def test_a_support_cancel_tap_at_help_capture_is_not_the_conversations(bot, user):
    """`support_cancel` is Support's "Report an issue" Cancel, claimed top-level only (a stale one still on screen
    cancels an armed report, nothing else): at HELP_CAPTURE it must not end the sign-up question."""
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    matched = [handler for _group, handler in bot.handlers_matching(user.tap("support_cancel"))]
    assert bot.conversation("registration") not in matched
    assert [getattr(h, "callback", None).__name__ for h in matched] == ["cancel_issue_report"]

    await bot.send(user.tap("support_cancel"))

    assert state(bot) == HELP_CAPTURE


async def test_the_help_cancel_is_answered_once_signup_is_gone(bot, user):
    """With the sign-up conversation gone (a Redis outage across a deploy, /cancel, the backstop) the help prompt's
    Cancel still gets an answer: the account-link buttons' "this question has closed, send /start"."""
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    await bot.send(user.command("/cancel"))
    assert state(bot) is None

    matched = [handler for _group, handler in bot.handlers_matching(user.tap("nudge_help_cancel"))]
    assert [getattr(h, "callback", None).__name__ for h in matched] == ["_signup_step_expired"]


async def test_a_failed_need_help_tap_leaves_the_customer_where_they_are(bot, user, monkeypatch):
    """Tapping Need help again at HELP_CAPTURE with the login expired must not bounce the customer to PHONE."""
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    assert state(bot) == HELP_CAPTURE

    async def _no_cached_token(*_args, **_kwargs):
        return None

    token_manager = bot.application.bot_data["token_manager"]
    cached_token = token_manager.get_valid_token
    monkeypatch.setattr(token_manager, "get_valid_token", _no_cached_token)
    bot.backend.route("POST", "/api/v1/auth/telegram-login", lambda _c: backend_failure("Unauthorized", status_code=401))
    callback_dedup._in_memory_locks.clear()                                # the same tap twice within 2 s is dropped
    await bot.send(user.tap("nudge_help_reg"))

    assert state(bot) == HELP_CAPTURE
    monkeypatch.setattr(token_manager, "get_valid_token", cached_token)
    await bot.send(user.text("Still my question"))
    assert [b["content"] for b in support_bodies(bot)] == ["[Reminder: reg · phone] Still my question"]
    assert state(bot) == PHONE


async def test_a_stale_help_flag_never_swallows_a_later_real_answer(bot, user):
    """The marker names the update that set it: one left behind (its update never reached `on_handled`) is dropped by
    the next update and that update still restarts the ladder."""
    await reach_phone_step(bot, user)
    user_data(bot)[HELP_CAPTURED_KEY] = -1                                 # an update id that is never delivered
    user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] = None
    await bot.send(user.text("not a phone"))
    assert HELP_CAPTURED_KEY not in user_data(bot)
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["last_answer_at"] is not None


async def test_the_question_typed_at_help_capture_leaves_no_marker_behind(bot, user):
    await reach_phone_step(bot, user)
    await bot.send(user.tap("nudge_help_reg"))
    await bot.send(user.text("Why?"))
    assert HELP_CAPTURED_KEY not in user_data(bot)


@pytest.mark.skipif(not os.environ.get("REDIS_URL"), reason="needs the test Redis")
async def test_help_capture_survives_restart(make_bot, store):  # noqa: F811
    old = await make_bot(persistence=store())
    user = old.updates()
    await reach_phone_step(old, user)
    before = dict(old.application.user_data[DEFAULT_USER_ID][REGISTRATION_ACTIVITY_KEY])
    await old.send(user.tap("nudge_help_reg"))
    assert old.application.user_data[DEFAULT_USER_ID][REGISTRATION_ACTIVITY_KEY]["last_answer_at"] == before["last_answer_at"]
    new = await restart(old, lambda: make_bot(row=old.database.row, persistence=store()), user)
    assert new.conversation_state("registration") == HELP_CAPTURE
    assert new.application.user_data[DEFAULT_USER_ID][REGISTRATION_ACTIVITY_KEY] == before
    await new.send(user.text("Is delivery free?"))
    assert support_bodies(new) == [{"message_type": "text", "content": "[Reminder: reg · phone] Is delivery free?"}]
    assert new.conversation_state("registration") == PHONE and has_contact_button(new)


@pytest.mark.parametrize("end", ["question", "cancel"])
async def test_need_help_at_the_link_question_comes_back_to_the_link_question(bot, user, end):
    """HELP_CAPTURE returns to the step it was entered from: at the link question, a typed question (or Cancel)
    draws the link question again with its Yes / No, keeps the pending phone, and never shows the phone step."""
    assert await reach_link_confirm_step(bot, user) == LINK_ACCOUNT_CONFIRM
    pending = (user_data(bot)["pending_link_phone"], user_data(bot)[PENDING_LINK_NAME_KEY])
    await bot.send(user.tap("nudge_help_reg"))
    assert state(bot) == HELP_CAPTURE

    if end == "question":
        await bot.send(user.text("Whose account is this?"))
        assert [b["content"] for b in support_bodies(bot)] == ["[Reminder: reg · phone] Whose account is this?"]
    else:
        await bot.send(user.tap("nudge_help_cancel"))

    assert state(bot) == LINK_ACCOUNT_CONFIRM
    last = bot.telegram.shown[-1]
    assert last.text == i18n.get("telegram.phone.already_registered_link_prompt", "uz", masked_name=pending[1])
    assert [[b["callback_data"] for b in row] for row in keyboard_of(last)] == [["link_yes"], ["link_no"]]
    assert (user_data(bot)["pending_link_phone"], user_data(bot)[PENDING_LINK_NAME_KEY]) == pending
    assert "nudge_help_return_state" not in user_data(bot)
    assert not has_contact_button(bot)


async def test_a_reason_that_arms_help_inside_signup_leaves_exactly_one_timer(bot, user):
    """`phone_or_location` tapped on a sign-up reminder (the conversation's own fallback) moves sign-up to
    HELP_CAPTURE with `set_flow_state` inside the conversation's update; PTB then arms its own timer. One timer is
    left on the JobQueue for the flow, not two (the orphan would fire the backstop later)."""
    from tests.telegram_bot.test_flow_conversation import running_job_queue

    registration = bot.conversation("registration")
    async with running_job_queue(bot) as job_queue:
        await reach_phone_step(bot, user)
        await bot.send(user.tap("nudge_why_reg_phone_or_location"))

        assert state(bot) == HELP_CAPTURE
        assert i18n.get(reason_reply_key("phone_or_location"), "uz") in [c.text for c in bot.telegram.shown]
        timers = [job for job in job_queue.jobs() if job.callback == registration._trigger_timeout]
        assert len(timers) == 1 and timers[0] is registration.timeout_jobs[(DEFAULT_CHAT_ID, DEFAULT_USER_ID)]
