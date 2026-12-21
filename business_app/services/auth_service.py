"""
Authentication service for the Water Business Platform
"""

import secrets
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, Tuple, List
from flask import current_app, request
import redis
from sqlalchemy import case
from sqlalchemy.exc import IntegrityError

from business_app.models.user import User, UserAddress, UserSession
from business_app.utils.exceptions import ValidationError, UnauthorizedError, ConflictError, NotFoundError
from business_app.utils.security_validators import SecurityValidator
from business_app.utils.validators import EmailValidator, PhoneValidator, PasswordValidator
from business_app.utils.helpers import generate_otp, format_phone_number, generate_random_string
from business_app.utils.timezone_utils import ensure_utc
from business_app.utils.password_security import hash_password, verify_password, needs_password_rehash
from shared.enums import UserRole, UserStatus, UserType
from shared.settings import get_setting
from shared.user_names import GENERATED_TELEGRAM_NAME
from shared.redis_keyspace import RedisKeyspace
from shared.validators import (
    PLACEHOLDER_EMAIL_DOMAIN_BOT,
    PLACEHOLDER_EMAIL_DOMAIN_LOCAL,
    is_deliverable_email,
    mask_phone_number,
    normalize_phone_number,
)
from business_app.services.session_revocation_service import REVOKED_BY_PASSWORD_RESET, SessionRevocationService
from business_app.services.driver_expense.permissions import DRIVER_EXPENSE_REVIEW_PERMISSIONS
from business_app.services.stock_permissions import STOCK_MANAGE_PERMISSIONS, STOCK_WRITE_OFF_PERMISSIONS
from business_app.services.settings_permissions import SETTINGS_MANAGE_PERMISSIONS
from business_app.services.price_change.permissions import (
    PRICE_CHANGE_CANCEL_ANNOUNCED_PERMISSIONS,
    PRICE_CHANGE_MANAGE_PERMISSIONS,
    PRICE_CHANGE_VIEW_PERMISSIONS,
)
from business_app.services.shared_place.permissions import SHARED_PLACE_REVIEW_PERMISSIONS
from business_app.services.telegram_reachability_service import TelegramReachabilityService
from business_app.utils.decorators import count_in_window, has_admin_permission
from business_app.utils.user_types import (
    has_legacy_staff_type,
    infer_non_staff_user_type,
    normalize_entity_subtype,
)
from shared.enums import EntitySubtype
from business_app.utils.translations import get_translation
from business_app.utils.geo_validation import ensure_within_delivery_zone
from business_app.tasks.notification_tasks import send_verification_sms_task
from business_app import db

logger = logging.getLogger(__name__)

# Registration sources whose accounts a Telegram user may claim by proving the phone
# with an OTP. The list is a whitelist on purpose: a source is listed only when the
# account was created WITHOUT a Telegram identity of its own, so linking one cannot
# take over somebody else's chat. `sales_agent` qualifies — an agent registers a
# customer in the field from their phone number alone (see OutletService).
TELEGRAM_SELF_LINK_SOURCES = ("web", "email", "phone", "admin_created", "sales_agent")

# Sources of an account the customer opened themselves: the unfinished sign-up/address/checkout reminders
# go only to people whose every account is one of these (spec 2026-12-10 D16). An allowlist: a new source
# (or none recorded) is outside the reminder audience until it is added here.
SELF_REGISTERED_SOURCES = ("telegram", "web", "email", "phone")

# The password telegram-register stores for a bot signup: no password at all.
TELEGRAM_PLACEHOLDER_PASSWORD_HASH = "telegram_user"


def may_sign_in(user: Optional[User]) -> bool:
    """The one sign-in rule: every account may sign in except a banned or inactive one.

    A customer still waiting for verification (PENDING_VERIFICATION) signs in like an
    active one, through every door. Reads enum-backed and raw-string statuses alike.
    """
    if user is None:
        return False
    status = user.status.value if hasattr(user.status, "value") else user.status
    return status not in (UserStatus.BANNED.value, UserStatus.INACTIVE.value)


def has_website_password(user: Optional[User]) -> bool:
    """The one "has a real website password" rule: a password someone chose, never one we made up.

    It reads `password_set_at`, which AuthService._set_chosen_password stamps whenever a person chooses a password
    (register, phone register, reset, change) and a merge carries along with the password. An account whose stored
    password is ours has none: a bot signup (the TELEGRAM_PLACEHOLDER_PASSWORD_HASH literal, or the hash of a random
    token nobody knows) until it sets one through the emailed link, and an account an admin, an agent or staff created
    with a random secret. Accounts older than the column keep the old guess (migration 290c1500d908 stamped exactly
    what it answered): one an admin, an agent or staff created before then counts as having one, and a bot signup that
    set a password before then counts as having none until it sets one again.
    """
    return user is not None and user.password_set_at is not None


def canonical_sign_in_identifier(identifier: Optional[str]) -> str:
    """The one form of what a customer types to sign in or to ask for a new password: an address lowercased, a
    phone number in E.164 whichever common format it was typed in (shared `normalize_phone_number`: +998 90 123
    45 67, 90 123 45 67, 8 90 123 45 67, 00998...), anything else trimmed as typed.

    The account lookup uses it, so typing the same number another way finds the same account and spends that
    account's one budget of tries; an identifier that names no account is counted under it (owner decision
    2026-11-14).
    """
    typed = (identifier or "").strip()
    if "@" in typed:
        return typed.lower()
    return normalize_phone_number(typed) or typed


def mask_person_name(first_name: Optional[str], last_name: Optional[str]) -> str:
    """Initials only, for someone not yet proven to own the account: "Kamola Karimova" -> "K*** K***"."""
    masked_name = first_name[:1] + "***" if first_name else "***"
    if last_name:
        masked_name += " " + last_name[:1] + "***"
    return masked_name


def mask_account_email(email: Optional[str]) -> Optional[str]:
    """A real address shows its first two letters: "dilnoza@example.com" -> "di***@example.com".

    None for a placeholder (`is_deliverable_email` false), which never shows (D16).
    """
    if not is_deliverable_email(email):
        return None
    parts = email.split("@")
    if len(parts) == 2:
        return parts[0][:2] + "***@" + parts[1]
    return None


class SmsCodeStillValid(Exception):
    """No new code went out: the code this number already holds is still valid, and it stays the code to enter.

    `seconds_left` is that code's remaining life, rounded up (AuthService.sms_code_resend_wait).
    """

    def __init__(self, seconds_left: int):
        super().__init__(f"The code sent to this number is valid for {seconds_left} more seconds")
        self.seconds_left = seconds_left


