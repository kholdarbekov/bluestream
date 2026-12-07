"""Moving an order to another address re-decides its contract (spec 2026-12-07 §5).

Prod order 2310 (2026-11): a Bank Transfer order booked at the office, moved to the customer's home, still consumed
the contract's prepaid units at delivery. A move now asks the contract of the new address: the same contract changes
nothing; a Bank Transfer order leaving its contract becomes cash at the price of the new address; a Bank Transfer order
cannot move onto another contract; any other order is re-priced for its method under the new address's contract.

Driven through the admin UI's routes: GET /api/v1/admin/orders/<id>/address-options (the Change address window) and
PATCH /api/v1/admin/orders/<id>/delivery-address (its Save).
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.corporate import CorporatePrepaymentEventType, CorporatePrepaymentLedger
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.order_service import OrderService
from shared.enums import OrderStatus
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


def _reload(order_id):
    _db.session.expire_all()
    return Order.query.get(order_id)


def _address(user, title, latitude):
    address = UserAddress(user_id=user.id, title=title, full_address=f"{title} 1", street_address=f"{title} 1",
                          city="Tashkent", latitude=latitude, longitude=69.25)
    _db.session.add(address)
    _db.session.commit()
    return address


def _place(app, user, address, product, method):
    resp = post_order(
        app, customer_headers(app, user), product_id=product.id, address_id=address.id,
        payment_method=method, quantity=QUANTITY,
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return _reload(resp.get_json()["data"]["order"]["id"])


def _option(app, admin, order, address):
    resp = app.test_client().get(f"/api/v1/admin/orders/{order.id}/address-options", headers=admin_headers(app, admin))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    [option] = [o for o in resp.get_json()["data"]["options"] if o["id"] == address.id]
    return option


def _move(app, admin, order, address):
    return app.test_client().patch(
        f"/api/v1/admin/orders/{order.id}/delivery-address",
        json={"address_id": address.id, "note": "customer asked"},
        headers=admin_headers(app, admin),
    )


def _deliver(order_id, admin, driver):
    order = _reload(order_id)
    if order.status == OrderStatus.PENDING:
        OrderService().update_order_status(order_id, OrderStatus.CONFIRMED, updated_by=admin.id)
        order = _reload(order_id)
    if order.delivery is not None:
        order.delivery.delivery_person_id = driver.id
        _db.session.commit()
    OrderService().update_order_status(order_id, OrderStatus.DELIVERED, updated_by=admin.id)
    _db.session.expire_all()


@pytest.fixture
def world(db, sample_product):
    """A workplace whose contract is bound to its office; its home is personal."""
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    return user, office, _address(user, "Home", 41.32), contract


def test_bank_transfer_order_moved_home_becomes_cash_at_catalogue_price(
    app, world, sample_product, admin_user, delivery_driver
):
    user, office, home, _contract = world
    order = _place(app, user, office, sample_product, "business_account")

    option = _option(app, admin_user, order, home)
    assert option["selectable"] is True
    assert option["contract_effect"]["changes"] is True
    assert option["contract_effect"]["new_payment_method"] == "cash"

    resp = _move(app, admin_user, order, home)
    assert resp.status_code == 200, resp.get_data(as_text=True)

    order = _reload(order.id)
    assert (order.delivery_address_id, order.contract_id, order.payment_method.value) == (home.id, None, "cash")
    assert Decimal(str(order.order_items[0].unit_price)) == CATALOGUE
    assert order.order_items[0].contract_id is None
    assert Decimal(str(order.total_amount)) == Decimal(str(option["contract_effect"]["new_total"]))
    assert Decimal(str(order.payment.amount)) == Decimal(str(order.total_amount))
    assert order.payment.payment_method.value == "cash"

    _deliver(order.id, admin_user, delivery_driver)
    assert CorporatePrepaymentLedger.query.filter_by(
        order_id=order.id, event_type=CorporatePrepaymentEventType.CONSUME
    ).all() == []


def test_cash_order_moved_to_office_gets_contract_cash_price(app, world, sample_product, admin_user):
    user, office, home, contract = world
    order = _place(app, user, home, sample_product, "cash")
    assert Decimal(str(order.order_items[0].unit_price)) == CATALOGUE

    option = _option(app, admin_user, order, office)
    assert option["contract_effect"]["changes"] is True
    assert option["contract_effect"]["new_payment_method"] == "cash"

    resp = _move(app, admin_user, order, office)
    assert resp.status_code == 200, resp.get_data(as_text=True)

    order = _reload(order.id)
    assert (order.contract_id, order.payment_method.value) == (contract.id, "cash")
    assert Decimal(str(order.order_items[0].unit_price)) == CASH
    # The window published exactly what the write applied.
    assert Decimal(str(order.total_amount)) == Decimal(str(option["contract_effect"]["new_total"]))
    assert Decimal(str(order.payment.amount)) == Decimal(str(order.total_amount))
    assert Decimal(str(order.payment.outstanding_amount)) == Decimal(str(order.total_amount))


def test_cash_order_moved_home_from_the_office_returns_to_catalogue(app, world, sample_product, admin_user):
    user, office, home, _contract = world
    order = _place(app, user, office, sample_product, "cash")
    assert Decimal(str(order.order_items[0].unit_price)) == CASH

    resp = _move(app, admin_user, order, home)
    assert resp.status_code == 200, resp.get_data(as_text=True)

    order = _reload(order.id)
    assert (order.contract_id, Decimal(str(order.order_items[0].unit_price))) == (None, CATALOGUE)
    assert Decimal(str(order.payment.amount)) == Decimal(str(order.total_amount))


def test_move_between_two_contracts_refused_for_bank_transfer(app, db, sample_product, admin_user):
    user, office = make_workplace(db)
    first, _ = make_contract(db, user, sample_product)
    branch = _address(user, "Branch", 41.33)
    second, _ = make_contract(db, user, sample_product, bind=False)
    CorporateContractService().set_contract_addresses(second.id, [branch.id])
    _db.session.commit()
    order = _place(app, user, office, sample_product, "business_account")

    option = _option(app, admin_user, order, branch)
    resp = _move(app, admin_user, order, branch)

    assert (option["selectable"], option["disabled_reason"]) == (False, "ADDRESS_OTHER_CONTRACT")
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["error_code"] == "ADDRESS_OTHER_CONTRACT"
    order = _reload(order.id)
    assert (order.delivery_address_id, order.contract_id) == (office.id, first.id)


def test_move_within_same_contract_changes_nothing_but_address(app, world, sample_product, admin_user):
    user, office, _home, contract = world
    annex = _address(user, "Annex", 41.33)
    CorporateContractService().add_contract_address(contract.id, annex.id)
    _db.session.commit()
    order = _place(app, user, office, sample_product, "business_account")
    total = Decimal(str(order.total_amount))

    option = _option(app, admin_user, order, annex)
    resp = _move(app, admin_user, order, annex)

    assert option["contract_effect"] == {"changes": False, "new_payment_method": "business_account",
                                         "new_total": float(total)}
    assert resp.status_code == 200, resp.get_data(as_text=True)
    order = _reload(order.id)
    assert (order.delivery_address_id, order.contract_id, order.payment_method.value) == (
        annex.id, contract.id, "business_account"
    )
    assert (Decimal(str(order.order_items[0].unit_price)), Decimal(str(order.total_amount))) == (BANK, total)


def test_paid_order_whose_price_would_change_cannot_move(app, world, sample_product, admin_user):
    """A cash order the customer's balance already paid at booking: a move that would change its price is greyed and
    refused (its money would no longer match), and nothing is written."""
    user, office, home, _contract = world
    CashCollectionService().post_collection(
        customer_id=user.id, amount=Decimal("100000.00"), source="standalone_meeting",
        recorded_by_user_id=admin_user.id, notes="Paid ahead",
    )
    order = _place(app, user, home, sample_product, "cash")
    assert order.is_paid is True
    total = Decimal(str(order.total_amount))

    option = _option(app, admin_user, order, office)
    resp = _move(app, admin_user, order, office)

    assert (option["selectable"], option["disabled_reason"]) == (False, "PAID_PRICE_CHANGE")
    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["error_code"] == "ADDRESS_MOVE_REPRICES_PAID_ORDER"
    order = _reload(order.id)
    assert (order.delivery_address_id, Decimal(str(order.total_amount))) == (home.id, total)


def test_current_address_shows_no_effect_after_the_contract_is_unbound(app, world, sample_product, admin_user):
    """Dev drive 2026-12-07: an admin unbinds the office after a cash order was placed there. The order keeps its
    contract; its own (current) address says nothing changes, while the home still names the catalogue total."""
    user, office, home, contract = world
    order = _place(app, user, office, sample_product, "cash")
    resp = app.test_client().put(
        f"/api/v1/admin/corporate/contracts/{contract.id}/addresses", json={"address_ids": []},
        headers=admin_headers(app, admin_user),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)

    current = _option(app, admin_user, order, office)
    other = _option(app, admin_user, order, home)

    assert current["disabled_reason"] == "CURRENT"
    assert current["contract_effect"] == {"changes": False, "new_payment_method": "cash",
                                          "new_total": float(order.total_amount)}
    assert other["contract_effect"]["changes"] is True
    assert _reload(order.id).contract_id == contract.id
