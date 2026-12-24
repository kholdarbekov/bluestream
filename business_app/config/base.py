"""
Base configuration settings for the Water Business Platform
"""

import json
import os
from decimal import Decimal

from shared.constants import DISPLAY_TIMEZONE as _DISPLAY_TIMEZONE
from shared import business_config
from shared.i18n_rendering import env_default_language

# Import secrets manager for secure secret retrieval
# Temporarily use fallback for development/testing
use_fallback = os.environ.get("USE_SECRETS_FALLBACK", "true").lower() == "true"

if not use_fallback:
    try:
        from shared.secrets_manager import get_secret, get_database_url, get_redis_url
    except ImportError:
        use_fallback = True

if use_fallback:
    # Fallback if shared module is not available or disabled
    def get_secret(secret_name: str, env_var: str = None, default: str = None, required: bool = True):  # noqa: F811
        """Fallback secret getter that uses environment variables"""
        value = os.environ.get(env_var or secret_name.upper())
        if not value and default:
            value = default
        if not value and required:
            raise ValueError(f"Required secret '{secret_name}' not found")
        return value

    def get_database_url():  # noqa: F811
        """Fallback database URL builder"""
        host = os.environ.get("POSTGRES_HOST", "localhost")
        port = os.environ.get("POSTGRES_PORT", "5432")
        database = os.environ.get("POSTGRES_DB", "bluestream_db")
        user = os.environ.get("POSTGRES_USER", "postgres")
        password = os.environ.get("POSTGRES_PASSWORD", "postgres")
        return f"postgresql://{user}:{password}@{host}:{port}/{database}"

    def get_redis_url():  # noqa: F811
        """Fallback Redis URL builder"""
        host = os.environ.get("REDIS_HOST", "localhost")
        port = os.environ.get("REDIS_PORT", "6379")
        db = os.environ.get("REDIS_DB", "0")
        password = os.environ.get("REDIS_PASSWORD")
        if password:
            return f"redis://:{password}@{host}:{port}/{db}"
        else:
            return f"redis://{host}:{port}/{db}"


def decimal_safe_json_serializer(obj):
    """JSON serializer for SQLAlchemy JSON columns that tolerates ``Decimal``.

    SQLAlchemy's default ``json_serializer`` is plain ``json.dumps``, which
    raises ``TypeError: Object of type Decimal is not JSON serializable`` on any
    stray ``Decimal`` (e.g. an un-cast SQL aggregate that lands in an analytics
    report payload — the prod ``generate_weekly_business_report`` crash).
    Coercing Decimal -> float matches the project's money-as-float-in-JSON
    convention (the MoneyFloat SSOT) and keeps every JSON-column write robust.
    Genuinely unserializable types still raise so real bugs are not swallowed.
    """

    def _default(value):
        if isinstance(value, Decimal):
            return float(value)
        raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")

    return json.dumps(obj, default=_default)


