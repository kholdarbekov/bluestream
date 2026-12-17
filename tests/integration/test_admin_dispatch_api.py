"""Dispatch API.

The session-scoped `client` fixture leaks JWT cookies between tests, so the
403 cases send an explicit non-admin header rather than relying on "no auth".

NOTE on TestGeometry (deviation from the task-7 brief, documented per its own
"if the brief's code and tests disagree, STOP and tell me" instruction):
the brief's two geometry tests built their `DeliveryRoute` fixture with
`optimized_order=[]`. The brief's OWN implementation (Step 4) short-circuits
before ever calling `MapsService.get_road_route` or touching the cache whenever
`not route.optimized_order` — by design ("Do not build the snapshot to get
geometry coordinates" / degrade only when there is something to degrade).
With an empty `optimized_order`, both tests would hit that early return on
every call, so `cached` would be `False` on the second call (not `True` as
asserted) and `approximate` would be `False` on provider failure (not `True`
as asserted) — the assertions could never pass against the given
implementation. The implementation's short-circuit is correct and matches
the brief's own stated design; the fixtures were missing the one real,
geocoded `Delivery` needed to reach the cache/degrade code paths at all. Both
tests below add that delivery via a real `Order` + `UserAddress` and point
`optimized_order` at it — the assertions are otherwise unchanged from the
brief.
"""

from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest


class TestSnapshotEndpoint:
    def test_admin_gets_every_snapshot_section(self, client, db, admin_auth_headers):
        resp = client.get("/api/v1/admin/dispatch/snapshot", headers=admin_auth_headers)
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert set(data) >= {"date", "orders", "drivers", "routes", "pool", "unmapped"}

    def test_explicit_date_is_echoed_back(self, client, db, admin_auth_headers):
        resp = client.get("/api/v1/admin/dispatch/snapshot?date=2026-08-01", headers=admin_auth_headers)
        assert resp.get_json()["data"]["date"] == "2026-08-01"

    def test_malformed_date_is_a_400(self, client, db, admin_auth_headers):
        resp = client.get("/api/v1/admin/dispatch/snapshot?date=not-a-date", headers=admin_auth_headers)
        assert resp.status_code == 400

    def test_operator_is_forbidden(self, client, db, operator_auth_headers):
        resp = client.get("/api/v1/admin/dispatch/snapshot", headers=operator_auth_headers)
        assert resp.status_code == 403


