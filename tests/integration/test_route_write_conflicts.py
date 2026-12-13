"""A slow route writer never writes over what changed while it measured (route audit 2026-12-12, batch 4).

A re-plan, a re-measure and the dispatch map's Save all measure first (seconds of provider calls) and write after.
Each now re-reads the route row and the driver's stops under the row's lock before writing (`_claim_route`): a
re-plan or a re-measure whose inputs moved starts over, a Save whose stops moved is refused. Re-plans of one driver
take turns (`route_replan_turn`), so a request made while one runs is folded into one more run after it.

The SQLite lane forces each interleaving by doing the other side's work inside the faked provider call, through the
door the client uses. tests/integration/test_route_write_races_pg_e2e.py runs the same races on Postgres, with real
row locks and two connections. Only external I/O is faked: the distance matrix, the geocoder, the bot webhooks.
"""

from datetime import timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy.exc import IntegrityError

from business_app import db, redis_client
from business_app.models.delivery import Delivery, DeliveryRoute
from business_app.models.user import UserAddress
from business_app.services.address_pin_service import AddressPinService
from business_app.services.route_optimization_service import (
    ROUTE_WRITE_ATTEMPTS,
    RouteOptimizationService,
    _driver_day_start_utc,
)
from business_app.tasks.delivery_tasks import optimize_driver_route_task
from shared.redis_keyspace import RedisKeyspace
from tests.integration.test_admin_order_reschedule import rostered_driver  # noqa: F401  fixture
from tests.integration.test_dispatch_locked_route_follows_driver import (  # noqa: F401  `day` is a fixture
    STOPS,
    day,
)

RESET = "/api/v1/admin/dispatch/routes/{}/reoptimize"
MOVED_DOOR_B = (41.3330, 69.3040)  # about 400 m from DOOR_B
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_route_lifecycle_replans import (  # noqa: F401  `replans` is a fixture
    ORDER_STATUS,
    _road_matrix,
    _route,
    _save,
    _tap,
    replans,
)

pytestmark = pytest.mark.integration

MATRIX = "business_app.services.maps_service.MapsService.get_distance_matrix"
GEOCODE = "business_app.services.maps_service.MapsService.geocode_address"
PINNED_DOOR = (41.3000, 69.2600)


class _Meanwhile:
    """The faked provider: `act()` runs once, inside the matrix call number `at`, as the other side of the race."""

    def __init__(self, act, at=1):
        self.act, self.at, self.calls = act, at, 0

    def __call__(self, points, traffic=True, use_cache=True):  # patched on the class: an instance is not bound
        self.calls += 1
        if self.calls == self.at:
            self.act()
        return _road_matrix(None, points)


def _orders_page_delivered(client, headers, delivery_id):
    """The Orders page's status change: the stop leaves without the route row being written (only a re-plan is
    queued)."""
    order_id = db.session.get(Delivery, delivery_id).order_id
    response = client.put(ORDER_STATUS.format(order_id), json={"status": "delivered"}, headers=headers)
    assert response.status_code == 200, response.get_json()


def test_an_admin_save_made_while_a_replan_measures_is_kept(client, admin_claim_headers, admin_user, day):
    """B11: the re-plan used to write its own order over the save and drop the lock."""
    driver, a, b, c = day
    provider = _Meanwhile(lambda: _save(client, admin_claim_headers, driver.id, [a, c, b]))

    with patch(MATRIX, provider), patch("business_app.utils.bot_webhook.notify_route_updated"), patch(
        "business_app.services.route_edit_service.notify_route_updated"
    ):
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result["optimized"] is True
    route = _route(driver.id)
    assert route.optimized_order == [a, c, b]
    assert route.manual_override is True
    assert route.overridden_by == admin_user.id
    assert route.extra_data["metrics_stale"] is False
    assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [a, c, b]


