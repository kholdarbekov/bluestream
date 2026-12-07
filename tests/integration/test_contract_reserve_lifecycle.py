"""A contract reserve that was closed before delivery is never consumed; a re-opened one is.

Prod order 2310 (2026-11-28): a workplace order placed on business_account reserved contract units,
the admin moved it to cash 17 minutes later (ADJUSTMENT `reverse:reserve:*` returned the units), and
the delivery the next morning still posted a CONSUME — the contract paid for a cash delivery.

Every step here goes through the path the admin UI / driver use: POST /orders, POST
/admin/orders/<id>/payment-method, POST /admin/orders/<id>/edit, and
OrderService.update_order_status(DELIVERED) (what PUT /staff/delivery/<id>/status runs).
"""

from decimal import Decimal

import pytest

from business_app import db as _db
from business_app.models.corporate import (
    CorporatePrepaymentBalance,
    CorporatePrepaymentEventType,
    CorporatePrepaymentLedger,
)
from business_app.models.order import Order
from business_app.services.order_service import OrderService
from shared.enums import OrderStatus
from tests.integration.contract_pricing_factory import (
    QUANTITY,
    admin_headers,
    customer_headers,
    make_contract,
    make_workplace,
)
from tests.integration.tier_discount_factory import post_order

pytestmark = pytest.mark.integration

PREPAID = Decimal("50.00")


@pytest.fixture
def world(db, sample_product):
    user, address = make_workplace(db)
    contract, _row = make_contract(db, user, sample_product, prepaid_units=PREPAID)
    return user, address, contract


def _reload(order_id):
    _db.session.expire_all()
    return Order.query.get(order_id)


def _place_business_account(app, user, address, product):
    resp = post_order(
        app, customer_headers(app, user), product_id=product.id, address_id=address.id,
        payment_method="business_account", quantity=QUANTITY,
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return _reload(resp.get_json()["data"]["order"]["id"])


def _change_method(app, admin, order_id, new_method):
    resp = app.test_client().post(
        f"/api/v1/admin/orders/{order_id}/payment-method",
        json={"new_method": new_method, "reason": "home address, pays himself"},
        headers=admin_headers(app, admin),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)


def _edit_quantity(app, admin, order, product, quantity):
    resp = app.test_client().post(
        f"/api/v1/admin/orders/{order.id}/edit",
        json={
            "items": [{"orderItemId": order.order_items[0].id, "productId": product.id, "quantity": quantity}],
            "reason": f"customer wants {quantity}",
        },
        headers=admin_headers(app, admin),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)


def _deliver(order_id, admin, driver):
    order = _reload(order_id)
    if order.delivery is not None:
        order.delivery.delivery_person_id = driver.id
        _db.session.commit()
    OrderService().update_order_status(order_id, OrderStatus.DELIVERED, updated_by=admin.id)
    _db.session.expire_all()


def _balance(contract, product):
    _db.session.expire_all()
    return (
        CorporatePrepaymentBalance.query.join(CorporatePrepaymentBalance.account)
        .filter_by(contract_id=contract.id)
        .filter(CorporatePrepaymentBalance.product_id == product.id)
        .one()
    )


def _consumes(order_id):
    return CorporatePrepaymentLedger.query.filter_by(
        order_id=order_id, event_type=CorporatePrepaymentEventType.CONSUME
    ).all()


def test_business_account_moved_to_cash_before_delivery_is_never_consumed(
    app, db, admin_user, delivery_driver, world, sample_product
):
    """The order-2310 shape."""
    user, address, contract = world
    order = _place_business_account(app, user, address, sample_product)
    assert _balance(contract, sample_product).reserved_units == Decimal(QUANTITY)

    _change_method(app, admin_user, order.id, "cash")
    assert _balance(contract, sample_product).reserved_units == Decimal("0.00")

    _deliver(order.id, admin_user, delivery_driver)

    assert _consumes(order.id) == []
    balance = _balance(contract, sample_product)
    assert balance.reserved_units == Decimal("0.00")
    assert balance.consumed_units == Decimal("0.00")
    assert balance.available_units == PREPAID


def test_business_account_order_edited_before_delivery_consumes_the_edited_quantity(
    app, db, admin_user, delivery_driver, world, sample_product
):
    """The edit re-reserves on the SAME order_item id; the fresh reserve must be live and the stale one dead."""
    user, address, contract = world
    order = _place_business_account(app, user, address, sample_product)
    new_quantity = QUANTITY + 3

    _edit_quantity(app, admin_user, order, sample_product, new_quantity)
    assert _balance(contract, sample_product).reserved_units == Decimal(new_quantity)

    _deliver(order.id, admin_user, delivery_driver)

    consumes = _consumes(order.id)
    assert [Decimal(str(c.units)) for c in consumes] == [Decimal(new_quantity)]
    balance = _balance(contract, sample_product)
    assert balance.reserved_units == Decimal("0.00")
    assert balance.consumed_units == Decimal(new_quantity)


def test_business_account_order_edited_down_returns_units_to_the_contract_never_cash(
    app, db, admin_user, delivery_driver, world, sample_product
):
    """Prod order 2268 (2026-11-26): an admin edit down of a Bank Transfer order gave the units back to the contract
    AND booked the difference as the company's cash credit, which later cash orders spend. A business-account order's
    money lives on the contract (owner Q1, 2026-12-03): the ledger is its only refund."""
    from business_app.models.payment import CashCollectionEvent

    user, address, contract = world
    order = _place_business_account(app, user, address, sample_product)

    preview = app.test_client().post(
        f"/api/v1/admin/orders/{order.id}/edit-preview",
        json={"items": [{"orderItemId": order.order_items[0].id, "productId": sample_product.id,
                         "quantity": QUANTITY - 1}], "reason": "customer wants fewer"},
        headers=admin_headers(app, admin_user),
    )
    assert preview.status_code == 200, preview.get_data(as_text=True)
    assert "create_prepayment_credit" not in preview.get_data(as_text=True)

    _edit_quantity(app, admin_user, order, sample_product, QUANTITY - 1)

    assert CashCollectionEvent.query.filter_by(customer_id=user.id).count() == 0
    assert _balance(contract, sample_product).reserved_units == Decimal(QUANTITY - 1)

    _deliver(order.id, admin_user, delivery_driver)

    assert [Decimal(str(c.units)) for c in _consumes(order.id)] == [Decimal(QUANTITY - 1)]
    assert CashCollectionEvent.query.filter_by(customer_id=user.id).count() == 0
