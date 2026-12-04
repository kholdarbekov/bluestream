"""REAL POSTGRES: an order's death (cancel, Returned) takes the Delivery and then the Orders at its entry (lock audit
L1, L2; spec docs/superpowers/specs/2026-12-03-lock-hardening-design.md §2.1-§2.2).

An order dies through `OrderService.update_order_status` (the Orders page's Cancelled or Returned, bulk cancel, the
Payme cancel, the customer's cancel, the store's decline, the payment-deadline sweep) or through the Deliveries page's
Returned (`AdminDeliveryService._apply_status_update`). Each now takes, before its first write, the order's Delivery
row and then, in ONE ascending statement, its own Order row and the Order rows the dead-order credit may write (the
customer's BACKFILL batch, `CashCollectionService.dead_order_credit_order_ids`):
`OrderService.lock_for_dead_transition`.
Before, each took the Order first and the Delivery and the batch later, and deadlocked (40P01) with:

* the driver's Picked up tap on the same stop, which holds the Delivery and then writes the Order;
* a Delivered of the same customer, which holds her debts' Order rows and then writes the driver's DeliveryPerson
  row, which the Deliveries page's Returned had already written;
* a Click COMPLETE of the dead order, which holds her debts' Order rows (the lower ids) and then waits for the order.

A cancel also writes the driver's DeliveryPerson row (its delivery cascade) before it frees a cash order's reserved
credit (its settlement), the order a Delivered by the same driver writes them in; the other way round the two
deadlocked over the customer's credit event (final review I2).

The deadline sweep of an unpaid order holds its Delivery, Payment and Order and takes no batch: nothing is credited.

The interleaving is forced the way test_bottle_transfer_races_pg_e2e.py forces its own (`_double_tap`): the first
request is held right after a named step, the second must be seen waiting on a lock the first holds, and the
database's deadlock counter must not move (`no_new_deadlocks`). Each request runs the route the app calls, on its own
thread, app context, session and connection. Celery publishing is faked (`enqueued`), and on the Click path the
fiscal-receipt queue and the notification sender, as test_van_stock_races_pg_e2e.py fakes them.
"""

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import current_app

from business_app.models.bottle import DriverBottleSession
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.payment import CashCollectionAllocation, CashCollectionEvent, Payment
from business_app.services import order_service as order_service_module
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import ORDER_CANCEL_CREDIT_FLOW, CashCollectionService
from business_app.services.order_service import OrderService
from business_app.services.staff_service import StaffService
from business_app.tasks.order_tasks import cancel_abandoned_orders
from shared.business_config import CLICK_PAYMENT_WINDOW_HOURS
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus, UserRole, UserType
from tests.integration.eta_plan_builders import store_route
from tests.integration.test_bottle_lock_order_pg_e2e import (
    ADMIN_ORDER_STATUS,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _stop,
    _taps,
    _water,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import _admin_bearer, _double_tap
from tests.integration.test_customer_cancel_races_pg import _user
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import order_with_lines

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

ADMIN_DELIVERY = "/api/v1/admin/deliveries/{}"
CLICK_WEBHOOK = "/api/v1/payments/webhook/click"
CLICK_PAID = Decimal("40000.00")


# --------------------------------------------------------------------------- #
# The world and the apps' calls (ids only cross into the request threads)
# --------------------------------------------------------------------------- #


def _redis():
    """`pg_app` is built without the suite's REDIS_URL; a cancel releases stock reservations in Redis and the Click
    webhook keeps its replay guard there (the precedent of test_sales_agent_order_hold_pg.py)."""
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]


def _click_rail(pg_app, monkeypatch):
    """The Click webhook's secrets, and the two outside calls its COMPLETE path makes, faked as
    test_van_stock_races_pg_e2e.py fakes them."""
    from business_app.services.notification_service import NotificationService
    from business_app.services.payment_service import PaymentService
    from tests.integration.fake_gateways import apply_test_provider_secrets

    apply_test_provider_secrets(pg_app)
    monkeypatch.setattr(PaymentService, "queue_click_fiscalization", lambda self, payment_id: None)
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)


