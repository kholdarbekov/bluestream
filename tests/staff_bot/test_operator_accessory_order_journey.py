"""The operator sells an accessory over the phone (spec 2026-11-18 §6.20, §6.24, §6.26).

Driven through the real staff ``Application`` from ``/start``: every button tapped is one the bot itself drew, and
every assertion is on the exact request that left the bot or the exact screen the operator reads. The first half
answers from a recorded backend (``wire_backend``), the second half from the REAL Flask app, so the payload keys the
keyboard reads (``is_accessory``, ``inventory.is_in_stock``) and the ``items`` query the menu parses are proved
against the producers, not against a hand-written guess.

What is pinned:

* the 🚰 icon is ``shared.constants.ACCESSORIES_ICON`` on an accessory's button only, and the 18.9 L button is
  byte-identical to today's (``"{name} - {price} UZS"``);
* the payment menu is asked with the basket's ``items`` (``product_id:quantity,…``), so a pump leaves only cash;
* a menu the basket emptied (``basket_restricted``) shows ``staff.order.no_rails_basket`` over the product list, so
  the operator can take the pump out and carry on;
* the product list's client quote is asked as a price list (``price_list: true``) and each line publishes
  ``phone_orderable`` (``StaffService.phone_order_refusals``, the rule ``price_phone_order`` refuses on): a line
  published false is marked out of stock, whatever the product is, and the bot decides nothing. Water on a phone order
  is published orderable whatever its stock ([C20]), so its button never changes;
* choosing a marked pump anyway is refused by the cart's quote (``staff.error.api.stock_unavailable``), and the list
  drawn under the refusal is re-stamped from a fresh price list, so a pump sold out since is marked too.
"""

from __future__ import annotations

import pytest

from shared.constants import ACCESSORIES_ICON
from staff_bot import api_client as staff_api_module
from staff_bot.handlers.operator.create_order import SELECT_PAYMENT, SELECT_PRODUCTS, SELECT_QUANTITY

from tests.bot_dispatcher_harness import FlaskBackend
from tests.integration._van_stock_helpers import make_van, put_on_van, pump  # noqa: F401  (`pump` is a fixture)
from tests.integration.test_operator_order_price_parity import (  # noqa: F401  (`client_address`, `operator`: fixtures)
    _operator_token,
    client_address,
    operator,
)
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, staff_backend_failure
from tests.staff_bot.test_staff_bot_signs_in_again_after_revocation import _token_manager
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    BIG_BOTTLE_ID,
    CLIENT_ID,
    CLIENT_PHONE,
    CLIENT_UNIT_PRICE,
    COPY_KEYS,
    ESTIMATE_ENDPOINT,
    EXISTING_ADDRESS_ID,
    MENU_KEYS,
    PAYMENT_METHODS_ENDPOINT,
    SMALL_BOTTLE_ID,
    OperatorWorld,
    _curated,
    backend_calls,
    build_staff,
    capture_errors,
    menu_label,
    sign_in,
    wire_backend,
)
from tests.staff_bot.staff_copy import translation_table

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

STATE = "staff_create_order"
NEW_KEYS = (
    "staff.order.no_rails_basket",
    "staff.order.out_of_stock",
    "staff.error.api.stock_unavailable",
    "staff.operator.cod_restricted",
)
PUMP_ID = 21
PUMP_PRICE = 60000.0
# The product list's quote, exactly as the bot sends it: every product, one of each, as a price list.
PRICE_LIST = {
    "items": [
        {"product_id": BIG_BOTTLE_ID, "quantity": 1},
        {"product_id": SMALL_BOTTLE_ID, "quantity": 1},
        {"product_id": PUMP_ID, "quantity": 1},
    ],
    "price_list": True,
    # The address the operator picked first: a contract prices only its bound addresses (spec 2026-12-07 §3).
    "delivery_address_id": EXISTING_ADDRESS_ID,
}


def _uzs() -> str:
    return _curated("staff.currency.uzs", "en")


