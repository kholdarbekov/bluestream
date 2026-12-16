"""The buttons on a sign-up / address / cart reminder (spec 2026-12-10 §8, contract C-13).

`continue_router` answers every reminder's primary button, `nudge_go_<id>` (`keyboards.NUDGE_GO_PATTERN`, group 0).
It records the tap, asks the backend for the customer's next unfinished step and opens that step's own screen as a
NEW message, so the reminder is never edited. The step is the caller's (`GET /api/v1/onboarding/next-step`), never
the reminder's: a cart reminder whose cart was emptied since lands on the address screen, and a nudge id the backend
does not know (RF2) still routes by the caller's step.
"""

import logging
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

import reminder_ladder
from api_client import api_client
from handlers.base import BaseHandler, reply_error
from handlers.conversation_states import HELP_CAPTURE, LINK_ACCOUNT_CONFIRM, SELECT_LANGUAGE
from handlers.orders import order_handlers
from handlers.products import product_handlers
from handlers.profile import PHONE, ProfileHandlers
from i18n import i18n
from keyboards import KeyboardBuilder, ProfileKeyboards
from flow_conversation import set_flow_state
from database import BotUserRepository, db_manager
from menu_keyboard import is_menu_customer, send_menu_keyboard
from nudge_copy import reason_reply_key, stopped_text
from payment_methods import build_payment_method_buttons
from support_capture import capture_support_message
from registration_reminders import (
    HELP_CAPTURED_KEY, REGISTRATION_ACTIVITY_KEY, REGISTRATION_SPEC, drop_signup_keys,
)
from reminder_ladder import CALLBACK_LADDERS, LADDER_REGISTRATION
from shared.settings import get_setting
from utils import get_auth_token

logger = logging.getLogger(__name__)

_WHY_DATA = re.compile(r'^nudge_why_(\d+|reg|addr)_(.+)$')
# The reasons that also say the customer is not buying now: the backend's `later` and `declined` taps.
_REASON_FOLLOW_UP_TAPS = {'later': 'later', 'just_looking': 'declined'}
_NO_STEP = '—'
# user_data: the context HELP_CAPTURE files the customer's question with (popped by `help_captured`).
HELP_PREFIX_KEY = 'nudge_help_prefix'
# user_data: the backend reminder whose Need help HELP_CAPTURE answers, filed with the question so that one series
# closes `support` (owner decision 2026-12-11). Absent for a bot ladder's. Set and popped with HELP_PREFIX_KEY.
HELP_NUDGE_KEY = 'nudge_help_nudge_id'
# user_data: the sign-up state HELP_CAPTURE was entered from, so the question's end goes back there (popped by
# `_back_from_help`).
HELP_RETURN_STATE_KEY = 'nudge_help_return_state'
_REGISTRATION_HELP_PREFIX = '[Reminder: reg · phone] '
# The language card's Stop: no suffix, sent before any account exists (spec §10.6, C3).
BARE_STOP = 'rem_stop'


# The Cancel on the help prompt that sign-up's HELP_CAPTURE asks. Not Support's `support_cancel`: that one is claimed
# top-level only (tests/telegram_bot/test_support_and_pickup_survive_a_restart.py), so it still cancels an armed report
# from any screen. Group 0 answers this one once sign-up is gone (`WaterBusinessBot._signup_step_expired`).
SIGNUP_HELP_CANCEL = 'nudge_help_cancel'
_SUPPORT_CANCEL = 'support_cancel'


def _help_cancel_keyboard(language: str, callback_data: str = _SUPPORT_CANCEL):
    """The help prompt's Cancel button, with the Support "Report an issue" prompt's label. `callback_data` is
    Support's own Cancel when the support capture is armed, SIGNUP_HELP_CANCEL at sign-up's HELP_CAPTURE."""
    return KeyboardBuilder.build_inline_keyboard([[{
        'text': i18n.get('telegram.support.cancel_button', language), 'callback_data': callback_data,
    }]])


