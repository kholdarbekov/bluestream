"""
Order management handlers
"""
import asyncio
import html
import logging
import re
from functools import partial
from typing import Dict, Any, List, Optional
from telegram import Update, constants
from telegram.ext import ContextTypes
from telegram.helpers import escape_markdown

from address_text import address_block_markdown_v2, address_lines
from i18n import i18n
from keyboards import (
    OrderKeyboards, ProfileKeyboards, ORDERS_PAGE_PATTERN, address_zone_refused,
    parse_order_remove_callback, published_cancel, published_pay, published_reorder,
)
from api_client import api_client, order_refusal_code
from database import db_manager, BotUserRepository
from price_change_lines import courtesy_thanks, price_changed_quote, price_line_sub_lines
from menu_keyboard import send_menu_keyboard
from utils import (
    user_middleware, format_price, format_money, MessageBuilder, get_auth_token, arm_location_request,
    ORDER_STATUS_LABEL_KEYS,
)
from shared import eta_copy
from shared.constants import (
    ORDER_STATUS_ICONS, DEFAULT_STATUS_ICON, DISPLAY_TIMEZONE, ETA_STAGE_ARRIVED, ETA_STAGE_ON_THE_WAY,
    get_delivery_statement,
)
from shared.settings import get_setting
from handlers.base import ORDER_ADDRESS_OUTSIDE_ZONE_CODE, BaseHandler, reply_error
from handlers.products import cart_is_empty, min_order_shortfall, product_handlers

logger = logging.getLogger('handlers')

# Cap on the per-order rows printed under one place. The place TOTAL above them
# is never capped, so a busy office is still told the right amount; this only
# keeps one shared workplace from pushing the orders menu past Telegram's
# 4096-character message limit.
_PLACE_ITEM_LIMIT = 10

# The page My orders last showed, for an order's Back button. The Application has no
# persistence, so after a deploy Back opens page 1.
_ORDERS_PAGE_KEY = 'orders_page'

# The marker the Track screen puts before the first arrival line, by the `eta_stage` the backend publishes. It is all
# the bot adds to `shared.eta_copy.track_lines`, which says the lines (honest-ETA spec 2026-11-03 §4.8).
_ETA_STAGE_ICONS = {ETA_STAGE_ON_THE_WAY: '🚚', ETA_STAGE_ARRIVED: '📍'}


def _orders_page_to_show(query_data, user_data) -> int:
    """A pager button's own page; Back from an order, the page last shown; anything else, page 1."""
    match = re.match(ORDERS_PAGE_PATTERN, query_data or '')
    if match:
        return max(int(match.group(1)), 1)
    if query_data == 'back_to_orders':
        return user_data.get(_ORDERS_PAGE_KEY, 1)
    return 1


def _format_rate(value) -> str:
    """Render an admin-configured rate without inventing precision.

    4.0 -> '4', 2.5 -> '2.5'. Presentation only: the rate itself is never
    computed here, it is echoed from LoyaltyTierConfig.discount_percentage.
    """
    return '%g' % float(value or 0)


# The icon fronting the confirmation screen's payable line. Presentation
# only, same class of constant as the emoji already baked into
# telegram.payment_cash / _card / _business_account — never business data.
# The rail name itself is stated two lines above (telegram.orders.payment_info)
# so the payable line no longer repeats it in a parenthetical; the icon is
# what ties the two lines together instead.
_PAYABLE_ICONS = {
    'cash': '💰',
    'card': '💳',
    'business_account': '🏦',
    'payme': '💳',
}

# The customer's own cancel is refused with a `reason_code` (F5), and the order
# publishes the same code as `customer_actions.cancel.refusal`. The backend's
# `message` is the WEB wording, which sends the customer to the bot link. Inside
# the bot, each code gets its own chat copy instead, pointing to this chat and
# never to a phone. A code missing here (a newer backend) falls back to `message`.
_CANCEL_REFUSED_KEYS = {
    'NOT_CANCELLABLE': 'telegram.orders.cancel_refused.not_cancellable',
    'AWAITING_NEW_DATE': 'telegram.orders.cancel_refused.awaiting_new_date',
    'PAID': 'telegram.orders.cancel_refused.paid',
    'WITH_DRIVER': 'telegram.orders.cancel_refused.with_driver',
}


def _refusal_copy_key(refusal_copy: str | None, reason_code: str | None) -> str | None:
    """This chat's copy for a refused removal. The backend chooses the words once and publishes their id as
    `refusal_copy` (`customer_order_actions.cancel_refusal_copy`: a stale Skip "can no longer be skipped"), and the
    bot shows `telegram.orders.<id>`, the same words as the website in this chat's tone. A payload from before the
    field falls back to the copy by `reason_code`; None when neither names one."""
    if isinstance(refusal_copy, str) and refusal_copy:
        return f'telegram.orders.{refusal_copy}'
    return _CANCEL_REFUSED_KEYS.get(reason_code)


def _cancelling_order_id(query_data) -> int | None:
    """The order id carried by a cancel/confirm callback; ``None`` when absent.

    Absent means a card rendered by a release older than the one that put the
    id on the callback (bare ``cancel_order_confirm_yes``). Tapping one of
    those must TELL the customer, never fall through in silence. ``0`` is
    treated as absent — it is not a real order id.
    """
    for part in str(query_data or '').split('_'):
        if part.isdigit() and int(part):
            return int(part)
    return None


def _checkout_address_id(query_data) -> int | None:
    """The address id carried by a checkout Back callback; ``None`` when absent.

    ``back_to_payment_<address_id>``. Absent means a confirmation card rendered
    by a release older than this one (bare ``back_to_payment``), which the
    handler answers rather than raising on — the same treatment
    :func:`_cancelling_order_id` gives a pre-id cancel card. ``0`` is treated as
    absent; it is not a real address id.
    """
    tail = str(query_data or '').rsplit('_', 1)[-1]
    return int(tail) if tail.isdigit() and int(tail) else None


def _checkout_is_live(user_data) -> bool:
    """The one answer to "is this checkout still live".

    True when both the chosen address and payment method are still in ``user_data``.
    ``confirm_order`` clears them. A restart keeps them (flow_persistence.py), except
    when Redis is down across it, which empties them.
    """
    return bool(user_data.get('selected_address_id') and user_data.get('selected_payment_method'))


def _money(value) -> str:
    """Format an API money value for display, never raising.

    This block is appended to a menu the customer already asked for, so a
    malformed field must degrade to '0' rather than take the whole screen down.
    """
    try:
        return format_price(float(value or 0))
    except (TypeError, ValueError):
        return format_price(0)


def _cod_summary_payload(response) -> dict:
    """Unwrap ``GET /payments/my-cod-summary`` into the summary dict.

    ``APIResponse.data`` is the whole success ENVELOPE (``{'success': …,
    'data': {…}}``), not the payload — same shape the bottles handler unwraps.
    A failed, empty or unexpectedly-shaped response yields ``{}``, which the
    formatter renders as nothing.
    """
    if not response or not getattr(response, 'success', False):
        return {}
    envelope = response.data if isinstance(response.data, dict) else {}
    summary = envelope.get('data')
    return summary if isinstance(summary, dict) else {}


def _build_cod_summary_lines(summary: dict, language: str) -> list:
    """Wallet display (spec §7) for the bottom of the orders menu.

    Two blocks, both derived server-side from the authenticated customer:

    * the CLUSTER block — their linked accounts' unpaid COD total, i.e. "as a
      single customer" (UC1/UC2),
    * the PREPAID CREDIT block — shown to EVERY customer carrying a balance,
      linked or not (B4b; see the gate below for why it is not the cluster's),
      and
    * one PLACE block per grouped address — that workplace's unified open COD
      total with a per-order breakdown naming the coworker each order belongs to
      (approved full in-group transparency; the payload carries names only).

    Emits NOTHING for an unlinked, ungrouped customer with no prepaid credit.

    No HTML escaping: ``orders_menu`` sends its body with no ``parse_mode`` and
    the application sets no ``Defaults(parse_mode=...)``, so this text is plain.
    Escaping would render ``O&#x27;Brien`` — and apostrophes are ordinary in
    Uzbek names and place labels.
    """
    lines = []

    if int(summary.get('cluster_member_count') or 1) > 1:
        lines.append(i18n.get(
            'telegram.payments.cluster_debt_total', language,
            total=_money(summary.get('cluster_delivered_outstanding_amount')),
        ))

    # 🔴 CREDIT IS NOT GATED ON THE CLUSTER; DEBT IS. These are two different
    # facts and they were wrongly sharing one `if`.
    #
    # The CLUSTER DEBT line answers "what do my linked accounts owe together",
    # which is meaningless for one account whose own unpaid orders are already
    # itemised in the list right above — so it stays behind the >1 gate.
    #
    # The CREDIT line is the ONLY place in the bot that reports money the
    # business owes the customer. Before B4a a solo customer's prepaid balance
    # could only come from a driver over-collecting cash at their own door;
    # since B4a a cancelled card/Click order settles as prepaid credit too, so a
    # single-account customer can hold real money here — and under the old gate
    # they could not see it ANYWHERE (owner's ruling, 2026-08-24).
    #
    # Values are cluster-wide already (2b), so a linked customer's block is
    # unchanged. Reuses the key the checkout/cart surfaces render the same
    # balance with.
    prepaid = summary.get('available_prepayment_balance') or 0
    try:
        has_prepaid = float(prepaid) > 0
    except (TypeError, ValueError):
        has_prepaid = False
    if has_prepaid:
        lines.append(i18n.get(
            'telegram.orders.cod_prepaid_balance', language,
            available_balance=_money(prepaid),
        ))
        # The balance never travels without the sentence naming where it can be
        # spent: it is usable on CASH/COD orders only, and a customer shown a
        # bare number that a Click checkout then ignores concludes they were
        # charged twice. Same key the cart screen renders (one fact, one key).
        lines.append(i18n.get('telegram.payments.prepaid_cash_only', language))

    for place in summary.get('places') or []:
        label = place.get('label') or f"#{place.get('place_group_id')}"
        lines.append(i18n.get(
            'telegram.payments.place_debt_total', language,
            label=str(label),
            total=_money(place.get('place_open_cod_debt_total')),
        ))
        for item in (place.get('items') or [])[:_PLACE_ITEM_LIMIT]:
            lines.append("   " + i18n.get(
                'telegram.payments.place_order_line', language,
                order_number=str(item.get('order_number') or '—'),
                member_name=str(item.get('member_name') or '—'),
                amount=_money(item.get('outstanding_amount')),
            ))

    return lines


