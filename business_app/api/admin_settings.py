"""Admin Settings (spec 2026-12-13 §6): list every registered setting, save overrides, reset them to their
defaults, and the admin UI's client constants.

Thin: `SettingsService` owns every rule and write. Every read and write route guards with
`validate_admin_action(list(SETTINGS_MANAGE_PERMISSIONS))` (admin only, the same tuple `can_manage_settings` is
derived from); the writes also need `super_admin_required` (admin claim + an ACTIVE admin account).

The four routes are exempt from Flask-Limiter's fallback limit (RATELIMIT_DEFAULT, a value saved here): a limit saved
too low must always be undoable from this page.

A refused save answers 400 with `data.errors = {KEY: sentence}` (and the usual `errors` list), `data.error_code =
"SETTINGS_INVALID"`; nothing of that save is written.
"""

from flask import Blueprint, g
from flasgger import swag_from
from flask_jwt_extended import jwt_required

from business_app import limiter
from business_app.serializers.admin_settings import SettingsPatch, SettingsReset
from business_app.services.settings_permissions import SETTINGS_MANAGE_PERMISSIONS
from business_app.services.settings_service import SettingsService, SettingsValidationError
from business_app.utils.api_responses import error_response, success_response
from business_app.utils.decorators import (
    admin_required,
    require_roles,
    super_admin_required,
    validate_admin_action,
)
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.request_helpers import validated_json_payload
from shared.enums import UserRole

admin_settings_bp = Blueprint("admin_settings", __name__)

# Every role that signs in to the admin UI: the client constants are read once at its boot.
_ADMIN_UI_ROLES = [UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR, UserRole.DELIVERY_DRIVER, UserRole.SALES_AGENT]

_WRITE_RESPONSES = {
    "200": {"description": "data: {changed: [KEY], restart_required: [service], settings: [...]}"},
    "400": {"description": "data.errors: {KEY: message}; data.error_code SETTINGS_INVALID. Nothing was saved."},
    "403": {"description": "Not an active admin"},
}


def _refused(exc: SettingsValidationError):
    return error_response(
        message=exc.message,
        errors=exc.validation_errors,
        status_code=400,
        data={"error_code": exc.error_code, "errors": exc.field_errors},
    )


def _written(result):
    return success_response(data={**result, **SettingsService.list_settings()})


@admin_settings_bp.route("/settings", methods=["GET"])
@limiter.exempt
@handle_api_exception
@jwt_required()
@admin_required
@validate_admin_action(list(SETTINGS_MANAGE_PERMISSIONS))
@swag_from(
    {
        "tags": ["Admin Settings"],
        "description": "Every admin-editable setting: metadata (type, unit, bounds, choices, apply, services), "
        "default_value, override_value, effective_value, source (override|environment|default), updated_at/by",
        "security": [{"Bearer": []}],
        "responses": {"200": {"description": "data: {groups: [...], settings: [...]}"}, "403": {"description": "-"}},
    }
)
def list_settings():
    return success_response(data=SettingsService.list_settings())


@admin_settings_bp.route("/settings", methods=["PATCH"])
@limiter.exempt
@handle_api_exception
@jwt_required()
@super_admin_required
@validate_admin_action(list(SETTINGS_MANAGE_PERMISSIONS))
@swag_from(
    {
        "tags": ["Admin Settings"],
        "description": "Save overrides: {changes: {KEY: value}}. All or nothing.",
        "security": [{"Bearer": []}],
        "parameters": [{"name": "body", "in": "body", "required": True, "schema": {"type": "object"}}],
        "responses": _WRITE_RESPONSES,
    }
)
def update_settings():
    payload = validated_json_payload(SettingsPatch)
    if not isinstance(payload, dict):
        return payload
    try:
        result = SettingsService.update(payload["changes"], g.current_user)
    except SettingsValidationError as exc:
        return _refused(exc)
    return _written(result)


@admin_settings_bp.route("/settings/reset", methods=["POST"])
@limiter.exempt
@handle_api_exception
@jwt_required()
@super_admin_required
@validate_admin_action(list(SETTINGS_MANAGE_PERMISSIONS))
@swag_from(
    {
        "tags": ["Admin Settings"],
        "description": "Delete overrides: {keys: [KEY, ...]}; those settings read their defaults again.",
        "security": [{"Bearer": []}],
        "parameters": [{"name": "body", "in": "body", "required": True, "schema": {"type": "object"}}],
        "responses": _WRITE_RESPONSES,
    }
)
def reset_settings():
    payload = validated_json_payload(SettingsReset)
    if not isinstance(payload, dict):
        return payload
    try:
        result = SettingsService.reset(payload["keys"], g.current_user)
    except SettingsValidationError as exc:
        return _refused(exc)
    return _written(result)


@admin_settings_bp.route("/settings/client", methods=["GET"])
@limiter.exempt
@handle_api_exception
@jwt_required()
@require_roles(_ADMIN_UI_ROLES)
@swag_from(
    {
        "tags": ["Admin Settings"],
        "description": "The admin UI's client constants ({KEY: value} for client=True settings), read once at boot",
        "security": [{"Bearer": []}],
        "responses": {"200": {"description": "data: {KEY: value}"}, "403": {"description": "A customer token"}},
    }
)
def client_settings():
    return success_response(data=SettingsService.client_values())
