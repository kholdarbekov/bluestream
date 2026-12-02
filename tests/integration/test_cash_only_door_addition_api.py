"""Door additions to a non-cash order and its filed Click receipt (spec 2026-11-18 §6.5 W5 and W9).

W5: the admin's Edit items may add a cash-only product (a pump) to a non-cash order, or raise one, only when
`door_cash_addition_allowed(order)`: the order's Click receipt record is COMPLETED. It reads that record and never
`payment.status`. Otherwise the plan is blocked with `cash_only_needs_cash_order: <names>` and the remedy (a separate
cash order) is published beside it. An allowed addition is money owed on the Click payment (an open receivable), which
the driver collects at the door in cash; it is never fiscalized.

W9: `queue_click_fiscalization` never re-queues a filed Click receipt (`click_receipt_filed`, the one definition
`door_cash_addition_allowed` reads too) and never rewrites a COMPLETED record to NOT_REQUIRED; a business-account
COMPLETED record is not a Click receipt, so Click money paid after a move to Click is still queued. The admin's forced
re-file (`POST /admin/payments/<id>/fiscalization/retry`, `force=True`) refuses an order holding a cash-only line.

Driven through the routes the apps call, with the bodies they send: the admin's Edit items preview and apply
(`Orders.js`), the staff bot's Delivered (`StaffAPIClient.delivery_status_body`), the admin's Retry fiscalization.
Celery publishes are recorded; the Click gateway is never reached (the root conftest blocks HTTP).
"""

import inspect
from decimal import Decimal
from unittest.mock import Mock

import pytest

from business_app.models.order import Order, OrderItem
from business_app.models.payment import CashCollectionEvent, Payment, PaymentFiscalization
from business_app.models.product import ProductFiscalProfile
from business_app.models.van_stock import StockMovement
from business_app.services.payment_fiscalization_service import PaymentFiscalizationService
from shared.enums import (
    DeliveryStatus,
    FiscalizationStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
)
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `pump`, `van`)
    aziz,
    pump,
    put_on_van,
    trip_on_van,
    van,
)
from tests.integration.trip_unit_builders import (
    delivery_for,
    order_with_lines,
    ten_litre,
    trip_category,
    trip_customer,
)

pytestmark = pytest.mark.integration

PREVIEW = "/api/v1/admin/orders/{}/edit-preview"
APPLY = "/api/v1/admin/orders/{}/edit"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
RETRY_FISCALIZATION = "/api/v1/admin/payments/{}/fiscalization/retry"
PUMP_PRICE = Decimal("60000.00")
REMEDY = "cash_only_needs_cash_order_remedy: add the accessory as a separate cash order"


# --------------------------------------------------------------------------- #
# Harness: recorders of external I/O and of the receipt's re-file
# --------------------------------------------------------------------------- #


@pytest.fixture
def enqueued(monkeypatch):
    """Every Celery publish, as `(task name, args, kwargs)`, bound against the task's own signature first."""
    from celery import current_app
    from celery.app.task import Task

    for task in current_app.tasks.values():
        for method in ("delay", "apply_async"):
            monkeypatch.delitem(vars(task), method, raising=False)
    calls = []

    def _record(task, args, kwargs):
        inspect.signature(task.run).bind(*args, **kwargs)
        calls.append((task.name, tuple(args), dict(kwargs)))
        return Mock(id="mock-task-id")

    monkeypatch.setattr(Task, "delay", lambda task, *a, **k: _record(task, a, k))
    monkeypatch.setattr(
        Task, "apply_async", lambda task, args=None, kwargs=None, **_o: _record(task, args or (), kwargs or {})
    )
    return calls


@pytest.fixture
def refiles(monkeypatch):
    """Every call into the receipt's queue, its filing and its marking-code draw, as `(method, payment_id, kwargs)`.
    Each call goes through to the real method."""
    calls = []
    for name in ("queue_click_fiscalization", "process_click_fiscalization", "reserve_required_marking_codes"):
        real = getattr(PaymentFiscalizationService, name)

        def spy(self, payment, *args, _name=name, _real=real, **kwargs):
            calls.append((_name, getattr(payment, "id", payment), kwargs))
            return _real(self, payment, *args, **kwargs)

        monkeypatch.setattr(PaymentFiscalizationService, name, spy)
    return calls


