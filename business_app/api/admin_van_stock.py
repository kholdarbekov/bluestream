"""Admin van stock (spec 2026-11-18 §6.12, §6.13, §6.15, §6.16, §6.19, §6.27): the vans list, create, edit and
take-out-of-service routes; the stock page, its movement log, warehouse receipts and write-offs; blind counts of a van
or the warehouse, and the recount of a count its driver disagreed with; the Handovers tab (the handover counts drivers
make at a trip's open); loads onto a van after its count, and returns from it; the Cases tab and a case's decision;
the Transfers list (the van-to-van transfers drivers made). The office settles what a driver has not answered: Close
without an answer on a count, Cancel transfer on a pending transfer (spec 2026-12-16 §5.4).

Admins and managers: every route is guarded by `STOCK_MANAGE_PERMISSIONS`, and the admin UI shows the page by the same
rule, the `can_manage_van_stock` permission. Write-offs are admins' only (`STOCK_WRITE_OFF_PERMISSIONS`, the
`can_write_off_stock` flag); a warehouse write-off decision on a case likewise (`case_rules`' `admin_only`). No model
access here: `VehicleService`, `VanStockService`, `StockCounts`, `StockLoads`, `StockCases` and `StockTransfers` build
every published field.
"""

from flask import Blueprint, g, request
from flask_jwt_extended import jwt_required

from business_app.serializers.office_action_serializers import OfficeReasonBody
from business_app.serializers.van_stock_serializers import (
    StockCaseDecide,
    StockCaseListQuery,
    StockCountCreate,
    StockCountDialogQuery,
    StockCountListQuery,
    StockHandoverListQuery,
    StockLoadCreate,
    StockLoadFormQuery,
    StockMovementListQuery,
    StockReceiptCreate,
    StockReturnCreate,
    StockTransferListQuery,
    StockWriteOffCreate,
    VehicleCreate,
    VehicleUpdate,
)
from business_app.services.stock_permissions import STOCK_MANAGE_PERMISSIONS, STOCK_WRITE_OFF_PERMISSIONS
from business_app.services.van_stock.cases import StockCases
from business_app.services.van_stock.counts import StockCounts
from business_app.services.van_stock.loads import StockLoads
from business_app.services.van_stock.transfers import StockTransfers
from business_app.services.van_stock_service import VanStockService
from business_app.services.vehicle_service import VehicleService
from business_app.utils.api_responses import created_response, success_response
from business_app.utils.decorators import validate_admin_action
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.request_helpers import validated_json_payload
from business_app.utils.rate_limiting import exempt_from_default_limit

admin_van_stock_bp = Blueprint("admin_van_stock", __name__)


