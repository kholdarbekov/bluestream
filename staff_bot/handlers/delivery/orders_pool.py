"""
Orders Pool Handler for Staff Bot
Shows unassigned orders available for pickup by delivery persons.
"""
import logging
from telegram import Update
from telegram.ext import ContextTypes

from shared.settings import get_setting
from staff_bot.handlers.base import BaseHandler
from staff_bot.api_client import api_client
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.keyboards.common import CommonKeyboards
from staff_bot.utils import new_order_pushes, pool_paging
from staff_bot.utils.formatters import (
    escape_html,
    format_accept_block_line,
    format_currency,
    format_delivery_window_line,
    format_money_block,
    format_order_card,
)
from staff_bot.permissions import require_auth, require_delivery_driver
from staff_bot.i18n import i18n

logger = logging.getLogger(__name__)


class OrdersPoolHandler(BaseHandler):
    """Handle order pool browsing and acceptance"""

    async def _fetch_pool_page(self, token, page):
        """Fetch a single page of the unassigned-order pool."""
        async with api_client as client:
            per_page = get_setting("STAFF_BOT_ORDER_POOL_PAGE_SIZE")
            return await client.get_order_pool(token, filters={'page': page, 'per_page': per_page})

    @require_auth
    @require_delivery_driver
    async def show_pool(self, update: Update, context: ContextTypes.DEFAULT_TYPE, reset_page: bool = True):
        """Show available orders pool.

        ``reset_page`` defaults to True so every fresh open of the menu starts
        at page 1; the pagination handler passes reset_page=False to keep the
        page the driver navigated to.
        """
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            # A fresh entry starts at page 1; a page past the end (the pool shrank) is clamped and refetched (B-34).
            page, response = await pool_paging.fetch_page(
                context.user_data, 'pool_page', lambda p: self._fetch_pool_page(token, p), reset=reset_page,
            )

            if not response.success:
                if response.status_code == 401:
                    await self._handle_auth_error(update, language)
                else:
                    await self._handle_api_response_error(update, response, language)
                return

            pagination = response.data.get('pagination', {})
            orders = response.data.get('items', [])

            if not orders:
                text = f"📦 {i18n.get('staff.delivery.pool_empty', language)}"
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

            # Build pool message
            header = f"📦 <b>{i18n.get('staff.delivery.pool_title', language)}</b>"
            header += f"\n{i18n.get('staff.delivery.pool_count', language, count=pagination.get('total', len(orders)))}\n"
            # B-16: rows this driver could only take with a trip carry no Accept; the header carries the one
            # Open trip / Join row (Join per the page's `joinable`, B-18), with the line saying why.
            header_keyboard = None
            if any(order.get('accept_block_code') == 'BOTTLE_SESSION_REQUIRED' for order in orders):
                joinable = response.data.get('joinable', True)
                header += (
                    f"\n{format_accept_block_line('BOTTLE_SESSION_REQUIRED', language, joinable=joinable, pool=True)}"
                )
                header_keyboard = DeliveryKeyboards.session_required_remedy(language, joinable=joinable)

            if update.callback_query:
                await update.callback_query.edit_message_text(
                    header, reply_markup=header_keyboard, parse_mode='HTML'
                )
            else:
                await update.message.reply_text(header, reply_markup=header_keyboard, parse_mode='HTML')

            # Send each order as a separate message with action buttons; the last one carries the page row.
            total_pages = pagination.get('pages', 1)
            for index, order in enumerate(orders):
                card = format_order_card(order, language)
                accept_block_code = order.get('accept_block_code')
                if accept_block_code != 'BOTTLE_SESSION_REQUIRED':
                    # The trip line is said once, in the header; any other block is said on its own card.
                    block_line = format_accept_block_line(accept_block_code, language)
                    if block_line:
                        card = f"{card}\n\n{block_line}"
                delivery_id = order.get('delivery_id') or order.get('id')
                keyboard = DeliveryKeyboards.order_pool_item(language, delivery_id, accept_block_code)
                if index == len(orders) - 1:
                    keyboard = pool_paging.with_page_row(keyboard, language, page, total_pages, 'staff_pool')

                if update.callback_query:
                    await update.callback_query.message.reply_text(
                        card, reply_markup=keyboard, parse_mode='HTML'
                    )
                else:
                    await update.message.reply_text(
                        card, reply_markup=keyboard, parse_mode='HTML'
                    )

        except Exception as e:
            logger.error(f"Error showing order pool: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def view_order_details(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show detailed view of a single order from the pool"""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            # Extract delivery_id from callback data: staff_view_order_{delivery_id}
            delivery_id = int(query.data.split('_')[-1])

            async with api_client as client:
                response = await client.get_order_pool(
                    token,
                    filters={
                        'delivery_id': delivery_id,
                        'include_assigned': True,
                        'page': 1,
                        'per_page': 1,
                    }
                )

            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return

            # Find the specific order
            orders = response.data.get('items', [])
            order = orders[0] if orders else None

            if not order:
                await query.edit_message_text(
                    i18n.get('staff.delivery.order_not_found', language),
                    reply_markup=CommonKeyboards.back_button(language, "staff_new_orders")
                )
                return

            # Build detailed view
            order_number = escape_html(order.get('order_number') or i18n.get('staff.common.not_available', language))
            lines = [f"📦 <b>#{order_number}</b>\n"]

            # Items
            items = order.get('items', [])
            if items:
                lines.append(f"<b>{i18n.get('staff.delivery.items', language)}:</b>")
                for item in items:
                    name = escape_html(item.get('product_name', item.get('name', '')))
                    qty = item.get('quantity', 1)
                    price = format_currency(
                        item.get('total_price', item.get('price', 0)),
                        language=language,
                    )
                    lines.append(f"  • {name} x{qty} — {price}")
                lines.append("")

            # Customer info
            customer_name = escape_html(order.get('customer_name', ''))
            customer_phone = escape_html(order.get('customer_phone', ''))
            if customer_name or customer_phone:
                contact = f"👤 {customer_name}"
                if customer_phone:
                    contact += f" | {customer_phone}"
                lines.append(contact)

            # Address
            district = escape_html(order.get('district', ''))
            address = escape_html(order.get('address', ''))
            if district:
                lines.append(f"📍 {district}")
            if address:
                lines.append(f"    {address}")
            delivery_instructions = escape_html(order.get('delivery_instructions', ''))
            if delivery_instructions:
                lines.append(f"    📝 {delivery_instructions}")

            # Delivery time
            window_line = format_delivery_window_line(order, language)
            if window_line:
                lines.append(window_line)

            # Payment
            total = format_currency(order.get('total_amount'), language=language)
            payment = order.get('payment_method', '')
            payment_info = f"💰 {total}"
            if payment:
                payment_label = i18n.get(f'staff.delivery.payment.{payment}', language)
                payment_info += f" ({payment_label})"
            lines.append(payment_info)
            # SSOT: the same money block format_order_card renders. This used to
            # be a third hand-rolled copy gated on `payment == 'cash'`, so
            # widening the formatter left the pool showing nothing owed on an
            # order that owed money (plan 2026-08-08-open-receivable-ssot).
            lines.extend(format_money_block(order, language))

            # Delivery notes
            notes = order.get('delivery_notes', '')
            if notes:
                lines.append(f"💬 {escape_html(notes)}")

            # The backend's answers, never re-derived here. `is_claimable`
            # (StaffService.is_delivery_claimable): a card opened after the order
            # was taken or moved to another day offers no Accept (the claim can
            # only be refused); a missing key keeps today's Accept, which the
            # accept endpoint still refuses when it cannot honour it.
            # `accept_block_code` (B-16): this driver's own refusal, said here and
            # answered with the remedy instead of Accept. `can_mark_preparing`
            # (B-17, StaffService.can_mark_preparing): 🛠️ only when the backend
            # would take it from this driver (a row they can still claim). A
            # backend that does not publish it gets today's 🛠️ (audit §0 rule 4).
            is_claimable = order.get('is_claimable', True)
            can_mark_preparing = order.get('can_mark_preparing')
            if can_mark_preparing is None:
                can_mark_preparing = is_claimable and order.get('status') == 'confirmed'
            accept_block_code = order.get('accept_block_code') if is_claimable else None
            joinable = response.data.get('joinable', True)
            block_line = format_accept_block_line(accept_block_code, language, joinable=joinable)
            if block_line:
                lines.extend(["", block_line])

            text = '\n'.join(lines)
            keyboard = DeliveryKeyboards.order_detail_actions(
                language=language,
                delivery_id=delivery_id,
                order_id=order.get('order_id'),
                can_accept=is_claimable,
                can_mark_preparing=bool(can_mark_preparing),
                back_callback="staff_new_orders",
                accept_block_code=accept_block_code,
                joinable=joinable,
            )

            await query.edit_message_text(
                text, reply_markup=keyboard, parse_mode='HTML'
            )

        except Exception as e:
            logger.error(f"Error viewing order details: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def accept_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show acceptance confirmation: `staff_accept_order_<id>`, on pool cards drawn before
        the pool's Accept became one tap (B-19). Kept for those old messages."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)

        try:
            # Extract delivery_id: staff_accept_order_{delivery_id}
            delivery_id = int(query.data.split('_')[-1])
            text = i18n.get('staff.delivery.confirm_accept', language)
            keyboard = DeliveryKeyboards.accept_confirm(language, delivery_id)
            await query.edit_message_text(text, reply_markup=keyboard, parse_mode='HTML')

        except Exception as e:
            logger.error(f"Error showing accept confirmation: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def confirm_accept(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Confirm and execute order acceptance"""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            # Extract delivery_id: staff_confirm_accept_{delivery_id}
            delivery_id = int(query.data.split('_')[-1])

            async with api_client as client:
                response = await client.accept_order(token, delivery_id)

            if not response.success:
                if response.status_code == 401:
                    await self._handle_auth_error(update, language)
                    return
                if response.status_code == 409 and not getattr(response, 'error_code', None):
                    # The session-bind race (bottle_tracking_service
                    # `bind_order_to_session`): another accept won. Coded
                    # 409s fall through to the resolver below.
                    await query.edit_message_text(
                        f"❌ {i18n.get('staff.delivery.already_taken', language)}",
                        reply_markup=CommonKeyboards.back_button(language, "staff_new_orders")
                    )
                    return
                error_code = getattr(response, 'error_code', None)
                if error_code == 'BOTTLE_SESSION_REQUIRED':
                    # Driver has no bottle session — offer to start one, or join a colleague's when
                    # the refusal says one is open (`details.joinable`, B-18; missing = today's Join).
                    # The sentence names only the remedies drawn.
                    joinable = DeliveryKeyboards.refusal_joinable(getattr(response, 'details', None))
                    refusal = (
                        i18n.get('staff.bottles.session_required_to_accept', language) if joinable
                        else i18n.get('staff.bottles.session_required_to_accept_open', language)
                    )
                    await query.edit_message_text(
                        f"⚠️ {refusal}",
                        reply_markup=DeliveryKeyboards.session_required_remedy(
                            language, back_callback='staff_new_orders', joinable=joinable,
                        ),
                        parse_mode='HTML',
                    )
                    return
                # For any other failure (e.g. STAFF_DRIVER_COD_BLOCKED,
                # STAFF_MAX_CONCURRENT_REACHED), replace the confirm screen with the
                # resolved error message + a back button so the user can't re-click
                # the stale confirm buttons.
                error_msg = self._resolve_response_error(language, response, html=True)
                await query.edit_message_text(
                    f"❌ {error_msg}",
                    reply_markup=CommonKeyboards.back_button(language, "staff_new_orders"),
                    parse_mode='HTML',
                )
                return

            # Success
            await query.edit_message_text(
                f"✅ {i18n.get('staff.delivery.accepted_success', language)}",
                reply_markup=CommonKeyboards.back_button(language, "staff_active_deliveries"),
                parse_mode='HTML'
            )
            # B-15: every other driver's copy of the new-order push now reads "already taken".
            await new_order_pushes.retract_others(context.bot, delivery_id, update.effective_user.id)

            # No location prompt here. Accepting an order used to send a second
            # message whose reply keyboard replaced the driver's entire main
            # menu, on every single accept. The route card refreshes itself via
            # the silent route-updated webhook, and a driver whose fix has aged
            # taps "Optimize route" on the card — one tap, on their terms.

        except Exception as e:
            logger.error(f"Error confirming order acceptance: {e}", exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def pool_pagination(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle pool pagination"""
        query = update.callback_query
        await self._ack(query)

        try:
            # Extract page: staff_pool_page_{page}
            page = int(query.data.split('_')[-1])
            context.user_data['pool_page'] = page
            await self.show_pool(update, context, reset_page=False)

        except Exception as e:
            logger.error(f"Error in pool pagination: {e}", exc_info=True)
            await self._handle_error(update, context)