# --------------------------------------------------------------------------- #
# Builders (setup only: the routes under test are what the assertions read)
# --------------------------------------------------------------------------- #


@pytest.fixture
def water(db):
    """A one-way water the trip does not count, fiscalized on Click (no marking codes)."""
    product = ten_litre(db, trip_category(db), counted=False)
    db.session.add(
        ProductFiscalProfile(
            product_id=product.id,
            spic="SPIC-W5",
            package_code="PACK-W5",
            units="1",
            vat_percent=Decimal("12.00"),
            fiscalization_enabled=True,
            requires_marking_codes=False,
        )
    )
    db.session.commit()
    return product


def _non_cash_order(
    db,
    lines,
    *,
    method=PaymentMethod.CLICK,
    paid=True,
    receipt=FiscalizationStatus.COMPLETED,
    receipt_provider="click",
    status=OrderStatus.OUT_FOR_DELIVERY,
):
    """A non-cash order of `lines`, paid online (`paid`) or not, and its receipt record (`receipt` None: none yet).
    A paid order is what the Click completion leaves: amount collected, nothing outstanding, the order paid."""
    order = order_with_lines(db, trip_customer(db), lines, status=status, payment_method=method)
    total = Decimal(str(order.total_amount))
    payment = Payment(
        order_id=order.id,
        user_id=order.user_id,
        payment_method=method,
        status=PaymentStatus.COMPLETED if paid else PaymentStatus.PENDING,
        amount=total,
        amount_collected=total if paid else Decimal("0.00"),
        outstanding_amount=Decimal("0.00") if paid else total,
        currency="UZS",
        payment_id=f"w5-{order.id}",
        provider_transaction_id=f"click-tx-w5-{order.id}" if paid else None,
    )
    db.session.add(payment)
    db.session.flush()
    if paid:
        payment.paid_at = payment.created_at
        order.is_paid = True
        order.paid_at = payment.created_at
    if receipt is not None:
        db.session.add(
            PaymentFiscalization(
                payment_id=payment.id,
                provider_name=receipt_provider,
                status=receipt,
                provider_receipt_id=f"RCPT-{order.id}" if receipt == FiscalizationStatus.COMPLETED else None,
                provider_receipt_url=(
                    "https://ofd.example/receipt/w5" if receipt == FiscalizationStatus.COMPLETED else None
                ),
                provider_status="completed" if receipt == FiscalizationStatus.COMPLETED else None,
                attempts=1,
            )
        )
    db.session.commit()
    return order


def _receipt(order_id):
    """The order's receipt record, as the fields a re-file would rewrite."""
    row = PaymentFiscalization.query.join(Payment).filter(Payment.order_id == order_id).one_or_none()
    if row is None:
        return None
    return {
        "status": row.status,
        "receipt_id": row.provider_receipt_id,
        "receipt_url": row.provider_receipt_url,
        "provider_status": row.provider_status,
        "attempts": row.attempts,
        "queued_at": row.queued_at,
        "completed_at": row.completed_at,
    }


def _body(*lines):
    """The Edit items modal's body: every line it shows, by product, with the reason it always asks for."""
    return {"items": [{"product_id": p.id, "quantity": q} for p, q in lines], "reason": "Customer asked at the door"}


def _preview(client, headers, order, body):
    response = client.post(PREVIEW.format(order.id), json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def _apply(client, headers, order, body):
    return client.post(APPLY.format(order.id), json=body, headers=headers)


def _quantities(order_id):
    return {item.product_id: item.quantity for item in OrderItem.query.filter_by(order_id=order_id)}


def _bot_delivered(client, app, delivery, driver, cash):
    """The staff bot's Delivered with the cash taken at the door, the body its API client builds."""
    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": str(cash)}, delivery_address_id=delivery.order.delivery_address_id
    )
    return client.put(STAFF_STATUS.format(delivery.id), json=body, headers=driver_headers(app, driver))


def _fiscal_publishes(enqueued):
    """Every published fiscalization task (`process_click_fiscalization_task`, `process_payment_fiscalization`)."""
    return [call for call in enqueued if "fiscalization" in call[0]]


@pytest.fixture
def at_the_door(db, aziz, van, pump):
    """Aziz is on his trip on the van, with 2 pumps on board."""
    trip_on_van(db, aziz, van)
    put_on_van(db, van, pump, 2)
    return aziz


