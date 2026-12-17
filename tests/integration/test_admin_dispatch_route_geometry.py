"""The dispatch map's road geometry: a polyline per route, and nothing else.

The per-stop km/min used to ride on this endpoint, measured by the same paid provider call as the polyline (Google
in production) from the route's stored start. They now come from the route's own measurement, published on the
snapshot (`routes[].legs`, see tests/integration/test_dispatch_locked_route_follows_driver.py and
tests/unit/test_route_measured_legs.py), so this endpoint only has to draw the road. It draws it from the self-hosted
OSRM (never Google, owner rule 2026-11-03) and caches it under the route's `geometry_key`, which the snapshot publishes:
the stops in order and the start on a ~150 m grid (route audit 2026-12-12, §2D).
"""

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app.models.delivery import Delivery, DeliveryRoute
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services import dispatch_service, route_optimization_service
from business_app.services.dispatch_service import DispatchService
from shared.enums import DeliveryStatus, OrderStatus
from shared.settings import get_setting


def _noon_of(day: date) -> datetime:
    """Noon of an operator-local (Tashkent) day, as the UTC instant the columns store.

    The app's day is Tashkent's. The host's `date.today()` and the UTC date are still yesterday between 00:00 and
    05:00 there, so no test here takes a day from them."""
    return datetime.combine(day, time(12), tzinfo=DispatchService._tz()).astimezone(timezone.utc)


