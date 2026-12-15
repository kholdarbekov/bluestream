"""No card money is taken for an order whose address is outside the delivery zone: the CARD rule (zone refusal, owner
decision 1 of 2026-12-14, "never create card payment link"; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §4.11, §5, Batch B2).

`OrderZoneService.card_payment_refused(order)` is address-level: it holds for an order with no Delivery row (zone-held)
AND for one whose Delivery row decision 4 keeps for the drivers (returned to the pool, FAILED awaiting a new date,
delivered and still unpaid). Every door is driven here with the client's own call:

- Click PREPARE (`POST /api/v1/payments/webhook/click`, action 0, Click's signed form): `error: -9`, the payment row
  unchanged but for the callback audit, so a link already sitting in a chat can no longer take money;
- the customer's Pay (`POST /api/v1/orders/<id>/retry-payment`, the bot's body): 409 `PAY_REFUSED`, refusal
  `outside_delivery_zone` and its seeded sentence; the order detail publishes `customer_actions.pay` closed; past
  its deadline the refusal is `deadline_passed` and `cancel_abandoned_orders` still cancels it;
- the admin's "Open payment link" (`GET /api/v1/admin/orders/<id>`): `is_payable:false`, `payable_payment_link:null`;
- the link mint itself (`PaymentService.create_payment_link`, the one choke point): the coded refusal, nothing written;
- the dispatch map's "Return to pool": the deadline clock restarts, no link is minted, Pay and PREPARE stay refused;
- the admin's payment-method change (metadata, preview, apply): a card target is blocked
  (`order_address_outside_delivery_zone`) with or without a Delivery row; a business-account target only for a
  zone-held order; cash stays allowed. (A caller that bypasses the preview meets the mint's refusal inside the edit's
  transaction: test_zone_hold_payments_pg.py, where that commit boundary is real.)

Only external I/O is replaced: Click's shop secrets are the test ones, fiscalization is stubbed, the broker publish of
the deadline notice and the driver's route-updated push are recorded. Legacy out-of-zone pins are written with a
core UPDATE (`move_pin`): the ORM zone listener refuses such a write.
"""

from datetime import UTC, date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app.models.corporate import CorporatePrepaymentBalance, CorporatePrepaymentLedger
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.payment import Payment, PaymentTransaction
from business_app.services import customer_order_actions
from business_app.services.order_payment_method_edit_service import ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE
from business_app.services.payment_service import PaymentService
from business_app.tasks.order_tasks import cancel_abandoned_orders, send_payment_expired_notice_task
from business_app.utils.exceptions import ValidationError
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE, order_address_outside_zone_message
from business_app.utils.timezone_utils import ensure_utc
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from tests.integration.contract_pricing_factory import admin_headers, customer_headers, make_contract, make_workplace
from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form
from tests.integration.reorder_reminder_builders import seed_translations
from tests.integration.test_click_payment_deadline import (  # noqa: F401  fixture, plain helpers
    _staff_move,
    staff_moves_at_noon,  # noqa: F811  fixture
)
from tests.integration.test_zone_hold_sweeps import IN_ZONE, SAMARKAND, address_at, fresh, move_pin, open_order
from tests.integration.tier_discount_factory import post_order

pytestmark = pytest.mark.integration

WEBHOOK_URL = "/api/v1/payments/webhook/click"
PAY_URL = "/api/v1/orders/{}/retry-payment?lang=en"
ORDER_URL = "/api/v1/orders/{}?lang=en"
ADMIN_ORDER_URL = "/api/v1/admin/orders/{}"
PREVIEW_URL = "/api/v1/admin/orders/{}/payment-method/preview"
APPLY_URL = "/api/v1/admin/orders/{}/payment-method"
SHOWN = "30000.00"
STORED_LINK = "https://my.click.uz/services/pay?service_id=55&merchant_id=1&amount=30000"
PAY_REFUSAL_KEY = "api.orders.actions.pay.refusal.outside_delivery_zone"


