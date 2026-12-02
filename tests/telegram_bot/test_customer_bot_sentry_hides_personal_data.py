"""The customer bot's Sentry events carry no personal data (spec 2026-11-23 §4.5, Q9), by the one rule the backend
and the staff bot apply (`shared.secret_scrub.scrub_event`): a handler's address, pin and phone are hidden, its
Telegram ids stay readable (owner answer Q9-a), and the global error handler sends the customer's id only and the
typed text's length, never the text.

The function bot.py hands `sentry_sdk.init(before_send=...)` is found by the name the init passes and driven with
events the real SDK builds. Nothing is sent (tests/sentry_event_capture.py).
"""

import ast
import json
from pathlib import Path

import pytest
import sentry_sdk
from telegram.ext import MessageHandler, filters

import bot as bot_module

# Bare bot-module names: already in sys.modules after `import bot`.
import utils as utils_module
from tests.sentry_event_capture import events_after, reported, vars_of
from tests.telegram_bot.ptb_harness import build_bot_harness

REDACTED = "[REDACTED]"
REPO = Path(__file__).resolve().parents[2]
TYPED = "Chilonzor 9-kvartal, 12-uy"


def _sentry_init():
    tree = ast.parse((REPO / "telegram_bot" / "bot.py").read_text(encoding="utf-8"))
    [init] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "init"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "sentry_sdk"
    ]
    return tree, init


def _customer_bot_before_send():
    """The function telegram_bot/bot.py passes to `sentry_sdk.init(before_send=...)`, as the module holds it."""
    _tree, init = _sentry_init()
    [hook] = [keyword.value for keyword in init.keywords if keyword.arg == "before_send"]
    return getattr(bot_module, hook.id)


def test_the_customer_bot_hands_sentry_the_shared_scrub_event():
    """The one rule, imported at module level before the init (a later import would raise only where SENTRY_DSN is
    set): no private copy of it in the bot."""
    tree, init = _sentry_init()
    before_send = {keyword.arg: keyword.value for keyword in init.keywords}.get("before_send")
    assert isinstance(before_send, ast.Name) and before_send.id == "scrub_event"
    imports = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and node.module == "shared.secret_scrub"
        and any(alias.name == "scrub_event" and alias.asname is None for alias in node.names)
    ]
    assert imports and imports[0].lineno < init.lineno
    assert not (REPO / "telegram_bot" / "sentry_scrub.py").exists()


def _a_handler_that_fails(full_address, latitude, customer_phone, telegram_id):
    order_number = "TG_000095_26"  # noqa: F841 - Sentry reports the frame's locals
    raise RuntimeError(f"The backend answered 500 for order {order_number}")


def test_a_handlers_address_pin_and_phone_are_hidden_and_its_telegram_id_stays():
    def act():
        try:
            _a_handler_that_fails(
                full_address=TYPED, latitude=41.3271, customer_phone="+998901112233", telegram_id=700100200
            )
        except Exception:
            sentry_sdk.capture_exception()

    [event] = events_after(_customer_bot_before_send(), act)

    shown = vars_of(event, "_a_handler_that_fails")
    assert shown["full_address"] == shown["latitude"] == shown["customer_phone"] == REDACTED
    assert shown["telegram_id"] == "700100200"
    assert shown["order_number"] == "'TG_000095_26'"
    reported_text = json.dumps(event)
    assert TYPED not in reported_text and "+998901112233" not in reported_text and "41.3271" not in reported_text


@pytest.fixture
async def bot(monkeypatch):
    harness = await build_bot_harness(monkeypatch)

    async def _always_allowed(*_args, **_kwargs):
        return True

    monkeypatch.setattr(utils_module.rate_limiter, "allow_request", _always_allowed)
    # Production registers the global error handler (`WaterBusinessBot.run`); the harness builds handlers only.
    harness.application.add_error_handler(utils_module.error_handler)
    return harness


async def _the_handler_that_fails(update, context):
    text = update.message.text  # noqa: F841 - a name that stays readable (a notice's copy), holding typed text
    raise RuntimeError("the backend answered 500")


@pytest.mark.anyio
async def test_the_global_error_handler_sends_the_customer_id_and_the_text_length_only(bot):
    bot.application.add_handler(MessageHandler(filters.TEXT, _the_handler_that_fails), group=-100)
    update = bot.updates().text(TYPED)

    with reported(_customer_bot_before_send()) as seen:
        await bot.send(update)

    [event] = [event for event in seen if "update_id" in (event.get("extra") or {})]
    assert event["exception"]["values"][-1]["value"] == "the backend answered 500"
    assert event["user"] == {"id": str(update.effective_user.id)}
    assert event["extra"]["message_text_length"] == len(TYPED)
    assert "message_text" not in event["extra"]
    assert event["extra"]["chat_id"] == update.effective_chat.id  # readable (Q9-a)
    # Nor anywhere else: the handler's frames hold the update (its repr quotes the text) and the text itself, and the
    # error is logged as well as captured.
    for sent in seen:
        assert TYPED not in json.dumps(sent), sent
    shown = vars_of(event, "_the_handler_that_fails")
    assert f"text='{REDACTED}'" in shown["update"] and shown["text"] == f"'{REDACTED}'"