def _paid_by_click(pg_db, order, winner_trans_id):
    """SETUP ONLY: `order` paid in full on Click (CLICK_PAID), the winning transaction `winner_trans_id`: its payment
    row (the one it has, or a new one) as a Click COMPLETE leaves it. Returns the payment."""
    paid_at = datetime.now(UTC) - timedelta(hours=2)
    order.total_amount = order.subtotal = CLICK_PAID
    order.payment_method = PaymentMethod.CLICK
    order.is_paid = True
    order.paid_at = paid_at
    payment = Payment.query.filter_by(order_id=order.id).one_or_none() or Payment(
        order_id=order.id, user_id=order.user_id, currency="UZS", payment_id=f"PAY-DEATH-{order.id}"
    )
    payment.payment_method = PaymentMethod.CLICK
    payment.amount = payment.amount_collected = CLICK_PAID
    payment.outstanding_amount = Decimal("0.00")
    payment.status = PaymentStatus.COMPLETED
    payment.paid_at = paid_at
    payment.provider_transaction_id = winner_trans_id
    payment.provider_data = {"click": {"click_trans_id": winner_trans_id, "click_paydoc_id": f"7{winner_trans_id}"}}
    pg_db.session.add(payment)
    pg_db.session.commit()
    return payment


def _click_complete(order_number, payment_id, amount, click_trans_id):
    """Click's COMPLETE callback (`POST /payments/webhook/click`, action 1) for a genuine debit."""
    from tests.integration.fake_gateways import TEST_CLICK_SHOP_SECRET_KEY, make_click_webhook_form

    form = make_click_webhook_form(
        action="1",
        click_trans_id=click_trans_id,
        merchant_trans_id=order_number,
        amount=str(int(amount)),
        secret_key=TEST_CLICK_SHOP_SECRET_KEY,
        merchant_prepare_id=str(payment_id),
        click_paydoc_id=f"9{click_trans_id}",
    )
    return lambda client: client.post(CLICK_WEBHOOK, data=form, content_type="application/x-www-form-urlencoded")


def _orders_page_cancels(admin, order_id, reason):
    """What Orders.js sends when the office picks Cancelled for the order, with the reason it asks for."""
    headers = _admin_bearer(admin)
    body = {"status": "cancelled", "reason": reason}
    return lambda client: client.put(ADMIN_ORDER_STATUS.format(order_id), json=body, headers=headers)


def _deliveries_page_returns(admin, delivery_id, reason):
    """What Delivery.js `handleUpdateSubmit` sends for a move to Returned: the status, the row's notes, the reason."""
    headers = _admin_bearer(admin)
    body = {"status": "returned", "notes": None, "reason": reason}
    return lambda client: client.put(ADMIN_DELIVERY.format(delivery_id), json=body, headers=headers)


def _in_order(first, answers, names):
    """`{name: (status, body)}` from `_double_tap`'s `(first answer, second answer)`, `names` = `(a, b)`."""
    a, b = names
    second = b if first == a else a
    return {first: answers[0], second: answers[1]}


def _error_code(body):
    """The refusal code, wherever the route's envelope puts it (top level, or under `data`)."""
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def _cancel_credits(customer_id):
    """The customer's live order-cancel credit events (`ORDER_CANCEL_CREDIT_FLOW`)."""
    return [
        event
        for event in CashCollectionEvent.query.filter_by(customer_id=customer_id, voided_at=None)
        if (event.proof_data or {}).get("flow") == ORDER_CANCEL_CREDIT_FLOW
    ]


def _paid_once(payment):
    """The debt is paid in full, and exactly once: what its live allocations put on it is its amount."""
    on_it = sum(
        (Decimal(str(a.allocated_amount)) for a in CashCollectionService.money_allocations_on_payment(payment.id)),
        Decimal("0.00"),
    )
    assert (payment.status, payment.amount_collected, payment.outstanding_amount, on_it) == (
        PaymentStatus.COMPLETED,
        payment.amount,
        Decimal("0.00"),
        payment.amount,
    )


