"""A customer's subscription address change across company contracts (spec 2026-12-07 §5).

A Bank Transfer subscription cannot move to an address its contract does not cover (the new address's payment menu
does not offer Bank Transfer, so the save is refused by the menu rule). A cash subscription moves; its open order
moves with it at the price for the new address, and the preview names that new total before the save, from the same
quote the move writes.

Driven through the endpoints the website calls (the guards module's `_Web`: cookie JWT and `X-CSRF-TOKEN`).
"""

from datetime import timedelta
from decimal import Decimal

import pytest

from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.tasks.subscription_tasks import process_daily_subscription_billing
from shared.enums import EntitySubtype, UserType
from tests.integration.contract_pricing_factory import CASH, CATALOGUE, make_contract
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  (fixture)
from tests.integration.test_subscription_action_guards import (  # noqa: F401  (fixtures)
    BASE,
    _create,
    _external_io,
    _orders,
    _row,
    _state,
    clock,
    copy,
    monday,
    web,
)
from tests.integration.test_subscription_address_change import _long, _preview, _save
from tests.unit.test_outlet_dedupe import PIN

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _fanout(address_fanout):
    return address_fanout


@pytest.fixture
def office(db, sample_user, sample_product):
    """The customer is a workplace; its contract covers its Office, never its home (`user_address`)."""
    sample_user.user_type = UserType.ENTITY
    sample_user.entity_subtype = EntitySubtype.WORKPLACE
    sample_user.company_name = "Acme"
    address = UserAddress(user_id=sample_user.id, title="Office", full_address="2 Work St, Tashkent",
                          city="Tashkent", latitude=PIN[0], longitude=PIN[1])
    db.session.add(address)
    db.session.commit()
    contract, _ = make_contract(db, sample_user, sample_product, bind=False)
    CorporateContractService().set_contract_addresses(contract.id, [address.id])
    db.session.commit()
    return address


def _subscribe(web, db, clock, monday, address, product, method):
    sub_id = _create(web, address.id, [{"product_id": product.id, "quantity": 2}], payment_method=method)
    clock.at(monday + timedelta(days=2))
    process_daily_subscription_billing()
    return sub_id


def test_bank_transfer_subscription_cannot_move_home(db, web, clock, monday, office, user_address, sample_product):
    sub_id = _subscribe(web, db, clock, monday, office, sample_product, "business_account")
    [order] = _orders(db, sub_id)

    preview = _preview(web, sub_id, delivery_address_id=user_address.id)
    state = preview["expected_state"]
    asked = _save(web, sub_id, delivery_address_id=user_address.id, expected_state=state)
    insisted = _save(web, sub_id, delivery_address_id=user_address.id, payment_method="business_account",
                     expected_state=state)

    # The home's menu has no Bank Transfer: the save asks for another method, and naming Bank Transfer is refused.
    assert preview["address_change"]["payment_method_offered"] is False
    assert "business_account" not in [m["method"] for m in preview["address_change"]["payment_methods"]]
    assert asked.status_code == 400, asked.get_json()
    assert asked.get_json()["data"]["error_code"] == "SUBSCRIPTION_PAYMENT_METHOD_REQUIRED"
    assert insisted.status_code == 400, insisted.get_json()
    assert insisted.get_json()["data"]["error_code"] == "SUBSCRIPTION_PAYMENT_METHOD_NOT_OFFERED"
    assert _row(db, sub_id).delivery_address_id == office.id
    assert _orders(db, sub_id)[0].delivery_address_id == order.delivery_address_id == office.id


def test_cash_subscription_move_to_the_office_reprices_its_order_and_the_preview_names_it(
    db, web, clock, monday, office, user_address, sample_product
):
    sub_id = _subscribe(web, db, clock, monday, user_address, sample_product, "cash")
    [order] = _orders(db, sub_id)
    assert Decimal(str(order.order_items[0].unit_price)) == CATALOGUE

    preview = _preview(web, sub_id, delivery_address_id=office.id)
    [move] = preview["address_change"]["moves"]
    saved = _save(web, sub_id, delivery_address_id=office.id, expected_state=preview["expected_state"])

    assert saved.status_code == 200, saved.get_json()
    [order] = _orders(db, sub_id)
    assert (order.delivery_address_id, Decimal(str(order.order_items[0].unit_price))) == (office.id, CASH)
    # The preview named exactly the total the move wrote.
    assert Decimal(str(move["new_total"])) == Decimal(str(order.total_amount))
    assert Decimal(str(order.payment.amount)) == Decimal(str(order.total_amount))
    thursday = _long(monday + timedelta(days=3))
    assert any(line.startswith(f"Your delivery on {thursday} moves there too, at the price for that address")
               for line in preview["consequences"]), preview["consequences"]