@admin_van_stock_bp.route("/vehicles", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_vehicles():
    return success_response(data={"items": VehicleService.list()})


@admin_van_stock_bp.route("/vehicles", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def create_vehicle():
    payload = validated_json_payload(VehicleCreate)
    if not isinstance(payload, dict):
        return payload
    vehicle = VehicleService.create(payload["name"], payload.get("plate_number"), g.current_user)
    return created_response(data=VehicleService.row(vehicle))


@admin_van_stock_bp.route("/vehicles/<int:vehicle_id>", methods=["PUT"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def update_vehicle(vehicle_id: int):
    payload = validated_json_payload(VehicleUpdate)
    if not isinstance(payload, dict):
        return payload
    vehicle = VehicleService.update(vehicle_id, actor=g.current_user, **payload)
    return success_response(data=VehicleService.row(vehicle))


@admin_van_stock_bp.route("/vehicles/<int:vehicle_id>/deactivate", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def deactivate_vehicle(vehicle_id: int):
    return success_response(data=VehicleService.row(VehicleService.deactivate(vehicle_id, g.current_user)))


@admin_van_stock_bp.route("/van-stock", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def van_stock_overview():
    return success_response(data=VanStockService.overview(g.current_user.id))


@admin_van_stock_bp.route("/van-stock/movements", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_stock_movements():
    params = StockMovementListQuery.model_validate(request.args.to_dict())
    return success_response(data=VanStockService.movements(params))


@admin_van_stock_bp.route("/van-stock/receipts", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def receive_stock():
    payload = validated_json_payload(StockReceiptCreate)
    if not isinstance(payload, dict):
        return payload
    movement = VanStockService.receive(
        payload["product_id"],
        payload["quantity"],
        payload["reason"],
        payload.get("note"),
        g.current_user,
        idempotency_key=payload.get("idempotency_key"),
    )
    return created_response(data=movement)


@admin_van_stock_bp.route("/van-stock/write-offs", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_WRITE_OFF_PERMISSIONS))
def write_off_stock():
    payload = validated_json_payload(StockWriteOffCreate)
    if not isinstance(payload, dict):
        return payload
    movement = VanStockService.write_off(
        payload["product_id"],
        payload["quantity"],
        payload["reason"],
        payload.get("note"),
        g.current_user,
        idempotency_key=payload.get("idempotency_key"),
    )
    return created_response(data=movement)


@admin_van_stock_bp.route("/van-stock/counts/new", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def new_stock_count():
    """The blind Count screen of a van (`vehicle_id`) or the warehouse (none): the boxes and the refusal, never an
    expected figure."""
    params = StockCountDialogQuery.model_validate(request.args.to_dict())
    return success_response(data=StockCounts.dialog(params.vehicle_id, g.current_user.id, params.recount_of_id))


@admin_van_stock_bp.route("/van-stock/counts", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def submit_stock_count():
    payload = validated_json_payload(StockCountCreate)
    if not isinstance(payload, dict):
        return payload
    count = StockCounts.submit(
        payload["vehicle_id"], payload["lines"], g.current_user.id, recount_of_id=payload.get("recount_of_id")
    )
    return created_response(data=StockCounts.row(count))


@admin_van_stock_bp.route("/van-stock/counts", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_stock_counts():
    """The Counts tab, `?vehicle_id&place&id&page&per_page`: `{items, page, per_page, total}`, newest first. One van's
    counts (`vehicle_id`), the warehouse's (`place=warehouse`) or every place's; both at once are refused. `id` narrows
    it to that one count (the `?count=` deep link)."""
    params = StockCountListQuery.model_validate(request.args.to_dict())
    return success_response(data=StockCounts.page(params))


@admin_van_stock_bp.route("/van-stock/counts/<int:count_id>/close-answer", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def close_stock_count_answer(count_id: int):
    """Close without an answer, `{reason}`: the count's cases are decidable now and its driver is told; 200 with the
    count's row. 404 `STOCK_COUNT_NOT_FOUND`, 409 `STOCK_ANSWER_STALE` unless it waits for its driver (the row's
    `can_close_answer`)."""
    payload = validated_json_payload(OfficeReasonBody)
    if not isinstance(payload, dict):
        return payload
    count = StockCounts.close_answer(count_id, g.current_user.id, payload["reason"])
    return success_response(data=StockCounts.row(count))


@admin_van_stock_bp.route("/van-stock/handovers", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_stock_handovers():
    """The Handovers tab, `?vehicle_id&page&per_page`: `{items, page, per_page, total}`, newest first; each item
    `{trip_id, vehicle, started_at, driver, previous_driver, count: {id, lines, answer} | null, nothing_on_record}`."""
    params = StockHandoverListQuery.model_validate(request.args.to_dict())
    return success_response(data=StockCounts.handovers(params))


@admin_van_stock_bp.route("/van-stock/vehicles/<int:vehicle_id>/load-form", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def stock_load_form(vehicle_id: int):
    """Load step 2 after the step-1 count `count_id`: `{lines: [{product_id, name, on_van_after_count, todays_need}],
    block_code}` (`load_block`)."""
    params = StockLoadFormQuery.model_validate(request.args.to_dict())
    return success_response(data=StockLoads.form(vehicle_id, params.count_id, g.current_user.id))


@admin_van_stock_bp.route("/van-stock/vehicles/<int:vehicle_id>/loads", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def load_stock(vehicle_id: int):
    """Warehouse -> van after the count. 409 `STOCK_ACTION_BLOCKED` with `details.block_code` (`load_block`,
    `warehouse_short`)."""
    payload = validated_json_payload(StockLoadCreate)
    if not isinstance(payload, dict):
        return payload
    stock_load = StockLoads.load(vehicle_id, payload["count_id"], payload["lines"], g.current_user.id)
    return created_response(data=StockLoads.row(stock_load))


@admin_van_stock_bp.route("/van-stock/vehicles/<int:vehicle_id>/returns", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def return_stock(vehicle_id: int):
    """Van -> warehouse, no count. 409 `STOCK_ACTION_BLOCKED` only for `self_record` (or the van holding fewer)."""
    payload = validated_json_payload(StockReturnCreate)
    if not isinstance(payload, dict):
        return payload
    stock_load = StockLoads.take_back(vehicle_id, payload["lines"], g.current_user.id)
    return created_response(data=StockLoads.row(stock_load))


@admin_van_stock_bp.route("/van-stock/cases", methods=["GET"])
@exempt_from_default_limit  # the admin UI refetches it every ADMIN_NAV_BADGE_POLL_SECONDS (menu badge)
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_stock_cases():
    """The Cases tab: `{items, page, per_page, total, charged_total}`; each row carries the decision dialog's fields
    and `case_rules` for the caller. `month` is the decision's Tashkent month; `charged_total` is set with
    `decision=charge`. `id` narrows the page to that one case (the `?case=` deep link)."""
    params = StockCaseListQuery.model_validate(request.args.to_dict())
    return success_response(data=StockCases.page(params, g.current_user))


@admin_van_stock_bp.route("/van-stock/cases/<int:case_id>/decide", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def decide_stock_case(case_id: int):
    """The decision dialog's Save, `{decision, note, reason?, quantity?, witness_note?}`: 200 with the decided case's
    row. 409 `STOCK_CASE_DECISION_BLOCKED` (`details.block_code`, the published `case_rules`), 403
    `STOCK_CASE_SELF_DECISION`, 422 `STOCK_CHARGE_EVIDENCE_REQUIRED`, 404 `STOCK_CASE_NOT_FOUND`."""
    payload = validated_json_payload(StockCaseDecide)
    if not isinstance(payload, dict):
        return payload
    case = StockCases.decide(
        case_id,
        g.current_user.id,
        payload["decision"],
        note=payload["note"],
        reason=payload.get("reason"),
        quantity=payload.get("quantity"),
        witness_note=payload.get("witness_note"),
    )
    return success_response(data=StockCases.row(case, g.current_user))


@admin_van_stock_bp.route("/van-stock/transfers", methods=["GET"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def list_stock_transfers():
    """The Transfers list, `?id&status&page&per_page`: `{items, page, per_page, total}`, newest first; each item `{id,
    status, from_vehicle, to_vehicle, sender_id, sender_name, receiver_id, receiver_name, sent_at, answered_at,
    alert_sent_at, cancelled_by_name, cancel_reason, age_hours, lines: [{product_id, name, sent, counted}]}`.
    `to_vehicle` is written at the receiver's answer; the two cancel fields are null unless the office cancelled it."""
    params = StockTransferListQuery.model_validate(request.args.to_dict())
    return success_response(data=StockTransfers.page(params))


@admin_van_stock_bp.route("/van-stock/transfers/<int:transfer_id>/cancel", methods=["POST"])
@handle_api_exception
@jwt_required()
@validate_admin_action(list(STOCK_MANAGE_PERMISSIONS))
def cancel_stock_transfer(transfer_id: int):
    """Cancel transfer, `{reason}`: a pending transfer's units go back to the sending van; 200 with its outcome, as the
    driver's own cancel answers. 404 `STOCK_TRANSFER_NOT_FOUND`, 409 `STOCK_ANSWER_STALE` once it is answered or
    cancelled."""
    payload = validated_json_payload(OfficeReasonBody)
    if not isinstance(payload, dict):
        return payload
    return success_response(data=StockTransfers.office_cancel(transfer_id, g.current_user.id, payload["reason"]))
