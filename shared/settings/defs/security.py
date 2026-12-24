"""Settings group `security` (spec 2026-12-13 §8). See `shared/settings/registry.py` for how to add a def."""

from datetime import timedelta
from typing import Any, List, Mapping, Optional

from shared import business_config
from shared.settings.types import FLASK_CONFIG, SettingDef
from shared.settings.validators import celery_rate_string, rate_limit_at_least, rate_limit_string

_SECURITY = "security"
_EMAIL_ATTACHMENT_TYPES = ("png", "jpg", "jpeg", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx")


def _code_fits_its_windows(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """A verification code must not outlive the requests it answers: the pending new phone number
    (PENDING_PHONE_TTL_SECONDS) and the bot's account-link request (PHONE_LINK_TTL_SECONDS). Otherwise a code that is
    still valid is typed after the number or the link it confirms has been forgotten."""
    pending = effective["PENDING_PHONE_TTL_SECONDS"]
    link = effective["PHONE_LINK_TTL_SECONDS"]
    if value > pending or value > link:
        return (
            f"Must not be longer than the new phone number wait ({pending} s) or the bot account-link wait ({link} s)"
        )
    return None


def _not_blank(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    return None if str(value).strip() else "A value is required"


def _not_empty(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    return None if value else "Choose at least one"


def _seconds(value: Any) -> int:
    """A token lifetime in whole seconds: the config classes and the page hold ints; a test may set a timedelta."""
    return int(value.total_seconds()) if isinstance(value, timedelta) else int(value)


def _access_life_fits(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The bots renew an access token TOKEN_REFRESH_BUFFER_SECONDS before it ends, so it must live longer than that;
    and the login (refresh) token that renews it must outlive it."""
    buffer = _seconds(effective["TOKEN_REFRESH_BUFFER_SECONDS"])
    login = _seconds(effective["JWT_REFRESH_TOKEN_EXPIRES"])
    if _seconds(value) <= buffer:
        return f"Must be longer than the bots' early renewal ({buffer} s)"
    if _seconds(value) >= login:
        return f"Must be shorter than the login lifetime ({login} s)"
    return None


def _login_life_fits(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    access = _seconds(effective["JWT_ACCESS_TOKEN_EXPIRES"])
    return None if _seconds(value) > access else f"Must be longer than the access token life ({access} s)"


def _renewal_fits(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    access = _seconds(effective["JWT_ACCESS_TOKEN_EXPIRES"])
    return None if _seconds(value) < access else f"Must be shorter than the access token life ({access} s)"


def _resend_wait_fits(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """A sign-up's resend wait must end by the time its code does: a longer wait would leave the customer holding an
    expired code with no way to ask for a new one until the wait ends."""
    life = effective["PHONE_OTP_EXPIRY"]
    return None if value <= life else f"Must not be longer than the sign-up code life ({life} s)"


_MORE_SMS = "A higher number lets one person trigger more paid SMS."


def _request_limit(
    key: str,
    default: int,
    *,
    label: str,
    description: str,
    max: int,
    warning: Optional[str] = None,
    section: str = "rate_limits",
    min: int = 1,
) -> SettingDef:
    """The request count of one endpoint family's `rate_limit` / `rate_limit_by_telegram_id` (business_app/utils/
    decorators.py), read on every request. `default` is the literal the decorator held until the Settings page; the
    window stays in the decorator and is named in the label. Endpoints sharing a key keep their own buckets."""
    return SettingDef(
        key=key,
        group=_SECURITY,
        section=section,
        type="int",
        default=lambda: default,
        label=label,
        description=description,
        unit="requests",
        min=min,
        max=max,
        warning=warning,
        services=("business_app",),
    )


_CELERY_WORKER = ("celery_worker",)
_RATE_FORM = ' Write it as runs per second, minute or hour, such as "10/s", "30/m" or "100/h".'
_RATE_RESTART = " Counted by each worker, not across workers. Takes effect when the background worker restarts."


def _task_rate(key: str, default: str, *, label: str, description: str, warning: str) -> SettingDef:
    """The Celery `rate_limit` of one family of background tasks (`celery_app.TASK_RATE_SETTINGS`). The worker reads
    `task_annotations` once, at start, so a change waits for its restart. `default` is the literal `task_annotations`
    held until the Settings page."""
    return SettingDef(
        key=key,
        group=_SECURITY,
        section="background_task_rates",
        type="str",
        default=lambda: default,
        label=label,
        description=description + _RATE_FORM + _RATE_RESTART,
        validate=celery_rate_string,
        warning=warning,
        apply="restart",
        restart_services=_CELERY_WORKER,
        services=_CELERY_WORKER,
    )


def _number(
    key: str,
    default: int,
    *,
    section: str,
    label: str,
    description: str,
    min: int,
    max: int,
    unit: Optional[str] = None,
    warning: Optional[str] = None,
    services=("business_app",),
) -> SettingDef:
    """An int setting whose `default` is the literal its reader held until the Settings page."""
    return SettingDef(
        key=key,
        group=_SECURITY,
        section=section,
        type="int",
        default=lambda: default,
        label=label,
        description=description,
        unit=unit,
        min=min,
        max=max,
        warning=warning,
        services=services,
    )


def _limit_string(
    key: str,
    default: str,
    *,
    label: str,
    description: str,
    warning: Optional[str] = None,
    validate=rate_limit_string,
    depends_on: tuple = (),
) -> SettingDef:
    """A Flask-Limiter limit string read per request (`setting_limit`); `default` is the route's former literal."""
    return SettingDef(
        key=key,
        group=_SECURITY,
        section="general_rate_limits",
        type="str",
        default=lambda: default,
        label=label,
        description=description,
        validate=validate,
        depends_on=depends_on,
        warning=warning,
        services=("business_app",),
    )


def _own_bucket(other_key: str):
    """A rate-limit string rule for the two limits of /api/public/check-delivery: Flask-Limiter keys a route's count
    by the limit itself, so an equal limit in both would make address and map-pin checks share one count (see
    `frontend.routes._check_delivery_rate_limit`)."""

    def rule(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
        from limits import parse_many

        error = rate_limit_string(value, effective)
        if error:
            return error
        try:
            other = {item.key_for() for item in parse_many(effective[other_key])}
        except ValueError:
            return None  # the other limit's own rule reports it
        if other & {item.key_for() for item in parse_many(value)}:
            return "Must differ from the other delivery-area check limit, or both kinds of check share one count"
        return None

    return rule


DEFS: List[SettingDef] = [
    # ── Passwords ────────────────────────────────────────────────────────
    SettingDef(
        key="PASSWORD_MIN_LENGTH",
        group=_SECURITY,
        section="passwords",
        type="int",
        default=lambda: business_config.PASSWORD_MIN_LENGTH,
        label="Minimum password length",
        description="The fewest characters a new password may have, at sign-up, password change and password "
        "reset. The website's password checklists show it. Passwords people already have keep working.",
        unit="characters",
        min=6,
        max=128,
        services=("business_app",),
    ),
    SettingDef(
        key="PASSWORD_BLOCKLIST",
        group=_SECURITY,
        section="passwords",
        type="str_list",
        # The list PasswordValidator enforced in code until the Settings page (business_app/utils/validators.py).
        default=lambda: [
            "password",
            "123456",
            "qwerty",
            "abc123",
            "password123",
            "admin",
            "user",
            "guest",
            "111111",
            "000000",
        ],
        label="Refused common passwords",
        description="Passwords refused as too common at sign-up, password change and password reset. A password "
        "is refused only when it is exactly one of these words, ignoring upper and lower case.",
        services=("business_app",),
    ),
    # ── Sign-in ──────────────────────────────────────────────────────────
    SettingDef(
        key="MAX_LOGIN_ATTEMPTS",
        group=_SECURITY,
        section="sign_in",
        type="int",
        # Per environment: production.py 5, staging/testing 10, development the MAX_LOGIN_ATTEMPTS env value (5).
        default=FLASK_CONFIG,
        label="Wrong passwords before an account locks",
        description="How many wrong passwords lock an account's website and app sign-in. Each wrong password "
        "keeps counting for the account lock length after it. Counted per account, not per device.",
        min=1,
        max=20,
        services=("business_app",),
    ),
    SettingDef(
        key="LOCKOUT_DURATION",
        group=_SECURITY,
        section="sign_in",
        type="int",
        # Per environment: production.py 1800, staging 900, testing 1, development the LOCKOUT_DURATION env (1800).
        default=FLASK_CONFIG,
        label="Account lock length",
        description="How long a locked account cannot sign in, and how long a wrong password keeps counting "
        "toward the lock. A change applies to locks set after it.",
        unit="seconds",
        min=60,
        max=86400,
        services=("business_app",),
    ),
    # ── One-time codes ───────────────────────────────────────────────────
    SettingDef(
        key="OTP_EXPIRY_SECONDS",
        group=_SECURITY,
        section="codes",
        type="int",
        default=lambda: business_config.OTP_EXPIRY_SECONDS,
        label="Verification code life",
        description="How long an SMS code stays valid when a signed-in customer verifies or changes a phone "
        "number, or a bot customer links a website account. A new code to the same number waits this long, and "
        "the customer bot stops asking for a code once it is this old.",
        unit="seconds",
        min=60,
        max=1800,
        services=("business_app", "celery_worker", "telegram_bot"),
        validate=_code_fits_its_windows,
        depends_on=("PENDING_PHONE_TTL_SECONDS", "PHONE_LINK_TTL_SECONDS"),
    ),
    SettingDef(
        key="PHONE_OTP_EXPIRY",
        group=_SECURITY,
        section="codes",
        type="int",
        default=lambda: business_config.PHONE_OTP_EXPIRY,
        label="Sign-up code life",
        description="How long the SMS code of a sign-up with a phone number stays valid.",
        unit="seconds",
        min=60,
        max=900,
        services=("business_app",),
    ),
    SettingDef(
        key="PHONE_OTP_RESEND_COOLDOWN",
        group=_SECURITY,
        section="codes",
        type="int",
        default=lambda: business_config.PHONE_OTP_RESEND_COOLDOWN,
        label="Sign-up code resend wait",
        description="How long a sign-up with a phone number must wait before another code can be sent. No longer "
        "than the sign-up code life.",
        unit="seconds",
        min=30,
        max=600,
        warning="A shorter wait lets one person trigger more paid SMS.",
        services=("business_app",),
        validate=_resend_wait_fits,
        depends_on=("PHONE_OTP_EXPIRY",),
    ),
    SettingDef(
        key="PHONE_OTP_MAX_ATTEMPTS",
        group=_SECURITY,
        section="codes",
        type="int",
        default=lambda: business_config.PHONE_OTP_MAX_ATTEMPTS,
        label="Wrong sign-up codes before a lock",
        description="How many wrong codes lock a phone number's sign-up for the sign-up code lock length.",
        min=1,
        max=10,
        services=("business_app",),
    ),
    SettingDef(
        key="PHONE_OTP_LOCKOUT_DURATION",
        group=_SECURITY,
        section="codes",
        type="int",
        default=lambda: business_config.PHONE_OTP_LOCKOUT_DURATION,
        label="Sign-up code lock length",
        description="How long a phone number cannot finish sign-up after too many wrong codes, and how long a "
        "wrong code keeps counting toward that lock.",
        unit="seconds",
        min=60,
        max=86400,
        services=("business_app",),
    ),
    SettingDef(
        key="ESKIZ_FROM",
        group=_SECURITY,
        section="codes",
        type="str",
        default=FLASK_CONFIG,
        label="SMS sender name",
        description="The sender shown on code SMS sent through Eskiz. SMS carries only one-time codes.",
        warning="It must be a sender name Eskiz approved for this account, or every code SMS fails.",
        services=("business_app", "celery_worker"),
        validate=_not_blank,
    ),
    # ── Links and pending requests ───────────────────────────────────────
    SettingDef(
        key="VERIFICATION_LINK_TTL_HOURS",
        group=_SECURITY,
        section="links",
        type="int",
        default=lambda: 24,
        label="Email link life",
        description="How long an email-verification link or a password-reset link works. The emails state this "
        "number to the customer.",
        unit="hours",
        min=1,
        max=168,
        services=("business_app", "celery_worker"),
    ),
    SettingDef(
        key="PENDING_PHONE_TTL_SECONDS",
        group=_SECURITY,
        section="links",
        type="int",
        default=lambda: 1800,
        label="New phone number wait",
        description="How long a phone number a signed-in customer is adding or changing to waits for its code "
        "before the customer must start again. At least the verification code life.",
        unit="seconds",
        min=300,
        max=86400,
        services=("business_app",),
    ),
    SettingDef(
        key="PHONE_LINK_TTL_SECONDS",
        group=_SECURITY,
        section="links",
        type="int",
        default=lambda: 600,
        label="Bot account-link wait",
        description="How long a bot customer's request to link their website account waits for its SMS code. At "
        "least the verification code life.",
        unit="seconds",
        min=300,
        max=3600,
        services=("business_app",),
    ),
    # ── Login lifetimes ──────────────────────────────────────────────────
    SettingDef(
        key="JWT_ACCESS_TOKEN_EXPIRES",
        group=_SECURITY,
        section="tokens",
        type="int",
        # Per environment (whole seconds): production.py 1800, staging/testing/base 3600, development 86400.
        default=FLASK_CONFIG,
        label="Access token life",
        description="How long one access token works on the website, the admin panel and the bots. They renew it "
        "by themselves with the login token while the login lasts, so nobody is signed out when it ends; a shorter "
        "life means more renewals. Applies to tokens issued after the change.",
        unit="seconds",
        min=300,
        max=86400,
        services=("business_app",),
        validate=_access_life_fits,
        depends_on=("TOKEN_REFRESH_BUFFER_SECONDS", "JWT_REFRESH_TOKEN_EXPIRES"),
    ),
    SettingDef(
        key="JWT_REFRESH_TOKEN_EXPIRES",
        group=_SECURITY,
        section="tokens",
        type="int",
        # Per environment (whole seconds): production.py and staging 7 days, base/development 30 days, testing 2 h.
        default=FLASK_CONFIG,
        label="Login lifetime",
        description="How long a sign-in lasts on the website and the admin panel before the person must sign in "
        "again; the bots sign in again by themselves. A change applies to sign-ins made after it: logins that "
        "already exist keep the end time they were given.",
        unit="seconds",
        min=3600,
        max=7776000,
        services=("business_app",),
        validate=_login_life_fits,
        depends_on=("JWT_ACCESS_TOKEN_EXPIRES",),
    ),
    SettingDef(
        key="TOKEN_REFRESH_BUFFER_SECONDS",
        group=_SECURITY,
        section="tokens",
        type="int",
        default=lambda: business_config.TOKEN_REFRESH_BUFFER_SECONDS,
        label="Bots' early token renewal",
        description="How long before an access token ends the customer bot and the staff bot renew it, so a tap "
        "never meets an expired token. Shorter than the access token life.",
        unit="seconds",
        min=30,
        max=3600,
        services=("telegram_bot", "staff_bot"),
        validate=_renewal_fits,
        depends_on=("JWT_ACCESS_TOKEN_EXPIRES",),
    ),
    # ── Sessions ─────────────────────────────────────────────────────────
    SettingDef(
        key="SESSION_RECORD_ACTIVE_HOURS",
        group=_SECURITY,
        section="sessions",
        type="int",
        default=lambda: 24,
        label="Sign-in record active time",
        description="How long a new sign-in counts as active in the session lists and the session cleanup. It "
        "signs no one out: how long a login lasts is set by the token lifetimes.",
        unit="hours",
        min=1,
        max=720,
        services=("business_app",),
    ),
    # No rule against the other session values: the Redis record this sets lives until its own refresh token ends
    # when that is later (TokenService._session_record_ttl), so it can never cut a login short whatever
    # JWT_REFRESH_TOKEN_EXPIRES is; SESSION_RECORD_ACTIVE_HOURS / _RETENTION_DAYS time the database sign-in rows, a
    # different store. min=7: records written before the refresh end was recorded rely on it alone, and production
    # logins last 7 days.
    SettingDef(
        key="SESSION_RECORD_MIN_LIFETIME_DAYS",
        group=_SECURITY,
        section="sessions",
        type="int",
        default=lambda: 7,  # the production login lifetime (owner decision 19, 2026-12-14; 30 before)
        label="Keep a sign-in's session at least",
        description="The shortest time the server keeps a sign-in's session, which renewing the login and the list "
        "of a person's signed-in devices need. A sign-in whose login lasts longer keeps it until the login ends. "
        "The daily cleanup removes sessions older than this whose login has ended.",
        unit="days",
        min=7,
        max=365,
        services=("business_app", "celery_worker"),
    ),
    # ── Cleanup ──────────────────────────────────────────────────────────
    SettingDef(
        key="SESSION_RECORD_RETENTION_DAYS",
        group=_SECURITY,
        section="cleanup",
        type="int",
        default=lambda: 30,
        label="Keep ended sign-in records",
        description="Ended sign-in records (the session lists) are deleted this many days after they expired, by "
        "the daily session cleanup.",
        unit="days",
        min=1,
        max=365,
        services=("celery_worker", "business_app"),
    ),
    SettingDef(
        key="INACTIVE_USER_AFTER_DAYS",
        group=_SECURITY,
        section="cleanup",
        type="int",
        default=lambda: 365,
        label="Set accounts inactive after",
        description="An account with no sign-in for this many days, and created longer ago than that, is set to "
        "inactive by the weekly inactive-account cleanup, and its open sign-ins are ended. An inactive account "
        "cannot sign in until an admin makes it active again. Staff accounts are skipped.",
        unit="days",
        min=90,
        max=3650,
        warning="A lower number sets real customers inactive at the next weekly cleanup; an inactive account cannot "
        "sign in until an admin makes it active again.",
        services=("celery_worker", "business_app"),
    ),
    SettingDef(
        key="BOT_STATE_RETENTION_DAYS",
        group=_SECURITY,
        section="cleanup",
        type="int",
        default=lambda: 180,
        label="Clear saved bot state after",
        description="A customer who has blocked or stopped the customer bot and has not used it for this many days "
        "has the bot's saved conversation state cleared by the weekly inactive-account cleanup.",
        unit="days",
        min=30,
        max=3650,
        services=("celery_worker", "business_app"),
    ),
    SettingDef(
        key="EMAIL_VERIFICATION_TOKEN_RETENTION_DAYS",
        group=_SECURITY,
        section="cleanup",
        type="int",
        default=lambda: 7,
        label="Clear unused email verification tokens after",
        description="An account that never confirmed its email has the unused verification token stored on it "
        "cleared this many days after sign-up, by the daily cleanup. Housekeeping only: how long the emailed link "
        "works is the email link life.",
        unit="days",
        min=1,
        max=90,
        services=("celery_worker", "business_app"),
    ),
    # ── Uploads ──────────────────────────────────────────────────────────
    SettingDef(
        key="MAX_CONTENT_LENGTH",
        group=_SECURITY,
        section="uploads",
        type="int",
        # Per environment: production.py 10 MB, testing 1 MB, otherwise the MAX_UPLOAD_SIZE env value (16 MB).
        default=FLASK_CONFIG,
        label="Largest upload",
        description="The largest request the backend accepts, in bytes (1048576 bytes = 1 MB): a photo, a document "
        "or a support attachment over it is refused. The admin panel's product photo picker refuses a larger image "
        "before uploading it (reload the admin panel after a change). nginx refuses anything over 50 MB before it "
        "reaches the backend, so a higher value has no effect.",
        unit="bytes",
        min=1048576,
        max=52428800,
        services=("business_app", "admin_ui"),
        client=True,
    ),
    SettingDef(
        key="ALLOWED_EXTENSIONS",
        group=_SECURITY,
        section="uploads",
        type="str_list",
        # Per environment: production.py png, jpg, jpeg, pdf; otherwise also gif, doc, docx.
        default=FLASK_CONFIG,
        label="Allowed file types",
        description="File types, by extension, accepted for uploads and for the attachments staff send to "
        "customers from the support inbox's Telegram tab. Only image and document types can be chosen.",
        choices=("png", "jpg", "jpeg", "gif", "webp", "pdf", "doc", "docx"),
        services=("business_app", "admin_ui"),
        validate=_not_empty,
        client=True,
    ),
    SettingDef(
        key="SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS",
        group=_SECURITY,
        section="uploads",
        type="str_list",
        default=lambda: list(_EMAIL_ATTACHMENT_TYPES),
        label="File types in email replies",
        description="File types, by extension, that staff may attach to a reply in the support inbox's Email tab. "
        "Every other upload follows the allowed file types above.",
        choices=_EMAIL_ATTACHMENT_TYPES,
        services=("business_app", "admin_ui"),
        validate=_not_empty,
        client=True,
    ),
    # ── Request limits (`rate_limit` / `rate_limit_by_telegram_id`; the window stays in code, named in the label) ──
    _request_limit(
        "REGISTER_RATE_LIMIT",
        10,
        label="Email sign-ups per hour from one address",
        description="How many website sign-ups with an email one internet address may send in an hour, counted "
        "from its first. More are refused until that hour ends. Many people can share one address, such as an "
        "office or a mobile network.",
        max=200,
    ),
    _request_limit(
        "LOGIN_RATE_LIMIT",
        20,
        label="Sign-in attempts per hour from one address",
        description="How many sign-in attempts on the website and the admin panel, right or wrong, one internet "
        "address may make in an hour, counted from its first. More are refused until that hour ends. The account "
        "lock after wrong passwords is separate and counts per account.",
        max=500,
    ),
    _request_limit(
        "PHONE_SIGNUP_RATE_LIMIT",
        3,
        label="Phone sign-ups per 10 minutes from one address",
        description="How many sign-ups with a phone number, each sending an SMS code, one internet address may "
        "start in 10 minutes, counted from its first. More are refused until those 10 minutes end.",
        max=50,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "PHONE_SIGNUP_VERIFY_RATE_LIMIT",
        10,
        label="Sign-up code checks per 10 minutes from one address",
        description="How many sign-up codes, right or wrong, one internet address may submit in 10 minutes, "
        "counted from its first. More are refused until those 10 minutes end. The lock after wrong sign-up codes "
        "is separate and counts per phone number.",
        max=100,
    ),
    _request_limit(
        "PHONE_SIGNUP_RESEND_RATE_LIMIT",
        3,
        label="Sign-up code resends per 5 minutes from one address",
        description="How many times one internet address may ask for a new sign-up code in 5 minutes, counted "
        "from its first. More are refused until those 5 minutes end. The sign-up code resend wait still applies "
        "to each number.",
        max=50,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "SMS_CODE_RATE_LIMIT",
        3,
        label="Phone verification codes per minute per account",
        description="How many SMS codes one signed-in customer may request in a minute, counted from the first, to "
        "verify or add a phone number on the website or in the customer bot. More are refused until the minute "
        "ends. Counted per account, so customers who share an internet address (every customer bot request comes "
        "from the bot's one address) never use up each other's.",
        max=30,
        warning="A higher number lets one person trigger more paid SMS.",
    ),
    _request_limit(
        "PHONE_VERIFY_RATE_LIMIT",
        30,
        label="Phone verification code checks per hour per account",
        description="How many phone verification codes, right or wrong, one signed-in customer may submit in an "
        "hour, counted from the first, on the website or in the customer bot. More are refused until the hour "
        "ends. Counted per account, so customers who share an internet address never use up each other's.",
        max=500,
    ),
    _request_limit(
        "VERIFICATION_RESEND_RATE_LIMIT",
        5,
        label="Verification resends per hour from one address",
        description="How many times one internet address may ask for a new email verification letter in an hour, "
        "and, counted apart, for a new SMS verification code; each counted from its first. More are refused until "
        "that hour ends.",
        max=50,
    ),
    _request_limit(
        "PASSWORD_RESET_RATE_LIMIT",
        5,
        label="Password reset requests per hour from one address",
        description="How many 'forgot password' requests one internet address may send in an hour, counted from "
        "its first. More are refused until the hour ends, so nobody can flood an inbox with reset letters.",
        max=50,
    ),
    _request_limit(
        "PHONE_CHANGE_RATE_LIMIT",
        5,
        label="Phone number changes per hour from one address",
        description="How many phone number change requests, each sending an SMS code to the new number, one "
        "internet address may send in an hour, counted from its first. More are refused until the hour ends.",
        max=50,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "TELEGRAM_LINK_RATE_LIMIT",
        10,
        label="Telegram link requests per 10 minutes per account",
        description="How many times a signed-in website customer may ask for a link that connects their account "
        "to Telegram in 10 minutes, counted from the first. More are refused until those 10 minutes end.",
        max=100,
    ),
    _request_limit(
        "BOT_LOGIN_RATE_LIMIT",
        100,
        label="Customer bot sign-ins per hour per Telegram user",
        description="How many times the customer bot may sign one Telegram user in to the server in an hour, "
        "counted from the first. More are refused until the hour ends. The bot signs in by itself whenever its "
        "login runs out.",
        max=1000,
        warning="Too low a number stops the bot from working for an active customer until the hour ends.",
    ),
    _request_limit(
        "BOT_SIGNUP_RATE_LIMIT",
        30,
        label="Customer bot sign-up requests per hour per Telegram user",
        description="How many sign-up requests the customer bot may send for one Telegram user in an hour: "
        "creating the account, and, counted apart, checking whether a phone number is free; each counted from its "
        "first. More are refused until the hour ends.",
        max=300,
    ),
    _request_limit(
        "BOT_PHONE_LINK_CODE_RATE_LIMIT",
        5,
        label="Bot account-link codes per hour per Telegram user",
        description="How many SMS codes a customer bot user may ask for in an hour, counted from the first, to "
        "link the bot to an existing website account. More are refused until the hour ends.",
        max=50,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "BOT_PHONE_LINK_VERIFY_RATE_LIMIT",
        10,
        label="Bot account-link code checks per hour per Telegram user",
        description="How many account-link codes, right or wrong, a customer bot user may submit in an hour, "
        "counted from the first. More are refused until the hour ends.",
        max=100,
    ),
    _request_limit(
        "STAFF_CREATE_USER_RATE_LIMIT",
        10,
        label="Accounts created by admins per hour from one address",
        description="How many accounts admins may create through the server's 'create user' API from one "
        "internet address in an hour, counted from the first. More are refused until the hour ends.",
        max=500,
    ),
    _request_limit(
        "ACCOUNT_EXPORT_RATE_LIMIT",
        2,
        label="Account data downloads per hour per account",
        description="How many times a signed-in customer may download all their account data from the website "
        "account page in an hour, counted from the first. More are refused until the hour ends.",
        max=24,
    ),
    _request_limit(
        "BOT_WEB_LINK_RATE_LIMIT",
        30,
        label="Bot website-link checks per hour per Telegram user",
        description="How many times the customer bot may look up, and, counted apart, use a link that connects a "
        "website account to the customer's Telegram, for one Telegram user in an hour; each counted from its "
        "first. More are refused until the hour ends.",
        max=300,
    ),
    # ── Payment request limits (`rate_limit` in business_app/api/payments.py; per internet address) ──
    _request_limit(
        "CARD_TOKENIZE_RATE_LIMIT",
        10,
        section="payment_rate_limits",
        label="Card checks per minute from one address",
        description="How many times signed-in customers may send a bank card to Payme for checking from one "
        "internet address in a minute, counted from the first. Each check may send the card owner an SMS code. "
        "More are refused until the minute ends.",
        max=100,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "CARD_SAVE_RATE_LIMIT",
        5,
        section="payment_rate_limits",
        label="Card saves per minute from one address",
        description="How many times signed-in customers may save a bank card, and, counted apart, create a card "
        "token, from one internet address in a minute; each counted from its first. More are refused until the "
        "minute ends.",
        max=100,
    ),
    _request_limit(
        "CARD_CODE_SEND_RATE_LIMIT",
        3,
        section="payment_rate_limits",
        label="Card SMS codes per minute from one address",
        description="How many card verification SMS codes signed-in customers may ask for from one internet "
        "address in a minute: the first code, and, counted apart, a resent code; each counted from its first. "
        "More are refused until the minute ends.",
        max=30,
        warning=_MORE_SMS,
    ),
    _request_limit(
        "CARD_CODE_VERIFY_RATE_LIMIT",
        10,
        section="payment_rate_limits",
        label="Card code checks per minute from one address",
        description="How many card verification codes, right or wrong, signed-in customers may submit from one "
        "internet address in a minute, counted from the first. More are refused until the minute ends. Payme "
        "still allows only a few wrong codes per card.",
        max=100,
    ),
    _request_limit(
        "PAYMENT_WEBHOOK_RATE_LIMIT",
        60,
        section="payment_rate_limits",
        label="Payment provider messages per minute from one address",
        description="How many payment messages (Payme, Click) the server accepts from one internet address in a "
        "minute, counted from the first. Above it the server answers 'busy, retry later' until the minute ends, "
        "and the provider sends those messages again. The payment providers send from a few addresses, so this "
        "counts nearly all their messages. Payments > Callbacks has a separate limit per provider.",
        min=10,
        max=1000,
        warning="Too low a number delays real Click and Payme payment confirmations at busy times.",
    ),
    # ── Admin and staff request limits (`rate_limit`; per account unless the label says per address) ──
    _request_limit(
        "REPORT_EXPORT_RATE_LIMIT",
        5,
        section="admin_rate_limits",
        label="Report downloads per 30 minutes per account",
        description="How many reports one admin may generate on the Reports page in 30 minutes, and, counted "
        "apart, how many analytics exports; each counted from its first. More are refused until those 30 minutes "
        "end. Large reports load the server.",
        max=100,
    ),
    _request_limit(
        "CUSTOM_REPORT_RATE_LIMIT",
        10,
        section="admin_rate_limits",
        label="Custom analytics reports per hour per account",
        description="How many custom analytics reports one admin or manager may build in an hour, counted from "
        "the first. More are refused until the hour ends.",
        max=200,
    ),
    _request_limit(
        "ADMIN_BULK_ACTION_RATE_LIMIT",
        10,
        section="admin_rate_limits",
        label="Bulk actions per 10 minutes per account",
        description="How many bulk actions (on many users, orders or products at once) one admin may run from "
        "the admin panel in 10 minutes, counted from the first. More are refused until those 10 minutes end.",
        max=200,
    ),
    _request_limit(
        "ORDER_BULK_ACTION_RATE_LIMIT",
        5,
        section="admin_rate_limits",
        label="Order bulk actions per 5 minutes per account",
        description="How many bulk order actions (confirm, cancel, mark urgent, assign a driver to many orders at "
        "once) one account may run through the orders API in 5 minutes, counted from the first. More are refused "
        "until those 5 minutes end.",
        max=100,
    ),
    _request_limit(
        "ORDER_EXPORT_RATE_LIMIT",
        3,
        section="admin_rate_limits",
        label="Order exports per 10 minutes per account",
        description="How many order exports one admin may make through the orders API in 10 minutes, counted "
        "from the first. More are refused until those 10 minutes end.",
        max=100,
    ),
    _request_limit(
        "ANNOUNCEMENT_RATE_LIMIT",
        3,
        section="admin_rate_limits",
        label="Announcements per hour per account",
        description="How many announcements to customers one manager or admin may send from the admin panel in "
        "an hour, counted from the first. More are refused until the hour ends.",
        max=50,
        warning="A higher number lets one account message every customer more often.",
    ),
    _request_limit(
        "BULK_NOTIFICATION_RATE_LIMIT",
        1,
        section="admin_rate_limits",
        label="Bulk notifications per hour from one address",
        description="How many bulk notifications (one message to many users) may be sent through the "
        "notifications API from one internet address in an hour, counted from the first. More are refused until "
        "the hour ends.",
        max=50,
        warning="A higher number lets one person message many customers more often.",
    ),
    _request_limit(
        "TEST_NOTIFICATION_RATE_LIMIT",
        5,
        section="admin_rate_limits",
        label="Test notifications per 5 minutes from one address",
        description="How many test notifications (a message template sent to yourself) may be sent from one "
        "internet address in 5 minutes, counted from the first. More are refused until those 5 minutes end.",
        max=100,
    ),
    _request_limit(
        "BACKUP_RATE_LIMIT",
        2,
        section="admin_rate_limits",
        label="Manual backups per hour per account",
        description="How many backups one super admin may start from the admin panel in an hour, counted from the "
        "first. More are refused until the hour ends. Each backup uses the server's processor and disk.",
        max=24,
    ),
    _request_limit(
        "SESSION_STATS_RATE_LIMIT",
        50,
        section="admin_rate_limits",
        label="Session statistics views per hour from one address",
        description="How many times admins may open the sign-in session statistics from one internet address in "
        "an hour, counted from the first. More are refused until the hour ends.",
        max=1000,
    ),
    _request_limit(
        "SESSION_CLEANUP_RATE_LIMIT",
        5,
        section="admin_rate_limits",
        label="Manual session cleanups per hour from one address",
        description="How many manual sign-in session cleanups admins may start from one internet address in an "
        "hour, counted from the first. More are refused until the hour ends.",
        max=100,
    ),
    # ── Other request limits ──
    SettingDef(
        key="RATELIMIT_DEFAULT",
        group=_SECURITY,
        section="general_rate_limits",
        type="str",
        # Per environment: production and development RATE_LIMIT_REQUESTS (else "1000/hour"), staging
        # RATE_LIMIT_REQUESTS (else "750/hour"), testing "10000/hour" (the limiter is off in tests).
        default=FLASK_CONFIG,
        label="Limit for every other request",
        description="How many requests one internet address may make in a period to any one server address, for "
        'example "1000/hour" or "20/minute;1000/hour". More are refused until the period ends. A few addresses, '
        "such as uploaded files, have their own limit instead; the other request limits on this page count on top "
        "of this one. The admin panel's self-refreshing lists (support inbox, dispatch, delivery map, dashboard, "
        "menu counters, marking codes, translation figures) and the payment providers' messages are not held by "
        "it. The web server applies its own, separate limits in front: 10 requests a second for the API, 40 a "
        "second for the admin panel and 5 a minute for sign-in and sign-up. Each limit must allow at least 100 "
        "requests an hour.",
        validate=rate_limit_at_least(100),
        warning="Too low a limit refuses ordinary pages and app requests; many people can share one address, "
        "such as an office or a mobile network.",
        services=("business_app",),
    ),
    SettingDef(
        key="UPLOADS_RATE_LIMIT",
        group=_SECURITY,
        section="general_rate_limits",
        type="str",
        # The literal the /uploads route held until the Settings page (business_app/__init__.py).
        default=lambda: "5000/hour",
        label="Uploaded file views from one address",
        description="How many uploaded files (product pictures, delivery photos, attachments) one internet "
        'address may open in a period, for example "5000/hour". More are refused until the period ends. One '
        "page of the shop can show many pictures. Each limit must allow at least 1000 views an hour.",
        validate=rate_limit_at_least(1000),
        warning="Too low a limit leaves pictures missing from the shop and the admin panel.",
        services=("business_app",),
    ),
    _request_limit(
        "SESSION_LIST_RATE_LIMIT",
        100,
        section="general_rate_limits",
        label="Session list views per hour from one address",
        description="How many times signed-in people may list their own sign-in sessions, and, counted apart, "
        "admins may list everyone's, from one internet address in an hour; each counted from its first. More are "
        "refused until the hour ends.",
        max=2000,
    ),
    _request_limit(
        "SESSION_REVOKE_RATE_LIMIT",
        50,
        section="general_rate_limits",
        label="Session sign-outs per hour from one address",
        description="How many single sign-in sessions signed-in people may end from one internet address in an "
        "hour, counted from the first. More are refused until the hour ends.",
        max=1000,
    ),
    # ── Background send pace (Celery task rate limits) ──
    _task_rate(
        "BULK_NOTIFICATION_TASK_RATE",
        "10/m",
        label="Pace of bulk notification runs",
        description="How many bulk notifications (one admin send to many customers) the background worker starts "
        "in a period. Runs past it wait their turn; none is dropped.",
        warning="A faster pace sends many customer messages at once and can hit the SMS, email or Telegram "
        "provider's limits.",
    ),
    _task_rate(
        "VERIFICATION_MESSAGE_TASK_RATE",
        "30/m",
        label="Pace of verification code and email sends",
        description="How many verification SMS codes, sign-up codes and email address checks the background "
        "worker sends in a period. Sends past it wait their turn; none is dropped.",
        warning="A slower pace makes people wait longer for their code; a faster one lets a burst of requests "
        "send more paid SMS at once.",
    ),
    _task_rate(
        "PASSWORD_RESET_EMAIL_TASK_RATE",
        "20/m",
        label="Pace of password reset emails",
        description="How many password reset emails the background worker sends in a period. Emails past it wait "
        "their turn; none is dropped.",
        warning="A slower pace makes people wait longer for their reset email.",
    ),
    _task_rate(
        "TRANSACTIONAL_NOTIFICATION_TASK_RATE",
        "60/m",
        label="Pace of order and delivery messages",
        description="How many delivery updates, rescheduled-delivery, order-changed and payment-confirmation "
        "messages the background worker sends in a period. Messages past it wait their turn; none is dropped.",
        warning="A slower pace delays order and delivery messages on busy days.",
    ),
    _task_rate(
        "TELEGRAM_BROADCAST_TASK_RATE",
        "10/s",
        label="Pace of Telegram reminders and announcements",
        description="How many reorder reminders, price-change announcements and unfinished sign-up, address or "
        "checkout reminders the background worker sends through Telegram in a period. Messages past it wait their "
        "turn; none is dropped.",
        warning="Telegram allows about 30 messages a second for the whole bot, its other messages included; a "
        "faster pace gets messages refused by Telegram.",
    ),
    # ── Links, codes and the CSRF token (constants of their services until the Settings page) ──
    _number(
        "WEB_TELEGRAM_LINK_TTL_SECONDS",
        600,  # formerly customer_telegram_link_service.LINK_TTL_SECONDS
        section="links",
        label="Website-to-Telegram link life",
        description='How long the one-time link a website customer gets from "Connect Telegram" on their account '
        "page works. A new tap replaces the previous link. A change applies to links made after it.",
        unit="seconds",
        min=60,
        max=3600,
    ),
    _number(
        "STAFF_INVITE_LINK_TTL_SECONDS",
        900,  # the /admin/staff/invite-link route's link life (a caller-sent ttl_seconds is ignored, decision 40i)
        section="links",
        label="Staff bot invite link life",
        description="How long a one-time staff bot invite link made in the admin panel works before the staff "
        "member must be sent a new one. A change applies to links made after it.",
        unit="seconds",
        min=60,
        max=604800,
        warning="A longer life leaves a forwarded or leaked invite usable for longer.",
    ),
    _number(
        "TELEGRAM_LOGIN_MAX_AGE_SECONDS",
        300,  # formerly telegram_login_service.MAX_AGE_SECONDS
        section="links",
        label='"Open on website" button life',
        description='How long after a customer taps the bot\'s "Open on website" button the website still signs '
        "them in from it. Each tap works once; an older tap shows the expired-link page.",
        unit="seconds",
        min=60,
        max=1800,
        warning="A longer life leaves a forwarded sign-in link usable for longer.",
    ),
    _number(
        "CARD_CODE_MAX_ATTEMPTS",
        3,  # formerly CardTokenService.MAX_VERIFICATION_ATTEMPTS
        section="codes",
        label="Wrong card codes before a new code is needed",
        description="How many wrong SMS codes may be typed when a bank card is saved through the payments API. "
        "After that the customer must ask for a new code.",
        min=1,
        max=10,
    ),
    _number(
        "CARD_CODE_ATTEMPTS_TTL_SECONDS",
        600,  # formerly CardTokenService.VERIFICATION_ATTEMPTS_TTL
        section="codes",
        label="Wrong card codes count for",
        description="How long, after the last wrong card code, the wrong codes keep counting toward the limit. "
        "Asking for a new code starts the count again.",
        unit="seconds",
        min=60,
        max=86400,
    ),
    SettingDef(
        key="WTF_CSRF_TIME_LIMIT",
        group=_SECURITY,
        section="tokens",
        type="int",
        # The CSRF_TIME_LIMIT env value, else 3600 (base.py), in every environment.
        default=FLASK_CONFIG,
        label="Form security token life",
        description="How long a website form (sign-in, sign-up, password reset, account pages) may stay open "
        "before sending it is refused and the page must be reloaded.",
        unit="seconds",
        min=300,
        max=86400,
        warning="Too short a life refuses forms people filled in slowly.",
        services=("business_app",),
    ),
    # ── Upload sizes ──
    _number(
        "DELIVERY_PHOTO_MAX_BYTES",
        5 * 1024 * 1024,  # the literal of the delivery /upload-photo route
        section="uploads",
        label="Largest delivery photo",
        description="The largest delivery confirmation photo, in bytes (1048576 bytes = 1 MB), accepted by the "
        "drivers' photo upload API. The largest upload applies first.",
        unit="bytes",
        min=1048576,
        max=52428800,
    ),
    # ── Session health check (daily; it only logs) ──
    _number(
        "SESSION_HEALTH_MAX_SESSIONS",
        10000,
        section="cleanup",
        label="Health check: sign-in records before a warning",
        description="The daily session health check logs a warning when more sign-in records than this are "
        "stored. It only logs; nothing is deleted or signed out.",
        min=1,
        max=10000000,
        services=("celery_worker",),
    ),
    _number(
        "SESSION_HEALTH_MAX_EXPIRED_SESSIONS",
        1000,
        section="cleanup",
        label="Health check: expired open sign-ins before a warning",
        description="The daily session health check logs a warning when more sign-in records than this have "
        "expired but are still marked open. It only logs.",
        min=1,
        max=10000000,
        services=("celery_worker",),
    ),
    _number(
        "SESSION_HEALTH_MAX_OLD_EXPIRED_SESSIONS",
        500,
        section="cleanup",
        label="Health check: uncleaned ended sign-ins before an error",
        description="The daily session health check logs an error when more ended sign-in records than this are "
        "past the time the cleanup should have deleted them. It only logs.",
        min=1,
        max=10000000,
        services=("celery_worker",),
    ),
    _number(
        "SESSION_HEALTH_MAX_USERS_NEEDING_CLEANUP",
        100,
        section="cleanup",
        label="Health check: accounts due to go inactive before a warning",
        description="The daily session health check logs a warning when more active customer accounts than this "
        "have gone without a sign-in for the set-inactive time. Staff accounts are not counted. It only logs.",
        min=1,
        max=10000000,
        services=("celery_worker",),
    ),
    # ── Request sizes ──
    _number(
        "ADMIN_BULK_ACTION_MAX_ITEMS",
        1000,
        section="request_sizes",
        label="Most items in one admin bulk action",
        description="How many users, orders, products, reviews or subscriptions one bulk action in the admin "
        "panel may change at once. A larger selection is refused.",
        min=1,
        max=10000,
    ),
    _number(
        "ORDER_BULK_ACTION_MAX_ORDERS",
        100,
        section="request_sizes",
        label="Most orders in one orders API bulk action",
        description="How many orders one bulk confirm, cancel, priority or assign request of the orders API may "
        "change at once. A larger request is refused.",
        min=1,
        max=1000,
    ),
    _number(
        "BULK_NOTIFICATION_MAX_RECIPIENTS",
        1000,
        section="request_sizes",
        label="Most recipients of one bulk notification",
        description="How many people one bulk notification request of the notifications API may be sent to. A "
        "longer list is refused.",
        min=1,
        max=10000,
        warning="A longer list sends many messages at once and can hit the SMS, email or Telegram provider's "
        "limits.",
    ),
    # ── Request limits of the website (Flask-Limiter strings, per internet address) and of single accounts ──
    _limit_string(
        "TELEGRAM_LOGIN_IP_RATE_LIMIT",
        "20/hour",
        label='"Open on website" sign-ins from one address',
        description='How many sign-ins through the customer bot\'s "Open on website" button one internet address '
        'may make in a period, for example "20/hour". More are refused until the period ends.',
    ),
    _request_limit(
        "TELEGRAM_LOGIN_ACCOUNT_RATE_LIMIT",
        10,  # formerly telegram_login_service.PER_TELEGRAM_ID_LIMIT
        section="general_rate_limits",
        label='"Open on website" sign-ins per hour per customer',
        description='How many sign-ins through the customer bot\'s "Open on website" button one Telegram account '
        "may make in an hour, counted from the first. More are refused until the hour ends.",
        max=100,
    ),
    _limit_string(
        "CHECK_DELIVERY_ADDRESS_RATE_LIMIT",
        "60/hour",
        label="Delivery-area checks by address from one address",
        description='How many "do you deliver to this address?" checks (the coverage page and the public check '
        'API) one internet address may make in a period, for example "60/hour". Each one asks the map service '
        "to find the address. More are refused until the period ends.",
        warning="A higher limit lets one visitor run up more paid map lookups.",
        validate=_own_bucket("CHECK_DELIVERY_COORDINATES_RATE_LIMIT"),
        depends_on=("CHECK_DELIVERY_COORDINATES_RATE_LIMIT",),
    ),
    _limit_string(
        "CHECK_DELIVERY_COORDINATES_RATE_LIMIT",
        "600/hour",
        label="Delivery-area checks by map pin from one address",
        description="How many delivery-area checks of a dropped map pin (the coverage page map) one internet "
        'address may make in a period, for example "600/hour". Counted apart from the address checks, so the two '
        "limits must differ. More are refused until the period ends.",
        validate=_own_bucket("CHECK_DELIVERY_ADDRESS_RATE_LIMIT"),
        depends_on=("CHECK_DELIVERY_ADDRESS_RATE_LIMIT",),
    ),
    _request_limit(
        "ONBOARDING_NUDGE_TAPS_PER_HOUR",
        30,  # formerly onboarding.MAX_NUDGE_TAPS_PER_HOUR
        section="general_rate_limits",
        label="Reminder button taps per hour per customer",
        description="How many buttons one customer may tap in an hour on the bot's unfinished sign-up, address and "
        "checkout reminders, counted from the first. More are refused until the hour ends; real use stays far "
        "below it.",
        min=5,
        max=1000,
    ),
]
