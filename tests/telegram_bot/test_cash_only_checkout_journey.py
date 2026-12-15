"""Checkout with a basket that can only be paid one way (spec 2026-11-18 §6.9, §6.4), through the REAL dispatcher.

The backend narrows the payment menu to the basket (`GET /api/v1/payments/methods?items=<id>:<qty>,…`) and refuses
an order the basket no longer allows (`data.error_code` on `POST /api/v1/orders/`). The bot sends the cart's lines,
draws the menu it is given and answers each refusal; it decides nothing about which way a basket may be paid:

- a basket with a pump is offered the one button the backend sends;
- an empty menu says so with the cash-debt notice and ✏️ Edit, never an English toast [A14] [C29];
- `PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS` (the basket changed after the method was chosen) clears the method, says
  "choose again" and draws the picker for the basket as it is now;
- `ORDER_STOCK_UNAVAILABLE` says "out of stock" and opens the cart in edit mode; the backend's English never shows.

The shop is `test_checkout_journey_dispatcher.Shop`, the customer bot's in-memory backend, with the pump in an
accessory category built by `tests/integration/category_row_builders.py`.
"""

from __future__ import annotations

import copy

import pytest

from tests.integration.category_row_builders import customer_category_row, product_category
from tests.telegram_bot.ptb_harness import backend_failure, build_bot_harness
from tests.telegram_bot.test_checkout_journey_dispatcher import (
    BOTTLE_19L,
    PRODUCTS,
    PUMP,
    TRANSLATIONS,
    WATER,
    Shop,
    add_address,
    assert_no_swallowed_crash,
    backend_calls,
    deliberate_retap,
    fill_cart,
    order_payloads,
    reach_confirmation,
    reach_payment_picker,
    user_data,
)

# After the bot's modules: the seed script imports the backend, whose `config` must not shadow the bot's.
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for  # noqa: E402
from scripts.seed_place_group_telegram_translations import KEYS as PLACE_GROUP_TELEGRAM_KEYS  # noqa: E402
from scripts.seed_prepayment_translations import PREPAYMENT_TRANSLATIONS  # noqa: E402
from shared.business_config import COD_DEBT_AMOUNT_THRESHOLD  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ACCESSORIES = 5
METHODS = "/api/v1/payments/methods"

# The seeded copy itself (`scripts/seed_backend_translations.py`), so the journeys render what the customer reads.
CHOOSE_AGAIN = BACKEND_TRANSLATIONS["telegram.orders.choose_payment_again"]["uz"]
NO_METHOD = BACKEND_TRANSLATIONS["telegram.orders.no_payment_method_for_order"]["uz"]
EDIT = BACKEND_TRANSLATIONS["telegram.order.edit"]["uz"]
OUT_OF_STOCK = BACKEND_TRANSLATIONS["telegram.products.out_of_stock"]["uz"]

GENERIC_ERROR = BACKEND_TRANSLATIONS["telegram.error.generic"]["uz"]

# The real cash-debt notices (`scripts/seed_prepayment_translations.py`), never a stub: they name cash and card and
# print the debt in so'm, which is why the empty-menu screen must not show them.
DEBT_NOTICE_KEYS = (
    "telegram.orders.cod_restricted_has_debts",
    "telegram.orders.cod_restricted_person",
    "telegram.orders.cod_restricted_place",
    "telegram.orders.cod_restricted_unavailable",
)

COPY = {
    **TRANSLATIONS,
    ("uz", "telegram.orders.choose_payment_again"): CHOOSE_AGAIN,
    ("uz", "telegram.orders.no_payment_method_for_order"): NO_METHOD,
    ("uz", "telegram.order.edit"): EDIT,
    ("uz", "telegram.products.out_of_stock"): OUT_OF_STOCK,
    ("uz", "telegram.error.generic"): GENERIC_ERROR,
    **{("uz", key): PREPAYMENT_TRANSLATIONS[key]["uz"] for key in DEBT_NOTICE_KEYS if key in PREPAYMENT_TRANSLATIONS},
    ("uz", "telegram.orders.cod_restricted_place"): PLACE_GROUP_TELEGRAM_KEYS[
        "telegram.orders.cod_restricted_place"
    ]["uz"],
}

