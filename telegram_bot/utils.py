"""
Utility functions for the Telegram Bot
"""
import logging
import asyncio
from typing import Any, Dict, List, Optional
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import wraps
import json
import re

from shared.business_config import OTP_CODE_LENGTH
from shared.constants import DISPLAY_TIMEZONE, ORDER_DISPLAY_AWAITING_NEW_DATE
from shared.payment_methods import is_contract_rail

import redis.asyncio as aioredis
import sentry_sdk
from telegram import Update, ReplyKeyboardRemove
from telegram.ext import ContextTypes, filters
from telegram.error import TelegramError, NetworkError, TimedOut

from database import db_manager, BotUserRepository
from i18n import i18n
from config import config
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting

logger = logging.getLogger('utils')

_NETWORK_ERROR_LOG_COOLDOWN_SECONDS = 60
_last_network_error_log_at: Optional[datetime] = None


def _is_transient_polling_network_error(update: object, error: Exception) -> bool:
    """Return True for expected polling transport disconnects that auto-retry."""
    if isinstance(update, Update):
        return False
    if not isinstance(error, NetworkError):
        return False

    error_text = str(error)
    transient_markers = (
        'RemoteProtocolError',
        'Server disconnected without sending a response',
        'ReadTimeout',
        'ConnectError',
        'PoolTimeout',
    )
    return any(marker in error_text for marker in transient_markers)


def _is_transient_telegram_request_error(error: Exception) -> bool:
    """Return True for transient Telegram request transport failures."""
    if isinstance(error, TimedOut):
        return True
    if not isinstance(error, NetworkError):
        return False

    error_text = str(error)
    transient_markers = (
        'Timed out',
        'ConnectTimeout',
        'ReadTimeout',
        'WriteTimeout',
        'PoolTimeout',
        'ConnectError',
        'RemoteProtocolError',
        'Server disconnected without sending a response',
    )
    return any(marker in error_text for marker in transient_markers)


def _should_log_network_warning() -> bool:
    """Rate-limit repeated transient polling warning logs."""
    global _last_network_error_log_at
    now = datetime.now(timezone.utc)
    if _last_network_error_log_at is None:
        _last_network_error_log_at = now
        return True
    if (now - _last_network_error_log_at).total_seconds() >= _NETWORK_ERROR_LOG_COOLDOWN_SECONDS:
        _last_network_error_log_at = now
        return True
    return False


class _RedisLimiterSettings:
    """What both bot limiters read per call: what to do while Redis is down (TELEGRAM_RATE_LIMIT_FAIL_MODE, env only:
    config.telegram.rate_limit_fail_mode), and from the Settings page (live) how long to wait between reconnect tries
    (TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS) and how often the same Redis failure may be alerted
    (REDIS_FAILURE_ALERT_COOLDOWN_SECONDS, the interval `shared.redis_failure` uses too)."""

    @property
    def _fail_mode(self) -> str:
        return (config.telegram.rate_limit_fail_mode or 'closed').lower()

    @property
    def _retry_seconds(self) -> int:
        return get_setting('TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS')

    @property
    def _fail_alert_cooldown_seconds(self) -> int:
        return get_setting('REDIS_FAILURE_ALERT_COOLDOWN_SECONDS')


