"""Admin API for the dispatch map.

Thin HTTP layer: parsing, permissions, status-code mapping. All behaviour lives
in DispatchService (read) and RouteEditService (write).
"""

import json
import logging
from datetime import date
from typing import Optional

from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError as PydanticValidationError

from business_app import redis_client
from business_app.serializers.dispatch_serializers import (
    AssignStopRequest,
    SetStopOrderRequest,
    UnassignStopRequest,
)
from business_app.services.dispatch_service import DispatchService
from business_app.services.maps_service import MapsService
from business_app.services.route_edit_service import RouteEditService, RouteStaleError
from business_app.utils.api_responses import success_response, validation_error_response
from business_app.utils.decorators import validate_admin_action
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.rate_limiting import exempt_from_default_limit
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting

logger = logging.getLogger(__name__)

admin_dispatch_bp = Blueprint("admin_dispatch", __name__)

# Geometry is keyed by the SEQUENCE, so panning, the 30s poll and re-selecting a
# driver are all free; only a real route change re-fetches. Invalidation is
# implicit — a new sequence is a new key. It is kept GEOMETRY_CACHE_TTL_SECONDS.
# A route OSRM answered without a usable line is kept only
# GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS, so the next poll after OSRM recovers
# draws the road instead of many more minutes of dashed legs. A failed call is
# never cached; its breaker makes retries cheap. Both are admin settings
# (Delivery), read per request.


def _validated(schema_cls):
    try:
        return schema_cls(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())


@admin_dispatch_bp.route("/dispatch/snapshot", methods=["GET"])
@exempt_from_default_limit  # the admin UI refetches it every ADMIN_DISPATCH_POLL_SECONDS (Dispatch)
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_delivery", "manage_delivery"])
def dispatch_snapshot():
    """Everything the dispatch map draws for one day."""
    raw = request.args.get("date")
    if raw:
        try:
            target = date.fromisoformat(raw)
        except ValueError:
            return validation_error_response("date must be YYYY-MM-DD")
    else:
        target = DispatchService.today()

    return success_response(data=DispatchService.get_snapshot(target))


def _retry_after(geometry_missing: bool) -> Optional[int]:
    """When the map should ask again for a line it could not draw: as soon as the short negative cache lets a new
    attempt through. The page polls on this (`Dispatch.js`), because its geometry query is otherwise keyed on the stop
    sequence and would keep dashed legs for as long as the stops stay the same."""
    return get_setting("GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS") if geometry_missing else None


def _no_geometry(driver_id: int, *, approximate: bool) -> dict:
    """The payload for "there is no measured route to show": one shape for every such exit."""
    return {
        "driver_id": driver_id,
        "geometry": None,
        "approximate": approximate,
        "retry_after_seconds": _retry_after(approximate),
        "cached": False,
    }


