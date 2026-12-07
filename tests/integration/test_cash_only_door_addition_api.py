"""Door additions to a non-cash order and its filed Click receipt (spec 2026-11-18 §6.5 W5 and W9).

W5: the admin's Edit items may add a cash-only product (a pump) to a non-cash order, or raise one, only when
`door_cash_addition_allowed(order)`: the order's Click receipt record is COMPLETED. It reads that record and never
`payment.status`. Otherwise the plan is blocked with `cash_only_needs_cash_order: <names>` and the remedy (a separate
cash order) is published beside it. An allowed addition is money owed on the Click payment (an open receivable), which
the driver collects at the door in cash; it is never fiscalized.

W9: `queue_click_fiscalization` never re-queues a filed Click receipt (`click_receipt_filed`, the one definition
`door_cash_addition_allowed` reads too) and never rewrites a COMPLETED record to NOT_REQUIRED; a business-account
COMPLETED record is not a Click receipt, so Click money paid after a move to Click is still queued; once that Click
receipt is filed the record's provider is `click` (decision batch 2026-12-02, B5), so it is kept. The admin's forced
re-file (`POST /admin/payments/<id>/fiscalization/retry`, `force=True`) refuses an order holding a cash-only line.

Driven through the routes the apps call, with the bodies they send: the admin's Edit items preview and apply
(`Orders.js`), the staff bot's Delivered (`StaffAPIClient.delivery_status_body`), the admin's Retry fiscalization.
Celery publishes are recorded; the Click gateway is never reached (the root conftest blocks HTTP).
"""

import inspect
from decimal import Decimal
from unittest.mock import Mock

import pytest

from business_app.models.order import Order, OrderItem, OrderItemMarkingCodeAllocation
from business_app.models.payment import CashCollectionEvent, Payment, PaymentFiscalization
from business_app.models.product import ProductFiscalProfile, ProductMarkingCode
from business_app.models.van_stock import StockMovement
from business_app.services.click_payment_provider_service import ClickPaymentProviderService
from business_app.services.payment_fiscalization_service import PaymentFiscalizationService
from business_app.services.payment_service import PaymentService
from business_app.tasks.payment_tasks import process_click_fiscalization_task
from shared.enums import (
    DeliveryStatus,
    FiscalizationStatus,
    MarkingCodeLedgerEventType,
    MarkingCodeStatus,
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
        "additional_charge": float(PUMP_PRICE),
        "prepayment_credit_applied": 0.0,
        "additional_cash_required": float(PUMP_PRICE),
        "balance_returned": 0.0,
        "balance_spent": 0.0,
        "balance_gained": 0.0,
        "prepayment_amount": 0.0,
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


def _delivered_click_order_unfiled(db, water, *lines):
    """A Click order, paid, its receipt queued but not filed, that the driver has delivered."""
    return _non_cash_order(
        db, [(water, 2), *lines], receipt=FiscalizationStatus.PENDING, status=OrderStatus.DELIVERED
    )


def test_a_raised_pump_after_delivery_is_refused_once(client, db, admin_claim_headers, water, pump, at_the_door):
    """O20: the pump is refused by `accessory_after_delivery` alone: no second W5 refusal, no remedy warning."""
    order = _delivered_click_order_unfiled(db, water)
    body = _body((water, 2), (pump, 1))

    preview = _preview(client, admin_claim_headers, order, body)
    assert preview["blocking_reasons"] == ["accessory_after_delivery"]
    assert REMEDY not in preview["warnings"]
    assert not any(w.startswith("cash_only_needs_cash_order") for w in preview["warnings"])

    response = _apply(client, admin_claim_headers, order, body)
    assert response.status_code == 400
    assert response.get_json()["data"]["error_code"] == "ORDER_EDIT_BLOCKED"
    assert response.get_json()["errors"] == ["accessory_after_delivery"]
    db.session.expire_all()
    assert _quantities(order.id) == {water.id: 2}


def test_a_raised_pump_line_after_delivery_is_refused_once(client, db, admin_claim_headers, water, pump, at_the_door):
    """The same for a pump line that already exists and is raised by one."""
    order = _delivered_click_order_unfiled(db, water, (pump, 1))

    preview = _preview(client, admin_claim_headers, order, _body((water, 2), (pump, 2)))
    assert preview["blocking_reasons"] == ["accessory_after_delivery"]
    assert REMEDY not in preview["warnings"]


def test_a_raised_pump_before_delivery_keeps_w5(client, db, admin_claim_headers, water, pump, at_the_door):
    order = _non_cash_order(db, [(water, 2)], receipt=FiscalizationStatus.PENDING)
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)

    preview = _preview(client, admin_claim_headers, order, _body((water, 2), (pump, 1)))

    assert preview["blocking_reasons"] == [f"cash_only_needs_cash_order: {pump.name}"]
    assert REMEDY in preview["warnings"]


def test_a_cash_only_water_raised_after_delivery_keeps_w5(client, db, admin_claim_headers, water, pump, at_the_door):
    """Q2: a cash-only product that is not an accessory is not refused by `accessory_after_delivery`, so W5 still
    judges it (a Click receipt that is not filed yet must not take it)."""
    cash_water = ten_litre(db, trip_category(db), counted=False)
    cash_water.name = "Cash-only water"
    cash_water.cash_only = True
    db.session.commit()
    order = _delivered_click_order_unfiled(db, water)

    preview = _preview(client, admin_claim_headers, order, _body((water, 2), (cash_water, 1)))

    assert preview["blocking_reasons"] == ["cash_only_needs_cash_order: Cash-only water"]
    assert REMEDY in preview["warnings"]
    response = _apply(client, admin_claim_headers, order, _body((water, 2), (cash_water, 1)))
    assert response.status_code == 400
    assert response.get_json()["errors"] == ["cash_only_needs_cash_order: Cash-only water"]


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


@pytest.fixture
def click_fiscal_api(monkeypatch):
    """The Click fiscal API (external I/O): every filing it receives, as `(payment id, Click payment id in the
    payload)`. It answers with receipt R-1; the Click payment id resolves to 990001."""
    filings = []

    def fiscalize_payment(self, payment, payload):
        filings.append((payment.id, payload["payment_id"]))
        return {"status": "submitted", "receipt_id": "R-1", "receipt_url": "https://q"}

    def resolve_click_payment_id(self, payment):
        return 990001

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", fiscalize_payment)
    monkeypatch.setattr(ClickPaymentProviderService, "resolve_click_payment_id", resolve_click_payment_id)
    return filings


def _business_account_order_moved_to_click_and_paid(client, app, db, admin_claim_headers, water, enqueued, monkeypatch):
    """A business-account order whose marking codes were consumed (its record COMPLETED, provider
    `business_account`), moved to Click by the admin and paid by Click. The Click completion's publish is left in
    `enqueued`. Returns `(order, payment)`."""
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
    return db.session.get(Order, order.id), Payment.query.filter_by(order_id=order.id).one()


