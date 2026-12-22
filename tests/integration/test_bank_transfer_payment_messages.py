"""A Bank Transfer customer is told "payment received" when the money arrives, not when they order (owner, 2026-12-22).

Placing a business-account order completes its payment row at once: that is bookkeeping (the contract covers the
order), no money has moved. It used to send the Click confirmation "Payment successful!". Now the order sends
nothing about money, and the admin's contract top-up, which records the transfer that did arrive, sends the notice.

Drives the routes the clients call: the customer's checkout, the operator's phone order, the admin's top-up form and
the subscription page. Only the hop to the bot, the Celery publish and the email provider are faked.
"""

import logging
from decimal import Decimal

import pytest
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from business_app.models.corporate import CorporatePrepaymentEventType, CorporatePrepaymentLedger
from business_app.models.order import Order
from business_app.services import corporate_contract_service, customer_notices
from business_app.services.payment_service import PaymentService
from business_app.tasks import notification_tasks
from shared.enums import CorporateContractTrackingMode, EntitySubtype, OrderStatus, PaymentMethod, PaymentStatus
from tests.integration.contract_pricing_factory import (
    admin_headers,
    customer_headers,
    make_contract,
    make_workplace,
)
from tests.integration.customer_notice_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    BOT_BLOCKED,
    BOT_DOWN,
    BOT_URL,
    CHAT_ID,
    CONTRACT_KEYS,
    ROUTE,
    bot_fixture,
)
from tests.integration.test_payment_confirmation_one_per_payment import channels  # noqa: F401  (fixture)
from tests.integration.tier_discount_factory import post_order
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

PHONE_ORDER = "/api/v1/staff/operator/orders"
KIND = "corporate_topup_received"
TASK = notification_tasks.send_corporate_topup_notice_task


def _reachable(db, user, *, bot, email=None):
    user.telegram_id = CHAT_ID if bot else None
    user.is_bot_active = bot
    if email is not None:
        user.email = email
    user.preferred_language = "en"
    db.session.commit()


@pytest.fixture
def workplace(db):
    user, address = make_workplace(db)
    _reachable(db, user, bot=True)
    return user, address


# --------------------------------------------------------------------------- placing the order says nothing of money


def _assert_settled_and_silent(db, channels, order_id):
    db.session.expire_all()
    order = db.session.get(Order, order_id)
    assert order.payment_method == PaymentMethod.BUSINESS_ACCOUNT
    # The bookkeeping is unchanged: the contract covers the order, so it is settled and confirmed.
    assert (order.payment.status, order.is_paid, order.status) == (
        PaymentStatus.COMPLETED,
        True,
        OrderStatus.CONFIRMED,
    )
    assert channels.pushes == []
    assert channels.email_tasks == []
    # Marked as decided, so no re-driver of unmarked payments sends it later.
    assert PaymentService.payment_confirmation_dispatched(order.payment) is True


@pytest.mark.parametrize("allows_debt", [False, True], ids=["prepaid", "debt"])
@pytest.mark.parametrize("bot", [True, False], ids=["telegram", "email"])
def test_a_customer_bank_transfer_order_sends_no_payment_confirmation(
    app, db, workplace, sample_product, channels, allows_debt, bot
):
    user, address = workplace
    _reachable(db, user, bot=bot)
    make_contract(
        db, user, sample_product, allows_debt=allows_debt, prepaid_units=Decimal("0") if allows_debt else Decimal("50")
    )

    response = post_order(
        app,
        customer_headers(app, user),
        product_id=sample_product.id,
        address_id=address.id,
        payment_method="business_account",
    )

    assert response.status_code == 201, response.get_json()
    _assert_settled_and_silent(db, channels, Order.query.filter_by(user_id=user.id).one().id)


def test_an_operator_bank_transfer_order_sends_no_payment_confirmation(
    app, db, workplace, sample_product, operator_auth_headers, channels
):
    user, address = workplace
    make_contract(db, user, sample_product)

    response = app.test_client().post(
        PHONE_ORDER,
        json={
            "client_id": user.id,
            "items": [{"product_id": sample_product.id, "quantity": 2}],
            "delivery_address_id": address.id,
            "payment_method": "business_account",
            "delivery_notes": None,
        },
        headers=operator_auth_headers,
    )

    assert response.status_code == 201, response.get_json()
    _assert_settled_and_silent(db, channels, response.get_json()["data"]["id"])


# --------------------------------------------------------------------------- the top-up publishes the notice


