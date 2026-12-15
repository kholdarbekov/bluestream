"""
API client for communicating with the business application (staff endpoints)
"""
import httpx
import hashlib
import hmac
import json
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass
import asyncio
from datetime import date, datetime, timezone
import os

from staff_bot.config import config
from shared.bot_token_recovery import sign_in_again
from shared.settings import get_setting

# Retry policy: the failure-phase rule (RFC 9110 section 9.2.2) lives in
# shared/http_retry_safety.py, one rule for both bots. Re-exported here, so the staff bot's
# handlers and tests keep importing these names from this module.
from shared.http_retry_safety import (  # noqa: F401  (the two phase tuples are re-exported)
    AMBIGUOUS_PHASE_ERRORS,
    NEVER_DELIVERED_ERRORS,
    IDEMPOTENT_METHODS,
    may_retry_automatically,
)

logger = logging.getLogger('api_client')

# The only verbs this client may re-send after an ambiguous failure: the shared idempotent set
# plus PUT (the customer bot does NOT add PUT: its saves carry expected_state).
#
# PUT IS INCLUDED, and that is a verified claim, not an RFC assumption. Two of
# the five PUTs this client issues are guarded state-machine transitions whose
# guard runs BEFORE any write:
#   * PUT /staff/delivery/{id}/status  -> business_app/services/staff_service.py
#     :1920-1929 raises STAFF_INVALID_STATUS_TRANSITION, and NO status in
#     shared/status_transitions.py:30-62 lists itself as an allowed next, so
#     every replay is refused before the `try:` at :1963. `delivery_attempts`
#     (:1988) lives inside that block and cannot be reached by a replay.
#   * PUT /staff/orders/{id}/preparing -> staff_service.py:2633-2636 raises
#     STAFF_ORDER_STATUS_INVALID_FOR_PREPARING before any write, and the
#     customer-facing Telegram notification at :2652-2657 fires only on success.
# Replay of either is zero writes + a deterministic 400, and
# `staff_bot/handlers/delivery/status_update.py:372-405` DEPENDS on that 400:
# it is the idempotent acknowledgement that stops a completed at-door delivery
# from being reported to the driver as a failure. Removing PUT from this set
# re-opens that bug.
# The other three are idempotent SETs, safe to replay for a different reason:
#   * PUT /staff/sales/outlets/{id}/primary-phone -> `OutletService.
#     set_primary_phone` writes the number onto the outlet's primary contact
#     and creates a contact only when the outlet has none, so a replay that
#     arrives after the first call committed finds the row it wrote and leaves
#     it as it was: the same 200 and still exactly one contact (D31). Only an
#     OVERLAP is not covered: two first calls on an outlet with no contact (a
#     retry landing while the timed-out original is still running) can each
#     create one, as nothing locks the outlet row. The duplicate is benign --
#     both rows carry the number the agent sent.
#   * PUT /staff/shared-place-cases/{id}/answer -> `SharedPlaceDriverStep.
#     answer` stores the answer once; the same answer again is a 200 no-op and
#     a DIFFERENT one is refused with SHARED_PLACE_ANSWER_REFUSED (409) before
#     any write, so a replay after a lost ack never double-writes.
#   * PUT /staff/shared-place-cases/{id}/note -> `SharedPlaceDriverStep.
#     add_note` is write-once: the same note again is a 200 no-op, a different
#     one (or a settled case) is refused with the same 409 and writes nothing.
#
# POST is excluded, with NO per-endpoint exception list (owner ruling): the
# rule stays a pure function of the verb so no future endpoint can opt into
# automatic POST retry by accident.
#
# ALL 25 POST call sites in this file lose automatic retry. For 21 of them that
# IS the fix — replaying them is exactly the double-write this change exists to
# stop. Four lose a retry that was doing useful work, and the owner accepted
# that trade knowingly:
#   * /staff/bottles/session/open   — its friendly 409 now needs a driver re-tap
#   * /addresses/reverse-geocode    — driver redoes the step by hand
#   * {delivery}/optimize-route     — ditto
#   * {delivery}/me/location        — ditto
# Three of the other 21 carry money or inventory and now rely on a manual
# re-tap when a response is lost — /staff/cash-collections (:1195),
# /staff/reconciliation/session/submit (:1212) and /staff/bottles/session/close
# (:1366). Unlike session/open, session/close has no friendly-conflict arm
# (`bottle_collection.py:1478-1481` vs `:1330-1345`), so a lost response there
# surfaces as a generic error. That is the intended behaviour — an auto-retried
# money POST is the bug — but it is the sharp edge of this ruling, not a
# footnote.
RETRY_SAFE_METHODS = IDEMPOTENT_METHODS | {"PUT"}


# `error_code` stamped on the terminal APIResponse when the loop gave up
# BECAUSE the failure was ambiguous (as opposed to a deterministic client-side
# error). It is deliberately absent from `BaseHandler.API_ERROR_CODE_KEY_MAP`,
# so today every handler renders it exactly as it renders any other transport
# failure. Note the resolution path: `_resolve_api_error_message`
# (`staff_bot/handlers/base.py:276-287`) falls THROUGH an unmapped `error_code`
# to `API_ERROR_MESSAGE_KEY_MAP`, which keys on the `error` STRING — and every
# terminal give-up carries "Request failed after retries" (:475), mapped at
# `base.py:102` to `staff.error.api.service_unavailable`. The "unexpected"
# default at `base.py:306` is unreachable on this path. That matters: the
# un-warned driver is told "service unavailable, please try later", which is
# actively WRONG advice when the write may already have landed. Its jobs are to
# make the "the request
# MAY already be applied" case greppable in the staff_bot logs, and to give the
# driver-facing "check the bottle statement before repeating" warning something
# to key on.
TRANSPORT_AMBIGUOUS_ERROR_CODE = "TRANSPORT_AMBIGUOUS"

# A body key left out, as opposed to sent as null (`open_bottle_session`'s `vehicle_id`).
_NOT_SENT = object()



class CircuitBreaker:
    """Simple circuit breaker to fail fast when the backend is down."""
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
        return self.state != self.OPEN

    def record_success(self):
        self._failure_count = 0
        self._state = self.CLOSED

    def record_failure(self):
        self._failure_count += 1
        self._last_failure_time = datetime.now(timezone.utc)
        if self._failure_count >= self.failure_threshold:
            self._state = self.OPEN
            logger.warning(
                f"Circuit breaker OPEN after {self._failure_count} failures. "
                f"Failing fast for {self.recovery_timeout}s."
            )


@dataclass
class APIResponse:
    """API response wrapper"""
    success: bool
    data: Any = None
    error: Optional[str] = None
    status_code: Optional[int] = None
    error_code: Optional[str] = None
    # Failure-only, and ONLY what the backend's body said, kept apart from the
    # client's own defaults ("Not found", "HTTP 400", "Request failed after
    # retries") so the bot can tell a written reason from a placeholder.
    details: Optional[Dict[str, Any]] = None
    server_message: Optional[str] = None
    error_type: Optional[str] = None
    # Success-only: the envelope's `meta` (a paged route's `has_next`, `pages`, `total`), as the backend sent it.
    meta: Optional[Dict[str, Any]] = None