# spec 2026-11-18 §6.27, verbatim.
SPEC_ROWS = {
    "telegram.orders.choose_payment_again": {
        "uz": "To'lov usulini qayta tanlang.",
        "ru": "Выберите способ оплаты ещё раз.",
        "en": "Please choose the payment method again.",
    },
    "telegram.orders.no_payment_method_for_order": {
        "uz": "Savatni {edit_label} tugmasi bilan o'zgartirishingiz mumkin.",
        "ru": "Корзину можно изменить кнопкой {edit_label}.",
        "en": "You can change the cart with {edit_label}.",
    },
    "telegram.products.accessories_button": {
        "uz": "{icon} Aksessuarlar",
        "ru": "{icon} Аксессуары",
        "en": "{icon} Accessories",
    },
}

# The shop's pump as the backend sends it now: in an accessory category, no volume.
SHOP_PRODUCTS = copy.deepcopy(PRODUCTS)
SHOP_PRODUCTS[PUMP]["category"] = product_category(ACCESSORIES, "Aksessuarlar", kind="accessory")
SHOP_PRODUCTS[PUMP]["specifications"] = {"volume": None, "volume_unit": "L"}
SHOP_CATEGORIES = [
    customer_category_row(WATER, "Suv"),
    customer_category_row(ACCESSORIES, "Aksessuarlar", kind="accessory"),
]

CASH_ONLY = [{"method": "cash", "is_active": True}]
CASH_AND_CARD = [{"method": "cash", "is_active": True}, {"method": "click", "is_active": True}]


def _refusal(message, error_code):
    """`POST /orders/`'s refusal body (`api/orders.py::_refusal_response`): the sentence in `message`, the code under
    `data.error_code`."""
    return backend_failure(
        message,
        status_code=400,
        data={"success": False, "message": message, "data": {"error_code": error_code}},
    )


@pytest.fixture
async def bot(monkeypatch):
    return await build_bot_harness(monkeypatch, translations=COPY)


@pytest.fixture
def shop(bot, monkeypatch):
    return Shop(bot.backend, monkeypatch, products=SHOP_PRODUCTS, categories=SHOP_CATEGORIES)


@pytest.fixture
def user(bot):
    return bot.updates()


@pytest.mark.parametrize("key", sorted(SPEC_ROWS))
def test_the_new_bot_copy_is_seeded_verbatim_under_the_bots_category(key):
    """Seeded in all three languages under `telegram` (the one category `telegram_bot/i18n.py` loads), so no
    customer is shown a humanised English key."""
    assert {language: BACKEND_TRANSLATIONS[key][language] for language in ("uz", "ru", "en")} == SPEC_ROWS[key]
    assert _category_for(key) == "telegram"


def _menu_queries(bot):
    return [call.params for call in backend_calls(bot, "GET", METHODS)]


def _visible_toasts(bot):
    return [call.params.get("text") for call in bot.telegram.visible_answers if call.params.get("text")]


def _everything_said(bot):
    return bot.telegram.texts() + [call.params.get("text") or "" for call in bot.telegram.of("answerCallbackQuery")]


async def test_a_pump_only_checkout_shows_one_cash_button(bot, shop, user):
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = CASH_ONLY  # what the backend answers for this basket

    await fill_cart(bot, user, PUMP, quantity=1)
    await reach_payment_picker(bot, user, 900)

    assert _menu_queries(bot) == [{"context": "order", "delivery_address_id": 900, "items": f"{PUMP}:1"}]
    picker = bot.telegram.last_shown()
    assert picker.callback_data() == ["payment_cash", "back_to_delivery"]
    assert picker.button_labels() == ["💰 Naqd pul", "Back"]
    assert_no_swallowed_crash(bot)


async def test_the_menu_is_asked_for_every_line_of_the_cart_in_order(bot, shop, user):
    add_address(bot, 900, "Uy", "Chilonzor 15")

    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await deliberate_retap(bot, user.tap(f"product_{PUMP}"))
    await bot.send(user.tap(f"buy_{PUMP}_1"))
    await reach_payment_picker(bot, user, 900)

    assert _menu_queries(bot)[-1] == {
        "context": "order",
        "delivery_address_id": 900,
        "items": f"{BOTTLE_19L}:3,{PUMP}:1",
    }


