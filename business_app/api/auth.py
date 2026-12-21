"""
Authentication API routes for the Water Business Platform
This file should be placed in business_app/api/auth.py
"""

import logging
from datetime import datetime, timezone
from typing import Optional
from flask import Blueprint, request, current_app
from flask_jwt_extended import (
    jwt_required,
    get_jwt_identity,
    get_jwt,
    set_access_cookies,
    unset_jwt_cookies,
    verify_jwt_in_request,
)
from flask_jwt_extended.exceptions import JWTExtendedException
from jwt.exceptions import PyJWTError
from flasgger import swag_from

from business_app.utils.auth_cookies import set_login_cookies
from business_app.utils.service_factory import get_auth_service
from business_app.services.address_guard_service import pin_move_refusals, take_confirm_flag, take_point_source
from business_app.serializers.address_kind import address_payloads
from business_app.services.auth_service import SmsCodeStillValid
from business_app.utils.decorators import (
    validate_json,
    handle_exceptions,
    rate_limit,
    rate_limit_by_telegram_id,
    log_request,
    verify_webhook_signature,
)
from business_app.middleware import jwt_required_with_refresh
from business_app.utils.validators import phone_validator
from business_app.utils.exceptions import ValidationError, UnauthorizedError, ConflictError
from business_app.utils.translations import get_translation
from shared.i18n_rendering import supported_language
from shared.enums import UserRole
from shared.validators import mask_phone_number
from business_app.models.user import User
from business_app import db
from business_app.utils.api_responses import (
    success_response,
    error_response,
    created_response,
    not_found_response,
    unauthorized_response,
    validation_error_response,
    internal_error_response,
    conflict_response,
)


# Create blueprint
auth_bp = Blueprint("auth", __name__)

logger = logging.getLogger(__name__)


@auth_bp.route("/register", methods=["POST"])
@rate_limit("REGISTER_RATE_LIMIT", 3600)  # per hour per address
@validate_json(["password", "first_name"])  # Only password and first_name always required
@handle_exceptions
@log_request
def register():
    """
    User Registration (Email-based)
    ---
    tags:
      - Authentication
    description: |
      Register a new user with email and password.
      Note: For phone-based registration, use /phone/register/init and /phone/register/verify endpoints.
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - email
            - password
            - first_name
          properties:
            email:
              type: string
              format: email
              description: User email (required for email registration)
              example: user@example.com
            password:
              type: string
              description: At least PASSWORD_MIN_LENGTH characters (Settings > Security)
              example: SecurePass123
            phone:
              type: string
              description: Phone number (optional, can be added later)
              example: +998901234567
            first_name:
              type: string
              example: John
            last_name:
              type: string
              example: Doe
            date_of_birth:
              type: string
              format: date
              example: 1990-01-01
            gender:
              type: string
              enum: [male, female]
              example: male
            referral_code:
              type: string
              example: ABC123
            preferred_language:
              type: string
              enum: [uz, ru, en]
              description: The language the account's letters go out in (the sign-up page's language)
              example: ru
    responses:
      201:
        description: User registered successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Registration successful
            data:
              type: object
              properties:
                user:
                  $ref: '#/definitions/User'
                tokens:
                  $ref: '#/definitions/Tokens'
      400:
        description: Validation error
      409:
        description: User already exists
    """
    data = request.get_json()

    # Validate: email is required for this endpoint (email-based registration)
    if not data.get("email"):
        return validation_error_response(
            errors={"email": [get_translation("api.auth.email_required_for_registration")]}
        )

    # Last name is optional but recommended
    if not data.get("last_name"):
        data["last_name"] = ""

    # The sign-up page's language, which the account keeps for its letters (the verification email included). Only a
    # supported code is taken; without one the account keeps the model default, as before.
    language = supported_language(data.get("preferred_language"))
    language_kwargs = {"preferred_language": language} if language else {}

    try:
        user, tokens = get_auth_service().register_user(
            email=data["email"],
            password=data["password"],
            phone=data.get("phone"),  # Phone is optional for email registration
            first_name=data["first_name"],
            last_name=data["last_name"],
            date_of_birth=data.get("date_of_birth"),
            gender=data.get("gender"),
            referral_code=data.get("referral_code"),
            registration_method="email",  # Mark as email registration
            **language_kwargs,
        )

        # Create response with standardized format
        response_data, status_code = created_response(
            data={
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "phone": user.phone,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "status": user.status.value if hasattr(user.status, "value") else user.status,
                    "email_verified": user.email_verified_at is not None,
                    "phone_verified": user.phone_verified_at is not None,
                },
                "tokens": tokens,
            },
            message=get_translation("api.auth.registration_successful"),
        )

        # Set JWT cookies for frontend navigation (same as login)
        set_login_cookies(response_data, tokens)

        return response_data, status_code

    except ValidationError as e:
        return error_response(message=e.message, errors=e.details, status_code=400)
    except ConflictError as e:
        return error_response(message=e.message, errors=e.details, status_code=409)


@auth_bp.route("/login", methods=["POST"])
@rate_limit("LOGIN_RATE_LIMIT", 3600)  # per hour per address
@validate_json(["identifier", "password"])
@handle_exceptions
@log_request
def login():
    """
    User Login
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - identifier
            - password
          properties:
            identifier:
              type: string
              description: Email (any case) or phone number in any common format (+998 90 123 45 67, 8 90 123 45 67)
              example: user@example.com
            password:
              type: string
              example: SecurePass123
            remember_me:
              type: boolean
              example: false
    responses:
      200:
        description: Login successful
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Login successful
            data:
              type: object
              properties:
                user:
                  $ref: '#/definitions/User'
                tokens:
                  $ref: '#/definitions/Tokens'
                permissions:
                  type: object
      401:
        description: |
          Not signed in. `data.error_code` says why, so a page can word it: INVALID_CREDENTIALS,
          ACCOUNT_DISABLED or TELEGRAM_PASSWORD_REQUIRED.
      423:
        description: Account locked
    """
    data = request.get_json()

    try:
        user, tokens = get_auth_service().login_user(identifier=data["identifier"].strip(), password=data["password"])

        # Create response with standardized format
        response_data, status_code = success_response(
            data={
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "phone": user.phone,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "role": user.role.value if hasattr(user.role, "value") else user.role,
                    "status": user.status.value if hasattr(user.status, "value") else user.status,
                    "email_verified": user.email_verified_at is not None,
                    "phone_verified": user.phone_verified_at is not None,
                    "last_login": user.last_login.isoformat() if user.last_login else None,
                },
                "tokens": tokens,
                "permissions": get_auth_service().get_user_permissions(user.id),
            },
            message=get_translation("api.auth.login_successful"),
        )

        # Set JWT cookies for frontend navigation
        set_login_cookies(response_data, tokens)

        return response_data, status_code

    except UnauthorizedError as e:
        return error_response(
            message=e.message, status_code=401, data={"error_code": e.error_code} if e.error_code else None
        )
    except ValidationError as e:
        return error_response(message=e.message, errors=e.details, status_code=423)


# =============================================================================
# Phone Registration Endpoints (Uzbekistan +998 only)
# =============================================================================


@auth_bp.route("/phone/register/init", methods=["POST"])
@rate_limit("PHONE_SIGNUP_RATE_LIMIT", 600)  # per 10 minutes per address
@validate_json(["phone"])
@handle_exceptions
@log_request
def phone_register_init():
    """
    Initiate Phone Registration - Step 1: Request OTP
    ---
    tags:
      - Phone Registration
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
          properties:
            phone:
              type: string
              description: Uzbekistan phone number (+998 XX XXX XX XX)
              example: +998901234567
            preferred_language:
              type: string
              enum: [uz, ru, en]
              default: uz
              example: uz
    responses:
      200:
        description: OTP sent successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Verification code sent
            data:
              type: object
              properties:
                phone_masked:
                  type: string
                  example: +998***4567
                expires_in:
                  type: integer
                  example: 180
                resend_available_in:
                  type: integer
                  example: 60
      400:
        description: Validation error (invalid phone format)
      409:
        description: Phone already registered
      429:
        description: Rate limit exceeded or resend cooldown
    """
    from pydantic import ValidationError as PydanticValidationError
    from business_app.serializers.auth_serializers import PhoneRegistrationInitRequest

    data = request.get_json()

    try:
        # Validate with Pydantic
        req = PhoneRegistrationInitRequest(**data)
    except PydanticValidationError as e:
        errors = {}
        for error in e.errors():
            field = error["loc"][0] if error["loc"] else "general"
            if field not in errors:
                errors[field] = []
            errors[field].append(error["msg"])
        return validation_error_response(errors=errors)

    try:
        result = get_auth_service().initiate_phone_registration(phone=req.phone, language=req.preferred_language)

        return success_response(data=result, message=get_translation("api.auth.otp_sent"))

    except ValidationError as e:
        error_code = getattr(e, "error_code", None)
        status_code = 429 if error_code in ["RESEND_COOLDOWN", "OTP_MAX_ATTEMPTS"] else 400
        return error_response(message=e.message, errors=e.details, status_code=status_code)
    except ConflictError as e:
        return conflict_response(message=e.message)


