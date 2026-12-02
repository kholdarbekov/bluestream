"""The customer bot's catalogue with accessories in it (spec 2026-11-18 §6.9), through the REAL dispatcher.

The backend publishes each category's `kind` and `has_active_products` (`GET /api/v1/products/categories`) and each
product's orderable facts (`inventory`); the bot reads them and decides nothing:

- the Products menu counts water categories only, so a shop with one water category still opens straight onto it;
- under every water list, one accessories row per accessory category that holds an active product, for every
  customer, a customer at the cash-debt limit included [C27];
- a list button reads `❌ <name> — Tugagan` for any product `_is_orderable` refuses, and an orderable list is drawn
  exactly as before;
- an accessory's quantity screen has the stepper only (no presets) and one description line; no "📦 NoneL" anywhere.

The category rows are built with `tests/integration/category_row_builders.py`, whose keys
tests/integration/test_customer_categories_publish_kind.py holds to the live route.
"""

from __future__ import annotations

import pytest

from shared.constants import ACCESSORIES_ICON

from tests.integration.category_row_builders import customer_category_row, product_category
from tests.telegram_bot.ptb_harness import build_bot_harness

# After the bot's modules: the seed script imports the backend, whose `config` must not shadow the bot's.
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

WATER = 1
WATER_TWO = 2
ACCESSORIES = 5
RETIRED_ACCESSORIES = 6

BOTTLE = 101
BOTTLE_SOLD_OUT = 102
PUMP = 201
HANDLE = 202

TRANSLATIONS = {
    "telegram.currency.uzs": "so'm",
    ("uz", "telegram.back"): "Orqaga",
    ("uz", "telegram.menu.products"): "Mahsulotlar",
    # The seeded copy itself.
    ("uz", "telegram.products.out_of_stock"): BACKEND_TRANSLATIONS["telegram.products.out_of_stock"]["uz"],
    ("uz", "telegram.products.accessories_button"): BACKEND_TRANSLATIONS["telegram.products.accessories_button"]["uz"],
    ("uz", "telegram.quantity"): "Miqdor",
    ("uz", "telegram.cart.checkout"): "✅ Rasmiylashtirish",
}

WATER_ROW = customer_category_row(WATER, "Ichimlik suvi")
ACCESSORY_ROW = customer_category_row(ACCESSORIES, "Aksessuarlar", kind="accessory")
RETIRED_ROW = customer_category_row(RETIRED_ACCESSORIES, "Eski", kind="accessory", has_active_products=False)


def _product(
    product_id,
    name,
    price,
    category,
    *,
    stock,
    min_order_quantity=1,
    volume=None,
    volume_unit="L",
    short_description=None,
):
    """One product as `GET /api/v1/products[/<id>]` sends the keys the bot reads; `stock` is the published
    `inventory.stock_quantity` (None for water whose stock is not tracked; the sellable figure for an accessory)."""
    return {
        "id": product_id,
        "name": name,
        "description": short_description,
        "short_description": short_description,
        "pricing": {"current_price": price, "base_price": price},
        "inventory": {"stock_quantity": stock, "min_order_quantity": min_order_quantity},
        "specifications": {"volume": volume, "volume_unit": volume_unit},
        "category": category,
    }


WATER_CATEGORY = product_category(WATER, "Ichimlik suvi")
ACCESSORY_CATEGORY = product_category(ACCESSORIES, "Aksessuarlar", kind="accessory")

PRODUCTS = {
    BOTTLE: _product(BOTTLE, "Suv 18.9 L", 20000.0, WATER_CATEGORY, stock=None, min_order_quantity=2, volume=18.9),
    BOTTLE_SOLD_OUT: _product(BOTTLE_SOLD_OUT, "Suv 5 L", 9000.0, WATER_CATEGORY, stock=0, volume=5.0),
    PUMP: _product(
        PUMP,
        "Qo'l nasosi",
        60000.0,
        ACCESSORY_CATEGORY,
        stock=3,
        short_description="18.9 L idishlar uchun qo'l nasosi",
    ),
    HANDLE: _product(HANDLE, "Ko'tarish dastagi", 15000.0, ACCESSORY_CATEGORY, stock=0),
}


