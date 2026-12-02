"""Click PREPARE and COMPLETE judge the order as their lock left it, never as they read it before the wait.

Both callbacks read the order, then take its row (`CashCollectionService.lock_gateway_orders`, THE settlement lock
order). Another transaction can cancel the order and commit while the callback waits for that row. The payability
guards that follow must read the cancelled order: PREPARE refuses the debit (-9), and a late COMPLETE credits the money
instead of re-fulfilling a cancelled order.

The wait is simulated: the patched lock first commits the cancel through Core, as another connection would, so the
callback's loaded `Order` object never hears of it unless it is read again after the lock.
"""

import pytest

from business_app import db
from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.cash_collection_service import CashCollectionService
from shared.enums import CashCollectionSource, OrderStatus, PaymentStatus
from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form
from tests.integration.payment_builders import seed_click_payment

pytestmark = pytest.mark.integration

WEBHOOK_URL = "/api/v1/payments/webhook/click"


@pytest.fixture
def cancelled_while_waiting(monkeypatch):
    real = CashCollectionService.lock_gateway_orders

    def waited(self, order_id, **kwargs):
        orders = Order.__table__
        db.session.execute(orders.update().where(orders.c.id == order_id).values(status=OrderStatus.CANCELLED))
        return real(self, order_id, **kwargs)

    monkeypatch.setattr(CashCollectionService, "lock_gateway_orders", waited)


def _post(client, order, *, action, click_trans_id, merchant_prepare_id=None):
    """The callback Click sends. A PREPARE finds the order by its number (`merchant_trans_id`); so does a COMPLETE
    whose `merchant_prepare_id` names no payment: both load the order before they take its lock."""
    form = make_click_webhook_form(
        action=action,
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=merchant_prepare_id,
        error=0,
        click_paydoc_id="5231141285",
    )
    return client.post(WEBHOOK_URL, data=form, content_type="application/x-www-form-urlencoded")


def test_prepare_refuses_an_order_cancelled_while_it_waited(
    matrix_client, matrix_app, order_with_address, no_fiscalization, cancelled_while_waiting
):
    order = order_with_address
    seed_click_payment(db, order)

    body = _post(matrix_client, order, action="0", click_trans_id="940001").get_json()

    assert body["error"] == -9, body


def test_a_late_complete_credits_an_order_cancelled_while_it_waited(
    matrix_client, matrix_app, order_with_address, no_fiscalization, cancelled_while_waiting
):
    """The payment was auto-cancelled and the order was still live: had nothing changed, the genuine debit would
    re-fulfil it. The order was cancelled during the wait, so the debit is credited and the order stays cancelled."""
    order = order_with_address
    payment = seed_click_payment(db, order)
    payment.status = PaymentStatus.CANCELLED
    db.session.commit()

    body = _post(matrix_client, order, action="1", click_trans_id="940002", merchant_prepare_id="999999").get_json()

    assert body["error"] == -4, body
    db.session.expire_all()
    assert Order.query.get(order.id).status == OrderStatus.CANCELLED
    assert Payment.query.get(payment.id).status == PaymentStatus.CANCELLED
    assert CashCollectionEvent.query.filter_by(source=CashCollectionSource.BACKFILL).count() == 1