class RateLimiter(_RedisLimiterSettings):
    """Redis-backed sliding window rate limiter for bot requests.

    Fails closed when Redis is unavailable (audit BOT-005 default) so multi-replica
    deployments do not silently degrade into `N_replicas × configured_limit`. Ops can
    set ``TELEGRAM_RATE_LIMIT_FAIL_MODE=open`` to preserve availability at the cost
    of defense — every denial in that mode emits a critical Sentry alert.
    """

    def __init__(self):
        self._redis: Optional[aioredis.Redis] = None
        self._redis_available = False
        self._last_connect_attempt: Optional[datetime] = None
        self._last_fail_alert_at: Optional[datetime] = None

    async def _ensure_redis(self) -> bool:
        """Connect to Redis, retrying periodically on failure."""
        if self._redis_available:
            return True

        now = datetime.now(timezone.utc)
        if (
            self._last_connect_attempt is not None
            and (now - self._last_connect_attempt).total_seconds() < self._retry_seconds
        ):
            return False  # recent failure — back off
        self._last_connect_attempt = now

        try:
            if self._redis is None:
                self._redis = aioredis.from_url(
                    config.redis.url, encoding='utf-8', decode_responses=True
                )
            await self._redis.ping()
            self._redis_available = True
            logger.info("RateLimiter connected to Redis")
            return True
        except Exception as e:
            self._redis_available = False
            logger.error("RateLimiter Redis unavailable: %s", e)
            return False

    def _report_redis_failure(self, reason: str) -> None:
        """Send a throttled Sentry alert when Redis fails (fail-closed or -open)."""
        now = datetime.now(timezone.utc)
        if (
            self._last_fail_alert_at is not None
            and (now - self._last_fail_alert_at).total_seconds() < self._fail_alert_cooldown_seconds
        ):
            return
        self._last_fail_alert_at = now
        logger.critical("RateLimiter Redis unavailable, fail_mode=%s: %s", self._fail_mode, reason)
        try:
            with sentry_sdk.push_scope() as scope:
                scope.set_tag('component', 'bot_rate_limiter')
                scope.set_tag('fail_mode', self._fail_mode)
                scope.set_level('error')
                sentry_sdk.capture_message(
                    f"Bot rate limiter Redis unavailable (fail_mode={self._fail_mode}): {reason}"
                )
        except Exception:
            pass

    async def allow_request(self, user_id: int) -> bool:
        """Return True if the user is within rate limits.

        Falls closed (returns False) when Redis is unavailable unless
        TELEGRAM_RATE_LIMIT_FAIL_MODE is 'open'.
        """
        if not config.telegram.rate_limit_enabled:
            return True

        if await self._ensure_redis():
            try:
                return await self._allow_request_redis(user_id)
            except Exception as e:
                self._redis_available = False
                self._report_redis_failure(f"pipeline error: {e}")
                return self._fail_mode == 'open'

        self._report_redis_failure("connection unavailable")
        return self._fail_mode == 'open'

    async def _allow_request_redis(self, user_id: int) -> bool:
        """Sliding window counter via Redis sorted set."""
        key = RedisKeyspace.bot_rate_limit(user_id)
        window_seconds = get_setting('TELEGRAM_RATE_LIMIT_WINDOW')
        now = datetime.now(timezone.utc).timestamp()
        window_start = now - window_seconds

        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(key, 0, window_start)
        pipe.zcard(key)
        pipe.zadd(key, {str(now): now})
        pipe.expire(key, window_seconds)
        results = await pipe.execute()

        current_count = results[1]  # zcard result
        return current_count < get_setting('TELEGRAM_RATE_LIMIT_REQUESTS')