def _catalogue() -> list:
    """`GET /api/v1/products/` rows (`serialize_product`): the keys the operator flow reads.

    The 18.9 L row's customer `inventory.is_in_stock` is False on purpose: the phone list never reads it. Whether a
    product can go on a phone order is the price list's `phone_orderable`, and water's is always true ([C20])."""
    return [
        {
            "id": BIG_BOTTLE_ID,
            "name": "Suv 19L",
            "is_accessory": False,
            "pricing": {"current_price": 45000},
            "inventory": {"is_in_stock": False},
        },
        {
            "id": SMALL_BOTTLE_ID,
            "name": "Suv 5L",
            "is_accessory": False,
            "pricing": {"current_price": 15000},
            "inventory": {"is_in_stock": True},
        },
        {
            "id": PUMP_ID,
            "name": "Qo'l nasosi",
            "is_accessory": True,
            "pricing": {"current_price": PUMP_PRICE},
            "inventory": {"is_in_stock": True},
        },
    ]


def _wire(harness, *, pump_in_stock=True, menu=None, basket_restricted=False, restrictions=None):
    """The recorded backend: the dispatcher journey's world, with the accessory answers on top. `world.pump_in_stock`
    can be flipped mid-test (the pump sells out between the list and the tap)."""
    world = wire_backend(harness, OperatorWorld())
    world.products = _catalogue()
    world.pump_in_stock = pump_in_stock
    names = {row["id"]: row["name"] for row in world.products}
    prices = {**CLIENT_UNIT_PRICE, PUMP_ID: PUMP_PRICE}

    def _estimate(call):
        # `StaffService.price_phone_order`: the price list (`price_list: true`) publishes `phone_orderable` per line;
        # every other quote refuses an unavailable pump (`ORDER_STOCK_UNAVAILABLE`, a 400). Water is always orderable.
        body = call.data or {}
        items = body.get("items") or []
        orderable = {pid: True for pid in names}
        orderable[PUMP_ID] = world.pump_in_stock
        if not body.get("price_list") and any(not orderable[item["product_id"]] for item in items):
            return staff_backend_failure(
                "Inventory check failed",
                status_code=400,
                error_code="ORDER_STOCK_UNAVAILABLE",
                details={"products": [{"product_id": PUMP_ID, "requested": 1, "available": 0}]},
            )
        lines = [
            {
                "product_id": item["product_id"],
                "product_name": names[item["product_id"]],
                "quantity": item["quantity"],
                "unit_price": prices[item["product_id"]],
                "total_price": prices[item["product_id"]] * item["quantity"],
                **({"phone_orderable": orderable[item["product_id"]]} if body.get("price_list") else {}),
            }
            for item in items
        ]
        subtotal = sum(line["total_price"] for line in lines)
        return {"items": lines, "subtotal": subtotal, "total_amount": subtotal}

    harness.backend.route("POST", ESTIMATE_ENDPOINT, _estimate)
    harness.backend.route(
        "GET",
        PAYMENT_METHODS_ENDPOINT,
        lambda _c: {
            "available_methods": [{"method": "cash", "is_default": True}] if menu is None else menu,
            "payment_restrictions": restrictions or {},
            "basket_restricted": basket_restricted,
        },
    )
    return world


async def _operator(monkeypatch):
    harness = await build_staff(
        monkeypatch,
        roles=["operator"],
        language="en",
        translations=translation_table(MENU_KEYS + COPY_KEYS + NEW_KEYS),
    )
    harness.errors = capture_errors(harness)
    return harness


async def _to_products(harness):
    """Sign in -> Create order -> the caller's phone -> their card -> the address: the product list is on screen."""
    ops, labels = await sign_in(harness)
    await harness.send(ops.text(menu_label(labels, "staff.menu.create_order")))
    await harness.send(ops.text(CLIENT_PHONE))
    await harness.send(ops.tap(f"staff_op_order_{CLIENT_ID}"))
    await harness.send(ops.tap(f"staff_op_addr_{EXISTING_ADDRESS_ID}"))
    assert harness.conversation_state(STATE) == SELECT_PRODUCTS
    return ops


