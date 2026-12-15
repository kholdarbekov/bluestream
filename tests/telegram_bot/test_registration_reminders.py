"""Sign-up's reminders, then its quiet close (spec 2026-12-10 §3, D2; contract C-12 `REGISTRATION_SPEC`).

A customer who stops half-way through sign-up gets up to three reminders (3 h, 24 h, 48 h after their last answer,
by day only) and is then closed without a word. At the phone step a reminder is the "Only your phone number is left"
line with Need help and Stop (and the "What stopped you?" reasons on the second), then the share-contact prompt with
its keyboard. A pending SMS code has expired by then, so that step goes back to the phone; a pending link code goes
back to the link question. The language card is reminded in every language with a bare Stop and is never reported;
the web-link card is never reminded at all.

Every test drives the real `Application` (tests/telegram_bot/ptb_harness.py) and calls the sweep the bot's JobQueue
runs (`reminder_ladder.sweep(REGISTRATION_SPEC, ...)`) on a frozen clock. Only Telegram, the backend and the bot's SQL
are faked; the restart test runs on real Redis.
"""

import logging
from datetime import timedelta

import pytest

import nudge_copy
from flow_exit import PHONE_FLOW_KEYS
from handlers.conversation_states import WEB_LINK_CONFIRM
from handlers.profile import (
    LINK_ACCOUNT_CONFIRM,
    LINK_ACCOUNT_OTP,
    PENDING_LINK_NAME_KEY,
    PHONE,
    REGISTRATION_FLOW_KEYS,
    SELECT_LANGUAGE,
    WEB_LINK_PENDING_KEY,
    ProfileHandlers,
)
from keyboards import NudgeKeyboards
from registration_reminders import (
    REGISTRATION_ACTIVITY_KEY, REGISTRATION_SPEC, SILENT_STATES, send_registration_reminder,
)
from reminder_ladder import LADDER_REGISTRATION
from shared.settings import get_setting
from shared import business_config
from shared.business_config import ADDRESS_FORM_CLOSE_HOURS, ADDRESS_REMINDER_OFFSETS_HOURS
from shared.constants import NUDGE_REASON_CODES

from tests.telegram_bot import test_registration_journey_dispatcher as registration
from tests.telegram_bot.ladder_helpers import NOON, LadderBackend, frozen_ladder_clock, run_sweep, settle_background
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID
from tests.telegram_bot.test_flow_conversation import timer_record
from tests.telegram_bot.test_manual_address_entry_journey import let_the_dedup_window_lapse
from tests.telegram_bot.test_flows_survive_restart import (  # noqa: F401  (fixtures)
    initialize_production_bot,
    namespace,
    restart,
    store,
)
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    has_contact_button,
    make_bot,
)
from tests.telegram_bot.test_web_link_journey_dispatcher import TOKEN, link_bot  # noqa: F401  (fixture)
from tests.settings_overrides import push_settings

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

# The registration journey's copy, plus the reminder copy as sentinels: a mis-picked key is visible.
T = {
    **registration.TRANSLATIONS,
    "telegram.nudge.phone.progress": "PHONE-PROGRESS",
    "telegram.nudge.phone.body": "PHONE-BODY",
    "telegram.nudge.phone.resend_code": "PHONE-RESEND",
    "telegram.registration.phone_why": "PHONE-WHY",
    "telegram.nudge.welcome_coins": "COINS {coins}",
    "telegram.nudge.last.signup": "LAST-SIGNUP",
    "telegram.nudge.why.prompt": "WHY-PROMPT",
    "telegram.nudge.btn.need_help": "NEED-HELP",
    "telegram.nudge.btn.stop": "STOP",
    **{f"telegram.nudge.why.btn.{code}": f"BTN-{code}" for code in NUDGE_REASON_CODES},
    **{(lang, "telegram.nudge.language_line"): f"LINE-{lang.upper()}" for lang in ("uz", "ru", "en")},
}
COINS = 2000