@pytest.mark.parametrize(
    "restrictions",
    [
        {},
        {"cod_restricted": True, "active_cod_debt_count": 3},
        {
            "cod_restricted": True,
            "restriction_scope": "person",
            "active_cod_debt_count": 3,
            "cluster_net_open_cod_debt_total": 455000,
        },
        {"cod_restricted": True, "restriction_scope": "place", "place_active_cod_debt_count": 3},
    ],
    ids=["no-restriction", "debts", "person", "place"],
)
async def test_an_empty_menu_offers_edit_and_no_english_toast(bot, shop, user, restrictions):
    """Only `no_payment_method_for_order` and ✏️ Edit (controller ruling, fix round 1): the seeded cash-debt notice
    would name cash and card and print the debt in so'm on a screen with no button to pay at all."""
    assert all(PREPAYMENT_TRANSLATIONS[key]["uz"] for key in DEBT_NOTICE_KEYS[:2])  # the real copy is loaded
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = []
    shop.payment_restrictions = restrictions

    await fill_cart(bot, user, PUMP, quantity=1)
    await reach_payment_picker(bot, user, 900)

    screen = bot.telegram.last_shown()
    assert screen.text == NO_METHOD.format(edit_label=EDIT)
    lowered = screen.text.lower()
    assert not any(word in lowered for word in ("naqd", "karta", "so'm"))
    assert not any(character.isdigit() for character in screen.text)
    assert list(zip(screen.button_labels(), screen.callback_data())) == [
        (EDIT, "edit_order_payment"),
        ("Back", "back_to_delivery"),
    ]
    assert not any("No payment methods" in said for said in _everything_said(bot))
    assert "selected_payment_method" not in user_data(bot)

    # ✏️ Edit opens the cart to change.
    await bot.send(user.tap("edit_order_payment"))
    assert f"cart_rm_{PUMP}" in bot.telegram.last_shown().callback_data()
    assert_no_swallowed_crash(bot)


# B11: the notice a customer over the pay-on-delivery limit reads under the picker, for each way the backend can
# restrict them, in the seeded Uzbek copy with the numbers the backend published.
PICKER_NOTICES = [
    pytest.param(
        {"cod_restricted": True, "restriction_scope": "place", "place_active_cod_debt_count": 3},
        PLACE_GROUP_TELEGRAM_KEYS["telegram.orders.cod_restricted_place"]["uz"],
        {"place_active_cod_debt_count": 3},
        id="place",
    ),
    pytest.param(
        {
            "cod_restricted": True,
            "restriction_scope": "person",
            "active_cod_debt_count": 3,
            "cluster_net_open_cod_debt_total": 455000,
        },
        PREPAYMENT_TRANSLATIONS["telegram.orders.cod_restricted_person"]["uz"],
        {"net_debt_total": "455,000", "threshold": f"{COD_DEBT_AMOUNT_THRESHOLD:,.0f}"},
        id="person",
    ),
    pytest.param(
        {"cod_restricted": True, "active_cod_debt_count": 3},
        PREPAYMENT_TRANSLATIONS["telegram.orders.cod_restricted_has_debts"]["uz"],
        {"active_debt_count": 3},
        id="has_debts",
    ),
    pytest.param(
        {"cod_restricted": True},
        PREPAYMENT_TRANSLATIONS["telegram.orders.cod_restricted_unavailable"]["uz"],
        {},
        id="unavailable",
    ),
]


@pytest.mark.parametrize("restrictions, template, numbers", PICKER_NOTICES)
async def test_the_picker_notice_for_a_restricted_customer_never_names_cash(
    bot, shop, user, restrictions, template, numbers
):
    """A non-empty menu (card on offer) plus a restriction: the picker ends with the seeded sentence rendered with
    the backend's numbers, and no cash word anywhere in it."""
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = [{"method": "click", "is_active": True}]
    shop.payment_restrictions = restrictions

    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await reach_payment_picker(bot, user, 900)

    notice = template.format(**numbers)
    picker = bot.telegram.last_shown()
    assert picker.text.endswith("\n\n" + notice)
    assert not any(word in notice.lower() for word in ("naqd", "cash", "наличн"))
    assert_no_swallowed_crash(bot)


