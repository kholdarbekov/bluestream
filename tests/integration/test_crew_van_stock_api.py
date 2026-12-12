"""Crews on a van (spec 2026-11-18 §6.18 "Crews", §6.20 "Van reads").

A co-driver who joined a trip delivers from the trip's van; the owner's own close is refused while a co-driver has a
stop holding an accessory On the way or Arrived (`BOTTLE_SESSION_CREW_STOCK_UNDER_WAY`, published on the driver hub
before the close picker opens); the admin's force-close is never refused but posts one Slack alert listing those
stops; the progress guard takes the crew's DeliveryPerson rows when the stop holds an accessory; the join list and the
membership screen name each trip's van.

Driven through the routes the apps call, with the bodies they send: the staff bot's Load ✅ (`open_trip`), join request
and approve, status taps (`StaffAPIClient.delivery_status_body`), Close ✅ and hub; the admin Bottle Tracking page's
force-close (`{reason, lines}`) and the Orders page's Delivered. Celery publishes are read from the `enqueued` recorder
and Slack posts from the `slack` recorder; the Slack task is run here by hand.
"""

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.bottle import DriverBottleSession, DriverSessionMembership
from business_app.models.van_stock import StockMovement
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.staff_service import StaffService
from business_app.services.van_stock_service import VanStockService
from business_app.tasks.van_stock_tasks import alert_force_close_crew_stops
from shared.enums import DeliveryStatus, DriverBottleSessionStatus, DriverSessionMembershipStatus
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `van`, `slack`)
    CLOSE_TRIP,
    aziz,
    bobur,
    close_trip,
    make_van,
    mine,
    open_trip,
    pump,
    put_on_van,
    slack,
    van,
    van_stock_clock,
)
from tests.integration.test_accessory_delivered_paths_api import _stop, orders_page
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration._van_stock_helpers import opened as _opened
from tests.integration._van_stock_helpers import water as _water
from tests.integration.test_trip_open_on_van_api import kamol  # noqa: F401  (`kamol` is a fixture)
from tests.integration.trip_unit_builders import ADMIN_SITE, big  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
HUB = "/api/v1/staff/driver/hub"
JOINABLE = "/api/v1/staff/bottles/sessions/joinable"
JOIN_REQUEST = "/api/v1/staff/bottles/session/join-request"
APPROVE = JOIN_REQUEST + "/approve"
MEMBERSHIP = "/api/v1/staff/bottles/session/membership"
FORCE_CLOSE = "/api/v1/admin/bottles/sessions/{}/force-close"
CREW_ALERT = alert_force_close_crew_stops.name
CODE = "BOTTLE_SESSION_CREW_STOCK_UNDER_WAY"


# --------------------------------------------------------------------------- #
# The apps' calls
# --------------------------------------------------------------------------- #


def _admin(app, admin_user):
    """The office's headers: the role CLAIM the admin routes read."""
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _join(client, app, owner, rider, session_id):
    """The rider's 🤝 Join request, then the owner's ✅ approve: the staff bot's two calls, each with his token."""
    r = client.post(JOIN_REQUEST, json={"session_id": session_id}, headers=driver_headers(app, rider))
    assert r.status_code == 200, r.get_json()
    r = client.post(
        APPROVE, json={"session_id": session_id, "requester_id": rider.id}, headers=driver_headers(app, owner)
    )
    assert r.status_code == 200, r.get_json()


def _tap(client, app, driver, stop, status):
    """A status the staff bot files (Picked up in one tap; On the way and Arrived after their confirm's Yes), the body
    its API client builds."""
    body = StaffAPIClient.delivery_status_body(status)
    return client.put(STAFF_STATUS.format(stop.id), json=body, headers=driver_headers(app, driver))


def _on_the_way(client, app, db, driver, lines):
    """A cash stop of `driver` picked up, then his On the way tap through the real route."""
    stop = _stop(db, driver, lines, status=DeliveryStatus.PICKED_UP)
    r = _tap(client, app, driver, stop, "in_transit")
    assert r.status_code == 200, r.get_json()
    return stop


def _close(client, app, driver, big):
    """The staff bot's Close ✅ with the 18.9 L line typed, the raw answer."""
    return client.post(CLOSE_TRIP, json={"lines": _water(big)}, headers=driver_headers(app, driver))


def _hub(client, app, driver):
    r = client.get(HUB, headers=driver_headers(app, driver))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]["trip"]


def _force_close(client, headers, session_id):
    """The Bottle Tracking page's Force close: the reason and the asked lines, none typed."""
    body = {"reason": "Driver went home", "lines": []}
    return client.post(FORCE_CLOSE.format(session_id), json=body, headers=headers)