@pytest.fixture
def driver(second_delivery_driver):
    """The driver a FAILED or DELIVERED row names (Postgres requires one past `assigned`)."""
    return second_delivery_driver


def _shape(driver, name):
    """The out-of-zone Click order shapes the CARD rule covers: (order status, its Delivery row kwargs or None)."""
    return {
        "zone_held": (OrderStatus.PENDING, None),
        "returned_to_pool": (OrderStatus.CONFIRMED, {"status": DeliveryStatus.SCHEDULED}),
        "failed_awaiting_date": (
            OrderStatus.CONFIRMED,
            {
                "status": DeliveryStatus.FAILED,
                "delivery_person_id": driver.id,
                "failed_delivery_reason": "customer_unavailable",
                "delivery_attempts": 1,
            },
        ),
        "delivered_unpaid": (
            OrderStatus.DELIVERED,
            {"status": DeliveryStatus.DELIVERED, "delivery_person_id": driver.id},
        ),
    }[name]


def _click_order(db, user, driver, shape, *, pin=SAMARKAND, created=None):
    status, delivery = _shape(driver, shape)
    return open_order(
        db,
        user,
        address_at(db, user, pin),
        status=status,
        method=PaymentMethod.CLICK,
        delivery=delivery,
        created=created,
        payment_link=STORED_LINK,
    )


def _payment_state(db, order_id):
    """Everything a refused door must leave as it was on the payment row: rail, status, amounts, link, provider ids,
    and the provider data apart from Click's callback audit trail; plus its transactions."""
    db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order_id).one()
    provider_data = dict(payment.provider_data or {})
    click = {k: v for k, v in (provider_data.pop("click", None) or {}).items() if k != "callbacks"}
    return {
        "rail": payment.payment_method,
        "status": payment.status,
        "amount": payment.amount,
        "amount_collected": payment.amount_collected,
        "payment_link": payment.payment_link,
        "provider_transaction_id": payment.provider_transaction_id,
        "provider_data": provider_data,
        "click": click,
        "transactions": PaymentTransaction.query.filter_by(payment_id=payment.id).count(),
    }


def _callbacks(db, order_id):
    db.session.expire_all()
    payment = Payment.query.filter_by(order_id=order_id).one()
    return [
        (callback["stage"], callback["response"]["error"])
        for callback in ((payment.provider_data or {}).get("click") or {}).get("callbacks") or []
    ]


def _prepare(client, order, *, click_trans_id="940001"):
    """Click's PREPARE for the whole order, as Click sends it."""
    form = make_click_webhook_form(
        action="0",
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        error=0,
        click_paydoc_id=f"5{click_trans_id}",
    )
    resp = client.post(WEBHOOK_URL, data=form, content_type="application/x-www-form-urlencoded")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def _pay(app, user, order_id):
    """The customer bot's Pay tap: the channel and the amount the screen showed."""
    return app.test_client().post(
        PAY_URL.format(order_id), json={"channel": "bot", "expected_amount": SHOWN}, headers=customer_headers(app, user)
    )


def _published_pay(app, user, order_id):
    resp = app.test_client().get(ORDER_URL.format(order_id), headers=customer_headers(app, user))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]["order"]["customer_actions"]["pay"]


def _admin_order(app, admin, order_id):
    resp = app.test_client().get(ADMIN_ORDER_URL.format(order_id), headers=admin_headers(app, admin))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]["order"]


# --------------------------------------------------------------------------- Click PREPARE


@pytest.mark.parametrize("shape", ["zone_held", "returned_to_pool", "failed_awaiting_date", "delivered_unpaid"])
def test_prepare_refuses_a_click_order_outside_the_zone_with_or_without_a_delivery_row(
    matrix_app, matrix_client, db, sample_user, driver, no_fiscalization, shape
):
    order = _click_order(db, sample_user, driver, shape)
    before = _payment_state(db, order.id)

    answer = _prepare(matrix_client, order)

    assert (answer["error"], answer["error_note"]) == (-9, "Transaction cancelled")
    assert _payment_state(db, order.id) == before
    assert _callbacks(db, order.id) == [("prepare", -9)]