@auth_bp.route("/phone/register/verify", methods=["POST"])
@rate_limit("PHONE_SIGNUP_VERIFY_RATE_LIMIT", 600)  # per 10 minutes per address
@validate_json(["phone", "otp_code", "first_name", "password"])
@handle_exceptions
@log_request
def phone_register_verify():
    """
    Complete Phone Registration - Step 2: Verify OTP and Create Account
    ---
    tags:
      - Phone Registration
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
            - otp_code
            - first_name
            - password
          properties:
            phone:
              type: string
              description: Uzbekistan phone number (+998 XX XXX XX XX)
              example: +998901234567
            otp_code:
              type: string
              description: 6-digit OTP code
              example: "123456"
            first_name:
              type: string
              example: John
            last_name:
              type: string
              example: Doe
            password:
              type: string
              description: At least PASSWORD_MIN_LENGTH characters (Settings > Security)
              example: SecurePass123!
            referral_code:
              type: string
              example: ABC123
    responses:
      201:
        description: Registration successful
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Registration successful
            data:
              type: object
              properties:
                user:
                  type: object
                  properties:
                    id:
                      type: integer
                    phone:
                      type: string
                    email:
                      type: string
                      nullable: true
                    first_name:
                      type: string
                    last_name:
                      type: string
                    is_verified:
                      type: boolean
                    registration_method:
                      type: string
                tokens:
                  type: object
                  properties:
                    access_token:
                      type: string
                    refresh_token:
                      type: string
                    expires_in:
                      type: integer
      400:
        description: Validation error or invalid OTP
      409:
        description: Phone already registered
      429:
        description: Too many OTP attempts
    """
    from pydantic import ValidationError as PydanticValidationError
    from business_app.serializers.auth_serializers import PhoneRegistrationVerifyRequest

    data = request.get_json()

    try:
        # Validate with Pydantic
        req = PhoneRegistrationVerifyRequest(**data)
    except PydanticValidationError as e:
        errors = {}
        for error in e.errors():
            field = error["loc"][0] if error["loc"] else "general"
            if field not in errors:
                errors[field] = []
            errors[field].append(error["msg"])
        return validation_error_response(errors=errors)

    try:
        user, tokens = get_auth_service().complete_phone_registration(
            phone=req.phone,
            otp_code=req.otp_code,
            first_name=req.first_name,
            last_name=req.last_name,
            password=req.password,
            referral_code=req.referral_code,
        )

        # Create response
        response_data, status_code = created_response(
            data={
                "user": {
                    "id": user.id,
                    "phone": user.phone,
                    "email": user.email,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "is_verified": user.is_verified,
                    "registration_method": user.registration_method,
                },
                "tokens": tokens,
            },
            message=get_translation("api.auth.registration_successful"),
        )

        # Set JWT cookies
        set_login_cookies(response_data, tokens)

        return response_data, status_code

    except ValidationError as e:
        error_code = getattr(e, "error_code", None)
        if error_code == "OTP_EXPIRED":
            status_code = 400
        elif error_code in ["INVALID_OTP", "OTP_MAX_ATTEMPTS"]:
            status_code = 429 if error_code == "OTP_MAX_ATTEMPTS" else 400
        else:
            status_code = 400
        return error_response(message=e.message, errors=e.details, status_code=status_code)
    except ConflictError as e:
        return conflict_response(message=e.message)


@auth_bp.route("/phone/resend-otp", methods=["POST"])
@rate_limit("PHONE_SIGNUP_RESEND_RATE_LIMIT", 300)  # per 5 minutes per address
@validate_json(["phone"])
@handle_exceptions
@log_request
def phone_resend_otp():
    """
    Resend OTP for Phone Registration
    ---
    tags:
      - Phone Registration
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
          properties:
            phone:
              type: string
              description: Uzbekistan phone number (+998 XX XXX XX XX)
              example: +998901234567
    responses:
      200:
        description: OTP resent successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Verification code resent
            data:
              type: object
              properties:
                phone_masked:
                  type: string
                  example: +998***4567
                expires_in:
                  type: integer
                  example: 180
                resend_available_in:
                  type: integer
                  example: 60
      400:
        description: Invalid phone format
      409:
        description: Phone already registered
      429:
        description: Cooldown not expired
    """
    from pydantic import ValidationError as PydanticValidationError
    from business_app.serializers.auth_serializers import PhoneResendOtpRequest

    data = request.get_json()

    try:
        req = PhoneResendOtpRequest(**data)
    except PydanticValidationError as e:
        errors = {}
        for error in e.errors():
            field = error["loc"][0] if error["loc"] else "general"
            if field not in errors:
                errors[field] = []
            errors[field].append(error["msg"])
        return validation_error_response(errors=errors)

    try:
        result = get_auth_service().resend_phone_registration_otp(phone=req.phone)

        return success_response(data=result, message=get_translation("api.auth.otp_resent"))

    except ValidationError as e:
        error_code = getattr(e, "error_code", None)
        status_code = 429 if error_code in ["RESEND_COOLDOWN", "OTP_MAX_ATTEMPTS"] else 400
        return error_response(message=e.message, errors=e.details, status_code=status_code)
    except ConflictError as e:
        return conflict_response(message=e.message)


# =============================================================================
# End Phone Registration Endpoints
# =============================================================================


def _mask_phone(phone: str) -> str:
    return phone[:3] + "***" + phone[-4:] if len(phone) > 7 else "***"


def _code_still_valid_response(still_valid: SmsCodeStillValid, phone_masked: Optional[str] = None):
    """429 RESEND_COOLDOWN: no new code went out, as the one this number holds is still valid and stays the code to
    enter. Its time left is both its expires_in and the wait before a new one (resend_available_in)."""
    data = {
        "error_code": "RESEND_COOLDOWN",
        "expires_in": still_valid.seconds_left,
        "resend_available_in": still_valid.seconds_left,
    }
    if phone_masked:
        data["phone_masked"] = phone_masked
    return error_response(message=get_translation("api.auth.otp_resend_wait"), status_code=429, data=data)


@auth_bp.route("/send-otp", methods=["POST"])
@validate_json(["phone"])
@jwt_required()
@rate_limit("SMS_CODE_RATE_LIMIT", 60, per="user")  # per minute per account (the bot sends all from one address)
@handle_exceptions
@log_request
def send_otp():
    """
    Send OTP to Phone Number for Verification
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
          properties:
            phone:
              type: string
              example: +998901234567
    responses:
      200:
        description: OTP sent successfully
        schema:
          type: object
          properties:
            data:
              type: object
              properties:
                phone_masked:
                  type: string
                expires_in:
                  type: integer
                  description: Seconds the code stays valid
                resend_available_in:
                  type: integer
                  description: Seconds before a new code may be asked for this number (the code's whole life)
      400:
        description: Invalid phone number
      409:
        description: Phone number already in use
      429:
        description: >
          The code already sent to this number is still valid (data.error_code RESEND_COOLDOWN, data.phone_masked;
          data.expires_in and data.resend_available_in are its seconds left; it stays the code to enter), or the
          per-account rate limit
      500:
        description: The SMS provider did not take the code; no code is kept, so asking again sends a new one
    """
    data = request.get_json()
    phone = data.get("phone")
    user_id = get_jwt_identity()

    if not phone:
        return validation_error_response(errors=[get_translation("error.validation.invalid_phone")])

    if phone_validator(phone):
        return validation_error_response(errors=[get_translation("error.validation.invalid_phone")])

    # Check if phone number is already in use by another user
    auth_service = get_auth_service()
    existing_user = auth_service.find_phone_holder(phone, exclude_user_id=user_id, skip_inactive=True)

    if existing_user:
        # Log suspicious activity
        from business_app.utils.audit_logger import audit_suspicious_activity

        audit_suspicious_activity(
            f"User {user_id} attempted to verify phone {phone} already in use by user {existing_user.id}",
            additional_data={"target_phone": phone, "existing_user_id": existing_user.id},
        )
        return error_response(message=get_translation("api.auth.phone_already_registered"), status_code=409)

    # Hold the number for verification (PENDING_PHONE_TTL_SECONDS)
    auth_service.hold_pending_phone(user_id, phone)

    phone_masked = _mask_phone(phone)

    # A number whose code is still valid gets no new one (the number stays pending above, so /verify-phone still takes
    # that code); another number gets its code at once
    try:
        success = auth_service.send_phone_verification_code(user_id, phone)
    except SmsCodeStillValid as still_valid:
        return _code_still_valid_response(still_valid, phone_masked)

    # Log phone verification attempt
    from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

    audit_logger.log_event(
        event_type=AuditEventType.SENSITIVE_DATA_ACCESS,
        action="phone_verification_requested",
        severity=AuditSeverity.MEDIUM,
        resource_type="user_phone",
        resource_id=str(user_id),
        description=f"Phone verification requested for {phone}",
        additional_data={"new_phone": phone},
    )

    if success:
        # expires_in: the life of the code just stored (send_verification_sms keeps it for otp_expiry), so a page's
        # countdown reads it instead of keeping its own copy. The next code to this number waits for all of it
        # (sms_code_resend_wait), so resend_available_in is that same life.
        return success_response(
            data={
                "phone_masked": phone_masked,
                "expires_in": auth_service.otp_expiry,
                "resend_available_in": auth_service.otp_expiry,
            },
            message=get_translation("api.auth.otp_sent"),
        )
    else:
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/refresh", methods=["POST"])
@auth_bp.route("/refresh-token", methods=["POST"])  # Alias for backwards compatibility
@validate_json(["refresh_token"])
@handle_exceptions
@log_request
def refresh():
    """
    Refresh Access Token
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - refresh_token
          properties:
            refresh_token:
              type: string
              example: eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...
    responses:
      200:
        description: Token refreshed successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              $ref: '#/definitions/Tokens'
      401:
        description: Invalid refresh token
    """
    data = request.get_json()

    try:
        # Support both AuthService and TokenService for token refresh
        try:
            tokens = get_auth_service().refresh_token(data["refresh_token"])
        except AttributeError:
            from business_app.services.token_service import TokenService

            token_service = TokenService()
            tokens = token_service.refresh_access_token(data["refresh_token"])

        return success_response(data=tokens, message=get_translation("api.auth.token_invalid"))

    except UnauthorizedError as e:
        return unauthorized_response(message=e.message)
    except Exception as e:
        logger.error(f"Token refresh failed: {e}")
        return unauthorized_response(message=get_translation("api.auth.token_invalid"))