class AuthService:
    """Authentication and authorization service"""

    def __init__(self):
        # Get Redis URL with proper fallback
        import os

        try:
            redis_url = current_app.config["REDIS_URL"]
        except RuntimeError:
            # No application context available, use environment variable
            redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

        self.redis_client = redis.from_url(redis_url)

    # Security policy: the admin's Settings values, read on every use (never copied at construction).
    @property
    def otp_expiry(self) -> int:
        """Seconds a generic SMS/email code lives (OTP_EXPIRY_SECONDS)."""
        return get_setting("OTP_EXPIRY_SECONDS")

    @property
    def max_login_attempts(self) -> int:
        """Wrong passwords that lock an account (MAX_LOGIN_ATTEMPTS; per environment, production 5)."""
        return current_app.config["MAX_LOGIN_ATTEMPTS"]

    @property
    def lockout_duration(self) -> int:
        """Seconds an account lock lasts, and the wrong-password count's window (LOCKOUT_DURATION)."""
        return current_app.config["LOCKOUT_DURATION"]

    def register_user(
        self, email: str, password: str, phone: str = None, first_name: str = None, last_name: str = None, **kwargs
    ) -> Tuple[User, Dict[str, str]]:
        """
        Register a new user (email-based registration)

        Args:
            email: User email (required)
            password: User password (required)
            phone: User phone number (optional, can be added later)
            first_name: User first name (required)
            last_name: User last name (optional)
            **kwargs: Additional user data including:
                - registration_method: 'email' or 'phone' (default: 'email')

        Returns:
            Tuple of (User object, tokens dict)

        Raises:
            ValidationError: If validation fails
            ConflictError: If user already exists
        """
        # Get registration method from kwargs
        registration_method = kwargs.pop("registration_method", "email")

        # Validate input data (phone is now optional)
        self._validate_registration_data(email, password, phone, first_name, last_name)

        # Normalize the phone to E.164 once so dedup and insert agree. Without
        # this, a surface-format variant (e.g. "+998 90 123 45 67") slips past
        # the raw-string dedup query and only collides at the UNIQUE constraint
        # (IntegrityError -> 500) instead of a clean ConflictError.
        formatted_phone = format_phone_number(phone) if phone else None

        # Build query to check for existing users
        conditions = []
        if email:
            conditions.append(User.email == email.lower())
        if formatted_phone:
            conditions.append(User.phone == formatted_phone)

        if conditions:
            from sqlalchemy import or_

            existing_user = User.query.filter(or_(*conditions)).first()

            if existing_user:
                if email and existing_user.email == email.lower():
                    raise ConflictError(get_translation("api.auth.email_already_exists"))
                elif formatted_phone and existing_user.phone == formatted_phone:
                    raise ConflictError(get_translation("error.validation.phone_already_exists"))

        # Create new user
        # Filter out invalid User model fields from kwargs
        valid_user_fields = {
            "date_of_birth",
            "gender",
            "role",
            "status",
            "is_verified",
            "is_premium",
            "preferred_language",
            "preferred_currency",
            "timezone",
            "email_notifications",
            "sms_notifications",
            "push_notifications",
            "user_type",
            "company_name",
            "tax_id",
            "email_verification_token",
            "email_verified_at",
            "telegram_id",
            "registration_source",
            "telegram_username",
            "bot_state",
            "last_bot_interaction",
        }
        filtered_kwargs = {k: v for k, v in kwargs.items() if k in valid_user_fields}

        # formatted_phone was computed at the top (used for dedup); reuse it.
        user = User(
            email=email.lower().strip() if email else None,
            phone=formatted_phone,
            first_name=first_name.strip() if first_name else "",
            last_name=last_name.strip() if last_name else "",
            role=UserRole.CUSTOMER.value,
            status=UserStatus.PENDING_VERIFICATION.value,
            registration_method=registration_method,
            **filtered_kwargs,
        )
        self._set_chosen_password(user, password)

        db.session.add(user)
        db.session.commit()

        # Grant the one-time welcome bonus at registration (best-effort).
        self._grant_welcome_bonus(user.id)

        # Record a referral if one was supplied (e.g. web ?ref=CODE). Best-effort.
        referral_code = kwargs.get("referral_code")
        if referral_code:
            self._process_referral_code(user.id, referral_code)

        # Generate tokens
        tokens = self._generate_tokens(user)

        # Send verification emails/SMS
        self._send_verification_notifications(user)

        # Log user session
        self._create_user_session(user.id, tokens["access_token"])

        return user, tokens

    def login_user(self, identifier: str, password: str) -> Tuple[User, Dict[str, str]]:
        """
        Login user with email/phone and password

        Args:
            identifier: Email or phone number, the phone in any common format (`canonical_sign_in_identifier`)
            password: User password

        Returns:
            Tuple of (User object, tokens dict)

        Raises:
            UnauthorizedError: If credentials are invalid
            ValidationError: If account is locked
        """
        # Every way of typing the same address or number names the same account, and an account has ONE budget of
        # wrong passwords whichever of them was typed. An identifier that names no account spends its own.
        canonical = canonical_sign_in_identifier(identifier)
        user = self._find_sign_in_account(identifier)
        keys = self._account_lockout_keys(user.id) if user else self._unknown_identifier_lockout_keys(canonical)

        self._check_account_lockout(keys, user)

        # Each refusal carries an error_code the login route publishes, so a page can word it in its own copy.
        if not user:
            self._increment_failed_attempts(keys)
            raise UnauthorizedError(get_translation("api.auth.invalid_credentials"), error_code="INVALID_CREDENTIALS")

        # Check if this is a telegram-only user trying to login with placeholder email
        if self._is_telegram_only_user(user) and canonical == user.email:
            raise UnauthorizedError(
                get_translation("api.auth.telegram_account_password_required"), error_code="TELEGRAM_PASSWORD_REQUIRED"
            )

        if not self._verify_password(password, user.password_hash):
            # Increment failed login attempts
            self._increment_failed_attempts(keys, user)
            raise UnauthorizedError(get_translation("api.auth.invalid_credentials"), error_code="INVALID_CREDENTIALS")

        # Check if user is active
        if not may_sign_in(user):
            raise UnauthorizedError(get_translation("api.auth.account_disabled"), error_code="ACCOUNT_DISABLED")

        # Reset failed login attempts
        self._reset_failed_attempts(keys, user)

        return user, self.issue_web_login(user)

    @staticmethod
    def _find_sign_in_account(identifier: Optional[str]) -> Optional[User]:
        """The account a typed sign-in identifier names (login, password reset): by its canonical form or exactly as
        typed, then, for a number, among the phones stored before every writer saved E.164 (`_legacy_phone_holder`),
        so such an account is found in any format too.

        A phone stored exactly as typed comes first, so an identifier that found an account before any format was
        read (the exact match) still finds that same one."""
        typed = (identifier or "").strip()
        if not typed:
            return None
        canonical = canonical_sign_in_identifier(typed)
        user = (
            User.query.filter((User.email == canonical) | User.phone.in_({typed, canonical}))
            .order_by(case((User.phone == typed, 0), else_=1), User.id)
            .first()
        )
        return user or AuthService._legacy_phone_holder(canonical)

    @staticmethod
    def _legacy_phone_holder(phone: str) -> Optional[User]:
        """The account whose phone is stored in another form of the E.164 number `phone`, oldest first; None when
        `phone` is not a number (an address, an unreadable string).

        The old /verify-phone saved the number as typed ("998901234567", "+998 90 123 45 67"), and no migration
        rewrote those rows. Each stored phone that is not already E.164 is read through the shared normaliser, the
        same rule as the typed side, rather than a second definition of a number's forms in SQL."""
        if normalize_phone_number(phone) != phone:
            return None
        legacy = (
            User.query.with_entities(User.id, User.phone)
            .filter(User.phone.isnot(None), ~User.phone.like("+998_________"))  # 13 characters: E.164, matched above
            .order_by(User.id)
        )
        for user_id, stored in legacy:
            if normalize_phone_number(stored) == phone:
                return db.session.get(User, user_id)
        return None

    def issue_web_login(self, user: User) -> Dict[str, str]:
        """A website login for `user`, once a door has proven who they are: the password (`login_user`) or a
        Telegram login button (`telegram_login_service.verify_login`, spec 2026-10-27 §9).

        Stamps the last login, mints the token pair and records the login row. The caller writes the cookies
        through the one cookie writer (`business_app.utils.auth_cookies.set_login_cookies`)."""
        user.last_login = datetime.now(timezone.utc)
        db.session.commit()

        tokens = self._generate_tokens(user)
        self._create_user_session(user.id, tokens["access_token"])
        return tokens

    def refresh_token(self, refresh_token: str) -> Dict[str, str]:
        """
        Refresh access token using refresh token

        Args:
            refresh_token: Valid refresh token

        Returns:
            New tokens dict
        """
        try:
            from business_app.services.token_service import TokenService

            decoded_token = TokenService.decode_refresh_token(refresh_token)  # never an access token
            user_id = decoded_token["sub"]

            # decode_token checks no revocation: the one rule the blocklist loader applies
            if SessionRevocationService.is_revoked(decoded_token):
                raise UnauthorizedError(get_translation("api.auth.token_invalid"))

            user = User.query.get(user_id)
            if not user:
                raise UnauthorizedError(get_translation("api.auth.invalid_user"))

            if not may_sign_in(user):
                raise UnauthorizedError(get_translation("api.auth.invalid_user"))

            # Generate new tokens
            tokens = self._generate_tokens(user)

            # Update session
            self._update_user_session(user.id, tokens["access_token"])

            return tokens

        except Exception:
            raise UnauthorizedError(get_translation("api.auth.token_invalid"))

    def logout_user(self, access_token: str = None) -> bool:
        """
        Logout user and invalidate token

        Args:
            access_token: Access token to invalidate

        Returns:
            Success status
        """
        try:
            if access_token:
                # Add token to blacklist using TokenService for proper TTL
                from business_app.services.token_service import TokenService

                token_service = TokenService()
                token_service.blacklist_token_by_string(access_token)

                # Get user ID from token
                from flask_jwt_extended import decode_token

                decoded_token = decode_token(access_token)
                user_id = decoded_token["sub"]

                # End user session
                self._end_user_session(user_id, access_token)

            return True
        except Exception:
            return False

    def send_verification_email(self, user_id: int) -> bool:
        """Send email verification"""
        user = User.query.get(user_id)
        if not user:
            return False

        # Generate verification token
        token = self._generate_verification_token(user.id, "email")

        # Send email (implement email service)
        from ..tasks.notification_tasks import send_verification_email_task

        send_verification_email_task.delay(user.id, token)

        return True

    def send_verification_sms(self, user_id: int, phone: str = None) -> bool:
        """
        Send an SMS code to `phone` (else the account's own number), kept for otp_expiry.

        Never writes the number to the account: a new number is saved only by
        verify_phone, once the code sent to it is entered.

        Returns:
            Whether the provider took the code. One it refused, or a send that failed, leaves no code behind.
        """
        target = self._sms_code_target(user_id, phone)
        return bool(target) and self._send_sms_code(*target)

    def hold_pending_phone(self, user_id: int, phone: str) -> int:
        """Remember the number `user_id` is adding or changing to until its code is entered (/auth/send-otp and
        /auth/change-phone). Returns the seconds it is held: the admin's PENDING_PHONE_TTL_SECONDS."""
        ttl = get_setting("PENDING_PHONE_TTL_SECONDS")
        self.redis_client.setex(f"pending_phone:{user_id}", ttl, phone)
        return ttl

    def send_phone_verification_code(self, user_id: int, phone: str = None) -> bool:
        """
        The code that confirms a number for the user's own account: POST /auth/send-otp, /auth/change-phone and
        /auth/resend-sms-verification all send through here.

        A number gets a new code only once the code it holds expires (owner, 2026-11-14: "send a new code" only at
        expiry). Before then nothing is sent and SmsCodeStillValid carries the seconds left; that code stays the one
        to enter. Another number (a typo fixed) gets its code at once.

        Returns:
            Whether the provider took the code, as send_verification_sms.
        """
        target = self._sms_code_target(user_id, phone)
        if not target:
            return False
        wait = self.sms_code_resend_wait(user_id, target[1])
        if wait:
            raise SmsCodeStillValid(wait)
        return self._send_sms_code(*target)

    def _sms_code_target(self, user_id: int, phone: Optional[str]) -> Optional[Tuple[User, str]]:
        """The account and the formatted number its code goes to (`phone`, else the account's own), or None."""
        user = User.query.get(user_id)
        if not user:
            return None

        target_phone = phone or user.phone
        if not target_phone:
            logger.error(f"No phone number available for user {user_id}")
            return None

        phone_validator = PhoneValidator(target_phone, "phone")
        phone_validator.validate()
        if not phone_validator.is_valid():
            logger.error(f"Invalid phone number for SMS verification: {mask_phone_number(target_phone)}")
            return None

        return user, format_phone_number(target_phone)

    def _send_sms_code(self, user: User, sent_to: str) -> bool:
        """Store a new code for `sent_to` and send it.

        Sent in-process, not through Celery, so the provider's answer is known here. A code the provider did not take
        is forgotten: it reached nobody, so it must neither be entered nor hold the number's resend wait.
        """
        otp = generate_otp()
        self._store_sms_code(user.id, otp, sent_to, self.otp_expiry)

        try:
            result = send_verification_sms_task(user.id, otp, sent_to)
        except Exception:
            logger.exception("Failed to send SMS verification")
            result = None

        if isinstance(result, dict) and result.get("success"):
            logger.info(f"SMS verification sent to {sent_to} for user {user.id}")
            return True

        logger.error(f"SMS verification to {sent_to} for user {user.id} was not sent: {result}")
        self._forget_sms_code(user.id)
        return False

    def verify_email(self, token: str) -> bool:
        """Verify email with token"""
        user_id = self._verify_verification_token(token, "email")
        if not user_id:
            return False

        user = User.query.get(user_id)
        if user:
            # Set email verification timestamp
            user.email_verified_at = datetime.now(timezone.utc)

            # Update general verification status and activate account
            user.is_verified = True
            user.status = UserStatus.ACTIVE.value

            # Clear the verification token from database if it exists
            user.email_verification_token = None

            db.session.commit()

            # Remove token from Redis
            key = f"verification:email:{token}"
            try:
                self.redis_client.delete(key)
            except Exception as e:
                logger.warning(f"Failed to delete verification token from Redis: {e}")

            return True

        return False

    def verify_phone(self, user_id: int, otp: str, phone: str = None) -> bool:
        """
        Verify phone with OTP

        Args:
            user_id: User ID
            otp: Code the user entered
            phone: Number being verified for the account (a pending change). The code
                   must have been sent to it, and it is saved, in the E.164 form the code
                   went to, together with phone_verified_at, so the account never holds
                   an unverified new number.

        Raises:
            ConflictError: Another account holds that number (it was free when the code was requested)
        """
        key = f"sms_verification:{user_id}"
        stored_otp = self.redis_client.get(key)

        if not stored_otp or stored_otp.decode() != otp:
            return False

        if phone is not None:
            if not self._sms_code_was_sent_to(user_id, phone):
                return False
            # The number was free when its code was requested; another account may have verified it since
            if self.find_phone_holder(phone, exclude_user_id=user_id):
                raise ConflictError(get_translation("api.auth.phone_already_registered"))

        self._forget_sms_code(user_id)

        user = User.query.get(user_id)
        if user:
            if phone is not None:
                user.phone = format_phone_number(phone)
            user.phone_verified_at = datetime.now(timezone.utc)

            # If this was the only pending verification, activate account
            status_value = user.status.value if hasattr(user.status, "value") else user.status
            if status_value == UserStatus.PENDING_VERIFICATION.value and user.email_verified:
                user.status = UserStatus.ACTIVE.value
                user.is_verified = True

            db.session.commit()
            return True

        return False

    def find_phone_holder(self, phone: str, exclude_user_id, skip_inactive: bool = False) -> Optional[User]:
        """
        Another account whose phone is this number.

        Matches both the E.164 form every writer saves and the number exactly as
        typed, the form the old /verify-phone saved, so a surface format such as
        "+998 90 999 11 22" cannot slip past.
        """
        forms = {phone, format_phone_number(phone)} - {None}
        query = User.query.filter(User.phone.in_(forms), User.id != exclude_user_id)
        if skip_inactive:
            query = query.filter(User.status != "inactive")
        return query.first()

    def request_password_reset(self, identifier: str) -> bool:
        """
        Request password reset.

        Emails a reset link. An account with no deliverable email (a bot customer's placeholder address) gets
        nothing sent: it has no password to reset and signs in with "Open on website" in the bot (spec 2026-10-27 §9).
        Returns True in every case (prevents enumeration). The phone may be typed in any common format.
        """
        user = self._find_sign_in_account(identifier)

        if not user or not is_deliverable_email(user.email):
            return True

        token = self._generate_verification_token(user.id, "password_reset")

        from ..tasks.notification_tasks import send_password_reset_email_task

        send_password_reset_email_task.delay(user.id, token)

        return True

    def reset_password(self, token: str, new_password: str) -> bool:
        """Reset password with token and notify user via Telegram if connected"""
        # Validate new password
        validator = PasswordValidator(new_password, "password")
        validator.validate()
        if not validator.is_valid():
            raise ValidationError(
                get_translation("error.validation.invalid_password"), {"password": validator.get_errors()}
            )

        user_id = self._verify_verification_token(token, "password_reset")
        if not user_id:
            return False

        user = User.query.get(user_id)
        if user:
            self._set_chosen_password(user, new_password)
            # Every login made before the reset ends now, on every device (spec 2026-10-19 R9)
            SessionRevocationService.revoke_all(user.id, reason=REVOKED_BY_PASSWORD_RESET)
            db.session.commit()

            # Send telegram notification if user has telegram_id
            self._send_password_change_telegram_notification(user, event_type="reset")

            return True

        return False

    def change_password(self, user_id: int, current_password: str, new_password: str) -> bool:
        """Change password for authenticated user and notify via Telegram"""
        user = User.query.get(user_id)
        if not user:
            return False

        # Verify current password
        if not self._verify_password(current_password, user.password_hash):
            raise UnauthorizedError(get_translation("api.auth.current_password_incorrect"))

        # Validate new password
        validator = PasswordValidator(new_password, "password")
        validator.validate()
        if not validator.is_valid():
            raise ValidationError(
                get_translation("error.validation.invalid_password"), {"password": validator.get_errors()}
            )

        # Update password
        self._set_chosen_password(user, new_password)
        db.session.commit()

        # Send telegram notification if user has telegram_id
        self._send_password_change_telegram_notification(user, event_type="change")

        return True

    # =============================================================================
    # Phone Registration Methods (Uzbekistan +998 only)
    # =============================================================================

    # Phone sign-up code policy: the admin's Settings values, read on every use. Distinct from the generic
    # `otp_expiry` above.
    @property
    def phone_otp_expiry(self) -> int:
        """Seconds a phone sign-up code lives (PHONE_OTP_EXPIRY)."""
        return get_setting("PHONE_OTP_EXPIRY")

    @property
    def phone_otp_resend_cooldown(self) -> int:
        """Seconds before another phone sign-up code may be sent (PHONE_OTP_RESEND_COOLDOWN)."""
        return get_setting("PHONE_OTP_RESEND_COOLDOWN")

    @property
    def phone_otp_max_attempts(self) -> int:
        """Wrong phone sign-up codes that lock the number (PHONE_OTP_MAX_ATTEMPTS)."""
        return get_setting("PHONE_OTP_MAX_ATTEMPTS")

    @property
    def phone_otp_lockout_duration(self) -> int:
        """Seconds that lock lasts, and the wrong-code count's window (PHONE_OTP_LOCKOUT_DURATION)."""
        return get_setting("PHONE_OTP_LOCKOUT_DURATION")

    def initiate_phone_registration(self, phone: str, language: str = "uz") -> Dict[str, Any]:
        """
        Step 1: Send OTP to phone for registration

        Flow:
        1. Validate phone format (Uzbekistan +998 only)
        2. Check if phone already registered
        3. Check rate limiting (cooldown)
        4. Generate 6-digit OTP
        5. Store OTP in Redis with phone as key (3 min expiry)
        6. Send SMS via Eskiz
        7. Return success with masked phone

        Args:
            phone: Normalized Uzbekistan phone number (+998XXXXXXXXX)
            language: Preferred language for SMS

        Returns:
            Dict with phone_masked, expires_in, resend_available_in

        Raises:
            ValidationError: If validation fails
            ConflictError: If phone already registered
        """
        import hashlib
        from business_app.utils.validators import validate_uzbekistan_phone, mask_phone_number

        # Validate phone (should already be normalized by serializer)
        is_valid, error_msg, normalized_phone = validate_uzbekistan_phone(phone)
        if not is_valid:
            raise ValidationError(error_msg, {"phone": [error_msg]})

        phone = normalized_phone

        # Check if phone already registered
        existing_user = User.query.filter_by(phone=phone).first()
        if existing_user:
            raise ConflictError(
                get_translation("error.validation.phone_already_exists"), error_code="PHONE_ALREADY_REGISTERED"
            )

        # Create phone hash for Redis keys (privacy)
        phone_hash = hashlib.sha256(phone.encode()).hexdigest()[:16]

        # Check cooldown (prevent spam)
        cooldown_key = f"phone_otp_cooldown:{phone_hash}"
        cooldown_ttl = self.redis_client.ttl(cooldown_key)
        if cooldown_ttl > 0:
            raise ValidationError(
                f"Please wait {cooldown_ttl} seconds before requesting a new code.",
                {"phone": [f"Resend available in {cooldown_ttl} seconds"]},
                error_code="RESEND_COOLDOWN",
            )

        # Check if locked out due to too many attempts
        lockout_key = f"phone_otp_lockout:{phone_hash}"
        if self.redis_client.exists(lockout_key):
            lockout_ttl = self.redis_client.ttl(lockout_key)
            raise ValidationError(
                f"Too many attempts. Please try again in {lockout_ttl} seconds.",
                {"phone": ["Account temporarily locked"]},
                error_code="OTP_MAX_ATTEMPTS",
            )

        # Generate 6-digit OTP
        otp_code = generate_otp(length=6)

        # Store OTP in Redis (3 min expiry)
        otp_key = f"phone_reg_otp:{phone_hash}"
        self.redis_client.setex(otp_key, self.phone_otp_expiry, otp_code)

        # Store phone-to-hash mapping for verification step
        phone_mapping_key = f"phone_reg_mapping:{phone_hash}"
        self.redis_client.setex(phone_mapping_key, self.phone_otp_expiry, phone)

        # Store language preference
        lang_key = f"phone_reg_lang:{phone_hash}"
        self.redis_client.setex(lang_key, self.phone_otp_expiry, language)

        # Set cooldown to prevent immediate resend
        self.redis_client.setex(cooldown_key, self.phone_otp_resend_cooldown, "1")

        # Send SMS via Celery task. This used to carry its own
        # `sms.registration.otp` text, which never passed Eskiz moderation —
        # all 9 sends in the 30 days before 2026-08-14 were rejected with HTTP
        # 400, so no web signup ever received a code. It now shares the single
        # moderated OTP text (see notification_tasks._dispatch_otp_sms).
        try:
            from business_app.tasks.notification_tasks import send_registration_otp_task

            send_registration_otp_task.delay(phone, otp_code, language)
            logger.info(f"Registration OTP sent to {mask_phone_number(phone)}")
        except Exception:
            logger.exception("Failed to send registration OTP")
            # Still return success - OTP is stored, SMS might be delayed

        return {
            "phone_masked": mask_phone_number(phone),
            "expires_in": self.phone_otp_expiry,
            "resend_available_in": self.phone_otp_resend_cooldown,
        }

    def complete_phone_registration(
        self, phone: str, otp_code: str, first_name: str, last_name: str, password: str, referral_code: str = None
    ) -> Tuple[User, Dict[str, str]]:
        """
        Step 2: Verify OTP and create account

        Flow:
        1. Verify OTP from Redis
        2. Create user with:
           - phone (verified)
           - password
           - first_name, last_name
           - email = None (optional, can add later)
           - status = ACTIVE (already verified)
           - phone_verified_at = now
           - registration_method = 'phone'
           - registration_source = 'web'
        3. Process referral code if provided
        4. Generate JWT tokens
        5. Send welcome SMS
        6. Return user + tokens

        Args:
            phone: Normalized Uzbekistan phone number
            otp_code: 6-digit OTP code
            first_name: User first name
            last_name: User last name (optional)
            password: User password
            referral_code: Optional referral code

        Returns:
            Tuple of (User object, tokens dict)

        Raises:
            ValidationError: If OTP is invalid/expired or validation fails
            ConflictError: If phone already registered
        """
        import hashlib
        from business_app.utils.validators import validate_uzbekistan_phone

        # Validate phone
        is_valid, error_msg, normalized_phone = validate_uzbekistan_phone(phone)
        if not is_valid:
            raise ValidationError(error_msg, {"phone": [error_msg]})

        phone = normalized_phone

        # Create phone hash
        phone_hash = hashlib.sha256(phone.encode()).hexdigest()[:16]

        # Check lockout
        lockout_key = f"phone_otp_lockout:{phone_hash}"
        if self.redis_client.exists(lockout_key):
            lockout_ttl = self.redis_client.ttl(lockout_key)
            raise ValidationError(
                f"Too many attempts. Please try again in {lockout_ttl} seconds.",
                {"otp_code": ["Account temporarily locked"]},
                error_code="OTP_MAX_ATTEMPTS",
            )

        # Verify OTP
        otp_key = f"phone_reg_otp:{phone_hash}"
        stored_otp = self.redis_client.get(otp_key)

        if not stored_otp:
            raise ValidationError(
                "Verification code has expired. Please request a new one.",
                {"otp_code": ["OTP expired"]},
                error_code="OTP_EXPIRED",
            )

        # Track attempts
        attempts_key = f"phone_otp_attempts:{phone_hash}"

        if stored_otp.decode() != otp_code:
            # Count the wrong code; the count runs out PHONE_OTP_LOCKOUT_DURATION after the last one
            attempts, _ = count_in_window(
                self.redis_client, attempts_key, self.phone_otp_lockout_duration, sliding=True
            )

            if attempts >= self.phone_otp_max_attempts:
                # Lock out
                self.redis_client.setex(lockout_key, self.phone_otp_lockout_duration, "1")
                # Clear OTP
                self.redis_client.delete(otp_key)
                raise ValidationError(
                    "Too many incorrect attempts. Please request a new code.",
                    {"otp_code": ["Max attempts exceeded"]},
                    error_code="OTP_MAX_ATTEMPTS",
                )

            remaining = self.phone_otp_max_attempts - attempts
            raise ValidationError(
                f"Invalid verification code. {remaining} attempts remaining.",
                {"otp_code": ["Invalid OTP"]},
                error_code="INVALID_OTP",
            )

        # OTP is valid - clear it and attempts
        self.redis_client.delete(otp_key, attempts_key)

        # Check if phone already registered (race condition check)
        existing_user = User.query.filter_by(phone=phone).first()
        if existing_user:
            raise ConflictError(
                get_translation("error.validation.phone_already_exists"), error_code="PHONE_ALREADY_REGISTERED"
            )

        # Validate password
        password_validator = PasswordValidator(password, "password")
        password_validator.validate()
        if not password_validator.is_valid():
            raise ValidationError(
                get_translation("error.validation.invalid_password"), {"password": password_validator.get_errors()}
            )

        # Get stored language preference
        lang_key = f"phone_reg_lang:{phone_hash}"
        language = self.redis_client.get(lang_key)
        language = language.decode() if language else "uz"

        # Create user
        user = User(
            phone=phone,
            email=None,  # Email is optional for phone registration
            first_name=first_name.strip(),
            last_name=last_name.strip() if last_name else None,
            role=UserRole.CUSTOMER.value,
            status=UserStatus.ACTIVE.value,  # Active immediately - phone already verified
            is_verified=True,
            phone_verified_at=datetime.now(timezone.utc),
            registration_source="web",
            registration_method="phone",
            preferred_language=language,
        )
        self._set_chosen_password(user, password)

        db.session.add(user)
        db.session.commit()

        # Grant the one-time welcome bonus at registration (best-effort).
        self._grant_welcome_bonus(user.id)

        # Process referral code if provided
        if referral_code:
            try:
                self._process_referral_code(user.id, referral_code)
            except Exception as e:
                logger.warning(f"Failed to process referral code {referral_code}: {e}")

        # Generate tokens
        tokens = self._generate_tokens(user)

        # Create user session
        self._create_user_session(user.id, tokens["access_token"])

        # No welcome SMS: SMS is OTP-only (see OTP_SMS_TEMPLATES).

        # Clean up Redis keys
        self.redis_client.delete(
            f"phone_reg_mapping:{phone_hash}", f"phone_reg_lang:{phone_hash}", f"phone_otp_cooldown:{phone_hash}"
        )

        logger.info(f"Phone registration completed for user {user.id}")

        return user, tokens

    def resend_phone_registration_otp(self, phone: str) -> Dict[str, Any]:
        """
        Resend OTP for phone registration

        Args:
            phone: Normalized Uzbekistan phone number

        Returns:
            Dict with expires_in, resend_available_in

        Raises:
            ValidationError: If cooldown not expired or phone invalid
        """
        import hashlib
        from business_app.utils.validators import validate_uzbekistan_phone, mask_phone_number

        # Validate phone
        is_valid, error_msg, normalized_phone = validate_uzbekistan_phone(phone)
        if not is_valid:
            raise ValidationError(error_msg, {"phone": [error_msg]})

        phone = normalized_phone
        phone_hash = hashlib.sha256(phone.encode()).hexdigest()[:16]

        # Check if phone already registered
        existing_user = User.query.filter_by(phone=phone).first()
        if existing_user:
            raise ConflictError(
                get_translation("error.validation.phone_already_exists"), error_code="PHONE_ALREADY_REGISTERED"
            )

        # Check cooldown
        cooldown_key = f"phone_otp_cooldown:{phone_hash}"
        cooldown_ttl = self.redis_client.ttl(cooldown_key)
        if cooldown_ttl > 0:
            raise ValidationError(
                f"Please wait {cooldown_ttl} seconds before requesting a new code.",
                {"phone": [f"Resend available in {cooldown_ttl} seconds"]},
                error_code="RESEND_COOLDOWN",
            )

        # Check lockout
        lockout_key = f"phone_otp_lockout:{phone_hash}"
        if self.redis_client.exists(lockout_key):
            lockout_ttl = self.redis_client.ttl(lockout_key)
            raise ValidationError(
                f"Too many attempts. Please try again in {lockout_ttl} seconds.",
                {"phone": ["Account temporarily locked"]},
                error_code="OTP_MAX_ATTEMPTS",
            )

        # Get stored language or default
        lang_key = f"phone_reg_lang:{phone_hash}"
        language = self.redis_client.get(lang_key)
        language = language.decode() if language else "uz"

        # Generate new OTP
        otp_code = generate_otp(length=6)

        # Store OTP
        otp_key = f"phone_reg_otp:{phone_hash}"
        self.redis_client.setex(otp_key, self.phone_otp_expiry, otp_code)

        # Update phone mapping expiry
        phone_mapping_key = f"phone_reg_mapping:{phone_hash}"
        self.redis_client.setex(phone_mapping_key, self.phone_otp_expiry, phone)

        # Update language expiry
        self.redis_client.setex(lang_key, self.phone_otp_expiry, language)

        # Set cooldown
        self.redis_client.setex(cooldown_key, self.phone_otp_resend_cooldown, "1")

        # Clear previous attempts on resend
        attempts_key = f"phone_otp_attempts:{phone_hash}"
        self.redis_client.delete(attempts_key)

        # Send SMS
        try:
            from business_app.tasks.notification_tasks import send_registration_otp_task

            send_registration_otp_task.delay(phone, otp_code, language)
            logger.info(f"Registration OTP resent to {mask_phone_number(phone)}")
        except Exception:
            logger.exception("Failed to resend registration OTP")

        return {
            "phone_masked": mask_phone_number(phone),
            "expires_in": self.phone_otp_expiry,
            "resend_available_in": self.phone_otp_resend_cooldown,
        }

    def _grant_welcome_bonus(self, user_id: int):
        """Grant the one-time welcome bonus at registration (best-effort).

        Idempotent (LoyaltyService.grant_welcome_bonus guards on an existing
        WELCOME_BONUS transaction); a failure must never block registration.
        """
        from business_app.services.loyalty_service import LoyaltyService

        try:
            LoyaltyService().grant_welcome_bonus(user_id)
        except Exception as e:
            logger.warning(f"Could not grant welcome bonus to user {user_id}: {e}")

    def _process_referral_code(self, user_id: int, referral_code: str):
        """Record a referral for a newly-registered user.

        Creates a PENDING ReferralProgram row (bonuses are granted by the loyalty
        cron once the referee's first order is both delivered and fully paid).
        Best-effort: a bad or duplicate referral code must never block registration.
        """
        from business_app.services.loyalty_service import LoyaltyService

        try:
            LoyaltyService().process_referral(referral_code, user_id)
        except Exception as e:
            logger.warning(f"Could not process referral code {referral_code} for user {user_id}: {e}")

    def register_telegram_user(self, data: Dict[str, Any]) -> Tuple[User, Dict[str, str]]:
        """Create a new Telegram user (unified table) with the standard signup side
        effects — welcome bonus + optional referral — then issue tokens.

        Single source of truth for Telegram registration so the /telegram-register
        route can't drift from the web/phone paths. The welcome bonus was
        previously granted by register_user / complete_phone_registration but NOT
        on the Telegram path, so bot signups silently missed it.
        """
        from business_app.services.token_service import TokenService

        telegram_id = data["telegram_id"]
        user = User(
            telegram_id=str(telegram_id),
            first_name=data.get("first_name", GENERATED_TELEGRAM_NAME),
            last_name=data.get("last_name", ""),
            email=f"telegram_{telegram_id}@{PLACEHOLDER_EMAIL_DOMAIN_LOCAL}",  # Placeholder email
            phone=None,  # Phone collected later
            password_hash=TELEGRAM_PLACEHOLDER_PASSWORD_HASH,  # Placeholder, no password needed
            role=UserRole.CUSTOMER,
            status=UserStatus.ACTIVE,
            is_verified=False,
            registration_source="telegram",
            preferred_language=data.get("language_code", "en"),
            telegram_username=data.get("username"),
            bot_state="{}",
            last_bot_interaction=datetime.now(timezone.utc),
        )
        # Registered through the bot, so the bot works for them (spec 2026-10-09 §7.2 d).
        TelegramReachabilityService.mark_reachable(user, source="register", at=user.last_bot_interaction)
        db.session.add(user)
        db.session.commit()

        # Standard post-registration side effects. Both are best-effort: a failure
        # here must never undo an otherwise-successful signup.
        self._grant_welcome_bonus(user.id)
        referral_code = data.get("referral_code")
        if referral_code:
            self._process_referral_code(user.id, referral_code)

        tokens = TokenService().generate_tokens(user)
        logger.info(f"Created telegram user {user.id} (welcome bonus + referral applied)")
        return user, tokens

    # =============================================================================
    # End Phone Registration Methods
    # =============================================================================

    def create_admin_user(
        self, phone: str, email: str, password: str, first_name: str = "Admin", last_name: str = "User"
    ) -> User:
        """Create admin user"""
        # Check if admin already exists
        existing_admin = User.query.filter_by(role=UserRole.ADMIN.value).first()
        if existing_admin:
            raise ConflictError(get_translation("api.auth.admin_already_exists"))

        admin_user = User(
            phone=format_phone_number(phone),
            email=email.lower().strip(),
            first_name=first_name,
            last_name=last_name,
            role=UserRole.ADMIN.value,
            status=UserStatus.ACTIVE.value,
            phone_verified_at=datetime.now(timezone.utc),
            email_verified_at=datetime.now(timezone.utc),
        )
        self._set_chosen_password(admin_user, password)

        db.session.add(admin_user)
        db.session.commit()

        return admin_user

    def create_user_by_admin(
        self,
        phone: str,
        first_name: str,
        created_by_admin_id: int,
        last_name: str = None,
        email: str = None,
        notes: str = None,
        company_name: str = None,
        tax_id: str = None,
        user_type: str = None,
        entity_subtype: str = None,
        registration_source: str = "admin_created",
    ) -> User:
        """
        Create a user account via admin panel (for call center operations).

        Users created this way:
        - Are marked with registration_source='admin_created' (or the given
          registration_source, e.g. 'sales_agent')
        - Have status=ACTIVE (can receive orders)
        - Have is_verified=False (cannot login to cabinet)
        - Have a random password hash (cannot login with password)

        Args:
            phone: Required - User phone number (must be unique)
            first_name: Required - User first name
            created_by_admin_id: ID of admin creating the user
            last_name: Optional - User last name
            email: Optional - User email (must be unique if provided)
            notes: Optional - Admin notes about the user
            company_name: Optional - Company or legal entity name
            tax_id: Optional - Tax identifier
            user_type: Optional - User classification (`individual` or `entity`)
            registration_source: Optional - Origin stamped on the account; must stay a
                member of TELEGRAM_SELF_LINK_SOURCES for the customer to be able to
                claim it from the Telegram bot later

        Returns:
            Created User object

        Raises:
            ValidationError: If validation fails
            ConflictError: If phone or email already exists
        """
        # Validate phone number
        phone_validator = PhoneValidator(phone, "phone")
        phone_validator.validate()
        if not phone_validator.is_valid():
            raise ValidationError(
                get_translation("error.validation.invalid_phone"), {"phone": phone_validator.get_errors()}
            )

        formatted_phone = format_phone_number(phone)

        # Check if phone already exists
        existing_by_phone = User.query.filter_by(phone=formatted_phone).first()
        if existing_by_phone:
            raise ConflictError(get_translation("error.validation.phone_already_exists"))

        # Validate and check email if provided
        formatted_email = None
        if email:
            email_validator = EmailValidator(email, "email")
            email_validator.validate()
            if not email_validator.is_valid():
                raise ValidationError(
                    get_translation("error.validation.invalid_email"), {"email": email_validator.get_errors()}
                )

            formatted_email = email.lower().strip()
            existing_by_email = User.query.filter_by(email=formatted_email).first()
            if existing_by_email:
                raise ConflictError(get_translation("api.auth.email_already_exists"))

        # Validate first name
        if not first_name or not first_name.strip():
            raise ValidationError(
                get_translation("error.validation.failed"), {"first_name": ["First name is required"]}
            )

        normalized_company_name = company_name.strip() if company_name else None
        normalized_user_type = infer_non_staff_user_type(user_type)
        normalized_tax_id = tax_id.strip().upper() if tax_id else None

        if user_type:
            is_valid, message = SecurityValidator.validate_user_type(user_type)
            if not is_valid:
                raise ValidationError(get_translation("error.validation.failed"), {"user_type": [message]})
            if user_type.strip().lower() == UserType.STAFF.value:
                raise ValidationError(
                    get_translation("error.validation.failed"),
                    {"user_type": ["Staff users must be managed through staff administration flows"]},
                )

        if normalized_tax_id:
            is_valid, message = SecurityValidator.validate_tax_id(normalized_tax_id)
            if not is_valid:
                raise ValidationError(get_translation("error.validation.failed"), {"tax_id": [message]})

        if normalized_user_type == UserType.ENTITY.value and not normalized_company_name:
            raise ValidationError(
                get_translation("error.validation.failed"),
                {"company_name": ["Company name is required for entity users"]},
            )

        # Entity subtype: required when user_type is entity (so admin must
        # explicitly pick workplace vs grocery_store). Disallowed for non-entities.
        normalized_entity_subtype = None
        if normalized_user_type == UserType.ENTITY.value:
            normalized_entity_subtype = normalize_entity_subtype(entity_subtype)
            if normalized_entity_subtype is None:
                raise ValidationError(
                    get_translation("error.validation.failed"),
                    {"entity_subtype": ["Entity subtype must be 'workplace' or 'grocery_store' for entity users"]},
                )
        else:
            if entity_subtype is not None:
                raise ValidationError(
                    get_translation("error.validation.failed"),
                    {"entity_subtype": ["Entity subtype may only be set when user_type is 'entity'"]},
                )

        if normalized_user_type != UserType.ENTITY.value:
            normalized_company_name = None
            normalized_tax_id = None

        # Generate a secure random password that the user will never know
        # This prevents login via password - admin-created users can only be managed via admin panel
        random_password = secrets.token_urlsafe(32)
        secure_password_hash = self._hash_password(random_password)

        # Create the user
        user = User(
            phone=formatted_phone,
            email=formatted_email,
            first_name=first_name.strip(),
            last_name=last_name.strip() if last_name else None,
            password_hash=secure_password_hash,
            user_type=normalized_user_type,
            role=UserRole.CUSTOMER.value,
            status=UserStatus.ACTIVE.value,  # Active so orders can be placed
            is_verified=False,  # Not verified - cannot access cabinet pages
            registration_source=registration_source,
            preferred_language="uz",  # Default language for Uzbekistan
            company_name=normalized_company_name,
            tax_id=normalized_tax_id,
            entity_subtype=(EntitySubtype(normalized_entity_subtype) if normalized_entity_subtype else None),
        )

        db.session.add(user)
        db.session.commit()

        # Log creation with notes if provided
        log_message = (
            f"User created by admin: user_id={user.id}, phone={formatted_phone}, "
            f"created_by_admin_id={created_by_admin_id}"
        )
        if notes:
            log_message += f", notes={notes}"
        logger.info(log_message)

        return user

    def _parse_validate_dob(self, value) -> datetime:
        """Parse, validate, and return a naive UTC-midnight datetime for a date-of-birth value.

        Raises ValidationError (field-keyed on ``date_of_birth``) for:
        - unparseable format (expects ISO YYYY-MM-DD)
        - future dates
        - age outside [10, 100] years (birthday-month corrected)

        Returns a **naive** ``datetime(year, month, day)`` (no tzinfo).  When written
        to the ``date_of_birth`` ``timestamptz`` column in a UTC database session,
        Postgres interprets the naive value as UTC midnight and stores it as
        ``YYYY-MM-DDT00:00:00+00:00``.  Reading it back and slicing ``isoformat()[:10]``
        therefore yields the exact date the user entered — no day shift.  The fix is
        also idempotent under re-save: a tz-aware read-back string such as
        ``2003-05-22T00:00:00+00:00`` parsed here still produces ``date(2003, 5, 22)``
        and the same naive midnight, so admin re-submits never accumulate drift.

        The future/age validation still uses the business-timezone "today" so that
        users who are exactly on the age boundary are judged against the local
        calendar.  ``LoyaltyService.grant_birthday_bonuses`` converts ``date_of_birth``
        to the business timezone on read (00:00 UTC → 05:00 Tashkent = same calendar
        day), so the birthday bonus fires on the correct day.
        """
        from zoneinfo import ZoneInfo
        from shared.constants import DISPLAY_TIMEZONE

        try:
            parsed = datetime.fromisoformat(value).date()
        except (ValueError, TypeError):
            raise ValidationError(
                get_translation("error.validation.failed"),
                {"date_of_birth": ["Invalid date format; expected YYYY-MM-DD"]},
            )

        business_tz = ZoneInfo(DISPLAY_TIMEZONE)
        today_local = datetime.now(business_tz).date()
        if parsed > today_local:
            raise ValidationError(
                get_translation("error.validation.failed"),
                {"date_of_birth": ["Date of birth cannot be in the future"]},
            )
        age = today_local.year - parsed.year - ((today_local.month, today_local.day) < (parsed.month, parsed.day))
        if age < 10 or age > 100:
            raise ValidationError(
                get_translation("error.validation.failed"),
                {"date_of_birth": ["Age must be between 10 and 100 years"]},
            )
        return datetime(parsed.year, parsed.month, parsed.day)

    def update_user_by_admin(
        self,
        user_id: int,
        *,
        first_name: str,
        updated_by_admin_id: int,
        last_name: str = None,
        phone: str = None,
        email: str = None,
        company_name: str = None,
        tax_id: str = None,
        user_type: str = None,
        entity_subtype: Any = ...,
        cod_debt_check_exempt: Optional[bool] = None,
        date_of_birth: Any = ...,
    ) -> User:
        """Update a user from the admin panel using the simplified two-type business model.

        ``cod_debt_check_exempt`` is optional: ``None`` (the default) leaves the flag
        unchanged; passing ``True``/``False`` sets it. Toggling the flag emits a
        high-severity audit log entry recording the admin who made the change.

        A row still typed with the retired value ``staff`` keeps its type, company, tax ID and
        subtype; staff-ness never fences the type (Phase 1, O8/O9).
        """
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError("User not found")

        if not first_name or not first_name.strip():
            raise ValidationError(
                get_translation("error.validation.failed"), {"first_name": ["First name is required"]}
            )

        formatted_phone = None
        if phone:
            phone_validator = PhoneValidator(phone, "phone")
            phone_validator.validate()
            if not phone_validator.is_valid():
                raise ValidationError(
                    get_translation("error.validation.invalid_phone"), {"phone": phone_validator.get_errors()}
                )
            formatted_phone = format_phone_number(phone)
            existing_by_phone = User.query.filter(User.phone == formatted_phone, User.id != user_id).first()
            if existing_by_phone:
                raise ConflictError(get_translation("error.validation.phone_already_exists"))

        formatted_email = None
        if email:
            email_validator = EmailValidator(email, "email")
            email_validator.validate()
            if not email_validator.is_valid():
                raise ValidationError(
                    get_translation("error.validation.invalid_email"), {"email": email_validator.get_errors()}
                )
            formatted_email = email.lower().strip()
            existing_by_email = User.query.filter(User.email == formatted_email, User.id != user_id).first()
            if existing_by_email:
                raise ConflictError(get_translation("api.auth.email_already_exists"))

        current_user_type = user.normalized_user_type
        legacy_staff_type = has_legacy_staff_type(user)
        raw_user_type = user_type if user_type is not None else getattr(user.user_type, "value", user.user_type)
        normalized_user_type = infer_non_staff_user_type(raw_user_type)
        if user_type:
            is_valid, message = SecurityValidator.validate_user_type(user_type)
            if not is_valid:
                raise ValidationError(get_translation("error.validation.failed"), {"user_type": [message]})
            # O8: nobody is given the retired 'staff' type, and a legacy row's type is frozen. Staff-ness
            # (StaffService.is_staff) never fences the type: a promoted customer keeps an editable one.
            if user_type.strip().lower() == UserType.STAFF.value:
                if not legacy_staff_type:
                    raise ValidationError(
                        get_translation("error.validation.failed"),
                        {"user_type": ["Staff users must be managed through staff administration flows"]},
                    )
            elif legacy_staff_type:
                raise ValidationError(
                    get_translation("error.validation.failed"),
                    {"user_type": ["Staff type changes must be managed through staff administration flows"]},
                )
        if legacy_staff_type:
            # O9: a legacy row has no customer type to edit; its company, tax ID and subtype are the only
            # evidence a later re-stamp can use, so a save leaves them as stored.
            company_name, tax_id, entity_subtype = None, None, ...

        normalized_company_name = user.company_name if company_name is None else (company_name.strip() or None)
        normalized_tax_id = user.tax_id if tax_id is None else (tax_id.strip().upper() or None)

        if normalized_tax_id and not legacy_staff_type:  # a legacy row's stored value is left untouched, not checked
            is_valid, message = SecurityValidator.validate_tax_id(normalized_tax_id)
            if not is_valid:
                raise ValidationError(get_translation("error.validation.failed"), {"tax_id": [message]})

        if normalized_user_type == UserType.ENTITY.value and not normalized_company_name:
            raise ValidationError(
                get_translation("error.validation.failed"),
                {"company_name": ["Company name is required for entity users"]},
            )

        # Entity subtype handling on update.
        # `entity_subtype` defaults to the sentinel `...` -- meaning "not provided,
        # leave unchanged". Passing None explicitly clears it. Switching subtype
        # while the user has any non-terminated contract is blocked.
        current_subtype_value = (
            user.entity_subtype.value
            if user.entity_subtype is not None and hasattr(user.entity_subtype, "value")
            else user.entity_subtype
        )
        new_subtype_value: Any = current_subtype_value
        if entity_subtype is not ...:
            if entity_subtype is None:
                new_subtype_value = None
            else:
                new_subtype_value = normalize_entity_subtype(entity_subtype)
                if new_subtype_value is None:
                    raise ValidationError(
                        get_translation("error.validation.failed"),
                        {"entity_subtype": ["Entity subtype must be 'workplace' or 'grocery_store'"]},
                    )

        clears_entity_fields = normalized_user_type != UserType.ENTITY.value and not legacy_staff_type
        if clears_entity_fields:
            new_subtype_value = None

        # THE type-change rule (R3): live contracts block the Individual switch; contracts that are not terminated
        # block a subtype switch or clear, and a first subtype no contract's tracking mode fits (O9).
        if not legacy_staff_type:
            from business_app.services.corporate_contract_service import CorporateContractService

            CorporateContractService().refuse_type_change(
                user_id,
                from_type=current_user_type,
                to_type=normalized_user_type,
                from_subtype=current_subtype_value,
                to_subtype=new_subtype_value,
            )

        # Grocery flag-flip fence (Phase 2 spec §5.8 layer 2): converting a user
        # to ENTITY (any subtype) or to the grocery_store subtype while they are
        # in a wallet cluster or own a place-grouped address would let mirrored
        # grocery money co-mingle with other people's debts. The admin must
        # unlink / ungroup first. Layer 1 = link/group fences; layer 3 = the
        # money-path forced-PERSONAL backstop (Plan 2b).
        becoming_entity = normalized_user_type == UserType.ENTITY.value and current_user_type != UserType.ENTITY.value
        becoming_grocery = (
            new_subtype_value == EntitySubtype.GROCERY_STORE.value
            and current_subtype_value != EntitySubtype.GROCERY_STORE.value
        )
        if becoming_entity or becoming_grocery:
            from business_app.services.customer_link_service import CustomerLinkService

            if CustomerLinkService.is_linked_or_grouped(user):
                raise ValidationError(
                    "Unlink this account and remove its addresses from place groups "
                    "before converting it to an entity/grocery account",
                    error_code="GROCERY_FLAG_BLOCKED_WHILE_LINKED",
                )

        if clears_entity_fields:
            normalized_company_name = None
            normalized_tax_id = None

        # Track COD-exemption flag change so we can audit-log it after the
        # transaction commits. Treat ``None`` as "not provided" and skip the
        # write entirely; only an actual True/False toggles + audits.
        cod_exempt_changed = False
        cod_exempt_old_value: Optional[bool] = None
        if cod_debt_check_exempt is not None:
            cod_exempt_old_value = bool(user.cod_debt_check_exempt)
            new_cod_exempt_value = bool(cod_debt_check_exempt)
            if new_cod_exempt_value != cod_exempt_old_value:
                user.cod_debt_check_exempt = new_cod_exempt_value
                cod_exempt_changed = True

        user.first_name = first_name.strip()
        user.last_name = last_name.strip() if last_name else None
        user.phone = formatted_phone
        user.email = formatted_email
        if not legacy_staff_type:
            user.user_type = normalized_user_type
        user.company_name = normalized_company_name
        user.tax_id = normalized_tax_id
        user.entity_subtype = EntitySubtype(new_subtype_value) if new_subtype_value else None

        # Date of birth: sentinel `...` => leave unchanged; "" / None => clear;
        # otherwise validate (no future, age 10-100) and store local-midnight
        # timestamptz so birthday-bonus matching uses the business calendar.
        if date_of_birth is not ...:
            if date_of_birth:
                user.date_of_birth = self._parse_validate_dob(date_of_birth)
            else:
                user.date_of_birth = None

        db.session.add(user)
        db.session.commit()

        logger.info(
            "User updated by admin: user_id=%s, updated_by_admin_id=%s, user_type=%s",
            user.id,
            updated_by_admin_id,
            getattr(user.user_type, "value", user.user_type),
        )

        # Audit the COD-exemption toggle as a sensitive admin action. This
        # grants/revokes a permanent bypass of the active-COD-debt cap, so
        # severity is HIGH. ``audit_logger`` captures the acting admin's
        # user_id from JWT context automatically.
        if cod_exempt_changed:
            from business_app.utils.audit_logger import audit_logger
            from business_app.models.audit import AuditEventType, AuditSeverity

            new_cod_exempt_value = bool(user.cod_debt_check_exempt)
            audit_logger.log_event(
                event_type=AuditEventType.USER_UPDATED,
                action="cod_debt_check_exempt_toggled",
                severity=AuditSeverity.HIGH,
                resource_type="user",
                resource_id=str(user.id),
                description=(
                    f"COD debt-check exemption {'enabled' if new_cod_exempt_value else 'disabled'} "
                    f"for user {user.id} by admin {updated_by_admin_id}."
                ),
                old_values={"cod_debt_check_exempt": cod_exempt_old_value},
                new_values={"cod_debt_check_exempt": new_cod_exempt_value},
                additional_data={"updated_by_admin_id": updated_by_admin_id},
            )

        # Every customer-type change is audited (R9): the type and the subtype, nothing else.
        if not legacy_staff_type and (current_user_type, current_subtype_value) != (
            normalized_user_type,
            new_subtype_value,
        ):
            from business_app.utils.audit_logger import audit_logger
            from business_app.models.audit import AuditEventType, AuditSeverity

            audit_logger.log_event(
                event_type=AuditEventType.USER_UPDATED,
                action="customer_type_changed",
                severity=AuditSeverity.HIGH,
                resource_type="user",
                resource_id=str(user.id),
                description=f"Customer type of user {user.id} changed by admin {updated_by_admin_id}.",
                old_values={"user_type": current_user_type, "entity_subtype": current_subtype_value},
                new_values={"user_type": normalized_user_type, "entity_subtype": new_subtype_value},
                additional_data={"updated_by_admin_id": updated_by_admin_id},
            )

        return user

    def get_user_permissions(self, user_id: int) -> Dict[str, bool]:
        """Get user permissions based on role"""
        user = User.query.get(user_id)
        if not user:
            return {}

        permissions = {
            "can_view_orders": True,
            "can_place_orders": True,
            "can_view_profile": True,
            "can_edit_profile": True,
            "can_view_analytics": False,
            "can_manage_users": False,
            "can_manage_products": False,
            "can_manage_orders": False,
            "can_manage_delivery": False,
            "can_view_admin_panel": False,
            # The admin Settings page (spec 2026-12-13 §6): derived below from the route guards' own tuple.
            "can_manage_settings": False,
            "can_manage_translations": False,
            # Sales-agent pay (spec §5.6): the admin UI's Compensation nav, route and queries read this;
            # `super_admin_required` on every /admin/sales/pay route states the same rule.
            "can_manage_sales_pay": False,
            # The same-day hold's queue (C14, §5.6): the admin UI's Order approvals nav, route guard
            # and badge read this; `manager_or_higher_required` on OA1-OA3 states the same rule.
            "can_review_agent_orders": False,
            # The Lapsed customers worklist (reorder-reminders spec §9.1, §14): the admin UI's nav item,
            # badge, route guard and Analytics cards read this; `manager_or_higher_required` on every
            # /admin/reorder-reminders route states the same rule.
            "can_manage_lapsed_customers": False,
            # The delivery-time accuracy report (honest-ETA Phase 2, R16): the admin UI's nav item and route guard
            # read this; `manager_or_higher_required` on GET /admin/eta/accuracy states the same rule.
            "can_view_eta_accuracy": False,
            # Shared-place reports (spec 2026-11-10 §4.7): derived below, never set by a role branch.
            "can_review_shared_places": False,
            # Price changes (spec 2026-11-16 §5.2): derived below from the route guards' own tuples.
            "can_view_price_changes": False,
            "can_manage_price_changes": False,
            "can_cancel_announced_price_changes": False,
            # Driver expense claims (spec 2026-11-17 §6.8): derived below from the route guards' own tuple.
            "can_review_driver_expenses": False,
            # Van stock (spec 2026-11-18): derived below from the route guards' own tuples.
            "can_manage_van_stock": False,
            "can_write_off_stock": False,
        }
        # Get role value for comparison (handle both enum and string)
        role_value = user.role.value if hasattr(user.role, "value") else user.role

        logger.info(
            f"USER.ROLE: {user.role}, ROLE VALUE: {role_value}, ADMIN ROLES: {[UserRole.ADMIN.value, UserRole.MANAGER.value]}"  # noqa: E501
        )

        if role_value in [UserRole.ADMIN.value, UserRole.MANAGER.value]:
            permissions.update(
                {
                    "can_view_analytics": True,
                    "can_manage_products": True,
                    "can_manage_orders": True,
                    "can_manage_delivery": True,
                    "can_view_admin_panel": True,
                    "can_manage_translations": role_value == UserRole.ADMIN.value,
                    "can_manage_sales_pay": role_value == UserRole.ADMIN.value,
                    "can_review_agent_orders": True,
                    "can_manage_lapsed_customers": True,
                    "can_view_eta_accuracy": True,
                }
            )
        elif role_value == UserRole.OPERATOR.value:
            permissions.update(
                {
                    "can_view_analytics": True,
                    "can_manage_orders": True,
                    "can_view_admin_panel": True,
                }
            )
        elif role_value == UserRole.DELIVERY_DRIVER.value:
            permissions.update(
                {
                    "can_manage_delivery": True,
                    "can_view_admin_panel": True,
                }
            )

        # Derived from the route guards' own test, never hand-set per role (spec 2026-11-10 §4.7, §9), so a flag
        # cannot promise a button its route refuses. Only ADMIN holds `manage_users` today; a MANAGER does not.
        # - can_manage_users: the link and place-group write buttons read it (LinkedAccountsPanel,
        #   GroupedAddressesPanel, PlaceGroupPanel, PlaceGroupCard, PlaceGroupConfirmModal);
        #   `validate_admin_action(["manage_users"])` guards those link and place-group routes.
        permissions["can_manage_users"] = has_admin_permission(user, ("manage_users",))
        # - can_review_shared_places: the Users page's Driver reports tab and the Users menu badge read it;
        #   `validate_admin_action(list(SHARED_PLACE_REVIEW_PERMISSIONS))` guards every /admin/shared-place-cases route.
        permissions["can_review_shared_places"] = has_admin_permission(user, SHARED_PLACE_REVIEW_PERMISSIONS)
        # - the price-change flags: the Price changes page, its schedule/edit/cancel buttons and the announced-change
        #   cancel read them; `validate_admin_action` over the same tuples guards every /admin/price-changes route.
        permissions["can_view_price_changes"] = has_admin_permission(user, PRICE_CHANGE_VIEW_PERMISSIONS)
        permissions["can_manage_price_changes"] = has_admin_permission(user, PRICE_CHANGE_MANAGE_PERMISSIONS)
        permissions["can_cancel_announced_price_changes"] = has_admin_permission(
            user, PRICE_CHANGE_CANCEL_ANNOUNCED_PERMISSIONS
        )
        # - can_review_driver_expenses: the Driver expenses page, its menu entry and badge read it;
        #   `validate_admin_action(list(DRIVER_EXPENSE_REVIEW_PERMISSIONS))` guards every /admin/driver-expenses route.
        permissions["can_review_driver_expenses"] = has_admin_permission(user, DRIVER_EXPENSE_REVIEW_PERMISSIONS)
        # - can_manage_van_stock / can_write_off_stock: the Van stock page and its write-off button read them;
        #   `validate_admin_action` over the same tuples guards every /admin/vehicles and /admin/van-stock route.
        #   Write-off is admin-only: no role is granted "write_off_stock" by name, only the "all" wildcard.
        permissions["can_manage_van_stock"] = has_admin_permission(user, STOCK_MANAGE_PERMISSIONS)
        permissions["can_write_off_stock"] = has_admin_permission(user, STOCK_WRITE_OFF_PERMISSIONS)
        # - can_manage_settings: the Settings menu item and page read it; `validate_admin_action` over the same tuple
        #   guards every /admin/settings route. Admin-only: no role is granted "manage_settings" by name.
        permissions["can_manage_settings"] = has_admin_permission(user, SETTINGS_MANAGE_PERMISSIONS)

        return permissions

    def get_user_profile_data(self, user_id: int) -> Dict[str, Any]:
        """Get profile payload for a user."""
        from business_app.services.loyalty_service import LoyaltyService
        from business_app.services.staff_service import StaffService

        user = User.query.get(user_id)
        if not user:
            raise NotFoundError(get_translation("error.not_found"))

        return {
            "id": user.id,
            "email": user.email,
            "phone": user.phone,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "full_name": user.full_name,
            "contact_email": user.contact_email,
            "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
            "gender": user.gender.value if hasattr(user.gender, "value") else user.gender,
            "role": user.role.value if hasattr(user.role, "value") else user.role,
            "is_staff": StaffService.is_staff(user),
            "status": user.status.value if hasattr(user.status, "value") else user.status,
            "email_verified": user.email_verified_at is not None,
            "phone_verified": user.phone_verified_at is not None,
            "created_at": user.created_at.isoformat(),
            "last_login": user.last_login.isoformat() if user.last_login else None,
            "preferred_language": getattr(user, "preferred_language", "en"),
            "loyalty_eligible": LoyaltyService.is_user_loyalty_eligible(user),
            "permissions": self.get_user_permissions(user_id),
        }

    def get_user_addresses(self, user_id: int) -> List[UserAddress]:
        """Get all addresses for a user."""
        return UserAddress.query.filter_by(user_id=user_id).all()

    def add_user_address(
        self,
        user_id: int,
        data: Dict[str, Any],
        *,
        confirm_duplicate: bool = False,
        point_source: Optional[str] = None,
        commit: bool = True,
    ) -> UserAddress:
        """Create address for a user. A point within the duplicate radius of one of their saved addresses is
        refused with a 409 naming it, unless `confirm_duplicate`; `point_source` decides whether a move of the
        nearest one is offered (only a pin the customer placed). `commit=False` flushes instead, for a caller
        whose transaction the address is one step of."""
        from business_app.services.address_guard_service import assert_not_duplicate, is_placed_pin

        # Enforce the delivery-zone SSOT before persisting any coordinate.
        ensure_within_delivery_zone(data.get("latitude"), data.get("longitude"))
        assert_not_duplicate(
            user_id,
            data.get("latitude"),
            data.get("longitude"),
            apartment_number=data.get("apartment_number"),
            confirmed=confirm_duplicate,
            offer_move=is_placed_pin(point_source, data.get("latitude"), data.get("longitude")),
        )

        if data.get("is_default", False):
            UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})

        address = UserAddress(
            user_id=user_id,
            title=data["title"],
            full_address=data.get("full_address", ""),
            street_address=data.get("street_address"),
            city=data.get("city", "Tashkent"),
            district=data.get("district"),
            postal_code=data.get("postal_code"),
            country=data.get("country", "Uzbekistan"),
            latitude=data.get("latitude"),
            longitude=data.get("longitude"),
            is_default=data.get("is_default", False),
            is_business=data.get("is_business", False),
            delivery_instructions=data.get("delivery_instructions", data.get("delivery_notes")),
            landmark=data.get("landmark"),
            floor_number=data.get("floor_number"),
            apartment_number=data.get("apartment_number"),
        )
        db.session.add(address)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return address

    def update_user_address(
        self, user_id: int, address_id: int, data: Dict[str, Any], *, confirm_duplicate: bool = False
    ) -> UserAddress:
        """Update address fields for a user-owned address. A change of the pin goes through the one pin-change path
        (zone, the customer pin rules, the duplicate question, the open orders redirected); every other edit is the
        plain write, which never carries a point."""
        from business_app.services.address_pin_service import CUSTOMER_UPDATABLE_FIELDS, AddressPinService

        address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()
        if not address:
            raise NotFoundError(get_translation("api.auth.address_not_found"))

        AddressPinService.edit(
            address,
            data,
            actor=db.session.get(User, user_id),
            customer_rules=True,
            confirm_duplicate=confirm_duplicate,
            fields=CUSTOMER_UPDATABLE_FIELDS,
        )

        # The same "one default per user" rule as add_user_address / set_default_user_address: the website's
        # address wizard sends is_default on edit, which used to be dropped silently. False never un-defaults
        # (that would leave the user with no default address); another address becoming default does.
        if data.get("is_default") and not address.is_default:
            UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})
            address.is_default = True

        db.session.commit()
        return address

    def move_user_address(
        self,
        user_id: int,
        address_id: int,
        data: Dict[str, Any],
        *,
        point_source: Optional[str],
        confirm_duplicate: bool = False,
    ) -> UserAddress:
        """Move a saved address to a pin the customer placed (spec §6.3): the bot's and the website's Move and the
        bot's Edit location. The address keeps its id; `AddressPinService.move` decides what else a move writes, and
        sends a pin that really moves through the one pin-change path (zone, the customer pin rules, the duplicate
        question, the open orders redirected). A point within the tolerance moves, records and sends nothing."""
        from business_app.services.address_guard_service import is_placed_pin
        from business_app.services.address_pin_service import AddressPinService

        address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()
        if not address:
            raise NotFoundError(get_translation("api.auth.address_not_found"))
        if not is_placed_pin(point_source, data.get("latitude"), data.get("longitude")):
            raise ValidationError(
                get_translation("api.addresses.error.move_needs_pin"), error_code="ADDRESS_MOVE_NEEDS_PIN"
            )

        AddressPinService.move(address, data, actor=db.session.get(User, user_id), confirm_duplicate=confirm_duplicate)
        db.session.commit()
        return address

    def delete_user_address(self, user_id: int, address_id: int) -> None:
        """Delete a user-owned address."""
        address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()
        if not address:
            raise NotFoundError(get_translation("api.auth.address_not_found"))

        # Spec §7.3: a grouped address has no balance row of its own, so the
        # IntegrityError below never fires for exactly the members who share a
        # pool. The route's @handle_api_exception already forwards error_code.
        from business_app.services.corporate_contract_service import CorporateContractService
        from business_app.services.customer_link_service import CustomerLinkService

        CustomerLinkService.assert_address_not_in_place_group(address_id)
        CorporateContractService.assert_address_not_on_contract(address_id)

        from business_app.models.subscription import Subscription

        has_subscription_reference = (
            Subscription.query.filter_by(
                user_id=user_id,
                delivery_address_id=address_id,
            ).first()
            is not None
        )
        if has_subscription_reference:
            message = get_translation("api.addresses.error.in_use_by_subscription")
            if message == "api.addresses.error.in_use_by_subscription":
                message = "Cannot delete an address used by subscriptions"
            raise ValidationError(message)

        if address.is_default:
            other_addresses_count = UserAddress.query.filter(
                UserAddress.user_id == user_id,
                UserAddress.id != address_id,
            ).count()
            if other_addresses_count > 0:
                raise ValidationError(get_translation("error.forbidden"))

        try:
            db.session.delete(address)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            # Orders, bottle balances and the like keep a foreign key to the address. The customer reads this
            # message (website cabinet, bot), so it is a translation, not the old hard-coded English sentence.
            message = get_translation("web.checkout.addr.in_use")
            if message == "web.checkout.addr.in_use":
                message = "Cannot delete an address referenced by existing records"
            raise ValidationError(message)

    def set_default_user_address(self, user_id: int, address_id: int) -> UserAddress:
        """Set a specific user-owned address as default."""
        address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()
        if not address:
            raise NotFoundError(get_translation("api.auth.address_not_found"))

        UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})
        address.is_default = True
        db.session.commit()
        return address

    def update_user_profile_data(self, user_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        """Update allowed profile fields and return standardized payload."""
        user = User.query.get(user_id)
        if not user:
            raise NotFoundError(get_translation("user_not_found"))

        phone_update_attempted = False

        if "first_name" in data:
            user.first_name = data["first_name"]
        if "last_name" in data:
            user.last_name = data["last_name"]
        if "phone" in data:
            phone_update_attempted = True
        if "date_of_birth" in data:
            date_value = data["date_of_birth"]
            if date_value:
                user.date_of_birth = self._parse_validate_dob(date_value)
            else:
                user.date_of_birth = None
        if "gender" in data:
            user.gender = data["gender"]
        if "preferred_language" in data:
            user.preferred_language = data["preferred_language"]

        user.updated_at = datetime.now(timezone.utc)
        db.session.commit()

        user_data = {
            "id": user.id,
            "email": user.email,
            "phone": user.phone,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "full_name": user.full_name,
            "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
            "gender": user.gender.value if hasattr(user.gender, "value") else user.gender,
            "role": user.role.value if hasattr(user.role, "value") else user.role,
            "status": user.status.value if hasattr(user.status, "value") else user.status,
            "preferred_language": user.preferred_language,
            "updated_at": user.updated_at.isoformat(),
        }

        return {
            "user": user_data,
            "phone_update_attempted": phone_update_attempted,
        }

    def check_phone_availability_for_telegram(self, phone: str, telegram_id: str) -> Dict[str, Any]:
        """Check whether a phone can be linked from a telegram flow."""
        from business_app.services.cross_platform_sync_service import CrossPlatformSyncService
        from business_app.utils.validators import normalize_phone_number

        normalized_phone = normalize_phone_number(phone)
        telegram_id_str = str(telegram_id)

        # Invalid / un-normalizable input must never degrade into
        # filter_by(phone=None) -> WHERE phone IS NULL (arbitrary-row collision).
        if not normalized_phone:
            return {"available": True, "can_link": False, "existing_user_masked": None}

        existing_user = User.query.filter_by(phone=normalized_phone).first()

        if not existing_user:
            return {
                "available": True,
                "can_link": False,
                "existing_user_masked": None,
            }

        if existing_user.telegram_id and str(existing_user.telegram_id) == telegram_id_str:
            return {
                "available": True,
                "can_link": False,
                "existing_user_masked": None,
            }

        user_status = (
            existing_user.status.value if isinstance(existing_user.status, UserStatus) else existing_user.status
        )
        caller = User.query.filter_by(telegram_id=telegram_id_str).first()
        can_link = (
            existing_user.telegram_id is None
            and user_status == UserStatus.ACTIVE.value
            and existing_user.registration_source in TELEGRAM_SELF_LINK_SOURCES
            # A banned or deactivated account never merges: its login would sign in again (R8d)
            and may_sign_in(caller)
            # Never offer a merge that auto_link_accounts would refuse
            and not CrossPlatformSyncService.merge_blocked_by_canonical_link(existing_user, caller)
            and not CrossPlatformSyncService.merge_blocked_by_contract(caller)
            and not CrossPlatformSyncService.merge_blocked_by_staff(kept=existing_user, deleted=caller)
        )

        existing_user_masked = None
        if can_link:
            existing_user_masked = {
                "name": mask_person_name(existing_user.first_name, existing_user.last_name),
                "email": mask_account_email(existing_user.email),
                "registration_source": existing_user.registration_source,
            }

        return {
            "available": False,
            "can_link": can_link,
            "existing_user_masked": existing_user_masked,
        }

    def send_phone_link_otp(self, phone: str, telegram_id: str) -> Dict[str, Any]:
        """Store linking intent and send OTP for phone-account linking."""
        from business_app.services.cross_platform_sync_service import CrossPlatformSyncService
        from business_app.utils.validators import normalize_phone_number
        import json

        normalized_phone = normalize_phone_number(phone)
        if not normalized_phone:
            raise ValidationError(get_translation("error.validation.invalid_phone"))

        telegram_user = User.query.filter_by(telegram_id=str(telegram_id)).first()
        if not telegram_user:
            raise NotFoundError(get_translation("api.auth.telegram_user_not_found"))

        web_user = User.query.filter_by(phone=normalized_phone).first()
        if not web_user:
            raise NotFoundError(get_translation("api.auth.phone_account_not_found"))

        if web_user.telegram_id:
            raise ConflictError(get_translation("api.auth.phone_already_linked_to_telegram"))

        web_user_status = web_user.status.value if isinstance(web_user.status, UserStatus) else web_user.status
        if web_user_status != UserStatus.ACTIVE.value:
            raise ConflictError(get_translation("api.auth.phone_account_inactive"))

        CrossPlatformSyncService.refuse_staff_merge(kept=web_user, deleted=telegram_user)

        # The merge would refuse it after the code, and a banned or deactivated caller never merges
        # (R8d): send no SMS for either
        if not may_sign_in(telegram_user) or CrossPlatformSyncService.merge_blocked_by_canonical_link(
            web_user, telegram_user
        ):
            raise ConflictError(get_translation("api.auth.accounts_linking_failed"))
        # The bot account the merge would absorb holds an address on a company contract or is a contract's contact
        CrossPlatformSyncService.refuse_contract_merge(telegram_user)

        link_key = f"phone_link:{telegram_id}"
        link_data = {
            "phone": normalized_phone,
            "web_user_id": web_user.id,
            "telegram_user_id": telegram_user.id,
        }
        self.redis_client.setex(link_key, get_setting("PHONE_LINK_TTL_SECONDS"), json.dumps(link_data))

        success = self.send_verification_sms(telegram_user.id, normalized_phone)
        if not success:
            raise ValidationError(get_translation("api.auth.otp_send_failed"))

        return {
            "phone_masked": (
                normalized_phone[:7] + "****" + normalized_phone[-2:] if len(normalized_phone) > 9 else "***"
            )
        }

    def verify_phone_link_and_merge_accounts(self, telegram_id: str, otp: str) -> Dict[str, Any]:
        """Verify OTP for linking and merge telegram account into web account.

        The account that owns the phone (`web_user`) always survives (spec 2026-10-19 R8a), so the
        user and tokens returned are its own.
        """
        import json
        from business_app.services.cross_platform_sync_service import (
            MERGE_REFUSED_FOR_GOOD,
            CrossPlatformSyncService,
            cross_platform_sync_service,
        )

        # Every refusal carries an `error_code`: the bot branches on it, never on the translated message.
        link_key = f"phone_link:{telegram_id}"
        link_data_raw = self.redis_client.get(link_key)
        if not link_data_raw:
            raise NotFoundError(get_translation("api.auth.pending_link_not_found"), error_code="OTP_EXPIRED")

        link_data = json.loads(link_data_raw.decode("utf-8"))
        web_user_id = link_data["web_user_id"]
        telegram_user_id = link_data["telegram_user_id"]

        telegram_user = User.query.get(telegram_user_id)
        if not telegram_user:
            raise NotFoundError(get_translation("api.auth.telegram_user_not_found"), error_code="USER_NOT_FOUND")

        # One of the two became staff since the code was sent: refused before anything is written or the code is used
        try:
            CrossPlatformSyncService.refuse_staff_merge(kept=User.query.get(web_user_id), deleted=telegram_user)
        except ConflictError:
            self.redis_client.delete(link_key)
            raise

        # Capture the OTP + its remaining TTL before verifying. verify_phone
        # consumes the code on success; if the destructive merge below then
        # fails, we restore the code so the customer's retry with the SAME
        # (correct) code isn't rejected as invalid (prod incident 2026-06-23).
        otp_key = f"sms_verification:{telegram_user_id}"
        otp_ttl = self.redis_client.ttl(otp_key)

        # The code must have gone to the number being linked: /send-otp, /change-phone
        # and resend keep codes for the caller's own numbers under the same key. None left for it
        # means its three minutes are up (or another flow replaced it): start again.
        staged_phone = link_data.get("phone")
        if not staged_phone or not self._sms_code_was_sent_to(telegram_user_id, staged_phone):
            raise ValidationError(get_translation("api.auth.link_otp_invalid"), error_code="OTP_EXPIRED")

        success = self.verify_phone(telegram_user_id, otp)
        if not success:
            raise ValidationError(get_translation("api.auth.link_otp_invalid"), error_code="INVALID_OTP")

        try:
            web_user = User.query.get(web_user_id)
            if not web_user:
                raise NotFoundError(get_translation("api.auth.web_account_not_found"), error_code="USER_NOT_FOUND")

            # Re-assert the invariants that held at staging time — the redis link
            # state is stale/untrusted, and these guard the destructive merge below
            # against account-takeover (e.g. web_user got a telegram_id, the phone
            # changed, or the account was deactivated since the OTP was issued).
            web_status = web_user.status.value if isinstance(web_user.status, UserStatus) else web_user.status
            if (
                not staged_phone
                or web_user.phone != staged_phone
                or web_user.telegram_id is not None
                or web_status != UserStatus.ACTIVE.value
            ):
                # Drop the poisoned link intent so a retry can't re-enter this flow.
                self.redis_client.delete(link_key)
                raise ConflictError(
                    get_translation("api.auth.phone_already_linked_to_telegram"), error_code="PHONE_LINK_NOT_AVAILABLE"
                )
            # An address of the caller was put on a company contract, or the caller became a contract's contact,
            # since the code was sent
            if CrossPlatformSyncService.merge_blocked_by_contract(telegram_user):
                self.redis_client.delete(link_key)
                CrossPlatformSyncService.refuse_contract_merge(telegram_user)
            # The caller was banned or deactivated since the code was sent (R8d)
            if not may_sign_in(telegram_user):
                self.redis_client.delete(link_key)
                raise ConflictError(
                    get_translation("api.auth.accounts_linking_failed"), error_code="ACCOUNTS_LINKING_FAILED"
                )

            now_utc = datetime.now(timezone.utc)
            telegram_user.is_verified = True
            web_user.is_verified = True
            web_user.phone_verified_at = now_utc
            db.session.commit()

            result = cross_platform_sync_service.auto_link_accounts(
                primary_user=web_user,
                secondary_user=telegram_user,
                link_type="merge",
            )
            if not result.get("success"):
                # The reason is an exception's text (a database error, a refusal in English): it goes
                # to the log (the merge already logged its traceback as an error), and the customer
                # gets the seeded message in their language.
                logger.warning(
                    "Phone-link merge of user %s into user %s failed: %s",
                    telegram_user_id,
                    web_user_id,
                    result.get("error"),
                )
                # A role or a contract was given while the merge was starting: this reason is the customer's own
                # sentence
                if result.get("error_code") in MERGE_REFUSED_FOR_GOOD:
                    self.redis_client.delete(link_key)
                    raise ConflictError(result["error"], error_code=result["error_code"])
                raise ValidationError(
                    get_translation("api.auth.accounts_linking_failed"), error_code="ACCOUNTS_LINKING_FAILED"
                )
        except Exception:
            # The OTP was valid; only a downstream step failed. Restore the code
            # (with its remaining TTL) so a retry doesn't hit a false "invalid OTP".
            if isinstance(otp_ttl, int) and otp_ttl > 0:
                self._store_sms_code(telegram_user_id, otp, format_phone_number(staged_phone), otp_ttl)
            raise

        self.redis_client.delete(link_key)
        return {
            "user": web_user,
            "tokens": self._generate_tokens(web_user),
            "linked": True,
        }

    # Private methods
    def _store_sms_code(self, user_id: int, otp: str, sent_to: str, ttl: int) -> None:
        """Keep the user's current SMS code with the number it went to: it proves possession of that number only."""
        self.redis_client.setex(f"sms_verification:{user_id}", ttl, otp)
        self.redis_client.setex(f"sms_verification_phone:{user_id}", ttl, sent_to)

    def _forget_sms_code(self, user_id: int) -> None:
        """Drop the user's current SMS code and the number it went to."""
        self.redis_client.delete(f"sms_verification:{user_id}", f"sms_verification_phone:{user_id}")

    def _sms_code_was_sent_to(self, user_id: int, phone: str) -> bool:
        """Whether the user's current SMS code went to this number. Every flow keeps one code per user."""
        sent_to = self.redis_client.get(f"sms_verification_phone:{user_id}")
        return bool(sent_to) and sent_to.decode() == format_phone_number(phone)

    def sms_code_resend_wait(self, user_id: int, phone: str) -> int:
        """
        Seconds before another code may go to this number: what is left of the user's current code when that code
        went to it, else 0. A new code to a number goes out only once the one it holds expires (owner, 2026-11-14),
        so send_phone_verification_code refuses it before then and the page's countdown shows "send a new code" at
        expiry. Another number (a typo fixed) waits for nothing. Rounded up, so a client counting it down never asks a
        moment early.
        """
        if not self._sms_code_was_sent_to(user_id, phone):
            return 0
        left_ms = self.redis_client.pttl(f"sms_verification:{user_id}")
        return -(-left_ms // 1000) if isinstance(left_ms, int) and left_ms > 0 else 0

    def _validate_registration_data(
        self, email: Optional[str], password: str, phone: Optional[str], first_name: str, last_name: Optional[str]
    ):
        """
        Validate registration data.

        At least one of email or phone must be provided.
        Last name is optional.
        """
        errors = {}

        # At least email or phone must be provided
        if not email and not phone:
            errors["email"] = ["Either email or phone number is required"]
            errors["phone"] = ["Either email or phone number is required"]

        # Validate email if provided
        if email:
            email_validator = EmailValidator(email, "email")
            email_validator.validate()
            if not email_validator.is_valid():
                errors["email"] = email_validator.get_errors()

        # Validate password (always required)
        password_validator = PasswordValidator(password, "password")
        password_validator.validate()
        if not password_validator.is_valid():
            errors["password"] = password_validator.get_errors()

        # Validate phone if provided
        if phone:
            phone_validator = PhoneValidator(phone, "phone")
            phone_validator.validate()
            if not phone_validator.is_valid():
                errors["phone"] = phone_validator.get_errors()

        # Validate first name (required)
        if not first_name or not first_name.strip():
            errors["first_name"] = ["First name is required"]

        # Last name is optional - no validation needed

        if errors:
            raise ValidationError(get_translation("error.validation.failed"), errors)

    def _hash_password(self, password: str) -> str:
        """Hash password with configured bcrypt rounds"""
        return hash_password(password)

    def _set_chosen_password(self, user: User, password: str) -> None:
        """Store a password the person chose: its hash, and when (`password_set_at`, read by has_website_password).

        The one writer for every door where someone types a password: register (web, email, the admin create-user
        form), phone register, reset and change. A random or placeholder secret never comes through here, and the
        bcrypt re-hash at login (_verify_password) keeps the old stamp: the password is the same one.
        """
        user.password_hash = self._hash_password(password)
        user.password_set_at = datetime.now(timezone.utc)

    def _verify_password(self, password: str, password_hash: str) -> bool:
        """Verify password and optionally rehash if needed"""
        # Verify password
        is_valid = verify_password(password, password_hash)

        # If verification successful and rehashing is enabled, check if hash needs update
        if is_valid and current_app.config.get("PASSWORD_REHASH_ON_LOGIN", True):
            if needs_password_rehash(password_hash):
                try:
                    # Find user and update password hash with new rounds
                    user = User.query.filter(User.password_hash == password_hash).first()
                    if user:
                        new_hash = self._hash_password(password)
                        user.password_hash = new_hash
                        db.session.commit()
                        logger.info(f"Password hash updated for user {user.id} with new bcrypt rounds")
                except Exception:
                    logger.exception("Failed to update password hash")
                    # Don't fail login due to rehashing error

        return is_valid

    def _generate_tokens(self, user: User) -> Dict[str, str]:
        """Generate JWT tokens using TokenService"""
        from business_app.services.token_service import TokenService

        token_service = TokenService()

        # Use the new TokenService for comprehensive token management
        return token_service.generate_tokens(user)

    def _generate_verification_token(self, user_id: int, token_type: str) -> str:
        """Generate verification token"""
        token = generate_random_string(32)
        key = f"verification:{token_type}:{token}"

        # The link works for the admin's VERIFICATION_LINK_TTL_HOURS (the email states the same number)
        self.redis_client.setex(key, get_setting("VERIFICATION_LINK_TTL_HOURS") * 3600, user_id)

        return token

    def _verify_verification_token(self, token: str, token_type: str) -> Optional[int]:
        """Verify verification token"""
        key = f"verification:{token_type}:{token}"
        user_id = self.redis_client.get(key)

        if user_id:
            # Delete token after use
            self.redis_client.delete(key)
            return int(user_id)

        return None

    def _send_verification_notifications(self, user: User):
        """Send verification notifications"""
        try:
            # Send email verification
            if user.email:
                self.send_verification_email(user.id)
        except Exception as e:
            logger.warning(f"Failed to send email verification for user {user.id}: {e}")

        try:
            # Send SMS verification
            if user.phone:
                self.send_verification_sms(user.id)
        except Exception as e:
            logger.warning(f"Failed to send SMS verification for user {user.id}: {e}")

    def _send_password_change_telegram_notification(self, user: User, event_type: str = "change"):
        """
        Send telegram notification when password is changed or reset.

        Args:
            user: User whose password was changed
            event_type: 'change' or 'reset'
        """
        if not user.telegram_id:
            return

        try:
            from ..tasks.notification_tasks import send_telegram_security_alert_task

            event_messages = {"change": "Your password was changed", "reset": "Your password was reset"}

            message = event_messages.get(event_type, "Your password was updated")

            send_telegram_security_alert_task.delay(user_id=user.id, alert_type="password_change", message=message)

            logger.info(f"Telegram password {event_type} notification queued for user {user.id}")

        except Exception as e:
            logger.warning(f"Failed to send telegram password notification for user {user.id}: {e}")

    def _send_account_locked_notification(self, user: User, lockout_until: datetime):
        """
        Send notification when account is locked due to failed login attempts.

        Alerts user via SMS and Telegram about potential unauthorized access.

        Args:
            user: User whose account was locked
            lockout_until: When the lockout expires
        """
        try:
            from ..tasks.notification_tasks import send_account_locked_notification_task

            # Calculate lockout duration in minutes
            lockout_minutes = self.lockout_duration // 60

            send_account_locked_notification_task.delay(
                user_id=user.id, lockout_until=lockout_until.isoformat(), lockout_minutes=lockout_minutes
            )

            logger.info(f"Account locked notification queued for user {user.id}")

        except Exception as e:
            logger.warning(f"Failed to queue account locked notification for user {user.id}: {e}")

    def _create_user_session(self, user_id: int, access_token: str):
        """Create user session record"""
        session = UserSession(
            user_id=user_id,
            session_token=self._get_token_jti(access_token),
            ip_address=request.remote_addr if request else None,
            user_agent=request.headers.get("User-Agent") if request else None,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=get_setting("SESSION_RECORD_ACTIVE_HOURS")),
        )

        db.session.add(session)
        db.session.commit()

    def _update_user_session(self, user_id: int, access_token: str):
        """Update user session with new token"""
        # End current sessions
        UserSession.query.filter_by(user_id=user_id, is_active=True).update(
            {"is_active": False, "ended_at": datetime.now(timezone.utc)}
        )

        # Create new session
        self._create_user_session(user_id, access_token)

    def _end_user_session(self, user_id: int, access_token: str):
        """End user session"""
        jti = self._get_token_jti(access_token)
        session = UserSession.query.filter_by(user_id=user_id, session_token=jti, is_active=True).first()

        if session:
            session.is_active = False
            session.ended_at = datetime.now(timezone.utc)
            db.session.commit()

    def _get_token_jti(self, token: str) -> str:
        """Get JWT ID from token"""
        try:
            from flask_jwt_extended import decode_token

            decoded = decode_token(token)
            return decoded.get("jti", "")
        except:  # noqa: E722
            return ""

    # Removed _blacklist_token method - now using TokenService.blacklist_token_by_string()

    @staticmethod
    def _account_lockout_keys(user_id: int) -> Tuple[str, str]:
        """The Redis attempt counter and lock of one account: its address and its number, typed in any format,
        spend this one budget of wrong passwords."""
        return RedisKeyspace.sign_in_attempts(user_id), RedisKeyspace.sign_in_lockout(user_id)

    @staticmethod
    def _unknown_identifier_lockout_keys(identifier: str) -> Tuple[str, str]:
        """The Redis attempt counter and lock of an identifier that names no account, so it is refused like one."""
        return RedisKeyspace.sign_in_attempts_unknown(identifier), RedisKeyspace.sign_in_lockout_unknown(identifier)

    def _check_account_lockout(self, keys: Tuple[str, str], user: Optional[User] = None):
        """Refuse while the Redis lock `keys` (`_account_lockout_keys` / `_unknown_identifier_lockout_keys`) holds
        or, as the fallback that survives a Redis restart, while the account's own DB lock (`user`) runs."""
        # Check Redis first (primary lockout mechanism)
        attempts_key, lockout_key = keys
        attempts = self.redis_client.get(attempts_key)

        if attempts and int(attempts) >= self.max_login_attempts:
            if self.redis_client.exists(lockout_key):
                raise ValidationError(get_translation("api.auth.account_locked"))

        if user is None:
            return

        # Also check database as fallback (in case Redis was restarted)
        try:
            if user.account_locked_until:
                if ensure_utc(user.account_locked_until) > datetime.now(timezone.utc):
                    raise ValidationError(get_translation("api.auth.account_locked"))
                else:
                    # Lockout has expired, clear it
                    user.account_locked_until = None
                    user.failed_login_attempts = 0
                    db.session.commit()
        except ValidationError:
            raise
        except Exception:
            logger.exception("Error checking DB lockout")

    def _increment_failed_attempts(self, keys: Tuple[str, str], user: Optional[User] = None):
        """Count a wrong password against `keys`; at the limit lock them and, in the DB, the account `user`."""
        attempts_key, lockout_key = keys
        # The count runs out lockout_duration after the last wrong password, never before the lock it sets
        attempts, _ = count_in_window(self.redis_client, attempts_key, self.lockout_duration, sliding=True)

        if attempts >= self.max_login_attempts:
            # Set Redis lockout key
            self.redis_client.setex(lockout_key, self.lockout_duration, "1")

            # Also update account_locked_until in database for persistence
            # This allows admin to see/unlock accounts and survives Redis restarts
            if user is None:
                return
            try:
                lockout_until = datetime.now(timezone.utc) + timedelta(seconds=self.lockout_duration)

                user.account_locked_until = lockout_until
                user.failed_login_attempts = attempts
                db.session.commit()
                logger.warning(f"Account locked for user {user.id} until {lockout_until}")

                # Send notification about account lockout
                self._send_account_locked_notification(user, lockout_until)
            except Exception:
                logger.exception("Failed to update account_locked_until in DB")
                # Don't fail the overall operation - Redis lockout still works

    def _reset_failed_attempts(self, keys: Tuple[str, str], user: Optional[User] = None):
        """Clear the count and lock `keys` and, when given, the account's DB lock."""
        self.redis_client.delete(*keys)

        if user is None:
            return

        # Also clear account_locked_until in database
        try:
            if user.account_locked_until or user.failed_login_attempts > 0:
                user.account_locked_until = None
                user.failed_login_attempts = 0
                db.session.commit()
                logger.info(f"Account lockout cleared for user {user.id}")
        except Exception:
            logger.exception("Failed to clear account_locked_until in DB")

    def unlock_user_account(self, user_id: int, admin_user_id: int) -> bool:
        """
        Unlock a locked user account (admin action).

        Clears both Redis lockout keys and DB account_locked_until field.
        Logs the action to audit trail.

        Args:
            user_id: ID of user to unlock
            admin_user_id: ID of admin performing the unlock

        Returns:
            True if unlock was successful

        Raises:
            NotFoundError: If user doesn't exist
        """
        user = User.query.get(user_id)
        if not user:
            from business_app.utils.exceptions import NotFoundError

            raise NotFoundError(f"User {user_id} not found")

        # Clear the account's Redis lockout: one budget for its address and its number in any format (before, only
        # the email's counter was cleared, so a customer locked out by phone stayed locked)
        self._reset_failed_attempts(self._account_lockout_keys(user.id))

        # Clear DB fields
        was_locked = user.account_locked_until is not None
        user.account_locked_until = None
        user.failed_login_attempts = 0
        db.session.commit()

        # Log to audit trail via the central audit logger (auto-populates
        # event_id, severity/action and request context). Routed through an
        # existing enum member — account unlock is a user-status change.
        try:
            from business_app.utils.audit_logger import audit_logger
            from business_app.models.audit import AuditEventType, AuditSeverity

            audit_logger.log_event(
                event_type=AuditEventType.USER_STATUS_CHANGED,
                action="unlock_account",
                severity=AuditSeverity.HIGH,
                resource_type="user",
                resource_id=str(user_id),
                description=f"Account unlocked for user {user_id} by admin {admin_user_id}.",
                additional_data={"admin_user_id": admin_user_id, "was_locked": was_locked},
            )
        except Exception as e:
            logger.warning(f"Failed to create audit log for account unlock: {e}")

        logger.info(f"Admin {admin_user_id} unlocked account for user {user_id}")
        return True

    def _is_telegram_only_user(self, user: User) -> bool:
        """
        Check if user is telegram-only (hasn't set web password yet)

        Args:
            user: User object

        Returns:
            True if user is telegram-only, False otherwise
        """
        return (
            user.registration_source == "telegram"
            and user.email
            and user.email.startswith("telegram_")
            and user.email.endswith("@bot.internal")
        )

    def authenticate_telegram_user(
        self, telegram_id: int, username: str = None, first_name: str = None, last_name: str = None
    ) -> Tuple[User, Dict[str, str]]:
        """
        Authenticate user via Telegram ID. Creates a new user if not found.

        Args:
            telegram_id: Telegram user ID
            username: Telegram username (optional)
            first_name: Telegram first name (optional)
            last_name: Telegram last name (optional)

        Returns:
            Tuple of (User object, tokens dict)

        Raises:
            UnauthorizedError: If authentication fails
        """
        logger.info("=== TELEGRAM USER AUTHENTICATION START ===")
        logger.info(f"Authenticating telegram user: {telegram_id}")
        logger.info(
            "User info sent: has_username=%s, has_first_name=%s, has_last_name=%s",
            bool(username),
            bool(first_name),
            bool(last_name),
        )

        # Find user by telegram_id
        logger.info(f"Searching for user with telegram_id: {telegram_id}")
        user = User.query.filter_by(telegram_id=str(telegram_id)).first()
        logger.info(f"Database lookup result: {'User found' if user else 'User not found'}")

        if not user:
            # Create a new user with telegram_id in unified table
            logger.info("Creating new telegram user in unified table...")
            try:
                # Generate a secure random password that the user will never use
                # Telegram users will set their own password if they want web access
                random_password = secrets.token_urlsafe(32)
                secure_password_hash = self._hash_password(random_password)

                user = User(
                    telegram_id=str(telegram_id),
                    first_name=first_name or GENERATED_TELEGRAM_NAME,
                    last_name=last_name or "",
                    email=f"telegram_{telegram_id}@{PLACEHOLDER_EMAIL_DOMAIN_BOT}",  # Placeholder email
                    phone=None,  # No phone initially
                    password_hash=secure_password_hash,  # Secure random password hash
                    role=UserRole.CUSTOMER.value,  # Use enum
                    status=UserStatus.ACTIVE.value,  # Use enum
                    is_verified=False,
                    registration_source="telegram",
                    # Bot-specific fields in unified table
                    telegram_username=username,
                    bot_state="{}",  # Empty initial state
                    last_bot_interaction=datetime.now(timezone.utc),
                )
                TelegramReachabilityService.mark_reachable(user, source="telegram_login", at=user.last_bot_interaction)

                logger.info(f"Adding new user to unified database: telegram_id={telegram_id}")
                db.session.add(user)
                db.session.commit()

                logger.info(f"Successfully created new telegram user with ID: {user.id}")

                # Grant the welcome bonus on this create path too (idempotent,
                # best-effort) so no telegram-user creation path can silently skip
                # the signup bonus the way /telegram-register used to.
                self._grant_welcome_bonus(user.id)

            except Exception as e:
                logger.exception("Error creating telegram user (type=%s)", type(e).__name__)
                db.session.rollback()
                raise UnauthorizedError(get_translation("error.server_error"))
        else:
            # Update existing user information from Telegram if provided
            logger.info(f"Found existing user: ID={user.id}")
            updates_made = False
            is_telegram_only_user = self._is_telegram_only_user(user)

            # Update basic user info
            if first_name and first_name != user.first_name:
                can_update_first_name = (
                    is_telegram_only_user or not user.first_name or user.first_name == GENERATED_TELEGRAM_NAME
                )
                if can_update_first_name:
                    logger.info(f"Updating first_name for user {user.id}")
                    user.first_name = first_name
                    updates_made = True
                else:
                    logger.info(f"Preserving existing first_name for merged user {user.id}")

            if last_name and last_name != user.last_name:
                can_update_last_name = is_telegram_only_user or not user.last_name
                if can_update_last_name:
                    logger.info(f"Updating last_name for user {user.id}")
                    user.last_name = last_name
                    updates_made = True
                else:
                    logger.info(f"Preserving existing last_name for merged user {user.id}")

            # Update telegram-specific fields in unified table
            if username and username != user.telegram_username:
                logger.info(f"Updating telegram_username for user {user.id}")
                user.telegram_username = username
                updates_made = True

            # Update bot activity. The bot logs a customer in when they use it, so the login is
            # evidence the chat works; a block newer than this instant is kept (spec §7.2).
            user.last_bot_interaction = datetime.now(timezone.utc)
            TelegramReachabilityService.mark_reachable(user, source="telegram_login", at=user.last_bot_interaction)
            user.last_login = datetime.now(timezone.utc)
            updates_made = True

            if updates_made:
                logger.info("Committing user updates to database")
                try:
                    db.session.commit()
                    logger.info("User updates committed successfully")
                except Exception as e:
                    logger.exception("Database error during telegram auth (type=%s)", type(e).__name__)
                    db.session.rollback()
                    raise UnauthorizedError(get_translation("api.auth.authentication_failed"))

        # Check if user account is active
        logger.info(f"Checking user status: {user.status}")
        if not may_sign_in(user):
            logger.error(f"User account not active: {user.status}")
            raise UnauthorizedError(get_translation("api.auth.account_disabled"))

        # Generate tokens
        logger.info("Generating JWT tokens for user")
        tokens = self._generate_tokens(user)
        logger.info(
            f"Tokens generated successfully: access_token={'present' if tokens.get('access_token') else 'missing'}"
        )

        # Reset any failed login attempts
        logger.info("Resetting any failed login attempts")
        # Only the counter of the Telegram id typed as an identifier: a Telegram sign-in never lifts the account's
        # password lockout, and the id is never read as a phone number (a 9-digit id would name a stranger's)
        self._reset_failed_attempts(self._unknown_identifier_lockout_keys(str(telegram_id)))

        logger.info("=== TELEGRAM USER AUTHENTICATION SUCCESS ===")
        return user, tokens
