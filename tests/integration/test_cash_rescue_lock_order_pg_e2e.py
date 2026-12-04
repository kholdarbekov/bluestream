"""REAL POSTGRES: the cash rescue after a payment-provider failure takes the Order before its Payment (lock audit L6;
spec docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.6).

Aziza checks out on Click; Asl belgisi is down, so the checkout cancels her order X with the reason
"tax_committee_unavailable" (`api/orders.py`, `cancel_order`) and offers the cash rescue. She taps "Pay in cash"
(`POST /api/v1/orders/<X>/retry-with-cash`) while Click's PREPARE for X, from the payment page she had already opened,
arrives. PREPARE takes Order X and then Payment X (`CashCollectionService.lock_gateway_orders`, THE settlement lock
order). The rescue took Payment X and then Order X: 40P01. It now takes the Order first too
(`OrderService.rescue_order_after_psp_failure`), so whichever comes second waits for the first:

* PREPARE is refused either way (-9): X is cancelled, and no debit may be authorised for it;
* the rescue places one new PENDING cash order with X's lines, and marks X's payment as rescued (`CASH_RESCUE_MARK`).

The interleaving is forced as test_order_death_lock_order_pg_e2e.py forces its own (`_double_tap`): the first request
is held right after a named step, the second must be seen waiting on a lock the first holds, and the database's
deadlock counter must not move (`no_new_deadlocks`). Celery publishing is faked (`enqueued`), and the Click rail's
fiscal-receipt queue and notification sender as that file fakes them.
"""

import pytest

from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.order_service import CASH_RESCUE_MARK, OrderService
from shared.enums import OrderStatus, PaymentMethod
from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form
from tests.integration.price_change_builders import bottles
from tests.integration.price_courtesy_builders import person, water
from tests.integration.test_bottle_transfer_races_pg_e2e import _double_tap
from tests.integration.test_order_death_lock_order_pg_e2e import CLICK_WEBHOOK, _click_rail, _in_order, _redis
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

RESCUE = "/api/v1/orders/{}/retry-with-cash"
BASKET = 2


def _cancelled_click_order(customer, product):
    """SETUP: Aziza's Click order, placed and then cancelled by the checkout when Asl belgisi was down, as
    `api/orders.py` cancels it. Returns the order."""
    service = OrderService()
    order = service.create_order(
        customer.user.id,
        {
            "items": [{"product_id": product.id, "quantity": BASKET}],
            "delivery_address": {
                "delivery_address_id": customer.address.id,
                "street": customer.address.street_address,
                "longitude": customer.address.longitude,
                "latitude": customer.address.latitude,
            },
            "payment_method": "click",
            "order_source": "telegram",
        },
    )
    return service.cancel_order(order.id, reason="tax_committee_unavailable")


def _click_prepare(order_number, amount, click_trans_id):
    """Click's PREPARE callback (`POST /payments/webhook/click`, action 0) for the order's payment page."""
    form = make_click_webhook_form(
        action="0",
        click_trans_id=click_trans_id,
        merchant_trans_id=order_number,
        amount=str(int(amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        click_paydoc_id=f"9{click_trans_id}",
    )
    return lambda client: client.post(CLICK_WEBHOOK, data=form, content_type="application/x-www-form-urlencoded")


def _rescues(order_id, headers):
    """What the bot and the checkout page send when the customer taps "Pay in cash": the cancelled order's id, no
    body."""
    return lambda client: client.post(RESCUE.format(order_id), headers=headers)


@pytest.mark.parametrize("first", ["prepare", "rescue"])
def test_a_click_prepare_and_the_cash_rescue_of_the_same_cancelled_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    _redis()
    _click_rail(pg_app, monkeypatch)
    product = water(pg_db, bottles(pg_db).p19)
    aziza = person(pg_app, pg_db, "+998901281001")
    cancelled = _cancelled_click_order(aziza, product)
    assert (cancelled.status, cancelled.payment_method) == (OrderStatus.CANCELLED, PaymentMethod.CLICK)
    cancelled_id, user_id = cancelled.id, aziza.user.id
    lines = sorted((item.product_id, item.quantity) for item in cancelled.order_items)
    orders_before = {order.id for order in Order.query.filter_by(user_id=user_id)}
    taps = {
        "prepare": _click_prepare(cancelled.order_number, cancelled.total_amount, "961001"),
        "rescue": _rescues(cancelled_id, aziza.headers),
    }
    second = "rescue" if first == "prepare" else "prepare"
    held = {
        # PREPARE holds Order X; the rescue then waits for it.
        "prepare": dict(owner=CashCollectionService, held_method="lock_gateway_orders"),
        # The rescue's first call after both its locks; PREPARE then waits for Order X.
        "rescue": dict(owner=OrderService, held_method="paid_lines"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("prepare", "rescue"),
    )

    (prepare_status, prepare_body), (rescue_status, rescue_body) = answers["prepare"], answers["rescue"]
    assert (prepare_status, prepare_body["error"]) == (200, -9), prepare_body
    assert rescue_status == 201, rescue_body
    pg_db.session.expire_all()
    new_orders = [order for order in Order.query.filter_by(user_id=user_id) if order.id not in orders_before]
    assert [order.id for order in new_orders] == [rescue_body["data"]["order"]["id"]]
    rescued = new_orders[0]
    assert (rescued.status, rescued.payment_method) == (OrderStatus.PENDING, PaymentMethod.CASH)
    assert sorted((item.product_id, item.quantity) for item in rescued.order_items) == lines
    assert pg_db.session.get(Order, cancelled_id).status == OrderStatus.CANCELLED
    assert CASH_RESCUE_MARK in (Payment.query.filter_by(order_id=cancelled_id).one().provider_data or {})