class StaffAPIClient:
    """Client for business application staff API endpoints"""

    def __init__(self):
        self.base_url = config.business_api.base_url
        self.timeout = config.business_api.timeout
        self._client = None
        self._circuit_breaker = CircuitBreaker()
        # The bot's TokenManager, attached at startup (bot.py): a staff token the backend refuses
        # is replaced through it (`_sign_in_again`).
        self.token_manager = None

    def _resolve_verify_config(self):
        """Resolve SSL verification configuration for httpx client."""
        ssl_verify = config.business_api.ssl_verify
        ssl_cert_path = config.business_api.ssl_cert_path

        if ssl_verify and ssl_cert_path:
            if not os.path.exists(ssl_cert_path):
                raise FileNotFoundError(f"SSL certificate file not found: {ssl_cert_path}")
            return ssl_cert_path
        if ssl_verify:
            return True
        return False

    def _build_http_client(self) -> httpx.AsyncClient:
        """Create a configured HTTP client instance."""
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            verify=self._resolve_verify_config(),
            follow_redirects=True,
        )

    @staticmethod
    def _extract_response_error(payload: Any, default_message: str) -> tuple[str, Optional[str]]:
        """Normalize backend error payload into message and error code."""
        if isinstance(payload, dict):
            details = payload.get('details') or {}
            error_message = payload.get('message') or payload.get('error') or default_message
            error_code = payload.get('error_code') or details.get('error_code')
            return error_message, error_code
        return default_message, None

    @staticmethod
    def _success_response(payload: Any, status_code: int) -> APIResponse:
        """A 200/201 body read into `APIResponse`: its `data` and, for a paged route, its `meta`.

        A sentinel tells "data key absent" from "data: null". The backend serializes with
        exclude_none=True, so when data IS null the "data" key is omitted entirely. Without the
        sentinel, payload.get('data', payload) would fall back to the whole payload dict (truthy)
        and every "no data" response would look like a real result.
        """
        _MISSING = object()
        raw_data = payload.get('data', _MISSING) if isinstance(payload, dict) else _MISSING
        meta = payload.get('meta') if isinstance(payload, dict) else None
        return APIResponse(
            success=True,
            data=None if raw_data is _MISSING else raw_data,
            status_code=status_code,
            meta=meta if isinstance(meta, dict) else None,
        )

    @staticmethod
    def _failure_context(payload: Any) -> Dict[str, Any]:
        """The parts of a backend error body the bot may show.

        `details` (the numbers behind a refusal), the backend's own `message`
        and its error type (`error`, e.g. VALIDATION_ERROR; hand-built bodies put
        a code there instead — harmless). Nothing from a body that is not a JSON
        object.
        """
        if not isinstance(payload, dict):
            return {"details": None, "server_message": None, "error_type": None}
        details = payload.get('details')
        message = payload.get('message')
        error_type = payload.get('error')
        return {
            "details": details if isinstance(details, dict) else None,
            "server_message": message.strip() if isinstance(message, str) and message.strip() else None,
            "error_type": error_type if isinstance(error_type, str) else None,
        }

    def _log_unsuccessful_response(
        self,
        endpoint: str,
        response: httpx.Response,
        payload: Any,
        error_message: str,
        error_code: Optional[str],
    ) -> None:
        """Emit structured diagnostics for non-2xx backend responses."""
        logger.warning(
            "Staff API request failed: method=%s endpoint=%s status=%s error_code=%s error=%s payload_type=%s",
            response.request.method,
            endpoint,
            response.status_code,
            error_code,
            error_message,
            type(payload).__name__,
        )

    async def start(self) -> None:
        """Initialize the persistent HTTP client. Idempotent."""
        if self._client is None:
            self._client = self._build_http_client()

    async def aclose(self) -> None:
        """Close the persistent HTTP client. Called on bot shutdown."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.debug("Failed to close persistent API client", exc_info=True)
            finally:
                self._client = None

    async def __aenter__(self):
        # The client is shared across handlers and owned by the bot lifecycle
        # (started in post_init, closed in post_shutdown). Repeated `async with
        # api_client as client:` calls are safe and reuse the same underlying
        # httpx.AsyncClient — no per-request TLS handshake, no race on _client.
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        # Do NOT close here — the client is shared across all handlers.
        # Closing on exit would (a) tear down a connection still in use by
        # a concurrent handler that entered `async with` after us, and
        # (b) force the next caller to pay the TLS handshake cost again.
        return None

    @staticmethod
    def _records_circuit_failure(exc: BaseException) -> bool:
        """Preserve the breaker's PRE-EXISTING accounting, verbatim.

        Before the phase split, `except httpx.TimeoutException` recorded NO
        breaker failure while `except httpx.ConnectError` and the generic
        `except Exception` both did — i.e. "every non-timeout transport failure
        records, every timeout does not". That invariant is reproduced here
        rather than changed: the phase split governs the RETRY decision only.

        Owner ruling: do NOT add `record_failure()` to the timeout path as an
        "improvement". The smaller diff and zero new outage-time behaviour were
        chosen deliberately over the extra breaker signal.
        """
        return not isinstance(exc, httpx.TimeoutException)

    async def _make_request(
        self, method: str, endpoint: str,
        token: str = None, data: Dict = None,
        params: Dict = None,
        headers: Dict = None,
        sign: bool = False,
        _signed_in_again: bool = False
    ) -> APIResponse:
        """Make HTTP request with retry logic and circuit breaker."""
        if not self._circuit_breaker.allow_request():
            return APIResponse(success=False, error="Service temporarily unavailable")

        request_headers = {'Content-Type': 'application/json'}
        if token:
            request_headers['Authorization'] = f'Bearer {token}'
        if headers:
            request_headers.update(headers)

        # Signed requests (currently: staff login) must send exactly the
        # bytes we sign — httpx `json=` serializes internally, so we can't
        # guarantee byte-equality with it. Pre-serialize the body ourselves
        # and send it via `content=` so the signed bytes == the bytes on the
        # wire == backend's `request.get_data()`.
        signed_body = None
        if sign and data is not None:
            secret = getattr(getattr(config, "security", None), "webhook_secret", None)
            if secret:
                signed_body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                request_headers['Content-Type'] = 'application/json'
                request_headers['X-Bot-Webhook-Signature'] = hmac.new(
                    secret.encode("utf-8"), signed_body, hashlib.sha256
                ).hexdigest()
            else:
                logger.error("sign=True but config.security.webhook_secret is unset; login will 401")

        # Settings-page values, read once per call (live, no restart): BUSINESS_API_MAX_RETRIES is the tries after the
        # first, as in the customer bot (owner decision 40f).
        total_attempts = get_setting("BUSINESS_API_MAX_RETRIES") + 1
        retry_delay_seconds = get_setting("BUSINESS_API_RETRY_DELAY_SECONDS")
        # Sticky: once any attempt failed in a phase where the request may have
        # been applied, the terminal response says so — even if a later attempt
        # fails in a provably-never-delivered phase.
        ambiguous = False
        client = self._client
        owns_client = False
        if client is None:
            client = self._build_http_client()
            owns_client = True

        try:
            for attempt in range(total_attempts):
                try:
                    if signed_body is not None:
                        response = await client.request(
                            method=method,
                            url=endpoint,
                            content=signed_body,
                            params=params,
                            headers=request_headers
                        )
                    else:
                        response = await client.request(
                            method=method,
                            url=endpoint,
                            json=data,
                            params=params,
                            headers=request_headers
                        )

                    self._circuit_breaker.record_success()

                    try:
                        payload = response.json() if response.content else {}
                    except ValueError:
                        payload = {}

                    if response.status_code in (200, 201):
                        return self._success_response(payload, response.status_code)
                    elif response.status_code == 401:
                        self._log_unsuccessful_response(
                            endpoint,
                            response,
                            payload,
                            "Authentication failed",
                            'STAFF_AUTH_REQUIRED',
                        )
                        # A staff token refused: the account's logins were ended (a password
                        # reset, an account merge or a role change; spec 2026-10-19 R9). Sign that staff
                        # member in again and repeat the call once, so they never notice.
                        # Repeating is safe for every verb, POST too (RETRY_SAFE_METHODS
                        # governs transport failures): a 401 is the JWT check refusing the
                        # request before any route ran, so nothing was applied.
                        if token and not _signed_in_again:
                            fresh_token = await self._sign_in_again(token)
                            if fresh_token:
                                return await self._make_request(
                                    method, endpoint, token=fresh_token, data=data, params=params,
                                    headers=headers, sign=sign, _signed_in_again=True,
                                )
                        return APIResponse(
                            success=False,
                            error="Authentication failed",
                            status_code=401,
                            error_code='STAFF_AUTH_REQUIRED',
                        )
                    elif response.status_code == 403:
                        error_message, error_code = self._extract_response_error(payload, "Access denied")
                        self._log_unsuccessful_response(
                            endpoint,
                            response,
                            payload,
                            error_message,
                            error_code,
                        )
                        return APIResponse(
                            success=False,
                            error=error_message,
                            status_code=403,
                            error_code=error_code,
                            **self._failure_context(payload),
                        )
                    elif response.status_code == 404:
                        error_message, error_code = self._extract_response_error(payload, "Not found")
                        self._log_unsuccessful_response(
                            endpoint,
                            response,
                            payload,
                            error_message,
                            error_code,
                        )
                        return APIResponse(
                            success=False,
                            error=error_message,
                            status_code=404,
                            error_code=error_code,
                            **self._failure_context(payload),
                        )
                    elif response.status_code == 409:
                        error_data = payload if isinstance(payload, dict) else {}
                        error_message, error_code = self._extract_response_error(error_data, 'Conflict')
                        self._log_unsuccessful_response(
                            endpoint,
                            response,
                            payload,
                            error_message,
                            error_code,
                        )
                        return APIResponse(
                            success=False,
                            error=error_message,
                            status_code=409,
                            data=error_data,
                            error_code=error_code,
                            **self._failure_context(payload),
                        )
                    else:
                        error_data = payload if isinstance(payload, dict) else {}
                        error_message, error_code = self._extract_response_error(
                            error_data,
                            f'HTTP {response.status_code}',
                        )
                        self._log_unsuccessful_response(
                            endpoint,
                            response,
                            payload,
                            error_message,
                            error_code,
                        )
                        return APIResponse(
                            success=False,
                            error=error_message,
                            status_code=response.status_code,
                            error_code=error_code,
                            **self._failure_context(payload),
                        )

                except NEVER_DELIVERED_ERRORS as exc:
                    # Connect phase: no connection, or no connection out of the
                    # pool. The request provably never reached the server, so
                    # re-sending ANY verb is safe.
                    logger.warning(
                        "Connect-phase failure (%s) on attempt %d/%d: %s %s",
                        exc.__class__.__name__, attempt + 1, total_attempts,
                        method, endpoint,
                    )
                    if self._records_circuit_failure(exc):
                        self._circuit_breaker.record_failure()
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(retry_delay_seconds * (attempt + 1))
                except AMBIGUOUS_PHASE_ERRORS as exc:
                    # Read/write phase: the request may already be applied.
                    # Retry idempotent verbs only (RFC 9110 §9.2.2).
                    ambiguous = True
                    logger.warning(
                        "Ambiguous-phase failure (%s) on attempt %d/%d: %s %s",
                        exc.__class__.__name__, attempt + 1, total_attempts,
                        method, endpoint,
                    )
                    if self._records_circuit_failure(exc):
                        self._circuit_breaker.record_failure()
                    if not may_retry_automatically(exc, method, RETRY_SAFE_METHODS):
                        logger.warning(
                            "Not retrying non-idempotent %s %s after an ambiguous "
                            "transport failure; the request may already be applied.",
                            method, endpoint,
                        )
                        break
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(retry_delay_seconds * (attempt + 1))
                except Exception as e:
                    logger.error(f"Request error: {e}")
                    self._circuit_breaker.record_failure()
                    break
        finally:
            if owns_client:
                try:
                    await client.aclose()
                except Exception:
                    logger.debug("Failed to close temporary API client", exc_info=True)

        return APIResponse(
            success=False,
            error="Request failed after retries",
            error_code=TRANSPORT_AMBIGUOUS_ERROR_CODE if ambiguous else None,
        )

    async def _sign_in_again(self, refused_token: str) -> Optional[str]:
        """Replace a refused staff token: drop its cached pair, sign its owner in again through the
        signed /staff/auth/login (the Telegram id is already linked, so no invite), cache the new pair
        and return its access token. None when the token is not one the TokenManager handed out, or
        the login is refused (`shared.bot_token_recovery`)."""
        return await sign_in_again(self.token_manager, refused_token, self._sign_in_linked_staff)

    async def _sign_in_linked_staff(self, telegram_id: int) -> Optional[Dict[str, Any]]:
        # Function-level: staff_bot.utils pulls in i18n and the database.
        from staff_bot.utils import auth_refusals

        response = await self.staff_login(telegram_id)
        if not response.success:
            # A switched-off account: the handler's "session expired" would send them to /start,
            # which is refused the same way. Keep the real reason, as `_authenticate_staff_session`.
            auth_refusals.remember(telegram_id, response.error_code)
            return None
        auth_refusals.forget(telegram_id)
        return response.data

    # --- Staff Authentication ---

    async def staff_login(self, telegram_id: int, invite_token: str = None) -> APIResponse:
        """Staff login: pre-bound Telegram ID or one-time invite-token binding."""
        payload = {'telegram_id': str(telegram_id)}
        if invite_token:
            payload['invite_token'] = invite_token
        return await self._make_request(
            'POST',
            f'{config.business_api.auth_endpoint}/login',
            data=payload,
            sign=True
        )

    async def refresh_token(self, refresh_token: str) -> APIResponse:
        """Refresh JWT token.

        Returns the full APIResponse (rather than just `data`) so callers
        can tell an explicit auth failure (status 401/403) apart from a
        transport blip (no status / 5xx) — the former invalidates the
        cached session, the latter should keep it and let the user retry.
        """
        return await self._make_request(
            'POST',
            f'{config.business_api.auth_endpoint}/refresh',
            # Staff refresh endpoint currently authorizes via refresh-token JWT.
            token=refresh_token,
            # Keep body for backwards compatibility with alternate backend implementations.
            data={'refresh_token': refresh_token}
        )

    # --- Delivery Operations ---

    async def get_order_pool(self, token: str, filters: Dict = None) -> APIResponse:
        """Get unassigned orders available for pickup"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/pool',
            token=token,
            params=filters
        )

    async def accept_order(self, token: str, delivery_id: int) -> APIResponse:
        """Accept/pick an order from the pool"""
        return await self._make_request(
            'POST',
            f'{config.business_api.delivery_endpoint}/accept/{delivery_id}',
            token=token
        )

    async def get_failed_deliveries(self, token: str) -> APIResponse:
        """Operator: list FAILED deliveries available for re-dispatch"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/failed',
            token=token
        )

    async def get_failed_delivery(self, token: str, delivery_id: int) -> APIResponse:
        """Operator: one FAILED delivery with the date bounds the backend allows for it (F12)"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/failed/{delivery_id}',
            token=token
        )

    async def redispatch_delivery(
        self, token: str, delivery_id: int, delivery_date: Optional[date] = None
    ) -> APIResponse:
        """Operator: re-date a FAILED delivery to `delivery_date` (F12).

        The body carries the date only when there is one. The backend reads a
        POST without it as local today, which is what a bot from before the
        date step still sends.
        """
        return await self._make_request(
            'POST',
            f'{config.business_api.delivery_endpoint}/redispatch/{delivery_id}',
            token=token,
            data={'delivery_date': delivery_date.isoformat()} if delivery_date is not None else None,
        )

    @staticmethod
    def delivery_status_body(
        status: str, metadata: Dict = None, *, delivery_address_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """The body of ``PUT /staff/delivery/<id>/status``.

        ``metadata`` only when there is some. ``delivery_address_id`` only when the
        flow captured one: it is the address the driver's screen was drawn with, and
        the backend refuses it once the admin has changed the order's address (R10).
        A body without it is not checked.
        """
        data = {'status': status}
        if metadata:
            data['metadata'] = metadata
        if delivery_address_id is not None:
            data['delivery_address_id'] = delivery_address_id
        return data

    async def update_delivery_status(
        self, token: str, delivery_id: int,
        status: str, metadata: Dict = None,
        *, delivery_address_id: Optional[int] = None,
    ) -> APIResponse:
        """Update delivery status"""
        return await self._make_request(
            'PUT',
            f'{config.business_api.delivery_endpoint}/{delivery_id}/status',
            token=token,
            data=self.delivery_status_body(status, metadata, delivery_address_id=delivery_address_id),
        )

    async def update_driver_location(
        self, token: str,
        latitude: float, longitude: float,
        horizontal_accuracy: Optional[float] = None,
    ) -> APIResponse:
        """Update the driver's own current location (driver-level, no delivery
        required). Used for route-optimization purposes — accepts any one-shot
        or live location share. The backend persists the location and
        ENQUEUES a debounced route re-optimization off its request thread —
        it does not re-run it inline. The returned active-deliveries payload
        reflects the last persisted sequence, not necessarily one computed
        from this share; a freshly-optimized order (when the backend didn't
        debounce it away) arrives via a separate silent webhook refresh, not
        in this response.

        `horizontal_accuracy` is Telegram's uncertainty radius in metres and is
        omitted from the body when the client did not report one — the backend
        treats a missing value as "unknown", never as "coarse". A value worse
        than the backend's maximum comes back as an error with
        `error_code="LOCATION_TOO_COARSE"` and nothing is written.
        """
        data = {'latitude': latitude, 'longitude': longitude}
        if horizontal_accuracy is not None:
            data['horizontal_accuracy'] = horizontal_accuracy
        return await self._make_request(
            'POST',
            f'{config.business_api.delivery_endpoint}/me/location',
            token=token,
            data=data,
        )

    async def get_location_nudge(self, token: str) -> APIResponse:
        """Is this driver due a "please share your location" reminder? `{"due", "reason", "interval_seconds"}`:
        the backend owns both the decision and the interval the bot's cool-down is measured in."""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/me/location-nudge',
            token=token,
        )

    async def get_active_deliveries(self, token: str) -> APIResponse:
        """Get my active deliveries"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/active',
            token=token
        )

    async def optimize_route(self, token: str) -> APIResponse:
        """Manually re-run route optimization for the driver's active set.

        Returns the freshly sorted active-deliveries payload (same shape as
        get_active_deliveries) so the bot can edit-in-place.
        """
        return await self._make_request(
            'POST',
            f'{config.business_api.delivery_endpoint}/optimize-route',
            token=token,
        )

    async def get_delivery_history(self, token: str, params: Dict = None) -> APIResponse:
        """Get my delivery history"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/history',
            token=token,
            params=params
        )

    async def get_delivery_stats(self, token: str, params: Dict = None) -> APIResponse:
        """Get my performance stats"""
        return await self._make_request(
            'GET',
            f'{config.business_api.delivery_endpoint}/stats',
            token=token,
            params=params
        )

    # --- Operator Operations ---

    async def create_client_user(self, token: str, user_data: Dict) -> APIResponse:
        """Create a new client user"""
        return await self._make_request(
            'POST',
            f'{config.business_api.operator_endpoint}/users',
            token=token,
            data=user_data
        )

    async def search_clients(self, token: str, query: str, search_type: str = 'phone') -> APIResponse:
        """Search for clients"""
        return await self._make_request(
            'GET',
            f'{config.business_api.operator_endpoint}/users/search',
            token=token,
            params={'q': query, 'type': search_type}
        )

    async def create_order_for_client(self, token: str, order_data: Dict) -> APIResponse:
        """Create order for a client (operator flow)"""
        return await self._make_request(
            'POST',
            f'{config.business_api.operator_endpoint}/orders',
            token=token,
            data=order_data
        )

    async def get_recent_operator_orders(self, token: str) -> APIResponse:
        """Get recent orders created by this operator"""
        return await self._make_request(
            'GET',
            f'{config.business_api.operator_endpoint}/orders/recent',
            token=token
        )

    @staticmethod
    def basket_items_query(items: Optional[List[Dict]]) -> Optional[str]:
        """The basket as every payment-method menu reads it (``?items=``, spec 2026-11-18 §6.4):
        ``product_id:quantity`` pairs joined by commas, in the basket's order, e.g. ``"12:2,15:1"``.

        Only the lines the staff member chose: no server-added reward line ever reaches a staff basket. A line of 0
        is no line (the backend refuses it). None for an empty basket, which asks for today's menu.
        """
        pairs = [
            f"{int(item['product_id'])}:{int(item['quantity'])}"
            for item in (items or [])
            if int(item.get("quantity") or 0) > 0
        ]
        return ",".join(pairs) or None

    async def get_operator_payment_methods(
        self,
        token: str,
        user_id: int,
        delivery_address_id: Optional[int] = None,
        items: Optional[List[Dict]] = None,
    ) -> APIResponse:
        """Get debt-aware payment methods for an operator-created client order.

        ``delivery_address_id`` is optional and, when supplied, makes the
        backend evaluate the COD cap's PLACE arm as well as the person arm
        (business_app/api/staff.py — ``get_client_payment_methods``). Without it
        ``payment_restrictions`` can never carry ``restriction_scope == 'place'``
        and the operator would relay a coworker's debt as the customer's own.

        ``items`` is the basket (``[{product_id, quantity}]``): the backend narrows
        the menu by it last and says so in ``basket_restricted``.
        """
        params = {}
        if delivery_address_id:
            params["delivery_address_id"] = delivery_address_id
        basket = self.basket_items_query(items)
        if basket:
            params["items"] = basket
        return await self._make_request(
            'GET',
            f'{config.business_api.operator_endpoint}/users/{user_id}/payment-methods',
            token=token,
            params=params or None,
        )

    async def get_operator_order_estimate(
        self,
        token: str,
        user_id: int,
        items: List[Dict],
        payment_method: Optional[str] = None,
        price_list: bool = False,
        delivery_address_id: Optional[int] = None,
    ) -> APIResponse:
        """Price a basket FOR THE CLIENT — the only money the operator screen renders.

        POST, but READ-ONLY: the backend creates nothing (business_app/api/
        staff.py — ``get_client_order_estimate`` -> ``StaffService.
        estimate_phone_order``). It is a POST because the basket is a structured
        body, not a query string.

        ``get_products`` prices for whoever holds the token, and here that is the
        OPERATOR — so a corporate-contract client's screen showed the generic
        price against a contract charge. Never render catalogue money to an
        operator; render THIS.

        ``payment_method`` is sent once the operator has picked one: from then on a
        contract client's price depends on it (spec 2026-10-09 §4.3).

        ``price_list=True`` is the product list's quote: each line publishes
        ``phone_orderable`` (can it go on a phone order now) instead of the
        backend refusing the whole list for one unavailable product.

        ``delivery_address_id`` is the address the order ships to: a contract prices only the addresses it is
        bound to (spec 2026-12-07 §3), so the quote must name it.
        """
        data = {'items': items}
        if payment_method:
            data['payment_method'] = payment_method
        if price_list:
            data["price_list"] = True
        if delivery_address_id is not None:
            data['delivery_address_id'] = delivery_address_id
        return await self._make_request(
            'POST',
            f'{config.business_api.operator_endpoint}/users/{user_id}/order-estimate',
            token=token,
            data=data,
        )

    async def add_client_address(self, token: str, user_id: int, address_data: Dict) -> APIResponse:
        """Add address for a client"""
        return await self._make_request(
            'POST',
            f'{config.business_api.operator_endpoint}/users/{user_id}/addresses',
            token=token,
            data=address_data
        )

    async def mark_order_preparing(self, token: str, order_id: int) -> APIResponse:
        """Mark order as preparing"""
        return await self._make_request(
            'PUT',
            f'/api/v1/staff/orders/{order_id}/preparing',
            token=token
        )

    # --- Shared-place question (the one question on the Delivered screen) ---

    async def get_shared_place_question(self, token: str, delivery_id: int) -> APIResponse:
        """The question owed for this delivery: `{"ask": false}` or `{"ask": true, ...}`."""
        return await self._make_request(
            'GET', f'/api/v1/staff/delivery/{delivery_id}/shared-place-question',
            token=token
        )

    async def answer_shared_place_case(
        self, token: str, case_id: int, answer: str, *,
        candidate_index: Optional[int] = None, note: Optional[str] = None,
    ) -> APIResponse:
        """File the driver's answer. The body carries only the keys that are set."""
        body: Dict[str, Any] = {'answer': answer}
        if candidate_index is not None:
            body['candidate_index'] = candidate_index
        if note is not None:
            body['note'] = note
        return await self._make_request(
            'PUT', f'/api/v1/staff/shared-place-cases/{case_id}/answer',
            token=token, data=body
        )

    async def note_shared_place_case(self, token: str, case_id: int, note: str) -> APIResponse:
        """Add the driver's write-once note to a case."""
        return await self._make_request(
            'PUT', f'/api/v1/staff/shared-place-cases/{case_id}/note',
            token=token, data={'note': note}
        )

    # --- Sales Operations ---
    #
    # Paths are written out as literals (no `config.business_api.*_endpoint`
    # indirection) so tests/contract/test_bot_backend_route_compat.py can scan
    # them and check every one against the real Flask url map.

    async def sales_list_outlets(
        self, token: str, scope: str = 'all', search: str = None, page: int = 1,
        lat: float = None, lng: float = None,
    ) -> APIResponse:
        """List the caller's outlets (scope: all | prospects | due | nearby).

        A pin swaps the whole query shape: `nearby` is ranked by distance from
        `lat`/`lng` and capped by `SALES_NEARBY_LIMIT`, so it carries NO
        `page`/`per_page`. Sending one would be the bot deciding how long the
        nearest-first list is -- and a `per_page` that disagreed with the
        backend's limit would truncate it silently, which on this screen means
        hiding the shop the agent is standing next to.

        The paged scopes send no `per_page` either: the page size is the route's
        own, and the answer's `meta.has_next` says whether there is another (B-40).
        """
        if lat is not None and lng is not None:
            params = {'scope': scope, 'lat': lat, 'lng': lng}
        else:
            params = {'scope': scope, 'page': page}
            if search:
                params['search'] = search
        return await self._make_request(
            'GET', '/api/v1/staff/sales/outlets', token=token, params=params
        )

    async def sales_dedupe_outlet(self, token: str, params: Dict) -> APIResponse:
        """Duplicate candidates for a name/phone/pin before creating an outlet."""
        return await self._make_request(
            'GET', '/api/v1/staff/sales/outlets/dedupe', token=token, params=params
        )

    async def sales_create_outlet(self, token: str, outlet_data: Dict) -> APIResponse:
        """Create an outlet owned by the calling sales agent."""
        return await self._make_request(
            'POST', '/api/v1/staff/sales/outlets', token=token, data=outlet_data
        )

    async def sales_get_outlet(self, token: str, outlet_id: int) -> APIResponse:
        """Get one outlet the caller owns."""
        return await self._make_request(
            'GET', f'/api/v1/staff/sales/outlets/{outlet_id}', token=token
        )

    async def sales_request_activation(self, token: str, outlet_id: int) -> APIResponse:
        """Submit an outlet for admin activation."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/request-activation',
            token=token, data={}
        )

    async def sales_set_primary_phone(self, token: str, outlet_id: int, phone: str) -> APIResponse:
        """Set the outlet's contact phone (D31). The reply is the outlet card.

        A PUT because it SETS the primary contact's number rather than adding a
        contact, so sending it again after it landed leaves the same single row
        -- which is what puts it among the verbs `RETRY_SAFE_METHODS` may replay
        (see the note there for the one overlap that does not converge).
        """
        return await self._make_request(
            'PUT', f'/api/v1/staff/sales/outlets/{outlet_id}/primary-phone',
            token=token, data={'phone': phone}
        )

    async def sales_list_activation_requests(self, token: str) -> APIResponse:
        """List outlets awaiting activation (approver view)."""
        return await self._make_request(
            'GET', '/api/v1/staff/sales/activation-requests', token=token
        )

    async def sales_approve_outlet(self, token: str, outlet_id: int, *,
                                   attach: bool = False,
                                   contract_number: Optional[str] = None) -> APIResponse:
        """Approve an outlet's activation request.

        `attach=True` is the operator answering "this phone is that account's,
        make this outlet a branch of it" (D25 rule 3): the backend links the
        existing customer and creates a branch address instead of minting a
        second account. It is the same route either way -- one payload key, no
        new door -- and the CANDIDATE is never resolved here: the
        activation-request row publishes `account_candidate`, and a lookup from
        the bot would be a second place deciding whose phone this is.

        Unset fields are OMITTED rather than sent as their defaults, so a plain
        approve still posts `{}`.
        """
        data: Dict = {}
        if attach:
            data['attach'] = True
        if contract_number:
            data['contract_number'] = contract_number
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/approve', token=token, data=data
        )

    async def sales_reject_outlet(self, token: str, outlet_id: int, reason: str) -> APIResponse:
        """Reject an outlet's activation request with a reason."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/reject',
            token=token, data={'reason': reason}
        )

    # The visit loop (phase 2a). Same rule as above: the paths are literals so
    # tests/contract/test_bot_backend_route_compat.py can check every one of
    # them against the real Flask url map. Nothing here re-derives a rule --
    # suggested quantities, geofence verdicts, confirmation state and the
    # next-visit date all arrive as backend FIELDS.

    async def sales_start_visit(self, token: str, outlet_id: int) -> APIResponse:
        """Open a visit at one of the caller's outlets (409 when one is already open)."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/visits', token=token, data={}
        )

    async def sales_current_visit(self, token: str) -> APIResponse:
        """The caller's open visit and its outlet card, or 404 when there is none.

        The conversation resumes from `visit.current_step`, which is why this
        is a GET the bot may call at any moment rather than something cached
        in `user_data`: a restart, a timeout or a second device must all land
        on the same step.
        """
        return await self._make_request(
            'GET', '/api/v1/staff/sales/visits/current', token=token
        )

    async def sales_checkin(self, token: str, visit_id: int, data: Dict) -> APIResponse:
        """Record the check-in pin, or a skip (`{'skipped': True}` alone)."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/checkin', token=token, data=data
        )

    async def sales_stock_check(self, token: str, visit_id: int, items: List[Dict]) -> APIResponse:
        """Upsert the shelf count; re-submission overwrites the whole set."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/stock-check',
            token=token, data={'items': items}
        )

    async def sales_stock_check_products(self, token: str) -> APIResponse:
        """The products the stock check asks about (`products.in_sales_stock_check`)."""
        return await self._make_request(
            'GET', '/api/v1/staff/sales/stock-check-products', token=token
        )

    async def sales_payment_methods(
        self, token: str, outlet_id: int, items: Optional[List[Dict]] = None
    ) -> APIResponse:
        """The payment methods this outlet may actually use, already filtered.

        ``items`` is the basket (``[{product_id, quantity}]``): the backend narrows the menu by it last and answers
        ``{methods, basket_restricted}``.
        """
        basket = self.basket_items_query(items)
        return await self._make_request(
            "GET",
            f"/api/v1/staff/sales/outlets/{outlet_id}/payment-methods",
            token=token,
            params={"items": basket} if basket else None,
        )

    async def sales_order_estimate(self, token: str, outlet_id: int, items: List[Dict],
                                   payment_method: Optional[str] = None) -> APIResponse:
        """Price the basket before the agent confirms it.

        The RAIL travels with it: a contract customer's price follows the
        payment method (contract dual pricing), so a quote that omitted the
        rail read one total to the shopkeeper while the store was charged
        another.
        """
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/order-estimate',
            token=token, data={'items': items, 'payment_method': payment_method}
        )

    async def sales_place_order(self, token: str, visit_id: int, data: Dict) -> APIResponse:
        """Place the visit's order on the customer's behalf.

        `visit_id` is the idempotency key: a second call answers
        SALES_VISIT_ORDER_EXISTS rather than creating a twin order, so this
        POST is never retried automatically.
        """
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/order', token=token, data=data
        )

    async def sales_close_visit(self, token: str, visit_id: int, data: Dict) -> APIResponse:
        """Close the visit with an outcome, notes and a next-visit date."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/close', token=token, data=data
        )

    async def sales_abandon_visit(self, token: str, visit_id: int) -> APIResponse:
        """Abandon the open visit (an ordered visit is closed as order_placed instead — ruling 74)."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/abandon', token=token, data={}
        )

    async def sales_add_photo(self, token: str, visit_id: int, telegram_file_id: str,
                              file_unique_id: Optional[str], sha256: str, kind: str) -> APIResponse:
        """Record one photo on the caller's OPEN visit by its Telegram reference (D27).

        The photo stays on Telegram: the backend keeps this bot's `file_id` and
        streams the picture to the admin UI on demand. `sha256` is over the bytes
        this bot downloaded into memory, so the backend's per-agent duplicate
        rule compares pictures, not ids. `photo.is_duplicate` is its answer.
        """
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/visits/{visit_id}/photos',
            token=token,
            data={
                'kind': kind,
                'telegram_file_id': telegram_file_id,
                'telegram_file_unique_id': file_unique_id,
                'sha256': sha256,
            },
        )

    # Try-out from the field (phase 2b). Same rule as above: the paths are
    # literals so tests/contract/test_bot_backend_route_compat.py can check
    # them against the real Flask url map.

    async def sales_tryout_products(self, token: str) -> APIResponse:
        """The catalogue the try-out screen filters for eligibility.

        The CUSTOMER products endpoint on purpose, not a sales one:
        `serialize_product` already publishes `flags.is_active` and
        `inventory.is_tryout_eligible`, which is the whole rule, and a second
        route republishing the same two booleans would be a second place for
        them to drift. `per_page` is the route's own cap (100).
        """
        return await self._make_request(
            'GET', '/api/v1/products/', token=token, params={'page': 1, 'per_page': 100}
        )

    async def sales_create_tryout(self, token: str, outlet_id: int, data: Dict) -> APIResponse:
        """Lend this outlet some product: no driver, so the hand-off task stays
        in the pool, and the outlet's stage moves to `trial` server-side."""
        return await self._make_request(
            'POST', f'/api/v1/staff/sales/outlets/{outlet_id}/tryouts', token=token, data=data
        )

    async def sales_agent_stats(self, token: str, *, period: str = 'today') -> APIResponse:
        """The caller's own KPIs for ONE window.

        `period` is the whole query. The backend decides what "week" and
        "month" mean (local calendar days, `business_app/utils/
        local_windows.py`) and answers with the dates it used, so the bot
        never sends a range it computed itself -- and the card prints the
        window the answer names.
        """
        return await self._make_request(
            'GET', '/api/v1/staff/sales/me/stats', token=token, params={'period': period}
        )

    async def sales_my_earnings(self, token):
        """S1: the caller's own pay estimate, months under review, last statement, pipeline
        and penalties (compensation spec §5.4). No query: the token says whose."""
        return await self._make_request('GET', '/api/v1/staff/sales/me/earnings', token=token)

    async def sales_my_earnings_lines(self, token, *, month: str, page: int = 1):
        """S2: one page of a month's credited lines. `month` is "YYYY-MM", exactly as S1
        published it; the page size is the backend's (`EARNINGS_PAGE_SIZE`)."""
        return await self._make_request('GET', '/api/v1/staff/sales/me/earnings/lines', token=token,
                                        params={'month': month, 'page': page})

    async def sales_my_statements(self, token):
        """S3: the caller's own approved and paid statements, newest first, as many as the
        backend lists (`AGENT_STATEMENTS_SIZE`). No query: the token says whose."""
        return await self._make_request('GET', '/api/v1/staff/sales/me/statements', token=token)

    async def sales_my_statement(self, token, month: str):
        """S4: one approved or paid statement in full. `month` is "YYYY-MM", exactly as S1, S3 or
        the approval push's payload published it; any other month is refused with
        SALES_PAY_STATEMENT_NOT_AVAILABLE."""
        return await self._make_request('GET', f'/api/v1/staff/sales/me/statements/{month}', token=token)

    # --- Shared Operations ---

    async def get_products(self, token: str) -> APIResponse:
        """The product list of the operator's order and the driver's try-out picker: the route's whole page
        (`per_page` is its cap, 100), never its default 20, which cut a longer catalogue's tail."""
        return await self._make_request(
            'GET',
            '/api/v1/products/',
            token=token,
            params={'page': 1, 'per_page': 100},
        )

    async def get_user_addresses(self, token: str, user_id: int) -> APIResponse:
        """Get addresses for a specific user"""
        return await self._make_request(
            'GET',
            f'{config.business_api.operator_endpoint}/users/{user_id}/addresses',
            token=token
        )

    async def get_customer_cod_statement(self, token: str, customer_id: int) -> APIResponse:
        """Get COD statement for a customer in staff flows."""
        return await self._make_request(
            'GET',
            f'/api/v1/staff/customers/{customer_id}/cod-statement',
            token=token,
        )

    async def search_customers(
        self,
        token: str,
        query_text: str,
        *,
        search_type: str = 'phone',
        only_with_open_cod: bool = True,
    ) -> APIResponse:
        """Search customers for COD collection workflows."""
        return await self._make_request(
            'GET',
            '/api/v1/staff/customers/search',
            token=token,
            params={
                'q': query_text,
                'type': search_type,
                'only_with_open_cod': str(only_with_open_cod).lower(),
            },
        )

    async def get_cod_debtors(self, token: str, *, page: int = 1, per_page: int = 10) -> APIResponse:
        """List customers with outstanding COD debt (paginated)."""
        return await self._make_request(
            'GET',
            '/api/v1/staff/customers/with-open-cod',
            token=token,
            params={'page': page, 'per_page': per_page},
        )

    async def record_cash_collection(self, token: str, payload: Dict) -> APIResponse:
        """Record a COD cash collection event."""
        return await self._make_request(
            'POST',
            '/api/v1/staff/cash-collections',
            token=token,
            data=payload,
        )

    async def get_reconciliation_session(self, token: str) -> APIResponse:
        """Get the driver's open reconciliation session."""
        return await self._make_request(
            'GET',
            '/api/v1/staff/reconciliation/session',
            token=token,
        )

    async def submit_reconciliation_session(self, token: str, payload: Dict) -> APIResponse:
        """Submit the driver's reconciliation session."""
        return await self._make_request(
            'POST',
            '/api/v1/staff/reconciliation/session/submit',
            token=token,
            data=payload,
        )

    # --- Driver cash expenses ---

    async def get_expense_options(self, token: str) -> APIResponse:
        """The active trip and the most the driver may claim (his "Hand in now")."""
        return await self._make_request(
            'GET',
            '/api/v1/staff/expenses/options',
            token=token,
        )

    async def create_expense(self, token: str, payload: Dict) -> APIResponse:
        """Record a claim; a re-send with the same idempotency key replays the recorded one."""
        return await self._make_request(
            'POST',
            '/api/v1/staff/expenses',
            token=token,
            data=payload,
        )

    async def list_my_expenses(self, token: str) -> APIResponse:
        """The driver's waiting claims, his last decided ones and the active trip's figures."""
        return await self._make_request(
            'GET',
            '/api/v1/staff/expenses',
            token=token,
        )

    async def withdraw_expense(self, token: str, expense_id: int) -> APIResponse:
        """Take back a claim still waiting for a decision."""
        return await self._make_request(
            'POST',
            f'/api/v1/staff/expenses/{expense_id}/withdraw',
            token=token,
        )

    # --- Van stock (spec 2026-11-18 §6.13-§6.16) ---

    async def answer_stock_load(self, token: str, load_id: int, answer: str) -> APIResponse:
        """The driver's ✅ / ❌ on a load, return or correction pushed to him: `answer` is "correct" or "not_correct".

        The answer is `{load_id, answer, disputed_case_ids, on_board: [{product_name, quantity}]}`; a second answer
        is 409 `STOCK_ANSWER_STALE`.
        """
        return await self._make_request(
            "POST",
            f"/api/v1/staff/stock/loads/{load_id}/answer",
            token=token,
            data={"answer": answer},
        )

    async def answer_stock_count(self, token: str, count_id: int, answer: str) -> APIResponse:
        """The driver's ✅ / ❌ on an office or handover count of his van: `answer` is "agree" or "disagree". A second
        answer is 409 `STOCK_ANSWER_STALE`."""
        return await self._make_request(
            "POST",
            f"/api/v1/staff/stock/counts/{count_id}/answer",
            token=token,
            data={"answer": answer},
        )

    async def get_my_van_stock(self, token: str) -> APIResponse:
        """The driver's 🚚 screen (`GET /staff/stock/mine`): the van he delivers from or the reason he has none, who
        answers for it, its accessories, the last count, the cases waiting for his explanation, the transfers waiting
        for his count and whether he may give."""
        return await self._make_request("GET", "/api/v1/staff/stock/mine", token=token)

    async def explain_stock_case(self, token: str, case_id: int, text: str) -> APIResponse:
        """The driver's written explanation (✍️) of a case that names him; given once, a second one (or one on a
        decided case) is 409 `STOCK_ANSWER_STALE`."""
        return await self._make_request(
            "POST",
            f"/api/v1/staff/stock/cases/{case_id}/explanation",
            token=token,
            data={"text": text},
        )

    # --- Van-stock transfers between vans (spec 2026-11-18 §6.17) ---

    async def get_stock_transfer_recipients(self, token: str) -> APIResponse:
        """Who the 🚚 Give can go to: `{recipients: [{driver_id, name, vehicle_name}], hint}`, the drivers on every
        other active van; `hint` is set when there is nobody because only one van exists (he joins its trip)."""
        return await self._make_request("GET", "/api/v1/staff/stock/transfers/recipients", token=token)

    async def send_stock_transfer(self, token: str, receiver_id: int, lines: list) -> APIResponse:
        """The 🚚 Give's Send: `lines` is `[{product_id, quantity}]`, one per typed line of the `stock_send` picker.
        The answer is `{id, receiver_name, lines: [{product_id, name, quantity}], sent_at}`; 409
        `STOCK_TRANSFER_BLOCKED` with `details.block_code` refuses it."""
        return await self._make_request(
            "POST",
            "/api/v1/staff/stock/transfers",
            token=token,
            data={"receiver_id": receiver_id, "lines": lines},
        )

    async def get_pending_stock_transfers(self, token: str) -> APIResponse:
        """The van-stock transfers waiting: `{incoming: [{id, sender_name, products: [{product_id, name}], sent_at}],
        outgoing: [...]}`. The incoming rows never carry the sent numbers (the receiver counts blind)."""
        return await self._make_request("GET", "/api/v1/staff/stock/transfers/pending", token=token)

    async def answer_stock_transfer(
        self,
        token: str,
        transfer_id: int,
        *,
        lines: Optional[list] = None,
        reject: bool = False,
    ) -> APIResponse:
        """The receiver's blind count, `lines` (`[{product_id, counted}]`, one per product he was told of), or ❌
        Olmadim (`reject`). The answer is the outcome with both numbers; 409 `STOCK_ANSWER_STALE` once it is answered
        or cancelled."""
        data = {"reject": True} if reject else {"lines": lines}
        return await self._make_request(
            "POST",
            f"/api/v1/staff/stock/transfers/{transfer_id}/answer",
            token=token,
            data=data,
        )

    async def cancel_stock_transfer(self, token: str, transfer_id: int) -> APIResponse:
        """The sender takes back a van-stock transfer still waiting: the units return to his van. Empty body. The
        answer is the outcome; 409 `STOCK_ANSWER_STALE` once it is answered or cancelled."""
        return await self._make_request(
            "POST",
            f"/api/v1/staff/stock/transfers/{transfer_id}/cancel",
            token=token,
        )

    # --- Try-out Operations ---

    async def create_tryout(self, token: str, payload: Dict) -> APIResponse:
        return await self._make_request(
            'POST',
            '/api/v1/staff/tryouts',
            token=token,
            data=payload,
        )

    async def get_tryout_task_pool(self, token: str) -> APIResponse:
        return await self._make_request(
            'GET',
            '/api/v1/staff/tryout-tasks/pool',
            token=token,
        )

    async def accept_tryout_task(self, token: str, task_id: int) -> APIResponse:
        return await self._make_request(
            'POST',
            f'/api/v1/staff/tryout-tasks/{task_id}/accept',
            token=token,
        )

    async def get_active_tryout_tasks(self, token: str) -> APIResponse:
        return await self._make_request(
            'GET',
            '/api/v1/staff/tryout-tasks/active',
            token=token,
        )

    async def get_active_tryouts(self, token: str) -> APIResponse:
        return await self._make_request(
            'GET',
            '/api/v1/staff/tryouts/active',
            token=token,
        )

    async def get_tryout_details(self, token: str, tryout_id: int) -> APIResponse:
        return await self._make_request(
            'GET',
            f'/api/v1/staff/tryouts/{tryout_id}',
            token=token,
        )

    async def complete_tryout_handoff(self, token: str, task_id: int, payload: Dict = None) -> APIResponse:
        return await self._make_request(
            'POST',
            f'/api/v1/staff/tryout-tasks/{task_id}/complete-handoff',
            token=token,
            data=payload or {},
        )

    async def record_tryout_pickup(self, token: str, task_id: int, payload: Dict) -> APIResponse:
        return await self._make_request(
            'POST',
            f'/api/v1/staff/tryout-tasks/{task_id}/record-pickup',
            token=token,
            data=payload,
        )

    async def get_tryout_history(self, token: str) -> APIResponse:
        return await self._make_request(
            'GET',
            '/api/v1/staff/tryouts/history',
            token=token,
        )

    async def geocode_address(self, token: str, address: str,
                              hint_lat: float = None, hint_lon: float = None) -> APIResponse:
        """Place an address line on the map; mirrors the customer bot's wrapper.

        Both bots resolve a typed address through this one backend route
        (`telegram_bot/api_client.geocode_address`), so an operator and a
        customer typing the same street get the same pin — and the operator
        flow's delivery-zone check judges the same coordinate the customer's
        would. Handlers call this by name; the path lives here only.

        The hints are optional on purpose: omitted, the body carries the
        address alone, which is what the backend serializer expects (an
        explicit `hint_lat: null` is a different request).
        """
        data = {'address': address}
        if hint_lat is not None:
            data['hint_lat'] = hint_lat
        if hint_lon is not None:
            data['hint_lon'] = hint_lon
        return await self._make_request(
            'POST',
            '/api/v1/addresses/geocode',
            token=token,
            data=data,
        )

    async def reverse_geocode_address(self, token: str, latitude: float, longitude: float) -> APIResponse:
        return await self._make_request(
            'POST',
            '/api/v1/addresses/reverse-geocode',
            token=token,
            data={'latitude': latitude, 'longitude': longitude},
        )

    # --- Bottle Tracking ---

    async def get_customer_bottle_summary(self, token: str, customer_id: int) -> APIResponse:
        return await self._make_request(
            'GET',
            f'/api/v1/staff/bottles/customer/{customer_id}/summary',
            token=token,
        )

    async def get_customer_bottle_addresses(self, token: str, customer_id: int) -> APIResponse:
        return await self._make_request(
            'GET',
            f'/api/v1/staff/bottles/customer/{customer_id}/addresses',
            token=token,
        )

    async def record_bottle_collection(self, token: str, data: dict) -> APIResponse:
        return await self._make_request(
            'POST',
            '/api/v1/staff/bottles/collection',
            token=token,
            data=data,
        )

    async def create_bottle_fine(self, token: str, data: dict) -> APIResponse:
        return await self._make_request(
            'POST',
            '/api/v1/staff/bottles/fine',
            token=token,
            data=data,
        )

    # --- Bottle Session endpoints ---

    async def open_bottle_session(
        self,
        token: str,
        bottles_loaded: int = None,
        units: list = None,
        notes: str = None,
        *,
        lines: list = None,
        vehicle_id=_NOT_SENT,
        handover_lines: list = None,
    ) -> APIResponse:
        """Open the trip. `lines` is `[{'product_id', 'quantity'}]`, one per line of the load picker (spec
        2026-11-25 §6.4), and is the body (with `notes`) when given. Without it, the old body: `bottles_loaded` and
        `units` (one per product the load screen named; the key is left out when there is none to send).
        `vehicle_id` (spec 2026-11-18 §6.18) is sent whenever it is passed, None included (the driver chose no van);
        `handover_lines` (`[{'product_id', 'counted'}]`, the handover count) only when given."""
        if lines is not None:
            data = {'lines': lines}
        else:
            data = {'bottles_loaded': bottles_loaded}
            if units is not None:
                data['units'] = units
        if vehicle_id is not _NOT_SENT:
            data["vehicle_id"] = vehicle_id
        if handover_lines is not None:
            data["handover_lines"] = handover_lines
        if notes:
            data['notes'] = notes
        return await self._make_request('POST', '/api/v1/staff/bottles/session/open', token=token, data=data)

    async def get_bottle_load_screen(self, token: str) -> APIResponse:
        """The Load screen in one read: the lines the load picker lists, and the refusal when they may not open a trip."""
        return await self._make_request('GET', '/api/v1/staff/bottles/session/load-screen', token=token)

    async def get_current_bottle_session(self, token: str) -> APIResponse:
        return await self._make_request('GET', '/api/v1/staff/bottles/session/current', token=token)

    async def get_driver_hub(self, token: str) -> APIResponse:
        """The driver's trip buttons in one read (spec 2026-11-25 §16.5): their role on a trip (`owner`, `co_driver`,
        `none`), its session, the owner's name for a co-driver, the trip actions open to them, the transfers waiting
        for them, and whether they may add an expense now."""
        return await self._make_request('GET', '/api/v1/staff/driver/hub', token=token)

    async def close_bottle_session(
        self, token: str, bottles_returned: int = None, units_returned: list = None, notes: str = None, *,
        lines: list = None,
    ) -> APIResponse:
        """Close the trip. `lines` is `[{'product_id', 'quantity'}]`, one per asked line of the close picker, the
        returnable line's quantity being its full and empty bottles together (spec 2026-11-25 §16.1), and is the
        body with `notes`. Without it, the old body: `bottles_returned_to_warehouse` and `units_returned`, one per
        one-way line on the trip (the key is left out when the bot has none to send). The backend refuses a close
        that leaves an asked line out."""
        if lines is not None:
            data = {'lines': lines}
        else:
            data = {'bottles_returned_to_warehouse': bottles_returned}
            if units_returned is not None:
                data['units_returned'] = units_returned
        if notes:
            data['notes'] = notes
        return await self._make_request('POST', '/api/v1/staff/bottles/session/close', token=token, data=data)

    async def get_my_bottle_sessions(self, token: str, page: int = 1, per_page: int = 10) -> APIResponse:
        return await self._make_request(
            'GET', '/api/v1/staff/bottles/sessions', token=token,
            params={'page': page, 'per_page': per_page},
        )

    # --- Co-driver session membership endpoints ---

    async def get_joinable_bottle_sessions(self, token: str) -> APIResponse:
        return await self._make_request('GET', '/api/v1/staff/bottles/sessions/joinable', token=token)

    async def request_to_join_bottle_session(self, token: str, session_id: int) -> APIResponse:
        return await self._make_request(
            'POST', '/api/v1/staff/bottles/session/join-request', token=token, data={'session_id': session_id}
        )

    async def approve_join_request(self, token: str, session_id: int, requester_id: int) -> APIResponse:
        return await self._make_request(
            'POST', '/api/v1/staff/bottles/session/join-request/approve', token=token,
            data={'session_id': session_id, 'requester_id': requester_id},
        )

    async def decline_join_request(self, token: str, session_id: int, requester_id: int) -> APIResponse:
        return await self._make_request(
            'POST', '/api/v1/staff/bottles/session/join-request/decline', token=token,
            data={'session_id': session_id, 'requester_id': requester_id},
        )

    async def leave_bottle_session(self, token: str) -> APIResponse:
        return await self._make_request('POST', '/api/v1/staff/bottles/session/leave', token=token)

    async def get_current_session_membership(self, token: str) -> APIResponse:
        return await self._make_request('GET', '/api/v1/staff/bottles/session/membership', token=token)

    # --- Bottle Transfer endpoints ---

    async def get_pending_bottle_transfers(self, token: str) -> APIResponse:
        return await self._make_request('GET', '/api/v1/staff/bottles/transfers/pending', token=token)

    async def get_transfer_recipients(self, token: str) -> APIResponse:
        return await self._make_request('GET', '/api/v1/staff/bottles/transfers/recipients', token=token)

    async def initiate_bottle_transfer(
        self, token: str, receiver_driver_id: int, *,
        full_quantity: int = 0, empty_quantity: int = 0, send_all: bool = False, units: Optional[list] = None,
        lines: Optional[list] = None,
    ) -> APIResponse:
        """Hand full bottles, empties and one-way units to a colleague: the numbers, or `send_all` (spec 2026-11-09 T1).

        With `send_all` the backend sends whatever is on the truck when it books the transfer, so no numbers go
        with it. `lines` is `[{"product_id", "quantity"}]`, one per line of the send picker (spec 2026-11-25 §6.4,
        the returnable product's line being the full bottles), and is the body with `empty_quantity`. Without it, the
        old body: `full_quantity`, `empty_quantity` and `units` (one-way lines only, left out when None). The backend
        caps each number and refuses a total of 0.
        """
        data = {'receiver_driver_id': receiver_driver_id}
        if send_all:
            data['send_all'] = True
        elif lines is not None:
            data.update(lines=lines, empty_quantity=empty_quantity)
        else:
            data.update(full_quantity=full_quantity, empty_quantity=empty_quantity)
            if units is not None:
                data['units'] = units
        return await self._make_request('POST', '/api/v1/staff/bottles/transfers', token=token, data=data)

    async def confirm_bottle_transfer(
        self, token: str, transfer_id: int, *,
        confirmed_full: int = None, confirmed_empty: int = None, confirm_as_declared: bool = False,
        units: Optional[list] = None, lines: Optional[list] = None,
    ) -> APIResponse:
        """The receiver's count: `confirm_as_declared`, or the numbers they counted.

        `lines` is `[{"product_id", "quantity"}]`, one per asked line of the count picker (spec 2026-11-25 §6.4, the
        returnable product's line being the full bottles), and is the body with `confirmed_empty`. Without it, the
        old body: `confirmed_full`, `confirmed_empty` and `units` (one-way lines only, left out when None). The
        answer carries `admins_alerted`: True only when a disputed count's alert was accepted by the admins' Slack
        alerts channel.
        """
        if confirm_as_declared:
            data = {'confirm_as_declared': True}
        elif lines is not None:
            data = {'lines': lines, 'confirmed_empty': confirmed_empty}
        else:
            data = {'confirmed_full': confirmed_full, 'confirmed_empty': confirmed_empty}
            if units is not None:
                data['units'] = units
        return await self._make_request(
            'POST', f'/api/v1/staff/bottles/transfers/{transfer_id}/confirm', token=token, data=data
        )

    async def reject_bottle_transfer(self, token: str, transfer_id: int) -> APIResponse:
        """The receiver rejects a pending transfer: every line goes back to the sender's trip. Empty body.

        The answer is the rejected transfer (with `sender_name`) plus `sender_trip_was_closed`.
        """
        return await self._make_request(
            'POST', f'/api/v1/staff/bottles/transfers/{transfer_id}/reject', token=token
        )

    async def get_drivers_available_to_invite(self, token: str) -> APIResponse:
        return await self._make_request(
            'GET', '/api/v1/staff/bottles/sessions/available-drivers', token=token
        )

    async def invite_driver_to_session(self, token: str, member_driver_id: int) -> APIResponse:
        return await self._make_request(
            'POST', '/api/v1/staff/bottles/session/invite', token=token,
            data={'member_driver_id': member_driver_id},
        )


# Global API client instance
api_client = StaffAPIClient()
