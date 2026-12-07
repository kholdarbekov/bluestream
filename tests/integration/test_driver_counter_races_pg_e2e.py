"""REAL POSTGRES: the driver's cached counters on his DeliveryPerson row lose no update, and the lock that keeps them
makes no new cycle (spec docs/superpowers/specs/2026-12-04-owner-decisions-batch-design.md §4.8, O8).

`current_active_deliveries` is a cache of how many active stops the driver holds, written by one writer,
`StaffService.sync_active_delivery_counters`. It counted and then wrote, with no lock on the row: two writers for one
driver each counted without the other's uncommitted stop, and the one that wrote last left its stale count. The
Delivered and Failed branches of `StaffService.update_delivery_status` add one to `total_deliveries` (and Delivered to
`successful_deliveries`) from an unlocked read of the row, so two of them for one driver booked one. Every counter
writer now takes the row first, FOR NO KEY UPDATE, re-read (`StaffService.lock_driver_counter_rows`), and counts or
adds under it.

Two admin assignments to one driver already queued on his row before (`DeliveryAssignmentService.assign_driver` locks
it FOR UPDATE at its step 5, before it counts): those two tests guard that, in both orders. The lost updates were an
assignment against a Deliveries-page Returned of one of his stops, and a Delivered against a Failed.

The lock is taken whatever the count, so it now reaches taps that took none before: "Mark preparing" (whose Order row
must then be held no stronger than THE lock order's FOR NO KEY UPDATE, or an assignment's binding of that order, a
foreign-key check, waits on it: 40P01) and Picked up.

The interleaving is forced (`double_tap`; `must_wait=False` where the second never waited before the fix): the first
request is held right after a named step, the second runs on its own thread, app context, session and connection,
and the database's deadlock counter must not move (`no_new_deadlocks`). Celery publishing is faked (`enqueued`).
"""

import pytest

from business_app.models.bottle import DriverBottleSessionOrder
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.payment import Payment
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.delivery_assignment_service import DeliveryAssignmentService
from business_app.services.staff_service import StaffService
from shared.enums import DeliveryStatus, OrderStatus, PaymentStatus, UserRole, UserType
from tests.integration.driver_counter_builders import (
    admin_assigns,
    admin_reassigns,
    admin_returns,
    cash_delivered,
    cash_stop,
    counters_of,
    marks_preparing,
    set_counters,
    staff_taps,
    use_suite_redis,
)
from tests.integration.pg_race_harness import double_tap, make_user, tables_waited_on
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import nineteen, trip, trip_category, trip_customer, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


class _BeforeTheSync:
    """A named point right before the counter sync: `double_tap` holds a request after a method returns, so the sync
    is wrapped to call this first (`_hold_before_the_sync`)."""

    @staticmethod
    def reached(delivery_person_ids):
        return None


def _hold_before_the_sync(monkeypatch):
    original = StaffService.sync_active_delivery_counters

    def sync(delivery_person_ids):
        _BeforeTheSync.reached(delivery_person_ids)
        return original(delivery_person_ids)

    monkeypatch.setattr(StaffService, "sync_active_delivery_counters", staticmethod(sync))


def _waits_on(seen):
    """`double_tap`'s `on_waiter_seen`: appends the tables the second request is seen waiting on."""
    return lambda db: seen.append(tables_waited_on(db))


def _in_order(first, answers, names):
    """`{name: (status, body)}` from `double_tap`'s `(first answer, second answer)`, `names` = `(a, b)`."""
    a, b = names
    return {first: answers[0], (b if first == a else a): answers[1]}


def _water(pg_db):
    return nineteen(pg_db, trip_category(pg_db))


# --------------------------------------------------------------------------- #
# Two admin assignments to one driver
# --------------------------------------------------------------------------- #


def _two_pool_stops(pg_db):
    """Dilshod's open trip (10 full bottles) and two pool stops of two customers, 2 and 3 bottles. He holds no stop."""
    admin = make_user(pg_db, "+998901273009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7273001")
    trip(pg_db, driver, bottles=10)
    water = _water(pg_db)
    d1 = cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=2, status=DeliveryStatus.PENDING)
    d2 = cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=3, status=DeliveryStatus.PENDING)
    set_counters(pg_db, driver.id, current_active_deliveries=0)
    return admin, driver.id, d1.id, d2.id


