"""REAL POSTGRES: a driver's route row under its concurrent writers (route-engine audit 2026-12-12, batch 4:
B11, B12, B13, B24; docs/route_engine_audit_2026_12_12.md).

A route row has fast writers, the membership edits inside a status or assignment transaction (`drop_from_route`,
`splice_into_route`), and slow ones that measure with the routing provider for seconds before they write: a re-plan
(`RouteOptimizationService.optimize_for_driver`) and an admin's save in the dispatch map
(`RouteEditService.set_stop_order`). Before batch 4 a slow writer wrote from what it had read before the provider call:
a re-plan reverted an admin's save made meanwhile (B11) and wrote back a stop the driver had just delivered (B12), and
a save could resurrect a delivered stop (B13). Two re-plans of a driver with no route yet could each insert one (B24).

Now a slow writer measures holding nothing, then locks the row FOR UPDATE and checks that neither the row nor the
driver's active stops moved (`_claim_route`); a re-plan that finds them moved starts over, a save is refused (409
DISPATCH_ROUTE_STALE). A fast writer reads the row FOR UPDATE, so it never writes over a save from a stale copy. One
row per driver and day (`uq_delivery_routes_driver_route_date`).

`with_for_update` compiles to nothing on SQLite, so these run on a real, fully-migrated Postgres database (`pg_app`).
The interleavings are forced: one side is held inside its provider call (the patched distance matrix, the only
external I/O besides the Telegram push and Celery publishing, which are faked) or right after a named step
(`double_tap`), and the other side runs only then. Each side runs on its own thread, app context, session and
connection, as two gunicorn / Celery workers would.
"""

