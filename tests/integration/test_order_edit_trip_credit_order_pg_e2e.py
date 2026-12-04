"""REAL POSTGRES: an order edit and a Delivered share one order, trip -> credit (lock audit L7; final review I1).

An order edit (`OrderEditService.apply_edit`) takes the Payment rows its cash steps write (`_lock_payment_rows`), then
the trip (`_cascade_bottle`), and only then writes the customer's credit: the hand-back of a grown order's extra and
the refund post (`_cascade_cash`), the extra of an edit up paid from her credit (`_recompute_totals` ->
`settle_payment_from_customer_credit`). A Delivered of the same customer's cash stop on that trip tallies the trip
(`_record_delivery_bottles`), and only then consumes the stop's reservation and applies her prepaid credit. Both are
trip -> credit, so they never cross.
* The edit up guards the order `_cascade_bottle` before `_recompute_totals`.
* The edit down of a grown Click order guards `_cascade_bottle` before `_cascade_cash`: the edit used to hand the
  extra back to her credit before it took the trip, and deadlocked (40P01) with the Delivered.

Run alone: bash scripts/precommit-backend-tests.sh tests/integration/test_order_edit_trip_credit_order_pg_e2e.py -x
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.bottle import DriverBottleSession, DriverBottleSessionUnit
from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, Payment
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import CashCollectionService
from shared.enums import (
    CashCollectionSource,
    DeliveryStatus,
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    UserRole,
    UserType,
)
from tests.integration.test_bottle_lock_order_pg_e2e import (
    LOADED,
    _admin_edits,
    _alone,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _stop,
    _water,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import _double_tap
from tests.integration.test_customer_cancel_races_pg import _user
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import ten_litre, trip_category

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

CREDIT = Decimal("100000.00")


@pytest.mark.parametrize("first", ["edit", "delivered"])
def test_an_edit_up_on_a_trip_and_a_delivered_paid_from_the_same_credit_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza holds 100 000 of prepaid credit, part of it reserved for her cash stop W (1 bottle of 18.9 L, on
    Dilshod's trip T). Her delivered cash order X (2 x 10 L on T) is paid in cash. The office adds a 3rd 10 L to X while
    Dilshod taps Delivered on W with no cash (the reservation covers it).

    The edit books X's extra on the trip, then asks her credit to pay it; the Delivered tallies W on the trip, then
    consumes W's reservation and applies her credit. Same order, so in both orders both finish with every figure
    booked once: X's payment is its new total (its old cash plus the extra paid from her credit), W is paid by its
    reservation once, her credit keeps the rest, and T counts the one added 10 L and W's bottle once each.
    * edit first: held right after the edit's trip lock (`_lock_session`);
    * delivered first: held right after the Delivered's tally (`add_to_session_tallies`)."""
    admin = _user(pg_db, "+998901271009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901271001", delivered=0)
    trip_id = trip.id
    water = _water(pg_db)
    small = ten_litre(pg_db, trip_category(pg_db))
    small_id = small.id
    customer = _customer(pg_db, "+998901271002")
    customer_id = customer.id
    pg_db.session.add(
        DriverBottleSessionUnit(
            session_id=trip_id,
            product_id=small_id,
            loaded=LOADED,
            delivered=2,
            created_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    pg_db.session.commit()
    x_order_id, x_line_id, x_payment_id = _open_cod_debt(
        pg_db, driver, trip, small, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=1)
    )
    x_total = pg_db.session.get(Order, x_order_id).total_amount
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
    w_delivery_id, w_order_id = w_stop.id, w_stop.order_id
    w_total = w_stop.order.total_amount
    pg_db.session.add(
        Payment(
            order_id=w_order_id,
            user_id=customer_id,
            payment_method=PaymentMethod.CASH,
            amount=w_total,
            amount_collected=Decimal("0.00"),
            outstanding_amount=w_total,
            currency="UZS",
            status=PaymentStatus.PENDING,
            payment_id=f"PAY-L7-{w_order_id}",
        )
    )
    pg_db.session.commit()
    # SETUP through the service: her cash pays X (the open debt) in full; her 100 000 of prepaid credit reserves W's
    # total and keeps the rest free.
    service = CashCollectionService()
    service.post_collection(
        customer_id=customer_id, amount=x_total, source="admin_adjustment", recorded_by_user_id=admin.id, notes="X"
    )
    service.post_collection(
        customer_id=customer_id, amount=CREDIT, source="admin_adjustment", recorded_by_user_id=admin.id, notes="Credit"
    )
    pg_db.session.commit()
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.status, x_payment.amount_collected) == (PaymentStatus.COMPLETED, x_total)
    credit = CashCollectionEvent.query.filter_by(customer_id=customer_id, amount=CREDIT).one()
    assert Decimal(str(credit.unapplied_amount)) == CREDIT - w_total
    pg_db.session.rollback()

    taps = {
        "edit": _admin_edits(admin, x_order_id, [(x_line_id, small_id, 3)], "Driver left one more"),
        "delivered": _cash_delivered(driver, w_delivery_id, 0),
    }
    second = "delivered" if first == "edit" else "edit"
    held = {
        "edit": dict(owner=BottleTrackingService, held_method="_lock_session"),
        "delivered": dict(owner=BottleTrackingService, held_method="add_to_session_tallies"),
    }[first]
    answers = dict(
        zip(
            (first, second),
            _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        )
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["edit"], answers["delivered"]
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    assert delivered_body["data"]["status"] == "delivered"
    pg_db.session.expire_all()
    x_order = pg_db.session.get(Order, x_order_id)
    covered = x_order.total_amount - x_total
    assert covered > Decimal("0.00")
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.amount, x_payment.amount_collected, x_payment.outstanding_amount, x_payment.status) == (
        x_order.total_amount,
        x_total + covered,
        Decimal("0.00"),
        PaymentStatus.COMPLETED,
    )
    w_payment = Payment.query.filter_by(order_id=w_order_id).one()
    assert (w_payment.amount_collected, w_payment.outstanding_amount, w_payment.status) == (
        w_total,
        Decimal("0.00"),
        PaymentStatus.COMPLETED,
    )
    pg_db.session.refresh(credit)
    assert Decimal(str(credit.unapplied_amount)) == CREDIT - w_total - covered
    session = pg_db.session.get(DriverBottleSession, trip_id)
    assert session.bottles_delivered == 1
    assert [(line.product_id, line.delivered) for line in session.unit_lines] == [(small_id, 2 + 1)]
    assert pg_db.session.get(Order, w_order_id).status == OrderStatus.DELIVERED


