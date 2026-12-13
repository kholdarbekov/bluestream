"""A locked route keeps the admin's order but follows the driver (owner decision D1/D6, 2026-12-12).

Reported bug: after dispatch saved a driver's route, its legs, totals and the bot's finish time were all measured
from the start of the route's LAST SOLVE — wherever the driver happened to be when it was last optimised — for the
rest of the day, as if the driver never moved. These pin the fix:

* the 'unchanged' and 'shrank' branches re-measure the admin's order from the driver's current position;
* a stationary location ping on a locked route is debounced like on any other route (D6);
* a failed measurement keeps the old start AND the old totals together, flagged stale;
* every solve clears `metrics_stale` (it was never cleared, so "≈" stuck on most routes all day);
* the bot's finish time counts from the measurement, and is withheld while the figures are stale;
* an admin save measures from the driver, not from the frozen start.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app.models.delivery import DeliveryPerson, DeliveryRoute
from business_app.services.route_edit_service import RouteEditService
from business_app.services.route_optimization_service import RouteOptimizationService
from shared.enums import DeliveryStatus
from tests.unit.test_route_optimization_override import (
    DRIVER_NOW,
    FROZEN_START,
    _recording_matrix,
    make_delivery,
)

pytestmark = pytest.mark.unit


def _locked_route(db, driver, order, *, start=FROZEN_START, **extra_fields):
    route = DeliveryRoute(
        name="r",
        delivery_person_id=driver.id,
        start_location_lat=start[0],
        start_location_lng=start[1],
        route_date=datetime.now(timezone.utc),
        optimized_order=list(order),
        manual_override=True,
        total_distance_km=122.0,
        estimated_duration_minutes=221,
        **extra_fields,
    )
    db.session.add(route)
    db.session.commit()
    return route


def _two_stops(db, driver, sample_user, sample_order):
    d1 = make_delivery(db, driver, sample_user, sample_order, 41.31, 69.25)
    d2 = make_delivery(db, driver, sample_user, sample_order, 41.32, 69.26)
    return d1, d2


def _move_driver(db, driver, lat, lng):
    person = DeliveryPerson.query.filter_by(user_id=driver.id).first()
    person.update_location(lat, lng)
    db.session.commit()


class TestLocationDebounceOnALockedRoute:
    def test_a_ping_right_after_a_measurement_is_debounced_without_a_matrix_call(
        self, db, working_driver, sample_user, sample_order
    ):
        """Only the time window can debounce this one: the driver moved ~700 m, and the route was SOLVED hours
        ago — it was re-measured seconds ago, and that is what the window counts from."""
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            extra_data={
                "last_optimized_at": (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(),
                "metrics_measured_at": datetime.now(timezone.utc).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
            },
        )
        _move_driver(db, working_driver, 41.305, 69.245)

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="location_update")

        assert result is None
        assert svc.last_skip_reason == "location_debounced"
        assert calls == []

    def test_a_real_move_after_the_window_remeasures_from_the_new_position(
        self, db, working_driver, sample_user, sample_order
    ):
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            extra_data={
                "metrics_measured_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
            },
        )
        _move_driver(db, working_driver, 41.305, 69.245)  # ~700 m, over the 150 m threshold

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="location_update")

        assert calls == [[(41.305, 69.245), (41.32, 69.26), (41.31, 69.25)]]
        assert (result.start_location_lat, result.start_location_lng) == (41.305, 69.245)
        assert result.extra_data["last_driver_location"] == [41.305, 69.245]
        assert result.optimized_order == [d2.id, d1.id]

    def test_stale_figures_are_never_debounced(self, db, working_driver, sample_user, sample_order):
        """A stop moved on or off the route without a re-measure: the next ping is the chance to correct it."""
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            extra_data={
                "metrics_measured_at": datetime.now(timezone.utc).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
                "metrics_stale": True,
            },
        )

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="location_update")

        assert len(calls) == 1
        assert result.extra_data["metrics_stale"] is False

    def test_a_status_trigger_is_never_debounced(self, db, working_driver, sample_user, sample_order):
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            extra_data={
                "metrics_measured_at": datetime.now(timezone.utc).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
            },
        )

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="in_transit")

        assert len(calls) == 1
        assert result is not None


    def test_a_still_driver_after_the_window_is_debounced_by_distance(
        self, db, working_driver, sample_user, sample_order
    ):
        """Last measured from where the driver still is: nothing to re-measure."""
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            start=DRIVER_NOW,
            extra_data={
                "metrics_measured_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
            },
        )

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="location_update")

        assert result is None
        assert calls == []

    def test_a_still_driver_whose_start_moved_with_time_alone_is_remeasured(
        self, app, db, working_driver, sample_user, sample_order, monkeypatch
    ):
        """Batch-2 review: the route was last measured from the depot (the driver had just loaded, so the leg still
        started there). He has not moved since, but the loading allowance is over and his fresh position is now the
        start, as the customer ETA already has it. The ping must re-measure, not be debounced by distance."""
        from business_app.utils.helpers import get_warehouse_coordinates

        # Not the default warehouse, which sits ~55 m from `working_driver`: under the 150 m threshold itself.
        monkeypatch.setitem(app.config, "WAREHOUSE_LATITUDE", 41.4111)
        monkeypatch.setitem(app.config, "WAREHOUSE_LONGITUDE", 69.5222)
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            start=get_warehouse_coordinates(),
            extra_data={
                "metrics_measured_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
                "last_driver_location": list(DRIVER_NOW),
                "start_source": "depot_departure",
            },
        )

        svc = RouteOptimizationService()
        fake, calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="location_update")

        assert calls == [[DRIVER_NOW, (41.32, 69.26), (41.31, 69.25)]]
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW
        assert result.extra_data["start_source"] == "driver_live"
        assert result.optimized_order == [d2.id, d1.id]


class TestAFailedMeasurement:
    def test_keeps_the_old_start_and_totals_together_and_flags_them(
        self, db, working_driver, sample_user, sample_order
    ):
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        route = _locked_route(db, working_driver, [d2.id, d1.id], extra_data={})

        svc = RouteOptimizationService()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=RuntimeError("provider down")):
            result = svc.optimize_for_driver(working_driver.id, trigger="delivery")

        assert result.id == route.id
        assert result.optimized_order == [d2.id, d1.id]
        assert (result.start_location_lat, result.start_location_lng) == FROZEN_START
        assert result.total_distance_km == 122.0
        assert result.extra_data["metrics_stale"] is True


class TestASolveClearsTheStaleFlag:
    def test_an_unlocked_solve_after_a_drop_is_no_longer_stale(
        self, db, working_driver, sample_user, sample_order
    ):
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        d3 = make_delivery(db, working_driver, sample_user, sample_order, 41.33, 69.27)
        route = DeliveryRoute(
            name="r",
            delivery_person_id=working_driver.id,
            start_location_lat=FROZEN_START[0],
            start_location_lng=FROZEN_START[1],
            route_date=datetime.now(timezone.utc),
            optimized_order=[d1.id, d2.id, d3.id],
        )
        db.session.add(route)
        db.session.commit()
        # The driver finishes d1: the status path drops it and flags the figures (StaffService).
        d1.status = DeliveryStatus.DELIVERED
        RouteOptimizationService.drop_from_route(working_driver.id, d1.id, replan="delivery")
        db.session.commit()
        assert route.extra_data["metrics_stale"] is True

        svc = RouteOptimizationService()
        fake, _calls = _recording_matrix()
        with patch.object(svc.maps, "get_distance_matrix", side_effect=fake):
            result = svc.optimize_for_driver(working_driver.id, trigger="delivery")

        assert result.extra_data["metrics_stale"] is False
        assert result.extra_data["metrics_measured_at"]
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW


class TestFinishTime:
    def test_the_measured_duration_no_longer_makes_a_finish_time(
        self, db, working_driver, sample_user, sample_order
    ):
        """Owner decision D13: the card's finish is the ETA engine's arrival at the last stop, handed in by the
        endpoint (`eta_plan.published`); a fresh measurement of 221 min makes none of its own."""
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        measured_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        _locked_route(
            db, working_driver, [d2.id, d1.id],
            extra_data={"metrics_measured_at": measured_at.isoformat()},
        )
        svc = RouteOptimizationService()

        assert svc.build_route_summary(working_driver.id, remaining_count=2, finish_eta=None)["finish_eta"] is None
        engine_finish = (measured_at + timedelta(minutes=95)).isoformat()
        summary = svc.build_route_summary(working_driver.id, remaining_count=2, finish_eta=engine_finish)
        assert summary["finish_eta"] == engine_finish


class TestAdminSave:
    def test_measures_the_saved_order_from_the_driver_not_the_frozen_start(
        self, db, working_driver, sample_user, sample_order, admin_user
    ):
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        route = _locked_route(db, working_driver, [d1.id, d2.id], extra_data={})
        route.manual_override = False
        db.session.commit()

        fake, calls = _recording_matrix()
        with patch("business_app.services.route_edit_service.notify_route_updated"), patch(
            "business_app.services.route_optimization_service.MapsService.get_distance_matrix",
            side_effect=lambda points, traffic=True: fake(points, traffic),
        ):
            result = RouteEditService.set_stop_order(
                driver_id=working_driver.id,
                ordered_delivery_ids=[d2.id, d1.id],
                pinned={},
                actor_id=admin_user.id,
                expected_delivery_ids=[d1.id, d2.id],
            )

        assert calls == [[DRIVER_NOW, (41.32, 69.26), (41.31, 69.25)]]
        assert (result.start_location_lat, result.start_location_lng) == DRIVER_NOW
        assert result.total_distance_km == 4.0
        assert result.estimated_duration_minutes == 18
        assert result.extra_data["metrics_stale"] is False
        assert result.extra_data["matrix_source"] == "osrm_selfhosted"
        assert result.manual_override is True

    def test_an_ungeocoded_stop_is_skipped_rather_than_failing_the_measurement(
        self, db, working_driver, sample_user, sample_order, admin_user
    ):
        """It used to raise, leaving every save on such a route flagged stale. The solver and the geometry
        endpoint both skip a stop without coordinates; the measurement now does the same."""
        d1, d2 = _two_stops(db, working_driver, sample_user, sample_order)
        d2.order.delivery_address.latitude = None
        d2.order.delivery_address.longitude = None
        _locked_route(db, working_driver, [d1.id, d2.id], extra_data={})

        fake, calls = _recording_matrix()
        with patch("business_app.services.route_edit_service.notify_route_updated"), patch(
            "business_app.services.route_optimization_service.MapsService.get_distance_matrix",
            side_effect=lambda points, traffic=True: fake(points, traffic),
        ):
            result = RouteEditService.set_stop_order(
                driver_id=working_driver.id,
                ordered_delivery_ids=[d2.id, d1.id],
                pinned={},
                actor_id=admin_user.id,
                expected_delivery_ids=[d1.id, d2.id],
            )

        assert calls == [[DRIVER_NOW, (41.31, 69.25)]]
        assert result.optimized_order == [d2.id, d1.id]
        assert result.extra_data["metrics_stale"] is False