class UserCache:
    """Cache for user data with max size and periodic cleanup"""

    MAX_SIZE = 10000
    CLEANUP_INTERVAL = 300  # 5 minutes

    def __init__(self):
        self.cache: Dict[int, Dict[str, Any]] = {}
        self._last_cleanup = datetime.now(timezone.utc)

    @property
    def cache_timeout(self) -> int:
        """Seconds a cached profile is reused: the Settings-page value TELEGRAM_USER_CACHE_SECONDS (live)."""
        return get_setting('TELEGRAM_USER_CACHE_SECONDS')

    def _periodic_cleanup(self):
        """Remove expired entries periodically"""
        now = datetime.now(timezone.utc)
        if now - self._last_cleanup < timedelta(seconds=self.CLEANUP_INTERVAL):
            return
        self._last_cleanup = now
        cutoff = now - timedelta(seconds=self.cache_timeout)
        expired_keys = [
            uid for uid, (_, ts) in self.cache.items()
            if ts < cutoff
        ]
        for uid in expired_keys:
            del self.cache[uid]

    def get(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Get user data from cache"""
        if user_id in self.cache:
            data, timestamp = self.cache[user_id]
            if datetime.now(timezone.utc) - timestamp < timedelta(seconds=self.cache_timeout):
                return data
            else:
                del self.cache[user_id]
        return None

    def set(self, user_id: int, data: Dict[str, Any]):
        """Set user data in cache"""
        self._periodic_cleanup()
        # Evict oldest entries if at max size
        if len(self.cache) >= self.MAX_SIZE and user_id not in self.cache:
            oldest_key = min(self.cache, key=lambda k: self.cache[k][1])
            del self.cache[oldest_key]
        self.cache[user_id] = (data, datetime.now(timezone.utc))

    def remove(self, user_id: int):
        """Remove user from cache"""
        if user_id in self.cache:
            del self.cache[user_id]


class OTPRateLimiter(_RedisLimiterSettings):
    """Redis-backed rate limiter for OTP requests (stricter limits).

    Fails closed when Redis is unavailable — OTP is a brute-force target, so an
    in-memory fallback across replicas would silently multiply the effective limit.
    Shares the fail_mode and retry cadence with ``RateLimiter`` (see BOT-005).
    """

    def __init__(self):
        self._redis: Optional[aioredis.Redis] = None
        self._redis_available = False
        self._last_connect_attempt: Optional[datetime] = None
        self._last_fail_alert_at: Optional[datetime] = None

    async def _ensure_redis(self) -> bool:
        if self._redis_available:
            return True

        now = datetime.now(timezone.utc)
        if (
            self._last_connect_attempt is not None
            and (now - self._last_connect_attempt).total_seconds() < self._retry_seconds
        ):
            return False
        self._last_connect_attempt = now

        try:
            if self._redis is None:
                self._redis = aioredis.from_url(
                    config.redis.url, encoding='utf-8', decode_responses=True
                )
            await self._redis.ping()
            self._redis_available = True
            return True
        except Exception as e:
            self._redis_available = False
            logger.error("OTPRateLimiter Redis unavailable: %s", e)
            return False

    def _report_redis_failure(self, reason: str) -> None:
        now = datetime.now(timezone.utc)
        if (
            self._last_fail_alert_at is not None
            and (now - self._last_fail_alert_at).total_seconds() < self._fail_alert_cooldown_seconds
        ):
            return
        self._last_fail_alert_at = now
        logger.critical("OTPRateLimiter Redis unavailable, fail_mode=%s: %s", self._fail_mode, reason)
        try:
            with sentry_sdk.push_scope() as scope:
                scope.set_tag('component', 'bot_otp_rate_limiter')
                scope.set_tag('fail_mode', self._fail_mode)
                scope.set_level('error')
                sentry_sdk.capture_message(
                    f"Bot OTP rate limiter Redis unavailable (fail_mode={self._fail_mode}): {reason}"
                )
        except Exception:
            pass

    async def allow_otp_request(self, user_id: int) -> bool:
        """Return True if the user is within OTP rate limits."""
        if await self._ensure_redis():
            try:
                return await self._allow_redis(user_id)
            except Exception as e:
                self._redis_available = False
                self._report_redis_failure(f"pipeline error: {e}")
                return self._fail_mode == 'open'

        self._report_redis_failure("connection unavailable")
        return self._fail_mode == 'open'

    async def _allow_redis(self, user_id: int) -> bool:
        key = RedisKeyspace.bot_otp_rate_limit(user_id)
        window_seconds = get_setting('TELEGRAM_OTP_RATE_LIMIT_WINDOW')
        now = datetime.now(timezone.utc).timestamp()
        window_start = now - window_seconds

        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(key, 0, window_start)
        pipe.zcard(key)
        pipe.zadd(key, {str(now): now})
        pipe.expire(key, window_seconds)
        results = await pipe.execute()

        current_count = results[1]
        return current_count < get_setting('TELEGRAM_OTP_RATE_LIMIT_REQUESTS')


# Global instances
rate_limiter = RateLimiter()
otp_rate_limiter = OTPRateLimiter()
user_cache = UserCache()


async def authenticate_telegram_user(
    update: Update,
    api_client_instance,
    token_manager=None,
    force_refresh: bool = False
) -> Optional[str]:
    """
    Authenticate telegram user with business API and return token.

    Uses TokenManager for caching to avoid repeated auth calls.

    Args:
        update: Telegram Update object
        api_client_instance: Business API client
        token_manager: Optional TokenManager for token caching

    Returns:
        Access token string or None if authentication failed
    """
    try:
        if not update.effective_user:
            logger.error("No effective_user found in update")
            return None

        user_id = update.effective_user.id

        # Force refresh can be used in sensitive flows (e.g. registration/linking)
        # to avoid reusing stale cached tokens.
        if token_manager and force_refresh:
            await token_manager.invalidate_tokens(user_id)

        # Try to get cached token from TokenManager
        if token_manager and not force_refresh:
            cached_token = await token_manager.get_valid_token(user_id, api_client_instance)
            if cached_token:
                logger.debug(f"Using cached token for user {user_id}")
                return cached_token

        logger.info(f"Authenticating user {user_id} with backend API")

        # Prepare user data from Telegram
        user_data = {
            'username': update.effective_user.username,
            'first_name': update.effective_user.first_name,
            'last_name': update.effective_user.last_name
        }

        # Authenticate with business API
        auth_result = await api_client_instance.authenticate_user(user_id, user_data)

        if auth_result:
            # auth_result is now a dict with access_token, refresh_token, expires_in
            access_token = auth_result.get('access_token')
            refresh_token = auth_result.get('refresh_token')
            expires_in = auth_result.get('expires_in', 3600)

            if access_token:
                # Cache tokens for future requests
                if token_manager and refresh_token:
                    await token_manager.store_tokens(
                        user_id, access_token, refresh_token, expires_in
                    )

                logger.info(f"Authentication successful for user {user_id}")
                return access_token

        # Auth failed — invalidate any stale cached tokens so next attempt
        # triggers a fresh authentication instead of reusing bad tokens
        if token_manager:
            await token_manager.invalidate_tokens(user_id)
        logger.error(f"Authentication failed for user {user_id}")
        return None

    except Exception as e:
        logger.error(f"Error in authenticate_telegram_user: {e}")
        import traceback
        logger.error(f"Traceback: {traceback.format_exc()}")
        return None


async def get_auth_token(
    update: Update,
    context,
    api_client_instance,
    force_refresh: bool = False
) -> Optional[str]:
    """
    Get authentication token with TokenManager integration.

    This is a convenience wrapper around authenticate_telegram_user that
    automatically retrieves the TokenManager from context.bot_data.

    Args:
        update: Telegram Update object
        context: Telegram context with bot_data containing token_manager
        api_client_instance: Business API client
        force_refresh: Skip cached JWT and force backend re-authentication

    Returns:
        Access token string or None if authentication failed
    """
    token_manager = context.bot_data.get('token_manager') if context.bot_data else None
    return await authenticate_telegram_user(
        update,
        api_client_instance,
        token_manager,
        force_refresh=force_refresh
    )


async def user_middleware(update: Update) -> Optional[Dict[str, Any]]:
    """User middleware to ensure user exists and is authenticated"""
    try:
        if not update.effective_user:
            return None

        user_id = update.effective_user.id

        # Check cache first
        cached_user = user_cache.get(user_id)
        if cached_user:
            return cached_user

        # Get user from database
        user_repo = BotUserRepository(db_manager)
        user_data = await user_repo.get_user_by_telegram_id(user_id)

        if not user_data:
            # User doesn't exist, redirect to start
            language = update.effective_user.language_code or 'en'
            welcome_msg = i18n.get('telegram.registration_welcome', language)
            start_prompt = i18n.get('telegram.registration.start_command_prompt', language)

            try:
                if update.callback_query:
                    await update.callback_query.edit_message_text(
                        f"{welcome_msg}\n\n{start_prompt}"
                    )
                    # Lazy: `handlers` imports this module.
                    from handlers.base import ack_tap
                    await ack_tap(update.callback_query)
                else:
                    await update.message.reply_text(
                        f"{welcome_msg}\n\n{start_prompt}",
                        reply_markup=ReplyKeyboardRemove(),
                    )
            except Exception as e:
                logger.error(f"Error sending registration message: {e}")

            return None

        # Cache user data
        user_cache.set(user_id, user_data)

        return user_data

    except Exception as e:
        logger.error(f"Error in user middleware: {e}")
        return None


def format_price(price: float) -> str:
    """Format price with thousands separator"""
    return f"{price:,.0f}"


def format_money(amount, language: str) -> str:
    """A customer-facing money figure with the language's currency word ("20,000 so'm").

    ONE spelling for every new customer line; the currency word is the seeded
    `telegram.currency.uzs` row, never a typed "UZS".
    """
    return f"{format_price(float(amount or 0))} {i18n.get('telegram.currency.uzs', language)}"


def format_date(value) -> str:
    """Format an ISO date or timestamp as 'dd.mm.yyyy' in the DISPLAY timezone;
    '' when absent/unparseable.

    ONE date-shaping rule for the customer bot. The bottle ledger's row dates
    and the agent-order proposal's delivery date both come through here, so a
    change to the display format cannot land on one screen and miss the other.
    Accepts a bare date ('2026-09-10') and a timestamp with or without the
    trailing 'Z' the backend serialises UTC with.

    The timezone conversion is `format_datetime`'s below, for the same reason
    and by the same rule (naive means UTC): a bottle collected at 20:30 UTC was
    collected on the NEXT day in Asia/Tashkent, and printing the UTC day denies
    the customer the one fact the ledger exists to settle. A bare date carries
    no time, so it lands on midnight UTC = 05:00 the same local day — the
    calendar date the backend chose survives the conversion untouched.
    """
    if not value:
        return ''
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return ''
    if dt.tzinfo is None:
        # Assume naive datetimes are UTC, exactly as format_datetime does.
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZoneInfo(DISPLAY_TIMEZONE)).strftime('%d.%m.%Y')


def format_datetime(dt: datetime, language: str = 'en') -> str:
    """Format datetime for display in the configured display timezone.

    Converts UTC (or any timezone-aware) datetime to the display timezone
    before formatting for user display.
    """
    tashkent_tz = ZoneInfo(DISPLAY_TIMEZONE)
    if dt.tzinfo is None:
        # Assume naive datetimes are UTC
        dt = dt.replace(tzinfo=timezone.utc)
    dt_local = dt.astimezone(tashkent_tz)

    if language == 'uz':
        return dt_local.strftime("%d.%m.%Y, %H:%M")
    elif language == 'ru':
        return dt_local.strftime("%d.%m.%Y, %H:%M")
    else:  # English
        return dt_local.strftime("%m/%d/%Y, %I:%M %p")


def truncate_text(text: str, max_length: int = 100, suffix: str = "...") -> str:
    """Truncate text if it's too long"""
    if len(text) <= max_length:
        return text
    return text[:max_length - len(suffix)] + suffix


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Global error handler for the bot"""
    if context.error and _is_transient_polling_network_error(update, context.error):
        if _should_log_network_warning():
            logger.warning(
                "Transient polling network disconnect detected (%s). "
                "python-telegram-bot will retry automatically.",
                context.error,
            )
        else:
            logger.debug("Suppressed repeated transient polling disconnect: %s", context.error)
        return

    if context.error and _is_transient_telegram_request_error(context.error):
        if _should_log_network_warning():
            logger.warning(
                "Transient Telegram request failure while handling update (%s).",
                context.error,
            )
        else:
            logger.debug("Suppressed repeated transient Telegram request failure: %s", context.error)
        return

    logger.error("Exception while handling an update:", exc_info=context.error)

    # Try to get user information
    user_id = None
    language = 'en'

    try:
        if isinstance(update, Update) and update.effective_user:
            user_id = update.effective_user.id
            language = await i18n.get_user_language(user_id)
    except Exception as e:
        logger.warning(f"Failed to get user info in error handler: {e}")

    # Capture exception with Sentry. The customer's personal data stays out (spec 2026-11-23 §4.5, Q9): the user is
    # their id only (no username), and their typed text is its length (it can be a street, a phone or a code).
    try:
        with sentry_sdk.push_scope() as scope:
            # Add user context
            if user_id:
                scope.set_user({"id": str(user_id)})

            # Add extra context about the update
            if isinstance(update, Update):
                scope.set_extra("update_id", update.update_id)
                if update.message:
                    scope.set_extra("message_text_length", len(update.message.text or ""))
                    scope.set_extra("chat_id", update.message.chat_id)
                if update.callback_query:
                    scope.set_extra("callback_data", update.callback_query.data)

            # Tag with error type
            if context.error:
                scope.set_tag("error_type", type(context.error).__name__)

            # Capture the exception
            sentry_sdk.capture_exception(context.error)
    except Exception as sentry_error:
        logger.error(f"Failed to capture exception with Sentry: {sentry_error}")

    # Prepare error message
    error_msg = i18n.get('telegram.error_occurred', language)

    # Tell the user, where they will see it (a toast, or a message when the tap was already answered).
    # Lazy: `handlers` imports this module. `reply_error` never raises; the import is guarded so a failure there
    # cannot cost the analytics below.
    if isinstance(update, Update):
        try:
            from handlers.base import reply_error
        except Exception as import_error:
            logger.error(f"Failed to load the error reply: {import_error}")
        else:
            await reply_error(update, error_msg)

    # Log error to analytics
    try:
        if user_id:
            await log_bot_analytics(
                user_id,
                'error',
                'system_error',
                {'error_type': str(type(context.error)), 'error_message': str(context.error)},
                success=False,
                error_message=str(context.error)
            )
    except Exception as analytics_error:
        logger.error(f"Failed to log error analytics: {analytics_error}")


async def log_bot_analytics(user_id: int, command: str, action: str,
                           data: Dict = None, success: bool = True,
                           error_message: str = None):
    """Log bot analytics to database"""
    try:
        query = """
        INSERT INTO bot_analytics (telegram_id, command, action, data, success, error_message)
        VALUES ($1, $2, $3, $4, $5, $6)
        """

        await db_manager.execute(
            query,
            user_id,
            command,
            action,
            json.dumps(data or {}),
            success,
            error_message
        )
    except Exception as e:
        logger.error(f"Failed to log analytics: {e}")



# Note: Admin checks are now handled by the backend API permissions system


async def send_typing_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send typing action to show bot is working"""
    try:
        if update.effective_chat:
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id,
                action="typing"
            )
    except Exception as e:
        logger.warning(f"Failed to send typing action: {e}")