def test_dispatch_snapshot_includes_order_dated_without_a_delivery(client, app, admin_user):
    """An order carrying only `delivery_date` and NO delivery row must still
    reach the board for its date. This is what makes 'no delivery row == not
    released' compatible with dispatch visibility, and it is the exact query
    that breaks if delivery_date's type changes without the filter changing.
    """
    from datetime import date, timedelta

    from flask_jwt_extended import create_access_token

    from business_app import db
    from business_app.models.order import Order
    from shared.enums import OrderStatus

    target = date.today() + timedelta(days=1)
    with app.app_context():
        order = Order(
            user_id=admin_user.id,
            status=OrderStatus.CONFIRMED,
            total_amount=50000,
            delivery_date=target,
            order_source="admin",
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})

    resp = client.get(
        f"/api/v1/admin/dispatch/snapshot?date={target.isoformat()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    payload = resp.get_json()["data"]
    seen = [o["order_id"] for o in payload["orders"]] + [u["order_id"] for u in payload["unmapped"]]
    assert order_id in seen
    # It has no delivery, so it is NOT in the claimable pool bucket.
    assert order_id not in [p["order_id"] for p in payload["pool"]]


def test_dispatch_snapshot_publishes_the_structured_delivery_window(client, app, admin_user):
    """The board carries the structured window, not the free-text slot string.

    `_order_entry` used to emit `time_slot` straight from the
    `orders.delivery_time_slot` column. That column is gone; the four window
    shapes (anytime / between / until / after) are published under
    `delivery_window`, formatted by the one module that names them
    (`business_app/utils/delivery_window.py`), so no client re-derives the
    shape from the raw times.
    """
    from datetime import date, time, timedelta

    from flask_jwt_extended import create_access_token

    from business_app import db
    from business_app.models.order import Order
    from business_app.models.user import UserAddress
    from shared.enums import OrderStatus

    target = date.today() + timedelta(days=1)
    with app.app_context():
        address = UserAddress(
            user_id=admin_user.id, full_address="Chilonzor 12", city="Tashkent",
            latitude=41.31, longitude=69.25,
        )
        db.session.add(address)
        db.session.flush()
        order = Order(
            user_id=admin_user.id,
            status=OrderStatus.CONFIRMED,
            total_amount=50000,
            delivery_address_id=address.id,
            delivery_date=target,
            delivery_window_start=time(12, 0),
            delivery_window_end=time(18, 0),
            order_source="admin",
        )
        db.session.add(order)
        db.session.commit()
        order_id = order.id
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})

    resp = client.get(
        f"/api/v1/admin/dispatch/snapshot?date={target.isoformat()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    entry = next(o for o in resp.get_json()["data"]["orders"] if o["order_id"] == order_id)
    assert entry["delivery_window"] == {
        "start": "12:00", "end": "18:00", "kind": "between", "label": "12:00-18:00",
    }
    assert "time_slot" not in entry
    # A future calendar day is not overdue, however the DATE is anchored.
    assert entry["is_overdue"] is False


def test_dispatch_snapshot_orders_are_sorted_by_schedule_then_id(client, app, admin_user):
    """The board comes back in resolved-schedule order, earliest first.

    That sort moved out of SQL when the COALESCE went away (`delivery_date` is a
    DATE, `scheduled_date` a TIMESTAMPTZ, so there is no single expression left
    to ORDER BY), and nothing else pins it: the query's own `ORDER BY` is
    `Order.id` alone. So the three orders below are created in an order that
    makes an unsorted board visibly wrong — the EARLIEST-dated one is created
    LAST, giving it the HIGHEST id. Drop the Python sort and this comes back as
    [tomorrow_a, tomorrow_b, today] instead.

    The two same-day orders pin the `order_id` tiebreak that keeps the sort
    total when two stops share a schedule.
    """
    from datetime import date, timedelta

    from flask_jwt_extended import create_access_token

    from business_app import db
    from business_app.models.order import Order
    from business_app.models.user import UserAddress
    from shared.enums import OrderStatus

    today = date.today()
    tomorrow = today + timedelta(days=1)

    def _order(number, when):
        order = Order(
            user_id=admin_user.id,
            order_number=number,
            status=OrderStatus.CONFIRMED,
            total_amount=50000,
            delivery_address_id=address.id,
            delivery_date=when,
            order_source="admin",
        )
        db.session.add(order)
        db.session.flush()
        return order.id

    with app.app_context():
        address = UserAddress(
            user_id=admin_user.id, full_address="Chilonzor 12", city="Tashkent",
            latitude=41.31, longitude=69.25,
        )
        db.session.add(address)
        db.session.flush()

        tomorrow_a = _order("ORD-SORT-T1", tomorrow)
        tomorrow_b = _order("ORD-SORT-T2", tomorrow)
        today_order = _order("ORD-SORT-D0", today)
        db.session.commit()
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})

    assert today_order > tomorrow_b > tomorrow_a, "creation order must contradict schedule order"

    resp = client.get(
        f"/api/v1/admin/dispatch/snapshot?date={tomorrow.isoformat()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert [o["order_id"] for o in resp.get_json()["data"]["orders"]] == [
        today_order, tomorrow_a, tomorrow_b,
    ]


