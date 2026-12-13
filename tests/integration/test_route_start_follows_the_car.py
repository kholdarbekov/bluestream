"""A driver's route starts where the customer ETA's car stands (route-engine audit 2026-12-12, D2), through the real doors.

The staff bot's taps, with the bodies it sends: share a location (POST /staff/delivery/me/location), Optimize
(POST /staff/delivery/optimize-route), load bottles (POST /staff/bottles/session/open); then the read the dispatch
page makes (GET /admin/dispatch/snapshot). Only external I/O is faked: the distance matrix and Celery publishing.

Before D2 the route started from the shared location at once, and, with none fresh, from the start of the driver's
newest route row of ANY day. Now: a driver who has not loaded today leaves from the depot, wherever they are (the ETA
plan's R4); once loaded, a position shared after the load is where the route starts.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app import db
from business_app.models.delivery import DeliveryRoute
from business_app.services.route_optimization_service import RouteOptimizationService
from shared.enums import DeliveryStatus
from tests.integration.test_dispatch_locked_route_follows_driver import _stop
from tests.integration.test_driver_warehouse_anchor import (  # noqa: F401  fixtures
    LOCATION_URL,
    OPEN_URL,
    WAREHOUSE_LAT,
    WAREHOUSE_LNG,
    driver_person_without_location,
    warehouse_coords,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

OPTIMIZE = "/api/v1/staff/delivery/optimize-route"
SNAPSHOT = "/api/v1/admin/dispatch/snapshot"

HOME = (41.3500, 69.3000)
PETROL_STATION = (41.3600, 69.3100)
OLD_ROUTE_START = (41.2000, 69.1000)
DOOR_A = (41.3111, 69.2797)
DOOR_B = (41.3300, 69.3000)


def _matrix(_maps, points, traffic=True, use_cache=True):
    n = len(points)
    return {
        (i, j): ({"distance_km": 0.0, "duration_minutes": 0.0} if i == j else {"distance_km": 2.0, "duration_minutes": 5.0})
        for i in range(n)
        for j in range(n)
    }, "osrm_selfhosted"


def _board_start(client, headers, driver_id):
    response = client.get(SNAPSHOT, headers=headers)
    assert response.status_code == 200, response.get_json()
    [route] = [r for r in response.get_json()["data"]["routes"] if r["driver_id"] == driver_id]
    return pytest.approx(route["start_lat"]), pytest.approx(route["start_lng"])


def _start_source(driver_id):
    db.session.expire_all()
    return (RouteOptimizationService().current_route(driver_id).extra_data or {}).get("start_source")


def _share(client, headers, point):
    response = client.post(LOCATION_URL, json={"latitude": point[0], "longitude": point[1]}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def _optimize(client, headers):
    response = client.post(OPTIMIZE, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)


def test_the_route_leaves_the_depot_until_the_driver_loads_then_starts_where_they_are(
    app,
    client,
    sample_user,
    delivery_driver,
    driver_person_without_location,  # noqa: F811
    driver_auth_headers,
    admin_claim_headers,
    warehouse_coords,  # noqa: F811
    enqueued,  # noqa: F811
):
    driver = delivery_driver
    _stop(sample_user, driver, DOOR_A, DeliveryStatus.ASSIGNED)
    _stop(sample_user, driver, DOOR_B, DeliveryStatus.ASSIGNED)
    # Yesterday's route row, from somewhere else entirely: the old 'depot' tier started today's route here.
    db.session.add(
        DeliveryRoute(
            name="yesterday",
            delivery_person_id=driver.id,
            start_location_lat=OLD_ROUTE_START[0],
            start_location_lng=OLD_ROUTE_START[1],
            route_date=datetime.now(timezone.utc) - timedelta(days=1),
            optimized_order=[],
        )
    )
    db.session.commit()

    with patch("business_app.services.maps_service.MapsService.get_distance_matrix", _matrix):
        # At home, not loaded yet: the route leaves from the depot.
        _share(client, driver_auth_headers, HOME)
        _optimize(client, driver_auth_headers)
        assert _board_start(client, admin_claim_headers, driver.id) == (WAREHOUSE_LAT, WAREHOUSE_LNG)
        assert _start_source(driver.id) == "warehouse"

        # Loaded at the depot: still leaving from it.
        loaded = client.post(OPEN_URL, json={"bottles_loaded": 20}, headers=driver_auth_headers)
        assert loaded.status_code == 201, loaded.get_data(as_text=True)
        _optimize(client, driver_auth_headers)
        assert _board_start(client, admin_claim_headers, driver.id) == (WAREHOUSE_LAT, WAREHOUSE_LNG)

        # Drove off and shared from a petrol station before any tap: the route starts there.
        _share(client, driver_auth_headers, PETROL_STATION)
        _optimize(client, driver_auth_headers)
        assert _board_start(client, admin_claim_headers, driver.id) == PETROL_STATION
        assert _start_source(driver.id) == "driver_live"
