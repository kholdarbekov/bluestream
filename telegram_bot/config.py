"""
Configuration settings for the Telegram Bot
"""
import os
from dataclasses import dataclass
from typing import Dict, List, Optional
from shared.constants import DISPLAY_TIMEZONE

# Import secrets manager for secure secret retrieval
# Temporarily use fallback for development/testing
use_fallback = os.environ.get('USE_SECRETS_FALLBACK', 'true').lower() == 'true'

if not use_fallback:
    try:
        from shared.secrets_manager import get_secret, get_database_url, get_redis_url
    except ImportError:
        use_fallback = True

if use_fallback:
    # Fallback if shared module is not available or disabled
    def get_secret(secret_name: str, env_var: str = None, default: str = None, required: bool = True):
        """Fallback secret getter that uses environment variables"""
        value = os.environ.get(env_var or secret_name.upper())
        if not value and default:
            value = default
        if not value and required:
            raise ValueError(f"Required secret '{secret_name}' not found")
        return value

    def get_database_url():
        """Fallback database URL builder"""
        # Check if full DATABASE_URL is provided first
        if os.environ.get('DATABASE_URL'):
            return os.environ.get('DATABASE_URL')

        # Otherwise build from components
        host = os.environ.get('POSTGRES_HOST', 'postgres')  # Default to 'postgres' for Docker
        port = os.environ.get('POSTGRES_PORT', '5432')
        database = os.environ.get('POSTGRES_DB', 'bluestream_db')
        user = os.environ.get('POSTGRES_USER', 'postgres')
        password = os.environ.get('POSTGRES_PASSWORD', 'postgres')
        return f"postgresql://{user}:{password}@{host}:{port}/{database}"

    def get_redis_url():
        """Fallback Redis URL builder"""
        # Check if full REDIS_URL is provided first
        if os.environ.get('REDIS_URL'):
            return os.environ.get('REDIS_URL')

        # Otherwise build from components
        host = os.environ.get('REDIS_HOST', 'redis')  # Default to 'redis' for Docker
        port = os.environ.get('REDIS_PORT', '6379')
        db = os.environ.get('REDIS_DB', '1')
        password = os.environ.get('REDIS_PASSWORD')
        if password:
            return f"redis://:{password}@{host}:{port}/{db}"
        else:
            return f"redis://{host}:{port}/{db}"


@dataclass
class TelegramConfig:
    """Telegram bot configuration"""
    bot_token: str
    webhook_url: Optional[str] = None
    webhook_port: int = 8443
    webhook_listen: str = "0.0.0.0"
    webhook_ssl_cert: Optional[str] = None
    webhook_ssl_priv: Optional[str] = None

    # Rate limiting
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 30
    rate_limit_window: int = 60  # seconds
    # Behaviour when Redis is unavailable. "closed" = deny (fail closed, audit BOT-005
    # default); "open" = allow all traffic with critical alert (preserves UX, weakens defense).
    rate_limit_fail_mode: str = 'closed'
    # How long to wait between Redis reconnect attempts after a failure (seconds).
    rate_limit_redis_retry_seconds: int = 30

    # Support settings
    support_chat_id: Optional[int] = None

    # Polling/network resilience settings
    polling_timeout: int = 30
    poll_interval: float = 0.0
    bootstrap_retries: int = -1
    # Messages sent while the bot was down (a deploy) are answered when it is back; open flows are restored
    # before the backlog is fetched (flow_persistence.py, spec 2026-12-08 §2).
    drop_pending_updates: bool = False

    request_connection_pool_size: int = 8
    request_connect_timeout: float = 10.0
    request_read_timeout: float = 30.0
    request_write_timeout: float = 30.0
    request_pool_timeout: float = 5.0
    request_max_retries: int = 3
    request_retry_backoff_seconds: float = 0.75
    request_retry_max_backoff_seconds: float = 5.0

    get_updates_connection_pool_size: int = 4
    get_updates_connect_timeout: float = 15.0
    get_updates_read_timeout: float = 45.0
    get_updates_write_timeout: float = 30.0
    get_updates_pool_timeout: float = 5.0
    get_updates_max_retries: int = 3
    get_updates_retry_backoff_seconds: float = 0.75
    get_updates_retry_max_backoff_seconds: float = 5.0