import threading
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from business_app.models.delivery import Delivery, DeliveryRoute
from business_app.services.maps_service import MapsService
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.utils.helpers import calculate_distance
from shared.enums import DeliveryStatus, UserRole, UserType
from tests.integration.driver_counter_builders import cash_delivered, cash_stop
from tests.integration.eta_plan_builders import locate, store_route
from tests.integration.pg_race_harness import (
    LOCK_WAIT_BOUND_S,
    admin_bearer,
    double_tap,
    finish,
    lock_waiters,
    make_user,
    start_thread,
    tables_waited_on,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import nineteen, trip, trip_category, trip_customer, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

SET_STOPS = "/api/v1/admin/dispatch/routes/{}/stops"
DRIVER_AT = (41.3050, 69.2700)
CASH = 30000  # the cash the driver types for stop A: 2 x 15 000


# --------------------------------------------------------------------------- #
# The world and the provider
# --------------------------------------------------------------------------- #


def _world(pg_db, *, with_route=True):
    """Dilshod on his open trip with three cash stops: A (he is at its door, 2 bottles), then B and C (picked up),
    his route today A, B, C, and a live position. The office's admin edits his route."""
    admin = make_user(pg_db, "+998901313001", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver = trip_driver(pg_db, "Dilshod", telegram_id="7313001")
    session = trip(pg_db, driver, bottles=10)
    water = nineteen(pg_db, trip_category(pg_db))
    a = cash_stop(pg_db, water, trip_customer(pg_db), driver, bottles=2, status=DeliveryStatus.ARRIVED, session=session)
    b = cash_stop(
        pg_db, water, trip_customer(pg_db), driver, bottles=1, status=DeliveryStatus.PICKED_UP, session=session
    )
    c = cash_stop(
        pg_db, water, trip_customer(pg_db), driver, bottles=1, status=DeliveryStatus.PICKED_UP, session=session
    )
    locate(pg_db, driver, DRIVER_AT, datetime.now(UTC))
    if with_route:
        store_route(pg_db, driver, [a.id, b.id, c.id], datetime.now(UTC))
    return dict(admin=admin, driver=driver, driver_id=driver.id, a=a.id, b=b.id, c=c.id)


class Provider:
    """The routing provider (`MapsService.get_distance_matrix`): straight-line km, 2 min per km. A call from a thread
    named in `hold` is held there, once per thread, until `release` is set: the slow writer is mid-measure."""

    def __init__(self, monkeypatch, hold=(), barrier=None):
        self.hold = set(hold)
        self.barrier = barrier
        self.held = {name: threading.Event() for name in self.hold}
        self.release = threading.Event()
        self.calls = []
        provider = self

        def matrix(_maps, points, traffic=True, use_cache=True):
            name = threading.current_thread().name
            provider.calls.append(name)
            if name in provider.hold:
                provider.hold.discard(name)
                provider.held[name].set()
                if provider.barrier is not None:
                    provider.barrier.wait(timeout=LOCK_WAIT_BOUND_S)
                assert provider.release.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the provider"
            cells = {}
            for i, (lat_i, lng_i) in enumerate(points):
                for j, (lat_j, lng_j) in enumerate(points):
                    km = 0.0 if i == j else calculate_distance(lat_i, lng_i, lat_j, lng_j) + 0.5
                    cells[(i, j)] = {"distance_km": km, "duration_minutes": km * 2.0}
            return cells, "osrm_selfhosted"

        monkeypatch.setattr(MapsService, "get_distance_matrix", matrix)

    def wait_held(self, name):
        assert self.held[name].wait(timeout=LOCK_WAIT_BOUND_S), f"{name} never reached the provider"


@pytest.fixture
def no_push(monkeypatch):
    """The Telegram route-card push of an admin's save (the bot webhook): recorded, never sent."""
    pushed = []
    monkeypatch.setattr(
        "business_app.services.route_edit_service.notify_route_updated",
        lambda driver_id, **kwargs: pushed.append((driver_id, kwargs)),
    )
    return pushed


def _replan(pg_app, driver_id, trigger, results, errors, name="replan"):
    """A Celery worker's re-plan of the driver (`optimize_driver_route_task` -> `optimize_for_driver`)."""

    def run():
        with pg_app.app_context():
            try:
                service = RouteOptimizationService()
                route = service.optimize_for_driver(driver_id, trigger=trigger)
                results[name] = (
                    None if route is None else route.id,
                    None if route is None else list(route.optimized_order or []),
                    service.last_skip_reason,
                )
            except Exception as exc:  # noqa: BLE001 -- named by the assertion that reads `errors`
                errors.append(f"{name}: {exc!r}")

    return threading.Thread(target=run, name=name)


def _admin_saves(admin, driver_id, order, expected):
    """The dispatch map's Save (`dispatchService.setStopOrder`): the order, no pins, the stops the screen showed."""
    headers = admin_bearer(admin)
    body = {"ordered_delivery_ids": list(order), "pinned": {}, "expected_delivery_ids": list(expected)}
    return lambda client: client.put(SET_STOPS.format(driver_id), json=body, headers=headers)


def _route_rows(pg_db, driver_id):
    pg_db.session.expire_all()
    return DeliveryRoute.query.filter_by(delivery_person_id=driver_id).all()


def _route(pg_db, driver_id):
    rows = _route_rows(pg_db, driver_id)
    assert len(rows) == 1, rows
    return rows[0]


# --------------------------------------------------------------------------- #
# B11: an admin's save made while a re-plan measures
# --------------------------------------------------------------------------- #


def test_a_replan_mid_measure_does_not_revert_an_admin_save(
    pg_app, pg_db, monkeypatch, enqueued, no_push  # noqa: F811 -- `enqueued` is the fixture
):
    """A re-plan of Dilshod's route (after a tap of his) is inside the provider call when the admin saves A, C, B in
    the dispatch map. The re-plan read an unlocked route; written as it was, it dropped the admin's lock and order.
    It now finds the route moved, starts over, and keeps the admin's order, re-measured, with the lock."""
    w = _world(pg_db)
    provider = Provider(monkeypatch, hold=["replan"])
    results, errors = {}, []
    replan = _replan(pg_app, w["driver_id"], "delivery", results, errors)
    replan.start()
    try:
        provider.wait_held("replan")
        with pg_app.app_context():
            saved = _admin_saves(w["admin"], w["driver_id"], [w["a"], w["c"], w["b"]], [w["a"], w["b"], w["c"]])(
                pg_app.test_client()
            )
        assert saved.status_code == 200, saved.get_json()
    finally:
        provider.release.set()
        finish(replan)
    assert errors == [], errors

    route = _route(pg_db, w["driver_id"])
    assert route.optimized_order == [w["a"], w["c"], w["b"]]
    assert (route.manual_override, route.overridden_by) == (True, w["admin"].id)
    # The re-plan started over on the saved route and wrote its own verdict onto it, without re-ordering it.
    assert results["replan"][1:] == ([w["a"], w["c"], w["b"]], None), results
    assert route.extra_data["materiality"]["trigger"] == "delivery"
    assert route.extra_data["metrics_stale"] is False


# --------------------------------------------------------------------------- #
# B12: a Delivered made while a re-plan measures
# --------------------------------------------------------------------------- #


def test_a_replan_mid_measure_does_not_write_back_a_delivered_stop(
    pg_app, pg_db, monkeypatch, enqueued, no_push  # noqa: F811 -- `enqueued` is the fixture
):
    """A re-plan of Dilshod's route is inside the provider call when he taps Delivered on A. The Delivered takes A off
    his route and commits; the re-plan, written as it read, put A back. It now starts over without A."""
    w = _world(pg_db)
    provider = Provider(monkeypatch, hold=["replan"])
    results, errors = {}, []
    replan = _replan(pg_app, w["driver_id"], "location_update", results, errors)
    replan.start()
    try:
        provider.wait_held("replan")
        with pg_app.app_context():
            delivered = cash_delivered(w["driver"], w["a"], CASH)(pg_app.test_client())
        assert delivered.status_code == 200, delivered.get_json()
    finally:
        provider.release.set()
        finish(replan)
    assert errors == [], errors

    route = _route(pg_db, w["driver_id"])
    assert sorted(route.optimized_order) == sorted([w["b"], w["c"]])
    assert w["a"] not in [leg["delivery_id"] for leg in route.extra_data.get("legs") or []]
    assert pg_db.session.get(Delivery, w["a"]).status == DeliveryStatus.DELIVERED
    assert sorted(results["replan"][1]) == sorted([w["b"], w["c"]]), results


# --------------------------------------------------------------------------- #
# B13: an admin's save measures holding nothing
# --------------------------------------------------------------------------- #


def test_an_admin_save_mid_measure_neither_blocks_a_delivered_nor_resurrects_it(
    pg_app, pg_db, monkeypatch, enqueued, no_push  # noqa: F811 -- `enqueued` is the fixture
):
    """The admin saves A, C, B; the save is inside its provider call when Dilshod taps Delivered on A. The Delivered
    must not wait on the route row (the save holds no lock across the provider), and the save, once measured, finds A
    gone and is refused rather than putting A back."""
    w = _world(pg_db)
    provider = Provider(monkeypatch, hold=["save"])
    answers, errors = {}, []
    save = start_thread(
        "save",
        pg_app,
        _admin_saves(w["admin"], w["driver_id"], [w["a"], w["c"], w["b"]], [w["a"], w["b"], w["c"]]),
        answers,
        errors,
    )
    delivered = start_thread("delivered", pg_app, cash_delivered(w["driver"], w["a"], CASH), answers, errors)
    save.start()
    try:
        provider.wait_held("save")
        delivered.start()
        delivered.join(timeout=LOCK_WAIT_BOUND_S)
        assert not delivered.is_alive(), f"the Delivered is stuck behind the save: waiters={lock_waiters(pg_db)}"
    finally:
        provider.release.set()
        finish(save, delivered)
    assert errors == [], errors

    assert answers["delivered"][0] == 200, answers
    status, body = answers["save"]
    assert (status, body["error_code"]) == (409, "DISPATCH_ROUTE_STALE"), answers
    assert sorted(body["data"]["current_delivery_ids"]) == sorted([w["b"], w["c"]])
    route = _route(pg_db, w["driver_id"])
    assert route.optimized_order == [w["b"], w["c"]]
    assert route.manual_override is False


# --------------------------------------------------------------------------- #
# A Delivered's drop and an admin's save on one route row
# --------------------------------------------------------------------------- #


def test_an_admin_save_waits_for_a_delivered_holding_the_route_row(
    pg_app, pg_db, monkeypatch, enqueued, no_push  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod's Delivered of A is held right after it took A off his route, holding the route row, uncommitted. The
    admin's save of A, C, B (checked against the stops as they were, A still active) measures, then waits on that
    row; once the Delivered commits it re-reads the row and the stops, finds A gone and is refused. Nothing writes
    over the other from a stale copy: the route is B, C and A is not resurrected."""
    w = _world(pg_db)
    Provider(monkeypatch)
    waited = []

    delivered, saved = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=RouteOptimizationService,
        held_method="drop_from_route",
        first_tap=cash_delivered(w["driver"], w["a"], CASH),
        second_tap=_admin_saves(w["admin"], w["driver_id"], [w["a"], w["c"], w["b"]], [w["a"], w["b"], w["c"]]),
        on_waiter_seen=lambda db: waited.append(tables_waited_on(db)),
    )

    assert delivered[0] == 200, delivered
    assert (saved[0], saved[1]["error_code"]) == (409, "DISPATCH_ROUTE_STALE"), saved
    assert waited == [["delivery_routes"]]
    route = _route(pg_db, w["driver_id"])
    assert route.optimized_order == [w["b"], w["c"]]
    assert route.manual_override is False


# --------------------------------------------------------------------------- #
# B24: one route row per driver and day
# --------------------------------------------------------------------------- #


def test_two_replans_of_a_driver_with_no_route_make_one_row(
    pg_app, pg_db, monkeypatch, enqueued, no_push  # noqa: F811 -- `enqueued` is the fixture
):
    """Dilshod has no route yet today. Two re-plans run side by side and both reach the provider before either
    writes; each found no row, and each inserted one. Now the second insert meets the unique index, starts over on
    the row the first wrote, and both answer with that one row."""
    w = _world(pg_db, with_route=False)
    provider = Provider(monkeypatch, hold=["first", "second"], barrier=threading.Barrier(2))
    results, errors = {}, []
    first = _replan(pg_app, w["driver_id"], "accept", results, errors, name="first")
    second = _replan(pg_app, w["driver_id"], "accept", results, errors, name="second")
    first.start()
    second.start()
    try:
        provider.wait_held("first")
        provider.wait_held("second")
    finally:
        provider.release.set()
        finish(first, second)
    assert errors == [], errors

    rows = _route_rows(pg_db, w["driver_id"])
    assert len(rows) == 1, [(row.id, row.route_date) for row in rows]
    assert results["first"][0] == results["second"][0] == rows[0].id, results
    assert sorted(rows[0].optimized_order) == sorted([w["a"], w["b"], w["c"]])


def test_the_route_table_holds_one_row_per_driver_and_day(pg_db):
    """The index behind the test above, as the migration chain builds it."""
    with pg_db.engine.connect() as connection:
        indexdef = connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE tablename = 'delivery_routes' AND indexname = 'uq_delivery_routes_driver_route_date'"
            )
        ).scalar_one()
    assert indexdef.startswith("CREATE UNIQUE INDEX")
    assert "(delivery_person_id, route_date)" in indexdef


# --------------------------------------------------------------------------- #
# Two route rows in one transaction: THE order is ascending driver id (`lock_routes`)
# --------------------------------------------------------------------------- #


class _Answered:
    """A service call's outcome in the shape `start_thread` records."""

    status_code = 200

    def get_json(self):
        return {}


def test_a_pin_move_and_a_reassignment_between_its_drivers_queue_instead_of_deadlocking(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811 -- `enqueued` is the fixture
):
    """One address, two open orders on it: Dilshod's and Aziz's. The admin moves its pin: the move writes each order's
    driver's route row (stale figures) in order-id order, Dilshod's first. Meanwhile the admin reassigns another of
    Aziz's stops to Dilshod: the losing route row (Aziz's), then the gaining one (Dilshod's). Each held one row and
    asked for the other's: 40P01. Both now lock the two rows in driver-id order before writing either, so the
    reassignment waits on a route row and both go through."""
    from business_app.models.order import Order
    from business_app.models.user import UserAddress
    from business_app.services.address_pin_service import AddressPinService
    from business_app.services.order_address_change_service import OrderAddressChangeService

    Provider(monkeypatch)
    monkeypatch.setattr("business_app.utils.bot_webhook.notify_route_updated", lambda *a, **k: True)
    admin = make_user(pg_db, "+998901313009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    water = nineteen(pg_db, trip_category(pg_db))
    dilshod = trip_driver(pg_db, "Dilshod", telegram_id="7313009")
    aziz = trip_driver(pg_db, "Aziz", telegram_id="7313010")
    assert dilshod.id < aziz.id
    trips = {driver.id: trip(pg_db, driver, bottles=10) for driver in (dilshod, aziz)}
    shared_d = cash_stop(
        pg_db, water, trip_customer(pg_db), dilshod, bottles=1, status=DeliveryStatus.ASSIGNED, session=trips[dilshod.id]
    )
    shared_a = cash_stop(
        pg_db, water, trip_customer(pg_db), aziz, bottles=1, status=DeliveryStatus.ASSIGNED, session=trips[aziz.id]
    )
    moving = cash_stop(
        pg_db, water, trip_customer(pg_db), aziz, bottles=1, status=DeliveryStatus.ASSIGNED, session=trips[aziz.id]
    )
    address_id = pg_db.session.get(Order, shared_d.order_id).delivery_address_id
    pg_db.session.get(Order, shared_a.order_id).delivery_address_id = address_id
    pg_db.session.commit()
    for driver in (dilshod, aziz):
        locate(pg_db, driver, DRIVER_AT, datetime.now(UTC))
    store_route(pg_db, dilshod, [shared_d.id], datetime.now(UTC))
    store_route(pg_db, aziz, [shared_a.id, moving.id], datetime.now(UTC))

    def moves_the_pin(_client):
        AddressPinService.apply_pin_change(
            pg_db.session.get(UserAddress, address_id),
            {"latitude": 41.3120, "longitude": 69.2810},
            actor=pg_db.session.get(type(admin), admin.id),
            customer_rules=False,
        )
        return _Answered()

    reassign_to_dilshod = {"new_delivery_person_id": dilshod.id}
    headers = admin_bearer(admin)

    moved, reassigned = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=OrderAddressChangeService,
        held_method="destination_changed",
        first_tap=moves_the_pin,
        second_tap=lambda client: client.put(
            f"/api/v1/admin/staff/delivery/reassign/{moving.id}", json=reassign_to_dilshod, headers=headers
        ),
    )

    assert moved[0] == 200, moved
    assert reassigned[0] == 200, reassigned
    pg_db.session.expire_all()
    assert pg_db.session.get(Delivery, moving.id).delivery_person_id == dilshod.id
    assert moving.id not in (_route(pg_db, aziz.id).optimized_order or [])
