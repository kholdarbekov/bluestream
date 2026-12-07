"""The one-tap add-on row on the bot's order confirmation (spec 2026-11-18 §6.10), through the REAL dispatcher.

The backend decides (`CartService.add_on_offer`, tests/integration/test_add_on_offer_api.py); the bot asks for it on
the confirmation quote (`add_on: true`), draws exactly the offer it is given and decides nothing:

    [ Confirm ][ Cancel ]
    [ 🎁 Reward ][ ✏️ Edit ]
    [ ➕ {name} qo'shish · {price} ][ ✕ ]
    [ Back ]

➕ posts one unit to the cart (`POST /api/v1/cart/items {product_id, quantity: 1}`), draws the confirmation again
(re-quoted) and toasts `telegram.orders.add_on_added`; ✕ posts the dismissal
(`POST /api/v1/cart/add-on/<product_id>/dismiss`), draws it again and toasts `telegram.orders.add_on_hidden`. A failed
call is answered with the seeded generic copy, never transport English.

The shop is `test_checkout_journey_dispatcher.Shop`; the add-on answers are SCRIPTED per confirmation quote (a recorder,
not a copy of the rule): the backend test owns the rule.
"""

from __future__ import annotations

import logging

import pytest

from tests.telegram_bot.ptb_harness import backend_failure, build_bot_harness
from tests.telegram_bot.test_checkout_journey_dispatcher import (
    BOTTLE_19L,
    PRODUCTS,
    PUMP,
    TRANSLATIONS,
    Shop,
    add_address,
    assert_no_swallowed_crash,
    backend_calls,
    deliberate_retap,
    fill_cart,
    reach_confirmation,
    user_data,
)

# After the bot's modules: the seed script imports the backend, whose `config` must not shadow the bot's.
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS, _category_for  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

QUOTE = "/api/v1/orders/cart/estimate"
CART_ITEMS = "/api/v1/cart/items"
DISMISS = "/api/v1/cart/add-on/{}/dismiss"
HANDLE = 202  # a second accessory the backend may offer once the pump is in the basket

BUTTON = BACKEND_TRANSLATIONS["telegram.orders.add_on_button"]["uz"]
ADDED = BACKEND_TRANSLATIONS["telegram.orders.add_on_added"]["uz"]
HIDDEN = BACKEND_TRANSLATIONS["telegram.orders.add_on_hidden"]["uz"]
GENERIC_ERROR = BACKEND_TRANSLATIONS["telegram.error.generic"]["uz"]
OUT_OF_STOCK = BACKEND_TRANSLATIONS["telegram.products.out_of_stock"]["uz"]

COPY = {
    **TRANSLATIONS,
    ("uz", "telegram.orders.add_on_button"): BUTTON,
    ("uz", "telegram.orders.add_on_added"): ADDED,
    ("uz", "telegram.orders.add_on_hidden"): HIDDEN,
    ("uz", "telegram.error.generic"): GENERIC_ERROR,
    ("uz", "telegram.products.out_of_stock"): OUT_OF_STOCK,
}

# spec 2026-11-18 §6.27, verbatim.
SPEC_ROWS = {
    "telegram.orders.add_on_button": {
        "uz": "➕ {name} qo'shish · {price}",
        "ru": "➕ Добавить {name} · {price}",
        "en": "➕ Add {name} · {price}",
    },
    "telegram.orders.add_on_added": {"uz": "✓ Qo'shildi", "ru": "✓ Добавлено", "en": "✓ Added"},
    "telegram.orders.add_on_hidden": {"uz": "Yaxshi 👌", "ru": "Хорошо 👌", "en": "Okay 👌"},
}

# `add_on` exactly as `CartService.add_on_offer` publishes it.
PUMP_OFFER = {"product_id": PUMP, "name": PRODUCTS[PUMP]["name"], "unit_price": 30000.0}
HANDLE_OFFER = {"product_id": HANDLE, "name": "Ko'tarish dastagi", "unit_price": 12500.0}


