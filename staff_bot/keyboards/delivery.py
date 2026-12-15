"""
Delivery-related keyboards for Staff Bot
"""
from decimal import Decimal, InvalidOperation
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from typing import List, Dict, NamedTuple, Optional, Tuple

from shared.settings import get_setting
from staff_bot.i18n import i18n
from shared.staff_constants import (
    ADDRESS_BOUND_DELIVERY_STATUSES,
    DELIVERY_STATUS_TRANSITIONS,
    DRIVER_EXPENSE_CATEGORIES,
    FAILED_DELIVERY_REASONS,
)
from staff_bot.keyboards.common import CommonKeyboards
from staff_bot.keyboards.menu import MenuKeyboards
from staff_bot.utils import trip_picker as trip_picker_rules
from staff_bot.utils.formatters import (
    ACCEPT_BLOCK_LINE_KEYS,
    escape_html,
    format_currency,
    format_delivery_status,
    format_quantity,
    format_transfer_lines,
    format_vehicle,
)


class HandoffTap(NamedTuple):
    """What a tapped hand-in button was drawn with: the figure, the trip it belongs to and the expense claims
    waiting on that trip (``basis``)."""

    amount: Decimal
    session_id: int
    basis: Decimal


class DeliveryKeyboards:
    """Keyboards for delivery person flows"""

    @staticmethod
    def _accept_button(language: str, delivery_id: int) -> InlineKeyboardButton:
        """✅ Accept: the claim itself, one tap, wherever it is drawn (push, pool card, pool detail; B-19). Cards
        drawn before B-19 carry `staff_accept_order_<id>`, which still opens the confirm (`accept_confirm`)."""
        return InlineKeyboardButton(
            f"✅ {i18n.get('staff.delivery.accept', language)}",
            callback_data=f"staff_confirm_accept_{delivery_id}",
        )

    @staticmethod
    def order_pool_item(
        language: str, delivery_id: int, accept_block_code: Optional[str] = None
    ) -> InlineKeyboardMarkup:
        """View, and Accept unless the backend's `accept_block_code` for this driver takes it away (B-16)."""
        row = [InlineKeyboardButton(
            f"👀 {i18n.get('staff.delivery.view_details', language)}",
            callback_data=f"staff_view_order_{delivery_id}"
        )]
        if accept_block_code not in ACCEPT_BLOCK_LINE_KEYS:
            row.append(DeliveryKeyboards._accept_button(language, delivery_id))
        return InlineKeyboardMarkup([row])

    @staticmethod
    def new_order_push(
        language: str, delivery_id: int, accept_block_code: Optional[str] = None, *, joinable: bool = True
    ) -> Optional[InlineKeyboardMarkup]:
        """The new-order push's buttons for one recipient (B-14), from their `accept_block_codes` entry: Accept / Cancel
        when nothing blocks; with no trip the remedy (`session_required_remedy`) and 📦 New orders, the way back to
        Accept once the trip is open (the pool reads the block again); none when they are COD-blocked."""
        if accept_block_code == 'BOTTLE_SESSION_REQUIRED':
            rows = [list(row) for row in DeliveryKeyboards.session_required_remedy(
                language, joinable=joinable
            ).inline_keyboard]
            rows.append([InlineKeyboardButton(
                f"📦 {i18n.get('staff.menu.new_orders', language)}", callback_data="staff_new_orders_unified",
            )])
            return InlineKeyboardMarkup(rows)
        if accept_block_code in ACCEPT_BLOCK_LINE_KEYS:
            return None
        return InlineKeyboardMarkup([[
            DeliveryKeyboards._accept_button(language, delivery_id),
            InlineKeyboardButton(
                f"❌ {i18n.get('staff.cancel', language)}",
                callback_data=f"staff_decline_suggestion_{delivery_id}",
            ),
        ]])

    # Start a bottle trip, or join a colleague's: (label key, callback_data). The fix for a
    # BOTTLE_SESSION_REQUIRED refusal, wherever the driver meets it.
    SESSION_REQUIRED_JOIN_CALLBACK = 'bottles_join_session'
    SESSION_REQUIRED_REMEDY_BUTTONS: Tuple[Tuple[str, str], ...] = (
        ('staff.bottles.start_session', 'bottles_start_session'),
        ('staff.bottles.join_session', SESSION_REQUIRED_JOIN_CALLBACK),
    )

    @staticmethod
    def refusal_joinable(details) -> bool:
        """A `BOTTLE_SESSION_REQUIRED` refusal's `details.joinable`, or a `/delivery/active` body's `joinable` (B-18);
        one without it keeps Join."""
        return details.get('joinable', True) if isinstance(details, dict) else True

    @staticmethod
    def session_required_remedy(
        language: str, back_callback: Optional[str] = None, *, joinable: bool = True
    ) -> InlineKeyboardMarkup:
        """Start a trip / Join a colleague's, one per row, then Back to ``back_callback`` when given.

        Join is drawn only when ``joinable``: the backend's word that a trip is open for this driver to join
        (`details.joinable` on the refusal, the pool's or the push's `joinable`; B-18). Callers pass True when the
        field is missing, so a backend that does not publish it keeps today's Join.
        """
        rows = [
            [InlineKeyboardButton(i18n.get(label_key, language), callback_data=callback_data)]
            for label_key, callback_data in DeliveryKeyboards.SESSION_REQUIRED_REMEDY_BUTTONS
            if joinable or callback_data != DeliveryKeyboards.SESSION_REQUIRED_JOIN_CALLBACK
        ]
        if back_callback:
            rows.append([InlineKeyboardButton(i18n.get('staff.back', language), callback_data=back_callback)])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def accept_confirm(language: str, delivery_id: int) -> InlineKeyboardMarkup:
        """Confirm order acceptance"""
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    f"✅ {i18n.get('staff.confirm', language)}",
                    callback_data=f"staff_confirm_accept_{delivery_id}"
                ),
                InlineKeyboardButton(
                    f"❌ {i18n.get('staff.cancel', language)}",
                    callback_data="staff_new_orders"
                )
            ]
        ])

    @staticmethod
    def order_detail_actions(
        language: str,
        delivery_id: int,
        order_id: int = None,
        can_mark_preparing: bool = False,
        back_callback: str = "staff_new_orders",
        can_accept: bool = True,
        accept_block_code: Optional[str] = None,
        joinable: bool = True,
    ) -> InlineKeyboardMarkup:
        """Actions for pool order details.

        ``can_accept`` is the backend's ``is_claimable`` for this delivery: a
        detail view opened after the order was taken or moved to another day
        offers no Accept, because the claim could only be refused. A claimable
        order whose ``accept_block_code`` takes Accept away (B-16) offers the
        remedy instead when the driver needs a trip, and nothing when they are
        COD-blocked. ``can_mark_preparing`` is the backend's flag (B-17).
        """
        keyboard = []
        if can_accept and accept_block_code == 'BOTTLE_SESSION_REQUIRED':
            keyboard.extend(
                list(row) for row in DeliveryKeyboards.session_required_remedy(
                    language, joinable=joinable
                ).inline_keyboard
            )
        elif can_accept and accept_block_code not in ACCEPT_BLOCK_LINE_KEYS:
            keyboard.append([DeliveryKeyboards._accept_button(language, delivery_id)])

        if can_mark_preparing and order_id:
            keyboard.append([InlineKeyboardButton(
                f"🛠️ {i18n.get('staff.delivery.mark_preparing', language)}",
                callback_data=f"staff_mark_preparing_{order_id}"
            )])

        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data=back_callback
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def active_delivery_actions(
        language: str,
        delivery_id: int,
        current_status: str,
        address_id: Optional[int] = None,
        *,
        forward_remedy: Optional[InlineKeyboardMarkup] = None,
        navigable: bool = True,
    ) -> InlineKeyboardMarkup:
        """Action buttons for an active delivery based on current status.

        ``address_id`` is the order address the screen's text was drawn from. Each
        status button carries it after a colon, so the step the driver taps answers
        for the address they were looking at (R10, read back by
        :meth:`parse_status_callback`). None draws no suffix.

        ``forward_remedy`` is drawn instead of the forward steps when the backend says the trip guard would refuse
        them (the row's `progress_block_code`, B-21); ❌ Failed stays, the trip guard does not apply to it.
        ``navigable`` is False when the stop has no destination coordinates: 📍 Navigate would only say "no address"
        (B-22).
        """
        keyboard = []
        drawn = f":{address_id}" if address_id is not None else ""

        if forward_remedy is not None:
            keyboard.extend(list(row) for row in forward_remedy.inline_keyboard)

        # Status transition buttons
        allowed_next = DELIVERY_STATUS_TRANSITIONS.get(current_status, [])
        for next_status in allowed_next:
            if forward_remedy is not None and next_status != 'failed':
                continue
            if next_status == 'failed':
                emoji = "❌"
            else:
                emoji = {
                    'picked_up': '📦',
                    'in_transit': '🚚',
                    'arrived': '📍',
                    'delivered': '✅',
                }.get(next_status, '➡️')

            keyboard.append([InlineKeyboardButton(
                f"{emoji} {i18n.get(f'staff.delivery.status.{next_status}', language)}",
                callback_data=f"staff_status_{delivery_id}_{next_status}{drawn}"
            )])

        # Navigate button (opens Yandex Maps route)
        if navigable:
            keyboard.append([InlineKeyboardButton(
                f"📍 {i18n.get('staff.delivery.navigate', language)}",
                callback_data=f"staff_navigate_{delivery_id}"
            )])

        # Back button
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_active_deliveries"
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def parse_status_callback(data) -> Tuple[int, str, Optional[int]]:
        """Read back ``(delivery_id, status, address_id)`` from a status button.

        The inverse of the callback minted in :meth:`active_delivery_actions`.
        ``address_id`` is None for a button that carries no suffix (drawn before
        R10, or from a row with no address). A malformed delivery id still raises
        ``ValueError``, as the bare ``split('_')`` parse did.
        """
        return DeliveryKeyboards._parse_drawn_step(data, id_at=2)

    # The steps whose confirm asks its own question and labels its own ✅ Yes (spec 2026-12-11
    # driver-status-step-confirmations): `staff.delivery.confirm_step.<status>` and
    # `staff.delivery.confirm_yes.<status>`. Any other status that reaches the confirm keeps the generic
    # `staff.delivery.confirm_status` / `staff.confirm`.
    STEP_CONFIRM_STATUSES = frozenset({'in_transit', 'arrived', 'delivered'})

    @staticmethod
    def step_confirm_copy_keys() -> List[str]:
        """Every key the step confirm reads by status, for the /health required-key set (`i18n`)."""
        return [
            f"staff.delivery.confirm_{kind}.{status}"
            for status in sorted(DeliveryKeyboards.STEP_CONFIRM_STATUSES)
            for kind in ("step", "yes")
        ]

    @staticmethod
    def step_confirm_question(language: str, status: str) -> str:
        """The question the status-step confirm asks above :meth:`step_confirm`'s buttons.

        Its own copy for each of `STEP_CONFIRM_STATUSES`, the generic "Change status to …?" for any other status, so
        the question and the Yes label are picked by the same rule in one class.
        """
        if status in DeliveryKeyboards.STEP_CONFIRM_STATUSES:
            return i18n.get(f'staff.delivery.confirm_step.{status}', language)
        return i18n.get(
            'staff.delivery.confirm_status', language,
            status=format_delivery_status(status, language),
        )

    @staticmethod
    def step_confirm(
        language: str, delivery_id: int, status: str, address_id: Optional[int] = None,
    ) -> InlineKeyboardMarkup:
        """The status-step confirm: ⬅️ Back on its own top row, ✅ Yes on the row under it.

        Back sits where the tapped status button was, so the second tap of a double tap
        lands on it and files nothing; it returns to the stop. Yes carries the address
        the screen was drawn with (R10, read back by :meth:`parse_execute_callback`) for
        the address-bound steps only, so a Yes tapped after `/start` or a restart still
        answers for it. None draws no suffix.
        """
        drawn = (
            f":{address_id}"
            if address_id is not None and status in ADDRESS_BOUND_DELIVERY_STATUSES
            else ""
        )
        if status in DeliveryKeyboards.STEP_CONFIRM_STATUSES:
            yes_label = i18n.get(f'staff.delivery.confirm_yes.{status}', language)
        else:
            yes_label = i18n.get('staff.confirm', language)
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data=f"staff_view_active_{delivery_id}",
            )],
            [InlineKeyboardButton(
                f"✅ {yes_label}",
                callback_data=f"staff_execute_status_{delivery_id}_{status}{drawn}",
            )],
        ])

    @staticmethod
    def parse_execute_callback(data) -> Tuple[int, str, Optional[int]]:
        """Read back ``(delivery_id, status, address_id)`` from a confirm's ✅ Yes.

        The inverse of the callback minted in :meth:`step_confirm`. A Yes drawn
        before the suffix existed reads ``address_id`` None.
        """
        return DeliveryKeyboards._parse_drawn_step(data, id_at=3)

    @staticmethod
    def _parse_drawn_step(data, *, id_at: int) -> Tuple[int, str, Optional[int]]:
        """``<words>_{delivery_id}_{status}[:{address_id}]``, the id the ``id_at``-th word."""
        head, _, drawn = str(data).partition(":")
        parts = head.split("_")
        return int(parts[id_at]), "_".join(parts[id_at + 1:]), int(drawn) if drawn.isdigit() else None

    @staticmethod
    def single_stop_nav_url(lat, lng) -> str:
        """Yandex Maps route to one stop from the driver's own position (the leading `~`).

        The one copy: the Navigate screen and the "Address changed" alert both open it.
        """
        return f"https://yandex.uz/maps/?rtext=~{lat},{lng}&rtt=auto"

    @staticmethod
    def _open_maps_row(language: str, lat, lng) -> List[InlineKeyboardButton]:
        """The 🗺 Open Maps URL row both single-stop keyboards lead with."""
        return [InlineKeyboardButton(
            f"🗺 {i18n.get('staff.delivery.open_maps', language)}",
            url=DeliveryKeyboards.single_stop_nav_url(lat, lng),
        )]

    @staticmethod
    def navigate_actions(language: str, delivery_id: int, lat, lng) -> InlineKeyboardMarkup:
        """The Navigate screen: open the route in maps, or go back to the stop."""
        return InlineKeyboardMarkup([
            DeliveryKeyboards._open_maps_row(language, lat, lng),
            [InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data=f"staff_view_active_{delivery_id}",
            )],
        ])

    @staticmethod
    def address_changed_actions(language: str, delivery_id: int, lat, lng) -> InlineKeyboardMarkup:
        """The "Address changed" alert: navigate to the NEW place, or open the stop."""
        return InlineKeyboardMarkup([
            DeliveryKeyboards._open_maps_row(language, lat, lng),
            [InlineKeyboardButton(
                f"📋 {i18n.get('staff.route.open_stop', language)}",
                callback_data=f"staff_view_active_{delivery_id}",
            )],
        ])

    @staticmethod
    def failed_reasons(language: str, delivery_id: int) -> InlineKeyboardMarkup:
        """Failed delivery reason selection"""
        keyboard = []
        for reason in FAILED_DELIVERY_REASONS:
            keyboard.append([InlineKeyboardButton(
                i18n.get(f'staff.delivery.reason.{reason}', language),
                callback_data=f"staff_failed_reason_{delivery_id}_{reason}"
            )])

        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data=f"staff_view_active_{delivery_id}"
        )])

        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def door_back_row(language: str, delivery_id: int) -> List[InlineKeyboardButton]:
        """⬅️ Back, the top row of every at-door screen before Delivered is filed: the cash options and the
        bottle prompt (spec 2026-12-11 driver-status-step-confirmations). It files nothing and returns to the
        stop (`StatusUpdateHandler.leave_door_flow`). On top, where the tapped Delivered button was, so the
        second tap of a double tap lands on it."""
        return [InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data=f"staff_door_back_{delivery_id}",
        )]

    @staticmethod
    def cash_collection_options(
        language: str, delivery_id: int, amount: float
    ) -> InlineKeyboardMarkup:
        """Explicit delivery-completion cash collection options, under ⬅️ Back (:meth:`door_back_row`)."""
        return InlineKeyboardMarkup([
            DeliveryKeyboards.door_back_row(language, delivery_id),
            [InlineKeyboardButton(
                f"✅ {i18n.get('staff.delivery.confirm_cash', language, amount=f'{amount:,.0f}')}",
                callback_data=f"staff_cash_full_{delivery_id}"
            )],
            [InlineKeyboardButton(
                f"✏️ {i18n.get('staff.delivery.edit_cash', language)}",
                callback_data=f"staff_cash_partial_{delivery_id}"
            )],
            [InlineKeyboardButton(
                f"❌ {i18n.get('staff.delivery.no_cash_collected', language)}",
                callback_data=f"staff_cash_none_{delivery_id}"
            )],
        ])

    # ------------------------------------------------------------------
    # Driver cash handoff — ONE DECISION. Do not split this in two.
    # ------------------------------------------------------------------
    HANDOFF_ALL_CALLBACK = "staff_reconcile_submit_all"

    @staticmethod
    def freeze_handoff_amount(remaining_amount) -> Optional[Decimal]:
        """Freeze the server's ``remaining_cash_to_submit`` at money precision.

        Returns ``None`` when there is nothing to hand off. That is not a
        formatting detail: a handoff button that names no amount has nothing to
        record, and the only way for the tap to acquire an amount would be to
        let the server re-derive one from live data at tap time — which is the
        defect this whole surface exists to prevent.
        """
        if remaining_amount is None:
            return None
        try:
            amount = Decimal(str(remaining_amount)).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return None
        return amount if amount > Decimal("0.00") else None

    @staticmethod
    def format_handoff_amount(amount: Decimal) -> str:
        """Render the frozen figure WITHOUT rounding any of it away.

        Whole amounts keep today's ``120,000`` look; a fractional remainder is
        shown in full rather than silently dropped, because this string is the
        number the driver agrees to hand over and the number that is recorded.
        """
        if amount == amount.to_integral_value():
            return f"{amount:,.0f}"
        return f"{amount:,.2f}"

    @staticmethod
    def parse_handoff_callback(data) -> Optional["HandoffTap"]:
        """Read back what the tapped handoff button was drawn with: its amount, its trip and its basis.

        The inverse of the callback minted in :meth:`reconciliation_actions`: exactly four fields. A button
        drawn before the trip and the basis travelled with it (amount only), and anything malformed, answers
        ``None`` -- the caller must then redraw the screen and never post, because a tap that names no trip or
        no basis would hand the decision back to the server.
        """
        if not data:
            return None
        parts = str(data).split(":")
        if len(parts) != 4 or parts[0] != DeliveryKeyboards.HANDOFF_ALL_CALLBACK:
            return None
        try:
            amount = Decimal(parts[1]).quantize(Decimal("0.01"))
            basis = Decimal(parts[3]).quantize(Decimal("0.01"))
            session_id = int(parts[2])
        except (InvalidOperation, ValueError):
            return None
        if not (amount.is_finite() and basis.is_finite()):
            return None
        if amount <= Decimal("0.00") or basis < Decimal("0.00") or session_id <= 0:
            return None
        return HandoffTap(amount=amount, session_id=session_id, basis=basis)

    @staticmethod
    def reconciliation_actions(
        language: str,
        can_submit: bool = True,
        remaining_amount: float = None,
        session_id: Optional[int] = None,
        basis=None,
    ) -> InlineKeyboardMarkup:
        """Actions for the driver's reconciliation session view.

        ONE DECISION — the handoff button's label and its callback payload are
        minted from a SINGLE frozen value, the ``remaining_cash_to_submit`` of
        the very session payload this screen was drawn from. The amount the
        driver reads and the amount the tap posts are the same object; they
        cannot drift apart on a later edit because there is only one of them.

        Do NOT restore an amount-less ``staff_reconcile_submit_all`` callback.
        That button posted ``{}``, which made the server recompute the handoff
        from live ``CashCollectionEvent``s at tap time — so a COD collection
        landing between the render and the tap was written into a cash-custody
        record for an amount the driver never saw (sweep #8: shown 120,000,
        recorded 150,000). If there is nothing to hand off there is no button;
        if there is, the button names its own amount.
        """
        keyboard = []
        if can_submit:
            frozen_amount = DeliveryKeyboards.freeze_handoff_amount(remaining_amount)
            frozen_basis = Decimal(str(basis or 0)).quantize(Decimal("0.01"))
            if frozen_amount is not None and session_id is not None:
                label = i18n.get(
                    'staff.delivery.handoff_remaining_cash',
                    language,
                    amount=DeliveryKeyboards.format_handoff_amount(frozen_amount),
                )
                keyboard.append([InlineKeyboardButton(
                    f"💵 {label}",
                    # The literal prefix stays inline so the static routing
                    # guard in tests/unit/test_staff_bot_routing_regressions.py
                    # keeps seeing this callback.
                    callback_data=f"staff_reconcile_submit_all:{frozen_amount}:{session_id}:{frozen_basis}"
                )])
            keyboard.append([InlineKeyboardButton(
                f"✏️ {i18n.get('staff.delivery.edit_reconciliation_cash', language)}",
                callback_data="staff_reconcile_submit"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_back_to_main"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def cod_debtor_list(
        language: str, customers: List[Dict], page: int, total_pages: int
    ) -> InlineKeyboardMarkup:
        """Inline list of COD debtors — **USER ROWS ONLY** (owner ruling A7).

        A7, verbatim: *"in staff bot there won't be any 'office' row in debtors
        list. The debtors list only shows the users, and the office debt is
        included in each coworker's debt."* There is no 🏢 place row and no
        place screen behind it; the office's debt reaches the driver through
        every coworker's row instead (A6/R-A), composed by
        ``StaffService.paginate_cod_debtors_for_staff``.

        WHY THE ``row_type`` DISPATCH SURVIVES THE DELETION. A place row is
        keyed on ``place_group_id`` and carries NO ``id``, so reading ``c['id']``
        unconditionally crashed the WHOLE list with ``KeyError: 'id'`` as soon as
        one place group existed. The service no longer emits such a row, but a
        staff_bot newer than its business_app (the documented deploy-skew window)
        can still be handed one — so anything that is not a person row is SKIPPED
        rather than rendered, and never subscripted.

        Person rows keep the existing ``staff_cod_customer_<id>`` callback (same
        statement view as before) and gain a ``👥xN`` marker only when the row
        represents several linked accounts. Page flips go through
        ``staff_cod_list_page_<n>``.
        """
        keyboard = []
        for c in customers:
            # A7: no place doorway. Skip defensively — never subscript a row
            # whose family we do not render.
            if c.get('row_type') == 'place' or c.get('id') is None:
                continue
            first = c.get('first_name') or ''
            last = c.get('last_name') or ''
            # Single-line name + amount. Telegram inline buttons render on one
            # line and truncate, so the phone is NOT crammed here — it's shown
            # on the customer's statement page once a row is tapped.
            name = (f"{first} {last}".strip() or c.get('phone') or '—')[:40]
            try:
                cluster_size = int(c.get('cluster_member_count') or 1)
            except (TypeError, ValueError):
                cluster_size = 1
            if cluster_size > 1:
                # One person, several phone accounts — the amount is the sum
                # across them, so say so rather than looking like a wrong total.
                name = f"{name} 👥x{cluster_size}"
            amount = format_currency(c.get('total_outstanding_amount') or 0, language=language)
            keyboard.append([InlineKeyboardButton(
                f"👤 {name} — 💰 {amount}",
                callback_data=f"staff_cod_customer_{c['id']}"
            )])
        if total_pages > 1:
            keyboard.append(CommonKeyboards.pagination(language, page, total_pages, 'staff_cod_list'))
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def cod_statement_actions(
        language: str,
        customer_id: int,
        *,
        can_collect: bool = True,
        collect_full: bool = True,
        back_callback: str = "staff_back_to_main",
    ) -> InlineKeyboardMarkup:
        """Actions available from a customer's COD debt statement.

        ``collect_full`` is the backend's ``collectible_now > 0`` (B-28): a PENDING-only debt is listed but
        collects nothing, so 💸 Collect full is not drawn for it. ✏️ Custom keeps ``can_collect``.
        """
        keyboard = []
        if can_collect and collect_full:
            keyboard.append([InlineKeyboardButton(
                f"💸 {i18n.get('staff.delivery.collect_full_cod', language)}",
                callback_data=f"staff_cod_collect_full_{customer_id}"
            )])
        if can_collect:
            keyboard.append([InlineKeyboardButton(
                f"✏️ {i18n.get('staff.delivery.collect_custom_cod', language)}",
                callback_data=f"staff_cod_collect_custom_{customer_id}"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data=back_callback
        )])
        return InlineKeyboardMarkup(keyboard)

    # ------------------------------------------------------------------
    # Bottle return keyboards
    # ------------------------------------------------------------------

    STATS_PERIOD_CHOICES = ('day', 'week', 'month')

    @staticmethod
    def stats_periods(language: str, current: str) -> InlineKeyboardMarkup:
        """The period switch under the driver's stats card (B-32), then Back.

        The current window wears a tick and stays tappable, so the row never changes shape under the thumb.
        """
        row = []
        for choice in DeliveryKeyboards.STATS_PERIOD_CHOICES:
            label = i18n.get(f'staff.stats.period.{choice}', language)
            row.append(InlineKeyboardButton(
                f"✅ {label}" if choice == current else label,
                callback_data=f"staff_stats_period_{choice}",
            ))
        return InlineKeyboardMarkup([row, [InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_back_to_main",
        )]])

    @staticmethod
    def bottle_return_options(language: str, delivery_id: int, suggested_bottles: int) -> InlineKeyboardMarkup:
        """Options for bottle return during delivery completion.

        Anchored on the PLACE's current bottle balance (`suggested_bottles`) —
        the empties standing at this door, which at a shared workplace includes
        a coworker's. The backend clamps that anchor at 0 so "All N returned"
        can never offer a negative count:
        - balance > 0  → "All N returned" / "Enter count" / "None returned"
        - balance == 0 → "0 bottles returned" / "Enter count" (the "None returned"
          row would duplicate the zero default, so it is dropped).
        Both shapes lead with ⬅️ Back (:meth:`door_back_row`).
        """
        back = DeliveryKeyboards.door_back_row(language, delivery_id)
        enter_btn = InlineKeyboardButton(
            f"✏️ {i18n.get('staff.delivery.bottles_enter_count', language)}",
            callback_data=f"staff_bottles_custom_{delivery_id}",
        )
        if suggested_bottles > 0:
            return InlineKeyboardMarkup([
                back,
                [InlineKeyboardButton(
                    f"✅ {i18n.get('staff.delivery.bottles_all_returned', language, count=suggested_bottles)}",
                    callback_data=f"staff_bottles_full_{delivery_id}",
                )],
                [enter_btn],
                [InlineKeyboardButton(
                    f"❌ {i18n.get('staff.delivery.bottles_none_returned', language)}",
                    callback_data=f"staff_bottles_none_{delivery_id}",
                )],
            ])
        return InlineKeyboardMarkup([
            back,
            [InlineKeyboardButton(
                f"✅ {i18n.get('staff.delivery.bottles_zero_returned', language)}",
                callback_data=f"staff_bottles_full_{delivery_id}",
            )],
            [enter_btn],
        ])

    @staticmethod
    def bottle_customer_result(language: str, customer_id: int) -> InlineKeyboardMarkup:
        """View bottle balance for a searched customer."""
        return InlineKeyboardMarkup([[
            InlineKeyboardButton(
                f"📊 {i18n.get('staff.delivery.view_bottle_balance', language)}",
                callback_data=f"staff_bottle_customer_{customer_id}"
            )
        ]])

    @staticmethod
    def bottle_address_selection(
        language: str, customer_id: int, addresses: list
    ) -> InlineKeyboardMarkup:
        """Select the PLACE for a standalone bottle collection.

        One button per distinct place, labelled with that place's balance —
        every member's empties at that door, not one account's slice. A shared
        place is marked 👥; an over-returned place reads ``(↩N)`` rather than a
        bare minus sign.

        The caller decides which places are listed; this only renders them (see
        ``BottleCollectionHandler._actionable_places``).
        """
        keyboard = []
        for addr in addresses:
            addr_id = addr.get('address_id')
            title = addr.get('address_title') or addr.get('full_address', '')[:30]
            place_balance = float(addr.get('place_balance') or 0)
            marker = ' 👥' if addr.get('is_grouped') else ''
            # `format_quantity`, not `int()`: int() truncates toward zero, so a
            # place at -0.5 survives the caller's `!= 0` filter and would be
            # labelled "(↩0)".
            count = (
                f"↩{format_quantity(abs(place_balance))}" if place_balance < 0
                else format_quantity(place_balance)
            )
            keyboard.append([InlineKeyboardButton(
                f"📍 {title}{marker} ({count})",
                callback_data=f"staff_bottle_addr_{customer_id}_{addr_id}"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def bottle_statement_actions(
        language: str, customer_id: int, address_id: int, *, can_collect: bool = True
    ) -> InlineKeyboardMarkup:
        """Actions on a customer's bottle balance at an address."""
        keyboard = []
        if can_collect:
            keyboard.append([InlineKeyboardButton(
                f"📦 {i18n.get('staff.delivery.collect_bottles', language)}",
                callback_data=f"staff_bottle_collect_{customer_id}_{address_id}"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⚠️ {i18n.get('staff.delivery.issue_bottle_fine', language)}",
            callback_data=f"staff_bottle_fine_{customer_id}_{address_id}"
        )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def bottle_search_results(
        language: str, customers: List[Dict]
    ) -> InlineKeyboardMarkup:
        """Inline list of customers found via bottle-collection search.

        Reuses the existing ``staff_bottle_customer_<id>`` callback so tapping
        a row behaves identically to the old per-result 'View bottle balance'
        button — the simplification is purely visual (one message instead of
        N reply messages). One row per customer given: the handler cuts the list
        (STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT) and titles it with the same count.
        """
        keyboard = []
        for c in customers:
            first = c.get('first_name') or ''
            last = c.get('last_name') or ''
            name = f"{first} {last}".strip() or c.get('phone') or '—'
            phone = c.get('phone') or ''
            label = f"👤 {name} — 📞 {phone}" if phone else f"👤 {name}"
            balance = c.get('bottle_place_balance')
            if balance is not None:
                label = f"{label} ({format_quantity(balance)})"
            keyboard.append([InlineKeyboardButton(
                label,
                callback_data=f"staff_bottle_customer_{c['id']}"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def bottle_collection_qty_picker(
        language: str, customer_id: int, address_id: int, balance: int
    ) -> InlineKeyboardMarkup:
        """Inline numeric picker for collection quantity, capped at ``balance``.

        Layout: a row of 1–5, an optional row of 6–10 when balance allows, a
        prominent "All (N)" shortcut, and Cancel. Buttons replace the old text
        prompt to remove human typo errors when drivers enter quantities at a
        customer's door. The callback encodes the selected qty directly:
        ``staff_bottle_qty_<customer_id>_<address_id>_<qty>``.
        """
        balance = max(0, int(balance))
        cap = min(balance, 10)
        keyboard: List[List[InlineKeyboardButton]] = []

        if cap >= 1:
            row1 = [
                InlineKeyboardButton(
                    str(n),
                    callback_data=f"staff_bottle_qty_{customer_id}_{address_id}_{n}",
                )
                for n in range(1, min(cap, 5) + 1)
            ]
            keyboard.append(row1)
        if cap > 5:
            row2 = [
                InlineKeyboardButton(
                    str(n),
                    callback_data=f"staff_bottle_qty_{customer_id}_{address_id}_{n}",
                )
                for n in range(6, cap + 1)
            ]
            keyboard.append(row2)
        if balance >= 1:
            keyboard.append([InlineKeyboardButton(
                f"📦 {i18n.get('staff.delivery.collect_all', language)} ({balance})",
                callback_data=f"staff_bottle_qty_{customer_id}_{address_id}_{balance}",
            )])
        # `staff_flow_cancel` (not `staff_back_to_main`) so the global flow-cancel
        # handler also clears `pending_bottle_collection_flow` and stops the text
        # router from intercepting subsequent menu taps.
        keyboard.append([InlineKeyboardButton(
            f"❌ {i18n.get('staff.cancel', language)}",
            callback_data="staff_flow_cancel",
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def bottle_collection_note_prompt(language: str) -> InlineKeyboardMarkup:
        """Inline buttons for the (optional) note step.

        The driver can either type a note as text or tap "Save without note"
        to finalize with empty notes. Cancel routes via the global
        ``staff_flow_cancel`` handler so the pending flow flag is wiped.
        """
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"💾 {i18n.get('staff.delivery.save_without_note', language)}",
                callback_data="staff_bottle_collect_save_no_note",
            )],
            [InlineKeyboardButton(
                f"❌ {i18n.get('staff.cancel', language)}",
                callback_data="staff_flow_cancel",
            )],
        ])

    # ------------------------------------------------------------------
    # Session & Transfer keyboards
    # ------------------------------------------------------------------

    @staticmethod
    def hand_over_button(language: str) -> InlineKeyboardButton:
        """🔄 Hand over to another driver: My trip's row, and the 🚚 screen's Give (pre-flight F24), one entry."""
        return InlineKeyboardButton(
            f"🔄 {i18n.get('staff.menu.transfer_bottles_to_driver', language)}",
            callback_data="staff_bottle_transfer_start",
        )

    @staticmethod
    def give_kinds(hub: Optional[Dict]) -> Tuple[bool, bool]:
        """THE reading of 🔄 Hand over's two published halves (spec 2026-11-18 §6.17, pre-flight F5): `(water, stock)`,
        water to hand over (`trip.actions.hand_over`) and van stock to give (`stock.give`). Both when the hub could not
        be read (None): every row is drawn then (audit §0 rule 4) and each branch's route refuses what it must.
        `trip_menu` draws 🔄 from it and `start_transfer_bottles` asks 💧 / 🚚 from it."""
        if hub is None:
            return True, True
        actions = (hub.get("trip") or {}).get("actions") or {}
        return bool(actions.get("hand_over")), bool((hub.get("stock") or {}).get("give"))

    @classmethod
    def trip_menu(cls, language: str, hub: Optional[Dict], *, own_trip_open: bool = False) -> InlineKeyboardMarkup:
        """My trip's buttons and every trip answer's (spec 2026-11-25 §16.5, B-4…B-12), from the driver hub (`trip`,
        and its van-stock half `stock`, spec 2026-11-18 §6.17, pre-flight F5).

        Each row is drawn only when the hub publishes its action: 📦 Load (`load`), 🏢 Return (`close`), 🔄 Hand over
        (`trip.actions.hand_over` water to hand over, or `stock.give` van stock to give: one Give for both, which
        asks which when both are published), 👥 Invite (`invite`), 🤝 Join (`join`), 🚪 Leave (`leave`); 📥 Incoming
        only while transfers of either kind wait for the driver (`trip.incoming_pending`, `stock.incoming_pending`),
        counted together, as the inbox lists them together; 📤 Sent while van-stock transfers the driver sent wait for
        their receiver (`stock.outgoing_pending`, B13), to the same inbox, where each has its ↩️ Cancel. So the owner
        of an open trip sees Return, Hand over and Invite, a driver without a trip Load (and Join when a trip is open
        to join, Hand over when he may give van stock), a co-driver Leave. `hub` None (it could not be read) draws
        every row, with the way to the co-driver screens, as before the hub existed (audit §0 rule 4): the handlers
        behind them still refuse what they must.
        The one exception is 🤝 Join when `own_trip_open` (the caller's own `/session/current` read shows the
        driver's open trip): it could only be refused."""

        def row(text: str, callback_data: str) -> list:
            return [InlineKeyboardButton(text, callback_data=callback_data)]

        load = row(f"📦 {i18n.get('staff.menu.log_bottles_loaded', language)}", "staff_bottle_session_load")
        close = row(f"🏢 {i18n.get('staff.menu.return_to_warehouse', language)}", "staff_bottle_session_return")
        hand_over = [cls.hand_over_button(language)]
        # The co-driver copies carry their own icons.
        invite = row(i18n.get('staff.bottles.invite_codriver', language), 'bottles_invite_driver')
        join = row(i18n.get('staff.bottles.join_session', language), 'bottles_join_session')
        leave = row(i18n.get('staff.bottles.leave_session', language), 'bottles_leave_session')
        back = row(f"⬅️ {i18n.get('staff.back', language)}", "staff_cash_hub")

        if hub is None:
            return InlineKeyboardMarkup([
                load, close, hand_over,
                row(f"📥 {i18n.get('staff.menu.incoming_transfers', language)}", "staff_bottle_transfers_pending"),
                *([] if own_trip_open else [join]),
                row(f"🤝 {i18n.get('staff.bottles.current_membership_title', language)}", 'bottles_membership_status'),
                invite, back,
            ])

        trip, stock = hub.get('trip') or {}, hub.get('stock') or {}
        actions = trip.get('actions') or {}
        published = {**actions, 'hand_over': any(cls.give_kinds(hub))}
        rows = [
            button for flag, button in (
                ('load', load), ('close', close), ('hand_over', hand_over), ('invite', invite), ('join', join),
                ('leave', leave),
            )
            if published.get(flag)
        ]
        incoming = (trip.get("incoming_pending") or 0) + (stock.get("incoming_pending") or 0)
        if incoming > 0:
            rows.append(row(
                f"📥 {i18n.get('staff.menu.incoming_transfers_count', language, n=incoming)}",
                "staff_bottle_transfers_pending",
            ))
        outgoing = stock.get("outgoing_pending") or 0
        if outgoing > 0:
            rows.append(row(
                i18n.get('staff.menu.outgoing_transfers_count', language, n=outgoing),
                "staff_bottle_transfers_pending",
            ))
        return InlineKeyboardMarkup(rows + [back])

    @staticmethod
    def trip_line_name(language: str, line: Dict) -> str:
        """A trip picker line's name, as its button and its typing prompt say it: the empties by the product they
        belong to, "(bo'sh idish)" (spec 2026-11-25 §16.2 R2), the returnable line "(to'la + bo'sh)" where it is
        counted full and empty together (Close), "(to'la)" where the screen asks for full bottles only (Send and the
        count), else the product."""
        if line['empties']:
            return i18n.get('staff.trip.empties_label', language, product=line['empties_of'])
        if line['full_and_empty']:
            return i18n.get('staff.trip.line_full_and_empty', language, product=line['label'])
        if line['full_suffix']:
            return i18n.get('staff.trip.line_full', language, product=line['label'])
        return line['label']

    @classmethod
    def trip_picker(cls, language: str, picker: Dict) -> InlineKeyboardMarkup:
        """The trip picker (spec 2026-11-25 §7.1): one button per line with its number ("—" until typed), the cap
        it may not pass and what was sent where the screen has them; then ✅ once the picker can be submitted
        (`trip_picker.ready`), then ❌ back to the Cash hub."""
        kind = picker['kind']
        if trip_picker_rules.van_pending(picker):
            return cls._load_van_choice(language, picker)
        rows = []
        for index, line in enumerate(picker['lines']):
            value = "—" if line['value'] is None else str(line['value'])
            text = f"{cls._trip_line_icon(kind, line)} {cls.trip_line_name(language, line)}: {value}"
            if line['cap'] is not None:
                text += f" / {line['cap']}"
            if line['sent'] is not None:
                text += f" {i18n.get('staff.trip.sent_suffix', language, n=line['sent'])}"
            rows.append([InlineKeyboardButton(text, callback_data=f"staff_pick_{kind}_{index}")])
        if trip_picker_rules.van_offered(picker):
            rows.append(
                [
                    InlineKeyboardButton(
                        f"🔄 {i18n.get('staff.trip.van_change', language)}",
                        callback_data="staff_load_van_change",
                    )
                ]
            )
        if trip_picker_rules.ready(picker):
            confirm = (
                i18n.get('staff.trip.picker_send', language) if kind in ('send', 'stock_send')
                else i18n.get('staff.trip.picker_confirm', language)
            )
            rows.append([InlineKeyboardButton(f"✅ {confirm}", callback_data=f"staff_pick_{kind}_ok")])
        if kind == "stock_receive":
            # The receiver's other answer to a van-stock transfer, on his count as on its message (spec §6.17).
            rows.append([cls.stock_reject_button(language, picker["transfer_id"])])
        rows.append([cls._trip_picker_cancel(language)])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def _trip_line_icon(kind: str, line: Dict) -> str:
        """💧 a water line, ♻️ its empties, 🧰 a van-stock box (an accessory, never a trip line)."""
        if kind in trip_picker_rules.STOCK_KINDS:
            return "🧰"
        return "♻️" if line["empties"] else "💧"

    @classmethod
    def _load_van_choice(cls, language: str, picker: Dict) -> InlineKeyboardMarkup:
        """The load's van line waiting for the driver (spec 2026-11-18 §6.18), from what the load screen published:
        a busy van offers 🤝 Join its trip first (the join confirm, with the published trip id) and "I'm not in this
        van"; the van list offers every published van and "without a van". Either way ❌ leaves."""
        van = picker["van"]
        if van["kind"] == "busy":
            owner = van.get("owner_name") or i18n.get("staff.common.unknown_driver", language)
            rows = [
                [
                    InlineKeyboardButton(
                        f"🤝 {i18n.get('staff.trip.van_join', language, owner=owner)}",
                        callback_data=f"bottles_join_confirm_{van['session_id']}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        i18n.get("staff.trip.van_not_in", language),
                        callback_data="staff_load_van_none",
                    )
                ],
            ]
        else:
            rows = [
                [
                    InlineKeyboardButton(
                        f"🚐 {format_vehicle(row, html_text=False)}",
                        callback_data=f"staff_load_van_{row['id']}",
                    )
                ]
                for row in van["vehicles"]
            ]
            rows.append(
                [
                    InlineKeyboardButton(
                        i18n.get("staff.trip.van_without", language),
                        callback_data="staff_load_van_none",
                    )
                ]
            )
        rows.append([cls._trip_picker_cancel(language)])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def _trip_picker_cancel(language: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(
            f"❌ {i18n.get('staff.trip.picker_cancel', language)}", callback_data="staff_cash_hub",
        )

    @classmethod
    def trip_picker_prompt(cls, language: str, picker: Dict) -> InlineKeyboardMarkup:
        """Under a picker line's typing prompt: the way back to the picker, numbers kept, when there is a list worth
        going back to (`trip_picker.has_list_to_return_to`); otherwise the picker's own Cancel."""
        if trip_picker_rules.has_list_to_return_to(picker):
            button = InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.trip.picker_back', language)}", callback_data=f"staff_pick_{picker['kind']}_back",
            )
        else:
            button = cls._trip_picker_cancel(language)
        return InlineKeyboardMarkup([[button]])

    # The backend publishes `bottle_status`; the picker only draws it.
    TRANSFER_RECIPIENT_ICONS = {"own_session": "🚚", "co_driver": "🤝", "none": "👤"}

    @staticmethod
    def transfer_recipient_id(driver: Dict):
        """A transfer recipient's id, as its button carries it (`staff_transfer_driver_<id>`)."""
        return driver.get('id') or driver.get('user_id')

    @staticmethod
    def transfer_recipient_name(language: str, driver: Dict) -> str:
        """A transfer recipient's name, as its button and the send picker's title say it."""
        return driver.get('name') or i18n.get('staff.common.unknown_driver', language)

    @classmethod
    def driver_select_for_transfer(cls, language: str, drivers: List[Dict]) -> InlineKeyboardMarkup:
        """Select a driver to transfer bottles to. Every recipient is listed."""
        keyboard = []
        for driver in drivers:
            icon = cls.TRANSFER_RECIPIENT_ICONS.get(driver.get('bottle_status'), "👤")
            keyboard.append([InlineKeyboardButton(
                f"{icon} {cls.transfer_recipient_name(language, driver)}",
                callback_data=f"staff_transfer_driver_{cls.transfer_recipient_id(driver)}"
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    @staticmethod
    def transfer_send_choice(language: str, lines: List[Dict]) -> InlineKeyboardMarkup:
        """The sender's two ways to send (spec 2026-11-09 T1): everything the trip can hand over, or the numbers on
        the send picker.

        `lines` are the send screen's lines in `format_transfer_lines`' shape (`kind`, `product_name`, the backend's
        `transferable` and the returnable line's nested `empties`); the Send all label names each one that is not 0
        (spec 2026-11-25 §7.1, §16.2).
        """
        label = i18n.get(
            'staff.delivery.transfer_send_all_button', language,
            lines=format_transfer_lines(language, lines, field='transferable', html=False),
        )
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(f"📦 {label}", callback_data="staff_transfer_send_all")],
            [InlineKeyboardButton(
                i18n.get('staff.delivery.transfer_choose_amounts_button', language),
                callback_data="staff_transfer_choose",
            )],
            [InlineKeyboardButton(f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_cash_hub")],
        ])

    @staticmethod
    def transfer_declared_counts(transfer: Dict) -> List[Dict]:
        """Every line a transfer declared, read the same way from an inbox row, a push and a count's answer.

        Each carries the backend's `lines` (`transfer_lines`: full, empty, then each one-way unit). A push queued
        before the backend published them has only `declared_quantity` (the full bottles) and
        `declared_empty_quantity` (absent before the split: none), so it reads as those two lines, which carry
        `declared` only: render them with `field="declared"`.
        """
        if transfer.get('lines') is not None:
            return transfer['lines']
        return [
            {'kind': 'full', 'declared': transfer.get('declared_quantity') or 0},
            {'kind': 'empty', 'declared': transfer.get('declared_empty_quantity') or 0},
        ]

    @staticmethod
    def _transfer_sender(language: str, transfer: Dict) -> str:
        """Who sent a pending transfer, as its inbox row and its buttons name them (plain text: escape for HTML)."""
        return transfer.get('sender_name') or i18n.get('staff.common.unknown_driver', language)

    @staticmethod
    def _transfer_receiver(language: str, transfer: Dict) -> str:
        """Whom one of the driver's own transfers waits for, as its inbox row and its ↩️ name them (plain text)."""
        return transfer.get('receiver_name') or i18n.get('staff.common.unknown_driver', language)

    @staticmethod
    def _transfer_ref(transfer: Dict) -> str:
        """A transfer's short ref: the first 8 characters of the backend's `transfer_ref` ('' before it had one)."""
        return (transfer.get('transfer_ref') or '')[:8]

    @classmethod
    def transfer_inbox_row(cls, language: str, transfer: Dict) -> str:
        """`📥 {sender} sizga yubordi: {lines} [#ref]`: one pending transfer as the inbox lists it and as its
        received push reads (spec 2026-11-25 §7.1 "Receive"). The ref is the first 8 characters of the backend's
        `transfer_ref`; every line through `transfer_declared_counts`."""
        return i18n.get(
            'staff.delivery.pending_transfer_lines_line', language,
            sender=escape_html(cls._transfer_sender(language, transfer)),
            lines=format_transfer_lines(language, cls.transfer_declared_counts(transfer), field='declared'),
            ref=escape_html(cls._transfer_ref(transfer)),
        )

    @classmethod
    def stock_inbox_row(cls, language: str, transfer: Dict) -> str:
        """`📥 {sender} sizga 🚚 tovar bermoqda: {products}`: one van-stock transfer waiting for the driver's count, as
        the inbox lists it (`GET /staff/stock/transfers/pending`'s incoming row). Blind (spec 2026-11-18 §6.17): the
        row names the products only, never a number sent."""
        return i18n.get(
            "staff.stock.inbox_row",
            language,
            sender=escape_html(cls._transfer_sender(language, transfer)),
            products=", ".join(escape_html(product.get("name")) for product in transfer.get("products") or []),
        )

    @staticmethod
    def stock_sent_lines(lines: List[Dict]) -> str:
        """What the sender gave: `• Qo'l nasosi ×2` per line (`_outgoing_row`'s `lines`), on his Send receipt and his
        inbox's 📤 rows. Only ever shown to the sender, never to the receiver before he answers."""
        return "\n".join(f"• {escape_html(line.get('name'))} ×{line.get('quantity', 0)}" for line in lines or [])

    @classmethod
    def stock_outgoing_row(cls, language: str, transfer: Dict) -> str:
        """`📤 Qabul qiluvchi: {receiver} — {lines}`: one of the driver's own van-stock transfers still waiting for its
        receiver's count, as the inbox lists it (`GET /staff/stock/transfers/pending`'s outgoing row), with the
        numbers he sent."""
        return i18n.get(
            "staff.stock.inbox.outgoing_row",
            language,
            receiver=escape_html(cls._transfer_receiver(language, transfer)),
            lines=cls.stock_sent_lines(transfer.get("lines")),
        )

    @classmethod
    def pending_transfer_list(
        cls,
        language: str,
        transfers: List[Dict],
        stock_transfers: List[Dict] = (),
        outgoing: List[Dict] = (),
    ) -> InlineKeyboardMarkup:
        """Confirm as declared / enter a different count / reject, for each pending transfer; then, for each van-stock
        transfer waiting for the driver's count (`stock_transfers`), type what he got / ❌ Olmadim (spec 2026-11-18
        §6.17); then, for each van-stock transfer he sent still waiting (`outgoing`), ↩️ take it back (B13, the
        receipt's own `stock_transfer_cancel_<id>`). One list: `STAFF_BOT_INBOX_BUTTON_ROWS` (admin Settings) transfers
        of any kind get their buttons, those waiting for his answer first, the rest one "+N" row.

        Confirm carries only the transfer id: the backend takes the declared numbers off the row, so a button
        drawn before a change can never confirm a count of its own. Older messages carry
        `staff_transfer_confirm_<id>_<qty>`; that pattern stays registered and does the same. Reject asks once
        before it posts anything (`transfer_reject_confirm`).

        Every button names the transfer it answers, so with several waiting the receiver counts or rejects the right
        one (B-26): Confirm by its lines, the count by sender and ref, Reject by sender; a van-stock transfer's two by
        its sender, never by a number (blind). A push from before the
        backend published `transfer_ref` has no ref to name, so its count names the sender alone. Past
        that many transfers one "+N" row (it does nothing when tapped) says how many more wait; the
        inbox text lists as many as one message holds and counts the rest.
        """
        keyboard = []
        rows = get_setting("STAFF_BOT_INBOX_BUTTON_ROWS")
        water = list(transfers)[:rows]
        for t in water:
            transfer_id = t.get('id')
            sender, ref = cls._transfer_sender(language, t), cls._transfer_ref(t)
            lines = format_transfer_lines(language, cls.transfer_declared_counts(t), field='declared', html=False)
            custom = (
                i18n.get('staff.delivery.transfer_row_custom', language, sender=sender, ref=ref) if ref
                else i18n.get('staff.delivery.transfer_row_custom_no_ref', language, sender=sender)
            )
            keyboard.append([InlineKeyboardButton(
                f"✅ {i18n.get('staff.delivery.transfer_confirm_lines_button', language, lines=lines)}",
                callback_data=f"staff_transfer_confirm_{transfer_id}",
            )])
            keyboard.append([InlineKeyboardButton(
                f"✏️ {custom}", callback_data=f"staff_transfer_custom_{transfer_id}",
            )])
            keyboard.append([InlineKeyboardButton(
                f"❌ {i18n.get('staff.delivery.transfer_row_reject', language, sender=sender)}",
                callback_data=f"staff_transfer_reject_{transfer_id}",
            )])
        stock = list(stock_transfers)[:rows - len(water)]
        for t in stock:
            sender = cls._transfer_sender(language, t)
            keyboard.append(
                [
                    InlineKeyboardButton(
                        f"🔢 {i18n.get('staff.stock.inbox.count_button', language, sender=sender)}",
                        callback_data=f"stock_receive_{t.get('id')}",
                    )
                ]
            )
            keyboard.append([cls.stock_reject_button(language, t.get("id"), sender)])
        for t in list(outgoing)[:rows - len(water) - len(stock)]:
            keyboard.append([cls.stock_cancel_button(language, t.get("id"), cls._transfer_receiver(language, t))])
        more = len(transfers) + len(stock_transfers) + len(outgoing) - rows
        if more > 0:
            keyboard.append([InlineKeyboardButton(
                i18n.get('staff.delivery.transfers_more', language, n=more), callback_data="noop",
            )])
        keyboard.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub"
        )])
        return InlineKeyboardMarkup(keyboard)

    # ------------------------------------------------------------------
    # The 🚚 Give's van-stock branch and the receiver's blind count (spec 2026-11-18 §6.17)
    # ------------------------------------------------------------------

    @staticmethod
    def give_choice(language: str) -> InlineKeyboardMarkup:
        """🔄 Hand over when the hub publishes both (water to hand over and van stock to give): which first."""
        icon, label_key, _callback = MenuKeyboards.VAN_STOCK_BUTTON
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"💧 {i18n.get('staff.stock.give.water', language)}",
                        callback_data="staff_give_water",
                    )
                ],
                [InlineKeyboardButton(f"{icon} {i18n.get(label_key, language)}", callback_data="staff_give_stock")],
                [InlineKeyboardButton(f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_cash_hub")],
            ]
        )

    @staticmethod
    def stock_recipients(language: str, recipients: List[Dict]) -> InlineKeyboardMarkup:
        """The drivers on another van the Give may go to (`GET /staff/stock/transfers/recipients`), each named with
        his van."""
        rows = [
            [
                InlineKeyboardButton(
                    " — ".join(
                        filter(
                            None,
                            (
                                f"👤 {recipient.get('name') or i18n.get('staff.common.unknown_driver', language)}",
                                recipient.get("vehicle_name"),
                            ),
                        )
                    ),
                    callback_data=f"staff_give_stock_to_{recipient['driver_id']}",
                )
            ]
            for recipient in recipients
        ]
        rows.append([InlineKeyboardButton(f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_cash_hub")])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def stock_reject_button(language: str, transfer_id: int, sender: Optional[str] = None) -> InlineKeyboardButton:
        """❌ Olmadim on a van-stock transfer; `sender` names it where the inbox lists several (B-26)."""
        label = (
            i18n.get("staff.stock.inbox.reject_button", language, sender=sender)
            if sender
            else i18n.get("staff.stock.receive.reject_button", language)
        )
        return InlineKeyboardButton(f"❌ {label}", callback_data=f"stock_receive_reject_{transfer_id}")

    @classmethod
    def stock_receive_buttons(cls, language: str, transfer_id: int) -> InlineKeyboardMarkup:
        """Under a van-stock transfer's message to its receiver: type what he got (the blind count), or ❌ Olmadim."""
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"🔢 {i18n.get('staff.stock.receive.count_button', language)}",
                        callback_data=f"stock_receive_{transfer_id}",
                    )
                ],
                [cls.stock_reject_button(language, transfer_id)],
            ]
        )

    @staticmethod
    def stock_cancel_button(language: str, transfer_id: int, receiver: Optional[str] = None) -> InlineKeyboardButton:
        """↩️ The sender takes back a van-stock transfer still waiting for its count; `receiver` names it where the
        inbox lists several (B13, as `stock_reject_button` names its sender)."""
        label = (
            i18n.get("staff.stock.inbox.cancel_button", language, receiver=receiver)
            if receiver
            else i18n.get("staff.stock.give.cancel_button", language)
        )
        return InlineKeyboardButton(f"↩️ {label}", callback_data=f"stock_transfer_cancel_{transfer_id}")

    @staticmethod
    def stock_answered(language: str, *, extra: Tuple[InlineKeyboardButton, ...] = ()) -> InlineKeyboardMarkup:
        """Under a van-stock transfer's receipt or outcome: any `extra` row first, then the 🚚 screen and Back."""
        icon, label_key, callback = MenuKeyboards.VAN_STOCK_BUTTON
        return InlineKeyboardMarkup(
            [
                *([button] for button in extra),
                [InlineKeyboardButton(f"{icon} {i18n.get(label_key, language)}", callback_data=callback)],
                [InlineKeyboardButton(f"⬅️ {i18n.get('staff.back', language)}", callback_data="staff_cash_hub")],
            ]
        )

    @staticmethod
    def stock_reject_confirm(language: str, transfer_id: int) -> InlineKeyboardMarkup:
        """❌ Olmadim's one question: yes rejects, Back is the inbox with the transfer still waiting."""
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        i18n.get("staff.stock.receive.reject_yes", language),
                        callback_data=f"stock_receive_reject_yes_{transfer_id}",
                    ),
                    InlineKeyboardButton(
                        f"⬅️ {i18n.get('staff.delivery.transfer_reject_back', language)}",
                        callback_data="staff_bottle_transfers_pending",
                    ),
                ]
            ]
        )

    @staticmethod
    def transfer_reject_confirm(language: str, transfer_id: int) -> InlineKeyboardMarkup:
        """Reject's one question: yes rejects, Back redraws the inbox with the transfer still pending."""
        return InlineKeyboardMarkup([[
            InlineKeyboardButton(
                i18n.get('staff.delivery.transfer_reject_yes', language),
                callback_data=f"staff_transfer_reject_yes_{transfer_id}",
            ),
            InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.delivery.transfer_reject_back', language)}",
                callback_data="staff_bottle_transfers_pending",
            ),
        ]])

    # The category buttons' callback prefix (`staff_expense_cat_<category>`); the handler reads the category back
    # off it. A constant rather than an inline f-string: the category is a code, not a number, and the static
    # routing guard samples every `{...}` hole as `1`.
    EXPENSE_CATEGORY_CALLBACK_PREFIX = "staff_expense_cat_"

    # One emoji per expense category, in `DRIVER_EXPENSE_CATEGORIES` order (a test pins the two equal).
    EXPENSE_CATEGORY_EMOJI = {
        'fuel': '⛽',
        'new_bottles': '🧴',
        'caps': '🔘',
        'labels': '🏷',
        'other_supplies': '📦',
        'vehicle': '🔧',
        'parking_wash': '🅿️',
        'other': '✏️',
    }

    @staticmethod
    def expense_categories(language: str) -> InlineKeyboardMarkup:
        """What the driver paid for: the categories two to a row, then Cancel."""
        buttons = [
            InlineKeyboardButton(
                f"{DeliveryKeyboards.EXPENSE_CATEGORY_EMOJI[category]} "
                f"{i18n.get(f'staff.expense.category.{category}', language)}",
                callback_data=f"{DeliveryKeyboards.EXPENSE_CATEGORY_CALLBACK_PREFIX}{category}",
            )
            for category in DRIVER_EXPENSE_CATEGORIES
        ]
        rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
        rows.append([InlineKeyboardButton(
            f"❌ {i18n.get('staff.cancel', language)}",
            callback_data="staff_expense_cancel",
        )])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def expense_confirm(language: str, can_send: bool) -> InlineKeyboardMarkup:
        """The draft's screen: Send for approval (only once the claim is complete), and Cancel."""
        rows = []
        if can_send:
            rows.append([InlineKeyboardButton(
                f"✅ {i18n.get('staff.expense.send', language)}",
                callback_data="staff_expense_send",
            )])
        rows.append([InlineKeyboardButton(
            f"❌ {i18n.get('staff.cancel', language)}",
            callback_data="staff_expense_cancel",
        )])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def expense_sent(language: str) -> InlineKeyboardMarkup:
        """After Send: My expenses (where the claim can be withdrawn), and back to the Cash hub."""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"🧾 {i18n.get('staff.menu.my_expenses', language)}",
                callback_data="staff_expense_list",
            )],
            [InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data="staff_cash_hub",
            )],
        ])

    @staticmethod
    def my_expenses(language: str, waiting: List[dict]) -> InlineKeyboardMarkup:
        """My expenses: a Withdraw button per waiting claim (named by its category and amount), then back."""
        rows = [
            [InlineKeyboardButton(
                f"↩️ {i18n.get('staff.expense.withdraw', language)} · "
                f"{i18n.get(f"staff.expense.category.{claim['category']}", language)} · "
                f"{format_currency(claim['amount'], language=language)}",
                callback_data=f"staff_expense_withdraw_{int(claim['id'])}",
            )]
            for claim in waiting
        ]
        rows.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_cash_hub",
        )])
        return InlineKeyboardMarkup(rows)

    @staticmethod
    def expense_withdraw_confirm(language: str, expense_id: int) -> InlineKeyboardMarkup:
        """Withdraw this claim? Yes posts; No goes back to the list."""
        return InlineKeyboardMarkup([[
            InlineKeyboardButton(
                f"✅ {i18n.get('staff.yes', language)}",
                callback_data=f"staff_expense_withdraw_yes_{int(expense_id)}",
            ),
            InlineKeyboardButton(
                f"❌ {i18n.get('staff.no', language)}",
                callback_data="staff_expense_list",
            ),
        ]])