@pytest.fixture(autouse=True)
def served_copy(monkeypatch):
    """The registration bot (`make_bot`) serves `T`."""
    monkeypatch.setattr(registration, "TRANSLATIONS", T)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    push_settings(monkeypatch, REMINDER_LADDER_REPORT_RETRY_DELAY_S=0)


@pytest.fixture
def clock(monkeypatch):
    return frozen_ladder_clock(monkeypatch, NOON)


@pytest.fixture
async def bot(served_copy, make_bot):  # noqa: F811
    return await make_bot()


@pytest.fixture
def user(bot):
    return bot.updates()


@pytest.fixture
def ladder(bot):
    return LadderBackend(bot, welcome_coins=COINS)


def user_data(bot):
    return bot.application.user_data.get(DEFAULT_USER_ID, {})


def reports(ladder):
    return [(b["action"], b["reason"]) for b in ladder.bodies if b["action"] != "may_send"]


def assist_callbacks(why: bool) -> list:
    return [c.callback_data for row in NudgeKeyboards.assist_rows("uz", "reg", why=why) for c in row]


def phone_line(touch: int, welcome_coins=COINS) -> str:
    return nudge_copy.with_why_prompt(
        nudge_copy.phone_step_text(
            "uz", welcome_coins=welcome_coins, last_touch=touch == len(ADDRESS_REMINDER_OFFSETS_HOURS),
        ),
        "uz", why=touch == 2,
    )


# ---------------------------------------------------------------------------
# The phone step: the schedule, end to end
# ---------------------------------------------------------------------------


async def test_phone_step_reminders_at_3_24_48_then_a_quiet_close(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=2, minutes=59)) == []
    for touch, hours in enumerate(ADDRESS_REMINDER_OFFSETS_HOURS, start=1):
        line, prompt = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours))
        await settle_background()
        assert line.text == phone_line(touch)
        assert line.callback_data() == assist_callbacks(why=touch == 2)
        assert prompt.text == T["telegram.registration.share_contact_prompt"] and has_contact_button(bot)
        assert registration.state(bot) == PHONE
        assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == touch

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert not set(REGISTRATION_FLOW_KEYS) & set(user_data(bot))
    assert timer_record(bot, "registration") is None
    assert reports(ladder) == [("sent", None), ("sent", None), ("sent", None), ("closed", "expired")]
    assert all(b["last_answer_at"] == NOON.isoformat() for b in ladder.bodies if b["action"] != "may_send")
    assert all(b["ladder"] == LADDER_REGISTRATION for b in ladder.bodies)


async def test_the_last_reminder_says_we_stop_and_the_second_asks_what_stopped_them(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    sent = []
    for hours in ADDRESS_REMINDER_OFFSETS_HOURS:
        line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours))
        sent.append(line)

    assert [T["telegram.nudge.why.prompt"] in line.text for line in sent] == [False, True, False]
    assert [T["telegram.nudge.last.signup"] in line.text for line in sent] == [False, False, True]
    assert [f"nudge_why_reg_{code}" for code in NUDGE_REASON_CODES] == sent[1].callback_data()[2:]


async def test_an_answer_restarts_the_series(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    clock.now = NOON + timedelta(hours=4)
    await bot.send(user.text("salom"))

    assert registration.state(bot) == PHONE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 0
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=6, minutes=50)) == []
    line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=7))
    assert line.text == phone_line(1)


# ---------------------------------------------------------------------------
# The other sign-up steps
# ---------------------------------------------------------------------------


async def test_the_language_step_reminder_is_trilingual_with_a_bare_stop_and_unreported(bot, user, clock, ladder):
    assert await registration.reach_language_step(bot, user) == SELECT_LANGUAGE

    (message,) = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))
    await settle_background()

    assert message.text == nudge_copy.language_step_text()
    assert sorted(message.text.split("\n")) == ["LINE-EN", "LINE-RU", "LINE-UZ"]
    assert message.callback_data() == [
        b.callback_data for row in NudgeKeyboards.language_with_stop().inline_keyboard for b in row
    ]
    assert message.callback_data()[-1] == "rem_stop" and "nudge_help_reg" not in message.callback_data()
    assert registration.state(bot) == SELECT_LANGUAGE
    assert ladder.bodies == []