def _delivery(db, user, *, order_number, lat, lng, driver_id):
    address = UserAddress(
        user_id=user.id, full_address="Chilonzor 12", city="Tashkent",
        latitude=lat, longitude=lng,
    )
    db.session.add(address)
    db.session.flush()
    order = Order(
        user_id=user.id,
        order_number=order_number,
        status=OrderStatus.OUT_FOR_DELIVERY,
        delivery_address_id=address.id,
        delivery_date=_noon_of(DispatchService.today()),
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=driver_id,
        status=DeliveryStatus.ASSIGNED,
        scheduled_date=_noon_of(DispatchService.today()),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.flush()
    return delivery


def _route(db, driver_id, delivery_ids):
    route = DeliveryRoute(
        name="r",
        delivery_person_id=driver_id,
        start_location_lat=41.30,
        start_location_lng=69.24,
        route_date=_noon_of(DispatchService.today()),
        optimized_order=delivery_ids,
    )
    db.session.add(route)
    db.session.commit()
    return route


def _get(client, headers, driver_id, query=""):
    response = client.get(f"/api/v1/admin/dispatch/routes/{driver_id}/geometry{query}", headers=headers)
    assert response.status_code == 200
    return response.get_json()["data"]


def _road(**overrides):
    payload = {"geometry": [[41.30, 69.24], [41.31, 69.25]], "distance_km": 6.0, "duration_minutes": 16.0}
    payload.update(overrides)
    return patch("business_app.api.admin_dispatch.MapsService.get_road_route", return_value=payload)


@pytest.mark.integration
class TestPolyline:
    def test_draws_from_the_route_start_through_the_stops_in_order(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        first = _delivery(db, sample_user, order_number="ORD-GEO-1", lat=41.31, lng=69.25,
                          driver_id=delivery_driver.id)
        second = _delivery(db, sample_user, order_number="ORD-GEO-2", lat=41.33, lng=69.29,
                           driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [first.id, second.id])

        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        get_route.assert_called_once_with(41.30, 69.24, 41.33, 69.29, waypoints=[(41.31, 69.25)])
        assert data["geometry"] == [[41.30, 69.24], [41.31, 69.25]]
        assert data["approximate"] is False
        assert "legs" not in data and "leg_delivery_ids" not in data

    def test_a_stop_without_coordinates_is_left_out_of_the_road(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        first = _delivery(db, sample_user, order_number="ORD-GEO-G1", lat=41.31, lng=69.25,
                          driver_id=delivery_driver.id)
        ungeocoded = _delivery(db, sample_user, order_number="ORD-GEO-G2", lat=None, lng=None,
                               driver_id=delivery_driver.id)
        third = _delivery(db, sample_user, order_number="ORD-GEO-G3", lat=41.33, lng=69.29,
                          driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [first.id, ungeocoded.id, third.id])

        with _road() as get_route:
            _get(client, admin_auth_headers, delivery_driver.id)

        get_route.assert_called_once_with(41.30, 69.24, 41.33, 69.29, waypoints=[(41.31, 69.25)])

    def test_a_failed_provider_call_degrades_to_an_approximate_map(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-FAIL", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        with patch("business_app.api.admin_dispatch.MapsService.get_road_route", side_effect=Exception("down")):
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["geometry"] is None
        assert data["approximate"] is True

    def test_a_route_with_no_resolvable_stops_draws_nothing(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        ungeocoded = _delivery(db, sample_user, order_number="ORD-GEO-NOSTOP", lat=None, lng=None,
                               driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [ungeocoded.id])

        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        get_route.assert_not_called()
        assert data["geometry"] is None
        assert data["approximate"] is False


@pytest.mark.integration
class TestGeometryCache:
    @staticmethod
    def _cached_ttls(driver_id):
        from business_app import redis_client

        from shared.redis_keyspace import RedisKeyspace

        return [redis_client.ttl(key) for key in redis_client.keys(RedisKeyspace.dispatch_route_geometry(driver_id, "*"))]

    def test_a_drawn_road_is_kept_for_the_full_cache_window(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        negative_ttl = get_setting("GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS")

        delivery = _delivery(db, sample_user, order_number="ORD-GEO-TTL1", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        with _road():
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["retry_after_seconds"] is None, "a drawn road is never asked for again until the stops change"
        ttls = self._cached_ttls(delivery_driver.id)
        assert len(ttls) == 1 and ttls[0] > negative_ttl

    def test_an_answer_without_a_road_is_kept_only_briefly(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """OSRM answered but drew no line: the next polls reuse it, yet the road is tried again within a minute."""
        negative_ttl = get_setting("GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS")

        delivery = _delivery(db, sample_user, order_number="ORD-GEO-TTL2", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        with _road(geometry=None) as get_route:
            first = _get(client, admin_auth_headers, delivery_driver.id)
            second = _get(client, admin_auth_headers, delivery_driver.id)

        assert first["approximate"] is True and first["cached"] is False
        # The page polls on this, so dashed legs turn into the road once OSRM draws again.
        assert first["retry_after_seconds"] == negative_ttl
        assert second["cached"] is True
        get_route.assert_called_once()
        ttls = self._cached_ttls(delivery_driver.id)
        assert len(ttls) == 1 and 0 < ttls[0] <= negative_ttl

    def test_a_failed_call_is_not_cached(self, client, db, admin_auth_headers, delivery_driver, sample_user):
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-TTL3", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        negative_ttl = get_setting("GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS")

        with patch("business_app.api.admin_dispatch.MapsService.get_road_route", side_effect=Exception("down")):
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["retry_after_seconds"] == negative_ttl
        assert self._cached_ttls(delivery_driver.id) == []

    def test_an_unchanged_route_is_served_from_cache(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """The board polls; an unchanged route must not pay the routing provider again."""
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-C1", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        with _road() as get_route:
            assert _get(client, admin_auth_headers, delivery_driver.id)["cached"] is False
            assert _get(client, admin_auth_headers, delivery_driver.id)["cached"] is True

        get_route.assert_called_once()

    def test_a_reordered_route_is_drawn_again(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        first = _delivery(db, sample_user, order_number="ORD-GEO-R1", lat=41.31, lng=69.25,
                          driver_id=delivery_driver.id)
        second = _delivery(db, sample_user, order_number="ORD-GEO-R2", lat=41.33, lng=69.29,
                           driver_id=delivery_driver.id)
        route = _route(db, delivery_driver.id, [first.id, second.id])
        with _road():
            _get(client, admin_auth_headers, delivery_driver.id)

        route.optimized_order = [second.id, first.id]
        db.session.commit()
        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["cached"] is False
        get_route.assert_called_once_with(41.30, 69.24, 41.31, 69.25, waypoints=[(41.33, 69.29)])

    def test_a_moved_start_is_drawn_from_the_new_start(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """The start moves with the driver (each delivery re-measures the route from the driver's door); a cached
        road from the old start must not be served for it."""
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-S1", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        route = _route(db, delivery_driver.id, [delivery.id])
        with _road():
            _get(client, admin_auth_headers, delivery_driver.id)

        route.start_location_lat, route.start_location_lng = 41.305, 69.27
        db.session.commit()
        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["cached"] is False
        get_route.assert_called_once_with(41.305, 69.27, 41.31, 69.25, waypoints=None)

    def test_gps_jitter_at_the_start_reuses_the_cached_road(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """A status tap re-measures the route from a fix a few metres away: same ~150 m cell, same line."""
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-S2", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        route = _route(db, delivery_driver.id, [delivery.id])
        with _road():
            _get(client, admin_auth_headers, delivery_driver.id)

        route.start_location_lat, route.start_location_lng = 41.30003, 69.24004  # about 5 m away
        db.session.commit()
        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        assert data["cached"] is True
        get_route.assert_not_called()

    def test_a_zero_move_threshold_still_draws_the_line(
        self, app, client, db, admin_auth_headers, delivery_driver, sample_user, monkeypatch
    ):
        """0 is a valid re-plan setting ("re-plan on every move"); the line's grid has a 1 m floor, not a division by
        zero on the whole board."""
        monkeypatch.setitem(app.config, "ROUTE_OPTIMIZE_MIN_MOVE_METERS", 0)
        delivery = _delivery(db, sample_user, order_number="ORD-GEO-Z", lat=41.31, lng=69.25,
                             driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [delivery.id])

        with _road():
            assert _get(client, admin_auth_headers, delivery_driver.id)["geometry"] is not None
        assert client.get("/api/v1/admin/dispatch/snapshot", headers=admin_auth_headers).status_code == 200

    def test_the_line_is_cached_under_the_key_the_snapshot_publishes(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """One identity of the line (`DispatchService.geometry_key`): the page keys its query on the snapshot's
        `geometry_key`, the endpoint caches under it, so the page asks again exactly when the cached line is stale."""
        from business_app import redis_client
        from shared.redis_keyspace import RedisKeyspace

        first = _delivery(db, sample_user, order_number="ORD-GEO-K1", lat=41.31, lng=69.25,
                          driver_id=delivery_driver.id)
        second = _delivery(db, sample_user, order_number="ORD-GEO-K2", lat=41.33, lng=69.29,
                           driver_id=delivery_driver.id)
        route = _route(db, delivery_driver.id, [first.id, second.id])
        with _road():
            _get(client, admin_auth_headers, delivery_driver.id)

        board = client.get("/api/v1/admin/dispatch/snapshot", headers=admin_auth_headers)
        assert board.status_code == 200
        [published] = [r for r in board.get_json()["data"]["routes"] if r["driver_id"] == delivery_driver.id]
        assert redis_client.exists(RedisKeyspace.dispatch_route_geometry(delivery_driver.id, published["geometry_key"]))

        route.start_location_lat, route.start_location_lng = 41.305, 69.27  # the driver moved on
        db.session.commit()
        board = client.get("/api/v1/admin/dispatch/snapshot", headers=admin_auth_headers)
        [moved] = [r for r in board.get_json()["data"]["routes"] if r["driver_id"] == delivery_driver.id]
        assert moved["geometry_key"] != published["geometry_key"]


@pytest.mark.integration
class TestGeometryFollowsTheSelectedDay:
    """The polyline endpoint resolved the driver's route with `current_route(driver_id)` — today's, always — while
    the snapshot beside it took a `date`. Picking another day therefore redrew that day's orders under today's road."""

    @pytest.fixture(
        autouse=True,
        params=[
            pytest.param(datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc), id="13:00-local"),
            pytest.param(datetime(2026, 12, 1, 21, 30, tzinfo=timezone.utc), id="02:30-local-utc-date-behind"),
        ],
    )
    def wall_clock(self, request, monkeypatch):
        """Every day question is asked at daytime and between 00:00 and 05:00 local, where the UTC date is behind."""
        frozen_utc = request.param

        class _Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen_utc.astimezone(tz) if tz else frozen_utc.replace(tzinfo=None)

        monkeypatch.setattr(dispatch_service, "datetime", _Frozen)
        monkeypatch.setattr(route_optimization_service, "datetime", _Frozen)

    def test_asking_for_another_day_does_not_return_todays_route(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        today_stop = _delivery(db, sample_user, order_number="ORD-DAY-1", lat=41.31, lng=69.25,
                               driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [today_stop.id])

        yesterday = (DispatchService.today() - timedelta(days=1)).isoformat()
        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id, f"?date={yesterday}")

        get_route.assert_not_called()
        assert data["geometry"] is None

    def test_another_days_route_is_drawn_through_its_own_stops_only(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """As the snapshot lists it: a past day's route does not grow by a stop the driver holds today but that
        route never sequenced."""
        past = _delivery(db, sample_user, order_number="ORD-DAY-P", lat=41.31, lng=69.25,
                         driver_id=delivery_driver.id)
        _delivery(db, sample_user, order_number="ORD-DAY-T", lat=41.33, lng=69.29, driver_id=delivery_driver.id)
        route = _route(db, delivery_driver.id, [past.id])
        yesterday = DispatchService.today() - timedelta(days=1)
        route.route_date = _noon_of(yesterday)
        db.session.commit()

        with _road() as get_route:
            _get(client, admin_auth_headers, delivery_driver.id, f"?date={yesterday}")
        board = client.get(f"/api/v1/admin/dispatch/snapshot?date={yesterday}", headers=admin_auth_headers)

        get_route.assert_called_once_with(41.30, 69.24, 41.31, 69.25, waypoints=None)
        [listed] = [r for r in board.get_json()["data"]["routes"] if r["driver_id"] == delivery_driver.id]
        assert [s["delivery_id"] for s in listed["stops"]] == [past.id]

    def test_omitting_the_day_still_means_today(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        stop = _delivery(db, sample_user, order_number="ORD-DAY-2", lat=41.31, lng=69.25,
                         driver_id=delivery_driver.id)
        _route(db, delivery_driver.id, [stop.id])

        with _road() as get_route:
            data = _get(client, admin_auth_headers, delivery_driver.id)

        get_route.assert_called_once_with(41.30, 69.24, 41.31, 69.25, waypoints=None)
        assert data["geometry"] is not None

    def test_a_malformed_day_is_a_400_rather_than_silently_meaning_today(
        self, client, db, admin_auth_headers, delivery_driver
    ):
        response = client.get(
            f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/geometry?date=not-a-date",
            headers=admin_auth_headers,
        )
        assert response.status_code == 400