def test_a_stop_delivered_from_the_orders_page_while_a_replan_measures_is_not_written_back(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    """B12, in its hardest form: the Orders page never writes the route row, so only the re-read of the driver's
    stops under the lock can tell. The Orders page's own re-plan, published while this one held the driver's turn,
    is parked and runs once after it, naming the stop."""
    driver, a, b, c = day
    provider = _Meanwhile(lambda: _orders_page_delivered(client, admin_claim_headers, a))

    with patch(MATRIX, provider):
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result["optimized"] is True
    assert result["delivery_count"] == 2  # this run's own write, before the parked re-plan ran
    route = _route(driver.id)
    assert a not in route.optimized_order
    assert sorted(route.optimized_order) == sorted([b, c])
    # Published during the run, the Orders page's re-plan was parked, not run beside it; the one re-plan published
    # on release took it.
    assert replans.ran == [(driver.id, "admin_delivered", [a]), (driver.id, "replan_drain")]
    named = [call.kwargs.get("delivery_id") for call in replans.replan_pushes.call_args_list]
    assert named == [None, a]  # this run's push, then the parked request's, naming the stop
    assert replans.replan_pushes.call_args_list[1].kwargs["trigger"] == "admin_delivered"
    assert not redis_client.exists(RedisKeyspace.route_replan_turn(driver.id))


def test_a_route_that_keeps_moving_is_left_to_the_next_trigger(day):
    """Every attempt finds the route changed under it; after ROUTE_WRITE_ATTEMPTS the re-plan writes nothing and
    pushes nothing."""
    driver, a, b, c = day
    bumps = []

    def move_the_route():
        route = DeliveryRoute.query.filter_by(delivery_person_id=driver.id).one()
        bumps.append(len(bumps))
        route.pinned_stops = {str(b): len(bumps)}
        db.session.commit()

    class _AlwaysMoving(_Meanwhile):
        def __call__(self, points, traffic=True, use_cache=True):
            move_the_route()
            return _road_matrix(None, points)

    with patch(MATRIX, _AlwaysMoving(None)), patch("business_app.utils.bot_webhook.notify_route_updated") as pushes:
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result == {"optimized": False, "reason": "route_moved"}
    pushes.assert_not_called()
    route = _route(driver.id)
    assert route.optimized_order == [a, b, c]  # untouched: nothing was written
    assert len(bumps) >= ROUTE_WRITE_ATTEMPTS


def test_a_save_whose_stop_was_delivered_while_it_measured_is_refused(client, admin_claim_headers, day, replans):  # noqa: F811
    """B13: the Save checked the stops only before its provider call, so a Delivered landing during it was written
    back as a stop. Now it is re-checked under the row lock and the Save answers as a stale screen does."""
    driver, a, b, c = day
    provider = _Meanwhile(lambda: _orders_page_delivered(client, admin_claim_headers, a))

    with patch(MATRIX, provider):
        response = client.put(
            STOPS.format(driver.id),
            json={"ordered_delivery_ids": [a, c, b], "pinned": {}, "expected_delivery_ids": [a, b, c]},
            headers=admin_claim_headers,
        )

    assert response.status_code == 409, response.get_json()
    body = response.get_json()
    assert body["error_code"] == "DISPATCH_ROUTE_STALE"
    assert sorted(body["data"]["current_delivery_ids"]) == sorted([b, c])
    route = _route(driver.id)
    assert a not in route.optimized_order
    assert route.manual_override is False  # the save did not land


def test_a_remeasure_follows_the_order_saved_while_it_measured(client, admin_claim_headers, day):
    """The cancel's silent card refresh re-measures the route; an admin save during it is measured, not overwritten
    with figures of the old order."""
    driver, a, b, c = day
    provider = _Meanwhile(lambda: _save(client, admin_claim_headers, driver.id, [a, c, b]))

    with patch(MATRIX, provider), patch("business_app.services.route_edit_service.notify_route_updated"):
        route = RouteOptimizationService().remeasure_current_route(driver.id)

    assert route is not None
    route = _route(driver.id)
    assert route.optimized_order == [a, c, b]
    assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [a, c, b]
    assert route.extra_data["metrics_stale"] is False


def test_geocoding_never_overwrites_a_pin_set_while_it_looked_the_address_up(day):
    """B13 (geocoding): every lookup is made before any row is written, and the write fills only an address that
    still has no coordinates."""
    driver, a, b, c = day
    address = db.session.get(Delivery, c).order.delivery_address
    address.latitude = address.longitude = None
    db.session.commit()
    address_id = address.id

    def lookup(maps, address, city="Tashkent", **kwargs):
        # The admin pins the door on the map while the geocoder answers.
        db.session.get(UserAddress, address_id).latitude = PINNED_DOOR[0]
        db.session.get(UserAddress, address_id).longitude = PINNED_DOOR[1]
        db.session.commit()
        return {"latitude": 41.0, "longitude": 69.0}

    with patch(GEOCODE, lookup), patch(MATRIX, _road_matrix), patch("business_app.utils.bot_webhook.notify_route_updated"):
        optimize_driver_route_task.run(driver.id, "delivery")

    db.session.expire_all()
    pinned = db.session.get(UserAddress, address_id)
    assert (pinned.latitude, pinned.longitude) == PINNED_DOOR


def test_a_route_row_created_while_a_first_replan_measures_is_reused(day):
    """B24: a driver with no route yet gets exactly one row, even when two first re-plans overlap."""
    driver, a, b, c = day
    DeliveryRoute.query.filter_by(delivery_person_id=driver.id).delete()
    db.session.commit()

    def the_other_replan_creates_it():
        db.session.add(DeliveryRoute(
            name="Auto route", delivery_person_id=driver.id, start_location_lat=41.3, start_location_lng=69.27,
            route_date=_driver_day_start_utc(), optimized_order=[b, a, c],
        ))
        db.session.commit()

    with patch(MATRIX, _Meanwhile(the_other_replan_creates_it)), patch(
        "business_app.utils.bot_webhook.notify_route_updated"
    ):
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result["optimized"] is True
    rows = DeliveryRoute.query.filter_by(delivery_person_id=driver.id).all()
    assert len(rows) == 1
    assert sorted(rows[0].optimized_order) == sorted([a, b, c])
    assert rows[0].extra_data["trigger"] == "delivery"


def test_a_driver_has_one_route_row_per_day(rostered_driver):  # noqa: F811
    day_start = _driver_day_start_utc()
    for _ in range(2):
        db.session.add(DeliveryRoute(
            name="Auto route", delivery_person_id=rostered_driver.id, start_location_lat=41.3,
            start_location_lng=69.27, route_date=day_start,
        ))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    # Another day is another row.
    db.session.add(DeliveryRoute(
        name="Auto route", delivery_person_id=rostered_driver.id, start_location_lat=41.3, start_location_lng=69.27,
        route_date=day_start - timedelta(days=1),
    ))
    db.session.add(DeliveryRoute(
        name="Auto route", delivery_person_id=rostered_driver.id, start_location_lat=41.3, start_location_lng=69.27,
        route_date=day_start,
    ))
    db.session.commit()


@pytest.mark.parametrize(
    "method, path, expected",
    [
        ("post", "/api/v1/admin/delivery-routes", 405),  # the list GET stays on this path
        ("put", "/api/v1/admin/delivery-routes/1", 405),  # the detail GET stays on this path
        ("put", "/api/v1/admin/delivery-routes/1/status", 404),  # no rule left at all
        ("delete", "/api/v1/admin/delivery-routes/1", 405),  # a restored handler would answer 404 (no row 1)
    ],
)
def test_the_legacy_route_writers_are_gone(client, admin_claim_headers, method, path, expected):
    """D10: nothing called them, and they wrote route rows outside every invariant above."""
    response = getattr(client, method)(path, json={}, headers=admin_claim_headers)
    assert response.status_code == expected


def test_the_legacy_route_readers_stay(client, admin_claim_headers):
    assert client.get("/api/v1/admin/delivery-routes", headers=admin_claim_headers).status_code == 200


def test_route_row_day_start_matches_what_the_reader_reads(day):
    """The row the optimiser creates is the one `current_route` returns for today."""
    driver = day[0]
    DeliveryRoute.query.filter_by(delivery_person_id=driver.id).delete()
    db.session.commit()
    with patch(MATRIX, _road_matrix), patch("business_app.utils.bot_webhook.notify_route_updated"):
        optimize_driver_route_task.run(driver.id, "delivery")
    route = RouteOptimizationService().current_route(driver.id)
    assert route is not None
    assert route.route_date.replace(tzinfo=timezone.utc) == _driver_day_start_utc().replace(tzinfo=timezone.utc)


def test_a_pin_moved_while_a_replan_measures_is_measured_from_the_new_door(day, admin_user, address_fanout):  # noqa: F811
    """The move changes no stop and no order, only where one stop is; it flags the figures stale. The re-plan that
    read the old door sees the flag under the lock and measures again, instead of writing old-door figures as
    fresh over it."""
    driver, a, b, c = day
    address_id = db.session.get(Delivery, b).order.delivery_address_id
    seen_points = []

    def provider(maps, points, traffic=True, use_cache=True):  # a function patched on the class is bound
        seen_points.append([tuple(point) for point in points])
        if len(seen_points) == 1:
            AddressPinService.apply_pin_change(
                db.session.get(UserAddress, address_id),
                {"latitude": MOVED_DOOR_B[0], "longitude": MOVED_DOOR_B[1]},
                actor=admin_user,
                customer_rules=False,
            )
        return _road_matrix(None, points)

    with patch(MATRIX, provider), patch("business_app.utils.bot_webhook.notify_route_updated"):
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result["optimized"] is True
    assert MOVED_DOOR_B not in seen_points[0]
    assert any(MOVED_DOOR_B in points for points in seen_points[1:])  # measured again, from the new door
    route = _route(driver.id)
    assert route.extra_data["metrics_stale"] is False
    assert [call["trigger"] for call in address_fanout.calls["optimize"]] == ["address_change"]


def test_a_save_made_while_the_driver_sets_off_to_another_stop_is_refused(
    app, client, admin_claim_headers, day, monkeypatch
):
    """D3 under the lock: the save led with the stop he was at; he set off to another while it measured."""
    driver, a, b, c = day
    monkeypatch.setattr(optimize_driver_route_task, "delay", lambda *args, **kwargs: None)

    def sets_off_to_c():
        _tap(client, app, driver, c, "picked_up")
        _tap(client, app, driver, c, "in_transit")

    _orders_page_delivered(client, admin_claim_headers, a)
    _tap(client, app, driver, b, "picked_up")
    _tap(client, app, driver, b, "in_transit")  # he is driving to B

    with patch(MATRIX, _Meanwhile(sets_off_to_c)):
        response = client.put(
            STOPS.format(driver.id),
            json={"ordered_delivery_ids": [b, c], "pinned": {}, "expected_delivery_ids": [b, c]},
            headers=admin_claim_headers,
        )

    assert response.status_code == 409, response.get_json()
    assert response.get_json()["error_code"] == "DISPATCH_ROUTE_STALE"
    assert _route(driver.id).manual_override is False


def test_reset_to_optimal_drops_the_lock_even_with_no_stop_to_solve(client, admin_claim_headers, day):
    """'Reset to optimal' used to drop the lock before anything else; it now does so with the solve, so a route
    whose stops all lack coordinates must still lose it."""
    driver, a, b, c = day
    with patch(MATRIX, _road_matrix), patch("business_app.services.route_edit_service.notify_route_updated"):
        _save(client, admin_claim_headers, driver.id, [a, c, b], pinned={str(c): 1})
    for delivery_id in (a, b, c):
        address = db.session.get(Delivery, delivery_id).order.delivery_address
        address.latitude = address.longitude = None
    db.session.commit()

    with patch(GEOCODE, side_effect=RuntimeError("geocoder down")), patch(
        "business_app.services.route_edit_service.notify_route_updated"
    ):
        response = client.post(RESET.format(driver.id), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    route = _route(driver.id)
    assert route.manual_override is False
    assert route.pinned_stops == {}
    assert route.overridden_by is None


def test_a_first_replan_that_loses_the_insert_race_starts_over_on_the_other_row(day):
    """B24: the unique index, not the version check, turns a colliding first insert into a retry. The other
    re-plan's row lands after this one's version check passed and before its insert."""
    driver, a, b, c = day
    DeliveryRoute.query.filter_by(delivery_person_id=driver.id).delete()
    db.session.commit()
    original_claim = RouteOptimizationService._claim_route
    armed = [True]

    def claim_then_lose_the_insert_race(self, driver_id, seen):
        route = original_claim(self, driver_id, seen)
        if armed and armed.pop():
            assert route is None  # the version check passed: no row yet
            db.session.add(DeliveryRoute(
                name="Auto route", delivery_person_id=driver_id, start_location_lat=41.3, start_location_lng=69.27,
                route_date=_driver_day_start_utc(), optimized_order=[b, a, c],
            ))
            db.session.commit()
        return route

    with patch.object(RouteOptimizationService, "_claim_route", claim_then_lose_the_insert_race), patch(
        MATRIX, _road_matrix
    ), patch("business_app.utils.bot_webhook.notify_route_updated"):
        result = optimize_driver_route_task.run(driver.id, "delivery")

    assert result["optimized"] is True
    rows = DeliveryRoute.query.filter_by(delivery_person_id=driver.id).all()
    assert len(rows) == 1
    assert rows[0].extra_data["trigger"] == "delivery"  # the retry wrote onto the other re-plan's row