def test_prepare_still_authorises_the_same_order_inside_the_zone(
    matrix_app, matrix_client, db, sample_user, driver, no_fiscalization
):
    order = _click_order(db, sample_user, driver, "returned_to_pool", pin=IN_ZONE)

    answer = _prepare(matrix_client, order)

    assert answer["error"] == 0, answer
    assert _callbacks(db, order.id) == [("prepare", 0)]


def test_prepare_refuses_a_click_order_whose_address_has_no_pin(
    matrix_app, matrix_client, db, sample_user, driver, no_fiscalization
):
    order = _click_order(db, sample_user, driver, "zone_held", pin=None)

    assert _prepare(matrix_client, order)["error"] == -9


# --------------------------------------------------------------------------- the customer's Pay and the admin's link


@pytest.mark.parametrize("shape", ["zone_held", "failed_awaiting_date", "delivered_unpaid"])
def test_pay_is_refused_and_published_closed_and_the_admin_gets_no_link(
    matrix_app, db, sample_user, admin_user, driver, shape
):
    seed_translations(db, [PAY_REFUSAL_KEY])
    order = _click_order(db, sample_user, driver, shape)
    before = _payment_state(db, order.id)

    resp = _pay(matrix_app, sample_user, order.id)

    assert resp.status_code == 409, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["data"] == {"reason_code": "PAY_REFUSED", "refusal": "outside_delivery_zone"}
    assert body["message"] == BACKEND_TRANSLATIONS[PAY_REFUSAL_KEY]["en"]
    assert _payment_state(db, order.id) == before
    pay = _published_pay(matrix_app, sample_user, order.id)
    assert (pay["allowed"], pay["refusal"], pay["label"], pay["expected_amount"]) == (
        False,
        "outside_delivery_zone",
        None,
        None,
    )
    admin_row = _admin_order(matrix_app, admin_user, order.id)
    assert (admin_row["is_payable"], admin_row["payable_payment_link"]) == (False, None)
    # The raw stored link stays published for the audit row (plan §5 "Not changed"); PREPARE refuses it.
    assert admin_row["payment_link"] == STORED_LINK


def test_pay_and_the_admin_link_stay_open_for_the_same_order_inside_the_zone(
    matrix_app, db, sample_user, admin_user, driver, no_fiscalization
):
    order = _click_order(db, sample_user, driver, "failed_awaiting_date", pin=IN_ZONE)

    pay = _published_pay(matrix_app, sample_user, order.id)
    admin_row = _admin_order(matrix_app, admin_user, order.id)
    resp = _pay(matrix_app, sample_user, order.id)

    assert (pay["allowed"], pay["refusal"]) == (True, None)
    assert (admin_row["is_payable"], admin_row["payable_payment_link"]) == (True, STORED_LINK)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["payment_url"]


def test_past_its_deadline_the_refusal_is_deadline_passed_and_the_sweep_still_cancels_it(
    matrix_app, db, sample_user, driver
):
    order = _click_order(db, sample_user, driver, "zone_held", created=datetime.now(UTC) - timedelta(hours=25))

    assert _published_pay(matrix_app, sample_user, order.id)["refusal"] == "deadline_passed"
    with patch.object(send_payment_expired_notice_task, "delay") as notice:
        assert cancel_abandoned_orders() == {"cancelled_count": 1}

    notice.assert_called_once_with(order.id)
    assert fresh(db, Order, order.id).status is OrderStatus.CANCELLED


# --------------------------------------------------------------------------- the one link mint


