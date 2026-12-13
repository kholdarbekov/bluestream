"""The D9 read-only measurement (`scripts/measure_route_travel_calibration.py`) on a scripted plan day: each leg's
gap, dwell, drive and handover come from the taps the driver really made, against OSRM minutes between the doors
stamped on the Delivered rows; a leg with a detour to a third stop is left out."""

import importlib.util
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from business_app.models.delivery import Delivery, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.user import User, UserAddress
from business_app.utils.local_windows import work_day_bounds, work_day_of
from shared.enums import DeliveryStatus, OrderStatus, UserRole, UserType

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "measure_route_travel_calibration.py"
DOORS = [(41.300, 69.240), (41.310, 69.250), (41.320, 69.260), (41.330, 69.270)]


@pytest.fixture
def d9():
    spec = importlib.util.spec_from_file_location("measure_route_travel_calibration", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _user(db, n, role, user_type):
    user = User(email=f"d9-{n}@example.com", phone=f"+9989000009{n:02d}", password_hash="x", first_name="D",
                last_name="9", user_type=user_type, role=role, is_verified=True)
    db.session.add(user)
    db.session.flush()
    return user


def _move(db, delivery, old, new, at, actor, door=None, automatic=False):
    db.session.add(DeliveryStatusHistory(
        delivery_id=delivery.id, old_status=old, new_status=new, changed_by=actor.id, changed_at=at,
        automatic=automatic, location_lat=door[0] if door else None, location_lng=door[1] if door else None,
    ))


def _stop(db, customer, driver, door, at, minutes):
    """A delivery with its own driver's taps: picked up an hour before, then On the way / Arrived / Delivered at
    `at` + each of `minutes` (None skips that tap). Returns the delivery."""
    address = UserAddress(user_id=customer.id, title="S", full_address="S", street_address="S",
                          latitude=door[0], longitude=door[1])
    db.session.add(address)
    db.session.flush()
    order = Order(user_id=customer.id, order_number=f"D9-{door[0]}", status=OrderStatus.DELIVERED,
                  subtotal=Decimal("1"), total_amount=Decimal("1"), delivery_address_id=address.id,
                  delivery_date=at)
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(order_id=order.id, delivery_person_id=driver.id, status=DeliveryStatus.DELIVERED,
                        scheduled_date=at, scheduled_time_slot="anytime")
    db.session.add(delivery)
    db.session.flush()
    _move(db, delivery, DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP, at - timedelta(hours=1), driver)
    on_the_way, arrived, delivered = minutes
    previous = DeliveryStatus.PICKED_UP
    if on_the_way is not None:
        _move(db, delivery, previous, DeliveryStatus.IN_TRANSIT, at + timedelta(minutes=on_the_way), driver)
        previous = DeliveryStatus.IN_TRANSIT
    if arrived is not None:
        _move(db, delivery, previous, DeliveryStatus.ARRIVED, at + timedelta(minutes=arrived), driver, door,
              automatic=True)
        previous = DeliveryStatus.ARRIVED
    _move(db, delivery, previous, DeliveryStatus.DELIVERED, at + timedelta(minutes=delivered), driver, _stamped(door))
    return delivery


def _stamped(door):
    """The door the Delivered row is stamped with: a few metres from the address, so a leg read from the address
    instead would show."""
    return (round(door[0] + 0.0004, 6), round(door[1] + 0.0004, 6))


def test_each_leg_is_split_into_dwell_drive_and_handover_against_osrm(app, db, d9, monkeypatch):
    driver = _user(db, 1, UserRole.DELIVERY_DRIVER, UserType.STAFF)
    customer = _user(db, 2, UserRole.CUSTOMER, UserType.INDIVIDUAL)
    now = work_day_bounds(work_day_of(d9.datetime.now(d9.timezone.utc)))[0] + timedelta(hours=3)
    noon = work_day_bounds(work_day_of(now) - timedelta(days=1))[0] + timedelta(hours=7)  # yesterday, 12:00 local
    first = _stop(db, customer, driver, DOORS[0], noon, (None, None, 0))
    second = _stop(db, customer, driver, DOORS[1], noon, (5, 20, 26))     # dwell 5, drive 15, handover 6
    third = _stop(db, customer, driver, DOORS[2], noon, (30, 40, 45))     # dwell 4, drive 10, handover 5
    # The fourth leg is left out: between the third and fourth Delivered the driver set off to another stop.
    fourth = _stop(db, customer, driver, DOORS[3], noon, (50, 60, 70))
    detour = _stop(db, customer, driver, (41.335, 69.275), noon - timedelta(days=1), (None, None, 0))
    _move(db, detour, DeliveryStatus.DELIVERED, DeliveryStatus.IN_TRANSIT, noon + timedelta(minutes=48), driver)
    db.session.commit()

    tables = []

    # Each door-to-door hop its own minutes; any other cell (a wrong pairing) 99.
    hops = {(_stamped(DOORS[0]), _stamped(DOORS[1])): 12.0, (_stamped(DOORS[1]), _stamped(DOORS[2])): 8.0}

    def osrm(points, *, base_url, circuit_key, provider_label, **_kwargs):
        tables.append(list(points))
        assert (circuit_key, provider_label) == ("osrm_selfhosted", "osrm_selfhosted")
        return {(i, j): {"distance_km": 1.0, "duration_minutes": hops.get((p, q), 99.0)}
                for i, p in enumerate(points) for j, q in enumerate(points)}, frozenset()

    monkeypatch.setattr(d9.dm, "_osrm_matrix", osrm)
    monkeypatch.setattr(d9.dm, "osrm_selfhosted_base_url", lambda: "http://osrm:5000")

    _since, _until, legs, excluded = d9.measure(now)

    assert [(leg["from_delivery_id"], leg["delivery_id"]) for leg in legs] == [(first.id, second.id),
                                                                                (second.id, third.id)]
    assert [(leg["gap_minutes"], leg["dwell_minutes"], leg["drive_minutes"], leg["handover_minutes"])
            for leg in legs] == [(26.0, 5.0, 15.0, 6.0), (19.0, 4.0, 10.0, 5.0)]
    assert [leg["osrm_minutes"] for leg in legs] == [12.0, 8.0]
    assert all(leg["auto_arrival"] is True for leg in legs)
    assert excluded["d9_third_delivery_between"] == 1
    # One OSRM table for the driver-day, over the stamped doors of each leg kept.
    assert tables == [[_stamped(DOORS[0]), _stamped(DOORS[1]), _stamped(DOORS[1]), _stamped(DOORS[2])]]

    summary = d9.summarise(_since, _until, legs, excluded, 4.0)
    # drive / OSRM: 15 / 12 = 1.25 and 10 / 8 = 1.25.
    assert summary["drive_over_osrm"]["all"] == {"n": 2, "p25": 1.25, "median": 1.25, "p75": 1.25}
    assert summary["handover_minutes"]["median"] == 5.5


def test_a_failed_osrm_table_loses_that_day_only(app, db, d9, monkeypatch):
    """OSRM down for one call: its legs are counted as unmeasured; the run still ends with a result."""
    driver = _user(db, 3, UserRole.DELIVERY_DRIVER, UserType.STAFF)
    customer = _user(db, 4, UserRole.CUSTOMER, UserType.INDIVIDUAL)
    now = work_day_bounds(work_day_of(d9.datetime.now(d9.timezone.utc)))[0] + timedelta(hours=3)
    noon = work_day_bounds(work_day_of(now) - timedelta(days=1))[0] + timedelta(hours=7)
    _stop(db, customer, driver, DOORS[0], noon, (None, None, 0))
    _stop(db, customer, driver, DOORS[1], noon, (5, 20, 26))
    db.session.commit()

    def down(*_args, **_kwargs):
        raise ConnectionError("osrm restarting")

    monkeypatch.setattr(d9.dm, "_osrm_matrix", down)
    monkeypatch.setattr(d9.dm, "osrm_selfhosted_base_url", lambda: "http://osrm:5000")

    _since, _until, legs, excluded = d9.measure(now)

    assert legs == []
    assert excluded["d9_osrm_unmeasured"] == 1
