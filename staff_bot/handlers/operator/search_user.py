"""
Search Client Handler for Staff Bot
Allows operators to search for existing clients by phone or name.
"""
import logging
from telegram import Update
from telegram.ext import ContextTypes, ConversationHandler

from staff_bot.handlers.base import BaseHandler
from staff_bot.api_client import api_client
from staff_bot.keyboards.operator import OperatorKeyboards
from staff_bot.keyboards.common import CommonKeyboards
from staff_bot.utils.formatters import format_user_card, escape_html
from staff_bot.utils.search import detect_search_type
from staff_bot.permissions import require_auth, require_operator
from staff_bot.i18n import i18n
from shared.staff_constants import PHONE_ORDER_BLOCK_REASONS

logger = logging.getLogger(__name__)

# Conversation state
SEARCH_INPUT = 20

# A list of clients shows this many cards; one trailing message says how many it left out (B-35).
CLIENT_LIST_LIMIT = 10


def client_card(client_user: dict, language: str, *, with_back: bool = True):
    """One client's card: its text and keyboard.

    The backend's `can_place_phone_order` decides 📦 Create order for (B-36): when it is False the button goes and
    the card says why (`phone_order_blocked_reason`), or, for a reason this bot has no copy for
    (`PHONE_ORDER_BLOCK_REASONS`), that no order can be placed yet. A row without the field gets today's button.
    """
    text = format_user_card(client_user, language)
    blocked = client_user.get('can_place_phone_order') is False
    reason = client_user.get('phone_order_blocked_reason')
    if blocked:
        if reason in PHONE_ORDER_BLOCK_REASONS:
            line = i18n.get(f'staff.operator.phone_order_blocked.{reason}', language)
        else:
            line = i18n.get('staff.operator.phone_order_blocked_generic', language)
        text += f"\n\n⚠️ {line}"
    keyboard = OperatorKeyboards.user_found(
        language, client_user['id'], with_back=with_back, can_place_phone_order=not blocked,
    )
    return text, keyboard


async def send_client_results(message, response_data, language: str) -> None:
    """The clients a search found, as both client searches draw them (B-35).

    One client: its card, with Back. Several: "Found clients: N", up to `CLIENT_LIST_LIMIT` cards without Back, and,
    when the list is cut, one trailing message "showing 10 of N" with the one Back. N is the backend's `total`.
    """
    if isinstance(response_data, list):
        clients, total = response_data, len(response_data)
    else:
        clients = (response_data or {}).get('items', [])
        total = (response_data or {}).get('total', len(clients))

    if len(clients) == 1:
        text, keyboard = client_card(clients[0], language)
        await message.reply_text(text, reply_markup=keyboard, parse_mode='HTML')
        return

    await message.reply_text(i18n.get('staff.operator.search_results', language, count=total), parse_mode='HTML')
    shown = clients[:CLIENT_LIST_LIMIT]
    for client_user in shown:
        text, keyboard = client_card(client_user, language, with_back=False)
        await message.reply_text(text, reply_markup=keyboard, parse_mode='HTML')
    if total > len(shown):
        await message.reply_text(
            i18n.get('staff.operator.showing_n_of_total', language, shown=len(shown), total=total),
            reply_markup=CommonKeyboards.back_button(language),
            parse_mode='HTML',
        )


class SearchUserHandler(BaseHandler):
    """Handle client search flow"""

    @require_auth
    @require_operator
    async def start_search(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start the client search"""
        language = await self._get_language(update, context)

        text = i18n.get('staff.operator.search_prompt', language)

        if update.callback_query:
            await self._ack(update.callback_query)
            await update.callback_query.edit_message_text(text, parse_mode='HTML')
        else:
            await update.message.reply_text(text, parse_mode='HTML')

        return SEARCH_INPUT

    @require_auth
    @require_operator
    async def receive_search_query(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Receive search query and show results"""
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END

        query_text = update.message.text.strip()

        if len(query_text) < 2:
            await update.message.reply_text(
                i18n.get('staff.operator.search_too_short', language),
                parse_mode='HTML'
            )
            return SEARCH_INPUT

        try:
            search_type = detect_search_type(query_text)
            async with api_client as client:
                response = await client.search_clients(
                    token, query_text, search_type=search_type
                )

            if not response.success:
                if response.status_code == 401:
                    await self._handle_auth_error(update, language)
                    return ConversationHandler.END
                await self._handle_api_response_error(update, response, language)
                return SEARCH_INPUT

            clients = response.data if isinstance(response.data, list) else response.data.get('items', [])

            if not clients:
                text = i18n.get(
                    'staff.operator.no_results',
                    language,
                    query=escape_html(query_text),
                )
                keyboard = OperatorKeyboards.user_not_found(language)
                await update.message.reply_text(
                    text, reply_markup=keyboard, parse_mode='HTML'
                )
                return ConversationHandler.END

            await send_client_results(update.message, response.data, language)
            return ConversationHandler.END

        except Exception as e:
            logger.error(f"Error searching clients: {e}", exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END

    @require_auth
    @require_operator
    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Cancel search"""
        language = await self._get_language(update, context)
        if update.callback_query:
            await self._ack(update.callback_query)
        await (update.callback_query or update).message.reply_text(
            i18n.get('staff.cancelled', language),
            reply_markup=CommonKeyboards.back_button(language)
        )
        return ConversationHandler.END