def _run_the_published_filing(enqueued, payment):
    """Run the one published filing the way the Celery worker does (its task, its arguments)."""
    assert _fiscal_publishes(enqueued) == [
        ("business_app.tasks.payment_tasks.process_click_fiscalization_task", (payment.id,), {})
    ]
    [(_name, args, kwargs)] = _fiscal_publishes(enqueued)
    enqueued.clear()
    process_click_fiscalization_task(*args, **kwargs)


def test_a_business_account_record_is_not_a_filed_click_receipt_so_click_money_is_queued(
    client, app, db, matrix_app, admin_claim_headers, water, enqueued, monkeypatch
):
    """A business-account order whose marking codes were consumed (its record COMPLETED, provider
    `business_account`) is moved to Click by the admin and paid by Click: the Click money gets its receipt queued,
    exactly as before W9. Only a filed CLICK receipt is kept (`click_receipt_filed`)."""
    order, payment = _business_account_order_moved_to_click_and_paid(
        client, app, db, admin_claim_headers, water, enqueued, monkeypatch
    )

    assert payment.status == PaymentStatus.COMPLETED
    assert _receipt(order.id)["status"] == FiscalizationStatus.PENDING
    assert _fiscal_publishes(enqueued) == [
        ("business_app.tasks.payment_tasks.process_click_fiscalization_task", (payment.id,), {})
    ]


def test_a_filed_click_receipt_is_recorded_as_click_and_never_filed_again(
    client,
    app,
    db,
    matrix_app,
    admin_claim_headers,
    water,
    pump,
    at_the_door,
    enqueued,
    refiles,
    click_fiscal_api,
    monkeypatch,
):
    """B5 (decision batch 2026-12-02 §3): once the Click receipt is filed for the money paid after the move from
    business account, Click is the record's provider. So the receipt is never filed a second time, and a cash-only
    product may be added at the door."""
    order, payment = _business_account_order_moved_to_click_and_paid(
        client, app, db, admin_claim_headers, water, enqueued, monkeypatch
    )

    _run_the_published_filing(enqueued, payment)

    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=payment.id).one()
    assert (record.status, record.provider_name, record.provider_receipt_id, record.provider_receipt_url) == (
        FiscalizationStatus.COMPLETED,
        "click",
        "R-1",
        "https://q",
    )
    assert PaymentFiscalizationService.click_receipt_filed(record) is True
    assert click_fiscal_api == [(payment.id, 990001)]
    filed = _receipt(order.id)

    # Every requeue caller that goes straight to the queue (Case C, the cash re-complete, the method edit) keeps it.
    refiles.clear()
    PaymentFiscalizationService().queue_click_fiscalization(payment.id)
    db.session.commit()
    db.session.expire_all()
    assert _receipt(order.id) == filed
    assert "process_click_fiscalization" not in [name for name, *_ in refiles]
    assert _fiscal_publishes(enqueued) == []

    # The reconcile and the late accept go through PaymentService, which always publishes the filing task; the
    # worker running it files nothing: the Click fiscal API is not called a second time.
    monkeypatch.setitem(app.config, "TESTING", False)
    PaymentService().queue_click_fiscalization(payment.id)
    monkeypatch.setitem(app.config, "TESTING", True)
    _run_the_published_filing(enqueued, payment)
    db.session.expire_all()
    assert _receipt(order.id) == filed
    assert click_fiscal_api == [(payment.id, 990001)]

    # The office may now add a pump at the door (W5 reads the same record).
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    preview = _preview(client, admin_claim_headers, order, _body((water, 2), (pump, 1)))
    assert preview["blocking_reasons"] == []
    assert REMEDY not in preview["warnings"]


def test_a_failed_click_filing_keeps_the_business_account_provider(
    client, app, db, matrix_app, admin_claim_headers, water, enqueued, monkeypatch
):
    """Only a filed Click receipt makes Click the provider: a failed filing keeps `business_account`, so the record is
    not a filed Click receipt and the next attempt still files one."""
    order, payment = _business_account_order_moved_to_click_and_paid(
        client, app, db, admin_claim_headers, water, enqueued, monkeypatch
    )
    attempts = []

    def fiscalize_payment(self, payment, payload):
        attempts.append((payment.id, payload["payment_id"]))
        raise RuntimeError("Click fiscal API timed out")

    def resolve_click_payment_id(self, payment):
        return 990001

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", fiscalize_payment)
    monkeypatch.setattr(ClickPaymentProviderService, "resolve_click_payment_id", resolve_click_payment_id)

    # The worker runs the published filing; the Click fiscal API fails, the attempt is recorded FAILED (for the retry).
    with pytest.raises(RuntimeError, match="Click fiscal API timed out"):
        _run_the_published_filing(enqueued, payment)

    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=payment.id).one()
    assert (record.status, record.provider_name) == (FiscalizationStatus.FAILED, "business_account")
    assert PaymentFiscalizationService.click_receipt_filed(record) is False
    assert attempts == [(payment.id, 990001)]


def test_a_click_filing_on_a_business_account_record_stamps_its_used_codes_click(
    app, db, matrix_app, enqueued, click_fiscal_api, monkeypatch
):
    """The record's provider becomes `click` BEFORE the filing marks its marking codes used, so the USED ledger rows
    the filing writes read `click` with the Click receipt id (B5). A record still labelled `business_account` (moved
    from business account, queued for its Click receipt) and one available code for its marked water line."""
    coded = ten_litre(db, trip_category(db), counted=False)
    db.session.add_all(
        [
            ProductFiscalProfile(
                product_id=coded.id,
                spic="SPIC-B5",
                package_code="PACK-B5",
                units="1",
                vat_percent=Decimal("12.00"),
                fiscalization_enabled=True,
                requires_marking_codes=True,
            ),
            ProductMarkingCode(product_id=coded.id, code="B5-CODE-1", status=MarkingCodeStatus.AVAILABLE),
        ]
    )
    db.session.commit()
    order = _non_cash_order(db, [(coded, 1)], receipt=FiscalizationStatus.PENDING, receipt_provider="business_account")
    payment = Payment.query.filter_by(order_id=order.id).one()
    # The Tax Committee is external I/O; its utilisation step is switched off by its own setting.
    monkeypatch.setitem(app.config, "TAX_COMMITTEE_UTILISATION_ENABLED", False)

    process_click_fiscalization_task(payment.id)

    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=payment.id).one()
    assert (record.status, record.provider_name, record.provider_receipt_id) == (
        FiscalizationStatus.COMPLETED,
        "click",
        "R-1",
    )
    code = ProductMarkingCode.query.filter_by(code="B5-CODE-1").one()
    assert code.status == MarkingCodeStatus.USED
    used = OrderItemMarkingCodeAllocation.query.filter_by(
        payment_id=payment.id, action=MarkingCodeLedgerEventType.USED
    ).all()
    assert [(row.product_marking_code_id, row.payment_fiscalization_id, row.event_metadata) for row in used] == [
        (code.id, record.id, {"provider_name": "click", "provider_receipt_id": "R-1"})
    ]
    assert click_fiscal_api == [(payment.id, 990001)]


