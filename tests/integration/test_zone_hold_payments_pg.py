"""REAL POSTGRES: money that still completes for an order the delivery zone holds is recorded, and the order stays
Pending (zone refusal, owner 2026-12-14, builder's call; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §4.12, Batch B2).

With Click PREPARE refused for such an order (the CARD rule), this is a safety net for a payment whose PREPARE passed
before the deploy or before the polygon moved. Every completion door is driven as its caller drives it:

- Click COMPLETE (`POST /api/v1/payments/webhook/click`, action 1): the customer checks out on Click while the
  address is in zone, Click PREPAREs, then the pin moves outside (a legacy row, a polygon change) and COMPLETE
  lands: `error: 0`, the payment COMPLETED with `paid_at`, the order still PENDING with no delivery row, no status
  history and its stock reservation in Redis; the customer's "payment received" published once; one warning logged.
  Click's retry of the same COMPLETE changes nothing and publishes nothing more.
- Payme PerformTransaction on a charge Payme opened before the deploy: Payme gets its success result, the charge and
  payment complete, the order stays PENDING.
- `reconcile_pending_payments` with Click's status API answering "paid": `completed: 1, errors: 0`, order PENDING.
- `GET /api/v1/payments/<id>/status` (the customer's poll, which asks Click for a PENDING payment): 200 completed,
  order PENDING.
- `process_payment_confirmation`: `{"success": True, "skipped": True, "reason": "outside_delivery_zone"}`, no retry.
- The admin payment-method change's Click move, called past its preview (`_unwind_to_click`): it reverses the
  corporate prepayment, re-prices and flips the rail before it mints the link; the mint refuses the out-of-zone order
  inside the same `atomic_transaction`, so none of it stays committed.

Each read that matters goes through a connection of its own (what had committed). Only external I/O is replaced:
Click's shop secrets, Click's merchant HTTP call (bound against `merchant_request`'s signature), Payme's Basic-auth
check, the Asl belgisi pre-utilisation, the fiscal-receipt queue, and the two ways a confirmation leaves the backend
(`sent`, the bot hop and the email task).
"""

import inspect
import logging
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy.orm import Session

from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.payment import Payment, PaymentTransaction
from business_app.services.click_payment_provider_service import ClickPaymentProviderService
from business_app.services.order_payment_method_edit_service import (
    ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE,
    OrderPaymentMethodEditService,
)
from business_app.services.payment_service import PaymentService
from business_app.services.providers.payme_provider import PaymeProvider
from business_app.tasks.payment_tasks import process_payment_confirmation, reconcile_pending_payments
from business_app.utils.constants import PaymeState
from business_app.utils.exceptions import ValidationError
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE
from shared.enums import OrderStatus, PaymentMethod, PaymentStatus, UserRole
from tests.integration.fake_gateways import (
    TEST_CLICK_SHOP_SECRET_KEY,
    apply_test_provider_secrets,
    make_click_webhook_form,
    make_payme_webhook_body,
)
from tests.integration.price_change_builders import bottles
from tests.integration.price_courtesy_builders import person, water
from tests.integration.test_payme_checkout_in_flight import PAYME_AUTH, PAYME_WEBHOOK, _open_payme_charge
from tests.integration.test_payment_confirmation_after_commit import _reach, sent  # noqa: F401  fixture
from tests.integration.test_payment_confirmation_one_per_payment import PAYMENT_SUCCESS
from tests.integration.test_zone_hold_sweeps import SAMARKAND, address_at, move_pin, open_order
from tests.integration.contract_pricing_factory import make_contract, make_staff, make_workplace
from tests.integration.test_zone_card_rule_click_prepare import _corporate_state, _place
from tests.integration.tier_discount_factory import post_order

pytestmark = [pytest.mark.integration, pytest.mark.e2e]