@pytest.mark.parametrize("first", ["edit", "delivered"])
def test_an_edit_down_of_a_grown_click_order_and_a_delivered_paid_from_the_handed_back_credit_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's Click order X (2 x 10 L, paid by Click) was delivered earlier on Dilshod's trip T, and the office then
    added a 3rd 10 L, which her prepaid credit E paid. E still holds free credit. Her cash stop W (1 bottle of 18.9 L)
    is Arrived on T and nothing of it is reserved. The office takes X back to 2 x 10 L while Dilshod taps Delivered on
    W with no cash (her credit pays it).

    The edit hands X's extra back to E (`reverse_allocation_to_payment`, an UPDATE of E) and takes T for the 10 L it
    takes off the trip; the Delivered tallies W on T and then pays W from E. The edit wrote E before it took T, the
    Delivered took T before E: 40P01. The edit now takes T before it writes E, so whichever comes second waits for the
    first, and both finish with every figure booked once: X's payment is back at its Click money, the extra is E's
    again, W is paid from E once, and T counts W's bottle and 2 x 10 L.
    * edit first: held right after its hand-back (`reverse_allocation_to_payment`);
    * delivered first: held right after its tally (`add_to_session_tallies`)."""
    admin = _user(pg_db, "+998901271109", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901271101", delivered=0)
    trip_id = trip.id
    water = _water(pg_db)
    small = ten_litre(pg_db, trip_category(pg_db))
    small_id = small.id
    customer = _customer(pg_db, "+998901271102")
    customer_id = customer.id
    pg_db.session.add(
        DriverBottleSessionUnit(
            session_id=trip_id,
            product_id=small_id,
            loaded=LOADED,
            delivered=2,
            created_at=datetime.now(UTC) - timedelta(hours=1),
        )
    )
    pg_db.session.commit()
    delivered_at = datetime.now(UTC) - timedelta(hours=1)
    x_stop = _stop(
        pg_db,
        small,
        customer,
        bottles=2,
        status=DeliveryStatus.DELIVERED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CLICK,
    )
    x_stop.delivered_at = x_stop.actual_delivery_time = delivered_at
    x_order = x_stop.order
    x_order_id, x_line_id = x_order.id, x_order.order_items[0].id
    x_order.status = OrderStatus.DELIVERED
    x_order.created_at = delivered_at - timedelta(hours=1)
    x_order.is_paid = True
    x_order.paid_at = delivered_at
    click_paid = x_order.total_amount
    x_payment = Payment(
        order_id=x_order_id,
        user_id=customer_id,
        payment_method=PaymentMethod.CLICK,
        amount=click_paid,
        amount_collected=click_paid,
        outstanding_amount=Decimal("0.00"),
        currency="UZS",
        status=PaymentStatus.COMPLETED,
        paid_at=delivered_at,
        payment_id=f"PAY-I1-{x_order_id}",
    )
    pg_db.session.add(x_payment)
    pg_db.session.commit()
    x_payment_id = x_payment.id
    # SETUP through the service and the route: her prepaid credit E, then the office's edit that grew X to 3 x 10 L,
    # its extra paid from E.
    CashCollectionService().post_collection(
        customer_id=customer_id,
        amount=CREDIT,
        source=CashCollectionSource.ADMIN_ADJUSTMENT.value,
        recorded_by_user_id=admin.id,
        notes="Credit",
    )
    pg_db.session.commit()
    credit_id = CashCollectionEvent.query.filter_by(customer_id=customer_id, amount=CREDIT).one().id
    grown_status, grown_body = _alone(pg_app, _admin_edits(admin, x_order_id, [(x_line_id, small_id, 3)], "One more"))
    assert grown_status == 200, grown_body
    pg_db.session.expire_all()
    extra = pg_db.session.get(Order, x_order_id).total_amount - click_paid
    assert extra > Decimal("0.00")
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.amount_collected, x_payment.outstanding_amount) == (click_paid + extra, Decimal("0.00"))
    assert Decimal(str(pg_db.session.get(CashCollectionEvent, credit_id).unapplied_amount)) == CREDIT - extra
    # W comes after: nothing of it is reserved, and E's free credit is next to it.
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
    w_delivery_id, w_order_id = w_stop.id, w_stop.order_id
    w_total = w_stop.order.total_amount
    pg_db.session.add(
        Payment(
            order_id=w_order_id,
            user_id=customer_id,
            payment_method=PaymentMethod.CASH,
            amount=w_total,
            amount_collected=Decimal("0.00"),
            outstanding_amount=w_total,
            currency="UZS",
            status=PaymentStatus.PENDING,
            payment_id=f"PAY-I1-{w_order_id}",
        )
    )
    pg_db.session.commit()
    assert CREDIT - extra > w_total
    pg_db.session.rollback()

    taps = {
        "edit": _admin_edits(admin, x_order_id, [(x_line_id, small_id, 2)], "Customer gave one back"),
        "delivered": _cash_delivered(driver, w_delivery_id, 0),
    }
    second = "delivered" if first == "edit" else "edit"
    held = {
        "edit": dict(owner=CashCollectionService, held_method="reverse_allocation_to_payment"),
        "delivered": dict(owner=BottleTrackingService, held_method="add_to_session_tallies"),
    }[first]
    answers = dict(
        zip(
            (first, second),
            _double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        )
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["edit"], answers["delivered"]
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    assert delivered_body["data"]["status"] == "delivered"
    assert edit_body["data"]["cascade_summary"]["cash"]["balance_returned"] == float(extra)
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, x_order_id).total_amount == click_paid
    x_payment = pg_db.session.get(Payment, x_payment_id)
    assert (x_payment.amount, x_payment.amount_collected, x_payment.outstanding_amount, x_payment.status) == (
        click_paid,
        click_paid,
        Decimal("0.00"),
        PaymentStatus.COMPLETED,
    )
    assert CashCollectionService.money_allocations_on_payment(x_payment_id) == []
    w_payment = Payment.query.filter_by(order_id=w_order_id).one()
    assert (w_payment.amount_collected, w_payment.outstanding_amount, w_payment.status) == (
        w_total,
        Decimal("0.00"),
        PaymentStatus.COMPLETED,
    )
    [w_paid] = CashCollectionService.money_allocations_on_payment(w_payment.id)
    assert (w_paid.cash_collection_event_id, Decimal(str(w_paid.allocated_amount))) == (credit_id, w_total)
    assert Decimal(str(pg_db.session.get(CashCollectionEvent, credit_id).unapplied_amount)) == CREDIT - w_total
    session = pg_db.session.get(DriverBottleSession, trip_id)
    assert session.bottles_delivered == 1
    assert [(line.product_id, line.delivered) for line in session.unit_lines] == [(small_id, 2)]
    assert pg_db.session.get(Order, w_order_id).status == OrderStatus.DELIVERED
