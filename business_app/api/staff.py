"""
Staff API endpoints for the Water Business Platform.
Handles staff authentication, delivery operations, and operator actions.
"""

from decimal import Decimal

from flask import Blueprint, current_app, g, request
from flask_jwt_extended import jwt_required, get_jwt_identity
from pydantic import ValidationError as PydanticValidationError

from business_app.serializers.address_kind import address_payloads
from business_app.serializers.basket_serializers import parse_basket_items_query
from business_app.services.address_guard_service import take_confirm_flag
from business_app.services.driver_expense.claims import DriverExpenseClaims
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.services.staff_service import StaffService
from business_app.utils.service_factory import get_corporate_contract_service
from business_app.utils.address_helpers import door_fields, get_address_line
from business_app.utils.decorators import require_staff_roles, verify_webhook_signature
from business_app.utils.delivery_window import format_delivery_window, parse_schedule
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.api_responses import price_changed_response, staff_state_changed_response, success_response
from business_app.utils.exceptions import StateChangedError, ValidationError
from business_app.utils.timezone_utils import ensure_utc

staff_bp = Blueprint("staff", __name__)

# --- Staff Authentication ---


@staff_bp.route("/auth/login", methods=["POST"])
@verify_webhook_signature(secret_config_key="WEBHOOK_SECRET")
@handle_api_exception
def staff_login():
    """Staff login: pre-bound telegram_id or one-time invite-token binding."""
    data = request.get_json()
    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")

    telegram_id = data.get("telegram_id")
    invite_token = data.get("invite_token")

    if not telegram_id:
        raise ValidationError("telegram_id is required", error_code="STAFF_TELEGRAM_ID_REQUIRED")

    result = StaffService.authenticate_and_link_staff(
        telegram_id=str(telegram_id),
        invite_token=invite_token,
    )
    return success_response(result, status_code=200)


@staff_bp.route("/auth/refresh", methods=["POST"])
@handle_api_exception
@jwt_required(refresh=True)
def staff_refresh_token():
    """Refresh JWT access token"""
    auth_header = request.headers.get("Authorization", "")
    refresh_token = None
    if auth_header.startswith("Bearer "):
        refresh_token = auth_header[7:].strip()

    if not refresh_token:
        refresh_cookie_name = current_app.config.get("JWT_REFRESH_COOKIE_NAME", "refresh_token_cookie")
        refresh_token = request.cookies.get(refresh_cookie_name)

    if not refresh_token:
        raise ValidationError("Refresh token is required", error_code="STAFF_REFRESH_TOKEN_REQUIRED")

    # Block staff an admin has deactivated before minting a fresh token.
    StaffService.assert_staff_active_by_user_id(get_jwt_identity())

    from business_app.services.token_service import TokenService

    token_service = TokenService()
    refreshed = token_service.refresh_access_token(refresh_token)

    return success_response(
        {
            "access_token": refreshed["access_token"],
            "expires_in": refreshed.get("expires_in", 3600),
        }
    )


# --- Delivery Operations ---