class Catalogue:
    """The catalogue endpoints, answering from `categories` and `products`; payment methods answer a customer at the
    cash-debt limit (the catalogue must not care)."""

    def __init__(self, backend, *, categories, products):
        self.categories = categories
        self.products = products
        route = backend.route
        route("GET", "/api/v1/products/categories", lambda call: {"data": {"categories": self.categories}})
        route("GET", "/api/v1/products", self._page)
        route("GET", "/api/v1/cart", lambda call: {"data": {"cart": {"cart_items": [], "subtotal": 0}}})
        for row in categories:
            route(
                "GET",
                f"/api/v1/products/categories/{row['id']}",
                lambda call, r=row: {"data": {"category": {k: v for k, v in r.items() if k != "has_active_products"}}},
            )
        for product_id, product in products.items():
            route("GET", f"/api/v1/products/{product_id}", lambda call, p=product: {"data": {"product": p}})

    def _page(self, call):
        category_id = str((call.params or {}).get("category_id"))
        items = [p for p in self.products.values() if str(p["category"]["id"]) == category_id]
        return {"data": {"items": items}, "meta": {"pages": 1}}


async def _bot(monkeypatch, *, categories, products=PRODUCTS):
    harness = await build_bot_harness(monkeypatch, translations=TRANSLATIONS)
    Catalogue(harness.backend, categories=categories, products=products)
    return harness


def _rows(call) -> list[list[tuple[str, str]]]:
    return [
        [(button["text"], button.get("callback_data")) for button in row]
        for row in call.reply_markup.get("inline_keyboard") or []
    ]


def _calls(bot, method, endpoint):
    return [c for c in bot.backend.calls if c.method == method and c.endpoint == endpoint]


ACCESSORY_BUTTON = (f"{ACCESSORIES_ICON} Aksessuarlar", f"category_{ACCESSORIES}")


async def test_the_accessories_row_reads_the_constant_and_back_keeps_it(monkeypatch):
    bot = await _bot(monkeypatch, categories=[WATER_ROW, ACCESSORY_ROW, RETIRED_ROW])
    user = bot.updates()

    # One water category: the menu opens straight onto it (accessory categories are not counted).
    await bot.send(user.tap("menu_products"))
    water_list = bot.telegram.last_shown()
    assert _rows(water_list) == [
        [("Suv 18.9 L - 20,000 so'm", f"product_{BOTTLE}")],
        [("❌ Suv 5 L — Tugagan", f"product_{BOTTLE_SOLD_OUT}")],
        [ACCESSORY_BUTTON],  # one row per accessory category with an active product; the retired one has none
    ]

    await bot.send(user.tap(f"category_{ACCESSORIES}"))
    accessory_list = bot.telegram.last_shown()
    assert _rows(accessory_list) == [
        [("Qo'l nasosi - 60,000 so'm", f"product_{PUMP}")],
        [("❌ Ko'tarish dastagi — Tugagan", f"product_{HANDLE}")],
        [("Orqaga", "back_to_categories")],
    ]

    await bot.send(user.tap("back_to_categories"))
    assert _rows(bot.telegram.last_shown()) == _rows(water_list)


async def test_two_water_categories_open_the_picker_without_the_accessory_categories(monkeypatch):
    second = customer_category_row(WATER_TWO, "Gazli suv")
    # A row without `kind` (a backend before this release, a cached answer) reads as water.
    legacy = {k: v for k, v in customer_category_row(7, "Eski suv").items() if k != "kind"}
    bot = await _bot(monkeypatch, categories=[WATER_ROW, ACCESSORY_ROW, second, legacy])
    user = bot.updates()

    await bot.send(user.tap("menu_products"))

    assert _rows(bot.telegram.last_shown()) == [
        [("Ichimlik suvi", f"category_{WATER}"), ("Gazli suv", f"category_{WATER_TWO}")],
        [("Eski suv", "category_7")],
    ]


