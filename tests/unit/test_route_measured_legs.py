"""Per-stop legs are the route's own measurement (owner report 2026-12-12).

The dispatch panel's "31.3 km · 39 min" above each stop used to come from the polyline endpoint: a separate (paid)
provider call measured from the route's stored start, re-fetched only when the stops changed. It now comes from the
same matrix measurement as the header totals, taken from the driver's position, stored on the route row
(`extra_data["legs"]`) by the one metrics writer and published on the snapshot. These pin what each leg means.
"""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from business_app.models.delivery import DeliveryRoute
from shared.enums import DeliveryStatus
from business_app.services.dispatch_service import DispatchService
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.tasks.delivery_tasks import refresh_driver_route_card_task
from business_app.utils.helpers import calculate_distance
from tests.unit.test_committed_anchor import (  # noqa: F401  fixtures
    _haversine_matrix_capture,
    _make_delivery,
    _start_history,
    customer,
    driver,
)

pytestmark = [pytest.mark.unit, pytest.mark.delivery]

DRIVER_AT = (41.3000, 69.2500)  # the `driver` fixture's position


def _km(a, b):
    return calculate_distance(a[0], a[1], b[0], b[1])


def test_a_solve_publishes_one_leg_per_stop_in_the_published_order(app, db, driver, customer, monkeypatch):
    near = _make_delivery(db, customer.id, driver.id, "ORD-LEG-N", 41.302, 69.252, DeliveryStatus.ASSIGNED)
    far = _make_delivery(db, customer.id, driver.id, "ORD-LEG-F", 41.330, 69.300, DeliveryStatus.ASSIGNED)
    monkeypatch.setattr(
        "business_app.services.maps_service.MapsService.get_distance_matrix", _haversine_matrix_capture([])
    )

    with app.app_context():
        route = RouteOptimizationService().optimize_for_driver(driver.id, trigger="auto")

        assert route.optimized_order == [near.id, far.id]
        legs = route.extra_data["legs"]
        assert [leg["delivery_id"] for leg in legs] == [near.id, far.id]
        assert [leg["from_delivery_id"] for leg in legs] == [None, near.id]
        assert legs[0]["distance_km"] == pytest.approx(_km(DRIVER_AT, (41.302, 69.252)))
        assert legs[1]["distance_km"] == pytest.approx(_km((41.302, 69.252), (41.330, 69.300)))
        # The header is these hops plus the flat per-stop service time — one measurement, two views.
        assert route.total_distance_km == pytest.approx(sum(leg["distance_km"] for leg in legs))


def test_an_anchored_solve_starts_its_legs_at_the_driver_not_at_the_committed_door(
    app, db, driver, customer, monkeypatch
):
    """The anchored tail matrix starts AT the committed stop's door, so its first hop is ~0 km; the driver's real
    drive to that stop is the separately priced driver -> committed leg."""
    committed = _make_delivery(db, customer.id, driver.id, "ORD-LEG-C", 41.300, 69.330, DeliveryStatus.IN_TRANSIT)
    _start_history(db, committed, datetime.now(UTC))
    tail = _make_delivery(db, customer.id, driver.id, "ORD-LEG-T", 41.305, 69.335, DeliveryStatus.ASSIGNED)
    monkeypatch.setattr(
        "business_app.services.maps_service.MapsService.get_distance_matrix", _haversine_matrix_capture([])
    )

    with app.app_context():
        route = RouteOptimizationService().optimize_for_driver(driver.id, trigger="auto")

        legs = route.extra_data["legs"]
        assert [leg["delivery_id"] for leg in legs] == [committed.id, tail.id]
        # The driver's own leg leaves the driver (None); the tail's hop leaves the committed door.
        assert [leg["from_delivery_id"] for leg in legs] == [None, committed.id]
        assert legs[0]["distance_km"] == pytest.approx(_km(DRIVER_AT, (41.300, 69.330)))
        assert legs[1]["distance_km"] == pytest.approx(_km((41.300, 69.330), (41.305, 69.335)))


def test_the_snapshot_publishes_the_routes_legs(app, db, driver, customer, monkeypatch):
    stop = _make_delivery(db, customer.id, driver.id, "ORD-LEG-S", 41.302, 69.252, DeliveryStatus.ASSIGNED)
    monkeypatch.setattr(
        "business_app.services.maps_service.MapsService.get_distance_matrix", _haversine_matrix_capture([])
    )

    with app.app_context():
        RouteOptimizationService().optimize_for_driver(driver.id, trigger="auto")
        [board] = [r for r in DispatchService.get_snapshot(DispatchService.today())["routes"]
                   if r["driver_id"] == driver.id]

        assert [leg["delivery_id"] for leg in board["legs"]] == [stop.id]
        assert board["legs"][0]["distance_km"] == pytest.approx(_km(DRIVER_AT, (41.302, 69.252)))