def test_snapshot_buckets_awaiting_release_orders_separately(client, app, admin_user):
    """An order with a future `delivery_date` and no `Delivery` row can never
    land in `pool` (pool requires `delivery_id is not None`), so a board that
    only showed `pool` would understate the day's work. `scheduled` is where
    that awaiting-release order surfaces instead — greyed, with its release
    time — derived from the snapshot's own already-fetched rows, not a
    second query.

    `target` is two days out on purpose: `is_awaiting_release` compares
    `release_at` (the target day's shift-start instant) against the real
    wall clock, and the test container's UTC clock vs. the app's
    Asia/Tashkent reasoning made a one-day-out fixture flaky in Task 9. Two
    days out means "release_at > now" holds no matter what the current wall
    time is, so this assertion cannot flip on a clock boundary.
    """
    from datetime import date, timedelta

    from flask_jwt_extended import create_access_token

    from business_app import db
    from business_app.models.order import Order
    from shared.enums import OrderStatus

    from tests.zone_address_builders import in_zone_address

    target = date.today() + timedelta(days=2)
    with app.app_context():
        # In the delivery zone: an order the zone holds (no address counts) is never released, so its entry
        # carries no release time (tests/integration/test_dispatch_zone_hold_api.py).
        address = in_zone_address(db, admin_user.id)
        order = Order(user_id=admin_user.id, status=OrderStatus.CONFIRMED, total_amount=1000,
                      delivery_date=target, order_source="admin", delivery_address_id=address.id)
        db.session.add(order)
        db.session.commit()
        order_id = order.id
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})

    resp = client.get(f"/api/v1/admin/dispatch/snapshot?date={target.isoformat()}",
                      headers={"Authorization": f"Bearer {token}"})
    payload = resp.get_json()["data"]
    entry = next(s for s in payload["scheduled"] if s["order_id"] == order_id)
    assert entry["release_at"] is not None
    assert entry["delivery_zone_hold"] is False
    assert entry["delivery_window"]["kind"] == "anytime"
    assert order_id not in [p["order_id"] for p in payload["pool"]]


class TestStopsEndpoint:
    def test_delegates_with_exact_arguments(self, client, db, admin_auth_headers, admin_user, delivery_driver):
        from business_app.models.delivery import DeliveryRoute

        route = DeliveryRoute(
            name="r", delivery_person_id=delivery_driver.id,
            start_location_lat=41.3, start_location_lng=69.2,
            route_date=datetime.now(timezone.utc), optimized_order=[7, 9],
        )
        db.session.add(route)
        db.session.commit()

        with patch(
            "business_app.api.admin_dispatch.RouteEditService.set_stop_order", return_value=route
        ) as edit:
            resp = client.put(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/stops",
                json={"ordered_delivery_ids": [9, 7], "pinned": {"9": 0}, "expected_delivery_ids": [7, 9]},
                headers=admin_auth_headers,
            )

        assert resp.status_code == 200
        assert edit.call_args.kwargs["driver_id"] == delivery_driver.id
        assert edit.call_args.kwargs["ordered_delivery_ids"] == [9, 7]
        assert edit.call_args.kwargs["pinned"] == {"9": 0}
        assert edit.call_args.kwargs["expected_delivery_ids"] == [7, 9]
        assert edit.call_args.kwargs["actor_id"] == admin_user.id

    def test_stale_save_is_a_409_carrying_the_live_ids(self, client, db, admin_auth_headers, delivery_driver):
        from business_app.services.route_edit_service import RouteStaleError

        with patch(
            "business_app.api.admin_dispatch.RouteEditService.set_stop_order",
            side_effect=RouteStaleError("moved", current_delivery_ids=[9]),
        ):
            resp = client.put(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/stops",
                json={"ordered_delivery_ids": [9, 7], "pinned": {}, "expected_delivery_ids": [7, 9]},
                headers=admin_auth_headers,
            )

        assert resp.status_code == 409
        body = resp.get_json()
        assert body["error_code"] == "DISPATCH_ROUTE_STALE"
        assert body["data"]["current_delivery_ids"] == [9]

    def test_missing_ordered_ids_is_a_400(self, client, db, admin_auth_headers, delivery_driver):
        resp = client.put(
            f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/stops",
            json={"pinned": {}},
            headers=admin_auth_headers,
        )
        assert resp.status_code == 400


