"""An error reply the customer can actually see (Q10, the customer bot's error door).

Telegram shows only the FIRST answer to a tap. Most handlers answer bare on entry to stop the spinner, so an
error sent later as a second answer reached nobody: the spinner stopped and the customer read nothing. A refused
first answer ("query is too old", routine after every redeploy) spends the tap the same way, and an answer longer
than 200 characters is refused outright.

`handlers.base.reply_error` is the one door every error reply goes through. A tap whose popup slot is still free,
and whose text fits, gets the toast. Anything else gets a quiet ack (when the tap is still unanswered) and the text
as a plain chat message: no parse mode, no keyboard, so backend text with markup characters arrives verbatim. It
never raises.

Every test drives the real customer bot through the PTB dispatcher harness; only Telegram and the backend are fake.
"""

from __future__ import annotations

import json
import logging

import pytest
from telegram import Update
from telegram.ext import CallbackContext

import bot as bot_module  # noqa: F401

# Bare bot-module names: already in sys.modules after `import bot`.
import utils as utils_module
from handlers.base import ack_tap, reply_error
from menu_keyboard import MENU_KEYBOARD_STATE_KEY, wanted_menu_labels

from tests.bot_dispatcher_harness import delivered, reject
from tests.telegram_bot.ptb_harness import ERROR_TEXT_KEYS, backend_failure, build_bot_harness
from tests.telegram_bot.test_checkout_journey_dispatcher import BOTTLE_19L, Shop
from tests.telegram_bot.test_quantity_screen_journeys import TRANSLATIONS, open_product, pick, uz

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

QUERY_TOO_OLD = "Bad Request: query is too old and response timeout expired or query id is invalid"
BALANCES = "/api/v1/orders/bottles/my-balances"
LOAD_ERROR = "❌ " + uz("telegram.bottles.load_error")


async def _always_allowed(*_args, **_kwargs):
    return True


@pytest.fixture
async def bot(monkeypatch):
    harness = await build_bot_harness(monkeypatch, translations=TRANSLATIONS)
    monkeypatch.setattr(utils_module.rate_limiter, "allow_request", _always_allowed)
    harness.database.user["bot_state"] = json.dumps({
        MENU_KEYBOARD_STATE_KEY: {
            "labels": wanted_menu_labels("uz", True), "language": "uz", "loyalty": True,
        },
    })
    return harness


@pytest.fixture
def shop(bot, monkeypatch):
    return Shop(bot.backend, monkeypatch)


@pytest.fixture
def user(bot):
    return bot.updates()


def balances_fail(bot):
    bot.backend.route("GET", BALANCES, lambda _c: backend_failure("upstream exploded", status_code=500))


def answer_texts(bot) -> list:
    return [call.params.get("text") for call in bot.telegram.of("answerCallbackQuery")]


async def answered_tap(bot, user, callback_data="my_bottles") -> Update:
    """A tap the bot has already answered, through the harness bot (so the answered-tap record holds it)."""
    update = user.tap(callback_data)
    await update.callback_query.answer()
    return update


async def test_an_expired_early_ack_still_delivers_the_error_as_a_message(bot, user):
    reject(bot, "answerCallbackQuery", QUERY_TOO_OLD)
    balances_fail(bot)

    await bot.send(user.tap("my_bottles"))

    assert answer_texts(bot) == [None], "one bare ack, and no text spent on a tap Telegram already refused"
    assert [(c.method, c.text) for c in bot.telegram.delivered] == [("sendMessage", LOAD_ERROR)]
    assert bot.telegram.late_text_answers == []


