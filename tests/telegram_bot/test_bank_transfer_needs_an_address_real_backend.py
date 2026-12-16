"""D18 (spec 2026-12-15): Bank Transfer is never offered before an address is chosen, on the customer bot too.

The customer bot runs through the real dispatcher against the real Flask backend; only Telegram, the bot's own SQL
and its token Redis are faked. The payment screens show the menu the backend published, never a copy of the rule.
"""

from typing import Optional

import pytest

import bot as bot_module  # noqa: F401  (resolves the bot's own modules first)

# Bare bot-module names: already in sys.modules after `import bot`.
from i18n import i18n
from nudge_copy import reason_reply_key
from payment_methods import build_payment_method_buttons

from business_app.models.user import UserAddress
from tests.telegram_bot.test_price_change_real_backend import _connected, _customer_bot_on_the_real_backend
from tests.integration.contract_pricing_factory import customer_headers, make_contract, make_workplace

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

QUANTITY = 3


@pytest.fixture
def office_world(db, sample_product):
    """A connected workplace whose contract is bound to its only address, the office (the default address, D26)."""
    user, office = make_workplace(db)
    make_contract(db, user, sample_product)
    _connected(db, user)
    return user, office


async def _fill_cart(bot, tapper, product_id: int, quantity: int) -> None:
    """Product -> quantity -> add to cart."""
    for callback_data in (f"product_{product_id}", f"qty_set_{product_id}_{quantity}", f"buy_{product_id}_{quantity}"):
        await bot.send(tapper.tap(callback_data))


def _menu_reply(app, user, product_id: int, quantity: int, address_id: Optional[int] = None) -> str:
    """The "payment" reason reply drawn from the real backend's menu for this basket."""
    query = f"?context=order&items={product_id}:{quantity}"
    if address_id is not None:
        query += f"&delivery_address_id={address_id}"
    response = app.test_client().get(f"/api/v1/payments/methods{query}", headers=customer_headers(app, user))
    assert response.status_code == 200, response.get_data(as_text=True)
    methods = response.get_json()["data"]["available_methods"]
    names = ", ".join(button["name"] for button in build_payment_method_buttons(methods, "en"))
    return i18n.get(reason_reply_key("payment"), "en", methods=names)


async def test_the_payment_reason_with_no_address_chosen_and_no_default_names_no_bank_transfer(
    app, db, office_world, sample_product, monkeypatch
):
    user, office = office_world
    office.is_default = False          # D26 falls through to "none": no chosen address, no default address
    db.session.commit()
    bot, _backend, _tokens = await _customer_bot_on_the_real_backend(app, monkeypatch, user)
    tapper = bot.updates()
    await _fill_cart(bot, tapper, sample_product.id, QUANTITY)

    await bot.send(tapper.tap("nudge_why_7_payment"))

    reply = _menu_reply(app, user, sample_product.id, QUANTITY)
    assert reply in bot.telegram.texts()
    assert i18n.get("telegram.payment_business_account", "en") not in reply


async def test_checkout_at_an_address_the_backend_refuses_falls_back_to_a_menu_without_bank_transfer(
    app, db, office_world, user_address, sample_product, monkeypatch
):
    """The retry without an address stays (spec §6.12); the backend rule makes it safe. `user_address` is another
    customer's, so the address-scoped ask is a 400 and the bot asks again with none."""
    user, _office = office_world
    bot, backend, _tokens = await _customer_bot_on_the_real_backend(app, monkeypatch, user)
    tapper = bot.updates()
    await _fill_cart(bot, tapper, sample_product.id, QUANTITY)
    for data in ("cart_view", "cart_checkout", f"address_{user_address.id}"):
        await bot.send(tapper.tap(data))

    picker = bot.telegram.last_shown().callback_data()
    assert [s[2] for s in backend.seen if s[:2] == ("GET", "/api/v1/payments/methods")] == [400, 200]
    assert "payment_cash" in picker
    assert "payment_business_account" not in picker


@pytest.mark.parametrize("where, offered", [("office", True), ("home", False)])
async def test_the_payment_reason_after_an_address_was_chosen_follows_that_address(
    app, db, office_world, sample_product, monkeypatch, where, offered
):
    user, office = office_world
    home = UserAddress(user_id=user.id, title="Home", full_address="Home 1", street_address="Home 1",
                       city="Tashkent", latitude=41.32, longitude=69.25)   # added after the binding: personal
    db.session.add(home)
    db.session.commit()
    chosen = office if where == "office" else home
    bot, _backend, _tokens = await _customer_bot_on_the_real_backend(app, monkeypatch, user)
    tapper = bot.updates()
    await _fill_cart(bot, tapper, sample_product.id, QUANTITY)
    for data in ("cart_view", "cart_checkout", f"address_{chosen.id}"):
        await bot.send(tapper.tap(data))

    await bot.send(tapper.tap("nudge_why_7_payment"))

    reply = _menu_reply(app, user, sample_product.id, QUANTITY, chosen.id)
    assert reply in bot.telegram.texts()
    assert (i18n.get("telegram.payment_business_account", "en") in reply) is offered


async def test_the_payment_reason_with_no_address_chosen_asks_at_the_default_address(
    app, db, office_world, sample_product, monkeypatch
):
    """D26: nothing chosen at checkout, so the reply is the menu at the default address, the bound office."""
    user, office = office_world
    assert office.is_default is True
    bot, _backend, _tokens = await _customer_bot_on_the_real_backend(app, monkeypatch, user)
    tapper = bot.updates()
    await _fill_cart(bot, tapper, sample_product.id, QUANTITY)

    await bot.send(tapper.tap("nudge_why_7_payment"))

    reply = _menu_reply(app, user, sample_product.id, QUANTITY, office.id)
    assert reply in bot.telegram.texts()
    assert i18n.get("telegram.payment_business_account", "en") in reply