async def test_any_non_orderable_product_shows_the_cross(monkeypatch):
    # The published facts decide, through `_is_orderable`: stock below the product's own minimum is "nothing orderable".
    short = _product(103, "Suv 10 L", 14000.0, WATER_CATEGORY, stock=1, min_order_quantity=2, volume=10.0)
    bot = await _bot(monkeypatch, categories=[WATER_ROW], products={BOTTLE: PRODUCTS[BOTTLE], 103: short})
    user = bot.updates()

    await bot.send(user.tap(f"category_{WATER}"))

    assert _rows(bot.telegram.last_shown())[:2] == [
        [("Suv 18.9 L - 20,000 so'm", f"product_{BOTTLE}")],
        [("❌ Suv 10 L — Tugagan", "product_103")],
    ]


async def test_an_orderable_water_list_is_byte_identical_to_todays(monkeypatch):
    """Recorded from the list as it was drawn before this release: a shop of water that can all be ordered."""
    bot = await _bot(monkeypatch, categories=[WATER_ROW], products={BOTTLE: PRODUCTS[BOTTLE]})
    user = bot.updates()

    await bot.send(user.tap("menu_products"))

    shown = bot.telegram.last_shown()
    assert shown.text == "✅ *Suv 18\\.9 L*\n   💰 20,000 so'm \\| 📦 18\\.9L"
    assert shown.reply_markup == {
        "inline_keyboard": [[{"text": "Suv 18.9 L - 20,000 so'm", "callback_data": f"product_{BOTTLE}"}]]
    }


async def test_no_none_litre_line(monkeypatch):
    bot = await _bot(monkeypatch, categories=[WATER_ROW, ACCESSORY_ROW])
    user = bot.updates()

    await bot.send(user.tap(f"category_{ACCESSORIES}"))

    text = bot.telegram.last_shown().text
    assert "None" not in text and "📦" not in text, text
    assert text.startswith("✅ *Qo'l nasosi*\n   💰 60,000 so'm"), text


async def test_the_accessory_quantity_screen_has_no_presets(monkeypatch):
    bot = await _bot(monkeypatch, categories=[WATER_ROW, ACCESSORY_ROW])
    user = bot.updates()

    await bot.send(user.tap(f"product_{PUMP}"))
    pump_screen = bot.telegram.last_shown()
    assert _rows(pump_screen) == [
        [("−1", f"qty_dec_{PUMP}_1"), ("Miqdor: 1", "qty_current"), ("+1", f"qty_inc_{PUMP}_1")],
        [("✅ Rasmiylashtirish", f"buy_{PUMP}_1")],
        [("Orqaga", f"category_{ACCESSORIES}")],
    ]
    lines = pump_screen.text.split("\n")
    assert lines[:3] == ["🛒 Qo'l nasosi", lines[1], "18.9 L idishlar uchun qo'l nasosi"]
    assert pump_screen.text.count("18.9 L idishlar uchun qo'l nasosi") == 1

    # Water keeps its preset row (and no description line).
    await bot.send(user.tap(f"product_{BOTTLE}"))
    water_screen = bot.telegram.last_shown()
    assert [data for data in water_screen.callback_data() if data.startswith("qty_set_")]
    assert water_screen.text.split("\n")[2] != PRODUCTS[BOTTLE]["short_description"]


async def test_a_customer_at_the_debt_limit_still_sees_the_accessories_row(monkeypatch):
    bot = await _bot(monkeypatch, categories=[WATER_ROW, ACCESSORY_ROW])
    bot.backend.route(
        "GET",
        "/api/v1/payments/methods",
        lambda call: {
            "data": {
                "available_methods": [],
                "payment_restrictions": {
                    "cod_restricted": True,
                    "active_cod_debt_count": 2,
                },
            }
        },
    )
    user = bot.updates()

    await bot.send(user.tap("menu_products"))

    assert [ACCESSORY_BUTTON] in _rows(bot.telegram.last_shown())
    # The catalogue never asks about money: the row is everyone's.
    assert _calls(bot, "GET", "/api/v1/payments/methods") == []
