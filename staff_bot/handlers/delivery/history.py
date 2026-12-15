"""
Delivery History & Stats Handler for Staff Bot
Shows delivery history and performance statistics for delivery persons.
"""
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from shared.settings import get_setting
from staff_bot.handlers.base import BaseHandler
from staff_bot.api_client import api_client
from staff_bot.keyboards.common import CommonKeyboards
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.utils.formatters import (
    format_delivery_status,
    format_delivery_stats,
    format_currency,
    escape_html,
)
from staff_bot.permissions import require_auth, require_delivery_driver
from staff_bot.i18n import i18n

logger = logging.getLogger(__name__)


class HistoryHandler(BaseHandler):
    """Handle delivery history and stats display"""

    @require_auth
    @require_delivery_driver
    async def show_history(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show paginated delivery history"""
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            page = context.user_data.get('history_page', 1)
            async with api_client as client:
                response = await client.get_delivery_history(
                    token, params={'page': page, 'per_page': get_setting("STAFF_BOT_HISTORY_PAGE_SIZE")}
                )

            if not response.success:
                if response.status_code == 401:
                    await self._handle_auth_error(update, language)
                else:
                    await self._handle_api_response_error(update, response, language)
                return

            data = response.data or {}
            deliveries = data.get('items', [])
            pagination = data.get('pagination', {})

            if not deliveries:
                text = f"📋 {i18n.get('staff.delivery.no_history', language)}"
                keyboard = CommonKeyboards.back_button(language)

                if update.callback_query:
                    await update.callback_query.edit_message_text(
                        text, reply_markup=keyboard, parse_mode='HTML'
                    )
                else:
                    await update.message.reply_text(
                        text, reply_markup=keyboard, parse_mode='HTML'
                    )
                return

            # Build history list
            lines = [
                f"📋 <b>{i18n.get('staff.delivery.history_title', language)}</b>\n"
            ]

            for delivery in deliveries:
                status = delivery.get('status', '')
                status_text = format_delivery_status(status, language)
                order_num = escape_html(delivery.get('order_number') or i18n.get('staff.common.not_available', language))
                district = escape_html(delivery.get('district', ''))
                total = format_currency(delivery.get('total_amount'), language=language)
                date = escape_html(delivery.get('delivered_at') or delivery.get('updated_at', ''))
                if date and isinstance(date, str) and len(date) > 10:
                    date = date[:10]

                lines.append(
                    f"{status_text} <b>#{order_num}</b>"
                )
                if district:
                    lines.append(f"  📍 {district} | {total}")
                else:
                    lines.append(f"  💰 {total}")
                if date:
                    lines.append(f"  📅 {date}")
                lines.append("")

            text = '\n'.join(lines)

            # Pagination
            keyboard_rows = []
            total_pages = pagination.get('pages', 1)
            if total_pages > 1:
                page_buttons = CommonKeyboards.pagination(
                    language, page, total_pages, 'staff_history'
                )
                keyboard_rows.append(page_buttons)

            keyboard_rows.append([InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data="staff_back_to_main"
            )])

            keyboard = InlineKeyboardMarkup(keyboard_rows)

            if update.callback_query:
                await update.callback_query.edit_message_text(
                    text, reply_markup=keyboard, parse_mode='HTML'
                )
            else:
                await update.message.reply_text(
                    text, reply_markup=keyboard, parse_mode='HTML'
                )

        except Exception as e:
            logger.error(f"Error showing history: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def history_pagination(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle history pagination"""
        query = update.callback_query
        await self._ack(query)

        try:
            page = int(query.data.split('_')[-1])
            context.user_data['history_page'] = page
            await self.show_history(update, context)
        except Exception as e:
            logger.error(f"Error in history pagination: {e}", exc_info=True)
            await self._handle_error(update, context)

    @staticmethod
    async def _edit_stats(query, text: str, keyboard) -> None:
        """Edit the stats card. Telegram's "message is not modified" agrees the card already shows this window,
        so it is a quiet success (B-32); any other rejection is a real fault and propagates."""
        try:
            await query.edit_message_text(text, reply_markup=keyboard, parse_mode='HTML')
        except BadRequest as exc:
            if 'not modified' not in str(exc).lower():
                raise

    @require_auth
    @require_delivery_driver
    async def show_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show delivery performance statistics"""
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            async with api_client as client:
                response = await client.get_delivery_stats(token)

            if not response.success:
                if response.status_code == 401:
                    await self._handle_auth_error(update, language)
                else:
                    await self._handle_api_response_error(update, response, language)
                return

            stats = response.data or {}
            text = format_delivery_stats(stats, language)

            keyboard = DeliveryKeyboards.stats_periods(language, stats.get('period') or '')

            if update.callback_query:
                await self._edit_stats(update.callback_query, text, keyboard)
            else:
                await update.message.reply_text(
                    text, reply_markup=keyboard, parse_mode='HTML'
                )

        except Exception as e:
            logger.error(f"Error showing stats: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def change_stats_period(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Change stats period and refresh"""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            # Parse: staff_stats_period_{period}
            period = query.data.split('_')[-1]

            async with api_client as client:
                response = await client.get_delivery_stats(
                    token, params={'period': period}
                )

            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return

            stats = response.data or {}
            text = format_delivery_stats(stats, language)

            keyboard = DeliveryKeyboards.stats_periods(language, stats.get('period') or period)

            await self._edit_stats(query, text, keyboard)

        except Exception as e:
            logger.error(f"Error changing stats period: {e}", exc_info=True)
            await self._handle_error(update, context)