def test_a_forced_retry_from_the_admin_page_relabels_the_business_account_record_click(
    client,
    app,
    db,
    matrix_app,
    admin_user,
    admin_claim_headers,
    water,
    enqueued,
    refiles,
    click_fiscal_api,
    monkeypatch,
):
    """B5 through the admin's Retry fiscalization (A3-10): a business-account order moved to Click and paid by Click,
    whose queued filing failed (the record still `business_account`). The Retry button
    (`POST /admin/payments/<id>/fiscalization/retry`) files the Click receipt in the request itself, forced, and the
    record becomes Click's."""
    order, payment = _business_account_order_moved_to_click_and_paid(
        client, app, db, admin_claim_headers, water, enqueued, monkeypatch
    )
    files_a_receipt = ClickPaymentProviderService.fiscalize_payment  # `click_fiscal_api`'s answer: receipt R-1

    def timed_out(self, payment, payload):
        raise RuntimeError("Click fiscal API timed out")

    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", timed_out)
    with pytest.raises(RuntimeError, match="Click fiscal API timed out"):
        _run_the_published_filing(enqueued, payment)
    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=payment.id).one()
    assert (record.status, record.provider_name) == (FiscalizationStatus.FAILED, "business_account")
    monkeypatch.setattr(ClickPaymentProviderService, "fiscalize_payment", files_a_receipt)
    refiles.clear()

    response = client.post(RETRY_FISCALIZATION.format(payment.id), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    assert [call for call in refiles if call[0] == "process_click_fiscalization"] == [
        ("process_click_fiscalization", payment.id, {"force": True, "actor_user_id": str(admin_user.id)})
    ]
    assert _fiscal_publishes(enqueued) == []  # filed in the request, not queued
    assert click_fiscal_api == [(payment.id, 990001)]
    assert response.get_json()["data"]["fiscalization"]["provider_name"] == "click"
    db.session.expire_all()
    record = PaymentFiscalization.query.filter_by(payment_id=payment.id).one()
    assert (record.status, record.provider_name, record.provider_receipt_id) == (
        FiscalizationStatus.COMPLETED,
        "click",
        "R-1",
    )


# --------------------------------------------------------------------------- #
# Rule 3: a grown card order's extra is paid from the balance first
# (owner rules 2, 3, 5; plan 2026-12-03-b4-rework Task 17)
# --------------------------------------------------------------------------- #
#
# A Click order of 2 waters (15 000 each), paid 30 000, its receipt filed, OUT_FOR_DELIVERY with Aziz at the door.
# The office adds a third water: the 15 000 extra is a cash amount, paid from the customer's balance as far as it
# goes; the rest is collected at the door. The paid card part and its receipt are never touched.

WATER_PRICE = Decimal("15000.00")


@pytest.fixture
def water15(db, water):
    """The section's water, at 15 000 a unit."""
    water.base_price = WATER_PRICE
    db.session.commit()
    return water


def _grown_world(db, water, driver, *, method=PaymentMethod.CLICK, receipt=FiscalizationStatus.COMPLETED, paid=True):
    """The section's order (2 waters, paid 30 000 on `method` unless `paid` is False) and its delivery, the driver at
    the door. Returns `(order, delivery)`."""
    order = _non_cash_order(db, [(water, 2)], method=method, receipt=receipt, paid=paid)
    return order, delivery_for(db, order, driver, DeliveryStatus.ARRIVED)


def _money(order_id):
    """`(rail, status, amount, amount_collected, outstanding_amount)` of the order's payment."""
    db_payment = Payment.query.filter_by(order_id=order_id).one()
    return (
        db_payment.payment_method,
        db_payment.status,
        db_payment.amount,
        db_payment.amount_collected,
        db_payment.outstanding_amount,
    )


def _live_allocations(order_id):
    """The live allocations on the order's payment: `(event id, mode, amount)`, oldest first."""
    from business_app.models.payment import CashCollectionAllocation

    payment = Payment.query.filter_by(order_id=order_id).one()
    return [
        (a.cash_collection_event_id, a.allocation_mode, a.allocated_amount)
        for a in CashCollectionAllocation.query.filter_by(payment_id=payment.id, reversed_at=None).order_by(
            CashCollectionAllocation.id
        )
    ]


def _cash_summary_of_last_edit(order_id):
    from business_app.models.order import OrderEditHistory

    row = OrderEditHistory.query.filter_by(order_id=order_id).order_by(OrderEditHistory.id.desc()).first()
    return row.diff["cascade_summary"]["cash"]


FOUR = ("action", "additional_charge", "prepayment_credit_applied", "additional_cash_required")


def _grow_by_one_with_balance(client, db, headers, order, water, customer_balance):
    """SETUP shared by the follow-on tests (test 1's steps): `customer_balance` paid at the office, then the office
    adds a third water through the Edit items apply. Returns the credit event's id."""
    from tests.integration._prepayment_payout_helpers import credit

    event_id = credit(client, headers, order.user_id, customer_balance)
    response = _apply(client, headers, order, _body((water, 3)))
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    return event_id


def _trip_cash(driver_id):
    """The driver's cash across his sessions, as the reconciliation screens read it
    (`DriverReconciliationService.cash_figures(session).gross`)."""
    from business_app.models.payment import DriverCashSession
    from business_app.services.driver_reconciliation_service import DriverReconciliationService

    service = DriverReconciliationService()
    return sum(
        (service.cash_figures(row).gross for row in DriverCashSession.query.filter_by(driver_user_id=driver_id)),
        Decimal("0.00"),
    )


def _driver_total(driver):
    """The driver's cash count the admin reads (`DeliveryPerson.total_cash_collected`)."""
    from business_app.models.delivery import DeliveryPerson

    db_row = DeliveryPerson.query.filter_by(user_id=driver.id).one()
    return Decimal(str(db_row.total_cash_collected or 0))


def test_a_grown_click_order_takes_the_extra_from_the_balance_and_keeps_its_receipt(
    client, db, admin_claim_headers, water15, at_the_door, enqueued
):
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door)
    filed = _receipt(order.id)
    event_id = credit(client, admin_claim_headers, order.user_id, 10000)
    enqueued.clear()

    preview = _preview(client, admin_claim_headers, order, _body((water15, 3)))
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == {
        "action": "partially_covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 10000.0,
        "additional_cash_required": 5000.0,
    }

    response = _apply(client, admin_claim_headers, order, _body((water15, 3)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("45000.00"),
        Decimal("40000.00"),
        Decimal("5000.00"),
    )
    assert _live_allocations(order.id) == [(event_id, "prepaid_credit", Decimal("10000.00"))]
    assert balance(order.user_id) == Decimal("0.00")
    assert _receipt(order.id) == filed
    assert _fiscal_publishes(enqueued) == []
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in FOUR} == {
        "action": "partially_covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 10000.0,
        "additional_cash_required": 5000.0,
    }


