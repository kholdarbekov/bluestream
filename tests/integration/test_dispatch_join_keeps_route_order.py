"""A stop dispatch adds to a driver's route goes in at its cheapest slot; the rest keep their order (owner decision
D7, route audit 2026-12-12).

Before D7 every stop that joined a route published a fresh solve, so a single assignment could reshuffle the stops
the driver already knew for a minute or two of saving. Now the route he has, with the new stop at its cheapest slot,
stands unless the fresh solve beats it by `ROUTE_RESEQUENCE_MIN_GAIN_*`.

Driven through the real doors: the dispatch map's drop of a pool stop on a driver (POST .../stops/<id>/assign, no
slot), the re-plan that move publishes (run from the recorded publish), then the snapshot the dispatch page reads.
Only external I/O is faked: the distance matrix, the bot webhooks, Celery publishing.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app import db
from business_app.models.bottle import DriverBottleSessionOrder
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.tasks.delivery_tasks import optimize_driver_route_task
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from tests.integration.test_admin_order_reschedule import rostered_driver  # noqa: F401  fixture
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

ASSIGN = "/api/v1/admin/dispatch/stops/{}/assign"
SNAPSHOT = "/api/v1/admin/dispatch/snapshot"

DRIVER_AT = (41.3050, 69.2700)
DOOR_A = (41.3111, 69.2797)
DOOR_B = (41.3300, 69.3000)
DOOR_NEW = (41.3120, 69.2810)  # next to A, far from B

# Minutes between places, both ways. The route he has, [A, B], with the new stop at its cheapest slot is
# [A, NEW, B] = 10 + 4 + 14 = 28 min; a fresh solve [B, A, NEW] = 12 + 10 + 4 = 26 min: 2 min better, under the
# 4 min / 8 % thresholds.
MINUTES = {
    frozenset({DRIVER_AT, DOOR_A}): 10.0,
    frozenset({DRIVER_AT, DOOR_B}): 12.0,
    frozenset({DRIVER_AT, DOOR_NEW}): 15.0,
    frozenset({DOOR_A, DOOR_B}): 10.0,
    frozenset({DOOR_A, DOOR_NEW}): 4.0,
    frozenset({DOOR_B, DOOR_NEW}): 14.0,
}


def get_distance_matrix(_maps, points, traffic=True, use_cache=True):
    points = [tuple(p) for p in points]
    matrix = {}
    for i, p in enumerate(points):
        for j, q in enumerate(points):
            minutes = 0.0 if p == q else MINUTES[frozenset({p, q})]
            matrix[(i, j)] = {"distance_km": minutes / 2.0, "duration_minutes": minutes}
    return matrix, "osrm_selfhosted"


def _order(customer, door):
    address = UserAddress(user_id=customer.id, full_address="Chilonzor", city="Tashkent",
                          latitude=door[0], longitude=door[1])
    db.session.add(address)
    db.session.flush()
    order = Order(
        user_id=customer.id, status=OrderStatus.CONFIRMED, total_amount=50000,
        payment_method=PaymentMethod.CASH, delivery_date=datetime.now(timezone.utc).date(),
        order_source="admin", delivery_address_id=address.id,
    )
    db.session.add(order)
    db.session.flush()
    return order


@pytest.fixture
def route_and_pool_stop(sample_user, rostered_driver, loaded_today):  # noqa: F811
    """A driver on today's route [A, B] (solved, not locked), and an unassigned stop next to A."""
    driver = rostered_driver
    session = loaded_today(driver.id)
    held = []
    for door in (DOOR_A, DOOR_B):
        order = _order(sample_user, door)
        delivery = Delivery(order_id=order.id, status=DeliveryStatus.ASSIGNED, delivery_person_id=driver.id,
                            scheduled_date=datetime.now(timezone.utc), scheduled_time_slot="anytime")
        db.session.add(delivery)
        db.session.flush()
        db.session.add(DriverBottleSessionOrder(session_id=session.id, order_id=order.id,
                                                accepted_by_driver_id=driver.id))
        held.append(delivery.id)
    pool = Delivery(order_id=_order(sample_user, DOOR_NEW).id, status=DeliveryStatus.SCHEDULED,
                    scheduled_date=datetime.now(timezone.utc), scheduled_time_slot="anytime")
    db.session.add(pool)
    person = DeliveryPerson.query.filter_by(user_id=driver.id).one()
    person.current_active_deliveries = 2
    person.update_location(*DRIVER_AT)
    a, b = held
    db.session.add(DeliveryRoute(
        name="Bugungi marshrut", delivery_person_id=driver.id,
        start_location_lat=DRIVER_AT[0], start_location_lng=DRIVER_AT[1],
        route_date=datetime.now(timezone.utc), optimized_order=[a, b],
        extra_data={"last_optimized_at": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()},
    ))
    db.session.commit()
    return driver, a, b, pool.id


def test_a_stop_dispatch_adds_goes_in_at_its_cheapest_slot_and_the_route_keeps_its_order(
    client, admin_claim_headers, route_and_pool_stop, enqueued  # noqa: F811
):
    driver, a, b, new = route_and_pool_stop

    with patch("business_app.services.maps_service.MapsService.get_distance_matrix", get_distance_matrix), patch(
        "business_app.services.route_edit_service.notify_route_updated"
    ), patch("business_app.utils.bot_webhook.notify_route_updated"):
        # 1. Dispatch drops the pool stop on the driver, without choosing a slot.
        moved = client.post(ASSIGN.format(new), json={"driver_id": driver.id}, headers=admin_claim_headers)
        assert moved.status_code == 200, moved.get_json()

        # 2. The re-plan that move published runs.
        [(_name, args, kwargs)] = [c for c in enqueued if c[0] == optimize_driver_route_task.name]
        assert args == (driver.id, "admin_dispatch")
        assert optimize_driver_route_task(*args, **kwargs)["optimized"] is True

        board = client.get(SNAPSHOT, headers=admin_claim_headers)
    assert board.status_code == 200, board.get_json()
    [route] = [r for r in board.get_json()["data"]["routes"] if r["driver_id"] == driver.id]
    # A and B keep their order; the new stop sits between them. A fresh solve would have put B first.
    assert [s["delivery_id"] for s in route["stops"]] == [a, new, b]
    assert [(leg["delivery_id"], leg["duration_minutes"]) for leg in route["legs"]] == [(a, 10.0), (new, 4.0), (b, 14.0)]
    assert route["total_distance_km"] == 14.0
    assert route["manual_override"] is False
