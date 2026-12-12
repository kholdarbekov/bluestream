"""The operator's screens draw only the buttons that do something (spec 2026-11-25 §16.5, button audit B-33…B-39),
driven through the real dispatcher.

The backend answers are the recorded fixtures (`tests/fixtures/button_rules/`), changed only in the field a case is
about, and the copy is the seed's uz table. The bot decides on its own state (the page it stored, its cart) or on a
field the backend publishes (`can_place_phone_order`, `phone_order_blocked_reason`, `reschedule_min_date`,
`reschedule_max_date`, `pagination`); it derives none of them.
"""

from __future__ import annotations

import pytest

from staff_bot.keyboards.menu import MenuKeyboards
from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.staff_copy import SEED, translation_table
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    BIG_BOTTLE_ID,
    CLIENT_ID,
    CLIENT_PHONE,
    COPY_KEYS,
    CREATE_ORDER_ENDPOINT,
    ESTIMATE_ENDPOINT,
    EXISTING_ADDRESS_ID,
    LANGUAGES,
    MENU_KEYS,
    SEARCH_ENDPOINT,
    SMALL_BOTTLE_ID,
    OperatorWorld,
    backend_calls,
    build_staff,
    capture_errors,
    menu_label,
    sign_in,
    wire_backend,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LANGUAGE = "uz"
POOL = "/api/v1/staff/delivery/pool"
FAILED_LIST = "/api/v1/staff/delivery/failed"

# The copy these screens draw beyond the operator journey's table, production's own wording.
EXTRA_KEYS = (
    "staff.menu.redispatch_failed",
    "staff.redispatch.none",
    "staff.redispatch.today",
    "staff.redispatch.tomorrow",
    "staff.redispatch.pick_day",
    "staff.redispatch.back",
    "staff.operator.pool_title",
    "staff.delivery.pool_count",
    "staff.delivery.view_details",
    "staff.page",
    "staff.operator.showing_n_of_total",
    "staff.operator.phone_order_blocked.entity_subtype_unassigned",
    "staff.operator.phone_order_blocked_generic",
)


def _table() -> dict:
    """The operator journey's table plus this file's keys; a key the seed lacks is left out (its test then fails on
    the copy, naming it)."""
    overrides = {}
    for key in EXTRA_KEYS:
        for language in LANGUAGES:
            value = SEED._curated_value(key, language)
            if value is not None:
                overrides[(language, key)] = value
    return translation_table(MENU_KEYS + COPY_KEYS, overrides)


def uz(key: str, **fields) -> str:
    value = SEED._curated_value(key, LANGUAGE)
    assert value, f"{key} has no uz value in scripts/seed_staff_translations.py"
    return value.format(**fields) if fields else value


async def operator_bot(monkeypatch, roles=("operator",)):
    harness = await build_staff(monkeypatch, roles=list(roles), language=LANGUAGE, translations=_table())
    harness.world = wire_backend(harness, OperatorWorld())
    harness.errors = capture_errors(harness)
    ops, labels = await sign_in(harness)
    return harness, ops, labels


# ---------------------------------------------------------------------------
# B-33: 🔄 Redispatch failed on the reply menu, from one row spec
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "roles", [("operator",), ("delivery_driver",), ("delivery_driver", "operator"), ("sales_agent",)]
)
def test_both_menus_are_drawn_from_one_row_spec(roles):
    """The reply keyboard and the inline main menu carry the same buttons, row for row, for every role mix."""
    reply = [list(row) for row in MenuKeyboards.main_menu("en", list(roles)).keyboard]
    if "delivery_driver" in roles:
        # The driver's trailing 📍 row is a reply-only request_location button; the inline menu cannot carry one.
        reply = reply[:-1]
    inline = MenuKeyboards.main_menu_inline("en", list(roles)).inline_keyboard
    assert [[button.text for button in row] for row in reply] == [[button.text for button in row] for row in inline]


