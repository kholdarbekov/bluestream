"""Admin summary of the unfinished sign-up / address / checkout reminders (spec §11).

Admins and managers only (`manager_or_higher_required`; the admin UI reads the same rule as the
`can_manage_lapsed_customers` permission). The figures are computed by the summary service.
"""

from flask import Blueprint
from flask_jwt_extended import jwt_required

from business_app.services.onboarding_reminders.summary import onboarding_reminders_summary
from business_app.utils.api_responses import success_response
from business_app.utils.decorators import manager_or_higher_required
from business_app.utils.error_handlers import handle_api_exception

admin_onboarding_reminders_bp = Blueprint("admin_onboarding_reminders", __name__)


@admin_onboarding_reminders_bp.route("/onboarding-reminders/summary", methods=["GET"])
@handle_api_exception
@jwt_required()
@manager_or_higher_required
def get_onboarding_reminders_summary():
    return success_response(data=onboarding_reminders_summary())
