"""A contact shared after sign-up closed (spec F7): the full checks run, never the orphan name prompt.

The share-contact reply keyboard lives on the customer's phone long after the 72 h quiet close ended the registration
conversation. A tap on it reaches the group-0 fallback (`_handle_contact`), which now finishes sign-up through the same
body the conversation's own contact step runs (`ProfileHandlers.accept_signup_contact`).

Sign-up is closed through the real ladder; every update goes through `Application.process_update`.
"""

from datetime import timedelta

import pytest

from handlers.profile import LINK_ACCOUNT_CONFIRM, LINK_ACCOUNT_OTP, PHONE, PHONE_VERIFY_NAME, ProfileHandlers
from registration_reminders import REGISTRATION_ACTIVITY_KEY, REGISTRATION_SPEC
from reminder_ladder import fresh_activity
from shared.business_config import ADDRESS_FORM_CLOSE_HOURS, ADDRESS_REMINDER_OFFSETS_HOURS

from tests.telegram_bot import test_registration_journey_dispatcher as registration
from tests.telegram_bot.ladder_helpers import NOON, LadderBackend, frozen_ladder_clock, run_sweep, settle_background
from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID
from tests.telegram_bot.test_flow_conversation import timer_record
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    CHECK_PHONE,
    LINK_SEND_OTP,
    make_bot,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def clock(monkeypatch):
    return frozen_ladder_clock(monkeypatch, NOON)


@pytest.fixture
async def bot(make_bot):  # noqa: F811
    return await make_bot()


@pytest.fixture
def user(bot):
    return bot.updates()


@pytest.fixture
def ladder(bot):
    return LadderBackend(bot, welcome_coins=None)


def user_data(bot):
    return bot.application.user_data.get(DEFAULT_USER_ID, {})


async def close_by_the_ladder(bot, clock):
    """Run the registration sweep at 3, 24, 48 and 72 h: the last one is the quiet close."""
    for hours in (*ADDRESS_REMINDER_OFFSETS_HOURS, ADDRESS_FORM_CLOSE_HOURS):
        await run_sweep(bot, REGISTRATION_SPEC, clock, NOON + timedelta(hours=hours))
        await settle_background()
    assert registration.state(bot) is None
    assert timer_record(bot, "registration") is None


async def test_a_contact_after_the_quiet_close_finishes_sign_up_through_the_full_checks(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    await close_by_the_ladder(bot, clock)
    bot.telegram.reset()

    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))

    assert registration.payloads(bot, CHECK_PHONE) == [
        {"telegram_id": DEFAULT_USER_ID, "phone": registration.MY_PHONE_E164}
    ]
    assert any("phone_verified_at" in q for q in bot.database.executed)
    assert "uz|Ro'yxatdan o'tdingiz" in registration.texts(bot)
    assert not any("enter_name" in t.lower() for t in registration.texts(bot))
    assert registration.state(bot) is None


async def test_a_contact_after_close_for_a_web_account_gets_a_working_link_question(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    await close_by_the_ladder(bot, clock)
    registration.phone_belongs_to(bot)

    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))

    assert registration.state(bot) == LINK_ACCOUNT_CONFIRM
    assert timer_record(bot, "registration")["deadline"] is not None
    assert user_data(bot)[REGISTRATION_ACTIVITY_KEY] == fresh_activity(clock.now)

    await bot.send(user.tap("link_yes"))

    assert registration.posts(bot, LINK_SEND_OTP)
    assert registration.state(bot) == LINK_ACCOUNT_OTP


async def test_a_taken_number_after_close_puts_sign_up_back_at_the_phone_step(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    await close_by_the_ladder(bot, clock)
    registration.phone_belongs_to(bot, can_link=False)
    bot.telegram.reset()

    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))

    assert registration.last_text(bot) == registration.TRANSLATIONS["telegram.phone.already_linked_other_account"]
    assert registration.has_contact_button(bot)
    assert registration.state(bot) == PHONE
    assert registration.posts(bot, LINK_SEND_OTP) == []


async def test_a_contact_with_no_account_row_points_to_start(bot, user, clock, ladder):
    await registration.reach_phone_step(bot, user)
    await close_by_the_ladder(bot, clock)
    bot.database.row = None
    bot.telegram.reset()

    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))

    assert registration.last_text(bot).startswith("uz|Ro'yxatdan o'tish vaqti tugadi")
    assert registration.posts(bot, CHECK_PHONE) == []
    assert registration.state(bot) is None


async def test_a_contact_during_profile_add_phone_still_reaches_phone_verification(bot, user):
    await registration.reach_phone_step(bot, user)
    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))
    bot.database.row["phone"] = None
    checks_before = len(registration.posts(bot, CHECK_PHONE))
    bot.telegram.reset()

    await bot.send(user.tap("add_phone_number"))
    await bot.send(user.contact(registration.MY_PHONE_AS_TELEGRAM_SENDS_IT))

    assert bot.conversation_state("phone_verification") == PHONE_VERIFY_NAME
    assert registration.state(bot) is None
    assert len(registration.posts(bot, CHECK_PHONE)) == checks_before
    share_keyboards = [
        call.reply_markup
        for call in bot.telegram.calls
        if call.method == "sendMessage" and "request_contact" in str(call.reply_markup)
    ]
    assert share_keyboards and not any(markup.get("is_persistent") for markup in share_keyboards)


def test_the_orphan_name_prompt_is_gone():
    assert not hasattr(ProfileHandlers, "continue_registration")
    assert hasattr(ProfileHandlers, "accept_signup_contact")
