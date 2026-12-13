"""A driver's route is re-planned whenever a stop joins or leaves it, whoever moves it (route audit 2026-12-12, batch 3).

Owner decisions exercised here:
- D3: on a locked route, the stop the driver is driving to moves to the front unless the admin pinned slot 0, and
  the dispatch panel keeps that row first.
- D4: a stop that joins without a slot is not appended to the stored sequence; the re-plan places it. On a locked
  route with pins, the unpinned stops are re-solved around the pins.
- D5 = A: on a locked route without pins, a joining stop is inserted at its cheapest slot in the admin's order.
- B6/B7: every assign path, the driver's Failed and the admin's Delivered (Delivery page, Orders page, bulk) re-plan.

Driven through the doors the clients use, with the bodies they send: the dispatch map's Save, the Delivery page's
Assign, the admin bulk action, the Orders page's status change, the staff bot's status taps, the dispatch snapshot.
Each re-plan runs the way the worker runs it, at the moment production publishes it (`replans`). Only external I/O is
faked: the distance matrix (straight-line km at 30 km/h), the bot webhooks.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from business_app import db
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.tasks.delivery_tasks import optimize_driver_route_task
from business_app.utils.helpers import calculate_distance
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.test_admin_order_reschedule import rostered_driver  # noqa: F401  fixture
from tests.integration.test_dispatch_locked_route_follows_driver import (  # noqa: F401  `day` is a fixture
    DOOR_A,
    DOOR_B,
    DOOR_C,
    DRIVER_NOW,
    SNAPSHOT,
    STAFF_STATUS,
    STOPS,
    _route_on_the_board,
    _stop,
    day,
)

pytestmark = pytest.mark.integration

ADMIN_ASSIGN = "/api/v1/admin/staff/delivery/assign/{}"
BULK_ACTIONS = "/api/v1/admin/bulk-actions"
ORDER_STATUS = "/api/v1/admin/orders/{}/status"
REASSIGN = "/api/v1/admin/staff/delivery/reassign/{}"

# South of A: off the A-C-B line, so its cheapest slot in [A, C, B] is between C and B (+1.15 km), not after A
# (+1.44 km) and not at the end (+4.7 km).
DOOR_N = (41.2900, 69.2800)
NO_DOOR = None
# Beyond B: its cheapest slot in [A, C, B] is the end, so only D3 can put it first.
DOOR_FAR = (41.3500, 69.3200)


def _road_matrix(maps, points, traffic=True, use_cache=True):
    """Straight-line km, driven at 30 km/h: enough geometry for an insertion to have one cheapest slot."""
    matrix = {}
    for i, a in enumerate(points):
        for j, b in enumerate(points):
            km = 0.0 if i == j else calculate_distance(a[0], a[1], b[0], b[1])
            matrix[(i, j)] = {"distance_km": km, "duration_minutes": km * 2.0}
    return matrix, "osrm_selfhosted"


@pytest.fixture
def replans(monkeypatch):
    """Every re-plan publish, run as the worker runs it, at the moment it is published.

    `replans.ran` records them as (driver, trigger), plus the stops the request names when it names any
    (`left_delivery_ids`), bound to the task's own signature, so a publish the worker could not run fails here.
    `replans.replan_pushes` is the re-plan's own card push; `replans.card_pushes` the one the synchronous paths send.
    """
    ran = []

    def publish_naming(driver_id, trigger="auto", left_delivery_ids=None):
        ran.append((driver_id, trigger, list(left_delivery_ids)) if left_delivery_ids else (driver_id, trigger))
        optimize_driver_route_task.run(driver_id, trigger, left_delivery_ids)

    monkeypatch.setattr(optimize_driver_route_task, "delay", publish_naming)
    with patch("business_app.services.maps_service.MapsService.get_distance_matrix", _road_matrix), patch(
        "business_app.utils.bot_webhook.notify_route_updated"
    ) as replan_pushes, patch("business_app.services.route_edit_service.notify_route_updated") as card_pushes:
        yield SimpleNamespace(ran=ran, card_pushes=card_pushes, replan_pushes=replan_pushes)


def _pool_stop(customer, door, number):
    """A confirmed order waiting in the pool, no driver yet."""
    address = UserAddress(
        user_id=customer.id, full_address=number, city="Tashkent",
        latitude=door[0] if door else None, longitude=door[1] if door else None,
    )
    db.session.add(address)
    db.session.flush()
    order = Order(
        user_id=customer.id, status=OrderStatus.CONFIRMED, total_amount=50000, order_number=number,
        payment_method=PaymentMethod.CASH, delivery_date=datetime.now(timezone.utc).date(),
        order_source="admin", delivery_address_id=address.id,
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id, status=DeliveryStatus.SCHEDULED,
        scheduled_date=datetime.now(timezone.utc), scheduled_time_slot="anytime",
    )
    db.session.add(delivery)
    db.session.commit()
    return delivery.id


def _save(client, headers, driver_id, ordered, pinned=None, expected=None):
    response = client.put(
        STOPS.format(driver_id),
        json={"ordered_delivery_ids": ordered, "pinned": pinned or {}, "expected_delivery_ids": expected or ordered},
        headers=headers,
    )
    assert response.status_code == 200, response.get_json()


def _route(driver_id):
    db.session.expire_all()
    return DeliveryRoute.query.filter_by(delivery_person_id=driver_id).one()


def _last_history(delivery_id):
    return (
        DeliveryStatusHistory.query.filter_by(delivery_id=delivery_id)
        .order_by(DeliveryStatusHistory.id.desc()).first().id
    )


def _tap(client, app, driver, delivery_id, status, metadata=None):
    """The staff bot's status tap, with the body `api_client.update_delivery_status` sends."""
    response = client.put(
        STAFF_STATUS.format(delivery_id),
        json=StaffAPIClient.delivery_status_body(status, metadata),
        headers=driver_headers(app, driver),
    )
    assert response.status_code == 200, response.get_json()


