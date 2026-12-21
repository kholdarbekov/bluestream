"""Admin API endpoints for returnable bottle tracking."""

from datetime import date

from flask import Blueprint, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError as PydanticValidationError

from business_app.serializers.bottle_serializers import (
    AdminForceCloseSessionRequest,
    AdminResolveTransferRequest,
    BottleAdjustmentRequest,
    BottleFineCreateRequest,
    BottleFineUpdateRequest,
    BottleInitialBalanceRequest,
    serialize_bottle_balance_list,
    serialize_bottle_ledger_entry,
    serialize_bottle_session,
    serialize_bottle_transfer,
    unit_counts,
)
from business_app.serializers.office_action_serializers import OfficeReasonBody
from business_app.services.bottle_tracking_service import (
    TRANSFER_DISPUTE_RESOLVE_PERMISSIONS,
    BottleTrackingService,
)
from business_app.utils.api_responses import success_response, validation_error_response
from business_app.utils.constants import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from business_app.utils.decorators import validate_admin_action
from business_app.utils.error_handlers import handle_api_exception

admin_bottles_bp = Blueprint("admin_bottles", __name__)


def _validated_body(schema_cls):
    """The JSON body as a `schema_cls` instance, or the 400 answer to return instead."""
    try:
        return schema_cls(**(request.get_json() or {}))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())


def _validated_payload(schema_cls):
    body = _validated_body(schema_cls)
    if not isinstance(body, schema_cls):
        return body
    # NOTE: `exclude_none`, unlike the same-named helper in api/admin_sales.py and
    # api/staff_sales.py, which uses `exclude_unset` so an explicitly sent null clears a
    # column. That is a per-blueprint decision, not the house rule: these payloads have not
    # been walked for null-safety. See the sales helper's comment before copying either way.
    return body.model_dump(exclude_none=True)


def _pagination_args() -> dict:
    """`page` / `per_page` from the query string, CLAMPED — the ONE place every
    paginated bottle route gets them.

    Unclamped, these went straight into `.offset((page - 1) * per_page)
    .limit(per_page)`:

    * `?page=0` produced `OFFSET -20`, which real Postgres refuses ("OFFSET must
      not be negative") — a stale pagination state in the admin panel became a
      500 on all seven routes. SQLite silently clamps a negative OFFSET, which
      is why the SQLite half of the suite is structurally blind to it.
    * `?per_page=100000` was honoured verbatim and pulled the entire
      `bottle_ledger` table into one response, well above the project's
      documented pagination cap (`MAX_PAGE_SIZE`) — the same unbounded-ledger-
      read hazard `MERGE_PREVIEW_MAX_ENTRIES` already fences elsewhere.

    Clamped, not rejected: an out-of-range page is a navigation mistake, and the
    routes' existing behaviour for a page past the end is an empty item list
    with the real `total`/`pages`, which stays true here.
    """
    # `type=int` returns the default on a conversion failure, so `?page=abc`
    # still falls back to page 1 exactly as it did before.
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", DEFAULT_PAGE_SIZE, type=int)
    return {
        "page": max(1, page if page is not None else 1),
        "per_page": max(1, min(per_page if per_page is not None else DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE)),
    }


# ------------------------------------------------------------------
# Dashboard
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/dashboard", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def bottle_dashboard():
    """Get bottle tracking dashboard stats."""
    service = BottleTrackingService()
    stats = service.get_dashboard_stats()
    return success_response(data=stats)


# ------------------------------------------------------------------
# Balances
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/balances", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_bottle_balances():
    """Get paginated list of all bottle balances."""
    service = BottleTrackingService()
    result = service.get_all_balances(
        **_pagination_args(),
        min_balance=request.args.get("min_balance", type=float),
        user_id=request.args.get("user_id", type=int),
        search=request.args.get("search"),
    )
    return success_response(
        data={
            "items": serialize_bottle_balance_list(result["items"], include_user=True),
            "total": result["total"],
            "page": result["page"],
            "per_page": result["per_page"],
            "pages": result["pages"],
        }
    )