class BaseConfig:
    """Base configuration class with common settings"""

    # Basic Flask Configuration
    @property
    def SECRET_KEY(self):
        return get_secret("secret_key", "SECRET_KEY", required=True)

    # ARCH-010: exact placeholders that must never reach production.
    _WEAK_SECRET_VALUES = frozenset(
        {
            "dev-secret-key-change-in-production",
            "your-secret-key-here",
            "changeme",
            "change-me",
            "change_me",
            "secret-key",
            "secret_key",
            "test-secret",
            "placeholder",
            "insecure",
        }
    )

    # Substrings that are nearly always a sign of a placeholder, even if padded.
    _WEAK_SECRET_SUBSTRINGS = (
        "dev-secret",
        "your-secret",
        "change-in-production",
        "changeme",
        "placeholder",
        "example-key",
        "insecure",
    )

    @classmethod
    def _secret_is_weak(cls, value: str) -> bool:
        """Heuristic: reject known placeholders and low-entropy values."""
        lowered = value.strip().lower()
        if lowered in cls._WEAK_SECRET_VALUES:
            return True
        if any(marker in lowered for marker in cls._WEAK_SECRET_SUBSTRINGS):
            return True
        # A secret that is all one character, or a trivial repeating pattern, is weak.
        if len(set(lowered)) <= 4:
            return True
        return False

    @classmethod
    def validate_secret_key(cls):
        """Validate that SECRET_KEY is properly configured"""
        secret_key = get_secret("secret_key", "SECRET_KEY", required=True)
        if not secret_key:
            raise ValueError("SECRET_KEY environment variable is required")
        if len(secret_key) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long")
        if cls._secret_is_weak(secret_key):
            raise ValueError("SECRET_KEY looks like a placeholder or low-entropy value; generate a fresh random secret")

    TESTING = False

    # Template diagnostics
    # NOTE: Jinja template caching stores compiled templates, not rendered output.
    # These flags are for controlled production debugging when template reload/caching
    # behavior needs to be ruled out explicitly.
    JINJA_FORCE_AUTO_RELOAD = os.environ.get("JINJA_FORCE_AUTO_RELOAD", "False").lower() == "true"
    JINJA_DISABLE_CACHE = os.environ.get("JINJA_DISABLE_CACHE", "False").lower() == "true"
    LANGUAGE_DEBUG_HEADERS = os.environ.get("LANGUAGE_DEBUG_HEADERS", "False").lower() == "true"
    # Phase 2 customer-kind shadow (spec 2026-12-15): the admin Settings page is the switch.
    CUSTOMER_KIND_SHADOW_ENABLED = True

    # Bottle session enforcement. When False (PR 1 default), the guards
    # in BottleTrackingService.assert_driver_can_progress_delivery and
    # OrderService._handle_missing_bottle_session_on_delivery only log a
    # warning so we can measure the at-risk population without breaking
    # in-flight deliveries. Flip to True in PR 2 to enforce.
    BOTTLE_SESSION_ENFORCEMENT_STRICT = os.environ.get("BOTTLE_SESSION_ENFORCEMENT_STRICT", "False").lower() == "true"

    # How long a BOTTLE WRITER may wait for the place-scope lock ladder before
    # Postgres aborts it with 55P03 (lock_not_available).
    #
    # SCOPE IS THE WHOLE POINT: this bounds the WAITER, never the HOLDER. It is
    # applied as `SET LOCAL` inside `BottleTrackingService.resolve_scope_for_write`
    # — the single funnel through which a delivery / return / collection /
    # order-edit cascade takes rung 1 (`addresses` FOR SHARE) — and NOWHERE else.
    # The place lifecycle (grouping, ungrouping) and the account-merge path are
    # deliberately left unbounded: they are the holders, they are doing bounded
    # legitimate work, and aborting them mid-merge frees nothing the waiter
    # could not get by simply retrying.
    #
    # Why a driver-side bound is needed at all: `_absorb_joiners_into_group`
    # ends in `recompute_balance_after`, which loads and rewrites a place's
    # ENTIRE ledger timeline as ORM objects inside the lock window. Measured on
    # a fresh Postgres 17 (see tests/integration/test_bottle_scope_lock_timeout.py):
    # 0 entries -> ~36ms, 500 -> ~250ms, 2000 -> ~700ms, 5000 -> ~3.9s. Prod runs
    # on a Raspberry Pi 5, so the real figures are worse. Without this, a driver
    # standing at a door waits for all of it with no bound and no rendering.
    #
    # 5s is chosen ABOVE the realistic p99 admin window (so an ordinary grouping
    # is simply waited out and the delivery still succeeds) and far BELOW the
    # point where gunicorn workers starve or a driver gives up. On timeout the
    # driver gets a translated, explicitly retryable message, not a 500.
    BOTTLE_SCOPE_LOCK_TIMEOUT_MS = int(os.environ.get("BOTTLE_SCOPE_LOCK_TIMEOUT_MS", "5000"))

    # Database Configuration
    @property
    def SQLALCHEMY_DATABASE_URI(self):
        return get_database_url()

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_size": 10,  # Reduced for better connection management with threaded workers
        "pool_timeout": 30,  # Timeout waiting for connection from pool
        "pool_recycle": 1800,  # Recycle connections every 30 minutes to prevent stale connections
        "max_overflow": 5,  # Allow up to 5 additional connections during peak load
        "pool_pre_ping": True,  # Validate connections before use (critical for detecting stale connections)
        # Decimal-tolerant JSON serializer so JSON columns never crash on a stray
        # Decimal (see decimal_safe_json_serializer above).
        "json_serializer": decimal_safe_json_serializer,
    }

    # JWT Configuration
    @property
    def JWT_SECRET_KEY(self):
        return get_secret("secret_key", "JWT_SECRET_KEY", default=self.SECRET_KEY, required=True)

    # Whole seconds (Flask-JWT-Extended takes an int), so they are the Settings page's values too (security group):
    # every token reads them per call. Read them as a timedelta through token_service.token_lifetime().
    JWT_ACCESS_TOKEN_EXPIRES = 3600  # 1 hour
    JWT_REFRESH_TOKEN_EXPIRES = 30 * 24 * 3600  # 30 days
    JWT_ALGORITHM = "HS256"
    JWT_CSRF_METHODS = ["POST", "PUT", "PATCH", "DELETE"]  # Enable CSRF for state-changing methods
    JWT_COOKIE_CSRF_PROTECT = True
    JWT_CSRF_IN_COOKIES = True  # Store CSRF token in separate cookie (readable by JS)
    JWT_CSRF_CHECK_FORM = False  # Only check headers, not form data

    # Support both cookies and headers for JWT tokens
    JWT_TOKEN_LOCATION = ["headers", "cookies"]
    JWT_ACCESS_COOKIE_NAME = "access_token_cookie"
    JWT_REFRESH_COOKIE_NAME = "refresh_token_cookie"
    JWT_COOKIE_HTTPONLY = True  # Prevent JavaScript access to cookies (only for JWT, not CSRF)
    JWT_COOKIE_SAMESITE = "Lax"

    # File Storage Configuration
    STORAGE_TYPE = os.environ.get("STORAGE_TYPE", "local")  # 'local' or 's3'
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", "uploads/")
    # Emailed files. Private: never inside UPLOAD_FOLDER, which is served to the public.
    MAIL_FILES_FOLDER = os.environ.get("MAIL_FILES_FOLDER") or "mail_files/"
    # Both are Settings-page values (security group); Flask reads MAX_CONTENT_LENGTH on every request.
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_SIZE", 16 * 1024 * 1024))  # 16MB
    ALLOWED_EXTENSIONS = ("png", "jpg", "jpeg", "gif", "pdf", "doc", "docx")  # a tuple: the setting default is JSON

    # AWS S3 Configuration
    AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = get_secret("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY", required=False)
    AWS_S3_BUCKET = os.environ.get("AWS_S3_BUCKET")
    AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")

    # Telegram Bot Configuration
    @property
    def TELEGRAM_BOT_TOKEN(self):
        return get_secret("telegram_bot_token", "TELEGRAM_BOT_TOKEN", required=True)

    # Only the env input of COMPANY_TELEGRAM_BOT_URL's default below: every reader takes the link (Payme's return
    # link, the contact page's @handle), never the username, so the two cannot drift apart.
    TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "aqua_element_bot")
    # The customer bot's public link: where every customer surface (emails, web pages,
    # the public feeds) sends someone with a question, instead of the phone. `or`, not
    # a get() default: .env.example ships the key empty, and an empty link would render
    # as href="". The value with no admin Settings row (Company > Links overrides it).
    COMPANY_TELEGRAM_BOT_URL = os.environ.get("COMPANY_TELEGRAM_BOT_URL") or f"https://t.me/{TELEGRAM_BOT_USERNAME}"
    WEBHOOK_URL = os.environ.get("WEBHOOK_URL")

    # Bot Webhook Configuration (for backend -> bot communication)
    BOT_WEBHOOK_URL = os.environ.get("BOT_WEBHOOK_URL", "http://telegram_bot:8080")

    @property
    def BOT_WEBHOOK_SECRET(self):
        # Dedicated HMAC secret for the backend → main-bot /internal/* contract.
        # Previously fell back to SECRET_KEY, which collapsed three trust
        # domains (Flask sessions, JWT auth, bot webhook) into one and made
        # the security boundary fragile. Now strictly required: a missing
        # secret should fail loud at first webhook send, not silently sign
        # with the Flask session key.
        return get_secret("bot_webhook_secret", "BOT_WEBHOOK_SECRET", required=True)

    @property
    def WEBHOOK_SECRET(self):
        """Staff-bot ↔ backend shared secret (distinct from BOT_WEBHOOK_SECRET,
        which is the customer-bot trust boundary). Used to verify signatures on
        the staff login endpoint."""
        return get_secret("webhook_secret", "WEBHOOK_SECRET", required=True)

    # Maps Configuration
    MAPS_PROVIDER = os.environ.get("MAPS_PROVIDER", "google")  # 'google', 'yandex', 'osm'
    GOOGLE_MAPS_API_KEY = get_secret("google_maps_api_key", "GOOGLE_MAPS_API_KEY", required=False)
    YANDEX_MAPS_API_KEY = get_secret("yandex_maps_api_key", "YANDEX_MAPS_API_KEY", required=False)
    # A third paid matrix-provider credential was removed on 2026-08-16 after
    # it billed us; self-hosted OSRM replaced it. Only the two map credentials
    # above may exist — `TestNoUnapprovedMatrixProviders` asserts the set.
    # Google Routes computeRoutes — the ONE traffic-aware number in the
    # product: the customer's "driver is on the way" estimate (owner rule
    # 2026-11-03; the driver's route card never calls it). Bills per
    # REQUEST; the matrix endpoint bills per ELEMENT and is never used.
    # Unset = no Google call. Deliberately a NEW, separate key — NOT
    # GOOGLE_MAPS_API_KEY — after Plan 1 found the legacy matrix keys
    # silently un-entitled for months.
    GOOGLE_ROUTES_API_KEY = get_secret("google_routes_api_key", "GOOGLE_ROUTES_API_KEY", required=False)
    # Calls allowed per Tashkent day (single default in shared.business_config).
    GOOGLE_ROUTES_DAILY_CAP = business_config.GOOGLE_ROUTES_DAILY_CAP
    # The customer's "on the way" promise, read by DeliveryEtaService (spec
    # 2026-11-03 §4.8 S2; single defaults in shared.business_config).
    ETA_POSITION_MAX_AGE_SECONDS = business_config.ETA_POSITION_MAX_AGE_SECONDS
    ETA_OFF_ROAD_MINUTES = business_config.ETA_OFF_ROAD_MINUTES
    ETA_HEADROOM_SEED = business_config.ETA_HEADROOM_SEED
    ETA_HEADROOM_MIN_LEGS = business_config.ETA_HEADROOM_MIN_LEGS
    ETA_HEADROOM_PRIOR_LEGS = business_config.ETA_HEADROOM_PRIOR_LEGS
    ETA_STALE_DOOR_ALLOWANCE_MINUTES = business_config.ETA_STALE_DOOR_ALLOWANCE_MINUTES
    ETA_STALE_DEPOT_ALLOWANCE_MINUTES = business_config.ETA_STALE_DEPOT_ALLOWANCE_MINUTES
    # The capacity-aware plan (spec 2026-11-03 §4, honest-ETA Phase 2; single defaults in shared.business_config). The
    # structured seeds (curve points, bin edges, depot line, window seeds) are not config: code imports them from there.
    ETA_SESSION_ACTIVITY_HOURS = business_config.ETA_SESSION_ACTIVITY_HOURS
    ETA_HISTORY_WORK_DAYS = business_config.ETA_HISTORY_WORK_DAYS
    ETA_HISTORY_LOOKBACK_DAYS = business_config.ETA_HISTORY_LOOKBACK_DAYS
    ETA_MIN_DRIVER_DAYS = business_config.ETA_MIN_DRIVER_DAYS
    ETA_FLEET_START_SEED_MINUTES = business_config.ETA_FLEET_START_SEED_MINUTES
    ETA_FLEET_END_SEED_MINUTES = business_config.ETA_FLEET_END_SEED_MINUTES
    ETA_START_GRACE_MINUTES = business_config.ETA_START_GRACE_MINUTES
    ETA_START_ROLL_MINUTES = business_config.ETA_START_ROLL_MINUTES
    ETA_LOADING_ALLOWANCE_MINUTES = business_config.ETA_LOADING_ALLOWANCE_MINUTES
    ETA_FULL_LOAD_SESSIONS = business_config.ETA_FULL_LOAD_SESSIONS
    ETA_RELOAD_FULL_BOTTLES_DEFAULT = business_config.ETA_RELOAD_FULL_BOTTLES_DEFAULT
    ETA_UNKNOWN_LEG_KM = business_config.ETA_UNKNOWN_LEG_KM
    ETA_UNCONFIRMED_HORIZON_DAYS = business_config.ETA_UNCONFIRMED_HORIZON_DAYS
    ETA_NOT_STARTED_EXTRA_HI_MINUTES = business_config.ETA_NOT_STARTED_EXTRA_HI_MINUTES
    ETA_RECORD_MOVE_MINUTES = business_config.ETA_RECORD_MOVE_MINUTES
    ETA_RECOMPUTE_SCHEDULED_TTL_SECONDS = business_config.ETA_RECOMPUTE_SCHEDULED_TTL_SECONDS
    ETA_RECOMPUTE_COUNTDOWN_SECONDS = business_config.ETA_RECOMPUTE_COUNTDOWN_SECONDS
    ETA_RECOMPUTE_LOCK_SECONDS = business_config.ETA_RECOMPUTE_LOCK_SECONDS
    ETA_SHADOW_ENGINE_ENABLED = business_config.ETA_SHADOW_ENGINE_ENABLED
    ETA_PLAN_SNAPSHOT_TTL_SECONDS = business_config.ETA_PLAN_SNAPSHOT_TTL_SECONDS
    ETA_CHANGE_LATER_MINUTES = business_config.ETA_CHANGE_LATER_MINUTES
    ETA_CHANGE_EARLIER_MINUTES = business_config.ETA_CHANGE_EARLIER_MINUTES
    ETA_CHANGE_MIN_GAP_MINUTES = business_config.ETA_CHANGE_MIN_GAP_MINUTES
    ETA_CHANGE_MAX_PER_ORDER = business_config.ETA_CHANGE_MAX_PER_ORDER
    ETA_QUIET_START_MINUTES = business_config.ETA_QUIET_START_MINUTES
    ETA_QUIET_END_MINUTES = business_config.ETA_QUIET_END_MINUTES
    ETA_FIT_WINDOW_DAYS = business_config.ETA_FIT_WINDOW_DAYS
    ETA_FIT_MIN_LEGS_PER_BIN = business_config.ETA_FIT_MIN_LEGS_PER_BIN
    ETA_FIT_MIN_DEPOT_PAIRS = business_config.ETA_FIT_MIN_DEPOT_PAIRS
    ETA_FIT_MAX_KMH = business_config.ETA_FIT_MAX_KMH
    ETA_FIT_MIN_PICKUP_TO_DELIVERED_MINUTES = business_config.ETA_FIT_MIN_PICKUP_TO_DELIVERED_MINUTES
    ETA_GATE_KEPT_SHARE = business_config.ETA_GATE_KEPT_SHARE
    ETA_REPORT_DEFAULT_DAYS = business_config.ETA_REPORT_DEFAULT_DAYS
    ETA_WINDOW_MIN_PROMISES = business_config.ETA_WINDOW_MIN_PROMISES
    ETA_WINDOW_ROUND_MINUTES = business_config.ETA_WINDOW_ROUND_MINUTES
    ETA_WINDOW_BY_ONLY_HOURS = business_config.ETA_WINDOW_BY_ONLY_HOURS

    # Route Optimization Configuration
    MATRIX_CACHE_TTL_TRAFFIC_SECONDS = int(os.environ.get("MATRIX_CACHE_TTL_TRAFFIC_SECONDS", 1800))
    MATRIX_CACHE_TTL_STATIC_SECONDS = int(os.environ.get("MATRIX_CACHE_TTL_STATIC_SECONDS", 86400))
    DRIVER_LOCATION_FRESH_SECONDS = int(os.environ.get("DRIVER_LOCATION_FRESH_SECONDS", 1800))
    # A shift-time driver whose last fix is older than this is due a "please share your location" reminder in the
    # staff bot (the backend decides and publishes the interval; the bot keeps no copy).
    DRIVER_LOCATION_NUDGE_SECONDS = int(os.environ.get("DRIVER_LOCATION_NUDGE_SECONDS", 1200))
    # Max age of the transition into IN_TRANSIT/ARRIVED for a delivery to still
    # count as the driver's committed stop (spec §4.1). Older than this and the
    # delivery is still active/routed, it just stops anchoring the route.
    COMMITTED_STOP_MAX_AGE_HOURS = int(os.environ.get("COMMITTED_STOP_MAX_AGE_HOURS", 48))

    # Stability gate (route-UX plan 2026-08-11 §4.4; owner decision D7, 2026-12-12): a re-plan keeps the published
    # order (with any joined stop at its cheapest slot) unless the fresh solve saves at least both of these in travel
    # time. Read only by `RouteOptimizationService._keeps_order`. Starting values to calibrate, not derived constants.
    ROUTE_RESEQUENCE_MIN_GAIN_MINUTES = float(os.environ.get("ROUTE_RESEQUENCE_MIN_GAIN_MINUTES", 4.0))
    ROUTE_RESEQUENCE_MIN_GAIN_RATIO = float(os.environ.get("ROUTE_RESEQUENCE_MIN_GAIN_RATIO", 0.08))

    # Debounce for location-share-triggered re-optimization (plan §4.5).
    ROUTE_OPTIMIZE_DEBOUNCE_SECONDS = int(os.environ.get("ROUTE_OPTIMIZE_DEBOUNCE_SECONDS", 60))
    ROUTE_OPTIMIZE_MIN_MOVE_METERS = float(os.environ.get("ROUTE_OPTIMIZE_MIN_MOVE_METERS", 150))

    # Diversion offer threshold (plan §7): offer "go here first" only when
    # new-first beats committed-first by at least this many minutes.
    ROUTE_DIVERSION_MIN_GAIN_MINUTES = float(os.environ.get("ROUTE_DIVERSION_MIN_GAIN_MINUTES", 8.0))

    # Flat per-stop service time folded into route DURATION TOTALS (spec 8.4)
    # in exactly one place: RouteOptimizationService._sum_route_metrics.
    ROUTE_SERVICE_TIME_MINUTES = float(os.environ.get("ROUTE_SERVICE_TIME_MINUTES", 4.0))

    # Warehouse (single depot). NEVER a route stop — only the last-resort
    # route start anchor (spec 8.5). Affects route optimization only; it is
    # NOT the delivery-fee distance origin. Defaults are the historical
    # Tashkent-centre constant so an unset env keeps today's coordinates.
    WAREHOUSE_LATITUDE = float(os.environ.get("WAREHOUSE_LATITUDE", 41.2995))
    WAREHOUSE_LONGITUDE = float(os.environ.get("WAREHOUSE_LONGITUDE", 69.2401))

    # Self-hosted OSRM (primary matrix provider, spec 8.1). Empty string
    # disables the tier entirely — the documented rollback lever.
    OSRM_BASE_URL = os.environ.get("OSRM_BASE_URL", "http://osrm:5000")
    # Public OSRM demo server: EMERGENCY fallback only (usage policy forbids
    # production use). Off by default.
    OSRM_PUBLIC_FALLBACK_ENABLED = os.environ.get("OSRM_PUBLIC_FALLBACK_ENABLED", "false").lower() == "true"
    # HERE/Yandex matrix tiers: 403/401 on every production call (keys not
    # entitled to their matrix products) = ~1.5 s of guaranteed failure per
    # optimization. Removed from the hot path but NOT deleted; re-enable
    # only after fixing entitlements.
    LEGACY_MATRIX_PROVIDERS_ENABLED = os.environ.get("LEGACY_MATRIX_PROVIDERS_ENABLED", "false").lower() == "true"

    # Live origin-row cache tier (spec 8.3): serves the burst of repeat
    # matrix calls within one optimization cycle. The 24 h static tier is
    # MATRIX_CACHE_TTL_STATIC_SECONDS above.
    MATRIX_LIVE_ORIGIN_TTL_SECONDS = int(os.environ.get("MATRIX_LIVE_ORIGIN_TTL_SECONDS", 120))

    # Email Configuration (Legacy - SendGrid). Brevo sends every email; no SMTP/Flask-Mail transport is configured.
    SENDGRID_API_KEY = get_secret("sendgrid_api_key", "SENDGRID_API_KEY", required=False)
    MAIL_SUPPORT_EMAIL = os.environ.get("MAIL_SUPPORT_EMAIL", "support@aqua-element.uz")

    # Email Configuration (Brevo - Primary)
    BREVO_API_KEY = get_secret("brevo_api_key", "BREVO_API_KEY", required=False)

    # Shared with the Cloudflare Email Worker, which posts every received email. Unset: no email is accepted.
    EMAIL_INBOUND_SECRET = get_secret("email_inbound_secret", "EMAIL_INBOUND_SECRET", required=False)
    # The bearer token of Brevo's webhook, which reports bounces. Unset: no report is accepted.
    BREVO_WEBHOOK_SECRET = get_secret("brevo_webhook_secret", "BREVO_WEBHOOK_SECRET", required=False)

    # Slack incoming webhook for application-level alerts. Reuses the same
    # docker secret Alertmanager posts to (→ #alerts-prod). Optional: unset in
    # dev/test, in which case send_slack_alert() is a no-op.
    SLACK_ALERTS_WEBHOOK_URL = get_secret("slack_webhook_url", "SLACK_WEBHOOK_URL", required=False)
    BREVO_SENDER_EMAIL = os.environ.get("BREVO_SENDER_EMAIL", "noreply@aqua-element.uz")
    BREVO_SENDER_NAME = os.environ.get("BREVO_SENDER_NAME", "Aqua Element")

    # SMS Configuration - Eskiz SMS (Uzbekistan)
    ESKIZ_EMAIL = os.environ.get("ESKIZ_EMAIL")
    ESKIZ_PASSWORD = os.environ.get("ESKIZ_PASSWORD")
    ESKIZ_FROM = os.environ.get("ESKIZ_FROM", "4546")

    # Payment Gateway Credentials
    PAYME_MERCHANT_ID = get_secret("payme_merchant_id", "PAYME_MERCHANT_ID", required=False)
    if PAYME_MERCHANT_ID:
        PAYME_MERCHANT_ID = PAYME_MERCHANT_ID.strip("'").strip('"')

    PAYME_MERCHANT_ID_WITH_BILLING = get_secret(
        "payme_merchant_id_with_billing", "PAYME_MERCHANT_ID_WITH_BILLING", required=False
    )
    if PAYME_MERCHANT_ID_WITH_BILLING:
        PAYME_MERCHANT_ID_WITH_BILLING = PAYME_MERCHANT_ID_WITH_BILLING.strip("'").strip('"')

    PAYME_SECRET_KEY = get_secret("payme_secret_key", "PAYME_SECRET_KEY", required=False)
    if PAYME_SECRET_KEY:
        PAYME_SECRET_KEY = PAYME_SECRET_KEY.strip("'").strip('"')

    PAYME_SECRET_KEY_WITH_BILLING = get_secret(
        "payme_secret_key_with_billing", "PAYME_SECRET_KEY_WITH_BILLING", required=False
    )
    if PAYME_SECRET_KEY_WITH_BILLING:
        PAYME_SECRET_KEY_WITH_BILLING = PAYME_SECRET_KEY_WITH_BILLING.strip("'").strip('"')

    CLICK_MERCHANT_ID = get_secret("click_merchant_id", "CLICK_MERCHANT_ID", required=False)
    CLICK_SERVICE_ID = get_secret("click_service_id", "CLICK_SERVICE_ID", required=False)
    CLICK_SECRET_KEY = get_secret("click_secret_key", "CLICK_SECRET_KEY", required=False)
    CLICK_SHOP_MERCHANT_ID = (
        get_secret("click_shop_merchant_id", "CLICK_SHOP_MERCHANT_ID", required=False) or CLICK_MERCHANT_ID
    )
    CLICK_SHOP_SERVICE_ID = (
        get_secret("click_shop_service_id", "CLICK_SHOP_SERVICE_ID", required=False) or CLICK_SERVICE_ID
    )
    CLICK_SHOP_SECRET_KEY = (
        get_secret("click_shop_secret_key", "CLICK_SHOP_SECRET_KEY", required=False) or CLICK_SECRET_KEY
    )
    CLICK_CHECKOUT_URL = os.environ.get("CLICK_CHECKOUT_URL", "https://my.click.uz/services/pay")
    CLICK_MERCHANT_API_URL = os.environ.get(
        "CLICK_MERCHANT_API_URL", os.environ.get("CLICK_ENDPOINT_URL", "https://api.click.uz/v2/merchant")
    )
    CLICK_MERCHANT_STATUS_URL = os.environ.get("CLICK_MERCHANT_STATUS_URL")
    CLICK_MERCHANT_REFUND_URL = os.environ.get("CLICK_MERCHANT_REFUND_URL")
    CLICK_MERCHANT_FISCALIZATION_URL = os.environ.get("CLICK_MERCHANT_FISCALIZATION_URL")
    CLICK_MERCHANT_OFD_DATA_URL = os.environ.get("CLICK_MERCHANT_OFD_DATA_URL")
    CLICK_MERCHANT_SUBMIT_QRCODE_URL = os.environ.get("CLICK_MERCHANT_SUBMIT_QRCODE_URL")
    CLICK_MERCHANT_API_TOKEN = get_secret("click_merchant_api_token", "CLICK_MERCHANT_API_TOKEN", required=False)
    CLICK_MERCHANT_API_USER_ID = os.environ.get("CLICK_MERCHANT_API_USER_ID")
    CLICK_MERCHANT_API_USERNAME = os.environ.get("CLICK_MERCHANT_API_USERNAME")
    CLICK_MERCHANT_API_USER = os.environ.get("CLICK_MERCHANT_API_USER", CLICK_MERCHANT_API_USERNAME)
    CLICK_MERCHANT_API_PASSWORD = get_secret(
        "click_merchant_api_password", "CLICK_MERCHANT_API_PASSWORD", required=False
    )
    CLICK_MERCHANT_API_SECRET_KEY = get_secret(
        "click_merchant_api_secret_key", "CLICK_MERCHANT_API_SECRET_KEY", required=False
    )
    CLICK_MERCHANT_API_SECRET = (
        get_secret("click_merchant_api_secret", "CLICK_MERCHANT_API_SECRET", required=False) or CLICK_SECRET_KEY
    )
    CLICK_MERCHANT_API_STATUS_PATH = os.environ.get("CLICK_MERCHANT_API_STATUS_PATH")
    CLICK_MERCHANT_API_STATUS_BY_MTI_PATH = os.environ.get(
        "CLICK_MERCHANT_API_STATUS_BY_MTI_PATH", "/payment/status_by_mti"
    )
    CLICK_MERCHANT_API_REFUND_PATH = os.environ.get("CLICK_MERCHANT_API_REFUND_PATH")
    CLICK_MERCHANT_API_FISCALIZATION_PATH = os.environ.get("CLICK_MERCHANT_API_FISCALIZATION_PATH")
    CLICK_MERCHANT_API_OFD_DATA_PATH = os.environ.get("CLICK_MERCHANT_API_OFD_DATA_PATH")
    CLICK_MERCHANT_API_SUBMIT_QRCODE_PATH = os.environ.get("CLICK_MERCHANT_API_SUBMIT_QRCODE_PATH")
    # Admin-editable (Settings > Payments). CLICK_TIMEOUT_SECONDS is the legacy env name, still honoured here.
    CLICK_MERCHANT_API_TIMEOUT_SECONDS = int(
        os.environ.get("CLICK_MERCHANT_API_TIMEOUT_SECONDS", os.environ.get("CLICK_TIMEOUT_SECONDS", 30)) or 30
    )
    # Fiscal receipt (OFD QR) re-fetch: admin-editable (Settings > Payments > Fiscalization). An env 0 means the
    # default, as the readers' `or 300` / `or 5` did before these became settings.
    CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS = (
        int(os.environ.get("CLICK_FISCALIZATION_OFD_RETRY_DELAY_SECONDS", 300) or 300) or 300
    )
    CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS = (
        int(os.environ.get("CLICK_FISCALIZATION_OFD_RETRY_MAX_ATTEMPTS", 5) or 5) or 5
    )
    CLICK_CALLBACK_ALLOWLIST = [
        ip.strip() for ip in os.environ.get("CLICK_CALLBACK_ALLOWLIST", "").split(",") if ip.strip()
    ]
    # Settings > Payments > Callbacks: may a save leave the Click/Payme callback address lists empty (no address
    # check)? Only production refuses it (ProductionConfig; `payment_callback_address_list`, shared/settings).
    PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED = False
    CLICK_TEST_MODE = os.environ.get("CLICK_TEST_MODE", os.environ.get("TESTING", "false")).lower() == "true"
    # Minimum age before PAY-007 reconciliation polls the gateway (avoids racing
    # webhooks for very fresh payments). Admin-editable (Settings > Payments).
    PAYMENT_RECONCILE_AFTER_MINUTES = int(os.environ.get("PAYMENT_RECONCILE_AFTER_MINUTES", 10) or 10)

    # Two-phase webhook idempotency claim: short provisional TTL taken at
    # check(), promoted to the 24h dedup TTL only when a response is cached.
    WEBHOOK_CLAIM_PROVISIONAL_TTL_SECONDS = int(os.environ.get("WEBHOOK_CLAIM_PROVISIONAL_TTL_SECONDS", "90"))

    # Kill-switch for automatic reversal of duplicate Click charges detected
    # on the Complete webhook (spec 2026-07-08 Case B).
    CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED = (
        os.environ.get("CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED", "true").lower() == "true"
    )

    # Payme Configuration
    PAYME_TIMEOUT_MS = int(os.environ.get("PAYME_TIMEOUT_MS", 43200000))  # 12 hours timeout for transactions

    # Business Configuration
    COMPANY_NAME = os.environ.get("COMPANY_NAME", "Aqua Element")
    COMPANY_LEGAL_NAME = os.environ.get("COMPANY_LEGAL_NAME", "")  # e.g. "OOO Blue Stream Group"
    COMPANY_PHONE = os.environ.get("COMPANY_PHONE", "+998901234567")
    COMPANY_EMAIL = os.environ.get("COMPANY_EMAIL", "info@aqua-element.uz")
    COMPANY_WEBSITE = os.environ.get("COMPANY_WEBSITE", "https://aqua-element.uz")
    COMPANY_TIN = os.environ.get("COMPANY_TIN", "")

    # ---- SEO / GEO (Generative Engine Optimization) ----
    # All values below are OPTIONAL. Empty values cause the relevant snippet to
    # be omitted at render time so we never publish placeholder data to LLMs.
    #
    # Organization / LocalBusiness schema.org components (consumed by base.html
    # JSON-LD blocks). Fill these in to maximise the probability that AI
    # assistants (ChatGPT, Gemini, Perplexity, Claude) and Google/Yandex
    # knowledge panels recognise the brand and surface us in answers.
    COMPANY_FOUNDING_DATE = os.environ.get("COMPANY_FOUNDING_DATE", "")  # ISO YYYY-MM-DD
    COMPANY_LOGO_URL = os.environ.get("COMPANY_LOGO_URL", "")  # absolute URL; defaults to site logo
    COMPANY_STREET_ADDRESS = os.environ.get("COMPANY_STREET_ADDRESS", "")
    COMPANY_CITY = os.environ.get("COMPANY_CITY", "Tashkent")
    COMPANY_REGION = os.environ.get("COMPANY_REGION", "Tashkent Region")
    COMPANY_POSTAL_CODE = os.environ.get("COMPANY_POSTAL_CODE", "")
    COMPANY_COUNTRY_CODE = os.environ.get("COMPANY_COUNTRY_CODE", "UZ")
    COMPANY_GEO_LATITUDE = os.environ.get("COMPANY_GEO_LATITUDE", "")  # e.g. "41.2995"
    COMPANY_GEO_LONGITUDE = os.environ.get("COMPANY_GEO_LONGITUDE", "")  # e.g. "69.2401"
    # The OFFICE's opening hours (owner, 2026-11-14: Mon–Sat 9–18), in schema.org openingHours text: specs
    # "<Mo|Mo-Sa|Tu,Th> HH:MM-HH:MM", comma-separated, e.g. "Mo-Sa 09:00-18:00" or "Mo-Fr 09:00-18:00,Sa 10:00-16:00".
    # ONE value: the Store JSON-LD publishes it and the footer and /contact print it localized
    # (business_app/utils/opening_hours.py). Unset or unreadable: neither prints anything. Not the delivery hours.
    COMPANY_OPENING_HOURS = os.environ.get("COMPANY_OPENING_HOURS", "")
    # External brand-identity links — Wikidata is the single highest-leverage
    # GEO signal. Fill once Milestone 3 (off-site authority) is shipped.
    COMPANY_WIKIDATA_ID = os.environ.get("COMPANY_WIKIDATA_ID", "")  # e.g. "Q123456789"
    COMPANY_WIKIPEDIA_URL = os.environ.get("COMPANY_WIKIPEDIA_URL", "")
    COMPANY_FACEBOOK_URL = os.environ.get("COMPANY_FACEBOOK_URL", "")
    COMPANY_YOUTUBE_URL = os.environ.get("COMPANY_YOUTUBE_URL", "")
    COMPANY_GOOGLE_BUSINESS_URL = os.environ.get("COMPANY_GOOGLE_BUSINESS_URL", "")
    COMPANY_YANDEX_BUSINESS_URL = os.environ.get("COMPANY_YANDEX_BUSINESS_URL", "")
    COMPANY_TWOGIS_URL = os.environ.get("COMPANY_TWOGIS_URL", "")  # 2GIS Tashkent listing

    # ---- Web Analytics ----
    # GA4 and Yandex Metrica snippets in base.html only render when these are
    # set, so leaving them empty in dev/test keeps pages clean. These five and
    # INDEXNOW_ENABLED are the defaults of the admin Settings page (Company > Search).
    GA4_MEASUREMENT_ID = os.environ.get("GA4_MEASUREMENT_ID", "")  # e.g. "G-XXXXXXXXXX"
    YANDEX_METRICA_ID = os.environ.get("YANDEX_METRICA_ID", "")  # numeric counter id
    # Search-console verification meta tags (set when verifying ownership).
    GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "")
    YANDEX_SITE_VERIFICATION = os.environ.get("YANDEX_SITE_VERIFICATION", "")
    BING_SITE_VERIFICATION = os.environ.get("BING_SITE_VERIFICATION", "")
    # IndexNow: submit the public URLs after a product's public details change. The key is the .txt file in static/.
    INDEXNOW_ENABLED = os.environ.get("INDEXNOW_ENABLED", "false").lower() == "true"

    # Tax Committee (Asl Belgisi / xTrace) Configuration
    TAX_COMMITTEE_API_URL = os.environ.get("TAX_COMMITTEE_API_URL", "https://xtrace.aslbelgisi.uz")
    TAX_COMMITTEE_BUSINESS_PLACE_ID = os.environ.get("TAX_COMMITTEE_BUSINESS_PLACE_ID", "")
    TAX_COMMITTEE_PRODUCT_GROUP = os.environ.get("TAX_COMMITTEE_PRODUCT_GROUP", "water")
    TAX_COMMITTEE_RELEASE_TYPE = os.environ.get("TAX_COMMITTEE_RELEASE_TYPE", "PRODUCTION")
    TAX_COMMITTEE_MANUFACTURER_COUNTRY = os.environ.get("TAX_COMMITTEE_MANUFACTURER_COUNTRY", "UZ")
    # Admin-editable (Settings > Payments > Fiscalization).
    TAX_COMMITTEE_API_TIMEOUT_SECONDS = int(os.environ.get("TAX_COMMITTEE_API_TIMEOUT_SECONDS", 30) or 30)
    TAX_COMMITTEE_API_TOKEN = get_secret("tax_committee_api_token", "TAX_COMMITTEE_API_TOKEN", required=False)
    # Payment-time utilisation with the Tax Committee (on/off, and the wait after it before the receipt goes to
    # Click) as before: env, read by PaymentFiscalizationService. The Marking codes page's row of the same name is
    # seeded from these and drives only the proactive pool task. Whether the row should rule both is an owner
    # decision (settings spec, payments review PAY-V3).
    TAX_COMMITTEE_UTILISATION_ENABLED = os.environ.get("TAX_COMMITTEE_UTILISATION_ENABLED", "true").lower() == "true"
    TAX_COMMITTEE_UTILISATION_DELAY_SECONDS = int(os.environ.get("TAX_COMMITTEE_UTILISATION_DELAY_SECONDS", 120) or 120)
    # Admin-editable (Settings > Payments > Fiscalization); this is its zero-rows default.
    PRE_PAYMENT_UTILISATION_WAIT_SECONDS = int(os.environ.get("PRE_PAYMENT_UTILISATION_WAIT_SECONDS", 45) or 45)

    # Proactive marking-code pre-registration (daily Celery task): the pool sizing (targets, trend window, runway,
    # safety, low-water ratio, utilisation chunk size) is the MarkingCodeTaskConfig row (Marking codes page). These
    # two are internal Redis lock/de-dup windows of the replenish run.
    MARKING_CODE_REPLENISH_LOCK_TTL = int(os.environ.get("MARKING_CODE_REPLENISH_LOCK_TTL", 1800) or 1800)
    MARKING_CODE_REPLENISH_DEDUP_TTL = int(os.environ.get("MARKING_CODE_REPLENISH_DEDUP_TTL", 300) or 300)

    # Delivery Configuration
    # Business/money tunables derive from shared.business_config (single source of
    # truth, env-driven). Delivery is currently always free (DEFAULT_DELIVERY_FEE=0);
    # there is no amount-based free-delivery threshold.
    DEFAULT_DELIVERY_FEE = business_config.DEFAULT_DELIVERY_FEE  # UZS (0 = free)
    MAX_SCHEDULE_HORIZON_DAYS = business_config.MAX_SCHEDULE_HORIZON_DAYS
    DEFAULT_DISPATCH_OPEN_TIME = business_config.DEFAULT_DISPATCH_OPEN_TIME
    SCHEDULED_RELEASE_SWEEP_MINUTES = business_config.SCHEDULED_RELEASE_SWEEP_MINUTES
    # DEFAULT_DISPATCH_OPEN_TIME above and the CUSTOMER_LINK_* keys below are the zero-rows defaults of Settings-page
    # values (group delivery). The delivery zone is TASHKENT_POLYGON alone (business_app/utils/geo_validation.py);
    # there is no delivery-range setting.
    MIN_ORDER_AMOUNT = business_config.MIN_ORDER_AMOUNT  # UZS
    MAX_ORDER_ITEMS = business_config.MAX_ORDER_ITEMS
    MAX_CART_ITEMS = business_config.MAX_CART_ITEMS
    MAX_QUANTITY_PER_ITEM = business_config.MAX_QUANTITY_PER_ITEM
    LARGE_ORDER_THRESHOLD_UZS = business_config.LARGE_ORDER_THRESHOLD_UZS
    SALES_DEDUPE_RADIUS_M = business_config.SALES_DEDUPE_RADIUS_M
    # Sales agents — phase 2a (visit loop). One derivation line each, per the
    # single-default rule in shared/business_config.py's docstring: the literals
    # live there, never here. Services read current_app.config[...] so a test can
    # monkeypatch.setitem one value for one app without reloading a module every
    # bot has already imported.
    SALES_GEOFENCE_RADIUS_M = business_config.SALES_GEOFENCE_RADIUS_M
    SALES_SUGGEST_SAFETY_FACTOR = business_config.SALES_SUGGEST_SAFETY_FACTOR
    SALES_DELIVERY_LEAD_DAYS = business_config.SALES_DELIVERY_LEAD_DAYS
    SALES_CADENCE_DAYS_A = business_config.SALES_CADENCE_DAYS_A
    SALES_CADENCE_DAYS_B = business_config.SALES_CADENCE_DAYS_B
    SALES_CADENCE_DAYS_C = business_config.SALES_CADENCE_DAYS_C
    SALES_VISIT_AUTO_ABANDON_HOURS = business_config.SALES_VISIT_AUTO_ABANDON_HOURS
    SALES_CONFIRMATION_TTL_HOURS = business_config.SALES_CONFIRMATION_TTL_HOURS
    SALES_STOCK_QTY_MAX = business_config.SALES_STOCK_QTY_MAX
    SALES_RATE_HISTORY_DAYS = business_config.SALES_RATE_HISTORY_DAYS

    # Sales agents — phase 2b (nightly jobs, morning digest, nearby). Same
    # single-default rule: one derivation line each, no literal here.
    SALES_AT_RISK_RATIO = business_config.SALES_AT_RISK_RATIO
    SALES_DORMANT_DAYS = business_config.SALES_DORMANT_DAYS
    SALES_UNVISITED_ALERT_DAYS = business_config.SALES_UNVISITED_ALERT_DAYS
    SALES_DIGEST_LOCAL_TIME = business_config.SALES_DIGEST_LOCAL_TIME
    SALES_NEARBY_LIMIT = business_config.SALES_NEARBY_LIMIT

    # Sales agents — phase 3 (KPIs, plan-vs-fact, the exceptions feed). Same
    # single-default rule: one derivation line each, no literal here.
    SALES_SHORT_VISIT_SECONDS = business_config.SALES_SHORT_VISIT_SECONDS
    SALES_METRICS_MAX_RANGE_DAYS = business_config.SALES_METRICS_MAX_RANGE_DAYS

    # Sales agents — pay (the ledger sync) and the same-day approval hold. Same single-default
    # rule: one derivation line each, no literal here. Read only as current_app.config[NAME].
    SALES_PAY_SYNC_LOOKBACK_DAYS = business_config.SALES_PAY_SYNC_LOOKBACK_DAYS
    SALES_PAY_SYNC_TOUCH_DAYS = business_config.SALES_PAY_SYNC_TOUCH_DAYS
    SALES_PAY_ONDEMAND_SYNC_SECONDS = business_config.SALES_PAY_ONDEMAND_SYNC_SECONDS
    SALES_STAFF_APPROVAL_HOLD_HOURS = business_config.SALES_STAFF_APPROVAL_HOLD_HOURS

    # Lapsed-customer reorder reminders (spec 2026-10-09 §11). Same single-default rule: one
    # derivation line each. Read them through reorder_reminders.config.current_config(), which
    # applies the range rules; never read these keys raw.
    REORDER_REMINDERS_MODE = business_config.REORDER_REMINDERS_MODE
    REORDER_REMINDER_FALLBACK_DAYS = business_config.REORDER_REMINDER_FALLBACK_DAYS
    REORDER_REMINDER_RATIO = business_config.REORDER_REMINDER_RATIO
    REORDER_REMINDER_MIN_DELIVERIES = business_config.REORDER_REMINDER_MIN_DELIVERIES
    REORDER_REMINDER_MAX_PER_EPISODE = business_config.REORDER_REMINDER_MAX_PER_EPISODE
    REORDER_REMINDER_GAP_DAYS = business_config.REORDER_REMINDER_GAP_DAYS
    REORDER_REMINDER_SNOOZE_DAYS = business_config.REORDER_REMINDER_SNOOZE_DAYS
    REORDER_REMINDER_ESCALATE_AFTER_DAYS = business_config.REORDER_REMINDER_ESCALATE_AFTER_DAYS
    REORDER_REMINDER_FRESH_DAYS = business_config.REORDER_REMINDER_FRESH_DAYS
    REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS = business_config.REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS
    REORDER_REMINDER_LOCAL_TIME = business_config.REORDER_REMINDER_LOCAL_TIME
    ADMIN_UI_BASE_URL = business_config.ADMIN_UI_BASE_URL
    # Unfinished sign-up/address/checkout reminders: read through current_nudge_config(), which validates.
    NUDGE_REGISTRATION_CLOSED_MODE = business_config.NUDGE_REGISTRATION_CLOSED_MODE
    NUDGE_ADDRESS_MODE = business_config.NUDGE_ADDRESS_MODE
    NUDGE_CART_MODE = business_config.NUDGE_CART_MODE
    NUDGE_CART_MAX_AGE_HOURS = business_config.NUDGE_CART_MAX_AGE_HOURS
    NUDGE_HOLDOUT_PERCENT = business_config.NUDGE_HOLDOUT_PERCENT
    NUDGE_HOLDOUT_UNTIL = business_config.NUDGE_HOLDOUT_UNTIL

    # Subscription Configuration (admin-editable: Settings > Orders; this is the zero-rows default)
    MAX_SUBSCRIPTION_ITEMS = int(os.environ.get("MAX_SUBSCRIPTION_ITEMS", 10))

    # Multi-phone customer link suggestions (Phase 1C)
    CUSTOMER_LINK_SUGGESTION_RADIUS_KM = business_config.CUSTOMER_LINK_SUGGESTION_RADIUS_KM
    CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF = business_config.CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF

    # Place-group ("same office") proximity suggestions — METRES (PLACE channel,
    # unrelated to CUSTOMER_LINK_SUGGESTION_RADIUS_KM above, which is the LINK
    # channel). Converted to km once, at the single point of use.
    PLACE_SUGGESTION_RADIUS_M = business_config.PLACE_SUGGESTION_RADIUS_M

    # Shared-place detection: driver-candidate channel (see business_config).
    SHARED_PLACE_CANDIDATE_RADIUS_M = business_config.SHARED_PLACE_CANDIDATE_RADIUS_M
    SHARED_PLACE_DRIVER_ANSWER_WINDOW_S = business_config.SHARED_PLACE_DRIVER_ANSWER_WINDOW_S

    # Duplicate-address guard radii, metres (see business_config). These and the place radii above are
    # admin-editable on Settings > Delivery (shared/settings/defs/delivery.py); these are the zero-rows defaults.
    ADDRESS_DUPLICATE_RADIUS_M = business_config.ADDRESS_DUPLICATE_RADIUS_M
    ADDRESS_MOVE_MAX_M = business_config.ADDRESS_MOVE_MAX_M

    # Security Configuration. Sign-in lock policy, per environment (each class may set its own); the admin
    # Settings page overrides it. PASSWORD_MIN_LENGTH and the code lives are business_config's (the Settings defs).
    MAX_LOGIN_ATTEMPTS = business_config.MAX_LOGIN_ATTEMPTS
    LOCKOUT_DURATION = int(os.environ.get("LOCKOUT_DURATION", 1800))  # 30 minutes

    # OTP code length (structural: the bots' code regex and the serializers bind it). The code lives are admin
    # settings read through shared.settings.get_setting (shared/settings/defs/security.py).
    OTP_CODE_LENGTH = business_config.OTP_CODE_LENGTH

    # Post-delivery admin edit windows (hours)
    ORDER_EDIT_WINDOW_HOURS = business_config.ORDER_EDIT_WINDOW_HOURS
    CASH_EDIT_WINDOW_HOURS = business_config.CASH_EDIT_WINDOW_HOURS

    # CSRF Protection Configuration
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = int(os.environ.get("CSRF_TIME_LIMIT", 3600))  # 1 hour
    WTF_CSRF_SSL_STRICT = os.environ.get("CSRF_SSL_STRICT", "True").lower() == "true"

    @property
    def WTF_CSRF_SECRET_KEY(self):
        return get_secret("secret_key", "CSRF_SECRET_KEY", default=self.SECRET_KEY, required=False)

    WTF_CSRF_CHECK_DEFAULT = False  # Manual CSRF checking for API endpoints
    WTF_CSRF_METHODS = ["POST", "PUT", "PATCH", "DELETE"]

    # Password Security Configuration
    BCRYPT_ROUNDS = int(os.environ.get("BCRYPT_ROUNDS", 12))  # Default 12 rounds for production
    PASSWORD_REHASH_ON_LOGIN = os.environ.get("PASSWORD_REHASH_ON_LOGIN", "True").lower() == "true"

    # API Configuration
    API_PREFIX = "/api/v1"
    API_DOCS_URL = "/docs"
    SWAGGER = {
        "title": "BlueStream Water Platform API",
        "uiversion": 3,
        "version": "1.0.0",
        "description": """
# BlueStream Water Delivery Platform API

Complete REST API for the BlueStream water delivery platform providing endpoints for:

- **Authentication & Authorization**: User registration, login, JWT token management
- **Product Management**: Browse products, categories, pricing, availability
- **Order Processing**: Create orders, track status, order history
- **Payment Integration**: Multiple payment methods, refunds, transactions
- **Delivery Management**: Schedule deliveries, track drivers, delivery zones
- **User Management**: Profile management, addresses, preferences
- **Loyalty Program**: Points, rewards, referrals
- **Notifications**: Real-time updates and alerts

## Authentication
JWT Bearer tokens required for authenticated endpoints. Include in Authorization header:
```
Authorization: Bearer <your_jwt_token>
```

## Rate Limiting
- Authentication: 10-20 requests/hour
- General API: 1000 requests/hour
- Admin endpoints: 500 requests/hour

## Error Format
All responses follow consistent format with `success`, `message`, `data`/`errors` fields.

For complete documentation, examples, and SDKs visit: [API Documentation](/docs/api)
        """,
        "termsOfService": "https://aqua-element.uz/terms",
        "contact": {
            "name": "Aqua Element API Support",
            "url": "https://aqua-element.uz/support",
            "email": "api-support@aqua-element.uz",
        },
        "license": {"name": "Proprietary", "url": "https://aqua-element.uz/license"},
        "externalDocs": {"description": "Complete API Documentation", "url": "/docs/api"},
    }

    # Caching Configuration
    CACHE_TYPE = "redis"

    # Flask-Limiter counts in Redis (each environment's RATELIMIT_STORAGE_URI). A Redis it cannot reach lets the request
    # through rather than answering 500, as the custom `rate_limit` counters do (fail open).
    RATELIMIT_SWALLOW_ERRORS = True

    # Redis Configuration
    @property
    def REDIS_URL(self):
        return get_redis_url()

    @property
    def CELERY_BROKER_URL(self):
        return get_redis_url()

    @property
    def CELERY_RESULT_BACKEND(self):
        return get_redis_url()

    @property
    def CACHE_REDIS_URL(self):
        return get_redis_url()

    # Logging Configuration
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
    LOG_FILE = os.environ.get("LOG_FILE", "logs/app.log")
    LOG_MAX_BYTES = int(os.environ.get("LOG_MAX_BYTES", 10485760))  # 10MB
    LOG_BACKUP_COUNT = int(os.environ.get("LOG_BACKUP_COUNT", 5))

    # Language Configuration
    LANGUAGES = {"en": "English", "uz": "O'zbek", "ru": "Русский"}
    # The env value (else uz); the admin's Settings-page override is served on top by SettingsAwareConfig.
    DEFAULT_LANGUAGE = env_default_language()

    # Timezone Configuration
    # All internal operations use UTC, display uses local timezone
    USE_TZ = True
    TIMEZONE = "UTC"  # Internal storage timezone
    DISPLAY_TIMEZONE = _DISPLAY_TIMEZONE  # User display timezone (from shared.constants → .env)
    ALLOWED_TIMEZONES = [
        "UTC",
        "Asia/Tashkent",
        "Asia/Almaty",
        "Asia/Bishkek",
        "Asia/Dushanbe",
        "Asia/Ashgabat",
        "Europe/Moscow",
    ]

    # Date/Time formatting
    DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S %Z"
    DATE_FORMAT = "%Y-%m-%d"
    TIME_FORMAT = "%H:%M:%S"
    ISO_DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"

    # COD reconciliation and custody controls
    COD_CASH_WARNING_THRESHOLD_UZS = business_config.COD_CASH_WARNING_THRESHOLD_UZS
    COD_CASH_ESCALATION_THRESHOLD_UZS = business_config.COD_CASH_ESCALATION_THRESHOLD_UZS
    # Plan E: place COD attribution. Ships ON; see shared/business_config.py. Admin-editable on Settings > Delivery
    # (shared/settings/defs/delivery.py), which the staff bot reads too; this is the zero-rows default.
    PLACE_COD_COLLECTION_ENABLED = business_config.PLACE_COD_COLLECTION_ENABLED
    # Admin-editable on Settings > Payments (shared/settings/defs/payments.py); these are the zero-rows defaults.
    # Kept inside the settings' bounds the way their readers did before: an env 0 or below meant 60 min for the
    # reminder beat (a `*/0` crontab would stop beat), and 0 meant 7 days, below 0 one day, for the due date.
    COD_REMINDER_INTERVAL_MINUTES = int(os.environ.get("COD_REMINDER_INTERVAL_MINUTES", 60) or 60)
    if COD_REMINDER_INTERVAL_MINUTES <= 0:
        COD_REMINDER_INTERVAL_MINUTES = 60
    COD_RECONCILIATION_WARNING_DAYS = max(int(os.environ.get("COD_RECONCILIATION_WARNING_DAYS", 7) or 7) or 7, 1)

    # Audit Trail Configuration
    AUDIT_LOG_RETENTION_DAYS = int(os.environ.get("AUDIT_LOG_RETENTION_DAYS", 90))
    AUDIT_LOG_PRESERVE_CRITICAL = os.environ.get("AUDIT_LOG_PRESERVE_CRITICAL", "True").lower() == "true"
    AUDIT_LOG_BATCH_SIZE = int(os.environ.get("AUDIT_LOG_BATCH_SIZE", 1000))

    # Backup retention (backup_tasks). Today's values: what compose passes the worker (docker-compose.yml) or the
    # Pi's .env; the Settings page overrides them (group `system`, section `backups`).
    BACKUP_LOCAL_RETENTION_DAYS = int(os.environ.get("BACKUP_LOCAL_RETENTION_DAYS", 14))
    BACKUP_OFFSITE_RETENTION_DAYS_DB = int(os.environ.get("BACKUP_OFFSITE_RETENTION_DAYS_DB", 90))
    BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS = int(os.environ.get("BACKUP_OFFSITE_RETENTION_DAYS_UPLOADS", 365))

    # Content Security Policy settings
    CSP_REPORT_ONLY = os.environ.get("CSP_REPORT_ONLY", "False").lower() == "true"
    CSP_REPORT_URI = "/csp-report"
    CSP_SOURCES = {
        # Additional CSP sources can be configured here
        "script-src": [],
        "style-src": [],
        "img-src": [],
        "connect-src": [],
        "font-src": [],
        "media-src": [],
        "object-src": [],
        "frame-src": [],
    }

    @classmethod
    def validate_required_env_vars(cls):
        """Validate that required environment variables and secrets are set"""
        required_secrets = [
            ("secret_key", "SECRET_KEY"),
            ("postgres_password", "POSTGRES_PASSWORD"),
            ("telegram_bot_token", "TELEGRAM_BOT_TOKEN"),
        ]

        missing_secrets = []
        for secret_name, env_var in required_secrets:
            try:
                value = get_secret(secret_name, env_var, required=True)
                if not value:
                    missing_secrets.append(f"{secret_name}/{env_var}")
            except ValueError:
                missing_secrets.append(f"{secret_name}/{env_var}")

        if missing_secrets:
            raise ValueError(f"Missing required secrets: {', '.join(missing_secrets)}")

    @classmethod
    def validate_debug_mode(cls):
        """Validate debug mode is properly configured"""
        # Base implementation - can be overridden in subclasses

    @classmethod
    def init_app(cls, app):
        """Initialize application with this configuration"""
        cls.validate_required_env_vars()
        cls.validate_secret_key()
        cls.validate_debug_mode()

        # Create necessary directories
        import pathlib

        log_dir = pathlib.Path(cls.LOG_FILE).parent
        log_dir.mkdir(parents=True, exist_ok=True)

        upload_dir = pathlib.Path(cls.UPLOAD_FOLDER)
        if not upload_dir.is_absolute():
            upload_dir = pathlib.Path(app.root_path).parent / upload_dir
        upload_dir.mkdir(parents=True, exist_ok=True)
        app.config["UPLOAD_FOLDER"] = str(upload_dir.resolve())
