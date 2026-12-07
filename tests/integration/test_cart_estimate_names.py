"""O21d (owner-decisions batch 2026-12-04, spec §4.18 d): the estimate's lines and its add-on read the product's name
in the customer's language, through the one rule `Product.localized_name`.

Driven through `POST /api/v1/orders/cart/estimate` with the body the bot's confirmation screen sends (cash, `add_on:
true`), by a customer whose saved language is ru or uz. The product's own column holds a third name, so the answer can
only be right for one reason.
"""

from decimal import Decimal

import pytest

from tests.integration._van_stock_helpers import make_accessory, receipt
from tests.integration.price_courtesy_builders import person

pytestmark = pytest.mark.integration

QUOTE = "/api/v1/orders/cart/estimate"

WATER_NAMES = {"uz": "Toza suv 19 litr", "ru": "Чистая вода 19 литров"}
PUMP_NAMES = {"uz": "Qo'l nasosi", "ru": "Ручная помпа"}


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def water(db, sample_product):
    """The 19 L, named "Pure Water 19L" in its column, with uz and ru names: it leaves a returnable bottle behind, so
    the add-on is offered beside it."""
    sample_product.base_price = Decimal("20000.00")
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = Decimal("1")
    db.session.commit()
    for language, name in WATER_NAMES.items():
        sample_product.set_translated("name", name, language)
    db.session.commit()
    return sample_product


@pytest.fixture
def pump(client, db, manager_claim_headers):
    """A suggest-at-checkout pump in stock, named "Hand pump" in its column, with uz and ru names."""
    product = make_accessory(db, name="Hand pump", price=60000, suggest=True)
    for language, name in PUMP_NAMES.items():
        product.set_translated("name", name, language)
    db.session.commit()
    assert receipt(client, manager_claim_headers, product.id, 5).status_code == 201
    return product


def _customer(app, db, phone, language):
    customer = person(app, db, phone)
    customer.user.preferred_language = language
    db.session.commit()
    return customer


def _confirm_quote(client, customer, water):
    """The bot's confirmation-screen quote: the basket, cash, no reward, and `add_on: true`."""
    response = client.post(
        QUOTE,
        json={
            "items": [{"product_id": water.id, "quantity": 2}],
            "delivery_address_id": customer.address.id,
            "payment_method": "cash",
            "reward_id": None,
            "add_on": True,
        },
        headers=customer.headers,
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


@pytest.mark.parametrize("language,phone", [("ru", "+998935553311"), ("uz", "+998935553312")])
def test_the_customer_reads_the_product_names_of_their_language_in_the_estimate_and_the_add_on(
    client, app, db, water, pump, language, phone
):
    customer = _customer(app, db, phone, language)

    estimate = _confirm_quote(client, customer, water)

    assert [line["product_name"] for line in estimate["items"]] == [WATER_NAMES[language]]
    assert estimate["add_on"] == {"product_id": pump.id, "name": PUMP_NAMES[language], "unit_price": 60000.0}