async def test_an_auth_failure_after_an_expired_ack_shows_one_text(bot, user, monkeypatch, caplog):
    reject(bot, "answerCallbackQuery", QUERY_TOO_OLD)

    async def _no_cached_token(*_args, **_kwargs):
        return None

    monkeypatch.setattr(bot.application.bot_data["token_manager"], "get_valid_token", _no_cached_token)
    bot.backend.route(
        "POST", "/api/v1/auth/telegram-login", lambda _c: backend_failure("Unauthorized", status_code=401),
    )

    with caplog.at_level(logging.INFO):
        await bot.send(user.tap("my_bottles"))

    assert [(c.method, c.text) for c in bot.telegram.delivered] == [
        ("editMessageText", uz("telegram.error.auth_failed")),
    ]
    assert uz("telegram.error_occurred") not in bot.telegram.seen_texts
    assert not [r for r in caplog.records if "Bot handler error in show_bottle_balance" in r.getMessage()]
    assert bot.telegram.late_text_answers == []


async def test_an_unanswered_tap_still_toasts(bot, shop, user):
    shop.cart[BOTTLE_19L] = 10
    await open_product(bot, user)
    bot.backend.route("GET", "/api/v1/cart", lambda _call: backend_failure("HTTP 502", status_code=502))
    bot.telegram.reset()

    await bot.send(user.tap(f"qty_inc_{BOTTLE_19L}_10"))

    assert [c.params.get("text") for c in bot.telegram.visible_answers] == ["❌ HTTP 502"]
    assert bot.telegram.of("sendMessage") == []
    assert bot.telegram.late_text_answers == []


@pytest.mark.parametrize(
    "filler, answers, messages",
    [
        # "❌ " + 198 characters = 200, Telegram's limit for a callback answer: the toast.
        ("x" * 198, ["❌ " + "x" * 198], []),
        # 201: Telegram would refuse it as an answer, so a quiet ack and the text in the chat.
        ("x" * 199, [None], [("sendMessage", "❌ " + "x" * 199)]),
    ],
    ids=["200-toasts", "201-becomes-a-message"],
)
async def test_an_error_of_200_characters_toasts_and_201_becomes_a_message(
    bot, shop, user, filler, answers, messages,
):
    shop.cart[BOTTLE_19L] = 10
    await open_product(bot, user)
    bot.backend.route(
        "PUT", f"/api/v1/cart/items/{BOTTLE_19L}", lambda _call: backend_failure(filler, status_code=400),
    )
    preset = pick(bot, f"qty_set_{BOTTLE_19L}_", "_15")
    bot.telegram.reset()

    # `quantity_handler` acks only after the write, so the tap is still unanswered when the error arrives.
    await bot.send(user.tap(preset))

    assert [c.params.get("text") for c in bot.telegram.visible_answers] == answers
    assert [(c.method, c.text) for c in bot.telegram.delivered] == messages
    assert shop.cart == {BOTTLE_19L: 10}
    assert bot.telegram.late_text_answers == []


async def test_an_error_with_markup_reaches_the_chat_verbatim(bot, user):
    text = "<b>Ombor</b> & *_yo'q_*"
    update = await answered_tap(bot, user)

    await reply_error(update, text)

    (message,) = bot.telegram.of("sendMessage")
    assert message.text == text
    assert "parse_mode" not in message.params
    assert "reply_markup" not in message.params
    assert len(bot.telegram.of("answerCallbackQuery")) == 1, "no second answer to a tap already answered"
    assert bot.telegram.seen_texts == [text]
    assert bot.telegram.late_text_answers == []


async def test_the_global_error_handler_delivers_after_an_answer(bot, user):
    update = await answered_tap(bot, user)
    context = CallbackContext.from_error(update, RuntimeError("boom"), bot.application)

    await utils_module.error_handler(update, context)

    assert [(c.method, c.text) for c in bot.telegram.delivered] == [
        ("sendMessage", uz("telegram.error_occurred")),
    ]
    assert len(bot.telegram.of("answerCallbackQuery")) == 1
    assert bot.telegram.late_text_answers == []