async def test_the_otp_reminder_moves_back_to_phone_and_asks_for_the_number_again(bot, user, clock, ladder):
    await registration.reach_register_otp_step(bot, user)
    assert set(PHONE_FLOW_KEYS) & set(user_data(bot)), "the pending code the reminder must drop"

    line, prompt = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert registration.state(bot) == PHONE
    assert line.text == nudge_copy.with_why_prompt(
        nudge_copy.phone_step_text("uz", welcome_coins=COINS, last_touch=False, resend_code=True), "uz", why=False,
    )
    assert line.text.startswith(T["telegram.nudge.phone.progress"]) and T["telegram.nudge.phone.resend_code"] in line.text
    assert prompt.text == T["telegram.registration.share_contact_prompt"] and has_contact_button(bot)
    assert not set(PHONE_FLOW_KEYS) & set(user_data(bot))
    assert timer_record(bot, "registration")["deadline"] is not None
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 1, "the move must not restart the series"
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=6)) == []  # next at 24 h

    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))
    assert registration.state(bot) is None, "the share-contact keyboard of the reminder finishes sign-up"


async def test_the_link_otp_reminder_shows_the_link_question_again_and_link_yes_works(bot, user, clock, ladder):
    assert await registration.reach_link_otp_step(bot, user) == LINK_ACCOUNT_OTP
    assert user_data(bot)[PENDING_LINK_NAME_KEY] == "K***a"

    (message,) = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert registration.state(bot) == LINK_ACCOUNT_CONFIRM
    assert message.text == T["telegram.phone.already_registered_link_prompt"].format(masked_name="K***a")
    assert message.callback_data() == ["link_yes", "link_no", "nudge_help_reg", "rem_stop_reg"]
    let_the_dedup_window_lapse()

    await bot.send(user.tap("link_yes"))

    assert registration.state(bot) == LINK_ACCOUNT_OTP
    assert len(registration.posts(bot, registration.LINK_SEND_OTP)) == 2


async def test_the_link_question_reminder_ends_with_the_last_line_on_the_third(bot, user, clock, ladder):
    assert await registration.reach_link_confirm_step(bot, user) == LINK_ACCOUNT_CONFIRM
    sent = []
    for hours in ADDRESS_REMINDER_OFFSETS_HOURS:
        (message,) = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours))
        sent.append(message)

    question = T["telegram.phone.already_registered_link_prompt"].format(masked_name="K***a")
    assert sent[1].text == nudge_copy.with_why_prompt(question, "uz", why=True)
    assert sent[1].callback_data() == ["link_yes", "link_no", *assist_callbacks(why=True)]
    assert sent[2].text == f"{question}\n\n{T['telegram.nudge.last.signup']}"


async def test_link_no_drops_the_pending_link_name(bot, user, clock):
    await registration.reach_link_confirm_step(bot, user)

    await bot.send(user.tap("link_no"))

    assert registration.state(bot) == PHONE
    assert "pending_link_phone" not in user_data(bot) and PENDING_LINK_NAME_KEY not in user_data(bot)


async def test_a_link_question_with_no_pending_phone_goes_back_to_the_phone(bot, user, clock, ladder):
    await registration.reach_link_confirm_step(bot, user)
    user_data(bot).pop("pending_link_phone")

    line, prompt = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert registration.state(bot) == PHONE
    assert line.text == phone_line(1)
    assert prompt.text == T["telegram.registration.share_contact_prompt"] and has_contact_button(bot)


async def test_the_web_link_card_is_never_reminded(link_bot, clock):  # noqa: F811
    bot = await link_bot()
    user = bot.updates()
    ladder = LadderBackend(bot, welcome_coins=COINS)
    await bot.send(user.command(f"/start web_{TOKEN}"))
    assert registration.state(bot) == WEB_LINK_CONFIRM
    assert WEB_LINK_CONFIRM in SILENT_STATES

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3)) == []
    await settle_background()

    assert registration.state(bot) == WEB_LINK_CONFIRM
    assert ladder.bodies == []