async def arm_location_request(context: ContextTypes.DEFAULT_TYPE,
                               user_id: int = None, *, touch_activity: bool = True) -> None:
    """Record that the BOT asked for a pin, so the next location update is
    routed to the address flow rather than filed as a spontaneous support
    message.

    SSOT for the "did the bot ask for a pin?" question `bot.py`'s address
    conversation entry point has to answer: `filters.LOCATION` matches every
    pin a customer shares, prompted or not, so the entry point cannot rely on
    "a conversation is active" the way a plain `ConversationHandler` normally
    would — the zero-address-checkout keyboard shows the pin prompt WITHOUT
    ever starting the conversation. Call this at every site that sends
    `ProfileKeyboards.location_request(...)`. A missed site means that flow's
    pin silently becomes a support ticket instead of an address.

    Deliberately a DIFFERENT key from `address_flow_origin`: that one means
    "route back to checkout after save" and must not be overloaded with a
    second, unrelated job.

    `awaiting_location_at` stamps when this arming happened. No
    `ConversationHandler` is running at the zero-address-checkout site (the
    keyboard is shown without ever entering the conversation), so there is no
    timeout to fall back on if the customer neither pins nor cancels —
    without a timestamp the flag would survive for the life of the process
    and a much later, unrelated pin would wrongly reopen address creation.
    `_route_address_location_entry` treats an arming older than
    the `AWAITING_LOCATION_STALE_MINUTES` setting as not armed at all.

    `touch_activity=False` for a prompt the bot sends on its own (an idle
    address form's reminder): the durable twin is written without stamping
    `last_bot_interaction`, since the customer did nothing.
    """
    context.user_data['awaiting_location'] = True
    context.user_data['awaiting_location_at'] = datetime.now(timezone.utc).isoformat()

    # DURABLE TWIN. The keyboard that answers this prompt is a
    # `request_location` REPLY keyboard — client-side state that outlives any
    # restart — while `user_data` is lost when Redis is down across a deploy
    # (flow_persistence.py keeps it otherwise). Without this, such a restart
    # between the prompt and the pin left `armed` False, and
    # `_route_address_location_entry` filed the customer's HOME COORDINATES into
    # the admin Support Inbox (silent by design) instead of creating their
    # address, leaving checkout stuck behind an address they thought they had
    # just added.
    #
    # Best-effort: this is a routing HINT, and failing to record it must never
    # take down the prompt itself. The in-memory marker above is still the fast
    # path; `is_awaiting_location_stale` bounds both.
    # tests/telegram_bot/test_armed_prompts_survive_a_restart.py
    #
    # This pin is for a NEW address, so an Edit-location prompt still armed
    # (`relocate_address`, which the pin router checks first) is disarmed: the
    # pin must never move the address that prompt named.
    # tests/telegram_bot/test_edit_location_journey.py
    if user_id is not None:
        try:
            repository = BotUserRepository(db_manager)
            await repository.disarm(user_id, 'relocate_address')
            await repository.remember_pin_prompt(
                user_id, context.user_data['awaiting_location_at'], touch_activity=touch_activity,
            )
        except Exception as arm_error:
            logger.warning("Could not record the pin prompt for %s: %s", user_id, arm_error)