async def _add(harness, ops, product_id, quantity):
    shown = harness.telegram.last_shown()
    assert f"staff_op_product_{product_id}" in shown.callback_data(), shown.callback_data()
    await harness.send(ops.tap(f"staff_op_product_{product_id}"))
    await harness.send(ops.tap(f"staff_op_qty_{product_id}_{quantity}"))


def _said(harness) -> list:
    """Everything the operator was told: the popups and the messages. A refusal known only after the tap was
    answered arrives as a chat message (`BaseHandler._notify_user`), not a popup."""
    popups = [c.params.get("text", "") for c in harness.telegram.of("answerCallbackQuery") if c.params.get("text")]
    return popups + [call.text for call in harness.telegram.shown]


# --- the recorded backend --------------------------------------------------------------------------------------


async def test_the_pump_carries_the_icon_and_the_water_buttons_are_byte_identical(monkeypatch):
    harness = await _operator(monkeypatch)
    _wire(harness)

    await _to_products(harness)

    labels = harness.telegram.last_shown().button_labels()
    assert labels[:3] == [
        f"Suv 19L - 27,000 {_uzs()}",
        f"Suv 5L - 9,000 {_uzs()}",
        f"{ACCESSORIES_ICON} Qo'l nasosi - 60,000 {_uzs()}",
    ]
    # The client's price list asks for every product, the pump included, one of each.
    assert [c.data for c in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)] == [PRICE_LIST]
    assert not harness.errors, harness.errors


async def test_a_basket_with_a_pump_asks_the_menu_with_its_items_and_offers_only_cash(monkeypatch):
    harness = await _operator(monkeypatch)
    _wire(harness, menu=[{"method": "cash", "is_default": True}], basket_restricted=True)
    ops = await _to_products(harness)

    await _add(harness, ops, BIG_BOTTLE_ID, 3)
    await _add(harness, ops, PUMP_ID, 2)
    # The cart line reads the pump with its icon too: the product list is redrawn from the same rows.
    assert f"{ACCESSORIES_ICON} Qo'l nasosi - 60,000 {_uzs()} · 2" in harness.telegram.last_shown().button_labels()
    await harness.send(ops.tap("staff_op_products_done"))

    [menu_call] = backend_calls(harness, "GET", PAYMENT_METHODS_ENDPOINT)
    assert menu_call.params == {
        "delivery_address_id": EXISTING_ADDRESS_ID,
        "items": f"{BIG_BOTTLE_ID}:3,{PUMP_ID}:2",
    }
    assert harness.conversation_state(STATE) == SELECT_PAYMENT
    screen = harness.telegram.last_shown()
    assert screen.callback_data() == ["staff_op_pay_cash", "staff_back_to_main"]
    # A menu that still offers a rail is the ordinary payment screen: no basket notice.
    assert _curated("staff.order.no_rails_basket", "en") not in screen.text
    assert _curated("staff.operator.select_payment", "en") in screen.text
    assert not harness.errors, harness.errors