@admin_dispatch_bp.route("/dispatch/routes/<int:driver_id>/geometry", methods=["GET"])
@exempt_from_default_limit  # Dispatch refetches it after each retry_after_seconds while the road engine is down
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_delivery", "manage_delivery"])
def dispatch_route_geometry(driver_id):
    """Real road geometry for a driver's planned route: the polyline only.

    The per-stop km/min are NOT measured here. They are the route's own
    measurement (`DeliveryRoute.extra_data["legs"]`, published on the snapshot
    as `routes[].legs`), taken from the driver's current position by the same
    matrix as the header totals. The polyline comes from the same OSRM engine
    as that matrix (`MapsService.get_road_route`), never from MAPS_PROVIDER,
    so the line follows the roads the figures were measured on. It is cached
    under the route's `geometry_key` (`DispatchService.geometry_key`), which
    the snapshot publishes: a new key (stops changed, or the start moved about
    150 m) is a new line. The self-hosted OSRM is never a paid call; Google is
    not asked here at all (owner rule 2026-11-03 is about Google).
    """
    # Same `date` contract as the snapshot: the polyline layer and the panels it
    # sits above must describe the same day, or the map draws today's road path
    # over another day's orders.
    raw_date = request.args.get("date")
    target = None
    if raw_date:
        try:
            target = date.fromisoformat(raw_date)
        except ValueError:
            return validation_error_response("date must be YYYY-MM-DD")

    route = DispatchService.route_for_driver(driver_id, target)
    if route is None or not route.optimized_order:
        return success_response(data=_no_geometry(driver_id, approximate=False))

    # Resolved via DispatchService (service-layer-first), not a raw model
    # query here: geometry is polled per selected driver, and rebuilding
    # every order/driver/route for one polyline is a lot of query for
    # nothing, so this resolves exactly the stops on ONE route. Another day's
    # route is drawn through its own stops only, as the snapshot lists them.
    is_today = target is None or target == DispatchService.today()
    points = DispatchService.route_stop_coordinates(route, include_unsequenced=is_today)
    geometry_key = DispatchService.geometry_key(route, points)
    if geometry_key is None:
        return success_response(data=_no_geometry(driver_id, approximate=False))

    # Drawn from the exact start; cached under the key the snapshot publishes.
    start = (route.start_location_lat, route.start_location_lng)
    cache_key = RedisKeyspace.dispatch_route_geometry(driver_id, geometry_key)

    try:
        cached = redis_client.get(cache_key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("geometry cache read failed driver=%s: %s", driver_id, exc)
        cached = None
    if cached:
        payload = json.loads(cached)
        payload["cached"] = True
        return success_response(data=payload)

    try:
        result = MapsService().get_road_route(
            start[0], start[1], points[-1][0], points[-1][1], waypoints=points[:-1] or None
        )
        # `MapsService.get_road_route()` already normalises the geometry into
        # `[[lat, lng], ...] | None` — this handler just relays it,
        # deliberately with no provider-shape knowledge of its own
        # (boundary-coupling budget for this file is 0, enforced by
        # test_structure_boundary_regressions.py).
        geometry = result.get("geometry")
        payload = {
            "driver_id": driver_id,
            "geometry": geometry,
            "distance_km": result.get("distance_km"),
            "duration_minutes": result.get("duration_minutes"),
            # A provider call can succeed (no exception) yet still carry no
            # usable path — MapsService already reports that as `geometry:
            # None`, so mirror it here instead of hard-coding False. Getting
            # this wrong is exactly how the dashed fallback used to render
            # correctly (OperationsMap.jsx checks geometry length, not this
            # flag) while the API silently lied about it being real.
            "approximate": geometry is None,
            "retry_after_seconds": _retry_after(geometry is None),
            "cached": False,
        }
        try:
            ttl = get_setting(
                "GEOMETRY_CACHE_TTL_SECONDS" if geometry is not None else "GEOMETRY_NEGATIVE_CACHE_TTL_SECONDS"
            )
            redis_client.setex(cache_key, ttl, json.dumps(payload))
        except Exception as exc:  # noqa: BLE001
            logger.warning("geometry cache write failed driver=%s: %s", driver_id, exc)
        return success_response(data=payload)
    except Exception as exc:  # noqa: BLE001
        # Degrade, never blank: the UI draws straight dashed legs and badges them
        # as approximate rather than showing an empty map or a fake road path.
        logger.warning("route geometry unavailable driver=%s: %s", driver_id, exc)
        return success_response(data=_no_geometry(driver_id, approximate=True))


@admin_dispatch_bp.route("/dispatch/routes/<int:driver_id>/stops", methods=["PUT"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_delivery"])
def dispatch_set_stops(driver_id):
    """Persist an admin-authored stop sequence."""
    payload = _validated(SetStopOrderRequest)
    if not isinstance(payload, SetStopOrderRequest):
        return payload

    try:
        route = RouteEditService.set_stop_order(
            driver_id=driver_id,
            ordered_delivery_ids=payload.ordered_delivery_ids,
            pinned=payload.pinned,
            actor_id=int(get_jwt_identity()),
            expected_delivery_ids=payload.expected_delivery_ids,
        )
    except RouteStaleError as exc:
        # 409, not 400: the request was well-formed, the world moved.
        return (
            jsonify(
                {
                    "success": False,
                    "message": str(exc),
                    "error_code": "DISPATCH_ROUTE_STALE",
                    "data": {"current_delivery_ids": exc.current_delivery_ids},
                }
            ),
            409,
        )

    return success_response(data={"route": route.to_dict()})


@admin_dispatch_bp.route("/dispatch/routes/<int:driver_id>/reoptimize", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_delivery"])
def dispatch_reoptimize(driver_id):
    """Drop the manual lock and re-solve from scratch."""
    route = RouteEditService.reoptimize(driver_id=driver_id, actor_id=int(get_jwt_identity()))
    return success_response(data={"route": route.to_dict() if route else None})


@admin_dispatch_bp.route("/dispatch/stops/<int:delivery_id>/assign", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_delivery"])
def dispatch_assign_stop(delivery_id):
    """Move a stop onto a driver (from another driver or from the pool)."""
    payload = _validated(AssignStopRequest)
    if not isinstance(payload, AssignStopRequest):
        return payload

    delivery = RouteEditService.move_stop(
        delivery_id=delivery_id,
        to_driver_id=payload.driver_id,
        actor_id=int(get_jwt_identity()),
        position=payload.position,
    )
    return success_response(data={"delivery_id": delivery.id})


@admin_dispatch_bp.route("/dispatch/stops/<int:delivery_id>/unassign", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_delivery"])
def dispatch_unassign_stop(delivery_id):
    """Return a stop to the unassigned pool."""
    payload = _validated(UnassignStopRequest)
    if not isinstance(payload, UnassignStopRequest):
        return payload

    delivery = RouteEditService.return_stop_to_pool(
        delivery_id=delivery_id,
        actor_id=int(get_jwt_identity()),
        reason=payload.reason,
    )
    return success_response(data={"delivery_id": delivery.id})
