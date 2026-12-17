"""Read model for the admin dispatch map.

One call returns everything the map draws for a single day: the active orders,
the drivers and where they are, each driver's planned stop sequence, the
unassigned pool, and — deliberately — the orders that CANNOT be drawn, split
into WHY: no resolved schedule at all (`not_scheduled`) or a schedule but no
address coordinates (`no_coordinates`). A map that silently omits those
implies it is showing all the work, and an order with neither reason surfaced
is exactly the one that gets forgotten.

Also — deliberately — `scheduled`: orders awaiting release (see
`OrderScheduleService.is_awaiting_release`). Such an order carries no
`Delivery` row at all, or a row held in `rescheduled` (released once, then
moved to a later day), and neither can land in `pool`, which requires a
delivery in a pool status. Without this bucket, a board driven only by `pool`
would understate the day's work by exactly the orders not yet offered to a
driver.

An order's schedule is resolved as `order.delivery_date` if set, else its
`delivery.scheduled_date` — `order.delivery_date` is nullable and, in
production, NULL on every active order; `Delivery.scheduled_date` is the
field that is actually populated (`nullable=False` by schema) and the one the
rest of the delivery system already runs on.

Read-only: no writes, no external API calls. Route geometry is a separate,
cached endpoint precisely so this stays cheap enough to poll.
"""

import hashlib
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import and_, or_
from sqlalchemy.orm import joinedload, selectinload

from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute
from business_app.models.order import Order, OrderItem
from business_app.models.user import User, UserAddress
from business_app.serializers.order_serializers import summarize_order_items
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.services.order_zone_service import OrderZoneService
from business_app.services.route_optimization_service import (
    ACTIVE_DELIVERY_STATUSES,
    COMMITTED_STATUSES,
    RouteOptimizationService,
    _driver_day_start_utc,
)
from business_app.services.van_stock_service import VanState, VanStockService, labels_by_id
from business_app.utils.delivery_window import format_delivery_window
from business_app.utils.helpers import get_warehouse_coordinates
from business_app.utils.state_validators import DELIVERY_POOL_UNASSIGNED_STATES
from shared.enums import OrderStatus, PaymentMethod