def is_stamp_stale(armed_at_raw, minutes: int) -> bool:
    """True when an arming stamp is missing/invalid or older than ``minutes``.

    The ONE expression of "has this prompt expired?" for every marker the bot
    arms without a conversation behind it — the pin prompt, "Report an issue",
    the quantity screen's typing window. None of them has a cancel/timeout that
    is guaranteed to fire, so the stamp is the only thing that ends them. A
    naive stamp is read as UTC, which is what every arming site writes.
    """
    if not armed_at_raw:
        return True
    try:
        armed_at = datetime.fromisoformat(armed_at_raw)
    except (TypeError, ValueError):
        return True
    if armed_at.tzinfo is None:
        armed_at = armed_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - armed_at) > timedelta(minutes=minutes)


# Spaces and hyphens a customer writes inside a code: "482 913", "482-913".
_OTP_SEPARATORS = re.compile(r'[\s-]+')
# A run of exactly OTP_CODE_LENGTH digits with no word character or hyphen on either side, so the
# six digits inside an order, try-out or delivery number ("TG_000413_26", "TRY_000123_26",
# "DLV-000123") are never a code. A hyphenated code ("482-913") is read whole, before this run.
_STANDALONE_OTP_RUN = re.compile(rf'(?<![\w-])[0-9]{{{OTP_CODE_LENGTH}}}(?![\w-])')