async def test_a_menu_the_basket_emptied_says_so_and_the_pump_can_be_taken_out(monkeypatch):
    harness = await _operator(monkeypatch)
    # The client is at the COD cap, so cash is already gone; the pump takes the card rails off too.
    restrictions = {"cod_restricted": True, "restriction_scope": "person"}
    _wire(harness, menu=[], basket_restricted=True, restrictions=restrictions)
    ops = await _to_products(harness)

    await _add(harness, ops, BIG_BOTTLE_ID, 2)
    await _add(harness, ops, PUMP_ID, 1)
    await harness.send(ops.tap("staff_op_products_done"))

    [menu_call] = backend_calls(harness, "GET", PAYMENT_METHODS_ENDPOINT)
    assert menu_call.params == {"delivery_address_id": EXISTING_ADDRESS_ID, "items": f"{BIG_BOTTLE_ID}:2,{PUMP_ID}:1"}
    screen = harness.telegram.last_shown()
    assert f"⚠️ {_curated('staff.order.no_rails_basket', 'en')}" in screen.text
    assert f"⚠️ {_curated('staff.operator.cod_restricted', 'en')}" in screen.text
    assert _curated("staff.operator.select_payment", "en") not in screen.text
    # The product list, not a dead end: the operator stays on the basket and can take the pump out.
    assert harness.conversation_state(STATE) == SELECT_PRODUCTS
    assert f"staff_op_product_{PUMP_ID}" in screen.callback_data()

    # Out with the pump (0), and the menu is asked again with the water alone.
    harness.backend.route(
        "GET",
        PAYMENT_METHODS_ENDPOINT,
        lambda _c: {
            "available_methods": [{"method": "click"}],
            "payment_restrictions": restrictions,
            "basket_restricted": False,
        },
    )
    await harness.send(ops.tap(f"staff_op_product_{PUMP_ID}"))
    await harness.send(ops.tap(f"staff_op_qty_{PUMP_ID}_0"))
    await harness.send(ops.tap("staff_op_products_done"))

    assert backend_calls(harness, "GET", PAYMENT_METHODS_ENDPOINT)[-1].params == {
        "delivery_address_id": EXISTING_ADDRESS_ID,
        "items": f"{BIG_BOTTLE_ID}:2",
    }
    assert harness.conversation_state(STATE) == SELECT_PAYMENT
    assert harness.telegram.last_shown().callback_data() == ["staff_op_pay_click", "staff_back_to_main"]
    assert not harness.errors, harness.errors


async def test_an_empty_menu_the_basket_did_not_cause_keeps_todays_screen(monkeypatch):
    harness = await _operator(monkeypatch)
    _wire(harness, menu=[], basket_restricted=False, restrictions={"cod_restricted": True})
    ops = await _to_products(harness)

    await _add(harness, ops, BIG_BOTTLE_ID, 2)
    await harness.send(ops.tap("staff_op_products_done"))

    screen = harness.telegram.last_shown()
    assert _curated("staff.order.no_rails_basket", "en") not in screen.text
    assert _curated("staff.operator.select_payment", "en") in screen.text
    assert screen.callback_data() == ["staff_back_to_main"]


async def test_a_pump_published_unorderable_is_marked_and_refused_and_water_never_is(monkeypatch):
    harness = await _operator(monkeypatch)
    _wire(harness, pump_in_stock=False)
    ops = await _to_products(harness)

    out_of_stock = _curated("staff.order.out_of_stock", "en")
    assert harness.telegram.last_shown().button_labels()[:3] == [
        f"Suv 19L - 27,000 {_uzs()}",  # published orderable on the phone: unmarked, byte-identical
        f"Suv 5L - 9,000 {_uzs()}",
        f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {out_of_stock}",
    ]
    # Nothing is left out of the price list: the backend answers for every line.
    assert [c.data for c in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)] == [PRICE_LIST]

    await harness.send(ops.tap(f"staff_op_product_{PUMP_ID}"))
    assert harness.conversation_state(STATE) == SELECT_QUANTITY
    detail = harness.telegram.last_shown().text
    assert f"❌ {out_of_stock}" in detail and "60,000" not in detail

    await harness.send(ops.tap(f"staff_op_qty_{PUMP_ID}_1"))

    quotes = [c.data for c in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)]
    # The cart's quote (refused), then a fresh price list for the list drawn under the refusal.
    assert quotes[1:] == [
        {"items": [{"product_id": PUMP_ID, "quantity": 1}], "delivery_address_id": EXISTING_ADDRESS_ID},
        PRICE_LIST,
    ]
    assert f"❌ {_curated('staff.error.api.stock_unavailable', 'en')}" in _said(harness)
    assert harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]["new_order"]["items"] == []
    assert harness.conversation_state(STATE) == SELECT_PRODUCTS
    assert f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {out_of_stock}" in harness.telegram.last_shown().button_labels()
    assert not harness.errors, harness.errors