def test_two_assignments_held_between_count_and_write_count_both(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """The office assigns D1 and D2 to Dilshod from two tabs. The first is held right after its counter sync counted
    (D1 alone), before it writes. The second queues on Dilshod's row, which the first has held FOR UPDATE since it
    resolved him (`assign_driver` step 5), and counts both once the first commits."""
    admin, driver_id, d1_id, d2_id = _two_pool_stops(pg_db)

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffService,
        held_method="get_active_delivery_counts",
        first_tap=admin_assigns(admin, d1_id, driver_id),
        second_tap=admin_assigns(admin, d2_id, driver_id),
    )

    assert (first[0], second[0]) == (200, 200), (first, second)
    assert counters_of(pg_db, driver_id)[0] == 2
    assert {d.id: d.delivery_person_id for d in Delivery.query.filter(Delivery.id.in_([d1_id, d2_id]))} == {
        d1_id: driver_id,
        d2_id: driver_id,
    }


def test_two_assignments_held_before_the_sync_count_both(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """The same two assignments, the first held after it wrote D1, before its counter sync. The second queues on
    Dilshod's row and counts both."""
    admin, driver_id, d1_id, d2_id = _two_pool_stops(pg_db)
    _hold_before_the_sync(monkeypatch)

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=_BeforeTheSync,
        held_method="reached",
        first_tap=admin_assigns(admin, d1_id, driver_id),
        second_tap=admin_assigns(admin, d2_id, driver_id),
    )

    assert (first[0], second[0]) == (200, 200), (first, second)
    assert counters_of(pg_db, driver_id)[0] == 2


# --------------------------------------------------------------------------- #
# An admin assignment against a Deliveries-page Returned of the same driver
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["returned", "assigned"])
def test_a_returned_and_an_assignment_of_one_driver_count_the_assigned_stop(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod holds one stop, A (Aziza's 2-bottle cash order, on his trip); his count reads 1. The office returns A
    ("Customer moved away") while another tab assigns him pool stop C (Bobur's 3 bottles). Whichever comes first is
    held right after its counter sync counted.

    * returned first: it counted 0 (C not his yet) holding nothing on his row, so the assignment counted A as still
      his (2), committed, and the Returned wrote its 0 over it;
    * assigned first: it counted 2 holding his row; the Returned counted 0 first and waited only to write, then wrote
      its 0 over the assignment's 2.

    Either way he read 0 while he holds C. The Returned now holds his row from before it counts, so the second always
    waits on it and counts after the first commits: 1."""
    use_suite_redis()
    admin = make_user(pg_db, "+998901274009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7274001")
    session = trip(pg_db, driver, bottles=10)
    water = _water(pg_db)
    a = cash_stop(
        pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ASSIGNED, session=session
    )
    c = cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=3, status=DeliveryStatus.PENDING)
    driver_id, a_id, a_order_id, c_id = driver.id, a.id, a.order_id, c.id
    set_counters(pg_db, driver_id, current_active_deliveries=1)
    taps = {
        "returned": admin_returns(admin, a_id, "Customer moved away"),
        "assigned": admin_assigns(admin, c_id, driver_id),
    }
    second = "assigned" if first == "returned" else "returned"
    waited = []

    answers = _in_order(
        first,
        double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=StaffService,
            held_method="get_active_delivery_counts",
            first_tap=taps[first],
            second_tap=taps[second],
            on_waiter_seen=_waits_on(waited),
            must_wait=False,
        ),
        ("returned", "assigned"),
    )

    assert (answers["returned"][0], answers["assigned"][0]) == (200, 200), answers
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, a_id).status == DeliveryStatus.RETURNED
    assert pg_db.session.get(Order, a_order_id).status == OrderStatus.RETURNED
    c_row = pg_db.session.get(Delivery, c_id)
    assert (c_row.status, c_row.delivery_person_id) == (DeliveryStatus.ASSIGNED, driver_id)
    assert counters_of(pg_db, driver_id)[0] == 1
    assert waited == [["delivery_persons"]]


# --------------------------------------------------------------------------- #
# A Delivered against a Failed of the same driver
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["delivered", "failed"])
def test_a_delivered_and_a_failed_of_one_driver_both_count(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod is at Aziza's door with cash order A (2 bottles, 30 000) and Bobur's stop B is a door nobody opens. He
    taps Delivered on A with the 30 000 while the office marks B Failed for him from the staff app's other session.
    Each added one to `total_deliveries` from an unlocked read, so the second to commit wrote the first's value again:
    one of the two was lost. Each now takes his row before it reads it: 7 attempts (5 + 2), 5 successful (4 + 1), and
    no active stop left. Whichever comes first is held right after its counter sync, holding his row; the second
    waits on it."""
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7275001")
    session = trip(pg_db, driver, bottles=10)
    water = _water(pg_db)
    a = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ARRIVED, session=session)
    b = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=1, status=DeliveryStatus.ARRIVED, session=session)
    driver_id, a_id, b_id = driver.id, a.id, b.id
    set_counters(pg_db, driver_id, total_deliveries=5, successful_deliveries=4, current_active_deliveries=2)
    taps = {
        "delivered": cash_delivered(driver, a_id, 30000),
        "failed": staff_taps(driver, b_id, "failed", {"fail_reason": "customer_unavailable"}),
    }
    second = "failed" if first == "delivered" else "delivered"
    waited = []

    answers = _in_order(
        first,
        double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=StaffService,
            held_method="sync_active_delivery_counters",
            first_tap=taps[first],
            second_tap=taps[second],
            on_waiter_seen=_waits_on(waited),
        ),
        ("delivered", "failed"),
    )

    assert (answers["delivered"][0], answers["failed"][0]) == (200, 200), answers
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, a_id).status == DeliveryStatus.DELIVERED
    assert pg_db.session.get(Delivery, b_id).status == DeliveryStatus.FAILED
    assert counters_of(pg_db, driver_id) == (0, 7, 5)
    assert waited == [["delivery_persons"]]