# --------------------------------------------------------------------------- #
# The office cancels a stop while its driver taps Picked up
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["cancel", "tap"])
def test_an_admin_cancel_and_the_drivers_pickup_tap_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod has accepted Aziza's cash order X (2 bottles, CONFIRMED, delivery ASSIGNED). The office cancels X while
    he taps Picked up, the one tap that writes the Order (`DELIVERY_TO_ORDER_STATUS_SYNC`). The tap holds the Delivery
    and then writes the Order; the cancel held the Order (its claim) and then needed the Delivery (its cascade): 40P01.
    The cancel now takes the Delivery first, so whichever comes second waits for the first:

    * cancel first: X and its delivery are cancelled; the tap then reads a cancelled stop and is refused;
    * tap first: X is out for delivery and its stop picked up; the cancel, which judged X CONFIRMED before it waited,
      finds X moved and applies nothing (`ORDER_STATUS_CONFLICT`, answered as every other conflict on this route)."""
    _redis()
    admin = _user(pg_db, "+998901271009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901271001", delivered=0)
    stop = _stop(
        pg_db,
        _water(pg_db),
        _customer(pg_db, "+998901271002"),
        bottles=2,
        status=DeliveryStatus.ASSIGNED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    delivery_id, order_id = stop.id, stop.order_id
    taps = {
        "cancel": _orders_page_cancels(admin, order_id, "Customer called"),
        "tap": _taps(driver, delivery_id, "picked_up"),
    }
    second = "tap" if first == "cancel" else "cancel"
    held = {
        "cancel": dict(owner=OrderService, held_method="_claim_status_transition"),
        "tap": dict(owner=BottleTrackingService, held_method="assert_driver_can_progress_delivery"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("cancel", "tap"),
    )

    (cancel_status, cancel_body), (tap_status, tap_body) = answers["cancel"], answers["tap"]
    pg_db.session.expire_all()
    order, delivery = pg_db.session.get(Order, order_id), pg_db.session.get(Delivery, delivery_id)
    if first == "cancel":
        assert cancel_status == 200, cancel_body
        assert (tap_status, _error_code(tap_body)) == (400, "STAFF_INVALID_STATUS_TRANSITION"), tap_body
        assert (order.status, delivery.status) == (OrderStatus.CANCELLED, DeliveryStatus.CANCELLED)
    else:
        assert tap_status == 200, tap_body
        # The route answers a ConflictError it has no code for with a bare 400 (admin.py `update_order_status`).
        assert (cancel_status, _error_code(cancel_body)) == (400, None), cancel_body
        assert (order.status, delivery.status) == (OrderStatus.OUT_FOR_DELIVERY, DeliveryStatus.PICKED_UP)
        # The cancel applied nothing: no CANCELLED history row, only the pickup's own.
        history = OrderStatusHistory.query.filter_by(order_id=order_id).order_by(OrderStatusHistory.id)
        moves = [row.new_status for row in history]
        assert moves == [OrderStatus.OUT_FOR_DELIVERY]


# --------------------------------------------------------------------------- #
# The Deliveries page returns a paid stop while the same driver delivers the same customer
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["returned", "delivered"])
def test_a_deliveries_page_return_and_a_delivered_of_the_same_customer_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes Dilshod's trip a delivered cash order Y (2 bottles, 30 000). Her Click-paid order X (40 000) is on
    his trip too, and he is at her door with her cash order Z (3 bottles, 45 000). The office marks X Returned on the
    Deliveries page ("Customer refused at the door") while Dilshod taps Delivered on Z with the 45 000 she hands him.

    The Returned wrote Dilshod's DeliveryPerson row and X's Order row, and only then, crediting X's 40 000, took Y's
    Order row; the Delivered held Y's and Z's Order rows and then wrote Dilshod's row: 40P01. The Returned now takes X's
    Delivery, then X's and Y's Order rows in one statement, before its first write. Both finish, and every sum is booked
    once: X is returned and its 40 000 is one credit event; Y is paid in full exactly once; Z is paid in full; Dilshod's
    Delivered is counted once.
    * returned first: the credit pays Y (30 000) and its other 10 000 goes onto Z at the door; Dilshod's 45 000 pays
      Z's last 35 000 and 10 000 of it stays her credit;
    * delivered first: Dilshod's 45 000 pays Y (oldest first) and 15 000 of Z; the credit then pays Z's 30 000 and
      keeps 10 000."""
    _redis()
    admin = _user(pg_db, "+998901272009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901272001", delivered=2)
    driver_id = driver.id
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901272002")
    customer_id = customer.id
    y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    x_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=2,
        status=DeliveryStatus.PICKED_UP,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CLICK,
    )
    x_delivery_id, x_order_id = x_stop.id, x_stop.order_id
    x_payment_id = _paid_by_click(pg_db, x_stop.order, "953001").id
    z_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=3,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    z_delivery_id, z_order_id = z_stop.id, z_stop.order_id
    z_total = z_stop.order.total_amount
    pg_db.session.add(
        Payment(
            order_id=z_order_id,
            user_id=customer_id,
            payment_method=PaymentMethod.CASH,
            amount=z_total,
            amount_collected=Decimal("0.00"),
            outstanding_amount=z_total,
            currency="UZS",
            status=PaymentStatus.PENDING,
            payment_id=f"PAY-DEATH-{z_order_id}",
        )
    )
    pg_db.session.commit()
    assert y_order_id < x_order_id < z_order_id
    assert z_total == Decimal("45000.00")
    # Dilshod's route today runs X then Z: the Returned and the Delivered each take their stop off it.
    route_id = store_route(pg_db, driver, [x_delivery_id, z_delivery_id], datetime.now(UTC)).id
    deliveries_before = DeliveryPerson.query.filter_by(user_id=driver_id).one().total_deliveries or 0
    taps = {
        "returned": _deliveries_page_returns(admin, x_delivery_id, "Customer refused at the door"),
        "delivered": _cash_delivered(driver, z_delivery_id, int(z_total)),
    }
    second = "delivered" if first == "returned" else "returned"
    held = {
        # Its flush has written Dilshod's counters and X's Order row; the credit batch is not taken yet (before L2).
        "returned": dict(owner=OrderService, held_method="_sync_payment_status_for_terminal_order_state"),
        # The Delivered's entry: Z's Delivery, then Y's and Z's Order rows, then the product rows.
        "delivered": dict(owner=OrderService, held_method="lock_for_delivered"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("returned", "delivered"),
    )

    (returned_status, returned_body), (delivered_status, delivered_body) = answers["returned"], answers["delivered"]
    assert returned_status == 200, returned_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.RETURNED
    assert pg_db.session.get(Delivery, x_delivery_id).status == DeliveryStatus.RETURNED
    assert pg_db.session.get(Order, z_order_id).status == OrderStatus.DELIVERED
    [credit] = _cancel_credits(customer_id)
    assert (credit.amount, credit.proof_data["payment_id"]) == (CLICK_PAID, x_payment_id)
    [door_cash] = CashCollectionEvent.query.filter_by(customer_id=customer_id, collector_user_id=driver_id).all()
    assert door_cash.amount == z_total
    y_payment = pg_db.session.get(Payment, y_payment_id)
    z_payment = Payment.query.filter_by(order_id=z_order_id).one()
    _paid_once(y_payment)
    _paid_once(z_payment)
    names = {credit.id: "credit", door_cash.id: "cash"}
    paid = [
        (names[a.cash_collection_event_id], a.payment_id, a.allocated_amount, a.allocation_mode)
        for a in CashCollectionAllocation.query.filter_by(reversed_at=None).order_by(CashCollectionAllocation.id)
    ]
    z_payment_id = z_payment.id
    if first == "returned":
        assert paid == [
            ("credit", y_payment_id, Decimal("30000.00"), "auto"),
            ("credit", z_payment_id, Decimal("10000.00"), "prepaid_credit"),
            ("cash", z_payment_id, Decimal("35000.00"), "auto"),
        ]
        assert (credit.unapplied_amount, door_cash.unapplied_amount) == (Decimal("0.00"), Decimal("10000.00"))
        assert (y_payment.collected_by, z_payment.collected_by) == (None, driver_id)
    else:
        assert paid == [
            ("cash", y_payment_id, Decimal("30000.00"), "auto"),
            ("cash", z_payment_id, Decimal("15000.00"), "auto"),
            ("credit", z_payment_id, Decimal("30000.00"), "auto"),
        ]
        assert (credit.unapplied_amount, door_cash.unapplied_amount) == (Decimal("10000.00"), Decimal("0.00"))
        assert (y_payment.collected_by, z_payment.collected_by) == (driver_id, driver_id)
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.status, x_payment.amount_collected) == (PaymentStatus.COMPLETED, CLICK_PAID)
    assert DeliveryPerson.query.filter_by(user_id=driver_id).one().total_deliveries == deliveries_before + 1
    assert pg_db.session.get(DeliveryRoute, route_id).optimized_order == []


