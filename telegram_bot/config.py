"""
Configuration settings for the Telegram Bot
"""
import os
from dataclasses import dataclass
from typing import List, Optional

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

    # The per-customer message limit and the SMS code limit are Settings-page values (TELEGRAM_RATE_LIMIT_REQUESTS,
    # _WINDOW, _REDIS_RETRY_SECONDS, TELEGRAM_OTP_RATE_LIMIT_*), read per update in utils.py.
    # Their kill switch and Redis-down mode stay in the env, kept off the page like the backend's RATELIMIT_ENABLED
    # (docs/settings_exclusions.md §2.3).
    rate_limit_enabled: bool = True
    # Behaviour when Redis is unavailable. "closed" = deny (fail closed, audit BOT-005
    # default); "open" = allow all traffic with critical alert (preserves UX, weakens defense).
    rate_limit_fail_mode: str = 'closed'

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
    pool_timeout: int = 30


@dataclass
class RedisConfig:
    """Redis configuration"""
    url: str


@dataclass
class BusinessAPIConfig:
    """Business API configuration"""
    base_url: str
    timeout: int = 30
    # Retries, their pause and the circuit breaker are Settings-page values (BUSINESS_API_MAX_RETRIES,
    # BUSINESS_API_RETRY_DELAY_SECONDS, BOT_API_CIRCUIT_BREAKER_*), read per call in api_client.py.

    # SSL configuration
    ssl_verify: bool = True  # Enable SSL verification by default
    ssl_cert_path: Optional[str] = None  # Path to custom SSL certificate


@dataclass
class LocalizationConfig:
    """Multi-language configuration"""
    supported_languages: List[str] = None
    # The default language is the Settings-page value DEFAULT_LANGUAGE (shared.i18n_rendering.system_default_language),
    # read per lookup in i18n.py.
    # The fallback language is the Settings-page value FALLBACK_LANGUAGE, read per lookup in i18n.py.

    def __post_init__(self):
        if self.supported_languages is None:
            self.supported_languages = ["en", "uz", "ru"]


@dataclass
class SecurityConfig:
    """Security configuration"""
    jwt_secret_key: str
    # HMAC secret for the backend → main-bot `/internal/*` webhook contract.
    # MUST equal the backend's BOT_WEBHOOK_SECRET. Distinct from JWT_SECRET_KEY
    # (auth tokens) and WEBHOOK_SECRET (staff_bot trust boundary) — sharing
    # them across boundaries collapses three trust domains into one.
    webhook_secret: Optional[str] = None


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
            rate_limit_fail_mode=os.getenv('TELEGRAM_RATE_LIMIT_FAIL_MODE', 'closed').lower(),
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
        )

        self.localization = LocalizationConfig()

        self.security = SecurityConfig(
            jwt_secret_key=os.environ.get('JWT_SECRET_KEY') or os.environ.get('SECRET_KEY'),
            # Read BOT_WEBHOOK_SECRET — the backend signs with this name
            # (business_app/config/base.py::BOT_WEBHOOK_SECRET). The previous
            # WEBHOOK_SECRET name belonged to the staff_bot contract and was
            # the root cause of the 401 "Invalid webhook signature" rejection
            # of payment-success webhooks.
            webhook_secret=os.environ.get('BOT_WEBHOOK_SECRET'),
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