class TestReoptimizeEndpoint:
    def test_delegates_with_exact_arguments_and_returns_the_new_order(
        self, client, db, admin_auth_headers, admin_user, delivery_driver
    ):
        """"Reset to optimal" computes a BRAND NEW sequence the client has no
        other source for (unlike PUT .../stops, where the client just submitted
        the order it's echoing back) — the response must carry it, not just a
        bare 200.
        """
        from business_app.models.delivery import DeliveryRoute

        route = DeliveryRoute(
            name="r", delivery_person_id=delivery_driver.id,
            start_location_lat=41.3, start_location_lng=69.2,
            route_date=datetime.now(timezone.utc), optimized_order=[11, 5, 8],
        )
        db.session.add(route)
        db.session.commit()

        with patch(
            "business_app.api.admin_dispatch.RouteEditService.reoptimize", return_value=route
        ) as reopt:
            resp = client.post(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/reoptimize",
                headers=admin_auth_headers,
            )

        assert resp.status_code == 200
        assert reopt.call_args.kwargs == {"driver_id": delivery_driver.id, "actor_id": admin_user.id}
        assert resp.get_json()["data"]["route"]["optimized_order"] == [11, 5, 8]

    def test_operator_is_forbidden(self, client, db, operator_auth_headers, delivery_driver):
        resp = client.post(
            f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/reoptimize",
            headers=operator_auth_headers,
        )
        assert resp.status_code == 403


class TestAssignAndUnassign:
    def test_assign_delegates_with_exact_arguments(self, client, db, admin_auth_headers, admin_user):
        with patch("business_app.api.admin_dispatch.RouteEditService.move_stop") as move:
            move.return_value.id = 812
            resp = client.post(
                "/api/v1/admin/dispatch/stops/812/assign",
                json={"driver_id": 5, "position": 2},
                headers=admin_auth_headers,
            )

        assert resp.status_code == 200
        assert move.call_args.kwargs == {
            "delivery_id": 812,
            "to_driver_id": 5,
            "actor_id": admin_user.id,
            "position": 2,
        }

    def test_unassign_delegates_with_exact_arguments(self, client, db, admin_auth_headers, admin_user):
        with patch("business_app.api.admin_dispatch.RouteEditService.return_stop_to_pool") as pool:
            pool.return_value.id = 812
            resp = client.post(
                "/api/v1/admin/dispatch/stops/812/unassign",
                json={"reason": "shop closed"},
                headers=admin_auth_headers,
            )

        assert resp.status_code == 200
        assert pool.call_args.kwargs == {
            "delivery_id": 812,
            "actor_id": admin_user.id,
            "reason": "shop closed",
        }

    def test_assign_requires_driver_id(self, client, db, admin_auth_headers):
        resp = client.post("/api/v1/admin/dispatch/stops/812/assign", json={}, headers=admin_auth_headers)
        assert resp.status_code == 400


def _make_geocoded_delivery(db, user, *, order_number, lat, lng, driver_id):
    """A real, geocoded `Delivery` — Order + UserAddress + Delivery — so a
    `DeliveryRoute.optimized_order` referencing it actually resolves stop
    coordinates. See the module docstring: the geometry endpoint deliberately
    short-circuits (no Maps call, no cache) when the route has no resolvable
    stops, so exercising the cache/degrade paths needs a real one.

    `driver_id` is mandatory and must match the route's `delivery_person_id`.
    The stop set is derived from OWNERSHIP (`DispatchService.route_stop_points`
    → `sequence_active_stops`), not from `optimized_order`, so an ownerless
    delivery listed on a driver's route is not a shortcut — it is the very
    inconsistency the read model now refuses to render, and the endpoint
    correctly short-circuits to `_no_geometry` for it.
    """
    from business_app.models.delivery import Delivery
    from business_app.models.order import Order
    from business_app.models.user import UserAddress
    from shared.enums import DeliveryStatus, OrderStatus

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
        delivery_date=datetime.now(timezone.utc),
    )
    db.session.add(order)
    db.session.flush()

    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=driver_id,
        status=DeliveryStatus.ASSIGNED,
        scheduled_date=datetime.now(timezone.utc),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.flush()
    return delivery