async def test_a_pump_sold_out_after_the_list_was_drawn_is_marked_on_the_list_drawn_under_the_refusal(monkeypatch):
    harness = await _operator(monkeypatch)
    world = _wire(harness, pump_in_stock=True)
    ops = await _to_products(harness)
    assert f"{ACCESSORIES_ICON} Qo'l nasosi - 60,000 {_uzs()}" in harness.telegram.last_shown().button_labels()

    world.pump_in_stock = False  # the last pump is sold elsewhere while the operator is on the phone
    await _add(harness, ops, PUMP_ID, 1)

    assert f"❌ {_curated('staff.error.api.stock_unavailable', 'en')}" in _said(harness)
    assert harness.telegram.last_shown().button_labels()[2] == (
        f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {_curated('staff.order.out_of_stock', 'en')}"
    )
    assert [c.data for c in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)][-1] == PRICE_LIST
    assert not harness.errors, harness.errors


async def test_the_list_under_no_rails_basket_is_repriced_so_its_marks_are_current(monkeypatch):
    harness = await _operator(monkeypatch)
    world = _wire(harness, menu=[], basket_restricted=True, restrictions={"cod_restricted": True})
    ops = await _to_products(harness)
    await _add(harness, ops, BIG_BOTTLE_ID, 2)
    await _add(harness, ops, PUMP_ID, 1)

    world.pump_in_stock = False  # sold out while the operator was building the basket
    await harness.send(ops.tap("staff_op_products_done"))

    screen = harness.telegram.last_shown()
    assert f"⚠️ {_curated('staff.order.no_rails_basket', 'en')}" in screen.text
    assert backend_calls(harness, "POST", ESTIMATE_ENDPOINT)[-1].data == PRICE_LIST
    assert screen.button_labels()[2] == (
        f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {_curated('staff.order.out_of_stock', 'en')} · 1"
    )
    assert not harness.errors, harness.errors


async def test_back_from_the_quantity_grid_redraws_a_repriced_list(monkeypatch):
    harness = await _operator(monkeypatch)
    world = _wire(harness)
    ops = await _to_products(harness)
    await harness.send(ops.tap(f"staff_op_product_{PUMP_ID}"))
    assert harness.conversation_state(STATE) == SELECT_QUANTITY

    world.pump_in_stock = False
    await harness.send(ops.tap("staff_op_qty_back"))

    assert harness.conversation_state(STATE) == SELECT_PRODUCTS
    assert [c.data for c in backend_calls(harness, "POST", ESTIMATE_ENDPOINT)] == [PRICE_LIST, PRICE_LIST]
    assert harness.telegram.last_shown().button_labels()[2] == (
        f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {_curated('staff.order.out_of_stock', 'en')}"
    )
    assert not harness.errors, harness.errors


# --- the real backend -----------------------------------------------------------------------------------------


async def _real_backend_operator(app, db, monkeypatch, operator_user):
    """The operator's staff bot with its own request funnel answered by the real Flask app (Telegram, the bot's SQL
    and its token Redis faked), on this file's copy."""
    operator_user.telegram_id = str(DEFAULT_DRIVER_TELEGRAM_ID)
    operator_user.preferred_language = "en"
    db.session.commit()
    bot = await _operator(monkeypatch)
    tokens = _token_manager()
    bot.application.bot_data["token_manager"] = tokens
    client = staff_api_module.api_client
    monkeypatch.setattr(client, "token_manager", tokens)
    monkeypatch.delattr(client, "_make_request")
    monkeypatch.setattr(client, "_client", FlaskBackend(app))
    return bot


async def _real_to_products(bot, customer, address):
    ops, labels = await sign_in(bot)
    await bot.send(ops.text(menu_label(labels, "staff.menu.create_order")))
    await bot.send(ops.text(customer.phone))
    await bot.send(ops.tap(f"staff_op_order_{customer.id}"))
    await bot.send(ops.tap(f"staff_op_addr_{address.id}"))
    assert bot.conversation_state(STATE) == SELECT_PRODUCTS, bot.telegram.last_shown().text
    return ops