@auth_bp.route("/refresh-cookie", methods=["POST"])
# The httpOnly refresh cookie only, with its CSRF value in X-CSRF-TOKEN: a refresh token in an Authorization
# header would skip that CSRF check, so it never stands in for the cookie the handler renews.
@jwt_required(refresh=True, locations=["cookies"])
@handle_exceptions
def refresh_with_cookie():
    """
    Refresh Access Token using HttpOnly Cookie

    This is the Flask-JWT-Extended recommended approach for cookie-based auth.
    The refresh token is read from the httpOnly cookie, and the new access token goes through
    the one refresh rule (`TokenService.refresh_access_token`: the session cut-off, an active
    account, a live session, and the account's role claims) under its storefront rule, as customer
    pages renew it: only base.js calls this route, so it renews a customer's login only. A staff login
    (the admin UI signs in on the same cookie domain) gets the 401, and its cookies are left as they are.
    ---
    tags:
      - Authentication
    responses:
      200:
        description: Token refreshed successfully, new access token set in cookie
      401:
        description: Invalid or expired refresh token
    """
    from business_app.services.token_service import TokenService

    try:
        tokens = TokenService().refresh_access_token(
            request.cookies.get(current_app.config["JWT_REFRESH_COOKIE_NAME"]), storefront=True
        )
    except Exception:  # noqa: BLE001 - any refusal of the refresh rule (it logs why) is a 401
        return unauthorized_response(message=get_translation("api.auth.token_invalid"))

    response_obj, status_code = success_response(
        data={"refreshed": True}, message=get_translation("api.auth.token_refreshed_successfully")
    )
    set_access_cookies(response_obj, tokens["access_token"])

    logger.info("Token refreshed via cookie for user %s", get_jwt_identity())
    return response_obj, status_code


@auth_bp.route("/verify-email", methods=["POST"])
@validate_json(["token"])
@handle_exceptions
@log_request
def verify_email():
    """
    Verify Email Address
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - token
          properties:
            token:
              type: string
              example: abc123def456
    responses:
      200:
        description: Email verified successfully
      400:
        description: Invalid or expired token
    """
    data = request.get_json()

    success = get_auth_service().verify_email(data["token"])

    if success:
        return success_response(message=get_translation("api.auth.phone_verified"))
    else:
        return error_response(message=get_translation("api.auth.token_invalid"), status_code=400)


@auth_bp.route("/verify-phone", methods=["POST"])
@auth_bp.route("/verify-otp", methods=["POST"])  # Alias for backwards compatibility
@jwt_required()
@rate_limit("PHONE_VERIFY_RATE_LIMIT", 3600, per="user")  # per hour per account (the bot sends all from one address)
@validate_json(["otp"])
@handle_exceptions
@log_request
def verify_phone():
    """
    Verify Phone Number with OTP
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - otp
          properties:
            otp:
              type: string
              example: "123456"
    responses:
      200:
        description: Phone verified and updated successfully
      400:
        description: Invalid OTP or no pending phone number
      404:
        description: No pending phone verification found
      409:
        description: Phone number was verified by another account after the code was sent
    """
    data = request.get_json()

    # Identity always comes from the authenticated token — no body-supplied
    # user_id (removed IDOR: the legacy /verify-otp alias used to trust a
    # client-supplied user_id with no auth).
    user_id = get_jwt_identity()

    try:
        auth_service = get_auth_service()

        # Get pending phone number from Redis
        pending_phone_key = f"pending_phone:{user_id}"
        pending_phone = auth_service.redis_client.get(pending_phone_key)

        if not pending_phone:
            # Log suspicious activity
            from business_app.utils.audit_logger import audit_suspicious_activity

            audit_suspicious_activity(
                f"User {user_id} attempted phone verification without pending phone number",
                additional_data={"attempted_otp": data["otp"]},
            )
            return not_found_response(message=get_translation("error.not_found"))

        pending_phone = pending_phone.decode("utf-8")

        user = User.query.get(user_id)
        if not user:
            return not_found_response(message=get_translation("error.not_found"))
        old_phone = user.phone

        # Verify OTP; the pending number is saved to the account only here, and only
        # with a code that was sent to it (409 if another account verified it since)
        success = auth_service.verify_phone(user_id, data["otp"], phone=pending_phone)

        if success:
            # Remove pending phone from Redis
            auth_service.redis_client.delete(pending_phone_key)

            # Log successful phone update with audit trail
            from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

            audit_logger.log_event(
                event_type=AuditEventType.USER_UPDATED,
                action="phone_number_verified_and_updated",
                severity=AuditSeverity.HIGH,
                resource_type="user_phone",
                resource_id=str(user_id),
                description="Phone number successfully verified and updated",
                old_values={"phone": old_phone},
                new_values={"phone": user.phone, "phone_verified_at": user.phone_verified_at.isoformat()},
                success=True,
            )

            logger.info(
                f"Phone verified and updated successfully for user {user_id}: "
                f"{mask_phone_number(old_phone)} -> {mask_phone_number(user.phone)}"
            )
            return success_response(
                data={"phone": user.phone, "phone_verified": True},
                message=get_translation("api.auth.phone_verified"),
            )
        else:
            # Log failed verification attempt
            from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

            audit_logger.log_event(
                event_type=AuditEventType.SENSITIVE_DATA_ACCESS,
                action="phone_verification_failed",
                severity=AuditSeverity.MEDIUM,
                resource_type="user_phone",
                resource_id=str(user_id),
                description="Failed phone verification attempt",
                additional_data={"pending_phone": pending_phone, "provided_otp": data["otp"]},
                success=False,
                error_message="Invalid OTP provided",
            )

            logger.warning(f"Invalid OTP provided for user {user_id}")
            return error_response(message=get_translation("api.auth.invalid_credentials"), status_code=400)

    except ConflictError as e:
        return conflict_response(message=e.message)
    except Exception as e:
        logger.error(f"Error in verify phone/OTP: {e}")
        # Log system error
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

        audit_logger.log_event(
            event_type=AuditEventType.SYSTEM_MAINTENANCE,
            action="phone_verification_system_error",
            severity=AuditSeverity.HIGH,
            resource_type="user_phone",
            resource_id=str(user_id),
            description="System error during phone verification",
            success=False,
            error_message=str(e),
        )
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/resend-email-verification", methods=["POST"])
@jwt_required()
@rate_limit("VERIFICATION_RESEND_RATE_LIMIT", 3600)  # per hour per address
@handle_exceptions
@log_request
def resend_email_verification():
    """
    Resend Email Verification
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: Verification email sent
    """
    user_id = get_jwt_identity()

    get_auth_service().send_verification_email(user_id)

    return success_response(message=get_translation("success.sent"))


@auth_bp.route("/resend-sms-verification", methods=["POST"])
@jwt_required()
@rate_limit("VERIFICATION_RESEND_RATE_LIMIT", 3600)  # per hour per address
@handle_exceptions
@log_request
def resend_sms_verification():
    """
    Resend SMS Verification
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: Verification SMS sent
      429:
        description: >
          The code already sent to that number is still valid (data.error_code RESEND_COOLDOWN; data.expires_in and
          data.resend_available_in are its seconds left; it stays the code to enter), or the per-address rate limit
      500:
        description: No code could be sent
    """
    user_id = get_jwt_identity()
    auth_service = get_auth_service()

    # While a number change is pending the account still holds the old number, and only
    # a code sent to the new one can verify it, so the resend goes there
    pending_phone = auth_service.redis_client.get(f"pending_phone:{user_id}")
    try:
        sent = auth_service.send_phone_verification_code(
            user_id, pending_phone.decode("utf-8") if pending_phone else None
        )
    except SmsCodeStillValid as still_valid:
        return _code_still_valid_response(still_valid)

    if not sent:
        return internal_error_response(message=get_translation("error.server_error"))
    return success_response(message=get_translation("success.sent"))


@auth_bp.route("/forgot-password", methods=["POST"])
@rate_limit("PASSWORD_RESET_RATE_LIMIT", 3600)  # per hour per address
@validate_json(["identifier"])
@handle_exceptions
@log_request
def forgot_password():
    """
    Request Password Reset
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - identifier
          properties:
            identifier:
              type: string
              description: Email (any case) or phone number in any common format (+998 90 123 45 67, 8 90 123 45 67)
              example: user@example.com
    responses:
      200:
        description: Password reset email sent (always returns success)
    """
    data = request.get_json()

    # Always return success to prevent email enumeration
    get_auth_service().request_password_reset(data["identifier"].strip())

    return success_response(message=get_translation("success.sent"))


