"""One answered-tap record for both bots: only an AnsweredCallbacksBot can say a tap was answered."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Chat, InaccessibleMessage, Message
from telegram.error import BadRequest
from telegram.ext import ExtBot

from shared.telegram_answered_callbacks import (
    ANSWERED_CALLBACK_IDS_MAX,
    CALLBACK_ANSWER_MAX_CHARS,
    AnsweredCallbacksBot,
    answer_can_carry,
    callback_already_answered,
)
from staff_bot.handlers.base import BaseHandler
from staff_bot.utils.answered_callbacks import build_staff_bot
from tests.bot_dispatcher_harness import FakeTelegramTransport

pytestmark = pytest.mark.anyio


def _login_safe(token, *, request, get_updates_request):
    from telegram_bot.login_safe_bot import LoginSafeBot

    return LoginSafeBot(token=token, request=request, get_updates_request=get_updates_request)


BOT_BUILDERS = [pytest.param(_login_safe, id="customer-bot"), pytest.param(build_staff_bot, id="staff-bot")]


@pytest.fixture(params=BOT_BUILDERS)
def bot_and_telegram(request):
    telegram = FakeTelegramTransport()
    bot = request.param("424242:TEST-TOKEN", request=telegram, get_updates_request=telegram)
    return bot, telegram


class _Query:
    """A callback query of ``bot`` (the real ``get_bot`` contract)."""

    def __init__(self, bot, query_id):
        self._bot, self.id = bot, query_id

    def get_bot(self):
        return self._bot


async def test_an_answered_tap_is_remembered_and_a_fresh_one_is_not(bot_and_telegram):
    bot, _telegram = bot_and_telegram
    assert not bot.was_answered("cb1")
    await bot.answer_callback_query("cb1")
    assert bot.was_answered("cb1")
    assert not bot.was_answered("cb2")
    assert callback_already_answered(_Query(bot, "cb1")) is True
    assert callback_already_answered(_Query(bot, "cb2")) is False


async def test_a_refused_answer_still_spends_the_slot(bot_and_telegram):
    """Telegram refusing ("query is too old") leaves no popup to show either."""
    bot, telegram = bot_and_telegram
    telegram.fail("answerCallbackQuery", "Bad Request: query is too old")
    with pytest.raises(BadRequest):
        await bot.answer_callback_query("cb9", text="x")
    assert bot.was_answered("cb9")


async def test_the_record_is_bounded(bot_and_telegram):
    bot, _telegram = bot_and_telegram
    for index in range(ANSWERED_CALLBACK_IDS_MAX + 1):
        await bot.answer_callback_query(f"cb{index}")
    assert not bot.was_answered("cb0")
    assert bot.was_answered(f"cb{ANSWERED_CALLBACK_IDS_MAX}")


async def test_answer_can_carry_only_unanswered_text_up_to_200(bot_and_telegram):
    bot, _telegram = bot_and_telegram
    assert CALLBACK_ANSWER_MAX_CHARS == 200
    query = _Query(bot, "cb7")
    assert answer_can_carry(query, "x" * 200) is True
    assert answer_can_carry(query, "x" * 201) is False
    await bot.answer_callback_query("cb7")
    assert answer_can_carry(query, "x") is False


def test_answer_can_carry_counts_utf16_units_like_telegram():
    """An emoji outside the BMP is two UTF-16 code units, and Telegram's 200 counts those."""
    query = _Query(ExtBot("424242:TEST-TOKEN"), "cb8")
    assert len("😊" + "x" * 198) == 199
    assert answer_can_carry(query, "😊" + "x" * 198) is True  # 200 units
    assert answer_can_carry(query, "😊" + "x" * 199) is False  # 200 characters, 201 units
    assert answer_can_carry(query, "❌" + "x" * 199) is True  # a BMP emoji is one unit


def test_fakes_read_as_unanswered():
    class DummyCallbackQuery:
        id = "cb1"

    foreign = _Query(ExtBot("424242:TEST-TOKEN"), "cb1")
    for query in (DummyCallbackQuery(), MagicMock(), foreign):
        assert callback_already_answered(query) is False
        assert answer_can_carry(query, "short") is True


def test_a_query_without_a_bot_reads_as_unanswered():
    query = MagicMock()
    query.get_bot.side_effect = RuntimeError("no bot")
    assert callback_already_answered(query) is False


def test_build_staff_bot_returns_the_recording_class():
    telegram = FakeTelegramTransport()
    bot = build_staff_bot("424242:TEST-TOKEN", request=telegram, get_updates_request=telegram)
    assert isinstance(bot, AnsweredCallbacksBot)


def _handler():
    return BaseHandler.__new__(BaseHandler)


def _update_with_query():
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.message = MagicMock(spec=Message)
    update.callback_query.message.reply_text = AsyncMock()
    update.effective_chat.send_message = AsyncMock()
    return update


async def test_an_unanswered_tap_still_gets_a_popup_and_no_message():
    update = _update_with_query()
    await _handler()._notify_user(update, "❌ short", show_alert=True)
    update.callback_query.answer.assert_awaited_once_with("❌ short", show_alert=True)
    update.callback_query.message.reply_text.assert_not_awaited()


async def test_copy_over_the_popup_limit_goes_to_the_chat_and_still_stops_the_spinner():
    update = _update_with_query()
    long_text = "❌ " + "x" * CALLBACK_ANSWER_MAX_CHARS
    await _handler()._notify_user(update, long_text, show_alert=True)
    update.callback_query.answer.assert_awaited_once_with(None, show_alert=False)
    # Silent, like every other driver-facing message the bot sends (staff_bot/bot.py).
    update.callback_query.message.reply_text.assert_awaited_once_with(
        long_text, reply_markup=None, disable_notification=True
    )
    update.effective_chat.send_message.assert_not_awaited()


def _query_without_its_message(kind):
    """A tap whose message the bot cannot reply to: Telegram omits it (None) or
    sends an InaccessibleMessage (deleted, or otherwise inaccessible to the
    bot), which has no ``reply_text`` in PTB 22."""
    update = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.message = (
        None if kind == "missing" else InaccessibleMessage(chat=Chat(4242, Chat.PRIVATE), message_id=7)
    )
    update.effective_chat.send_message = AsyncMock()
    return update


@pytest.mark.parametrize("kind", ["missing", "inaccessible"])
async def test_an_error_on_a_tap_without_its_message_still_reaches_the_chat(kind):
    update = _query_without_its_message(kind)
    long_text = "❌ " + "x" * CALLBACK_ANSWER_MAX_CHARS
    await _handler()._notify_user(update, long_text, show_alert=True)
    update.effective_chat.send_message.assert_awaited_once_with(
        long_text, reply_markup=None, disable_notification=True
    )