def test_a_balance_that_covers_the_extra_completes_the_click_payment(
    client, db, admin_claim_headers, admin_user, water15, at_the_door, enqueued
):
    """The office's cash credit has a recorder (the admin) and banknotes behind it, so the completed Click payment
    names that admin, as every rail does for the money that completed it (ARCH-006, `completion_stamp`); it is not
    gateway money, so it is not settled from the balance (rule 7 is the gateway flows only, N1)."""
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door)
    filed = _receipt(order.id)
    credit(client, admin_claim_headers, order.user_id, 25000)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 3)))
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 15000.0,
        "additional_cash_required": 0.0,
    }
    response = _apply(client, admin_claim_headers, order, _body((water15, 3)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    payment = Payment.query.filter_by(order_id=order.id).one()
    assert (payment.collected_by, payment.settled_from_balance) == (admin_user.id, False)
    assert db.session.get(Order, order.id).is_paid is True
    assert balance(order.user_id) == Decimal("10000.00")
    assert _receipt(order.id) == filed
    assert _cash_summary_of_last_edit(order.id)["action"] == "covered_by_prepayment_credit"


def test_the_driver_collects_only_what_the_balance_did_not_cover(
    client, app, db, admin_claim_headers, admin_user, water15, at_the_door, enqueued
):
    """Review Focus 1: after the balance paid 10 000 of the extra, the driver takes only the 5 000 left. His cash
    shows exactly those banknotes (his door event, his session gross) and nothing of the balance. The payment's
    collector stamp is `completion_stamp`'s (final review M1): his door cash completed the payment and names him, so
    he is its collector, as before the rework, not the admin who recorded the office cash earlier."""
    order, delivery = _grown_world(db, water15, at_the_door)
    filed = _receipt(order.id)
    _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    gross_before = _trip_cash(at_the_door.id)
    total_before = _driver_total(at_the_door)

    response = _bot_delivered(client, app, delivery, at_the_door, 5000)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert Payment.query.filter_by(order_id=order.id).one().collected_by == at_the_door.id
    assert [
        event.amount
        for event in CashCollectionEvent.query.filter_by(
            order_id=order.id, collector_user_id=at_the_door.id, source="delivery_completion"
        ).order_by(CashCollectionEvent.id)
    ] == [Decimal("5000.00")]
    assert _trip_cash(at_the_door.id) - gross_before == Decimal("5000.00")
    assert _driver_total(at_the_door) - total_before == Decimal("5000.00")
    assert _receipt(order.id) == filed
    assert _fiscal_publishes(enqueued) == []


def test_a_pending_click_order_never_takes_the_balance(client, db, admin_claim_headers, water15, at_the_door):
    """Rule 2: a Click payment still waiting for its gateway is never paid by other money."""
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door, paid=False, receipt=None)
    credit(client, admin_claim_headers, order.user_id, 10000)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 3)))
    assert preview["cascade_summary"]["payment"]["action"] == "totals_only"
    response = _apply(client, admin_claim_headers, order, _body((water15, 3)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PENDING,
        Decimal("45000.00"),
        Decimal("0.00"),
        Decimal("45000.00"),
    )
    assert _live_allocations(order.id) == []
    assert balance(order.user_id) == Decimal("10000.00")


def test_a_second_edit_up_takes_the_new_extra_from_the_balance(
    client, db, admin_claim_headers, water15, at_the_door
):
    """The grown order (owing 5 000) grows again; the customer has paid 20 000 more at the office. The extra is the
    15 000 of the new water plus the 5 000 still owed, all of it paid from the balance."""
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door)
    _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    credit(client, admin_claim_headers, order.user_id, 20000)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 4)))
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 20000.0,
        "prepayment_credit_applied": 20000.0,
        "additional_cash_required": 0.0,
    }
    response = _apply(client, admin_claim_headers, order, _body((water15, 4)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("0.00")
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in FOUR} == {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 20000.0,
        "prepayment_credit_applied": 20000.0,
        "additional_cash_required": 0.0,
    }


def _order_edit_refunds(order_id):
    return [
        event.amount
        for event in CashCollectionEvent.query.filter_by(order_id=order_id).order_by(CashCollectionEvent.id)
        if (event.proof_data or {}).get("flow") == "order_edit_refund"
    ]


def test_an_edit_that_shrinks_back_returns_the_balance_by_its_own_road(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Review Focus 5: the balance that paid the extra goes back to its own credit event (its flow and key kept), the
    card part stays paid, and no refund is minted: nothing the card paid is handed back."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _grown_world(db, water15, at_the_door)
    event_id = _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    event = db.session.get(CashCollectionEvent, event_id)
    identity = (event.proof_data, event.idempotency_key)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    payment_summary = preview["cascade_summary"]["payment"]
    assert (
        payment_summary["action"],
        payment_summary["balance_returned"],
        payment_summary["prepayment_amount"],
    ) == ("create_prepayment_credit", 10000.0, 10000.0)
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("30000.00"),
        Decimal("30000.00"),
        Decimal("0.00"),
    )
    assert db.session.get(Order, order.id).is_paid is True
    event = db.session.get(CashCollectionEvent, event_id)
    assert (event.unapplied_amount, (event.proof_data, event.idempotency_key)) == (Decimal("10000.00"), identity)
    assert _live_allocations(order.id) == []
    assert _order_edit_refunds(order.id) == []
    assert balance(order.user_id) == Decimal("10000.00")


def test_an_edit_that_shrinks_back_returns_the_balance_by_its_own_road_below_the_card_part(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Shrunk below what the card paid: the balance goes back to its own event, and only the card overpay (15 000)
    becomes an order-edit refund."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _grown_world(db, water15, at_the_door)
    event_id = _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 1)))
    payment_summary = preview["cascade_summary"]["payment"]
    assert (
        payment_summary["action"],
        payment_summary["balance_returned"],
        payment_summary["prepayment_amount"],
    ) == ("create_prepayment_credit", 10000.0, 25000.0)
    response = _apply(client, admin_claim_headers, order, _body((water15, 1)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("30000.00"),
        Decimal("30000.00"),
        Decimal("0.00"),
    )
    assert db.session.get(CashCollectionEvent, event_id).unapplied_amount == Decimal("10000.00")
    assert _order_edit_refunds(order.id) == [Decimal("15000.00")]
    assert balance(order.user_id) == Decimal("25000.00")


def test_a_paid_order_edited_down_twice_refunds_each_step_once(client, db, admin_claim_headers, water15, at_the_door):
    """A paid order keeps its payment at what the card took after an edit down (audit). A second edit down refunds
    only its own step, never again the first one's."""
    from tests.integration._prepayment_payout_helpers import balance

    order = _non_cash_order(db, [(water15, 3)])
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)

    assert _apply(client, admin_claim_headers, order, _body((water15, 2))).status_code == 200
    preview = _preview(client, admin_claim_headers, order, _body((water15, 1)))
    assert preview["cascade_summary"]["payment"]["prepayment_amount"] == 15000.0
    assert _apply(client, admin_claim_headers, order, _body((water15, 1))).status_code == 200

    db.session.expire_all()
    assert _order_edit_refunds(order.id) == [Decimal("15000.00"), Decimal("15000.00")]
    assert balance(order.user_id) == Decimal("30000.00")
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )


PAID_EDIT_MONEY_KEYS = (
    "additional_charge",
    "prepayment_credit_applied",
    "additional_cash_required",
    "balance_returned",
    "balance_spent",
    "balance_gained",
    "prepayment_amount",
)


def test_a_click_order_grown_with_no_balance_then_edited_below_its_paid_part_credits_the_balance(
    client, db, matrix_app, no_fiscalization, admin_claim_headers, water15, at_the_door, monkeypatch
):
    """Final review A-I1. The customer pays a 2-water Click order on the real Click webhook; the office adds a third
    water at the door with no balance (the extra stays owed); then edits it down to 1 water, below what the card paid.
    The preview promises a credit of the card overpay. The apply re-prices the payment BEFORE it posts the refund, so
    the refund finds nothing owed on its own order: it lands on the customer's balance (unapplied, no allocation on
    the order's own payment) and the apply's money is the preview's."""
    from tests.integration._prepayment_payout_helpers import balance
    from tests.integration.test_payment_confirmation_one_per_payment import _pay_by_click

    monkeypatch.setattr("business_app.utils.bot_webhook.trigger_bot_webhook", lambda *a, **k: {"success": True})
    price = Decimal(str(water15.base_price))
    order, _delivery = _grown_world(db, water15, at_the_door, paid=False, receipt=None)
    _pay_by_click(client, order, "a-i1-grown-down")
    db.session.expire_all()
    assert _money(order.id) == (PaymentMethod.CLICK, PaymentStatus.COMPLETED, 2 * price, 2 * price, Decimal("0.00"))
    grown = _apply(client, admin_claim_headers, order, _body((water15, 3)))
    assert grown.status_code == 200, grown.get_json()
    db.session.expire_all()
    assert _money(order.id) == (PaymentMethod.CLICK, PaymentStatus.PARTIALLY_PAID, 3 * price, 2 * price, price)
    assert balance(order.user_id) == Decimal("0.00")

    preview = _preview(client, admin_claim_headers, order, _body((water15, 1)))["cascade_summary"]["payment"]
    assert (preview["action"], preview["prepayment_amount"]) == ("create_prepayment_credit", float(price))
    response = _apply(client, admin_claim_headers, order, _body((water15, 1)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    applied = _cash_summary_of_last_edit(order.id)
    assert applied["action"] == "prepayment_created"
    assert {key: applied[key] for key in PAID_EDIT_MONEY_KEYS} == {key: preview[key] for key in PAID_EDIT_MONEY_KEYS}
    assert _money(order.id) == (PaymentMethod.CLICK, PaymentStatus.COMPLETED, 2 * price, 2 * price, Decimal("0.00"))
    assert balance(order.user_id) == Decimal(str(preview["prepayment_amount"]))
    [refund] = [
        event
        for event in CashCollectionEvent.query.filter_by(order_id=order.id)
        if (event.proof_data or {}).get("flow") == "order_edit_refund"
    ]
    assert (refund.amount, refund.unapplied_amount) == (price, price)
    assert _live_allocations(order.id) == []


def test_the_original_click_complete_replayed_after_the_growth_changes_nothing(
    client, db, matrix_app, admin_claim_headers, water15, at_the_door
):
    """Review Focus 2: Click's COMPLETE of the paid transaction, replayed after the order grew, carries the old
    amount and is refused (-2); a new PREPARE is refused too. The balance allocation on the extra survives."""
    from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form

    order, _delivery = _grown_world(db, water15, at_the_door)
    event_id = _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    payment = Payment.query.filter_by(order_id=order.id).one()

    def click(action, amount):
        form = make_click_webhook_form(
            action=action,
            click_trans_id=payment.provider_transaction_id,
            merchant_trans_id=order.order_number,
            amount=amount,
            secret_key=TEST_CLICK_SHOP_SECRET_KEY,
            merchant_prepare_id=str(payment.id) if action == "1" else None,
            click_paydoc_id="w17-paydoc-1" if action == "1" else None,
        )
        response = client.post(WEBHOOK_CLICK, data=form, content_type="application/x-www-form-urlencoded")
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()

    assert click("1", "30000")["error"] == -2
    assert click("0", "15000")["error"] != 0

    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("45000.00"),
        Decimal("40000.00"),
        Decimal("5000.00"),
    )
    assert _live_allocations(order.id) == [(event_id, "prepaid_credit", Decimal("10000.00"))]


def test_a_grown_payme_order_takes_the_extra_from_the_balance(client, db, admin_claim_headers, water15, at_the_door):
    """Rule 5 (owner Q2): Payme is a card rail like Click."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _grown_world(db, water15, at_the_door, method=PaymentMethod.PAYME, receipt=None)
    event_id = _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)

    assert _money(order.id) == (
        PaymentMethod.PAYME,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("45000.00"),
        Decimal("40000.00"),
        Decimal("5000.00"),
    )
    assert _live_allocations(order.id) == [(event_id, "prepaid_credit", Decimal("10000.00"))]
    assert balance(order.user_id) == Decimal("0.00")


def test_a_grown_business_account_order_is_not_paid_from_the_balance(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Owner Q1: a business-account order's extra stays on its contract; the customer's balance never pays it."""
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door, method=PaymentMethod.BUSINESS_ACCOUNT, receipt=None)
    credit(client, admin_claim_headers, order.user_id, 10000)

    preview = _preview(client, admin_claim_headers, order, _body((water15, 3)))
    assert preview["cascade_summary"]["payment"]["action"] == "manual_cash_collection_required"
    response = _apply(client, admin_claim_headers, order, _body((water15, 3)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.BUSINESS_ACCOUNT,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("45000.00"),
        Decimal("30000.00"),
        Decimal("15000.00"),
    )
    assert _live_allocations(order.id) == []
    assert balance(order.user_id) == Decimal("10000.00")


def test_a_same_total_swap_on_a_grown_order_pays_its_extra_from_new_balance_and_says_so(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Review Important 1: the grown order still owes 5 000; the customer since paid 3 000 at the office. The admin
    swaps one water for another product of the same price, so the total does not move. The apply pays 3 000 of the
    extra from that balance, and the preview, the applied money and the history summary all say exactly that."""
    from tests.integration._prepayment_payout_helpers import balance, credit

    order, _delivery = _grown_world(db, water15, at_the_door)
    _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    event_id = credit(client, admin_claim_headers, order.user_id, 3000)
    other = ten_litre(db, trip_category(db), counted=False)
    other.name = "10 Litr suv (gazli)"
    other.base_price = WATER_PRICE
    db.session.commit()
    body = _body((water15, 2), (other, 1))

    preview = _preview(client, admin_claim_headers, order, body)
    assert preview["cascade_summary"]["payment"]["total_delta"] == 0.0
    expected = {
        "action": "partially_covered_by_prepayment_credit",
        "additional_charge": 5000.0,
        "prepayment_credit_applied": 3000.0,
        "additional_cash_required": 2000.0,
    }
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == expected
    response = _apply(client, admin_claim_headers, order, body)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("45000.00"),
        Decimal("43000.00"),
        Decimal("2000.00"),
    )
    assert _live_allocations(order.id)[-1] == (event_id, "prepaid_credit", Decimal("3000.00"))
    assert balance(order.user_id) == Decimal("0.00")
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in FOUR} == expected


# --------------------------------------------------------------------------- #
# O6: an edit up after an edit down is billed (spec 2026-12-04 §3). The order subtracts the refund credit it already
# gave back (`rebooked`), so the extra is what the new total needs over the money still paying for the order.
# --------------------------------------------------------------------------- #


def _three_waters_by_click_edited_to_one(client, db, headers, water, driver):
    """A Click order of 3 waters paid 45 000 at the door with `driver`, edited down to 1: the 30 000 goes back to the
    customer's balance as an order-edit refund and the payment keeps what the card took (45 000/45 000)."""
    from tests.integration._prepayment_payout_helpers import balance

    order = _non_cash_order(db, [(water, 3)])
    delivery = delivery_for(db, order, driver, DeliveryStatus.ARRIVED)
    assert _apply(client, headers, order, _body((water, 1))).status_code == 200
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("30000.00")
    return order, delivery


def test_an_edit_up_after_an_edit_down_is_covered_from_the_refund_credit(
    client, db, admin_claim_headers, water15, at_the_door
):
    """3 waters by Click (45 000), edited to 1, then to 2. The second edit's extra is 15 000 (the order already gave
    30 000 back), paid from that refund credit: the payment is 60 000/60 000 and the balance 15 000. Net money for the
    order: 45 000 card - 30 000 credit + 15 000 balance = 30 000, its total. The preview, the apply and the history
    summary name the same figures."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)
    expected = {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 15000.0,
        "additional_cash_required": 0.0,
    }

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == expected
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    assert {key: response.get_json()["data"]["cascade_summary"]["cash"][key] for key in FOUR} == expected
    db.session.expire_all()
    summary = _cash_summary_of_last_edit(order.id)
    assert {key: summary[key] for key in FOUR} == expected
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert db.session.get(Order, order.id).is_paid is True
    assert _order_edit_refunds(order.id) == [Decimal("30000.00")]
    assert balance(order.user_id) == Decimal("15000.00")


def test_an_edit_up_after_an_edit_down_with_the_credit_spent_the_driver_collects_it(
    client, app, db, admin_claim_headers, water15, at_the_door
):
    """The refund credit was paid out at the office before the edit up, so nothing covers the 15 000 extra: it is
    left to collect at the door, and the driver's Delivered with 15 000 in cash completes the payment."""
    from tests.integration._prepayment_payout_helpers import balance, return_office

    order, delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)
    return_office(client, admin_claim_headers, order.user_id, amount=30000)
    assert balance(order.user_id) == Decimal("0.00")
    expected = {
        "action": "additional_cash_collection_required",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 0.0,
        "additional_cash_required": 15000.0,
    }

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == {
        **expected,
        "action": "manual_cash_collection_required",
    }
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in FOUR} == expected
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("60000.00"),
        Decimal("45000.00"),
        Decimal("15000.00"),
    )

    response = _bot_delivered(client, app, delivery, at_the_door, 15000)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("0.00")