def test_a_cancel_refresh_remeasures_the_stops_left_without_reordering_them(app, db, driver, customer, monkeypatch):
    """An order cancel drops its stop and only redraws the card (owner 2026-10-22: it re-solves nothing). The
    figures it left stale are re-measured there, so the driver's finish time does not vanish until his next tap."""
    first = _make_delivery(db, customer.id, driver.id, "ORD-LEG-X1", 41.330, 69.300, DeliveryStatus.ASSIGNED)
    second = _make_delivery(db, customer.id, driver.id, "ORD-LEG-X2", 41.302, 69.252, DeliveryStatus.ASSIGNED)
    cancelled = _make_delivery(db, customer.id, driver.id, "ORD-LEG-X3", 41.310, 69.260, DeliveryStatus.ASSIGNED)
    with app.app_context():
        db.session.add(DeliveryRoute(
            name="r", delivery_person_id=driver.id, start_location_lat=41.2, start_location_lng=69.1,
            route_date=datetime.now(UTC), optimized_order=[first.id, cancelled.id, second.id],
            total_distance_km=99.0, estimated_duration_minutes=300,
        ))
        db.session.commit()
        cancelled = db.session.get(type(cancelled), cancelled.id)
        cancelled.status = DeliveryStatus.CANCELLED
        RouteOptimizationService.drop_from_route(driver.id, cancelled.id, replan=None)
        db.session.commit()

        calls = []
        monkeypatch.setattr(
            "business_app.services.maps_service.MapsService.get_distance_matrix", _haversine_matrix_capture(calls)
        )
        with patch("business_app.utils.bot_webhook.notify_route_updated") as notify:
            refresh_driver_route_card_task.run(driver.id, cancelled.id)

        route = RouteOptimizationService().current_route(driver.id)
        assert calls == [[DRIVER_AT, (41.330, 69.300), (41.302, 69.252)]]   # the order kept, from the driver
        assert route.optimized_order == [first.id, second.id]
        assert route.extra_data["metrics_stale"] is False
        assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [first.id, second.id]
        assert notify.call_args.kwargs["delivery_id"] == cancelled.id


def _matrix_measured_by(tail_source, driver_leg_source):
    """Straight-line figures, labelled per call: the driver -> committed leg (a 2-point call from the driver) gets
    `driver_leg_source`, every other call `tail_source`."""
    figures = _haversine_matrix_capture([])

    def fake(self, points, traffic=True, use_cache=True):
        matrix, _ = figures(self, points, traffic, use_cache)
        from_driver = len(points) == 2 and tuple(points[0]) == DRIVER_AT
        return matrix, driver_leg_source if from_driver else tail_source

    return fake


def _board_route(client, headers, driver_id):
    response = client.get("/api/v1/admin/dispatch/snapshot", headers=headers)
    assert response.status_code == 200, response.get_json()
    [route] = [r for r in response.get_json()["data"]["routes"] if r["driver_id"] == driver_id]
    return route


@pytest.mark.parametrize(
    "driver_leg_source, approximate",
    [("osrm_selfhosted", False), ("haversine", True)],
    ids=["leg-measured", "leg-guessed"],
)
def test_a_straight_line_driver_leg_is_never_shown_as_measured(
    app, db, client, admin_claim_headers, driver, customer, monkeypatch, driver_leg_source, approximate,
):
    """Review fix (batch 6): the tail is measured on the road, but the driver -> committed leg fell back to the
    straight line. That guess is in the totals, so the route's figures, that leg included, are published as
    approximate (the panel marks them "≈"), exactly as when the whole route fell back."""
    committed = _make_delivery(db, customer.id, driver.id, "ORD-LEG-G1", 41.300, 69.330, DeliveryStatus.IN_TRANSIT)
    _start_history(db, committed, datetime.now(UTC))
    tail = _make_delivery(db, customer.id, driver.id, "ORD-LEG-G2", 41.305, 69.335, DeliveryStatus.ASSIGNED)
    monkeypatch.setattr(
        "business_app.services.maps_service.MapsService.get_distance_matrix",
        _matrix_measured_by("osrm_selfhosted", driver_leg_source),
    )

    with app.app_context():
        route = RouteOptimizationService().optimize_for_driver(driver.id, trigger="auto")
        assert route.extra_data["fallback"] is approximate
        assert route.extra_data["matrix_source"] == "osrm_selfhosted"

    board = _board_route(client, admin_claim_headers, driver.id)
    assert [leg["delivery_id"] for leg in board["legs"]] == [committed.id, tail.id]
    assert board["metrics_approximate"] is approximate
    # The guessed leg still counts towards the totals: leaving it out would understate them.
    assert board["total_distance_km"] == pytest.approx(
        _km(DRIVER_AT, (41.300, 69.330)) + _km((41.300, 69.330), (41.305, 69.335))
    )
