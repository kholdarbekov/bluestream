"""REAL POSTGRES: cash recorded in a driver's name while he leaves the staff (spec 2026-12-16 remove-from-staff §6.4,
§6.5).

A collection decided "he may collect" before it waited, and locked nothing of his. A removal (here
`staff_departure_races.StandInRemoval`: Dilshod is on an open trip, which the removal itself refuses; the race of the
real one is in test_staff_removal_races_pg_e2e.py) could commit in between, so new cash landed in the name, and in the
cash session, of someone who had just left. A collection naming a collector now takes his DeliveryPerson row FOR KEY
SHARE (his users row FOR SHARE when he has no delivery profile) at its entry, after the stop's Delivery and before the
Orders (`CashCollectionService.lock_settlement_entry`), and asks again under it.

* Behind a removal, the staff bot's and the office's collection are refused and leave nothing; a removal behind a
  collection waits for it.
* After the Delivery: before it, the collection would deadlock with the same stop's Arrived.
* A correction of cash he collected in the past keeps him as its collector; a new collection in his name does not.
* A Delivered holds its Orders before it reaches its collection, so it takes the collector's row right after the
  counter rows, before the trip row (`StaffService.update_delivery_status`). Behind a removal it is refused at that
  collection, its last write, and keeps nothing of the stop.

The harness is `pg_race_harness.double_tap`, the race helpers are `staff_departure_races`. Celery publishing
(`enqueued`) is the only thing faked.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_departure_cash_races_pg_e2e.py
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from business_app.models.bottle import BottleLedger, DriverBottleSession, DriverSessionMembership
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.payment import CashCollectionEvent, DriverCashSession, Payment
from business_app.models.product import Product
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.order_service import OrderService
from shared.enums import (
    CashCollectionSource,
    DeliveryStatus,
    DriverCashSessionStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    UserRole,
    UserType,
)
from tests.integration._van_stock_helpers import as_driver, make_accessory, make_van, put_on_van, trip_on_van
from tests.integration.driver_counter_builders import (
    ADMIN_DELIVERY,
    cash_delivered,
    cash_stop,
    counters_of,
    staff_taps,
)
from tests.integration.pg_race_harness import admin_bearer, bearer, double_tap, make_user, tables_waited_on
from tests.integration.staff_departure_races import REMOVED, StandInRemoval, behind_the_stand_in
from tests.integration.test_bottle_lock_order_pg_e2e import (
    _alone,
    _approves,
    _collects_a_debt,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _water,
)
from tests.integration.test_collection_delivery_lock_order_pg_e2e import (
    ADJUST_EVENT,
    SUBMIT_SESSION,
    _cash_stop_at_the_door,
    _collects_at_the_stop,
)
from tests.integration.test_on_the_way_concurrency_pg_e2e import _crew_member
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

OFFICE_COLLECTIONS = "/api/v1/admin/staff/cash-reconciliation/collections"
REFUSAL = "Collector must be an authorized delivery driver"
DEBT = Decimal("30000.00")


# --------------------------------------------------------------------------- #
# The world and the apps' calls (ids only cross into the request threads)
# --------------------------------------------------------------------------- #


def _office(pg_db):
    return make_user(pg_db, "+998901286009", role=UserRole.ADMIN, user_type=UserType.STAFF)


def _a_debt(pg_db):
    """Aziza owes Dilshod a delivered cash order of 2 bottles, 30 000: `(Dilshod, his open trip, the water, Aziza, the
    debt's payment id)`."""
    driver, trip = _drivers_trip(pg_db, "+998901286001", delivered=2)
    water = _water(pg_db)
    customer = _customer(pg_db, "+998901286002")
    _order_id, _line_id, payment_id = _open_cod_debt(
        pg_db, driver, trip, water, customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    assert pg_db.session.get(Payment, payment_id).outstanding_amount == DEBT
    return driver, trip, water, customer, payment_id


def _an_office_driver(pg_db, *, profile):
    """Rustam of the office, who also holds the driver role, with a delivery profile or without one."""
    rustam = make_user(pg_db, "+998901286003", role=UserRole.ADMIN, user_type=UserType.STAFF)
    as_driver(pg_db, rustam)
    if profile:
        pg_db.session.add(DeliveryPerson(user_id=rustam.id, full_name="Rustam", phone=rustam.phone, is_active=True))
        pg_db.session.commit()
    assert DeliveryPerson.query.filter_by(user_id=rustam.id).count() == int(profile)
    return rustam


def _office_collects(admin, customer_id, collector_user_id, amount):
    """What DeliveryReports.js sends for Record collection with a collector picked."""
    headers = admin_bearer(admin)
    body = {
        "customer_id": customer_id,
        "amount": amount,
        "source": "standalone_meeting",
        "collector_user_id": collector_user_id,
        "driver_cash_session_id": None,
        "order_id": None,
        "delivery_address_id": None,
        "notes": "Paid at the office",
        "proof_data": {"channel": "admin_ui_delivery_reports"},
    }
    return lambda client: client.post(OFFICE_COLLECTIONS, json=body, headers=headers)


def _office_marks_delivered(admin, delivery_id):
    """What Delivery.js `handleUpdateSubmit` sends for a move to Delivered: no cash figure, so the collection it posts
    in the admin's name is 0."""
    headers = admin_bearer(admin)
    body = {"status": "delivered", "notes": None}
    return lambda client: client.put(ADMIN_DELIVERY.format(delivery_id), json=body, headers=headers)