# ----- a stop joins --------------------------------------------------------------------------------------------------


def test_a_stop_the_admin_assigns_to_a_locked_route_takes_its_cheapest_slot_and_the_lock_stays(
    client, admin_claim_headers, admin_user, sample_user, day, replans  # noqa: F811
):
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    new = _pool_stop(sample_user, DOOR_N, "ORD-LC-N")
    replans.ran.clear()

    assigned = client.post(
        ADMIN_ASSIGN.format(new), json={"delivery_person_id": driver.id}, headers=admin_claim_headers
    )

    assert assigned.status_code == 200, assigned.get_json()
    assert replans.ran == [(driver.id, "admin_assign")]
    route = _route(driver.id)
    assert route.optimized_order == [a, c, new, b]  # not appended: the cheapest slot, the admin's order kept
    assert route.manual_override is True
    assert route.overridden_by == admin_user.id
    assert route.extra_data["metrics_stale"] is False
    board = _route_on_the_board(client, admin_claim_headers, driver.id)
    assert [s["delivery_id"] for s in board["stops"]] == [a, c, new, b]
    assert [leg["delivery_id"] for leg in board["legs"]] == [a, c, new, b]


def test_a_joining_stop_never_goes_ahead_of_the_stop_the_driver_is_at(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    """A is ARRIVED (the committed stop). A new stop right at the driver would be cheapest at slot 0; it goes after A."""
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    new = _pool_stop(sample_user, DRIVER_NOW, "ORD-LC-HERE")

    assigned = client.post(
        ADMIN_ASSIGN.format(new), json={"delivery_person_id": driver.id}, headers=admin_claim_headers
    )

    assert assigned.status_code == 200, assigned.get_json()
    assert _route(driver.id).optimized_order[0] == a


def test_on_a_pinned_locked_route_a_joining_stop_is_solved_around_the_pins(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b], pinned={str(b): 2})
    new = _pool_stop(sample_user, DOOR_N, "ORD-LC-PIN")

    assigned = client.post(
        ADMIN_ASSIGN.format(new), json={"delivery_person_id": driver.id}, headers=admin_claim_headers
    )

    assert assigned.status_code == 200, assigned.get_json()
    route = _route(driver.id)
    assert set(route.optimized_order) == {a, b, c, new}
    assert route.optimized_order[0] == a  # the stop the driver is at
    assert route.optimized_order[2] == b  # the admin's pin, in its slot
    assert route.pinned_stops == {str(b): 2}
    assert route.manual_override is True


