"""Static regression checks for staff bot callback and conversation wiring."""

import re
from pathlib import Path
from typing import List, Set


ROOT = Path(__file__).resolve().parents[2]
STAFF_BOT_ROOT = ROOT / "staff_bot"
BOT_FILE = STAFF_BOT_ROOT / "bot.py"


def _iter_callback_literals() -> List[str]:
    """Collect callback_data literals from staff bot source."""
    values: Set[str] = set()
    pattern = re.compile(r"callback_data\s*=\s*f?(['\"])([^'\"]+)\1")
    for path in STAFF_BOT_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for _, value in pattern.findall(text):
            if value.startswith("staff_") or value == "noop":
                values.add(value)
    return sorted(values)


def _iter_callback_patterns() -> List[str]:
    """Collect CallbackQueryHandler regex patterns from bot.py (plain, raw or f-string literals)."""
    text = BOT_FILE.read_text(encoding="utf-8")
    return [
        m.group(2)
        for m in re.finditer(
            r"CallbackQueryHandler\([^\n]+pattern\s*=\s*(?:rf|fr|r|f)?(['\"])([^'\"]+)\1", text
        )
    ]


# The trip picker family (spec 2026-11-25 §7.1): one keyboard draws `staff_pick_{kind}_...` for each picker kind, and
# bot.py registers one `rf"^staff_pick_{kind}_..."` set per conversation through `_trip_picker_taps(callbacks, kind)`.
# A `{kind}` placeholder is therefore a family, not a number: literals expand over the kinds the handler draws
# (`PICKER_DRAFT_KEYS`), patterns over the kinds bot.py registers, so a drawn kind with no registration still fails.
PICKER_KIND = "{kind}"
PICKER_HANDLER_FILE = STAFF_BOT_ROOT / "handlers" / "delivery" / "bottle_collection.py"


def _picker_kinds_drawn() -> List[str]:
    text = PICKER_HANDLER_FILE.read_text(encoding="utf-8")
    block = re.search(r"PICKER_DRAFT_KEYS = \{(.*?)\}", text, re.S)
    assert block, "PICKER_DRAFT_KEYS not found in bottle_collection.py"
    return re.findall(r"'(\w+)':", block.group(1))


def _picker_kinds_registered() -> List[str]:
    """Each kind once, however many places (entry points, states) register its taps."""
    return sorted(set(re.findall(r"_trip_picker_taps\(\w+, '(\w+)'\)", BOT_FILE.read_text(encoding="utf-8"))))


def _expand_kind(value: str, kinds: List[str]) -> List[str]:
    return [value.replace(PICKER_KIND, kind) for kind in kinds] if PICKER_KIND in value else [value]


def _materialize_literal(value: str) -> List[str]:
    """Convert an f-string callback template into concrete sample callbacks: one per picker kind drawn for a
    `{kind}` family, then every other placeholder (like {user_id}) a numeric sample."""
    return [re.sub(r"\{[^{}]+\}", "1", each) for each in _expand_kind(value, _picker_kinds_drawn())]


def test_the_picker_kind_families_are_read():
    kinds = ["close", "count", "load", "send", "stock_count", "stock_receive", "stock_send"]
    assert sorted(_picker_kinds_drawn()) == kinds
    assert sorted(_picker_kinds_registered()) == kinds


def test_staff_callback_literals_have_registered_handlers():
    """Every callback_data literal should match at least one registered handler pattern."""
    patterns = [
        expanded
        for pattern in _iter_callback_patterns()
        for expanded in _expand_kind(pattern, _picker_kinds_registered())
    ]
    assert patterns, "No callback handler patterns found in staff_bot/bot.py"

    unmatched = []
    for literal in _iter_callback_literals():
        for sample in _materialize_literal(literal):
            if not any(re.match(pattern, sample) for pattern in patterns):
                unmatched.append(literal)
                break

    assert not unmatched, (
        "Unregistered callback_data literals found. Add matching CallbackQueryHandler "
        f"patterns in staff_bot/bot.py: {unmatched}"
    )


