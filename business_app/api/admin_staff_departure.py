"""Remove from staff and Return to staff (spec 2026-12-16 §6.6): what removing a person would do, the removal, the way
back, and the list of those who left.

Managers and admins. Who may remove or return whom, and who sees pay figures, is `StaffDepartureService`'s to decide.
"""

from flask import Blueprint, g, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from business_app.serializers.staff_departure_serializers import ReturnToStaffPayload, StaffDepartureCreate
from business_app.services.staff_departure.service import StaffDepartureService
from business_app.utils.api_responses import paginated_response, success_response
from business_app.utils.constants import DEFAULT_PAGE_SIZE
from business_app.utils.decorators import manager_or_higher_required
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.request_helpers import validated_json_payload

admin_staff_departure_bp = Blueprint("admin_staff_departure", __name__)

# Below the usual MAX_PAGE_SIZE: each row reads everything the person still holds.
_MAX_FORMER_PER_PAGE = 50


@admin_staff_departure_bp.route("/staff/users/<int:user_id>/departure", methods=["GET"])
@handle_api_exception
@jwt_required()
@manager_or_higher_required
def get_staff_departure_preview(user_id: int):
    """The Remove dialog: `can_remove`, `refusal` (a code, or null), what blocks it, what it settles by itself, and
    what the account becomes. Pay figures are sent to an admin only."""
    return success_response(data=StaffDepartureService.preview(int(get_jwt_identity()), user_id))


@admin_staff_departure_bp.route("/staff/users/<int:user_id>/departure", methods=["POST"])
@handle_api_exception
@jwt_required()
@manager_or_higher_required
def remove_from_staff(user_id: int):
    """Remove the person from staff, `StaffDepartureCreate`; 200 with `departure`, the record of it. Refusals change
    nothing: 403 `STAFF_DEPARTURE_REFUSED`, 409 `STAFF_DEPARTURE_BLOCKED` (`details.departure` is the fresh preview),
    409 `STAFF_DEPARTURE_BUSY` (try again), 400 `STAFF_DEPARTURE_OUTLETS_REQUIRED`, and the pay and shop rules' own."""
    payload = validated_json_payload(StaffDepartureCreate)
    if not isinstance(payload, dict):
        return payload
    departure = StaffDepartureService.remove(
        int(get_jwt_identity()),
        user_id,
        reason=payload["reason"],
        last_working_day=payload.get("last_working_day"),
        outlets_to=payload.get("outlets_to"),
        outlets_given="outlets_to" in payload,
        stop_reminders=payload.get("stop_reminders", True),
    )
    return success_response(data={"departure": departure.to_dict()})


@admin_staff_departure_bp.route("/staff/users/<int:user_id>/return", methods=["POST"])
@handle_api_exception
@jwt_required()
@manager_or_higher_required
def return_to_staff(user_id: int):
    """Bring a former staff member back with the chosen roles, `ReturnToStaffPayload`; 200 with `user`. Refusals change
    nothing: 403 or 409 `STAFF_RETURN_REFUSED` (`details.reason`; `pay_month_approved` names `details.months`), 400
    `STAFF_PHONE_REQUIRED` (a driver needs a phone) and 409 `STAFF_DEPARTURE_BUSY` (try again)."""
    payload = validated_json_payload(ReturnToStaffPayload)
    if not isinstance(payload, dict):
        return payload
    user = StaffDepartureService.return_to_staff(int(get_jwt_identity()), user_id, roles=payload["roles"])
    return success_response(data={"user": user.to_dict()})


@admin_staff_departure_bp.route("/staff/former", methods=["GET"])
@handle_api_exception
@jwt_required()
@manager_or_higher_required
def list_former_staff():
    """The Former staff tab, the latest to leave first: `?page=`, `?per_page=` (20, at most 50) and `?search=`, a name,
    a phone or an email. `return_refusal` says why this reader may not return the person, and `meta.assignable_roles`
    which roles they may give."""
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = min(max(request.args.get("per_page", DEFAULT_PAGE_SIZE, type=int), 1), _MAX_FORMER_PER_PAGE)
    items, total = StaffDepartureService.list_former(
        int(get_jwt_identity()), page=page, per_page=per_page, search=request.args.get("search")
    )
    return paginated_response(
        items,
        page,
        per_page,
        total,
        additional_meta={"assignable_roles": StaffDepartureService.assignable_roles(g.current_user)},
    )