def _delivery_movement(order_id):
    [movement] = StockMovement.query.filter_by(movement_type="delivery", order_id=order_id).all()
    return movement


@pytest.fixture
def crew(client, app, db, aziz, bobur, van, big, pump, enqueued):
    """Aziz opened his trip on the van through the Load ✅ (10 full), 3 pumps were loaded, and Bobur joined it through
    the join request Aziz approved. Returns Aziz's trip id."""
    trip_id = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))["id"]
    put_on_van(db, van, pump, 3)
    _join(client, app, aziz, bobur, trip_id)
    enqueued.clear()
    return trip_id


# --------------------------------------------------------------------------- #
# A co-driver delivers from the trip's van
# --------------------------------------------------------------------------- #


def test_a_co_driver_who_joined_delivers_from_the_trips_van(client, app, db, aziz, bobur, van, pump, crew):
    stop = _stop(db, bobur, [(pump, 1)])

    body = StaffAPIClient.delivery_status_body(
        "delivered", {"cash_collected": 60000}, delivery_address_id=stop.order.delivery_address_id
    )
    r = client.put(STAFF_STATUS.format(stop.id), json=body, headers=driver_headers(app, bobur))

    assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    movement = _delivery_movement(stop.order_id)
    assert (
        movement.from_place,
        movement.from_vehicle_id,
        movement.delivering_driver_id,
        movement.accountable_driver_id,
        movement.actor_user_id,
    ) == ("vehicle", van.id, bobur.id, aziz.id, bobur.id)
    assert [line["on_board"] for line in mine(client, app, aziz)["lines"]] == [2]


def test_a_driver_who_answers_for_van_a_and_joins_a_trip_with_no_van(client, app, db, aziz, bobur, big, enqueued):
    van_a = make_van(db, "Damas", "01A123BC")
    _opened(open_trip(client, app, bobur, vehicle_id=van_a.id, lines=_water(big)))
    close_trip(client, app, bobur, _water(big))
    assert VanStockService.accountable_driver(van_a.id) == bobur.id
    trip_id = _opened(open_trip(client, app, aziz, lines=_water(big)))["id"]  # no van

    _join(client, app, aziz, bobur, trip_id)

    screen = mine(client, app, bobur)
    assert (screen["vehicle"], screen["reason"]) == (None, "trip_no_vehicle")
    assert VanStockService.drivers_on(van_a.id) == []


# --------------------------------------------------------------------------- #
# The owner's close: refused while a co-driver is under way with an accessory
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("stop", ["bottles_and_pump", "pump_only"])
def test_the_owner_cannot_close_while_a_co_driver_is_on_the_way_with_a_pump(
    stop, client, app, db, aziz, bobur, big, pump, crew
):
    lines = [(big, 2), (pump, 1)] if stop == "bottles_and_pump" else [(pump, 1)]
    on_the_way = _on_the_way(client, app, db, bobur, lines)

    r = _close(client, app, aziz, big)

    body = r.get_json()
    assert (r.status_code, body["error_code"], body["details"]) == (
        409,
        CODE,
        {"stops": [{"order_id": on_the_way.order_id, "driver_name": "Bobur"}]},
    ), body
    db.session.rollback()
    db.session.expire_all()
    trip = db.session.get(DriverBottleSession, crew)
    assert trip.status == DriverBottleSessionStatus.OPEN
    assert DriverSessionMembership.query.filter_by(member_driver_id=bobur.id).one().status == (
        DriverSessionMembershipStatus.ACTIVE
    )

    # Arrived still blocks; the stop's Delivered lifts the block.
    assert _tap(client, app, bobur, on_the_way, "arrived").status_code == 200
    assert _close(client, app, aziz, big).get_json()["error_code"] == CODE


@pytest.mark.parametrize("on_a_van", [True, False])
def test_a_trip_with_no_van_never_blocks_the_owners_close(
    on_a_van, client, app, db, aziz, bobur, van, big, pump, enqueued
):
    """No van, no block: the co-driver of a trip with no van delivers from no van (`trip_no_vehicle`) and his
    Delivered is refused anyway, so refusing the close would only strand the owner. On a van it is still refused."""
    trip_id = _opened(open_trip(client, app, aziz, vehicle_id=van.id if on_a_van else None, lines=_water(big)))["id"]
    _join(client, app, aziz, bobur, trip_id)
    _on_the_way(client, app, db, bobur, [(pump, 1)])

    hub = _hub(client, app, aziz)
    r = _close(client, app, aziz, big)

    if on_a_van:
        assert (hub["close_block_code"], r.status_code, r.get_json()["error_code"]) == (CODE, 409, CODE)
    else:
        assert (hub["close_block_code"], hub["close_block_details"], r.status_code) == (None, None, 200)