def _door_added_pump(client, db, admin_claim_headers, water, pump, driver):
    """A Click order of 2 waters, paid and its receipt filed, at the door with `driver`; the office adds a pump."""
    order = _non_cash_order(db, [(water, 2)])
    delivery = delivery_for(db, order, driver, DeliveryStatus.ARRIVED)
    response = _apply(client, admin_claim_headers, order, _body((water, 2), (pump, 1)))
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    return order, delivery


# --------------------------------------------------------------------------- #
# W5: a pump added at the door to a Click order
# --------------------------------------------------------------------------- #


def test_a_pump_added_at_the_door_to_a_click_order_with_a_filed_receipt_is_allowed_as_cash(
    client, app, db, admin_claim_headers, water, pump, at_the_door, enqueued, refiles
):
    order = _non_cash_order(db, [(water, 2)])
    delivery = delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    water_total = Decimal(str(order.total_amount))
    filed = _receipt(order.id)
    body = _body((water, 2), (pump, 1))

    preview = _preview(client, admin_claim_headers, order, body)
    assert preview["blocking_reasons"] == []
    assert REMEDY not in preview["warnings"]

    response = _apply(client, admin_claim_headers, order, body)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["cascade_summary"]["cash"] == {
        "action": "additional_cash_collection_required",
        "amount": float(PUMP_PRICE),
        "prepayment_credit_applied": 0.0,
        "additional_cash_required": float(PUMP_PRICE),
    }

    # The pump is owed on the Click payment (the open receivable): the rail stays Click, the receipt as it was.
    db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order.id).one()
    assert _quantities(order.id) == {water.id: 2, pump.id: 1}
    assert (payment.payment_method, payment.status) == (PaymentMethod.CLICK, PaymentStatus.PARTIALLY_PAID)
    assert (payment.amount, payment.amount_collected, payment.outstanding_amount) == (
        water_total + PUMP_PRICE,
        water_total,
        PUMP_PRICE,
    )
    assert db.session.get(Order, order.id).is_paid is False
    assert _receipt(order.id) == filed

    # The driver takes the pump's price in cash at the door: settled in place on the Click payment.
    response = _bot_delivered(client, app, delivery, at_the_door, PUMP_PRICE)
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order.id).one()
    [event] = CashCollectionEvent.query.filter_by(order_id=order.id).all()
    assert (Decimal(str(event.amount)), event.collector_user_id) == (PUMP_PRICE, at_the_door.id)
    assert (payment.payment_method, payment.status, payment.outstanding_amount) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("0.00"),
    )
    assert payment.amount_collected == water_total + PUMP_PRICE
    assert db.session.get(Order, order.id).status == OrderStatus.DELIVERED
    assert StockMovement.query.filter_by(order_id=order.id, movement_type="delivery").count() == 1

    # No re-file was queued or run, and the filed receipt is untouched (W9).
    assert _receipt(order.id) == filed
    assert refiles == []
    assert _fiscal_publishes(enqueued) == []


def test_the_rule_reads_the_receipt_and_never_the_payment_status(
    client, app, db, admin_claim_headers, water, pump, at_the_door, enqueued
):
    """After a first door addition the payment is PARTIALLY_PAID; the receipt is still filed, so a second unit of the
    pump may be added the same way."""
    order, _delivery = _door_added_pump(client, db, admin_claim_headers, water, pump, at_the_door)
    assert Payment.query.filter_by(order_id=order.id).one().status == PaymentStatus.PARTIALLY_PAID
    body = _body((water, 2), (pump, 2))

    assert _preview(client, admin_claim_headers, order, body)["blocking_reasons"] == []
    assert _apply(client, admin_claim_headers, order, body).status_code == 200
    db.session.expire_all()
    assert _quantities(order.id) == {water.id: 2, pump.id: 2}
    assert Payment.query.filter_by(order_id=order.id).one().outstanding_amount == 2 * PUMP_PRICE