def otp_code_in(text: Optional[str]) -> Optional[str]:
    """The one-time code a message carries, or None when it is not code-shaped.

    The ONE expression of "is this a code, and which?" for every step that waits
    for an SMS code: the profile prompt's router branch, ``PHONE_VERIFY_OTP``'s
    state filter (``OtpShapedFilter``), and registration's and account-link's
    code steps. A message is code-shaped when either:

    (a) without its spaces and hyphens it is exactly ``OTP_CODE_LENGTH`` digits
        ("482 913", "482-913"), or
    (b) it holds exactly ONE standalone run of ``OTP_CODE_LENGTH`` digits (a
        pasted SMS, "Kod: 482913"), which is the code. Standalone means no
        word character or hyphen beside it, so an order number is not a code.

    Zero or several such runs are not a code. A live code must never be filed to
    the Support Inbox (spec 2026-10-21 §2, "Late codes / Why"), so a code written
    loosely is still read as one. The length is the backend serializer's own
    (``shared.business_config.OTP_CODE_LENGTH``), and only ASCII digits count.
    """
    if not text:
        return None
    compact = _OTP_SEPARATORS.sub('', text)
    if len(compact) == OTP_CODE_LENGTH and compact.isascii() and compact.isdigit():
        return compact
    runs = _STANDALONE_OTP_RUN.findall(text)
    return runs[0] if len(runs) == 1 else None