async def test_the_person_notice_names_the_admins_debt_amount(bot, shop, user, monkeypatch):
    """Settings > Payments: the amount the person notice prints is the admin's COD_DEBT_AMOUNT_THRESHOLD, the one the
    backend's cap enforces, read when the picker is drawn (no restart)."""
    from tests.settings_overrides import push_settings

    push_settings(monkeypatch, COD_DEBT_AMOUNT_THRESHOLD=75000)
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = [{"method": "click", "is_active": True}]
    shop.payment_restrictions = {
        "cod_restricted": True,
        "restriction_scope": "person",
        "active_cod_debt_count": 3,
        "cluster_net_open_cod_debt_total": 455000,
    }

    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await reach_payment_picker(bot, user, 900)

    notice = PREPAYMENT_TRANSLATIONS["telegram.orders.cod_restricted_person"]["uz"].format(
        net_debt_total="455,000", threshold="75,000"
    )
    assert bot.telegram.last_shown().text.endswith("\n\n" + notice)
    assert_no_swallowed_crash(bot)


async def _empty_menu_then_edit(bot, shop, user):
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = []
    await fill_cart(bot, user, PUMP, quantity=1)
    await reach_payment_picker(bot, user, 900)
    await bot.send(user.tap("edit_order_payment"))


async def test_edit_then_done_from_an_empty_menu_returns_to_the_picker(bot, shop, user):
    await _empty_menu_then_edit(bot, shop, user)
    edit_screen = bot.telegram.last_shown()
    assert f"cart_rm_{PUMP}" in edit_screen.callback_data()
    assert edit_screen.callback_data()[-1] == "back_to_payment_900"
    assert user_data(bot)["cart_edit_return"] == "payment_picker"

    # The customer swaps the pump for a bottle, so the backend now offers a menu.
    shop.available_methods = CASH_AND_CARD
    await bot.send(user.tap(f"cart_rm_{PUMP}"))
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await bot.send(user.tap("edit_order_payment"))
    await bot.send(user.tap("back_to_payment_900"))

    picker = bot.telegram.last_shown()
    assert picker.text.startswith("To'lov usulini tanlang")
    assert "payment_cash" in picker.callback_data()
    assert "payment_card" in picker.callback_data()
    assert "cart_edit_return" not in user_data(bot)
    assert_no_swallowed_crash(bot)


async def test_done_with_the_menu_still_empty_shows_the_empty_screen_again(bot, shop, user):
    await _empty_menu_then_edit(bot, shop, user)

    await bot.send(user.tap("back_to_payment_900"))

    assert bot.telegram.last_shown().text == NO_METHOD.format(edit_label=EDIT)
    assert "cart_edit_return" not in user_data(bot)
    assert_no_swallowed_crash(bot)


async def test_add_product_then_back_to_cart_keeps_the_picker_return(bot, shop, user):
    # Two water categories: the products menu shows the category list, which carries the Back-to-cart breadcrumb.
    shop.categories.append(customer_category_row(WATER + 100, "Suv 2"))
    await _empty_menu_then_edit(bot, shop, user)

    await bot.send(user.tap("menu_products"))
    assert "edit_order_payment" in bot.telegram.last_shown().callback_data()
    await deliberate_retap(bot, user.tap("edit_order_payment"))
    assert bot.telegram.last_shown().callback_data()[-1] == "back_to_payment_900"
    await bot.send(user.tap("back_to_payment_900"))

    assert bot.telegram.last_shown().text == NO_METHOD.format(edit_label=EDIT)
    assert_no_swallowed_crash(bot)


async def test_a_stale_edit_order_button_keeps_the_old_return(bot, shop, user):
    """A card minted before this release still carries `edit_order`: it keeps its old Done."""
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = []
    await fill_cart(bot, user, PUMP, quantity=1)
    await reach_payment_picker(bot, user, 900)

    await bot.send(user.tap("edit_order"))
    assert bot.telegram.last_shown().callback_data()[-1] == "back_to_order_confirm"
    await bot.send(user.tap("back_to_order_confirm"))

    assert f"cart_rm_{PUMP}" not in bot.telegram.last_shown().callback_data()
    assert "cart_edit_return" not in user_data(bot)
    assert_no_swallowed_crash(bot)


