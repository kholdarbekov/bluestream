"""REAL POSTGRES: a part-paid cash order edited below the cash the driver took (owner rule 2026-12-07).

Dilshod hands over 6 bottles (90,000) at a cash door and the customer pays 50,000: the staff bot's Delivered with
`cash_collected` 50,000 leaves the order part-paid. The office then edits the order to 2 bottles (30,000) on the Orders
page: preview (`POST /api/v1/admin/orders/<id>/edit-preview`), then Apply (`POST /api/v1/admin/orders/<id>/edit`),
with the body Orders.js sends. The 20,000 over the new total goes to the customer's balance as an order-edit refund,
the order is paid, and the completed cash payment names Dilshod, whose cash it is (the CHECK
`ck_payments_cash_completed_requires_collector` holds on Postgres). The preview's money equals the apply's.

Each request runs the route the app calls, on its own thread, app context, session and connection. Celery publishing
is faked (`enqueued`).

Run alone: bash scripts/precommit-backend-tests.sh tests/integration/test_order_edit_part_paid_cash_surplus_pg_e2e.py
"""

from decimal import Decimal

import pytest

from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.loyalty_service import LoyaltyService
from shared.enums import DeliveryStatus, PaymentMethod, PaymentStatus, UserRole, UserType
from tests.integration.pg_race_harness import admin_bearer, make_user
from tests.integration.test_bottle_lock_order_pg_e2e import (
    _admin_edits,
    _alone,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _stop,
    _water,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

ADMIN_EDIT_PREVIEW = "/api/v1/admin/orders/{}/edit-preview"


def test_a_driver_short_collection_edited_below_the_cash_credits_the_surplus(
    pg_app, pg_db, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    admin = make_user(pg_db, "+998901263009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901263001", delivered=0)
    driver_id = driver.id
    water = _water(pg_db)
    water_id = water.id
    customer = _customer(pg_db, "+998901263002")
    customer_id = customer.id
    LoyaltyService().get_or_create_loyalty_account(customer_id)
    stop = _stop(
        pg_db,
        water,
        customer,
        bottles=6,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    stop_id, order_id, line_id = stop.id, stop.order_id, stop.order.order_items[0].id

    delivered_status, delivered_body = _alone(pg_app, _cash_delivered(driver, stop_id, 50000))
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    payment = Order.query.get(order_id).payment
    assert payment.status == PaymentStatus.PARTIALLY_PAID
    assert Decimal(str(payment.amount_collected)) == Decimal("50000.00")
    balance_before = CashCollectionService().get_customer_prepaid_balance(customer_id)

    body = {
        "items": [{"orderItemId": line_id, "productId": water_id, "quantity": 2}],
        "reason": "customer kept 2 bottles",
    }
    preview_status, preview_body = _alone(
        pg_app,
        lambda client: client.post(ADMIN_EDIT_PREVIEW.format(order_id), json=body, headers=admin_bearer(admin)),
    )
    assert preview_status == 200, preview_body
    previewed = preview_body["data"]["cascade_summary"]["payment"]
    assert previewed["action"] == "create_prepayment_credit"
    assert previewed["prepayment_amount"] == 20000.0
    assert previewed["additional_cash_required"] == 0.0

    edit_status, edit_body = _alone(
        pg_app, _admin_edits(admin, order_id, [(line_id, water_id, 2)], "customer kept 2 bottles")
    )
    assert edit_status == 200, edit_body
    applied = edit_body["data"]["cascade_summary"]["cash"]
    assert applied["action"] == "prepayment_created"
    for key in ("prepayment_amount", "additional_charge", "additional_cash_required", "prepayment_credit_applied"):
        assert applied[key] == previewed[key], key

    pg_db.session.expire_all()
    order = Order.query.get(order_id)
    payment = order.payment
    assert Decimal(str(order.total_amount)) == Decimal("30000.00")
    assert order.is_paid is True
    assert payment.status == PaymentStatus.COMPLETED
    assert Decimal(str(payment.amount_collected)) == Decimal("50000.00")
    assert Decimal(str(payment.outstanding_amount)) == Decimal("0.00")
    assert payment.collected_by == driver_id
    refunds = (
        CashCollectionEvent.query.filter_by(order_id=order_id)
        .filter(CashCollectionEvent.idempotency_key.like("order_edit_refund:%"))
        .all()
    )
    assert [event.amount for event in refunds] == [Decimal("20000.00")]
    assert CashCollectionService().get_customer_prepaid_balance(customer_id) - balance_before == Decimal("20000.00")
