"""A route dispatch saved by hand follows the driver as stops are delivered (owner report 2026-12-12).

The report: after an admin reordered a driver's route on the dispatch map and saved it, every figure on the panel —
the header totals, the first stop's "31.3 km · 39 min", the polyline — stayed measured from where the driver had been
when the route was last optimised, for the rest of the day, as if the driver never moved.

Driven through the real doors, with the bodies their clients send: the dispatch map's Save (PUT .../stops), the
driver's Delivered tap in the staff bot (PUT /staff/delivery/<id>/status), the re-plan that tap publishes (run here
from the recorded publish), then the two reads the dispatch page makes (snapshot + geometry). Only external I/O is
faked: the distance matrix, the road-route provider, the bot webhooks, Celery publishing.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app import db
from business_app.models.bottle import DriverBottleSessionOrder
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.tasks.delivery_tasks import optimize_driver_route_task
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.test_admin_order_reschedule import rostered_driver  # noqa: F401  fixture
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

STOPS = "/api/v1/admin/dispatch/routes/{}/stops"
SNAPSHOT = "/api/v1/admin/dispatch/snapshot"
GEOMETRY = "/api/v1/admin/dispatch/routes/{}/geometry"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"

FROZEN_START = (41.20, 69.10)  # where the route was last solved from, hours ago
DRIVER_NOW = (41.305, 69.27)   # where the driver is when dispatch saves
DOOR_A = (41.3111, 69.2797)
DOOR_B = (41.3300, 69.3000)
DOOR_C = (41.2900, 69.2500)


class _Matrix:
    """The distance-matrix provider: records every point list it is asked for; every leg 2 km / 5 min."""

    def __init__(self):
        self.calls = []

    def __call__(self, _maps, points, traffic=True, use_cache=True):
        self.calls.append([tuple(p) for p in points])
        n = len(points)
        return {
            (i, j): ({"distance_km": 0.0, "duration_minutes": 0.0} if i == j
                     else {"distance_km": 2.0, "duration_minutes": 5.0})
            for i in range(n) for j in range(n)
        }, "osrm_selfhosted"


def _stop(customer, driver, door, status):
    address = UserAddress(user_id=customer.id, full_address="Chilonzor", city="Tashkent",
                          latitude=door[0], longitude=door[1])
    db.session.add(address)
    db.session.flush()
    order = Order(
        user_id=customer.id, status=OrderStatus.OUT_FOR_DELIVERY, total_amount=50000,
        payment_method=PaymentMethod.CASH, delivery_date=datetime.now(timezone.utc).date(),
        order_source="admin", delivery_address_id=address.id,
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id, status=status, delivery_person_id=driver.id,
        scheduled_date=datetime.now(timezone.utc), scheduled_time_slot="anytime",
    )
    db.session.add(delivery)
    db.session.flush()
    db.session.add(DeliveryStatusHistory(
        delivery_id=delivery.id, old_status=DeliveryStatus.ASSIGNED, new_status=status,
        changed_by=driver.id, changed_at=datetime.now(timezone.utc) - timedelta(minutes=20),
    ))
    return order.id, delivery.id


@pytest.fixture
def day(sample_user, rostered_driver, loaded_today):  # noqa: F811
    """Three stops on one driver's route, solved hours ago from FROZEN_START; the driver, loaded this morning, now at
    DRIVER_NOW."""
    driver = rostered_driver
    stops = [
        _stop(sample_user, driver, DOOR_A, DeliveryStatus.ARRIVED),
        _stop(sample_user, driver, DOOR_B, DeliveryStatus.ASSIGNED),
        _stop(sample_user, driver, DOOR_C, DeliveryStatus.ASSIGNED),
    ]
    session = loaded_today(driver.id)
    for order_id, _delivery_id in stops:
        db.session.add(DriverBottleSessionOrder(session_id=session.id, order_id=order_id,
                                                accepted_by_driver_id=driver.id))
    person = DeliveryPerson.query.filter_by(user_id=driver.id).one()
    person.current_active_deliveries = 3
    person.update_location(*DRIVER_NOW)
    a, b, c = (delivery_id for _order_id, delivery_id in stops)
    db.session.add(DeliveryRoute(
        name="Bugungi marshrut", delivery_person_id=driver.id,
        start_location_lat=FROZEN_START[0], start_location_lng=FROZEN_START[1],
        route_date=datetime.now(timezone.utc), optimized_order=[a, b, c],
        total_distance_km=122.0, estimated_duration_minutes=221,
        extra_data={"last_optimized_at": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()},
    ))
    db.session.commit()
    return driver, a, b, c


def _route_on_the_board(client, headers, driver_id):
    response = client.get(SNAPSHOT, headers=headers)
    assert response.status_code == 200, response.get_json()
    [route] = [r for r in response.get_json()["data"]["routes"] if r["driver_id"] == driver_id]
    return route


def test_a_saved_route_is_measured_from_the_driver_and_follows_each_delivery(
    app, client, admin_claim_headers, day, enqueued  # noqa: F811
):
    driver, a, b, c = day
    matrix = _Matrix()

    # A plain function, so the class attribute binds as a method (a callable instance would not).
    def get_distance_matrix(maps, points, traffic=True, use_cache=True):
        return matrix(maps, points, traffic, use_cache)

    with patch("business_app.services.maps_service.MapsService.get_distance_matrix", get_distance_matrix), patch(
        "business_app.services.route_edit_service.notify_route_updated"
    ), patch("business_app.utils.bot_webhook.notify_route_updated"):
        # 1. Dispatch reorders the route on the map and saves it.
        saved = client.put(
            STOPS.format(driver.id),
            json={"ordered_delivery_ids": [a, c, b], "pinned": {}, "expected_delivery_ids": [a, b, c]},
            headers=admin_claim_headers,
        )
        assert saved.status_code == 200, saved.get_json()
        assert matrix.calls[-1] == [DRIVER_NOW, DOOR_A, DOOR_C, DOOR_B]

        board = _route_on_the_board(client, admin_claim_headers, driver.id)
        assert (board["start_lat"], board["start_lng"]) == DRIVER_NOW
        assert board["manual_override"] is True
        assert (board["total_distance_km"], board["estimated_duration_minutes"]) == (6.0, 27)  # 3x(5+4) min
        assert board["metrics_stale"] is False
        assert [leg["delivery_id"] for leg in board["legs"]] == [a, c, b]
        # Each leg names the stop it leaves (None = the route's start), so the panel can tell a draft's hops apart.
        assert [leg["from_delivery_id"] for leg in board["legs"]] == [None, a, c]
        saved_line = board["geometry_key"]
        assert saved_line is not None

        # 2. The driver delivers the first stop from the staff bot.
        delivered = client.put(
            STAFF_STATUS.format(a),
            json=StaffAPIClient.delivery_status_body("delivered"),
            headers=driver_headers(app, driver),
        )
        assert delivered.status_code == 200, delivered.get_json()

        # 3. The re-plan that tap published runs (here, from the recorded publish).
        [(_name, args, kwargs)] = [c_ for c_ in enqueued if c_[0] == optimize_driver_route_task.name]
        assert args == (driver.id, "delivery")
        result = optimize_driver_route_task(*args, **kwargs)
        assert result["optimized"] is True

        # The locked order stands; it is measured from the door the driver just delivered to.
        assert matrix.calls[-1] == [DOOR_A, DOOR_C, DOOR_B]
        board = _route_on_the_board(client, admin_claim_headers, driver.id)
        assert [s["delivery_id"] for s in board["stops"]] == [c, b]
        assert board["manual_override"] is True
        assert (board["start_lat"], board["start_lng"]) == DOOR_A
        # The map is told its line is stale: it starts at the door now, through the stops left.
        assert board["geometry_key"] != saved_line
        assert (board["total_distance_km"], board["estimated_duration_minutes"]) == (4.0, 18)
        assert board["metrics_stale"] is False
        # Each stop's drive, from the same measurement: C is reached from the door the driver is at.
        assert board["legs"] == [
            {"delivery_id": c, "from_delivery_id": None, "distance_km": 2.0, "duration_minutes": 5.0},
            {"delivery_id": b, "from_delivery_id": c, "distance_km": 2.0, "duration_minutes": 5.0},
        ]

        # 4. The polyline starts at the driver too, not at the frozen start.
        with patch(
            "business_app.api.admin_dispatch.MapsService.get_road_route",
            return_value={"geometry": [list(DOOR_A), list(DOOR_C), list(DOOR_B)]},
        ) as get_route:
            geometry = client.get(GEOMETRY.format(driver.id), headers=admin_claim_headers)

    assert geometry.status_code == 200, geometry.get_json()
    get_route.assert_called_once_with(DOOR_A[0], DOOR_A[1], DOOR_B[0], DOOR_B[1], waypoints=[DOOR_C])

    # 5. The driver's card: the finish is the ETA engine's (owner decision D13), never this measurement plus its
    # 18 minutes; the engine is off here, so there is none (tests/integration/test_staff_planned_arrival_times.py).
    with patch("business_app.services.maps_service.MapsService.get_distance_matrix", get_distance_matrix):
        card = client.get("/api/v1/staff/delivery/active", headers=driver_headers(app, driver))
    assert card.status_code == 200, card.get_json()
    assert card.get_json()["data"]["route_summary"]["finish_eta"] is None