@dataclass
class DatabaseConfig:
    """Database configuration"""
    url: str
    pool_size: int = 20
    max_overflow: int = 30
    pool_timeout: int = 30
    pool_recycle: int = 3600


@dataclass
class RedisConfig:
    """Redis configuration"""
    url: str
    encoding: str = "utf-8"
    decode_responses: bool = True
    socket_timeout: int = 5
    socket_connect_timeout: int = 5


@dataclass
class BusinessAPIConfig:
    """Business API configuration"""
    base_url: str
    timeout: int = 30
    max_retries: int = 3
    retry_delay: float = 1.0

    # SSL configuration
    ssl_verify: bool = True  # Enable SSL verification by default
    ssl_cert_path: Optional[str] = None  # Path to custom SSL certificate

    # API endpoints
    auth_endpoint: str = "/api/v1/auth"
    products_endpoint: str = "/api/v1/products"
    orders_endpoint: str = "/api/v1/orders"
    payments_endpoint: str = "/api/v1/payments"
    delivery_endpoint: str = "/api/v1/delivery"
    subscriptions_endpoint: str = "/api/v1/subscriptions"
    loyalty_endpoint: str = "/api/v1/loyalty"
    analytics_endpoint: str = "/api/v1/analytics"


@dataclass
class PaymentConfig:
    """Payment providers configuration"""
    # Payme
    payme_merchant_id: Optional[str] = None
    payme_secret_key: Optional[str] = None
    payme_test_mode: bool = True

    # Click
    click_merchant_id: Optional[str] = None
    click_service_id: Optional[str] = None
    click_secret_key: Optional[str] = None
    click_test_mode: bool = True

    # Supported currencies
    supported_currencies: List[str] = None

    def __post_init__(self):
        if self.supported_currencies is None:
            self.supported_currencies = ['UZS', 'USD']


@dataclass
class LocalizationConfig:
    """Multi-language configuration"""
    default_language: str = "en"
    supported_languages: List[str] = None
    fallback_language: str = "en"

    def __post_init__(self):
        if self.supported_languages is None:
            self.supported_languages = ["en", "uz", "ru"]


@dataclass
class TimezoneConfig:
    """Timezone configuration"""
    default_timezone: str = DISPLAY_TIMEZONE
    display_format_uz: str = "%d.%m.%Y, %H:%M"
    display_format_ru: str = "%d.%m.%Y, %H:%M"
    display_format_en: str = "%m/%d/%Y, %I:%M %p"


@dataclass
class FeatureConfig:
    """Feature flags configuration"""
    # Core features
    enable_registration: bool = True
    enable_guest_orders: bool = True
    enable_voice_messages: bool = True
    enable_location_sharing: bool = True

    # Payment features
    enable_cash_on_delivery: bool = True
    enable_online_payments: bool = True
    enable_business_accounts: bool = True

    # Delivery features
    enable_express_delivery: bool = True
    enable_scheduled_delivery: bool = True
    enable_delivery_tracking: bool = True
    enable_live_location: bool = True

    # Advanced features
    enable_subscriptions: bool = True
    enable_loyalty_program: bool = True
    enable_referrals: bool = True
    enable_analytics: bool = True
    enable_admin_panel: bool = True

    # AI features
    enable_ai_recommendations: bool = True
    enable_chatbot_mode: bool = True
    enable_smart_reorder: bool = True


@dataclass
class SecurityConfig:
    """Security configuration"""
    jwt_secret_key: str
    # HMAC secret for the backend → main-bot `/internal/*` webhook contract.
    # MUST equal the backend's BOT_WEBHOOK_SECRET. Distinct from JWT_SECRET_KEY
    # (auth tokens) and WEBHOOK_SECRET (staff_bot trust boundary) — sharing
    # them across boundaries collapses three trust domains into one.
    webhook_secret: Optional[str] = None
    jwt_expiry_hours: int = 24
    jwt_refresh_expiry_days: int = 30

    # Rate limiting
    max_login_attempts: int = 5
    login_lockout_duration: int = 300  # seconds

    # Data encryption
    encrypt_personal_data: bool = True
    encryption_key: Optional[str] = None