def test_staff_create_order_conversation_wiring_present():
    """Guard create-order conversation wiring against regressions."""
    text = BOT_FILE.read_text(encoding="utf-8")

    required_fragments = [
        'CallbackQueryHandler(create_order_handler.start_create_order, pattern="^staff_create_order$")',
        'CallbackQueryHandler(create_order_handler.start_order_for_client, pattern=r"^staff_op_order_\\d+$")',
        'MessageHandler(filters.TEXT & ~filters.COMMAND, create_order_handler.receive_client_search)',
        'CallbackQueryHandler(create_order_handler.select_address, pattern=r"^staff_op_addr_\\d+$")',
        'CallbackQueryHandler(create_order_handler.select_product, pattern=r"^staff_op_product_\\d+$")',
        'CallbackQueryHandler(create_order_handler.select_quantity, pattern=r"^staff_op_qty_\\d+_\\d+$")',
        'CallbackQueryHandler(create_order_handler.back_to_products, pattern="^staff_op_qty_back$")',
        'CallbackQueryHandler(create_order_handler.select_payment, pattern=r"^staff_op_pay_")',
        'CallbackQueryHandler(create_order_handler.skip_notes, pattern="^staff_op_skip_notes$")',
        'CallbackQueryHandler(create_order_handler.confirm_order, pattern="^staff_op_confirm_order$")',
        'name="staff_create_order"',
    ]

    missing = [fragment for fragment in required_fragments if fragment not in text]
    assert not missing, f"Missing create-order conversation fragments: {missing}"


def test_staff_cod_callback_and_reconciliation_wiring_present():
    """Ensure COD completion and reconciliation callbacks stay registered.

    Reconciliation and COD collection are reached from the Cash hub sub-menu,
    so the hub callback wiring must also be present.
    """
    text = BOT_FILE.read_text(encoding="utf-8")
    required_fragments = [
        'CallbackQueryHandler(status_update_handler.confirm_full_cash_collection, pattern=r"^staff_cash_full_\\d+$")',
        'CallbackQueryHandler(status_update_handler.start_partial_cash_collection, pattern=r"^staff_cash_partial_\\d+$")',
        'CallbackQueryHandler(status_update_handler.start_no_cash_collection, pattern=r"^staff_cash_none_\\d+$")',
        'CallbackQueryHandler(status_update_handler.show_reconciliation_session, pattern="^staff_reconcile_session$")',
        # The handoff callback carries the frozen amount it displayed
        # ("staff_reconcile_submit_all:120000.00"), so the pattern must not be
        # end-anchored. See tests/unit/test_reconciliation_handoff_shows_what_it_records.py.
        'CallbackQueryHandler(status_update_handler.submit_reconciliation_all, pattern=r"^staff_reconcile_submit_all(:|$)")',
        'CallbackQueryHandler(status_update_handler.start_reconciliation_submit, pattern="^staff_reconcile_submit$")',
        'CallbackQueryHandler(cash_collection_handler.show_debtor_list, pattern="^staff_cod_collect_menu$")',
        'CallbackQueryHandler(cash_collection_handler.paginate_debtor_list, pattern=r"^staff_cod_list_page_\\d+$")',
        'CallbackQueryHandler(cash_collection_handler.show_customer_statement, pattern=r"^staff_cod_customer_\\d+$")',
        'CallbackQueryHandler(cash_collection_handler.start_full_collection, pattern=r"^staff_cod_collect_full_\\d+$")',
        'CallbackQueryHandler(cash_collection_handler.start_custom_collection, pattern=r"^staff_cod_collect_custom_\\d+$")',
        'CallbackQueryHandler(cash_collection_handler.confirm_overpayment_collection, pattern=r"^staff_cod_confirm_overpay_yes$")',
        'CallbackQueryHandler(cash_collection_handler.cancel_overpayment_collection, pattern=r"^staff_cod_confirm_overpay_no$")',
        'CallbackQueryHandler(status_update_handler.show_cash_hub, pattern="^staff_cash_hub$")',
        "i18n.get('staff.menu.cash', language): 'staff_cash_hub'",
        "if cod_collection_flow:",
        "await cash_collection_handler.receive_collection_amount(update, context)",
        "await cash_collection_handler.receive_collection_note(update, context)",
    ]
    missing = [fragment for fragment in required_fragments if fragment not in text]
    assert not missing, f"Missing COD/reconciliation callback fragments: {missing}"