class DispatchService:
    """Snapshot builder for `GET /admin/dispatch/snapshot`."""

    # Everything between "the customer placed it" and "it is off the board".
    # `PREPARING` is included on purpose: omitting it would make an order
    # disappear from the map mid-pipeline and reappear once it went out.
    ACTIVE_ORDER_STATUSES = (
        OrderStatus.PENDING,
        OrderStatus.CONFIRMED,
        OrderStatus.PREPARING,
        OrderStatus.OUT_FOR_DELIVERY,
    )

    # Allowlist, not a blocklist: the same two statuses staff_service.get_delivery_pool
    # lists for "this delivery is actually sitting in the pool". (The driver invariant,
    # assert_unassigned_for_pool_status, checks the WIDER DELIVERY_DRIVERLESS_STATES: a
    # held `rescheduled` row is driverless too, but it waits for its day and must not
    # show here.) A blocklist (e.g. "not terminal") would admit
    # anything nobody thought to exclude — an ASSIGNED delivery that somehow
    # lost its driver would still read as claimable. The allowlist only ever
    # admits the two states a pooled delivery is allowed to be in, and keeps
    # the map's notion of "pool" identical to the one the rest of the system
    # enforces instead of a second definition that can drift.
    _POOL_DELIVERY_STATUS_VALUES = {s.value for s in DELIVERY_POOL_UNASSIGNED_STATES}

    # ----- public API -------------------------------------------------------

    @classmethod
    def get_snapshot(cls, target_date: date) -> Dict[str, Any]:
        end_of_day = cls._day_bounds(target_date)[1]
        today_start = cls._day_bounds(cls.today())[0]

        # `order.delivery_date` if set, else `delivery.scheduled_date` — see the
        # module docstring. Expressed WITHOUT a COALESCE: `delivery_date` is a
        # DATE and `scheduled_date` a TIMESTAMPTZ, and there is no common type
        # Postgres will pick for us. The three branches below are the exact
        # logical equivalent of the old `resolved IS NULL OR resolved <=
        # end_of_day`, and unlike a `timezone()` cast they also run on the
        # SQLite the test suite uses.
        schedule_in_range = or_(
            and_(Order.delivery_date.is_(None), Delivery.scheduled_date.is_(None)),
            and_(Order.delivery_date.isnot(None), Order.delivery_date <= target_date),
            and_(Order.delivery_date.is_(None), Delivery.scheduled_date <= end_of_day),
        )

        rows = (
            Order.query.options(
                joinedload(Order.user),
                joinedload(Order.delivery_address),
                joinedload(Order.delivery),
                # `selectinload`, not `joinedload`: this query already carries
                # three outer joins and calls `.all()` without `.unique()`, and
                # fanning a collection into that row set multiplies the parent
                # rows. Two extra round-trips total (items, then products) —
                # versus two PER ORDER if these load lazily, on an endpoint the
                # dispatch board polls every 30 seconds.
                selectinload(Order.order_items).joinedload(OrderItem.product),
            )
            # `orders` carries more than one FK to `users`; an unpinned
            # join(User) either raises or silently resolves the wrong one.
            .join(User, Order.user_id == User.id)
            .outerjoin(UserAddress, Order.delivery_address_id == UserAddress.id)
            .outerjoin(Delivery, Delivery.order_id == Order.id)
            .filter(
                Order.status.in_(cls.ACTIVE_ORDER_STATUSES),
                # SQL `NULL <= x` is falsy, so a bare `schedule <= end_of_day`
                # silently drops any active order with no resolved schedule at
                # all — it would never reach `orders` OR `unmapped`. The first
                # branch above fetches it regardless of the selected day; the
                # loop below routes it to `unmapped` (reason `not_scheduled`)
                # instead of pretending it doesn't exist.
                schedule_in_range,
            )
            .order_by(Order.id.asc())
            .all()
        )

        orders: List[Dict[str, Any]] = []
        unmapped: List[Dict[str, Any]] = []
        # One `van_shortfall` per (order, driver) for the whole snapshot, each driver's van read once: `orders`,
        # `pool` (a view over `orders`) and the route stops all publish the same list.
        shortfalls = _VanShortfalls()
        for order in rows:
            address = order.delivery_address
            schedule = cls._resolved_schedule(order)
            if schedule is None:
                # Precedence: an unscheduled order is not on any day's board,
                # regardless of whether its address happens to be geocoded.
                unmapped.append(cls._unmapped_entry(order, address, "not_scheduled"))
                continue
            entry = cls._order_entry(order, today_start, schedule, shortfalls)
            if address is None or address.latitude is None or address.longitude is None:
                unmapped.append(cls._unmapped_entry(order, address, "no_coordinates"))
                continue
            orders.append(entry)

        # Sort here rather than in SQL: the resolved schedule is no longer a
        # single SQL expression, and `_order_entry` already carries it as
        # `delivery_date`. Parsed back into an aware datetime rather than
        # compared as text — the two branches of `_resolved_schedule` can carry
        # different UTC offsets, and lexicographic order across mixed offsets is
        # not chronological. No missing-value case to defend against: every
        # entry in `orders` came through `_order_entry`, which is only reached
        # once `schedule is None` has been diverted to `unmapped` above.
        orders.sort(key=lambda o: (datetime.fromisoformat(o["delivery_date"]), o["order_id"]))
        unmapped.sort(key=lambda u: u["order_id"])

        pool = [
            o
            for o in orders
            if o["delivery_id"] is not None
            and o["driver_id"] is None
            and o["delivery_status"] in cls._POOL_DELIVERY_STATUS_VALUES
        ]

        # Orders that are on the board for this day but not yet offered to any
        # driver: no delivery row at all, or one held in `rescheduled`. Neither
        # is in a pool status, which is precisely what keeps them out of `pool`
        # above, and a board that showed only `pool` would imply the day has
        # less work than it does. Derived from `rows`, the same fetch
        # `orders`/`unmapped` came from — no second query.
        scheduled = []
        for order in rows:
            if not OrderScheduleService.is_awaiting_release(order):
                continue
            # `published_release_at`, not `release_at`: a zone-held order (owner 2026-12-14) is never released,
            # so it carries no release time, only `delivery_zone_hold` (the red tag).
            release_at = OrderScheduleService.published_release_at(order)
            scheduled.append(
                {
                    "order_id": order.id,
                    "order_number": order.order_number,
                    "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
                    "delivery_window": format_delivery_window(order.delivery_window_start, order.delivery_window_end),
                    "release_at": release_at.isoformat() if release_at else None,
                    **cls._zone_fields(order),
                }
            )

        return {
            "date": target_date.isoformat(),
            "orders": orders,
            "unmapped": unmapped,
            "pool": pool,
            "scheduled": scheduled,
            "drivers": cls._drivers(),
            "routes": cls._routes(target_date, shortfalls),
        }

    @classmethod
    def route_stop_coordinates(
        cls, route: DeliveryRoute, *, include_unsequenced: bool = True
    ) -> List[Tuple[float, float]]:
        """Ordered `(lat, lng)` for one route's planned stops, in
        `optimized_order` sequence, skipping any stop whose address has no
        coordinates.

        Public — used by the cached geometry endpoint, which resolves stops
        for exactly ONE selected driver's route. Deliberately NOT routed
        through `get_snapshot()`: geometry is polled per selected driver (and
        on a timer), so rebuilding every order/driver/route for one polyline
        would be a lot of query for nothing. Keeps the API layer free of any
        direct `Delivery`/`Order` model access (service-layer-first).
        """
        return [point for _delivery_id, point in cls.route_stop_points(route, include_unsequenced=include_unsequenced)]

    @staticmethod
    def geometry_key(route: Optional[DeliveryRoute], points: List[Tuple[float, float]]) -> Optional[str]:
        """THE identity of a route's road line on the dispatch map (route audit 2026-12-12, §2D): the route's start
        and its stops in the order they are driven. None when the map draws no line (no route row, nothing sequenced
        yet, or no stop with coordinates), which is exactly when the geometry endpoint answers without one.

        The snapshot publishes it (`routes[].geometry_key`) and the page keys its geometry query on it; the endpoint
        caches the line under it. Both build `points` from `sequence_active_stops` over the same stops, so they agree.

        The start is placed on a grid of about `ROUTE_OPTIMIZE_MIN_MOVE_METERS`: the line follows the driver as the
        route does (a re-plan moves the start only once he has moved that far), but GPS jitter at a status tap does
        not refetch it. The line is the self-hosted OSRM's (`MapsService.get_road_route`), never a paid provider.
        """
        if route is None or not route.optimized_order or not points:
            return None
        start = None
        lat, lng = route.start_location_lat, route.start_location_lng
        if lat is not None and lng is not None:
            # At least a metre: 0 is a valid setting for the re-plan debounce ("every move"), not a grid.
            step_lat = max(float(current_app.config["ROUTE_OPTIMIZE_MIN_MOVE_METERS"]), 1.0) / 111_320.0
            step_lng = step_lat / max(math.cos(math.radians(round(float(lat), 1))), 0.01)
            start = [round(float(lat) / step_lat), round(float(lng) / step_lng)]
        payload = json.dumps([start, [[float(a), float(b)] for a, b in points]])
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()  # noqa: S324 - an identity, not a secret

    @classmethod
    def route_for_driver(cls, driver_id: int, target_date: Optional[date] = None) -> Optional[DeliveryRoute]:
        """The route row the board is showing for this driver on `target_date`.

        Exists so the geometry endpoint resolves the SAME row `_routes()` put in
        the snapshot. It used to call `current_route()` directly — today's route,
        unconditionally — while the snapshot beside it honoured the date picker,
        so another day's orders were drawn under today's road path.

        For today this delegates to `current_route`, deliberately: that is the
        row the write side edits, and the reader must not develop its own
        opinion about which one that is.
        """
        target_date = target_date or cls.today()
        if target_date == cls.today():
            return RouteOptimizationService().current_route(driver_id)
        window_start, window_end = cls._route_window(target_date)
        query = DeliveryRoute.query.filter(
            DeliveryRoute.delivery_person_id == driver_id,
            DeliveryRoute.route_date >= window_start,
        )
        if window_end is not None:
            query = query.filter(DeliveryRoute.route_date < window_end)
        return query.order_by(DeliveryRoute.created_at.desc()).first()

    @classmethod
    def route_stop_points(
        cls, route: DeliveryRoute, *, include_unsequenced: bool = True
    ) -> List[Tuple[int, Tuple[float, float]]]:
        """The same resolved stops as `route_stop_coordinates`, but each one
        still carrying the delivery it belongs to.

        This exists because the filter above is lossy: a stop with no
        coordinates is silently absent from the returned sequence, so the
        Nth point is NOT necessarily the Nth entry of `optimized_order`. Any
        caller that wants to attribute a per-point result back to a stop has
        to be told which stops actually made it in. Re-deriving that by zipping
        against `optimized_order` gets it silently wrong on exactly the routes
        that have an ungeocoded stop.

        Membership comes from ownership, not from `optimized_order` — see
        `sequence_active_stops`. Without that, the polyline, `distance_km`,
        `duration_minutes` and every per-leg figure were measured over stops
        the driver no longer had.

        `include_unsequenced`: as the snapshot reads it (`_routes`), only for
        today's route; another day's route does not grow by today's work.
        """
        deliveries = (
            Delivery.query.options(joinedload(Delivery.order).joinedload(Order.delivery_address))
            .filter(
                Delivery.delivery_person_id == route.delivery_person_id,
                Delivery.status.in_(ACTIVE_DELIVERY_STATUSES),
            )
            .all()
        )
        stops: List[Tuple[int, Tuple[float, float]]] = []
        for delivery in cls.sequence_active_stops(
            deliveries, route.optimized_order, include_unsequenced=include_unsequenced
        ):
            address = delivery.order.delivery_address if delivery.order else None
            if address and address.latitude is not None and address.longitude is not None:
                stops.append((delivery.id, (float(address.latitude), float(address.longitude))))
        return stops

    @staticmethod
    def sequence_active_stops(
        deliveries: List[Delivery], optimized_order, *, include_unsequenced: bool = True
    ) -> List[Delivery]:
        """Order a driver's ACTIVE deliveries by their slot in `optimized_order`.

        The one place the dispatch read model reconciles its two inputs, and
        the reason they can no longer contradict each other:

        * MEMBERSHIP is `deliveries` — rows already filtered on
          `delivery_person_id` + `ACTIVE_DELIVERY_STATUSES`, the same
          definition `RouteOptimizationService.active_deliveries` uses and
          therefore the same one `RouteEditService.set_stop_order` validates a
          save against. A read model that offered a stop the write guard
          rejects made every Save on that route 409 forever.
        * SEQUENCE is `optimized_order` — a plain JSON id list with no foreign
          key and no write trigger, maintained by only one of the ~10 paths
          that can change ownership. Trusted for ordering, never for
          membership.

        Consequences of that split, both load-bearing: an id left behind in
        the list after the delivery moved to another driver, was returned to
        the pool, or finished, is simply not in `deliveries` and disappears;
        and a delivery the driver owns but that nothing has sequenced yet
        (three of the four assign paths never splice into the target route) is
        appended rather than hidden.

        Unsequenced stops sort by `id` so the tail is stable across polls —
        the board refreshes every 30 seconds and rows must not shuffle.
        `include_unsequenced=False` drops that tail instead, for a route row
        that is not describing the plan currently being executed.

        Public: the ETA engine's demand (`eta_plan.demand`) reads a driver's
        stops in the stored route's order through this same call.
        """
        position_of = {}
        for index, raw_id in enumerate(optimized_order or []):
            # The legacy `PUT /admin/delivery-routes/<id>` writes this column
            # unvalidated, so it can hold anything JSON can encode.
            try:
                position_of.setdefault(int(raw_id), index)
            except (TypeError, ValueError):
                continue
        if not include_unsequenced:
            deliveries = [d for d in deliveries if d.id in position_of]
        return sorted(
            deliveries,
            key=lambda d: (0, position_of[d.id]) if d.id in position_of else (1, d.id),
        )

    # ----- internals --------------------------------------------------------

    @staticmethod
    def _value(enum_or_str):
        return enum_or_str.value if hasattr(enum_or_str, "value") else enum_or_str

    @staticmethod
    def _tz() -> ZoneInfo:
        return ZoneInfo(current_app.config.get("DISPLAY_TIMEZONE", "Asia/Tashkent"))

    @classmethod
    def today(cls) -> date:
        """Operator-local today. Public: the API layer calls this to default the date parameter."""
        return datetime.now(cls._tz()).date()

    @classmethod
    def _day_bounds(cls, day: date):
        """Operator-local day boundaries as UTC-aware datetimes.

        The admin picks a calendar day in Tashkent, not in UTC; computing this
        in UTC would slice the day five hours off.
        """
        tz = cls._tz()
        start = datetime.combine(day, time.min, tzinfo=tz)
        return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)

    @staticmethod
    def _address_label(address: Optional[UserAddress]) -> str:
        if address is None:
            return ""
        return address.full_address or address.street_address or address.district or ""

    @classmethod
    def _resolved_schedule(cls, order: Order) -> Optional[datetime]:
        """`order.delivery_date` if set, else `order.delivery.scheduled_date`.

        `Order.delivery` is an existing one-to-one relationship, already
        eager-loaded by `get_snapshot`'s query — this does not issue a query
        of its own.
        """
        if order.delivery_date is not None:
            # A DATE, not an instant. Everything downstream (`is_overdue`, the
            # sort key, the JSON) compares it against UTC-aware datetimes, so
            # anchor it at the operator-local start of that day — via
            # `_day_bounds`, so the day boundary is not defined a second time
            # here and cannot drift from the one the query filters on.
            return cls._day_bounds(order.delivery_date)[0]
        delivery = order.delivery
        return delivery.scheduled_date if delivery else None

    @classmethod
    def _unmapped_entry(cls, order: Order, address: Optional[UserAddress], reason: str) -> Dict[str, Any]:
        return {
            "order_id": order.id,
            "order_number": order.order_number,
            "status": cls._value(order.status),
            "customer_name": order.user.full_name if order.user else "",
            "customer_phone": order.user.phone if order.user else "",
            "address_label": cls._address_label(address),
            "reason": reason,
            **cls._zone_fields(order),
        }

    @staticmethod
    def _zone_fields(order: Order) -> Dict[str, Any]:
        """`delivery_zone_hold`, the field the admin Orders payloads publish under the same name
        (`order_zone_fields`): `OrderZoneService.zone_hold(order)`, an open order with no delivery row whose address
        the zone refuses. It is never released to drivers; the board draws the red "Outside delivery zone" tag from
        this field and never re-derives it. Reads the status, delivery and address `get_snapshot` already eager-loads,
        so it adds no query per row."""
        return {"delivery_zone_hold": OrderZoneService.zone_hold(order)}

    @classmethod
    def _order_entry(
        cls, order: Order, today_start: datetime, schedule: datetime, shortfalls: "_VanShortfalls"
    ) -> Dict[str, Any]:
        address = order.delivery_address
        delivery = order.delivery
        payment_method = cls._value(order.payment_method)
        if schedule.tzinfo is None:
            schedule = schedule.replace(tzinfo=timezone.utc)
        return {
            "order_id": order.id,
            "order_number": order.order_number,
            "status": cls._value(order.status),
            "delivery_id": delivery.id if delivery else None,
            "delivery_status": cls._value(delivery.status) if delivery else None,
            "driver_id": delivery.delivery_person_id if delivery else None,
            # The "needs a new date" pin (F8). A failed row keeps its driver, so the map
            # would otherwise draw it in that driver's colour as a live stop. The answer
            # is published so the map never works the wait out from `status` and
            # `delivery_status`. `get_snapshot` eager-loads the delivery, so this adds
            # no query.
            "awaiting_new_date": OrderScheduleService.awaiting_new_date(order),
            **cls._zone_fields(order),
            "lat": float(address.latitude) if address and address.latitude is not None else None,
            "lng": float(address.longitude) if address and address.longitude is not None else None,
            "address_label": cls._address_label(address),
            "customer_name": order.user.full_name if order.user else "",
            "customer_phone": order.user.phone if order.user else "",
            "user_id": order.user_id,
            "total_amount": float(order.total_amount or 0),
            "payment_method": payment_method,
            "is_cod": payment_method == PaymentMethod.CASH.value,
            "delivery_window": format_delivery_window(order.delivery_window_start, order.delivery_window_end),
            "delivery_date": schedule.isoformat(),
            "is_overdue": bool(schedule < today_start),
            **cls._items_fields(order),
            "van_shortfall": shortfalls(order, delivery),
        }

    @staticmethod
    def _items_fields(order: Optional[Order]) -> Dict[str, Any]:
        """What's in the order, for the stop and pool cards.

        Shared by both builders on purpose. `pool[]` is a filtered view over
        the dicts `_order_entry` produces while route stops are assembled
        separately, so a dispatcher can see the same order on either panel —
        if only one of them carried items, the same delivery would list its
        contents in the pool and lose them the moment it was assigned.

        Truncation is not decided here: `summarize_order_items` owns the limit
        and the hidden count (see order_serializers.py). Flattened into the
        parent dict rather than nested under `items_summary`, because that name
        already means a STRING on the delivery rows and an ARRAY on the Orders
        page — a third meaning on a third screen is how those two drifted.
        """
        summary = summarize_order_items(order)
        return {
            "items": summary["items"],
            "items_total_count": summary["total_count"],
            "items_hidden_count": summary["hidden_count"],
        }

    @classmethod
    def _drivers(cls) -> List[Dict[str, Any]]:
        people = (
            DeliveryPerson.query.options(joinedload(DeliveryPerson.user))
            .filter(DeliveryPerson.is_active.is_(True))
            .all()
        )
        drivers = []
        for person in people:
            user = person.user
            drivers.append(
                {
                    "driver_id": person.user_id,
                    "full_name": user.full_name if user else "",
                    "phone": user.phone if user else "",
                    "is_available": bool(person.is_available),
                    "is_working_now": bool(person.is_working_now),
                    "lat": person.current_location_lat,
                    "lng": person.current_location_lng,
                    "last_location_update": (
                        person.last_location_update.isoformat() if person.last_location_update else None
                    ),
                    # Derived from the `person` row already loaded above — NOT
                    # RouteOptimizationService.location_status(driver_id), which
                    # re-queries DeliveryPerson by id. That extra query, run once
                    # per driver, is a real N+1 on a snapshot the admin UI polls
                    # every 30s. location_status_for_person shares the exact same
                    # rule (it's what `_location_status` itself delegates to now)
                    # so this can't silently drift from what the driver's own bot
                    # reports.
                    "location_status": RouteOptimizationService.location_status_for_person(person),
                    "active_count": person.current_active_deliveries or 0,
                }
            )
        return drivers

    @staticmethod
    def _route_window_start_utc() -> datetime:
        """Boundary for "today's route" — delegated, never re-derived.

        The load-bearing invariant is that READER and WRITER agree on which row
        is "today's": this method is the dispatch map's read side, and
        RouteOptimizationService.current_route()/_upsert_route() are the write
        side an admin edits routes through. If the two disagree, an admin can
        edit a route the map isn't displaying, or see one the editor can no
        longer find.

        Both used to hard-code UTC midnight, and this docstring used to warn
        against "fixing" it to the Tashkent boundary — because at the time that
        would have introduced the very disagreement described above. That
        reasoning was right about the invariant and wrong about the value: UTC
        midnight is 05:00 in Tashkent, so BOTH sides were wrong together for
        five hours every morning (see _driver_day_start_utc for what that broke
        for drivers). The boundary now resolves to local midnight on both
        sides, which also lines the route layer up with `_day_bounds` — the
        order layer's Tashkent-local calendar day — instead of splitting from it.

        Delegating rather than copying is the point: the two can no longer
        drift apart. Do not re-derive the boundary here.
        """
        return _driver_day_start_utc()

    @classmethod
    def _route_window(cls, target_date: date):
        """The `route_date` range that belongs to the selected day.

        TODAY is deliberately the open-ended `>= start` window and NOT a bounded
        one, because for today this method has to select the exact row
        `RouteOptimizationService.current_route()` selects — that is the
        reader/writer invariant `_route_window_start_utc` exists to protect, and
        `current_route` has no upper bound. Bounding today's window would be a
        second, subtly different definition of "today's route", which is the
        class of divergence this whole change is undoing.

        Any OTHER day is a closed interval: nothing writes routes for it, so
        there is no writer to agree with, and an open-ended window there would
        simply re-admit today's rows — which is exactly what made the date
        picker draw today's polylines over another day's orders.
        """
        start, end = cls._day_bounds(target_date)
        if target_date == cls.today():
            return cls._route_window_start_utc(), None
        return start, end

    @classmethod
    def _routes(
        cls, target_date: Optional[date] = None, shortfalls: Optional["_VanShortfalls"] = None
    ) -> List[Dict[str, Any]]:
        target_date = target_date or cls.today()
        shortfalls = shortfalls if shortfalls is not None else _VanShortfalls()
        is_today = target_date == cls.today()
        window_start, window_end = cls._route_window(target_date)
        query = DeliveryRoute.query.options(joinedload(DeliveryRoute.overridden_by_user)).filter(
            DeliveryRoute.route_date >= window_start
        )
        if window_end is not None:
            query = query.filter(DeliveryRoute.route_date < window_end)
        route_rows = query.order_by(DeliveryRoute.delivery_person_id, DeliveryRoute.created_at.desc()).all()
        # One route per driver: the newest row for the day wins, matching
        # RouteOptimizationService.current_route.
        newest: Dict[int, DeliveryRoute] = {}
        for row in route_rows:
            newest.setdefault(row.delivery_person_id, row)

        # Keyed on the DRIVERS, not on the union of their `optimized_order`
        # lists: the id list answers "in what sequence", never "whose". One
        # query either way, but this one cannot return a delivery that has
        # since moved to somebody else, and it DOES return one the driver owns
        # that nothing has sequenced yet.
        #
        # Today also takes every driver who owns live work but has no route row
        # yet (the optimiser has not run for them, or cannot): the board must
        # not hide it.
        driver_ids = list(newest.keys())
        owner_filter = (
            Delivery.delivery_person_id.isnot(None) if is_today else Delivery.delivery_person_id.in_(driver_ids)
        )
        deliveries = (
            Delivery.query.options(
                joinedload(Delivery.order).joinedload(Order.user),
                joinedload(Delivery.order).joinedload(Order.delivery_address),
                # Route stops render the same item lines as the pool rows, so
                # they need the same eager load — see the sibling options in
                # `get_snapshot`.
                #
                # Chained off `joinedload(Delivery.order)` deliberately: the
                # two options above already declare that path as a joinedload,
                # and declaring it a second time with a different strategy
                # raises "Loader strategies ... conflict" at query-compile
                # time. Only the collection hop switches to `selectinload`.
                joinedload(Delivery.order).selectinload(Order.order_items).joinedload(OrderItem.product),
            )
            .filter(owner_filter, Delivery.status.in_(ACTIVE_DELIVERY_STATUSES))
            .all()
            if is_today or driver_ids
            else []
        )
        by_driver: Dict[int, List[Delivery]] = {}
        for delivery in deliveries:
            by_driver.setdefault(delivery.delivery_person_id, []).append(delivery)

        routes = []
        route_service = RouteOptimizationService()
        # The engine's per-stop times and finish (owner decision D13), on today's board only: the engine plans
        # today's plan day onward and keeps no past plan. Read once for the whole board.
        from business_app.services.eta_plan import published

        plan = published.load() if is_today else None
        # `drivers[]` holds active drivers only, so each route names its own driver: a past route may belong to
        # somebody who no longer drives. One query for the whole board.
        route_driver_ids = sorted(newest.keys() | by_driver.keys())
        driver_names = labels_by_id(User, route_driver_ids, lambda u: u.person_label)
        for driver_id in route_driver_ids:
            row = newest.get(driver_id)
            pinned = {str(k): int(v) for k, v in ((row.pinned_stops if row else None) or {}).items()}
            # The stop the driver is driving to, on today's board only: a past day's route has none. Asked
            # only of a driver with a stop under way, so a board of idle drivers costs no query.
            under_way = any(d.status in COMMITTED_STATUSES for d in by_driver.get(driver_id, []))
            committed = route_service.get_committed_stop(driver_id) if is_today and under_way else None
            stops = []
            for position, delivery in enumerate(
                cls.sequence_active_stops(
                    by_driver.get(driver_id, []),
                    row.optimized_order if row else None,
                    # Appending an owned-but-unsequenced stop is a statement
                    # about the plan being executed right now — three of the
                    # four assign paths lag the sequence, and today's board must
                    # not hide live work. A row from another day carries no such
                    # promise, and growing it with today's deliveries would be a
                    # fresh way of showing one day's work under another's date.
                    include_unsequenced=is_today,
                )
            ):
                order = delivery.order
                address = order.delivery_address if order else None
                stops.append(
                    {
                        "delivery_id": delivery.id,
                        "order_id": delivery.order_id,
                        "order_number": order.order_number if order else None,
                        "position": position,
                        "pinned": str(delivery.id) in pinned,
                        "lat": float(address.latitude) if address and address.latitude is not None else None,
                        "lng": float(address.longitude) if address and address.longitude is not None else None,
                        "address_label": cls._address_label(address),
                        "customer_name": order.user.full_name if order and order.user else "",
                        "delivery_status": cls._value(delivery.status),
                        # On the way to it or at its door (`COMMITTED_STATUSES`):
                        # the panel's "In progress" tag reads this, never the status.
                        "in_progress": delivery.status in COMMITTED_STATUSES,
                        **cls._items_fields(order),
                        "van_shortfall": shortfalls(order, delivery),
                    }
                )
            # The first stop is the one the driver is driving to, which stays
            # first (owner decision D3, `RouteOptimizationService.hoist_committed`):
            # the panel keeps that row in place and lets nothing move above it.
            head_locked = bool(stops) and committed is not None and stops[0]["delivery_id"] == committed.id
            times = published.driver_times(plan, driver_id, [s["delivery_id"] for s in stops])
            for stop in stops:
                stop.update(times.stop_fields(stop["delivery_id"]))
            planned_fields = {"planned_finish_at": times.finish_at, "planned_at": times.planned_at}
            if row is None:
                routes.append(
                    {
                        "driver_id": driver_id,
                        "driver_name": driver_names.get(driver_id),
                        **cls._unplanned_route_fields(),
                        **planned_fields,
                        "head_locked": head_locked,
                        "stops": stops,
                    }
                )
                continue
            routes.append(
                {
                    "route_id": row.id,
                    "driver_id": driver_id,
                    "driver_name": driver_names.get(driver_id),
                    "manual_override": bool(row.manual_override),
                    "overridden_by_name": (row.overridden_by_user.full_name if row.overridden_by_user else None),
                    "overridden_at": row.overridden_at.isoformat() if row.overridden_at else None,
                    "total_distance_km": row.total_distance_km,
                    "estimated_duration_minutes": row.estimated_duration_minutes,
                    # `extra_data["metrics_stale"]` is set whenever a stop moves
                    # on/off this route (RouteOptimizationService's
                    # `mark_metrics_stale`, called from every ownership change)
                    # or a re-measure of the sequence failed
                    # (`RouteOptimizationService.apply_measurement`) — the
                    # distance/duration above can describe a route that no
                    # longer matches `stops`. This must reach the admin panel so
                    # it can qualify the number instead of showing it as
                    # confidently current.
                    "metrics_stale": bool((row.extra_data or {}).get("metrics_stale", False)),
                    # The figures above and the legs below are a straight-line
                    # estimate (`extra_data["fallback"]`, decided where the route
                    # is measured): no road engine answered; the panel qualifies
                    # the numbers. The finish time is not these figures but the
                    # engine's (`planned_finish_at`, owner decision D13).
                    "metrics_approximate": bool((row.extra_data or {}).get("fallback", False)),
                    # Per-stop drive to each stop, `[{delivery_id,
                    # from_delivery_id, distance_km, duration_minutes}]`, from the
                    # same measurement as the totals above
                    # (`RouteOptimizationService._write_metrics`): from the
                    # driver's position at that measurement, travel only. Each leg
                    # names both its stops, so a reader pairs by id, never by
                    # position. None on a row measured before legs were recorded.
                    "legs": (row.extra_data or {}).get("legs"),
                    "start_lat": row.start_location_lat,
                    "start_lng": row.start_location_lng,
                    # When the road line must be fetched again (`geometry_key`),
                    # from the stops drawn here, as the geometry endpoint draws them.
                    "geometry_key": cls.geometry_key(
                        row, [(s["lat"], s["lng"]) for s in stops if s["lat"] is not None and s["lng"] is not None]
                    ),
                    # The engine's expected arrival at this driver's last stop
                    # today and when its plan was made (`eta_plan.published`),
                    # an estimate the panel labels as one; each stop carries
                    # `planned_arrival_at` / `planned_arrival_day` from the same
                    # rule. Aware UTC, None when nothing is shown.
                    **planned_fields,
                    "head_locked": head_locked,
                    "stops": stops,
                }
            )
        return routes

    @staticmethod
    def _unplanned_route_fields() -> Dict[str, Any]:
        """Route fields for a driver with live work but no route row: nothing
        measured yet, drawn from the warehouse (the optimiser's own fallback start)."""
        start_lat, start_lng = get_warehouse_coordinates()
        return {
            "route_id": None,
            "manual_override": False,
            "overridden_by_name": None,
            "overridden_at": None,
            "total_distance_km": None,
            "estimated_duration_minutes": None,
            "metrics_stale": False,
            "metrics_approximate": False,
            "legs": None,
            "start_lat": start_lat,
            "start_lng": start_lng,
            "geometry_key": None,
        }


class _VanShortfalls:
    """`van_shortfall` for one snapshot (spec 2026-11-18 §6.14): computed once per (order, driver) and reused by every
    panel that shows the order, each driver's van read once (`VanState`, which memoises `vehicle_for`). A stop with no
    driver, or an order with no accessory, costs no query."""

    def __init__(self):
        self._vans: Dict[int, VanState] = {}
        self._answers: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}

    def __call__(self, order: Optional[Order], delivery: Optional[Delivery]) -> List[Dict[str, Any]]:
        driver_id = delivery.delivery_person_id if delivery is not None else None
        if order is None or driver_id is None:
            return []
        key = (order.id, driver_id)
        if key not in self._answers:
            van = self._vans.get(driver_id)
            if van is None:
                van = self._vans[driver_id] = VanState(driver_id)
            self._answers[key] = VanStockService.van_shortfall(driver_id, order, delivery_id=delivery.id, van=van)
        return self._answers[key]