@staff_bp.route("/delivery/pool", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def get_order_pool():
    """Get unassigned orders available for pickup.

    Each row's `accept_block_code` is the refusal Accept would get for the calling driver before capacity
    (`DeliveryAssignmentService.accept_block`: STAFF_DRIVER_COD_BLOCKED, BOTTLE_SESSION_REQUIRED or null; null for an
    operator), so the bot draws the remedy instead of Accept (B-16). `data.joinable` says whether the caller has a trip
    to join (`BottleTrackingService.any_joinable_for`, B-18). `can_mark_preparing` says whether "Mark preparing" would
    be accepted for the caller (`StaffService.can_mark_preparing`, B-17): for a driver, only on a row they can still
    claim.
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.services.delivery_assignment_service import DeliveryAssignmentService, DriverAcceptState

    current_user_id = int(get_jwt_identity())
    # The driver's parts of the block (COD block, trip) are read once for the page, not once per row.
    accept_state = DriverAcceptState(current_user_id) if "delivery_driver" in g.current_staff_roles else None
    preparing_needs_claim = StaffService.preparing_needs_claim(g.current_staff_roles)
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 20, type=int)
    order_id = request.args.get("order_id", type=int)
    delivery_id = request.args.get("delivery_id", type=int)
    include_assigned = request.args.get("include_assigned", "false").lower() == "true"

    pool = StaffService.get_delivery_pool(
        {
            "page": page,
            "per_page": per_page,
            "order_id": order_id,
            "delivery_id": delivery_id,
            "include_assigned": include_assigned,
        }
    )

    items = []
    for delivery in pool.get("items", []):
        order = delivery.order
        address = order.delivery_address if order else None
        assignee = delivery.delivery_person if delivery else None
        cod_projection = StaffService.get_cod_collection_projection(order)

        order_items = []
        if order and order.order_items:
            for oi in order.order_items:
                order_items.append(
                    {
                        "product_name": oi.product.name if oi.product else "",
                        "quantity": oi.quantity,
                        "unit_price": float(oi.unit_price) if oi.unit_price else 0,
                        "total_price": float(oi.total_price) if oi.total_price else 0,
                    }
                )

        order_status = (
            order.status.value if order and hasattr(order.status, "value") else (order.status if order else None)
        )
        delivery_status = (
            delivery.status.value
            if delivery and hasattr(delivery.status, "value")
            else (delivery.status if delivery else None)
        )

        items.append(
            {
                "delivery_id": delivery.id,
                "order_id": order.id if order else None,
                "order_number": order.order_number if order else None,
                "status": order_status,
                "delivery_status": delivery_status,
                # The bot's "View details" card hides Accept / Mark-preparing on
                # False. Published here, never re-derived from `delivery_status`
                # in the bot: a RESCHEDULED row is driverless yet unclaimable.
                "is_claimable": StaffService.is_delivery_claimable(delivery),
                # One function with `mark_order_preparing`'s refusals (B-17).
                "can_mark_preparing": bool(
                    order
                    and StaffService.can_mark_preparing(order, needs_claim=preparing_needs_claim, delivery=delivery)
                ),
                "accept_block_code": (
                    DeliveryAssignmentService.accept_block(delivery, current_user_id, state=accept_state)
                    if accept_state is not None
                    else None
                ),
                "customer_name": (
                    f"{order.user.first_name} {order.user.last_name or ''}".strip() if order and order.user else ""
                ),
                "customer_phone": order.user.phone if order and order.user else "",
                "district": address.district if address else "",
                "address": get_address_line(address),
                "total_amount": float(order.total_amount) if order and order.total_amount else 0,
                "payment_method": order.payment_method.value if order and order.payment_method else "cash",
                "payment_status": (
                    order.payment.status.value
                    if order and getattr(order, "payment", None) and hasattr(order.payment.status, "value")
                    else None
                ),
                "amount_collected": (
                    float(order.payment.amount_collected or 0) if order and getattr(order, "payment", None) else 0
                ),
                "outstanding_amount": (
                    float(order.payment.outstanding_amount or 0) if order and getattr(order, "payment", None) else 0
                ),
                "cod_reserved_prepayment_amount": cod_projection["cod_reserved_prepayment_amount"],
                "expected_cash_to_collect": cod_projection["expected_cash_to_collect"],
                "cash_settlement_amount": cod_projection["cash_settlement_amount"],
                "amount_paid": cod_projection["amount_paid"],
                "item_count": len(order.order_items) if order and order.order_items else 0,
                "items": order_items,
                "delivery_notes": order.delivery_notes or "",
                "delivery_instructions": address.delivery_instructions or "" if address else "",
                # Structured door details the customer bot collects. Without
                # these the driver only ever sees the street line and has to
                # phone the customer for the flat/floor.
                "apartment_number": address.apartment_number or "" if address else "",
                "floor_number": address.floor_number or "" if address else "",
                "delivery_window": (
                    format_delivery_window(order.delivery_window_start, order.delivery_window_end) if order else None
                ),
                "created_at": order.created_at.isoformat() if order and order.created_at else None,
                "delivery_person_id": delivery.delivery_person_id,
                "delivery_person_name": assignee.full_name if assignee else "",
            }
        )

    return success_response(
        {
            "items": items,
            "joinable": BottleTrackingService().any_joinable_for(current_user_id),
            "pagination": pool.get(
                "pagination",
                {
                    "page": page,
                    "per_page": per_page,
                    "total": len(items),
                    "pages": 1,
                },
            ),
        }
    )


@staff_bp.route("/delivery/accept/<int:delivery_id>", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def accept_order(delivery_id):
    """Accept/pick an order from the pool (with row locking)"""
    from business_app.services.route_optimization_service import RouteOptimizationService

    current_user_id = get_jwt_identity()
    delivery = StaffService.accept_order(delivery_id, current_user_id)

    # Surface location_status so the bot can decide whether to prompt the
    # driver to share their live location right after accepting. Without a
    # known driver location the optimizer falls back to the depot / city
    # center, which produces a misleading "Next stop" suggestion.
    location_status = RouteOptimizationService().location_status(int(current_user_id))

    return success_response(
        {
            "delivery_id": delivery.id,
            "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
            "message": "Order accepted successfully",
            "location_status": location_status,
        }
    )


@staff_bp.route("/delivery/<int:delivery_id>/status", methods=["PUT"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def update_delivery_status(delivery_id):
    """Update delivery status with validation.

    Only the delivery's current driver may move it. A card drawn before a
    reschedule, reassign or return to the pool is answered with 409
    STAFF_DELIVERY_NOT_OWNED, and nothing is written (R20).

    The optional top-level ``delivery_address_id`` is the order address the
    driver's screen was drawn with. An Arrived, Delivered or Failed step whose
    address the admin has since changed is answered with 409
    STAFF_DELIVERY_ADDRESS_CHANGED, and nothing is written (R10). A body with no
    id is not checked, so an older bot build keeps working during a deploy.
    """
    current_user_id = get_jwt_identity()
    data = request.get_json()

    if not data or "status" not in data:
        raise ValidationError("status field is required", error_code="STAFF_STATUS_REQUIRED")

    metadata = data.get("metadata", {})
    raw = data.get("delivery_address_id")
    try:
        # A string id would never equal the FK, and every tap would be refused 409.
        expected_address_id = None if raw is None else int(raw)
    except (TypeError, ValueError):
        raise ValidationError(
            "delivery_address_id must be an integer",
            error_code="STAFF_INVALID_DELIVERY_ADDRESS_ID",
        )
    delivery = StaffService.update_delivery_status(
        delivery_id,
        data["status"],
        current_user_id,
        metadata,
        acting_driver_id=int(current_user_id),
        expected_address_id=expected_address_id,
    )

    return success_response(
        {
            "delivery_id": delivery.id,
            "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
            "message": "Status updated successfully",
        }
    )


@staff_bp.route("/delivery/me/location", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def update_my_location():
    """Update the driver's own current location (no delivery_id required).
    Enqueues a debounced route re-optimization and returns the active-
    deliveries payload (same shape as GET /delivery/active) sorted by the
    last persisted route.

    A share (one-shot or live edit) within the arrival radius of the driver's nearest in-transit stop, with a
    known good accuracy, also marks that stop arrived and messages the customer (owner decision 2026-11-17).
    """
    current_user_id = int(get_jwt_identity())
    data = request.get_json() or {}
    try:
        lat = float(data.get("latitude"))
        lng = float(data.get("longitude"))
    except (TypeError, ValueError):
        raise ValidationError(
            "latitude and longitude must be numeric",
            error_code="STAFF_INVALID_COORDINATES",
        )

    # Optional: Telegram only sends horizontal_accuracy on clients that
    # measure it. Absent stays absent — the service treats None as "unknown",
    # never as "coarse".
    raw_accuracy = data.get("horizontal_accuracy")
    if raw_accuracy is None:
        accuracy_m = None
    else:
        try:
            accuracy_m = float(raw_accuracy)
        except (TypeError, ValueError):
            raise ValidationError(
                "horizontal_accuracy must be numeric",
                error_code="STAFF_INVALID_COORDINATES",
            )

    StaffService.update_driver_location(current_user_id, lat, lng, accuracy_m)

    # Re-optimize OFF the request thread (plan §4.5). The task debounces
    # per-driver inside the service; the response below simply reflects the
    # last persisted sequence and the bot re-renders when the silent
    # route-updated webhook lands.
    try:
        from business_app.tasks.delivery_tasks import optimize_driver_route_task

        optimize_driver_route_task.delay(current_user_id, "location_update")
    except Exception as exc:  # noqa: BLE001 — non-critical
        current_app.logger.warning(
            "location-update optimize enqueue failed for driver=%s: %s",
            current_user_id,
            exc,
        )

    # Reuse the active-deliveries response shape so the bot can edit-in-place.
    return get_active_deliveries()


@staff_bp.route("/delivery/me/location-nudge", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def my_location_nudge():
    """Tell the staff bot whether this driver is due a "please share your location" reminder.

    Returns `{"due": bool, "reason": "due"|"no_driver_profile"|"off_shift"|"in_progress"|"fresh",
    "interval_seconds": int}`. The backend owns the decision and the interval; the bot keeps no copy of either.
    """
    return success_response(StaffService.driver_location_nudge(int(get_jwt_identity())), status_code=200)


@staff_bp.route("/delivery/<int:delivery_id>/location", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def update_location(delivery_id):
    """Update delivery person's live location"""
    data = request.get_json()
    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")

    lat = data.get("latitude")
    lng = data.get("longitude")

    if lat is None or lng is None:
        raise ValidationError("latitude and longitude are required", error_code="STAFF_COORDINATES_REQUIRED")

    current_user_id = int(get_jwt_identity())
    StaffService.update_delivery_location(delivery_id, lat, lng, acting_driver_id=current_user_id)

    return success_response({"message": "Location updated"})


def _customer_bottle_balance(order) -> float:
    """Empties the customer currently holds at this delivery's PHYSICAL place (0 if none).

    One place, one pool: the address group when the delivery address is grouped,
    else the address itself. A customer ordering the same home from a second
    phone therefore still surfaces the true total of empties the driver should
    collect. Negative/over-credited places read as 0.
    """
    if not order or not order.delivery_address_id:
        return 0.0
    from business_app.services.bottle_tracking_service import BottleTrackingService

    place_balance = BottleTrackingService.get_place_balance(order.delivery_address_id)
    return max(0.0, float(place_balance or 0))


def _tryout_bottles_in_balance(order) -> float:
    """The try-out share of the place's bottles (0 if none) — the driver is told
    which of the empties he should collect came from a try-out."""
    if not order or not order.delivery_address_id:
        return 0.0
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return float(BottleTrackingService.tryout_bottles_in_place(order.delivery_address_id))


def _place_bottle_balance_signed(order) -> float:
    """The place's SIGNED balance — negative means over-returned.

    `_customer_bottle_balance` clamps to 0 on purpose: the "All N returned"
    anchor must never offer a negative quantity. This is an additional field so
    the driver can be TOLD the place is over-returned, not a change to that one.
    """
    if not order or not order.delivery_address_id:
        return 0.0
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return float(BottleTrackingService.get_place_balance(order.delivery_address_id) or 0)


def _place_cod_context(order) -> dict:
    """Place-group COD context for a delivery card (spec 8).

    Thin adapter over ``CashCollectionService.get_place_cod_context`` — the
    lookup lives in the service layer so this module stays free of model
    imports and direct ORM access (API boundary budget). Zeroed for ungrouped
    addresses so ungrouped customers' payloads are byte-identical to today
    plus constant-false fields.
    """
    from business_app.services.cash_collection_service import CashCollectionService

    address_id = getattr(order, "delivery_address_id", None) if order else None
    return CashCollectionService().get_place_cod_context(address_id)


def _prior_debt_fields(prior_debt: dict) -> dict:
    """One `StaffService.prior_debt_by_customer` entry as the row's `customer_prior_debt_*` keys."""
    return {
        "customer_prior_debt_amount": prior_debt["amount"],
        "customer_prior_debt_count": prior_debt["debt_count"],
        "customer_prior_debt_scope": prior_debt["scope_type"],
    }


@staff_bp.route("/delivery/active", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_active_deliveries():
    """Get my active deliveries.

    Each row's `progress_block_code` is the refusal the stop's next forward step would get
    (`StaffService.progress_block`: the trip guard's BOTTLE_SESSION_REQUIRED or BOTTLE_SESSION_CAPACITY_EXCEEDED, at
    the Delivered step the van-stock booking's STOCK_NOT_ON_BOARD, or null), so the bot draws the remedy instead of
    that step (B-21); `progress_block_details` is the STOCK_NOT_ON_BOARD refusal's `{reason, lines}` (else null).
    `van_shortfall` is what the driver's van lacks for the stop's accessories (`VanStockService.van_shortfall`, spec
    2026-11-18 §6.14): informational, it refuses nothing. The driver's trip and its free figures are read once for the
    whole list (`DriverTripState`), and so is his van (`VanState`), not once per stop. `data.joinable` says whether
    the driver has a trip to join (`BottleTrackingService.any_joinable_for`, B-18).
    `customer_prior_debt_amount` / `_count` / `_scope` are the customer's earlier delivered debt as 💸 Collect would
    offer it (`StaffService.prior_debt_by_customer`, read once per distinct customer); `_scope` is "place" or "cluster".
    `planned_arrival_at` / `planned_arrival_day` and `route_summary.finish_eta` are the engine's estimate
    (`eta_plan.published.driver_times`, owner decision D13): a stop's expected arrival today (aware UTC), or "tomorrow"
    / "later" without a time, or both null; the finish is the expected arrival at the last stop today, or null.
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService, DriverTripState
    from business_app.services.van_stock_service import VanState, VanStockService

    current_user_id = get_jwt_identity()
    deliveries = StaffService.get_active_deliveries(current_user_id)
    trip_state = DriverTripState(int(current_user_id))
    van_state = VanState(int(current_user_id))
    # What 💸 Collect would offer each stop's customer, once per distinct customer (spec 2026-12-11 §1).
    prior_debts = StaffService().prior_debt_by_customer(
        delivery.order.user_id if delivery.order else None for delivery in deliveries
    )

    items = []
    for delivery in deliveries:
        order = delivery.order
        address = order.delivery_address if order else None
        cod_projection = StaffService.get_cod_collection_projection(order)
        progress_block = StaffService.progress_block(delivery, state=trip_state, van=van_state)

        item_list = []
        if order and order.order_items:
            for oi in order.order_items:
                item_list.append(
                    {
                        "product_name": oi.product.name if oi.product else "",
                        "quantity": oi.quantity,
                        "unit_price": float(oi.unit_price) if oi.unit_price else 0,
                    }
                )

        items.append(
            {
                "delivery_id": delivery.id,
                "order_id": order.id if order else None,
                "customer_id": order.user_id if order else None,
                "order_number": order.order_number if order else None,
                "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
                "progress_block_code": progress_block.code,
                "progress_block_details": progress_block.details,
                "van_shortfall": (
                    VanStockService.van_shortfall(int(current_user_id), order, delivery_id=delivery.id, van=van_state)
                    if order
                    else []
                ),
                "customer_name": (
                    f"{order.user.first_name} {order.user.last_name or ''}".strip() if order and order.user else ""
                ),
                "customer_phone": order.user.phone if order and order.user else "",
                **door_fields(address),
                # R10: the staff bot's status buttons carry the address the stop view
                # was drawn with, and the status PUT sends it back.
                "delivery_address_id": order.delivery_address_id if order else None,
                "total_amount": float(order.total_amount) if order and order.total_amount else 0,
                "payment_method": order.payment_method.value if order and order.payment_method else "cash",
                "payment_status": (
                    order.payment.status.value
                    if order and getattr(order, "payment", None) and hasattr(order.payment.status, "value")
                    else None
                ),
                "amount_collected": (
                    float(order.payment.amount_collected or 0) if order and getattr(order, "payment", None) else 0
                ),
                "outstanding_amount": (
                    float(order.payment.outstanding_amount or 0) if order and getattr(order, "payment", None) else 0
                ),
                "cod_reserved_prepayment_amount": cod_projection["cod_reserved_prepayment_amount"],
                "expected_cash_to_collect": cod_projection["expected_cash_to_collect"],
                "cash_settlement_amount": cod_projection["cash_settlement_amount"],
                "amount_paid": cod_projection["amount_paid"],
                "items": item_list,
                "delivery_notes": order.delivery_notes or "",
                # `door_fields` above carries the structured door details the customer bot
                # collects, so the driver is not left phoning the customer for the flat/floor.
                # Destination coordinates (order address)
                "destination_latitude": address.latitude if address else None,
                "destination_longitude": address.longitude if address else None,
                # Driver's last known delivery coordinates (origin candidate)
                "current_location_lat": delivery.current_location_lat,
                "current_location_lng": delivery.current_location_lng,
                # Returnable bottle info
                # WRITE-GUARD INPUT, not decoration: staff_bot's
                # `_get_expected_bottles` gates the whole at-door bottle-return
                # step on this number. It used to be an inline re-derivation of
                # the returnable rule, which meant any change to the rule left
                # the driver's gate on the old one. It now goes through the same
                # `Product.returnable_bottles_for` SSOT as the ledger write, so
                # the gate and the booking can never disagree.
                "expected_returnable_bottles": (
                    float(
                        sum(
                            (
                                oi.product.returnable_bottles_for(oi.quantity)
                                for oi in (order.order_items or [])
                                if oi.product
                            ),
                            Decimal("0.00"),
                        )
                    )
                    if order
                    else 0
                ),
                # Empties the customer currently holds at this address (return anchor).
                "customer_bottle_balance": _customer_bottle_balance(order),
                # Of those, the bottles that came from a try-out (0 when none).
                "tryout_bottles_in_balance": _tryout_bottles_in_balance(order),
                # The place's SIGNED balance — additional to the clamped anchor above,
                # so the driver can be told when the place is over-returned.
                "place_bottle_balance_signed": _place_bottle_balance_signed(order),
                # Place-group COD context (spec 8) — zeros when ungrouped.
                **_place_cod_context(order),
                # The customer's earlier delivered debt, exactly the 💸 Collect screen's `collectible_now`
                # (`resolve_collect_scope`); the stop's own order is the "To collect now" figure above, never this.
                **_prior_debt_fields(prior_debts[order.user_id if order else None]),
            }
        )

    # Apply route optimization ordering + next-stop annotations.
    from business_app.services.route_optimization_service import RouteOptimizationService

    route_svc = RouteOptimizationService()
    items = route_svc.annotate_active_items(current_user_id, items)
    # The engine's estimate per stop and the finish (owner decision D13), in the order the card lists the stops: the
    # same rule as the dispatch panel's (`eta_plan.published.driver_times`).
    from business_app.services.eta_plan import published

    times = published.driver_times(published.load(), int(current_user_id), [item["delivery_id"] for item in items])
    for item in items:
        item.update(times.stop_fields(item["delivery_id"]))

    return success_response(
        {
            "items": items,
            "total": len(items),
            "joinable": BottleTrackingService().any_joinable_for(int(current_user_id)),
            "location_status": route_svc.location_status(int(current_user_id)),
            "route_summary": route_svc.build_route_summary(
                int(current_user_id), len(items), finish_eta=times.finish_at
            ),
        }
    )


def _failed_delivery_row(delivery, failed_at) -> dict:
    """One delivery awaiting a new date, as the operator bot shows it (F9, F12).

    The ONE shape of a failed row. The list and the one-row read both build it here,
    so a card drawn from an alert and a card drawn from the list cannot disagree.
    - `driver_name` is the driver who attempted the door. The failed branch keeps
      `delivery_person_id`, and F2 stops a reassign from moving it. It is never the
      history row's `changed_by`: that is the admin when the Delivery page marked the
      failure.
    - `failed_at` is the delivery's latest FAILED history row, which the caller loads
      for its whole page (`OrderScheduleService.failed_at_by_delivery`). A row with
      none falls back to its last update. It is published in UTC with its offset:
      SQLite drops the zone on read and Postgres keeps it, and the bot parses one format.
    - `reschedule_min_date`/`reschedule_max_date` are `reschedule_date_bounds`, the
      bounds the admin Reschedule modal is given and `reschedule` enforces. The bot
      draws its date buttons from these, never from its own clock.

    A delivery always has its order (`deliveries.order_id` is NOT NULL), and both
    callers reach it through the re-dispatch rule.
    """
    order = delivery.order
    failed_at = failed_at or delivery.updated_at
    min_date, max_date = OrderScheduleService.reschedule_date_bounds(order)
    return {
        **StaffService.failed_delivery_card(delivery),
        "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
        "total_amount": float(order.total_amount) if order.total_amount else 0,
        "failed_delivery_reason": delivery.failed_delivery_reason,
        "delivery_attempts": delivery.delivery_attempts or 0,
        "failed_at": ensure_utc(failed_at).isoformat() if failed_at else None,
        "reschedule_min_date": min_date.isoformat(),
        "reschedule_max_date": max_date.isoformat(),
    }


@staff_bp.route("/delivery/failed", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_failed_deliveries():
    """Operator: deliveries awaiting a new date, newest first, one capped page (F9).

    `total` is the whole set (`count_failed_deliveries`), never the length of the
    page, so the bot says "showing 15 of N" instead of silently dropping rows.
    """
    deliveries = StaffService.get_failed_deliveries()
    failed_at = OrderScheduleService.failed_at_by_delivery([delivery.id for delivery in deliveries])
    return success_response(
        {
            "items": [_failed_delivery_row(delivery, failed_at.get(delivery.id)) for delivery in deliveries],
            "total": StaffService.count_failed_deliveries(),
        }
    )


@staff_bp.route("/delivery/failed/<int:delivery_id>", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_failed_delivery(delivery_id):
    """Operator: one delivery awaiting a new date, with the days it may move to (F12).

    The bot asks this on every tap that draws dates, so a date button always comes
    from bounds published for this delivery at that moment, never from the bot's
    clock or an old card. There is no cap, because an alert can name a delivery below
    the list's page. It refuses with the re-dispatch's own code once the delivery no
    longer awaits a new date.
    """
    delivery = StaffService.get_failed_delivery(delivery_id)
    failed_at = OrderScheduleService.failed_at_by_delivery([delivery.id]).get(delivery.id)
    return success_response({"delivery": _failed_delivery_row(delivery, failed_at)})


@staff_bp.route("/delivery/redispatch/<int:delivery_id>", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def redispatch_failed_delivery(delivery_id):
    """Operator: re-date a FAILED delivery to the day tapped (F12, R18).

    Body: `{"delivery_date"?: "YYYY-MM-DD", "reason"?: str}`. Without a date it goes
    to local today, so a bot from before the date step keeps working. A non-string
    `reason` or a date that does not parse is refused here (the former uncoded, like
    the admin reschedule route). Whether a date is allowed is `reschedule`'s rule
    (F10), and it answers with its own codes.
    """
    from business_app.utils.api_responses import validation_error_response

    actor_id = int(get_jwt_identity())
    payload = request.get_json(silent=True) or {}
    raw_reason = payload.get("reason")
    if raw_reason is not None and not isinstance(raw_reason, str):
        return validation_error_response("reason must be a string")
    reason = (raw_reason or "").strip() or None
    try:
        delivery_date = parse_schedule(payload.get("delivery_date"), None, None)[0]
    except ValueError as exc:
        raise ValidationError(str(exc), error_code="STAFF_REDISPATCH_DATE_INVALID") from exc
    delivery, result = StaffService.redispatch_failed_delivery(
        delivery_id, actor_id, reason=reason, delivery_date=delivery_date
    )
    # Set only while it is held (`rescheduled`) until its day's first shift, so the
    # bot can say when drivers will see it (R25).
    release_at = StaffService.redispatch_release_at(delivery)
    return success_response(
        {
            "delivery_id": delivery.id,
            "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
            "message": "Delivery rescheduled",
            "delivery_date": result.order.delivery_date.isoformat(),
            "release_at": release_at.isoformat() if release_at else None,
            # Decided under the locks, before the write (`RescheduleResult`). The bot's
            # customer line reads these two and works nothing out itself.
            "notifies_customer": result.notify_customer,
            "customer_channel": result.customer_channel,
        }
    )


@staff_bp.route("/delivery/optimize-route", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def manual_optimize_route():
    """Manually re-run route optimization (driver tapped 'Optimize routes').

    Runs synchronously (small N, fits in <2s) and returns the freshly sorted
    active-deliveries payload so the bot can edit its message in place.

    Refuses with 412 + LOCATION_REQUIRED when the driver's stored position is
    missing OR stale — without a start point that reflects where the driver
    actually is, any sequence we produce is a guess. Staleness uses the single
    location-freshness rule (RouteOptimizationService.location_status); do not
    introduce a second threshold here. The bot is expected to surface the
    share-location prompt rather than silently proceeding.
    """
    from flask import jsonify
    from business_app.services.route_optimization_service import RouteOptimizationService

    current_user_id = int(get_jwt_identity())
    service = RouteOptimizationService()

    if service.location_status(current_user_id) in ("missing", "stale"):
        return (
            jsonify(
                {
                    "success": False,
                    "error": "LOCATION_REQUIRED",
                    "error_code": "LOCATION_REQUIRED",
                    "message": "Driver location is required for route optimization",
                }
            ),
            412,
        )

    service.optimize_for_driver(current_user_id, trigger="manual")

    # Reuse /delivery/active's response shape for a consistent UX, plus one
    # flag: when dispatch has locked the route the optimiser deliberately did
    # nothing, and the bot must say so rather than render an unchanged list
    # that looks like a failed tap.
    response, status_code = get_active_deliveries()
    payload = response.get_json()
    payload.setdefault("data", {})["route_locked"] = service.route_locked(current_user_id)
    return jsonify(payload), status_code


@staff_bp.route("/delivery/history", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_delivery_history():
    """Get my delivery history"""
    current_user_id = get_jwt_identity()
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 20, type=int)

    result = StaffService.get_delivery_history(current_user_id, page, per_page)

    items = []
    for delivery in result["items"]:
        order = delivery.order
        address = order.delivery_address if order else None
        cod_projection = StaffService.get_cod_collection_projection(order)
        items.append(
            {
                "delivery_id": delivery.id,
                "order_number": order.order_number if order else None,
                "status": delivery.status.value if hasattr(delivery.status, "value") else delivery.status,
                "customer_name": (
                    f"{order.user.first_name} {order.user.last_name or ''}".strip() if order and order.user else ""
                ),
                "total_amount": float(order.total_amount) if order and order.total_amount else 0,
                "district": address.district if address else "",
                "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
                "updated_at": delivery.updated_at.isoformat() if delivery.updated_at else None,
                "cash_collected": float(delivery.cash_collected) if delivery.cash_collected else None,
                "payment_status": (
                    order.payment.status.value
                    if order and getattr(order, "payment", None) and hasattr(order.payment.status, "value")
                    else None
                ),
                "amount_collected": (
                    float(order.payment.amount_collected or 0) if order and getattr(order, "payment", None) else 0
                ),
                "outstanding_amount": (
                    float(order.payment.outstanding_amount or 0) if order and getattr(order, "payment", None) else 0
                ),
                "cod_reserved_prepayment_amount": cod_projection["cod_reserved_prepayment_amount"],
                "expected_cash_to_collect": cod_projection["expected_cash_to_collect"],
                "cash_settlement_amount": cod_projection["cash_settlement_amount"],
                "amount_paid": cod_projection["amount_paid"],
            }
        )

    return success_response(
        {
            "items": items,
            "pagination": result["pagination"],
        }
    )


@staff_bp.route("/delivery/stats", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_delivery_stats():
    """Get my delivery performance stats"""
    current_user_id = get_jwt_identity()
    period = request.args.get("period", "month")

    stats = StaffService.get_delivery_stats(current_user_id, period)
    return success_response(stats)


@staff_bp.route("/cash-collections", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def record_cash_collection():
    """Record a standalone COD cash collection."""
    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    customer_id = data.get("customer_id")
    amount = data.get("amount")
    if customer_id is None:
        raise ValidationError("customer_id is required", error_code="STAFF_CUSTOMER_ID_REQUIRED")
    if amount is None:
        raise ValidationError("amount is required", error_code="STAFF_COLLECTION_AMOUNT_REQUIRED")

    from business_app.services.cash_collection_service import CashCollectionService
    from business_app.services.driver_reconciliation_service import DriverReconciliationService

    source = data.get("source")
    if not source:
        source = "next_delivery" if data.get("delivery_id") else "standalone_meeting"

    event = CashCollectionService().post_collection(
        customer_id=customer_id,
        amount=amount,
        source=source,
        collector_user_id=current_user_id,
        recorded_by_user_id=current_user_id,
        order_id=data.get("order_id"),
        delivery_id=data.get("delivery_id"),
        # Seeds PLACE scope for order-less standalone collections (spec 8):
        # without it a driver collecting at a grouped address can never settle
        # a coworker's debt. Order/delivery context still overrides it.
        #
        # GATED, exactly as api/admin.py:12199 is. The gate is the rollback
        # switch for the whole place feature (plan C0): with it off, PLACE scope
        # must be unreachable, and forwarding a client-supplied address made it
        # reachable from a direct API call or any future client — a scope input
        # no gate and no published ceiling authorises. The staff bot posts the
        # scope the statement publishes (`collect_scope_address_id`, from
        # `resolve_collect_scope`), which is None when the gate is off, so this
        # closes the non-bot paths rather than changing bot behaviour.
        delivery_address_id=(
            data.get("delivery_address_id") if current_app.config.get("PLACE_COD_COLLECTION_ENABLED") else None
        ),
        notes=data.get("notes"),
        proof_data=data.get("proof_data") or {},
        occurred_at=data.get("occurred_at"),
        manual_allocations=data.get("manual_allocations"),
        allocation_mode=data.get("allocation_mode", "auto"),
        idempotency_key=data.get("idempotency_key"),
    )

    session_payload = None
    if event.driver_cash_session_id:
        session_payload = DriverReconciliationService().get_session_detail(event.driver_cash_session_id)

    return success_response(
        {
            "cash_collection_event": event.to_dict(),
            "driver_cash_session": session_payload,
        },
        status_code=201,
    )


@staff_bp.route("/reconciliation/session", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_reconciliation_session():
    """Get the driver's active cash custody reconciliation session."""
    current_user_id = get_jwt_identity()

    from business_app.services.driver_reconciliation_service import DriverReconciliationService

    session = DriverReconciliationService().get_open_session_for_driver(current_user_id)
    payload = DriverReconciliationService().get_session_detail(session.id)
    return success_response(payload)


@staff_bp.route("/reconciliation/session/submit", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def submit_reconciliation_session():
    """Record a hand-in on the driver's active trip, and open the next empty one when it closes the trip.

    Body: `declared_cash` (typed, or the Cash screen's button; omitted, "settle everything"), `notes`, and from the
    button `session_id` and `basis` (the trip and the waiting claims total it was drawn with)."""
    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    from business_app.services.driver_reconciliation_service import DriverReconciliationService

    reconciliation_service = DriverReconciliationService()
    try:
        session = reconciliation_service.submit_session(
            driver_user_id=current_user_id,
            declared_cash=data.get("declared_cash"),
            notes=data.get("notes"),
            submitted_by_user_id=current_user_id,
            session_id=data.get("session_id"),
            basis=data.get("basis"),
        )
    except StateChangedError as e:
        # The button no longer holds: nothing was recorded, and the bot redraws the Cash screen.
        return staff_state_changed_response(e)
    payload = reconciliation_service.get_session_detail(session.id)
    next_session = getattr(session, "_next_active_session", None)
    payload["next_active_session"] = (
        reconciliation_service.get_session_detail(next_session.id) if next_session else None
    )
    return success_response(payload)


@staff_bp.route("/driver/hub", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_driver_hub():
    """What the driver's 💰 hub and trip menu may draw, in one read (`BottleTrackingService.trip_menu`).

    200: `{trip: {role, session, owner_name, actions: {load, close, hand_over, invite, join, leave},
    incoming_pending, close_block_code, close_block_details}, add_expense, stock: {screen, give, incoming_pending,
    outgoing_pending, van_free_to_open}}`. `role` is "owner" (their own open trip),
    "co_driver" (the trip they co-drive) or "none"; `session` is that trip's session payload (with its `lines`), null
    for "none"; `owner_name` is the trip owner's name for a co-driver, else null. `actions`: `load` (no trip: the Load
    screen has no refusal), `close` and `invite` (owner), `hand_over` (owner with anything on board to hand over,
    `transferable_any`), `join` (no trip and another driver's trip is open), `leave` (co-driver). `incoming_pending`
    counts the transfers waiting for their count. `close_block_code` / `close_block_details` are the refusal the
    owner's close would raise now (`BottleTrackingService.crew_stock_block`: BOTTLE_SESSION_CREW_STOCK_UNDER_WAY with
    `{stops: [{order_id, driver_name}]}` while a co-driver has a stop holding an accessory On the way or Arrived),
    null otherwise, so the bot shows it on 🏢 Return before the close picker. `add_expense` is true when they have an
    active cash trip with cash above 0 to claim against (`DriverExpenseClaims.can_add_expense`). `stock` is the
    van-stock buttons (`VanStockService.hub_stock`): `screen` (draw 🚚), `give` (the 🚚 Give, `can_give`),
    `incoming_pending` (van-stock transfers waiting for his count), `outgoing_pending` (his own sent van-stock
    transfers still waiting for the receiver, `/stock/mine`'s `pending_transfers_out`; the My trip 📤 row) and
    `van_free_to_open` (the Load screen's, one rule:
    he may open a trip of his own and some active van has no open trip, `VanStockService.van_free_to_open`).
    Read-only, no lock.
    """
    from business_app.serializers.bottle_serializers import serialize_driver_hub
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.services.van_stock_service import VanStockService

    driver_id = int(get_jwt_identity())
    return success_response(
        serialize_driver_hub(
            BottleTrackingService().trip_menu(driver_id),
            add_expense=DriverExpenseClaims.can_add_expense(driver_id),
            stock=VanStockService.hub_stock(driver_id),
        )
    )


@staff_bp.route("/stock/mine", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_my_van_stock():
    """The driver's 🚚 screen (`VanStockService.mine`), read for the caller. Read-only, no lock.

    200: `{vehicle: {id, name, plate_number}|null, reason, is_accountable, accountable_driver_name, lines: [{product_id,
    name, on_board, promised, free}], last_count, cases_needing_explanation, pending_transfers_in,
    pending_transfers_out, can_give}`.
    `vehicle` is the van he delivers from (`vehicle_for`); with none, `reason` is `no_trip`, `trip_no_vehicle` or
    `trip_reopened` and `lines` is empty. `promised` is the units on the van's drivers' stops already On the way or
    Arrived, `free` = `on_board` - `promised`. `cases_needing_explanation`: the open cases naming him that he has not
    explained yet, `[{case_id, kind, vehicle_names, product_name, quantity, discovered_at, lines?}]` (`case_brief`),
    oldest first; a disputed load's cases are one entry whose `lines` are `[{case_id, product_name, quantity}]`.
    `pending_transfers_in` counts the van-stock transfers waiting for his count, `pending_transfers_out` his own
    sent transfers still waiting for the receiver (the 📥 inbox lists them with Cancel); `can_give` is the 🚚 Give
    (`VanStockService.can_give`: he answers for the van he delivers from and the transfer recipients list is not
    empty). Never an expected figure.
    """
    from business_app.services.van_stock_service import VanStockService

    return success_response(VanStockService.mine(int(get_jwt_identity())))


@staff_bp.route("/stock/counts/<int:count_id>/answer", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def answer_stock_count(count_id: int):
    """The driver's Agree or Disagree to an office count of his van (spec 2026-11-18 §6.15). Body: `{answer:
    "agree"|"disagree"}`.

    200: the count as the admin page shows it (`StockCounts.row`). Disagree supersedes the count's open cases (a short
    one's units go back on the van) and holds the van's loads, transfers and another driver's trip until a recount.
    404 `STOCK_COUNT_NOT_FOUND` for a count he does not answer; 409 `STOCK_ANSWER_STALE` for a second answer.
    """
    from business_app.serializers.van_stock_serializers import StockCountAnswerBody
    from business_app.services.van_stock.counts import StockCounts
    from shared.enums import StockCountAnswer

    try:
        body = StockCountAnswerBody(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        raise ValidationError(
            "Invalid answer", details={"errors": exc.errors(include_url=False, include_context=False)}
        )
    answered = StockCountAnswer.AGREED if body.answer == "agree" else StockCountAnswer.DISAGREED
    count = StockCounts.answer(count_id, int(get_jwt_identity()), answered)
    return success_response(StockCounts.row(count))


@staff_bp.route("/stock/loads/<int:load_id>/answer", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def answer_stock_load(load_id: int):
    """The driver's ✅ To'g'ri / ❌ Noto'g'ri to a load or return on his van (spec 2026-11-18 §6.13). Body: `{answer:
    "correct"|"not_correct"}`.

    200: `{load_id, answer, disputed_case_ids, on_board: [{product_name, quantity}]}`, for the "Qayd qilindi.
    Mashinada: …" reply. Not correct opens a `load_disputed` case per line (each decided on its own, Recorded right
    or Correct to N, never charged) with ONE Slack post and ONE ✍️ request for the load, and the van's loads wait
    until a manager decides them all.
    404 `STOCK_LOAD_NOT_FOUND` for a load that was not sent to him; 409 `STOCK_ANSWER_STALE` for a second answer.
    """
    from business_app.serializers.van_stock_serializers import StockLoadAnswerBody
    from business_app.services.van_stock.loads import StockLoads
    from shared.enums import StockLoadAnswer

    try:
        body = StockLoadAnswerBody(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False)
        raise ValidationError("Invalid answer", details={"errors": errors})
    return success_response(StockLoads.answer(load_id, int(get_jwt_identity()), StockLoadAnswer(body.answer)))


@staff_bp.route("/stock/cases/<int:case_id>/explanation", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def explain_stock_case(case_id: int):
    """The driver's written explanation (✍️) of a stock case that names him (spec 2026-11-18 §6.16). Body: `{text}`.

    200: `{case_id, case_ids, explained_at}`. One explanation answers every case explained together with this one
    (`VanStockService.explained_together`: a disputed load's open cases), written onto each that names him and is
    still unexplained by him; `case_ids` lists them. Stored with its time, once: 409 `STOCK_ANSWER_STALE` when nothing
    is left to write (a second explanation, or cases already decided); 404 `STOCK_CASE_NOT_FOUND` for a case that
    does not name him.
    """
    from business_app.serializers.van_stock_serializers import StockCaseExplanationBody
    from business_app.services.van_stock.cases import StockCases

    try:
        body = StockCaseExplanationBody(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False)
        raise ValidationError("Invalid explanation", details={"errors": errors})
    return success_response(StockCases.explain(case_id, int(get_jwt_identity()), body.text))


@staff_bp.route("/stock/transfers/recipients", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_stock_transfer_recipients():
    """Who the 🚚 Give can send to (spec 2026-11-18 §6.17): `{recipients: [{driver_id, name, vehicle_name}], hint}`,
    the drivers on every other active van; `hint` is `join_trip` when there is nobody (one van: the other driver joins
    the trip on it). Read-only, no lock."""
    from business_app.services.van_stock_service import VanStockService

    return success_response(VanStockService.transfer_recipients(int(get_jwt_identity())))


@staff_bp.route("/stock/transfers", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def send_stock_transfer():
    """The 🚚 Give's Send (spec 2026-11-18 §6.17). Body: `{receiver_id, lines: [{product_id, quantity}]}`.

    201: `{id, receiver_name, lines: [{product_id, name, quantity}], sent_at}`; the units are in transit and the
    receiver is told (`transfer_incoming`, names only). 400 for a line that is no van-stock product; 409
    `STOCK_TRANSFER_BLOCKED` with `details.block_code` (`not_accountable`, `receiver_no_vehicle`, `same_vehicle`,
    `open_case`, `recount_pending`, `promised_to_stops`).
    """
    from business_app.serializers.van_stock_serializers import StockTransferCreate
    from business_app.services.van_stock.transfers import StockTransfers

    try:
        body = StockTransferCreate(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False)
        raise ValidationError("Invalid transfer", details={"errors": errors})
    lines = [line.model_dump() for line in body.lines]
    return success_response(StockTransfers.send(int(get_jwt_identity()), body.receiver_id, lines), status_code=201)


@staff_bp.route("/stock/transfers/pending", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_pending_stock_transfers():
    """The van-stock transfers waiting (spec 2026-11-18 §6.17): `{incoming: [{id, sender_name, products: [{product_id,
    name}], sent_at}], outgoing: [{id, receiver_name, lines: [{product_id, name, quantity}], sent_at}]}`. The incoming
    rows never carry the sent numbers: the receiver counts blind. Read-only, no lock."""
    from business_app.services.van_stock.transfers import StockTransfers

    return success_response(StockTransfers.pending(int(get_jwt_identity())))


@staff_bp.route("/stock/transfers/<int:transfer_id>/answer", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def answer_stock_transfer(transfer_id: int):
    """The receiver's blind count, `{lines: [{product_id, counted}]}` (one per product he was told of), or ❌ Olmadim,
    `{reject: true}` (spec 2026-11-18 §6.17).

    200: `{transfer_id, status, cancelled_by_office, sender_name, receiver_name, from_vehicle_name, to_vehicle_name,
    lines: [{product_id, name, sent, counted}]}`. The units land on the van he is on now; a difference opens a transfer
    case; a reject returns them to the sending van and alerts Slack. 404 `STOCK_TRANSFER_NOT_FOUND`
    for a transfer not sent to him; 409 `STOCK_ANSWER_STALE` once it is answered or cancelled; 409
    `STOCK_TRANSFER_BLOCKED` `receiver_no_vehicle` (or `same_vehicle`) for a count from a driver on no other van (he
    can still reject).
    """
    from business_app.serializers.van_stock_serializers import StockTransferAnswerBody
    from business_app.services.van_stock.transfers import StockTransfers

    try:
        body = StockTransferAnswerBody(**(request.get_json(silent=True) or {}))
    except PydanticValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False)
        raise ValidationError("Invalid answer", details={"errors": errors})
    counted = [line.model_dump() for line in body.lines or []]
    return success_response(
        StockTransfers.answer(transfer_id, int(get_jwt_identity()), counted=counted, reject=body.reject)
    )


@staff_bp.route("/stock/transfers/<int:transfer_id>/cancel", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def cancel_stock_transfer(transfer_id: int):
    """The sender takes back a van-stock transfer still waiting (spec 2026-11-18 §6.17): the units return to his van.
    200: the outcome, as the answer's. 404 `STOCK_TRANSFER_NOT_FOUND` for a transfer he did not send; 409
    `STOCK_ANSWER_STALE` once it is answered or cancelled."""
    from business_app.services.van_stock.transfers import StockTransfers

    return success_response(StockTransfers.cancel(transfer_id, int(get_jwt_identity())))


@staff_bp.route("/expenses/options", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_driver_expense_options():
    """What the claim flow reads before it starts: the driver's active trip and its "Hand in now" (max_amount)."""
    return success_response(DriverExpenseClaims.options(int(get_jwt_identity())))


@staff_bp.route("/expenses", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def submit_driver_expense():
    """Record a cash expense claim on the driver's active trip: 201, or 200 when its key replays a recorded claim."""
    result = DriverExpenseClaims.submit(int(get_jwt_identity()), request.get_json(silent=True) or {})
    return success_response(DriverExpenseClaims.answer(result), status_code=200 if result.replayed else 201)


@staff_bp.route("/expenses", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_driver_expenses():
    """My expenses: the driver's waiting claims, his last decided ones and the active trip's figures."""
    return success_response(DriverExpenseClaims.list_for_driver(int(get_jwt_identity())))


@staff_bp.route("/expenses/<int:expense_id>/withdraw", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def withdraw_driver_expense(expense_id):
    """The driver takes back a claim that is still waiting."""
    result = DriverExpenseClaims.withdraw(int(get_jwt_identity()), expense_id)
    return success_response(DriverExpenseClaims.answer(result))


@staff_bp.route("/customers/<int:customer_id>/cod-statement", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def get_staff_customer_cod_statement(customer_id):
    """Get COD receivable statement for a customer in staff workflows.

    Served through StaffService, not the engine directly, because the driver's
    collect ceiling must be the SAME figure their debtor row advertises (owner
    ruling A6/R-B) and that union is composed outside the frozen engine. Gate
    off, this is ``get_customer_cod_statement`` plus two fields: ``collectible_now`` (what Collect may offer
    now, 0 for a PENDING-only debt) and ``collect_scope_address_id`` (the address that collection posts, or null).
    """
    statement = StaffService().get_customer_cod_statement_with_collect_scope(customer_id)
    return success_response(statement)


@staff_bp.route("/place-groups/<int:group_id>/cod-statement", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def get_staff_place_cod_statement(group_id):
    """Unified COD statement for a place group (any member's open debts)."""
    from business_app.services.cash_collection_service import CashCollectionService

    statement = CashCollectionService().get_place_cod_statement(group_id)
    return success_response(statement)


@staff_bp.route("/customers/search", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def search_customers_for_cod_collection():
    """Search customers for COD collection workflows."""
    query = request.args.get("q", "")
    search_type = request.args.get("type", "phone")
    only_with_open_cod = request.args.get("only_with_open_cod", "true").lower() != "false"

    items = StaffService.search_customers_for_cod_collection(
        query,
        search_type,
        only_with_open_cod=only_with_open_cod,
    )
    return success_response({"items": items, "total": len(items)})


@staff_bp.route("/customers/with-open-cod", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def list_customers_with_open_cod():
    """List customers with outstanding COD debt for staff collection flows."""
    page = request.args.get("page", 1, type=int) or 1
    per_page = request.args.get("per_page", 10, type=int) or 10

    # Plan E R3: person rows carry their grouped place's whole debt. The
    # composition lives in StaffService because the allocation engine is frozen
    # (plan C1); with the gate off it delegates verbatim to the engine.
    from business_app.services.staff_service import StaffService

    result = StaffService().paginate_cod_debtors_for_staff(page=page, per_page=per_page)
    return success_response(result)


# --- Operator Operations ---


@staff_bp.route("/operator/users", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def create_client_user():
    """Create a new client user (operator)"""
    current_user_id = get_jwt_identity()
    data = request.get_json()

    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")

    user = StaffService.create_client_user(current_user_id, data)

    return success_response(
        {
            "id": user.id,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "phone": user.phone,
        },
        status_code=201,
    )


@staff_bp.route("/operator/users/search", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def search_clients():
    """Search for client users. Each row says whether an order can be placed for it (`can_place_phone_order`,
    with `phone_order_blocked_reason`: "entity_subtype_unassigned" or null)."""
    query = request.args.get("q", "")
    search_type = request.args.get("type", "phone")

    users = StaffService.search_users(query, search_type)

    items = []
    for user in users:
        block = StaffService.phone_order_block(user)
        items.append(
            {
                "id": user.id,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "phone": user.phone,
                "address_count": len(user.addresses) if hasattr(user, "addresses") and user.addresses else 0,
                "order_count": len(user.orders) if hasattr(user, "orders") and user.orders else 0,
                "can_place_phone_order": block is None,
                "phone_order_blocked_reason": block,
            }
        )

    return success_response({"items": items, "total": len(items)})


@staff_bp.route("/operator/orders", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def create_order_for_client():
    """Create order on behalf of client (phone order)"""
    current_user_id = get_jwt_identity()
    data = request.get_json()

    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")

    client_id = data.get("client_id")
    if not client_id:
        raise ValidationError("client_id is required", error_code="STAFF_CLIENT_ID_REQUIRED")

    try:
        order = StaffService.create_phone_order(current_user_id, client_id, data)
    except StateChangedError as e:
        # The shown total no longer holds: refuse with the quote the screen must read out now.
        return price_changed_response(e, lambda: StaffService.requote_phone_order(client_id, data), envelope="staff")

    return success_response(
        {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status.value if hasattr(order.status, "value") else order.status,
            "total_amount": float(order.total_amount) if order.total_amount else 0,
        },
        status_code=201,
    )


@staff_bp.route("/operator/orders/recent", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_recent_operator_orders():
    """Get recent orders created by this operator"""
    current_user_id = get_jwt_identity()
    orders = StaffService.get_recent_operator_orders(current_user_id, limit=20)

    items = []
    for order in orders:
        items.append(
            {
                "id": order.id,
                "order_number": order.order_number,
                "status": order.status.value if hasattr(order.status, "value") else order.status,
                "total_amount": float(order.total_amount) if order.total_amount else 0,
                "customer_name": f"{order.user.first_name} {order.user.last_name or ''}".strip() if order.user else "",
                "created_at": order.created_at.isoformat() if order.created_at else None,
            }
        )

    return success_response({"items": items, "total": len(items)})


@staff_bp.route("/operator/users/<int:user_id>/addresses", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def add_client_address(user_id):
    """Add address for a client.

    A point within the duplicate radius of one of the client's saved addresses is answered 409
    ADDRESS_POSSIBLE_DUPLICATE (candidates in `details`), unless the body carries `confirm_duplicate: true`."""
    data = request.get_json()
    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")
    confirm_duplicate = take_confirm_flag(data)
    address = StaffService.add_client_address(user_id, data, confirm_duplicate=confirm_duplicate)

    # The one address payload every address endpoint answers (title, display_label, ...): no staff-only rename.
    return success_response(address_payloads(user_id, [address])[0], status_code=201)


@staff_bp.route("/operator/users/<int:user_id>/addresses", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_client_addresses(user_id):
    """Get addresses for a client"""
    addresses = StaffService.get_client_addresses(user_id)

    items = address_payloads(user_id, addresses)
    return success_response({"items": items, "total": len(items)})


@staff_bp.route("/operator/users/<int:user_id>/order-estimate", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_client_order_estimate(user_id):
    """Client-scoped price quote for a phone-order basket. READ-ONLY.

    POST rather than GET because the basket is a structured body, not a query
    string — this endpoint creates NOTHING (no order, no item, no reservation,
    no activity log); it only replays `StaffService.price_phone_order`, the same
    call `create_phone_order` makes.

    It exists because `GET /api/v1/products/` prices for the CALLER
    (`business_app/api/products.py:100-111`), and on the operator's screen the
    caller is the OPERATOR. A corporate-contract client was quoted the generic
    price and charged the contract one (measured 45 000 vs 27 000). Never render
    operator-scoped catalogue money on a screen that quotes a client.
    """
    data = request.get_json(silent=True)
    if not data:
        raise ValidationError("Request body is required", error_code="STAFF_REQUEST_BODY_REQUIRED")

    # The operator's quote on a chosen method is what `create_phone_order` charges: the same
    # method parse, the same pricing call, and the same `phone` source, for which the one tier
    # decision gives no tier discount (spec 2026-10-23).
    payment_method = StaffService.parse_phone_order_method(data.get("payment_method"))
    return success_response(
        StaffService.estimate_phone_order(
            user_id,
            data,
            payment_method=payment_method.value if payment_method is not None else None,
            # The operator's product list: availability published per line (`phone_orderable`), never a refusal.
            price_list=data.get("price_list") is True,
            order_source="phone",
        )
    )


@staff_bp.route("/operator/users/<int:user_id>/payment-methods", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_client_payment_methods(user_id):
    """Get debt-aware payment methods for an operator-created client order."""
    # Optional: when the operator has already picked the destination address,
    # the COD cap's PLACE arm is evaluated too (spec 5.5).
    delivery_address_id = request.args.get("delivery_address_id", type=int)
    # Optional: the basket being built (spec 2026-11-18 §6.4); a malformed one is a 400 BASKET_ITEMS_INVALID.
    items = parse_basket_items_query(request.args.get("items"))
    return success_response(
        StaffService.get_client_payment_methods(user_id, delivery_address_id=delivery_address_id, items=items)
    )


@staff_bp.route("/operator/users/<int:user_id>/corporate-balance", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("operator")
def get_client_corporate_balance(user_id):
    """Get active corporate contract balances for a client user."""
    service = get_corporate_contract_service()
    contract_balances = service.get_active_contract_balances_for_user(user_id)

    if not contract_balances:
        return success_response(
            {
                "user_id": user_id,
                "has_active_contracts": False,
                "contracts": [],
            }
        )

    return success_response(
        {
            "user_id": user_id,
            "has_active_contracts": True,
            "contracts": contract_balances,
        }
    )


# --- Shared Staff Operations ---


@staff_bp.route("/orders/<int:order_id>/preparing", methods=["PUT"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def mark_order_preparing(order_id):
    """Mark order as preparing. A driver (not also an operator) may mark only an order they can still claim
    (STAFF_PREPARING_NOT_CLAIMABLE); the pool's `can_mark_preparing` reads the same refusal (B-17)."""
    current_user_id = get_jwt_identity()
    order = StaffService.mark_order_preparing(
        order_id, current_user_id, needs_claim=StaffService.preparing_needs_claim(g.current_staff_roles)
    )

    return success_response(
        {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status.value if hasattr(order.status, "value") else order.status,
            "message": "Order marked as preparing",
        }
    )


# --- Bottle Tracking ---


@staff_bp.route("/bottles/customer/<int:user_id>/summary", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def get_customer_bottle_summary(user_id):
    """Get customer's bottle summary (balances across addresses)."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    service = BottleTrackingService()
    summary = service.get_customer_summary(user_id)
    return success_response(summary)


@staff_bp.route("/bottles/customer/<int:user_id>/addresses", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def get_customer_bottle_addresses(user_id):
    """Get the customer's DISTINCT places, each with the place's bottle balance.

    Thin adapter over ``BottleTrackingService.get_customer_place_rows`` — the
    place-to-owned-address mapping needs model access, which this module's
    boundary budget forbids (see tests/unit/test_structure_boundary_regressions).
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return success_response(BottleTrackingService.get_customer_place_rows(user_id))


@staff_bp.route("/bottles/collection", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def record_bottle_collection():
    """Record standalone bottle collection by driver."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    customer_id = data.get("customer_id")
    address_id = data.get("address_id")
    quantity = data.get("quantity")
    notes = data.get("notes")
    # The driver's PER-INTENT retry token. Forwarded RAW: it is validated and
    # namespaced in the service (`compose_client_idempotency_key`), which is
    # where this module's boundary budget requires all validation to live.
    idempotency_key = data.get("idempotency_key")

    # NOTE: this is still TRUTHINESS, not presence — deliberately, and unlike
    # the sibling fine route below. A `quantity` of 0 therefore reports
    # "are required" rather than the service's "must be positive", which is the
    # same wrong-reason shape the fine route was fixed for. It is left alone
    # because `test_collection_quantity_zero_negative_and_string_are_handled_at
    # _the_boundary` (test_staff_bot_place_full_e2e.py) asserts the "required"
    # wording for a zero as intended behaviour; changing it needs that pin
    # re-pointed, which is an owner decision.
    if not customer_id or not address_id or not quantity:
        raise ValidationError("customer_id, address_id, and quantity are required")

    service = BottleTrackingService()
    entry = service.record_standalone_collection(
        user_id=customer_id,
        address_id=address_id,
        quantity=quantity,
        actor_user_id=current_user_id,
        notes=notes,
        idempotency_key=idempotency_key,
    )

    # The PLACE's remaining empties — the same number the driver was offered to
    # collect against. Reading the (user, address) pair here is what printed a
    # negative remainder after a driver collected a whole shared place's empties.
    balance = service.get_place_balance_row(address_id)
    return success_response(
        {
            "ledger_entry_id": entry.id,
            "quantity_collected": float(abs(entry.quantity)),
            "remaining_balance": float(balance.balance) if balance else 0,
        }
    )


@staff_bp.route("/bottles/fine", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver", "operator")
def create_bottle_fine_staff():
    """Driver/operator creates a manual fine for missing bottles."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    customer_id = data.get("customer_id")
    address_id = data.get("address_id")
    quantity = data.get("quantity")
    fine_amount = data.get("fine_amount")
    notes = data.get("notes")
    # See the sibling collection route: forwarded RAW, validated in the service.
    idempotency_key = data.get("idempotency_key")

    # PRESENCE, not truthiness. `not all([...])` made a quantity of 0 or a
    # fine_amount of 0 read as MISSING, so the driver was told the four fields
    # "are required" instead of the service's "must be positive" — and a client
    # retrying with a nonzero placeholder issues a REAL money-denominated fine.
    # The admin route's `BottleFineCreateRequest` never had this bug, so the two
    # entry points rejected the same input for different reasons.
    if any(value is None for value in (customer_id, address_id, quantity, fine_amount)):
        raise ValidationError("customer_id, address_id, quantity, and fine_amount are required")

    service = BottleTrackingService()
    fine = service.issue_fine(
        user_id=customer_id,
        address_id=address_id,
        quantity=quantity,
        fine_amount=fine_amount,
        actor_user_id=current_user_id,
        notes=notes,
        idempotency_key=idempotency_key,
    )
    return success_response(fine.to_dict())


@staff_bp.route("/bottles/my-accountability", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_my_bottle_accountability():
    """Get driver's current open session or most recent closed session.

    200: the session payload (or `{}` when the driver has never had a trip), with the trip's `lines` (`empties` on
    the returnable line) beside the old keys (`bottles_loaded`, `units`, `current_inventory`, ...).
    """
    from business_app.serializers.bottle_serializers import serialize_bottle_session
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()

    # Return open session first; fall back to most recent closed one
    open_session = service.get_open_session(current_user_id)
    if open_session:
        return success_response(serialize_bottle_session(open_session))

    result = service.get_driver_sessions(current_user_id, page=1, per_page=1)
    items = result.get("items", [])
    return success_response(serialize_bottle_session(items[0]) if items else {})


# --- Session endpoints ---


@staff_bp.route("/bottles/session/open", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def open_bottle_session():
    """Driver opens a new trip session by loading bottles from the warehouse.

    Body, one of two shapes, never both (400 "Send lines, or the old fields, never both", `trip_lines_mixed`):
    - `{lines: [{product_id, quantity}], notes}`: one line per line of `GET /bottles/session/load-screen`'s `lines`,
      each product at most once, an omitted one is 0. The returnable product's line is the trip's 18.9 L bottles: the
      service sorts the lines by today's returnability, read under the trips-table lock a returnability save waits on.
    - The old body `{bottles_loaded, units: [{product_id, quantity}], notes}`: `units` names each product the trip
      counts at most once, an omitted one is 0. `units` without `bottles_loaded` is refused.
    Each number is 0 to MAX_BOTTLES_PER_SESSION. Either shape may add `vehicle_id` (open on that van, one of the load
    screen's `vehicles`) and `handover_lines: [{product_id, counted}]` (the van row's `handover_count_products`).
    201: the session payload, with one `units` line per counted product, the trip's `lines` (`empties` on the
    returnable line) beside the old keys, and `vehicle` (`{id, name, plate_number}` or null).
    400: BOTTLE_SESSION_EMPTY_LOAD (every number 0 without a van), TRIP_UNIT_NOT_COUNTED (`details.product_id`),
    TRIP_LINE_DUPLICATE (`details.product_ids`: two returnable products in one `lines`), no load at all, or a number
    out of bounds. 409: BOTTLE_SESSION_ALREADY_OPEN or BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE, `details` =
    `{session_id, owner_user_id, owner_name}` of the trip they are already on; BOTTLE_SESSION_VEHICLE_BLOCKED,
    `details.block_code` = vehicle_busy, vehicle_inactive, stop_under_way, transfer_pending, recount_pending or
    handover_count_changed (`VanStockService.open_block`).
    """
    from business_app.serializers.bottle_serializers import (
        DriverBottleSessionOpenRequest,
        serialize_bottle_session,
        unit_counts,
    )
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    try:
        payload = DriverBottleSessionOpenRequest(**data)
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    if payload._shape == "lines":
        load = {"bottles_loaded": None, "loaded_lines": unit_counts(payload.lines)}
    else:
        load = {"bottles_loaded": payload.bottles_loaded, "units": unit_counts(payload.units)}
    handover_lines = None if payload.handover_lines is None else [line.model_dump() for line in payload.handover_lines]
    session = BottleTrackingService().open_bottle_session(
        current_user_id,
        **load,
        actor_user_id=current_user_id,
        notes=payload.notes,
        vehicle_id=payload.vehicle_id,
        handover_lines=handover_lines,
    )
    return success_response(serialize_bottle_session(session), status_code=201)


@staff_bp.route("/bottles/session/current", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_current_bottle_session():
    """Get driver's current open session, or null if none. The session payload carries the trip's `lines`
    (`empties` on the returnable line) beside the old keys."""
    from business_app.serializers.bottle_serializers import serialize_bottle_session
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    session = service.get_open_session(current_user_id)
    return success_response(serialize_bottle_session(session) if session else None)


@staff_bp.route("/bottles/session/load-screen", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_bottle_load_screen():
    """The driver's Load screen, in one read: what they type a load for, and whether they may open a trip.

    200: `{lines: [{product_id, product_name, returnable}], products: [{product_id, product_name}],
    refusal: null | {error_code, owner_name, session_id, bottles_on_board, units, lines},
    open_session: <session payload, with its `lines`> | null, vehicles: [{id, name, plate_number, open_trip_id,
    open_trip_driver_name, accountable_driver_name, handover_count_products: [{product_id, name}], block_code,
    empty_load_ok}], preselected_vehicle_id, van_free_to_open, van_line: {kind, vehicle_id, owner_name, session_id} |
    null}` (`VanStockService.open_preview`; no vans when refused). `accountable_driver_name` is who answers for the
    van now (the handover count's "last accountable"), or null. `van_free_to_open` is
    `VanStockService.van_free_to_open`, the hub's `stock.van_free_to_open` too. `lines` are the
    lines the open's `lines` answer: the returnable line
    first (left out when no product is returnable), then each product the trip counts; `products` (the counted
    products) is kept for the old bot. `refusal.error_code` is BOTTLE_SESSION_ALREADY_OPEN (their own trip, also given
    as `open_session`) or BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE (the trip they co-drive); `refusal.lines` and
    `refusal.units` are that trip's lines in the session payload's shape.
    """
    from business_app.serializers.bottle_serializers import serialize_load_screen
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return success_response(serialize_load_screen(BottleTrackingService().load_screen(get_jwt_identity())))


@staff_bp.route("/bottles/session/close", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def close_bottle_session():
    """Driver closes the active session by returning bottles to the warehouse.

    Body, one of two shapes (never both: 400 `trip_lines_mixed`; neither: 400 `trip_lines_missing`). Both write the
    same columns: the returnable product counts full bottles and empties together, one number.
      - `{lines: [{product_id, quantity}], notes}`: one line per line of the session payload's `lines` whose
        `asked_at_close` is true (something came in on it: loaded or received; for the returnable line also empties
        collected or received). The returnable line's quantity is the one combined count of full bottles and empties,
        written to `bottles_returned_to_warehouse`. A line shown but not asked is written 0 returned: it may be left
        out or sent as 0. A line for something the trip does not have may be sent as 0. Each line is sorted by the
        trip's own lines, not by today's product settings: a product with a one-way line on the trip is that line
        (even if it is returnable now); any other returnable product is the returnable line.
      - `{bottles_returned_to_warehouse, units_returned: [{product_id, quantity}], notes}` (the running staff bot's):
        the one combined count of full bottles and empties plus each `units` line's return. Not checked against
        `asked_at_close`.
    Each number is 0 to BOTTLE_RETURN_COLUMN_CEILING; each product once.
    200: the closed session payload, with every discrepancy and `has_discrepancy`: the trip's `lines` (each with
    `returned` and `discrepancy`; the returnable line's are the combined `bottles_returned_to_warehouse` and
    `discrepancy`, and its `empties`) beside the old keys.
    400: BOTTLE_SESSION_RETURN_INCOMPLETE (`details.missing_product_ids`: the asked lines left out, the returnable
    line's id first), TRIP_LINE_NOT_ASKED (`details.product_id`: a number above 0 for a line not asked),
    TRIP_UNIT_NOT_COUNTED (`details.product_id`: no line on the trip), TRIP_LINE_DUPLICATE (two lines in `lines`
    naming the trip's returnable line), or a number out of bounds. 404: BOTTLE_SESSION_NOT_FOUND.
    409: BOTTLE_SESSION_CREW_STOCK_UNDER_WAY (`details.stops: [{order_id, driver_name}]`): a co-driver has a stop
    holding an accessory On the way or Arrived (the hub's `trip.close_block_code`).
    """
    from business_app.serializers.bottle_serializers import (
        DriverBottleSessionCloseRequest,
        serialize_bottle_session,
        unit_counts,
    )
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    try:
        payload = DriverBottleSessionCloseRequest(**data)
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    if payload._shape == "lines":
        returns = {"returned_lines": unit_counts(payload.lines or [])}
    else:
        returns = {
            "bottles_returned_to_warehouse": payload.bottles_returned_to_warehouse,
            "units_returned": unit_counts(payload.units_returned),
        }
    session = BottleTrackingService().close_bottle_session(
        current_user_id, **returns, actor_user_id=current_user_id, notes=payload.notes
    )
    return success_response(serialize_bottle_session(session))


@staff_bp.route("/bottles/sessions", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_my_bottle_sessions():
    """Get paginated session history for the calling driver. Each item is the session payload, with the trip's
    `lines` (`empties` on the returnable line) beside the old keys."""
    from business_app.serializers.bottle_serializers import serialize_bottle_session
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    result = service.get_driver_sessions(
        current_user_id,
        page=request.args.get("page", 1, type=int),
        per_page=request.args.get("per_page", 20, type=int),
        status=request.args.get("status"),
    )
    head = BottleTrackingService.returnable_line_head()  # once per request, not once per row
    return success_response(
        {
            "items": [serialize_bottle_session(s, head=head) for s in result["items"]],
            "total": result["total"],
            "page": result["page"],
            "per_page": result["per_page"],
            "pages": result["pages"],
        }
    )


# --- Co-driver session membership endpoints ---


@staff_bp.route("/bottles/sessions/joinable", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_joinable_bottle_sessions():
    """Return all open bottle sessions the calling driver can join as a co-driver, each with the owner's trip
    `lines` (`empties` on the returnable line) beside the old keys."""
    from business_app.serializers.bottle_serializers import serialize_joinable_session
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    sessions = service.get_joinable_sessions(excluding_driver_id=current_user_id)
    head = BottleTrackingService.returnable_line_head()  # once per request, not once per row
    return success_response([serialize_joinable_session(s, head=head) for s in sessions])


@staff_bp.route("/bottles/session/join-request", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def request_to_join_bottle_session():
    """A driver with no session asks a colleague to let them join theirs.

    Body: `{session_id}`. 200: the joinable session (`serialize_joinable_session`), with the owner's trip `lines`
    (`empties` on the returnable line) beside the old keys.
    """
    from business_app.serializers.bottle_serializers import JoinSessionRequest, serialize_joinable_session
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    try:
        payload = JoinSessionRequest(**(request.get_json() or {}))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    session = BottleTrackingService().request_to_join_session(get_jwt_identity(), payload.session_id)
    return success_response(serialize_joinable_session(session))


@staff_bp.route("/bottles/session/join-request/approve", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def approve_bottle_session_join_request():
    """The session owner approves a colleague's join request."""
    from business_app.serializers.bottle_serializers import (
        JoinRequestDecisionRequest,
        serialize_session_membership,
    )
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    try:
        payload = JoinRequestDecisionRequest(**(request.get_json() or {}))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    membership = BottleTrackingService().approve_join_request(
        get_jwt_identity(),
        payload.session_id,
        payload.requester_id,
    )
    return success_response(serialize_session_membership(membership))


@staff_bp.route("/bottles/session/join-request/decline", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def decline_bottle_session_join_request():
    """The session owner declines a colleague's join request."""
    from business_app.serializers.bottle_serializers import JoinRequestDecisionRequest
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    try:
        payload = JoinRequestDecisionRequest(**(request.get_json() or {}))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    requester = BottleTrackingService().decline_join_request(
        get_jwt_identity(),
        payload.session_id,
        payload.requester_id,
    )
    return success_response(
        {
            "requester_id": requester.id,
            "requester_name": requester.full_name,
        }
    )


@staff_bp.route("/bottles/session/leave", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def leave_bottle_session():
    """Driver leaves their current co-driver session membership."""
    from business_app.serializers.bottle_serializers import serialize_session_membership
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    membership = service.leave_session(current_user_id)
    return success_response(serialize_session_membership(membership))


@staff_bp.route("/bottles/session/membership", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_current_session_membership():
    """Return current co-driver membership info, or 404 if not a member of any session. It carries the owner's trip
    `lines` (`empties` on the returnable line) beside the old keys."""
    from business_app.serializers.bottle_serializers import serialize_membership_session_info
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.utils.exceptions import NotFoundError

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    membership = service.get_active_membership(current_user_id)
    if not membership:
        raise NotFoundError(
            "No active co-driver session membership",
            error_code="BOTTLE_SESSION_MEMBERSHIP_NOT_FOUND",
        )
    session = service.get_open_session(membership.session_owner_id)
    if not session:
        # Not BOTTLE_SESSION_NOT_OPEN: that one refuses a JOIN on a session that
        # just closed ("pick another"); this is the member's own session gone.
        raise NotFoundError(
            "The session you joined is no longer open",
            error_code="BOTTLE_SESSION_MEMBERSHIP_CLOSED",
        )
    return success_response(serialize_membership_session_info(membership, session))


@staff_bp.route("/bottles/session/invite", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def invite_driver_to_session():
    """Session owner invites another driver to join their open session.

    The owner must have an open session. The invited driver must not already
    have their own open session or an active membership in another session.
    """
    from business_app.serializers.bottle_serializers import serialize_session_membership
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from business_app.utils.exceptions import ValidationError

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}
    member_driver_id = data.get("member_driver_id")
    if not member_driver_id:
        raise ValidationError("member_driver_id is required", error_code="INVITE_MEMBER_REQUIRED")

    membership = BottleTrackingService().invite_driver_to_session(current_user_id, member_driver_id)
    return success_response(serialize_session_membership(membership), status_code=201)


@staff_bp.route("/bottles/sessions/available-drivers", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_drivers_available_to_invite():
    """Return delivery drivers who can be invited to the caller's session.

    A driver is eligible if they have no own open session and no active membership.
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    return success_response(service.list_eligible_co_drivers(current_user_id))


@staff_bp.route("/bottles/transfers/recipients", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def list_bottle_transfer_recipients():
    """Every active driver the caller may transfer bottles to, with a session-state hint."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return success_response(BottleTrackingService().list_transfer_recipients(get_jwt_identity()))


# --- Transfer endpoints ---


@staff_bp.route("/bottles/transfers/pending", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_pending_bottle_transfers():
    """Get transfers pending confirmation by the calling driver (receiver inbox).

    200: a list of transfers (`serialize_bottle_transfer`), each with `units` and `lines` (full, empty, then each
    unit; each with `returnable` and `asked`, the full line named by the returnable product).
    """
    from business_app.serializers.bottle_serializers import serialize_bottle_transfer
    from business_app.services.bottle_tracking_service import BottleTrackingService

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    transfers = service.get_pending_transfers_for_driver(current_user_id)
    head = service.returnable_line_head()
    return success_response([serialize_bottle_transfer(t, head=head) for t in transfers])


@staff_bp.route("/bottles/transfers", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def initiate_bottle_transfer():
    """Driver hands full bottles, empties and one-way units to another driver mid-route (or sends all).

    Body, one of two shapes, never both (400 "Send lines, or the old fields, never both", `trip_lines_mixed`):
    - `{receiver_driver_id, lines: [{product_id, quantity}], empty_quantity, notes}`: one line per water line of the
      sender's trip (the session payload's `lines`), each product at most once, an omitted one sends none. Each line
      is sorted by the sender's trip's own lines, not by today's product settings: a product with a one-way line on the
      trip is that line (even if it is returnable now); any other returnable product's line is the full bottles.
    - The old body `{receiver_driver_id, full_quantity, empty_quantity, units: [{product_id, quantity}], notes}`:
      `units` names each one-way line of the sender's trip at most once, a line left out sends none.
    Or `{receiver_driver_id, send_all: true}` with no amounts. Each number is 0 to BOTTLE_RETURN_COLUMN_CEILING.
    201: the transfer (`serialize_bottle_transfer`), with `units` (one per line on the sender's trip, declared 0 when
    not sent) and `lines` (full, empty, then each unit; each with `returnable` and `asked`, the full line named by the
    returnable product). 400: BOTTLE_TRANSFER_NOTHING_TO_SEND (every line 0), TRIP_LINE_DUPLICATE
    (`details.product_ids`: two lines in one `lines` naming the trip's full bottles),
    BOTTLE_TRANSFER_EXCEEDS_INVENTORY (`details.kind` = `full`, `empty` or `product` with `product_id` and
    `product_name`; `requested`, `available`), TRIP_UNIT_NOT_COUNTED (`details.product_id`),
    BOTTLE_TRANSFER_RECEIVER_INVALID, or a body out of bounds. 404: BOTTLE_SESSION_NOT_FOUND (no open trip).
    """
    from business_app.serializers.bottle_serializers import (
        DriverBottleTransferCreateRequest,
        serialize_bottle_transfer,
        unit_counts,
    )
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    try:
        payload = DriverBottleTransferCreateRequest(**data)
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    if payload._shape == "lines":
        amounts = {"sent_lines": unit_counts(payload.lines)}
    else:
        amounts = {"full_quantity": payload.full_quantity, "units": unit_counts(payload.units)}
    transfer = BottleTrackingService().initiate_bottle_transfer(
        sender_driver_id=current_user_id,
        receiver_driver_id=payload.receiver_driver_id,
        empty_quantity=payload.empty_quantity,
        **amounts,
        send_all=payload.send_all,
        notes=payload.notes,
    )
    return success_response(serialize_bottle_transfer(transfer), status_code=201)


@staff_bp.route("/bottles/transfers/<int:transfer_id>/confirm", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def confirm_bottle_transfer(transfer_id: int):
    """Receiver confirms (or disputes) a pending bottle transfer.

    Body: `{confirm_as_declared: true}` (every line as declared), or other numbers in one of two shapes, never both
    (400 "Send lines, or the old fields, never both", `trip_lines_mixed`):
    - `{lines: [{product_id, quantity}], confirmed_empty}`: one count per `asked` line of the transfer's `lines` (the
      returnable product's line is the full bottles); `confirmed_empty` when the empties line is asked. A line that is
      not asked may be left out (0). `lines: []` is a count too; `lines` beside `confirm_as_declared` is refused.
      Each line is sorted by the transfer's own lines, not by today's product settings: a product with a one-way line
      on the transfer is that line; any other returnable product is the full line.
    - The old body `{confirmed_full, confirmed_empty, units: [{product_id, quantity}]}` with one count for every
      one-way unit line the transfer carries (its `lines` of kind `product`), asked or not.
    Each number is 0 to BOTTLE_RETURN_COLUMN_CEILING. Every line matching confirms; any line differing disputes.
    The receiver's trip (their own, the one they co-drive, or one this count opens) gains a line only for a product
    counted above 0.
    200: `data` is the counted transfer (`serialize_bottle_transfer`) plus `admins_alerted` (bool): True only when the
    count was disputed and the admins' Slack alerts channel took the dispute alert; False for a confirmed count, and
    for a dispute Slack did not take (no webhook configured, or the post failed). The receiver's reply says an admin
    was notified only when it is True (spec 2026-11-09 §4.4). Once the count has committed this answers 200 with it,
    whatever the steps after the commit (auto-close, messages, alert, pool re-offer) did.
    400: BOTTLE_TRANSFER_COUNT_INCOMPLETE (`details.missing_product_ids`, `details.extra_product_ids`: a line left out,
    or one the transfer does not carry, which `lines` may send as 0; with `lines` also `details.missing_empties`: the
    asked empties left out, and the full line is named by the returnable line's id), TRANSFER_LINE_NOT_ASKED
    (`lines` only: `details.kind` = `full`, `empty` or `product`, `details.product_id`: a line that was not asked
    counted above 0), TRIP_LINE_DUPLICATE (`details.product_ids`: two lines in one `lines` naming the transfer's full
    line), or a body with no count, both counts or one out of bounds. 404: BOTTLE_TRANSFER_NOT_FOUND. 409:
    BOTTLE_TRANSFER_NOT_RECEIVER, BOTTLE_TRANSFER_NOT_PENDING.
    """
    from business_app.serializers.bottle_serializers import (
        DriverBottleTransferConfirmRequest,
        serialize_bottle_transfer,
        unit_counts,
    )
    from business_app.services.bottle_tracking_service import BottleTrackingService
    from pydantic import ValidationError as PydanticValidationError
    from business_app.utils.api_responses import validation_error_response

    current_user_id = get_jwt_identity()
    data = request.get_json() or {}

    try:
        payload = DriverBottleTransferConfirmRequest(**data)
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())

    # `lines` goes to the service as sent: it sorts them by the transfer's own lines under the transfer's lock.
    new_shape = payload._shape == "lines"
    service = BottleTrackingService()
    counted = service.confirm_bottle_transfer(
        transfer_id=transfer_id,
        receiver_driver_id=current_user_id,
        confirmed_full=None if new_shape else payload.confirmed_full,
        confirmed_empty=payload.confirmed_empty,
        confirmed_units=None if new_shape else unit_counts(payload.units),
        confirm_as_declared=payload.confirm_as_declared,
        notes=payload.notes,
        confirmed_lines=unit_counts(payload.lines) if new_shape else None,
    )
    return success_response(
        {
            **serialize_bottle_transfer(counted.transfer, head=counted.line_head),
            "admins_alerted": counted.admins_alerted,
        }
    )


@staff_bp.route("/bottles/transfers/<int:transfer_id>/reject", methods=["POST"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def reject_bottle_transfer(transfer_id: int):
    """Receiver rejects a pending bottle transfer: every line goes back to the sender's trip, even a closed one.

    Body: none (no reason is asked). Only the named receiver, only while the transfer is pending. The receiver is
    credited nothing and nothing opens for him; a closed sender's trip gets both discrepancies recomputed.
    200: `data` is the rejected transfer (`serialize_bottle_transfer`: status `rejected`, `rejected_at` set, the
    confirmed keys None) plus `sender_trip_was_closed` (bool): True when the sender's trip had closed before the reject.
    Once the reject has committed this answers 200 with it, whatever the steps after the commit (Slack alert, the
    sender's message, pool re-offer) did.
    404: BOTTLE_TRANSFER_NOT_FOUND. 409: BOTTLE_TRANSFER_NOT_RECEIVER (the sender or another driver),
    BOTTLE_TRANSFER_NOT_PENDING (already confirmed, disputed, resolved or rejected).
    """
    from business_app.serializers.bottle_serializers import serialize_bottle_transfer
    from business_app.services.bottle_tracking_service import BottleTrackingService

    rejected = BottleTrackingService().reject_bottle_transfer(transfer_id, get_jwt_identity())
    return success_response(
        {
            **serialize_bottle_transfer(rejected.transfer, head=rejected.line_head),
            "sender_trip_was_closed": rejected.sender_trip_was_closed,
        }
    )


def _shared_place_body(model):
    """The request body as `model`, or the 400 the driver bot maps to its invalid-input copy."""
    try:
        return model.model_validate(request.get_json(silent=True))
    except PydanticValidationError as exc:
        raise ValidationError("Invalid shared-place request", error_code="SHARED_PLACE_ANSWER_INVALID") from exc


@staff_bp.route("/delivery/<int:delivery_id>/shared-place-question", methods=["GET"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def get_shared_place_question(delivery_id):
    """The one question owed to this driver for this delivery, or `{"ask": false}`."""
    from business_app.services.shared_place.driver_step import SharedPlaceDriverStep

    return success_response(SharedPlaceDriverStep.question_for_delivery(delivery_id, int(get_jwt_identity())))


@staff_bp.route("/shared-place-cases/<int:case_id>/answer", methods=["PUT"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def answer_shared_place_case(case_id):
    """The driver's answer (and optional note) to a shared-place case. Replaying it is a no-op."""
    from business_app.serializers.shared_place_serializers import SharedPlaceAnswerRequest
    from business_app.services.shared_place.driver_step import SharedPlaceDriverStep

    body = _shared_place_body(SharedPlaceAnswerRequest)
    result = SharedPlaceDriverStep.answer(
        case_id,
        int(get_jwt_identity()),
        answer=body.answer,
        candidate_index=body.candidate_index,
        note=body.note,
    )
    return success_response(result)


@staff_bp.route("/shared-place-cases/<int:case_id>/note", methods=["PUT"])
@handle_api_exception
@jwt_required()
@require_staff_roles("delivery_driver")
def note_shared_place_case(case_id):
    """The driver's write-once note on a shared-place case."""
    from business_app.serializers.shared_place_serializers import SharedPlaceNoteRequest
    from business_app.services.shared_place.driver_step import SharedPlaceDriverStep

    body = _shared_place_body(SharedPlaceNoteRequest)
    return success_response(SharedPlaceDriverStep.add_note(case_id, int(get_jwt_identity()), body.note))