CLICK_WEBHOOK = "/api/v1/payments/webhook/click"
STATUS_URL = "/api/v1/payments/{}/status"
PRE_UTILISE = (
    "business_app.services.payment_fiscalization_service.PaymentFiscalizationService"
    ".pre_utilise_marking_codes_for_payment"
)
LEFT_PENDING = "payment {} completed for order {} outside the delivery zone; left pending"


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def world(pg_app, pg_db, monkeypatch):
    """A verified customer the bot reaches, at a home address in zone, and the 18.9 L water. The Click and Payme
    secrets are the test ones; the fiscal-receipt queue is stubbed (its own suite covers it)."""
    pg_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    apply_test_provider_secrets(pg_app)
    monkeypatch.setattr(PaymentService, "queue_click_fiscalization", lambda self, payment_id: None)
    product = water(pg_db, bottles(pg_db).p19)
    customer = person(pg_app, pg_db, "+998901281301")
    _reach(pg_db, customer.user, "bot")
    return SimpleNamespace(product=product, customer=customer, user_id=customer.user.id)


@pytest.fixture
def app_log(pg_app, monkeypatch):
    """Every record the app's own logger emits (`current_app.logger`)."""
    handler = _Records()
    monkeypatch.setattr(pg_app.logger, "disabled", False)
    monkeypatch.setattr(pg_app.logger, "level", logging.DEBUG)
    pg_app.logger.addHandler(handler)
    yield handler.records
    pg_app.logger.removeHandler(handler)


def _committed(pg_db, order_id):
    """What had committed for the order, read on a connection of its own."""
    with Session(pg_db.engine) as fresh:
        order = fresh.get(Order, order_id)
        payment = fresh.query(Payment).filter_by(order_id=order_id).one()
        return SimpleNamespace(
            order_status=order.status,
            is_paid=order.is_paid,
            payment_id=payment.id,
            payment_status=payment.status,
            paid_at=payment.paid_at,
            deliveries=fresh.query(Delivery).filter_by(order_id=order_id).count(),
            history=fresh.query(OrderStatusHistory).filter_by(order_id=order_id).count(),
            transactions=fresh.query(PaymentTransaction).filter_by(payment_id=payment.id).count(),
        )


def _click(pg_app, order, *, action, trans_id, merchant_prepare_id=None):
    form = make_click_webhook_form(
        action=action,
        click_trans_id=trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=merchant_prepare_id,
        click_paydoc_id=f"7{trans_id}",
    )
    resp = pg_app.test_client().post(CLICK_WEBHOOK, data=form, content_type="application/x-www-form-urlencoded")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def _checkout_on_click(pg_app, pg_db, world):
    """The customer's Click checkout (the body the clients send) while the home address is in zone."""
    with patch(PRE_UTILISE, return_value={"utilised_at": None, "fast_path": True}):
        resp = post_order(
            pg_app,
            world.customer.headers,
            product_id=world.product.id,
            address_id=world.customer.address.id,
            payment_method="click",
        )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    pg_db.session.expire_all()
    return pg_db.session.get(Order, resp.get_json()["data"]["order"]["id"])


# --------------------------------------------------------------------------- Click COMPLETE