async def test_the_web_link_card_is_closed_quietly_at_72_hours_and_its_pending_link_dropped(link_bot, clock):  # noqa: F811
    bot = await link_bot()
    user = bot.updates()
    ladder = LadderBackend(bot, welcome_coins=COINS)
    await bot.send(user.command(f"/start web_{TOKEN}"))
    assert WEB_LINK_PENDING_KEY in user_data(bot)

    for touch, hours in enumerate(ADDRESS_REMINDER_OFFSETS_HOURS, start=1):
        assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours)) == []
        assert registration.state(bot) == WEB_LINK_CONFIRM
        assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == touch
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert WEB_LINK_PENDING_KEY not in user_data(bot)
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert reports(ladder) == []


async def test_a_state_the_reminder_does_not_know_sends_nothing_and_says_so(bot, user, clock, ladder, caplog):
    await registration.reach_phone_step(bot, user)

    with caplog.at_level(logging.WARNING):
        sent = await send_registration_reminder(bot.application, 1, DEFAULT_USER_ID, "no-such-state", 1, COINS)

    assert sent is False
    assert "no reminder for state" in caplog.text
    assert ladder.bodies == []


# ---------------------------------------------------------------------------
# Switches, refusals, failures
# ---------------------------------------------------------------------------


async def test_mode_off_sends_nothing_but_still_closes_at_72_hours(bot, user, clock, ladder, monkeypatch):
    monkeypatch.setattr(business_config, "REGISTRATION_REMINDER_MODE", "off")
    await registration.reach_phone_step(bot, user)

    for hours in ADDRESS_REMINDER_OFFSETS_HOURS:
        assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours)) == []
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert reports(ladder) == [("closed", "expired")]


async def test_forbidden_closes_quietly_and_reports_blocked(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    bot.telegram.fail("sendMessage", "Forbidden: bot was blocked by the user", status=403)

    sent = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))
    await settle_background()

    assert [call.method for call in sent] == ["sendMessage"], "the prompt went after a refused reminder"
    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert not set(REGISTRATION_FLOW_KEYS) & set(user_data(bot))
    assert reports(ladder) == [("closed", "blocked")]


async def test_another_telegram_error_on_the_line_is_retried_at_the_next_sweep(bot, user, clock, ladder, caplog):
    caplog.set_level(logging.WARNING, logger="bot")
    await registration.reach_phone_step(bot, user)
    bot.telegram.fail("sendMessage", "Bad Gateway", status=502)

    await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert registration.state(bot) == PHONE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 0
    bot.telegram.clear_failures()
    line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3, minutes=10))
    assert line.text == phone_line(1)


async def test_a_failed_prompt_after_the_line_still_counts(bot, user, clock, ladder, caplog):
    caplog.set_level(logging.WARNING, logger="bot")
    await registration.reach_phone_step(bot, user)
    real = bot.telegram.do_request

    async def refuse_the_prompt(url, method, request_data=None, **kwargs):
        params = dict(request_data.parameters) if request_data is not None else {}
        if params.get("text") == T["telegram.registration.share_contact_prompt"]:
            bot.telegram.fail("sendMessage", "Bad Gateway", status=502)
            try:
                return await real(url, method, request_data, **kwargs)
            finally:
                bot.telegram.clear_failures()
        return await real(url, method, request_data, **kwargs)

    bot.telegram.do_request = refuse_the_prompt

    await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert registration.state(bot) == PHONE
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 1
    assert any(r.levelname == "WARNING" and "without its prompt" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("welcome_coins", [None, 0])
async def test_no_welcome_coins_no_line(bot, user, clock, welcome_coins):
    LadderBackend(bot, welcome_coins=welcome_coins)
    await registration.reach_phone_step(bot, user)

    line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert line.text == phone_line(1, welcome_coins=None)
    assert "COINS" not in line.text


async def test_the_welcome_coins_line_carries_the_backend_amount(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)

    line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))

    assert f"COINS {COINS}" in line.text.split("\n\n")