def test_an_edit_up_after_an_edit_down_of_a_delivered_order_is_a_debt(
    client, app, db, admin_claim_headers, water15, at_the_door
):
    """The order was delivered (the driver took nothing: the card paid it all), then edited down to 1, the 30 000
    credit was paid out at the office, and then the order was edited up to 2. The 15 000 extra is an open ledger
    receivable: the customer owes it."""
    from business_app.utils.payment_projection import is_ledger_receivable, net_open_receivable_amount
    from tests.integration._prepayment_payout_helpers import return_office

    order = _non_cash_order(db, [(water15, 3)])
    delivery = delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    response = _bot_delivered(client, app, delivery, at_the_door, 0)
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == OrderStatus.DELIVERED
    assert _apply(client, admin_claim_headers, order, _body((water15, 1))).status_code == 200
    return_office(client, admin_claim_headers, order.user_id, amount=30000)

    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("60000.00"),
        Decimal("45000.00"),
        Decimal("15000.00"),
    )
    payment = Payment.query.filter_by(order_id=order.id).one()
    assert is_ledger_receivable(payment) is True
    assert net_open_receivable_amount(payment) == Decimal("15000.00")


def test_a_third_edit_down_never_credits_twice(client, db, admin_claim_headers, water15, at_the_door):
    """3 waters by Click (45 000), edited to 1, to 3 and to 2. The edit to 3 covers its 30 000 extra from the refund
    credit; the edit to 2 hands that 30 000 back and re-covers 15 000 from it, and no second refund is minted. Net
    money for the order: 45 000 card - 30 000 refund + 15 000 balance = 30 000, the final total."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)

    assert _apply(client, admin_claim_headers, order, _body((water15, 3))).status_code == 200
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("75000.00"),
        Decimal("75000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("0.00")

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("15000.00")
    assert _order_edit_refunds(order.id) == [Decimal("30000.00")]
    expected = {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 15000.0,
        "additional_cash_required": 0.0,
        "balance_returned": 30000.0,
        "balance_spent": 0.0,
        "balance_gained": 15000.0,
        "prepayment_amount": 30000.0,
    }
    assert {key: preview["cascade_summary"]["payment"][key] for key in expected} == expected
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in expected} == expected


MONEY_KEYS = (
    "additional_charge",
    "prepayment_credit_applied",
    "additional_cash_required",
    "balance_returned",
    "balance_spent",
    "balance_gained",
    "prepayment_amount",
)


def _edit_as_the_modal_does(client, db, headers, order, body):
    """The Edit items modal: the preview, then the apply of the same body. The money the preview quotes is the money
    the apply books and the history row keeps. Returns those figures."""
    preview = _preview(client, headers, order, body)["cascade_summary"]["payment"]
    response = _apply(client, headers, order, body)
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    applied = response.get_json()["data"]["cascade_summary"]["cash"]
    history = _cash_summary_of_last_edit(order.id)
    figures = {key: preview[key] for key in MONEY_KEYS}
    assert {key: applied[key] for key in MONEY_KEYS} == figures
    assert {key: history[key] for key in MONEY_KEYS} == figures
    return figures


def _cancel_credits(order):
    """The cancel credits of `order` (the event names its order in its proof, not in `order_id`)."""
    return [
        event.amount
        for event in CashCollectionEvent.query.filter_by(customer_id=order.user_id).order_by(CashCollectionEvent.id)
        if (event.proof_data or {}).get("flow") == "order_cancel_prepaid_credit"
        and (event.proof_data or {}).get("order_id") == order.id
    ]


def test_money_is_conserved_across_down_up_down_and_cancel(client, db, admin_claim_headers, water15, at_the_door):
    """3 waters by Click (45 000): edited to 1, to 3, to 2, then cancelled by the office. At every step the
    payment, the order's credit events and the customer's balance are literal, and the preview, the apply and the
    history name the same money. After the cancel the customer holds exactly the 45 000 the card paid: the 30 000
    edit refund (whole again) and a 15 000 cancel credit, never a second copy of the refund."""
    from tests.integration._prepayment_payout_helpers import balance

    order = _non_cash_order(db, [(water15, 3)])
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)

    assert _edit_as_the_modal_does(client, db, admin_claim_headers, order, _body((water15, 1))) == {
        "additional_charge": 0.0,
        "prepayment_credit_applied": 0.0,
        "additional_cash_required": 0.0,
        "balance_returned": 0.0,
        "balance_spent": 0.0,
        "balance_gained": 0.0,
        "prepayment_amount": 30000.0,
    }
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert (_order_edit_refunds(order.id), balance(order.user_id)) == ([Decimal("30000.00")], Decimal("30000.00"))

    assert _edit_as_the_modal_does(client, db, admin_claim_headers, order, _body((water15, 3))) == {
        "additional_charge": 30000.0,
        "prepayment_credit_applied": 30000.0,
        "additional_cash_required": 0.0,
        "balance_returned": 0.0,
        "balance_spent": 30000.0,
        "balance_gained": 0.0,
        "prepayment_amount": 0.0,
    }
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("75000.00"),
        Decimal("75000.00"),
        Decimal("0.00"),
    )
    assert (_order_edit_refunds(order.id), balance(order.user_id)) == ([Decimal("30000.00")], Decimal("0.00"))

    assert _edit_as_the_modal_does(client, db, admin_claim_headers, order, _body((water15, 2))) == {
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 15000.0,
        "additional_cash_required": 0.0,
        "balance_returned": 30000.0,
        "balance_spent": 0.0,
        "balance_gained": 15000.0,
        "prepayment_amount": 30000.0,
    }
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert (_order_edit_refunds(order.id), balance(order.user_id)) == ([Decimal("30000.00")], Decimal("15000.00"))

    response = client.put(
        f"/api/v1/admin/orders/{order.id}/status",
        json={"status": "cancelled", "reason": "Customer asked in the chat to cancel"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == OrderStatus.CANCELLED
    # The dead order owes nothing and keeps only what the card paid (the balance's 15 000 went back to its event).
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert _live_allocations(order.id) == []
    assert _order_edit_refunds(order.id) == [Decimal("30000.00")]
    assert _cancel_credits(order) == [Decimal("15000.00")]
    assert balance(order.user_id) == Decimal("45000.00")


def test_a_cancel_after_down_up_with_the_credit_spent_leaves_the_customer_whole(
    client, db, admin_claim_headers, water15, at_the_door
):
    """3 waters by Click (45 000), edited to 1 (30 000 credited), the 30 000 paid out at the office, edited to 2 (15 000
    left to collect), then cancelled by the office. The cancel credits only the card money the order still held and
    never gave back: 45 000 - 30 000 = 15 000. The customer ends whole: 30 000 in hand + 15 000 balance = 45 000."""
    from tests.integration._prepayment_payout_helpers import balance, return_office

    order, _delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)
    return_office(client, admin_claim_headers, order.user_id, amount=30000)
    assert _apply(client, admin_claim_headers, order, _body((water15, 2))).status_code == 200
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("60000.00"),
        Decimal("45000.00"),
        Decimal("15000.00"),
    )

    response = client.put(
        f"/api/v1/admin/orders/{order.id}/status",
        json={"status": "cancelled", "reason": "Customer asked in the chat to cancel"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == OrderStatus.CANCELLED
    assert _money(order.id) == (
        PaymentMethod.CLICK,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert _order_edit_refunds(order.id) == [Decimal("30000.00")]
    assert _cancel_credits(order) == [Decimal("15000.00")]
    assert balance(order.user_id) == Decimal("15000.00")


# The financial summary the admin Reports screen reads (`POST /admin/reports/generate`, `financial_summary`). Money is
# counted once, on the side it came in on: the card's 45 000 as electronic, door banknotes as cash. The refund credit
# re-applied to its own order is money already counted as electronic, so it is never new revenue.


@pytest.fixture
def report_route(monkeypatch):
    """The report route's rate limiter, on a Redis that never counts (`_UnlimitedRedis`), so these tests may generate
    several reports as one admin without touching the Redis other runs share."""
    from types import SimpleNamespace

    import redis

    from business_app.utils import decorators
    from tests.integration.test_financial_summary_prepayment_returns import _UnlimitedRedis

    monkeypatch.setattr(
        decorators, "redis", SimpleNamespace(from_url=lambda url: _UnlimitedRedis(), RedisError=redis.RedisError)
    )


REVENUE_KEYS = (
    "total_revenue",
    "total_cash_collected",
    "total_electronic_collected",
    "prepayment_returns_revenue_counted",
    "net_revenue",
)


def _revenue(client, headers):
    from tests.integration.test_financial_summary_prepayment_returns import _summary

    summary = _summary(client, headers)
    return {key: Decimal(str(summary[key])) for key in REVENUE_KEYS}


def _revenue_delta(after, before):
    return {key: after[key] - before[key] for key in REVENUE_KEYS}


def test_the_refund_credit_re_applied_to_its_own_order_is_not_new_revenue(
    client, db, admin_claim_headers, water15, at_the_door, report_route
):
    """Down then up, the extra paid from the order's own refund credit: the payment holds 60 000 (45 000 card +
    15 000 of that credit), and the report counts 45 000, the card money, once."""
    before = _revenue(client, admin_claim_headers)
    order, _delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)
    assert _apply(client, admin_claim_headers, order, _body((water15, 2))).status_code == 200
    db.session.expire_all()
    assert _money(order.id)[3] == Decimal("60000.00")

    assert _revenue_delta(_revenue(client, admin_claim_headers), before) == {
        "total_revenue": Decimal("45000"),
        "total_cash_collected": Decimal("0"),
        "total_electronic_collected": Decimal("45000"),
        "prepayment_returns_revenue_counted": Decimal("0"),
        "net_revenue": Decimal("45000"),
    }


def test_down_up_with_the_credit_paid_out_and_the_extra_taken_at_the_door_nets_the_order_total(
    client, app, db, admin_claim_headers, water15, at_the_door, report_route
):
    """Down then up with the refund credit paid out at the office first; the driver takes the 15 000 extra at the door.
    Money in: 45 000 card + 15 000 banknotes = 60 000. The 30 000 handed back was counted revenue, so it comes off
    net revenue once: 30 000, the order's final total."""
    from tests.integration._prepayment_payout_helpers import return_office

    before = _revenue(client, admin_claim_headers)
    order, delivery = _three_waters_by_click_edited_to_one(client, db, admin_claim_headers, water15, at_the_door)
    return_office(client, admin_claim_headers, order.user_id, amount=30000)
    assert _apply(client, admin_claim_headers, order, _body((water15, 2))).status_code == 200
    assert _bot_delivered(client, app, delivery, at_the_door, 15000).status_code == 200
    db.session.expire_all()
    assert _money(order.id)[1:] == (PaymentStatus.COMPLETED, Decimal("60000.00"), Decimal("60000.00"), Decimal("0.00"))

    assert _revenue_delta(_revenue(client, admin_claim_headers), before) == {
        "total_revenue": Decimal("60000"),
        "total_cash_collected": Decimal("15000"),
        "total_electronic_collected": Decimal("45000"),
        "prepayment_returns_revenue_counted": Decimal("30000"),
        "net_revenue": Decimal("30000"),
    }