@dataclass
class SentryConfig:
    """Sentry error tracking configuration"""
    dsn: Optional[str] = None
    environment: str = "development"
    traces_sample_rate: float = 1.0
    profiles_sample_rate: float = 1.0
    send_default_pii: bool = False
    debug: bool = False

    @property
    def enabled(self) -> bool:
        """Check if Sentry is enabled (DSN is configured)"""
        return bool(self.dsn)


class BotConfig:
    """Main bot configuration"""

    def __init__(self):
        # Load environment variables using secrets manager
        self.telegram = TelegramConfig(
            bot_token=get_secret('telegram_bot_token', 'TELEGRAM_BOT_TOKEN', required=True),
            webhook_url=os.getenv('WEBHOOK_URL'),
            webhook_port=int(os.getenv('WEBHOOK_PORT', '8443')),
            polling_timeout=int(os.getenv('TELEGRAM_POLLING_TIMEOUT', '30')),
            poll_interval=float(os.getenv('TELEGRAM_POLL_INTERVAL', '0.0')),
            bootstrap_retries=int(os.getenv('TELEGRAM_BOOTSTRAP_RETRIES', '-1')),
            drop_pending_updates=os.getenv('TELEGRAM_DROP_PENDING_UPDATES', 'false').lower() == 'true',
            request_connection_pool_size=int(os.getenv('TELEGRAM_REQUEST_CONNECTION_POOL_SIZE', '8')),
            request_connect_timeout=float(os.getenv('TELEGRAM_REQUEST_CONNECT_TIMEOUT', '10')),
            request_read_timeout=float(os.getenv('TELEGRAM_REQUEST_READ_TIMEOUT', '30')),
            request_write_timeout=float(os.getenv('TELEGRAM_REQUEST_WRITE_TIMEOUT', '30')),
            request_pool_timeout=float(os.getenv('TELEGRAM_REQUEST_POOL_TIMEOUT', '5')),
            request_max_retries=int(os.getenv('TELEGRAM_REQUEST_MAX_RETRIES', '3')),
            request_retry_backoff_seconds=float(os.getenv('TELEGRAM_REQUEST_RETRY_BACKOFF_SECONDS', '0.75')),
            request_retry_max_backoff_seconds=float(os.getenv('TELEGRAM_REQUEST_RETRY_MAX_BACKOFF_SECONDS', '5')),
            get_updates_connection_pool_size=int(os.getenv('TELEGRAM_GET_UPDATES_CONNECTION_POOL_SIZE', '4')),
            get_updates_connect_timeout=float(os.getenv('TELEGRAM_GET_UPDATES_CONNECT_TIMEOUT', '15')),
            get_updates_read_timeout=float(os.getenv('TELEGRAM_GET_UPDATES_READ_TIMEOUT', '45')),
            get_updates_write_timeout=float(os.getenv('TELEGRAM_GET_UPDATES_WRITE_TIMEOUT', '30')),
            get_updates_pool_timeout=float(os.getenv('TELEGRAM_GET_UPDATES_POOL_TIMEOUT', '5')),
            get_updates_max_retries=int(os.getenv('TELEGRAM_GET_UPDATES_MAX_RETRIES', '3')),
            get_updates_retry_backoff_seconds=float(os.getenv('TELEGRAM_GET_UPDATES_RETRY_BACKOFF_SECONDS', '0.75')),
            get_updates_retry_max_backoff_seconds=float(os.getenv('TELEGRAM_GET_UPDATES_RETRY_MAX_BACKOFF_SECONDS', '5')),
            rate_limit_enabled=os.getenv('TELEGRAM_RATE_LIMIT_ENABLED', 'true').lower() == 'true',
            rate_limit_requests=int(os.getenv('TELEGRAM_RATE_LIMIT_REQUESTS', '30')),
            rate_limit_window=int(os.getenv('TELEGRAM_RATE_LIMIT_WINDOW', '60')),
            rate_limit_fail_mode=os.getenv('TELEGRAM_RATE_LIMIT_FAIL_MODE', 'closed').lower(),
            rate_limit_redis_retry_seconds=int(os.getenv('TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS', '30')),
        )

        self.database = DatabaseConfig(
            url=get_database_url(),
            pool_size=int(os.getenv('DB_POOL_SIZE', '20')),
        )

        self.redis = RedisConfig(
            url=get_redis_url(),
        )

        self.business_api = BusinessAPIConfig(
            base_url=os.getenv('BUSINESS_APP_URL', 'http://business_app:80'),
            ssl_verify=os.getenv('BUSINESS_API_SSL_VERIFY', 'true').lower() == 'true',
            ssl_cert_path=os.getenv('BUSINESS_API_SSL_CERT_PATH'),
            timeout=int(os.getenv('BUSINESS_API_TIMEOUT', '30')),
            max_retries=int(os.getenv('BUSINESS_API_MAX_RETRIES', '3')),
        )

        self.payments = PaymentConfig(
            payme_merchant_id=os.getenv('PAYME_MERCHANT_ID'),
            payme_secret_key=get_secret('payme_secret_key', 'PAYME_SECRET_KEY', required=False),
            payme_test_mode=os.getenv('PAYME_TEST_MODE', 'true').lower() == 'true',
            click_merchant_id=os.getenv('CLICK_MERCHANT_ID'),
            click_service_id=os.getenv('CLICK_SERVICE_ID'),
            click_secret_key=get_secret('click_secret_key', 'CLICK_SECRET_KEY', required=False),
            click_test_mode=os.getenv('CLICK_TEST_MODE', 'true').lower() == 'true',
        )

        self.localization = LocalizationConfig(
            default_language=os.getenv('DEFAULT_LANGUAGE', 'en'),
            # Read from the environment rather than left at the dataclass
            # default: the fallback decides what a customer reads when their
            # own language has no row, and it was previously impossible to
            # deploy anything other than English.
            fallback_language=os.getenv('FALLBACK_LANGUAGE', 'en'),
        )

        self.features = FeatureConfig()

        self.timezone = TimezoneConfig(
            default_timezone=os.getenv('DISPLAY_TIMEZONE', DISPLAY_TIMEZONE),
        )

        self.security = SecurityConfig(
            jwt_secret_key=os.environ.get('JWT_SECRET_KEY') or os.environ.get('SECRET_KEY'),
            # Read BOT_WEBHOOK_SECRET — the backend signs with this name
            # (business_app/config/base.py::BOT_WEBHOOK_SECRET). The previous
            # WEBHOOK_SECRET name belonged to the staff_bot contract and was
            # the root cause of the 401 "Invalid webhook signature" rejection
            # of payment-success webhooks.
            webhook_secret=os.environ.get('BOT_WEBHOOK_SECRET'),
            encryption_key=os.environ.get('ENCRYPTION_KEY'),
        )

        self.sentry = SentryConfig(
            dsn=os.environ.get('SENTRY_DSN'),
            environment=os.environ.get('SENTRY_ENVIRONMENT', os.environ.get('FLASK_ENV', 'development')),
            traces_sample_rate=float(os.environ.get('SENTRY_TRACES_SAMPLE_RATE', '1.0')),
            profiles_sample_rate=float(os.environ.get('SENTRY_PROFILES_SAMPLE_RATE', '1.0')),
            send_default_pii=os.environ.get('SENTRY_SEND_DEFAULT_PII', 'false').lower() == 'true',
            debug=os.environ.get('SENTRY_DEBUG', 'false').lower() == 'true',
        )

        # Validate required configuration
        self._validate_config()

    def _validate_config(self):
        """Validate required configuration values"""
        required_fields = [
            (self.telegram.bot_token, "TELEGRAM_BOT_TOKEN"),
            (self.database.url, "DATABASE_URL"),
            (self.business_api.base_url, "BUSINESS_APP_URL"),
            (self.security.jwt_secret_key, "JWT_SECRET_KEY"),
            # BOT_WEBHOOK_SECRET is mandatory: without it the bot can't verify
            # /internal/payment-success webhooks from the backend, which
            # silently breaks customer-facing payment success notifications.
            # Fail fast at startup instead of in-flight at webhook time.
            (self.security.webhook_secret, "BOT_WEBHOOK_SECRET"),
        ]

        missing_fields = [field_name for field_value, field_name in required_fields if not field_value]

        if missing_fields:
            raise ValueError(f"Missing required configuration: {', '.join(missing_fields)}")

    # Admin checks are now handled by backend API permissions

    def get_api_url(self, endpoint: str) -> str:
        """Get full API URL for endpoint"""
        return f"{self.business_api.base_url.rstrip('/')}{endpoint}"


# Global configuration instance
config = BotConfig()
