"""Placement under the address rule (spec 2026-12-07 §3-§4): a contract prices and settles only deliveries to the
addresses it is bound to, and the order records the contract it was placed under.

Prod user 499 (2026-11): one workplace customer, a contract for the office (bank transfer) and a home address paid
personally. Every order to the home was priced and charged as if the contract covered it.

Driven through the routes the clients call: POST /api/v1/orders/ (bot / web), POST /api/v1/staff/operator/orders (the
operator bot), GET /api/v1/products/<id> (the product card), GET /api/v1/admin/products (the admin order form's picker).
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.order import Order
from business_app.models.user import UserAddress
from tests.integration.contract_pricing_factory import (
    BANK,
    CASH,
    CATALOGUE,
    QUANTITY,
    admin_headers,
    customer_headers,
    make_contract,
    make_workplace,
)
from tests.integration.tier_discount_factory import post_order

pytestmark = pytest.mark.integration


@pytest.fixture
def world(db, sample_product):
    """A workplace whose contract is bound to its office; its home, added later, is personal."""
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    home = UserAddress(
        user_id=user.id,
        title="Home",
        full_address="Home 1",
        street_address="Home 1",
        city="Tashkent",
        latitude=41.32,
        longitude=69.25,
    )
    db.session.add(home)
    db.session.commit()
    return user, office, home, contract


def _order(response):
    assert response.status_code == 201, response.get_data(as_text=True)
    _db.session.expire_all()
    return Order.query.get(response.get_json()["data"]["order"]["id"])


def _place(app, user, address, product, method):
    return post_order(
        app, customer_headers(app, user), product_id=product.id, address_id=address.id,
        payment_method=method, quantity=QUANTITY,
    )


def test_office_order_gets_contract_price_and_records_contract(app, world, sample_product):
    user, office, _home, contract = world

    order = _order(_place(app, user, office, sample_product, "business_account"))

    assert order.contract_id == contract.id
    assert Decimal(str(order.order_items[0].unit_price)) == BANK
    assert order.order_items[0].contract_id == contract.id


def test_home_order_gets_catalogue_price_and_no_contract(app, world, sample_product):
    user, _office, home, _contract = world

    order = _order(_place(app, user, home, sample_product, "cash"))

    assert order.contract_id is None
    assert Decimal(str(order.order_items[0].unit_price)) == CATALOGUE
    assert order.order_items[0].contract_id is None


def test_cash_order_at_the_office_records_the_contract(app, world, sample_product):
    """The contract prices the office on every rail (its cash price), so the order records it whatever the method."""
    user, office, _home, contract = world

    order = _order(_place(app, user, office, sample_product, "cash"))

    assert order.contract_id == contract.id
    assert Decimal(str(order.order_items[0].unit_price)) == CASH


def test_bank_transfer_to_home_refused_with_address_not_covered(app, world, sample_product):
    user, _office, home, _contract = world

    response = _place(app, user, home, sample_product, "business_account")

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["error_code"] == "BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED"
    assert Order.query.filter_by(user_id=user.id).count() == 0


def _phone_order(app, operator_auth_headers, user, address, product, method):
    return app.test_client().post(
        "/api/v1/staff/operator/orders",
        json={
            "client_id": user.id,
            "items": [{"product_id": product.id, "quantity": QUANTITY}],
            "delivery_address_id": address.id,
            "payment_method": method,
        },
        headers=operator_auth_headers,
    )


def test_staff_phone_order_to_home_has_no_contract(app, world, sample_product, operator_auth_headers):
    user, office, home, contract = world

    home_response = _phone_order(app, operator_auth_headers, user, home, sample_product, "cash")
    office_response = _phone_order(app, operator_auth_headers, user, office, sample_product, "cash")

    assert home_response.status_code == 201, home_response.get_data(as_text=True)
    assert office_response.status_code == 201, office_response.get_data(as_text=True)
    _db.session.expire_all()
    at_home = Order.query.get(home_response.get_json()["data"]["id"])
    at_office = Order.query.get(office_response.get_json()["data"]["id"])
    assert (at_home.contract_id, Decimal(str(at_home.order_items[0].unit_price))) == (None, CATALOGUE)
    assert (at_office.contract_id, Decimal(str(at_office.order_items[0].unit_price))) == (contract.id, CASH)


def test_staff_phone_order_bank_transfer_to_home_refused(app, world, sample_product, operator_auth_headers):
    user, _office, home, _contract = world

    response = _phone_order(app, operator_auth_headers, user, home, sample_product, "business_account")

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error_code"] == "BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED"


def _card_hint(app, user, product):
    response = app.test_client().get(f"/api/v1/products/{product.id}", headers=customer_headers(app, user))
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]["product"]["pricing"]["contract_price_at_checkout"]


def test_catalogue_hint_only_when_some_address_bound(app, db, sample_product):
    """Before an address is chosen the card hints that a contract price waits at checkout: only if one of the
    customer's addresses is bound to a contract pricing the product."""
    bound_user, _ = make_workplace(db)
    make_contract(db, bound_user, sample_product)
    unbound_user, _ = make_workplace(db)
    make_contract(db, unbound_user, sample_product, bind=False)

    assert _card_hint(app, bound_user, sample_product) is True
    assert _card_hint(app, unbound_user, sample_product) is False


def _picker_price(app, admin, user, product, **args):
    query = "&".join(f"{key}={value}" for key, value in {"pricing_user_id": user.id, **args}.items())
    response = app.test_client().get(f"/api/v1/admin/products?{query}", headers=admin_headers(app, admin))
    assert response.status_code == 200, response.get_data(as_text=True)
    [row] = [row for row in response.get_json()["data"]["items"] if row["id"] == product.id]
    return Decimal(str(row["effective_unit_price"])), row["pricing_contract_id"]


def test_admin_product_picker_prices_by_address(app, world, sample_product, admin_user):
    user, office, home, contract = world

    at_office = _picker_price(app, admin_user, user, sample_product, delivery_address_id=office.id,
                              payment_method="cash")
    at_home = _picker_price(app, admin_user, user, sample_product, delivery_address_id=home.id,
                            payment_method="cash")

    assert at_office == (CASH, contract.id)
    assert at_home == (CATALOGUE, None)


def test_unbound_contract_applies_nowhere(app, db, sample_product):
    user, office = make_workplace(db)
    make_contract(db, user, sample_product, bind=False)

    order = _order(_place(app, user, office, sample_product, "cash"))
    refused = _place(app, user, office, sample_product, "business_account")

    assert (order.contract_id, Decimal(str(order.order_items[0].unit_price))) == (None, CATALOGUE)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["error_code"] == "BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED"