def _registration_state(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """The sign-up conversation's current state: a fallback that fails must leave the customer where they are (a
    tap at HELP_CAPTURE or any other step is not a reason to bounce them to PHONE). PHONE only when unknown."""
    conversation = REGISTRATION_SPEC.conversation(context.application)
    key = (update.effective_chat.id, update.effective_user.id)
    state = conversation.state_of(key) if conversation is not None else None
    return PHONE if state is None else state


def _set_help_context(user_data: Dict[str, Any], prefix: str, nudge_id: Optional[int]) -> None:
    """What HELP_CAPTURE files the question with: `prefix`, and the backend reminder `nudge_id` it answers (None for a
    bot ladder's, which drops one left by an earlier Need help, so it never closes a series it was not asked from)."""
    user_data[HELP_PREFIX_KEY] = prefix
    if nudge_id is None:
        user_data.pop(HELP_NUDGE_KEY, None)
    else:
        user_data[HELP_NUDGE_KEY] = nudge_id


def _remember_help_origin(context: ContextTypes.DEFAULT_TYPE, state: object) -> None:
    """Sign-up is moving to HELP_CAPTURE from `state`: remember it, so the question's end returns there (a second
    Need help at HELP_CAPTURE keeps the first origin)."""
    if state != HELP_CAPTURE:
        context.user_data[HELP_RETURN_STATE_KEY] = state


async def _back_from_help(message: Any, context: ContextTypes.DEFAULT_TYPE, language: str) -> int:
    """The end of a sign-up question (typed or cancelled): back to the step HELP_CAPTURE was entered from, its prompt
    drawn again under `message`. The link question while its pending phone is still there; otherwise the phone
    step (also for an origin with no prompt of its own to draw again)."""
    origin = context.user_data.pop(HELP_RETURN_STATE_KEY, PHONE)
    if origin == LINK_ACCOUNT_CONFIRM:
        question = ProfileHandlers.pending_link_question(language, context.user_data)
        if question is not None:
            text, rows = question
            await message.reply_text(text, reply_markup=InlineKeyboardMarkup(rows))
            return LINK_ACCOUNT_CONFIRM
    text, keyboard = ProfileHandlers.phone_prompt(language)
    await message.reply_text(text, reply_markup=keyboard)
    return PHONE


async def _has_menu(user_id: int) -> bool:
    """Whether the customer has the menu (`is_menu_customer`), so a Stop's answer can name the path back. A row that
    cannot be read answers False: the copy without the path is never wrong."""
    try:
        row = await BotUserRepository(db_manager).get_user_by_telegram_id(user_id)
    except Exception as exc:
        logger.warning("Could not read %s for the Stop answer; it names no settings path: %s", user_id, exc)
        return False
    return is_menu_customer(row)


def _target_of(callback_data: str) -> Tuple[str, Dict[str, Any]]:
    """`(label, tap/stop kwargs)` of the reminder a tap came from: `#<id>` -> `nudge_id`, `reg`/`addr` -> `ladder`."""
    if callback_data.startswith('nudge_why_'):
        token = _WHY_DATA.match(callback_data).group(1)
    else:
        token = callback_data.rsplit('_', 1)[1]
    if token.isdigit():
        return f'#{token}', {'nudge_id': int(token)}
    return token, {'ladder': CALLBACK_LADDERS[token]}


def _support_prefix(target_label: str, step: Optional[str], cart_lines: Sequence[str]) -> str:
    """The context the customer's next free-text message is filed with, so the operator reads what the reminder was."""
    cart = '; ' + ', '.join(cart_lines) if cart_lines else ''
    return f'[Reminder: {target_label} · {step or _NO_STEP}{cart}] '


def _move_registration_record(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str) -> None:
    """A reason tapped inside an open sign-up moves its ladder record: `later` holds the next reminder until
    `REMINDER_LATER_FLOOR_HOURS` (the Settings-page value) after the tap, `just_looking` skips every remaining one
    (the quiet close still comes) and reports the flow `declined`. The series is never restarted: `last_answer_at` and `reminders_sent` stay."""
    user_data = context.user_data
    record = user_data.get(REGISTRATION_ACTIVITY_KEY)
    if code == 'later':
        if isinstance(record, dict):
            user_data[REGISTRATION_ACTIVITY_KEY] = reminder_ladder.held_until(
                record, get_setting("REMINDER_LATER_FLOOR_HOURS")
            )
    elif code == 'just_looking':
        if isinstance(record, dict):
            user_data[REGISTRATION_ACTIVITY_KEY] = reminder_ladder.declined(record)
        reminder_ladder.report(
            context.application, REGISTRATION_SPEC, update.effective_user.id, 'closed', reason='declined',
        )


def _without_reason_rows(markup: Any) -> Optional[Any]:
    """The tapped reminder's keyboard minus the "What stopped you?" rows (Continue, Need help and Stop stay)."""
    rows = [
        list(row) for row in markup.inline_keyboard
        if not any(str(button.callback_data).startswith('nudge_why_') for button in row)
    ]
    return InlineKeyboardMarkup(rows) if rows else None


class NudgeHandlers(BaseHandler):
    """The customer's answer to an unfinished sign-up / address / cart reminder."""

    async def continue_router(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Continue: open the customer's next unfinished step (phone, address, checkout), or say all is set."""
        query = update.callback_query
        # Every screen goes to `screen`, a message-shaped view of the tap: the reminder keeps its text and buttons.
        screen = self.as_message_update(update)
        try:
            user_id = update.effective_user.id
            chat_id = update.effective_chat.id
            language = await i18n.get_user_language(user_id)
            # The pattern guarantees the trailing digits.
            nudge_id = int(query.data.rsplit('_', 1)[1])

            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await reply_error(update, i18n.get('telegram.error.auth_failed', language))
                    return

                # Analytics only: a refused or failed record never changes where Continue leads.
                tap = await client.record_nudge_tap(user_token, 'continued', nudge_id=nudge_id)
                if not tap.success:
                    logger.warning(
                        "Continue tap on nudge %s not recorded (status %s): %s",
                        nudge_id, tap.status_code, tap.error,
                    )

                response = await client.get_onboarding_next_step(user_token)

            if not response.success:
                # Nothing was opened, so the reminder keeps its buttons: the customer can tap again.
                await self._ack_failed_call(update, response, language, operation='nudge_continue')
                return

            await self._ack(query)
            step = (response.data.get('data') or {}).get('step')

            if step == 'phone':
                # Always with `update`: after the quiet close sign-up has no open flow and no timer record to time
                # PHONE by. A fresh ladder record: Continue restarts the 3/24/48 h reminders.
                set_flow_state(
                    context.application, REGISTRATION_SPEC.conversation(context.application), (chat_id, user_id),
                    PHONE, activity_key=REGISTRATION_ACTIVITY_KEY, update=update,
                )
                text, keyboard = ProfileHandlers.phone_prompt(language)
                await screen.message.reply_text(text, reply_markup=keyboard)
            elif step == 'address':
                await screen.message.reply_text(
                    i18n.get('telegram.address.no_addresses', language),
                    reply_markup=ProfileKeyboards.empty_addresses(language),
                )
            elif step == 'checkout':
                context.user_data.pop('cart_edit_return', None)
                await product_handlers.show_cart(screen, context, edit_mode=False)
            else:
                await send_menu_keyboard(
                    context.bot, chat_id, user_id, i18n.get('telegram.nudge.all_set', language), language,
                )

        except Exception as exc:
            # A failure before the ack must not leave the spinner running: `screen` hides the tap, so answer it here
            # (a repeat ack after the happy path is harmless: `ack_tap` never raises).
            await self._ack(query)
            await self._handle_error(screen, exc=exc, operation='nudge_continue')

    async def need_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Need help: the customer's next free-text message is filed to the Support Inbox with the reminder's context,
        and a backend reminder's id, so that series closes `support` (a bot ladder's names none)."""
        query = update.callback_query
        screen = self.as_message_update(update)
        try:
            language = await i18n.get_user_language(update.effective_user.id)
            label, target = _target_of(query.data)
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await reply_error(update, i18n.get('telegram.error.auth_failed', language))
                    return
                await self._record_tap(client, user_token, 'help_requested', **target)
                await self._ack(query)
                await self._arm_help(update, context, client, user_token, language, label, target.get('nudge_id'))
        except Exception as exc:
            await self._handle_error(screen, exc=exc, operation='nudge_need_help')

    async def registration_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        """Need help tapped on a sign-up reminder while sign-up is open (the registration conversation's fallback):
        the tap is recorded, the next message is the customer's question (HELP_CAPTURE). The ladder record is not
        touched: a tap is not an answer."""
        query = update.callback_query
        screen = self.as_message_update(update)
        try:
            language = await i18n.get_user_language(update.effective_user.id)
            _label, target = _target_of(query.data)
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await reply_error(update, i18n.get('telegram.error.auth_failed', language))
                    return _registration_state(update, context)
                await self._record_tap(client, user_token, 'help_requested', **target)
            await self._ack(query)
            _set_help_context(context.user_data, _REGISTRATION_HELP_PREFIX, None)
            _remember_help_origin(context, _registration_state(update, context))
            await screen.message.reply_text(
                i18n.get('telegram.nudge.help.prompt', language),
                reply_markup=_help_cancel_keyboard(language, SIGNUP_HELP_CANCEL),
            )
            return HELP_CAPTURE
        except Exception as exc:
            await self._handle_error(screen, exc=exc, operation='nudge_registration_help')
            return _registration_state(update, context)

    async def help_captured(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        """The question typed at HELP_CAPTURE: file it to the Support Inbox with the reminder's context (and a backend
        reminder's id, which closes that series), thank the customer and bring back the step the question was asked
        from (`_back_from_help`)."""
        language = await i18n.get_user_language(update.effective_user.id)
        prefix = context.user_data.pop(HELP_PREFIX_KEY, _REGISTRATION_HELP_PREFIX)
        nudge_id = context.user_data.pop(HELP_NUDGE_KEY, None)
        ok = await capture_support_message(update, context, prefix=prefix, nudge_id=nudge_id)
        context.user_data[HELP_CAPTURED_KEY] = update.update_id
        await update.message.reply_text(i18n.get('telegram.support.ack' if ok else 'telegram.support.send_failed', language))
        return await _back_from_help(update.message, context, language)

    async def help_cancelled(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        """Cancel tapped at HELP_CAPTURE: drop the question context and bring back the step the question was asked
        from (`_back_from_help`). Like a typed question, it never restarts the ladder's record."""
        language = await i18n.get_user_language(update.effective_user.id)
        context.user_data.pop(HELP_PREFIX_KEY, None)
        context.user_data.pop(HELP_NUDGE_KEY, None)
        context.user_data[HELP_CAPTURED_KEY] = update.update_id
        await self._ack(update.callback_query)
        return await _back_from_help(update.callback_query.message, context, language)

    async def why(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """A "What stopped you?" reason: record it, retire the reason rows, answer it."""
        await self._answer_reason(update, context, operation='nudge_why')

    async def registration_why(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """A reason tapped while sign-up is still open (the registration conversation's fallback): as `why`, and the
        sign-up ladder's record moves (`_move_registration_record`). At the phone step the share-contact prompt comes
        back under the answer. Stays in the state."""
        language = await self._answer_reason(
            update, context, operation='nudge_why_registration', on_recorded=_move_registration_record,
        )
        if language is None:
            return
        conversation = REGISTRATION_SPEC.conversation(context.application)
        key = (update.effective_chat.id, update.effective_user.id)
        if conversation is not None and conversation.state_of(key) == PHONE:
            try:
                text, keyboard = ProfileHandlers.phone_prompt(language)
                await self.as_message_update(update).message.reply_text(text, reply_markup=keyboard)
            except Exception as exc:
                await self._handle_error(update, exc=exc, operation='nudge_why_registration_phone_prompt')

    async def _answer_reason(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, operation: str,
        on_recorded: Optional[Callable[[Update, ContextTypes.DEFAULT_TYPE, str], None]] = None,
    ) -> Optional[str]:
        """Record a "What stopped you?" reason (and its `later` / `declined` follow-up), retire the reason rows, run
        `on_recorded`, answer the reason. The customer's language once answered; None when it was not."""
        query = update.callback_query
        screen = self.as_message_update(update)
        try:
            language = await i18n.get_user_language(update.effective_user.id)
            label, target = _target_of(query.data)
            code = _WHY_DATA.match(query.data).group(2)
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await reply_error(update, i18n.get('telegram.error.auth_failed', language))
                    return None
                await self._record_tap(client, user_token, 'reason_given', reason=code, **target)
                if code in _REASON_FOLLOW_UP_TAPS:
                    await self._record_tap(client, user_token, _REASON_FOLLOW_UP_TAPS[code], **target)
                await self._drop_reason_rows(query)
                if on_recorded is not None:
                    on_recorded(update, context, code)
                await self._reason_reply(update, context, user_token, language, code, client=client, label=label)
            return language
        except Exception as exc:
            await self._handle_error(screen, exc=exc, operation=operation)
            return None

    async def stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Stop: no more reminders of this kind. The bare button on the language card lands here only once sign-up is
        over (while it is open, `registration_stop` claims it): nothing is left to stop, so it is answered quietly."""
        query = update.callback_query
        try:
            language = await i18n.get_user_language(update.effective_user.id)
            if query.data == BARE_STOP:
                await self._ack(query)
                await self._drop_buttons(query, "the language card's")
                return
            _label, target = _target_of(query.data)
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await reply_error(update, i18n.get('telegram.error.auth_failed', language))
                    return
                response = await client.stop_reorder_reminders(user_token, **target)
            if not response.success:
                await self._ack_failed_call(update, response, language, operation='nudge_stop')
                return
            await self._ack(query)
            has_menu = await _has_menu(update.effective_user.id)
            await self._settle_callback_message(query, stopped_text(language, has_menu=has_menu))
        except Exception as exc:
            await self._handle_error(update, exc=exc, operation='nudge_stop')

    async def registration_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        """Stop tapped while sign-up is still open (the registration conversation's fallback, for `rem_stop_reg` and
        the language card's bare `rem_stop`): no more sign-up reminders, and sign-up ends without the timeout copy or
        the menu.

        The bare Stop at the language step: no account and nothing reported yet (the card is never reported), so
        sign-up just ends, its keys dropped, and the card loses its buttons. At any later step (an old language card
        tapped after the language was picked) it is a sign-up Stop like `rem_stop_reg`.

        The Stop call and the close's report are `reminder_ladder.stop_and_report` (the one rule for `stopped` vs
        `cancelled`), before sign-up's keys and record are dropped (`drop_signup_keys`). Sign-up ends either way; a
        Stop the backend did not record says the generic error instead of "stopped"."""
        query = update.callback_query
        if query.data == BARE_STOP:
            if _registration_state(update, context) == SELECT_LANGUAGE:
                await self._ack(query)
                drop_signup_keys(context.user_data)
                await self._drop_buttons(query, "the language card's")
                return ConversationHandler.END
            target: Dict[str, Any] = {'ladder': LADDER_REGISTRATION}
        else:
            _label, target = _target_of(query.data)
        language = await i18n.get_user_language(update.effective_user.id)
        stopped = await reminder_ladder.stop_and_report(update, context, REGISTRATION_SPEC, **target)
        drop_signup_keys(context.user_data)
        if stopped:
            await self._ack(query)
            # Sign-up is still open: the customer has no menu yet to turn reminders back on from.
            await self._settle_callback_message(query, stopped_text(language, has_menu=False))
        else:
            await reply_error(update, i18n.get('telegram.error.generic', language))
        return ConversationHandler.END

    @staticmethod
    async def _drop_buttons(query: Any, whose: str) -> None:
        """Take the tapped message's buttons down (cosmetic: a refusal is logged)."""
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as exc:
            logger.info("Could not remove %s buttons (cosmetic): %s", whose, exc)

    @staticmethod
    async def _record_tap(client: Any, user_token: str, action: str, **link: Any) -> None:
        """Analytics only: a refused or failed record never changes what the button does."""
        tap = await client.record_nudge_tap(user_token, action, **link)
        if not tap.success:
            logger.warning("Nudge tap %s not recorded (status %s): %s", action, tap.status_code, tap.error)

    @staticmethod
    async def _drop_reason_rows(query: Any) -> None:
        markup = getattr(getattr(query, 'message', None), 'reply_markup', None)
        if markup is None:
            return
        try:
            await query.edit_message_reply_markup(reply_markup=_without_reason_rows(markup))
        except Exception as exc:
            logger.info("Could not remove the reason rows (cosmetic): %s", exc)

    async def _arm_help(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, client: Any, user_token: str, language: str,
        label: str, nudge_id: Optional[int] = None,
    ) -> None:
        """Ask for the customer's question, to be filed with the reminder's context and `nudge_id`, the backend
        reminder it answers (None for a bot ladder): only that question closes that series `support` (owner decision
        2026-12-11).

        Sign-up still open: the registration flow moves to HELP_CAPTURE (no `activity_key`: a tap is not an answer and
        must not restart the 3/24/48 h ladder). Otherwise the support capture is armed."""
        screen = self.as_message_update(update)
        step: Optional[str] = None
        cart_lines: List[str] = []
        next_step = await client.get_onboarding_next_step(user_token)
        if next_step.success:
            step = (next_step.data.get('data') or {}).get('step')
        if step == 'checkout':
            cart = await client.get_cart(user_token)
            if cart.success:
                payload = (cart.data or {}).get('data', {}).get('cart') or {}
                cart_lines = [
                    f"{item['product']['name']} × {item['quantity']}" for item in payload.get('cart_items') or []
                ]
        prefix = _support_prefix(label, step, cart_lines)

        application = context.application
        conversation = REGISTRATION_SPEC.conversation(application)
        key = (update.effective_chat.id, update.effective_user.id)
        if conversation is not None and conversation.state_of(key) is not None:
            _set_help_context(context.user_data, prefix, nudge_id)
            _remember_help_origin(context, conversation.state_of(key))
            set_flow_state(application, conversation, key, HELP_CAPTURE)
            await screen.message.reply_text(
                i18n.get('telegram.nudge.help.prompt', language),
                reply_markup=_help_cancel_keyboard(language, SIGNUP_HELP_CANCEL),
            )
            return

        reminder = {} if nudge_id is None else {'support_nudge_id': nudge_id}
        await self._arm_awaiting_input(
            screen, context, screen.effective_user.id, 'support_message', support_prefix=prefix, **reminder,
        )
        await screen.message.reply_text(
            i18n.get('telegram.nudge.help.prompt', language), reply_markup=_help_cancel_keyboard(language),
        )

    @staticmethod
    async def _cart_address_id(client: Any, token: str, context: ContextTypes.DEFAULT_TYPE) -> Optional[int]:
        """D26: the payment reason uses "the unfinished checkout's `selected_address_id` from bot state, else the
        customer's default address, else none (then no Bank Transfer)". The backend cart carries no address."""
        chosen = context.user_data.get('selected_address_id')
        if chosen is not None:
            return chosen
        response = await client.get_user_addresses(token)
        if not response.success:
            return None
        addresses = ((response.data or {}).get('data') or {}).get('addresses') or []
        return next((a.get('id') for a in addresses if a.get('is_default')), None)

    async def _reason_reply(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, token: str, language: str, code: str,
        *, client: Any = None, label: str = '',
    ) -> None:
        """The answer to a "What stopped you?" reason, from the backend's own data. A failed data call says the
        generic error (the reason is already recorded). `phone_or_location` arms the help capture with the reminder's
        context but no `nudge_id`: only the Need help button's question ends a series (owner decision 2026-12-11)."""
        if client is None:
            async with api_client as own:
                await self._reason_reply(
                    update, context, token, language, code, client=own, label=label,
                )
            return
        query = update.callback_query
        screen = self.as_message_update(update)
        values: Dict[str, str] = {}
        if code == 'delivery_time':
            response = await client.get_subscription_time_slots(token, 'any')
            if not response.success:
                await self._ack_failed_call(update, response, language, operation='nudge_reason_delivery_time')
                return
            data = response.data or {}
            weekdays = data.get('delivery_weekdays') or []
            if not weekdays:
                # No days to name: "{day}" would read empty. The reason is recorded; say the generic error.
                logger.warning("Delivery-time reason reply: the backend returned no delivery_weekdays")
                await self._ack(query)
                await reply_error(update, i18n.get('telegram.error.generic', language))
                return
            values = {
                'day': ', '.join(i18n.get(f'telegram.subscription.weekday_{day}', language) for day in weekdays),
                'windows': ', '.join(slot['time_range'] for slot in data.get('time_slots') or []),
            }
        elif code == 'payment':
            cart = await client.get_cart(token)
            if not cart.success:
                await self._ack_failed_call(update, cart, language, operation='nudge_reason_payment')
                return
            items = order_handlers._order_items_from_cart((cart.data or {}).get('data', {}).get('cart') or {})
            methods = await order_handlers._basket_payment_menu(
                client, token, address_id=await self._cart_address_id(client, token, context), items=items,
            )
            if not methods.success:
                await self._ack_failed_call(update, methods, language, operation='nudge_reason_payment')
                return
            available = (methods.data or {}).get('data', {}).get('available_methods', [])
            values = {'methods': ', '.join(b['name'] for b in build_payment_method_buttons(available, language))}

        await self._ack(query)
        await screen.message.reply_text(i18n.get(reason_reply_key(code), language, **values))
        if code == 'price':
            await product_handlers.products_menu(screen, context)
        elif code == 'phone_or_location':
            await self._arm_help(update, context, client, token, language, label)


nudge_handlers = NudgeHandlers()
