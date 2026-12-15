"""Late genuine Click Completes landing on non-live payments (policy: accept/reverse/credit)."""

from decimal import Decimal

import pytest

from business_app import db
from business_app.models.delivery import DeliveryPerson
from business_app.models.order import Order
from business_app.models.payment import CashCollectionAllocation, CashCollectionEvent, Payment, PaymentTransaction
from business_app.models.user import User
from business_app.services.cash_collection_service import CashCollectionService
from shared.enums import CashCollectionSource, DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus

from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import collect_on_trip, driver_headers
from tests.integration.fake_gateways import make_click_webhook_form
from tests.integration.payment_builders import delivered_debt, seed_click_payment
from tests.integration.test_late_click_after_cash_conversion import audit_events  # noqa: F401  (fixture)
from tests.integration.test_payment_confirmation_after_commit import late_debit_notices  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import delivery_for, order_with_lines, ten_litre, trip_category, trip_driver


WEBHOOK_URL = "/api/v1/payments/webhook/click"


def _post_complete(client, order, payment, click_trans_id, *, error=0, click_paydoc_id="20260708000042"):
    from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY

    form = make_click_webhook_form(
        action="1",
        click_trans_id=click_trans_id,
        merchant_trans_id=order.order_number,
        amount=str(int(order.total_amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(payment.id),
        error=error,
        click_paydoc_id=click_paydoc_id,
    )
    return client.post(WEBHOOK_URL, data=form, content_type="application/x-www-form-urlencoded")


class TestLateCompleteAcceptAndFulfill:
    def test_genuine_late_complete_on_cancelled_payment_accepts_and_fulfills(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        order = order_with_address
        payment = seed_click_payment(db, order)
        # Simulate the reconcile auto-cancel that raced the debit.
        payment.status = PaymentStatus.CANCELLED
        payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="910001")
        assert resp.status_code == 200
        assert resp.get_json()["error"] == 0  # success, NOT -9

        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        assert payment.status == PaymentStatus.COMPLETED
        assert payment.failure_reason is None
        assert payment.provider_transaction_id == "910001"
        assert Order.query.get(order.id).status == OrderStatus.CONFIRMED
        assert Order.query.get(order.id).is_paid is True
        txn = PaymentTransaction.query.filter_by(
            payment_id=payment.id, transaction_type="click_complete_late_accepted"
        ).one()
        assert txn.provider_transaction_id == "910001"
        assert txn.success is True

    def test_genuine_late_complete_on_failed_payment_accepts(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        order = order_with_address
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.FAILED
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="910002")
        assert resp.get_json()["error"] == 0
        db.session.expire_all()
        assert Payment.query.get(payment.id).status == PaymentStatus.COMPLETED

    def test_non_genuine_complete_on_cancelled_payment_keeps_minus_9(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        order = order_with_address
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        db.session.commit()

        # error != 0 -> not a genuine debit -> existing -9 behavior.
        resp = _post_complete(matrix_client, order, payment, click_trans_id="910003", error=-1)
        assert resp.get_json()["error"] == -9
        db.session.expire_all()
        assert Payment.query.get(payment.id).status == PaymentStatus.CANCELLED

    def test_winner_ids_not_clobbered_by_late_callback(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        """A duplicate Complete (different trans id) must not overwrite the winner's ids."""
        order = order_with_address
        payment = seed_click_payment(db, order)
        r1 = _post_complete(matrix_client, order, payment, click_trans_id="910010")
        assert r1.get_json()["error"] == 0

        r2 = _post_complete(matrix_client, order, payment, click_trans_id="910011")
        assert r2.get_json()["error"] == -4
        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        assert payment.provider_transaction_id == "910010"  # winner preserved
        assert (payment.provider_data or {}).get("click", {}).get("click_trans_id") == "910010"


class TestDuplicateChargeAutoReversal:
    def test_second_genuine_complete_records_duplicate_and_enqueues_reversal(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, monkeypatch
    ):
        order = order_with_address
        payment = seed_click_payment(db, order)
        r1 = _post_complete(matrix_client, order, payment, click_trans_id="920001", click_paydoc_id="777001")
        assert r1.get_json()["error"] == 0

        enqueued = []
        from business_app.tasks import payment_tasks as pt

        monkeypatch.setattr(
            pt.reverse_click_payment_task, "delay", lambda *a, **k: enqueued.append((a, k))
        )
        r2 = _post_complete(matrix_client, order, payment, click_trans_id="920002", click_paydoc_id="777002")
        assert r2.get_json()["error"] == -4

        db.session.expire_all()
        txn = PaymentTransaction.query.filter_by(
            payment_id=payment.id, transaction_type="click_duplicate_charge"
        ).one()
        assert txn.status == "pending_reversal"
        assert txn.provider_transaction_id == "920002"
        assert txn.success is False
        # Exact enqueue payload: the INCOMING paydoc id, never the winner's.
        assert enqueued == [((payment.id, "777002", "920002"), {})]

    def test_kill_switch_disables_auto_reversal_but_keeps_record(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, monkeypatch
    ):
        # setitem, not a plain write: the app is session-scoped and the switch must not stay off for later tests.
        monkeypatch.setitem(matrix_app.config, "CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED", False)
        order = order_with_address
        payment = seed_click_payment(db, order)
        _post_complete(matrix_client, order, payment, click_trans_id="920011", click_paydoc_id="777011")

        enqueued = []
        from business_app.tasks import payment_tasks as pt

        monkeypatch.setattr(pt.reverse_click_payment_task, "delay", lambda *a, **k: enqueued.append((a, k)))
        r2 = _post_complete(matrix_client, order, payment, click_trans_id="920012", click_paydoc_id="777012")
        assert r2.get_json()["error"] == -4
        assert enqueued == []
        db.session.expire_all()
        assert PaymentTransaction.query.filter_by(
            payment_id=payment.id, transaction_type="click_duplicate_charge"
        ).count() == 1


class TestLateDebitAfterOfflineSettlement:
    def _settle_offline(self, payment):
        """Simulate convert_electronic_order_to_cash + driver cash collection."""
        # Read the (post-commit-expired) user_id BEFORE mutating so the load it
        # triggers doesn't autoflush a half-set cash payment.
        collector_id = payment.user_id
        payment.payment_method = PaymentMethod.CASH
        payment.status = PaymentStatus.COMPLETED
        # ck_payments_cash_completed_requires_collector: a completed cash payment
        # must record its collector. Any valid user id satisfies the FK + check.
        payment.collected_by = collector_id
        payment.order.payment_method = PaymentMethod.CASH
        payment.order.is_paid = True
        db.session.commit()

    def test_late_debit_after_cash_settlement_restores_the_click_rail(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, monkeypatch
    ):
        """SUPERSEDED BEHAVIOUR — this used to credit the Click money and answer -4.

        Owner ruling 2026-08-24 (case C): Click processed a real debit, so the
        order settles on the Click rail and Click gets the fiscal receipt it is
        owed; the driver's banked cash becomes the customer's prepaid credit
        instead. Full end-to-end coverage, including the cash re-booking and the
        driver's session staying intact, lives in
        tests/integration/test_case_c_late_click_after_cash.py — this fixture
        hand-builds the settled state and so has no allocation to reverse.
        """
        order = order_with_address
        payment = seed_click_payment(db, order)
        self._settle_offline(payment)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="940001", click_paydoc_id="778001")
        assert resp.get_json()["error"] == 0

        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        assert payment.payment_method == PaymentMethod.CLICK, "the Click rail must be restored"
        assert payment.status == PaymentStatus.COMPLETED
        assert Order.query.get(order.id).payment_method == PaymentMethod.CLICK

        txn = PaymentTransaction.query.filter_by(
            payment_id=payment.id, transaction_type="click_late_complete_after_cash_settlement"
        ).one()
        assert txn.success is True

        # The money is booked on the payment, NOT parked as an orphan credit.
        assert CashCollectionEvent.query.filter_by(
            idempotency_key="click-late-debit:940001"
        ).count() == 0

    def test_replayed_late_debit_after_cash_settlement_is_idempotent(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, monkeypatch
    ):
        """A Click re-send must not credit twice, restore twice, or record a
        second transaction."""
        order = order_with_address
        payment = seed_click_payment(db, order)
        self._settle_offline(payment)

        first = _post_complete(matrix_client, order, payment, click_trans_id="940002", click_paydoc_id="778002")
        second = _post_complete(matrix_client, order, payment, click_trans_id="940002", click_paydoc_id="778002")

        # error 0 is terminal, so the webhook idempotency layer caches it and
        # replays the SAME body (api/payments.py:786) rather than re-running the
        # handler. Either way the contract is: no error, and no second effect.
        assert first.get_json()["error"] == 0
        assert second.status_code == 200
        assert second.get_json()["error"] in (0, -4), "a protocol retry must be an idempotent ack"

        db.session.expire_all()
        assert PaymentTransaction.query.filter_by(
            payment_id=payment.id, transaction_type="click_late_complete_after_cash_settlement"
        ).count() == 1
        assert CashCollectionEvent.query.filter_by(
            idempotency_key="click-late-debit:940002"
        ).count() == 0

    def test_late_debit_on_dead_cancelled_order_credits_and_keeps_cancelled(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, monkeypatch
    ):
        """Amendment (2026-07-08): a genuine debit on a CANCELLED payment whose
        order is dead (NOT PENDING, NOT settled) must NOT re-fulfill — it falls
        to the prepaid-credit path; payment and order stay cancelled."""
        order = order_with_address
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
        order.status = OrderStatus.CANCELLED
        order.is_paid = False
        db.session.commit()

        from business_app.services.notification_service import NotificationService

        monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="940003", click_paydoc_id="778003")
        assert resp.get_json()["error"] == -4

        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        assert payment.status == PaymentStatus.CANCELLED
        assert Order.query.get(order.id).status == OrderStatus.CANCELLED

        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:940003").one()
        assert event.customer_id == payment.user_id
        assert event.proof_data["order_id"] == order.id
        assert event.source == CashCollectionSource.BACKFILL


class TestLateCompleteOnLiveOrderPastPending:
    """Prod incident TG_000413_26 (order 1100 / payment 1204, 2026-08-21).

    The re-fulfil gate was `order.status == OrderStatus.PENDING`. The order was
    CONFIRMED and out for delivery when the genuine late debit landed, so the
    money fell through to `_credit_late_debit`, which labelled a live order
    "cancelled/unfulfillable", parked 54 000 as prepaid credit and left the
    order unpaid and un-fiscalized. The order was DELIVERED 57 minutes later.

    Note the same fact is read in two places and used to mean opposite things:
    `reconcile_pending_payments` treats past-PENDING as "still live, protect it"
    (payment_tasks.py PAY-007 guard), while this gate treated it as "dead".
    """

    @pytest.mark.parametrize("order_status", [
        OrderStatus.CONFIRMED,
        OrderStatus.PREPARING,
        OrderStatus.OUT_FOR_DELIVERY,
    ])
    def test_live_unpaid_order_past_pending_is_fulfilled_not_credited(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, order_status
    ):
        order = order_with_address
        order.status = order_status
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="920001")

        assert resp.status_code == 200
        assert resp.get_json()["error"] == 0, "a live unpaid order must accept the debit"

        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        order = Order.query.get(order.id)

        assert payment.status == PaymentStatus.COMPLETED
        assert payment.failure_reason is None
        assert order.is_paid is True, "the order the customer paid for must read paid"
        assert order.status == order_status, "settling must not move the order backwards"

        # The money must settle the order, NOT become floating customer credit.
        assert CashCollectionEvent.query.filter_by(
            source=CashCollectionSource.BACKFILL
        ).count() == 0, "a live order must never divert the debit to prepaid credit"

    def test_delivered_order_still_takes_the_credit_path(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        """A genuinely dead/settled order keeps the existing credit behaviour —
        the gate widens to LIVE statuses only, it does not become unconditional."""
        order = order_with_address
        order.status = OrderStatus.DELIVERED
        order.is_paid = True
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="920002")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        assert Payment.query.get(payment.id).status == PaymentStatus.CANCELLED
        assert CashCollectionEvent.query.filter_by(source=CashCollectionSource.BACKFILL).count() == 1

    def test_cancelled_order_still_takes_the_credit_path(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization
    ):
        order = order_with_address
        order.status = OrderStatus.CANCELLED
        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="920003")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        assert CashCollectionEvent.query.filter_by(source=CashCollectionSource.BACKFILL).count() == 1