def _waits_on(seen):
    """`double_tap`'s `on_waiter_seen`: appends the tables the second request is seen waiting on."""
    return lambda db: seen.append(tables_waited_on(db))


def _race(pg_app, pg_db, monkeypatch, *, first, taps, held, **options):
    """`taps` is `{name: call}` of the two sides, `held` `{name: (owner, method)}`. `first` runs first, held right after
    that method returns. Returns `{name: (status, body)}` and the tables the other side was seen waiting on (`[]`: it
    never waited)."""
    [second] = [name for name in taps if name != first]
    owner, held_method = held[first]
    waited_on = []
    answers = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=owner,
        held_method=held_method,
        first_tap=taps[first],
        second_tap=taps[second],
        on_waiter_seen=_waits_on(waited_on),
        **options,
    )
    pg_db.session.expire_all()
    return dict(zip((first, second), answers)), waited_on


def _cash_in_the_name_of(user_id):
    """`(source, amount, cash session id)` of every live collection naming him as the collector."""
    events = CashCollectionEvent.query.filter_by(collector_user_id=user_id, voided_at=None)
    return [(e.source, e.amount, e.driver_cash_session_id) for e in events.order_by(CashCollectionEvent.id)]


def _assert_refused(status, body):
    """400 with the refusal's words and no code: `message` from the staff bot's route, `errors` from the office's."""
    assert status == 400, body
    assert (body.get("errors") or [body["message"]]) == [REFUSAL], body
    assert body.get("error_code") is None, body


def _nothing_was_collected(pg_db, payment_id):
    """No event, no cash session, and the debt is still 30 000."""
    pg_db.session.expire_all()
    assert CashCollectionEvent.query.count() == 0
    assert DriverCashSession.query.count() == 0
    assert pg_db.session.get(Payment, payment_id).outstanding_amount == DEBT


# --------------------------------------------------------------------------- #
# A new collection and a removal
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("door", ["staff", "office"])
def test_a_collection_behind_a_removal_is_refused(pg_app, pg_db, monkeypatch, enqueued, door):  # noqa: F811
    """Dilshod records Aziza's 30 000 from the bot, or the office records it in his name, while he is being removed.
    Both read him a driver before they waited for his row; asked again under it, he is none: no event, and no cash
    session is opened for him."""
    admin = _office(pg_db)
    driver, _trip, _product, customer, payment_id = _a_debt(pg_db)
    driver_id, customer_id = driver.id, customer.id
    collects = (
        _collects_a_debt(driver, customer_id, 30000)
        if door == "staff"
        else _office_collects(admin, customer_id, driver_id, 30000)
    )

    (status, body), waited_on = behind_the_stand_in(pg_app, pg_db, monkeypatch, driver_id, collects)

    _assert_refused(status, body)
    _nothing_was_collected(pg_db, payment_id)
    assert waited_on == ["delivery_persons"]


def test_a_removal_behind_a_collection_waits_for_it(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """Dilshod's collection came first: the removal waits on his row until it has committed, and will find the 30 000
    in his cash session."""
    driver, _trip, _product, customer, payment_id = _a_debt(pg_db)
    driver_id = driver.id

    answers, waited_on = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first="collection",
        taps={
            "collection": _collects_a_debt(driver, customer.id, 30000),
            "removal": StandInRemoval.tap(driver_id),
        },
        held={"collection": (CashCollectionService, "lock_settlement_entry")},
    )

    assert waited_on == [["delivery_persons"]]
    assert answers["collection"][0] == 201, answers["collection"][1]
    assert answers["removal"] == REMOVED
    [session] = DriverCashSession.query.filter_by(driver_user_id=driver_id).all()
    assert _cash_in_the_name_of(driver_id) == [(CashCollectionSource.STANDALONE_MEETING, DEBT, session.id)]
    assert pg_db.session.get(Payment, payment_id).outstanding_amount == Decimal("0.00")