async def test_the_reply_menu_has_redispatch_for_operators(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    redispatch = menu_label(labels, "staff.menu.redispatch_failed", LANGUAGE)
    assert redispatch == f"🔄 {uz('staff.menu.redispatch_failed')}"
    harness.backend.route("GET", FAILED_LIST, lambda _call: {"items": [], "total": 0})

    await harness.send(ops.text(redispatch))

    assert [(call.method, call.endpoint) for call in harness.backend.calls] == [("GET", FAILED_LIST)]
    assert harness.telegram.last_shown().text == f"✅ {uz('staff.redispatch.none')}"
    assert harness.errors == []


async def test_a_driver_only_reply_menu_has_no_redispatch(monkeypatch):
    _harness, _ops, labels = await operator_bot(monkeypatch, roles=("delivery_driver",))
    assert not [label for label in labels if label.endswith(uz("staff.menu.redispatch_failed"))]


# ---------------------------------------------------------------------------
# B-34: the operator pool's page
# ---------------------------------------------------------------------------


def serve_pool_pages(harness, pool: dict):
    """`pool_page_operator`, one order per page (`ORD-000<page>`), `pool["pages"]` pages; a page past the last is
    empty, as the backend answers it."""

    def answer(call):
        page = call.params["page"]
        body = button_fixture("pool_page_operator")["response"]
        row = body["items"][0]
        body["items"] = (
            [{**row, "order_id": page, "delivery_id": page, "order_number": f"ORD-000{page}"}]
            if page <= pool["pages"] else []
        )
        body["pagination"] = {"page": page, "pages": pool["pages"], "per_page": 10, "total": pool["pages"]}
        return body

    harness.backend.route("GET", POOL, answer)


def pool_pages_asked(harness) -> list:
    return [call.params["page"] for call in backend_calls(harness, "GET", POOL)]


async def test_reopening_the_pool_starts_on_page_one(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    serve_pool_pages(harness, {"pages": 2})
    new_orders = menu_label(labels, "staff.menu.new_orders", LANGUAGE)

    await harness.send(ops.text(new_orders))
    # The page row rides on the last card; no "Sahifa 1/2" message repeats what its middle button says.
    assert harness.telegram.last_shown().callback_data() == ["staff_op_view_order_1", "noop", "staff_op_pool_page_2"]
    assert not [text for text in harness.telegram.texts() if text.startswith(uz("staff.page"))]

    await harness.send(ops.tap("staff_op_pool_page_2"))
    assert harness.telegram.last_shown().callback_data() == ["staff_op_view_order_2", "staff_op_pool_page_1", "noop"]

    await harness.send(ops.text(new_orders))

    assert pool_pages_asked(harness) == [1, 2, 1]
    assert "#ORD-0001" in harness.telegram.last_shown().text
    assert harness.errors == []


async def test_a_shrunk_pool_clamps_the_page(monkeypatch):
    """A page-2 button left on an older message, tapped after the pool shrank to one page: page 1, not an empty
    pool."""
    harness, ops, labels = await operator_bot(monkeypatch)
    pool = {"pages": 2}
    serve_pool_pages(harness, pool)
    await harness.send(ops.text(menu_label(labels, "staff.menu.new_orders", LANGUAGE)))

    pool["pages"] = 1
    harness.telegram.reset()
    await harness.send(ops.tap("staff_op_pool_page_2"))

    assert pool_pages_asked(harness) == [1, 2, 1]
    assert "#ORD-0001" in harness.telegram.last_shown().text
    assert harness.telegram.last_shown().callback_data() == ["staff_op_view_order_1"]
    assert harness.errors == []


# ---------------------------------------------------------------------------
# B-35 and B-36: client search results
# ---------------------------------------------------------------------------


def search_rows(count: int) -> list:
    """`count` plain clients, shaped as the recorded search's orderable row."""
    row = button_fixture("operator_users_search_entity")["response"]["items"][1]
    return [{**row, "id": 100 + n, "first_name": f"Mijoz{n}"} for n in range(count)]


async def test_list_cards_have_no_back_and_one_trailing_back(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": search_rows(12), "total": 12})

    await harness.send(ops.text(menu_label(labels, "staff.menu.search_client", LANGUAGE)))
    harness.telegram.reset()
    await harness.send(ops.text("Mijoz"))

    header, *cards, trailer = harness.telegram.shown
    assert header.text == uz("staff.operator.search_results", count=12)
    assert [card.callback_data() for card in cards] == [
        [f"staff_op_order_{100 + n}", f"staff_op_addresses_{100 + n}"] for n in range(10)
    ]
    assert trailer.text == uz("staff.operator.showing_n_of_total", shown=10, total=12)
    assert trailer.callback_data() == ["staff_back_to_main"]
    assert harness.errors == []


async def test_a_list_that_is_not_cut_has_no_trailer(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": search_rows(3), "total": 3})

    await harness.send(ops.text(menu_label(labels, "staff.menu.search_client", LANGUAGE)))
    harness.telegram.reset()
    await harness.send(ops.text("Mijoz"))

    header, *cards = harness.telegram.shown
    assert header.text == uz("staff.operator.search_results", count=3)
    assert [card.callback_data() for card in cards] == [
        [f"staff_op_order_{100 + n}", f"staff_op_addresses_{100 + n}"] for n in range(3)
    ]


async def test_create_orders_search_lists_the_same_way(monkeypatch):
    """📦 Create order's client search draws the same list: header, cards without Back, the trailer when cut."""
    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": search_rows(11), "total": 11})

    await harness.send(ops.text(menu_label(labels, "staff.menu.create_order", LANGUAGE)))
    harness.telegram.reset()
    await harness.send(ops.text("Mijoz"))

    header, *cards, trailer = harness.telegram.shown
    assert header.text == uz("staff.operator.search_results", count=11)
    assert len(cards) == 10 and all(len(card.callback_data()) == 2 for card in cards)
    assert trailer.text == uz("staff.operator.showing_n_of_total", shown=10, total=11)
    assert trailer.callback_data() == ["staff_back_to_main"]


async def test_an_entity_without_subtype_has_no_create_order(monkeypatch):
    """`operator_users_search_entity` as recorded: the entity with no subtype reads why and has no 📦 Create order;
    the plain customer keeps it."""
    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route(
        "GET", SEARCH_ENDPOINT, lambda _call: button_fixture("operator_users_search_entity")["response"]
    )

    await harness.send(ops.text(menu_label(labels, "staff.menu.search_client", LANGUAGE)))
    harness.telegram.reset()
    await harness.send(ops.text("Mijoz"))

    _header, entity, plain = harness.telegram.shown
    assert entity.callback_data() == ["staff_op_addresses_1"]
    assert entity.text.endswith(f"\n\n⚠️ {uz('staff.operator.phone_order_blocked.entity_subtype_unassigned')}")
    assert plain.callback_data() == ["staff_op_order_2", "staff_op_addresses_2"]
    assert uz("staff.operator.phone_order_blocked.entity_subtype_unassigned") not in plain.text
    assert harness.errors == []


async def test_a_reason_the_bot_has_no_copy_for_reads_the_generic_line(monkeypatch):
    """A newer backend blocks a client for a reason this bot has no key for: the card still says no order can be
    placed yet (the generic line, never a humanised key) and has no 📦 Create order."""
    harness, ops, labels = await operator_bot(monkeypatch)
    row = button_fixture("operator_users_search_entity")["response"]["items"][0]
    row["phone_order_blocked_reason"] = "a_reason_added_later"
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": [row], "total": 1})

    await harness.send(ops.text(menu_label(labels, "staff.menu.search_client", LANGUAGE)))
    await harness.send(ops.text("Mijoz"))

    card = harness.telegram.last_shown()
    assert card.text.endswith(f"\n\n⚠️ {uz('staff.operator.phone_order_blocked_generic')}")
    assert card.callback_data() == ["staff_op_addresses_1", "staff_back_to_main"]
    assert harness.errors == []


async def test_a_row_without_the_field_keeps_create_order(monkeypatch):
    """A backend that does not publish `can_place_phone_order` yet: today's card, Back included (single result)."""
    harness, ops, labels = await operator_bot(monkeypatch)
    row = button_fixture("operator_users_search_entity")["response"]["items"][0]
    del row["can_place_phone_order"], row["phone_order_blocked_reason"]
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": [row], "total": 1})

    await harness.send(ops.text(menu_label(labels, "staff.menu.search_client", LANGUAGE)))
    await harness.send(ops.text("Mijoz"))

    assert harness.telegram.last_shown().callback_data() == [
        "staff_op_order_1", "staff_op_addresses_1", "staff_back_to_main",
    ]


# ---------------------------------------------------------------------------
# B-37 and B-38: the cart
# ---------------------------------------------------------------------------


async def reach_the_product_list(harness, ops, labels):
    await harness.send(ops.text(menu_label(labels, "staff.menu.create_order", LANGUAGE)))
    await harness.send(ops.text(CLIENT_PHONE))
    await harness.send(ops.tap(f"staff_op_order_{CLIENT_ID}"))
    await harness.send(ops.tap(f"staff_op_addr_{EXISTING_ADDRESS_ID}"))


def quoted_baskets(harness) -> list:
    """Every CART the bot sent to the order estimate: the product list's own quotes (`price_list: true`, each
    product at 1, asked again whenever the list is redrawn from Back or a refusal) are left out."""
    return [
        call.data["items"]
        for call in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)
        if not call.data.get("price_list")
    ]


async def test_done_hides_on_an_empty_cart(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    await reach_the_product_list(harness, ops, labels)

    assert harness.telegram.last_shown().callback_data() == [
        f"staff_op_product_{BIG_BOTTLE_ID}", f"staff_op_product_{SMALL_BOTTLE_ID}", "staff_back_to_main",
    ]

    # A Done tap from an older message still gets today's refusal (a chat message: the tap was answered already).
    await harness.send(ops.tap("staff_op_products_done"))
    assert harness.telegram.last_shown().text == uz("staff.operator.no_items_selected")

    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_3"))

    shown = harness.telegram.last_shown()
    assert shown.callback_data() == [
        f"staff_op_product_{BIG_BOTTLE_ID}", f"staff_op_product_{SMALL_BOTTLE_ID}",
        "staff_op_products_done", "staff_back_to_main",
    ]
    big, small = shown.button_labels()[:2]
    assert big.endswith(" · 3") and not small.endswith(" · 3")
    assert harness.errors == []


async def test_the_grid_replaces_and_removes_a_line(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    await reach_the_product_list(harness, ops, labels)

    # A product not in the cart: the numbers and Back, no 0.
    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    grid = harness.telegram.last_shown().callback_data()
    assert f"staff_op_qty_{BIG_BOTTLE_ID}_0" not in grid and grid[-1] == "staff_op_qty_back"
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_3"))

    # Tapped again: 0 is offered, and 5 replaces the line instead of adding a second one.
    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    assert harness.telegram.last_shown().callback_data()[-2:] == [f"staff_op_qty_{BIG_BOTTLE_ID}_0", "staff_op_qty_back"]
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_5"))

    await harness.send(ops.tap(f"staff_op_product_{SMALL_BOTTLE_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{SMALL_BOTTLE_ID}_2"))

    # ⬅️ Back leaves the cart as it was, with no cart quote (only the list's price list is asked again).
    await harness.send(ops.tap(f"staff_op_product_{SMALL_BOTTLE_ID}"))
    await harness.send(ops.tap("staff_op_qty_back"))
    back = harness.telegram.last_shown()
    assert back.callback_data()[-2:] == ["staff_op_products_done", "staff_back_to_main"]
    assert back.button_labels()[1].endswith(" · 2")

    # 0 removes the line.
    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_0"))

    assert quoted_baskets(harness) == [
        [{"product_id": BIG_BOTTLE_ID, "quantity": 3}],
        [{"product_id": BIG_BOTTLE_ID, "quantity": 5}],
        [{"product_id": BIG_BOTTLE_ID, "quantity": 5}, {"product_id": SMALL_BOTTLE_ID, "quantity": 2}],
        [{"product_id": SMALL_BOTTLE_ID, "quantity": 2}],
    ]
    labels_now = harness.telegram.last_shown().button_labels()
    assert not labels_now[0].endswith(" · 5") and labels_now[1].endswith(" · 2")
    assert "Suv 19L" not in harness.telegram.last_shown().text.split(uz("staff.operator.subtotal"))[0]

    # The order carries what the cart says: one line.
    await harness.send(ops.tap("staff_op_products_done"))
    await harness.send(ops.tap("staff_op_pay_cash"))
    await harness.send(ops.tap("staff_op_skip_notes"))
    await harness.send(ops.tap("staff_op_confirm_order"))
    assert [call.data["items"] for call in backend_calls(harness, "POST", CREATE_ORDER_ENDPOINT)] == [
        [{"product_id": SMALL_BOTTLE_ID, "quantity": 2}]
    ]
    assert harness.errors == []


async def test_removing_the_last_line_hides_done_again(monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    await reach_the_product_list(harness, ops, labels)
    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_3"))
    calls_before = len(backend_calls(harness, "POST", ESTIMATE_ENDPOINT))

    await harness.send(ops.tap(f"staff_op_product_{BIG_BOTTLE_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{BIG_BOTTLE_ID}_0"))

    shown = harness.telegram.last_shown()
    assert shown.callback_data() == [
        f"staff_op_product_{BIG_BOTTLE_ID}", f"staff_op_product_{SMALL_BOTTLE_ID}", "staff_back_to_main",
    ]
    assert uz("staff.operator.cart_empty") in shown.text
    # An empty cart has nothing to quote.
    assert len(backend_calls(harness, "POST", ESTIMATE_ENDPOINT)) == calls_before
    assert harness.errors == []


# ---------------------------------------------------------------------------
# B-39: 🗓 Pick a day on a short window
# ---------------------------------------------------------------------------


def failed_row(max_date: str) -> dict:
    """`failed_delivery_short_window`, its clock-relative dates written as fixed days."""
    answer = button_fixture("failed_delivery_short_window")["response"]
    answer["delivery"].update(reschedule_min_date="2031-03-14", reschedule_max_date=max_date)
    return answer


@pytest.mark.parametrize(
    "max_date, pick_drawn",
    [("2031-03-14", False), ("2031-03-15", False), ("2031-03-16", True)],
    ids=["one-day", "two-days", "three-days"],
)
async def test_pick_a_day_hides_on_a_short_window(monkeypatch, max_date, pick_drawn):
    """The recorded window is today and tomorrow, which the first row already offers: no 🗓 Pick a day. A third day
    brings it back."""
    harness, ops, _labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", f"{FAILED_LIST}/1", lambda _call: failed_row(max_date))

    await harness.send(ops.tap("staff_redispatch_do_1_0"))

    keyboard = harness.telegram.of("editMessageReplyMarkup")[-1].callback_data()
    assert ("staff_redispatch_pick_1_0" in keyboard) is pick_drawn
    assert keyboard[-1] == "staff_redispatch_back_1_0"
    assert harness.errors == []


async def test_a_stale_pick_a_day_tap_still_draws_the_grid(monkeypatch):
    """Hidden at render only: an older date step's 🗓 still opens the (two-day) grid."""
    harness, ops, _labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", f"{FAILED_LIST}/1", lambda _call: failed_row("2031-03-15"))

    await harness.send(ops.tap("staff_redispatch_pick_1_0"))

    assert harness.telegram.of("editMessageReplyMarkup")[-1].callback_data() == [
        "staff_redispatch_on_1_20310314", "staff_redispatch_on_1_20310315", "staff_redispatch_do_1_0",
    ]