def test_a_cash_order_paid_at_the_door_edited_down_then_up_bills_the_extra(
    client, app, db, admin_claim_headers, water15, at_the_door
):
    """A cash order of 3 waters, delivered with 45 000 taken at the door, edited to 1 (30 000 back to the balance)
    and then to 2: the 15 000 extra is paid from that balance, so the payment is 60 000/60 000 and 15 000 is left."""
    from tests.integration._prepayment_payout_helpers import balance

    order = _non_cash_order(db, [(water15, 3)], method=PaymentMethod.CASH, paid=False, receipt=None)
    delivery = delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    response = _bot_delivered(client, app, delivery, at_the_door, 45000)
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.CASH,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )
    assert _apply(client, admin_claim_headers, order, _body((water15, 1))).status_code == 200

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    expected = {
        "action": "covered_by_prepayment_credit",
        "additional_charge": 15000.0,
        "prepayment_credit_applied": 15000.0,
        "additional_cash_required": 0.0,
    }
    assert {key: preview["cascade_summary"]["payment"][key] for key in FOUR} == expected
    assert {key: _cash_summary_of_last_edit(order.id)[key] for key in FOUR} == expected
    assert _money(order.id) == (
        PaymentMethod.CASH,
        PaymentStatus.COMPLETED,
        Decimal("60000.00"),
        Decimal("60000.00"),
        Decimal("0.00"),
    )
    assert balance(order.user_id) == Decimal("15000.00")