async def test_on_the_real_routes_a_pump_shows_its_icon_and_leaves_only_cash(
    app,
    db,
    sample_user,
    client_address,
    sample_product,
    operator,
    pump,
    monkeypatch,  # noqa: F811
):
    put_on_van(db, make_van(db), pump, 3)
    bot = await _real_backend_operator(app, db, monkeypatch, operator)

    ops = await _real_to_products(bot, sample_user, client_address)

    labels = bot.telegram.last_shown().button_labels()
    assert f"Pure Water 19L - 15,000 {_uzs()}" in labels
    assert f"{ACCESSORIES_ICON} Qo'l nasosi - 60,000 {_uzs()}" in labels

    await _add(bot, ops, sample_product.id, 2)
    await _add(bot, ops, pump.id, 1)
    await bot.send(ops.tap("staff_op_products_done"))

    assert bot.conversation_state(STATE) == SELECT_PAYMENT, bot.telegram.last_shown().text
    assert bot.telegram.last_shown().callback_data() == ["staff_op_pay_cash", "staff_back_to_main"]
    assert not bot.errors, bot.errors


async def test_on_the_real_routes_an_unavailable_pump_is_marked_and_refused(
    app,
    db,
    sample_user,
    client_address,
    sample_product,
    operator,
    pump,
    monkeypatch,  # noqa: F811
):
    sample_product.stock_quantity = 0  # tracked water at 0: a phone order still takes it [C20]
    db.session.commit()
    bot = await _real_backend_operator(app, db, monkeypatch, operator)  # the pump: nothing received, none to sell

    ops = await _real_to_products(bot, sample_user, client_address)

    labels = bot.telegram.last_shown().button_labels()
    assert f"Pure Water 19L - 15,000 {_uzs()}" in labels
    assert f"{ACCESSORIES_ICON} Qo'l nasosi - ❌ {_curated('staff.order.out_of_stock', 'en')}" in labels

    await _add(bot, ops, pump.id, 1)

    assert f"❌ {_curated('staff.error.api.stock_unavailable', 'en')}" in _said(bot)
    assert bot.conversation_state(STATE) == SELECT_PRODUCTS
    assert bot.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]["new_order"]["items"] == []
    assert not bot.errors, bot.errors


def test_the_real_price_list_publishes_phone_orderable_and_the_cart_quote_refuses(
    app,
    client,
    db,
    sample_user,
    sample_product,
    operator,
    pump,  # noqa: F811
):
    """`POST /staff/operator/users/<id>/order-estimate`, the bot's two bodies: the price list publishes the one rule
    per line; the cart's quote refuses on it."""
    sample_product.stock_quantity = 0
    db.session.commit()
    headers = {"Authorization": f"Bearer {_operator_token(app, operator)}"}
    url = f"/api/v1/staff/operator/users/{sample_user.id}/order-estimate"
    items = [{"product_id": sample_product.id, "quantity": 1}, {"product_id": pump.id, "quantity": 1}]

    listed = client.post(url, json={"items": items, "price_list": True}, headers=headers)
    assert listed.status_code == 200, listed.get_data(as_text=True)
    assert [(line["product_id"], line["phone_orderable"]) for line in listed.get_json()["data"]["items"]] == [
        (sample_product.id, True),
        (pump.id, False),
    ]

    cart = client.post(url, json={"items": [{"product_id": pump.id, "quantity": 1}]}, headers=headers)
    assert cart.status_code == 400 and cart.get_json()["error_code"] == "ORDER_STOCK_UNAVAILABLE"
    # A plain quote's lines carry no availability key: it refuses instead.
    water = client.post(url, json={"items": items[:1]}, headers=headers)
    assert water.status_code == 200 and "phone_orderable" not in water.get_json()["data"]["items"][0]

    put_on_van(db, make_van(db), pump, 1)
    relisted = client.post(url, json={"items": items, "price_list": True}, headers=headers)
    assert [line["phone_orderable"] for line in relisted.get_json()["data"]["items"]] == [True, True]
