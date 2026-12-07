"""O12 (owner-decisions batch 2026-12-04, spec §4.12): a database error on a contract price is never a catalogue price.

`CartService._price_cart_line` (the cart, the estimate, the order) and its display twin `resolve_product_pricing`
(the product card) used to log ANY resolver error away and price the line at the catalogue: a legal-entity customer
was shown, and could be charged, the catalogue price while their contract price was unreadable. Only the resolver's
refusal (`ValidationError`, `ambiguous_contract_pricing`: two active contracts cover one product) is an expected
answer; it behaves as it did before. Any other error reaches the route's 500 handler, and the session is usable on the
next request.

Driven through the routes the clients call: `GET /api/v1/cart/` (the website's cart, `cart.js`) and
`GET /api/v1/products/<id>` (the product card) with the customer's own JWT.
"""

from decimal import Decimal

import pytest
from sqlalchemy import text

from business_app.models.corporate import CorporateContract
from business_app.services.corporate_contract_service import CorporateContractService
from tests.integration.contract_pricing_factory import CATALOGUE, customer_headers, make_contract, make_workplace

pytestmark = pytest.mark.integration

CART = "/api/v1/cart/"
CART_ITEMS = "/api/v1/cart/items"
PRODUCT = "/api/v1/products/{}"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def workplace(app, db):
    from types import SimpleNamespace

    user, address = make_workplace(db)
    return SimpleNamespace(user=user, address=address, headers=customer_headers(app, user))


@pytest.fixture
def water_in_cart(client, db, workplace, sample_product):
    """The workplace's cart holds 2 of the water, put there with the website's add-to-cart call; one active contract
    covers the water (cash 13 500, bank transfer 12 000, catalogue 15 000)."""
    response = client.post(CART_ITEMS, json={"product_id": sample_product.id, "quantity": 2}, headers=workplace.headers)
    assert response.status_code == 200, response.get_json()
    make_contract(db, workplace.user, sample_product)
    return sample_product


@pytest.fixture
def unreadable_contract_prices(db, monkeypatch):
    """The resolver hits a real database error: the statement it runs fails in the driver (`OperationalError`)."""

    def failing(self, **kwargs):
        db.session.execute(text("SELECT unit_price FROM no_such_contract_price_table"))

    monkeypatch.setattr(CorporateContractService, "resolve_pricing_for_user_products", failing)
    return monkeypatch


def _make_ambiguous(db, workplace, product):
    """A second active contract covering the same water: the resolver refuses (`ambiguous_contract_pricing`). Returns
    the contract numbers of the customer's two contracts."""
    make_contract(db, workplace.user, product, cash=Decimal("14000.00"))
    return sorted(contract.contract_number for contract in CorporateContract.query.filter_by(user_id=workplace.user.id))


# --- GET /api/v1/cart/ -----------------------------------------------------------------------------------------------


def test_a_database_error_on_the_contract_price_is_never_a_catalogue_price(
    client, db, workplace, water_in_cart, unreadable_contract_prices
):
    rollbacks = []
    real_rollback = db.session.rollback
    unreadable_contract_prices.setattr(db.session, "rollback", lambda: rollbacks.append(1) or real_rollback())

    response = client.get(CART, headers=workplace.headers)

    assert response.status_code == 500, response.get_json()
    body = response.get_json()
    assert (body["error"], body["message"], body["path"]) == (
        "INTERNAL_ERROR",
        "An unexpected error occurred",
        "/api/v1/cart/",
    )
    assert "data" not in body
    assert rollbacks, "handle_api_exception rolls the failed request back"

    # The failed request left nothing half-done: with the resolver readable again, the same cart answers at once.
    unreadable_contract_prices.undo()
    again = client.get(CART, headers=workplace.headers)
    assert again.status_code == 200, again.get_json()
    cart = again.get_json()["data"]["cart"]
    assert cart["contract_price_at_checkout"] is True
    assert [line["unit_price"] for line in cart["cart_items"]] == [float(CATALOGUE)]


def test_an_ambiguous_contract_still_answers_as_today(client, db, workplace, water_in_cart):
    contract_numbers = _make_ambiguous(db, workplace, water_in_cart)

    response = client.get(CART, headers=workplace.headers)

    # Pinned on the code before O12: the refusal answers 400 through `handle_api_exception`.
    assert response.status_code == 400, response.get_json()
    body = response.get_json()
    assert (body["error"], body["details"], body["path"]) == (
        "VALIDATION_ERROR",
        {"validation_errors": []},
        "/api/v1/cart/",
    )
    prefix = f"Ambiguous contract pricing for product {water_in_cart.id}. Multiple active contracts match: "
    assert body["message"].startswith(prefix), body["message"]
    assert sorted(body["message"][len(prefix):].split(", ")) == contract_numbers


# --- GET /api/v1/products/<id> -------------------------------------------------------------------------------------


def test_a_database_error_on_the_product_card_contract_price_is_a_500(
    client, db, workplace, sample_product, unreadable_contract_prices
):
    make_contract(db, workplace.user, sample_product)

    response = client.get(PRODUCT.format(sample_product.id), headers=workplace.headers)

    assert response.status_code == 500, response.get_json()
    # The route's own 500 (`api/products.py` `internal_error_response`; the copy row is not seeded here, so the key):
    # the whole body, so no `data` and no catalogue `pricing` can leak beside it.
    assert response.get_json() == {"success": False, "message": "error.server_error"}

    unreadable_contract_prices.undo()
    again = client.get(PRODUCT.format(sample_product.id), headers=workplace.headers)
    assert again.status_code == 200, again.get_json()
    assert again.get_json()["data"]["product"]["pricing"]["contract_price_at_checkout"] is True


def test_an_ambiguous_contract_on_the_product_card_shows_the_catalogue_price(
    client, db, workplace, sample_product
):
    make_contract(db, workplace.user, sample_product)
    _make_ambiguous(db, workplace, sample_product)

    response = client.get(PRODUCT.format(sample_product.id), headers=workplace.headers)

    assert response.status_code == 200, response.get_json()
    pricing = response.get_json()["data"]["product"]["pricing"]
    assert pricing["current_price"] == float(CATALOGUE)
    assert pricing["contract_price_at_checkout"] is False