@pytest.fixture
def published(monkeypatch):
    """`send_corporate_topup_notice_task.delay`, recorded with whether its ledger row was already committed: a commit
    of that session ran after the flush that wrote the row."""
    calls, uncommitted, written = [], {}, {}

    def after_flush(session, _context):
        for obj in session.new:
            if isinstance(obj, CorporatePrepaymentLedger):
                uncommitted.setdefault(id(session), []).append(obj)

    def after_commit(session):
        if not session.in_nested_transaction():
            for obj in uncommitted.pop(id(session), []):
                written[inspect(obj).identity[0]] = True

    def delay(ledger_entry_id):
        calls.append((ledger_entry_id, written.get(ledger_entry_id, False)))

    event.listen(Session, "after_flush", after_flush)
    event.listen(Session, "after_commit", after_commit)
    monkeypatch.setattr(TASK, "delay", delay)
    yield calls
    event.remove(Session, "after_flush", after_flush)
    event.remove(Session, "after_commit", after_commit)


def _topup(app, admin, contract_id, **body):
    """The admin form's payload (CorporateContracts.js `handleTopupSubmit`)."""
    return app.test_client().post(
        f"/api/v1/admin/corporate/contracts/{contract_id}/prepayments/topup",
        json={"transfer_ref": None, "notes": None, **body},
        headers=admin_headers(app, admin),
    )


def _topped_up(app, admin, contract_id, product_id, **body):
    response = _topup(app, admin, contract_id, **{"product_id": product_id, "units": 100, **body})
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]["ledger_entry"]["id"]


def test_each_saved_topup_publishes_one_notice_after_the_commit(
    app, db, admin_user, workplace, sample_product, published
):
    contract, _row = make_contract(db, workplace[0], sample_product)

    first = _topped_up(app, admin_user, contract.id, sample_product.id)
    second = _topped_up(app, admin_user, contract.id, sample_product.id)

    assert published == [(first, True), (second, True)]


@pytest.mark.parametrize("body", [{"units": 0}, {"units": -5}, {"product_id": 987654}])
def test_a_refused_topup_publishes_nothing(app, db, admin_user, workplace, sample_product, published, body):
    contract, _row = make_contract(db, workplace[0], sample_product)

    response = _topup(app, admin_user, contract.id, **{"product_id": sample_product.id, "units": 5, **body})

    assert response.status_code == 400, response.get_json()
    assert published == []


def test_a_broker_failure_keeps_the_saved_topup(app, db, admin_user, workplace, sample_product, monkeypatch, caplog):
    contract, _row = make_contract(db, workplace[0], sample_product)

    def broker_down(ledger_entry_id):
        raise ConnectionError("broker unreachable")

    monkeypatch.setattr(TASK, "delay", broker_down)
    corporate_contract_service.logger.addHandler(caplog.handler)
    try:
        entry_id = _topped_up(app, admin_user, contract.id, sample_product.id)
    finally:
        corporate_contract_service.logger.removeHandler(caplog.handler)

    db.session.expire_all()
    assert db.session.get(CorporatePrepaymentLedger, entry_id).units == Decimal("100.00")
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        f"Failed to publish the top-up notice for ledger entry {entry_id}"
    ]


def test_a_manual_adjustment_publishes_nothing(app, db, admin_user, sample_product, published):
    store, _address = make_workplace(db, subtype=EntitySubtype.GROCERY_STORE)
    contract, _row = make_contract(db, store, sample_product, tracking_mode=CorporateContractTrackingMode.AMOUNT)

    response = app.test_client().post(
        f"/api/v1/admin/corporate/contracts/{contract.id}/adjustments",
        json={"amount": -50000, "reason": "Write-off"},
        headers=admin_headers(app, admin_user),
    )

    assert response.status_code == 201, response.get_json()
    assert published == []


# --------------------------------------------------------------------------- what the notice says


def test_the_telegram_payload_is_exact(app, db, admin_user, workplace, sample_product, published, bot):
    user, _address = workplace
    user.preferred_language = "uz"
    db.session.commit()
    contract, _row = make_contract(db, user, sample_product, prepaid_units=Decimal("40"))
    entry_id = _topped_up(app, admin_user, contract.id, sample_product.id, amount=1800000)

    assert TASK(entry_id) == "telegram"

    assert bot.calls == [
        {
            "endpoint": ROUTE,
            "request_id": f"{KIND}:{entry_id}",
            "payload": {
                "notice_id": f"{KIND}:{entry_id}",
                "kind": KIND,
                "telegram_id": CHAT_ID,
                "language": "uz",
                "topup_id": entry_id,
                "contract_number": contract.contract_number,
                "product_name": sample_product.localized_name("uz"),
                "units": 100.0,
                "amount": 1800000.0,
                "balance_units": 140.0,
                "owed_units": 0.0,
            },
        }
    ]
    assert set(bot.calls[0]["payload"]) == CONTRACT_KEYS[KIND]