@pytest.mark.parametrize("reason", ["stopped", None])
async def test_may_send_no_keeps_sign_up_open_until_its_normal_close_then_reports_the_backends_reason(
    bot, user, clock, reason,
):
    """Owner decision 4 (2026-12-11), narrowed by owner decision 6: a "no" other than `blocked` (the Stop switch, or
    a "no" with no reason) sends nothing and keeps sign-up open (the customer can still share the phone); every
    remaining reminder is skipped without asking again, and the normal close reports `closed` with the backend's
    reason (`expired` when it gave none)."""
    ladder = LadderBackend(bot, send=False, reason=reason)
    await registration.reach_phone_step(bot, user)

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3)) == []
    await settle_background()
    assert registration.state(bot) == PHONE
    assert [(b["action"], b["reason"]) for b in ladder.bodies] == [("may_send", None)]
    record = user_data(bot)[REGISTRATION_ACTIVITY_KEY]
    assert (record["declined"], record["declined_reason"], record["reminders_sent"]) == (True, reason, 0)

    for hours in (*ADDRESS_REMINDER_OFFSETS_HOURS[1:], ADDRESS_FORM_CLOSE_HOURS - 1):
        assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours)) == [], f"+{hours} h"
        await settle_background()
        assert registration.state(bot) == PHONE, f"closed early at +{hours} h"
    assert [b["action"] for b in ladder.bodies] == ["may_send"], "may_send asked again, or a report before the close"

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert ladder.bodies[1:] == [{
        "telegram_id": str(DEFAULT_USER_ID), "action": "closed", "ladder": LADDER_REGISTRATION,
        "last_answer_at": NOON.isoformat(), "reason": reason or "expired",
    }]


async def test_may_send_blocked_closes_sign_up_at_once_and_reports_blocked(bot, user, clock):
    """Owner decision 6 (2026-12-11): a customer who blocked the bot cannot finish sign-up, so the backend's
    `blocked` closes it at the reminder's time, as before decision 4: nothing is sent, sign-up's keys and record are
    gone, and the one close reported is `closed` / `blocked`."""
    ladder = LadderBackend(bot, send=False, reason="blocked")
    await registration.reach_phone_step(bot, user)

    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert REGISTRATION_ACTIVITY_KEY not in user_data(bot)
    assert not set(REGISTRATION_FLOW_KEYS) & set(user_data(bot))
    assert timer_record(bot, "registration") is None
    closed = {
        "telegram_id": str(DEFAULT_USER_ID), "action": "closed", "ladder": LADDER_REGISTRATION,
        "last_answer_at": NOON.isoformat(), "reason": "blocked",
    }
    assert ladder.bodies == [
        {"telegram_id": str(DEFAULT_USER_ID), "action": "may_send", "ladder": LADDER_REGISTRATION,
         "last_answer_at": None, "reason": None},
        closed,
    ]

    for hours in (*ADDRESS_REMINDER_OFFSETS_HOURS[1:], ADDRESS_FORM_CLOSE_HOURS):
        assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours)) == [], f"+{hours} h"
    await settle_background()
    assert ladder.bodies[1:] == [closed], "asked or reported again"


async def test_mode_switched_off_after_a_may_send_no_still_reports_the_backends_reason(
    bot, user, clock, monkeypatch,
):
    ladder = LadderBackend(bot, send=False, reason="stopped")
    await registration.reach_phone_step(bot, user)
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3)) == []

    monkeypatch.setattr(business_config, "REGISTRATION_REMINDER_MODE", "off")
    assert await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
    await settle_background()

    assert registration.state(bot) is None
    assert reports(ladder) == [("closed", "stopped")]