# --------------------------------------------------------------------------- #
# The collector's row comes after the stop's Delivery
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["collection", "arrived"])
def test_a_collection_at_a_stop_and_that_stops_arrived_tap_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Dilshod records Aziza's old 30 000 against the stop he is driving to, a pump she ordered, while his Arrived on
    that stop goes in. The Arrived of a stop holding an accessory takes the Delivery, then his DeliveryPerson row FOR
    UPDATE; the collection takes both rows too, in the same order, so whichever comes second waits on the Delivery."""
    driver = _crew_member(pg_db, "+998901286001", "Dilshod")
    pump, van = make_accessory(pg_db), make_van(pg_db)
    put_on_van(pg_db, van, pump, 3)
    trip = trip_on_van(pg_db, driver, van)
    customer = _customer(pg_db, "+998901286002")
    _order_id, _line_id, payment_id = _open_cod_debt(
        pg_db, driver, trip, _water(pg_db), customer, bottles=2, delivered_at=datetime.now(UTC) - timedelta(hours=3)
    )
    stop = cash_stop(pg_db, pump, customer, driver, bottles=1, status=DeliveryStatus.IN_TRANSIT, session=trip)
    driver_id, stop_id = driver.id, stop.id

    answers, waited_on = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first=first,
        taps={
            "collection": _collects_at_the_stop(driver, customer.id, stop_id, 30000),
            "arrived": staff_taps(driver, stop_id, "arrived"),
        },
        # Each right after it took his row: the Delivery is already held.
        held={
            "collection": (BottleTrackingService, "_lock_delivery_persons"),
            "arrived": (BottleTrackingService, "_lock_delivery_persons"),
        },
    )

    assert waited_on == [["deliveries"]]
    assert answers["collection"][0] == 201, answers["collection"][1]
    assert answers["arrived"][0] == 200, answers["arrived"][1]
    assert [(source, amount) for source, amount, _ in _cash_in_the_name_of(driver_id)] == [
        (CashCollectionSource.NEXT_DELIVERY, DEBT)
    ]
    assert pg_db.session.get(Payment, payment_id).outstanding_amount == Decimal("0.00")
    delivery = pg_db.session.get(Delivery, stop_id)
    assert (delivery.status, delivery.cash_collected) == (DeliveryStatus.ARRIVED, DEBT)


# --------------------------------------------------------------------------- #
# After he left: his past cash can be corrected, new cash cannot name him
# --------------------------------------------------------------------------- #


def test_the_office_corrects_a_former_drivers_collection(pg_app, pg_db, enqueued):  # noqa: F811
    """Dilshod collected 30 000, handed it in and left. The office finds one note was counted twice. The correction
    replays his collection: it keeps him as its collector and stays in his cash session, with 20 000."""
    admin_headers = admin_bearer(_office(pg_db))
    driver, _trip, _product, customer, payment_id = _a_debt(pg_db)
    driver_id, driver_headers = driver.id, bearer(driver)
    collected_status, collected_body = _alone(pg_app, _collects_a_debt(driver, customer.id, 30000))
    assert collected_status == 201, collected_body
    event_id = collected_body["data"]["cash_collection_event"]["id"]
    handed_in_status, handed_in_body = _alone(
        pg_app, lambda client: client.post(SUBMIT_SESSION, json={"declared_cash": 30000}, headers=driver_headers)
    )
    assert handed_in_status == 200, handed_in_body
    pg_db.session.expire_all()
    session = pg_db.session.get(CashCollectionEvent, event_id).driver_cash_session
    session_id = session.id
    assert session.status == DriverCashSessionStatus.SUBMITTED
    pg_db.session.rollback()
    assert _alone(pg_app, StandInRemoval.tap(driver_id)) == REMOVED

    status, body = _alone(
        pg_app,
        lambda client: client.post(
            ADJUST_EVENT.format(event_id),
            json={"new_amount": 20000, "reason": "Counted one note twice"},
            headers=admin_headers,
        ),
    )

    assert status == 200, body
    pg_db.session.expire_all()
    assert pg_db.session.get(CashCollectionEvent, event_id).voided_at is not None
    replacement = pg_db.session.get(CashCollectionEvent, body["data"]["cash_collection_event"]["id"])
    assert (
        replacement.collector_user_id,
        replacement.driver_cash_session_id,
        replacement.amount,
        replacement.voided_at,
    ) == (driver_id, session_id, Decimal("20000.00"), None)
    assert pg_db.session.get(Payment, payment_id).outstanding_amount == Decimal("10000.00")


def test_a_new_office_collection_for_a_former_driver_is_refused(pg_app, pg_db, enqueued):  # noqa: F811
    """Dilshod left yesterday. The office cannot record new cash in his name."""
    admin = _office(pg_db)
    driver, _trip, _product, customer, payment_id = _a_debt(pg_db)
    driver_id, customer_id = driver.id, customer.id
    pg_db.session.rollback()
    assert _alone(pg_app, StandInRemoval.tap(driver_id)) == REMOVED

    status, body = _alone(pg_app, _office_collects(admin, customer_id, driver_id, 30000))

    _assert_refused(status, body)
    _nothing_was_collected(pg_db, payment_id)


# --------------------------------------------------------------------------- #
# A Delivered: its collection comes after the Orders, the trip and the payments
# --------------------------------------------------------------------------- #


def _what_a_delivered_writes(pg_db, *, driver_id, trip_id, product_id, stop_id, payment_id):
    """Every fact a Delivered of a cash stop commits, as it stands now."""
    pg_db.session.expire_all()
    delivery, trip = pg_db.session.get(Delivery, stop_id), pg_db.session.get(DriverBottleSession, trip_id)
    payment = pg_db.session.get(Payment, payment_id)
    return {
        "delivery": (delivery.status, delivery.delivered_at, delivery.cash_collected),
        "history": DeliveryStatusHistory.query.filter_by(delivery_id=stop_id).count(),
        "order": pg_db.session.get(Order, delivery.order_id).status,
        "stock": pg_db.session.get(Product, product_id).stock_quantity,
        "trip": (trip.status, trip.bottles_delivered, trip.bottles_collected_from_customers),
        "bottle_ledger": BottleLedger.query.count(),
        "driver_counters": counters_of(pg_db, driver_id),
        "payment": (payment.status, payment.amount_collected, payment.outstanding_amount),
        "collections": CashCollectionEvent.query.count(),
        "cash_sessions": DriverCashSession.query.count(),
    }


def test_a_delivered_behind_a_removal_is_refused_and_saves_nothing(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """Dilshod taps Delivered at Aziza's door with 45 000 in hand while he is being removed. The bot's door still read
    him a driver. The tap waits on his row with the stop and its order in hand, writes the stop, the stock and the
    trip under it, and only its collection, the last of them, finds that he may not collect: none of it is kept."""
    driver, trip = _drivers_trip(pg_db, "+998901286001", delivered=2)
    water, customer = _water(pg_db), _customer(pg_db, "+998901286002")
    stop_id, _order_id, payment_id, total = _cash_stop_at_the_door(pg_db, water, customer, driver, trip, bottles=3)
    driver_id = driver.id
    world = {
        "driver_id": driver_id,
        "trip_id": trip.id,
        "product_id": water.id,
        "stop_id": stop_id,
        "payment_id": payment_id,
    }
    delivered = cash_delivered(driver, stop_id, int(total))
    before = _what_a_delivered_writes(pg_db, **world)
    assert (before["delivery"][0], before["order"], before["collections"], before["cash_sessions"]) == (
        DeliveryStatus.ARRIVED,
        OrderStatus.OUT_FOR_DELIVERY,
        0,
        0,
    )
    pg_db.session.rollback()

    (status, body), waited_on = behind_the_stand_in(pg_app, pg_db, monkeypatch, driver_id, delivered)

    _assert_refused(status, body)
    assert waited_on == ["delivery_persons"]
    assert _what_a_delivered_writes(pg_db, **world) == before
    assert enqueued == []


@pytest.mark.parametrize("first", ["delivered", "collection"])
def test_a_delivered_by_an_office_driver_with_no_profile_and_a_collection_in_his_name_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Rustam of the office, also a driver but with no delivery profile, marks Aziza's stop Delivered while a colleague
    records her old 30 000 with Rustam as the collector. The Delivered takes the Orders and then Rustam's users row,
    the collection his row and then the Orders. Both take his row FOR SHARE, so neither waits for the other on it: with
    the collection first, the Delivered runs straight through."""
    office = _office(pg_db)
    rustam = _an_office_driver(pg_db, profile=False)
    driver, trip, water, customer, _payment_id = _a_debt(pg_db)
    stop_id, *_ = _cash_stop_at_the_door(pg_db, water, customer, driver, trip, bottles=3)
    rustam_id = rustam.id

    answers, waited_on = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first=first,
        taps={
            "delivered": _office_marks_delivered(rustam, stop_id),
            "collection": _office_collects(office, customer.id, rustam_id, 30000),
        },
        held={
            "delivered": (OrderService, "lock_for_delivered"),
            "collection": (BottleTrackingService, "_lock_delivery_persons"),
        },
        must_wait=(first == "delivered"),
    )

    assert waited_on == ([["orders"]] if first == "delivered" else [])
    assert answers["delivered"][0] == 200, answers["delivered"][1]
    assert answers["collection"][0] == 201, answers["collection"][1]
    assert pg_db.session.get(Delivery, stop_id).status == DeliveryStatus.DELIVERED
    [session] = DriverCashSession.query.filter_by(driver_user_id=rustam_id).all()
    assert sorted(_cash_in_the_name_of(rustam_id), key=lambda row: row[1]) == [
        (CashCollectionSource.DELIVERY_COMPLETION, Decimal("0.00"), session.id),
        (CashCollectionSource.STANDALONE_MEETING, DEBT, session.id),
    ]