@pytest.mark.parametrize("shape", ["zone_held", "returned_to_pool", "delivered_unpaid"])
def test_the_link_mint_refuses_an_order_outside_the_zone_and_writes_nothing(matrix_app, db, sample_user, driver, shape):
    order = _click_order(db, sample_user, driver, shape)
    payment = Payment.query.filter_by(order_id=order.id).one()
    payment.payment_link = None
    db.session.commit()

    with pytest.raises(ValidationError) as refused:
        PaymentService().create_payment_link(payment.id, channel="bot")

    assert type(refused.value) is ValidationError
    assert refused.value.error_code == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert refused.value.message == order_address_outside_zone_message()
    db.session.rollback()
    assert fresh(db, Payment, payment.id).payment_link is None


def test_the_link_mint_still_mints_for_an_order_inside_the_zone(matrix_app, db, sample_user, driver):
    order = _click_order(db, sample_user, driver, "zone_held", pin=IN_ZONE)
    payment = Payment.query.filter_by(order_id=order.id).one()

    link = PaymentService().create_payment_link(payment.id, channel="bot")

    assert link["payment_url"]


# --------------------------------------------------------------------------- return to the pool


def test_a_return_to_the_pool_restarts_the_clock_but_mints_no_link_and_pay_stays_refused(
    matrix_app,
    matrix_client,
    client,
    db,
    sample_user,
    admin_claim_headers,
    driver,
    staff_moves_at_noon,  # noqa: F811  fixture
    no_fiscalization,
):
    """The dispatch map's "Return to pool" on an unpaid out-of-zone Click stop a driver has picked up (three days
    old: no deadline binds while the driver has it). Decision 4 keeps offering the stop, so its deadline clock
    restarts (the deadline sweep must not cancel it at its old deadline); the CARD rule keeps Pay and PREPARE
    refused, and nothing mints a link."""
    noon = staff_moves_at_noon
    order = open_order(
        db,
        sample_user,
        address_at(db, sample_user, SAMARKAND),
        status=OrderStatus.OUT_FOR_DELIVERY,
        method=PaymentMethod.CLICK,
        created=noon - timedelta(days=3),
        delivery_date=(noon - timedelta(days=3)).date(),
        delivery={"status": DeliveryStatus.PICKED_UP, "delivery_person_id": driver.id},
    )
    delivery = Delivery.query.filter_by(order_id=order.id).one()

    resp = _staff_move(client, admin_claim_headers, order, delivery, "return-to-pool", to=noon.date())

    assert resp.status_code == 200, resp.get_data(as_text=True)
    moved = fresh(db, Order, order.id)
    assert moved.status is OrderStatus.CONFIRMED
    assert ensure_utc(moved.online_payable_since) == noon.astimezone(timezone.utc)
    assert moved.payment.payment_link is None
    with patch.object(customer_order_actions, "get_utc_now", lambda: noon.astimezone(timezone.utc)):
        pay = _published_pay(matrix_app, sample_user, order.id)
    assert (pay["allowed"], pay["refusal"]) == (False, "outside_delivery_zone")
    assert _prepare(matrix_client, moved)["error"] == -9


# --------------------------------------------------------------------------- the admin's payment-method change


@pytest.fixture
def workplace(db, sample_product):
    """A workplace customer with a contract bound to its office (in zone when the orders are placed)."""
    user, address = make_workplace(db)
    make_contract(db, user, sample_product)
    return user, address