async def test_a_may_send_no_survives_a_restart(make_bot, store, clock):  # noqa: F811
    """The sweep marks the declined record for saving: after a restart the bot neither asks again nor reminds, and
    the normal close still carries the backend's reason."""
    old = await make_bot(persistence=store())
    LadderBackend(old, send=False, reason="stopped")
    user = old.updates()
    await registration.reach_phone_step(old, user)
    await old.application.update_persistence()
    assert await run_sweep(old, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3)) == []
    await settle_background()

    new = await restart(old, lambda: make_bot(row=old.database.row, persistence=store()), user)
    ladder = LadderBackend(new, send=True)
    try:
        assert registration.state(new) == PHONE
        assert user_data(new)[REGISTRATION_ACTIVITY_KEY]["declined_reason"] == "stopped"
        assert await run_sweep(new, REGISTRATION_SPEC, clock, NOON + timedelta(hours=24)) == []
        assert await run_sweep(new, REGISTRATION_SPEC, clock, NOON + timedelta(hours=ADDRESS_FORM_CLOSE_HOURS)) == []
        await settle_background()
        assert registration.state(new) is None
        assert reports(ladder) == [("closed", "stopped")]
        assert [b["action"] for b in ladder.bodies] == ["closed"], "may_send asked again after the restart"
    finally:
        await new.application.shutdown()


async def test_a_backend_that_is_down_lets_the_reminder_go(bot, user, clock):
    LadderBackend(bot, down=True)
    await registration.reach_phone_step(bot, user)

    line, _ = await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))
    await settle_background()

    assert line.text == phone_line(1, welcome_coins=None)


# ---------------------------------------------------------------------------
# Across a restart; wiring
# ---------------------------------------------------------------------------


async def test_registration_reminder_counts_survive_restart(make_bot, store, clock):  # noqa: F811
    old = await make_bot(persistence=store())
    LadderBackend(old, welcome_coins=COINS)
    user = old.updates()
    await registration.reach_phone_step(old, user)
    # PTB's periodic save has run since the customer's last answer: what the sweep changes next is saved only if
    # the sweep says so.
    await old.application.update_persistence()
    assert await run_sweep(old, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))
    await settle_background()

    new = await restart(old, lambda: make_bot(row=old.database.row, persistence=store()), user)
    LadderBackend(new, welcome_coins=COINS)
    try:
        assert registration.state(new) == PHONE
        assert user_data(new)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 1
        assert await run_sweep(new, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3, minutes=10)) == [], (
            "reminder 1 was sent again after the restart"
        )
        line, _ = await run_sweep(new, REGISTRATION_SPEC, clock, NOON + timedelta(hours=24))
        assert line.text == phone_line(2)
        assert user_data(new)[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 2
        await settle_background()
    finally:
        await new.application.shutdown()


async def test_the_registration_spec_is_the_one_the_reports_use():
    assert REGISTRATION_SPEC.name == LADDER_REGISTRATION
    assert REGISTRATION_SPEC.activity_key == REGISTRATION_ACTIVITY_KEY
    assert REGISTRATION_SPEC.job_name == "registration_sweep"
    assert [REGISTRATION_SPEC.reported(s) for s in (SELECT_LANGUAGE, WEB_LINK_CONFIRM, PHONE)] == [False, False, True]
    assert PENDING_LINK_NAME_KEY in REGISTRATION_FLOW_KEYS


def test_link_question_is_the_link_prompt_with_yes_and_no(monkeypatch):
    from tests.telegram_bot.ptb_harness import _install_translations

    _install_translations(monkeypatch, T)

    text, rows = ProfileHandlers.link_question("uz", "K***a")

    assert text == T["telegram.phone.already_registered_link_prompt"].format(masked_name="K***a")
    assert [[(b.text, b.callback_data) for b in row] for row in rows] == [
        [(T["telegram.phone.link_yes_button"], "link_yes")], [(T["telegram.phone.link_no_button"], "link_no")],
    ]


async def test_production_bot_schedules_the_registration_sweep(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="bot")
    application = await initialize_production_bot(monkeypatch)

    (job,) = application.job_queue.get_jobs_by_name("registration_sweep")
    assert job.data is REGISTRATION_SPEC
    assert job.job.trigger.interval == timedelta(seconds=get_setting("REMINDER_LADDER_SWEEP_INTERVAL_SECONDS"))
    assert "Registration sweep registration_sweep scheduled: every 600 s, first run in 60 s" in [
        record.getMessage() for record in caplog.records
    ]