def test_staff_sales_earnings_callbacks_present():
    """My earnings' screens and the two pay pushes' buttons stay registered, each on its own
    literal pattern. `staff_sales_earn_n` is the approval push's button from before the
    Statement screen: those pushes stay in agents' chats, so it stays wired after the new
    pushes moved to `staff_sales_earn_sn_<yyyymm>`. The Statement and its push variant share a
    prefix; which handler takes which is checked by real dispatch in
    tests/staff_bot/test_staff_wiring_contract.py."""
    text = BOT_FILE.read_text(encoding="utf-8")
    required_fragments = [
        'CallbackQueryHandler(sales_earnings_handler.show_summary, pattern=r"^staff_sales_earn$")',
        'CallbackQueryHandler(sales_earnings_handler.show_lines, pattern=r"^staff_sales_earn_l_\\d+_\\d+$")',
        'CallbackQueryHandler(sales_earnings_handler.show_statement, pattern=r"^staff_sales_earn_s_\\d+$")',
        'CallbackQueryHandler(sales_earnings_handler.show_past_statements, pattern=r"^staff_sales_earn_h$")',
        'CallbackQueryHandler(sales_earnings_handler.show_summary_from_push, pattern=r"^staff_sales_earn_n$")',
        'CallbackQueryHandler(sales_earnings_handler.show_statement_from_push, pattern=r"^staff_sales_earn_sn_\\d+$")',
        'CallbackQueryHandler(sales_earnings_handler.show_penalties_from_push, pattern=r"^staff_sales_earn_xn$")',
    ]
    missing = [fragment for fragment in required_fragments if fragment not in text]
    assert not missing, f"Missing My earnings callback fragments: {missing}"


def test_staff_operator_text_entry_patterns_present():
    """Ensure reply-keyboard operator flows enter conversations via message handlers.

    The three entry filters must ask the SAME decider the menu escape asks
    (`_menu_label_tap_filter` -> `_match_menu_label` -> `_resolve_tapped_label`),
    which resolves the label when the tap ARRIVES.

    They used to be `filters.Regex(...)` compiled by `_menu_text_pattern` at
    handler-build time — a second expression of "is this text a menu tap", and
    one frozen at startup: retitling one of these buttons in the admin UI
    rendered new copy (the keyboard reads `i18n` per render) on a button
    nothing would answer until the bot was restarted, while the retired copy
    went on opening a conversation nobody asked for. Behaviour is covered by
    tests/staff_bot/test_staff_menu_routing_journey.py
    ::test_a_menu_label_retitled_after_startup_still_routes; this is the ratchet
    that stops the frozen wiring coming back.
    """
    text = BOT_FILE.read_text(encoding="utf-8")
    required_fragments = [
        "create_client_tap = self._menu_label_tap_filter('staff.menu.create_client')",
        "search_client_tap = self._menu_label_tap_filter('staff.menu.search_client')",
        "create_order_tap = self._menu_label_tap_filter('staff.menu.create_order')",
        "create_client_tap & ~filters.COMMAND",
        "search_client_tap & ~filters.COMMAND",
        "create_order_tap & ~filters.COMMAND",
    ]
    missing = [fragment for fragment in required_fragments if fragment not in text]
    assert not missing, f"Missing operator text-conversation entry fragments: {missing}"
    assert "_menu_text_pattern" not in text, (
        "the build-time label regex is back — menu labels must be resolved at "
        "dispatch time, by the one decider"
    )


