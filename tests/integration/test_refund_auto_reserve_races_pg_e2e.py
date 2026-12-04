"""REAL POSTGRES: an edit's refund that reserves against a pending order, and that order's Delivered (lock audit;
final review I1; cleanup sweep L-05).

An office edit down of a paid order posts what the order no longer needs as customer credit (`_cascade_cash` ->
`post_collection`, ADMIN_ADJUSTMENT). The post then reserves the free credit against the customer's pending cash
orders (`auto_reserve_against_pending_payments`), and a reservation that covers a payment settles it there and then,
writing the payment AND its order (`is_paid`, `paid_at`). So that sweep locks both rows in one statement,
`FOR NO KEY UPDATE OF payments, orders SKIP LOCKED`: a pending order whose rows another transaction holds is skipped,
never waited for, and a covered order's row is already held when the settlement writes it.

The pending order's Delivered takes the Delivery row, then the Order row (`lock_for_delivered`), the product rows, the
trip, and only then the Payment. Locking only the payment, the sweep held B's payment and then waited for B's order
row while the Delivered held that row and waited for a row the edit held (the trip): 40P01.

The interleaving is forced with `double_tap` (pg_race_harness.py). Each request runs the route the app calls on its
own thread, app context, session and connection. The database's deadlock counter must not move (`no_new_deadlocks`).

Run alone: bash scripts/precommit-backend-tests.sh tests/integration/test_refund_auto_reserve_races_pg_e2e.py -x
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.bottle import DriverBottleSessionUnit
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
from tests.integration.pg_race_harness import double_tap, make_user
from tests.integration.test_bottle_lock_order_pg_e2e import (
    LOADED,
    _admin_edits,
    _cash_delivered,
    _customer,
    _drivers_trip,
    _stop,
    _water,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import ten_litre, trip_category

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


@pytest.mark.parametrize("first", ["edit", "delivered"])
def test_an_edit_refund_that_reserves_against_a_pending_order_and_that_order_s_delivered_serialize(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's Click order A (3 x 10 L, 45 000 paid by Click) was delivered earlier on Dilshod's trip T. Her cash
    order B (1 bottle of 18.9 L, 15 000, nothing paid) is Arrived on T. The office takes A down to 1 x 10 L while
    Dilshod taps Delivered on B with no cash: A no longer needs 30 000 of its Click money, which becomes her credit E.

    * edit first: held right after E's post reserved E against B (`reserve_customer_prepaid_credit_for_payment`: B's
      payment and order rows locked, the reservation written, the settlement not yet). The Delivered waits for B's
      order row; behind the edit it finds B settled from E and collects nothing.
    * delivered first: held right after its trip tally (`add_to_session_tallies`: B's delivery, order, water row and
      T locked). The edit waits for T; behind the Delivered it finds B delivered and owing 15 000, and E pays it.

    Either way both answer 200 and B is paid exactly once: 15 000 from E, nothing at the door. E keeps 15 000."""
    admin = make_user(pg_db, "+998901291009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver, trip = _drivers_trip(pg_db, "+998901291001", delivered=0)
    water = _water(pg_db)
    small = ten_litre(pg_db, trip_category(pg_db))
    small_id = small.id
    customer = _customer(pg_db, "+998901291002")
    customer_id = customer.id
    delivered_at = datetime.now(UTC) - timedelta(hours=1)
    pg_db.session.add(
        DriverBottleSessionUnit(
            session_id=trip.id,
            product_id=small_id,
            loaded=LOADED,
            delivered=3,
            created_at=delivered_at - timedelta(minutes=30),
        )
    )
    pg_db.session.commit()
    a_stop = _stop(
        pg_db,
        small,
        customer,
        bottles=3,
        status=DeliveryStatus.DELIVERED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CLICK,
    )
    a_stop.delivered_at = a_stop.actual_delivery_time = delivered_at
    a_order = a_stop.order
    a_order_id, a_line_id = a_order.id, a_order.order_items[0].id
    a_order.status = OrderStatus.DELIVERED
    a_order.created_at = delivered_at - timedelta(hours=1)
    a_order.is_paid = True
    a_order.paid_at = delivered_at
    a_payment = Payment(
        order_id=a_order_id,
        user_id=customer_id,
        payment_method=PaymentMethod.CLICK,
        amount=Decimal("45000.00"),
        amount_collected=Decimal("45000.00"),
        outstanding_amount=Decimal("0.00"),
        currency="UZS",
        status=PaymentStatus.COMPLETED,
        paid_at=delivered_at,
        payment_id=f"PAY-L05-{a_order_id}",
    )
    pg_db.session.add(a_payment)
    pg_db.session.commit()
    a_payment_id = a_payment.id
    b_stop = _stop(
        pg_db,
        water,
        customer,
        bottles=1,
        status=DeliveryStatus.ARRIVED,
        driver=driver,
        trip=trip,
        payment_method=PaymentMethod.CASH,
    )
    b_delivery_id, b_order_id = b_stop.id, b_stop.order_id
    b_payment = Payment(
        order_id=b_order_id,
        user_id=customer_id,
        payment_method=PaymentMethod.CASH,
        amount=Decimal("15000.00"),
        amount_collected=Decimal("0.00"),
        outstanding_amount=Decimal("15000.00"),
        currency="UZS",
        status=PaymentStatus.PENDING,
        payment_id=f"PAY-L05-{b_order_id}",
    )
    pg_db.session.add(b_payment)
    pg_db.session.commit()
    b_payment_id = b_payment.id
    assert (a_order.total_amount, b_stop.order.total_amount) == (Decimal("45000.00"), Decimal("15000.00"))
    assert CashCollectionEvent.query.filter_by(customer_id=customer_id).all() == []
    pg_db.session.rollback()

    taps = {
        "edit": _admin_edits(admin, a_order_id, [(a_line_id, small_id, 1)], "Customer gave two back"),
        "delivered": _cash_delivered(driver, b_delivery_id, 0),
    }
    second = "delivered" if first == "edit" else "edit"
    held = {
        "edit": dict(owner=CashCollectionService, held_method="reserve_customer_prepaid_credit_for_payment"),
        "delivered": dict(owner=BottleTrackingService, held_method="add_to_session_tallies"),
    }[first]
    answers = dict(
        zip(
            (first, second),
            double_tap(pg_app, pg_db, monkeypatch, first_tap=taps[first], second_tap=taps[second], **held),
        )
    )

    (edit_status, edit_body), (delivered_status, delivered_body) = answers["edit"], answers["delivered"]
    assert edit_status == 200, edit_body
    assert delivered_status == 200, delivered_body
    assert delivered_body["data"]["status"] == "delivered"
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, a_order_id).total_amount == Decimal("15000.00")
    # Her two collections, whichever committed first: E, and the door's, which took nothing.
    events = {
        event.source: event for event in CashCollectionEvent.query.filter_by(customer_id=customer_id).all()
    }
    assert {
        source: (event.order_id, Decimal(str(event.amount)), Decimal(str(event.unapplied_amount)))
        for source, event in events.items()
    } == {
        CashCollectionSource.ADMIN_ADJUSTMENT: (a_order_id, Decimal("30000.00"), Decimal("15000.00")),
        CashCollectionSource.DELIVERY_COMPLETION: (b_order_id, Decimal("0.00"), Decimal("0.00")),
    }
    refund = events[CashCollectionSource.ADMIN_ADJUSTMENT]
    b_payment = pg_db.session.get(Payment, b_payment_id)
    assert (b_payment.amount, b_payment.amount_collected, b_payment.outstanding_amount, b_payment.status) == (
        Decimal("15000.00"),
        Decimal("15000.00"),
        Decimal("0.00"),
        PaymentStatus.COMPLETED,
    )
    assert [
        (row.cash_collection_event_id, Decimal(str(row.allocated_amount)))
        for row in CashCollectionService.money_allocations_on_payment(b_payment_id)
    ] == [(refund.id, Decimal("15000.00"))]
    b_order = pg_db.session.get(Order, b_order_id)
    assert (b_order.status, b_order.is_paid) == (OrderStatus.DELIVERED, True)
    assert pg_db.session.get(Payment, a_payment_id).amount_collected == Decimal("45000.00")
