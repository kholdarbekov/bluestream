"""Reminders for an idle address form, then its quiet close (spec 2026-12-08 §5, owner decisions D13, D14).

The address form has no idle timeout: manual entry is seven prompts long and customers put the phone down mid-way.
Instead, a form left alone is reminded up to three times and then closed. It is one ladder of the generic reminder
ladder (`reminder_ladder.py`, `ADDRESS_SPEC`), which owns the schedule (when a reminder or the close is due, the
day window), the sweep and its failure rules; this module says what the address ladder's reminder and close are:

* every update the address conversation handles stamps its ACTIVITY RECORD (`stamp_activity`, the conversation's
  `on_handled` hook; the record's fields are `reminder_ladder.fresh_activity`'s), persisted with the rest of
  `user_data`. It is one of the form's keys (`flow_exit.ADDRESS_FLOW_KEYS`), so the address teardown
  (`clear_address_flow_keys`) drops it after reporting the close; a form the conversation itself ends is reported and
  dropped by `stamp_activity` (the exit gestures end the conversation first, so their close is reported there, once);
* the reminder (`send_address_reminder`) is a new message: one line saying the address is not saved yet, with
  Cancel and Stop; then the step's own prompt and keyboard, drawn from the step table (`handlers/address_flow.py`), or the
  duplicate-address prompt again at that step, so a tap or an answer carries on;
* the close (`_close_form`) ends the form the way a restart closes an unknown flow (`flow_conversation.close_flow`),
  runs the address teardown and sends nothing, except the bottom keyboard (silently) when the share-location
  keyboard was up. It keeps an address the pin branch already created: only Cancel deletes one.

A reminder the backend refuses because the customer blocked the bot (`may_send` "blocked") closes the form at once,
reported `blocked` (owner decision 6, 2026-12-11): they cannot use it, and an open form would hold their address and
checkout emails back. Any other "no" (Stop switched off) never closes the form: the generic ladder skips the
remaining reminders and the form stays open to its normal close, which reports the backend's reason (owner decision
4, 2026-12-11; `reminder_ladder` module docstring).
"""
import logging
from types import SimpleNamespace
from typing import Any, Optional

from telegram import InlineKeyboardMarkup
from telegram.ext import Application, CallbackContext, ConversationHandler

import reminder_ladder
from flow_conversation import FlowConversationHandler, close_flow
from flow_exit import (
    ADDRESS_ACTIVITY_KEY, address_conversation, send_the_menu_back,
    shows_share_location_keyboard,
)
from i18n import i18n
from keyboards import NudgeKeyboards, ProfileKeyboards
from nudge_copy import stopped_text
from reminder_ladder import LADDER_ADDRESS_FORM, LadderSpec
from shared.settings import get_setting
from utils import arm_location_request

logger = logging.getLogger('bot')

ACTIVITY_KEY = ADDRESS_ACTIVITY_KEY
REMINDER_LINE_KEY = 'telegram.address.reminder_unfinished'


def report_form_closed(context, user_id: int, reason: str) -> None:
    """Report the form's close to the ladder, once, from the address teardown (`clear_address_flow_keys`), while
    the activity record is still there. A form with no record is not open for the ladder: nothing is reported. Never
    raises: a teardown must not fail on a report."""
    if ACTIVITY_KEY not in context.user_data:
        return
    try:
        reminder_ladder.report(context.application, ADDRESS_SPEC, user_id, "closed", reason=reason)
    except Exception as error:
        logger.warning("Could not report the closed address form for %s: %s", user_id, error)


