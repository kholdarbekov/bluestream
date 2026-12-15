"""Standalone bottle collection and fine creation flow for delivery drivers."""

import logging
import uuid
from decimal import Decimal
from typing import Callable, NamedTuple, Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes, ConversationHandler

# Both quantity bounds are enforced twice -- here, where the driver can still be
# told what was wrong with what they typed, and at the HTTP boundary by
# `DriverBottleSessionOpenRequest` / `DriverBottleSessionCloseRequest` -- so the
# numbers themselves live in exactly one place. They are deliberately DIFFERENT
# numbers: the load-out is a business ceiling, the return is a storage bound
# (over-returning is legitimate). See shared/staff_constants.py for both.
from shared.staff_constants import (
    BOTTLE_RETURN_COLUMN_CEILING,
    MAX_BOTTLES_PER_SESSION,
)
from shared.settings import get_setting
from staff_bot.api_client import TRANSPORT_AMBIGUOUS_ERROR_CODE, api_client
from staff_bot.handlers.base import BaseHandler, ack_with_toast
from staff_bot.handlers.delivery.bottle_session import BottleSessionMembershipHandler, membership_screen_text
from staff_bot.handlers.delivery.van_stock import StockTransferFlow
from staff_bot.i18n import i18n
from staff_bot.keyboards.common import CommonKeyboards
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.permissions import require_auth, require_delivery_driver
from staff_bot.utils import flow_state
from staff_bot.utils.money_input import parse_typed_money
from staff_bot.utils.formatters import (
    escape_html,
    fit_text,
    format_currency,
    format_quantity,
    format_transfer_lines,
    format_trip_amounts,
    format_trip_close_result,
    format_trip_screen,
    format_user_card,
    format_vehicle,
)
from staff_bot.utils.search import detect_search_type
from staff_bot.utils.trip_picker import (
    accepts_edit,
    all_typed,
    body_lines,
    busy_vehicle,
    carry_values,
    carry_van,
    change_vehicle,
    choose_vehicle,
    choosable,
    chosen_vehicle,
    empties_value,
    first_to_ask,
    handover_products,
    lines_for_close,
    lines_for_count,
    lines_for_send,
    lines_for_stock_count,
    load_picker,
    max_value,
    min_value,
    new_picker,
    next_to_ask,
    open_body,
    ready,
    set_awaiting,
    set_value,
    van_pending,
    vehicle_row,
)

logger = logging.getLogger(__name__)

BOTTLE_COLLECTION_SEARCH_INPUT = 107
BOTTLE_COLLECTION_QTY_INPUT = 108
BOTTLE_COLLECTION_NOTE_INPUT = 109
BOTTLE_FINE_QTY_INPUT = 110
BOTTLE_FINE_AMOUNT_INPUT = 111
BOTTLE_FINE_NOTE_INPUT = 112
BOTTLE_TRANSFER_DRIVER_SELECT = 122
BOTTLE_TRANSFER_SEND_CHOICE = 125
# 🔄 Hand over when the hub publishes both water to hand over and van stock to give: 💧 Suv or 🚚 Mashinadagi tovar
# first (spec 2026-11-18 §6.17). 142 is the van-stock branch's recipient list (`van_stock.STOCK_GIVE_RECEIVER_SELECT`).
BOTTLE_TRANSFER_KIND_CHOICE = 141
# Every trip picker conversation (Load, Close, Send and the receiver's count) uses both: the buttons on screen, and a
# line's number being typed. 130-132 are the expense conversation's.
TRIP_PICKER_TAP = 133
TRIP_PICKER_NUMBER = 134


class PickerCallbacks(NamedTuple):
    """The four trip picker handlers bound to one picker kind (`BottleCollectionHandler.picker_callbacks`)."""

    pick: Callable
    number: Callable
    back: Callable
    confirm: Callable