class AddOnShop(Shop):
    """The shop, with the backend's add-on answer scripted per confirmation quote and the dismissal route."""

    def __init__(self, backend, monkeypatch):
        super().__init__(backend, monkeypatch)
        self.add_on_answers: list = []
        self.dismiss_failure = None
        backend.route("POST", QUOTE, self._quote_with_add_on)
        for product_id in (PUMP, HANDLE):
            backend.route("POST", DISMISS.format(product_id), lambda call, pid=product_id: self._dismiss(pid))

    def _quote_with_add_on(self, call):
        body = self._estimate(call)
        if isinstance(body, dict):
            asked = (call.data or {}).get("add_on") is True
            body["data"]["add_on"] = self.add_on_answers.pop(0) if asked and self.add_on_answers else None
        return body

    def _dismiss(self, product_id):
        if self.dismiss_failure is not None:
            return self.dismiss_failure
        return {"data": {"product_id": product_id}}


@pytest.fixture
async def bot(monkeypatch):
    return await build_bot_harness(monkeypatch, translations=COPY)


@pytest.fixture
def shop(bot, monkeypatch):
    return AddOnShop(bot.backend, monkeypatch)


@pytest.fixture
def user(bot):
    return bot.updates()


def _row(offer):
    """The add-on row as the customer sees it: (label, callback_data) per button."""
    label = BUTTON.format(name=offer["name"], price=f"{offer['unit_price']:,.0f} so'm")
    return [(label, f"addon_add_{offer['product_id']}"), ("✕", f"addon_no_{offer['product_id']}")]


def _buttons(call):
    return [
        (button["text"], button.get("callback_data"))
        for row in call.reply_markup.get("inline_keyboard") or []
        for button in row
    ]


def _rows(call):
    return [
        [(button["text"], button.get("callback_data")) for button in row]
        for row in call.reply_markup.get("inline_keyboard") or []
    ]


def _confirmation_quotes(bot):
    """The bodies of the quotes the confirmation drew from (the picker's quote names no method)."""
    return [call.data for call in backend_calls(bot, "POST", QUOTE) if (call.data or {}).get("payment_method")]


def _toast_for(bot, tap):
    """The one answer the customer saw for this tap (`visible_answers`: Telegram shows only the first)."""
    query_id = tap.callback_query.id
    return [c.params.get("text") for c in bot.telegram.visible_answers if c.params.get("callback_query_id") == query_id]


def _everything_said(bot):
    return bot.telegram.texts() + [call.params.get("text") or "" for call in bot.telegram.of("answerCallbackQuery")]


def _fresh(bot):
    """Forget what the journey to the confirmation said and called, so a tap's own traffic is what is asserted."""
    bot.telegram.reset()
    bot.backend.calls.clear()


async def _at_confirmation_with(bot, shop, user, *answers):
    add_address(bot, 900, "Uy", "Chilonzor 15")
    shop.add_on_answers = list(answers)
    await fill_cart(bot, user, BOTTLE_19L, quantity=3)
    await reach_confirmation(bot, user, 900, payment="cash")
    return bot.telegram.last_shown()


@pytest.mark.parametrize("key", sorted(SPEC_ROWS))
def test_the_add_on_copy_is_seeded_verbatim_under_the_bots_category(key):
    assert {language: BACKEND_TRANSLATIONS[key][language] for language in ("uz", "ru", "en")} == SPEC_ROWS[key]
    assert _category_for(key) == "telegram"


async def test_the_confirmation_asks_for_the_add_on_and_draws_the_row_under_confirm_and_edit(bot, shop, user):
    screen = await _at_confirmation_with(bot, shop, user, PUMP_OFFER)

    assert _confirmation_quotes(bot) == [
        {
            "items": [{"product_id": BOTTLE_19L, "quantity": 3}],
            "delivery_address_id": 900,
            "payment_method": "cash",
            "reward_id": None,
            "add_on": True,
        }
    ]
    # The payment picker's quote never asks for it.
    assert all("add_on" not in (call.data or {}) for call in backend_calls(bot, "POST", QUOTE)[:-1])

    rows = _rows(screen)
    assert (
        rows[-2]
        == _row(PUMP_OFFER)
        == [
            ("➕ Qopqoq nasosi qo'shish · 30,000 so'm", f"addon_add_{PUMP}"),
            ("✕", f"addon_no_{PUMP}"),
        ]
    )
    assert [callback for _label, callback in rows[0]] == ["confirm_order", "cancel_order"]
    assert "edit_order" in [callback for _label, callback in rows[-3]]
    assert [callback for _label, callback in rows[-1]] == ["back_to_payment_900"]
    assert_no_swallowed_crash(bot)


