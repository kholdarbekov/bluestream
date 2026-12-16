"""Bank Transfer in the payment menus follows the delivery address (spec 2026-12-07 §3-§4): offered at an address its
contract is bound to, never at a personal one; before the address step, never offered (D18). Every menu the clients read, through its own
route: the customer's (bots, website), the operator's, the sales agent's outlet menu. The admin create accepts exactly what the admin menu offers at that address (I2).
"""

from unittest.mock import patch

import pytest

from business_app import db as _db
from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from shared.payment_methods import CUSTOMER_SELECTABLE_METHODS, ORDER_PAYMENT_METHODS
from tests.integration.contract_pricing_factory import QUANTITY, customer_headers, make_contract, make_workplace
from tests.integration.sales_route_builders import WORKPLACE_PAYLOAD, approved_outlet, fund_business_account

pytestmark = pytest.mark.integration

CUSTOMER_MENU = "/api/v1/payments/methods"
OPERATOR_MENU = "/api/v1/staff/operator/users/{}/payment-methods"
ADMIN_MENU = "/api/v1/admin/users/{}/payment-methods"
ADMIN_CREATE = "/api/v1/admin/orders"
PAYMENT_LINK = "business_app.services.payment_service.PaymentService.create_payment_link"
SALES_MENU = "/api/v1/staff/sales/outlets/{}/payment-methods"
BANK_TRANSFER = "business_account"


@pytest.fixture
def world(db, sample_product):
    """A workplace whose contract is bound to its office; its home is personal."""
    user, office = make_workplace(db)
    make_contract(db, user, sample_product)
    home = UserAddress(user_id=user.id, title="Home", full_address="Home 1", street_address="Home 1",
                       city="Tashkent", latitude=41.32, longitude=69.25)
    db.session.add(home)
    db.session.commit()
    return user, office, home


def _codes(response, key="available_methods"):
    assert response.status_code == 200, response.get_data(as_text=True)
    return [method["method"] for method in response.get_json()["data"][key]]


def _customer_menu(app, user, address=None):
    query = f"?context=order&delivery_address_id={address.id}" if address is not None else "?context=order"
    return _codes(app.test_client().get(f"{CUSTOMER_MENU}{query}", headers=customer_headers(app, user)))


def _operator_menu(app, headers, user, address):
    url = f"{OPERATOR_MENU.format(user.id)}?delivery_address_id={address.id}"
    return _codes(app.test_client().get(url, headers=headers))


def test_menu_at_office_offers_bank_transfer(app, world, operator_auth_headers, admin_claim_headers):
    user, office, _home = world
    admin = app.test_client().get(f"{ADMIN_MENU.format(user.id)}?delivery_address_id={office.id}",
                                  headers=admin_claim_headers)
    assert BANK_TRANSFER in _customer_menu(app, user, office)
    assert BANK_TRANSFER in _operator_menu(app, operator_auth_headers, user, office)
    assert BANK_TRANSFER in _codes(admin)          # the admin modal, which asks with the address (Task 1)


def test_no_menu_offers_bank_transfer_before_an_address_is_chosen(app, world, operator_auth_headers, admin_claim_headers):
    """D18: the office is bound, yet no address was asked for, so nothing may offer Bank Transfer."""
    user, _office, _home = world
    http = app.test_client()
    operator = http.get(OPERATOR_MENU.format(user.id), headers=operator_auth_headers)
    admin = http.get(ADMIN_MENU.format(user.id), headers=admin_claim_headers)

    assert BANK_TRANSFER not in _customer_menu(app, user)
    assert BANK_TRANSFER not in _codes(http.get(f"{CUSTOMER_MENU}?context=subscription",
                                                headers=customer_headers(app, user)))
    assert BANK_TRANSFER not in _codes(operator)
    assert operator.get_json()["data"]["has_business_account"] is False
    assert BANK_TRANSFER not in _codes(admin)
    assert admin.get_json()["data"]["has_business_account"] is False


def test_menu_at_home_hides_bank_transfer(app, world, operator_auth_headers):
    user, _office, home = world

    assert BANK_TRANSFER not in _customer_menu(app, user, home)
    assert BANK_TRANSFER not in _operator_menu(app, operator_auth_headers, user, home)


def test_sales_outlet_menu_follows_outlet_address(
    client, db, sales_agent_auth_headers, operator_auth_headers, sample_product
):
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers, WORKPLACE_PAYLOAD)
    contract = fund_business_account(db, outlet["user_id"], sample_product)

    def menu():
        return _codes(client.get(SALES_MENU.format(outlet["id"]), headers=sales_agent_auth_headers), key="methods")

    assert BANK_TRANSFER in menu()

    # The admin moves the contract to another address of the account: the outlet's is personal now.
    other = UserAddress(user_id=outlet["user_id"], title="Head office", full_address="HQ 1", street_address="HQ 1",
                        city="Tashkent", latitude=41.33, longitude=69.27)
    _db.session.add(other)
    _db.session.commit()
    CorporateContractService().set_contract_addresses(contract.id, [other.id])
    _db.session.commit()

    assert BANK_TRANSFER not in menu()


@pytest.mark.parametrize("method", sorted(m.value for m in ORDER_PAYMENT_METHODS))
@pytest.mark.parametrize("where", ["office", "home"])
def test_admin_create_accepts_exactly_what_the_admin_menu_offers_at_each_address(
    app, world, sample_product, admin_claim_headers, where, method
):
    user, office, home = world
    address = office if where == "office" else home
    client = app.test_client()
    offered = _codes(client.get(   # the query the admin modal sends: the chosen address and the basket
        f"{ADMIN_MENU.format(user.id)}?delivery_address_id={address.id}&items={sample_product.id}:{QUANTITY}",
        headers=admin_claim_headers,
    ))
    with patch(PAYMENT_LINK, return_value={"payment_url": "https://pay.test/x"}):
        created = client.post(ADMIN_CREATE, json={
            "user_id": user.id, "delivery_address_id": address.id, "payment_method": method,
            "items": [{"product_id": sample_product.id, "quantity": QUANTITY}],
        }, headers=admin_claim_headers)

    assert (method in offered) == (created.status_code == 201), created.get_data(as_text=True)
    if method not in offered:
        assert created.status_code == 400
    assert (BANK_TRANSFER in offered) == (where == "office")
    if where == "home" and method == BANK_TRANSFER:
        assert created.get_json()["data"]["error_code"] == "BUSINESS_ACCOUNT_ADDRESS_NOT_COVERED"


def test_admin_menu_static_rows_are_the_customer_selectable_methods_minus_bank_transfer(
    app, world, sample_product, admin_claim_headers
):
    """Guard: the hand-written cash/click rows cannot drift from the SSOT."""
    user, _office, home = world
    offered = _codes(app.test_client().get(
        f"{ADMIN_MENU.format(user.id)}?delivery_address_id={home.id}&items={sample_product.id}:{QUANTITY}",
        headers=admin_claim_headers,
    ))

    assert offered == ["cash", "click"]
    assert set(offered) == {m.value for m in CUSTOMER_SELECTABLE_METHODS} - {BANK_TRANSFER}