def stamp_activity(update, context, state) -> None:
    """The address conversation's `on_handled` hook: the customer just acted on the form, so its clock restarts.

    A form the update ended has its record dropped instead, and a record must never outlive its form. A form that
    ended through the address teardown (`clear_address_flow_keys`: Cancel, a save, the form's own Stop
    `rem_stop_addr`) has already had its close reported and its record dropped; one the conversation ended without
    it (an exit gesture ends the conversation first, an error, or a tap on another reminder's button, such as Need
    help, a reason or Stop on a backend reminder, which `FlowExitHandler` takes as other activity) still has its
    record here, and its close is reported as `cancelled` before the record goes. Either way the close is reported
    exactly once. A tap on a reminder's button (`is_ladder_tap`) that leaves the form open is not an answer: it
    never restarts the clock. The form's first update reports `opened`.
    """
    user_data = context.user_data
    if state is None:
        report_form_closed(context, update.effective_user.id, "cancelled")  # no record: already reported
        user_data.pop(ACTIVITY_KEY, None)
        return
    if reminder_ladder.is_ladder_tap(update):
        return
    had_record = ACTIVITY_KEY in user_data
    user_data[ACTIVITY_KEY] = reminder_ladder.fresh_activity(reminder_ladder._now())
    if not had_record:
        reminder_ladder.report(context.application, ADDRESS_SPEC, update.effective_user.id, "opened")


class ChatRenderTarget:
    """A `handlers.address_flow.RenderTarget` that sends NEW messages to a chat, with no update to answer.

    The reminder's counterpart of `ProfileHandlers._send_for`: the step's prompt goes out the same way, and
    `request_location` arms the pin prompt (`utils.arm_location_request`) before it sends the share-location
    keyboard, as every site that sends that keyboard must.
    """

    def __init__(self, bot, context: CallbackContext, chat_id: int, user_id: int):
        self._bot = bot
        self._context = context
        self._chat_id = chat_id
        self._user_id = user_id

    async def send_text(self, text: str, keyboard=None, parse_mode: Optional[str] = None) -> Any:
        return await self._bot.send_message(
            chat_id=self._chat_id, text=text, reply_markup=keyboard, parse_mode=parse_mode,
        )

    async def send_markdown_or_plain(self, text: str, keyboard=None) -> None:
        from handlers.base import BaseHandler  # the one "Markdown, else plain" rule

        async def reply_text(text, **kwargs):
            return await self._bot.send_message(chat_id=self._chat_id, text=text, **kwargs)

        await BaseHandler._reply_markdown_or_plain(SimpleNamespace(reply_text=reply_text), text, keyboard)

    async def send_location(self, latitude: float, longitude: float) -> None:
        await self._bot.send_location(chat_id=self._chat_id, latitude=latitude, longitude=longitude)

    async def request_location(self, text: str, keyboard: Any) -> None:
        # The bot's doing, not the customer's: `last_bot_interaction` stays as it was.
        await arm_location_request(self._context, self._user_id, touch_activity=False)
        await self._bot.send_message(chat_id=self._chat_id, text=text, reply_markup=keyboard, parse_mode='Markdown')


def _user_context(application: Application, chat_id: int, user_id: int) -> CallbackContext:
    return application.context_types.context(application, chat_id=chat_id, user_id=user_id)


async def _send_step_prompt(
    application: Application, chat_id: int, user_id: int, state: object, language: str,
) -> None:
    """The prompt of the step the form stands on, with its keyboard, as a new message: the step table's prompt for a
    field step (`render_prompt`), the stored duplicate prompt at `ADDRESS_DUPLICATE`, nothing for any other state."""
    from handlers.address_flow import field_for_state, render_prompt  # lazy: handlers import the bot's modules
    from handlers.conversation_states import ADDRESS_DUPLICATE
    from handlers.profile import profile_handlers

    context = _user_context(application, chat_id, user_id)
    target = ChatRenderTarget(application.bot, context, chat_id, user_id)
    if state == ADDRESS_DUPLICATE:
        await profile_handlers.redraw_duplicate_prompt(context, language, target)
        return
    field = field_for_state(state)
    if field is not None:
        await render_prompt(field, language, target, context.user_data.get('temp_address_data') or {})