@pytest.mark.parametrize("first", ["delivered", "join"])
def test_a_delivered_by_an_office_driver_with_no_profile_and_his_join_of_that_trip_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Rustam of the office marks Dilshod's stop Delivered while Dilshod takes him onto his trip. The join takes
    Rustam's users row and then the trip; the Delivered writes the trip's tallies and then posts a collection in
    Rustam's name, so it takes his row before the trip too. Whichever comes second waits on it."""
    rustam = _an_office_driver(pg_db, profile=False)
    driver, trip, water, customer, _payment_id = _a_debt(pg_db)
    stop_id, *_ = _cash_stop_at_the_door(pg_db, water, customer, driver, trip, bottles=3)
    rustam_id, trip_id = rustam.id, trip.id

    answers, waited_on = _race(
        pg_app,
        pg_db,
        monkeypatch,
        first=first,
        taps={
            "delivered": _office_marks_delivered(rustam, stop_id),
            "join": _approves(driver, trip_id, rustam_id),
        },
        held={
            "delivered": (BottleTrackingService, "_lock_session"),
            "join": (BottleTrackingService, "_lock_delivery_persons"),
        },
    )

    assert waited_on == [["users"]]
    assert answers["delivered"][0] == 200, answers["delivered"][1]
    assert answers["join"][0] == 200, answers["join"][1]
    assert pg_db.session.get(Delivery, stop_id).status == DeliveryStatus.DELIVERED
    [membership] = DriverSessionMembership.query.filter_by(member_driver_id=rustam_id).all()
    assert (membership.session_id, membership.status) == (trip_id, DriverSessionMembershipStatus.ACTIVE)