def test_a_click_complete_whose_prepare_passed_before_the_pin_moved_is_recorded_and_the_order_stays_pending(
    pg_app, pg_db, world, sent, app_log  # noqa: F811  fixture
):
    order = _checkout_on_click(pg_app, pg_db, world)
    prepared = _click(pg_app, order, action="0", trans_id="963001")
    assert prepared["error"] == 0, prepared
    move_pin(pg_db, world.customer.address, SAMARKAND)
    sent.payment_id = prepared["merchant_prepare_id"]

    completed = _click(
        pg_app, order, action="1", trans_id="963001", merchant_prepare_id=str(prepared["merchant_prepare_id"])
    )

    assert completed["error"] == 0, completed
    after = _committed(pg_db, order.id)
    assert (after.payment_status, after.order_status, after.is_paid) == (
        PaymentStatus.COMPLETED,
        OrderStatus.PENDING,
        True,
    )
    assert after.paid_at is not None
    assert (after.deliveries, after.history) == (0, 0)
    assert [(endpoint, request_id) for endpoint, request_id, _payload in sent.pushes] == [
        (PAYMENT_SUCCESS, f"payment-confirm:{after.payment_id}")
    ]
    assert sent.pushes[0][2]["order_id"] == order.id
    assert sent.email_tasks == []
    assert [r.getMessage() for r in app_log if r.levelno == logging.WARNING and "delivery zone" in r.getMessage()] == [
        LEFT_PENDING.format(after.payment_id, order.id)
    ]

    retried = _click(
        pg_app, order, action="1", trans_id="963001", merchant_prepare_id=str(prepared["merchant_prepare_id"])
    )

    assert retried["error"] in (0, -4), retried
    again = _committed(pg_db, order.id)
    assert (again.payment_status, again.order_status, again.paid_at, again.deliveries, again.history) == (
        PaymentStatus.COMPLETED,
        OrderStatus.PENDING,
        after.paid_at,
        0,
        0,
    )
    assert again.transactions == after.transactions
    assert len(sent.pushes) == 1


# --------------------------------------------------------------------------- Payme PerformTransaction


def test_a_payme_perform_on_a_charge_opened_before_the_deploy_completes_and_the_order_stays_pending(
    pg_app, pg_db, world
):
    order = open_order(
        pg_db,
        world.customer.user,
        address_at(pg_db, world.customer.user, SAMARKAND),
        method=PaymentMethod.PAYME,
        created=datetime.now(UTC) - timedelta(minutes=20),
    )
    trans_id = _open_payme_charge(pg_db, order.id)

    with patch.object(PaymeProvider, "verify_payme_signature", return_value=True):
        resp = pg_app.test_client().post(
            PAYME_WEBHOOK,
            json=make_payme_webhook_body(method="PerformTransaction", params={"id": trans_id}, request_id=7301),
            headers=PAYME_AUTH,
        )

    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["result"]["state"] == PaymeState.COMPLETED.value, resp.get_json()
    after = _committed(pg_db, order.id)
    assert (after.payment_status, after.order_status, after.deliveries) == (
        PaymentStatus.COMPLETED,
        OrderStatus.PENDING,
        0,
    )
    with Session(pg_db.engine) as fresh:
        assert fresh.query(PaymentTransaction).filter_by(provider_transaction_id=trans_id).one().status == "completed"


# --------------------------------------------------------------------------- Click's status API (reconcile, poll)


@pytest.fixture
def click_says_paid(pg_app, monkeypatch):
    """Click's merchant status API (external I/O, the HTTP call `merchant_request` makes) answering "paid"
    (`payment_status: 2`). Each call is bound against the real method's signature."""
    pg_app.config["CLICK_TEST_MODE"] = False
    signature = inspect.signature(ClickPaymentProviderService.merchant_request)
    calls = []

    def merchant_request(self, *args, **kwargs):
        bound = signature.bind(self, *args, **kwargs)
        calls.append(bound.arguments.get("endpoint_label"))
        return {"error_code": 0, "payment_status": 2, "payment_id": 962001001}

    monkeypatch.setattr(ClickPaymentProviderService, "merchant_request", merchant_request)
    return calls


def _pending_click_outside(pg_app, pg_db, world):
    """A Click order checked out in zone (its Click id known from PREPARE), its pin then moved outside, its payment
    still PENDING and older than PAYMENT_RECONCILE_AFTER_MINUTES."""
    order = _checkout_on_click(pg_app, pg_db, world)
    assert _click(pg_app, order, action="0", trans_id="964001")["error"] == 0
    move_pin(pg_db, world.customer.address, SAMARKAND)
    payment = Payment.query.filter_by(order_id=order.id).one()
    payment.created_at = datetime.now(UTC) - timedelta(hours=1)
    pg_db.session.commit()
    return order, payment.id


