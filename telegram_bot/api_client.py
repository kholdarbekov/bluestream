"""
API client for communicating with the business application
"""
import asyncio
import httpx
import hashlib
import hmac
import json
import logging
import uuid
from typing import Dict, Any, Optional, List, Union
from dataclasses import dataclass
import asyncio
from datetime import datetime, timedelta, timezone
import ssl
import os

from config import config
from database import db_manager
from shared.bot_token_recovery import sign_in_again
from shared.http_retry_safety import IDEMPOTENT_METHODS, may_retry_automatically
from shared.secret_scrub import hide_named
from shared.settings import get_setting

logger = logging.getLogger('api_client')


class CircuitBreaker:
    """
    Simple circuit breaker to fail fast when the backend is down.

    States:
      CLOSED   – requests flow normally
      OPEN     – requests fail immediately (backend presumed down)
      HALF_OPEN – one probe request is allowed through to test recovery
    """
    CLOSED = 'closed'
    OPEN = 'open'
    HALF_OPEN = 'half_open'

    def __init__(self, failure_threshold: Optional[int] = None, recovery_timeout: Optional[float] = None):
        # None: the Settings-page value, read at each check (BOT_API_CIRCUIT_BREAKER_FAILURES / _RECOVERY_SECONDS).
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._state = self.CLOSED
        self._failure_count = 0
        self._last_failure_time: Optional[datetime] = None

    @property
    def failure_threshold(self) -> int:
        """Consecutive failures that open the breaker."""
        if self._failure_threshold is not None:
            return self._failure_threshold
        return get_setting("BOT_API_CIRCUIT_BREAKER_FAILURES")

    @property
    def recovery_timeout(self) -> float:
        """Seconds an open breaker fails fast before it lets one probe through (OPEN -> HALF_OPEN)."""
        if self._recovery_timeout is not None:
            return self._recovery_timeout
        return get_setting("BOT_API_CIRCUIT_BREAKER_RECOVERY_SECONDS")

    @property
    def state(self) -> str:
        if self._state == self.OPEN and self._last_failure_time:
            elapsed = (datetime.now(timezone.utc) - self._last_failure_time).total_seconds()
            if elapsed >= self.recovery_timeout:
                self._state = self.HALF_OPEN
        return self._state

    def allow_request(self) -> bool:
        """Return True if a request should be attempted."""
        return self.state != self.OPEN

    def record_success(self):
        """Record a successful request – reset to CLOSED."""
        self._failure_count = 0
        self._state = self.CLOSED

    def record_failure(self):
        """Record a failed request – open circuit after threshold."""
        self._failure_count += 1
        self._last_failure_time = datetime.now(timezone.utc)
        if self._failure_count >= self.failure_threshold:
            self._state = self.OPEN
            logger.warning(
                f"Circuit breaker OPEN after {self._failure_count} consecutive failures. "
                f"Failing fast for {self.recovery_timeout}s."
            )


@dataclass
class APIResponse:
    """API response wrapper"""
    success: bool
    data: Any = None
    error: Optional[str] = None
    status_code: Optional[int] = None


def order_refusal_code(response: APIResponse) -> Optional[str]:
    """The code a refused `create_order` carries, or None.

    `POST /orders/` answers a service refusal with its sentence in `message` and its code under `data.error_code`
    (`business_app/api/orders.py::_refusal_response`): `PAYMENT_METHOD_NOT_OFFERED_FOR_ITEMS`,
    `ORDER_STOCK_UNAVAILABLE`, ... `_make_request` hands the whole error body back as `response.data`, so the code sits
    one level down — not where `BaseHandler._response_error_code` reads the `@handle_api_exception` envelope.
    """
    if response.success:
        return None
    body = getattr(response, "data", None)
    detail = body.get("data") if isinstance(body, dict) else None
    return detail.get("error_code") if isinstance(detail, dict) else None