@admin_bottles_bp.route("/bottles/balances/<int:user_id>", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def get_customer_bottle_balances(user_id):
    """Get all bottle balances for a specific customer."""
    service = BottleTrackingService()
    summary = service.get_customer_summary(user_id)
    return success_response(data=summary)


# ------------------------------------------------------------------
# Ledger
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/ledger", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_bottle_ledger():
    """Get paginated ledger entries with optional filters."""
    service = BottleTrackingService()
    result = service.get_all_ledger_entries(
        **_pagination_args(),
        user_id=request.args.get("user_id", type=int),
        address_id=request.args.get("address_id", type=int),
        event_type=request.args.get("event_type"),
    )
    result["items"] = [serialize_bottle_ledger_entry(e) for e in result["items"]]
    return success_response(data=result)


@admin_bottles_bp.route("/bottles/ledger/<int:address_id>", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def get_bottle_ledger(address_id):
    """Get the paginated ledger for the place this address belongs to."""
    service = BottleTrackingService()
    result = service.get_place_ledger(
        address_id=address_id,
        **_pagination_args(),
    )
    result["items"] = [serialize_bottle_ledger_entry(e) for e in result["items"]]
    return success_response(data=result)


@admin_bottles_bp.route("/bottles/ledger/cluster/<int:user_id>", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def get_cluster_bottle_ledger(user_id):
    """Get paginated ledger across all of a customer's linked cluster members."""
    service = BottleTrackingService()
    result = service.get_cluster_ledger(
        user_id=user_id,
        **_pagination_args(),
    )
    result["items"] = [serialize_bottle_ledger_entry(e) for e in result["items"]]
    return success_response(data=result)


# ------------------------------------------------------------------
# Adjustments & Initial Balance
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/adjustment", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def create_bottle_adjustment():
    """Admin manually adjusts a bottle balance."""
    data = _validated_payload(BottleAdjustmentRequest)
    if not isinstance(data, dict):
        return data  # validation error response

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    # `user_id` is optional: the admin adjusts a place, not a member. Absent, the
    # service derives the audit attribution from the place's representative
    # address; present, it is still honoured and still scope-checked.
    #
    # `notes` is STRIPPED here, exactly as every place-group route strips its
    # `reason`: the service's `if not notes` fence only rejected a FALSY value,
    # so "   " passed as the justification for an unbounded balance write. A
    # whitespace-only note is not a note.
    entry = service.admin_adjust_balance(
        user_id=data.get("user_id"),
        address_id=data["address_id"],
        adjustment=data["adjustment"],
        actor_user_id=current_user_id,
        notes=data["notes"].strip(),
        # The dialog's token is client input: validated and namespaced per admin (`adjust:client:{admin}:{token}`),
        # so it can never claim a server key (`tryout_transfer:{id}`, `shared_place:{case}:{leg}`).
        idempotency_key=service.compose_client_idempotency_key("adjust", current_user_id, data.get("idempotency_key")),
        driver_user_id=data.get("driver_user_id"),
    )
    return success_response(data=entry.to_dict(), message="Balance adjusted successfully")


@admin_bottles_bp.route("/bottles/adjustment-drivers", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_adjustment_drivers():
    """The drivers an adjustment can name: those on an open trip now (`BottleTrackingService.adjustment_trip_for`)."""
    return success_response(data={"items": BottleTrackingService().drivers_on_open_trips()})


@admin_bottles_bp.route("/bottles/initial-balance", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def set_bottle_initial_balance():
    """Set initial bottle balance for a customer address."""
    data = _validated_payload(BottleInitialBalanceRequest)
    if not isinstance(data, dict):
        return data

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    entry = service.set_initial_balance(
        user_id=data.get("user_id"),
        address_id=data["address_id"],
        quantity=data["quantity"],
        actor_user_id=current_user_id,
        notes=data.get("notes"),
    )
    return success_response(data=entry.to_dict(), message="Initial balance set successfully")


# ------------------------------------------------------------------
# Fines
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/fines", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_bottle_fines():
    """Get paginated list of bottle fines."""
    service = BottleTrackingService()
    result = service.get_all_fines(
        **_pagination_args(),
        status=request.args.get("status"),
        user_id=request.args.get("user_id", type=int),
    )
    return success_response(data=result)


@admin_bottles_bp.route("/bottles/fines", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def create_bottle_fine():
    """Manually issue a fine for missing bottles."""
    data = _validated_payload(BottleFineCreateRequest)
    if not isinstance(data, dict):
        return data

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()

    address_id = data.get("address_id")
    if not address_id:
        return validation_error_response("address_id is required")
    fine = service.issue_fine(
        user_id=data.get("user_id"),
        address_id=address_id,
        quantity=data["quantity"],
        fine_amount=data["fine_amount"],
        actor_user_id=current_user_id,
        notes=data.get("notes"),
    )
    return success_response(data=fine.to_dict(), message="Fine issued successfully")


@admin_bottles_bp.route("/bottles/fines/<int:fine_id>", methods=["PUT"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def update_bottle_fine(fine_id):
    """Update a fine (waive or mark as paid)."""
    data = _validated_payload(BottleFineUpdateRequest)
    if not isinstance(data, dict):
        return data

    current_user_id = get_jwt_identity()
    service = BottleTrackingService()

    if data["action"] == "waive":
        fine = service.waive_fine(fine_id, current_user_id, notes=data.get("notes"))
    else:
        fine = service.mark_fine_paid(fine_id, current_user_id, notes=data.get("notes"))

    return success_response(data=fine.to_dict(), message="Fine updated successfully")


# ------------------------------------------------------------------
# Reconciliation
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/reconcile/<int:address_id>", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def reconcile_bottle_balance(address_id):
    """Recalculate a place's balance from its ledger and fix any discrepancy."""
    service = BottleTrackingService()
    result = service.reconcile_balance(address_id)
    return success_response(data=result)


# ------------------------------------------------------------------
# Driver Bottle Sessions
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/sessions", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_bottle_sessions():
    """Get paginated driver bottle sessions with optional filters.

    Each item is the session payload, with the trip's `lines` (`empties` on the returnable line) beside the old keys.
    """
    service = BottleTrackingService()

    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    result = service.get_all_sessions(
        **_pagination_args(),
        driver_user_id=request.args.get("driver_user_id", type=int),
        status=request.args.get("status"),
        only_discrepancies=request.args.get("only_discrepancies", "false").lower() == "true",
        start_date=date.fromisoformat(start_date) if start_date else None,
        end_date=date.fromisoformat(end_date) if end_date else None,
    )
    head = BottleTrackingService.returnable_line_head()  # once per request, not once per row
    return success_response(
        data={
            "items": [serialize_bottle_session(s, head=head) for s in result["items"]],
            "total": result["total"],
            "page": result["page"],
            "per_page": result["per_page"],
            "pages": result["pages"],
        }
    )


@admin_bottles_bp.route("/bottles/sessions/<int:session_id>", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def get_bottle_session(session_id):
    """Get full session detail including bound orders and transfers, and the trip's `lines` (`empties` on the
    returnable line) beside the old keys."""
    service = BottleTrackingService()
    session = service.get_session_detail(session_id)
    if not session:
        from business_app.utils.exceptions import NotFoundError

        raise NotFoundError("Bottle session not found")
    return success_response(data=_session_detail(session))


def _session_detail(session) -> dict:
    """A trip's detail payload, as its page reads it."""
    return serialize_bottle_session(session, include_orders=True, include_transfers=True, include_members=True)


@admin_bottles_bp.route("/bottles/sessions/<int:session_id>/force-close", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def force_close_bottle_session(session_id):
    """Admin force-closes an abandoned open session.

    Body: `reason` plus one of two shapes (never both: 400 `trip_lines_mixed`). Both write the same columns: the
    returnable product counts full bottles and empties together, one number.
      - `{reason, lines: [{product_id, quantity}]}`: the session payload's `lines` whose `asked_at_close` is true,
        as the driver's close sends them (the returnable line's quantity is the one combined count of full bottles
        and empties). A line shown but not asked is written 0 returned: it may be left out or sent as 0. A body with
        neither shape is this one with nothing typed: every line 0. Each line is sorted by the trip's own lines, not
        by today's product settings: a product with a one-way line on the trip is that line (even if it is
        returnable now); any other returnable product is the returnable line.
      - `{reason, bottles_returned_to_warehouse, units_returned: [{product_id, quantity}]}` (the running admin
        page's): the one combined count; `bottles_returned_to_warehouse` is 0 when only `units_returned` is sent. A
        `null` count with no `units_returned` line is the new shape with nothing typed. Not checked against
        `asked_at_close`.
    Every number is 0 to BOTTLE_RETURN_COLUMN_CEILING, each line carries its `quantity`, and a line left out counts
    as 0 returned.
    200: the force-closed session payload, with the trip's `lines` (each with `returned` and `discrepancy`; the
    returnable line's are the combined `bottles_returned_to_warehouse` and `discrepancy`, and its `empties`) beside
    the old keys.
    400: TRIP_LINE_NOT_ASKED (`details.product_id`: a number above 0 for a line not asked), TRIP_UNIT_NOT_COUNTED
    (`details.product_id`), TRIP_LINE_DUPLICATE (two lines naming the trip's returnable line), a product listed
    twice, a number out of bounds, or no reason. 404: no such session. 409: the session is
    not open. Never refused for a co-driver's stop holding an accessory On the way or Arrived: after the commit, one
    Slack alert lists those stops (`VanStockAlerts.force_close_crew_stops`).
    """
    body = _validated_body(AdminForceCloseSessionRequest)
    if not isinstance(body, AdminForceCloseSessionRequest):
        return body

    if body._shape == "lines":
        returns = {"returned_lines": unit_counts(body.lines or [])}
    else:
        returns = {
            "bottles_returned_to_warehouse": body.bottles_returned_to_warehouse or 0,
            "units_returned": unit_counts(body.units_returned or []),
        }
    session = BottleTrackingService().admin_force_close_session(
        session_id=session_id, actor_user_id=get_jwt_identity(), **returns, reason=body.reason
    )
    return success_response(
        data=serialize_bottle_session(session),
        message="Session force-closed successfully",
    )


@admin_bottles_bp.route("/bottles/sessions/<int:session_id>/members/<int:driver_user_id>/remove", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def remove_bottle_session_member(session_id, driver_user_id):
    """The office takes a co-driver off a trip, `{reason}`: his membership is revoked, its `notes` say who did it and
    why, and the trip and its other co-drivers do not change; he is told. 200: the session detail, as `GET` of the
    session answers. 404 BOTTLE_SESSION_MEMBERSHIP_NOT_FOUND: he is not an active co-driver of this trip. 409
    BOTTLE_SESSION_LEAVE_HAS_PROMISED_STOPS (`details.count`): he has stops On the way or Arrived."""
    body = _validated_body(OfficeReasonBody)
    if not isinstance(body, OfficeReasonBody):
        return body
    service = BottleTrackingService()
    service.office_remove_member(session_id, driver_user_id, int(get_jwt_identity()), body.reason)
    return success_response(data=_session_detail(service.get_session_detail(session_id)))


# ------------------------------------------------------------------
# Driver Bottle Transfers
# ------------------------------------------------------------------


@admin_bottles_bp.route("/bottles/transfers", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["view_orders", "manage_orders"])
def list_bottle_transfers():
    """Get paginated bottle transfers (filter by status, driver). Each item is the transfer
    (`serialize_bottle_transfer`), with `units` and `lines` (full, empty, then each unit; each with `returnable` and
    `asked`, the full line named by the returnable product)."""
    service = BottleTrackingService()
    result = service.get_all_transfers(
        **_pagination_args(),
        status=request.args.get("status"),
        driver_user_id=request.args.get("driver_user_id", type=int),
    )
    return success_response(data=result)


@admin_bottles_bp.route("/bottles/transfers/<int:transfer_id>/resolve", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(TRANSFER_DISPUTE_RESOLVE_PERMISSIONS))
def resolve_bottle_transfer_dispute(transfer_id):
    """Admin resolves a disputed driver-to-driver bottle transfer.

    Body: what really moved, plus `resolution_notes`, in one of two shapes, never both (400 "Send lines, or the old
    fields, never both", `trip_lines_mixed`):
    - `{resolved_lines: [{product_id, quantity}], resolved_empty, resolution_notes}`: one count per `asked` line of the
      transfer's `lines` (the returnable product's line is the full bottles); `resolved_empty` when the empties line
      is asked. A line that is not asked may be left out (0). Each line is sorted by the transfer's own lines, not by
      today's product settings: a product with a one-way line on the transfer is that line; any other returnable
      product is the full line.
    - The old body `{resolved_full, resolved_empty, resolved_units: [{product_id, quantity}], resolution_notes}`: both
      counts required (400 "resolvedFull and resolvedEmpty go together"), one `resolved_units` line for every one-way
      unit line the transfer carries (declared 0 included).
    Each number is 0 to BOTTLE_RETURN_COLUMN_CEILING.
    The receiver's trip gains a line only for a product whose resolved count changes what it was credited.
    400 BOTTLE_TRANSFER_COUNT_INCOMPLETE (`details.missing_product_ids`, `details.extra_product_ids`): a line left
    out, or one the transfer does not carry (`resolved_lines` may send it as 0); with `resolved_lines` also
    `details.missing_empties` (the asked empties left out), and the full line is named by the returnable line's id.
    400 TRANSFER_LINE_NOT_ASKED (`resolved_lines`
    only: `details.kind` = `full`, `empty` or `product`, `details.product_id`): a line that was not asked resolved
    above 0. 400 TRIP_LINE_DUPLICATE (`details.product_ids`): two lines in one `resolved_lines` naming the
    transfer's full line.
    409 BOTTLE_SESSION_MEMBERSHIP_ALREADY_ACTIVE (`details.session_id`, `details.owner_user_id`, `details.owner_name`):
    the receiver was never credited, has no trip of his own and co-drives that one; resolving anything above 0 would
    open him a second. Nothing is written.
    """
    body = _validated_body(AdminResolveTransferRequest)
    if not isinstance(body, AdminResolveTransferRequest):
        return body

    # `resolved_lines` goes to the service as sent: it sorts them by the transfer's own lines under its lock.
    new_shape = body._shape == "lines"
    current_user_id = get_jwt_identity()
    service = BottleTrackingService()
    transfer = service.admin_resolve_transfer_dispute(
        transfer_id=transfer_id,
        actor_user_id=current_user_id,
        resolved_full=None if new_shape else body.resolved_full,
        resolved_empty=body.resolved_empty,
        resolved_units=None if new_shape else unit_counts(body.resolved_units),
        resolution_notes=body.resolution_notes,
        resolved_lines=unit_counts(body.resolved_lines) if new_shape else None,
    )
    return success_response(
        data=serialize_bottle_transfer(transfer),
        message="Transfer dispute resolved successfully",
    )


@admin_bottles_bp.route("/bottles/transfers/<int:transfer_id>/cancel", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(["manage_orders"])
def cancel_bottle_transfer(transfer_id):
    """The office cancels a pending transfer, `{reason}`: every line goes back to the sender's trip, even a closed one
    (its discrepancies are recomputed), and both drivers are told. 200: the transfer (`cancelled_by_office` true,
    `resolved_by_name`, the reason in `resolution_notes`) plus `sender_trip_was_closed`, as the receiver's own reject
    answers. 404 BOTTLE_TRANSFER_NOT_FOUND. 409 BOTTLE_TRANSFER_NOT_PENDING: already confirmed, rejected, cancelled or
    resolved, or disputed (Resolve settles it)."""
    body = _validated_body(OfficeReasonBody)
    if not isinstance(body, OfficeReasonBody):
        return body
    cancelled = BottleTrackingService().office_cancel_transfer(transfer_id, int(get_jwt_identity()), body.reason)
    return success_response(
        data={
            **serialize_bottle_transfer(cancelled.transfer, head=cancelled.line_head),
            "sender_trip_was_closed": cancelled.sender_trip_was_closed,
        }
    )