@pytest.mark.parametrize(
    "state",
    [
        "unpaid_click_no_receipt",
        "receipt_queued",
        "receipt_processing",
        "receipt_failed",
        "receipt_not_required",
        "business_account_codes_consumed",
    ],
)
def test_a_pump_added_before_the_receipt_is_filed_is_blocked_with_the_remedy(
    state, client, db, admin_claim_headers, water, pump, at_the_door, refiles
):
    if state == "unpaid_click_no_receipt":
        order = _non_cash_order(db, [(water, 2)], paid=False, receipt=None)
    elif state == "business_account_codes_consumed":
        order = _non_cash_order(
            db, [(water, 2)], method=PaymentMethod.BUSINESS_ACCOUNT, receipt_provider="business_account"
        )
    else:
        receipt = {
            "receipt_queued": FiscalizationStatus.PENDING,
            "receipt_processing": FiscalizationStatus.PROCESSING,
            "receipt_failed": FiscalizationStatus.FAILED,
            "receipt_not_required": FiscalizationStatus.NOT_REQUIRED,
        }[state]
        order = _non_cash_order(db, [(water, 2)], receipt=receipt)
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    before = _receipt(order.id)
    body = _body((water, 2), (pump, 1))

    preview = _preview(client, admin_claim_headers, order, body)
    assert preview["blocking_reasons"] == [f"cash_only_needs_cash_order: {pump.name}"]
    assert REMEDY in preview["warnings"]

    response = _apply(client, admin_claim_headers, order, body)
    assert response.status_code == 400
    assert response.get_json()["data"]["error_code"] == "ORDER_EDIT_BLOCKED"
    assert response.get_json()["errors"] == [f"cash_only_needs_cash_order: {pump.name}"]
    db.session.expire_all()
    assert _quantities(order.id) == {water.id: 2}
    assert _receipt(order.id) == before
    assert refiles == []


def test_raising_a_pump_line_is_an_addition_and_lowering_it_is_not(
    client, db, admin_claim_headers, water, pump, at_the_door
):
    """A Click order that already holds a pump (an earlier door addition), its receipt not filed: one more unit is
    blocked like a new line; one fewer asks for nothing."""
    order = _non_cash_order(db, [(water, 2), (pump, 1)], receipt=FiscalizationStatus.PENDING)

    raised = _preview(client, admin_claim_headers, order, _body((water, 2), (pump, 2)))
    assert raised["blocking_reasons"] == [f"cash_only_needs_cash_order: {pump.name}"]

    lowered = _preview(client, admin_claim_headers, order, _body((water, 2), (pump, 0)))
    assert lowered["blocking_reasons"] == []
    assert REMEDY not in lowered["warnings"]

    water_only = _preview(client, admin_claim_headers, order, _body((water, 3), (pump, 1)))
    assert water_only["blocking_reasons"] == []


def test_a_cash_order_needs_no_receipt_to_take_a_pump(client, db, admin_claim_headers, water, pump, at_the_door):
    """W5 is for non-cash orders only: a cash order has no Click receipt and needs none."""
    order = order_with_lines(db, trip_customer(db), [(water, 2)], status=OrderStatus.OUT_FOR_DELIVERY)
    body = _body((water, 2), (pump, 1))

    assert _preview(client, admin_claim_headers, order, body)["blocking_reasons"] == []
    assert _apply(client, admin_claim_headers, order, body).status_code == 200


# --------------------------------------------------------------------------- #
# W9: the filed receipt is never rewritten
# --------------------------------------------------------------------------- #


def test_a_forced_refile_of_an_order_with_a_cash_only_line_is_refused(
    client, db, admin_claim_headers, water, pump, at_the_door, refiles, enqueued
):
    """The admin's Retry fiscalization on a Click order holding a door-added pump: refused, nothing filed."""
    order = _non_cash_order(db, [(water, 2), (pump, 1)])
    payment = Payment.query.filter_by(order_id=order.id).one()
    filed = _receipt(order.id)

    response = client.post(RETRY_FISCALIZATION.format(payment.id), headers=admin_claim_headers)

    assert response.status_code == 400, response.get_json()
    [message] = response.get_json()["errors"]
    assert pump.name in message and "cash-only" in message
    db.session.expire_all()
    assert _receipt(order.id) == filed
    assert [name for name, *_ in refiles] == ["process_click_fiscalization"]
    assert _fiscal_publishes(enqueued) == []


