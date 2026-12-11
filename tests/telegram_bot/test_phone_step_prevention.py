"""Phone-step prevention at sign-up (spec 2026-12-10; contract C-12).

The sign-up share-contact keyboard stays up (persistent, with a placeholder), the first prompt says why we ask, a typed
non-number gets a help line with Need help instead of a bare refusal, and Profile -> Phone keeps its one-time keyboard
with Cancel. Driven through the real `Application` (tests/telegram_bot/ptb_harness.py); only Telegram, the backend and
the bot's SQL are faked.
"""

from datetime import timedelta

import pytest

from handlers.profile import PHONE
from keyboards import ProfileKeyboards
from registration_reminders import REGISTRATION_SPEC

from tests.telegram_bot import test_registration_journey_dispatcher as registration
from tests.telegram_bot.ladder_helpers import NOON, LadderBackend, frozen_ladder_clock, run_sweep
from tests.telegram_bot.ptb_harness import backend_failure
from tests.telegram_bot.test_registration_journey_dispatcher import make_bot  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

T = {
    **registration.TRANSLATIONS,
    "telegram.registration.phone_why": "PHONE-WHY",
    "telegram.registration.phone_invalid_help": "PHONE-INVALID-HELP",
    "telegram.registration.phone_placeholder": "PHONE-PLACEHOLDER",
    "telegram.nudge.btn.need_help": "NEED-HELP",
    "telegram.nudge.phone.progress": "PHONE-PROGRESS",
    "telegram.nudge.phone.body": "PHONE-BODY",
    "telegram.nudge.phone.resend_code": "PHONE-RESEND",
    "telegram.nudge.welcome_coins": "COINS {coins}",
    "telegram.nudge.last.signup": "LAST-SIGNUP",
    "telegram.nudge.btn.stop": "STOP",
}


@pytest.fixture(autouse=True)
def served_copy(monkeypatch):
    monkeypatch.setattr(registration, "TRANSLATIONS", T)


@pytest.fixture
async def bot(served_copy, make_bot):  # noqa: F811
    return await make_bot()


@pytest.fixture
def user(bot):
    return bot.updates()


def contact_keyboard(bot):
    """The last shown reply_markup dict that carries the share-contact button."""
    for call in reversed(bot.telegram.shown):
        markup = call.reply_markup or {}
        if any(isinstance(b, dict) and b.get("request_contact") for row in markup.get("keyboard", []) for b in row):
            return markup
    raise AssertionError("no share-contact keyboard was shown")


async def test_the_sign_up_contact_keyboard_is_persistent_with_a_placeholder(bot, user):
    await registration.reach_phone_step(bot, user)
    markup = contact_keyboard(bot)
    assert markup["is_persistent"] is True and not markup.get("one_time_keyboard")
    assert markup["input_field_placeholder"] == T["telegram.registration.phone_placeholder"]


async def test_the_phone_prompt_says_why_we_ask(bot, user):
    await registration.reach_phone_step(bot, user)
    assert T["telegram.registration.phone_why"] in registration.texts(bot)[-1]
    assert registration.texts(bot)[-1].startswith("uz|Telefon raqamingizni yuboring")


async def test_a_phoneless_start_keeps_the_persistent_keyboard_and_the_why_line(bot, user, make_bot):  # noqa: F811
    await bot.send(user.command("/start"))
    await bot.send(user.tap("set_language_uz"))
    bot.telegram.reset()
    await bot.send(user.command("/start"))  # still phoneless: resumes phone collection
    assert contact_keyboard(bot)["is_persistent"] is True
    assert T["telegram.registration.phone_why"] in registration.texts(bot)[-1]


async def test_a_taken_number_keeps_the_persistent_keyboard(bot, user):
    await registration.reach_phone_step(bot, user)
    registration.phone_belongs_to(bot, can_link=False)
    bot.telegram.reset()
    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))
    assert contact_keyboard(bot)["is_persistent"] is True
    assert registration.state(bot) == PHONE


async def test_the_sign_up_typed_number_refusal_is_persistent_and_the_profile_one_is_not(bot, user, monkeypatch):
    bot.backend.route("POST", registration.SEND_OTP, lambda _c: backend_failure("taken", status_code=409))
    await registration.reach_phone_step(bot, user)
    bot.telegram.reset()
    await bot.send(user.text(registration.MY_PHONE_E164))
    markup = contact_keyboard(bot)
    assert markup["is_persistent"] is True
    assert len(markup["keyboard"]) == 1, "sign-up has no Cancel row"

    from tests.telegram_bot import test_change_phone_journey_dispatcher as change_phone

    profile_bot = await change_phone.build_change_phone_bot(monkeypatch)
    profile_bot.backend.route("POST", change_phone.SEND_OTP, lambda _c: backend_failure("taken", status_code=409))
    profile_user = profile_bot.updates()
    await change_phone.reach_typed_phone_step(profile_bot, profile_user)
    await profile_bot.send(profile_user.text(change_phone.NEW_PHONE_E164))
    profile_markup = contact_keyboard(profile_bot)
    assert "is_persistent" not in profile_markup
    assert profile_markup["keyboard"][-1] == [{"text": "Cancel"}]


async def test_a_typed_invalid_number_gets_help_with_need_help(bot, user):
    await registration.reach_phone_step(bot, user)
    bot.telegram.reset()
    await bot.send(user.text("salom"))
    help_message, prompt = [c for c in bot.telegram.shown if c.text]
    assert help_message.text == T["telegram.registration.phone_invalid_help"]
    assert help_message.callback_data() == ["nudge_help_reg"]
    assert prompt.text == T["telegram.phone.share_phone_using_button"]
    assert contact_keyboard(bot)["is_persistent"] is True
    assert registration.posts(bot, registration.CHECK_PHONE) == [] and registration.state(bot) == PHONE


async def test_a_late_code_after_the_otp_reminder_gets_the_phone_help(bot, user, monkeypatch):
    clock = frozen_ladder_clock(monkeypatch, NOON)
    LadderBackend(bot, welcome_coins=2000)
    await registration.reach_register_otp_step(bot, user)
    await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=3))  # back at PHONE
    bot.telegram.reset()
    await bot.send(user.text("123456"))
    assert T["telegram.registration.phone_invalid_help"] in registration.texts(bot)
    assert registration.posts(bot, registration.VERIFY_PHONE) == []
    assert registration.posts(bot, registration.SUPPORT_MESSAGES) == []


def test_a_non_persistent_phone_request_is_exactly_todays_markup():
    markup = ProfileKeyboards.phone_request("uz")
    assert markup.one_time_keyboard is True and not markup.is_persistent
