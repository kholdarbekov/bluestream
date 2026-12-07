"""Which callback queries a bot has already answered.

Telegram shows a user only the FIRST ``answerCallbackQuery`` for a tap. A second
answer is accepted (HTTP 200, ``True``) and dropped by the client — measured in
prod on 2026-09-10: a driver re-tapped a refused "Picked up" 20 times, the bot
logged no rejection, sent no fallback, and showed nothing. Most handlers
answer bare on entry to stop the spinner, so by the time an API error is known
the popup slot is usually spent.

``AnsweredCallbacksBot`` is the one place every answer passes through (bare
``query.answer()`` included: ``CallbackQuery.answer`` delegates to
``Bot.answer_callback_query``). Both bots build on it (the staff bot directly,
the customer bot through ``LoginSafeBot``), so there is one answered-tap record.
Handlers ask ``answer_can_carry`` before spending text on a popup nobody will see.

Standard library and python-telegram-bot only: the bot images carry no backend.
"""
from collections import OrderedDict

from telegram.ext import ExtBot

# A tap is answered within seconds of arriving; this only has to outlive one
# update. Bounded so a long-running bot does not grow without limit.
ANSWERED_CALLBACK_IDS_MAX = 4096

# Telegram refuses answerCallbackQuery text longer than this (400).
CALLBACK_ANSWER_MAX_CHARS = 200


class AnsweredCallbacksBot(ExtBot):
    """ExtBot that remembers the ids of callback queries it answered."""

    __slots__ = ("_answered_callback_ids",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # TelegramObjects are frozen after __init__; ExtBot sets its own
        # attributes the same way.
        with self._unfrozen():
            self._answered_callback_ids = OrderedDict()

    async def answer_callback_query(self, callback_query_id, *args, **kwargs):
        try:
            return await super().answer_callback_query(callback_query_id, *args, **kwargs)
        finally:
            # Also when Telegram refused ("query is too old"): a refused answer
            # leaves no popup slot either.
            self._remember(str(callback_query_id))

    def _remember(self, callback_query_id: str) -> None:
        ids = self._answered_callback_ids
        ids[callback_query_id] = None
        ids.move_to_end(callback_query_id)
        while len(ids) > ANSWERED_CALLBACK_IDS_MAX:
            ids.popitem(last=False)

    def was_answered(self, callback_query_id) -> bool:
        return str(callback_query_id) in self._answered_callback_ids


def callback_already_answered(callback_query) -> bool:
    """True only when an ``AnsweredCallbacksBot`` owns this tap and has answered it.

    Anything else — a unit test's MagicMock, a bot built elsewhere, a query with
    no bot — reads as NOT answered.
    """
    # AttributeError only for test fakes without `get_bot`; a real CallbackQuery raises RuntimeError when unbound.
    try:
        bot = callback_query.get_bot()
    except (AttributeError, RuntimeError):
        return False
    return isinstance(bot, AnsweredCallbacksBot) and bot.was_answered(callback_query.id)


def answer_can_carry(callback_query, text: str) -> bool:
    """True when ``text`` can still be shown as this tap's popup.

    Length is counted in UTF-16 code units, as Telegram counts it: an emoji outside the BMP (😊) is two, so a
    text of 200 Python characters holding one would be refused.
    """
    return telegram_length(text) <= CALLBACK_ANSWER_MAX_CHARS and not callback_already_answered(callback_query)


def telegram_length(text: str) -> int:
    """``text``'s length as Telegram counts it against every text ceiling (a popup's 200, a message's 4096, a
    caption's 1024): UTF-16 code units, so an emoji outside the BMP (📥, 😊) counts two. The one counter both bots
    measure with."""
    return len(text.encode("utf-16-le")) // 2