# No CSRF guard: the caller is logged out, and the emailed one-time token in the body is
# the only credential. No cookie authenticates this request, so there is nothing to forge.
@auth_bp.route("/reset-password", methods=["POST"])
@validate_json(["token", "new_password"])
@handle_exceptions
@log_request
def reset_password():
    """
    Reset Password
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - token
            - new_password
          properties:
            token:
              type: string
              example: abc123def456
            new_password:
              type: string
              description: At least PASSWORD_MIN_LENGTH characters (Settings > Security)
              example: NewSecurePass123
    responses:
      200:
        description: Password reset successfully
      400:
        description: Invalid token or weak password
    """
    data = request.get_json()

    try:
        success = get_auth_service().reset_password(data["token"], data["new_password"])

        if success:
            return success_response(message=get_translation("success.updated"))
        else:
            return error_response(message=get_translation("api.auth.token_invalid"), status_code=400)

    except ValidationError as e:
        return error_response(message=e.message, errors=e.details, status_code=400)


@auth_bp.route("/change-password", methods=["POST"])
@jwt_required()  # cookie requests are CSRF-checked here (JWT_COOKIE_CSRF_PROTECT)
@validate_json(["current_password", "new_password"])
@handle_exceptions
@log_request
def change_password():
    """
    Change Password
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - current_password
            - new_password
          properties:
            current_password:
              type: string
              example: CurrentPass123
            new_password:
              type: string
              description: At least PASSWORD_MIN_LENGTH characters (Settings > Security)
              example: NewSecurePass123
    responses:
      200:
        description: Password changed successfully
      400:
        description: Invalid current password or weak new password
      401:
        description: Current password incorrect
    """
    data = request.get_json()
    user_id = get_jwt_identity()

    try:
        success = get_auth_service().change_password(user_id, data["current_password"], data["new_password"])

        if success:
            return success_response(message=get_translation("success.updated"))
        else:
            return error_response(message=get_translation("error.server_error"), status_code=400)

    except ValidationError as e:
        return error_response(message=e.message, errors=e.details, status_code=400)
    except UnauthorizedError as e:
        return unauthorized_response(message=e.message)


@auth_bp.route("/profile", methods=["GET"])
@jwt_required()
@handle_exceptions
def get_profile():
    """
    Get User Profile
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: User profile retrieved successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              $ref: '#/definitions/UserProfile'
    """
    user_id = get_jwt_identity()
    return success_response(data=get_auth_service().get_user_profile_data(user_id))


@auth_bp.route("/permissions", methods=["GET"])
@jwt_required()
@handle_exceptions
def get_permissions():
    """
    Get User Permissions
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: User permissions retrieved successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              type: object
              additionalProperties:
                type: boolean
    """
    user_id = get_jwt_identity()
    permissions = get_auth_service().get_user_permissions(user_id)

    return success_response(data=permissions)


@auth_bp.route("/addresses", methods=["GET"])
@jwt_required()
@handle_exceptions
def get_user_addresses():
    """
    Get User Addresses
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: >-
          User addresses retrieved successfully. Each row is an Address plus `pin_move_refusal`: why the customer
          may not move this address's pin (`WITH_DRIVER`, `SHARED_PLACE` or `OUTLET`), else null.
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              type: object
              properties:
                addresses:
                  type: array
                  items:
                    type: object
                    properties:
                      pin_move_refusal:
                        type: string
                        nullable: true
                        enum: [WITH_DRIVER, SHARED_PLACE, OUTLET]
    """
    user_id = get_jwt_identity()
    addresses = get_auth_service().get_user_addresses(user_id)
    refusals = pin_move_refusals(user_id)

    return success_response(
        data={
            "addresses": [
                {**row, "pin_move_refusal": refusals.get(row["id"])} for row in address_payloads(user_id, addresses)
            ]
        }
    )


@auth_bp.route("/addresses", methods=["POST"])
@jwt_required()
@validate_json(["title"])
@handle_exceptions
def add_user_address():
    """
    Add User Address
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - title
          properties:
            title:
              type: string
              example: Home
            full_address:
              type: string
              example: Chilonzor 9-kvartal, 14-uy, Tashkent
            street_address:
              type: string
              example: Chilonzor 9-kvartal
            city:
              type: string
              example: Tashkent
            district:
              type: string
              example: chilanzar
            postal_code:
              type: string
              example: 100000
            latitude:
              type: number
              example: 41.2995
            longitude:
              type: number
              example: 69.2401
            is_default:
              type: boolean
              example: false
            is_business:
              type: boolean
              example: false
            delivery_instructions:
              type: string
              example: Ring bell twice
            landmark:
              type: string
              example: Near Metro Station
            floor_number:
              type: string
              example: "3"
            apartment_number:
              type: string
              example: "14"
            confirm_duplicate:
              type: boolean
              description: >-
                Only a JSON `true` confirms that the point is a new place although a saved address is within the
                duplicate radius. Never stored; it never bypasses the delivery-zone check.
            point_source:
              type: string
              enum: [map_pin, gps, search, typed]
              description: >-
                How the point was chosen. Only `map_pin` and `gps` may be offered a move of the nearest saved
                address in the 409. Never stored.
    responses:
      201:
        description: >-
          Address added successfully. `data.address` is the saved address (definitions/Address), with
          `display_label`: its title, else its full_address.
        schema:
          type: object
          properties:
            data:
              type: object
              properties:
                address:
                  $ref: '#/definitions/Address'
      400:
        description: Validation error (including the delivery-zone refusal)
      409:
        description: >-
          `ADDRESS_POSSIBLE_DUPLICATE`: a saved address of the customer is within the duplicate radius.
          `details` = `{move_address_id: int|null, candidates: [Address + distance_m]}`; resend with
          `confirm_duplicate: true` to save it as a new place.
    """
    user_id = get_jwt_identity()
    data = request.get_json()
    confirm_duplicate = take_confirm_flag(data)
    point_source = take_point_source(data)
    address = get_auth_service().add_user_address(
        user_id, data, confirm_duplicate=confirm_duplicate, point_source=point_source
    )

    return created_response(
        data={"address": address_payloads(user_id, [address])[0]}, message=get_translation("address_added_successfully")
    )


@auth_bp.route("/addresses/<int:address_id>", methods=["PUT", "PATCH"])
@jwt_required()
@validate_json(required_fields=None)  # Remove required fields for partial updates
@handle_exceptions
def update_user_address(address_id):
    """
    Update User Address (Full or Partial)
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: path
        name: address_id
        type: integer
        required: true
        description: Address ID to update
      - in: body
        name: body
        required: true
        description: Address fields to update (partial updates supported)
        schema:
          type: object
          properties:
            title:
              type: string
              example: Work Office
              description: Address title/name
            full_address:
              type: string
              example: 456 Business Blvd
              description: Complete address text
            street_address:
              type: string
              example: 456 Business Blvd
              description: Street address
            city:
              type: string
              example: Tashkent
              description: City name
            district:
              type: string
              example: Mirobod
              description: District/area name
            postal_code:
              type: string
              example: 100000
              description: Postal/ZIP code
            latitude:
              type: number
              example: 41.2995
              description: GPS latitude
            longitude:
              type: number
              example: 69.2401
              description: GPS longitude
            delivery_instructions:
              type: string
              example: Reception on ground floor
              description: Special delivery instructions
            confirm_duplicate:
              type: boolean
              description: >-
                Only a JSON `true` confirms a pin that lands within the duplicate radius of another saved
                address. Never stored; it never bypasses the zone check or a pin rule.
    responses:
      200:
        description: Address updated successfully
      404:
        description: Address not found
      400:
        description: >-
          Validation error. A pin change can be refused with `ADDRESS_PIN_WITH_DRIVER` (details `reason`,
          `order_number`), `ADDRESS_PIN_SHARED_PLACE`, `ADDRESS_PIN_OUTLET` or `ADDRESS_MOVE_TOO_FAR`
          (details `reason`). A body without a new point never changes the stored pin.
      409:
        description: >-
          `ADDRESS_POSSIBLE_DUPLICATE`: the new pin is within the duplicate radius of another saved address
          (`details.move_address_id` is null on an edit).
    """
    user_id = get_jwt_identity()
    data = request.get_json()

    confirm_duplicate = take_confirm_flag(data)
    take_point_source(data)  # an edit never offers a move; the flag is only dropped, never stored
    address = get_auth_service().update_user_address(user_id, address_id, data, confirm_duplicate=confirm_duplicate)

    return success_response(
        data={"address": address_payloads(user_id, [address])[0]},
        message=get_translation("api.auth.address_updated_successfully"),
    )