class TestLateAcceptReReserveIsAllOrNothing:
    """`_accept_late_complete` has the same bare-`except Exception` shape as
    Case C: the debit is genuine, so the payment must end COMPLETED whatever
    the marking-code pool says. Before the all-or-nothing restructure the
    swallowed shortfall still left an earlier line's code committed as
    RESERVED against a payment no cancel-cascade will ever reach."""

    def test_a_short_pool_leaves_no_reservation_but_the_payment_still_completes(
        self, matrix_client, matrix_app, db, order_with_address, sample_product,
        no_fiscalization, two_line_order_with_one_short_pool,
    ):
        from business_app.models.order import OrderItemMarkingCodeAllocation
        from business_app.models.product import ProductMarkingCode
        from shared.enums import MarkingCodeStatus

        order = order_with_address
        product_a, _product_b = two_line_order_with_one_short_pool(order, sample_product)

        payment = seed_click_payment(db, order)
        payment.status = PaymentStatus.CANCELLED
        payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
        db.session.commit()

        resp = _post_complete(matrix_client, order, payment, click_trans_id="910777")
        assert resp.status_code == 200
        assert resp.get_json()["error"] == 0, "a genuine late debit must still be accepted"

        db.session.expire_all()
        payment = Payment.query.get(payment.id)
        assert payment.status == PaymentStatus.COMPLETED
        assert payment.payment_method == PaymentMethod.CLICK

        assert ProductMarkingCode.query.filter_by(
            product_id=product_a.id, status=MarkingCodeStatus.RESERVED
        ).count() == 0, (
            "product A's code must not be stranded RESERVED by a swallowed shortfall"
        )
        assert ProductMarkingCode.query.filter_by(
            product_id=product_a.id, status=MarkingCodeStatus.AVAILABLE
        ).count() == 1
        assert OrderItemMarkingCodeAllocation.query.filter_by(order_id=order.id).count() == 0