# --------------------------------------------------------------------------- #
# The office cancels a reserved cash stop while the same driver delivers the same customer from her credit
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("cache", ["live", "stale"])
@pytest.mark.parametrize("first", ["cancel", "delivered"])
def test_an_admin_cancel_of_a_reserved_cash_stop_and_a_delivered_paid_from_the_same_credit_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first, cache  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza holds 100 000 of prepaid credit E, 30 000 of it reserved for her cash order X (2 bottles, CONFIRMED,
    accepted by Dilshod). Her cash stop W (1 bottle, 15 000) came after: nothing of it is reserved, and Dilshod is at
    her door with it. The office cancels X ("Customer called") while Dilshod taps Delivered on W with no cash (her
    credit pays it). Both are on his route today.

    The cancel freed X's reservation (an UPDATE of E) and only then wrote Dilshod's DeliveryPerson row (its delivery
    cascade); the Delivered wrote his row first and paid W from E last: 40P01. The cancel now runs its delivery
    cascade before it settles the money, as the Deliveries page's Returned does, so whichever comes second waits for
    the first on his row, and both finish with every figure booked once: X and its stop are cancelled and its 30 000
    is E's again, W is paid from E once (E keeps 85 000), his Delivered is counted once and both stops leave his
    route.
    * cancel first: held right after it freed X's reservation (`release_reserved_prepayment_for_order`);
    * delivered first: held right after its tally (`add_to_session_tallies`).

    cache stale: Dilshod's cached active count (`current_active_deliveries`, a best-effort cache) already reads 1,
    the count the cancel computes, so writing it changes nothing and emits no UPDATE. The cancel then took no lock on
    his row, dropped X from his route (an UPDATE of the route row) and waited for E, while the Delivered, held right
    after paying W from E (`apply_customer_prepaid_credit_to_payment`), drops W from the same route at its commit:
    40P01. The cancel now locks his row whatever the count, so it queues there in every case."""
    _redis()
    admin = _user(pg_db, "+998901275009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901275001", delivered=0)
    driver_id, trip_id = driver.id, trip.id
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901275002")
    customer_id = customer.id
    credit = Decimal("100000.00")

    def cash_payment(order_id, total):
        pg_db.session.add(
            Payment(
                order_id=order_id,
                user_id=customer_id,
                payment_method=PaymentMethod.CASH,
                amount=total,
                amount_collected=Decimal("0.00"),
                outstanding_amount=total,
                currency="UZS",
                status=PaymentStatus.PENDING,
                payment_id=f"PAY-DEATH-{order_id}",
            )
        )
        pg_db.session.commit()

    x_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=2,
        status=DeliveryStatus.ASSIGNED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    x_delivery_id, x_order_id, x_total = x_stop.id, x_stop.order_id, x_stop.order.total_amount
    cash_payment(x_order_id, x_total)
    # SETUP through the service: her credit E reserves X's total and keeps the rest free.
    CashCollectionService().post_collection(
        customer_id=customer_id, amount=credit, source="admin_adjustment", recorded_by_user_id=admin.id, notes="E"
    )
    pg_db.session.commit()
    credit_id = CashCollectionEvent.query.filter_by(customer_id=customer_id, amount=credit).one().id
    assert Decimal(str(pg_db.session.get(CashCollectionEvent, credit_id).unapplied_amount)) == credit - x_total
    w_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=1,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    w_delivery_id, w_order_id, w_total = w_stop.id, w_stop.order_id, w_stop.order.total_amount
    cash_payment(w_order_id, w_total)
    assert (x_total, w_total) == (Decimal("30000.00"), Decimal("15000.00"))
    route_id = store_route(pg_db, driver, [x_delivery_id, w_delivery_id], datetime.now(UTC)).id
    person = DeliveryPerson.query.filter_by(user_id=driver_id).one()
    deliveries_before = person.total_deliveries or 0
    if cache == "stale":
        person.current_active_deliveries = 1
        pg_db.session.commit()
    pg_db.session.rollback()

    taps = {
        "cancel": _orders_page_cancels(admin, x_order_id, "Customer called"),
        "delivered": _cash_delivered(driver, w_delivery_id, 0),
    }
    second = "delivered" if first == "cancel" else "cancel"
    held = {
        "cancel": dict(owner=CashCollectionService, held_method="release_reserved_prepayment_for_order"),
        "delivered": (
            dict(owner=BottleTrackingService, held_method="add_to_session_tallies")
            if cache == "live"
            else dict(owner=CashCollectionService, held_method="apply_customer_prepaid_credit_to_payment")
        ),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("cancel", "delivered"),
    )

    (cancel_status, cancel_body), (delivered_status, delivered_body) = answers["cancel"], answers["delivered"]
    assert cancel_status == 200, cancel_body
    assert delivered_status == 200, delivered_body
    pg_db.session.expire_all()
    assert (pg_db.session.get(Order, x_order_id).status, pg_db.session.get(Delivery, x_delivery_id).status) == (
        OrderStatus.CANCELLED,
        DeliveryStatus.CANCELLED,
    )
    x_payment = Payment.query.filter_by(order_id=x_order_id).one()
    assert (x_payment.status, x_payment.amount_collected, x_payment.outstanding_amount) == (
        PaymentStatus.CANCELLED,
        Decimal("0.00"),
        Decimal("0.00"),
    )
    assert pg_db.session.get(Order, w_order_id).status == OrderStatus.DELIVERED
    w_payment = Payment.query.filter_by(order_id=w_order_id).one()
    _paid_once(w_payment)
    [w_paid] = CashCollectionService.money_allocations_on_payment(w_payment.id)
    assert w_paid.cash_collection_event_id == credit_id
    live = CashCollectionAllocation.query.filter_by(cash_collection_event_id=credit_id, reversed_at=None).all()
    assert [(a.payment_id, a.allocated_amount) for a in live] == [(w_payment.id, w_total)]
    assert Decimal(str(pg_db.session.get(CashCollectionEvent, credit_id).unapplied_amount)) == credit - w_total
    # E, and the Delivered's door collection of the 0 Dilshod typed.
    events = CashCollectionEvent.query.filter_by(customer_id=customer_id).order_by(CashCollectionEvent.id).all()
    assert [(e.id, e.amount, e.collector_user_id, e.delivery_id) for e in events] == [
        (credit_id, credit, None, None),
        (events[-1].id, Decimal("0.00"), driver_id, w_delivery_id),
    ]
    assert pg_db.session.get(DriverBottleSession, trip_id).bottles_delivered == 1
    assert DeliveryPerson.query.filter_by(user_id=driver_id).one().total_deliveries == deliveries_before + 1
    # His live workload (`current_active_deliveries` is a best-effort cache each side recomputes from its own read).
    assert StaffService.get_active_delivery_counts([driver_id]).get(driver_id, 0) == 0
    assert pg_db.session.get(DeliveryRoute, route_id).optimized_order == []


# --------------------------------------------------------------------------- #
# The office cancels a Click-paid order while a duplicate Click charge for it lands
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["cancel", "complete"])
def test_an_admin_cancel_of_a_paid_click_order_and_its_late_complete_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes a delivered cash order Y (30 000, the lower id) and has paid her order X (40 000) on Click. The office
    cancels X while Click sends a second, genuine COMPLETE for X (a second checkout tab: a new Click transaction).

    The COMPLETE takes her debts' Order rows with X's in one statement (Y, then X); the cancel held X (its claim) and
    then, crediting X's 40 000 onto Y, needed Y: 40P01. The cancel now takes X and Y in one statement at its entry.
    In both orders: the cancel succeeds, its 40 000 is one credit event that pays Y in full once; X's payment stays
    paid; the duplicate charge is answered "Already paid" (-4), as Click's protocol asks, and its reversal is queued."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    admin = _user(pg_db, "+998901273009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901273001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901273002")
    customer_id = customer.id
    y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    x_order = order_with_lines(pg_db, customer, [(water, 2)], payment_method=PaymentMethod.CLICK)
    x_order_id, x_number = x_order.id, x_order.order_number
    x_payment_id = _paid_by_click(pg_db, x_order, "954001").id
    assert y_order_id < x_order_id
    taps = {
        "cancel": _orders_page_cancels(admin, x_order_id, "Customer changed their mind"),
        "complete": _click_complete(x_number, x_payment_id, CLICK_PAID, "954002"),
    }
    second = "complete" if first == "cancel" else "cancel"
    held = {
        "cancel": dict(owner=OrderService, held_method="_claim_status_transition"),
        "complete": dict(owner=CashCollectionService, held_method="lock_gateway_orders"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        ("cancel", "complete"),
    )

    (cancel_status, cancel_body), (complete_status, complete_body) = answers["cancel"], answers["complete"]
    assert cancel_status == 200, cancel_body
    assert (complete_status, complete_body["error"]) == (200, -4), complete_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.CANCELLED
    [credit] = _cancel_credits(customer_id)
    assert (credit.amount, credit.unapplied_amount) == (CLICK_PAID, Decimal("10000.00"))
    _paid_once(pg_db.session.get(Payment, y_payment_id))
    [x_payment] = Payment.query.filter_by(order_id=x_order_id).all()
    assert (x_payment.id, x_payment.status, x_payment.amount_collected, x_payment.outstanding_amount) == (
        x_payment_id,
        PaymentStatus.COMPLETED,
        CLICK_PAID,
        Decimal("0.00"),
    )
    reversals = [args for name, args, _ in enqueued if name.endswith("reverse_click_payment_task")]
    assert reversals == [(x_payment_id, "9954002", "954002")]


# --------------------------------------------------------------------------- #
# The payment-deadline sweep cancels an unpaid order while its Click payment lands
# --------------------------------------------------------------------------- #


def test_a_deadline_cancel_of_an_unpaid_order_takes_no_credit_batch(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza owes a delivered cash order Y (30 000) and never paid her Click order X, whose payment window closed an
    hour ago. The sweep (`cancel_abandoned_orders`) locks X's Delivery, Payment and Order and asks Pay's rule; Click's
    COMPLETE for X arrives meanwhile and takes Y's and X's Order rows. X holds no money, so the cancel takes no credit
    batch (`dead_order_credit_order_ids` is empty) and never waits for Y: the sweep cancels X, and the COMPLETE, behind
    it, meets a cancelled payment that owes nothing and is refused (-2, the amount no longer matches). Y is
    untouched."""
    _redis()
    _click_rail(pg_app, monkeypatch)
    driver, trip = _drivers_trip(pg_db, "+998901274001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901274002")
    customer_id = customer.id
    _y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    x_order = order_with_lines(
        pg_db, customer, [(water, 2)], status=OrderStatus.PENDING, payment_method=PaymentMethod.CLICK
    )
    x_order.online_payable_since = datetime.now(UTC) - timedelta(hours=CLICK_PAYMENT_WINDOW_HOURS + 1)
    x_payment = Payment(
        order_id=x_order.id,
        user_id=x_order.user_id,
        payment_method=PaymentMethod.CLICK,
        amount=x_order.total_amount,
        currency="UZS",
        status=PaymentStatus.PENDING,
        payment_id=f"PAY-DEATH-{x_order.id}",
    )
    pg_db.session.add(x_payment)
    pg_db.session.commit()
    x_order_id, x_number, x_payment_id, x_total = x_order.id, x_order.order_number, x_payment.id, x_order.total_amount
    assert CashCollectionService().dead_order_credit_order_ids(pg_db.session.get(Order, x_order_id)) == []
    pg_db.session.rollback()

    def sweeps(_client):
        """The beat task's run, answered in the shape `_double_tap`'s threads read."""
        result = cancel_abandoned_orders.run()
        return SimpleNamespace(status_code=200, get_json=lambda: result)

    (sweep_status, sweep_result), (complete_status, complete_body) = _double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=order_service_module,
        held_method="pay_refusal",
        first_tap=sweeps,
        second_tap=_click_complete(x_number, x_payment_id, x_total, "955001"),
    )

    assert (sweep_status, sweep_result) == (200, {"cancelled_count": 1})
    assert (complete_status, complete_body["error"]) == (200, -2), complete_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.CANCELLED
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.status, x_payment.amount_collected) == (PaymentStatus.CANCELLED, Decimal("0.00"))
    y_payment = pg_db.session.get(Payment, y_payment_id)
    assert (y_payment.status, y_payment.amount_collected) == (PaymentStatus.PENDING, Decimal("0.00"))
    assert CashCollectionEvent.query.filter_by(customer_id=customer_id).count() == 0
    assert [args for name, args, _ in enqueued if name.endswith("send_payment_expired_notice_task")] == [(x_order_id,)]