@auth_bp.route("/addresses/<int:address_id>/move", methods=["POST"])
@jwt_required()
@validate_json(required_fields=None)
@handle_exceptions
def move_user_address(address_id):
    """
    Move a Saved Address to a Placed Pin
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    description: >-
      The saved address takes the pin the customer placed and keeps its id, so its orders, subscription and bottle
      count stay attached. The bot sends only the pin; the website sends its wizard payload. Open orders to the
      address are redirected and the driver holding the stop is told.
    parameters:
      - in: path
        name: address_id
        type: integer
        required: true
        description: The customer's saved address to move
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - latitude
            - longitude
            - point_source
          properties:
            latitude:
              type: number
              example: 41.3115
            longitude:
              type: number
              example: 69.2797
            point_source:
              type: string
              enum: [map_pin, gps, search, typed]
              description: >-
                How the point was chosen. Only `map_pin` and `gps` (a point the customer placed, not a district or
                city-centre fallback) may move an address. Never stored.
            full_address:
              type: string
              description: Replaces the saved line when non-empty; a move never clears it.
            street_address:
              type: string
              description: Replaces the saved one when non-empty.
            district:
              type: string
              description: Replaces the saved one when non-empty.
            apartment_number:
              type: string
              description: Fills the saved one only when it is empty.
            floor_number:
              type: string
              description: Fills the saved one only when it is empty.
            delivery_instructions:
              type: string
              description: Fills the saved one only when it is empty.
            landmark:
              type: string
              description: Fills the saved one only when it is empty.
            confirm_duplicate:
              type: boolean
              description: >-
                Only a JSON `true` confirms a pin that lands within the duplicate radius of another saved address.
                Never stored; it never bypasses the zone check or a pin rule.
    responses:
      200:
        description: >-
          Address moved. `data.address` is the saved address (definitions/Address); `title`, `is_default`,
          `is_business`, `city` and `country` never change.
        schema:
          type: object
          properties:
            data:
              type: object
              properties:
                address:
                  $ref: '#/definitions/Address'
      400:
        description: >-
          Validation error. `ADDRESS_MOVE_NEEDS_PIN`: the body carries no placed pin. The pin rules:
          `ADDRESS_PIN_WITH_DRIVER` (details `reason`, `order_number`), `ADDRESS_PIN_SHARED_PLACE`,
          `ADDRESS_PIN_OUTLET` or `ADDRESS_MOVE_TOO_FAR` (details `reason`). Also the delivery-zone refusal.
      404:
        description: Address not found (not the customer's, or deleted)
      409:
        description: >-
          `ADDRESS_POSSIBLE_DUPLICATE`: the new pin is within the duplicate radius of another saved address
          (`details.move_address_id` is null on a move); resend with `confirm_duplicate: true`.
    """
    user_id = get_jwt_identity()
    data = request.get_json()
    confirm_duplicate = take_confirm_flag(data)
    point_source = take_point_source(data)
    address = get_auth_service().move_user_address(
        user_id, address_id, data, point_source=point_source, confirm_duplicate=confirm_duplicate
    )

    return success_response(
        data={"address": address_payloads(user_id, [address])[0]},
        message=get_translation("api.auth.address_updated_successfully"),
    )


@auth_bp.route("/addresses/<int:address_id>", methods=["DELETE"])
@jwt_required()
@handle_exceptions
def delete_user_address(address_id):
    """
    Delete User Address
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: path
        name: address_id
        type: integer
        required: true
        description: Address ID to delete
    responses:
      200:
        description: Address deleted successfully
      404:
        description: Address not found
      400:
        description: Cannot delete default address with other addresses present
    """
    user_id = get_jwt_identity()
    get_auth_service().delete_user_address(user_id, address_id)

    return success_response(message=get_translation("success.deleted"))


@auth_bp.route("/addresses/<int:address_id>/set-default", methods=["PATCH"])
@jwt_required()
@handle_exceptions
def set_default_address(address_id):
    """
    Set Address as Default
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: path
        name: address_id
        type: integer
        required: true
        description: Address ID to set as default
    responses:
      200:
        description: Address set as default successfully
      404:
        description: Address not found
    """
    user_id = get_jwt_identity()
    address = get_auth_service().set_default_user_address(user_id, address_id)

    return success_response(
        data={"address": address_payloads(user_id, [address])[0]}, message=get_translation("success.updated")
    )


@auth_bp.route("/profile", methods=["PUT"])
@jwt_required()
@handle_exceptions
def update_profile():
    """
    Update User Profile
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        schema:
          type: object
          properties:
            first_name:
              type: string
              example: John
            last_name:
              type: string
              example: Doe
            full_name:
              type: string
              example: John Doe
            phone:
              type: string
              example: +998901234567
            date_of_birth:
              type: string
              format: date
              example: 1990-01-01
            gender:
              type: string
              enum: [male, female]
              example: male
            preferred_language:
              type: string
              example: en
    responses:
      200:
        description: Profile updated successfully
      400:
        description: Validation error
    """
    user_id = get_jwt_identity()
    data = request.get_json() or {}
    result = get_auth_service().update_user_profile_data(user_id, data)
    user_data = result["user"]

    # Add warning if phone update was attempted
    if result["phone_update_attempted"]:
        current_phone = user_data.get("phone")
        # Log attempt to update phone through profile endpoint
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

        audit_logger.log_event(
            event_type=AuditEventType.SENSITIVE_DATA_ACCESS,
            action="phone_update_blocked_profile_endpoint",
            severity=AuditSeverity.MEDIUM,
            resource_type="user_phone",
            resource_id=str(user_id),
            description="Blocked attempt to update phone number through profile endpoint",
            additional_data={"attempted_phone": data.get("phone"), "current_phone": current_phone},
            success=False,
            error_message="Phone number updates must be done through verification process",
        )
        logger.warning(f"User {user_id} attempted to update phone directly through profile endpoint")
        user_data["phone_change_instructions"] = get_translation("use_change_phone_endpoint")
        return success_response(
            data={"user": user_data, "warning": get_translation("error.forbidden")},
            message=get_translation("success.updated"),
        )

    return success_response(data={"user": user_data}, message=get_translation("profile_updated_successfully"))


@auth_bp.route("/change-phone", methods=["POST"])
@jwt_required()
@validate_json(["new_phone"])
@rate_limit("PHONE_CHANGE_RATE_LIMIT", 3600)  # per hour per address
@handle_exceptions
@log_request
def change_phone():
    """
    Request Phone Number Change with Verification
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - new_phone
          properties:
            new_phone:
              type: string
              example: +998901234567
              description: New phone number to verify and set
    responses:
      200:
        description: OTP sent to new phone number
      400:
        description: Invalid phone number format
      409:
        description: Phone number already in use
      429:
        description: >
          The code already sent to this number is still valid (data.error_code RESEND_COOLDOWN, as /auth/send-otp),
          or too many phone change requests
    """
    data = request.get_json()
    new_phone = data.get("new_phone")
    user_id = get_jwt_identity()

    if not new_phone:
        return validation_error_response(errors=[get_translation("error.validation.invalid_phone")])

    if phone_validator(new_phone):
        return validation_error_response(errors=[get_translation("error.validation.invalid_phone")])

    user = User.query.get(user_id)
    if not user:
        return not_found_response(message=get_translation("error.not_found"))

    # Check if it's the same as current phone
    if user.phone == new_phone:
        return error_response(message=get_translation("error.forbidden"), status_code=400)

    # Check if phone number is already in use by another user
    auth_service = get_auth_service()
    existing_user = auth_service.find_phone_holder(new_phone, exclude_user_id=user_id, skip_inactive=True)

    if existing_user:
        # Log suspicious activity
        from business_app.utils.audit_logger import audit_suspicious_activity

        audit_suspicious_activity(
            f"User {user_id} attempted to change to phone {new_phone} already in use by user {existing_user.id}",
            additional_data={"target_phone": new_phone, "existing_user_id": existing_user.id},
        )
        return error_response(message=get_translation("api.auth.email_already_exists"), status_code=409)

    # Hold the new number until its code is entered (PENDING_PHONE_TTL_SECONDS)
    pending_seconds = auth_service.hold_pending_phone(user_id, new_phone)

    # As /send-otp: a number whose code is still valid gets no new one, and that code stays the one to enter
    try:
        success = auth_service.send_phone_verification_code(user_id, new_phone)
    except SmsCodeStillValid as still_valid:
        return _code_still_valid_response(still_valid, _mask_phone(new_phone))

    # Log phone change request with audit
    from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

    audit_logger.log_event(
        event_type=AuditEventType.USER_UPDATED,
        action="phone_change_requested",
        severity=AuditSeverity.HIGH,
        resource_type="user_phone",
        resource_id=str(user_id),
        description=f"Phone change requested from {user.phone} to {new_phone}",
        old_values={"phone": user.phone},
        new_values={"pending_phone": new_phone},
        additional_data={"current_phone": user.phone, "requested_phone": new_phone, "request_ip": request.remote_addr},
    )

    if success:
        return success_response(
            data={
                "current_phone": user.phone,
                "new_phone_masked": _mask_phone(new_phone),
                "expires_in": pending_seconds,
            },
            message=get_translation("success.sent"),
        )
    else:
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/cancel-phone-change", methods=["POST"])
@jwt_required()
@handle_exceptions
@log_request
def cancel_phone_change():
    """
    Cancel Pending Phone Number Change
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    responses:
      200:
        description: Phone change request cancelled
      404:
        description: No pending phone change found
    """
    user_id = get_jwt_identity()
    auth_service = get_auth_service()

    # Check if there's a pending phone change
    pending_phone_key = f"pending_phone:{user_id}"
    pending_phone = auth_service.redis_client.get(pending_phone_key)

    if not pending_phone:
        return not_found_response(message=get_translation("error.not_found"))

    pending_phone = pending_phone.decode("utf-8")

    # Remove pending phone change
    auth_service.redis_client.delete(pending_phone_key)

    # Log cancellation with audit
    from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

    audit_logger.log_event(
        event_type=AuditEventType.USER_UPDATED,
        action="phone_change_cancelled",
        severity=AuditSeverity.MEDIUM,
        resource_type="user_phone",
        resource_id=str(user_id),
        description=f"Phone change to {pending_phone} was cancelled by user",
        additional_data={"cancelled_phone": pending_phone},
    )

    return success_response(message=get_translation("success.deleted"))


