"""Manual-override policy.

'The delivery set' means the driver's active deliveries (ASSIGNED, PICKED_UP,
IN_TRANSIT, ARRIVED), compared order-insensitively against optimized_order.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app.models.delivery import Delivery, DeliveryRoute, DeliveryStatusHistory
from business_app.services.route_optimization_service import RouteOptimizationService
from shared.enums import DeliveryStatus

# `working_driver` is a shared fixture in tests/conftest.py: `driver_with_location`
# (also used by tests/integration/test_staff_optimize_route_locked.py), loaded today
# so its route starts from its position (`loaded_today`).


def make_delivery(db, driver, sample_user, sample_order, lat, lng):
    from business_app.models.user import UserAddress

    address = UserAddress(
        user_id=sample_user.id,
        full_address="x",
        city="Tashkent",
        latitude=lat,
        longitude=lng,
    )
    db.session.add(address)
    db.session.flush()
    order = sample_order.__class__(
        user_id=sample_user.id,
        order_number=f"ORD-{lat}-{lng}",
        total_amount=sample_order.total_amount,
        status=sample_order.status,
        payment_method=sample_order.payment_method,
        delivery_address_id=address.id,
        delivery_date=datetime.now(timezone.utc),
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=driver.id,
        status=DeliveryStatus.ASSIGNED,
        scheduled_date=datetime.now(timezone.utc),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.flush()
    return delivery


def _matrix_from_points(points):
    """Build a Haversine-style matrix dict for the given (lat, lng) points.

    Mirrors `test_route_optimization_service.py`'s helper of the same name —
    keeps the "grow" test hermetic (no real Yandex/OSRM network call) while
    still exercising a real distance-based solve.
    """
    from business_app.utils.helpers import calculate_distance

    matrix = {}
    for i, pi in enumerate(points):
        for j, pj in enumerate(points):
            if i == j:
                matrix[(i, j)] = {"distance_km": 0.0, "duration_minutes": 0.0}
            else:
                km = calculate_distance(pi[0], pi[1], pj[0], pj[1])
                matrix[(i, j)] = {"distance_km": km, "duration_minutes": km * 2.4}
    return matrix


def _fixed_matrix_factory(minutes_by_leg):
    """Scripted-duration matrix stub (mirrors
    test_route_hysteresis.py's helper of the same name). `minutes_by_leg`
    maps (i, j) -> minutes; km mirrors minutes so both metrics move
    together. This file patches the `svc.maps` INSTANCE (not the class), so
    unlike test_route_hysteresis.py's version this callable takes no `self`."""

    def fake(points, traffic=True, use_cache=True):
        n = len(points)
        matrix = {}
        for i in range(n):
            for j in range(n):
                if i == j:
                    matrix[(i, j)] = {"distance_km": 0.0, "duration_minutes": 0.0}
                else:
                    mins = minutes_by_leg[(i, j)]
                    matrix[(i, j)] = {"distance_km": mins / 2.4, "duration_minutes": mins}
        return matrix, "haversine"

    return fake


def _recording_matrix():
    """A matrix stub that records the exact points it was asked to measure:
    every leg 2 km / 5 min. Returns `(fake, calls)`; patch the fake onto the
    service INSTANCE's `maps`, so it takes no `self`."""
    calls = []

    def fake(points, traffic=True, use_cache=True):
        calls.append([tuple(p) for p in points])
        n = len(points)
        matrix = {
            (i, j): ({"distance_km": 0.0, "duration_minutes": 0.0} if i == j
                     else {"distance_km": 2.0, "duration_minutes": 5.0})
            for i in range(n) for j in range(n)
        }
        return matrix, "osrm_selfhosted"

    return fake, calls


# Where the route was last solved from — deliberately NOT the driver's current
# position (`working_driver` sits at 41.30, 69.24). A start equal to the
# driver's position cannot tell "re-measured from the driver" from "kept the
# frozen start", which is how the frozen-start bug hid in this file.
FROZEN_START = (41.20, 69.10)
DRIVER_NOW = (41.30, 69.24)


class TestOverrideSkip:
    def test_unchanged_set_keeps_the_order_and_remeasures_it_from_the_driver(
        self, db, working_driver, sample_user, sample_order
    ):
        """Owner decision D1 (2026-12-12): the admin's sequence stands, but its
        figures are measured from where the driver is NOW — not from the start
        of the last solve, which is what froze every leg on a locked route."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=FROZEN_START[0],
            start_location_lng=FROZEN_START[1],
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            total_distance_km=122.0,
            estimated_duration_minutes=221,
            extra_data={"metrics_stale": True},
        )
        db.session.add(route)
        db.session.commit()

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="delivery")

        assert calls == [[DRIVER_NOW, (41.32, 69.26), (41.31, 69.25)]]  # admin order, from the driver
        assert result.id == route.id
        assert result.optimized_order == [d2.id, d1.id]
        assert result.manual_override is True
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW
        assert result.total_distance_km == 4.0                 # 2 legs x 2 km
        assert result.estimated_duration_minutes == 18        # 2 x 5 min travel + 2 x 4 min service
        assert result.extra_data["metrics_stale"] is False
        assert result.extra_data["start_source"] == "driver_live"
        assert result.extra_data["metrics_measured_at"]

    def test_unchanged_set_still_refreshes_committed_delivery_id_when_it_shifts(
        self, db, working_driver, sample_user, sample_order
    ):
        """The delivery SET can stay identical while WHICH stop is committed
        changes — the driver starts a different stop than the one that was
        committed at the last real solve. `_apply_override_policy` never
        re-solves a locked route; it moves the stop the driver is now driving
        to to the front (owner decision D3: no pin on slot 0 here) and keeps
        the admin's order for the rest. extra_data['committed_delivery_id']
        must track the CURRENT committed stop, not whatever was true last
        time — Task 5/Plan 3's card and Task 6's hysteresis both read it."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d1.status = DeliveryStatus.IN_TRANSIT
        db.session.add(
            DeliveryStatusHistory(
                delivery_id=d1.id,
                old_status=DeliveryStatus.PICKED_UP,
                new_status=DeliveryStatus.IN_TRANSIT,
                changed_by=working_driver.id,
                changed_at=datetime.now(timezone.utc) - timedelta(minutes=30),
            )
        )
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d1.id, d2.id],
            manual_override=True,
            pinned_stops={},
            extra_data={"committed_delivery_id": d1.id, "start_source": "committed_stop"},
        )
        db.session.add(route)
        db.session.commit()

        # The driver starts a DIFFERENT stop. The active SET is unchanged
        # (still {d1, d2}) -- only which one is currently "committed" shifts.
        d2.status = DeliveryStatus.IN_TRANSIT
        db.session.add(
            DeliveryStatusHistory(
                delivery_id=d2.id,
                old_status=DeliveryStatus.PICKED_UP,
                new_status=DeliveryStatus.IN_TRANSIT,
                changed_by=working_driver.id,
                changed_at=datetime.now(timezone.utc),
            )
        )
        db.session.commit()

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id)

        assert calls == [[DRIVER_NOW, (41.32, 69.26), (41.31, 69.25)]]  # measured in that order, never re-solved
        assert result.optimized_order == [d2.id, d1.id]  # the started stop first, the rest as the admin set it
        assert (result.extra_data or {}).get("committed_delivery_id") == d2.id

    def test_respect_override_false_clears_and_resolves(
        self, db, working_driver, sample_user, sample_order
    ):
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            pinned_stops={str(d2.id): 0},
        )
        db.session.add(route)
        db.session.commit()

        svc = RouteOptimizationService()
        with patch.object(
            svc.maps,
            "get_distance_matrix",
            side_effect=lambda points, traffic=True, use_cache=True: (
                _matrix_from_points(points),
                "haversine",
            ),
        ):
            result = svc.optimize_for_driver(working_driver.id, respect_override=False)

        assert result.manual_override is False
        assert result.pinned_stops == {}
        assert sorted(result.optimized_order) == sorted([d1.id, d2.id])


