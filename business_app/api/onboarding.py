"""Customer onboarding routes (spec 2026-12-10; contract C-9).

Thin by contract (API_BOUNDARY_SCORE_BUDGET = 0): the rule lives in OnboardingService.
"""

from flask import Blueprint, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError as PydanticValidationError

from business_app.serializers.onboarding_serializers import NudgeTapPayload
from business_app.services.onboarding_reminders.taps import NudgeTapService
from business_app.services.onboarding_service import OnboardingService
from business_app.utils.api_responses import success_response, validation_error_response
from business_app.utils.decorators import rate_limit
from business_app.utils.error_handlers import handle_api_exception

onboarding_bp = Blueprint("onboarding", __name__)


@onboarding_bp.route("/next-step", methods=["GET"])
@handle_api_exception
@jwt_required()
def get_next_step():
    """The caller's next onboarding step.

    Response: `{"success": true, "data": {"step": "phone"|"address"|"checkout"|null, "remaining": [str]}}`.
    `step` is null (and `remaining` empty) when nothing is left for the customer to do.
    """
    return success_response(data=OnboardingService.next_step_payload(int(get_jwt_identity())))


@onboarding_bp.route("/nudge-taps", methods=["POST"])
@handle_api_exception
@jwt_required()
# Taps per customer per hour: the Settings-page value ONBOARDING_NUDGE_TAPS_PER_HOUR, read per request. A nudge shows a
# handful of buttons and a person has a few nudges, so it is every real use; it only stops a runaway client. Per LOGIN
# (`per="user"`): the bot calls from one address.
@rate_limit(max_requests="ONBOARDING_NUDGE_TAPS_PER_HOUR", window_seconds=3600, per="user")
def record_nudge_tap():
    """Record a button the customer pressed on an unfinished sign-up / address / checkout nudge.

    Body: `{"action": "continued"|"help_requested"|"reason_given"|"later"|"declined", "nudge_id": int?,
    "ladder": "registration"|"address_form"?, "reason": str?}`; exactly one of `nudge_id` / `ladder`, and
    `reason` only with `reason_given`. A `nudge_id` that is not the caller's is recorded on the caller alone.

    Response: `{"success": true, "data": {"recorded": true, "nudge_id": int|null, "next_due_at": ISO|null}}`.
    """
    try:
        payload = NudgeTapPayload.model_validate(request.get_json(silent=True))
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())
    return success_response(data=NudgeTapService.record(int(get_jwt_identity()), payload))