@pytest.mark.parametrize("branch", ["queue_new", "queue_retry"])
def test_a_completed_record_is_kept_on(
    branch, client, app, db, admin_claim_headers, water, pump, at_the_door, enqueued, refiles
):
    """Both branches of `queue_click_fiscalization` keep a filed receipt as it is, after a door addition.

    * `queue_new`: the branch that queues a new filing (`payment_requires_click_fiscalization` true): the driver has
      collected the pump's cash, so the Click payment is COMPLETED again and its water is fiscalized.
    * `queue_retry`: the branch that answers "no filing required" (it is false): the pump is still owed, the payment
      PARTIALLY_PAID.
    """
    order, delivery = _door_added_pump(client, db, admin_claim_headers, water, pump, at_the_door)
    if branch == "queue_new":
        assert _bot_delivered(client, app, delivery, at_the_door, PUMP_PRICE).status_code == 200
        db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order.id).one()
    service = PaymentFiscalizationService()
    assert service.payment_requires_click_fiscalization(payment) is (branch == "queue_new")
    filed = _receipt(order.id)

    service.queue_click_fiscalization(payment.id)
    db.session.commit()

    db.session.expire_all()
    assert _receipt(order.id) == filed
    assert filed["status"] == FiscalizationStatus.COMPLETED
    assert "process_click_fiscalization" not in [name for name, *_ in refiles]
    assert "reserve_required_marking_codes" not in [name for name, *_ in refiles]
    assert _fiscal_publishes(enqueued) == []


WEBHOOK_CLICK = "/api/v1/payments/webhook/click"
METHOD_CHANGE = "/api/v1/admin/orders/{}/payment-method"


def _click_webhook(client, order, payment, action, merchant_prepare_id=None):
    """Click's signed Prepare (`action` "0") or Complete ("1") for the order's payment."""
    from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form

    form = make_click_webhook_form(
        action=action,
        click_trans_id=f"w9-ba-{payment.id}",
        merchant_trans_id=order.order_number,
        amount=str(int(payment.amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=merchant_prepare_id,
    )
    response = client.post(WEBHOOK_CLICK, data=form, content_type="application/x-www-form-urlencoded")
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert body["error"] == 0, body
    return body


def test_a_business_account_record_is_not_a_filed_click_receipt_so_click_money_is_queued(
    client, app, db, matrix_app, admin_claim_headers, water, enqueued, monkeypatch
):
    """A business-account order whose marking codes were consumed (its record COMPLETED, provider
    `business_account`) is moved to Click by the admin and paid by Click: the Click money gets its receipt queued,
    exactly as before W9. Only a filed CLICK receipt is kept (`click_receipt_filed`)."""
    order = _non_cash_order(
        db, [(water, 2)], method=PaymentMethod.BUSINESS_ACCOUNT, receipt=None, status=OrderStatus.CONFIRMED
    )
    payment = Payment.query.filter_by(order_id=order.id).one()
    payment.consume_marking_codes = True
    db.session.commit()
    PaymentFiscalizationService().consume_marking_codes_for_business_account(payment)
    db.session.commit()
    assert (_receipt(order.id)["status"], PaymentFiscalization.query.one().provider_name) == (
        FiscalizationStatus.COMPLETED,
        "business_account",
    )

    # The admin's payment-method change (Orders.js), business account -> Click.
    response = client.post(
        METHOD_CHANGE.format(order.id),
        json={"new_method": "click", "reason": "Customer pays by Click"},
        headers=admin_claim_headers,
    )
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order.id).one()
    order = db.session.get(Order, order.id)
    assert (payment.payment_method, payment.status) == (PaymentMethod.CLICK, PaymentStatus.PENDING)
    assert not PaymentFiscalizationService.click_receipt_filed(payment.fiscalization)

    # The customer pays by Click. The completion queues the receipt the way production does (a Celery publish):
    # the TESTING flag's inline run stands in for that publish, so it is off for the webhook only.
    prepare = _click_webhook(client, order, payment, "0")
    enqueued.clear()
    monkeypatch.setitem(app.config, "TESTING", False)
    _click_webhook(client, order, payment, "1", merchant_prepare_id=str(prepare["merchant_prepare_id"]))
    monkeypatch.setitem(app.config, "TESTING", True)

    db.session.expire_all()
    assert Payment.query.filter_by(order_id=order.id).one().status == PaymentStatus.COMPLETED
    assert _receipt(order.id)["status"] == FiscalizationStatus.PENDING
    assert _fiscal_publishes(enqueued) == [
        ("business_app.tasks.payment_tasks.process_click_fiscalization_task", (payment.id,), {})
    ]