async def test_a_blocked_customer_gets_nothing_and_the_handler_does_not_raise(bot, user, caplog):
    balances_fail(bot)
    blocked = reject(bot, "sendMessage", "Forbidden: bot was blocked by the user", status=403)

    with caplog.at_level(logging.WARNING):
        await bot.send(user.tap("my_bottles"))

    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "error reply" in errors[0], errors
    assert [params["text"] for params in blocked.rejected] == [LOAD_ERROR], "one attempt, and no second text"
    assert delivered(bot, blocked) == []
    assert answer_texts(bot) == [None]
    assert bot.telegram.late_text_answers == []

    # An update with no chat (a tap on an inline-mode message): nowhere to send the text.
    caplog.clear()
    bot.telegram.reset()
    payload = user.tap("my_bottles").to_dict()
    del payload["callback_query"]["message"]
    payload["callback_query"]["inline_message_id"] = "inline-1"
    chatless = Update.de_json(payload, bot.application.bot)
    await chatless.callback_query.answer()
    assert chatless.effective_chat is None

    with caplog.at_level(logging.WARNING):
        await reply_error(chatless, LOAD_ERROR)

    assert [r.levelname for r in caplog.records if "error reply" in r.getMessage()] == ["WARNING"]
    assert bot.telegram.of("sendMessage") == []
    assert len(bot.telegram.of("answerCallbackQuery")) == 1
    assert bot.telegram.late_text_answers == []


@pytest.mark.parametrize(
    "callback_data, screen_key",
    [("menu_language", "telegram.language.select_prompt"), ("menu_support", "telegram.support.menu_intro")],
    ids=["menu_language", "menu_support"],
)
async def test_an_expired_ack_on_a_good_screen_shows_no_error(bot, user, callback_data, screen_key):
    """The screen is drawn first and the ack after it: Telegram refusing that ack costs nothing."""
    # Production registers the global error handler (`WaterBusinessBot.run`); the harness builds handlers only. A
    # refusal escaping a handler with no `except` of its own (Help) reaches the customer through it.
    bot.application.add_error_handler(utils_module.error_handler)
    reject(bot, "answerCallbackQuery", QUERY_TOO_OLD)

    await bot.send(user.tap(callback_data))

    (screen,) = bot.telegram.delivered
    assert screen.method == "editMessageText"
    assert uz(screen_key) in screen.text
    assert uz("telegram.error_occurred") not in bot.telegram.attempted_texts
    assert bot.telegram.late_text_answers == []


async def test_a_stale_product_button_after_an_early_ack_says_why_in_the_chat(bot, shop, user):
    update = await answered_tap(bot, user, f"qty_set_{BOTTLE_19L}_x")

    await bot.send(update)

    assert [(c.method, c.text) for c in bot.telegram.delivered] == [
        ("sendMessage", uz("telegram.products.invalid_action")),
    ]
    assert len(bot.telegram.of("answerCallbackQuery")) == 1, "no second answer to a tap already answered"
    assert bot.telegram.late_text_answers == []
    assert shop.cart == {}


async def test_text_for_a_tap_already_answered_is_logged_where_it_was_sent(bot, user, caplog):
    """`ack_tap` still sends it (Telegram accepts and drops it), and says so, so the call site can be found."""
    update = await answered_tap(bot, user)

    with caplog.at_level(logging.WARNING, logger="handlers.base"):
        assert await ack_tap(update.callback_query, "Saved") is True

    warnings = [r for r in caplog.records if r.name == "handlers.base" and r.levelno == logging.WARNING]
    assert [r.getMessage() for r in warnings] == [
        f"A text answer to tap {update.callback_query.id}, which is already answered, will not be shown",
    ]
    assert [c.params.get("text") for c in bot.telegram.late_text_answers] == ["Saved"]


async def test_building_the_harness_logs_no_placeholder_warning_for_its_error_texts(monkeypatch, caplog):
    """`harness.error_texts` skips the copy filled with the backend's error, rather than render it unfilled."""
    caplog.set_level(logging.WARNING, logger="shared.i18n_rendering")

    await build_bot_harness(monkeypatch, translations=TRANSLATIONS)

    warned = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING and any(f"'{key}'" in r.getMessage() for key in ERROR_TEXT_KEYS)
    ]
    assert warned == []