def test_a_business_account_order_after_an_edit_down_previews_what_it_applies(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Owner Q1: a business-account order's extra stays on its contract, and its money after an edit down then up
    is what it always was. The preview no longer quotes an extra the apply never bills."""
    order = _non_cash_order(db, [(water15, 3)], method=PaymentMethod.BUSINESS_ACCOUNT, receipt=None)
    delivery_for(db, order, at_the_door, DeliveryStatus.ARRIVED)
    assert _apply(client, admin_claim_headers, order, _body((water15, 1))).status_code == 200

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    payment_summary = preview["cascade_summary"]["payment"]
    assert (payment_summary["action"], payment_summary["additional_charge"]) == ("totals_only", 0.0)
    summary = _cash_summary_of_last_edit(order.id)
    assert (summary["action"], summary["additional_charge"]) == ("no_payment_adjustment_needed", 0.0)
    # Today's figures, taken from the apply before this change (the business-account rail keeps them).
    assert _money(order.id) == (
        PaymentMethod.BUSINESS_ACCOUNT,
        PaymentStatus.COMPLETED,
        Decimal("45000.00"),
        Decimal("45000.00"),
        Decimal("0.00"),
    )


def test_an_edit_down_of_a_grown_order_publishes_the_balance_gained(
    client, db, admin_claim_headers, water15, at_the_door
):
    """O15: the grown Click order (2 waters by card, the third paid from a 30 000 balance) shrinks back to 2. The
    15 000 the balance paid goes back and nothing is re-covered, so the balance GAINS 15 000 and spends nothing. The
    preview and the apply both publish it, so the page never reads "paid from balance: 0"."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _grown_world(db, water15, at_the_door)
    _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 30000)
    assert balance(order.user_id) == Decimal("15000.00")

    preview = _preview(client, admin_claim_headers, order, _body((water15, 2)))
    response = _apply(client, admin_claim_headers, order, _body((water15, 2)))

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    payment_summary = preview["cascade_summary"]["payment"]
    assert (payment_summary["balance_gained"], payment_summary["balance_spent"]) == (15000.0, 0.0)
    summary = _cash_summary_of_last_edit(order.id)
    assert (summary["balance_gained"], summary["balance_spent"]) == (15000.0, 0.0)
    assert balance(order.user_id) == Decimal("30000.00")


def test_a_part_paid_business_account_order_keeps_its_old_second_edit(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Owner Q1: a business-account order stays exactly as before. Its second edit (the first left it PARTIALLY_PAID)
    takes the unpaid branch as it always did: the payment is re-priced in place, nothing is booked back as credit."""
    order, _delivery = _grown_world(db, water15, at_the_door, method=PaymentMethod.BUSINESS_ACCOUNT, receipt=None)
    assert _apply(client, admin_claim_headers, order, _body((water15, 3))).status_code == 200
    db.session.expire_all()
    assert _money(order.id)[1] == PaymentStatus.PARTIALLY_PAID

    preview = _preview(client, admin_claim_headers, order, _body((water15, 1)))
    assert preview["cascade_summary"]["payment"]["action"] == "totals_only"
    response = _apply(client, admin_claim_headers, order, _body((water15, 1)))

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["cascade_summary"]["cash"] == {
        "action": "no_payment_adjustment_needed",
        "amount": -30000.0,
    }
    db.session.expire_all()
    assert _money(order.id) == (
        PaymentMethod.BUSINESS_ACCOUNT,
        PaymentStatus.PARTIALLY_PAID,
        Decimal("15000.00"),
        Decimal("30000.00"),
        Decimal("0.00"),
    )
    assert _order_edit_refunds(order.id) == []


def test_the_payment_method_edit_refuses_a_grown_click_order_while_it_holds_money(
    client, db, admin_claim_headers, water15, at_the_door
):
    """Final review I2: a grown Click order holds its card part and the balance that paid its extra (PARTIALLY_PAID).
    Moving it to business account would settle it on the contract and drop both, so the admin's payment-method edit
    refuses while the payment holds money (the preview the modal reads and the apply alike), and nothing moves."""
    from tests.integration._prepayment_payout_helpers import balance

    order, _delivery = _grown_world(db, water15, at_the_door)
    _grow_by_one_with_balance(client, db, admin_claim_headers, order, water15, 10000)
    held = (_money(order.id), _live_allocations(order.id), balance(order.user_id))
    assert held[0][1] == PaymentStatus.PARTIALLY_PAID

    preview = client.post(
        f"/api/v1/admin/orders/{order.id}/payment-method/preview",
        json={"new_method": "business_account"},
        headers=admin_claim_headers,
    )
    response = client.post(
        f"/api/v1/admin/orders/{order.id}/payment-method",
        json={"new_method": "business_account", "reason": "The workplace pays this one"},
        headers=admin_claim_headers,
    )

    assert preview.status_code == 200, preview.get_json()
    assert "completed_online_payment_terminal" in preview.get_json()["data"]["blocking_reasons"]
    assert response.status_code == 400, response.get_json()
    [refusal] = response.get_json()["errors"]
    assert "completed_online_payment_terminal" in refusal.split("; ")
    db.session.expire_all()
    assert (_money(order.id), _live_allocations(order.id), balance(order.user_id)) == held