def test_staff_tryout_conversation_and_callbacks_present():
    """Ensure try-out create/task callbacks and conversation entry wiring are registered.

    Try-out create / tasks / active are reached via the Try-outs hub sub-menu, so the
    hub callback wiring must also be present.
    """
    text = BOT_FILE.read_text(encoding="utf-8")
    required_fragments = [
        'CallbackQueryHandler(tryout_handler.show_hub, pattern="^staff_tryouts_hub$")',
        'CallbackQueryHandler(tryout_handler.start_create_tryout, pattern="^staff_tryout_create$")',
        'CallbackQueryHandler(tryout_handler.show_create_products, pattern="^staff_tryout_select_products$")',
        'CallbackQueryHandler(tryout_handler.select_create_product, pattern=r"^staff_tryout_product_\\d+$")',
        'CallbackQueryHandler(tryout_handler.select_create_quantity, pattern=r"^staff_tryout_qty_\\d+_\\d+$")',
        'CallbackQueryHandler(tryout_handler.remove_create_product, pattern=r"^staff_tryout_remove_\\d+$")',
        'CallbackQueryHandler(tryout_handler.finish_product_selection, pattern="^staff_tryout_products_done$")',
        'CallbackQueryHandler(tryout_handler.confirm_create_tryout, pattern="^staff_tryout_confirm_create$")',
        'CallbackQueryHandler(tryout_handler.show_pickup_overview, pattern=r"^staff_tryout_pickup_back_\\d+$")',
        'CallbackQueryHandler(tryout_handler.edit_pickup_product, pattern=r"^staff_tryout_pickup_edit_\\d+_\\d+$")',
        'CallbackQueryHandler(tryout_handler.select_pickup_quantity, pattern=r"^staff_tryout_pickup_qty_\\d+_\\d+_\\d+$")',
        'CallbackQueryHandler(tryout_handler.clear_pickup_product, pattern=r"^staff_tryout_pickup_clear_\\d+_\\d+$")',
        'CallbackQueryHandler(tryout_handler.fill_pickup_all, pattern=r"^staff_tryout_pickup_all_\\d+$")',
        'CallbackQueryHandler(tryout_handler.clear_pickup_selection, pattern=r"^staff_tryout_pickup_clearall_\\d+$")',
        'CallbackQueryHandler(tryout_handler.submit_pickup, pattern=r"^staff_tryout_pickup_submit_\\d+$")',
        'MessageHandler(filters.LOCATION, tryout_handler.receive_create_location)',
        'MessageHandler(filters.TEXT & ~filters.COMMAND, tryout_handler.receive_create_address)',
        'name="staff_create_tryout"',
    ]
    missing = [fragment for fragment in required_fragments if fragment not in text]
    assert not missing, f"Missing try-out conversation fragments: {missing}"


def test_a_status_button_carries_the_address_it_was_drawn_with_inside_64_bytes():
    """R10: a tap answers for the address its screen was drawn with, so the button names it.

    Telegram refuses callback data over 64 bytes. The id rides after a colon, which
    `^staff_status_\\d+_` (bot.py) still routes, and `parse_status_callback` reads back.
    """
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    widest = 2_147_483_647  # the largest integer id Postgres issues
    keyboard = DeliveryKeyboards.active_delivery_actions("en", widest, "picked_up", address_id=widest)
    callbacks = [b.callback_data for row in keyboard.inline_keyboard for b in row]
    assert f"staff_status_{widest}_in_transit:{widest}" in callbacks  # the longest status name
    assert max(len(c.encode()) for c in callbacks) <= 64
    assert DeliveryKeyboards.parse_status_callback(f"staff_status_{widest}_in_transit:{widest}") == (
        widest,
        "in_transit",
        widest,
    )
    # A button drawn before R10 carries no id.
    assert DeliveryKeyboards.parse_status_callback("staff_status_501_in_transit") == (501, "in_transit", None)
    keyboard = DeliveryKeyboards.active_delivery_actions("en", 501, "in_transit")
    no_id = [b.callback_data for row in keyboard.inline_keyboard for b in row]
    assert "staff_status_501_arrived" in no_id  # a row without an address draws no suffix


def test_a_step_confirm_yes_carries_the_drawn_address_inside_64_bytes():
    """The step confirm's ✅ Yes names the address for the address-bound steps (spec 2026-12-11), and
    `^staff_execute_status_\\d+_` (bot.py) still routes it. The widest is a Delivered at the largest ids."""
    import re

    from staff_bot.keyboards.delivery import DeliveryKeyboards

    widest = 2_147_483_647
    callbacks = [
        button.callback_data
        for status in DeliveryKeyboards.STEP_CONFIRM_STATUSES
        for row in DeliveryKeyboards.step_confirm("en", widest, status, address_id=widest).inline_keyboard
        for button in row
    ]
    assert f"staff_execute_status_{widest}_delivered:{widest}" in callbacks
    assert f"staff_execute_status_{widest}_in_transit" in callbacks  # On the way is not address-bound
    assert max(len(c.encode()) for c in callbacks) <= 64
    yes = [c for c in callbacks if c.startswith("staff_execute_status_")]
    assert all(re.match(r"^staff_execute_status_\d+_", c) for c in yes)
    for callback in yes:
        delivery_id, status, address_id = DeliveryKeyboards.parse_execute_callback(callback)
        assert (delivery_id, address_id) == (widest, None if status == "in_transit" else widest)