def test_the_owners_own_stop_and_a_co_drivers_stop_without_an_accessory_never_block(
    client, app, db, aziz, bobur, big, pump, crew
):
    _on_the_way(client, app, db, aziz, [(pump, 1)])  # the owner's own: he is in the van, it closes with him
    _on_the_way(client, app, db, bobur, [(big, 2)])  # water only
    _stop(db, bobur, [(pump, 1)], status=DeliveryStatus.PICKED_UP)  # not set off yet

    assert _hub(client, app, aziz)["close_block_code"] is None
    assert close_trip(client, app, aziz, _water(big))["status"] == "closed"


def test_the_hub_publishes_the_close_refusal_before_the_close_picker(client, app, db, aziz, bobur, big, pump, crew):
    assert (_hub(client, app, aziz)["close_block_code"], _hub(client, app, aziz)["close_block_details"]) == (None, None)
    on_the_way = _on_the_way(client, app, db, bobur, [(pump, 1)])

    owner = _hub(client, app, aziz)
    stops = [{"order_id": on_the_way.order_id, "driver_name": "Bobur"}]
    assert (owner["close_block_code"], owner["close_block_details"]) == (CODE, {"stops": stops})
    assert owner["actions"]["close"] is True  # the bot draws 🏢 Return and shows the refusal on the tap
    co_driver = _hub(client, app, bobur)
    assert (co_driver["close_block_code"], co_driver["close_block_details"]) == (None, None)

    # The hub and the close give one answer.
    assert _close(client, app, aziz, big).get_json()["details"] == owner["close_block_details"]


def test_the_close_locks_the_crew_then_anchors_then_checks_then_locks_the_trip(
    client, app, db, aziz, bobur, big, pump, crew, monkeypatch
):
    steps = []
    _record(monkeypatch, steps)

    close_trip(client, app, aziz, _water(big))

    assert steps == [
        ("delivery_persons", (sorted([aziz.id, bobur.id]),)),
        ("anchor", (aziz.id,)),
        ("crew_stock_block", (crew,)),
        ("trip", (aziz.id,)),
    ]


# --------------------------------------------------------------------------- #
# The progress guard's crew lock
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("lines", ["pump_only", "bottles_and_pump"])
def test_the_progress_guard_locks_the_crew_when_the_stop_holds_an_accessory(
    lines, client, app, db, aziz, bobur, big, pump, crew, monkeypatch
):
    order_lines = [(pump, 1)] if lines == "pump_only" else [(big, 2), (pump, 1)]
    stop = _stop(db, bobur, order_lines, status=DeliveryStatus.PICKED_UP)
    steps = []
    _record(monkeypatch, steps)

    assert _tap(client, app, bobur, stop, "in_transit").status_code == 200

    assert [args for label, args in steps if label == "delivery_persons"][0] == (sorted([aziz.id, bobur.id]),)


def test_with_no_trip_the_guard_locks_the_drivers_own_row(client, app, db, bobur, pump, monkeypatch, enqueued):
    stop = _stop(db, bobur, [(pump, 1)], status=DeliveryStatus.PICKED_UP)
    steps = []
    _record(monkeypatch, steps)

    assert _tap(client, app, bobur, stop, "in_transit").status_code == 200

    assert [args for label, args in steps if label == "delivery_persons"] == [([bobur.id],)]


def test_a_water_only_stop_with_no_trip_units_takes_no_crew_lock(client, app, db, bobur, monkeypatch, enqueued):
    from tests.integration.trip_unit_builders import ten_litre, trip_category

    untracked = ten_litre(db, trip_category(db), counted=False)
    stop = _stop(db, bobur, [(untracked, 1)], status=DeliveryStatus.PICKED_UP)
    steps = []
    _record(monkeypatch, steps)

    assert _tap(client, app, bobur, stop, "in_transit").status_code == 200

    assert [label for label, _args in steps if label == "delivery_persons"] == []


# --------------------------------------------------------------------------- #
# The admin's force-close: never refused, one Slack post
# --------------------------------------------------------------------------- #