async def test_no_offer_no_row(bot, shop, user):
    screen = await _at_confirmation_with(bot, shop, user)  # the backend answers `add_on: null`

    assert not any(callback.startswith("addon_") for _label, callback in _buttons(screen))
    assert_no_swallowed_crash(bot)


async def test_plus_adds_one_and_cross_dismisses(bot, shop, user, caplog):
    # The pump is offered; after ➕ the backend offers the handle; after ✕ it offers nothing.
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER, HANDLE_OFFER, None)
    _fresh(bot)

    with caplog.at_level(logging.INFO):
        plus = await bot.send(user.tap(f"addon_add_{PUMP}"))

    assert [call.data for call in backend_calls(bot, "POST", CART_ITEMS)] == [{"product_id": PUMP, "quantity": 1}]
    assert shop.cart == {BOTTLE_19L: 3, PUMP: 1}
    # Drawn again from a new quote of the basket as it is now.
    assert _confirmation_quotes(bot)[-1] == {
        "items": [{"product_id": BOTTLE_19L, "quantity": 3}, {"product_id": PUMP, "quantity": 1}],
        "delivery_address_id": 900,
        "payment_method": "cash",
        "reward_id": None,
        "add_on": True,
    }
    redrawn = bot.telegram.last_shown()
    assert _rows(redrawn)[-2] == _row(HANDLE_OFFER)
    assert "Qopqoq nasosi" in redrawn.text
    assert _toast_for(bot, plus) == [ADDED]
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith("add_on_added")] == [
        f"add_on_added product_id={PUMP}"
    ]

    _fresh(bot)
    cross = await deliberate_retap(bot, user.tap(f"addon_no_{HANDLE}"))

    assert [call.data for call in backend_calls(bot, "POST", DISMISS.format(HANDLE))] == [None]
    assert backend_calls(bot, "POST", CART_ITEMS) == []  # ✕ writes nothing to the cart
    redrawn = bot.telegram.last_shown()
    assert not any(callback.startswith("addon_") for _label, callback in _buttons(redrawn))
    assert "confirm_order" in redrawn.callback_data()
    assert _toast_for(bot, cross) == [HIDDEN]
    assert_no_swallowed_crash(bot)


@pytest.mark.parametrize("tap,endpoint", [("addon_add", CART_ITEMS), ("addon_no", DISMISS.format(PUMP))])
async def test_a_failed_call_shows_the_generic_copy_and_keeps_the_screen(bot, shop, user, tap, endpoint):
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER)
    bot.backend.route("POST", endpoint, lambda call: backend_failure("HTTP 502", status_code=502))
    _fresh(bot)

    pressed = await bot.send(user.tap(f"{tap}_{PUMP}"))

    assert _toast_for(bot, pressed) == [GENERIC_ERROR]
    assert bot.telegram.shown == []  # nothing redrawn: the row stays, the customer can tap again
    assert backend_calls(bot, "POST", QUOTE) == []
    assert not any("HTTP" in said or "502" in said for said in _everything_said(bot))
    assert_no_swallowed_crash(bot)


REFUSAL = "Bu qo'shimcha hozircha savatga qo'shilmaydi"


@pytest.mark.parametrize("tap,endpoint", [("addon_add", CART_ITEMS), ("addon_no", DISMISS.format(PUMP))])
async def test_a_business_refusal_redraws_without_the_row_and_says_the_sentence_once(
    bot, shop, user, tap, endpoint, caplog
):
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER, None)
    bot.backend.route("POST", endpoint, lambda call: backend_failure(REFUSAL, status_code=409))
    _fresh(bot)

    with caplog.at_level(logging.WARNING):
        pressed = await bot.send(user.tap(f"{tap}_{PUMP}"))

    operation = {"addon_add": "add_on_add", "addon_no": "add_on_dismiss"}[tap]
    assert [r.getMessage() for r in caplog.records if "the backend call failed" in r.getMessage()] == [
        f"{operation}: the backend call failed (status 409): {REFUSAL}"
    ]
    assert len(_confirmation_quotes(bot)) == 1  # re-quoted
    redrawn = bot.telegram.last_shown()
    assert not any(callback.startswith("addon_add_") for _label, callback in _buttons(redrawn))
    assert "confirm_order" in redrawn.callback_data()
    assert _toast_for(bot, pressed) == [REFUSAL]
    assert GENERIC_ERROR not in _everything_said(bot)
    assert_no_swallowed_crash(bot)