class OtpShapedFilter(filters.MessageFilter):
    """Matches a message that carries a one-time code (``otp_code_in``; spec
    2026-10-21 §2, "Phone-code steps"): a code-step state answers only codes, and
    anything else the customer types ends the step instead of looping on
    "invalid code"."""

    def filter(self, message) -> bool:
        return otp_code_in(message.text) is not None


def is_awaiting_location_stale(armed_at_raw) -> bool:
    """True when a pin prompt's stamp (`awaiting_location_at`, or an Edit
    location prompt's `armed_at`) is missing/invalid or older than the
    `AWAITING_LOCATION_STALE_MINUTES` setting (a day today, owner decision
    2026-12-08). A marker with no time-based expiry would outlive the flow that
    armed it once event-based teardown is skipped (no conversation ever started,
    so no cancel/timeout ever fires), so it still expires — just on a
    customer-friendly clock. The one staleness rule for every pin prompt."""
    return is_stamp_stale(armed_at_raw, get_setting('AWAITING_LOCATION_STALE_MINUTES'))


async def validate_phone_number(phone: str) -> bool:
    """Validate phone number format (delegates to shared validator)"""
    from shared.validators import validate_phone_number as _validate
    return _validate(phone)


def normalize_phone_number(phone: str) -> Optional[str]:
    """Normalize phone number to standard format (delegates to shared validator)"""
    from shared.validators import normalize_phone_number as _normalize
    return _normalize(phone)


def chunk_list(lst: list, chunk_size: int) -> list:
    """Split list into chunks of specified size"""
    return [lst[i:i + chunk_size] for i in range(0, len(lst), chunk_size)]