class OrderHandlers(BaseHandler):
    """Order-related handlers"""

    @staticmethod
    def _build_checkout_payment_methods(available_methods: List[Dict[str, Any]], language: str) -> List[Dict[str, str]]:
        from payment_methods import build_payment_method_buttons

        return build_payment_method_buttons(available_methods, language)

    @staticmethod
    def _order_items_from_cart(cart: Dict[str, Any]) -> List[Dict[str, int]]:
        """The `items` payload — ONE expression, shared by the QUOTE and the ORDER.

        A quote taken for a different basket than the one posted disagrees with
        the charge by construction, so both callers read this.
        """
        return [
            {'product_id': item['product']['id'], 'quantity': item['quantity']}
            for item in (cart.get('cart_items') or [])
        ]

    @staticmethod
    async def _basket_payment_menu(
        client: Any, user_token: str, *, address_id: Optional[int], items: List[Dict[str, int]],
    ) -> Any:
        """The backend's payment menu for this basket at this address; the one fetch every caller shares."""
        response = await client.get_payment_methods(user_token, delivery_address_id=address_id, items=items)
        if not response.success and address_id is not None:
            # Plan E: /payments/methods 400s for an address that is foreign
            # OR NO LONGER EXISTS (business_app/api/payments.py:158-172 ->
            # order_service.py:547-553). That is correct there — a foreign
            # id would leak a stranger's place_active_cod_debt_count — but
            # it must never dead-end a checkout that worked before Plan E.
            # Reachable without malice: the address is deleted between
            # selection and checkout, or Quick Order pre-filled it from a
            # prior order. Retry WITHOUT the address: the place arm simply
            # does not apply for this request, which is exactly the
            # pre-Plan-E behaviour, and the customer still gets a keyboard.
            # This task is UNGATED (E11), so there is no flag to fall back
            # to — the fallback has to be here.
            response = await client.get_payment_methods(user_token, items=items)
        return response

    @staticmethod
    def _payment_method_label(payment_method: str, language: str) -> str:
        """The customer-facing name of a rail. One map, two screens."""
        labels = {
            'cash': i18n.get('telegram.payment_cash', language),
            'card': i18n.get('telegram.payment_card', language),
            'payme': i18n.get('telegram.payment_payme', language),
            'business_account': i18n.get('telegram.payment_business_account', language),
        }
        return labels.get(payment_method, i18n.get('telegram.common.unknown', language))

    @staticmethod
    def _build_estimate_block(
        estimate: Dict[str, Any], payment_method: str, language: str, *, neutral: bool = False,
        as_html: bool = False,
    ) -> str:
        """The one money block both checkout screens render.

        🔴 NOTHING HERE ADDS, MULTIPLIES OR ROUNDS. Every figure is read out of
        `CartService.calculate_cart_estimate`, which already knows the rail, the
        reward and the tier. A second expression of the total is the defect this
        block exists to prevent — see
        tests/integration/test_checkout_total_is_server_authoritative.py.

        Returns "" when there is no quote, so a screen goes QUIET rather than
        showing a number no server stands behind.

        ``neutral=True`` is the payment-method PICKER's shape (owner screenshot
        review): item lines plus the plain, undiscounted total — no discount
        lines and no per-method payable line. The discount is stated on the
        cash BUTTON instead (`_show_payment_picker` decorates it there, off the
        SAME quote), so restating it in the message body would be one fact
        shown twice, and worse, pre-assumes the rail before it is chosen.

        The confirm screen's shape (owner 2026-10-23) reads as one sum: the
        lines, the discounts, then the prepaid balance as a deduction, and "To
        pay" is what is left at the door. The quote's `cod_prepayment` block
        (cash only, `CartService._cod_prepayment_quote`) supplies the deduction,
        the amount to pay and the balance left after the order.

        ``as_html=True`` renders for a ``parse_mode='HTML'`` screen: every line
        is escaped and the "To pay" line is bold.
        """
        pricing = (estimate or {}).get('pricing') or {}
        if not pricing:
            return ""

        lines = []
        for line in (estimate.get('items') or []):
            lines.append("• {name} × {qty} — {amount}".format(
                name=line.get('product_name', ''),
                qty=line.get('quantity', 1),
                amount=format_money(line.get('subtotal'), language),
            ))
            lines.extend(price_line_sub_lines(line, language))

        if not neutral:
            # Subscription → reward → tier. Each is semantically distinct and
            # the customer should see the tier line specifically.
            discount_amount = float(pricing.get('discount_amount') or 0)
            if discount_amount > 0:
                lines.append(i18n.get(
                    'telegram.orders.estimate_discount_line', language,
                    amount=format_price(discount_amount),
                ))
            loyalty_discount = float(pricing.get('loyalty_discount') or 0)
            if loyalty_discount > 0:
                lines.append(i18n.get(
                    'telegram.orders.estimate_reward_line', language,
                    amount=format_price(loyalty_discount),
                ))
            tier_discount = float(pricing.get('tier_discount') or 0)
            if tier_discount > 0:
                lines.append(i18n.get(
                    'telegram.orders.estimate_tier_line', language,
                    tier_name=pricing.get('tier_name') or '',
                    percentage=_format_rate(pricing.get('tier_discount_percentage')),
                    amount=format_price(tier_discount),
                ))

        delivery_fee = float(pricing.get('delivery_fee') or 0)
        if delivery_fee > 0:
            lines.append(i18n.get(
                'telegram.orders.delivery_fee', language,
                amount=format_price(delivery_fee),
            ))

        prepayment = (estimate.get('cod_prepayment') or {}) if not neutral else {}
        prepaid_applied = float(prepayment.get('applied') or 0)
        if prepaid_applied > 0:
            lines.append(i18n.get(
                'telegram.orders.estimate_prepaid_line', language,
                amount=format_price(prepaid_applied),
            ))

        if as_html:
            lines = [html.escape(line, quote=False) for line in lines]
        lines.append("────────────────")
        if neutral:
            total_line = i18n.get(
                'telegram.orders.estimate_neutral_total', language,
                amount=format_price(float(pricing.get('total_before_discount') or 0)),
            )
            lines.append(html.escape(total_line, quote=False) if as_html else total_line)
        else:
            payable_line = i18n.get(
                'telegram.orders.estimate_payable', language,
                icon=_PAYABLE_ICONS.get(payment_method, '💳'),
                amount=format_price(float(
                    prepayment['payable_after'] if prepaid_applied > 0 else pricing.get('final_total') or 0
                )),
            )
            lines.append(f"<b>{html.escape(payable_line, quote=False)}</b>" if as_html else payable_line)
            balance_after = float(prepayment.get('balance_after') or 0)
            if prepaid_applied > 0 and balance_after > 0:
                balance_line = i18n.get(
                    'telegram.orders.estimate_prepaid_balance_after', language,
                    amount=format_price(balance_after),
                )
                lines += ["", html.escape(balance_line, quote=False) if as_html else balance_line]
            thanks = courtesy_thanks(estimate.get('price_courtesy'), language)
            if thanks:
                lines += ["", html.escape(thanks, quote=False) if as_html else thanks]
            # The cash-savings motivator ("pay cash and save N") used to render
            # here on the CARD confirm screen, off `pricing['cod_savings']`.
            # Owner screenshot review: it now lives on the picker's cash
            # BUTTON, one screen earlier where the rail choice is actually
            # made — a screen after that choice is final is not where a "you
            # could have saved" pitch belongs. `telegram.orders.
            # estimate_cod_savings` is therefore unused by this file; its
            # seed row is left in place.

        return "\n".join(lines)

    @staticmethod
    def _cod_restriction_notice(restrictions: Dict[str, Any], language: str) -> str:
        # The cap has two arms (spec 5.5): the orderer's own linked cluster is
        # at the limit ('person'), or the grouped WORKPLACE this order ships to
        # is ('place' — a coworker's unpaid orders). Blaming a customer with a
        # clean personal record for a colleague's debt is wrong, so branch on
        # the discriminator the backend supplies. Payloads without a scope
        # (legacy / no delivery address) keep today's count-based copy.
        if restrictions.get('restriction_scope') == 'place':
            place_key = 'telegram.orders.cod_restricted_place'
            place_notice = i18n.get(
                place_key,
                language,
                place_active_cod_debt_count=restrictions.get('place_active_cod_debt_count') or 0,
            )
            # The place key is NEW and is seeded by its own script, so any
            # environment where that script has not run renders the humanised
            # key — the literal English debug text "Cod restricted place", in
            # all three languages, to a paying customer at checkout. The two
            # keys below predate 2b and ship with the base seed, so degrade to
            # them instead: less specific copy, but never raw text. Deliberately
            # a RENDER check, not a seeded-key lookup, so it also catches a row
            # that exists but is empty/blank-seeded.
            if place_notice and place_notice != i18n.humanised_missing_key(place_key):
                return place_notice
        elif restrictions.get('restriction_scope') == 'person':
            # Task 30A: the COUNT is not actionable — a customer cannot
            # "reduce" a count directly — the AMOUNT is, so a genuine
            # person-arm block names the customer's OWN balance against the
            # live threshold. Unlike the place arm above this is the
            # customer's own money, so stating it never crosses the spec §7
            # privacy boundary.
            net_debt_total = restrictions.get('cluster_net_open_cod_debt_total')
            if net_debt_total is not None:
                person_key = 'telegram.orders.cod_restricted_person'
                person_notice = i18n.get(
                    person_key,
                    language,
                    net_debt_total=format_price(net_debt_total),
                    threshold=format_price(get_setting("COD_DEBT_AMOUNT_THRESHOLD")),
                )
                # Same unseeded-key guard as the place key above: this key is
                # NEW, so an environment where its seed has not run degrades
                # to the always-seeded count-based copy below instead of
                # leaking raw English.
                if person_notice and person_notice != i18n.humanised_missing_key(person_key):
                    return person_notice
        active_debt_count = restrictions.get('active_cod_debt_count') or 0
        if active_debt_count:
            return i18n.get(
                'telegram.orders.cod_restricted_has_debts',
                language,
                active_debt_count=active_debt_count,
            )
        return i18n.get('telegram.orders.cod_restricted_unavailable', language)

    @staticmethod
    def _delivery_statement_block(order: Dict[str, Any], language: str) -> str:
        """The delivery statement for an order-placed screen: plain text, the
        constant's whole sentences. Only when the backend published
        `show_delivery_statement` as True on the order (a missing key means
        no): the bot never works out which order gets it. Removed when
        customers see their own delivery window (honest-ETA phase 3)."""
        if order.get('show_delivery_statement') is not True:
            return ""
        return "\n\n" + " ".join(get_delivery_statement(language))

    @staticmethod
    def _build_cod_prepayment_brief(cart: Dict[str, Any], order_total: float, language: str) -> str:
        """Build a short COD prepayment summary for post-order success message."""
        cod_prepayment = (cart or {}).get('cod_prepayment') or {}
        available_balance = float(cod_prepayment.get('available_balance') or 0)
        if available_balance <= 0:
            return ""

        normalized_order_total = float(order_total or 0)
        potential_applied = float(
            cod_prepayment.get('potential_applied_amount')
            or min(available_balance, normalized_order_total)
        )
        potential_applied = max(0.0, min(potential_applied, normalized_order_total))
        if potential_applied <= 0:
            return ""

        payable_after = max(0.0, normalized_order_total - potential_applied)
        return i18n.get(
            'telegram.orders.cod_prepayment_applied',
            language,
            potential_applied=format_price(potential_applied),
            payable_after=format_price(payable_after),
        )

    async def orders_menu(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show one page of the user's orders"""
        try:
            user = await user_middleware(update)
            if not user:
                return

            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)
            page = _orders_page_to_show(getattr(update.callback_query, 'data', None), context.user_data)

            # Get user token
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                # Orders per page: the admin's TELEGRAM_ORDERS_PAGE_SIZE (owner's 10, 2026-10-22), read per screen.
                per_page = get_setting("TELEGRAM_ORDERS_PAGE_SIZE")
                response = await client.get_user_orders(user_token, page=page, per_page=per_page)
                if response.success:
                    last_page = (response.data.get('data', {}).get('pagination') or {}).get('pages') or 1
                    if page > last_page:
                        # A page past the end (a stale Next): the last page, never "no orders".
                        page = last_page
                        response = await client.get_user_orders(user_token, page=page, per_page=per_page)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                payload = response.data.get('data', {})
                orders = payload.get('orders', [])
                pagination = payload.get('pagination') or {}
                context.user_data[_ORDERS_PAGE_KEY] = page

                # Wallet block (spec §7). Best-effort: the customer asked for
                # their orders, so a failing/slow/misshapen summary must degrade
                # to today's screen rather than take the menu down.
                summary_lines = []
                if orders:
                    try:
                        cod_response = await client.get_my_cod_summary(user_token)
                        summary_lines = _build_cod_summary_lines(
                            _cod_summary_payload(cod_response), language
                        )
                    except Exception as cod_error:
                        logger.warning(f"COD summary skipped for user {user_id}: {cod_error}")

            if not orders:
                no_orders_text = i18n.get('telegram.orders.no_orders', language)

                if update.callback_query:
                    # The shared helper is the SSOT for "Telegram refused the
                    # edit": it treats "message is not modified" as success and
                    # replaces a bubble it cannot edit. The hand-rolled copy
                    # that used to live here only knew the first of those. An
                    # edit carries no menu: the bottom keyboard is the way on.
                    await self._edit_or_replace_callback_message(update.callback_query, no_orders_text)
                    await self._ack(update.callback_query)
                else:
                    await send_menu_keyboard(
                        context.bot, update.effective_chat.id, update.effective_user.id,
                        no_orders_text, language,
                    )
                return

            # Show orders list
            orders_text = i18n.get(
                'telegram.orders.your_orders', language, count=pagination.get('total', len(orders)),
            ) + "\n\n"
            if summary_lines:
                orders_text += "\n".join(summary_lines)
            keyboard = OrderKeyboards.order_list(
                orders, language, page=page,
                has_prev=bool(pagination.get('has_prev')), has_next=bool(pagination.get('has_next')),
            )

            if update.callback_query:
                await self._edit_or_replace_callback_message(
                    update.callback_query, orders_text, reply_markup=keyboard,
                )
                await self._ack(update.callback_query)
            else:
                await update.message.reply_text(
                    text=orders_text,
                    reply_markup=keyboard
                )

            logger.info(f"Orders menu shown to user {user_id}")

        except Exception as e:
            await self._handle_error(update, exc=e, operation="orders_menu")

    async def order_details(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int | None = None,
        *, deep_link: bool = False,
    ):
        """Show order details.

        ``order_id`` may be passed explicitly (e.g. when re-dispatched from
        another handler); otherwise it is parsed from the callback data. This
        avoids mutating the immutable ``CallbackQuery.data`` to re-route.

        ``deep_link`` is a `/start order_<id>` link (spec 2026-10-27 §16 M5): the
        screen goes out as a new message, and an order this account does not own
        (404) is answered "not found" with the main menu.
        """
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)
            unknown_text = i18n.get('telegram.common.unknown', language)

            # Extract order ID (parse from callback data only when not supplied)
            if order_id is None:
                order_id = int(query.data.split('_')[1])

            # Get order details
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.get_order(user_token, order_id)
                if not response.success:
                    if deep_link and response.status_code == 404:
                        await send_menu_keyboard(
                            context.bot, update.effective_chat.id, user_id,
                            i18n.get('telegram.deep_link.not_found', language), language,
                        )
                        return
                    await self._handle_api_error(update, response.error, language)
                    return

                order = response.data['data']['order']
                delivery = response.data['data']['delivery']

            # Format order details
            details_text = MessageBuilder.build_order_summary(order, language, include_payment=True)
            logger.info(f"order_details handler: details_text: {details_text}")

            # Add order items if available. A free loyalty-reward line (is_reward)
            # for a purchased product is merged into that product's line as a
            # "+N free 🎁" bonus; a reward product not otherwise purchased is shown
            # as its own "🎁 … free" line — clearer than a duplicate product row.
            if order.get('order_items'):
                details_text += f"\n\n📋 {i18n.get('telegram.orders.items_header', language)}:\n"
                items = order['order_items']
                free_suffix = i18n.get('telegram.loyalty.free_suffix', language)
                free_by_pid = {}
                for it in items:
                    if it.get('is_reward'):
                        pid = it.get('product_id')
                        free_by_pid[pid] = free_by_pid.get(pid, 0) + (it.get('quantity') or 0)
                paid_pids = {it.get('product_id') for it in items if not it.get('is_reward')}
                for it in items:
                    if it.get('is_reward'):
                        continue
                    bonus = free_by_pid.get(it.get('product_id'), 0)
                    suffix = f" (+{bonus} {free_suffix} 🎁)" if bonus else ""
                    details_text += f"• {it.get('product_name', unknown_text)} x{it.get('quantity', 1)}{suffix}\n"
                    details_text += f"  💰 {format_money(it.get('total_price', 0), language)}\n"
                    for sub in price_line_sub_lines(it, language):
                        details_text += f"{sub}\n"
                standalone = {}
                for it in items:
                    if it.get('is_reward') and it.get('product_id') not in paid_pids:
                        pid = it.get('product_id')
                        standalone[pid] = standalone.get(pid, 0) + (it.get('quantity') or 0)
                for pid, qty in standalone.items():
                    name = next((i.get('product_name', unknown_text) for i in items if i.get('product_id') == pid), unknown_text)
                    details_text += f"• 🎁 {name} x{qty} — {free_suffix}\n"

            # Pay, the removal and Reorder are the backend's published answers; the bot checks no status itself.
            pay = published_pay(order)
            cancel = published_cancel(order)
            if pay and pay.get('deadline_label'):
                # The backend's finished sentence ("The payment link is valid until 09:00
                # tomorrow."); the bot adds no words.
                details_text += f"\n⏳ {pay['deadline_label']}"

            details_text = escape_markdown(details_text, version=2)

            # Add delivery info if available
            if order.get('delivery_address'):
                # Make order delivery address title bold.
                delivery_address = order['delivery_address']
                details_text += (
                    f"\n{escape_markdown(i18n.get('telegram.orders.delivery_info', language), version=2)}:\n"
                    f"{address_block_markdown_v2(delivery_address.get('title') or unknown_text, delivery_address.get('full_address'))}"
                )

            keyboard = OrderKeyboards.order_details(
                order_id, order.get('status', ''), language, pay=pay, cancel=cancel, reorder=published_reorder(order),
            )

            logger.info(f"order_details handler: details_text after escaping: {details_text}")
            await self._show(
                update,
                details_text,
                reply_markup=keyboard,
                parse_mode=constants.ParseMode.MARKDOWN_V2,
            )
            await self._ack(query)

            logger.info(f"Order {order_id} details shown to user {user_id}")

        except Exception as e:
            await self._handle_error(update, exc=e, operation="order_details")

    async def cancel_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """An order's removal: draw its confirmation, or route the answer (spec 2026-10-27 §5.3).

        Every button the flow draws carries the order id (it has to survive a
        redeploy), and ``^cancel_order_\\d+`` (telegram_bot/bot.py) claims them
        all, so the decision is dispatched here rather than by the wiring:

        * a write (``…_confirm_yes_<via>``, ``…_skip_<reason|none>``) goes to
          :meth:`remove_order`;
        * ``…_confirm_no`` keeps the order and goes back to it;
        * the bare ``cancel_order_<id>``, and a legacy ``…_confirm_yes`` that
          named no ``via``, re-read the order and draw its confirmation from the
          published removal. Nothing is written without the ``via`` the screen
          showed.
        """
        try:
            query = update.callback_query
            data = query.data or ''

            removal = parse_order_remove_callback(data)
            if removal is not None:
                order_id, via, reason_code = removal
                await self.remove_order(update, context, order_id, via, reason_code)
                return
            if 'confirm_no' in data:
                await self.cancel_order_confirm_no(update, context)
                return

            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)
            order_id = _cancelling_order_id(data)
            if not order_id:
                await self._cancel_confirmation_expired(update, context, language)
                return

            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.get_order(user_token, order_id)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                order = (response.data.get('data') or {}).get('order') or {}

            cancel = published_cancel(order)
            if cancel is None:
                # The order moved on since its Cancel was drawn: say why, in this chat's words.
                closed = (order.get('customer_actions') or {}).get('cancel') or {}
                refused_key = (
                    _refusal_copy_key(closed.get('refusal_copy'), closed.get('refusal'))
                    or _CANCEL_REFUSED_KEYS['NOT_CANCELLABLE']
                )
                await self._edit_or_replace_callback_message(
                    query, i18n.get(refused_key, language),
                    reply_markup=OrderKeyboards.order_tracking(order_id, language),
                )
                await self._ack(query)
                return

            await self._edit_or_replace_callback_message(
                query,
                cancel.get('confirm_text') or i18n.get('telegram.orders.cancel_confirm', language),
                reply_markup=OrderKeyboards.remove_confirmation(order_id, cancel, language),
            )
            await self._ack(query)

        except Exception as e:
            await self._handle_error(update, exc=e, operation="cancel_order")

    async def remove_order(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int, via: str,
        reason_code: str | None,
    ) -> None:
        """Write the removal the confirmation showed: `POST /orders/<id>/cancel` with its `via`.

        200: the backend's sentence ("Skipped. Your next delivery is …"), then the
        subscription the order belongs to, or the orders list. 409 (the screen went
        stale): the backend's "This changed", then the order as it stands now. A
        coded refusal replaces the confirmation with this chat's copy for the
        `refusal_copy` it carries (by `reason_code` for an older backend), so
        nothing stale is left to tap.
        """
        try:
            query = update.callback_query
            language = await i18n.get_user_language(update.effective_user.id)

            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.cancel_order(
                    user_token, order_id, expected_via=via, reason_code=reason_code,
                )

            if response.success:
                body = response.data or {}
                await self._ack(query, body.get('message'))
                subscription_id = ((body.get('data') or {}).get('order') or {}).get('subscription_id')
                if subscription_id:
                    from handlers.subscriptions import subscription_handlers

                    await subscription_handlers.subscription_details(
                        update, context, subscription_id=subscription_id,
                    )
                else:
                    await self.orders_menu(update, context)
                return

            if response.status_code == 409:
                await reply_error(update, response.error, show_alert=True)
                await self.order_details(update, context, order_id=order_id)
                return

            reason = self._response_reason_code(response)
            if reason is None:
                await self._handle_api_error(update, response.error, language)
                return

            # The backend refused the customer's own cancel (F5). A card drawn
            # while the order was still theirs to cancel lands here once it has
            # moved on: order 1277's was tapped after its delivery failed. The
            # refusal replaces the stale confirmation, so it stays readable and
            # leaves nothing stale to tap again, only the Track screen's way
            # back: to the order, whose fresh read offers no Cancel, or to the
            # list. A code with no chat copy here (a newer backend) shows the
            # backend's `message` the same way, never as a toast: Telegram
            # refuses a callback answer over 200 characters, and the web
            # wording with the bot link runs past it.
            refused_key = _refusal_copy_key(self._response_detail(response, 'refusal_copy'), reason)
            text = i18n.get(refused_key, language) if refused_key else response.error
            await self._edit_or_replace_callback_message(
                query, text, reply_markup=OrderKeyboards.order_tracking(order_id, language),
            )
            await self._ack(query)

        except Exception as e:
            await self._handle_error(update, exc=e, operation="remove_order")

    async def _cancel_confirmation_expired(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str
    ) -> None:
        """A Yes/No tap whose callback carries no order id: say so, then move on.

        Only a card rendered by a release older than the one that put the id on
        the callback can reach this. The old code answered such a tap with an
        empty ``query.answer()`` and returned, so the card stayed on screen
        looking live and every later tap did exactly as little — the customer had
        no way to tell it was broken. Re-rendering their orders replaces the dead
        card with a screen whose buttons work.
        """
        await reply_error(update, i18n.get('telegram.error.generic', language))
        logger.info(
            "Cancel confirmation carried no order id (card predates this release) "
            "for user %s; returning them to the orders list",
            getattr(update.effective_user, 'id', None),
        )
        await self.orders_menu(update, context)

    async def cancel_order_confirm_yes(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """A Yes on a card from before the order id rode the callback (bare ``cancel_order_confirm_yes``).

        It names no order and no ``via``, so it writes nothing: the customer is
        told, and taken to their orders, whose Cancel draws a fresh confirmation.
        """
        try:
            language = await i18n.get_user_language(update.effective_user.id)
            await self._cancel_confirmation_expired(update, context, language)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="cancel_order_confirm_yes")

    async def cancel_order_confirm_no(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Keep the order (``cancel_order_<id>_confirm_no``): back to its details.

        The id comes off the callback data; a card that carries none predates
        it and is answered as expired.
        """
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            order_id = _cancelling_order_id(query.data)
            if not order_id:
                await self._cancel_confirmation_expired(update, context, language)
                return

            # Return to order details (pass the id explicitly — never mutate
            # the immutable CallbackQuery.data).
            await self.order_details(update, context, order_id=order_id)

        except Exception as e:
            await self._handle_error(update, exc=e, operation="cancel_order_confirm_no")

    async def track_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show order tracking information with visual timeline"""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            # Extract order ID from callback data (format: track_order_123)
            order_id = int(query.data.split('_')[2])

            # Get order tracking details from API
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.track_order(user_token, order_id)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                tracking_data = response.data.get('data', {})
                order = tracking_data.get('order', {})
                delivery = tracking_data.get('delivery', {})
                timeline = tracking_data.get('timeline', [])

            status_icons = ORDER_STATUS_ICONS

            # Status labels mapping: the one map the order detail line reads too. It
            # names `awaiting_new_date`, the step the backend marks current while a
            # failed delivery waits for a new date (F15); this loop only renders it.
            status_labels = {
                status: i18n.get(key, language) for status, key in ORDER_STATUS_LABEL_KEYS.items()
            }

            # Build tracking message header
            tracking_text = f"📍 *{i18n.get('telegram.orders.tracking_title', language)}*\n\n"
            # Legacy Markdown, like this whole screen: an order number's two underscores would turn its middle italic.
            order_number = escape_markdown(str(order.get('order_number', order_id)), version=1)
            tracking_text += f"🔢 {i18n.get('telegram.order.number', language, order_number)}\n\n"

            # Build visual timeline
            tracking_text += f"━━━ {i18n.get('telegram.orders.timeline', language)} ━━━\n"

            if timeline:
                for entry in timeline:
                    status = entry.get('status', 'unknown')
                    timestamp = entry.get('timestamp', '')
                    is_current = entry.get('is_current', False)
                    notes = entry.get('notes', '')

                    # Format timestamp for display (convert UTC → display timezone)
                    formatted_time = ''
                    if timestamp:
                        try:
                            from datetime import datetime
                            from zoneinfo import ZoneInfo
                            dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                            dt_local = dt.astimezone(ZoneInfo(DISPLAY_TIMEZONE))
                            formatted_time = dt_local.strftime('%d %b %H:%M')
                        except (ValueError, TypeError) as e:
                            logger.warning(f"Failed to parse order timestamp '{timestamp}': {e}")
                            formatted_time = timestamp[:16] if len(timestamp) > 16 else timestamp

                    icon = status_icons.get(status, '📋')
                    label = status_labels.get(status, status.replace('_', ' ').title())

                    # Mark current status
                    if is_current:
                        tracking_text += f"🔵 {formatted_time} - {label} ← {i18n.get('telegram.orders.current_status', language)}\n"
                    else:
                        tracking_text += f"✅ {formatted_time} - {label}\n"

                    if notes:
                        tracking_text += f"   ({escape_markdown(str(notes), version=1)})\n"
            else:
                # Fallback if no timeline data
                current_status = order.get('status', 'pending')
                icon = status_icons.get(current_status, '📋')
                label = status_labels.get(current_status, current_status)
                tracking_text += f"{icon} {label}\n"

            tracking_text += "\n"

            # What the customer is told about the arrival: the `eta_*` fields the backend published, said by
            # `eta_copy.track_lines`. The bot adds only the stage's marker, before the first line.
            eta_stage = tracking_data.get('eta_stage')
            eta_lines = eta_copy.track_lines(
                i18n.renderer(language),
                stage=eta_stage,
                minutes_left=tracking_data.get('eta_minutes_left'),
                by_time=tracking_data.get('eta_by_time'),
                attribution=tracking_data.get('eta_attribution'),
            )
            if eta_lines:
                # A stage `track_lines` speaks for before the bot has a marker for it shows its lines unmarked.
                icon = _ETA_STAGE_ICONS.get(eta_stage)
                marked = [f"{icon} {eta_lines[0]}" if icon else eta_lines[0], *eta_lines[1:]]
                tracking_text += "\n".join(marked) + "\n"

            # Create back button (use order_tracking keyboard for tracking view)
            keyboard = OrderKeyboards.order_tracking(order_id, language)

            await self._edit_or_replace_callback_message(
                query, tracking_text, reply_markup=keyboard, parse_mode='Markdown',
            )
            await self._ack(query)

            logger.info(f"Order {order_id} tracking with timeline shown to user {user_id}")

        except Exception as e:
            await self._handle_error(update, exc=e, operation="track_order")

    async def checkout_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle checkout process"""
        # Quick Order / reorder hand these over for exactly ONE checkout render,
        # so they are consumed here, before any early return (auth error,
        # addresses API error, no addresses) can strand them for the next,
        # plain cart checkout.
        quick_order_address_id = context.user_data.pop('quick_order_address_id', None)
        checkout_source = context.user_data.pop('checkout_source', 'cart')
        try:
            user = await user_middleware(update)
            if not user:
                return

            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            # Get user's addresses
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.get_user_addresses(user_token)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                addresses = response.data.get('data', {}).get('addresses', [])

            # Store addresses for display in order confirmation
            context.user_data['checkout_addresses'] = {
                addr['id']: {'title': addr.get('title', ''), 'full_address': addr.get('full_address', '')}
                for addr in addresses
            }

            if not addresses:
                # One tap: the location keyboard rides THIS message instead of
                # an inline card whose only real button led to the same prompt.
                # The pin is a conversation ENTRY POINT (telegram_bot/bot.py),
                # so it starts the address flow rather than falling through to
                # the group-0 catch-all and being filed as a support ticket —
                # but only because `arm_location_request` below marks this pin
                # as one the bot actually asked for.
                add_address_text = i18n.get('telegram.orders.no_address_prompt', language)
                keyboard = ProfileKeyboards.location_request(
                    language,
                    extra_rows=(
                        i18n.get('telegram.address.enter_manually_button', language),
                        i18n.get('telegram.cancel', language),
                    ),
                )
                await arm_location_request(context, update.effective_user.id)

                # Read by the address flow on save to route back into checkout
                # instead of dumping the customer on the main menu with a full
                # cart (profile.py:2640-2649).
                context.user_data['address_flow_origin'] = 'checkout'

                if update.callback_query:
                    await self._ack(update.callback_query)
                    await update.callback_query.message.reply_text(
                        text=add_address_text,
                        reply_markup=keyboard,
                    )
                else:
                    await update.message.reply_text(
                        text=add_address_text,
                        reply_markup=keyboard,
                    )
                return

            # Two quick-order sources hand over an address:
            #   * 'reorder' (Repeat last, Order again): the order's
            #     own saved address goes straight to the payment picker, whatever
            #     the address count; the customer reaches the others through
            #     Change address on the confirmation screen. If that address is
            #     no longer saved, the regular flow below runs: never another
            #     address in its place.
            #   * 'quick_order' (Your usual): the implicit address (prior order
            #     / default). One address total skips the card; several show a
            #     confirmation card so they can verify or change it.
            # Either hand-over counts only for an address the delivery zone
            # accepts (the backend's `in_delivery_zone`, zone-refusal plan
            # 2026-12-14 §3); otherwise the regular flow below runs, whose
            # picker and card tag that address and never offer it.
            handed_over = next((a for a in addresses if a.get('id') == quick_order_address_id), None)
            if (
                checkout_source == 'reorder'
                and handed_over is not None
                and not address_zone_refused(handed_over)
            ):
                await self._show_payment_picker(update, context, quick_order_address_id)
                return
            # Pick the auto-selected address (preferring the implicit one if it
            # still exists; otherwise fall back to the first).
            selected_address = handed_over or addresses[0]
            if (
                checkout_source == 'quick_order'
                and quick_order_address_id
                and not address_zone_refused(selected_address)
            ):
                if len(addresses) == 1:
                    # Single address — no confirmation, go directly to payment.
                    await self._show_payment_picker(update, context, selected_address['id'])
                    return
                # Multiple addresses — show confirmation with the auto-selected
                # one. Back button returns to the products menu (origin of the
                # Quick Order flow), not to the (probably empty) cart view.
                await self._show_address_confirmation(
                    update, context, selected_address, language,
                    back_callback='menu_products',
                    show_change=True,
                )
                return

            # Regular checkout-from-cart flow.
            if len(addresses) == 1:
                await self._show_address_confirmation(
                    update, context, addresses[0], language,
                    back_callback='back_to_cart',
                )
                return

            # Multi-address picker (regular flow).
            address_text = i18n.get('telegram.orders.select_address', language)
            keyboard = OrderKeyboards.delivery_addresses(addresses, language)

            if update.callback_query:
                await self._edit_or_replace_callback_message(
                    update.callback_query, address_text, reply_markup=keyboard,
                )
                await self._ack(update.callback_query)
            else:
                await update.message.reply_text(
                    text=address_text,
                    reply_markup=keyboard
                )

        except Exception as e:
            await self._handle_error(update, exc=e, operation="checkout_handler")

    async def address_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle address selection — extract id then defer to _show_payment_picker."""
        try:
            query = update.callback_query
            address_id = int(query.data.split('_')[1])
            await self._show_payment_picker(update, context, address_id)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="address_handler")

    async def zone_refused_address(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """`zone_refused_address`: a saved address the delivery zone refuses, tapped in any picker that tags it
        (checkout, the duplicate-address prompt, the subscription pickers; `keyboards.zone_refused_button`). An alert
        saying so, and nothing else: the picker stays as it is, so the customer chooses another address or adds one."""
        language = await i18n.get_user_language(update.effective_user.id)
        await reply_error(update, i18n.get('telegram.orders.address_outside_delivery_zone', language), show_alert=True)

    async def checkout_change_address(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Leave the auto-selected address behind and show the full picker.

        The Your-usual card and the order confirmation screen both lead here;
        each names one address and this is how a customer reaches the others.
        It drops the handoff keys and re-enters ``checkout_handler``, which
        shows the picker for several addresses or the card for one. Dropping
        the handoff keys FIRST is load-bearing — checkout_handler would
        otherwise consume them and re-render the very card the customer is
        trying to escape.
        """
        try:
            context.user_data.pop('quick_order_address_id', None)
            context.user_data.pop('checkout_source', None)
            await self.checkout_handler(update, context)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="checkout_change_address")

    async def _show_address_confirmation(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        address: Dict[str, Any],
        language: str,
        *,
        back_callback: str,
        show_change: bool = False,
    ) -> None:
        """Render the 'Deliver to this address?' confirmation card.

        Shown either when the user has only one saved address (single-address
        auto-skip) or when a Quick Order auto-selected one of several
        addresses. `back_callback` controls where Back navigates — for the
        cart-driven flow it's 'back_to_cart'; for Quick Order it's the
        products menu, since that's the screen the user actually came from.

        `show_change` adds the 'Change address' button. It belongs only on the
        Quick Order variant: with a single saved address there is nothing to
        change to, and the button would dead-end on the same address.

        An address the delivery zone refuses (the backend's `in_delivery_zone`)
        is named under `telegram.orders.address_outside_delivery_zone` instead of
        "Delivering to", and its keyboard has no Yes (`single_address_confirm`).
        """
        title = address.get('title') or i18n.get('telegram.address.default_title', language)
        if address_zone_refused(address):
            label = i18n.get('telegram.orders.address_outside_delivery_zone', language)
        else:
            label = i18n.get('telegram.checkout.delivering_to', language)
        address_text = (
            f"{escape_markdown(label, version=2)}\n"
            f"{address_block_markdown_v2(title, address.get('full_address'))}"
        )
        keyboard = OrderKeyboards.single_address_confirm(
            address, language, back_callback=back_callback, show_change=show_change,
        )

        if update.callback_query:
            await self._edit_or_replace_callback_message(
                update.callback_query, address_text,
                reply_markup=keyboard, parse_mode=constants.ParseMode.MARKDOWN_V2,
            )
            await self._ack(update.callback_query)
        else:
            await self._reply_markdown_or_plain(
                update.message, address_text, keyboard,
                parse_mode=constants.ParseMode.MARKDOWN_V2,
            )

    async def _lookup_address(self, update, context, address_id) -> dict:
        """One address, by id, from the customer's own list.

        Best-effort by design: this only supplies the NAME shown on screen, and
        a lookup failure must not take down a checkout that is otherwise
        perfectly able to proceed on the id alone.
        """
        try:
            async with api_client as client:
                token = await get_auth_token(update, context, client)
                if not token:
                    return {}
                response = await client.get_user_addresses(token)
            if not response.success:
                return {}
            payload = response.data or {}
            addresses = (payload.get('data') or payload).get('addresses') or []
            for address in addresses:
                if address.get('id') == address_id:
                    return address
        except Exception as e:
            logger.warning("Could not re-read address %s: %s", address_id, e)
        return {}

    async def _show_payment_picker(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        address_id: int,
    ) -> None:
        """Render the payment-method picker for the given address_id.

        Used by both the regular address_handler (user tapped an address) and
        the Quick Order flow (address auto-selected from prior order). Stores
        selected_address_id in context so confirm_order can read it later.
        """
        user_id = update.effective_user.id
        language = await i18n.get_user_language(user_id)

        # Persist the selected address + its display info for downstream steps.
        context.user_data['selected_address_id'] = address_id
        address_map = context.user_data.get('checkout_addresses', {})
        address_info = address_map.get(address_id, {})
        # The ID rides the callback and survives anything; this MAP does not, and
        # it is the only thing that names the address. Empty strings here make
        # the confirmation screen print "Delivery address:" and then nothing, so
        # the customer is asked to confirm an order without being shown where it
        # is going. Re-read the one address instead of carrying a blank forward.
        # tests/telegram_bot/test_checkout_address_and_rescue.py
        if not address_info:
            address_info = await self._lookup_address(update, context, address_id)
        context.user_data['selected_address_title'] = address_info.get('title', '')
        context.user_data['selected_address_full'] = address_info.get('full_address', '')

        async with api_client as client:
            user_token = await get_auth_token(update, context, client)
            if not user_token:
                await self._handle_auth_error(update, language)
                return

            selected_address_id = context.user_data.get('selected_address_id')
            # The menu is asked for THIS basket (spec 2026-11-18 §6.4): the same lines the quote and the order
            # post, so a basket with a pump is offered only the ways it may be paid. The bot decides none of it.
            cart_resp = await client.get_cart(user_token)
            if not cart_resp.success:
                await self._show_picker_failure(update, cart_resp, language, operation="payment_picker_cart")
                return
            cart_payload = (cart_resp.data or {}).get("data", {}).get("cart") or {}
            basket_items = self._order_items_from_cart(cart_payload)
            response = await self._basket_payment_menu(
                client, user_token, address_id=selected_address_id, items=basket_items,
            )
            if not response.success:
                await self._show_picker_failure(update, response, language, operation="payment_picker_methods")
                return

            payment_payload = response.data.get('data', {})
            payment_methods = self._build_checkout_payment_methods(
                payment_payload.get('available_methods', []),
                language,
            )

            # THE PICKER IS DRAWN BEFORE THE METHOD IS CHOSEN (spec 2026-10-09 D5), so its basket is
            # quoted with NO method: the catalogue, which for a contract customer is not any method's
            # contract price. The same quote's `cod_savings` decorates the cash button below. Quoted
            # only when cash is on offer, as before, since only the cash button reads it.
            picker_estimate = None
            if basket_items and any(button["type"] == "cash" for button in payment_methods):
                estimate_resp = await client.estimate_cart(
                    user_token,
                    {
                        "items": basket_items,
                        "delivery_address_id": selected_address_id,
                    },
                )
                if estimate_resp.success:
                    picker_estimate = (estimate_resp.data or {}).get("data")

        # Pre-select the business-account default (Plan 3): if the API flags a
        # default method for this cart, seed it so the customer sees it chosen.
        # A manual tap still overrides via payment_handler.
        default_method = next(
            (
                str(m.get('method'))
                for m in payment_payload.get('available_methods', [])
                if m.get('is_default')
            ),
            None,
        )
        if default_method:
            context.user_data['selected_payment_method'] = default_method

        restrictions = payment_payload.get("payment_restrictions") or {}
        if not payment_methods:
            # Nothing this basket may be paid with (spec 2026-11-18 §6.9 [A14] [C29]): the way on, ✏️ Edit, and
            # nothing else. No method is on offer, so none stays chosen.
            context.user_data.pop("selected_payment_method", None)
            await self._show_no_payment_method(update, language)
            return

        payment_text = i18n.get('telegram.orders.select_payment', language)
        # Owner screenshot review: the message body stays NEUTRAL now (basket
        # plus the plain total, no rail assumed) — the discount moved onto the
        # cash BUTTON below, so this is `neutral=True`, never the confirm
        # screen's discounted rendering.
        cash_block = self._build_estimate_block(picker_estimate, 'cash', language, neutral=True)
        if cash_block:
            payment_text += "\n\n" + cash_block
        if restrictions.get('cod_restricted'):
            payment_text += "\n\n" + self._cod_restriction_notice(restrictions, language)

        # The cash button carries the discount suffix ("−3% 🏷") off the SAME
        # quote the neutral block above just rendered — never re-derived. A
        # Bronze/ineligible customer or a failed estimate leaves `tier_discount`
        # at 0, so the button stays plain with no suffix and no stray
        # separator.
        picker_pricing = (picker_estimate or {}).get('pricing') or {}
        # `cod_savings` is what moving to cash would take off THIS quote; the rate is the cash tier's.
        # The backend takes the tier off the basket's paid lines that are not accessories, so a
        # basket of accessories only is quoted a `cod_savings` of 0 (and no rate): no suffix.
        cod_savings = float(picker_pricing.get('cod_savings') or 0)
        if cod_savings > 0:
            percentage = _format_rate(picker_pricing.get('tier_discount_percentage'))
            for method in payment_methods:
                if method['type'] == 'cash':
                    method['name'] = f"{method['name']} −{percentage}% 🏷"
                    break

        keyboard = OrderKeyboards.payment_methods(payment_methods, language)

        query = update.callback_query
        if query:
            await self._edit_or_replace_callback_message(
                query, payment_text, reply_markup=keyboard,
            )
            await self._ack(query)
        else:
            await update.message.reply_text(payment_text, reply_markup=keyboard)

    async def _show_no_payment_method(self, update: Update, language: str) -> None:
        """The picker when the backend offers this basket no way to pay: `telegram.orders.no_payment_method_for_order`
        with ✏️ Edit, and nothing else. Never the cash-debt notice, whatever `payment_restrictions` says (controller
        ruling, Task 31 fix round 1): that copy names cash, card and the debt in so'm, and offers a card button this
        screen does not have. Customer copy names no way to pay, no reason and no figure."""
        edit_label = i18n.get("telegram.order.edit", language)
        text = i18n.get("telegram.orders.no_payment_method_for_order", language, edit_label=edit_label)
        keyboard = OrderKeyboards.no_payment_method(language)
        query = update.callback_query
        if query:
            await self._edit_or_replace_callback_message(query, text, reply_markup=keyboard)
            await self._ack(query)
        else:
            await update.message.reply_text(text, reply_markup=keyboard)

    async def _show_picker_failure(self, update: Update, response: Any, language: str, *, operation: str) -> None:
        """A failed cart or menu read at the payment step: the seeded `telegram.error.generic`, never the client's
        transport text ('HTTP 502', 'Connection failed …'), which goes to the log (`_ack_failed_call`). A tap and a
        message alike: `reply_error` answers both."""
        await self._ack_failed_call(update, response, language, operation=operation)

    async def payment_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle payment method selection"""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            # Extract payment method
            payment_method = query.data.split('_', 1)[1]

            # Store payment method
            context.user_data['selected_payment_method'] = payment_method

            # Show order confirmation
            await self._show_order_confirmation(update, context)

        except Exception as e:
            await self._handle_error(update, exc=e, operation="payment_handler")

    async def cancel_checkout(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Cancel checkout from order confirmation screen."""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            # Clear only checkout-related selections and keep unrelated context.
            context.user_data.pop('selected_address_id', None)
            context.user_data.pop('selected_address_title', None)
            context.user_data.pop('selected_address_full', None)
            context.user_data.pop('selected_payment_method', None)
            context.user_data.pop('checkout_addresses', None)
            context.user_data.pop('checkout_source', None)
            context.user_data.pop('quick_order_address_id', None)
            context.user_data.pop('selected_reward_id', None)
            context.user_data.pop('cart_edit_return', None)
            context.user_data.pop('confirm_expected_total', None)

            await self._edit_or_replace_callback_message(
                query, i18n.get('telegram.action_cancelled', language),
            )
            await self._ack(query, i18n.get('telegram.action_cancelled_short', language))

            logger.info(f"Checkout cancelled by user {user_id}")
        except Exception as e:
            await self._handle_error(update, exc=e, operation="cancel_checkout")

    async def confirm_order(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle order confirmation"""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            # Get stored order data
            address_id = context.user_data.get('selected_address_id')
            payment_method = context.user_data.get('selected_payment_method')

            if not _checkout_is_live(context.user_data):
                await reply_error(update, i18n.get('telegram.orders.missing_info', language))
                return

            # Create order
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                # Get cart items from API
                response = await client.get_cart(user_token)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                cart = response.data['data']['cart']
                if not cart or not cart.get('cart_items'):
                    await self._handle_api_error(update, i18n.get('telegram.orders.cart_empty', language), language)
                    return

                order_data = {
                    'delivery_address_id': address_id,
                    'payment_method': payment_method,
                    'source': 'telegram',
                    # Same expression the QUOTE was taken for. A basket that is
                    # quoted one way and posted another is a quoted total that
                    # disagrees with the charge by construction.
                    'items': self._order_items_from_cart(cart),
                }
                # The total the confirm screen showed, so the server can refuse a basket whose price moved
                # since. Absent (cash rescue, a stale screen) means no check.
                expected_total = context.user_data.get('confirm_expected_total')
                if expected_total is not None:
                    order_data['expected_total'] = expected_total

                # Apply a loyalty reward selected via the loyalty rewards menu
                # (Phase 3 apply-at-checkout flow). Backend CreateOrderRequest
                # accepts an optional reward_id and applies it during creation.
                #
                # Consume the selection at read time (pop, not get) so it is
                # cleared once per checkout attempt regardless of outcome. If we
                # only cleared it on the success path, a failure path (503 Tax
                # Committee, generic API error, outer except) would leak the
                # selection into the user's next order and silently re-apply the
                # reward.
                selected_reward_id = context.user_data.pop('selected_reward_id', None)
                if selected_reward_id:
                    order_data['reward_id'] = selected_reward_id

                response = await client.create_order(user_token, order_data)
                if not response.success:
                    # Tax Committee unavailable — show dedicated error with options
                    if response.status_code == 503:
                        # Stash the cancelled order_id so the cash-rescue button
                        # can revive THIS order rather than rebuilding from cart.
                        # Backend returns it under data.cancelled_order_id.
                        outage = (response.data or {}).get('data')
                        outage = outage if isinstance(outage, dict) else {}
                        cancelled_order_id = outage.get('cancelled_order_id')
                        if cancelled_order_id:
                            context.user_data['psp_failed_order_id'] = int(cancelled_order_id)
                        # One published answer (spec 2026-10-27 D8): the backend chose the sentence,
                        # and a customer the cash-debt limit keeps off cash is offered no cash rescue.
                        error_text = (
                            (response.data or {}).get('message')
                            or i18n.get('telegram.orders.asl_belgisi_error_message', language)
                        )
                        keyboard = OrderKeyboards.asl_belgisi_error(
                            language,
                            cod_restricted=bool((outage.get('payment_restrictions') or {}).get('cod_restricted')),
                        )
                        await self._edit_or_replace_callback_message(
                            query, error_text, reply_markup=keyboard,
                        )
                        await self._ack(query)
                        return
                    # The basket the order would carry refused (spec 2026-11-18 §6.9). Nothing was placed; the
                    # reward the customer chose stays chosen. The backend's sentence is not shown: it is English
                    # for a sold-out line, and the copy below says the same in the customer's language.
                    refusal_code = order_refusal_code(response)
                    if refusal_code == "PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS":
                        # The basket changed after the method was chosen: choose again, from the menu for the
                        # basket as it is now.
                        if selected_reward_id:
                            context.user_data["selected_reward_id"] = selected_reward_id
                        context.user_data.pop("selected_payment_method", None)
                        context.user_data.pop("confirm_expected_total", None)
                        await self._ack(query, i18n.get("telegram.orders.choose_payment_again", language))
                        await self._show_payment_picker(update, context, address_id)
                        return
                    if refusal_code == "ORDER_STOCK_UNAVAILABLE":
                        # A line sold out: say so (the one sold-out sentence, `_refusal_text`, the add-on row's too),
                        # and open the cart to change; Done comes back here.
                        if selected_reward_id:
                            context.user_data["selected_reward_id"] = selected_reward_id
                        await self._ack(
                            query,
                            self._refusal_text(response, language, operation="create_order"),
                            show_alert=True,
                        )
                        context.user_data["cart_edit_return"] = "order_confirm"
                        await product_handlers.show_cart(update, context, edit_mode=True)
                        return
                    if refusal_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE:
                        # The address is outside the delivery zone (or has no pin): nothing was placed. Say so, and
                        # open the address picker again, which tags that address and never offers it. The address
                        # and the method chosen for it are dropped, so this screen's Confirm cannot post them again.
                        if selected_reward_id:
                            context.user_data["selected_reward_id"] = selected_reward_id
                        for key in ("selected_address_id", "selected_address_title", "selected_address_full",
                                    "selected_payment_method", "confirm_expected_total"):
                            context.user_data.pop(key, None)
                        await reply_error(
                            update, self._refusal_text(response, language, operation="create_order"), show_alert=True,
                        )
                        await self.checkout_change_address(update, context)
                        return
                    # The price moved between the confirm screen and this tap: nothing was placed. Redraw the
                    # screen from the quote the refusal carried, with the reward the customer chose.
                    new_quote = price_changed_quote(response)
                    if new_quote is not None:
                        if selected_reward_id:
                            context.user_data['selected_reward_id'] = selected_reward_id
                        await self._show_order_confirmation(
                            update, context, quote=new_quote,
                            notice=i18n.get('telegram.price_change.price_changed_note', language),
                        )
                        return
                    await self._handle_api_error(update, response.error, language)
                    return

                order = response.data['data']['order']
                response_payload = response.data.get('data', {}) or {}

            # PAST THIS POINT THE ORDER EXISTS: POST /orders returned 2xx.
            #
            # DISARM CONFIRM FIRST, on every rail. `confirm_order` re-reads the
            # address and payment selections out of `user_data`, so while they
            # are still there the Confirm button on the (not yet updated)
            # screen can place a SECOND order for the same basket. Everything
            # that happens from here on — the Asl belgisi wait, the PSP call,
            # the cart clear, the render — can fail, and every one of those
            # failures shows the customer something that reads like "it did not
            # go through". Their next tap must not be able to buy it twice.
            #
            # This is deliberately ONE clear for both rails: the cash rail used
            # to do it after its success render (fixed), and the card rail
            # never did it at all — a customer whose payment link failed got a
            # generic error with Confirm still live, and paid for two orders.
            context.user_data.clear()

            # For card/click: show "preparing" message and wait the seconds the backend
            # counts (`payment_ready_in_seconds`) so the Tax Committee utilisation is at
            # least PRE_PAYMENT_UTILISATION_WAIT_SECONDS old before the user sees the
            # payment link. The bot never works the wait out from an instant or its own
            # clock.
            #
            # When the proactive marking-code pool covers the order the backend
            # answers 0 → no preparing message is shown and the link is delivered
            # immediately via the original edit-in-place path (no need for the
            # notification UX because there was nothing to wait for).
            needed_wait = False
            if payment_method in ['card', 'click']:
                wait_seconds = response_payload.get('payment_ready_in_seconds') or 0
                needed_wait = wait_seconds > 0
                if needed_wait:
                    logger.info(
                        "Payment for order %s ready in %ss, waiting before showing link to user %s",
                        order.get('order_number'), wait_seconds, user_id,
                    )
                    # Values go INTO i18n.get: it renders the template and
                    # never hands one back to format later (see
                    # shared/i18n_rendering.py).
                    preparing_text = i18n.get(
                        'telegram.orders.preparing_payment_message', language,
                        order_number=order.get('order_number', str(order['id'])),
                    )
                    await self._edit_or_replace_callback_message(query, preparing_text)
                    await asyncio.sleep(wait_seconds)

            # Handle different payment methods
            if payment_method in ['payme', 'card', 'click']:
                # Redirect payment flow
                # Don't clear cart yet - wait for successful payment
                from handlers.payments import payment_handlers

                # The link `POST /orders` minted (spec 2026-10-27 §4.2): the bot mints no second one.
                payment_url = response_payload.get('payment_url')
                if payment_url:
                    # Only use the "new message + notification" UX when we actually
                    # made the user wait. When the proactive pool covered the order,
                    # edit in place because there's no preparing message to replace.
                    await payment_handlers.show_payment_link(
                        update,
                        context,
                        order_id=order['id'],
                        order_number=order.get('order_number') or str(order['id']),
                        amount=order.get('total_amount', 0),
                        payment_url=payment_url,
                        send_as_new_message=needed_wait,
                    )
                    logger.info(f"Payment link sent for order {order['id']} to user {user_id}")
                    return

                # The order EXISTS and only the link is missing, so the screen
                # has to say exactly that and NAME the order — a generic "payment
                # failed" reads as "nothing happened" and the customer's next move
                # is to order again. Its Pay and Cancel are the created order's
                # published answers.
                await payment_handlers.show_payment_link_failed(update, context, order, language)
                await self._ack(query)
                logger.warning(
                    "Order %s placed for user %s but POST /orders returned no payment link; "
                    "offered its published Pay",
                    order.get('order_number', order['id']), user_id,
                )
                return

            # Cash or other payment methods - process immediately. Confirm was
            # already disarmed the moment the order came back (see above).
            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if user_token:
                    # Clear user's cart
                    await client.clear_cart(user_token)

            # Show success message
            success_text = i18n.get('telegram.orders.placed_success', language) + "\n\n"
            success_text += MessageBuilder.build_order_summary(order, language)

            if payment_method == 'cash':
                success_text += "\n\n" + i18n.get('telegram.orders.cash_note', language)
                success_text += self._build_cod_prepayment_brief(
                    cart=cart,
                    order_total=order.get('total_amount', 0),
                    language=language,
                )

            success_text += self._delivery_statement_block(order, language)

            # Render through the shared helper: it treats "message is not
            # modified" as success and REPLACES a bubble it cannot edit
            # ("message to edit not found" — both appear in this project's
            # production logs). A bare edit_message_text turned either of those
            # into the outer except and a generic `telegram.error_occurred`
            # toast, i.e. a placed order reported to the customer as a failure.
            # An edit carries no menu: the bottom keyboard is the way on.
            try:
                await self._edit_or_replace_callback_message(query, success_text)
                await self._ack(query, i18n.get('telegram.orders.placed_success', language))
            except Exception as render_error:
                # Telegram refused the edit AND the replacement (blocked bot,
                # chat gone). The order still stands, so the callback answer —
                # the only surface left — must say so: an error here reads as
                # "checkout failed" and the customer orders again.
                logger.warning(
                    "Order %s placed for user %s but its success screen could not be rendered: %s",
                    order.get('order_number', order.get('id')), user_id, render_error,
                )
                await self._ack(
                    query,
                    i18n.get('telegram.orders.order_placed_screen_not_updated', language),
                    show_alert=True,
                )

            logger.info(f"Order created successfully for user {user_id} with payment method: {payment_method}")

        except Exception as e:
            await self._handle_error(update, exc=e, operation="confirm_order")

    async def select_payment_cash(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Rescue flow: clone the PSP-cancelled order as a fresh cash order.

        Triggered when the user taps "Pay with cash" on the Asl belgisi error
        screen. The bot stashed the cancelled order_id on the 503 response;
        here we call the dedicated rescue endpoint which creates a new cash
        order from the cancelled order's items. The backend applies the COD
        active-debt cap there as at checkout, and the 503's
        `payment_restrictions.cod_restricted` keeps the button off the screen
        of a customer it would refuse.

        If the stash is missing (e.g. the user re-entered from a stale
        screen) we fall back to recreating from cart via confirm_order. That
        path still respects the COD cap, but at least the button is not
        silently dead.
        """
        try:
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)
            query = update.callback_query

            # Use get() not pop() — if the rescue API call fails we want the
            # stash to survive so the user can tap "try again" without us
            # silently degrading to the COD-blocked fallback path.
            order_id = context.user_data.get('psp_failed_order_id')
            if not order_id:
                context.user_data['selected_payment_method'] = 'cash'
                # The stash belongs to the rail the screen showed, not to this cash rebuild.
                context.user_data.pop('confirm_expected_total', None)
                await self.confirm_order(update, context)
                return

            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                response = await client.retry_order_with_cash(user_token, order_id)
                if not response.success:
                    await self._handle_api_error(update, response.error, language)
                    return

                order = (response.data or {}).get('data', {}).get('order') or {}

            # Rescue succeeded — clear the stash and any other checkout state.
            for key in (
                'psp_failed_order_id', 'selected_address_id', 'selected_address_title',
                'selected_address_full', 'selected_payment_method', 'checkout_addresses',
                'checkout_source', 'quick_order_address_id', 'selected_reward_id',
            ):
                context.user_data.pop(key, None)

            success_text = i18n.get('telegram.orders.placed_success', language) + "\n\n"
            success_text += MessageBuilder.build_order_summary(order, language)
            success_text += "\n\n" + i18n.get('telegram.orders.cash_note', language)
            success_text += self._delivery_statement_block(order, language)

            await self._edit_or_replace_callback_message(query, success_text)
            await self._ack(query, i18n.get('telegram.orders.placed_success', language))

            logger.info(f"Order {order_id} rescued to cash for user {user_id}")
        except Exception as e:
            await self._handle_error(update, exc=e, operation="select_payment_cash")

    async def _show_order_confirmation(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, quote: dict | None = None,
        notice: str | None = None, ack_text: str | None = None,
    ):
        """Show order confirmation screen.

        `quote` is a new estimate the server already handed back (a refused `price_changed` order): it is drawn
        as the estimate and `estimate_cart` is not called again. `notice` is printed under the title. `ack_text` is
        the toast the tap is answered with once the screen is drawn (the add-on row's ➕ / ✕).
        """
        user_id = update.effective_user.id
        language = await i18n.get_user_language(user_id)
        unknown_text = i18n.get('telegram.common.unknown', language)

        # REFUSE RATHER THAN DRAW A CARD THIS SCREEN CANNOT HONOUR.
        #
        # Everything below reads with `.get()`, so a lost checkout never raised
        # here — it rendered a complete-looking "Confirm your order" with the
        # address line and the rail line simply ABSENT (`if address_id:` and
        # `if payment_method:` are both False), the tier discount silently
        # dropped from the payable figure, and a live Confirm button whose only
        # possible answer is `confirm_order`'s own "missing information, please
        # try again" — advice that cannot succeed on that card.
        #
        # Three callbacks reach it (payment_*, checkout_apply_reward_*,
        # checkout_remove_reward), and `back_to_order_confirm` checks
        # `_checkout_is_live` before it calls this screen.
        #
        # `_checkout_is_live` is the one answer to "is this checkout still live",
        # read here, in `confirm_order` and in `back_to_order_confirm`, with the
        # same seeded copy.
        # tests/telegram_bot/test_checkout_screens_after_state_loss.py
        if not _checkout_is_live(context.user_data):
            query = update.callback_query
            if query is not None:
                await reply_error(
                    update,
                    i18n.get('telegram.orders.missing_info', language),
                    show_alert=True,
                )
            logger.info(
                "Refused to draw the confirmation screen for %s: the checkout "
                "state is gone.", user_id,
            )
            return

        # Sent as HTML (owner 2026-10-23: a bold title and labels), so every
        # value below is escaped: an address or product name with "<" or "&"
        # would otherwise make Telegram refuse the whole screen.
        esc = partial(html.escape, quote=False)
        confirmation_text = f"<b>{esc(i18n.get('telegram.orders.confirmation_title', language))}</b>\n\n"
        if notice:
            confirmation_text += f"{esc(notice)}\n\n"

        # Get cart items from API by api_client.get_cart and show them
        cart_total_amount = 0.0
        min_qty_violations: list = []
        selected_reward = None
        async with api_client as client:
            user_token = await get_auth_token(update, context, client)
            if not user_token:
                await self._handle_auth_error(update, language)
                return

            response = await client.get_cart(user_token)
            if not response.success:
                await self._handle_api_error(update, response.error, language)
                return

            cart = response.data['data']['cart']
            if not cart:
                await self._handle_api_error(update, i18n.get('telegram.orders.cart_empty', language), language)
                return

            # The server's own subtotal — the single authoritative figure for
            # this cart, composed by `CartService.get_cart_summary` from the same
            # contract-aware unit prices order creation charges.
            cart_total_amount = float(cart.get('subtotal') or 0)

            # 🔴 THE FIGURE SHOWN AND THE FIGURE CHARGED ARE ONE DECISION, AND
            # THAT DECISION IS THE SERVER'S. Do not reintroduce arithmetic here.
            #
            # This screen used to re-derive the money:
            #     item_subtotal_price = product_payload['current_price'] * quantity
            #     cart_total_amount  += item_subtotal_price
            # `current_price` is baked by `CartItem.to_dict()` through
            # `Product.calculate_price`, which IGNORES its `user` argument
            # (business_app/models/product.py:140-143) — contract-blind and
            # price-rule-blind. `CartService.get_cart_details` patches it from
            # `get_cart_summary` afterwards, but ONLY for the lines that summary
            # kept: a line the server drops (inactive product) keeps the raw
            # figure, and the bot kept adding it to a total the server's
            # `subtotal` excludes. Order creation, meanwhile, prices through
            # `resolve_contract_pricing_for_product` under the delivery
            # address's contract (`OrderService._process_order_items`).
            #
            # `cart_items[].total_price` and `cart['subtotal']` are both composed
            # by `CartService.get_cart_summary` — one calculation, the same one
            # the order is built from. Read them; never re-multiply.
            # tests/integration/test_checkout_total_is_server_authoritative.py
            # The item lines are part of the QUOTE BLOCK now (one compact
            # rendering, shared with the payment picker). This loop survives
            # only for the per-product minimum check below.
            for item in cart.get('cart_items', []):
                product_payload = item.get('product') or {}
                quantity = item.get('quantity', 1)

                # Per-product purchase minimum (mirrors backend rule).
                inventory = product_payload.get('inventory') or {}
                min_qty = int(inventory.get('min_order_quantity', 1) or 1)
                if quantity < min_qty:
                    min_qty_violations.append({
                        'name': product_payload.get('name', unknown_text),
                        'min_qty': min_qty,
                        'remaining': min_qty - quantity,
                    })

            # A loyalty reward chosen from the rewards menu is applied server-side
            # at order creation; fetch it here to NAME it on this screen. Its
            # money comes from the quote below, never from here.
            selected_reward_id = context.user_data.get('selected_reward_id')
            if selected_reward_id:
                rewards_resp = await client.get_loyalty_rewards(user_token)
                if rewards_resp.success:
                    _all_rewards = (rewards_resp.data or {}).get('data', {}).get('rewards', [])
                    selected_reward = next(
                        (r for r in _all_rewards if r.get('id') == selected_reward_id), None
                    )

            # 🔴 THE MONEY. One server call, for the SAME basket confirm_order
            # posts, on the SAME rail, with the SAME reward. Anything this screen
            # computes for itself is a second answer to "how much".
            if quote is not None:
                estimate, estimate_resp = quote, None
            else:
                # `add_on`: only this render asks for the one-tap add-on (spec 2026-11-18 §6.10); the backend
                # answers whether there is one and which (`CartService.add_on_offer`).
                estimate_resp = await client.estimate_cart(user_token, {
                    'items': self._order_items_from_cart(cart),
                    'delivery_address_id': context.user_data.get('selected_address_id'),
                    'payment_method': context.user_data.get('selected_payment_method'),
                    'reward_id': selected_reward_id,
                    'add_on': True,
                })
                estimate = (estimate_resp.data or {}).get('data') if estimate_resp.success else None

        # The subtotal the minimum-order gate reads. The cart's is the catalogue
        # price (D5, spec 2026-10-09), but a contract's cash or bank-transfer
        # price can sink THIS method's basket below the floor the cart cleared.
        # The server then refuses the quote with ORDER_MIN_AMOUNT and publishes
        # its own subtotal in `details` (the `@handle_api_exception` body, whose
        # `error_code` sits at the TOP level of `APIResponse.data`).
        min_order_subtotal = cart_total_amount
        refusal = estimate_resp.data if estimate_resp is not None and not estimate_resp.success else None
        if isinstance(refusal, dict) and refusal.get('error_code') == 'ORDER_MIN_AMOUNT':
            min_order_subtotal = float((refusal.get('details') or {}).get('items_subtotal') or 0)

        # The figure confirm posts as `expected_total`: the estimate's `final_total` this screen shows as payable
        # (before the prepaid deduction).
        expected_total = ((estimate or {}).get('pricing') or {}).get('final_total')
        if expected_total is not None:
            context.user_data['confirm_expected_total'] = expected_total
        else:
            context.user_data.pop('confirm_expected_total', None)

        # Add address info
        address_id = context.user_data.get('selected_address_id')
        if address_id:
            address_title = context.user_data.get('selected_address_title', '')
            address_full = context.user_data.get('selected_address_full', '')
            confirmation_text += (
                f"<b>{esc(i18n.get('telegram.delivery_address', language))}:</b> "
                f"{esc(address_lines(address_title, address_full))}\n\n"
            )

        # Add payment method
        payment_method = context.user_data.get('selected_payment_method')
        if payment_method:
            payment_method_label = self._payment_method_label(payment_method, language)
            confirmation_text += (
                f"<b>{esc(i18n.get('telegram.orders.payment_info', language))}:</b> "
                f"{esc(payment_method_label)}\n\n"
            )

        # Selected reward — NAMED here, PRICED by the server. The arithmetic that
        # used to live here mirrored the backend rule with Python's banker's
        # `round()` against the backend's ROUND_HALF_UP, and re-derived a total
        # the server never charged. Its money is `pricing.loyalty_discount`.
        if selected_reward:
            reward_name = selected_reward.get('name') or i18n.get('telegram.loyalty.reward_fallback', language)
            reward_label = i18n.get('telegram.loyalty.reward_applied', language)
            if selected_reward.get('reward_type') == 'free_product':
                free_qty = int(selected_reward.get('free_product_quantity') or 1)
                free_suffix = i18n.get('telegram.loyalty.free_suffix', language)
                confirmation_text += esc(f"🎁 {reward_label}: {reward_name} ({free_qty}× {free_suffix})") + "\n\n"
            else:
                confirmation_text += esc(f"🎁 {reward_label}: {reward_name}") + "\n\n"

        # The money. The delivery fee used to be hardcoded to 0 here; it is now
        # whatever `_calculate_delivery_fee` said for THIS address and date.
        # The prepaid balance is part of it: a deduction above "To pay" and the
        # balance left after, both from the quote's `cod_prepayment` block.
        confirmation_text += self._build_estimate_block(estimate, payment_method, language, as_html=True)

        # Block confirm if per-product or order-level minimum isn't met.
        # MIN_ORDER_AMOUNT comes from `get_setting` (the admin's Settings value, the
        # same one the backend reads) so the bot mirrors backend validation up-front.
        # `min_order_shortfall` is the cart screen's ONE expression behind both
        # the gate and the "add N more" copy, fed a server subtotal.
        shortfall = min_order_shortfall(min_order_subtotal)
        amount_met = shortfall <= 0
        qty_met = not min_qty_violations
        meets_minimum = amount_met and qty_met

        if not meets_minimum:
            confirmation_text += "\n\n────────────────\n"
            if not amount_met:
                confirmation_text += "⚠️ " + esc(i18n.get(
                    'telegram.cart_min_order_warning', language,
                    min_amount=format_price(get_setting("MIN_ORDER_AMOUNT")),
                    remaining=format_price(shortfall),
                )) + "\n"
            for v in min_qty_violations:
                confirmation_text += "⚠️ " + esc(i18n.get(
                    'telegram.cart_min_qty_warning', language,
                    product_name=v['name'],
                    min_qty=v['min_qty'],
                    remaining=v['remaining'],
                )) + "\n"

        import eligibility
        show_reward = await eligibility.is_loyalty_eligible(update.effective_user.id)
        keyboard = OrderKeyboards.order_confirmation(
            language,
            meets_minimum=meets_minimum,
            has_reward=bool(context.user_data.get('selected_reward_id')),
            show_reward=show_reward,
            address_id=address_id,
            add_on=(estimate or {}).get("add_on"),
        )

        await self._edit_or_replace_callback_message(
            update.callback_query, confirmation_text, reply_markup=keyboard, parse_mode='HTML',
        )
        await self._ack(update.callback_query, ack_text)

    @staticmethod
    def _add_on_product_id(query_data: str) -> int:
        """The product of an add-on row button (`addon_add_<pid>` / `addon_no_<pid>`)."""
        return int(query_data.rsplit("_", 1)[1])

    async def _answer_add_on(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        *,
        operation: str,
        call,
        done_key: str,
    ) -> bool:
        """One add-on row tap: `call(client, user_token, product_id)` against the backend, then the confirmation
        drawn again (re-quoted) and the tap answered with `done_key`. A checkout that is gone writes nothing and
        leaves the way `back_to_order_confirm` leaves; a business 4xx (not 401/429) draws the screen again with the
        refusal sentence as the one answer; any other failed call is answered with that copy and the screen is kept.
        Returns True when the call succeeded."""
        query = update.callback_query
        if not _checkout_is_live(context.user_data):
            await self._leave_expired_checkout(update, context)
            return False
        language = await i18n.get_user_language(update.effective_user.id)
        product_id = self._add_on_product_id(query.data)
        async with api_client as client:
            user_token = await get_auth_token(update, context, client)
            if not user_token:
                await self._handle_auth_error(update, language)
                return False
            response = await call(client, user_token, product_id)
        if not response.success:
            status = getattr(response, "status_code", None)
            if status is not None and 400 <= status < 500 and status not in (401, 429):
                # A business refusal: the offer may be gone, so the screen is drawn again (re-quoted) and the one
                # answer is the refusal sentence.
                await self._show_order_confirmation(
                    update, context, ack_text=self._refusal_text(response, language, operation=operation)
                )
            else:
                await self._ack_failed_call(update, response, language, operation=operation)
            return False
        await self._show_order_confirmation(update, context, ack_text=i18n.get(done_key, language))
        return True

    async def add_on_add(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """➕ on the add-on row: one unit into the cart (`POST /cart/items`), then the confirmation re-quoted."""
        try:
            added = await self._answer_add_on(
                update,
                context,
                operation="add_on_add",
                done_key="telegram.orders.add_on_added",
                call=lambda client, token, product_id: client.add_to_cart(token, product_id, 1),
            )
            if added:
                logger.info(
                    "add_on_added product_id=%s",
                    self._add_on_product_id(update.callback_query.data),
                    extra={"event": "add_on_added", "telegram_id": update.effective_user.id},
                )
        except Exception as e:
            await self._handle_error(update, exc=e, operation="add_on_add")

    async def add_on_dismiss(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """✕ on the add-on row: the backend hides the offer (and logs `add_on_dismissed`), then the confirmation is
        drawn again without it."""
        try:
            await self._answer_add_on(
                update,
                context,
                operation="add_on_dismiss",
                done_key="telegram.orders.add_on_hidden",
                call=lambda client, token, product_id: client.dismiss_add_on(token, product_id),
            )
        except Exception as e:
            await self._handle_error(update, exc=e, operation="add_on_dismiss")

    async def back_to_order_confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Return to the confirmation screen from cart-edit Done and the reward picker.

        A checkout that is gone (restart, or a payment-link message sent before the
        link's Back opened the order) leaves for the cart or My orders instead.
        """
        try:
            # The user is back at the confirmation screen — editing is done.
            # Clear the flag so a subsequent cart tap renders normal (non-edit) mode.
            context.user_data.pop('cart_edit_return', None)
            if _checkout_is_live(context.user_data):
                await self._show_order_confirmation(update, context)
            else:
                await self._leave_expired_checkout(update, context)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="back_to_order_confirm")

    async def _leave_expired_checkout(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Take the customer to the cart (if it has items) or My orders; never an alert."""
        user_id = update.effective_user.id
        language = await i18n.get_user_language(user_id)
        async with api_client as client:
            user_token = await get_auth_token(update, context, client)
            if not user_token:
                await self._handle_auth_error(update, language)
                return
            response = await client.get_cart(user_token)
        cart = ((response.data or {}).get('data') or {}).get('cart') if response.success else None
        if cart and not cart_is_empty(cart):
            logger.info("Checkout state gone for %s: back_to_order_confirm opens the cart.", user_id)
            await product_handlers.show_cart(update, context)
        else:
            logger.info("Checkout state gone for %s: back_to_order_confirm opens My orders.", user_id)
            await self.orders_menu(update, context)

    async def edit_cart(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Open the cart in edit mode from the order-confirmation 'Edit' button.

        Repointed from checkout_handler (Deliverable B): instead of restarting
        checkout, render the existing server-cart summary with per-item +/- and
        remove controls. We stash where 'Done' should return to so the cart
        keyboard can route back to the confirmation screen (which re-fetches the
        live cart, so edits are reflected). selected_address_id / payment /
        reward are NOT cleared here, so they survive the round-trip.
        """
        await self._open_cart_for_edit(update, context, 'order_confirm')

    async def edit_cart_for_payment(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Open the cart in edit mode from the empty payment menu's Edit button; Done returns to the payment
        picker, which re-reads the menu for the edited cart (`cart_edit_return == 'payment_picker'`)."""
        await self._open_cart_for_edit(update, context, 'payment_picker')

    async def _open_cart_for_edit(self, update: Update, context: ContextTypes.DEFAULT_TYPE, return_to: str):
        """The one body of both Edit buttons: stash where Done returns to, then draw the cart in edit mode."""
        try:
            context.user_data['cart_edit_return'] = return_to
            await product_handlers.show_cart(update, context, edit_mode=True)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="edit_cart")

    async def back_to_payment(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Back button from the confirmation card to the payment-method picker.

        Re-renders the payment picker for the address already chosen this
        checkout. The selected reward (selected_reward_id) is intentionally left
        untouched so the user keeps it when they return to confirmation.

        THE ADDRESS RIDES THE CALLBACK. This used to be a bare
        ``context.user_data['selected_address_id']``, which is a promise that
        the process which drew the card is the process handling the tap. It
        isn't: the Application has no ``persistence``, so a deploy empties
        ``user_data`` while every confirmation card ever sent stays live on its
        customer's phone. Production, 2026-09-03 14:26:31 — six seconds after a
        restart, one tap, ``KeyError: 'selected_address_id'``, and because
        ``_handle_error`` never edits the card the button stayed dead for good.

        ``user_data`` stays as the fallback for a card minted before this
        release, and an id from neither source is answered rather than raised —
        the same shape ``confirm_order`` already uses for the same two keys.
        """
        try:
            query = update.callback_query
            address_id = (
                _checkout_address_id(query.data)
                or context.user_data.get('selected_address_id')
            )
            if not address_id:
                language = await i18n.get_user_language(update.effective_user.id)
                await reply_error(
                    update,
                    i18n.get('telegram.orders.missing_info', language),
                    show_alert=True,
                )
                return
            context.user_data.pop('cart_edit_return', None)
            await self._show_payment_picker(update, context, address_id)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="back_to_payment")

    async def checkout_choose_reward(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show a picker of loyalty rewards that can be applied to this order.

        Only rewards the user can actually redeem (``can_redeem``) AND that meet
        this order's subtotal vs. the reward's ``min_order_value`` are offered, so
        the backend never rejects the selection at order creation. Tapping one
        routes to checkout_apply_reward; Back returns to the confirmation screen.
        """
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            if not await self._ensure_loyalty_eligible(update, context, user_id, language):
                return

            async with api_client as client:
                user_token = await get_auth_token(update, context, client)
                if not user_token:
                    await self._handle_auth_error(update, language)
                    return

                cart_response = await client.get_cart(user_token)
                if not cart_response.success:
                    await self._handle_api_error(update, cart_response.error, language)
                    return
                cart = (cart_response.data or {}).get('data', {}).get('cart') or {}
                # Same one decision as the confirmation screen: the server's own
                # `subtotal`, not a re-summation over the contract-blind
                # `current_price` baked by `CartItem.to_dict()`. This figure both
                # gates which rewards are tappable and renders the "add N UZS to
                # unlock" shortfall below, so a bot-side total that disagrees
                # with the backend offers rewards order creation then rejects.
                subtotal = float(cart.get('subtotal') or 0)

                rewards_response = await client.get_loyalty_rewards(user_token)
                rewards = (
                    (rewards_response.data or {}).get('data', {}).get('rewards', [])
                    if rewards_response.success else []
                )

            # Keep the FULL catalog: affordable + in-budget rewards become
            # tappable buttons; everything else is listed as a locked text line
            # explaining the shortfall (coins or min order value).
            balance = (
                (rewards_response.data or {}).get('data', {}).get('user_points_balance', 0)
                if rewards_response.success else 0
            )
            points_unit = i18n.get('telegram.loyalty.points_unit', language)

            affordable = []
            text = f"🎁 {i18n.get('telegram.loyalty.choose_reward_title', language)}\n\n"
            text += i18n.get('telegram.loyalty.balance_header', language, points=balance) + "\n\n"

            if not rewards:
                text += i18n.get('telegram.loyalty.no_rewards_for_order', language)
            else:
                for reward in rewards:
                    name = reward.get('name') or i18n.get('telegram.loyalty.reward_fallback', language)
                    cost = reward.get('points_cost', 0)
                    min_order = float(reward.get('min_order_value') or 0)
                    meets_min = min_order <= float(subtotal)
                    if reward.get('can_redeem') and meets_min:
                        affordable.append(reward)
                        text += f"🎁 {name} — {cost} {points_unit}\n"
                    elif not reward.get('can_redeem'):
                        shortfall = reward.get('points_needed') or max(0, cost - balance)
                        lock = i18n.get('telegram.loyalty.lock_need_coins', language, points=shortfall)
                        text += f"🔒 {name} — {cost} {points_unit} ({lock})\n"
                    else:
                        add_amount = int(min_order - float(subtotal))
                        lock = i18n.get('telegram.loyalty.lock_add_order', language, amount=add_amount)
                        text += f"🔒 {name} — {cost} {points_unit} ({lock})\n"

            keyboard = OrderKeyboards.checkout_reward_picker(affordable, language)
            await self._edit_or_replace_callback_message(
                query, text, reply_markup=keyboard,
            )
            await self._ack(query)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="checkout_choose_reward")

    async def checkout_apply_reward(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Store the chosen reward and re-render the confirmation (with its preview)."""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            if not await self._ensure_loyalty_eligible(update, context, user_id, language):
                return

            reward_id = int(query.data.rsplit('_', 1)[1])
            context.user_data['selected_reward_id'] = reward_id
            await self._show_order_confirmation(update, context)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="checkout_apply_reward")

    async def checkout_remove_reward(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Clear the selected reward and re-render the confirmation screen."""
        try:
            query = update.callback_query
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)

            if not await self._ensure_loyalty_eligible(update, context, user_id, language):
                return

            context.user_data.pop('selected_reward_id', None)
            await self._ack(query, i18n.get('telegram.loyalty.reward_removed', language))
            await self._show_order_confirmation(update, context)
        except Exception as e:
            await self._handle_error(update, exc=e, operation="checkout_remove_reward")


# Global handler instance
order_handlers = OrderHandlers()