def _place(app, db, user, address, product, method, *, delivery_date=None):
    """The customer's checkout (the body the clients send), at the office while it is still in zone."""
    extra = {"delivery_date": delivery_date.isoformat()} if delivery_date else {}
    resp = post_order(
        app,
        customer_headers(app, user),
        product_id=product.id,
        address_id=address.id,
        payment_method=method,
        **extra,
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return fresh(db, Order, resp.get_json()["data"]["order"]["id"])


def _preview(app, admin, order_id, method):
    resp = app.test_client().post(
        PREVIEW_URL.format(order_id), json={"new_method": method}, headers=admin_headers(app, admin)
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]


def _corporate_state(order):
    """The order's corporate prepayment ledger rows and its contract's balances."""
    return (
        sorted(
            (row.idempotency_key, getattr(row.event_type, "value", row.event_type))
            for row in CorporatePrepaymentLedger.query.filter_by(order_id=order.id)
        ),
        sorted(
            (balance.id, balance.reserved_units, balance.consumed_units)
            for balance in CorporatePrepaymentBalance.query.all()
        ),
    )


def _later():
    return date.today() + timedelta(days=3)


@pytest.mark.parametrize("dated", [True, False], ids=["zone_held", "with_delivery"])
def test_a_card_target_is_blocked_for_a_business_account_order_outside_the_zone(
    matrix_app, db, admin_user, workplace, sample_product, no_fiscalization, dated
):
    user, office = workplace
    order = _place(matrix_app, db, user, office, sample_product, "business_account", delivery_date=dated and _later())
    assert (Delivery.query.filter_by(order_id=order.id).count() == 0) is dated
    move_pin(db, office, SAMARKAND)
    order = fresh(db, Order, order.id)
    corporate_before = _corporate_state(order)

    for method in ("click", "card"):
        assert (
            ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE
            in _preview(matrix_app, admin_user, order.id, method)["blocking_reasons"]
        ), method
    assert (
        ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE
        not in _preview(matrix_app, admin_user, order.id, "cash")["blocking_reasons"]
    )
    metadata = _admin_order(matrix_app, admin_user, order.id)
    assert metadata["allowed_target_methods"] == ["cash"]

    resp = matrix_app.test_client().post(
        APPLY_URL.format(order.id),
        json={"new_method": "click", "reason": "customer asked to pay by card"},
        headers=admin_headers(matrix_app, admin_user),
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE in resp.get_data(as_text=True)
    kept = fresh(db, Order, order.id)
    assert (kept.payment_method, kept.payment.payment_method) == (
        PaymentMethod.BUSINESS_ACCOUNT,
        PaymentMethod.BUSINESS_ACCOUNT,
    )
    assert kept.payment.payment_link is None
    assert _corporate_state(kept) == corporate_before


def test_a_business_account_target_is_blocked_only_while_the_order_is_zone_held(
    matrix_app, client, db, admin_user, admin_claim_headers, workplace, sample_product
):
    """A business-account move confirms the order: refused for a zone-held one; an order whose Delivery row exists
    keeps it (decision 4), so the move is not refused for the zone."""
    user, office = workplace
    held = _place(matrix_app, db, user, office, sample_product, "cash", delivery_date=_later())
    with_row = _place(matrix_app, db, user, office, sample_product, "cash")
    if with_row.status is OrderStatus.PENDING:
        # The admin's confirm, as the Orders page sends it, while the office is still in zone: it creates the row.
        resp = client.put(
            f"{ADMIN_ORDER_URL.format(with_row.id)}/status", headers=admin_claim_headers, json={"status": "confirmed"}
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
    assert Delivery.query.filter_by(order_id=with_row.id).count() == 1
    assert Delivery.query.filter_by(order_id=held.id).count() == 0
    move_pin(db, office, SAMARKAND)

    held_preview = _preview(matrix_app, admin_user, held.id, "business_account")
    with_row_preview = _preview(matrix_app, admin_user, with_row.id, "business_account")

    assert ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE in held_preview["blocking_reasons"]
    assert "business_account" not in _admin_order(matrix_app, admin_user, held.id)["allowed_target_methods"]
    assert ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE not in with_row_preview["blocking_reasons"]


def test_the_blocking_reason_is_worded_by_the_seeded_admin_copy():
    """The admin UI words the code through `ui.orders.edit_reason.<code>` (admin_ui/src/utils/orderEditReasons.js)."""
    row = BACKEND_TRANSLATIONS[f"ui.orders.edit_reason.{ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE}"]

    assert set(row) >= {"en", "uz", "ru"}
    assert all(row[language].strip() for language in ("en", "uz", "ru"))