class BusinessAPIClient:
    """Client for business application API"""

    def __init__(self):
        self.base_url = config.business_api.base_url
        self.timeout = config.business_api.timeout
        self._client = None
        # Guards start()/aclose() so concurrent handlers cannot build or close
        # the shared client twice. Created lazily-safe: asyncio.Lock binds to
        # the running loop on first await, and this object is constructed at
        # import time, before any loop exists.
        self._lifecycle_lock = asyncio.Lock()
        self._circuit_breaker = CircuitBreaker()
        # The bot's TokenManager, attached at startup (bot.py): a customer token the backend refuses
        # is replaced through it (`_sign_in_again`).
        self.token_manager = None

    async def start(self) -> None:
        """Build the persistent HTTP client. Idempotent; owned by the bot.

        Mirrors `staff_bot/api_client.py::start`. Before this existed, every
        `async with api_client` built a fresh `httpx.AsyncClient` and
        `__aexit__` closed it, which cost a connection setup per flow and —
        far worse once updates are processed concurrently — raced: this class
        is a module-level SINGLETON, so a second handler entering the context
        overwrote `self._client` and the first handler's `__aexit__` then
        closed the client the second one was still using
        (`RuntimeError: client has been closed`).

        The client now lives for the process, so the context manager is just
        a scope marker and `__aexit__` must NOT close anything.
        """
        async with self._lifecycle_lock:
            if self._client is None:
                await self._build_http_client()

    async def aclose(self) -> None:
        """Close the persistent client. Called once on bot shutdown."""
        async with self._lifecycle_lock:
            if self._client is not None:
                try:
                    await self._client.aclose()
                except Exception:
                    logger.debug("Failed to close persistent API client", exc_info=True)
                finally:
                    self._client = None

    async def __aenter__(self):
        """Async context manager entry — ensures the shared client exists."""
        await self.start()
        return self

    async def _build_http_client(self):
        """Construct the shared httpx client (SSL config included)."""
        # SSL verification configuration
        ssl_verify = config.business_api.ssl_verify
        ssl_cert_path = config.business_api.ssl_cert_path

        # Log SSL configuration for debugging
        logger.info(f"SSL verification: {'enabled' if ssl_verify else 'disabled'}")
        if ssl_cert_path:
            logger.info(f"Custom SSL certificate path: {ssl_cert_path}")

        # Configure SSL verification with enhanced security
        if ssl_verify:
            if ssl_cert_path:
                # Validate custom certificate path exists
                if not os.path.exists(ssl_cert_path):
                    logger.error(f"SSL certificate file not found: {ssl_cert_path}")
                    raise FileNotFoundError(f"SSL certificate file not found: {ssl_cert_path}")

                # Use custom certificate if provided
                verify_config = ssl_cert_path
                logger.info(f"Using custom SSL certificate: {ssl_cert_path}")
            else:
                # Use system default certificates with enhanced validation
                verify_config = True
                logger.info("Using system default SSL certificates")
        else:
            # Only disable SSL verification if explicitly configured (not recommended)
            verify_config = False
            logger.warning(
                "⚠️  SSL verification is DISABLED. This is a CRITICAL SECURITY RISK and should " +
                "only be used in development environments with self-signed certificates. " +
                "Enable SSL verification in production by setting BUSINESS_API_SSL_VERIFY=true"
            )

            # Additional warning for production-like URLs
            if any(domain in self.base_url.lower() for domain in ['https://', '.com', '.org', '.net']):
                logger.error(
                    "🚨 SECURITY ALERT: SSL verification is disabled for a production-like URL. " +
                    "This creates a serious man-in-the-middle attack vulnerability!"
                )

        # Create HTTP client with enhanced security configuration
        try:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                verify=verify_config,
                follow_redirects=True,
                # Additional security headers
                headers={
                    'User-Agent': 'BlueStream-TelegramBot/1.0',
                    'Accept': 'application/json',
                    'Content-Type': 'application/json'
                },
                # Additional security configurations
                limits=httpx.Limits(
                    max_keepalive_connections=10,
                    max_connections=20,
                    keepalive_expiry=30.0
                )
            )

            # Test SSL connection if verification is enabled
            if ssl_verify and self.base_url.startswith('https://'):
                await self._test_ssl_connection()

        except Exception as e:
            logger.error(f"Failed to initialize HTTP client with SSL configuration: {e}")
            raise

    async def _test_ssl_connection(self):
        """
        Test SSL connection to verify certificate validity
        """
        try:
            logger.info("Testing SSL connection to business API...")
            # Make a simple HEAD request to test the connection
            test_response = await self._client.head(self.base_url)
            logger.info(f"SSL connection test successful. Status: {test_response.status_code}")
        except httpx.ConnectError as e:
            error_str = str(e).lower()
            if 'ssl' in error_str or 'certificate' in error_str:
                logger.error(f"SSL certificate validation failed: {e}")
                logger.error(
                    "This could indicate an invalid certificate, expired certificate, " +
                    "or man-in-the-middle attack. Check your SSL configuration."
                )
                raise
            else:
                logger.warning(f"Could not connect to business API for SSL test: {e}")
                # Don't raise for connection errors during testing, as service might not be ready
        except Exception as e:
            logger.warning(f"SSL connection test failed with unexpected error: {e}")
            # Don't raise for other errors during testing

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit — deliberately does NOT close.

        The client is owned by the bot lifecycle (`start()` / `aclose()`), not
        by any one handler. Closing here was safe only while PTB processed
        updates strictly one at a time; with concurrent processing it closed
        the shared client out from under other in-flight handlers, because
        `api_client` is a module-level singleton. See `start()`.
        """
        return None

    def _get_url(self, endpoint: str) -> str:
        """Build full URL for endpoint"""
        return f"{self.base_url.rstrip('/')}{endpoint}"

    async def _make_request(self, method: str, endpoint: str,
                          headers: Optional[Dict] = None,
                          data: Optional[Dict] = None,
                          params: Optional[Dict] = None,
                          user_token: Optional[str] = None,
                          language: Optional[str] = None,
                          token_manager=None,
                          telegram_id: Optional[int] = None,
                          sign: bool = False,
                          _signed_in_again: bool = False) -> APIResponse:
        """Make HTTP request with retry logic and circuit breaker"""
        # Circuit breaker: fail fast if backend is presumed down
        if not self._circuit_breaker.allow_request():
            logger.warning(f"Circuit breaker OPEN – failing fast for {method.upper()} {endpoint}")
            return APIResponse(
                success=False,
                error="Service temporarily unavailable (circuit breaker open)"
            )

        url = self._get_url(endpoint)

        logger.debug(f"HTTP {method.upper()} {url}")

        # Set up headers
        request_headers = headers or {}
        # Distributed tracing: generate request ID for correlation across services
        request_id = f"bot-{uuid.uuid4().hex[:12]}"
        request_headers['X-Request-ID'] = request_id

        if user_token:
            request_headers['Authorization'] = f'Bearer {user_token}'

        if language:
            request_headers['Accept-Language'] = language

        logger.debug(f"Request headers: {dict((k, '***' if k == 'Authorization' else v) for k, v in request_headers.items())}")
        if data:
            logger.debug(f"Request data: {hide_named(data)}")
        if params:
            logger.debug(f"Request params: {hide_named(params)}")

        # Signed requests (currently: login) must send exactly the bytes we
        # sign — httpx `json=` serializes internally, so we can't guarantee
        # byte-equality with it. Pre-serialize the body ourselves and send it
        # via `content=` so the signed bytes == the bytes on the wire ==
        # backend's `request.get_data()`.
        signed_body = None
        if sign and data is not None:
            secret = getattr(getattr(config, "security", None), "webhook_secret", None)
            if secret:
                signed_body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                request_headers["Content-Type"] = "application/json"
                request_headers["X-Bot-Webhook-Signature"] = hmac.new(
                    secret.encode("utf-8"), signed_body, hashlib.sha256
                ).hexdigest()
            else:
                logger.error("sign=True but config.security.webhook_secret is unset; login will 401")

        # Settings-page values, read once per call (live, no restart): the tries after the first, and the base pause.
        max_retries = get_setting("BUSINESS_API_MAX_RETRIES")
        retry_delay_seconds = get_setting("BUSINESS_API_RETRY_DELAY_SECONDS")
        for attempt in range(max_retries + 1):
            try:
                logger.debug(f"HTTP request attempt {attempt + 1}/{max_retries + 1}")
                request_kwargs = {
                    'headers': request_headers,
                    'params': params,
                    # Keep bot requests stateless and prevent any cookie-based auth bleed.
                    'cookies': {}
                }

                if method.upper() == 'GET':
                    response = await self._client.get(url, **request_kwargs)
                elif method.upper() == 'POST':
                    if signed_body is not None:
                        response = await self._client.post(url, content=signed_body, **request_kwargs)
                    else:
                        response = await self._client.post(url, json=data, **request_kwargs)
                elif method.upper() == 'PUT':
                    response = await self._client.put(url, json=data, **request_kwargs)
                elif method.upper() == 'PATCH':
                    response = await self._client.patch(url, json=data, **request_kwargs)
                elif method.upper() == 'DELETE':
                    response = await self._client.delete(url, **request_kwargs)
                else:
                    raise ValueError(f"Unsupported HTTP method: {method}")

                logger.info(f"HTTP {method.upper()} {endpoint} -> {response.status_code}")
                logger.debug(f"Response headers: {dict(response.headers)}")

                # Any HTTP response means backend is reachable – record success
                self._circuit_breaker.record_success()

                # Handle response
                if response.status_code < 400:
                    try:
                        response_data = response.json()
                        logger.debug(f"Response data: {hide_named(response_data)}")
                    except Exception as json_error:
                        response_data = response.text
                        logger.debug(f"Response text: {len(response_data)} characters")
                        logger.warning(f"Failed to parse JSON: {json_error}")
                    return APIResponse(
                        success=True,
                        data=response_data,
                        status_code=response.status_code
                    )
                else:
                    error_msg = f"HTTP {response.status_code}"
                    error_data = None
                    try:
                        error_data = response.json()
                        error_msg = error_data.get('message', error_msg)
                        logger.debug(f"Error response data: {hide_named(error_data)}")
                    except Exception as json_error:
                        error_text = response.text
                        logger.debug(f"Error response text: {len(error_text)} characters")

                    logger.warning(f"HTTP {method.upper()} {endpoint} failed: {response.status_code} - {error_msg}")

                    # Invalidate cached tokens on 401 (stale/revoked token)
                    if response.status_code == 401 and token_manager and telegram_id:
                        logger.info(f"Auth failure (401) for user {telegram_id}, invalidating cached tokens")
                        try:
                            await token_manager.invalidate_tokens(telegram_id)
                        except Exception as inv_err:
                            logger.warning(f"Failed to invalidate tokens: {inv_err}")

                    # A customer's token refused: the account's logins were ended (a password
                    # reset, a merge, a role change; spec 2026-10-19 R9). The bot signs
                    # that customer in again and repeats the call once, so they never notice.
                    if response.status_code == 401 and user_token and not _signed_in_again:
                        fresh_token = await self._sign_in_again(user_token)
                        if fresh_token:
                            return await self._make_request(
                                method, endpoint, headers=headers, data=data, params=params,
                                user_token=fresh_token, language=language, sign=sign,
                                _signed_in_again=True,
                            )

                    # Surface the full error body so callers can read structured
                    # fields (e.g. `cancelled_order_id` on Asl belgisi 503).
                    return APIResponse(
                        success=False,
                        error=error_msg,
                        status_code=response.status_code,
                        data=error_data,
                    )

            except httpx.ConnectError as e:
                error_str = str(e).lower()
                # Check if this is an SSL-related error
                if 'ssl' in error_str or 'certificate' in error_str:
                    logger.error(f"SSL certificate error (attempt {attempt + 1}): {e}")
                    logger.error(
                        "SSL certificate validation failed. This could indicate:\n" +
                        "1. Invalid or expired SSL certificate\n" +
                        "2. Self-signed certificate (set BUSINESS_API_SSL_VERIFY=false for development)\n" +
                        "3. Certificate hostname mismatch\n" +
                        "4. Potential man-in-the-middle attack\n" +
                        "Please verify the server's SSL certificate."
                    )
                    # Don't retry SSL errors as they're unlikely to resolve
                    self._circuit_breaker.record_failure()
                    return APIResponse(
                        success=False,
                        error=f"SSL certificate validation failed: {str(e)}"
                    )
                else:
                    logger.error(f"Connection error (attempt {attempt + 1}): {e}")
                    if attempt < max_retries:
                        retry_delay = retry_delay_seconds * (attempt + 1)
                        logger.info(f"Retrying connection in {retry_delay} seconds...")
                        await asyncio.sleep(retry_delay)
                    else:
                        self._circuit_breaker.record_failure()
                        logger.error("=== CONNECTION FAILED - MAX RETRIES REACHED ===")
                        return APIResponse(
                            success=False,
                            error=f"Connection failed after {max_retries} retries: {str(e)}"
                        )

            except httpx.TimeoutException as e:
                logger.error(f"Request timeout (attempt {attempt + 1}): {e}")
                if not may_retry_automatically(e, method, IDEMPOTENT_METHODS):
                    # A read/write-phase timeout on a write: the request may already be applied,
                    # so the retrier never sends it again (RFC 9110 section 9.2.2).
                    self._circuit_breaker.record_failure()
                    logger.warning(f"Not retrying {method.upper()} {endpoint} after an ambiguous timeout")
                    return APIResponse(success=False, error="Request timed out; it may already have been applied")
                if attempt < max_retries:
                    retry_delay = retry_delay_seconds * (attempt + 1)
                    logger.info(f"Retrying after timeout in {retry_delay} seconds...")
                    await asyncio.sleep(retry_delay)
                else:
                    self._circuit_breaker.record_failure()
                    logger.error("=== REQUEST TIMEOUT - MAX RETRIES REACHED ===")
                    return APIResponse(
                        success=False,
                        error=f"Request timed out after {max_retries} retries"
                    )

            except Exception as e:
                logger.error(f"API request exception (attempt {attempt + 1}): {e}")
                logger.error(f"Exception type: {type(e)}")
                import traceback
                logger.error(f"Traceback: {traceback.format_exc()}")

                if not may_retry_automatically(e, method, IDEMPOTENT_METHODS):
                    # Any other failure on a write that may have reached the server: same rule as the timeout above.
                    self._circuit_breaker.record_failure()
                    return APIResponse(success=False, error=str(e))

                if attempt < max_retries:
                    retry_delay = retry_delay_seconds * (attempt + 1)
                    logger.info(f"Retrying in {retry_delay} seconds...")
                    await asyncio.sleep(retry_delay)
                else:
                    self._circuit_breaker.record_failure()
                    logger.error("=== HTTP REQUEST FAILED - MAX RETRIES REACHED ===")
                    return APIResponse(
                        success=False,
                        error=str(e)
                    )

    async def _sign_in_again(self, refused_token: str) -> Optional[str]:
        """Replace a refused customer token: drop its cached pair, sign its owner in again through the
        signed telegram-login, cache the new pair and return its access token. None when the token is
        not one the TokenManager handed out, or the sign-in fails (`shared.bot_token_recovery`)."""
        return await sign_in_again(self.token_manager, refused_token, self.authenticate_user)

    # Authentication methods
    async def authenticate_user(self, telegram_id: int, user_data: dict = None) -> Optional[str]:
        """Get JWT token for telegram user with enhanced audit logging"""
        try:
            logger.info(f"=== API CLIENT AUTH DEBUG START for user {telegram_id} ===")

            # Prepare authentication data
            auth_data = {'telegram_id': telegram_id}
            logger.info(f"Base auth_data: {hide_named(auth_data)}")

            # Add user information if provided
            if user_data:
                if 'username' in user_data:
                    auth_data['username'] = user_data['username']
                if 'first_name' in user_data:
                    auth_data['first_name'] = user_data['first_name']
                if 'last_name' in user_data:
                    auth_data['last_name'] = user_data['last_name']
                logger.info(f"Final auth_data with user info: {hide_named(auth_data)}")
            else:
                logger.warning("No user_data provided to authenticate_user")

            logger.info("Making POST request to /api/v1/auth/telegram-login")
            response = await self._make_request(
                'POST',
                '/api/v1/auth/telegram-login',
                data=auth_data,
                sign=True
            )

            logger.debug(f"Auth response - Success: {response.success}, Status: {response.status_code}")
            if response.success:
                # The response has nested data structure: response.data['data']['access_token']
                data = response.data.get('data', {})
                token = data.get('access_token')
                refresh_token = data.get('refresh_token')
                expires_in = data.get('expires_in', 3600)
                if token:
                    logger.info(f"Authentication successful for telegram_id {telegram_id}")
                    # Return both tokens for caching
                    return {
                        'access_token': token,
                        'refresh_token': refresh_token,
                        'expires_in': expires_in
                    }
                else:
                    logger.error("No access_token in successful response")
                    logger.error(f"Response data: {hide_named(response.data)}")
                    # Log authentication failure to audit system
                    await self._log_authentication_failure(
                        telegram_id=str(telegram_id),
                        failure_reason='missing_access_token',
                        response_data=response.data
                    )
                    return None
            else:
                logger.error(f"Failed to authenticate telegram user {telegram_id}")
                logger.error(f"Error: {response.error}")
                logger.error(f"Status code: {response.status_code}")

                # Log authentication failure to audit system
                await self._log_authentication_failure(
                    telegram_id=str(telegram_id),
                    failure_reason=f"api_error_{response.status_code}",
                    error_message=response.error,
                    status_code=response.status_code

                )
                return None

        except Exception as e:
            logger.error(f"Authentication error for user {telegram_id}: {e}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")

            # Log authentication failure to audit system
            await self._log_authentication_failure(
                telegram_id=str(telegram_id),
                failure_reason='system_exception',
                error_message=str(e)
            )
            return None
        finally:
            logger.info(f"=== API CLIENT AUTH DEBUG END for user {telegram_id} ===")

    async def refresh_token(
        self,
        refresh_token: str,
        telegram_id: Optional[int] = None,
        token_manager=None,
    ) -> Optional[Dict[str, Any]]:
        """
        Refresh access token using refresh token.

        Args:
            refresh_token: Valid refresh token
            telegram_id: Telegram user ID.
            token_manager: TokenManager instance. When both this and telegram_id
                are provided, a 401 from /auth/refresh triggers cached-token
                invalidation in `_make_request`, so a stale refresh token
                (e.g. for a merged/deleted user) is cleared instead of being
                retried on every call.

        Returns:
            Dict with new access_token and expires_in, or None if failed
        """
        try:
            logger.info("Attempting to refresh access token")
            response = await self._make_request(
                'POST',
                '/api/v1/auth/refresh',
                data={'refresh_token': refresh_token},
                telegram_id=telegram_id,
                token_manager=token_manager,
            )

            if response.success:
                data = response.data.get('data', {})
                token = data.get('access_token')
                if token:
                    logger.info("Access token refreshed successfully")
                    return {
                        'access_token': token,
                        'expires_in': data.get('expires_in', 3600)
                    }

            logger.warning(f"Token refresh failed: {response.error}")
            return None

        except Exception as e:
            logger.error(f"Token refresh error: {e}")
            return None

    async def _log_authentication_failure(self, telegram_id: str, failure_reason: str,
                                        error_message: str = None, status_code: int = None,
                                        response_data: dict = None):
        """Log authentication failure to database audit system"""
        try:
            # Check if database connection is available
            if not db_manager.is_connected:
                logger.warning("Database not connected, skipping audit log")
                return

            # Prepare additional data
            additional_data = {
                'timestamp': datetime.now(timezone.utc).isoformat(),
                'api_client': 'telegram_bot',
                'auth_method': 'telegram_login'
            }

            if error_message:
                additional_data['error_message'] = error_message
            if status_code:
                additional_data['status_code'] = status_code
            if response_data:
                additional_data['response_data'] = response_data

            # Determine if this is suspicious
            is_suspicious = False
            if failure_reason in ['system_exception', 'api_error_500', 'missing_access_token']:
                is_suspicious = True
            elif status_code and status_code >= 500:
                is_suspicious = True

            # Log to audit system using SQL function
            query = """
            SELECT log_failed_authentication(
                NULL,  -- attempted_email
                NULL,  -- attempted_phone
                $1,    -- attempted_telegram_id
                NULL,  -- ip_address (not available in bot context)
                $2,    -- user_agent
                $3,    -- failure_reason
                $4     -- is_suspicious
            )
            """

            await db_manager.execute(
                query,
                telegram_id,
                'BlueStream-TelegramBot/1.0',
                failure_reason,
                is_suspicious
            )

            logger.info(f"Authentication failure logged to audit system for telegram_id: {telegram_id}")

        except Exception as audit_error:
            logger.error(f"Failed to log authentication failure to audit system: {audit_error}")
            # Don't raise - audit logging should not break the main flow

    async def register_telegram_user(self, telegram_id: int, user_data: Dict) -> APIResponse:
        """Register new telegram user"""
        data = {
            'telegram_id': telegram_id,
            **user_data
        }
        return await self._make_request('POST', '/api/v1/auth/telegram-register', data=data, sign=True)

    # Product methods
    async def get_products(self, user_token: str, category: Optional[str] = None,
                          search: Optional[str] = None, page: int = 1,
                          per_page: int = 20,
                          language: Optional[str] = None) -> APIResponse:
        """Get products list"""
        params = {'page': page, 'per_page': per_page}
        if category:
            params['category_id'] = category
        if search:
            params['search'] = search

        return await self._make_request('GET', '/api/v1/products',
                                       user_token=user_token, params=params,
                                       language=language)

    async def get_product(self, user_token: str, product_id: int, language: Optional[str] = None) -> APIResponse:
        """Get single product details"""
        return await self._make_request('GET', f'/api/v1/products/{product_id}',
                                       user_token=user_token,
                                       language=language)

    async def get_product_categories(self, user_token: str, language: Optional[str] = None) -> APIResponse:
        """Get product categories"""
        return await self._make_request('GET', '/api/v1/products/categories',
                                       user_token=user_token,
                                       language=language)

    async def get_category(self, user_token: str, category_id: int, language: Optional[str] = None) -> APIResponse:
        """Get specific category details"""
        return await self._make_request('GET', f'/api/v1/products/categories/{category_id}',
                                       user_token=user_token,
                                       language=language)

    # Cart methods
    async def get_cart(self, user_token: str) -> APIResponse:
        """Get user's cart"""
        return await self._make_request('GET', '/api/v1/cart',
                                       user_token=user_token)

    async def add_to_cart(self, user_token: str, product_id: int, quantity: int) -> APIResponse:
        """Add item to cart"""
        data = {
            'product_id': product_id,
            'quantity': quantity
        }
        return await self._make_request('POST', '/api/v1/cart/items',
                                       user_token=user_token, data=data)

    async def update_cart_item(self, user_token: str, product_id: int, quantity: int) -> APIResponse:
        """Update cart item quantity"""
        data = {
            'quantity': quantity
        }
        return await self._make_request('PUT', f'/api/v1/cart/items/{product_id}',
                                       user_token=user_token, data=data)
    async def remove_cart_item(self, user_token: str, product_id: int) -> APIResponse:
        """Remove item from cart"""
        return await self._make_request('DELETE', f'/api/v1/cart/items/{product_id}',
                                       user_token=user_token)

    async def clear_cart(self, user_token: str) -> APIResponse:
        """Clear user's cart"""
        return await self._make_request('POST', '/api/v1/cart/clear',
                                       user_token=user_token)

    # Order methods
    async def create_order(self, user_token: str, order_data: Dict) -> APIResponse:
        """Create new order. A refusal's code is `order_refusal_code(response)` (this module)."""
        return await self._make_request('POST', '/api/v1/orders',
                                       user_token=user_token, data=order_data)

    async def get_user_orders(self, user_token: str, *, page: int, per_page: int,
                              status: Optional[str] = None) -> APIResponse:
        """One page of the user's orders, newest first, with the backend's `pagination` block."""
        params = {'page': page, 'per_page': per_page}
        if status:
            params['status'] = status

        return await self._make_request('GET', '/api/v1/orders/',
                                       user_token=user_token, params=params)

    async def get_order(self, user_token: str, order_id: int) -> APIResponse:
        """Get specific order details"""
        return await self._make_request('GET', f'/api/v1/orders/{order_id}',
                                       user_token=user_token)

    async def cancel_order(self, user_token: str, order_id: int, *, expected_via: str,
                           reason_code: Optional[str] = None) -> APIResponse:
        """The customer's removal of an order: skip, cancel or decline (spec 2026-10-27 §5.2).

        `expected_via` is the removal the screen showed; the backend answers 409 STATE_CHANGED when
        it no longer matches. `reason_code` (a skip's reason) is sent only when there is one, so a
        skip without a reason posts exactly `{"expected_via": "skip"}`. The bot never sends
        `reason_text`.
        """
        data = {'expected_via': expected_via}
        if reason_code:
            data['reason_code'] = reason_code
        return await self._make_request('POST', f'/api/v1/orders/{order_id}/cancel',
                                       user_token=user_token, data=data)

    async def retry_order_payment(self, user_token: str, order_id: int, *, expected_amount: str) -> APIResponse:
        """Pay an existing order: the one route that opens a Click payment on it (spec 2026-10-27 §4.2).

        `expected_amount` is the amount the screen's published Pay carried; the backend answers 409
        STATE_CHANGED when it moved, and 409 PAY_REFUSED with the refusal's sentence when the order
        may not be paid. `channel` makes Click return to this chat.
        """
        return await self._make_request('POST', f'/api/v1/orders/{order_id}/retry-payment',
                                       user_token=user_token,
                                       data={'channel': 'bot', 'expected_amount': expected_amount})

    async def respond_agent_order(self, user_token: str, order_id: int,
                                  action: str, reason: str = None) -> APIResponse:
        """Answer a sales-agent order proposal: 'confirm' or 'decline'.

        The backend owns the rules (which request is still pending, what a
        decline does to the order); this only carries the store's answer.
        `reason` is omitted entirely when empty so the body the backend
        validates is exactly `{"action": ...}`.
        """
        data = {'action': action}
        if reason:
            data['reason'] = reason
        return await self._make_request('POST', f'/api/v1/orders/{order_id}/agent-confirmation',
                                       user_token=user_token, data=data)

    async def snooze_reorder_reminder(self, user_token: str, episode_id: int) -> APIResponse:
        """Remind me later on a reorder reminder. No body; the backend answers
        {"success": true, "data": {"snooze_days": n}} or a top-level
        REORDER_REMINDER_NOT_ACTIVE once the reminder has moved on."""
        return await self._make_request('POST', f'/api/v1/reorder-reminders/{episode_id}/later',
                                       user_token=user_token)

    async def stop_reorder_reminders(
        self, user_token: str, episode_id: Optional[int] = None, *,
        nudge_id: Optional[int] = None, ladder: Optional[str] = None,
    ) -> APIResponse:
        """Stop these reminders. The episode, nudge or ladder only links the event; the route records
        `telegram_button` itself. Only the link that was given is sent."""
        body = {k: v for k, v in (('episode_id', episode_id), ('nudge_id', nudge_id), ('ladder', ladder))
                if v is not None}
        return await self._make_request('POST', '/api/v1/reorder-reminders/stop',
                                       user_token=user_token, data=body)

    async def get_onboarding_next_step(self, user_token: str) -> APIResponse:
        """The customer's next unfinished sign-up / address / checkout step (C-9)."""
        return await self._make_request('GET', '/api/v1/onboarding/next-step', user_token=user_token)

    async def record_nudge_tap(
        self, user_token: str, action: str, *,
        nudge_id: Optional[int] = None, ladder: Optional[str] = None, reason: Optional[str] = None,
    ) -> APIResponse:
        """Record a tap on a reminder (continued, help, reason...). Only the fields given are sent."""
        body = {'action': action}
        for name, value in (('nudge_id', nudge_id), ('ladder', ladder), ('reason', reason)):
            if value is not None:
                body[name] = value
        return await self._make_request('POST', '/api/v1/onboarding/nudge-taps',
                                       user_token=user_token, data=body)

    async def reminder_ladder(
        self, telegram_id: int, ladder: str, action: str, *,
        last_answer_at: Optional[datetime] = None, reason: Optional[str] = None,
    ) -> APIResponse:
        """Ask the backend whether a sign-up / address-form reminder may go out (`may_send`) or report
        one `sent`. Signed like telegram-login: no customer JWT exists for a customer who has not
        finished sign-up. Never raises (as `_make_request`)."""
        return await self._make_request(
            'POST',
            '/api/v1/bot/reminder-ladder',
            data={
                'telegram_id': str(telegram_id),
                'action': action,
                'ladder': ladder,
                'last_answer_at': last_answer_at.isoformat() if last_answer_at else None,
                'reason': reason,
            },
            sign=True,
        )

    async def track_order(self, user_token: str, order_id: int) -> APIResponse:
        """Get order tracking information with status timeline"""
        return await self._make_request('GET', f'/api/v1/orders/{order_id}/track',
                                       user_token=user_token)

    async def get_quick_reorder_suggestions(self, user_token: str,
                                            limit: int = 3,
                                            period_days: Optional[int] = None) -> APIResponse:
        """Get habitual product+quantity suggestions for Quick Order. With no `period_days` the backend reads the
        Settings page's REORDER_SUGGESTION_HISTORY_DAYS."""
        params: Dict[str, Any] = {'limit': limit}
        if period_days is not None:
            params['period_days'] = period_days
        return await self._make_request(
            'GET', '/api/v1/orders/quick-reorder',
            user_token=user_token,
            params=params,
        )

    async def get_reorder_info(self, user_token: str) -> APIResponse:
        """The backend's reorder candidate and the customer's open order."""
        return await self._make_request(
            'GET', '/api/v1/orders/reorder-info',
            user_token=user_token,
        )

    async def fill_cart_from_order(self, user_token: str, order_id: int) -> APIResponse:
        """Replace the cart with the reorderable lines of one of the customer's orders."""
        return await self._make_request(
            'POST', f'/api/v1/cart/fill-from-order/{order_id}',
            user_token=user_token,
        )

    async def retry_order_with_cash(self, user_token: str, order_id: int) -> APIResponse:
        """Switch a tax-committee-cancelled order to cash payment.

        Used by the Asl belgisi rescue flow. The backend applies the cash-debt
        limit here as at checkout; see business_app/services/order_service.py
        retry_cancelled_order_with_cash for the security boundary.
        """
        return await self._make_request(
            'POST', f'/api/v1/orders/{order_id}/retry-with-cash',
            user_token=user_token,
        )

    # Payment methods
    async def get_payment_methods(
        self,
        user_token: str,
        context: str = "order",
        delivery_address_id: Optional[int] = None,
        items: Optional[List[Dict[str, int]]] = None,
    ) -> APIResponse:
        """Get the user's eligible payment methods for the given context.

        ``delivery_address_id`` is what lets the backend evaluate the PLACE arm
        of the COD cap: at a grouped workplace an unpaid coworker order is every
        coworker's debt, so Cash must disappear from the menu exactly when order
        creation would refuse it. Omitting it degrades to the person arm — which
        is what the bot did until Plan E, leaving the customer to be rejected
        after choosing Cash.

        ``items`` is the basket the order will post (``[{product_id, quantity}]``),
        sent as ``items=<id>:<qty>,…``: the backend offers only the ways that
        basket may be paid (spec 2026-11-18 §6.4). Empty or None asks for the
        menu without a basket.
        """
        params = {'context': context}
        if delivery_address_id is not None:
            params['delivery_address_id'] = delivery_address_id
        if items:
            params['items'] = ','.join(f"{item['product_id']}:{item['quantity']}" for item in items)
        return await self._make_request('GET', '/api/v1/payments/methods',
                                        params=params,
                                        user_token=user_token)

    async def estimate_cart(self, user_token: str, estimate_data: Dict) -> APIResponse:
        """The server's price quote for a basket on a given payment rail.

        The bot renders this VERBATIM — it is the only place checkout money
        comes from. `/api/v1/orders/cart/estimate` and `/api/v1/cart/estimate`
        reach the same `CartService.calculate_cart_estimate`; this is the one
        the design names as the single quote surface.
        """
        return await self._make_request('POST', '/api/v1/orders/cart/estimate',
                                        user_token=user_token, data=estimate_data)

    async def dismiss_add_on(self, user_token: str, product_id: int) -> APIResponse:
        """✕ on the confirmation's add-on row: the backend hides that offer from this customer for a while
        (spec 2026-11-18 §6.10). The bot reads nothing from the answer but whether it succeeded."""
        return await self._make_request("POST", f"/api/v1/cart/add-on/{product_id}/dismiss", user_token=user_token)

    async def get_payment_status(self, user_token: str, payment_id: str) -> APIResponse:
        """Get payment status"""
        return await self._make_request('GET', f'/api/v1/payments/{payment_id}',
                                       user_token=user_token)

    # Delivery methods
    async def get_delivery_slots(self, user_token: str, address_id: int) -> APIResponse:
        """Get available delivery time slots"""
        return await self._make_request('GET', f'/api/v1/delivery/slots/{address_id}',
                                       user_token=user_token)

    async def track_delivery(self, user_token: str, order_id: int) -> APIResponse:
        """Track order delivery"""
        return await self._make_request('GET', f'/api/v1/delivery/track/{order_id}',
                                       user_token=user_token)

    # User profile methods
    async def get_user_profile(self, user_token: str) -> APIResponse:
        """Get user profile"""
        return await self._make_request('GET', '/api/v1/auth/profile',
                                       user_token=user_token)

    async def update_user_profile(self, user_token: str, profile_data: Dict) -> APIResponse:
        """Update user profile"""
        return await self._make_request('PUT', '/api/v1/auth/profile',
                                       user_token=user_token, data=profile_data)

    async def get_notification_preferences(self, user_token: str) -> APIResponse:
        """Get user notification preferences."""
        return await self._make_request(
            'GET',
            '/api/v1/notifications/preferences',
            user_token=user_token,
        )

    async def update_notification_preferences(self, user_token: str, payload: Dict) -> APIResponse:
        """Update user notification preferences."""
        return await self._make_request(
            'PUT',
            '/api/v1/notifications/preferences',
            user_token=user_token,
            data=payload,
        )

    async def send_phone_verification(self, user_token: str, phone: str) -> APIResponse:
        """Send phone verification SMS with OTP"""
        return await self._make_request('POST', '/api/v1/auth/send-otp',
                                       user_token=user_token, data={'phone': phone})

    async def verify_phone_otp(self, user_token: str, otp: str) -> APIResponse:
        """Verify phone number with OTP code"""
        return await self._make_request('POST', '/api/v1/auth/verify-phone',
                                       user_token=user_token, data={'otp': otp})

    async def record_support_message(self, user_token: str, content: str = None, **payload) -> APIResponse:
        """Persist an inbound customer message (text, media, location) as a support message."""
        body = {k: v for k, v in payload.items() if v is not None}
        if content is not None:
            body['content'] = content
        return await self._make_request(
            'POST', '/api/v1/support/messages',
            user_token=user_token, data=body
        )

    async def get_user_addresses(self, user_token: str) -> APIResponse:
        """Get user addresses"""
        return await self._make_request('GET', '/api/v1/auth/addresses',
                                       user_token=user_token)

    async def add_user_address(self, user_token: str, address_data: Dict) -> APIResponse:
        """Add new address"""
        return await self._make_request('POST', '/api/v1/auth/addresses',
                                       user_token=user_token, data=address_data)

    async def update_user_address(self, user_token: str, address_id: int, address_data: Dict) -> APIResponse:
        """Update existing address"""
        return await self._make_request('PUT', f'/api/v1/auth/addresses/{address_id}',
                                       user_token=user_token, data=address_data)

    async def move_user_address(self, user_token: str, address_id: int, address_data: Dict) -> APIResponse:
        """Move an existing address's pin (body carries point_source and confirm_duplicate)"""
        return await self._make_request('POST', f'/api/v1/auth/addresses/{address_id}/move',
                                       user_token=user_token, data=address_data)

    async def delete_user_address(self, user_token: str, address_id: int) -> APIResponse:
        """Delete address"""
        return await self._make_request('DELETE', f'/api/v1/auth/addresses/{address_id}',
                                       user_token=user_token)

    async def set_default_address(self, user_token: str, address_id: int) -> APIResponse:
        """Set address as default"""
        return await self._make_request('PATCH', f'/api/v1/auth/addresses/{address_id}/set-default',
                                       user_token=user_token)

    async def geocode_address(self, user_token: str, address: str,
                             hint_lat: float = None, hint_lon: float = None) -> APIResponse:
        """Geocode an address string to coordinates

        Args:
            user_token: User authentication token
            address: Address string to geocode
            hint_lat: Optional latitude hint for better results
            hint_lon: Optional longitude hint for better results

        Returns:
            APIResponse with latitude, longitude, and formatted_address
        """
        data = {'address': address}
        if hint_lat is not None:
            data['hint_lat'] = hint_lat
        if hint_lon is not None:
            data['hint_lon'] = hint_lon
        return await self._make_request('POST', '/api/v1/addresses/geocode',
                                       user_token=user_token, data=data)

    async def reverse_geocode(self, user_token: str, latitude: float, longitude: float) -> APIResponse:
        """Reverse geocode coordinates to address

        Args:
            user_token: User authentication token
            latitude: GPS latitude coordinate
            longitude: GPS longitude coordinate

        Returns:
            APIResponse with formatted_address, district, city, country
        """
        data = {'latitude': latitude, 'longitude': longitude}
        return await self._make_request('POST', '/api/v1/addresses/reverse-geocode',
                                       user_token=user_token, data=data)

    async def get_districts(self, user_token: str, language: str = 'en') -> APIResponse:
        """Get list of supported districts

        Args:
            user_token: User authentication token
            language: Language code (en, uz, ru)

        Returns:
            APIResponse with districts list and region info
        """
        return await self._make_request('GET', f'/api/v1/addresses/districts?lang={language}',
                                       user_token=user_token)

    # Subscription methods
    async def get_user_subscriptions(self, user_token: str) -> APIResponse:
        """The customer's subscriptions, 50 to a page: the same question the website asks (spec 2026-10-27 §16)."""
        return await self._make_request('GET', '/api/v1/subscriptions',
                                       user_token=user_token, params={"per_page": 50})

    async def create_subscription(self, user_token: str, subscription_data: Dict) -> APIResponse:
        """Create new subscription"""
        return await self._make_request('POST', '/api/v1/subscriptions',
                                       user_token=user_token, data=subscription_data)

    async def update_subscription(self, user_token: str, subscription_id: int,
                                update_data: Dict, *, expected_state: Optional[str] = None) -> APIResponse:
        """Update subscription. A schedule save sends the `expected_state` its preview carried: the backend answers
        409 STATE_CHANGED when what the screen showed no longer holds."""
        data = dict(update_data)
        if expected_state is not None:
            data['expected_state'] = expected_state
        return await self._make_request('PUT', f'/api/v1/subscriptions/{subscription_id}',
                                       user_token=user_token, data=data)

    async def pause_subscription(self, user_token: str, subscription_id: int, *, expected_state: str) -> APIResponse:
        """Pause a subscription. `expected_state` is the card's `allowed_actions.expected_state`; the backend
        answers 409 STATE_CHANGED when what the screen showed no longer holds."""
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/pause',
                                       user_token=user_token, data={'expected_state': expected_state})

    async def resume_subscription(self, user_token: str, subscription_id: int) -> APIResponse:
        """Resume subscription"""
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/resume',
                                       user_token=user_token)

    async def get_subscription(self, user_token: str, subscription_id: int) -> APIResponse:
        """Get specific subscription details"""
        return await self._make_request('GET', f'/api/v1/subscriptions/{subscription_id}',
                                       user_token=user_token)

    async def cancel_subscription(self, user_token: str, subscription_id: int, *, expected_state: str) -> APIResponse:
        """Cancel a subscription. `expected_state` is the card's `allowed_actions.expected_state`; the backend
        answers 409 STATE_CHANGED when what the screen showed no longer holds."""
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/cancel',
                                       user_token=user_token, data={'expected_state': expected_state})

    async def preview_subscription_change(self, user_token: str, subscription_id: int, changes: Dict) -> APIResponse:
        """What a change to THIS subscription would do (`POST /subscriptions/<id>/preview`): the schedule, or the
        whole item list. Nothing is saved; the answer carries the `expected_state` the save must send."""
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/preview',
                                       user_token=user_token, data=changes)

    async def replace_subscription_items(self, user_token: str, subscription_id: int, items: List[Dict], *,
                                         expected_state: str) -> APIResponse:
        """Save the whole item list at once (`PUT /subscriptions/<id>/items`), with the `expected_state` of the
        preview the customer confirmed."""
        return await self._make_request('PUT', f'/api/v1/subscriptions/{subscription_id}/items',
                                       user_token=user_token,
                                       data={'items': items, 'expected_state': expected_state})

    async def get_subscription_history(self, user_token: str, subscription_id: int, page: int = 1) -> APIResponse:
        """One page (`TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE` rows, today 5) of the orders a subscription placed,
        its skipped dates among them: the website's own history, with each order's published `customer_actions`."""
        per_page = get_setting("TELEGRAM_SUBSCRIPTION_HISTORY_PAGE_SIZE")
        return await self._make_request('GET', f'/api/v1/subscriptions/{subscription_id}/history',
                                       user_token=user_token, params={"page": page, "per_page": per_page})

    async def get_subscription_products(self, user_token: str, language: Optional[str] = None) -> APIResponse:
        """Every product a subscription can take, each with its subscription price label (spec 2026-10-26 B10):
        the backend's one catalog for every subscription product picker. Unpaged."""
        return await self._make_request('GET', '/api/v1/subscriptions/products',
                                       user_token=user_token, language=language)

    async def get_subscription_time_slots(self, user_token: str, weekday, frequency: Optional[str] = None) -> APIResponse:
        """The delivery slots a recurring delivery can pick: those offered on `weekday` (0 = Monday), or every
        active slot for `'any'` (monthly and daily have no weekday to ask). With `frequency` the backend applies
        the subscription schedule's own slot rule, the one its save guard checks (monthly: every day of the week)."""
        params = {'weekday': weekday}
        if frequency:
            params['frequency'] = frequency
        return await self._make_request('GET', '/api/v1/delivery/time-slots',
                                       user_token=user_token, params=params)

    async def preview_subscription(self, user_token: str, preview_data: Dict,
                                   language: Optional[str] = None) -> APIResponse:
        """The create preview (the quote), in `language`: each line's translated name and labels, and the
        per-delivery label, at the subscription's one price rule (spec 2026-10-26 B10)."""
        return await self._make_request('POST', '/api/v1/subscriptions/preview',
                                       user_token=user_token, data=preview_data, language=language)

    async def skip_next_delivery(self, user_token: str, subscription_id: int, expected_date: str, *,
                                 reason_code: Optional[str] = None) -> APIResponse:
        """Skip the next delivery. `expected_date` is the date the customer's button named; the backend answers
        409 when the delivery it would skip is no longer that one. `reason_code` is one of the reasons the
        backend published, sent only when the customer picked one."""
        data = {'expected_date': expected_date}
        if reason_code:
            data['reason_code'] = reason_code
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/skip-next-delivery',
                                       user_token=user_token, data=data)

    async def change_payment_method(self, user_token: str, subscription_id: int,
                                   payment_data: Dict, *, expected_state: str) -> APIResponse:
        """Change subscription payment method. `expected_state` is the card's `allowed_actions.expected_state` the
        consequence screen was built from: the backend answers 409 STATE_CHANGED when it no longer holds."""
        return await self._make_request('POST', f'/api/v1/subscriptions/{subscription_id}/change-payment-method',
                                       user_token=user_token, data={**payment_data, 'expected_state': expected_state})

    # Loyalty methods
    async def get_loyalty_points(self, user_token: str) -> APIResponse:
        """Get user's loyalty points balance"""
        return await self._make_request('GET', '/api/v1/loyalty/points',
                                       user_token=user_token)

    async def get_loyalty_history(self, user_token: str, page: int = 1, per_page: int = 10) -> APIResponse:
        """Get loyalty points history (paginated)."""
        return await self._make_request('GET', '/api/v1/loyalty/history',
                                       params={'page': page, 'per_page': per_page},
                                       user_token=user_token)

    async def get_loyalty_rewards(self, user_token: str) -> APIResponse:
        """Get available loyalty rewards"""
        return await self._make_request('GET', '/api/v1/loyalty/rewards',
                                       user_token=user_token)

    async def get_referral_info(self, user_token: str) -> APIResponse:
        """Get the user's referral code, link, and stats"""
        return await self._make_request('GET', '/api/v1/loyalty/referral',
                                       user_token=user_token)

    # Analytics methods (admin only)
    async def get_analytics_overview(self, user_token: str) -> APIResponse:
        """Get analytics overview (admin)"""
        return await self._make_request('GET', '/api/v1/analytics/overview',
                                       user_token=user_token)

    async def get_order_analytics(self, user_token: str, period: str = 'week') -> APIResponse:
        """Get order analytics (admin)"""
        return await self._make_request('GET', f'/api/v1/analytics/orders?period={period}',
                                       user_token=user_token)

    # Authentication methods
    async def logout_current_session(self, user_token: str) -> APIResponse:
        """Logout from current session"""
        return await self._make_request('POST', '/api/v1/auth/logout',
                                       user_token=user_token)

    async def get_user_sessions(self, user_token: str) -> APIResponse:
        """Get all user sessions"""
        return await self._make_request('GET', '/api/v1/auth/sessions',
                                       user_token=user_token)

    async def revoke_session(self, user_token: str, session_id: str) -> APIResponse:
        """Revoke a specific session"""
        return await self._make_request('DELETE', f'/api/v1/auth/sessions/{session_id}',
                                       user_token=user_token)

    # ==================== Account Linking ====================

    async def check_phone_availability(self, telegram_id: int, phone: str) -> APIResponse:
        """
        Check if a phone number is available for registration or needs linking.

        Args:
            telegram_id: Telegram user ID
            phone: Phone number to check

        Returns:
            APIResponse with available, can_link, and existing_user_masked
        """
        return await self._make_request(
            'POST',
            '/api/v1/auth/check-phone-availability',
            data={'telegram_id': telegram_id, 'phone': phone},
            sign=True,
        )

    async def link_phone_send_otp(self, telegram_id: int, phone: str) -> APIResponse:
        """
        Send OTP to phone for account linking.

        Args:
            telegram_id: Telegram user ID
            phone: Phone number to send OTP to

        Returns:
            APIResponse with phone_masked on success
        """
        return await self._make_request(
            'POST',
            '/api/v1/auth/link-phone-account/send-otp',
            data={'telegram_id': telegram_id, 'phone': phone},
            sign=True,
        )

    async def report_telegram_reachability(
        self, telegram_id: str, status: str, at: datetime, *, source: str = "my_chat_member"
    ) -> bool:
        """Tell the backend this customer blocked (`"blocked"`) or reached (`"reachable"`) the bot.

        Spec 2026-10-09 §7.2 (a, b). Signed like telegram-login (`sign=True`): no customer JWT
        travels, so the HMAC over the exact bytes is the only proof the bot sent it. `at` is the
        update's own date, which lets the backend ignore a report older than the block it holds.
        `_make_request` retries connection errors and timeouts; a refusal is logged and answered
        False, never raised, so the handler or middleware that reports never breaks its update.
        """
        response = await self._make_request(
            'POST',
            '/api/v1/bot/telegram-reachability',
            data={'telegram_id': str(telegram_id), 'status': status, 'at': at.isoformat(), 'source': source},
            sign=True,
        )
        if not response.success:
            logger.warning(
                "Telegram reachability report refused: telegram_id=%s status=%s source=%s error=%s",
                telegram_id, status, source, response.error,
            )
        return bool(response.success)

    async def link_phone_verify(self, telegram_id: int, otp: str) -> APIResponse:
        """
        Verify OTP and link accounts.

        Args:
            telegram_id: Telegram user ID
            otp: 6-digit OTP code

        Returns:
            APIResponse with user data and tokens on success
        """
        return await self._make_request(
            'POST',
            '/api/v1/auth/link-phone-account/verify',
            data={'telegram_id': telegram_id, 'otp': otp},
            sign=True,
        )

    async def web_link_preview(self, telegram_id: int, token: str) -> APIResponse:
        """What the confirm card for a /my-account link names, without using the link up.

        Spec 2026-10-19 D4. Signed: no customer JWT exists yet, and the backend
        trusts `telegram_id` only from a signed bot request.

        Returns:
            APIResponse with `{account_label, language}`, or a refusal whose
            top-level `error_code` is WEB_LINK_EXPIRED, WEB_LINK_NOT_AVAILABLE,
            TELEGRAM_ALREADY_HAS_ACCOUNT or TELEGRAM_LINK_STORE_UNAVAILABLE.
        """
        return await self._make_request(
            'POST',
            '/api/v1/bot/web-link/preview',
            data={'token': token, 'telegram_id': telegram_id},
            sign=True,
        )

    async def web_link_confirm(
        self,
        telegram_id: int,
        token: str,
        *,
        username: Optional[str],
        first_name: Optional[str],
        last_name: Optional[str],
    ) -> APIResponse:
        """Connect this Telegram to the web account the link was issued for (the customer tapped Yes).

        Spec 2026-10-19 D4. Signed, like the preview. The link is used up either way.

        Returns:
            APIResponse with `{tokens, language, greeting_name, phone_status, phone}`,
            or a refusal with the preview's codes.
        """
        return await self._make_request(
            'POST',
            '/api/v1/bot/web-link/confirm',
            data={
                'token': token,
                'telegram_id': telegram_id,
                'username': username,
                'first_name': first_name,
                'last_name': last_name,
            },
            sign=True,
        )


    async def get_my_bottle_balances(self, user_token: str) -> 'APIResponse':
        """Place-keyed bottle overview for the customer's whole linked cluster.

        Returns `{is_linked, balances: [...]}` with one row per distinct PLACE
        (the address group when grouped, else the address), each carrying that
        place's `place_balance` and, when grouped, its member NAMES."""
        return await self._make_request('GET', '/api/v1/orders/bottles/my-balances',
                                        user_token=user_token)

    async def get_my_cod_summary(self, user_token: str) -> 'APIResponse':
        """Cluster-unified COD debt + prepaid credit, plus a per-place breakdown.

        Everything is scoped server-side to the authenticated customer — the
        endpoint takes no ids, so there is nothing here to pass through."""
        return await self._make_request('GET', '/api/v1/payments/my-cod-summary',
                                        user_token=user_token)

    async def get_my_bottle_ledger(self, user_token: str, address_id: int,
                                    page: int = 1, per_page: int = 10) -> 'APIResponse':
        """Paginated PLACE ledger for the place this address belongs to.

        For a grouped address the page spans every group member's entries. The
        endpoint answers 404 (not an empty 200) when the caller may not view the
        address, so a stale callback lands on the generic load-error path."""
        return await self._make_request('GET',
                                        f'/api/v1/orders/bottles/my-ledger/{address_id}',
                                        params={'page': page, 'per_page': per_page},
                                        user_token=user_token)


# Global API client instance
api_client = BusinessAPIClient()
