"""The Continue button on a sign-up / address / cart reminder (spec 2026-12-10 §8, C-13 `nudge_go_<id>`).

One handler (`NudgeHandlers.continue_router`, group 0) for every reminder's primary button: it records the tap, asks
the backend for the customer's next unfinished step (`GET /api/v1/onboarding/next-step`) and opens that step's own
screen as a NEW message — the reminder is never edited. The step is the CALLER's, never the reminder's: a reminder
about a cart that has since been emptied lands on the address screen, and a nudge id the backend does not know still
routes by the caller's step (RF2).

Every update goes through the real PTB `Application` (`ptb_harness.build_bot_harness`); only Telegram, the backend
and the bot's own SQL are faked.
"""

import json

import pytest

from flow_conversation import FLOW_TIMERS_KEY
from handlers.profile import PHONE, ProfileHandlers
from i18n import i18n
from registration_reminders import REGISTRATION_ACTIVITY_KEY

from tests.telegram_bot.ptb_harness import DEFAULT_USER_ID, backend_failure
from tests.telegram_bot.test_checkout_journey_dispatcher import (  # noqa: F401  (fixtures)
    bot,
    fill_cart,
    shop,
    user,
)
from tests.telegram_bot.test_flows_survive_restart import namespace, restart, store  # noqa: F401  (fixtures)
from tests.telegram_bot.test_registration_journey_dispatcher import (  # noqa: F401  (fixtures)
    CHECK_PHONE,
    MY_PHONE_AS_TELEGRAM_SENDS_IT,
    has_contact_button,
    make_bot,
    posts,
    toasts,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NEXT_STEP, NUDGE_TAPS = "/api/v1/onboarding/next-step", "/api/v1/onboarding/nudge-taps"


def phone_less_row():
    """A customer whose sign-up stopped at the phone step: the row exists, the phone does not."""
    return {
        "id": 4242,
        "telegram_id": str(DEFAULT_USER_ID),
        "first_name": "Kamola",
        "phone": None,
        "preferred_language": "uz",
        "role": "customer",
        "status": "active",
        "bot_state": "{}",
        "user_type": "individual",
    }


def next_step_is(bot, step, remaining=()):
    bot.backend.route("GET", NEXT_STEP, lambda _c: {"data": {"step": step, "remaining": list(remaining)}})


def taps(bot):
    return [{k: v for k, v in c.data.items() if v is not None} for c in posts(bot, NUDGE_TAPS)]


async def test_continue_at_the_phone_step_puts_signup_at_phone(make_bot):
    bot = await make_bot(row=phone_less_row()); user = bot.updates(); next_step_is(bot, "phone", ["phone", "address", "order"])
    await bot.send(user.tap("nudge_go_11"))
    assert taps(bot) == [{"action": "continued", "nudge_id": 11}]
    assert bot.conversation_state("registration") == PHONE
    assert has_contact_button(bot)
    assert bot.telegram.last_shown().text == ProfileHandlers.phone_prompt("uz")[0]
    data = bot.application.user_data[DEFAULT_USER_ID]
    assert "registration" in data[FLOW_TIMERS_KEY]                       # set_flow_state wrote the timer record
    assert data[REGISTRATION_ACTIVITY_KEY]["reminders_sent"] == 0         # fresh ladder record
    await bot.send(user.contact(MY_PHONE_AS_TELEGRAM_SENDS_IT))
    assert len(posts(bot, CHECK_PHONE)) == 1                              # the share lands in the conversation


async def test_continue_on_a_registration_closed_notice_reopens_signup_at_phone(make_bot):
    # R-REG-closed: registration closed quietly (no open flow, no timer record), then the backend notice arrived
    bot = await make_bot(row=phone_less_row()); user = bot.updates(); next_step_is(bot, "phone", ["phone", "address", "order"])
    assert bot.conversation_state("registration") is None
    assert "registration" not in bot.application.user_data[DEFAULT_USER_ID].get(FLOW_TIMERS_KEY, {})
    tap = user.tap("nudge_go_11")                                      # Continue sign-up on a nudge_registration_closed notice
    await bot.send(tap)                                                # no ValueError: set_flow_state got update=update
    assert bot.conversation_state("registration") == PHONE
    assert bot.application.user_data[DEFAULT_USER_ID][FLOW_TIMERS_KEY]["registration"]["update"] == json.loads(tap.to_json())
    assert has_contact_button(bot)


async def test_continue_at_the_address_step_shows_the_add_address_screen(bot, user):
    next_step_is(bot, "address", ["address", "order"])
    await bot.send(user.tap("nudge_go_12"))
    last = bot.telegram.last_shown()
    assert last.method == "sendMessage"                                    # the reminder is never edited
    assert "add_new_address" in last.callback_data()
    await bot.send(user.tap("add_new_address"))
    assert bot.conversation_state("address_conversation") is not None     # one more tap, the form's own entry


async def test_continue_at_checkout_shows_the_cart(bot, shop, user):
    await fill_cart(bot, user); next_step_is(bot, "checkout", ["payment", "confirm"])
    await bot.send(user.tap("nudge_go_13"))
    assert "cart_checkout" in bot.telegram.last_shown().callback_data()


async def test_continue_with_nothing_left_says_all_set_with_the_menu(bot, user):
    next_step_is(bot, None)
    await bot.send(user.tap("nudge_go_13"))
    assert bot.telegram.last_shown().text == i18n.get("telegram.nudge.all_set", "uz")
    assert bot.telegram.last_shown().reply_markup.get("keyboard")         # the bottom menu


async def test_a_stale_cart_reminder_lands_on_the_address_screen(bot, user):
    next_step_is(bot, "address", ["address", "order"])          # the cart was emptied since the reminder
    await bot.send(user.tap("nudge_go_13"))
    assert "add_new_address" in bot.telegram.last_shown().callback_data()


@pytest.mark.parametrize("tap_answer", [{"data": {"recorded": True, "nudge_id": None, "next_due_at": None}},
                                        backend_failure("NOT_FOUND", 404), backend_failure("boom", 500)])
async def test_continue_with_foreign_nudge_id_routes_by_callers_step(bot, shop, user, tap_answer):  # RF2
    await fill_cart(bot, user); next_step_is(bot, "checkout", ["payment", "confirm"])
    bot.backend.route("POST", NUDGE_TAPS, lambda _c: tap_answer)
    await bot.send(user.tap("nudge_go_999"))
    assert taps(bot) == [{"action": "continued", "nudge_id": 999}]
    assert "cart_checkout" in bot.telegram.last_shown().callback_data()
    assert not set(bot.telegram.texts()) & bot.error_texts


async def test_continue_when_next_step_fails_shows_the_generic_error_and_keeps_the_buttons(bot, user):  # RF5
    bot.backend.route("GET", NEXT_STEP, lambda _c: backend_failure("boom", 500))
    await bot.send(user.tap("nudge_go_13"))
    assert toasts(bot)[-1] == i18n.get("telegram.error.generic", "uz")
    assert not bot.telegram.of("editMessageReplyMarkup", "editMessageText")


async def test_continue_that_raises_before_the_ack_still_answers_the_tap(bot, user):
    def explode(_call):
        raise RuntimeError("backend client blew up")

    bot.backend.route("GET", NEXT_STEP, explode)
    await bot.send(user.tap("nudge_go_13"))
    assert len(toasts(bot)) == 1                                          # the spinner is stopped
    assert bot.telegram.texts()[-1] in bot.error_texts                    # and the customer is told


async def test_signup_put_at_phone_by_continue_survives_a_restart(make_bot, store):   # needs REDIS_URL
    old = await make_bot(row=phone_less_row(), persistence=store()); user = old.updates(); next_step_is(old, "phone")
    await old.send(user.tap("nudge_go_11"))
    new = await restart(old, lambda: make_bot(row=old.database.row, persistence=store()), user)
    assert new.conversation_state("registration") == PHONE
    assert "registration" in new.application.user_data[DEFAULT_USER_ID][FLOW_TIMERS_KEY]