class TestOverrideShrink:
    def test_removed_stop_drops_and_remaining_order_is_kept(
        self, db, working_driver, sample_user, sample_order
    ):
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d3.id, d1.id, d2.id],
            manual_override=True,
            pinned_stops={str(d2.id): 2},
        )
        db.session.add(route)
        d1.status = DeliveryStatus.DELIVERED
        db.session.commit()

        route.start_location_lat, route.start_location_lng = FROZEN_START
        db.session.commit()

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id)

        # The surviving stops, in the admin's order, from where the driver is now.
        assert calls == [[DRIVER_NOW, (41.33, 69.27), (41.32, 69.26)]]
        assert result.optimized_order == [d3.id, d2.id]
        assert result.pinned_stops == {str(d2.id): 1}  # clamped
        assert result.manual_override is True
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW
        assert result.total_distance_km == 4.0
        assert result.extra_data["metrics_stale"] is False

    def test_shrink_refreshes_stale_committed_delivery_id(
        self, db, working_driver, sample_user, sample_order
    ):
        """extra_data['committed_delivery_id'] must never outlive the stop it
        names. A route anchored on d1 (committed IN_TRANSIT) whose set then
        SHRINKS because d1 itself completes must not keep pointing
        `committed_delivery_id` at the delivery that just finished — Task
        5/Plan 3's card and Task 6's hysteresis both read this field, and
        `_apply_override_policy`'s shrink branch does not re-solve, so
        nothing else would refresh it."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d1.status = DeliveryStatus.IN_TRANSIT
        db.session.add(
            DeliveryStatusHistory(
                delivery_id=d1.id,
                old_status=DeliveryStatus.PICKED_UP,
                new_status=DeliveryStatus.IN_TRANSIT,
                changed_by=working_driver.id,
                changed_at=datetime.now(timezone.utc),
            )
        )
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d1.id, d2.id],
            manual_override=True,
            pinned_stops={},
            extra_data={"committed_delivery_id": d1.id, "start_source": "committed_stop"},
        )
        db.session.add(route)
        db.session.commit()

        # d1 (the committed stop) itself completes -> the set SHRINKS.
        d1.status = DeliveryStatus.DELIVERED
        db.session.commit()

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id)

        assert calls == [[DRIVER_NOW, (41.32, 69.26)]]
        assert result.optimized_order == [d2.id]
        assert (result.extra_data or {}).get("committed_delivery_id") is None


class TestOverrideGrowWithCommittedStop:
    def test_admin_pin_at_slot_zero_wins_over_the_committed_stop(
        self, db, working_driver, sample_user, sample_order
    ):
        """The admin-pin-vs-committed-pin collision: the admin explicitly
        pinned d2 to slot 0. d1 is a committed (IN_TRANSIT) stop. Per the
        spec's tie-break (admin intent always wins a collision at slot 0),
        d2 must hold position 0 in the re-solve, and the persisted
        `pinned_stops` must equal the admin's own pins alone — the derived
        committed-stop pin must never appear in it, collision or not."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.35, 69.32)
        d1.status = DeliveryStatus.IN_TRANSIT
        db.session.add(
            DeliveryStatusHistory(
                delivery_id=d1.id,
                old_status=DeliveryStatus.PICKED_UP,
                new_status=DeliveryStatus.IN_TRANSIT,
                changed_by=working_driver.id,
                changed_at=datetime.now(timezone.utc),
            )
        )
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            pinned_stops={str(d2.id): 0},
        )
        db.session.add(route)
        db.session.commit()

        # Grows the active set -> forces a real re-solve under the override.
        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        calls = []

        def measured(points, traffic=True, use_cache=True):
            calls.append([tuple(p) for p in points])
            return _matrix_from_points(points), "haversine"

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=measured):
            result = svc.optimize_for_driver(working_driver.id)

        assert result.manual_override is True
        assert result.optimized_order[0] == d2.id  # admin pin wins the collision
        assert result.pinned_stops == {str(d2.id): 0}  # admin's pins alone — no committed leak
        assert sorted(result.optimized_order) == sorted([d1.id, d2.id, d3.id])

        # Route audit B9: d1 does not lead, so the route is not anchored on it. The solve starts from the driver,
        # in ONE matrix call (no driver->d1 leg priced on top), and the totals are the published order driven
        # from the driver. It used to start at d1's door AND add the driver->d1 leg: 35 km for a 15.8 km route.
        assert len(calls) == 1 and calls[0][0] == DRIVER_NOW
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW
        point_of = {d1.id: (41.35, 69.32), d2.id: (41.32, 69.26), d3.id: (41.315, 69.255)}
        path = [DRIVER_NOW] + [point_of[did] for did in result.optimized_order]
        driven = _matrix_from_points(path)
        assert float(result.total_distance_km) == pytest.approx(
            sum(driven[(k, k + 1)]["distance_km"] for k in range(len(path) - 1)), abs=0.01
        )
        extra = result.extra_data or {}
        assert extra["start_source"] != "committed_stop"
        assert [leg["delivery_id"] for leg in extra["legs"]] == result.optimized_order
        # The bot still marks the stop he is driving to.
        assert extra["committed_delivery_id"] == d1.id

    def test_committed_stop_pinned_further_down_still_leads(
        self, db, working_driver, sample_user, sample_order
    ):
        """The admin pinned the committed stop itself to slot 2 (and d4 to slot 1), nothing to slot 0. As on a
        locked route that is not re-solved (`hoist_committed`), it leads: the solve is anchored on it, not stuck
        between a start at its door and a slot further down (route audit B9). Its pin has done its job and is
        released (`admin_pins`); d4's holds."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.35, 69.32)
        d1.status = DeliveryStatus.IN_TRANSIT
        db.session.add(
            DeliveryStatusHistory(
                delivery_id=d1.id,
                old_status=DeliveryStatus.PICKED_UP,
                new_status=DeliveryStatus.IN_TRANSIT,
                changed_by=working_driver.id,
                changed_at=datetime.now(timezone.utc),
            )
        )
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        d4 = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.28)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d4.id, d1.id],
            manual_override=True,
            pinned_stops={str(d1.id): 2, str(d4.id): 1},
        )
        db.session.add(route)
        db.session.commit()
        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        calls = []

        def measured(points, traffic=True, use_cache=True):
            calls.append([tuple(p) for p in points])
            return _matrix_from_points(points), "haversine"

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=measured):
            result = svc.optimize_for_driver(working_driver.id)

        assert result.optimized_order[:2] == [d1.id, d4.id]
        assert result.pinned_stops == {str(d4.id): 1}
        assert calls[0][0] == (41.35, 69.32)  # the tail is solved from d1's door ...
        assert calls[1] == [DRIVER_NOW, (41.35, 69.32)]  # ... and the leg to it priced once
        extra = result.extra_data or {}
        assert extra["start_source"] == "committed_stop"
        assert extra["committed_delivery_id"] == d1.id
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW


class TestOverrideAllStopsGone:
    def test_all_stops_completed_clears_the_spent_override(
        self, db, working_driver, sample_user, sample_order
    ):
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            pinned_stops={str(d2.id): 0},
        )
        db.session.add(route)
        d1.status = DeliveryStatus.DELIVERED
        d2.status = DeliveryStatus.DELIVERED
        db.session.commit()
        route_id = route.id

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix") as matrix:
            result = svc.optimize_for_driver(working_driver.id)

        matrix.assert_not_called()
        assert result is None

        # Force a fresh SELECT — proves the clearing was actually committed,
        # not just mutated on the in-memory object this test happens to hold.
        db.session.expire_all()
        persisted = DeliveryRoute.query.get(route_id)
        assert persisted.manual_override is False
        assert persisted.pinned_stops == {}
        assert persisted.optimized_order == []


class TestOverrideGrow:
    def test_new_stop_resolves_unpinned_and_keeps_the_pin(
        self, db, working_driver, sample_user, sample_order
    ):
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.34, 69.30)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            pinned_stops={str(d2.id): 0},
        )
        db.session.add(route)
        db.session.commit()

        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        svc = RouteOptimizationService()
        with patch.object(
            svc.maps,
            "get_distance_matrix",
            side_effect=lambda points, traffic=True, use_cache=True: (
                _matrix_from_points(points),
                "haversine",
            ),
        ):
            result = svc.optimize_for_driver(working_driver.id)

        assert result.manual_override is True
        assert result.optimized_order[0] == d2.id          # pin held slot 0
        assert sorted(result.optimized_order) == sorted([d1.id, d2.id, d3.id])


class TestOverrideGrowHysteresisInteraction:
    """Route-UX plan 2026-08-11 review round: admin pins are a load-bearing
    product feature (dispatch pins urgent stops to the front of the queue),
    and the stability gate must never weaken that. `_apply_override_policy`
    only falls through to a real re-solve when a pinned route strictly grew
    (`keep_override`); since owner decision D7 the gate also weighs joins, so
    it skips that case by an explicit `not keep_override` guard. These tests
    lock that in with real, adversarial scenarios rather than only a
    comment."""

    def test_grown_set_publishes_despite_a_negative_naive_gain_and_keeps_the_pin(
        self, db, working_driver, sample_user, sample_order
    ):
        """d1 (created first) and d2 (created second) give matrix indices
        1 and 2 respectively (id-ascending); d3 (added below) is index 3.
        The admin pinned d2 to slot 0. Distances are scripted so that the
        OLD 2-stop order [d2, d1], RE-COSTED ON THE NEW (post-grow) matrix,
        looks *cheaper* than the real 3-stop re-solve: prev [d2,d1] costs
        8+6=14; the actual re-solve [d2,d3,d1] costs 8+5+4=17. A naive
        `prev_min - total_min` would be 14-17 = -3 -- decisively below both
        ROUTE_RESEQUENCE_MIN_GAIN_MINUTES and ROUTE_RESEQUENCE_MIN_GAIN_RATIO.
        A gate that compared them would suppress this and silently drop d3
        from the published route. It must not: a pinned route that grew is
        never gated, and the admin's pin on d2 must still hold slot 0
        afterwards."""
        d1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        d2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[d2.id, d1.id],
            manual_override=True,
            pinned_stops={str(d2.id): 0},
        )
        db.session.add(route)
        db.session.commit()

        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        # Matrix indices follow `deliveries` (id-ascending): 0=start, 1=d1,
        # 2=d2, 3=d3.
        matrix_fn = _fixed_matrix_factory({
            (0, 1): 10.0, (0, 2): 8.0, (0, 3): 9.0,
            (1, 0): 10.0, (1, 2): 6.0, (1, 3): 4.0,
            (2, 0): 8.0, (2, 1): 6.0, (2, 3): 5.0,
            (3, 0): 9.0, (3, 1): 4.0, (3, 2): 5.0,
        })

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=matrix_fn):
            result = svc.optimize_for_driver(working_driver.id)

        assert result.optimized_order[0] == d2.id  # admin pin still holds slot 0
        assert d3.id in result.optimized_order      # the grown set published
        assert sorted(result.optimized_order) == sorted([d1.id, d2.id, d3.id])
        assert result.manual_override is True
        assert result.pinned_stops == {str(d2.id): 0}  # pin untouched, unclamped-away
        m = (result.extra_data or {})["materiality"]
        assert m["set_changed"] is True
        assert m["sequence_changed"] is True


    def test_a_pinned_route_that_grew_is_re_solved_even_when_its_order_would_pass_the_stability_gate(
        self, db, working_driver, sample_user, sample_order
    ):
        """Owner decision D7 keeps the published order when a stop joins, but never on an admin's locked route:
        a pinned route that grew is re-solved around its pins (D4). Here the admin's order [p2, p1, p3] with the
        joined stop at its cheapest slot respects the pin and is only 3 min longer than the solve, so without the
        `not keep_override` guard the stability gate would publish it.

        Matrix indices (id-ascending): 0 = start, 1 = p1, 2 = p2, 3 = p3, 4 = the joined stop. Kept [p2, p1, p3, j] =
        8 + 10 + 10 + 5 = 33; the solve with p2 at slot 0, [p2, p3, p1, j] = 8 + 9 + 10 + 3 = 30."""
        p1 = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        p2 = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        p3 = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        db.session.add(
            DeliveryRoute(
                name="r",
                delivery_person_id=working_driver.id,
                start_location_lat=41.30,
                start_location_lng=69.24,
                route_date=datetime.now(timezone.utc),
                optimized_order=[p2.id, p1.id, p3.id],
                manual_override=True,
                pinned_stops={str(p2.id): 0},
            )
        )
        db.session.commit()
        joined = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        legs = {(i, j): 30.0 for i in range(5) for j in range(5) if i != j}
        legs.update({(0, 2): 8.0, (2, 1): 10.0, (2, 3): 9.0, (1, 3): 10.0, (3, 1): 10.0, (1, 4): 3.0, (3, 4): 5.0})
        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=_fixed_matrix_factory(legs)):
            result = svc.optimize_for_driver(working_driver.id, trigger="admin_dispatch")

        assert result.optimized_order == [p2.id, p3.id, p1.id, joined.id]
        assert result.manual_override is True
        assert result.pinned_stops == {str(p2.id): 0}


class TestClampPins:
    def test_drops_missing_and_compacts_positions(self):
        clamped = RouteOptimizationService.clamp_pins({"7": 0, "9": 5, "11": 2}, [7, 11])
        assert clamped == {"7": 0, "11": 1}

    def test_empty_input_is_empty_dict(self):
        assert RouteOptimizationService.clamp_pins(None, [1, 2]) == {}


def _set_off(db, delivery, driver, minutes_ago=0):
    """The driver taps On the way to `delivery` (`minutes_ago` minutes ago): the committed stop is the latest such."""
    delivery.status = DeliveryStatus.IN_TRANSIT
    db.session.add(
        DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=DeliveryStatus.PICKED_UP,
            new_status=DeliveryStatus.IN_TRANSIT,
            changed_by=driver.id,
            changed_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago),
        )
    )
    db.session.commit()


def _haversine(points, traffic=True, use_cache=True):
    return _matrix_from_points(points), "haversine"


def _locked(db, driver, order, pins):
    route = DeliveryRoute(
        name="r",
        delivery_person_id=driver.id,
        start_location_lat=41.30,
        start_location_lng=69.24,
        route_date=datetime.now(timezone.utc),
        optimized_order=[d.id for d in order],
        manual_override=True,
        pinned_stops={str(d.id): slot for d, slot in pins.items()},
    )
    db.session.add(route)
    db.session.commit()
    return route


class TestCommittedStopPinIsReleased:
    """Review of batch 5: a pin the admin put on a stop further down must not turn into a slot-0 pin when the
    driver sets off to that stop and it moves to the front (D3). Kept and re-anchored, it read as the admin pinning
    slot 0, so the next stop he set off to could never lead."""

    def test_the_next_stop_he_sets_off_to_leads(self, db, working_driver, sample_user, sample_order):
        a = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        x = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        b = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        c = make_delivery(db, working_driver, sample_user, sample_order, 41.34, 69.28)
        _locked(db, working_driver, [a, x, b, c], {c: 3, x: 1})
        _set_off(db, c, working_driver, minutes_ago=10)

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=_haversine):
            first = svc.optimize_for_driver(working_driver.id)
        assert first.optimized_order == [c.id, a.id, x.id, b.id]
        assert first.pinned_stops == {str(x.id): 2}  # c's pin went with the hoist; x's moved with its stop

        _set_off(db, b, working_driver)  # c is still on the way: a driver may have two stops started
        with patch.object(svc.maps, "get_distance_matrix", side_effect=_haversine):
            second = svc.optimize_for_driver(working_driver.id)
        assert second.optimized_order[0] == b.id
        assert (second.extra_data or {})["committed_delivery_id"] == b.id

    def test_a_slot_zero_pin_on_it_is_the_admins_and_stays(self, db, working_driver, sample_user, sample_order):
        a = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        c = make_delivery(db, working_driver, sample_user, sample_order, 41.34, 69.28)
        b = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        _locked(db, working_driver, [c, a, b], {c: 0})
        _set_off(db, c, working_driver, minutes_ago=10)
        _set_off(db, b, working_driver)

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=_haversine):
            route = svc.optimize_for_driver(working_driver.id)
        assert route.optimized_order[0] == c.id  # the admin pinned c first (D3)
        assert route.pinned_stops == {str(c.id): 0}

    def test_the_re_solve_around_pins_does_not_persist_it_either(self, db, working_driver, sample_user, sample_order):
        a = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        x = make_delivery(db, working_driver, sample_user, sample_order, 41.32, 69.26)
        c = make_delivery(db, working_driver, sample_user, sample_order, 41.34, 69.28)
        _locked(db, working_driver, [a, x, c], {c: 2, x: 1})
        _set_off(db, c, working_driver)
        joined = make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=_haversine):
            route = svc.optimize_for_driver(working_driver.id)
        assert route.optimized_order[0] == c.id
        assert joined.id in route.optimized_order
        assert str(c.id) not in route.pinned_stops
        assert route.pinned_stops == {str(x.id): route.optimized_order.index(x.id)}


class TestDepartedStopsPinDoesNotHoldTheHead:
    def test_a_delivered_stops_slot_zero_pin_no_longer_refuses_the_anchor(
        self, db, working_driver, sample_user, sample_order
    ):
        """Review of batch 5: the Orders page marks D delivered without editing the route row, so D and its slot-0
        pin are still stored when a new stop joins. The re-solve reads the pins re-anchored to the stops still on
        the route (`admin_pins`): D's pin is gone, the stop the driver is driving to leads, B keeps its place
        after it."""
        d = make_delivery(db, working_driver, sample_user, sample_order, 41.36, 69.33)
        a = make_delivery(db, working_driver, sample_user, sample_order, 41.31, 69.25)
        b = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        c = make_delivery(db, working_driver, sample_user, sample_order, 41.34, 69.28)
        _locked(db, working_driver, [d, a, b, c], {d: 0, b: 2})
        _set_off(db, a, working_driver)
        d.status = DeliveryStatus.DELIVERED
        make_delivery(db, working_driver, sample_user, sample_order, 41.315, 69.255)
        db.session.commit()

        calls = []

        def measured(points, traffic=True, use_cache=True):
            calls.append([tuple(p) for p in points])
            return _matrix_from_points(points), "haversine"

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=measured):
            route = svc.optimize_for_driver(working_driver.id)
        assert route.optimized_order[:2] == [a.id, b.id]
        assert (route.extra_data or {})["start_source"] == "committed_stop"
        assert calls[0][0] == (41.31, 69.25)
        assert route.pinned_stops == {str(b.id): 1}