def test_the_reconcile_completes_the_payment_and_leaves_the_order_pending(
    pg_app, pg_db, world, sent, click_says_paid  # noqa: F811  fixture
):
    order, payment_id = _pending_click_outside(pg_app, pg_db, world)

    result = reconcile_pending_payments.run()

    assert (result["completed"], result["errors"]) == (1, 0), result
    assert click_says_paid == ["payment_status"]
    after = _committed(pg_db, order.id)
    assert (after.payment_status, after.order_status, after.deliveries, after.history) == (
        PaymentStatus.COMPLETED,
        OrderStatus.PENDING,
        0,
        0,
    )
    assert [request_id for _endpoint, request_id, _payload in sent.pushes] == [f"payment-confirm:{payment_id}"]


def test_the_customer_s_status_poll_answers_completed_and_the_order_stays_pending(
    pg_app, pg_db, world, sent, click_says_paid  # noqa: F811  fixture
):
    order, payment_id = _pending_click_outside(pg_app, pg_db, world)

    resp = pg_app.test_client().get(STATUS_URL.format(payment_id), headers=world.customer.headers)

    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["payment"]["status"] == PaymentStatus.COMPLETED.value
    after = _committed(pg_db, order.id)
    assert (after.payment_status, after.order_status, after.deliveries) == (
        PaymentStatus.COMPLETED,
        OrderStatus.PENDING,
        0,
    )


# --------------------------------------------------------------------------- the confirmation task


def test_the_confirmation_task_skips_an_order_outside_the_zone_without_a_retry(pg_app, pg_db, world, monkeypatch):
    order = open_order(
        pg_db,
        world.customer.user,
        address_at(pg_db, world.customer.user, SAMARKAND),
        method=PaymentMethod.CLICK,
        paid=True,
    )
    payment = Payment.query.filter_by(order_id=order.id).one()
    # Its confirmation already went out with the webhook: the task has nothing to send.
    payment.provider_data = {"post_payment": {"confirmation_enqueued_at": datetime.now(UTC).isoformat()}}
    pg_db.session.commit()

    def no_retry(*args, **kwargs):
        raise AssertionError(f"process_payment_confirmation retried: {args} {kwargs}")

    monkeypatch.setattr(process_payment_confirmation, "retry", no_retry)

    result = process_payment_confirmation.run(payment.id)

    assert result == {"success": True, "skipped": True, "reason": "outside_delivery_zone"}
    after = _committed(pg_db, order.id)
    assert (after.order_status, after.history, after.deliveries) == (OrderStatus.PENDING, 0, 0)


# --------------------------------------------------------------------------- the payment-method change's backstop


def test_a_click_move_past_the_preview_meets_the_mint_refusal_and_nothing_of_it_commits(pg_app, pg_db, world):
    admin = make_staff(pg_db, UserRole.ADMIN, "+998901281399")
    user, office = make_workplace(pg_db)
    make_contract(pg_db, user, world.product)
    order = _place(pg_app, pg_db, user, office, world.product, "business_account")
    move_pin(pg_db, office, SAMARKAND)
    order = pg_db.session.get(Order, order.id)
    corporate_before = _corporate_state(order)
    total_before = order.total_amount
    service = OrderPaymentMethodEditService()
    plan = service.preview(order_id=order.id, new_method="click")
    assert ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE in plan.blocking_reasons

    with pytest.raises(ValidationError) as refused:
        service._unwind_to_click(order=order, plan=plan, reason="bypassing the preview", actor_user_id=admin.id)

    assert refused.value.error_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    with Session(pg_db.engine) as fresh:
        kept = fresh.get(Order, order.id)
        payment = fresh.query(Payment).filter_by(order_id=order.id).one()
        assert (kept.payment_method, payment.payment_method, payment.status) == (
            PaymentMethod.BUSINESS_ACCOUNT,
            PaymentMethod.BUSINESS_ACCOUNT,
            PaymentStatus.COMPLETED,
        )
        assert (kept.total_amount, kept.online_payable_since, payment.payment_link) == (total_before, None, None)
    pg_db.session.expire_all()
    assert _corporate_state(pg_db.session.get(Order, order.id)) == corporate_before