def _reminder_line_keyboard(language: str) -> InlineKeyboardMarkup:
    """Cancel, then Stop (no "Need help": the step's own prompt follows)."""
    return InlineKeyboardMarkup([
        *ProfileKeyboards.required_field_keyboard(language).inline_keyboard,
        *NudgeKeyboards.assist_rows(language, "addr", why=False, help=False),
    ])


async def send_address_reminder(
    application: Application, chat_id: int, user_id: int, state: object, touch: int, welcome_coins: Optional[int],
) -> bool:
    """Remind this customer of their open address form. False when Telegram answers Forbidden (bot blocked).

    The ladder's `send_reminder` (`reminder_ladder.LadderSpec`); `touch` and `welcome_coins` are not used here.
    First the reminder line with Cancel and Stop, then the step's own prompt with its keyboard (`_send_step_prompt`),
    sent by `reminder_ladder.send_line_then_prompt`, which owns what counts as a sent reminder.
    """
    language = await i18n.get_user_language(user_id)
    return await reminder_ladder.send_line_then_prompt(
        application, chat_id, user_id, i18n.get(REMINDER_LINE_KEY, language), _reminder_line_keyboard(language),
        lambda: _send_step_prompt(application, chat_id, user_id, state, language),
        f"Address reminder (step prompt, state {state})",
    )


async def _close_form(
    application: Application, conv: FlowConversationHandler, key: tuple[int, int], state: object, unreachable: bool,
) -> None:
    """End the form quietly: the conversation and its timer record, the form's keys, then the bottom keyboard back
    when the share-location keyboard was up (not to a chat the reminder could not reach: blocked, or refusing every
    send)."""
    from handlers.profile import profile_handlers

    chat_id, user_id = key
    close_flow(application, conv, key)
    try:
        # The sweep reported its own reason before closing: the teardown reports nothing more.
        await profile_handlers.clear_address_flow_keys(
            _user_context(application, chat_id, user_id), user_id, closed=None,
        )
    except Exception as error:
        logger.warning("Could not clear the closed address form for %s: %s", user_id, error)
    if shows_share_location_keyboard(state) and not unreachable:
        await send_the_menu_back(application.bot, chat_id, user_id)
    logger.info("Idle address form of %s closed%s", user_id, " (chat unreachable)" if unreachable else "")


async def stop_from_reminder(update, context) -> int:
    """Stop on the reminder line (`rem_stop_addr`): no more address reminders, and the form closes either way.

    The Stop call and the close's report are `reminder_ladder.stop_and_report` (the one rule for `stopped` vs
    `cancelled`), before the form's keys and record are dropped. When the Stop was not recorded the customer is told
    so, and the form is closed all the same.
    """
    from handlers.base import ack_tap, reply_error
    from menu_keyboard import send_menu_keyboard
    from handlers.profile import profile_handlers

    query = update.callback_query
    user_id = update.effective_user.id
    await ack_tap(query)
    language = await i18n.get_user_language(user_id)
    stopped = await reminder_ladder.stop_and_report(update, context, ADDRESS_SPEC, ladder=LADDER_ADDRESS_FORM)
    await profile_handlers.clear_address_flow_keys(context, user_id, closed=None)
    if stopped:
        await send_menu_keyboard(
            context.bot, update.effective_chat.id, user_id, stopped_text(language, has_menu=True), language,
        )
    else:
        await reply_error(update, i18n.get("telegram.error.generic", language))
    return ConversationHandler.END


ADDRESS_SPEC = LadderSpec(
    name=LADDER_ADDRESS_FORM,
    activity_key=ACTIVITY_KEY,
    conversation=address_conversation,
    send_reminder=send_address_reminder,
    close=_close_form,
    enabled=lambda: get_setting("ADDRESS_REMINDER_MODE") == "on",  # off: no reminders, the form still closes
    reported=lambda state: True,
    job_name="address_form_sweep",
)


async def sweep_address_forms(context: CallbackContext) -> None:
    """The address ladder's sweep (`reminder_ladder.sweep`). Never raises."""
    await reminder_ladder.sweep(ADDRESS_SPEC, context)