class TestGeometry:
    def test_second_call_is_served_from_cache(self, client, db, admin_auth_headers, delivery_driver, sample_user):
        from business_app.models.delivery import DeliveryRoute

        delivery = _make_geocoded_delivery(
            db, sample_user, order_number="ORD-GEOM-CACHE-1", lat=41.31, lng=69.25, driver_id=delivery_driver.id
        )
        db.session.add(
            DeliveryRoute(
                name="r", delivery_person_id=delivery_driver.id,
                start_location_lat=41.3, start_location_lng=69.2,
                route_date=datetime.now(timezone.utc), optimized_order=[delivery.id],
            )
        )
        db.session.commit()

        # `MapsService.get_road_route()`'s real, normalised contract (see
        # `business_app/services/maps_service.py`) is `"geometry":
        # [[lat, lng], ...] | None` — never a `"polyline"` key, never an
        # encoded string. Mocking a plain coordinate array under "geometry"
        # is realistic here because MapsService itself is responsible for
        # decoding provider-specific shapes (Google/OSRM encoded strings,
        # Yandex's nested legs/steps/polyline.points) into exactly this
        # shape before `get_road_route()` ever returns — that decoding is covered
        # separately, with real encoded-polyline fixtures, in
        # tests/unit/test_maps_service_geometry.py and
        # tests/unit/test_polyline_decoder.py. This test's job is only to
        # prove the HANDLER relays what the service gives it unchanged.
        with patch(
            "business_app.api.admin_dispatch.MapsService.get_road_route",
            return_value={"geometry": [[41.3, 69.2], [41.31, 69.25]], "distance_km": 4.0, "duration_minutes": 9.0},
        ) as get_route:
            first = client.get(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/geometry", headers=admin_auth_headers
            )
            second = client.get(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/geometry", headers=admin_auth_headers
            )

        assert first.status_code == 200 and second.status_code == 200
        first_data = first.get_json()["data"]
        assert first_data["cached"] is False
        assert first_data["geometry"] == [[41.3, 69.2], [41.31, 69.25]]
        assert first_data["approximate"] is False
        assert get_route.call_count <= 1
        assert second.get_json()["data"]["cached"] is True

    def test_successful_call_with_no_usable_geometry_is_still_marked_approximate(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        """A provider call can succeed (no exception) yet legitimately carry no
        real road path — this is exactly what happens on Yandex whenever a
        response yields no usable `legs[].steps[].polyline.points`. Against
        the old handler code, `"approximate"` was hard-coded `False` on the
        entire try/success branch regardless of whether `geometry` actually
        came back, which is precisely the "silently degrades to dashed legs
        forever, but LIES about it being real" defect: the dashed fallback
        line was drawn correctly (OperationsMap.jsx checks `geometry` length,
        not `approximate`), but the API told the truth about nothing.
        """
        from business_app.models.delivery import DeliveryRoute

        delivery = _make_geocoded_delivery(
            db, sample_user, order_number="ORD-GEOM-NOPATH-1", lat=41.32, lng=69.26, driver_id=delivery_driver.id
        )
        db.session.add(
            DeliveryRoute(
                name="r3", delivery_person_id=delivery_driver.id,
                start_location_lat=41.30, start_location_lng=69.24,
                route_date=datetime.now(timezone.utc), optimized_order=[delivery.id],
            )
        )
        db.session.commit()

        with patch(
            "business_app.api.admin_dispatch.MapsService.get_road_route",
            return_value={"geometry": None, "distance_km": 3.0, "duration_minutes": 8.0},
        ):
            resp = client.get(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/geometry", headers=admin_auth_headers
            )

        assert resp.status_code == 200
        body = resp.get_json()["data"]
        assert body["geometry"] is None
        assert body["approximate"] is True

    def test_provider_failure_degrades_to_approximate(self, client, db, admin_auth_headers, delivery_driver, sample_user):
        from business_app.models.delivery import DeliveryRoute
        from business_app.utils.exceptions import ExternalServiceError

        delivery = _make_geocoded_delivery(
            db, sample_user, order_number="ORD-GEOM-FAIL-1", lat=41.41, lng=69.31, driver_id=delivery_driver.id
        )
        db.session.add(
            DeliveryRoute(
                name="r2", delivery_person_id=delivery_driver.id,
                start_location_lat=41.4, start_location_lng=69.3,
                route_date=datetime.now(timezone.utc), optimized_order=[delivery.id],
            )
        )
        db.session.commit()

        with patch(
            "business_app.api.admin_dispatch.MapsService.get_road_route",
            side_effect=ExternalServiceError("provider down"),
        ):
            resp = client.get(
                f"/api/v1/admin/dispatch/routes/{delivery_driver.id}/geometry", headers=admin_auth_headers
            )

        assert resp.status_code == 200
        body = resp.get_json()["data"]
        assert body["geometry"] is None
        assert body["approximate"] is True


class TestRouteDriverName:
    """`routes[].driver_name`: the board names a route's driver from the route itself. `drivers[]` holds active
    drivers only (it feeds the assign menu), so a person who is no longer a driver is not in it."""

    @staticmethod
    def _snapshot(client, headers, day):
        resp = client.get(f"/api/v1/admin/dispatch/snapshot?date={day.isoformat()}", headers=headers)
        assert resp.status_code == 200, resp.get_data(as_text=True)
        return resp.get_json()["data"]

    @staticmethod
    def _route_of_yesterday(db, driver):
        """A route row for yesterday (noon in Tashkent); returns that day."""
        from business_app.models.delivery import DeliveryRoute
        from business_app.services.dispatch_service import DispatchService

        yesterday = DispatchService.today() - timedelta(days=1)
        db.session.add(
            DeliveryRoute(
                name="r", delivery_person_id=driver.id,
                start_location_lat=41.3, start_location_lng=69.2,
                route_date=datetime.combine(yesterday, time(12, 0), tzinfo=ZoneInfo("Asia/Tashkent")),
                optimized_order=[],
            )
        )
        db.session.commit()
        return yesterday

    def test_a_past_route_names_a_driver_who_is_no_longer_active(
        self, client, db, admin_auth_headers, second_delivery_driver
    ):
        from business_app.models.delivery import DeliveryPerson
        from shared.enums import UserRole

        driver = second_delivery_driver
        DeliveryPerson.query.filter_by(user_id=driver.id).one().is_active = False
        driver.role = UserRole.CUSTOMER
        yesterday = self._route_of_yesterday(db, driver)

        data = self._snapshot(client, admin_auth_headers, yesterday)

        assert [r["driver_id"] for r in data["routes"]] == [driver.id]
        assert data["routes"][0]["driver_name"] == "Second Driver"
        assert driver.id not in [d["driver_id"] for d in data["drivers"]]

    def test_a_driver_with_work_but_no_route_row_is_named_too(
        self, client, db, admin_auth_headers, delivery_driver, sample_user
    ):
        from business_app.services.dispatch_service import DispatchService

        delivery = _make_geocoded_delivery(
            db, sample_user, order_number="ORD-NAME-1", lat=41.31, lng=69.25, driver_id=delivery_driver.id
        )
        db.session.commit()

        data = self._snapshot(client, admin_auth_headers, DispatchService.today())

        assert [r["driver_id"] for r in data["routes"]] == [delivery_driver.id]
        route = data["routes"][0]
        assert route["route_id"] is None
        assert [s["delivery_id"] for s in route["stops"]] == [delivery.id]
        assert route["driver_name"] == "Delivery Driver"

    @pytest.mark.parametrize("phone", ["+998901234569", None], ids=["phone", "id"])
    def test_a_driver_with_no_name_is_named_by_phone_else_by_id(
        self, client, db, admin_auth_headers, delivery_driver, phone
    ):
        delivery_driver.first_name = None
        delivery_driver.last_name = None
        delivery_driver.phone = phone
        yesterday = self._route_of_yesterday(db, delivery_driver)

        data = self._snapshot(client, admin_auth_headers, yesterday)

        assert [r["driver_name"] for r in data["routes"]] == [phone or f"#{delivery_driver.id}"]