def test_an_office_delivered_takes_both_driver_rows_in_id_order(pg_app, pg_db, enqueued):  # noqa: F811
    """Rustam of the office, a driver with a delivery profile, marks Dilshod's stop Delivered: Dilshod's counters and
    the cash in Rustam's name are two DeliveryPerson rows. One statement takes both, in id order, as a trip open that
    locks both does. Only Dilshod's counters move."""
    rustam = _an_office_driver(pg_db, profile=True)
    driver, trip, water, customer, _payment_id = _a_debt(pg_db)
    stop_id, *_ = _cash_stop_at_the_door(pg_db, water, customer, driver, trip, bottles=3)
    driver_id, rustam_id = driver.id, rustam.id
    marks_delivered = _office_marks_delivered(rustam, stop_id)
    pg_db.session.rollback()
    statements = []

    def note(_connection, _cursor, statement, parameters, _context, _executemany):
        statements.append((statement, parameters))

    event.listen(pg_db.engine, "before_cursor_execute", note)
    try:
        status, body = _alone(pg_app, marks_delivered)
    finally:
        event.remove(pg_db.engine, "before_cursor_execute", note)

    assert status == 200, body
    posts_at = next(i for i, (sql, _) in enumerate(statements) if sql.startswith("INSERT INTO cash_collection_events"))
    row_locks = [
        (sql, set(parameters.values()))
        for sql, parameters in statements[:posts_at]
        if "FROM delivery_persons" in sql and " FOR " in sql
    ]
    [(both, _ids)] = [lock for lock in row_locks if lock[1] == {driver_id, rustam_id}]
    assert "ORDER BY delivery_persons.user_id" in both
    # The first one: nothing holds either row alone before it.
    assert row_locks[0][0] == both
    pg_db.session.expire_all()
    delivered = {p.user_id: (p.total_deliveries or 0, p.successful_deliveries or 0) for p in DeliveryPerson.query}
    assert delivered == {driver_id: (1, 1), rustam_id: (0, 0)}
