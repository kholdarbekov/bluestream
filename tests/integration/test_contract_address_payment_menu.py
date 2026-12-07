"""Bank Transfer in the payment menus follows the delivery address (spec 2026-12-07 §3-§4): offered at an address its
contract is bound to, never at a personal one; before the address step, offered when some address of the account is
bound. Every menu the clients read, through its own route: the customer's (bots, website), the operator's, the sales
agent's outlet menu.
"""

import pytest

from business_app import db as _db
from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from tests.integration.contract_pricing_factory import customer_headers, make_contract, make_workplace
from tests.integration.sales_route_builders import WORKPLACE_PAYLOAD, approved_outlet, fund_business_account

pytestmark = pytest.mark.integration

CUSTOMER_MENU = "/api/v1/payments/methods"
OPERATOR_MENU = "/api/v1/staff/operator/users/{}/payment-methods"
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


def test_menu_at_office_offers_bank_transfer(app, world, operator_auth_headers):
    user, office, _home = world

    assert BANK_TRANSFER in _customer_menu(app, user, office)
    assert BANK_TRANSFER in _operator_menu(app, operator_auth_headers, user, office)


def test_menu_at_home_hides_bank_transfer(app, world, operator_auth_headers):
    user, _office, home = world

    assert BANK_TRANSFER not in _customer_menu(app, user, home)
    assert BANK_TRANSFER not in _operator_menu(app, operator_auth_headers, user, home)


def test_menu_without_address_offers_bank_transfer_only_when_some_address_is_bound(app, db, sample_product):
    bound, _ = make_workplace(db)
    make_contract(db, bound, sample_product)
    unbound, _ = make_workplace(db)
    make_contract(db, unbound, sample_product, bind=False)

    assert BANK_TRANSFER in _customer_menu(app, bound)
    assert BANK_TRANSFER not in _customer_menu(app, unbound)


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