# --------------------------------------------------------------------------- #
# Owner rules 1, 2, 7 (2026-12-02): late Click money pays the customer's open
# debts oldest first, the rest stays prepaid balance; a CASH payment it completes
# names no collector and reads settled from the balance.
# --------------------------------------------------------------------------- #

ADJUST_URL = "/api/v1/admin/staff/cash-reconciliation/events/{}/adjust"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"


def _dead_click_order(db, order, amount):
    """Order X: a Click order the customer abandoned, cancelled with its payment, for `amount`."""
    order.total_amount = Decimal(str(amount))
    order.status = OrderStatus.CANCELLED
    order.is_paid = False
    payment = seed_click_payment(db, order)
    payment.status = PaymentStatus.CANCELLED
    payment.failure_reason = "Auto-cancelled: gateway status unknown past timeout"
    db.session.commit()
    return payment


def _live_allocations(event_id):
    return (
        CashCollectionAllocation.query.filter(
            CashCollectionAllocation.cash_collection_event_id == event_id,
            CashCollectionAllocation.reversed_at.is_(None),
        )
        .order_by(CashCollectionAllocation.allocation_order.asc(), CashCollectionAllocation.id.asc())
        .all()
    )


def _stamp(payment_id):
    """(status, amount_collected, outstanding_amount, collected_by, settled_from_balance) of a payment."""
    payment = Payment.query.get(payment_id)
    return (
        payment.status,
        payment.amount_collected,
        payment.outstanding_amount,
        payment.collected_by,
        payment.settled_from_balance,
    )


def _paid_from_balance(payment_id, amount):
    """Rule 7: fully paid by money with no banknotes behind it, so nobody is its collector."""
    assert _stamp(payment_id) == (PaymentStatus.COMPLETED, Decimal(str(amount)), Decimal("0.00"), None, True)
    assert Payment.query.get(payment_id).order.is_paid is True