class BottleCollectionHandler(BaseHandler):
    """Handle standalone bottle collection and fine creation outside delivery flow."""

    def __init__(self, membership_handler: Optional[BottleSessionMembershipHandler] = None):
        """`membership_handler` is the bot's co-driver handler (bot.py builds one and hands it here), whose join
        confirm 🤝 under a busy van at Load opens (`join_busy_van`). The van-stock transfers (`stock_transfers`, spec
        2026-11-18 §6.17) are drawn on this handler's trip pickers, so it owns them."""
        super().__init__()
        self.membership_handler = membership_handler or BottleSessionMembershipHandler()
        self.stock_transfers = StockTransferFlow(self)

    @staticmethod
    async def _clear_flow(
        context: ContextTypes.DEFAULT_TYPE,
        update: Update = None,
    ):
        """Clear the standalone-bottle flow flag plus the Redis mirror, and
        deliver any pool-insertion suggestions deferred while the driver was
        mid-collection. See `flow_state.clear_and_drain` for the queue
        protocol; `update` is optional for legacy callers."""
        context.user_data.pop('pending_bottle_collection_flow', None)
        if update and update.effective_user:
            language = context.user_data.get('language') if context else None
            await flow_state.clear_and_drain(
                update.effective_user.id, context.bot, language=language
            )

    @staticmethod
    def _begin_flow(
        context: ContextTypes.DEFAULT_TYPE,
        *,
        customer_id: int,
        address_id: int,
        action: str = None,
    ) -> dict:
        """Start a FRESH standalone-bottle flow at (customer, address).

        CLEAR-ON-ENTRY, the counterpart to `_finalize_collection`'s
        clear-in-finally. The flow dict is the only record of what the driver is
        doing and the global text router (staff_bot/bot.py) dispatches purely on
        which keys it carries: with `action == 'collect'` and `quantity` set, ANY
        typed text finalises a collection. Mutating the previous dict in place —
        which is what `flow.setdefault`-style entry did — meant an abandoned
        pick left `quantity` armed, so re-entering Collect (possibly at a
        DIFFERENT door) turned the driver's next message into a completed
        collection of a quantity they never picked.

        Only the two cached lookup maps survive: `place_balances` (the fine
        prompt's grouped-place hint) and `picker_place_balances` (the picker's
        can-collect decision). Both are read-only views of the statement that was
        on screen, never step state.

        Deliberately NOT `flow_state.clear_pending_flows`: that SSOT is for
        LEAVING a flow (it drains the deferred pool-suggestion queue, which would
        push an Accept keyboard at a driver in the middle of entering one) and it
        drops the delivery/cash flows this handler has no business touching.
        """
        previous = context.user_data.get('pending_bottle_collection_flow') or {}
        flow = {'customer_id': customer_id, 'address_id': address_id}
        if action:
            flow['action'] = action
        for cached in ('place_balances', 'picker_place_balances'):
            if cached in previous:
                flow[cached] = previous[cached]
        context.user_data['pending_bottle_collection_flow'] = flow
        return flow

    @staticmethod
    def _new_intent_token() -> str:
        """A retry token for ONE decision, reused by every transmission of it.

        Minted when the driver reaches the confirm step — `pick_collection_qty`
        for a collection, `receive_fine_amount` for a fine (a fine has no
        confirm button; the note message IS the confirm) — stored in the flow
        dict, and sent on every submit of that intent.

        It is a SERVER-SIDE FENCE, not a patch for any one transport: the
        backend cannot otherwise tell a duplicate delivery of one POST from a
        second real collection, and duplicates can arrive from a retrying
        client, a proxy, a replayed request from outside this bot, or a future
        client with its own retry loop. (`StaffAPIClient` no longer re-POSTs an
        ambiguous failure — see `RETRY_SAFE_METHODS` in staff_bot/api_client.py
        — so do NOT justify this token by citing that loop.)

        Minted at the CONFIRM step and nowhere else:
          * not at submit time — a token minted per attempt buys exactly
            nothing, and it would also break the token-less body an older flow
            dict must still be able to post;
          * not in `_begin_flow`, where the intent does not exist yet because no
            quantity/amount has been chosen.

        It dies with the flow: `_clear_flow` pops the whole dict from BOTH
        submit paths' `finally`, `_begin_flow` replaces the dict on every
        re-entry (carrying over only the two read-only balance maps — do NOT add
        this key to that allow-list), and `flow_state.clear_pending_flows` drops
        the key outright. A token that OUTLIVED its intent would be worse than a
        duplicate: the backend would swallow the driver's next genuine
        collection at HTTP 200 with no ledger row and no session-tally bump —
        an invisible loss instead of a visible double.

        `uuid4().hex` is 32 lowercase hex chars, which satisfies the backend's
        `\\A[A-Za-z0-9_-]{8,64}\\Z` fullmatch; the server prepends the namespace
        and the authenticated actor id, so the client never controls the whole
        stored key.

        `context.user_data` is in-memory only (staff_bot/bot.py builds the
        Application with no `.persistence(...)`), so a bot restart mid-flow
        loses the token. That is safe rather than lucky: with the flow gone the
        submit paths fail their "do we still know what this is?" guard and never
        POST at all.
        """
        return uuid.uuid4().hex

    async def _handle_submit_failure(self, update: Update, response, language: str):
        """Render a failed collection/fine submit, warning the driver when the
        write MAY already have landed.

        `TRANSPORT_AMBIGUOUS` is stamped by `StaffAPIClient._make_request` on
        the terminal give-up response when the failure happened in a phase where
        the request may already have reached the backend (read/write timeout,
        read/write error, server closing mid-exchange). Everything else — a
        connect-phase exhaustion, a named 4xx, a 5xx — keeps today's copy.

        Why this exists, and why it is not optional: a driver who redoes the
        flow BY HAND mints a NEW token, so the per-intent token cannot dedup
        that path. RULING 1's verb-only retry policy makes that path MORE likely
        (the transport now gives up after ONE ambiguous send instead of three),
        which is exactly why the warning is required. See
        `.superpowers/sdd/2026-08-03-retry-safety/RULINGS.md` RULING 2.

        Scoped to the ambiguous phase ALONE. A connect-phase failure provably
        never reached the backend, so "this may already have been recorded"
        would be a lie there — and a warning that cries wolf is one the driver
        stops reading. Note the default copy is actively the wrong advice here:
        `BaseHandler.API_ERROR_MESSAGE_KEY_MAP` maps the transport's
        "Request failed after retries" to `staff.error.api.service_unavailable`
        ("please try later"), i.e. "do it again" — the one instruction that
        turns a possible duplicate into a certain one.
        """
        error_code = getattr(response, 'error_code', None)
        if error_code == TRANSPORT_AMBIGUOUS_ERROR_CODE:
            logger.warning(
                "Ambiguous transport failure on a bottle write; the driver was "
                "warned it may already be recorded: user=%s error=%s",
                getattr(update.effective_user, 'id', None),
                getattr(response, 'error', None),
            )
            await self._notify_user(
                update,
                f"⚠️ {i18n.get('staff.error.api.maybe_recorded', language)}",
                show_alert=True,
            )
            return
        await self._handle_api_response_error(update, response, language)

    @staticmethod
    def _parse_positive_amount(raw_text: str) -> float:
        """A driver-typed money amount, read by the one money-typing rule.

        Raises ``ValueError`` for anything unreadable or <= 0.
        """
        value = float(parse_typed_money(raw_text))
        if value <= 0:
            raise ValueError("non-positive amount")
        return value

    @staticmethod
    def _place_key(addr: dict) -> tuple:
        """Scope identity of a payload row: the address GROUP when the row is
        grouped, else the address itself.

        ``get_customer_summary``'s ``addresses[]`` rows name the group
        ``address_group_id``; ``get_customer_place_rows`` names it
        ``place_group_id``. Both are the same ``AddressGroup`` — one PLACE, one
        pool of empties.
        """
        if addr.get('is_grouped'):
            group_id = addr.get('address_group_id')
            if group_id is None:
                group_id = addr.get('place_group_id')
            if group_id is not None:
                return ('g', group_id)
        return ('a', addr.get('address_id'))

    @staticmethod
    def _place_balances(summary: dict) -> dict:
        """``{address_id: place_balance}`` for the customer's GROUPED addresses.

        ``place_balance`` IS the empties standing at that door, whoever's
        account they sit on, so there is nothing left to union. Ungrouped
        addresses are omitted entirely — an empty map means "nothing to say".

        Zero and NEGATIVE (over-returned) places are deliberately kept: the
        caller decides what to say about them.
        """
        return {
            addr['address_id']: float(addr.get('place_balance') or 0)
            for addr in (summary.get('addresses') or [])
            if addr.get('is_grouped') and addr.get('address_id') is not None
        }

    @staticmethod
    def _actionable_places(summary: dict) -> list:
        """The DISTINCT places the driver can still act on — one row per place.

        Accepts anything shaped like ``{'addresses': [<place-ish row>, …]}``:
        both ``get_customer_summary()['addresses']`` and the
        ``get_customer_place_rows()`` list qualify.

        Deduped by scope first, because ``addresses`` is keyed by the addresses
        the customer OWNS — two owned addresses in one group are the same
        physical place twice (``get_customer_summary`` warns about this in its
        own docstring).

        Filtered on ``!= 0``, not ``> 0``: an over-returned place has nothing
        left to collect, but a fine is still issuable there, so it must stay
        reachable from the statement screen.
        """
        rows = []
        seen = set()
        for addr in (summary.get('addresses') or []):
            if addr.get('address_id') is None:
                continue
            key = BottleCollectionHandler._place_key(addr)
            if key in seen:
                continue
            seen.add(key)
            if float(addr.get('place_balance') or 0) != 0:
                rows.append(addr)
        return rows

    @staticmethod
    def _build_fine_payload(flow: dict, quantity, fine_amount, notes) -> dict:
        """POST body for ``/api/v1/staff/bottles/fine``.

        A fine is keyed by ADDRESS: ``BottleFine`` carries ``address_id`` plus a
        frozen ``address_group_id`` and has no ``bottle_balance_id`` at all
        (migration ``a3e7d1f9c204`` dropped the column), and the route requires
        ``customer_id``, ``address_id``, ``quantity`` and ``fine_amount``.
        """
        payload = {
            'customer_id': flow.get('customer_id'),
            'address_id': flow.get('address_id'),
            'quantity': quantity,
            'fine_amount': fine_amount,
            'notes': notes,
        }
        # CONDITIONAL for the same reason as the collection body: a flow without
        # a token posts byte-identically to today, so nothing about the un-keyed
        # backend path changes.
        retry_token = flow.get('idempotency_key')
        if retry_token:
            payload['idempotency_key'] = retry_token
        return payload

    @staticmethod
    def _over_returned_line(language: str, value) -> str:
        """Driver-facing "over-returned by N" copy for a NEGATIVE balance.

        One helper for all three call sites (statement total, statement body,
        quantity guard) so the magnitude convention cannot drift at one of them:
        the copy supplies the direction, so what crosses is always
        ``abs(value)`` — never a minus sign the driver has to interpret at the
        door. Callers branch on the sign; this only renders.

        ``format_quantity`` rather than ``int()``: int() truncates toward zero,
        so a place at -0.5 survives the ``!= 0`` actionable filter and would
        otherwise announce "over-returned by 0".
        """
        return i18n.get(
            'staff.delivery.place_over_returned', language,
            count=format_quantity(abs(value)),
        )

    @staticmethod
    def _format_bottle_statement(summary: dict, language: str) -> str:
        """The driver-facing bottle statement, one line per distinct PLACE.

        ``get_customer_summary`` returns no scalar total by design — summing
        ``place_balance`` across ``addresses`` reports a place once per owned
        address. ``cluster_scopes`` is the backend's own one-row-per-place list,
        and its rows are keyed ``balance``, NOT ``place_balance``.

        The total is a SIGNED sum, so it goes negative once the over-returned
        places outweigh the rest. It is named the same way the body lines are —
        a bare minus sign on the header of a driver's screen reads as a bug.
        """
        scopes = summary.get('cluster_scopes') or []
        # Summed as Decimal, not float: 1.1 + 2.2 is 3.3000000000000003 in
        # binary floating point, and that noise would land on the header of a
        # driver's screen. Decimal(str(x)) keeps each scope's decimal value
        # exact, so only real fractions survive.
        total = sum(
            (Decimal(str(scope.get('balance') or 0)) for scope in scopes),
            Decimal('0'),
        )
        fines = summary.get('active_fines_count', 0)
        fine_amount = summary.get('total_fine_amount', 0)

        if total < 0:
            # Deliberately the SAME key as the per-place body line below: both
            # say "over-returned by N" about a signed bottle figure, and the
            # only difference is scope. If you re-word this for one caller, it
            # re-words for the other — add a second key instead.
            total_text = BottleCollectionHandler._over_returned_line(language, total)
        else:
            total_text = format_quantity(total)

        lines = [
            f"📊 <b>{i18n.get('staff.delivery.bottle_statement_title', language)}</b>",
            f"📦 {i18n.get('staff.delivery.total_bottles', language)}: {total_text}",
        ]
        if fines > 0:
            lines.append(
                f"⚠️ {i18n.get('staff.delivery.active_fines', language)}: {fines} "
                f"({format_currency(fine_amount, language=language)})"
            )

        body = []
        seen = set()
        for addr in (summary.get('addresses') or []):
            key = BottleCollectionHandler._place_key(addr)
            if key in seen:
                continue
            seen.add(key)
            balance = float(addr.get('place_balance') or 0)
            if balance == 0:
                continue
            title = addr.get('address_title') or addr.get('full_address', '')[:30]
            marker = ' 👥' if addr.get('is_grouped') else ''
            # An over-returned place is a real record, not a data error — name
            # the state instead of printing a bare "-3" the driver has to
            # interpret at the door.
            if balance < 0:
                detail = BottleCollectionHandler._over_returned_line(language, balance)
            else:
                detail = format_quantity(balance)
            body.append(f"• {escape_html(title)}{marker}: {detail}")

        # The empty state must key off what was RENDERED, not off owning zero
        # addresses: a customer with addresses whose places are all at zero used
        # to get a header and nothing else.
        if not body:
            lines.append(i18n.get('staff.delivery.no_bottle_balance', language))
            return '\n'.join(lines)

        lines.append('')
        lines.extend(body)
        return '\n'.join(lines)

    # ------------------------------------------------------------------
    # Standalone bottle collection flow
    # ------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def start_collection_search(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Prompt the driver to search for a customer with bottles."""
        language = await self._get_language(update, context)
        await self._clear_flow(context, update)

        text = i18n.get('staff.delivery.bottle_collection_search_prompt', language)
        cancel_keyboard = CommonKeyboards.back_button(language, "staff_cash_hub")
        if update.callback_query:
            await self._ack(update.callback_query)
            await update.callback_query.edit_message_text(
                text, reply_markup=cancel_keyboard, parse_mode='HTML'
            )
        else:
            await update.message.reply_text(
                text, reply_markup=cancel_keyboard, parse_mode='HTML'
            )
        return BOTTLE_COLLECTION_SEARCH_INPUT

    @require_auth
    @require_delivery_driver
    async def receive_collection_search(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Search customers with bottle balance > 0."""
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END

        query_text = update.message.text.strip()
        if len(query_text) < 2:
            await update.message.reply_text(
                i18n.get('staff.operator.search_too_short', language),
                parse_mode='HTML',
            )
            return BOTTLE_COLLECTION_SEARCH_INPUT

        try:
            search_type = detect_search_type(query_text)
            async with api_client as client:
                # Bottle collection: search all customers (don't filter by COD).
                # The downstream per-customer summary already handles "no bottles"
                # gracefully via 'staff.delivery.no_bottle_balance'.
                response = await client.search_customers(
                    token, query_text,
                    search_type=search_type,
                    only_with_open_cod=False,
                )

            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return BOTTLE_COLLECTION_SEARCH_INPUT

            customers = response.data if isinstance(response.data, list) else response.data.get('items', [])
            if not customers:
                await update.message.reply_text(
                    i18n.get('staff.delivery.no_customer_bottle_results', language, query=escape_html(query_text)),
                    reply_markup=CommonKeyboards.back_button(language, "staff_cash_hub"),
                    parse_mode='HTML',
                )
                return ConversationHandler.END

            # Single message + paginated inline keyboard instead of the old
            # one-message-per-result approach (driver no longer scrolls past
            # 10 separate cards just to tap one). The one place the list is cut: the keyboard draws what it is given.
            top = customers[:get_setting("STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT")]
            title = i18n.get(
                'staff.delivery.bottle_search_results_title', language,
                count=len(top),
            )
            await update.message.reply_text(
                title,
                reply_markup=DeliveryKeyboards.bottle_search_results(language, top),
                parse_mode='HTML',
            )

            return ConversationHandler.END
        except Exception as exc:
            logger.error("Error searching customers for bottle collection: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END

    @require_auth
    @require_delivery_driver
    async def show_customer_bottle_statement(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show bottle balance for selected customer + their addresses."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            customer_id = int(query.data.split('_')[-1])
            async with api_client as client:
                response = await client.get_customer_bottle_summary(token, customer_id)

            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return

            summary = response.data or {}
            flow = {'customer_id': customer_id}
            # Capture each grouped place's balance while the summary is on
            # screen: the fine prompt then states the empties physically at the
            # place without an extra round trip. Ungrouped addresses are absent
            # from the map, so nothing changes for them.
            flow['place_balances'] = self._place_balances(summary)
            context.user_data['pending_bottle_collection_flow'] = flow

            text = self._format_bottle_statement(summary, language)

            # The buttons and the qty cap must read the SAME endpoint (D7).
            # `/summary` lists one row per address the customer OWNS, while
            # `/addresses` lists one row per PLACE — a group is represented by
            # the lowest-id owned address. Building the picker from `/summary`
            # therefore offered addresses the cap lookup could never match, and
            # tapping them dead-ended on a place that has empties.
            async with api_client as client:
                addr_response = await client.get_customer_bottle_addresses(token, customer_id)

            # "The call failed" and "the call succeeded with nothing actionable"
            # are different screens and must stay different. Swallowing a
            # timeout / 500 / expired token into an empty list would print the
            # balance above a bare Back button — the exact unexplained dead end
            # this handler exists to eliminate.
            if not addr_response.success:
                await self._handle_api_response_error(update, addr_response, language)
                return

            actionable = self._actionable_places({'addresses': addr_response.data or []})

            # Remember each OFFERED place's balance so `select_address` can
            # decide whether Collect is meaningful without a second round trip.
            # Distinct from `place_balances` above, which is the fine prompt's
            # grouped-only map: this one covers every place in the picker,
            # grouped or not.
            flow['picker_place_balances'] = {
                row.get('address_id'): float(row.get('place_balance') or 0)
                for row in actionable
            }
            context.user_data['pending_bottle_collection_flow'] = flow

            if len(actionable) == 1:
                # Auto-skip the address picker: pre-select the single place with
                # a non-zero balance and jump straight to the action picker
                # (driver still chooses Collect vs. Fine).
                only_addr = actionable[0]
                flow['address_id'] = only_addr.get('address_id')
                context.user_data['pending_bottle_collection_flow'] = flow
                keyboard = DeliveryKeyboards.bottle_statement_actions(
                    language, customer_id, only_addr.get('address_id'),
                    # Nothing to collect at an over-returned place, but a fine
                    # is still issuable — the screen must stay actionable.
                    can_collect=float(only_addr.get('place_balance') or 0) > 0,
                )
            elif actionable:
                keyboard = DeliveryKeyboards.bottle_address_selection(
                    language, customer_id, actionable
                )
            else:
                keyboard = CommonKeyboards.back_button(language, "staff_cash_hub")

            await query.edit_message_text(text, reply_markup=keyboard, parse_mode='HTML')
        except Exception as exc:
            logger.error("Error showing customer bottle statement: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def select_address(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Driver selects which place they're collecting from.

        The multi-place path lands here; the single-place shortcut in
        :meth:`show_customer_bottle_statement` skips it. Both must apply the
        same rule: an over-returned place has nothing left to collect, so
        offering Collect only dead-ends the driver on the quantity guard.
        """
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)

        try:
            # Parse: staff_bottle_addr_{customer_id}_{address_id}
            parts = query.data.split('_')
            customer_id = int(parts[3])
            address_id = int(parts[4])

            flow = context.user_data.get('pending_bottle_collection_flow') or {}
            flow['customer_id'] = customer_id
            flow['address_id'] = address_id
            context.user_data['pending_bottle_collection_flow'] = flow

            # Fail OPEN when the map is missing (cleared user_data, restarted
            # bot): hiding Collect on a place that actually has empties is the
            # worse failure, and `start_collection` re-reads the live balance.
            known_balance = (flow.get('picker_place_balances') or {}).get(address_id)
            keyboard = DeliveryKeyboards.bottle_statement_actions(
                language, customer_id, address_id,
                can_collect=True if known_balance is None else float(known_balance) > 0,
            )
            await query.edit_message_text(
                i18n.get('staff.delivery.bottle_address_selected', language),
                reply_markup=keyboard,
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.error("Error selecting bottle address: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def start_collection(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show the quantity picker for bottle collection at this address.

        The driver no longer types a quantity — they pick from a numeric
        inline keyboard capped at the address's current bottle balance. This
        eliminates typo errors at the customer's door. Picking a number fires
        :meth:`pick_collection_qty` (callback ``staff_bottle_qty_*``).
        """
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            # Parse: staff_bottle_collect_{customer_id}_{address_id}
            parts = query.data.split('_')
            customer_id = int(parts[3])
            address_id = int(parts[4])

            # CLEAR ON ENTRY, before anything can go wrong or the driver can
            # type: a stale `quantity` from an abandoned pick would otherwise
            # still be armed while this screen — including both dead-end arms
            # below — is on display, and the text router would finalise it.
            flow = self._begin_flow(
                context, customer_id=customer_id, address_id=address_id
            )

            # Look up the PLACE's bottle balance so we can size the picker.
            # One place, one pool — grouped or not — so `place_balance` is the
            # only number there is: the empties standing at this door, whichever
            # member's account they sit on (spec 8).
            async with api_client as client:
                addr_response = await client.get_customer_bottle_addresses(token, customer_id)
            if not addr_response.success:
                # A failed read is not "no bottles": saying so sends the driver
                # away from a door that owes empties.
                await self._clear_flow(context, update)
                await self._handle_api_response_error(update, addr_response, language)
                return
            place_balance = 0.0
            for addr in addr_response.data or []:
                if addr.get('address_id') == address_id:
                    place_balance = float(addr.get('place_balance') or 0)
                    break

            # Over-returned and empty are DIFFERENT states and must be branched
            # apart here — before `bottle_collection_qty_picker`, whose
            # `max(0, int(balance))` clamp would render a picker with nothing on
            # it but Cancel and no word of explanation.
            if place_balance < 0:
                # Nothing to collect, but a fine is still issuable: keep the
                # actions on screen instead of dead-ending on a Back button.
                await query.edit_message_text(
                    self._over_returned_line(language, place_balance),
                    reply_markup=DeliveryKeyboards.bottle_statement_actions(
                        language, customer_id, address_id, can_collect=False,
                    ),
                    parse_mode='HTML',
                )
                return

            balance = int(place_balance)
            if balance <= 0:
                # Distinct copy from the negative arm, but the SAME actions: a
                # fine is issuable at a place with no empties too. This arm also
                # catches 0 < balance < 1 — the picker can label a place "(0.5)"
                # yet int() truncates it to 0 here — so without the actions the
                # positive fractional case would dead-end where its negative
                # mirror does not.
                await query.edit_message_text(
                    i18n.get('staff.delivery.no_bottle_balance', language),
                    reply_markup=DeliveryKeyboards.bottle_statement_actions(
                        language, customer_id, address_id, can_collect=False,
                    ),
                    parse_mode='HTML',
                )
                return

            flow['action'] = 'collect'
            flow['balance'] = balance
            context.user_data['pending_bottle_collection_flow'] = flow
            # Mirror the flow flag in Redis so any webhook-driven prompts get
            # queued instead of interrupting the picker / note step. Notes are
            # the only step that still accepts text input.
            await flow_state.mark_active(
                update.effective_user.id, 'pending_bottle_collection_flow'
            )

            await query.edit_message_text(
                i18n.get('staff.delivery.enter_bottle_collection_qty', language),
                reply_markup=DeliveryKeyboards.bottle_collection_qty_picker(
                    language, customer_id, address_id, balance
                ),
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.error("Error starting bottle collection: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def pick_collection_qty(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Store the qty selected from the inline picker and prompt for note.

        Called via callback ``staff_bottle_qty_<customer_id>_<address_id>_<qty>``.
        Once ``flow['quantity']`` is set, the global text router routes any
        typed message to :meth:`receive_collection_note`; tapping
        "💾 Save without note" instead invokes :meth:`save_collection_no_note`.
        """
        query = update.callback_query
        language = await self._get_language(update, context)

        flow = context.user_data.get('pending_bottle_collection_flow') or {}
        if flow.get('action') != 'collect':
            # The picker is still on screen but its flow is gone — the driver
            # tapped a main-menu button, or already finished this collection.
            # Answer WITH text (see `_refuse_stale_tap`); a bare answer() here
            # stopped the spinner and told the driver nothing at all.
            await self._refuse_stale_tap(
                update, language,
                reply_markup=CommonKeyboards.back_button(language, "staff_cash_hub"),
            )
            return
        await self._ack(query)

        try:
            # Parse: staff_bottle_qty_{customer_id}_{address_id}_{qty}
            parts = query.data.split('_')
            customer_id = int(parts[3])
            address_id = int(parts[4])
            qty = int(parts[5])
        except (ValueError, IndexError):
            await self._handle_error(update, context)
            return

        if qty <= 0:
            return

        flow['customer_id'] = customer_id
        flow['address_id'] = address_id
        flow['quantity'] = qty
        # THE CONFIRM STEP: the decision now exists, and the note prompt below
        # is what the driver confirms it from. One token for this decision,
        # reused by every transmission of it — see `_new_intent_token`.
        flow['idempotency_key'] = self._new_intent_token()
        context.user_data['pending_bottle_collection_flow'] = flow

        await query.edit_message_text(
            i18n.get('staff.delivery.enter_bottle_collection_note', language),
            reply_markup=DeliveryKeyboards.bottle_collection_note_prompt(language),
            parse_mode='HTML',
        )

    async def _finalize_collection(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        language: str,
        notes: str,
    ):
        """Submit the standalone bottle collection with the given (possibly empty) notes.

        Shared by :meth:`receive_collection_note` (typed note) and
        :meth:`save_collection_no_note` (button). Renders the success message
        on whichever update channel triggered it (``message`` vs. ``callback_query``).

        CLEAR IN FINALLY, the counterpart to `_begin_flow`'s clear-on-entry.
        This used to clear the flow only on SUCCESS, so after a failed POST the
        flow still carried ``action='collect'`` + ``quantity`` and the global
        text router (staff_bot/bot.py) finalised a collection for the driver's
        NEXT message — a silent re-post of a collection nobody confirmed. A
        collection that did not land must cost the driver one re-pick, never a
        phantom debit at the customer's door.
        """
        flow = context.user_data.get('pending_bottle_collection_flow') or {}
        customer_id = flow.get('customer_id')
        address_id = flow.get('address_id')
        quantity = flow.get('quantity')

        # Pick a sensible reply target for either update kind.
        async def _say(text: str, reply_markup=None):
            if update.callback_query:
                await update.callback_query.edit_message_text(
                    text, reply_markup=reply_markup, parse_mode='HTML'
                )
            else:
                await update.message.reply_text(
                    text, reply_markup=reply_markup, parse_mode='HTML'
                )

        try:
            # Inside the try so an expired session ends the flow too: leaving it
            # armed would post the collection on whatever the driver types after
            # re-authenticating.
            token = await self._get_auth_token(update, context)
            if not token:
                await self._handle_auth_error(update, language)
                return

            if not all([customer_id, address_id, quantity]):
                await _say(i18n.get('staff.error_occurred', language))
                return

            payload = {
                'customer_id': customer_id,
                'address_id': address_id,
                'quantity': quantity,
                'notes': notes,
            }
            # CONDITIONAL, and that is load-bearing: a flow dict without a token
            # — one minted by an older bot process, or by any caller that does
            # not mint — must post the exact four route keys it posts today, so
            # the backend takes its un-keyed path unchanged.
            retry_token = flow.get('idempotency_key')
            if retry_token:
                payload['idempotency_key'] = retry_token

            async with api_client as client:
                response = await client.record_bottle_collection(token, payload)

            if not response.success:
                await self._handle_submit_failure(update, response, language)
                return

            result = response.data or {}
            # `remaining_balance` is the PLACE's balance and is NOT clamped
            # (business_app/api/staff.py), so a collection can leave the place
            # over-returned. Handing a driver "Remaining balance: -3" reads as
            # an error; name the state and pass the magnitude.
            remaining = float(result.get('remaining_balance', 0) or 0)
            if remaining < 0:
                receipt = i18n.get(
                    'staff.delivery.bottle_collection_recorded_over_returned', language,
                    quantity=quantity,
                    remaining=format_quantity(abs(remaining)),
                )
            else:
                receipt = i18n.get(
                    'staff.delivery.bottle_collection_recorded', language,
                    quantity=quantity,
                    remaining=format_quantity(remaining),
                )
            await _say(receipt, reply_markup=CommonKeyboards.back_button(language, "staff_cash_hub"))
        except Exception as exc:
            logger.error("Error recording bottle collection: %s", exc, exc_info=True)
            await self._handle_error(update, context)
        finally:
            # Success, refusal, backend failure or crash — the collect flow is
            # over either way and must never be left armed for the next text.
            await self._clear_flow(context, update)

    @require_auth
    @require_delivery_driver
    async def receive_collection_note(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Finalize standalone bottle collection from a typed note."""
        language = await self._get_language(update, context)
        notes = update.message.text.strip()
        await self._finalize_collection(update, context, language, notes)
        return ConversationHandler.END

    @require_auth
    @require_delivery_driver
    async def save_collection_no_note(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Finalize collection via the 'Save without note' inline button (notes='')."""
        language = await self._get_language(update, context)
        await self._finalize_collection(update, context, language, '')

    # ------------------------------------------------------------------
    # Manual fine creation flow
    # ------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def start_fine(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start fine creation from customer statement."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)

        try:
            # Parse: staff_bottle_fine_{customer_id}_{address_id}
            parts = query.data.split('_')
            customer_id = int(parts[3])
            address_id = int(parts[4])

            # Clear on entry: `start_collection` and `start_fine` share ONE flow
            # dict and the text router dispatches on which keys are set, so a
            # quantity left by an abandoned pick must not survive into the fine
            # steps (and vice versa).
            flow = self._begin_flow(
                context, customer_id=customer_id, address_id=address_id, action='fine'
            )
            await flow_state.mark_active(
                update.effective_user.id, 'pending_bottle_collection_flow'
            )

            prompt = i18n.get('staff.delivery.enter_fine_bottle_qty', language)
            # Fining at a grouped place: the empties are pooled across the
            # members, so the driver fines against the PLACE's balance, not one
            # account's slice (spec 8). A zero place says nothing — there is no
            # figure to quote — but an over-returned one has plenty to say, and
            # going silent there was the whole reason a driver could not tell a
            # negative place from a missing one. Both branches keep the `{union}`
            # kwarg name: renaming it would make `str.format` raise, and
            # staff_bot/i18n.py catches that and prints the RAW template.
            place_balance = (flow.get('place_balances') or {}).get(address_id)
            if place_balance and place_balance < 0:
                prompt += "\n" + i18n.get(
                    'staff.delivery.fine_place_over_returned_hint', language,
                    union=format_quantity(abs(place_balance)),
                )
            elif place_balance and place_balance > 0:
                prompt += "\n" + i18n.get(
                    'staff.delivery.fine_place_union_hint', language,
                    union=format_quantity(place_balance),
                )

            await query.edit_message_text(
                prompt,
                reply_markup=CommonKeyboards.flow_cancel(language),
                parse_mode='HTML',
            )
            return BOTTLE_FINE_QTY_INPUT
        except Exception as exc:
            logger.error("Error starting bottle fine: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def receive_fine_bottle_qty(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Receive how many bottles to fine for."""
        language = await self._get_language(update, context)
        flow = context.user_data.get('pending_bottle_collection_flow') or {}
        if flow.get('action') != 'fine':
            return ConversationHandler.END

        try:
            qty = int(update.message.text.strip())
            if qty <= 0:
                raise ValueError
        except (TypeError, ValueError):
            await update.message.reply_text(
                i18n.get('staff.delivery.invalid_bottle_count', language)
            )
            return BOTTLE_FINE_QTY_INPUT

        flow['fine_quantity'] = qty
        context.user_data['pending_bottle_collection_flow'] = flow
        await update.message.reply_text(
            i18n.get('staff.delivery.enter_fine_amount', language),
            reply_markup=CommonKeyboards.flow_cancel(language),
            parse_mode='HTML',
        )
        return BOTTLE_FINE_AMOUNT_INPUT

    @require_auth
    @require_delivery_driver
    async def receive_fine_amount(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Receive monetary fine amount."""
        language = await self._get_language(update, context)
        flow = context.user_data.get('pending_bottle_collection_flow') or {}
        if flow.get('action') != 'fine':
            return ConversationHandler.END

        try:
            # `_parse_positive_amount` fences non-finite input by name; a bare
            # `float()` + `<= 0` check lets NaN and Infinity straight through.
            amount = self._parse_positive_amount(update.message.text)
        except (TypeError, ValueError):
            await update.message.reply_text(
                i18n.get('staff.delivery.invalid_amount', language)
            )
            return BOTTLE_FINE_AMOUNT_INPUT

        flow['fine_amount'] = amount
        # THE CONFIRM STEP for a fine: there is no confirm BUTTON — the driver
        # types qty, then amount, then a note, and the note message IS the
        # confirm — so this is the last state before the money-carrying POST.
        # Minting in `receive_fine_note` would mint a fresh token per typed
        # message. See `_new_intent_token`.
        flow['idempotency_key'] = self._new_intent_token()
        context.user_data['pending_bottle_collection_flow'] = flow
        await update.message.reply_text(
            i18n.get('staff.delivery.enter_fine_note', language),
            reply_markup=CommonKeyboards.flow_cancel(language),
            parse_mode='HTML',
        )
        return BOTTLE_FINE_NOTE_INPUT

    @require_auth
    @require_delivery_driver
    async def receive_fine_note(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Submit fine creation.

        Clears the flow in a ``finally`` for the same reason
        :meth:`_finalize_collection` does: the text router sends the driver's
        next message straight back here once ``fine_quantity`` and
        ``fine_amount`` are both set, so a flow left armed by a failed POST
        re-issues a real, money-carrying fine on the next thing they type.
        """
        language = await self._get_language(update, context)
        flow = context.user_data.get('pending_bottle_collection_flow') or {}
        notes = update.message.text.strip()

        try:
            # Inside the try so an expired session ends the fine flow too.
            token = await self._get_auth_token(update, context)
            if not token:
                await self._handle_auth_error(update, language)
                return ConversationHandler.END

            # The fine is keyed by ADDRESS, and `start_fine` already put one in
            # the flow — no round trip needed. (This used to re-fetch `/summary`
            # purely to look up a `bottle_balance_id`, a column dropped by
            # migration a3e7d1f9c204; the lookup always failed, so every
            # driver-issued fine bailed to a generic error.)
            customer_id = flow.get('customer_id')
            address_id = flow.get('address_id')

            if not customer_id or not address_id:
                await update.message.reply_text(i18n.get('staff.error_occurred', language))
                return ConversationHandler.END

            async with api_client as client:
                response = await client.create_bottle_fine(
                    token,
                    self._build_fine_payload(
                        flow,
                        flow.get('fine_quantity'),
                        flow.get('fine_amount'),
                        notes,
                    ),
                )

            if not response.success:
                await self._handle_submit_failure(update, response, language)
                return ConversationHandler.END

            await update.message.reply_text(
                i18n.get(
                    'staff.delivery.bottle_fine_created', language,
                    quantity=flow.get('fine_quantity'),
                    amount=format_currency(flow.get('fine_amount'), language=language),
                ),
                reply_markup=CommonKeyboards.back_button(language, "staff_cash_hub"),
                parse_mode='HTML',
            )
            return ConversationHandler.END
        except Exception as exc:
            logger.error("Error creating bottle fine: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END
        finally:
            # `flow` is a local reference, so the receipt above still reads the
            # submitted figures after the flow itself is gone.
            await self._clear_flow(context, update)

    @require_auth
    @require_delivery_driver
    async def show_my_accountability(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """My trip (spec 2026-11-25 §16.5), from ONE read of the driver hub: their own open trip (§7.1 "Trip screen"),
        or that they have none yet, or, for a co-driver, the owner's trip they work on (B-9); under it only the trip
        buttons the hub publishes (`trip_menu`). When the hub cannot be read, the screen is today's: their own trip
        read as before, under every trip button (audit §0 rule 4) but 🤝 Join when that read shows their own open
        trip (a driver with a trip of their own cannot join another)."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            hub = await self._read_driver_hub(token)
            own_trip_open = False
            if hub is not None:
                trip = hub['trip']
                session = trip.get('session')
                if trip.get('role') == 'co_driver':
                    text = membership_screen_text(
                        language, {'owner_name': trip.get('owner_name'), 'lines': (session or {}).get('lines')},
                    )
                else:
                    text = self._trip_screen_text(language, session)
            else:
                async with api_client as client:
                    response = await client.get_current_bottle_session(token)
                if not response.success:
                    await self._handle_api_response_error(update, response, language)
                    return
                text = self._trip_screen_text(language, response.data)
                own_trip_open = bool(response.data)

            await query.edit_message_text(
                text, reply_markup=DeliveryKeyboards.trip_menu(language, hub, own_trip_open=own_trip_open),
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.error("Error showing bottle session: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @staticmethod
    def _trip_screen_text(language: str, session: Optional[dict]) -> str:
        """The driver's own open trip, or that they have none yet."""
        if session:
            return format_trip_screen(language, session)
        return i18n.get('staff.delivery.bottle_accountability_no_data', language)

    async def _trip_answer_menu(self, token: Optional[str], language: str) -> InlineKeyboardMarkup:
        """The trip buttons under every trip answer (B-12, V5): one fresh read of the driver hub, made after the
        action, drawn by `trip_menu`. When the hub cannot be read, My trip's fallback: every trip button but 🤝 Join
        when the driver's own `/session/current` read shows their open trip (`_own_trip_open`)."""
        hub = await self._read_driver_hub(token)
        if hub is not None:
            return DeliveryKeyboards.trip_menu(language, hub)
        return DeliveryKeyboards.trip_menu(language, None, own_trip_open=await self._own_trip_open(token))

    @staticmethod
    async def _own_trip_open(token: Optional[str]) -> bool:
        """Whether `/session/current` (the caller's own open trip only) shows one; False when it cannot be read, so the
        full menu keeps Join and the join itself refuses what it must."""
        if not token:
            return False
        try:
            async with api_client as client:
                response = await client.get_current_bottle_session(token)
        except Exception as exc:
            logger.warning("Own trip read failed, drawing the full trip menu: %s", exc)
            return False
        return bool(response.success and response.data)

    # ------------------------------------------------------------------
    # Session: Open (Load from Warehouse)
    # ------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def start_log_loaded(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start opening a trip: ONE read (the load screen) names the picker's lines, or why they may not open one."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END

        # A fresh load, and the other pickers' drafts go: one typed number reaches one picker.
        self._drop(context, self.PICKER_FLOW_KEYS)
        try:
            async with api_client as client:
                response = await client.get_bottle_load_screen(token)
        except Exception as exc:
            logger.error("Error reading the load screen: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END
        if not response.success:
            await self._handle_api_response_error(update, response, language)
            return ConversationHandler.END

        screen = response.data or {}
        refusal = screen.get('refusal')
        if refusal:
            text = self._load_refusal_text(refusal, screen.get('open_session') or {}, language)
            await query.edit_message_text(
                text, reply_markup=await self._trip_answer_menu(token, language), parse_mode='HTML'
            )
            return ConversationHandler.END

        # The van line is the load screen's (`van_line`, `vehicles`): the bot draws it and decides nothing.
        picker = load_picker(screen)
        context.user_data[flow_state.LOAD_FLOW_KEY] = picker
        return await self._open_picker(update, context, picker)

    @staticmethod
    def _load_refusal_text(refusal: dict, open_session: dict, language: str) -> str:
        """The screen a driver who may not open a trip reads: their own trip, or the owner's trip they co-drive, one
        line per product as the refusal publishes them (spec 2026-11-25 §7.1)."""
        if refusal.get('error_code') == 'BOTTLE_SESSION_ALREADY_OPEN':
            raw_started = open_session.get('started_at')
            started = raw_started[:16].replace('T', ' ') if raw_started else i18n.get('staff.common.unknown_time', language)
            # The lines sit under the header; the instruction stays the last paragraph.
            return '\n'.join([
                i18n.get('staff.trip.already_open_header', language, started=escape_html(started)),
                *format_trip_amounts(language, refusal.get('lines'), field='loaded'),
                '',
                i18n.get('staff.delivery.bottle_session_already_open_close_first', language),
            ])
        return '\n'.join([
            i18n.get(
                'staff.error.api.membership_already_active_owner_detail', language,
                owner=escape_html(refusal.get('owner_name')),
            ),
            *format_trip_amounts(language, refusal.get('lines'), field='on_board'),
        ])

    async def _submit_load(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str,
                           picker: dict):
        """The load picker's ✅: the handover count first when the chosen van's row asks one (its published
        `handover_count_products`, spec 2026-11-18 §6.18), else the one open call."""
        if van_pending(picker):
            # The van line still waits for the driver (🔄 raced with ✅): the van choice again, and no open, which
            # would name a van he never picked (`open_body` refuses it too).
            await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
            return TRIP_PICKER_TAP
        products = handover_products(picker)
        if products:
            return await self._ask_handover_count(update, context, picker, products)
        return await self._open_trip(update, context, language, token, picker)

    async def _ask_handover_count(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, load: dict, products: list
    ) -> int:
        """The blind handover count (`stock_count` picker, pre-flight F4), drawn in the load picker's own message:
        one box per product the van row names, under the van and the driver who answered for it. It holds the load
        it opens with (`load`), and its draft replaces the load's, so a typed number reaches only the count."""
        count = new_picker("stock_count", lines_for_stock_count(products))
        count.update(purpose="handover", vehicle=chosen_vehicle(load), load=load, message=load["message"])
        context.user_data.pop(flow_state.LOAD_FLOW_KEY, None)
        context.user_data[flow_state.STOCK_COUNT_PICKER_KEY] = count
        return await self._open_picker(update, context, count)

    async def _submit_stock_count(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str, picker: dict
    ) -> int:
        """The van-stock count's ✅: the handover count opens the trip with the load it holds."""
        if picker.get("purpose") == "handover":
            return await self._open_trip(update, context, language, token, picker["load"], count=picker)
        raise ValueError(f"no van-stock count submit for {picker.get('purpose')!r}")

    # Refusals of the open after which the load screen is read again and the load picker drawn over it: a product
    # unticked since it was read (`TRIP_UNIT_NOT_COUNTED`), and the van refused (`BOTTLE_SESSION_VEHICLE_BLOCKED`,
    # whose `handover_count_changed` asks the count again from the ✅ of the picker read again).
    LOAD_SCREEN_REREAD_REFUSALS = frozenset({"TRIP_UNIT_NOT_COUNTED", "BOTTLE_SESSION_VEHICLE_BLOCKED"})

    async def _open_trip(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        language: str,
        token: str,
        load: dict,
        *,
        count: Optional[dict] = None,
    ):
        """The one open call (`trip_picker.open_body`): every typed line of the load picker (an untyped one is left
        out, opened at 0), the van when the load screen offered one (`vehicle_id`, null without one), and the handover
        `count` when one was asked (`handover_lines`). The picker on screen is `count` when there is one, else `load`.

        ✅ shows only when the load picker can be submitted (`trip_picker.ready`), so an all-zero load without a van
        reaches the backend only from a ✅ on an older message; it stays the backend's to refuse: the refusal, then the
        load picker again in a fresh message, numbers and van kept. A product unticked since the load screen was read
        (`TRIP_UNIT_NOT_COUNTED`) or the van refused (`BOTTLE_SESSION_VEHICLE_BLOCKED`): the load screen is read again
        and the load picker redrawn over it, keeping the numbers of the lines still there (`carry_values`) and the
        driver's own van answer while it still stands (`carry_van`), under the refusal: the picker's own sentence for
        a product (`staff.trip.unit_not_counted_redrawn`; the generic one says to reopen the load screen, which the
        redraw already is), the block code's for the van (`handover_count_changed` included: its ✅ asks the count
        again)."""
        on_screen = count or load
        try:
            async with api_client as client:
                response = await client.open_bottle_session(token, **open_body(load, count))
                error_code = None if response.success else getattr(response, 'error_code', None)
                screen = (
                    await client.get_bottle_load_screen(token)
                    if error_code in self.LOAD_SCREEN_REREAD_REFUSALS
                    else None
                )

            if error_code == 'BOTTLE_SESSION_EMPTY_LOAD':
                self._drop(context, (flow_state.STOCK_COUNT_PICKER_KEY,))
                return await self._redraw_picker(update, context, language, on_screen, load, refusal=response)
            if screen is not None and screen.success and not (screen.data or {}).get('refusal'):
                self._drop(context, (flow_state.STOCK_COUNT_PICKER_KEY,))
                redrawn = carry_van(load, carry_values(load, load_picker(screen.data or {})))
                if error_code == "TRIP_UNIT_NOT_COUNTED":
                    return await self._redraw_picker(
                        update,
                        context,
                        language,
                        on_screen,
                        redrawn,
                        refusal_key="staff.trip.unit_not_counted_redrawn",
                    )
                return await self._redraw_picker(update, context, language, on_screen, redrawn, refusal=response)

            self._drop(context, self.LOAD_FLOW_KEYS)
            if error_code == 'BOTTLE_SESSION_ALREADY_OPEN':
                await self._edit_picker(
                    context,
                    on_screen,
                    i18n.get("staff.delivery.bottle_session_already_open_short", language),
                    await self._trip_answer_menu(token, language),
                )
                return ConversationHandler.END
            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return ConversationHandler.END

            session = response.data or {}
            ref = (session.get('session_ref') or '')[:8]
            text = '\n'.join([
                i18n.get('staff.delivery.bottle_session_opened_header', language, ref=escape_html(ref)),
                *format_trip_amounts(language, session.get('lines'), field='loaded'),
                *([f"🚐 {format_vehicle(session['vehicle'])}"] if session.get('vehicle') else []),
            ])
            await self._edit_picker(context, on_screen, text, await self._trip_answer_menu(token, language))
            return ConversationHandler.END
        except Exception as exc:
            logger.error("Error opening bottle session: %s", exc, exc_info=True)
            self._drop(context, self.LOAD_FLOW_KEYS)
            await self._handle_error(update, context)
            return ConversationHandler.END

    # ------------------------------------------------------------------
    # The van line at Load (spec 2026-11-18 §6.18): 🔄, the van list, "I'm not in this van", 🤝 Join
    # ------------------------------------------------------------------

    @classmethod
    def _van_block_text(cls, language: str, code) -> str:
        """The sentence for a published van block code (`VehicleOpenBlock`), or the generic one for an unknown code:
        the refusal's own reading (`refusal_copy`), so the list row and the refused tap say it the same way."""
        return cls.refusal_copy(language, "BOTTLE_SESSION_VEHICLE_BLOCKED", {"block_code": code})

    @require_auth
    @require_delivery_driver
    async def change_load_van(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🔄 Another / without a van (`staff_load_van_change`): the picker's message lists the published vans and
        "without a van"; every typed number stays."""
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, "load")
        if not isinstance(picker, dict):
            return picker
        await self._ack(update.callback_query)
        change_vehicle(picker)
        set_awaiting(picker, None)
        await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
        return TRIP_PICKER_TAP

    @require_auth
    @require_delivery_driver
    async def choose_load_van(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """A van from the list (`staff_load_van_<id>`), or without one (`staff_load_van_none`, also "I'm not in this
        van" under a busy one): the picker again with that van line. A van row the load screen published with a
        `block_code` is not chosen: its reason is said and the list stays."""
        query = update.callback_query
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, "load")
        if not isinstance(picker, dict):
            return picker
        tail = query.data.rsplit("_", 1)[1]
        vehicle_id = None if tail == "none" else int(tail)
        if vehicle_id is not None and not choosable(picker, vehicle_id):
            row = vehicle_row(picker, vehicle_id)
            if row is None:
                # A van of an earlier draw of this message: the picker is drawn again as it is.
                await self._point_to_the_live_picker(update, language, strip_tapped=False)
                await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
                return TRIP_PICKER_TAP
            await self._notify_user(update, self._van_block_text(language, row.get("block_code")), show_alert=True)
            return TRIP_PICKER_TAP
        await self._ack(query)
        choose_vehicle(picker, vehicle_id)
        set_awaiting(picker, None)
        return await self._open_picker(update, context, picker)

    @require_auth
    @require_delivery_driver
    async def join_busy_van(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🤝 Join under a busy van (`bottles_join_confirm_<trip id>`, the trip id the load screen published): the
        load is left (its draft dropped, so no number reaches it) and the bot's join confirm takes over. A 🤝 from a
        message that is not the live picker's is pointed at the live one, and the load stays armed
        (`_picker_for_tap`)."""
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, "load")
        if not isinstance(picker, dict):
            return TRIP_PICKER_TAP if picker is None else picker
        self._drop(context, self.LOAD_FLOW_KEYS)
        await self.membership_handler.confirm_join_session(update, context)
        return ConversationHandler.END

    # ------------------------------------------------------------------
    # The trip picker (spec 2026-11-25 §7.1): one machine for Load, Close, Send (Choose amounts) and the receiver's
    # count (Enter other numbers)
    # ------------------------------------------------------------------
    # One message per picker, edited in place: the buttons (TRIP_PICKER_TAP), a line's typing prompt
    # (TRIP_PICKER_NUMBER), the buttons again with the number. An untyped lone line is asked without a tap, and Close
    # asks its lines one after another (`first_to_ask`, `next_to_ask`). Each conversation registers these handlers
    # bound to its own kind (`picker_callbacks`), so a typed number only ever reads its own kind's draft. Entering a
    # picker drops the other kinds' drafts, so at most one picker is live (`_live_picker`): a number typed while its
    # buttons show (the global text router, `type_into_live_picker`) or caught by a displaced conversation still
    # waiting for one reaches that picker, never the main menu.

    # Where each kind's picker lives in `user_data`.
    PICKER_DRAFT_KEYS = {
        'load': flow_state.LOAD_FLOW_KEY, 'close': flow_state.RETURN_FLOW_KEY, 'send': flow_state.SEND_PICKER_KEY,
        'count': flow_state.COUNT_PICKER_KEY, 'stock_count': flow_state.STOCK_COUNT_PICKER_KEY,
        'stock_send': flow_state.STOCK_SEND_PICKER_KEY, 'stock_receive': flow_state.STOCK_RECEIVE_PICKER_KEY,
    }

    # The pickers whose submit refuses a picker that is not `ready` in its own words (Close: "type every line",
    # B24); every other ✅ that cannot be submitted just draws its picker again (`confirm_picker`).
    OWN_NOT_READY_REFUSAL = frozenset({"close"})

    # The pickers one conversation's typed number may reach, by the kind its number handler is bound to: Load goes on
    # to the handover count after its ✅ (spec 2026-11-18 §6.18) in the same conversation, so its number reaches
    # whichever of the two is armed (one at a time: the count takes the load's place). 🔄 Hand over's conversation
    # sends water or van stock (§6.17): its number reaches whichever send picker is armed (one at a time).
    PICKER_CONVERSATION_KINDS = {"load": ("load", "stock_count"), "send": ("send", "stock_send")}

    def picker_callbacks(self, kind: str) -> PickerCallbacks:
        """`pick_line`, `type_picker_number`, `back_to_picker` and `confirm_picker` bound to one picker kind, for one
        conversation's registration. Named per kind, so a registered handler still says what it is."""
        def bind(method):
            async def bound(update: Update, context: ContextTypes.DEFAULT_TYPE):
                return await method(update, context, kind=kind)
            bound.__name__ = f"{method.__name__}_{kind}"
            bound.__qualname__ = f"{type(self).__name__}.{bound.__name__}"
            return bound

        return PickerCallbacks(
            pick=bind(self.pick_line), number=bind(self.type_picker_number),
            back=bind(self.back_to_picker), confirm=bind(self.confirm_picker),
        )

    @staticmethod
    def _load_title(language: str, picker: dict) -> str:
        """The load picker's title under its van line (spec 2026-11-18 §6.18), drawn from the load screen's `van_line`
        and the driver's answer to it: the van it opens on, "without a van", a busy van and its trip's owner, or the
        van list's question. No van line when the load screen offered no van."""
        title = i18n.get("staff.trip.load_title", language)
        kind = (picker.get("van") or {}).get("kind", "none")
        if kind == "busy":
            return i18n.get(
                "staff.trip.van_line_busy",
                language,
                vehicle=format_vehicle(busy_vehicle(picker)),
                owner=escape_html(picker["van"].get("owner_name") or i18n.get("staff.common.unknown_driver", language)),
            )
        if kind == "choose":
            return i18n.get("staff.trip.van_choose_title", language)
        if kind == "without":
            return f"{i18n.get('staff.trip.van_line_without', language)}\n\n{title}"
        if kind in ("preselected", "chosen"):
            return f"🚐 {format_vehicle(chosen_vehicle(picker))}\n\n{title}"
        return title

    @classmethod
    def _picker_title(cls, language: str, picker: dict) -> str:
        """The text above a picker's buttons. Load draws its van line (`_load_title`); Close draws the trip above its
        question (`picker['screen']`, the trip screen as it was read when the picker was drawn); Send names the
        colleague (`picker['receiver']`); the handover count names the van and the driver who answered for it."""
        kind = picker['kind']
        if kind == 'load':
            return cls._load_title(language, picker)
        if kind == 'close':
            title = i18n.get('staff.trip.close_title', language)
            return f"{picker['screen']}\n\n{title}" if picker.get('screen') else title
        if kind == 'send':
            return i18n.get('staff.trip.send_title', language, receiver=escape_html(picker['receiver']))
        if kind == 'count':
            return i18n.get('staff.trip.count_title', language)
        if kind in ('stock_send', 'stock_receive'):
            return StockTransferFlow.picker_title(language, picker)
        if kind == "stock_count" and picker.get("purpose") == "handover":
            vehicle = picker.get("vehicle") or {}
            return i18n.get(
                "staff.trip.handover_count_title",
                language,
                vehicle=format_vehicle(vehicle),
                driver=escape_html(
                    vehicle.get("accountable_driver_name") or i18n.get("staff.common.unknown_driver", language)
                ),
            )
        raise ValueError(f"no trip picker title for {kind!r}")

    @staticmethod
    def _picker_prompt(language: str, kind: str, line: dict) -> str:
        """The question a tapped line asks."""
        product = escape_html(DeliveryKeyboards.trip_line_name(language, line))
        if kind == 'load':
            return i18n.get('staff.trip.load_prompt', language, product=product)
        if kind == 'close' and line['full_and_empty']:
            # The product alone: the prompt itself says to count full and empty bottles together.
            return i18n.get('staff.trip.close_prompt_returnable', language, product=escape_html(line['label']))
        if kind == 'close':
            return i18n.get('staff.trip.close_prompt', language, product=product)
        if kind == 'send':
            return i18n.get('staff.trip.send_prompt', language, product=product, max=line['cap'])
        if kind == 'count':
            return i18n.get('staff.trip.count_prompt', language, product=product, n=line['sent'])
        if kind == 'stock_count':
            # Blind: no figure to count against (pre-flight F4).
            return i18n.get("staff.trip.stock_count_prompt", language, product=product)
        if kind in ("stock_send", "stock_receive"):
            return StockTransferFlow.picker_prompt(language, kind, line, product)
        raise ValueError(f"no trip picker prompt for {kind!r}")

    @staticmethod
    def _picker_ceiling(kind: str) -> int:
        """The largest number a line takes: a load-out is a business ceiling, and the handover count shares it (the
        open's `HandoverLine` bound); every other number (a return, a send, a count) is bounded only by what the
        ledger column holds. The backend caps the rest."""
        return MAX_BOTTLES_PER_SESSION if kind in ("load", "stock_count") else BOTTLE_RETURN_COLUMN_CEILING

    @staticmethod
    def _picker_message_of(update: Update) -> Optional[tuple]:
        message = update.callback_query.message if update.callback_query else None
        return (message.chat.id, message.message_id) if message is not None else None

    async def _picker_for_tap(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str,
                              kind: str):
        """The picker this tap belongs to; or, after refusing the tap out loud, `END` when the picker is gone (the
        driver left, the trip opened, another picker was entered) and None when the tap is on an earlier message of
        a picker still open (one redrawn fresh after a refusal: its buttons may name other lines now)."""
        picker = context.user_data.get(self.PICKER_DRAFT_KEYS[kind])
        if picker is None:
            await self._refuse_stale_tap(
                update, language,
                reply_markup=await self._trip_answer_menu(await self._get_auth_token(update, context), language),
            )
            return ConversationHandler.END
        tapped = self._picker_message_of(update)
        if tapped is not None and picker['message'] is not None and tapped != tuple(picker['message']):
            await self._point_to_the_live_picker(update, language, strip_tapped=True)
            return None
        return picker

    @staticmethod
    async def _point_to_the_live_picker(update: Update, language: str, *, strip_tapped: bool) -> None:
        """A tap the live picker cannot take, while it is still open: a neutral toast pointing at the latest message,
        never "Cancelled" (nothing was). `strip_tapped`: the tap came from an earlier message, whose buttons go (its
        text, such as the trip screen above Close, stays); the live picker is left alone."""
        query = update.callback_query
        await ack_with_toast(query, i18n.get('staff.trip.use_latest_message', language))
        if not strip_tapped:
            return
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            # Already without buttons, too old or deleted: the toast told the driver, so this is best-effort.
            logger.debug("older-picker button cleanup failed", exc_info=True)

    def _live_picker(self, context: ContextTypes.DEFAULT_TYPE) -> Optional[str]:
        """The kind of the one picker whose draft is armed, or None (none, or, against drop-on-entry, several)."""
        live = [kind for kind, key in self.PICKER_DRAFT_KEYS.items() if context.user_data.get(key) is not None]
        return live[0] if len(live) == 1 else None

    async def _redraw_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, old: dict,
                             redrawn: dict, *, refusal=None, refusal_key: Optional[str] = None,
                             notice_key: Optional[str] = None) -> int:
        """A refused ✅, for every picker (B21): the reason first (the backend's `refusal`; a backend refusal said in
        the picker's own words, `refusal_key`; or the bot's own `notice_key`), then `redrawn` in a fresh message
        under it, which is the picker from then on. `redrawn` is `old` itself, or a picker read again with `old`'s
        numbers carried onto the lines it still lists (`carry_values`). The fresh message is drawn as on entry
        (`_open_picker`): the line `first_to_ask` names is asked at once, else the buttons. The old message loses its
        buttons, so only the live picker can be tapped. The reason carries no remedy button: the picker under it is
        the way on."""
        if refusal is not None:
            reason = f"❌ {self._resolve_response_error(language, refusal, html=True)}"
        elif refusal_key is not None:
            reason = f"❌ {i18n.get(refusal_key, language)}"
        else:
            reason = i18n.get(notice_key, language)
        await context.bot.send_message(update.effective_chat.id, reason, parse_mode='HTML')
        redrawn['message'] = old['message']
        set_awaiting(redrawn, None)
        context.user_data[self.PICKER_DRAFT_KEYS[redrawn['kind']]] = redrawn
        return await self._open_picker(update, context, redrawn, fresh=True)

    async def _open_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, picker: dict, *,
                           fresh: bool = False) -> int:
        """Every picker's first draw, in the tapped message (or, `fresh`, a new one after a refusal): the line
        `first_to_ask` names, asked at once (an untyped lone line, the count's lone line, or Close walking through its
        lines), or else the buttons."""
        index = first_to_ask(picker)
        if index is not None:
            return await self._ask_line(update, context, picker, index, fresh=fresh)
        language = await self._get_language(update, context)
        await self._show_picker(update, context, picker, title=self._picker_title(language, picker), fresh=fresh)
        return TRIP_PICKER_TAP

    async def _ask_line(self, update: Update, context: ContextTypes.DEFAULT_TYPE, picker: dict, index: int, *,
                        fresh: bool = False) -> int:
        """The picker's message asks line `index` for its number, with the way back the prompt has
        (`DeliveryKeyboards.trip_picker_prompt`)."""
        language = await self._get_language(update, context)
        set_awaiting(picker, index)
        await self._draw_picker(
            update, context, picker, self._picker_question(language, picker, index),
            DeliveryKeyboards.trip_picker_prompt(language, picker), fresh=fresh,
        )
        return TRIP_PICKER_NUMBER

    @classmethod
    def _picker_question(cls, language: str, picker: dict, index: int) -> str:
        """The picker's message while line `index` is asked: its prompt, under the trip screen at Close (the driver
        counts against what the trip says), as `_picker_title` puts it above the close question, and under the van
        and who answered for it on the van-stock count, and under the receiver's question on his blind count (what he
        is counting)."""
        prompt = cls._picker_prompt(language, picker['kind'], picker['lines'][index])
        if picker['kind'] == 'close' and picker.get('screen'):
            return f"{picker['screen']}\n\n{prompt}"
        if picker["kind"] in ("stock_count", "stock_receive"):
            return f"{cls._picker_title(language, picker)}\n\n{prompt}"
        return prompt

    async def _show_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, picker: dict, *, title: str,
                           fresh: bool = False):
        """Draw the picker's buttons under `title` in its one message (`_draw_picker`)."""
        language = await self._get_language(update, context)
        await self._draw_picker(
            update, context, picker, title, DeliveryKeyboards.trip_picker(language, picker), fresh=fresh,
        )

    async def _draw_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, picker: dict, text: str,
                           markup, *, fresh: bool = False):
        """Draw the picker in its one message, edited in place. On the first draw the tapped screen becomes the
        picker; `fresh` (a redraw after a refusal, B21) sends a new message, which is the picker from then on, and
        takes the buttons off the message the picker was in (its text, such as the trip screen above Close, stays)."""
        if picker['message'] is not None and not fresh:
            await self._edit_picker(context, picker, text, markup)
            return
        if fresh and picker['message'] is not None:
            await self._strip_buttons(context, picker['message'])
        query = update.callback_query
        if not fresh and query is not None and query.message is not None:
            await query.edit_message_text(text, reply_markup=markup, parse_mode='HTML')
            picker['message'] = (query.message.chat.id, query.message.message_id)
            return
        sent = await context.bot.send_message(update.effective_chat.id, text, reply_markup=markup, parse_mode='HTML')
        picker['message'] = (sent.chat.id, sent.message_id)

    @staticmethod
    async def _strip_buttons(context: ContextTypes.DEFAULT_TYPE, message) -> None:
        """Take the buttons off an earlier picker message. Best-effort: a message already without buttons, too old
        or deleted cannot be tapped anyway, and a tap that still arrives is refused out loud (`_picker_for_tap`)."""
        chat_id, message_id = message
        try:
            await context.bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
        except Exception:
            logger.debug("earlier picker message %s kept its buttons", message_id, exc_info=True)

    @staticmethod
    async def _edit_picker(context: ContextTypes.DEFAULT_TYPE, picker: dict, text: str, reply_markup) -> None:
        """Edit the picker's message. Telegram agreeing it already shows this is fine; a message that can no
        longer be edited (deleted, too old) is replaced by a new one, which the picker keeps."""
        chat_id, message_id = picker['message']
        try:
            await context.bot.edit_message_text(
                text, chat_id=chat_id, message_id=message_id, reply_markup=reply_markup, parse_mode='HTML',
            )
        except BadRequest as exc:
            if 'not modified' in str(exc).lower():
                return
            logger.info("Trip picker message %s is gone (%s); drawing it anew", message_id, exc)
            sent = await context.bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode='HTML')
            picker['message'] = (sent.chat.id, sent.message_id)

    @require_auth
    @require_delivery_driver
    async def pick_line(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, kind: str):
        """A line tapped (`staff_pick_<kind>_<index>`): the picker's message asks for its number, with a way back."""
        query = update.callback_query
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, kind)
        if not isinstance(picker, dict):
            return picker
        index = int(query.data.rsplit('_', 1)[1])
        if index >= len(picker['lines']):
            # A button the picker no longer has (its message could not be told apart): pointed at the picker, which
            # is drawn again with every number, so the screen matches the state and draft that stay armed.
            await self._point_to_the_live_picker(update, language, strip_tapped=False)
            set_awaiting(picker, None)
            await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
            return TRIP_PICKER_TAP
        await self._ack(query)
        return await self._ask_line(update, context, picker, index)

    @require_auth
    @require_delivery_driver
    async def type_picker_number(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, kind: str):
        """A number typed in this kind's conversation, for its own armed picker (Load's: the load, or the handover
        count it went on to, `PICKER_CONVERSATION_KINDS`). When its drafts are gone (another picker was entered, so
        this conversation was displaced while still waiting), the number is handed to the one live picker and this
        conversation ends; with no live picker it is answered as timed out."""
        own = [
            own_kind
            for own_kind in self.PICKER_CONVERSATION_KINDS.get(kind, (kind,))
            if context.user_data.get(self.PICKER_DRAFT_KEYS[own_kind]) is not None
        ]
        if own:
            return await self._type_into_picker(update, context, own[0])
        live = self._live_picker(context)
        if live is not None:
            await self._type_into_picker(update, context, live)
        else:
            await self._answer_gone_flow(update, context, self.PICKER_DRAFT_KEYS[kind])
        return ConversationHandler.END

    async def type_into_live_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
        """The global text router's call (bot.py `_handle_text_message`) for text no conversation state took: a
        picker showing its buttons registers no text handler (so other flows' text still reaches them), and a number
        typed there lands on the live picker instead of the main menu. False when no picker is live.

        Every staff member's stray text passes here, so the role is not asked until a picker is found: with none,
        the text was never a driver's action, and an operator or a sales agent falls through to the main menu
        without a "not allowed" (only a driver can have entered a picker)."""
        live = self._live_picker(context)
        if live is None:
            return False
        await self._type_into_driver_picker(update, context, live)
        return True

    @require_auth
    @require_delivery_driver
    async def _type_into_driver_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str):
        await self._type_into_picker(update, context, kind)

    async def _type_into_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str):
        """The number for the line being asked. A slip (below the kind's `min_value`, or above the line's `max_value`
        where the picker has one, included) is refused with the
        same prompt, and its message is the one an Edit may fix (`accepts_edit`); a number goes on the line, and the
        picker's message asks the next line `next_to_ask` names (Close walking through its lines) or shows the
        buttons again; with no line tapped the driver is asked to tap one first and every number stays. Any other
        Edit changes nothing: it is said not to be read, with the line's prompt again while one is asked. The
        driver's message is left where it is."""
        language = await self._get_language(update, context)
        picker = context.user_data[self.PICKER_DRAFT_KEYS[kind]]
        title = self._picker_title(language, picker)
        index = picker['awaiting']
        message = update.effective_message  # an Edit of a sent message is an `edited_message` update
        if update.edited_message is not None and not accepts_edit(picker, message.message_id):
            return await self._refuse_edit(message, language, picker)
        if index is None:
            await message.reply_text(i18n.get('staff.trip.tap_a_line_first', language), parse_mode='HTML')
            return TRIP_PICKER_TAP

        minimum = min_value(kind)
        ceiling = max_value(picker, index)
        count = self._parse_count(
            message.text,
            self._picker_ceiling(kind) if ceiling is None else ceiling,
            minimum=minimum,
        )
        if count is None:
            typed = self._parse_count(message.text, BOTTLE_RETURN_COLUMN_CEILING)
            if ceiling is not None and typed is not None and typed > ceiling:
                # A whole number above the line's published cap (the van-stock Give's `free`): say the cap.
                slip_text = i18n.get("staff.stock.give.over_free", language, max=ceiling)
            elif minimum > 0:
                slip_text = i18n.get("staff.delivery.invalid_bottle_count", language)
            else:
                slip_text = i18n.get('staff.delivery.invalid_count_zero_ok', language)
            picker['slip_message_id'] = message.message_id
            await message.reply_text(
                "\n\n".join([slip_text, self._picker_prompt(language, kind, picker['lines'][index])]),
                parse_mode='HTML',
            )
            return TRIP_PICKER_NUMBER

        set_value(picker, index, count)
        set_awaiting(picker, None)
        following = next_to_ask(picker)
        if following is not None:
            return await self._ask_line(update, context, picker, following)
        await self._show_picker(update, context, picker, title=title)
        return TRIP_PICKER_TAP

    async def _refuse_edit(self, message, language: str, picker: dict) -> int:
        """An Edit the picker does not read (`accepts_edit`): it says so, with the prompt of the line still asked."""
        index = picker['awaiting']
        parts = [i18n.get('staff.trip.edit_not_read', language)]
        if index is not None:
            parts.append(self._picker_prompt(language, picker['kind'], picker['lines'][index]))
        await message.reply_text("\n\n".join(parts), parse_mode='HTML')
        return TRIP_PICKER_TAP if index is None else TRIP_PICKER_NUMBER

    @require_auth
    @require_delivery_driver
    async def back_to_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, kind: str):
        """`staff_pick_<kind>_back` under a typing prompt: the buttons again, every number kept."""
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, kind)
        if not isinstance(picker, dict):
            return picker
        await self._ack(update.callback_query)
        set_awaiting(picker, None)
        await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
        return TRIP_PICKER_TAP

    @require_auth
    @require_delivery_driver
    async def confirm_picker(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, kind: str):
        """✅ (`staff_pick_<kind>_ok`): the kind's one submit, with every number on the picker. Only a picker that can
        be submitted is (`trip_picker.ready`, owner ruling): a ✅ left on its message by a draw that has changed since
        (🔄 raced with it, a line typed elsewhere) draws the picker again as it is now, and nothing is posted. Close
        says it in its own words first (`_submit_return`, B24: every line must be answered)."""
        language = await self._get_language(update, context)
        picker = await self._picker_for_tap(update, context, language, kind)
        if not isinstance(picker, dict):
            return picker
        await self._ack(update.callback_query)
        if kind not in self.OWN_NOT_READY_REFUSAL and not ready(picker):
            set_awaiting(picker, None)
            await self._show_picker(update, context, picker, title=self._picker_title(language, picker))
            return TRIP_PICKER_TAP
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END
        set_awaiting(picker, None)
        if kind == 'load':
            return await self._submit_load(update, context, language, token, picker)
        if kind == 'close':
            return await self._submit_return(update, context, language, token, picker)
        if kind == 'send':
            return await self._submit_transfer(
                update, context, language, picker,
                lines=body_lines(picker), empty_quantity=empties_value(picker) or 0,
            )
        if kind == 'count':
            return await self._submit_count(update, context, language, picker)
        if kind == "stock_count":
            return await self._submit_stock_count(update, context, language, token, picker)
        if kind == "stock_send":
            return await self.stock_transfers.submit_send(update, context, language, token, picker)
        if kind == "stock_receive":
            return await self.stock_transfers.submit_receive(update, context, language, token, picker)
        raise ValueError(f"no trip picker submit for {kind!r}")

    # ------------------------------------------------------------------
    # Session: Close (Return to Warehouse)
    # ------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def start_return_to_warehouse(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Start closing the trip: ONE read of the trip draws it, and under it the close picker over the lines the
        backend asks at Close, each untyped (spec 2026-11-25 §16.1, §16.3).

        First the driver hub: when it publishes the refusal the close would meet now (`trip.close_block_code`, a
        co-driver's accessory stop under way, spec 2026-11-18 §6.18), that refusal and its stops are shown with the
        trip buttons instead, and no picker opens. A hub that cannot be read opens the picker as before; the close
        still refuses with the same copy."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return ConversationHandler.END

        # A fresh close, and the other pickers' drafts go: one typed number reaches one picker.
        self._drop(context, self.PICKER_FLOW_KEYS)
        hub = await self._read_driver_hub(token)
        block_code = hub["trip"].get("close_block_code") if hub is not None else None
        if block_code:
            refusal = self._resolve_api_error_message(
                language,
                error_code=block_code,
                details=hub["trip"].get("close_block_details"),
                html=True,
            )
            await query.edit_message_text(
                f"⚠️ {refusal}",
                reply_markup=DeliveryKeyboards.trip_menu(language, hub),
                parse_mode="HTML",
            )
            return ConversationHandler.END
        try:
            async with api_client as client:
                response = await client.get_current_bottle_session(token)
        except Exception as exc:
            logger.error("Error reading the trip to close: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END
        if not response.success:
            await self._handle_api_response_error(update, response, language)
            return ConversationHandler.END
        if not response.data:
            await query.edit_message_text(
                i18n.get('staff.delivery.no_active_bottle_session', language),
                reply_markup=await self._trip_answer_menu(token, language),
                parse_mode='HTML',
            )
            return ConversationHandler.END

        picker = self._close_picker(language, response.data)
        context.user_data[flow_state.RETURN_FLOW_KEY] = picker
        return await self._open_picker(update, context, picker)

    # The close refusals that mean the trip's asked lines changed since the close picker read them: the picker is
    # redrawn over the trip read again, numbers kept, instead of ending the close.
    CLOSE_LINES_CHANGED_CODES = frozenset({
        'BOTTLE_SESSION_RETURN_INCOMPLETE', 'TRIP_LINE_NOT_ASKED', 'TRIP_UNIT_NOT_COUNTED',
    })

    @staticmethod
    def _close_picker(language: str, session: dict) -> dict:
        """The close picker over the trip's asked lines, with the trip screen it is drawn under."""
        picker = new_picker('close', lines_for_close(session))
        picker['screen'] = format_trip_screen(language, session)
        return picker

    async def _submit_return(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str,
                             picker: dict):
        """The one close call, with every number on the picker.

        A line left untyped is refused here, before any call: the reason, then the picker again in a fresh message,
        numbers kept (B24). The trip's lines changed since it was read (`CLOSE_LINES_CHANGED_CODES`): a line appeared
        (`BOTTLE_SESSION_RETURN_INCOMPLETE`, its refusal said as is), or one typed is no longer asked or no longer on
        the trip (`TRIP_LINE_NOT_ASKED`, `TRIP_UNIT_NOT_COUNTED`, said as "the list below is up to date",
        `staff.trip.unit_not_counted_redrawn`); the trip is read again and the picker redrawn over the lines it asks
        now, keeping the numbers of the lines still there. Closed: the picker's message becomes each line's return
        and discrepancy."""
        key = flow_state.RETURN_FLOW_KEY
        if not all_typed(picker):
            return await self._redraw_picker(
                update, context, language, picker, picker, notice_key='staff.trip.close_every_line',
            )
        try:
            async with api_client as client:
                response = await client.close_bottle_session(token, lines=body_lines(picker))
                error_code = None if response.success else getattr(response, 'error_code', None)
                current = (
                    await client.get_current_bottle_session(token)
                    if error_code in self.CLOSE_LINES_CHANGED_CODES else None
                )

            if current is not None and current.success and current.data:
                redrawn = carry_values(picker, self._close_picker(language, current.data))
                if error_code == 'BOTTLE_SESSION_RETURN_INCOMPLETE':
                    return await self._redraw_picker(update, context, language, picker, redrawn, refusal=response)
                return await self._redraw_picker(
                    update, context, language, picker, redrawn, refusal_key='staff.trip.unit_not_counted_redrawn',
                )

            context.user_data.pop(key, None)
            if not response.success:
                await self._handle_api_response_error(update, response, language)
                return ConversationHandler.END
            await self._edit_picker(
                context, picker, "\n".join(format_trip_close_result(language, response.data or {})),
                await self._trip_answer_menu(token, language),
            )
            return ConversationHandler.END
        except Exception as exc:
            logger.error("Error closing bottle session: %s", exc, exc_info=True)
            context.user_data.pop(key, None)
            await self._handle_error(update, context)
            return ConversationHandler.END

    # ------------------------------------------------------------------
    # Transfer: Sender side
    # ------------------------------------------------------------------
    # The sender picks a colleague, then sends everything the trip can hand over or chooses the numbers on the send
    # picker, one per line with something to hand over (spec 2026-11-25 §7.1 "Send"). `pending_transfer_flow` keeps
    # the flow alive. It is stamped when the colleague list opens with the trip's lines and empties as the backend
    # published them (what the send screen shows) and the colleagues' names, and registered with `flow_state`, so
    # walking away drops it and every button left in the chat is refused out loud. It caps nothing: the backend caps
    # each number, and its refusal says which one was too high.

    # What the transfer itself drops when it starts over or ends, water or van stock (one hand-over conversation,
    # spec 2026-11-18 §6.17); every key is also in `flow_state.PENDING_FLOW_USER_DATA_KEYS`, so leaving by a menu
    # tap drops them too.
    TRANSFER_FLOW_KEYS = (
        "pending_transfer_flow",
        "pending_transfer_receiver_id",
        flow_state.SEND_PICKER_KEY,
    ) + StockTransferFlow.GIVE_FLOW_KEYS
    # The receiver's "Enter other numbers" draft: the transfer being counted, and the count picker over its asked
    # lines.
    CONFIRM_FLOW_KEYS = ('pending_confirm_transfer_id', flow_state.COUNT_PICKER_KEY)
    # The Load and Return drafts (`flow_state`), as the conversations that own them name them.
    # The load and the handover count it goes on to (spec 2026-11-18 §6.18): one flow, one conversation.
    LOAD_FLOW_KEYS = (flow_state.LOAD_FLOW_KEY, flow_state.STOCK_COUNT_PICKER_KEY)
    RETURN_FLOW_KEYS = (flow_state.RETURN_FLOW_KEY,)
    # The receiver's blind count of a van-stock transfer: a conversation and draft of its own.
    STOCK_RECEIVE_FLOW_KEYS = StockTransferFlow.RECEIVE_FLOW_KEYS
    # The five conversations a driver types trip numbers into (Load, Return, the send, the receiver's count, the
    # van-stock receiver's count) sit in handler group 0, Load first, so while two are armed a typed number goes to
    # the first one waiting for text, whichever prompt is on screen. Entering any of them drops all five drafts: an
    # earlier draft of its own and the others. A displaced one then answers its next message as timed out
    # (`_answer_gone_flow`) and ends, and its timeout drops only its own keys (bot.py `_flow_timeout(own_keys=...)`).
    PICKER_FLOW_KEYS = (
        LOAD_FLOW_KEYS + RETURN_FLOW_KEYS + TRANSFER_FLOW_KEYS + CONFIRM_FLOW_KEYS + STOCK_RECEIVE_FLOW_KEYS
    )

    # The send picker alone: what choosing amounts again, or a redrawn send screen, starts over.
    TRANSFER_DRAFT_KEYS = (flow_state.SEND_PICKER_KEY,)

    # Refusals of the amounts themselves. The colleague is still right, so what the amounts came from (the send
    # picker, or the send screen for Send all) is drawn again under the refusal, with the trip as it is now.
    SEND_SCREEN_REFUSALS = frozenset({'BOTTLE_TRANSFER_EXCEEDS_INVENTORY', 'BOTTLE_TRANSFER_NOTHING_TO_SEND'})

    @staticmethod
    def _drop(context: ContextTypes.DEFAULT_TYPE, keys) -> None:
        for key in keys:
            context.user_data.pop(key, None)

    @staticmethod
    def _transfer_flow_from(session: dict, receivers: Optional[dict] = None) -> dict:
        """What the send screen shows: the trip's `lines` as published (each line's `transferable`, the returnable
        line's empties nested in it), with the backend's one decision on whether there is anything to send
        (`transferable_any`), and `receivers`, the colleagues' names by id as the colleague list drew them, so the
        send picker can name the one picked."""
        return {
            'lines': session.get('lines') or [],
            'transferable_any': bool(session.get('transferable_any')),
            'receivers': receivers or {},
        }

    @staticmethod
    def _nothing_to_send(flow: dict) -> bool:
        """The one answer to "is there anything to hand over": the backend's `transferable_any`."""
        return not flow['transferable_any']

    @staticmethod
    def _send_lines(flow: dict) -> list:
        """The flow's lines in `format_transfer_lines`' shape, each line's `transferable` as published: every water
        line by its product (the returnable one is the full bottles), with its empties nested in it as the trip
        publishes them, so they read by the product right after it (spec 2026-11-25 §16.2 R2)."""
        return [
            {
                'kind': 'full' if line.get('returnable') else 'product',
                'product_name': line.get('product_name'), 'transferable': line.get('transferable'),
                'empties': (
                    {'transferable': line['empties'].get('transferable')} if line.get('empties') is not None else None
                ),
            }
            for line in flow['lines']
        ]

    @staticmethod
    def _send_screen(language: str, flow: dict, *, refusal: Optional[str] = None):
        """The send screen's text and buttons: Send all, or Choose amounts. `refusal` goes above it."""
        lines = [
            i18n.get('staff.delivery.transfer_send_prompt', language),
            *format_trip_amounts(language, flow['lines'], field='transferable'),
        ]
        if refusal:
            lines = [refusal, "", *lines]
        return "\n".join(lines), DeliveryKeyboards.transfer_send_choice(
            language, BottleCollectionHandler._send_lines(flow),
        )

    @staticmethod
    def _parse_count(raw_text, ceiling: int, minimum: int = 0) -> Optional[int]:
        """A whole number from `minimum` to `ceiling` typed by the driver, or None for a keypad slip."""
        try:
            count = int((raw_text or '').strip())
        except ValueError:
            return None
        return count if minimum <= count <= ceiling else None

    @staticmethod
    async def _show(update: Update, text: str, reply_markup=None):
        """Put `text` on screen: edit the tapped message, or answer the typed one."""
        if update.callback_query:
            await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode='HTML')
        else:
            await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='HTML')

    async def _live_transfer_flow(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, *,
                                  receiver_required: bool) -> Optional[dict]:
        """The sender's flow if this tap still belongs to it; otherwise refuse the tap and return None.

        Gone means the driver left (`flow_state.clear_pending_flows` owns the
        keys) or the transfer was already sent, so the tap is a stale button in
        the scrollback. A send-screen button also needs the colleague picked in
        this flow: one from an earlier send screen, tapped while a new flow is
        still at its picker, names nobody.
        """
        flow = context.user_data.get('pending_transfer_flow')
        if flow is None or (receiver_required and context.user_data.get('pending_transfer_receiver_id') is None):
            await self._refuse_stale_tap(
                update, language,
                reply_markup=await self._trip_answer_menu(await self._get_auth_token(update, context), language),
            )
            return None
        return flow

    async def _start_give(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Every entry into 🔄 Hand over's branches: the tap answered, a fresh flow (nothing an earlier, abandoned one
        picked or typed carries over, and its screens stay dead even if this one stops early; a load, a return or a
        count being typed is abandoned too, so a number meant for this hand-over never reaches it,
        `PICKER_FLOW_KEYS`). Returns `(language, token)`, token None once the sign-in failure is answered."""
        await self._ack(update.callback_query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return language, None
        self._drop(context, self.PICKER_FLOW_KEYS)
        return language, token

    @require_auth
    @require_delivery_driver
    async def start_transfer_bottles(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🔄 Hand over (My trip's row, the 🚚 screen's Give): water or van stock, as the driver hub publishes them
        (`DeliveryKeyboards.give_kinds`, spec 2026-11-18 §6.17, pre-flight F5). Both published, or the hub unreadable
        (both offered, as `trip_menu` draws every row then, audit §0 rule 4): 💧 Suv or 🚚 Mashinadagi tovar first,
        and each branch's own route refuses what it must. Van stock alone: straight to it, a driver with no trip
        included. Otherwise the water hand-over, whose own checks say why there is nothing to hand over."""
        language, token = await self._start_give(update, context)
        if not token:
            return ConversationHandler.END
        water, stock = DeliveryKeyboards.give_kinds(await self._read_driver_hub(token))
        if water and stock:
            await update.callback_query.edit_message_text(
                i18n.get("staff.stock.give.choice_title", language),
                reply_markup=DeliveryKeyboards.give_choice(language),
                parse_mode="HTML",
            )
            return BOTTLE_TRANSFER_KIND_CHOICE
        if stock:
            return await self.stock_transfers.start_give(update, context, language, token)
        return await self._start_water_transfer(update, context, language, token)

    @require_auth
    @require_delivery_driver
    async def give_water(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """💧 Suv on the choice: the water hand-over, unchanged (spec 2026-11-18 §6.17)."""
        language, token = await self._start_give(update, context)
        if not token:
            return ConversationHandler.END
        return await self._start_water_transfer(update, context, language, token)

    @require_auth
    @require_delivery_driver
    async def give_stock(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """🚚 Mashinadagi tovar on the choice: the van-stock Give (`StockTransferFlow.start_give`)."""
        language, token = await self._start_give(update, context)
        if not token:
            return ConversationHandler.END
        return await self.stock_transfers.start_give(update, context, language, token)

    async def _start_water_transfer(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str, token: str
    ):
        """The water hand-over: check the open session, then show the colleagues who may receive."""
        query = update.callback_query

        # Must have open session
        try:
            async with api_client as client:
                response = await client.get_current_bottle_session(token)
            if not response.success:
                # A failed read is not "no open session": the resolver says why.
                await self._handle_api_response_error(update, response, language)
                return ConversationHandler.END
            if not response.data:
                # A Hand over left on an old message after the trip closed, or a driver with no trip of their own
                # (audit S1): said in its own words, not Return's "Nothing to close".
                await query.edit_message_text(
                    i18n.get('staff.trip.hand_over_no_trip', language),
                    reply_markup=await self._trip_answer_menu(token, language),
                    parse_mode='HTML',
                )
                return ConversationHandler.END

            flow = self._transfer_flow_from(response.data)
            if self._nothing_to_send(flow):
                await query.edit_message_text(
                    i18n.get('staff.delivery.no_bottles_to_transfer', language),
                    reply_markup=await self._trip_answer_menu(token, language),
                    parse_mode='HTML',
                )
                return ConversationHandler.END
        except Exception as exc:
            logger.error("Error checking session for transfer: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            return ConversationHandler.END

        # Every active driver the backend says may receive from this sender, the
        # same rule the send is checked against. A failed read is not "no drivers
        # on shift": the resolver says why.
        async with api_client as client:
            drivers_response = await client.get_transfer_recipients(token)
        if not drivers_response.success:
            await self._handle_api_response_error(update, drivers_response, language)
            return ConversationHandler.END
        drivers = drivers_response.data or []

        if not drivers:
            await query.edit_message_text(
                i18n.get('staff.delivery.no_active_drivers', language),
                reply_markup=await self._trip_answer_menu(token, language),
                parse_mode='HTML',
            )
            return ConversationHandler.END

        flow['receivers'] = {
            DeliveryKeyboards.transfer_recipient_id(driver): DeliveryKeyboards.transfer_recipient_name(language, driver)
            for driver in drivers
        }
        context.user_data['pending_transfer_flow'] = flow
        await query.edit_message_text(
            i18n.get('staff.delivery.select_transfer_receiver', language),
            reply_markup=DeliveryKeyboards.driver_select_for_transfer(language, drivers),
            parse_mode='HTML',
        )
        return BOTTLE_TRANSFER_DRIVER_SELECT

    @require_auth
    @require_delivery_driver
    async def receive_transfer_driver_select(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Store the colleague and show the send screen: Send all, or Choose amounts."""
        query = update.callback_query
        language = await self._get_language(update, context)

        flow = await self._live_transfer_flow(update, context, language, receiver_required=False)
        if flow is None:
            return ConversationHandler.END
        await self._ack(query)

        data = query.data  # e.g. "staff_transfer_driver_42"
        try:
            receiver_id = int(data.split('_')[-1])
        except (ValueError, IndexError):
            await self._handle_error(update, context)
            return ConversationHandler.END

        context.user_data['pending_transfer_receiver_id'] = receiver_id
        await self._show(update, *self._send_screen(language, flow))
        return BOTTLE_TRANSFER_SEND_CHOICE

    @require_auth
    @require_delivery_driver
    async def send_all_bottles(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """"Send all": the backend sends whatever is on the truck when it books the transfer (T3)."""
        query = update.callback_query
        language = await self._get_language(update, context)
        if await self._live_transfer_flow(update, context, language, receiver_required=True) is None:
            return ConversationHandler.END
        await self._ack(query)
        return await self._submit_transfer(update, context, language, send_all=True)

    @require_auth
    @require_delivery_driver
    async def choose_transfer_amounts(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """"Choose amounts": the send screen becomes the send picker, one line per trip line (and the empties) with
        something to hand over, each untyped and capped at its published `transferable` (spec 2026-11-25 §7.1); a
        lone line is asked at once (`_open_picker`)."""
        language = await self._get_language(update, context)
        flow = await self._live_transfer_flow(update, context, language, receiver_required=True)
        if flow is None:
            return ConversationHandler.END
        await self._ack(update.callback_query)

        # A fresh picker, and the other pickers' drafts go: one typed number reaches one picker.
        self._drop(
            context,
            self.LOAD_FLOW_KEYS + self.RETURN_FLOW_KEYS + self.CONFIRM_FLOW_KEYS + self.STOCK_RECEIVE_FLOW_KEYS,
        )
        picker = new_picker('send', lines_for_send(flow))
        picker['receiver'] = flow['receivers'].get(context.user_data['pending_transfer_receiver_id']) or i18n.get(
            'staff.common.unknown_driver', language,
        )
        context.user_data[flow_state.SEND_PICKER_KEY] = picker
        return await self._open_picker(update, context, picker)

    async def _submit_transfer(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str,
                               picker: Optional[dict] = None, **amounts) -> int:
        """POST the transfer. The receipt names what the backend recorded.

        A refusal of the amounts (`SEND_SCREEN_REFUSALS`) keeps the colleague and draws again, with the trip as it
        is now, what the amounts came from: the send `picker` with every typed number kept, or, for Send all, the
        send screen. Every other answer ends the flow.
        """
        receiver_id = context.user_data.get('pending_transfer_receiver_id')
        next_state = ConversationHandler.END
        try:
            token = await self._get_auth_token(update, context)
            if not token:
                await self._handle_auth_error(update, language)
                return next_state

            async with api_client as client:
                response = await client.initiate_bottle_transfer(token, receiver_id, **amounts)

            if not response.success:
                if response.error_code in self.SEND_SCREEN_REFUSALS:
                    next_state = await self._redraw_after_send_refusal(
                        update, context, language, token, response, picker,
                    )
                if next_state == ConversationHandler.END:
                    await self._handle_api_response_error(update, response, language)
                return next_state

            transfer = response.data or {}
            ref = (transfer.get('transfer_ref') or '')[:8]
            await self._show(
                update,
                i18n.get(
                    'staff.delivery.bottle_transfer_sent_lines', language,
                    lines=format_transfer_lines(language, transfer.get('lines'), field='declared'),
                    ref=escape_html(ref),
                ),
                reply_markup=await self._trip_answer_menu(token, language),
            )
            return next_state
        except Exception as exc:
            logger.error("Error initiating bottle transfer: %s", exc, exc_info=True)
            await self._handle_error(update, context)
            next_state = ConversationHandler.END
            return next_state
        finally:
            if next_state == ConversationHandler.END:
                self._drop(context, self.TRANSFER_FLOW_KEYS)

    async def _redraw_after_send_refusal(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str,
                                         token: str, refusal, picker: Optional[dict]) -> int:
        """Draw the send again under the backend's refusal of the amounts, with the trip as it is now: the send
        `picker` (Choose amounts) in a fresh message, every typed number kept on the lines it still offers and each
        cap the trip's `transferable` now (`_redraw_picker`); for Send all, the send screen.

        Returns TRIP_PICKER_TAP or BOTTLE_TRANSFER_SEND_CHOICE, or END when there is nothing to draw: the session
        cannot be read again, or nothing is left to send. The caller then shows the refusal with its remedy button.
        """
        async with api_client as client:
            response = await client.get_current_bottle_session(token)
        if not response.success or not response.data:
            return ConversationHandler.END
        previous = context.user_data.get('pending_transfer_flow') or {}
        flow = self._transfer_flow_from(response.data, previous.get('receivers'))
        if self._nothing_to_send(flow):
            return ConversationHandler.END

        context.user_data['pending_transfer_flow'] = flow
        if picker is not None:
            redrawn = carry_values(picker, new_picker('send', lines_for_send(flow)))
            redrawn['receiver'] = picker['receiver']
            return await self._redraw_picker(update, context, language, picker, redrawn, refusal=refusal)
        self._drop(context, self.TRANSFER_DRAFT_KEYS)
        reason = f"❌ {self._resolve_response_error(language, refusal, html=True)}"
        await self._show(update, *self._send_screen(language, flow, refusal=reason))
        return BOTTLE_TRANSFER_SEND_CHOICE

    # ------------------------------------------------------------------
    # Transfer: Receiver confirmation
    # ------------------------------------------------------------------

    @require_auth
    @require_delivery_driver
    async def show_pending_transfers(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """The inbox (📥): the transfers waiting for the driver, both kinds in one list (spec 2026-11-18 §6.17). Water:
        who sent what, every line, and three answers each. Van stock (`GET /staff/stock/transfers/pending`'s
        incoming rows): who gives which products, never a number sent, with 🔢 (the blind count) and ❌ Olmadim.
        Then his own van-stock transfers still waiting for their receiver (the same read's outgoing rows, B13), under
        their own 📤 header: to whom and what he sent, each with ↩️ Cancel (`StockTransferFlow.cancel`, as on the
        receipt). A failed read of one half keeps the other half's rows and adds the resolver's line for the failed
        half; with nothing to list, a failed read is not "nothing waiting": the resolver says why. The text fits one
        Telegram message (`fit_text`, O3): past it the last rows are cut and counted in a last "yana N ta" line."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            async with api_client as client:
                response = await client.get_pending_bottle_transfers(token)
                stock_response = await client.get_pending_stock_transfers(token)

            failed = [read for read in (response, stock_response) if not read.success]
            transfers = (response.data or []) if response.success else []
            stock_pending = (stock_response.data or {}) if stock_response.success else {}
            stock_transfers = stock_pending.get("incoming") or []
            outgoing = stock_pending.get("outgoing") or []
            if failed and not transfers and not stock_transfers and not outgoing:
                # Nothing to list and a read failed: not "nothing waiting", the resolver says why.
                await self._handle_api_response_error(update, failed[0], language)
                return
            if not transfers and not stock_transfers and not outgoing:
                await query.edit_message_text(
                    i18n.get('staff.delivery.no_pending_transfers', language),
                    reply_markup=CommonKeyboards.back_button(language, callback_data="staff_cash_hub"),
                    parse_mode='HTML',
                )
                return

            incoming_rows = [DeliveryKeyboards.transfer_inbox_row(language, t) for t in transfers]
            incoming_rows += [DeliveryKeyboards.stock_inbox_row(language, t) for t in stock_transfers]
            outgoing_rows = [DeliveryKeyboards.stock_outgoing_row(language, t) for t in outgoing]
            # The water-receive line is about receiving water: drawn only while water waits.
            water_line = (
                i18n.get("staff.trip.receive_open_on_van_first", language)
                if transfers and await self._van_free_to_open(token) else None
            )
            # One half could not be read: the other half's rows stay, and the failed half says why, once.
            failed_lines = [f"⚠️ {self._resolve_response_error(language, read, html=True)}" for read in failed]

            def compose(cut: int) -> str:
                """The inbox less its last `cut` rows (his own sent ones go first, then those waiting for his
                answer), counted in one last line. Headers, the water-receive line and the failed-half lines stay; a
                section with no row left drops its header."""
                kept = len(incoming_rows) + len(outgoing_rows) - cut
                incoming_kept = incoming_rows[:kept]
                outgoing_kept = outgoing_rows[:max(0, kept - len(incoming_rows))]
                rows = []
                # The incoming header and rows only while something waits for his answer; his sent ones have theirs.
                if incoming_kept:
                    rows.append(i18n.get('staff.delivery.pending_transfers_title', language) + "\n")
                    rows.extend(incoming_kept)
                if water_line:
                    rows.extend(["", water_line] if rows else [water_line])
                if outgoing_kept:
                    if rows:
                        rows.append("")
                    rows.append(i18n.get("staff.stock.inbox.outgoing_title", language))
                    rows.extend(outgoing_kept)
                if failed_lines:
                    rows.append("")
                    rows.extend(failed_lines)
                if cut:
                    rows.append(i18n.get("staff.delivery.inbox_more", language, count=cut))
                return "\n".join(rows)

            await query.edit_message_text(
                fit_text(compose, len(incoming_rows) + len(outgoing_rows)),
                reply_markup=DeliveryKeyboards.pending_transfer_list(language, transfers, stock_transfers, outgoing),
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.error("Error fetching pending transfers: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @staticmethod
    async def _van_free_to_open(token: str) -> bool:
        """The water-receive line's one rule (spec 2026-11-18 §6.18): the load screen's `van_free_to_open` (the
        driver may open a trip of his own and a van has none), read once on this screen; False when it cannot be
        read, so a failed read shows no advice rather than a wrong one."""
        try:
            async with api_client as client:
                response = await client.get_bottle_load_screen(token)
        except Exception as exc:
            logger.warning("Load screen read for the water-receive line failed: %s", exc)
            return False
        return bool(response.success and (response.data or {}).get("van_free_to_open"))

    @staticmethod
    def _tapped_transfer_id(query) -> Optional[int]:
        """The transfer id a receiver's button carries last (`staff_transfer_<action>_<id>`), or None."""
        try:
            return int(query.data.split('_')[-1])
        except (ValueError, IndexError, AttributeError):
            return None

    async def _pending_transfer(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str,
                                transfer_id: int) -> Optional[dict]:
        """The receiver's pending transfer `transfer_id` as their inbox publishes it, or None, answered.

        The inbox is the backend's word on what still waits for them: a transfer settled since its push was drawn
        is not in it, and is refused the way the backend refuses it, before any question is asked about it.
        """
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return None
        async with api_client as client:
            response = await client.get_pending_bottle_transfers(token)
        if not response.success:
            await self._handle_api_response_error(update, response, language)
            return None
        rows = response.data if isinstance(response.data, list) else []
        transfer = next((row for row in rows if row.get('id') == transfer_id), None)
        if transfer is None:
            await self._refuse_transfer_answer(
                update, language, token, i18n.get('staff.error.api.transfer_already_handled', language),
            )
        return transfer

    async def _refuse_transfer_answer(self, update: Update, language: str, token: Optional[str], reason: str,
                                      error_code=None, details=None) -> None:
        """The receiver's Confirm, count or Reject was refused: the reason, never a fixed "failed" (already handled
        and sent to someone else each need a different next step). On a tap it replaces the tapped message (the
        count picker's, for a count), with the code's remedy above the trip buttons (`_trip_answer_menu`); otherwise it
        answers below."""
        text = f"❌ {reason}"
        if update.callback_query:
            await update.callback_query.edit_message_text(
                text,
                reply_markup=self._with_remedy(
                    language, error_code, await self._trip_answer_menu(token, language), details,
                ),
            )
        else:
            await update.message.reply_text(text, reply_markup=self._with_remedy(language, error_code, details=details))

    @require_auth
    @require_delivery_driver
    async def start_transfer_custom_confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Entry point: the receiver taps "Enter other numbers". The tapped message becomes the count picker over the
        lines the backend says the sender asked about (`asked`), each pre-filled with the sent number and showing it
        (spec 2026-11-25 §7.1, B23); ✅ posts them all at once."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)

        # callback_data: staff_transfer_custom_<transfer_id>
        transfer_id = self._tapped_transfer_id(query)
        if transfer_id is None:
            await self._handle_error(update, context)
            return ConversationHandler.END

        try:
            transfer = await self._pending_transfer(update, context, language, transfer_id)
        except Exception as exc:
            logger.error("Error reading the transfer to count: %s", exc, exc_info=True)
            transfer = None
            await self._handle_error(update, context)
        if transfer is None:
            # This conversation ends here, so any count it was holding ends with it.
            self._drop(context, self.CONFIRM_FLOW_KEYS)
            return ConversationHandler.END

        # A fresh picker, and the other pickers' drafts go: one typed number reaches one picker. A count of another
        # transfer started earlier is replaced by this one.
        self._drop(context, self.PICKER_FLOW_KEYS)
        picker = new_picker('count', lines_for_count(transfer))
        context.user_data['pending_confirm_transfer_id'] = transfer_id
        context.user_data[flow_state.COUNT_PICKER_KEY] = picker
        return await self._open_picker(update, context, picker)

    @require_auth
    @require_delivery_driver
    async def receive_transfer_confirm_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """The receiver's one tap: confirm the transfer as declared, every line.

        callback_data is `staff_transfer_confirm_<id>`, or `staff_transfer_confirm_<id>_<qty>` on a message sent
        before the full / empties split. Both confirm as declared: the backend takes the numbers off the row, never
        the old button's quantity.
        """
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)

        try:
            transfer_id = int(query.data.split('_')[3])
        except (ValueError, IndexError):
            await self._handle_error(update, context)
            return

        await self._do_confirm_transfer(update, context, transfer_id, language, confirm_as_declared=True)

    async def _submit_count(self, update: Update, context: ContextTypes.DEFAULT_TYPE, language: str,
                            picker: dict) -> int:
        """The count picker's ✅: one count of the transfer, every picker line by its product and the empties (0 when
        the sender sent none). The answer replaces the picker; the count is spent whatever the backend answered."""
        transfer_id = context.user_data.get('pending_confirm_transfer_id')
        try:
            await self._do_confirm_transfer(
                update, context, transfer_id, language,
                lines=body_lines(picker), confirmed_empty=empties_value(picker) or 0,
            )
        finally:
            self._drop(context, self.CONFIRM_FLOW_KEYS)
        return ConversationHandler.END

    @require_auth
    @require_delivery_driver
    async def start_transfer_reject(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """The receiver taps Reject: ask once, naming whose trip the bottles go back to. Nothing is posted yet,
        and Back (the inbox) leaves the transfer pending. No reason is asked."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        transfer_id = self._tapped_transfer_id(query)
        if transfer_id is None:
            await self._handle_error(update, context)
            return

        try:
            transfer = await self._pending_transfer(update, context, language, transfer_id)
            if transfer is None:
                return
            sender = transfer.get('sender_name') or i18n.get('staff.common.unknown_driver', language)
            await query.edit_message_text(
                i18n.get('staff.delivery.transfer_reject_confirm', language, sender=escape_html(sender)),
                reply_markup=DeliveryKeyboards.transfer_reject_confirm(language, transfer_id),
                parse_mode='HTML',
            )
        except Exception as exc:
            logger.error("Error asking to reject a bottle transfer: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    @require_auth
    @require_delivery_driver
    async def confirm_transfer_reject(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Yes: reject the transfer. Every line goes back to the sender's trip and the backend tells them; the reply
        names them. A refusal (already settled, another driver's) shows the backend's reason.

        A count of this transfer that they were typing ("Enter other numbers") is dropped, whatever the backend answers:
        they chose to reject it, and its next number would post a count of it. A count of another transfer goes on."""
        query = update.callback_query
        await self._ack(query)
        language = await self._get_language(update, context)
        transfer_id = self._tapped_transfer_id(query)
        if transfer_id is None:
            await self._handle_error(update, context)
            return
        if context.user_data.get('pending_confirm_transfer_id') == transfer_id:
            self._drop(context, self.CONFIRM_FLOW_KEYS)
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            async with api_client as client:
                response = await client.reject_bottle_transfer(token, transfer_id)
            if not response.success:
                await self._refuse_transfer_answer(
                    update, language, token, self._resolve_response_error(language, response), response.error_code,
                    response.details,
                )
                return
            rejected = response.data or {}
            sender = rejected.get('sender_name') or i18n.get('staff.common.unknown_driver', language)
            await self._show(
                update,
                i18n.get('staff.delivery.transfer_rejected_reply', language, sender=escape_html(sender)),
                reply_markup=await self._trip_answer_menu(token, language),
            )
        except Exception as exc:
            logger.error("Error rejecting a bottle transfer: %s", exc, exc_info=True)
            await self._handle_error(update, context)

    async def _do_confirm_transfer(self, update, context, transfer_id: int, language: str, **count):
        """API call to confirm/dispute a transfer and show result.

        `count` is `confirm_as_declared=True`, or the count picker's numbers (`lines`, one per asked line by its
        product, and `confirmed_empty`). Every number on the reply is the backend's: the answer's `lines`, as
        counted and as declared. A disputed reply says an admin was notified only when the backend reports one was
        (`admins_alerted`); otherwise it asks the driver to tell one (spec 2026-11-09 §4.4).

        It leaves the "Enter other numbers" draft alone: the count picker drops its own draft, and a one-tap Confirm
        on another transfer's push must not take the count the driver is typing for this one.
        """
        token = await self._get_auth_token(update, context)
        if not token:
            await self._handle_auth_error(update, language)
            return

        try:
            async with api_client as client:
                response = await client.confirm_bottle_transfer(token, transfer_id, **count)

            if not response.success:
                await self._refuse_transfer_answer(
                    update, language, token, self._resolve_response_error(language, response), response.error_code,
                    response.details,
                )
                return

            transfer = response.data or {}
            lines = transfer.get('lines')
            counted = format_transfer_lines(language, lines, field='confirmed')
            if transfer.get('status', 'confirmed') == 'confirmed':
                text = i18n.get('staff.delivery.transfer_confirmed_lines', language, lines=counted)
            else:
                declared = format_transfer_lines(language, lines, field='declared')
                if transfer.get('admins_alerted'):
                    text = i18n.get(
                        'staff.delivery.transfer_disputed_lines', language, declared=declared, counted=counted,
                    )
                else:
                    text = i18n.get(
                        'staff.delivery.transfer_disputed_lines_no_admin', language,
                        declared=declared, counted=counted,
                    )

            await self._show(update, text, reply_markup=await self._trip_answer_menu(token, language))
        except Exception as exc:
            logger.error("Error confirming bottle transfer: %s", exc, exc_info=True)
            await self._handle_error(update, context)