def test_admin_force_close_posts_one_slack_listing_the_stops(
    slack, client, app, db, aziz, bobur, big, pump, crew, enqueued, admin_user, van_stock_clock
):
    on_the_way = _on_the_way(client, app, db, bobur, [(big, 2), (pump, 1)])
    enqueued.clear()

    r = _force_close(client, _admin(app, admin_user), crew)

    assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    trip = db.session.get(DriverBottleSession, crew)
    assert trip.status == DriverBottleSessionStatus.FORCE_CLOSED
    stops = [{"order_id": on_the_way.order_id, "driver_name": "Bobur"}]
    assert [(args, kwargs) for name, args, kwargs in enqueued if name == CREW_ALERT] == [((crew, stops), {})]

    assert alert_force_close_crew_stops.run(crew, stops) is True

    assert slack == [
        (
            (
                f"🚧 *Trip force-closed with crew stops under way* — {trip.session_ref}\n"
                "Van: Damas 01A123BC | Owner: Aziz\n"
                f"On the way or Arrived with an accessory: {on_the_way.order.order_number} (Bobur)\n"
                "Their Delivered is refused until the driver is on a van again; the Orders page can mark it "
                "delivered anyway.\n"
                "Time: 2026-11-19 12:00:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/orders",
            ),
            {},
        )
    ]


def test_admin_force_close_posts_nothing_when_no_crew_stop_is_under_way(
    slack, client, app, db, aziz, bobur, big, pump, crew, enqueued, admin_user
):
    _on_the_way(client, app, db, aziz, [(pump, 1)])  # the owner's own stop
    _on_the_way(client, app, db, bobur, [(big, 2)])  # water only
    enqueued.clear()

    r = _force_close(client, _admin(app, admin_user), crew)

    assert r.status_code == 200, r.get_json()
    assert [name for name, _args, _kwargs in enqueued if name == CREW_ALERT] == []
    assert slack == []


def test_the_office_marks_that_stop_delivered_after_the_refused_close(
    client, app, db, aziz, bobur, van, big, pump, crew, admin_user
):
    at_the_door = _on_the_way(client, app, db, bobur, [(pump, 1)])
    assert _tap(client, app, bobur, at_the_door, "arrived").status_code == 200
    assert _close(client, app, aziz, big).status_code == 409

    r = orders_page(client, at_the_door.order_id, _admin(app, admin_user))

    assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    movement = _delivery_movement(at_the_door.order_id)
    drawn = (movement.from_place, movement.from_vehicle_id)
    assert drawn + (movement.delivering_driver_id, movement.accountable_driver_id) == (
        "vehicle",
        van.id,
        bobur.id,
        aziz.id,
    )
    assert close_trip(client, app, aziz, _water(big))["status"] == "closed"  # nothing under way any more


# --------------------------------------------------------------------------- #
# The join list and the membership screen name each trip's van
# --------------------------------------------------------------------------- #


def test_the_join_list_shows_each_trips_van(client, app, db, aziz, bobur, kamol, van, big, enqueued):
    on_van = _opened(open_trip(client, app, aziz, vehicle_id=van.id, lines=_water(big)))["id"]
    without = _opened(open_trip(client, app, kamol, lines=_water(big)))["id"]

    r = client.get(JOINABLE, headers=driver_headers(app, bobur))

    assert r.status_code == 200, r.get_json()
    vans = {row["session_id"]: row["vehicle"] for row in r.get_json()["data"]}
    db.session.expire_all()
    rows = BottleTrackingService.joinable_sessions_query(bobur.id).all()
    assert all("vehicle" in row.__dict__ for row in rows)  # loaded with the trips, no per-row van query
    assert vans == {on_van: {"id": van.id, "name": "Damas", "plate_number": "01A123BC"}, without: None}

    _join(client, app, aziz, bobur, on_van)
    r = client.get(MEMBERSHIP, headers=driver_headers(app, bobur))
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["data"]["vehicle"] == {"id": van.id, "name": "Damas", "plate_number": "01A123BC"}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _record(monkeypatch, steps):
    """Record, in order, each lock step the close and the progress guard take, passing every call through."""

    def static(owner, name, label, keep=lambda args, kwargs: args):
        real = getattr(owner, name)

        def call(*args, **kwargs):
            steps.append((label, tuple(keep(args, kwargs))))
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, staticmethod(call))

    def locked_trip(owner, name, label):
        real = getattr(owner, name)

        def call(self, *args, **kwargs):
            if kwargs.get("lock"):
                steps.append((label, (int(args[0]),)))
            return real(self, *args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    static(BottleTrackingService, "_lock_delivery_persons", "delivery_persons", lambda a, k: [sorted(a[0])])
    static(StaffService, "anchor_driver_at_warehouse", "anchor", lambda a, k: [int(a[0])])
    static(BottleTrackingService, "crew_stock_block", "crew_stock_block", lambda a, k: [a[0].id])
    locked_trip(BottleTrackingService, "_get_open_session_or_raise", "trip")