def _sold_out_body(product_id, name):
    """`POST /api/v1/cart/items`' real answer to a sold-out accessory: `CartService._ensure_product_quantity_available`'s
    ValidationError (`ORDER_STOCK_UNAVAILABLE`) through `@handle_api_exception`
    (`ErrorResponse.build_error_response`), the code at the top level. Captured from the backend test client
    (`client.post("/api/v1/cart/items", ...)` on a pump whose one unit is held), only the ids, the name and the
    request stamps made this test's."""
    return {
        "details": {"validation_errors": []},
        "error": "VALIDATION_ERROR",
        "error_code": "ORDER_STOCK_UNAVAILABLE",
        "message": f"Product {product_id} ({name}): Only 0 available (reserved: 1), requested 1",
        "method": "POST",
        "path": CART_ITEMS,
        "request_id": "84e57308-a050-4d4b-aceb-2d68e4d8359a",
        "status_code": 400,
        "timestamp": "2026-12-06T23:21:22.409120+00:00",
        "trace_id": "84e57308-a050-4d4b-aceb-2d68e4d8359a",
    }


async def test_a_sold_out_add_on_redraws_without_the_row_and_says_out_of_stock_once(bot, shop, user, caplog):
    """Final review B-I1: the add-on sold out between the quote and the tap. ➕ gets the cart route's real 400
    `ORDER_STOCK_UNAVAILABLE`: the screen is drawn again (re-quoted, the row gone) and the one answer is the bot's
    sold-out sentence, the one Confirm gives for the same refusal, never the backend's English nor "try again"."""
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER, None)
    body = _sold_out_body(PUMP, PRODUCTS[PUMP]["name"])
    bot.backend.route("POST", CART_ITEMS, lambda call: backend_failure(body["message"], status_code=400, data=body))
    _fresh(bot)

    with caplog.at_level(logging.WARNING):
        pressed = await bot.send(user.tap(f"addon_add_{PUMP}"))

    assert [r.getMessage() for r in caplog.records if "the backend call failed" in r.getMessage()] == [
        f"add_on_add: the backend call failed (status 400): {body['message']}"
    ]
    assert len(_confirmation_quotes(bot)) == 1  # re-quoted
    redrawn = bot.telegram.last_shown()
    assert not any(callback.startswith("addon_add_") for _label, callback in _buttons(redrawn))
    assert "confirm_order" in redrawn.callback_data()
    assert _toast_for(bot, pressed) == [OUT_OF_STOCK]
    query_id = pressed.callback_query.id
    assert [
        c.params.get("text")
        for c in bot.telegram.of("answerCallbackQuery")
        if c.params.get("callback_query_id") == query_id
    ] == [OUT_OF_STOCK]  # answered once
    assert GENERIC_ERROR not in _everything_said(bot)
    assert not any("available" in said for said in _everything_said(bot))
    assert_no_swallowed_crash(bot)


@pytest.mark.parametrize("status", [429, 503])
async def test_a_throttle_or_server_failure_keeps_the_screen_and_the_generic_ack(bot, shop, user, status):
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER)
    bot.backend.route("POST", CART_ITEMS, lambda call: backend_failure("Rate limit exceeded", status_code=status))
    _fresh(bot)

    pressed = await bot.send(user.tap(f"addon_add_{PUMP}"))

    assert _toast_for(bot, pressed) == [GENERIC_ERROR]
    assert bot.telegram.shown == []
    assert backend_calls(bot, "POST", QUOTE) == []
    assert_no_swallowed_crash(bot)


async def test_a_tap_after_the_checkout_is_gone_writes_nothing(bot, shop, user):
    """A restart empties `user_data` while the card stays tappable: ➕ must not put a pump into a cart nobody is
    checking out; the customer is taken where `back_to_order_confirm` takes them (the cart)."""
    await _at_confirmation_with(bot, shop, user, PUMP_OFFER)
    user_data(bot).clear()
    _fresh(bot)

    await bot.send(user.tap(f"addon_add_{PUMP}"))

    assert backend_calls(bot, "POST", CART_ITEMS) == []
    assert "cart_checkout" in bot.telegram.last_shown().callback_data()  # the cart, ready to check out again
    assert_no_swallowed_crash(bot)