def _cash_order_at_the_door(db, customer, driver, *, amount, payment_key):
    """SETUP ONLY: the customer's next cash order P, OUT_FOR_DELIVERY with its PENDING cash payment, the driver at
    the door (ARRIVED). Returns (order, payment, delivery)."""
    water = ten_litre(db, trip_category(db), counted=False)
    water.base_price = Decimal(str(amount))
    order = order_with_lines(db, customer, [(water, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    payment = Payment(
        order_id=order.id,
        user_id=customer.id,
        payment_method=PaymentMethod.CASH,
        amount=Decimal(str(amount)),
        amount_collected=Decimal("0.00"),
        outstanding_amount=Decimal(str(amount)),
        currency="UZS",
        status=PaymentStatus.PENDING,
        payment_id=payment_key,
    )
    db.session.add(payment)
    db.session.commit()
    delivery = delivery_for(db, order, driver, DeliveryStatus.ARRIVED)
    return order, payment, delivery


def _tap_delivered(client, app, driver, order, delivery, cash="0"):
    """The staff bot's Delivered tap, with the body `StaffAPIClient` sends."""
    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": cash}, delivery_address_id=order.delivery_address_id
    )
    return client.put(STAFF_STATUS.format(delivery.id), json=body, headers=driver_headers(app, driver))


def _driver_cash_events(driver):
    """Every cash event naming the driver as collector: (amount, notes). The Delivered with cash 0 records one
    zero-amount "No cash collected at delivery" row and nothing else."""
    db.session.expire_all()
    return [
        (e.amount, e.notes)
        for e in CashCollectionEvent.query.filter_by(collector_user_id=driver.id).order_by(CashCollectionEvent.id)
    ]


NO_CASH_AT_THE_DOOR = [(Decimal("0.00"), "No cash collected at delivery")]


def _driver_cash_total(driver):
    """The driver's cash count the admin reads (`DeliveryPerson.total_cash_collected`)."""
    db.session.expire_all()
    return DeliveryPerson.query.filter_by(user_id=driver.id).one().total_cash_collected


def _door_cash_on(db, debt, driver, amount):
    """SETUP ONLY: `driver` took `amount` of banknotes for `debt` at its door (a delivery_completion event of the
    debt's order, paid onto it). Returns the event."""
    delivery = delivery_for(db, debt.order, driver, DeliveryStatus.DELIVERED)
    return CashCollectionService().post_collection(
        customer_id=debt.user_id,
        amount=Decimal(str(amount)),
        source="delivery_completion",
        collector_user_id=driver.id,
        recorded_by_user_id=driver.id,
        order_id=debt.order_id,
        delivery_id=delivery.id,
        notes="Paid at the door",
        manual_allocations=[{"payment_id": debt.id, "amount": Decimal(str(amount))}],
        allocation_mode="manual",
    )


@pytest.fixture
def quiet_notifications(monkeypatch):
    """External I/O: every `NotificationService.send_notification`, bound against the real method, recorded and never
    sent."""
    import inspect

    from business_app.services.notification_service import NotificationService

    signature = inspect.signature(NotificationService.send_notification)
    sent = []

    def send_notification(self, *args, **kwargs):
        sent.append(signature.bind(self, *args, **kwargs).arguments)
        return {}

    monkeypatch.setattr(NotificationService, "send_notification", send_notification)
    return sent


class TestLateClickMoneyPaysOpenDebtsOldestFirst:
    """Prod: a late Click debit that fully paid an old CASH debt raised "Cash payment cannot be marked COMPLETED
    without a collector" on every retry, so Click retried forever and nothing was booked. Owner (rules 1, 2, 7):
    late Click money pays the customer's open debts oldest first (never a live gateway payment), the rest stays
    prepaid balance, and a cash debt it completes names no collector: it reads settled from the balance."""

    def test_a_late_debit_fully_pays_a_cash_debt_with_no_collector(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, audit_events,
    ):
        order = order_with_address
        customer = User.query.get(order.user_id)
        debt = delivered_debt(db, customer, amount=20000)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950001", click_paydoc_id="779001")

        assert resp.status_code == 200, resp.get_data(as_text=True)
        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert event.idempotency_key == "click-late-debit:950001"
        assert (event.amount, event.unapplied_amount, event.collector_user_id, event.driver_cash_session_id) == (
            Decimal("20000.00"),
            Decimal("0.00"),
            None,
            None,
        )
        assert [(a.payment_id, a.allocation_mode, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (debt.id, "auto", Decimal("20000.00"))
        ]
        _paid_from_balance(debt.id, 20000)
        assert late_debit_notices.published == []
        [audit] = [e for e in audit_events if e.get("action") == "click_late_debit_credited"]
        assert audit["additional_data"]["debts_paid"] == [debt.id]
        assert audit["additional_data"]["left_as_prepaid_balance"] == "0.00"

        replay = _post_complete(matrix_client, order, payment, click_trans_id="950001", click_paydoc_id="779001")

        assert replay.get_json()["error"] == -4
        db.session.expire_all()
        assert CashCollectionEvent.query.filter_by(customer_id=customer.id).count() == 1
        _paid_from_balance(debt.id, 20000)
        assert late_debit_notices.published == []

    def test_a_late_debit_part_pays_a_cash_debt(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices,
    ):
        order = order_with_address
        customer = User.query.get(order.user_id)
        debt = delivered_debt(db, customer, amount=30000)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950002", click_paydoc_id="779002")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert event.unapplied_amount == Decimal("0.00")
        assert _stamp(debt.id) == (
            PaymentStatus.PARTIALLY_PAID,
            Decimal("20000.00"),
            Decimal("10000.00"),
            None,
            False,
        )
        assert late_debit_notices.published == []

    def test_a_late_debit_pays_debts_oldest_first_then_keeps_the_rest(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, audit_events,
    ):
        order = order_with_address
        customer = User.query.get(order.user_id)
        cash_debt = delivered_debt(db, customer, amount=8000)
        edited_up = delivered_debt(db, customer, method=PaymentMethod.CLICK, amount=25000, collected=20000)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950003", click_paydoc_id="779003")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert [(a.payment_id, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (cash_debt.id, Decimal("8000.00")),
            (edited_up.id, Decimal("5000.00")),
        ]
        _paid_from_balance(cash_debt.id, 8000)
        # The grown Click order's cash extra is paid too; a non-cash row needs no flag and gets no collector.
        assert _stamp(edited_up.id) == (PaymentStatus.COMPLETED, Decimal("25000.00"), Decimal("0.00"), None, False)
        assert event.unapplied_amount == Decimal("7000.00")
        assert late_debit_notices.published == [((customer.id, order.order_number, "7000.00"), {})]
        [audit] = [e for e in audit_events if e.get("action") == "click_late_debit_credited"]
        assert audit["additional_data"]["debts_paid"] == [cash_debt.id, edited_up.id]
        assert audit["additional_data"]["left_as_prepaid_balance"] == "7000.00"

    def test_a_late_debit_never_pays_a_pending_click_order(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices,
    ):
        """Rule 2: a Click order still waiting on its own Click payment is paid by nothing else (fiscalization must
        not mix orders), so the whole debit stays balance."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        pending = delivered_debt(db, customer, method=PaymentMethod.CLICK, amount=15000)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950009", click_paydoc_id="779009")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert event.unapplied_amount == Decimal("20000.00")
        assert _live_allocations(event.id) == []
        assert _stamp(pending.id) == (PaymentStatus.PENDING, Decimal("0.00"), Decimal("15000.00"), None, False)
        assert CashCollectionAllocation.query.filter_by(payment_id=pending.id).count() == 0
        assert late_debit_notices.published == [((customer.id, order.order_number, "20000.00"), {})]

    def test_a_late_debit_that_only_part_pays_a_debt_tells_nobody_of_credit(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, audit_events,
    ):
        order = order_with_address
        customer = User.query.get(order.user_id)
        edited_up = delivered_debt(db, customer, method=PaymentMethod.CLICK, amount=25000, collected=20000)
        payment = _dead_click_order(db, order, 4000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950004", click_paydoc_id="779004")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert event.unapplied_amount == Decimal("0.00")
        electronic = Payment.query.get(edited_up.id)
        assert (electronic.status, electronic.amount_collected, electronic.outstanding_amount) == (
            PaymentStatus.PARTIALLY_PAID,
            Decimal("24000.00"),
            Decimal("1000.00"),
        )
        assert late_debit_notices.published == []
        [audit] = [e for e in audit_events if e.get("action") == "click_late_debit_credited"]
        assert audit["additional_data"]["debts_paid"] == [edited_up.id]
        assert audit["additional_data"]["left_as_prepaid_balance"] == "0.00"

    def test_a_correction_replay_keeps_the_rule(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, admin_claim_headers,
    ):
        """The admin's correction voids the event and replays it; the replay carries the flow, so it pays the same
        cash debt with no collector (the correcting admin is not stamped), and a correction down reopens the debt and
        clears the flag."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        debt = delivered_debt(db, customer, amount=20000)
        payment = _dead_click_order(db, order, 20000)
        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950005", click_paydoc_id="779005"
        ).get_json()["error"] == -4
        event_id = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950005").one().id

        resp = matrix_client.post(
            ADJUST_URL.format(event_id),
            json={"new_amount": 20000, "reason": "re-check click debit"},
            headers=admin_claim_headers,
        )

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        replacement = CashCollectionEvent.query.get(resp.get_json()["data"]["cash_collection_event"]["id"])
        assert replacement.id != event_id
        assert replacement.proof_data["flow"] == "click_late_debit"
        assert [(a.payment_id, a.allocated_amount) for a in _live_allocations(replacement.id)] == [
            (debt.id, Decimal("20000.00"))
        ]
        _paid_from_balance(debt.id, 20000)

        down = matrix_client.post(
            ADJUST_URL.format(replacement.id),
            json={"new_amount": 10000, "reason": "re-check click debit"},
            headers=admin_claim_headers,
        )

        assert down.status_code == 200, down.get_json()
        db.session.expire_all()
        assert _stamp(debt.id) == (PaymentStatus.PARTIALLY_PAID, Decimal("10000.00"), Decimal("10000.00"), None, False)
        assert Payment.query.get(debt.id).order.is_paid is False

    def test_reserved_late_click_credit_settles_the_next_order_with_no_collector(
        self, app, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices,
    ):
        """The debit lands while the customer's next cash order P (15 000) is on its way: the balance is held on P
        and, covering it whole, settles it at once (`settle_reserved_prepayment_if_covered`): P reads paid from the
        balance with no collector. The driver's Delivered at P's door (cash 0) takes no money, so he does not become
        P's collector and his cash count does not move; 5 000 stays balance."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        driver = trip_driver(db, "Dilshod", telegram_id="910000451")
        next_order, next_payment, delivery = _cash_order_at_the_door(
            db, customer, driver, amount=15000, payment_key="pay_next_order_b4"
        )
        payment = _dead_click_order(db, order, 20000)

        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950006", click_paydoc_id="779006"
        ).get_json()["error"] == -4

        db.session.expire_all()
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950006").one()
        [held] = _live_allocations(event.id)
        assert (held.payment_id, held.allocation_mode, held.allocated_amount) == (
            next_payment.id,
            "prepaid_credit",
            Decimal("15000.00"),
        )
        assert held.allocation_metadata["settled_pre_delivery"] is True
        assert event.unapplied_amount == Decimal("5000.00")
        _paid_from_balance(next_payment.id, 15000)
        cash_before = _driver_cash_total(driver)

        resp = _tap_delivered(matrix_client, app, driver, next_order, delivery)

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        _paid_from_balance(next_payment.id, 15000)
        assert CashCollectionEvent.query.get(event.id).unapplied_amount == Decimal("5000.00")
        assert _driver_cash_events(driver) == NO_CASH_AT_THE_DOOR
        assert _driver_cash_total(driver) == cash_before

    def test_a_linked_accounts_held_click_credit_is_spent_at_the_door_with_no_collector(
        self, app, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, admin_claim_headers,
    ):
        """One person, two phone accounts. The late Click debit lands on the first account; the second account's
        cash order P (15 000) is on its way. The balance is held on P, but a linked account's credit stays a hold
        until the door (an unlink must still be able to release it), so the driver's Delivered (cash 0) is what
        spends it (`consume_reserved_prepayment_for_payment`, the driver passed as the fallback collector). It is
        gateway money: nobody is P's collector, and the driver's cash count does not move."""
        from datetime import UTC, datetime

        from business_app.models.user import UserAddress
        from shared.enums import UserRole, UserStatus, UserType

        order = order_with_address
        customer = User.query.get(order.user_id)
        second = User(
            email="second-phone@example.com",
            phone="+998901119971",
            password_hash="x" * 60,
            first_name="Linked",
            last_name="Customer",
            user_type=UserType.INDIVIDUAL,
            role=UserRole.CUSTOMER,
            status=UserStatus.ACTIVE,
            is_verified=True,
            phone_verified_at=datetime.now(UTC),
        )
        db.session.add(second)
        db.session.flush()
        db.session.add(
            UserAddress(
                user_id=second.id, title="Home", full_address="Home 1", street_address="Home 1", city="Tashkent",
                latitude=41.31, longitude=69.28, is_default=True,
            )
        )
        db.session.commit()
        linked = matrix_client.post(
            f"/api/v1/admin/users/{customer.id}/link",
            json={"secondaryUserId": second.id, "reason": "same person, second phone"},
            headers=admin_claim_headers,
        )
        assert linked.status_code == 201, linked.get_json()
        driver = trip_driver(db, "Dilshod", telegram_id="910000456")
        next_order, next_payment, delivery = _cash_order_at_the_door(
            db, second, driver, amount=15000, payment_key="pay_next_order_b4_linked"
        )
        payment = _dead_click_order(db, order, 20000)

        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950011", click_paydoc_id="779011"
        ).get_json()["error"] == -4

        db.session.expire_all()
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950011").one()
        assert [(a.payment_id, a.allocation_mode, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (next_payment.id, "prepaid_reservation", Decimal("15000.00"))
        ]
        assert _stamp(next_payment.id) == (PaymentStatus.PENDING, Decimal("0.00"), Decimal("15000.00"), None, False)
        cash_before = _driver_cash_total(driver)

        resp = _tap_delivered(matrix_client, app, driver, next_order, delivery)

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        _paid_from_balance(next_payment.id, 15000)
        assert [(a.payment_id, a.allocation_mode, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (next_payment.id, "prepaid_credit", Decimal("15000.00"))
        ]
        assert CashCollectionEvent.query.get(event.id).unapplied_amount == Decimal("5000.00")
        assert _driver_cash_events(driver) == NO_CASH_AT_THE_DOOR
        assert _driver_cash_total(driver) == cash_before

    def test_unreserved_late_click_credit_settles_the_next_order_with_no_collector(
        self, app, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices,
    ):
        """The credit is booked while the customer has no open order, so nothing reserves it. P (15 000) reaches
        the door holding no reservation (SETUP ONLY: every real creation path reserves the credit; built directly
        here to reach the shape an un-reserved balance takes at the Delivered). The Delivered settles P from the free
        credit, which has no banknotes behind it: nobody is P's collector, and the driver's cash count does not move."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        payment = _dead_click_order(db, order, 20000)
        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950007", click_paydoc_id="779007"
        ).get_json()["error"] == -4
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950007").one()
        assert (event.unapplied_amount, event.collector_user_id, event.recorded_by_user_id) == (
            Decimal("20000.00"),
            None,
            None,
        )
        driver = trip_driver(db, "Dilshod", telegram_id="910000452")
        next_order, next_payment, delivery = _cash_order_at_the_door(
            db, customer, driver, amount=15000, payment_key="pay_next_order_b4_free"
        )
        cash_before = _driver_cash_total(driver)

        resp = _tap_delivered(matrix_client, app, driver, next_order, delivery)

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        _paid_from_balance(next_payment.id, 15000)
        assert [(a.payment_id, a.allocation_mode, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (next_payment.id, "prepaid_credit", Decimal("15000.00"))
        ]
        assert CashCollectionEvent.query.get(event.id).unapplied_amount == Decimal("5000.00")
        assert _driver_cash_events(driver) == NO_CASH_AT_THE_DOOR
        assert _driver_cash_total(driver) == cash_before

    def test_an_edit_up_settled_from_click_credit_keeps_the_driver_who_took_the_cash(
        self, app, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, admin_claim_headers,
    ):
        """The admin's edit-up of a paid, delivered cash order settles the increase from the customer's free credit
        (here a late Click debit's, which names no collector). Only a paid order reaches that settle, and its
        completed cash payment already names who took the cash (the check constraint), so that collector stays."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        payment = _dead_click_order(db, order, 20000)
        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950008", click_paydoc_id="779008"
        ).get_json()["error"] == -4
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950008").one()

        driver = trip_driver(db, "Dilshod", telegram_id="910000453")
        water = ten_litre(db, trip_category(db), counted=False)
        water.base_price = Decimal("15000.00")
        delivered = order_with_lines(db, customer, [(water, 1)], status=OrderStatus.DELIVERED)
        delivered.is_paid = True
        paid = Payment(
            order_id=delivered.id,
            user_id=customer.id,
            payment_method=PaymentMethod.CASH,
            amount=Decimal("15000.00"),
            amount_collected=Decimal("15000.00"),
            outstanding_amount=Decimal("0.00"),
            currency="UZS",
            status=PaymentStatus.COMPLETED,
            collected_by=driver.id,
            payment_id="pay_paid_cash_b4_edit",
        )
        db.session.add(paid)
        db.session.commit()
        line = delivered.order_items[0]

        resp = matrix_client.post(
            f"/api/v1/admin/orders/{delivered.id}/edit",
            json={
                "items": [{"orderItemId": line.id, "productId": water.id, "quantity": 2}],
                "reason": "customer took 1 extra at the door",
            },
            headers=admin_claim_headers,
        )

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        settled = Payment.query.get(paid.id)
        assert (
            settled.status,
            settled.amount_collected,
            settled.outstanding_amount,
            settled.collected_by,
            settled.settled_from_balance,
        ) == (
            PaymentStatus.COMPLETED,
            Decimal("30000.00"),
            Decimal("0.00"),
            driver.id,
            False,
        )
        assert [(a.payment_id, a.allocation_mode, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (paid.id, "prepaid_credit", Decimal("15000.00"))
        ]
        assert CashCollectionEvent.query.get(event.id).unapplied_amount == Decimal("5000.00")

    def test_door_cash_credit_keeps_its_driver_beside_click_credit(
        self, app, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, admin_claim_headers,
    ):
        """Rule 7, real cash keeps its collector: driver Bobur took 5 000 of the customer's banknotes ahead of time,
        held on her next order P (15 000); the late Click debit holds the other 10 000. P is paid partly by Bobur's
        notes, so Bobur is its collector, not the driver Dilshod who hands P over (cash 0), and not nobody."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        dilshod = trip_driver(db, "Dilshod", telegram_id="910000454")
        bobur = trip_driver(db, "Bobur", telegram_id="910000455")
        next_order, next_payment, delivery = _cash_order_at_the_door(
            db, customer, dilshod, amount=15000, payment_key="pay_next_order_b4_mixed"
        )
        collect_on_trip(matrix_client, admin_claim_headers, customer.id, bobur.id, 5000)
        assert _driver_cash_total(bobur) == Decimal("5000.00")
        payment = _dead_click_order(db, order, 20000)

        assert _post_complete(
            matrix_client, order, payment, click_trans_id="950010", click_paydoc_id="779010"
        ).get_json()["error"] == -4
        db.session.expire_all()
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950010").one()
        assert event.unapplied_amount == Decimal("10000.00")
        dilshod_before = _driver_cash_total(dilshod)

        resp = _tap_delivered(matrix_client, app, dilshod, next_order, delivery)

        assert resp.status_code == 200, resp.get_json()
        db.session.expire_all()
        assert _stamp(next_payment.id) == (
            PaymentStatus.COMPLETED,
            Decimal("15000.00"),
            Decimal("0.00"),
            bobur.id,
            False,
        )
        assert _driver_cash_total(dilshod) == dilshod_before
        # Bobur holds his own 5 000 and nothing of the Click 10 000.
        assert _driver_cash_total(bobur) == Decimal("5000.00")

    def test_a_debt_part_paid_by_door_cash_and_completed_by_a_late_debit_names_the_driver(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices,
    ):
        """Rule 7, mixed money: Dilshod took 10 000 of banknotes for debt A (30 000) at its door; the late Click
        20 000 then completes A. Banknotes are behind part of A, so their holder is A's collector and A is not
        "settled from the balance" — whichever money happened to complete it. His cash count stays his 10 000."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        debt = delivered_debt(db, customer, amount=30000)
        dilshod = trip_driver(db, "Dilshod", telegram_id="910000457")
        _door_cash_on(db, debt, dilshod, 10000)
        assert _stamp(debt.id) == (PaymentStatus.PARTIALLY_PAID, Decimal("10000.00"), Decimal("20000.00"), None, False)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950012", click_paydoc_id="779012")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        event = CashCollectionEvent.query.filter_by(idempotency_key="click-late-debit:950012").one()
        assert [(a.payment_id, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (debt.id, Decimal("20000.00"))
        ]
        assert _stamp(debt.id) == (PaymentStatus.COMPLETED, Decimal("30000.00"), Decimal("0.00"), dilshod.id, False)
        assert _driver_cash_total(dilshod) == Decimal("10000.00")

    def test_the_cash_edit_preview_never_counts_a_pending_click_order(
        self, matrix_client, matrix_app, db, order_with_address, admin_claim_headers,
    ):
        """Rule 2 on the preview side: the customer's older delivered Click order P still waits on its own Click
        payment (PENDING), so no other money may pay it. The admin raises the cash Dilshod took for order A from
        30 000 to 40 000 (`POST /admin/orders/<id>/collected-cash/preview`, then the apply): the preview must
        promise what the apply does — A keeps 30 000, the extra 10 000 is her balance, P is untouched."""
        order = order_with_address
        customer = User.query.get(order.user_id)
        pending = delivered_debt(db, customer, method=PaymentMethod.CLICK, amount=15000)
        debt = delivered_debt(db, customer, amount=30000)
        dilshod = trip_driver(db, "Dilshod", telegram_id="910000458")
        _door_cash_on(db, debt, dilshod, 30000)
        url = f"/api/v1/admin/orders/{debt.order_id}/collected-cash"

        preview = matrix_client.post(f"{url}/preview", json={"new_amount": 40000}, headers=admin_claim_headers)

        assert preview.status_code == 200, preview.get_json()
        data = preview.get_json()["data"]
        assert (data["applied_to_order"], data["customer_credit_delta"]) == (30000, 10000)

        applied = matrix_client.post(
            url, json={"new_amount": 40000, "reason": "Driver collected 40 000"}, headers=admin_claim_headers
        )

        assert applied.status_code == 200, applied.get_json()
        assert applied.get_json()["data"]["summary"]["applied_to_order"] == 30000
        db.session.expire_all()
        assert CashCollectionService().get_customer_prepaid_balance(customer.id) == Decimal("10000.00")
        assert _stamp(pending.id) == (PaymentStatus.PENDING, Decimal("0.00"), Decimal("15000.00"), None, False)
        assert CashCollectionAllocation.query.filter_by(payment_id=pending.id).count() == 0


class TestABusinessAccountExtraStaysOnTheContract:
    """Owner Q1 (2026-12-03), final review I1: a business-account order that grew after it was paid keeps its extra on
    the workplace's contract. No other money pays it: not late Click money, not cash a driver takes from the customer
    (the ring walk), and no collect surface offers it."""

    def test_a_late_debit_leaves_a_grown_business_account_extra_unpaid(
        self, matrix_client, matrix_app, db, order_with_address, no_fiscalization, quiet_notifications,
        late_debit_notices, audit_events,
    ):
        order = order_with_address
        customer = User.query.get(order.user_id)
        grown = delivered_debt(db, customer, method=PaymentMethod.BUSINESS_ACCOUNT, amount=25000, collected=20000)
        payment = _dead_click_order(db, order, 20000)

        resp = _post_complete(matrix_client, order, payment, click_trans_id="950013", click_paydoc_id="779013")

        assert resp.get_json()["error"] == -4
        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert (event.amount, event.unapplied_amount) == (Decimal("20000.00"), Decimal("20000.00"))
        assert _live_allocations(event.id) == []
        assert _stamp(grown.id) == (
            PaymentStatus.PARTIALLY_PAID,
            Decimal("20000.00"),
            Decimal("5000.00"),
            None,
            False,
        )
        assert CashCollectionService().get_customer_prepaid_balance(customer.id) == Decimal("20000.00")
        assert late_debit_notices.published == [((customer.id, order.order_number, "20000.00"), {})]
        [audit] = [e for e in audit_events if e.get("action") == "click_late_debit_credited"]
        assert audit["additional_data"]["debts_paid"] == []
        assert audit["additional_data"]["left_as_prepaid_balance"] == "20000.00"

    def test_cash_a_driver_takes_never_pays_it_and_no_collect_surface_offers_it(
        self, matrix_client, matrix_app, db, order_with_address, admin_claim_headers,
    ):
        """The admin's Record collection modal reads the customer's statement and may target only rows marked
        collectible; the grown business-account row is not. The driver's 5 000 taken on his trip walks the customer's
        debts and passes it by: it stays the customer's balance."""
        customer = User.query.get(order_with_address.user_id)
        grown = delivered_debt(db, customer, method=PaymentMethod.BUSINESS_ACCOUNT, amount=25000, collected=20000)
        driver = trip_driver(db, "Dilshod", telegram_id="910000459")

        statement = matrix_client.get(
            f"/api/v1/admin/staff/cash-reconciliation/customers/{customer.id}/statement", headers=admin_claim_headers
        )

        assert statement.status_code == 200, statement.get_json()
        assert [
            (item["payment_id"], item["is_collectible_target"]) for item in statement.get_json()["data"]["items"]
        ] == [(grown.id, False)]

        collect_on_trip(matrix_client, admin_claim_headers, customer.id, driver.id, 5000)

        db.session.expire_all()
        [event] = CashCollectionEvent.query.filter_by(customer_id=customer.id).all()
        assert (event.amount, event.unapplied_amount, event.collector_user_id) == (
            Decimal("5000.00"),
            Decimal("5000.00"),
            driver.id,
        )
        assert _live_allocations(event.id) == []
        assert _stamp(grown.id) == (
            PaymentStatus.PARTIALLY_PAID,
            Decimal("20000.00"),
            Decimal("5000.00"),
            None,
            False,
        )
        assert CashCollectionService().get_customer_prepaid_balance(customer.id) == Decimal("5000.00")


class TestTheCashThatCompletesAPaymentNamesItsCollector:
    """Final review M1: rule 7 keeps cash's collector exactly as before the rework, i.e. the person whose cash
    completed the payment; only when that money names nobody does the earliest person-naming money stand."""

    def test_a_cash_debt_completed_by_a_second_driver_names_the_second_driver(
        self, matrix_client, matrix_app, db, order_with_address, admin_claim_headers,
    ):
        """Dilshod took 8 000 of debt A (20 000) at its door. Bobur later takes 12 000 from the customer on his trip
        (the admin's Record collection with Bobur as collector), which walks her debts and pays A's rest. A names
        Bobur, whose cash completed it, not Dilshod."""
        customer = User.query.get(order_with_address.user_id)
        debt = delivered_debt(db, customer, amount=20000)
        dilshod = trip_driver(db, "Dilshod", telegram_id="910000460")
        bobur = trip_driver(db, "Bobur", telegram_id="910000461")
        _door_cash_on(db, debt, dilshod, 8000)
        assert _stamp(debt.id) == (PaymentStatus.PARTIALLY_PAID, Decimal("8000.00"), Decimal("12000.00"), None, False)

        collect_on_trip(matrix_client, admin_claim_headers, customer.id, bobur.id, 12000)

        db.session.expire_all()
        event = CashCollectionEvent.query.filter_by(customer_id=customer.id, collector_user_id=bobur.id).one()
        assert [(a.payment_id, a.allocated_amount) for a in _live_allocations(event.id)] == [
            (debt.id, Decimal("12000.00"))
        ]
        assert _stamp(debt.id) == (PaymentStatus.COMPLETED, Decimal("20000.00"), Decimal("0.00"), bobur.id, False)