@pytest.mark.parametrize("failing", ["/api/v1/cart", METHODS])
async def test_a_failed_read_at_the_payment_step_shows_the_seeded_generic_copy(bot, shop, user, failing):
    """The cart read (new in this task) and the menu read fail with the client's transport text: the customer reads
    `telegram.error.generic` in their language, never "❌ HTTP 502"."""
    add_address(bot, 900, "Uy", "Chilonzor 15")
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await bot.send(user.tap("cart_view"))
    await bot.send(user.tap("cart_checkout"))
    bot.backend.route("GET", failing, lambda call: backend_failure("HTTP 502", status_code=502))
    bot.telegram.reset()

    await bot.send(user.tap("address_900"))

    assert _visible_toasts(bot) == [GENERIC_ERROR]
    assert not any("HTTP" in said or "502" in said for said in _everything_said(bot))
    if failing == "/api/v1/cart":
        assert _menu_queries(bot) == []  # no menu is asked for a basket the bot could not read
    assert_no_swallowed_crash(bot)


async def test_a_basket_changed_after_choosing_redraws_the_picker(bot, shop, user):
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.available_methods = CASH_AND_CARD
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await reach_confirmation(bot, user, 900, payment="card")

    # The basket changes elsewhere (the website) after the card was chosen: a pump joins it.
    shop.cart[PUMP] = 1
    shop.available_methods = CASH_ONLY
    shop.order_response = _refusal(
        "Bu buyurtma uchun boshqa to'lov usulini tanlang.", "PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS"
    )
    bot.telegram.reset()

    await bot.send(user.tap("confirm_order"))

    assert [payload["payment_method"] for payload in order_payloads(bot)] == ["card"]
    assert _visible_toasts(bot) == [CHOOSE_AGAIN]
    assert "selected_payment_method" not in user_data(bot)
    assert _menu_queries(bot)[-1] == {
        "context": "order",
        "delivery_address_id": 900,
        "items": f"{BOTTLE_19L}:3,{PUMP}:1",
    }
    picker = bot.telegram.last_shown()
    assert picker.callback_data() == ["payment_cash", "back_to_delivery"]
    assert picker.text.startswith("To'lov usulini tanlang")

    # The customer picks again and the order goes through on the way the basket allows.
    shop.order_response = None
    await bot.send(user.tap("payment_cash"))
    await deliberate_retap(bot, user.tap("confirm_order"))
    assert order_payloads(bot)[-1]["payment_method"] == "cash"
    assert order_payloads(bot)[-1]["items"] == [
        {"product_id": BOTTLE_19L, "quantity": 3},
        {"product_id": PUMP, "quantity": 1},
    ]
    assert_no_swallowed_crash(bot)


async def test_stock_refusal_opens_the_cart_in_edit_mode(bot, shop, user):
    add_address(bot, 900, "Uy", "Chilonzor 15")
    await fill_cart(bot, user, PUMP, quantity=1)
    await reach_confirmation(bot, user, 900, payment="cash")
    # The backend's sentence for this refusal is English; it must never reach the customer.
    shop.order_response = _refusal("Inventory check failed: Qopqoq nasosi: out of stock", "ORDER_STOCK_UNAVAILABLE")
    bot.telegram.reset()

    await bot.send(user.tap("confirm_order"))

    (answer,) = bot.telegram.visible_answers
    assert answer.params.get("text") == OUT_OF_STOCK
    assert answer.params.get("show_alert") is True
    cart = bot.telegram.last_shown()
    assert cart.callback_data() == [
        "cart_view",
        f"cart_dec_{PUMP}",
        "cart_view",
        f"cart_inc_{PUMP}",
        f"cart_rm_{PUMP}",
        "menu_products",
        "back_to_order_confirm",
    ]
    assert not any("Inventory" in said for said in _everything_said(bot))

    # Done returns to the confirmation: the address and the way to pay were kept.
    await bot.send(user.tap("back_to_order_confirm"))
    assert user_data(bot)["selected_payment_method"] == "cash"
    assert "confirm_order" in bot.telegram.last_shown().callback_data()
    assert_no_swallowed_crash(bot)