# One status -> label-key map for every customer screen that names an order's
# status: the order detail line (`MessageBuilder.build_order_summary`) and the
# Track timeline (`OrderHandlers.track_order`). `awaiting_new_date` is not an
# order status. It is the backend's `display_status` while a failed delivery
# waits for a new date, and the Track timeline's synthetic current step (F15).
ORDER_STATUS_LABEL_KEYS = {
    'created': 'telegram.orders.status_created',
    'pending': 'telegram.orders.status_pending',
    'confirmed': 'telegram.orders.status_confirmed',
    'preparing': 'telegram.orders.status_preparing',
    'out_for_delivery': 'telegram.orders.status_out_for_delivery',
    'delivered': 'telegram.orders.status_delivered',
    'cancelled': 'telegram.orders.status_cancelled',
    'returned': 'telegram.orders.status_returned',
    ORDER_DISPLAY_AWAITING_NEW_DATE: 'telegram.orders.status_awaiting_new_date',
}


def order_status_label(status: str, language: str) -> str:
    """The customer-facing label for an order status; unknown statuses are title-cased."""
    label_key = ORDER_STATUS_LABEL_KEYS.get(status)
    return i18n.get(label_key, language) if label_key else status.replace('_', ' ').title()


class MessageBuilder:
    """Helper class for building formatted messages"""

    @staticmethod
    def build_order_summary(order: Dict[str, Any], language: str = 'en', *, include_payment: bool = False) -> str:
        """Build order summary message.

        Every discount that moved the total is stated. Without it the total
        sits below the sum of the item lines this screen prints beneath it,
        with nothing accounting for the difference. ``include_payment`` adds
        the Paid / To pay lines, or a Bank Transfer order's contract line,
        under the total (order details screen).
        """
        lines = [
            f"📋 {i18n.get('telegram.order.number', language, order.get('order_number', 'N/A'))}",
            f"📅 Date: {order.get('created_at', 'N/A')[:10]}",
        ]

        discount_amount = float(order.get('discount_amount') or 0)
        if discount_amount > 0:
            lines.append(i18n.get(
                'telegram.orders.estimate_discount_line', language,
                amount=format_price(discount_amount),
            ))
        loyalty_discount = float(order.get('loyalty_discount') or 0)
        if loyalty_discount > 0:
            lines.append(i18n.get(
                'telegram.orders.estimate_reward_line', language,
                amount=format_price(loyalty_discount),
            ))
        tier_discount = float(order.get('tier_discount') or 0)
        if tier_discount > 0:
            lines.append(i18n.get(
                'telegram.orders.order_tier_discount_line', language,
                amount=format_price(tier_discount),
            ))
        delivery_fee = float(order.get('delivery_fee') or 0)
        if delivery_fee > 0:
            lines.append(i18n.get(
                'telegram.orders.delivery_fee', language,
                amount=format_price(delivery_fee),
            ))

        lines.append(f"💰 {i18n.get('telegram.order.total', language, format_price(order.get('total_amount', 0)))}")
        if include_payment:
            lines.extend(MessageBuilder._build_payment_lines(order, language))

        if order.get('status'):
            from shared.constants import ORDER_STATUS_ICONS, DEFAULT_STATUS_ICON
            # The backend's customer-facing status (F15): `awaiting_new_date` while a
            # failed delivery waits for a new date, the order status otherwise.
            status = order.get('display_status') or order['status']
            icon = ORDER_STATUS_ICONS.get(status, DEFAULT_STATUS_ICON)
            label = order_status_label(status, language)
            heading = i18n.get('telegram.orders.detail_status_label', language)
            lines.append(f"📊 {heading}: {icon} {label}")

        return '\n'.join(lines)

    @staticmethod
    def _build_payment_lines(order: Dict[str, Any], language: str) -> List[str]:
        """Paid / To pay lines for a live order, or [].

        A Bank Transfer order gets one line naming the company's contract
        instead: its payment row completes when the order is placed, before any
        money arrives, so "Paid" would be false (``is_contract_rail``).

        Both figures are the server's (``amount_paid``, ``net_outstanding_amount``)
        and add up to the total; paid includes balance reserved for the order.
        """
        if order.get('status') in ('cancelled', 'returned'):
            return []
        if is_contract_rail(order.get('payment_method')):
            return [i18n.get('telegram.orders.detail_contract_line', language)]
        payment = order.get('payment_info') or {}
        if payment.get('amount_paid') is None:
            return []
        to_pay = payment.get('net_outstanding_amount')
        if to_pay is None:
            to_pay = payment.get('outstanding_amount')
        return [
            i18n.get('telegram.orders.detail_paid_line', language,
                     amount=format_price(float(payment.get('amount_paid') or 0))),
            i18n.get('telegram.orders.detail_to_pay_line', language,
                     amount=format_price(float(to_pay or 0))),
        ]