@auth_bp.route("/telegram-link", methods=["POST"])
@jwt_required()
@rate_limit("TELEGRAM_LINK_RATE_LIMIT", 600, per="user")  # per 10 minutes per account
@handle_exceptions
def request_telegram_link():
    """
    Issue a One-Time Link that Connects This Account to the Telegram Bot
    ---
    tags:
      - Authentication
    security:
      - Bearer: []
    parameters:
      - in: query
        name: lang
        type: string
        enum: [en, uz, ru]
        required: false
        description: The page's language. The bot shows its confirm card in it and saves it on confirm.
    responses:
      200:
        description: A deep link to the bot, valid once for expires_in seconds; it replaces any earlier link
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              type: object
              properties:
                telegram_link:
                  type: string
                  example: https://t.me/aqua_element_bot?start=web_<token>
                expires_in:
                  type: integer
                  example: 600
      401:
        description: Not logged in
      409:
        description: TELEGRAM_LINK_NOT_AVAILABLE (Telegram already connected, staff, or an account that may not sign in)
      429:
        description: Rate limit exceeded
      503:
        description: TELEGRAM_LINK_STORE_UNAVAILABLE (the link store is down; no link is issued)
    """
    from business_app.services.customer_telegram_link_service import CustomerTelegramLinkService
    from business_app.utils.helpers import get_current_language

    return success_response(
        data=CustomerTelegramLinkService.issue_link(int(get_jwt_identity()), language=get_current_language())
    )


@auth_bp.route("/telegram-login", methods=["POST"])
@verify_webhook_signature()
@rate_limit_by_telegram_id("BOT_LOGIN_RATE_LIMIT", 3600)  # per hour PER TELEGRAM USER (not shared IP)
@validate_json(["telegram_id"])
@handle_exceptions
@log_request
def telegram_login():
    """
    Telegram Bot Authentication
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - telegram_id
          properties:
            telegram_id:
              type: integer
              example: 123456789
            username:
              type: string
              example: john_doe
            first_name:
              type: string
              example: John
            last_name:
              type: string
              example: Doe
    responses:
      200:
        description: Authentication successful
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            data:
              type: object
              properties:
                access_token:
                  type: string
                user:
                  $ref: '#/definitions/User'
      401:
        description: User not found or not registered
    """
    logger.info("=== TELEGRAM LOGIN API ENDPOINT CALLED ===")
    data = request.get_json()
    telegram_id = data["telegram_id"]

    logger.info(f"Telegram login request for user: {telegram_id}")
    logger.info(
        "Request data: telegram_id=%s, profile fields sent: %s",
        telegram_id,
        ", ".join(field for field in ("username", "first_name", "last_name") if data.get(field)) or "none",
    )

    try:
        # Try to authenticate existing telegram user
        logger.info("Calling auth service to authenticate telegram user")
        user, tokens = get_auth_service().authenticate_telegram_user(
            telegram_id=telegram_id,
            username=data.get("username"),
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
        )
        logger.info(f"Authentication successful for user: {user.id}")

        logger.info(f"Returning successful response for user: {user.id}")
        logger.info("=== TELEGRAM LOGIN API SUCCESS ===")
        return success_response(
            data={
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "user": {
                    "id": user.id,
                    "telegram_id": user.telegram_id,
                    "email": user.email,
                    "phone": user.phone,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "role": user.role.value if hasattr(user.role, "value") else user.role,
                    "status": user.status.value if hasattr(user.status, "value") else user.status,
                    "is_verified": user.is_verified,
                    "is_premium": user.is_premium,
                },
            }
        )

    except UnauthorizedError as e:
        logger.error(f"Unauthorized error during telegram login: {e}")
        # User not found - create a temporary guest user or return specific error
        return error_response(
            message=get_translation("api.auth.unauthorized"),
            data={"telegram_id": telegram_id, "registration_required": True, "error_code": "USER_NOT_REGISTERED"},
            status_code=401,
        )
    except Exception as e:
        logger.error(f"Unexpected error during telegram login: {e}")
        logger.error(f"Exception type: {type(e)}")
        import traceback

        logger.error(f"Traceback: {traceback.format_exc()}")
        logger.error("=== TELEGRAM LOGIN API ERROR ===")

        return internal_error_response(message=get_translation("api.auth.invalid_credentials"))


@auth_bp.route("/telegram-register", methods=["POST"])
@verify_webhook_signature()
@rate_limit_by_telegram_id("BOT_SIGNUP_RATE_LIMIT", 3600)  # per hour PER TELEGRAM USER (not shared container IP)
@validate_json(["telegram_id"])
@handle_exceptions
@log_request
def telegram_register():
    """
    Telegram Bot User Registration (Unified Table)
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - telegram_id
          properties:
            telegram_id:
              type: integer
              example: 123456789
            username:
              type: string
              example: john_doe
            first_name:
              type: string
              example: John
            last_name:
              type: string
              example: Doe
            language_code:
              type: string
              example: en
    responses:
      201:
        description: Telegram user registered successfully in unified table
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Registration successful
            data:
              type: object
              properties:
                user:
                  $ref: '#/definitions/User'
                tokens:
                  $ref: '#/definitions/Tokens'
      409:
        description: User already exists
    """
    logger.info("=== TELEGRAM REGISTER API ENDPOINT CALLED (UNIFIED TABLE) ===")
    data = request.get_json()
    telegram_id = data["telegram_id"]

    logger.info(f"Telegram registration request for user: {telegram_id}")

    try:
        # Check if user already exists in unified table
        existing_user = User.query.filter_by(telegram_id=str(telegram_id)).first()

        if existing_user:
            logger.info(f"User already exists with telegram_id: {telegram_id}")
            # Return login response instead of error
            from business_app.services.token_service import TokenService

            token_service = TokenService()
            tokens = token_service.generate_tokens(existing_user)

            # Check for cross-platform linking opportunities
            from business_app.services.cross_platform_sync_service import cross_platform_sync_service

            sync_suggestions = cross_platform_sync_service.suggest_account_linking(existing_user)
            platform_status = cross_platform_sync_service.get_user_platform_status(existing_user)

            return success_response(
                data={
                    "user": existing_user.to_dict(),
                    "tokens": tokens,
                    "platform_status": platform_status,
                    "linking_suggestions": sync_suggestions,
                },
                message=get_translation("api.auth.email_already_exists"),
            )

        # Check for potential account matches before creating new user
        from business_app.services.cross_platform_sync_service import cross_platform_sync_service

        # Look for existing accounts with matching phone (if provided)
        potential_matches = []
        if data.get("phone"):
            potential_matches = cross_platform_sync_service.find_potential_matches(phone=data["phone"])

        # If matches found, suggest linking instead of creating new account
        if potential_matches:
            logger.info(f"Found {len(potential_matches)} potential account matches for telegram registration")
            return error_response(
                message=get_translation("api.auth.email_already_exists"),
                data={
                    "error_code": "ACCOUNT_MATCH_FOUND",
                    "potential_matches": [
                        {
                            "user_id": match.id,
                            "email": match.email,
                            "name": f"{match.first_name} {match.last_name}".strip(),
                            "registration_source": match.registration_source,
                            "has_telegram": bool(match.telegram_id),
                        }
                        for match in potential_matches[:3]  # Limit to 3 suggestions
                    ],
                },
                status_code=409,
            )

        # Create the new telegram user via the service layer — the single source
        # for telegram signup side effects (welcome bonus + referral + tokens), so
        # this path can't drift from the web/phone registration paths.
        logger.info("Creating new telegram user via auth service...")
        user, tokens = get_auth_service().register_telegram_user(data)

        return created_response(
            data={"user": user.to_dict(), "tokens": tokens}, message=get_translation("api.auth.registration_successful")
        )

    except Exception as e:
        logger.error(f"Unexpected error during telegram registration: {e}")
        import traceback

        logger.error(f"Traceback: {traceback.format_exc()}")
        db.session.rollback()

        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/check-phone-availability", methods=["POST"])
@verify_webhook_signature()
@rate_limit_by_telegram_id("BOT_SIGNUP_RATE_LIMIT", 3600)  # per hour per telegram user
@validate_json(["phone", "telegram_id"])
@handle_exceptions
@log_request
def check_phone_availability():
    """
    Check Phone Number Availability for Telegram Registration
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
            - telegram_id
          properties:
            phone:
              type: string
              example: +998901234567
            telegram_id:
              type: integer
              example: 123456789
    responses:
      200:
        description: Phone availability status
        schema:
          type: object
          properties:
            available:
              type: boolean
            can_link:
              type: boolean
            existing_user_masked:
              type: string
    """
    data = request.get_json()

    # Validate + normalize at the boundary so an un-normalizable phone is
    # rejected with a clean 400 instead of reaching the service and degrading
    # into a filter_by(phone=None) collision (200 with available:false).
    # Service-layer guards remain as defense-in-depth.
    from business_app.utils.validators import validate_uzbekistan_phone

    is_valid, error_msg, normalized = validate_uzbekistan_phone(data["phone"])
    if not is_valid:
        raise ValidationError(error_msg)
    data["phone"] = normalized

    availability = get_auth_service().check_phone_availability_for_telegram(
        phone=data["phone"],
        telegram_id=str(data["telegram_id"]),
    )

    if availability["available"]:
        return success_response(data=availability, message=get_translation("api.auth.phone_available"))

    return success_response(data=availability, message=get_translation("api.auth.phone_already_registered"))


