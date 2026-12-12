"""
Main menu keyboards for Staff Bot - Role-aware keyboard generation
"""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from typing import List, Optional

from staff_bot.i18n import i18n


def _driver(roles) -> bool:
    return 'delivery_driver' in roles


def _operator_only(roles) -> bool:
    return 'operator' in roles and 'delivery_driver' not in roles


def _driver_and_operator(roles) -> bool:
    return 'operator' in roles and 'delivery_driver' in roles


def _operator(roles) -> bool:
    return 'operator' in roles


def _sales_agent(roles) -> bool:
    return 'sales_agent' in roles


def _everyone(_roles) -> bool:
    return True


class MenuKeyboards:
    """Role-aware menu keyboard builder"""

    # The main menu, row by row: (who sees the row, its buttons as (icon, translation key, callback)). The reply
    # keyboard and the inline main menu both draw from it, so the two cannot drift apart (button audit B-33). The
    # unified New Orders button leads for any driver or operator; the handler routes by role. A driver who is also
    # an operator keeps New Orders beside Active deliveries and gets the operator buttons on rows of their own.
    MAIN_MENU_ROWS = (
        (_driver, (
            ("📦", 'staff.menu.new_orders', "staff_new_orders_unified"),
            ("🚚", 'staff.menu.active_deliveries', "staff_active_deliveries"),
        )),
        (_driver, (
            ("🧪", 'staff.menu.tryouts', "staff_tryouts_hub"),
            ("💰", 'staff.menu.cash', "staff_cash_hub"),
        )),
        (_operator_only, (
            ("📦", 'staff.menu.new_orders', "staff_new_orders_unified"),
            ("👤", 'staff.menu.create_client', "staff_create_client"),
        )),
        (_driver_and_operator, (
            ("👤", 'staff.menu.create_client', "staff_create_client"),
            ("🔍", 'staff.menu.search_client', "staff_search_client"),
        )),
        (_driver_and_operator, (
            ("📦", 'staff.menu.create_order', "staff_create_order"),
        )),
        (_operator_only, (
            ("📦", 'staff.menu.create_order', "staff_create_order"),
            ("🔍", 'staff.menu.search_client', "staff_search_client"),
        )),
        # Operator/dispatcher: the failed deliveries waiting for a new date. Always drawn; the empty list says
        # "No failed deliveries are waiting for a new date."
        (_operator, (
            ("🔄", 'staff.menu.redispatch_failed', "staff_redispatch_failed"),
        )),
        # Sales agent: the outlets hub and field onboarding are this role's whole control surface.
        (_sales_agent, (
            ("📍", 'staff.menu.my_outlets', "staff_sales_hub"),
            ("🏪", 'staff.menu.new_outlet', "staff_sales_new_outlet"),
        )),
        (_everyone, (
            ("👤", 'staff.menu.profile', "staff_profile"),
            ("⚙️", 'staff.menu.settings', "staff_settings"),
        )),
        (_everyone, (
            ("❓", 'staff.menu.help', "staff_help"),
        )),
    )

    @staticmethod
    def _main_menu_rows(language: str, staff_roles: Optional[List[str]]):
        """The rows `staff_roles` sees, each button as (label, callback)."""
        roles = staff_roles or []
        return [
            [(f"{icon} {i18n.get(key, language)}", callback) for icon, key, callback in buttons]
            for shown_to, buttons in MenuKeyboards.MAIN_MENU_ROWS
            if shown_to(roles)
        ]

    LOCATION_BUTTON_KEY = 'staff.menu.share_location'

    @staticmethod
    def location_button_label(language: str) -> str:
        """The driver's permanent 📍 button text; the location nudge names this same label."""
        return f"📍 {i18n.get(MenuKeyboards.LOCATION_BUTTON_KEY, language)}"

    @staticmethod
    def main_menu(language: str, staff_roles: List[str] = None) -> ReplyKeyboardMarkup:
        """The reply keyboard main menu for `staff_roles` (`MAIN_MENU_ROWS`)."""
        keyboard = [
            [label for label, _callback in row]
            for row in MenuKeyboards._main_menu_rows(language, staff_roles)
        ]
        if _driver(staff_roles or []):
            # A permanent way to share a position in one tap; an inline button cannot carry request_location.
            keyboard.append([
                KeyboardButton(MenuKeyboards.location_button_label(language), request_location=True)
            ])
        # is_persistent (Bot API 6.4): the driver's control surface must
        # always be on screen. Without it the client is free to collapse the
        # keyboard behind the "⌨" affordance, which drivers do not find.
        return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, is_persistent=True)

    @staticmethod
    def main_menu_inline(language: str, staff_roles: List[str] = None) -> InlineKeyboardMarkup:
        """The inline main menu for `staff_roles` (`MAIN_MENU_ROWS`), used when editing messages."""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(label, callback_data=callback) for label, callback in row]
            for row in MenuKeyboards._main_menu_rows(language, staff_roles)
        ])

    @staticmethod
    def tryouts_hub(language: str) -> InlineKeyboardMarkup:
        """Sub-menu for try-out actions (delivery driver only)."""
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"➕ {i18n.get('staff.tryouts.create', language)}",
                callback_data="staff_tryout_create",
            )],
            [InlineKeyboardButton(
                f"🧪 {i18n.get('staff.menu.tryout_tasks', language)}",
                callback_data="staff_tryout_tasks",
            )],
            [InlineKeyboardButton(
                f"♻️ {i18n.get('staff.menu.active_tryouts', language)}",
                callback_data="staff_tryout_active",
            )],
            [InlineKeyboardButton(
                f"⬅️ {i18n.get('staff.back', language)}",
                callback_data="staff_back_to_main",
            )],
        ])

    # The driver's 🚚 van-stock screen (spec 2026-11-18 §6.24): (icon, label key, callback). The Cash hub's row and
    # the `STOCK_NOT_ON_BOARD` remedy (`BaseHandler.API_ERROR_REMEDY_BUTTONS`) are this one button.
    VAN_STOCK_BUTTON = ("🚚", "staff.menu.van_stock", "staff_van_stock")

    @staticmethod
    def cash_hub(language: str, hub: Optional[dict] = None) -> InlineKeyboardMarkup:
        """Sub-menu for cash-handling actions (delivery driver only).

        `hub` is the driver hub read (`GET /staff/driver/hub`, spec 2026-11-25 §16.5); each trip row is drawn from
        what it publishes: exactly one of 📦 Load (`trip.actions.load`) and 🏢 Return (`trip.actions.close`), neither
        for a co-driver (B-1), ⛽ Add expense only while `add_expense` (B-2), and 🚚 Van stock only while
        `stock.screen` (spec 2026-11-18 §6.24, pre-flight F5). The other rows lead to screens whose empty state
        explains itself (B-3). Without a hub (its read failed) every row is drawn, as before the hub existed (audit §0
        rule 4): the handlers behind them still refuse what they must."""
        full = hub is None
        actions = ((hub or {}).get('trip') or {}).get('actions') or {}
        load, close = full or bool(actions.get('load')), full or bool(actions.get('close'))
        van_stock = full or bool((hub.get('stock') or {}).get('screen'))
        rows = [
            ("🧾", 'staff.menu.cash_reconciliation', "staff_reconcile_session", True),
            ("💸", 'staff.menu.collect_cod_debt', "staff_cod_collect_menu", True),
            ("♻️", 'staff.menu.bottle_collection', "staff_bottle_collect_menu", True),
            ("📦", 'staff.menu.log_bottles_loaded', "staff_bottle_log_loaded", load),
            ("🏢", 'staff.menu.return_to_warehouse', "staff_bottle_return_warehouse", close),
            ("📊", 'staff.menu.my_bottle_accountability', "staff_bottle_my_accountability", True),
            (*MenuKeyboards.VAN_STOCK_BUTTON, van_stock),
            ("⛽", 'staff.menu.add_expense', "staff_expense_start", full or bool(hub.get('add_expense'))),
            ("🧾", 'staff.menu.my_expenses', "staff_expense_list", True),
            ("⬅️", 'staff.back', "staff_back_to_main", True),
        ]
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(f"{icon} {i18n.get(key, language)}", callback_data=callback)]
            for icon, key, callback, drawn in rows
            if drawn
        ])

    @staticmethod
    def profile_hub(language: str, staff_roles: List[str] = None) -> InlineKeyboardMarkup:
        """Sub-menu rendered under the profile info block. Role-aware."""
        if staff_roles is None:
            staff_roles = []

        is_driver = 'delivery_driver' in staff_roles
        is_operator = 'operator' in staff_roles
        is_sales_agent = 'sales_agent' in staff_roles

        rows = []
        if is_driver:
            rows.append([InlineKeyboardButton(
                f"📊 {i18n.get('staff.profile.view_stats', language)}",
                callback_data="staff_my_stats",
            )])
            rows.append([InlineKeyboardButton(
                f"📋 {i18n.get('staff.profile.view_history', language)}",
                callback_data="staff_delivery_history",
            )])
        if is_operator:
            rows.append([InlineKeyboardButton(
                f"📄 {i18n.get('staff.profile.view_recent_orders', language)}",
                callback_data="staff_recent_orders",
            )])
            rows.append([InlineKeyboardButton(
                f"⏳ {i18n.get('staff.sales.approvals.button', language)}",
                callback_data="staff_sales_approvals",
            )])
        if is_sales_agent:
            # Not "My stats": the driver's own row above says exactly that,
            # word for word in uz and ru, and a staff member who drives AND
            # sells would read the same button twice on one keyboard. The
            # LABEL is what differs (R26) -- the glyph stays 📊, the house
            # prefix for a stats row (`keyboards/menu.py:269`), because a
            # second glyph for the same idea is its own small confusion.
            rows.append([InlineKeyboardButton(
                f"📊 {i18n.get('staff.sales.stats.button', language)}",
                callback_data="staff_sales_stats",
            )])
            # Directly under My stats (compensation spec §7.1): C4 ties the two screens
            # together, since the pay gate prints the same plan-vs-fact %.
            rows.append([InlineKeyboardButton(
                f"💰 {i18n.get('staff.sales.earnings.button', language)}",
                callback_data="staff_sales_earn",
            )])

        rows.append([InlineKeyboardButton(
            f"⬅️ {i18n.get('staff.back', language)}",
            callback_data="staff_back_to_main",
        )])

        return InlineKeyboardMarkup(rows)