def test_a_bulk_assign_replans_and_redraws_each_gaining_driver_once(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    driver, a, b, c = day
    first = _pool_stop(sample_user, DOOR_N, "ORD-LC-B1")
    second = _pool_stop(sample_user, (41.3200, 69.2900), "ORD-LC-B2")
    replans.ran.clear()

    response = client.post(
        BULK_ACTIONS,
        json={"action": "assign_driver", "target_type": "delivery", "target_ids": [first, second],
              "parameters": {"driver_id": driver.id}},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["results"]["success_count"] == 2
    assert replans.ran == [(driver.id, "admin_bulk"), (driver.id, "admin_bulk")]  # one per assign, each its own commit
    assert replans.card_pushes.call_args_list == [((driver.id,), {})]
    assert set(_route(driver.id).optimized_order) == {a, b, c, first, second}


# ----- the driver starts a stop (D3) ----------------------------------------------------------------------------------


def test_the_stop_the_driver_sets_off_to_moves_first_on_a_locked_route_and_is_locked_on_the_panel(
    app, client, admin_claim_headers, day, replans  # noqa: F811
):
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    _tap(client, app, driver, a, "delivered")
    assert _route(driver.id).optimized_order == [c, b]

    _tap(client, app, driver, b, "picked_up")
    _tap(client, app, driver, b, "in_transit")

    assert _route(driver.id).optimized_order == [b, c]  # set off to B: first; the admin's order for the rest
    board = _route_on_the_board(client, admin_claim_headers, driver.id)
    assert board["head_locked"] is True
    assert board["manual_override"] is True
    assert [(s["delivery_id"], s["in_progress"]) for s in board["stops"]] == [(b, True), (c, False)]


def test_the_admin_bulk_mark_in_transit_moves_that_stop_first_on_a_locked_route(
    app, client, admin_claim_headers, day, replans  # noqa: F811
):
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    _tap(client, app, driver, a, "delivered")
    replans.ran.clear()

    response = client.post(
        BULK_ACTIONS,
        json={"action": "mark_in_transit", "target_type": "delivery", "target_ids": [b], "parameters": {}},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["results"]["success_count"] == 1
    assert replans.ran == [(driver.id, "in_transit")]
    assert _route(driver.id).optimized_order == [b, c]
    assert _route_on_the_board(client, admin_claim_headers, driver.id)["head_locked"] is True


def test_an_admin_save_keeps_the_started_stop_first_unless_another_stop_is_pinned_to_slot_0(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    driver, a, b, c = day  # A is ARRIVED: the stop the driver is at

    _save(client, admin_claim_headers, driver.id, [c, a, b], expected=[a, b, c])
    assert _route(driver.id).optimized_order == [a, c, b]

    _save(client, admin_claim_headers, driver.id, [c, a, b], pinned={str(c): 0}, expected=[a, b, c])
    route = _route(driver.id)
    assert route.optimized_order == [c, a, b]
    assert route.pinned_stops == {str(c): 0}
    board = _route_on_the_board(client, admin_claim_headers, driver.id)
    assert board["head_locked"] is False  # the pinned stop leads; A is still in progress
    assert [s["in_progress"] for s in board["stops"]] == [False, True, False]


def test_a_save_releases_a_pin_the_admin_left_on_the_started_stop_further_down(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    """Review of batch 5: the admin's screen pins A (the stop the driver is at) to slot 2. A still leads (D3), and
    its pin is not saved: kept, it would be re-anchored to slot 0 and read later as the admin pinning A first, so
    the next stop the driver sets off to could never lead. C's pin holds, moved with its stop."""
    driver, a, b, c = day  # A is ARRIVED: the stop the driver is at

    _save(client, admin_claim_headers, driver.id, [c, b, a], pinned={str(a): 2, str(c): 0}, expected=[a, b, c])
    route = _route(driver.id)
    assert route.optimized_order == [c, b, a]  # C pinned first by the admin: nothing is hoisted
    assert route.pinned_stops == {str(a): 2, str(c): 0}

    _save(client, admin_claim_headers, driver.id, [b, c, a], pinned={str(a): 2, str(c): 1}, expected=[a, b, c])
    route = _route(driver.id)
    assert route.optimized_order == [a, b, c]
    assert route.pinned_stops == {str(c): 2}


def test_a_stop_the_driver_is_already_driving_to_leads_the_locked_route_it_joins(
    client, admin_claim_headers, sample_user, delivery_driver, day, replans  # noqa: F811
):
    """D3 when the committed stop is itself the stop that joins: an admin reassigns a stop another driver had set off
    to. It leads, and the panel locks it, instead of taking a cheapest slot behind stops nobody is driving to."""
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    order_id, x = _stop(sample_user, delivery_driver, DOOR_FAR, DeliveryStatus.IN_TRANSIT)
    db.session.get(DeliveryStatusHistory, _last_history(x)).changed_at = datetime.now(timezone.utc)
    DeliveryPerson.query.filter_by(user_id=driver.id).one().max_concurrent_deliveries = 4
    db.session.commit()

    response = client.put(
        REASSIGN.format(x), json={"new_delivery_person_id": driver.id}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_json()
    route = _route(driver.id)
    assert route.optimized_order == [x, a, c, b]
    assert route.extra_data["committed_delivery_id"] == x
    board = _route_on_the_board(client, admin_claim_headers, driver.id)
    assert board["head_locked"] is True
    assert board["stops"][0]["delivery_id"] == x


# ----- a stop leaves (B7) ---------------------------------------------------------------------------------------------


def test_the_drivers_failed_tap_replans_the_route_without_the_stop(
    app, client, admin_claim_headers, day, replans  # noqa: F811
):
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    replans.ran.clear()

    _tap(client, app, driver, c, "failed", {"fail_reason": "customer_unavailable"})

    assert replans.ran == [(driver.id, "failed")]
    route = _route(driver.id)
    assert route.optimized_order == [a, b]
    assert route.extra_data["metrics_stale"] is False
    assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [a, b]


def test_the_orders_page_delivered_replans_the_drivers_route(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    """The Orders page's status change completes the delivery inside the order's transaction (`commit=False`). The
    re-plan is published once that transaction commits, and it takes the stop off the stored sequence."""
    driver, a, b, c = day  # A: the driver is at its door
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    order_id = db.session.get(Delivery, a).order_id
    replans.ran.clear()

    response = client.put(ORDER_STATUS.format(order_id), json={"status": "delivered"}, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    assert db.session.get(Delivery, a).status is DeliveryStatus.DELIVERED
    assert replans.ran == [(driver.id, "admin_delivered", [a])]
    route = _route(driver.id)
    assert route.optimized_order == [c, b]
    assert route.manual_override is True
    assert route.extra_data["metrics_stale"] is False
    # Someone else finished A: the card push names it, so a screen of A the driver has open gives way.
    [push] = replans.replan_pushes.call_args_list
    assert push.args == (driver.id,)
    assert push.kwargs["delivery_id"] == a


def test_an_admin_delivered_the_replan_cannot_run_on_still_leaves_the_route_and_redraws_the_card(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    """No location on record: the re-plan cannot solve or measure. The finished stop still leaves the stored
    sequence, the figures say they are stale, and the card is redrawn naming it (batch 3 review)."""
    driver, a, b, c = day
    _save(client, admin_claim_headers, driver.id, [a, c, b])
    person = DeliveryPerson.query.filter_by(user_id=driver.id).one()
    person.current_location_lat = person.current_location_lng = person.last_location_update = None
    db.session.commit()
    replans.replan_pushes.reset_mock()

    response = client.put(
        ORDER_STATUS.format(db.session.get(Delivery, a).order_id), json={"status": "delivered"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    route = _route(driver.id)
    assert route.optimized_order == [c, b]
    assert route.extra_data["metrics_stale"] is True
    [push] = replans.replan_pushes.call_args_list
    assert (push.args, push.kwargs["delivery_id"]) == ((driver.id,), a)


def test_the_orders_page_delivered_keeps_the_published_order_for_a_trivial_gain(
    client, admin_claim_headers, day, replans  # noqa: F811
):
    """Unlocked route [A, B, C]; A is finished from the Orders page, which does not edit the route row. The re-plan
    compares against [B, C], what the driver's own Delivered would have left: [C, B] saves under 3 minutes, below the
    re-sequence threshold, so [B, C] stands."""
    driver, a, b, c = day

    response = client.put(
        ORDER_STATUS.format(db.session.get(Delivery, a).order_id), json={"status": "delivered"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    route = _route(driver.id)
    assert route.manual_override is False
    assert route.optimized_order == [b, c]


def test_a_cancel_remeasure_keeps_the_figures_flagged_while_a_stop_waits_to_be_placed(
    sample_user, day, replans  # noqa: F811
):
    """An order cancel's card refresh re-measures the stored order. A stop that joined and is not placed yet is not
    in those figures, so they stay flagged stale."""
    from business_app.services.route_optimization_service import RouteOptimizationService

    driver, a, b, c = day
    waiting = _pool_stop(sample_user, DOOR_N, "ORD-LC-WAIT")
    delivery = db.session.get(Delivery, waiting)
    delivery.delivery_person_id, delivery.status = driver.id, DeliveryStatus.ASSIGNED
    db.session.commit()

    RouteOptimizationService().remeasure_current_route(driver.id)

    route = _route(driver.id)
    assert route.optimized_order == [a, b, c]
    assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [a, b, c]
    assert route.extra_data["metrics_stale"] is True


# ----- stops without coordinates (B18, B19) ---------------------------------------------------------------------------


def test_a_stop_without_coordinates_neither_breaks_an_admin_save_nor_the_location_debounce(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    driver, a, b, c = day
    nowhere = _pool_stop(sample_user, NO_DOOR, "ORD-LC-NOWHERE")
    assert client.post(
        ADMIN_ASSIGN.format(nowhere), json={"delivery_person_id": driver.id}, headers=admin_claim_headers
    ).status_code == 200
    assert nowhere not in _route(driver.id).optimized_order  # nothing can place it

    # B19: the admin's save covers every stop the panel shows; the one without coordinates is not measured.
    _save(client, admin_claim_headers, driver.id, [a, c, b, nowhere])
    route = _route(driver.id)
    assert route.extra_data["metrics_stale"] is False
    assert [leg["delivery_id"] for leg in route.extra_data["legs"]] == [a, c, b]

    # B18: a stationary ping right after is debounced, although the raw active set never matches the stored order.
    with patch("business_app.services.maps_service.MapsService.get_distance_matrix") as matrix:
        result = optimize_driver_route_task.run(driver.id, "location_update")
    assert result == {"optimized": False, "reason": "location_debounced"}
    matrix.assert_not_called()


def test_the_next_replan_keeps_a_stop_without_coordinates_in_the_admins_slot_with_its_pin(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    driver, a, b, c = day
    nowhere = _pool_stop(sample_user, NO_DOOR, "ORD-LC-KEPT")
    assert client.post(
        ADMIN_ASSIGN.format(nowhere), json={"delivery_person_id": driver.id}, headers=admin_claim_headers
    ).status_code == 200
    _save(client, admin_claim_headers, driver.id, [a, nowhere, c, b], pinned={str(nowhere): 1})

    result = optimize_driver_route_task.run(driver.id, "accept")

    assert result["optimized"] is True
    route = _route(driver.id)
    assert route.optimized_order == [a, nowhere, c, b]
    assert route.pinned_stops == {str(nowhere): 1}


def test_the_board_offers_no_save_target_for_a_driver_without_a_route_row(
    client, admin_claim_headers, sample_user, day, replans  # noqa: F811
):
    """D11: the panel disables Save when `route_id` is null, which the board publishes."""
    driver, a, b, c = day
    DeliveryRoute.query.filter_by(delivery_person_id=driver.id).delete()
    db.session.commit()

    board = _route_on_the_board(client, admin_claim_headers, driver.id)

    assert board["route_id"] is None
    assert [s["in_progress"] for s in board["stops"] if s["delivery_id"] == a] == [True]


@pytest.fixture(autouse=True)
def _the_driver_is_where_the_day_says(day):  # noqa: F811
    person = DeliveryPerson.query.filter_by(user_id=day[0].id).one()
    assert (person.current_location_lat, person.current_location_lng) == DRIVER_NOW