@auth_bp.route("/link-phone-account/send-otp", methods=["POST"])
@verify_webhook_signature()
@rate_limit_by_telegram_id("BOT_PHONE_LINK_CODE_RATE_LIMIT", 3600)  # per hour per telegram user
@validate_json(["phone", "telegram_id"])
@handle_exceptions
@log_request
def link_phone_send_otp():
    """
    Send OTP to Phone for Account Linking
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - phone
            - telegram_id
          properties:
            phone:
              type: string
              example: +998901234567
            telegram_id:
              type: integer
              example: 123456789
    responses:
      200:
        description: OTP sent successfully
      400:
        description: Cannot link - phone not found or already linked
    """
    data = request.get_json()

    # Validate + normalize at the boundary (defense-in-depth on top of the
    # service-layer None-guard) so an un-normalizable phone fails fast with 400.
    from business_app.utils.validators import validate_uzbekistan_phone

    is_valid, error_msg, normalized = validate_uzbekistan_phone(data["phone"])
    if not is_valid:
        raise ValidationError(error_msg)
    data["phone"] = normalized

    otp_result = get_auth_service().send_phone_link_otp(
        phone=data["phone"],
        telegram_id=str(data["telegram_id"]),
    )
    logger.info(
        "OTP sent for account linking: telegram_user=%s, to %s",
        data.get("telegram_id"),
        mask_phone_number(data.get("phone")),
    )
    return success_response(data=otp_result, message=get_translation("api.auth.otp_sent_success"))


@auth_bp.route("/link-phone-account/verify", methods=["POST"])
@verify_webhook_signature()
@rate_limit_by_telegram_id("BOT_PHONE_LINK_VERIFY_RATE_LIMIT", 3600)  # per hour per telegram user
@validate_json(["telegram_id", "otp"])
@handle_exceptions
@log_request
def link_phone_verify():
    """
    Verify OTP and Link Accounts
    ---
    tags:
      - Authentication
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - telegram_id
            - otp
          properties:
            telegram_id:
              type: integer
              example: 123456789
            otp:
              type: string
              example: "123456"
    responses:
      200:
        description: Accounts linked successfully
      400:
        description: Invalid OTP or no pending link request
    """
    data = request.get_json()
    link_result = get_auth_service().verify_phone_link_and_merge_accounts(
        telegram_id=str(data["telegram_id"]),
        otp=data["otp"],
    )
    logger.info("Successfully linked accounts: telegram_id=%s", data.get("telegram_id"))

    return success_response(
        data={"user": link_result["user"].to_dict(), "tokens": link_result["tokens"], "linked": link_result["linked"]},
        message=get_translation("api.auth.accounts_linked_successfully"),
    )


@auth_bp.route("/admin/create-user", methods=["POST"])
@rate_limit("STAFF_CREATE_USER_RATE_LIMIT", 3600)  # per hour per address
@validate_json(["email", "password", "first_name", "last_name", "role"])
@swag_from(
    {
        "tags": ["Admin"],
        "description": "Create a new user (admin only)",
        "security": [{"Bearer": []}],
        "parameters": [
            {
                "name": "body",
                "in": "body",
                "required": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "email": {"type": "string", "example": "admin@aqua-element.uz"},
                        "password": {"type": "string", "example": "SecurePassword123"},
                        "first_name": {"type": "string", "example": "John"},
                        "last_name": {"type": "string", "example": "Admin"},
                        "role": {
                            "type": "string",
                            "enum": ["admin", "manager", "operator", "delivery_driver", "sales_agent"],
                            "example": "admin",
                        },
                        "phone": {"type": "string", "example": "+998901234567"},
                    },
                    "required": ["email", "password", "first_name", "last_name", "role"],
                },
            }
        ],
        "responses": {
            "201": {
                "description": "User created successfully",
                "schema": {
                    "type": "object",
                    "properties": {
                        "success": {"type": "boolean", "example": True},
                        "message": {"type": "string", "example": "User created successfully"},
                        "user": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "email": {"type": "string"},
                                "role": {"type": "string"},
                                "status": {"type": "string"},
                            },
                        },
                    },
                },
            },
            "400": {"description": "Validation error"},
            "403": {"description": "Insufficient permissions"},
            "409": {"description": "User already exists"},
        },
    }
)
def admin_create_user():
    """Create a new user (admin only)"""
    from business_app.middleware.auth_middleware import admin_required
    from flask_jwt_extended import jwt_required

    # Apply decorators manually since we're inside the function
    @jwt_required()
    @admin_required
    def _create_user():
        try:
            data = request.get_json()

            # Validate role
            valid_roles = [
                UserRole.ADMIN.value,
                UserRole.MANAGER.value,
                UserRole.OPERATOR.value,
                UserRole.DELIVERY_DRIVER.value,
                UserRole.SALES_AGENT.value,
            ]
            if data["role"] not in valid_roles:
                return {"success": False, "message": f'Invalid role. Must be one of: {", ".join(valid_roles)}'}, 400

            # Create user using auth service
            auth_service = get_auth_service()

            try:
                if data["role"] == UserRole.ADMIN.value:
                    user = auth_service.create_admin_user(
                        phone=data["phone"],
                        email=data["email"],
                        password=data["password"],
                        first_name=data["first_name"],
                        last_name=data["last_name"],
                    )
                else:
                    # Create regular user with specified role
                    user, tokens = auth_service.register_user(
                        email=data["email"],
                        password=data["password"],
                        phone=data.get("phone", ""),
                        first_name=data["first_name"],
                        last_name=data["last_name"],
                        role=data["role"],
                        status="active",
                        email_verified_at=datetime.now(timezone.utc),
                        is_verified=True,
                    )

                logger.info(f"Admin created new user {user.id} with role {user.role}")

                return {
                    "success": True,
                    "message": "User created successfully",
                    "user": {
                        "id": user.id,
                        "email": user.email,
                        "first_name": user.first_name,
                        "last_name": user.last_name,
                        "role": user.role.value if hasattr(user.role, "value") else user.role,
                        "status": user.status.value if hasattr(user.status, "value") else user.status,
                        "created_at": user.created_at.isoformat() if user.created_at else None,
                    },
                }, 201

            except ConflictError as e:
                return {"success": False, "message": str(e)}, 409
            except ValidationError as e:
                return {"success": False, "message": str(e), "errors": e.details}, 400

        except Exception as e:
            logger.error(f"Error in admin create user: {e}")
            return {"success": False, "message": get_translation("error.server_error")}, 500

    return _create_user()


@auth_bp.route("/admin/users", methods=["GET"])
@swag_from(
    {
        "tags": ["Admin"],
        "description": "Get list of all users (admin/manager only)",
        "security": [{"Bearer": []}],
        "parameters": [
            {"name": "page", "in": "query", "type": "integer", "default": 1, "description": "Page number"},
            {"name": "per_page", "in": "query", "type": "integer", "default": 20, "description": "Items per page"},
            {"name": "role", "in": "query", "type": "string", "description": "Filter by role"},
            {"name": "status", "in": "query", "type": "string", "description": "Filter by status"},
        ],
        "responses": {
            "200": {
                "description": "Users retrieved successfully",
                "schema": {
                    "type": "object",
                    "properties": {
                        "success": {"type": "boolean", "example": True},
                        "users": {"type": "array"},
                        "pagination": {"type": "object"},
                    },
                },
            },
            "403": {"description": "Insufficient permissions"},
        },
    }
)
def admin_get_users():
    """Get list of all users (admin/manager only)"""
    from business_app.middleware.auth_middleware import manager_or_admin_required
    from flask_jwt_extended import jwt_required

    @jwt_required()
    @manager_or_admin_required
    def _get_users():
        try:
            page = request.args.get("page", 1, type=int)
            per_page = min(request.args.get("per_page", 20, type=int), 100)
            role_filter = request.args.get("role")
            status_filter = request.args.get("status")

            # Build query
            query = User.query

            if role_filter:
                query = query.filter(User.role == role_filter)

            if status_filter:
                query = query.filter(User.status == status_filter)

            # Paginate
            pagination = query.paginate(page=page, per_page=per_page, error_out=False)

            users = []
            for user in pagination.items:
                users.append(
                    {
                        "id": user.id,
                        "email": user.email,
                        "first_name": user.first_name,
                        "last_name": user.last_name,
                        "phone": user.phone,
                        "role": user.role.value if hasattr(user.role, "value") else user.role,
                        "status": user.status.value if hasattr(user.status, "value") else user.status,
                        "is_verified": user.is_verified,
                        "email_verified": user.email_verified_at is not None,
                        "phone_verified": user.phone_verified_at is not None,
                        "last_login": user.last_login.isoformat() if user.last_login else None,
                        "created_at": user.created_at.isoformat() if user.created_at else None,
                        "registration_source": user.registration_source,
                        "telegram_id": user.telegram_id,
                    }
                )

            return {
                "success": True,
                "users": users,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": pagination.total,
                    "pages": pagination.pages,
                    "has_next": pagination.has_next,
                    "has_prev": pagination.has_prev,
                },
            }, 200

        except Exception as e:
            logger.error(f"Error in admin get users: {e}")
            return {"success": False, "message": get_translation("error.server_error")}, 500

    return _get_users()


