"""After placement the order's own contract decides (spec 2026-12-07 §3): the contract it recorded (`orders.contract_id`),
never the address bindings of today and never the account's other contracts.

Driven through the paths the clients use: POST /api/v1/orders/ (bot / web), POST /admin/orders/<id>/edit and
/admin/orders/<id>/payment-method (admin UI), OrderService.update_order_status(DELIVERED) (what the driver's
PUT /staff/delivery/<id>/status runs) and CashCollectionService.post_collection (the cash recorded for an order).
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.corporate import (
    CorporatePrepaymentAccount,
    CorporatePrepaymentEventType,
    CorporatePrepaymentLedger,
)
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.corporate_contract_service import CorporateContractService
from business_app.services.order_service import OrderService
from shared.enums import CorporateContractTrackingMode, EntitySubtype, OrderStatus
from tests.integration.contract_pricing_factory import (
    BANK,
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


def _place(app, user, address, product, method):
    resp = post_order(
        app, customer_headers(app, user), product_id=product.id, address_id=address.id,
        payment_method=method, quantity=QUANTITY,
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return _reload(resp.get_json()["data"]["order"]["id"])


def _deliver(order_id, admin, driver):
    order = _reload(order_id)
    if order.status == OrderStatus.PENDING:  # a new customer's cash order waits for the admin's confirmation
        OrderService().update_order_status(order_id, OrderStatus.CONFIRMED, updated_by=admin.id)
        order = _reload(order_id)
    if order.delivery is not None:
        order.delivery.delivery_person_id = driver.id
        _db.session.commit()
    OrderService().update_order_status(order_id, OrderStatus.DELIVERED, updated_by=admin.id)
    _db.session.expire_all()


def _ledger(order_id, event_type):
    return CorporatePrepaymentLedger.query.filter_by(order_id=order_id, event_type=event_type).all()


def _home(user):
    home = UserAddress(user_id=user.id, title="Home", full_address="Home 1", street_address="Home 1",
                       city="Tashkent", latitude=41.32, longitude=69.25)
    _db.session.add(home)
    _db.session.commit()
    return home


def test_unbinding_after_placement_keeps_the_order_on_its_contract(
    app, db, admin_user, delivery_driver, sample_product
):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    order = _place(app, user, office, sample_product, "business_account")
    CorporateContractService().set_contract_addresses(contract.id, [])  # the admin unbinds the office
    _db.session.commit()

    edited = app.test_client().post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json={
            "items": [{"orderItemId": order.order_items[0].id, "productId": sample_product.id,
                       "quantity": QUANTITY + 1}],
            "reason": "one more bottle",
        },
        headers=admin_headers(app, admin_user),
    )
    assert edited.status_code == 200, edited.get_data(as_text=True)
    _deliver(order.id, admin_user, delivery_driver)

    order = _reload(order.id)
    assert order.contract_id == contract.id
    assert Decimal(str(order.order_items[0].unit_price)) == BANK
    consumes = _ledger(order.id, CorporatePrepaymentEventType.CONSUME)
    assert [(c.contract_id, Decimal(str(c.units))) for c in consumes] == [(contract.id, Decimal(QUANTITY + 1))]


def test_home_order_cannot_switch_to_bank_transfer(app, db, admin_user, sample_product):
    user, _office = make_workplace(db)
    make_contract(db, user, sample_product)
    order = _place(app, user, _home(user), sample_product, "cash")

    resp = app.test_client().post(
        f"/api/v1/admin/orders/{order.id}/payment-method",
        json={"new_method": "business_account", "reason": "company pays this one"},
        headers=admin_headers(app, admin_user),
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert "business_account_address_not_covered" in resp.get_data(as_text=True)
    assert _reload(order.id).payment_method.value == "cash"


@pytest.fixture
def grocer(db, sample_product):
    """A grocery store: an AMOUNT contract bound to its first branch; a second branch nobody bound."""
    user, branch = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    contract, _ = make_contract(db, user, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT)
    other = _home(user)
    return user, branch, other, contract


def _outstanding(contract):
    _db.session.expire_all()
    account = CorporatePrepaymentAccount.query.filter_by(contract_id=contract.id).first()
    return Decimal(str(account.outstanding_amount or 0)) if account is not None else Decimal("0")


def test_grocery_order_at_unbound_branch_is_not_charged(
    app, db, admin_user, delivery_driver, grocer, sample_product
):
    user, _branch, other, contract = grocer
    order = _place(app, user, other, sample_product, "cash")

    _deliver(order.id, admin_user, delivery_driver)

    assert _reload(order.id).contract_id is None
    assert _ledger(order.id, CorporatePrepaymentEventType.CHARGE) == []
    assert _outstanding(contract) == Decimal("0")


def test_grocery_order_at_bound_branch_is_charged(app, db, admin_user, delivery_driver, grocer, sample_product):
    user, branch, _other, contract = grocer
    order = _place(app, user, branch, sample_product, "cash")

    _deliver(order.id, admin_user, delivery_driver)

    order = _reload(order.id)
    assert order.contract_id == contract.id
    [charge] = _ledger(order.id, CorporatePrepaymentEventType.CHARGE)
    assert (charge.contract_id, Decimal(str(charge.amount))) == (contract.id, Decimal(str(order.total_amount)))
    assert _outstanding(contract) == Decimal(str(order.total_amount))


def test_grocery_collection_after_delivery_reduces_contract_debt(
    app, db, admin_user, delivery_driver, grocer, sample_product
):
    user, branch, other, contract = grocer
    charged = _place(app, user, branch, sample_product, "cash")
    personal = _place(app, user, other, sample_product, "cash")
    _deliver(charged.id, admin_user, delivery_driver)
    _deliver(personal.id, admin_user, delivery_driver)
    debt = _outstanding(contract)

    # The admin binds the other branch AFTER the personal order was delivered: that order stays off the contract.
    CorporateContractService().set_contract_addresses(contract.id, [branch.id, other.id])
    _db.session.commit()
    for order in (personal, charged):
        CashCollectionService().post_collection(
            customer_id=user.id, amount=Decimal(str(_reload(order.id).total_amount)), source="standalone_meeting",
            recorded_by_user_id=admin_user.id, order_id=order.id, notes="Paid at the shop",
        )

    assert _ledger(personal.id, CorporatePrepaymentEventType.COLLECT) == []
    [collect] = _ledger(charged.id, CorporatePrepaymentEventType.COLLECT)
    assert collect.contract_id == contract.id
    assert _outstanding(contract) == debt - Decimal(str(_reload(charged.id).total_amount)) == Decimal("0")
