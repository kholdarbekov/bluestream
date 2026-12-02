"""
Main menu handler for Staff Bot - Role-aware menu display
"""
import logging
from telegram import Update
from telegram.ext import ContextTypes

from staff_bot.handlers.base import BaseHandler, ack_tap
from staff_bot.i18n import i18n
from staff_bot.keyboards.menu import MenuKeyboards
from staff_bot.permissions import is_delivery_driver, is_operator, require_any_staff_role, require_auth

logger = logging.getLogger(__name__)

_handler = BaseHandler()


@require_auth
@require_any_staff_role
async def main_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the main menu based on user's staff roles"""
    if not context.user_data.get('authenticated'):
        language = i18n.normalize_language(context.user_data.get('language'))
        context.user_data['language'] = language
        if update.callback_query:
            # A popup while the tap can still show one, otherwise a chat message.
            await _handler._notify_user(update, i18n.get('staff.session_expired', language), show_alert=True)
        elif update.message:
            await update.message.reply_text(
                i18n.get('staff.session_expired', language)
            )
        return

    language = await _handler._get_language(update, context)
    # Landing on the main menu abandons any in-progress flow. Drop stale flow
    # flags (+ Redis mirror) so the next text update isn't mis-routed by the
    # catch-all text router — a backstop for inline-Back navigation that bypasses
    # the reply-keyboard menu-escape guard in bot._handle_text_message.
    from staff_bot.utils import flow_state
    await flow_state.clear_pending_flows(context, update)
    staff_roles = context.user_data.get('staff_roles', [])

    menu_text = i18n.get('staff.menu.title', language)

    if update.callback_query:
        await ack_tap(update.callback_query)
        await update.callback_query.edit_message_text(
            menu_text,
            reply_markup=MenuKeyboards.main_menu_inline(language, staff_roles)
        )
    elif update.message:
        await update.message.reply_text(
            menu_text,
            reply_markup=MenuKeyboards.main_menu(language, staff_roles)
        )


@require_auth
@require_any_staff_role
async def menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/menu command handler"""
    await main_menu_handler(update, context)