@auth_bp.route("/orders/summary", methods=["GET"])
@jwt_required()
@handle_exceptions
def get_orders_summary():
    """Get user orders summary across all platforms"""
    user_id = get_jwt_identity()

    try:
        from business_app.models.order import Order
        from sqlalchemy import func

        # Get total orders count
        total_orders = Order.query.filter_by(user_id=user_id).count()

        # Get orders by status
        order_stats = (
            db.session.query(Order.status, func.count(Order.id).label("count"))
            .filter_by(user_id=user_id)
            .group_by(Order.status)
            .all()
        )

        # Get orders by platform/source
        platform_stats = (
            db.session.query(Order.order_source, func.count(Order.id).label("count"))
            .filter_by(user_id=user_id)
            .group_by(Order.order_source)
            .all()
        )

        # Get recent orders
        recent_orders = Order.query.filter_by(user_id=user_id).order_by(Order.created_at.desc()).limit(5).all()

        return success_response(
            data={
                "total_orders": total_orders,
                "order_stats": [{"status": stat.status, "count": stat.count} for stat in order_stats],
                "platform_stats": [{"platform": stat.order_source, "count": stat.count} for stat in platform_stats],
                "recent_orders": [
                    {
                        "id": order.id,
                        "order_number": order.order_number,
                        "status": order.status,
                        "platform": order.order_source,
                        "total_amount": float(order.total_amount),
                        "created_at": order.created_at.isoformat(),
                    }
                    for order in recent_orders
                ],
            }
        )
    except Exception as e:
        logger.error(f"Failed to get orders summary: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/sync-platform-data", methods=["POST"])
@jwt_required()
@validate_json(["platform"])
@handle_exceptions
def sync_platform_data():
    """Sync user data across platforms"""
    user_id = get_jwt_identity()
    data = request.get_json()
    platform = data.get("platform")

    if platform not in ["web", "telegram"]:
        return error_response(message=get_translation("error.forbidden"), status_code=400)

    try:
        # Update user's last platform activity
        user = User.query.get(user_id)
        if user:
            user.last_platform_activity = platform
            db.session.commit()

        # Sync orders, addresses, and other data
        sync_results = {"orders_synced": 0, "addresses_synced": 0, "profile_synced": True}

        # In future implementation, this would sync actual data between platforms
        # For now, we'll just return success

        return success_response(data=sync_results, message=get_translation("success.updated"))
    except Exception as e:
        logger.error(f"Failed to sync platform data: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/export-data", methods=["POST"])
@jwt_required()
@rate_limit("ACCOUNT_EXPORT_RATE_LIMIT", 3600, per="user")  # per hour per account
@handle_exceptions
def export_account_data():
    """The customer's own account data as a JSON download (the cabinet's "Download my account data"); the document
    is AccountExportService's."""
    import json

    from flask import Response

    from business_app.services.account_export_service import AccountExportService

    user_id = get_jwt_identity()

    try:
        user = User.query.get(user_id)
        if not user:
            return not_found_response(message=get_translation("error.not_found"))

        json_data = json.dumps(AccountExportService.export_for_user(user), indent=2, ensure_ascii=False)

        return Response(
            json_data,
            mimetype="application/json",
            headers={"Content-Disposition": f"attachment; filename=account-data-{user_id}.json"},
        )
    except Exception as e:
        logger.error(f"Failed to export account data: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/validate-token", methods=["POST"])
@jwt_required()
@handle_exceptions
def validate_token():
    """Validate current token integrity"""
    try:
        from business_app.services.token_service import TokenService

        token_service = TokenService()

        # Get token from header
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return unauthorized_response(message=get_translation("api.auth.unauthorized"))

        token = auth_header.split(" ")[1]
        result = token_service.validate_token_integrity(token)

        if result["valid"]:
            return success_response(
                data={
                    "user_id": result["user"].id,
                    "email": result["user"].email,
                    "role": result["user"].role,
                    "verified": result["user"].is_verified,
                },
                message=get_translation("success.saved"),
            )
        else:
            return unauthorized_response(message=result["reason"])

    except Exception as e:
        logger.error(f"Token validation failed: {e}")
        return unauthorized_response(message=get_translation("api.auth.token_invalid"))


@auth_bp.route("/sessions", methods=["GET"])
@jwt_required()
@handle_exceptions
def get_user_sessions():
    """Get all active sessions for the current user"""
    user_id = get_jwt_identity()

    try:
        from business_app.services.token_service import TokenService

        token_service = TokenService()

        sessions = token_service.get_user_sessions(user_id)

        # Format sessions for response
        formatted_sessions = []
        for session in sessions:
            formatted_sessions.append(
                {
                    "session_id": session.get("session_id"),
                    "platform": session.get("platform"),
                    "ip_address": session.get("ip"),
                    "user_agent": session.get("user_agent"),
                    "created_at": session.get("created_at"),
                    "last_refresh": session.get("last_refresh"),
                    "is_current": session.get("session_id") == get_jwt().get("session_id"),
                }
            )

        return success_response(data={"sessions": formatted_sessions, "total_sessions": len(formatted_sessions)})

    except Exception as e:
        logger.error(f"Failed to get user sessions: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


@auth_bp.route("/sessions/<session_id>", methods=["DELETE"])
@jwt_required()
@handle_exceptions
def revoke_session(session_id):
    """Revoke a specific session"""
    user_id = get_jwt_identity()
    current_session_id = get_jwt().get("session_id")

    try:
        from business_app.services.token_service import TokenService, token_lifetime

        token_service = TokenService()

        # Get user sessions to find the target session
        sessions = token_service.get_user_sessions(user_id)
        target_session = None

        for session in sessions:
            if session.get("session_id") == session_id:
                target_session = session
                break

        if not target_session:
            return not_found_response(message=get_translation("error.not_found"))

        # Blacklist tokens for this session with proper expiry
        if "access_token_jti" in target_session:
            access_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
            token_service.blacklist_token(target_session["access_token_jti"], expires_delta=access_expires)
        if "refresh_token_jti" in target_session:
            refresh_expires = token_lifetime("JWT_REFRESH_TOKEN_EXPIRES")
            token_service.blacklist_token(target_session["refresh_token_jti"], expires_delta=refresh_expires)

        # Remove session info
        token_service._remove_session_info(user_id, session_id)

        # Check if user revoked their current session
        is_current_session = session_id == current_session_id

        return success_response(
            data={"revoked_session_id": session_id, "is_current_session": is_current_session},
            message=get_translation("success.deleted"),
        )

    except Exception as e:
        logger.error(f"Failed to revoke session {session_id}: {e}")
        return internal_error_response(message=get_translation("error.server_error"))


def _logout_claims(refresh: bool) -> Optional[dict]:
    """The claims of the login this request proves, or None: an access token (the Authorization header, or the
    access cookie with `csrf_access_token` in X-CSRF-TOKEN), or with `refresh` the refresh cookie with
    `csrf_refresh_token` in X-CSRF-TOKEN. Expired, revoked, forged or CSRF-less tokens prove nothing."""
    try:
        verified = verify_jwt_in_request(refresh=refresh, locations=["cookies"] if refresh else None)
    except (JWTExtendedException, PyJWTError):
        return None
    return verified[1] if verified else None


@auth_bp.route("/logout", methods=["POST"])
@handle_exceptions
def logout():
    """
    User Logout
    ---
    tags:
      - Authentication
    description: |
      Ends the login the request proves: a valid access token (Bearer, or the access cookie with
      csrf_access_token in X-CSRF-TOKEN), or the refresh cookie with csrf_refresh_token in X-CSRF-TOKEN, so a
      browser whose 30-minute access cookie has expired still logs out. The token is blacklisted and its
      session removed. Every answer, the 401 included, clears the JWT and CSRF cookies: clearing a cookie
      needs no sign-in.
    security:
      - bearerAuth: []
    responses:
      200:
        description: Logout successful
        schema:
          type: object
          properties:
            success:
              type: boolean
              example: true
            message:
              type: string
              example: Logout successful
      401:
        description: No valid access token or refresh cookie (the cookies are cleared all the same)
    """
    from business_app.services.token_service import TokenService

    proven = [claims for claims in (_logout_claims(refresh=False), _logout_claims(refresh=True)) if claims]
    token_service = TokenService()
    for claims in proven:
        token_service.end_login(claims)
        logger.info("User %s logged out (%s token)", claims["sub"], claims.get("type"))

    if proven:
        # base.js proves the login with the refresh cookie, so the browser's access cookie was not checked
        # above: whatever this browser's cookies hold ends too.
        token_service.end_cookie_logins(request.cookies)
        response, status_code = success_response(message=get_translation("api.auth.logout_successful"))
    else:
        response, status_code = unauthorized_response(message=get_translation("api.auth.token_invalid"))
    unset_jwt_cookies(response)  # the access and refresh cookies, and both readable CSRF cookies
    return response, status_code


@auth_bp.route("/platform-status", methods=["GET"])
@jwt_required_with_refresh()
def get_platform_status():
    """
    Get Cross-Platform Account Status
    ---
    tags:
      - Authentication
    security:
      - bearerAuth: []
    responses:
      200:
        description: Platform status retrieved successfully
        schema:
          type: object
          properties:
            success:
              type: boolean
            data:
              type: object
              properties:
                platform_status:
                  type: object
                linking_suggestions:
                  type: object
    """
    user_id = get_jwt_identity()
    user = User.query.get(user_id)

    if not user:
        return not_found_response(message=get_translation("error.not_found"))

    from business_app.services.cross_platform_sync_service import cross_platform_sync_service

    platform_status = cross_platform_sync_service.get_user_platform_status(user)
    linking_suggestions = cross_platform_sync_service.suggest_account_linking(user)

    return success_response(data={"platform_status": platform_status, "linking_suggestions": linking_suggestions})