# --------------------------------------------------------------------------- #
# A manager rejects a held agent order the store paid on Click while a duplicate Click charge lands
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["reject", "complete"])
def test_a_reject_of_a_held_click_paid_agent_order_and_its_late_complete_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """A sales agent placed the Bahor store's second order of the day (X), so it waits for a manager (C14). Nothing
    stops it being paid on Click while it waits: the admin's payment-method change moves a business-account order to
    Click with no hold check (`order_payment_method_edit_service.ALLOWED_TRANSITIONS`), and Pay has no approval
    refusal (`payment_projection.pay_refusal`). X is paid (40 000), and Bahor owes a delivered cash order Y (30 000,
    the lower id). The manager rejects X on the order-approvals page while Click sends a second, genuine COMPLETE for
    X.

    The Reject held X (its decision lock) and then, crediting X's 40 000 onto Y, needed Y; the COMPLETE holds Y and X
    in one statement: 40P01. The Reject now takes X's Delivery, then X's and Y's Order rows at its entry
    (`OrderService.lock_for_dead_transition`), like every other death. In both orders: X is cancelled and its hold
    rejected, its 40 000 is one credit event that pays Y once (the rest is reserved for the store's live order of
    the day), X's payment stays paid, and the duplicate charge is answered "Already paid" (-4) with its reversal
    queued."""
    from tests.integration.sales_pay_builders import APPROVALS
    from tests.integration.test_sales_agent_order_hold_pg import (
        HELD,
        _headers,
        _payload,
        _visit_at_order_step,
        _world,
    )
    from business_app.models.sales_visits import AgentOrderApproval, Visit
    from business_app.models.user import User
    from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService
    from business_app.services.sales.visit_service import VisitService

    world = _world(pg_db)
    _click_rail(pg_app, monkeypatch)
    store = pg_db.session.get(User, world.customer_id)
    driver, trip = _drivers_trip(pg_db, "+998901275001", delivered=2)
    _y_order_id, _y_line, y_payment_id = _open_cod_debt(
        pg_db, driver, trip, _water(pg_db), store, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    first_order, _first_state = VisitService.place_order(
        pg_db.session.get(Visit, _visit_at_order_step(world.agent_ids[0], world.outlet_id)),
        _payload(world.product_id),
        world.agent_ids[0],
    )
    held, held_state = VisitService.place_order(
        pg_db.session.get(Visit, _visit_at_order_step(world.agent_ids[1], world.outlet_id)),
        _payload(world.product_id),
        world.agent_ids[1],
    )
    assert held_state == HELD
    first_order_id = first_order.id
    x_order_id, x_number = held.id, held.order_number
    x_payment_id = _paid_by_click(pg_db, held, "956001").id
    assert AgentOrderApprovalService.is_awaiting(x_order_id)
    assert CashCollectionService().dead_order_credit_order_ids(pg_db.session.get(Order, x_order_id)) == [_y_order_id]
    pg_db.session.rollback()
    manager_headers = _headers(pg_app, world.manager_id, "manager")
    taps = {
        # What the order-approvals page sends for Reject, with the reason it asks for.
        "reject": lambda client: client.post(
            f"{APPROVALS}/{x_order_id}/reject", json={"reason": "Not needed today"}, headers=manager_headers
        ),
        "complete": _click_complete(x_number, x_payment_id, CLICK_PAID, "956002"),
    }
    second = "complete" if first == "reject" else "reject"
    held_at = {
        # The decision's entry: X's Delivery and Order rows (and, now, Y's), then the hold row.
        "reject": dict(owner=AgentOrderApprovalService, held_method="_lock"),
        "complete": dict(owner=CashCollectionService, held_method="lock_gateway_orders"),
    }[first]

    answers = _in_order(
        first,
        _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held_at),
        ("reject", "complete"),
    )

    (reject_status, reject_body), (complete_status, complete_body) = answers["reject"], answers["complete"]
    assert reject_status == 200, reject_body
    assert (complete_status, complete_body["error"]) == (200, -4), complete_body
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).status == OrderStatus.CANCELLED
    assert AgentOrderApproval.query.filter_by(order_id=x_order_id).one().status == "rejected"
    [credit] = _cancel_credits(world.customer_id)
    # 30 000 pays Y; the other 10 000 is reserved for the store's live order of the day (applied at booking).
    first_payment_id = Payment.query.filter_by(order_id=first_order_id).one().id
    spent = [
        (a.payment_id, a.allocated_amount, a.allocation_mode)
        for a in CashCollectionAllocation.query.filter_by(cash_collection_event_id=credit.id, reversed_at=None)
        .order_by(CashCollectionAllocation.id)
    ]
    assert (credit.amount, credit.unapplied_amount) == (CLICK_PAID, Decimal("0.00"))
    assert spent == [
        (y_payment_id, Decimal("30000.00"), "auto"),
        (first_payment_id, Decimal("10000.00"), "prepaid_reservation"),
    ]
    _paid_once(pg_db.session.get(Payment, y_payment_id))
    [x_payment] = Payment.query.filter_by(order_id=x_order_id).all()
    assert (x_payment.id, x_payment.status, x_payment.amount_collected) == (
        x_payment_id,
        PaymentStatus.COMPLETED,
        CLICK_PAID,
    )
    reversals = [args for name, args, _ in enqueued if name.endswith("reverse_click_payment_task")]
    assert reversals == [(x_payment_id, "9956002", "956002")]