@pytest.mark.parametrize("amount", [None, 0])
def test_no_amount_is_sent_when_the_admin_entered_none(
    app, db, admin_user, workplace, sample_product, published, bot, amount
):
    contract, _row = make_contract(db, workplace[0], sample_product)
    entry_id = _topped_up(app, admin_user, contract.id, sample_product.id, amount=amount)

    assert TASK(entry_id) == "telegram"
    assert bot.calls[0]["payload"]["amount"] is None


def test_a_company_still_in_debt_is_told_what_is_left_to_pay(
    app, db, admin_user, workplace, sample_product, published, bot
):
    contract, _row = make_contract(db, workplace[0], sample_product, allows_debt=True, prepaid_units=Decimal("-120"))
    entry_id = _topped_up(app, admin_user, contract.id, sample_product.id)

    assert TASK(entry_id) == "telegram"
    payload = bot.calls[0]["payload"]
    assert (payload["balance_units"], payload["owed_units"]) == (0.0, 20.0)


def test_a_blocked_bot_falls_back_to_email(
    app, db, admin_user, workplace, sample_product, published, bot, monkeypatch
):
    contract, _row = make_contract(db, workplace[0], sample_product, prepaid_units=Decimal("40"))
    entry_id = _topped_up(app, admin_user, contract.id, sample_product.id, amount=1800000)
    bot.answer = BOT_BLOCKED

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as post:
        assert TASK(entry_id) == "email"

    [call] = post.call_args_list
    assert call.args[0] == BREVO_URL
    body = call.kwargs["json"]
    assert body["subject"] == "We received your bank transfer - Aqua Element"
    for fact in (contract.contract_number, "<strong>100</strong>", "1,800,000", "<strong>140</strong>"):
        assert fact in body["htmlContent"]


def test_a_bot_outage_retries(app, db, admin_user, workplace, sample_product, published, bot, monkeypatch):
    contract, _row = make_contract(db, workplace[0], sample_product)
    entry_id = _topped_up(app, admin_user, contract.id, sample_product.id)
    bot.answer = BOT_DOWN

    class Retried(Exception):
        pass

    def retry(exc=None, **options):
        assert isinstance(exc, customer_notices.RetryableNoticeError)
        raise Retried()

    monkeypatch.setattr(TASK, "retry", retry)
    with pytest.raises(Retried):
        TASK(entry_id)


def test_only_a_topup_row_is_announced(app, db, workplace, sample_product, channels, bot):
    user, address = workplace
    make_contract(db, user, sample_product)
    placed = post_order(
        app,
        customer_headers(app, user),
        product_id=sample_product.id,
        address_id=address.id,
        payment_method="business_account",
    )
    assert placed.status_code == 201, placed.get_json()
    reserve = CorporatePrepaymentLedger.query.filter_by(event_type=CorporatePrepaymentEventType.RESERVE).one()

    assert customer_notices.send_corporate_topup_received(reserve.id) == "skipped:not_a_topup"
    assert customer_notices.send_corporate_topup_received(987654) == "skipped:topup_missing"
    assert bot.calls == []


# --------------------------------------------------------------------------- where the order's payment is worded


def test_a_bank_transfer_order_is_never_labelled_paid(app, db, workplace, sample_product, channels):
    """The subscription card, the pay note and the history row all word the payment through these functions."""
    from business_app.services import subscription_display
    from business_app.utils.local_windows import local_date

    user, address = workplace
    make_contract(db, user, sample_product)
    placed = post_order(
        app,
        customer_headers(app, user),
        product_id=sample_product.id,
        address_id=address.id,
        payment_method="business_account",
    )
    assert placed.status_code == 201, placed.get_json()
    order = Order.query.filter_by(user_id=user.id).one()
    assert order.is_paid is True

    assert subscription_display.payment_status_code(order) == "bank_transfer"
    summary = subscription_display._payment_summary(order, local_date())
    assert (summary["payment_status"]["code"], summary["can_pay"]) == ("bank_transfer", False)
    assert subscription_display.history_chip(order)["code"] == "placed"