# --------------------------------------------------------------------------- #
# "Mark preparing" against an admin reassign of the same order
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["reassign", "preparing"])
def test_mark_preparing_and_a_reassign_of_the_same_order_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Aziza's cash order O (2 bottles, CONFIRMED) was assigned to Dilshod by the office, with no trip binding. The
    operator taps "Mark preparing" on O while the office reassigns its delivery D to Jasur, whose open trip covers it.

    The reassign holds D and both drivers' rows FOR UPDATE (`assign_driver` step 5), then binds O to Jasur's trip (an
    INSERT whose foreign-key check takes O FOR KEY SHARE). "Mark preparing" held O FOR UPDATE, which conflicts with that
    KEY SHARE, and now locks Dilshod's row for his counter sync: 40P01. It now holds O FOR NO KEY UPDATE (THE lock
    order's strength for an Order row), so the bind does not wait on it:

    * reassign first (held after it resolved both drivers, before the bind): "Mark preparing" waits on Dilshod's row;
    * preparing first (held after its counter sync counted, holding O and Dilshod's row): the reassign waits on it.

    Both finish: O is preparing, D is Jasur's and O is bound to his trip; Dilshod's count reads 0, Jasur's 1."""
    admin = make_user(pg_db, "+998901277009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    operator = make_user(pg_db, "+998901277008", role=UserRole.OPERATOR, user_type=UserType.STAFF)
    dilshod = trip_driver(pg_db, "Dilshod", telegram_id="7277001")
    jasur = trip_driver(pg_db, "Jasur", telegram_id="7277002")
    jasurs_trip = trip(pg_db, jasur, bottles=10)
    d = cash_stop(pg_db, _water(pg_db), trip_customer(pg_db), dilshod, bottles=2, status=DeliveryStatus.ASSIGNED)
    d_id, o_id, dilshod_id, jasur_id, jasurs_trip_id = d.id, d.order_id, dilshod.id, jasur.id, jasurs_trip.id
    set_counters(pg_db, dilshod_id, current_active_deliveries=1)
    set_counters(pg_db, jasur_id, current_active_deliveries=0)
    taps = {"reassign": admin_reassigns(admin, d_id, jasur_id), "preparing": marks_preparing(operator, o_id)}
    held = {
        "reassign": dict(owner=DeliveryAssignmentService, held_method="accept_block"),
        "preparing": dict(owner=StaffService, held_method="get_active_delivery_counts"),
    }[first]
    second = "preparing" if first == "reassign" else "reassign"
    waited = []

    answers = _in_order(
        first,
        double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            first_tap=taps[first],
            second_tap=taps[second],
            on_waiter_seen=_waits_on(waited),
            **held,
        ),
        ("reassign", "preparing"),
    )

    assert (answers["reassign"][0], answers["preparing"][0]) == (200, 200), answers
    pg_db.session.expire_all()
    assert pg_db.session.get(Order, o_id).status == OrderStatus.PREPARING
    d_row = pg_db.session.get(Delivery, d_id)
    assert (d_row.status, d_row.delivery_person_id) == (DeliveryStatus.ASSIGNED, jasur_id)
    assert [b.session_id for b in DriverBottleSessionOrder.query.filter_by(order_id=o_id)] == [jasurs_trip_id]
    assert (counters_of(pg_db, dilshod_id)[0], counters_of(pg_db, jasur_id)[0]) == (0, 1)
    assert waited == [["delivery_persons"]]


# --------------------------------------------------------------------------- #
# A Picked up (a tap the counter lock newly reaches) against a Delivered of another stop of the same driver
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["picked_up", "delivered"])
def test_a_picked_up_and_a_delivered_of_one_driver_queue_on_his_row(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod picks up Aziza's stop C (2 bottles) at the depot while his Delivered of Bobur's stop B (3 bottles,
    45 000), sent from the door a moment earlier, is still being processed. Both are on his trip. The Picked up now
    locks his row for its counter sync, after its Delivery, its Order write and nothing of the Delivered's; the
    Delivered locks it after its Delivery, Order and product rows and before its payments, trip and credit. So
    whichever comes second waits on his row:

    * picked up first: held after its counter sync, holding C's Order and his row;
    * delivered first: held as it takes its settlement batch, after its counter write.

    Both finish: C picked up, its order out for delivery; B delivered and paid; one active stop, 6 attempts, 6
    successful."""
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7278001")
    session = trip(pg_db, driver, bottles=10)
    water = _water(pg_db)
    c = cash_stop(
        pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ASSIGNED, session=session
    )
    b = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=3, status=DeliveryStatus.ARRIVED, session=session)
    driver_id, c_id, c_order_id, b_id, b_order_id = driver.id, c.id, c.order_id, b.id, b.order_id
    set_counters(pg_db, driver_id, current_active_deliveries=2, total_deliveries=5, successful_deliveries=5)
    taps = {"picked_up": staff_taps(driver, c_id, "picked_up"), "delivered": cash_delivered(driver, b_id, 45000)}
    held = {
        "picked_up": dict(owner=StaffService, held_method="sync_active_delivery_counters"),
        "delivered": dict(owner=CashCollectionService, held_method="lock_order_settlement_candidates"),
    }[first]
    second = "delivered" if first == "picked_up" else "picked_up"
    waited = []

    answers = _in_order(
        first,
        double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            first_tap=taps[first],
            second_tap=taps[second],
            on_waiter_seen=_waits_on(waited),
            **held,
        ),
        ("picked_up", "delivered"),
    )

    assert (answers["picked_up"][0], answers["delivered"][0]) == (200, 200), answers
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, c_id).status == DeliveryStatus.PICKED_UP
    assert pg_db.session.get(Order, c_order_id).status == OrderStatus.OUT_FOR_DELIVERY
    assert pg_db.session.get(Delivery, b_id).status == DeliveryStatus.DELIVERED
    assert Payment.query.filter_by(order_id=b_order_id).one().status == PaymentStatus.COMPLETED
    assert counters_of(pg_db, driver_id) == (1, 6, 6)
    assert waited == [["delivery_persons"]]
