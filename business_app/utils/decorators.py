"""
Custom decorators for the Water Business Platform
"""

import json
import hmac
import hashlib
from functools import wraps
from flask import request, jsonify, g, current_app
from flask_jwt_extended import verify_jwt_in_request, get_jwt_identity, get_jwt
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple, Union
import redis

from .exceptions import UnauthorizedError, ForbiddenError, RateLimitError, NotFoundError
from shared.enums import UserRole, UserStatus
from shared.settings import REGISTRY, get_setting

# Re-export `require_admin` so `business_app.api.bot` (and others) can import
# all auth guards from a single hub. Enforced by
# tests/unit/test_structure_boundary_regressions.py.
from .rbac import require_admin  # noqa: F401

if TYPE_CHECKING:
    from business_app.models.user import User


def require_auth(f):
    """Require valid JWT token"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        try:
            verify_jwt_in_request()
            g.current_user_id = get_jwt_identity()
            return f(*args, **kwargs)
        except Exception:
            raise UnauthorizedError("Authentication required")

    return decorated_function


def require_roles(allowed_roles: List[UserRole]):
    """Require specific user roles"""

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            verify_jwt_in_request()
            claims = get_jwt()
            user_role = claims.get("role")

            if not user_role or UserRole(user_role) not in allowed_roles:
                raise ForbiddenError("Insufficient permissions")

            g.current_user_id = get_jwt_identity()
            g.current_user_role = UserRole(user_role)
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def admin_required(f):
    """Require admin role"""
    return require_roles([UserRole.ADMIN])(f)


def super_admin_required(f):
    """Require admin role with additional validation"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        verify_jwt_in_request()
        claims = get_jwt()
        user_role = claims.get("role")
        user_id = get_jwt_identity()

        if not user_role or UserRole(user_role) != UserRole.ADMIN:
            raise ForbiddenError("Super admin access required")

        # Additional validation for super admin operations
        from business_app.models.user import User

        user = User.query.get(user_id)
        status_value = user.status.value if user and hasattr(user.status, "value") else (user.status if user else None)
        if not user or not user.is_admin or status_value != UserStatus.ACTIVE.value:
            raise ForbiddenError("Active admin account required")

        g.current_user_id = user_id
        g.current_user_role = UserRole(user_role)
        g.current_user = user
        return f(*args, **kwargs)

    return decorated_function


def has_manager_or_higher_claim() -> bool:
    """True when the verified JWT's role claim is manager or admin. The claim half of `manager_or_higher_required`,
    for a handler that serves staff and tells managers more (the decorator still checks the account row)."""
    role = get_jwt().get("role")
    return role in (UserRole.ADMIN.value, UserRole.MANAGER.value)


def manager_or_higher_required(f):
    """Require manager or higher role with additional safety checks"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        verify_jwt_in_request()
        claims = get_jwt()
        user_role = claims.get("role")
        user_id = get_jwt_identity()

        current_app.logger.info(f"user {user_id}: JWT claims {claims}")

        try:
            role_enum = UserRole(user_role)
        except (ValueError, TypeError):
            raise ForbiddenError("Invalid user role")

        if not has_manager_or_higher_claim():
            raise ForbiddenError("Manager or admin access required")

        # Additional validation
        from business_app.models.user import User

        user = User.query.get(user_id)
        status_value = user.status.value if user and hasattr(user.status, "value") else (user.status if user else None)
        if not user or status_value != UserStatus.ACTIVE.value:
            raise ForbiddenError("Active account required")

        # Check if user still has the claimed role
        role_value = user.role.value if hasattr(user.role, "value") else user.role
        if role_value != role_enum.value:
            current_app.logger.warning(f"Role mismatch for user {user_id}: JWT claims {user_role}, DB has {role_value}")
            raise ForbiddenError("Role validation failed")

        g.current_user_id = user_id
        g.current_user_role = role_enum.value
        g.current_user = user
        return f(*args, **kwargs)

    return decorated_function


def staff_or_higher_required(f):
    """Require staff or higher role with validation"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        verify_jwt_in_request()
        claims = get_jwt()
        user_role = claims.get("role")
        user_id = get_jwt_identity()

        current_app.logger.info(f"user {user_id}: JWT claims {claims}")

        try:
            role_enum = UserRole(user_role)
        except (ValueError, TypeError):
            raise ForbiddenError("Invalid user role")

        if role_enum.value not in [UserRole.ADMIN.value, UserRole.MANAGER.value, UserRole.OPERATOR.value]:
            raise ForbiddenError("Staff access required")

        # Additional validation
        from business_app.models.user import User

        user = User.query.get(user_id)
        status_value = user.status.value if user and hasattr(user.status, "value") else (user.status if user else None)
        if not user or status_value != UserStatus.ACTIVE.value:
            raise ForbiddenError("Active account required")

        # Check if user still has the claimed role
        role_value = user.role.value if hasattr(user.role, "value") else user.role
        if role_value != role_enum.value:
            current_app.logger.warning(f"Role mismatch for user {user_id}: JWT claims {user_role}, DB has {role_value}")
            raise ForbiddenError("Role validation failed")

        g.current_user_id = user_id
        g.current_user_role = role_enum.value
        g.current_user = user
        return f(*args, **kwargs)

    return decorated_function


def admin_role_permissions(role_value: str) -> Tuple[str, ...]:
    """The permission names an admin-panel role holds. Any other role holds none.

    "edit_collected_cash", "edit_order_payment_method", "return_customer_prepayment" and
    "cancel_announced_price_change" are
    intentionally Admin-only: they are not granted to MANAGER/OPERATOR, so only the ADMIN "all"
    wildcard satisfies them.

    "review_driver_expenses" (`DRIVER_EXPENSE_REVIEW_PERMISSIONS`) is held by MANAGER and, through
    "all", by ADMIN; OPERATOR does not hold it.
    """
    # This would integrate with a permission system; for now, basic role-based checks.
    if role_value == UserRole.ADMIN.value:
        return ("all",)  # Admin has all permissions
    if role_value == UserRole.MANAGER.value:
        return (
            "view_users",
            "manage_orders",
            "view_reports",
            "manage_products",
            "view_analytics",
            "review_driver_expenses",
        )
    if role_value == UserRole.OPERATOR.value:
        return ("view_orders", "update_orders", "view_products")
    return ()


def _grants(perms: Sequence[str], required_permissions: Sequence[str]) -> bool:
    """The one grant test: the wildcard `all`, or any required permission held."""
    return "all" in perms or any(p in perms for p in required_permissions)


def has_admin_permission(user: Optional["User"], required_permissions: Sequence[str]) -> bool:
    """Whether an ACTIVE `user` holds any of `required_permissions` (the decorator's own test).

    The metadata that draws an admin button asks here, so the button and the route behind it
    cannot disagree. A missing user or a non-active status holds nothing.
    """
    if user is None:
        return False
    role_value = user.role.value if hasattr(user.role, "value") else user.role
    status_value = user.status.value if hasattr(user.status, "value") else user.status
    if status_value != UserStatus.ACTIVE.value:
        return False
    perms = admin_role_permissions(role_value)
    return _grants(perms, required_permissions)


def validate_admin_action(required_permissions: List[str] = None):
    """Validate admin action with specific permissions"""

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            verify_jwt_in_request()
            user_id = get_jwt_identity()

            from business_app.models.user import User

            user = User.query.get(user_id)
            if not user:
                raise ForbiddenError("User not found")

            # Extract role and status values for comparison
            role_value = user.role.value if hasattr(user.role, "value") else user.role
            status_value = user.status.value if hasattr(user.status, "value") else user.status

            # Check if user has admin privileges
            if role_value not in [UserRole.ADMIN.value, UserRole.MANAGER.value, UserRole.OPERATOR.value]:
                raise ForbiddenError("Administrative access required")

            # Check account status
            if status_value != UserStatus.ACTIVE.value:
                raise ForbiddenError("Account suspended or inactive")

            # Check specific permissions if provided
            if required_permissions:
                user_permissions = admin_role_permissions(role_value)

                # Check if user has required permissions
                if not _grants(user_permissions, required_permissions):
                    current_app.logger.warning(
                        f"Permission denied for user {user_id} ({user.role}). "
                        f"Required: {required_permissions}, Has: {user_permissions}"
                    )
                    raise ForbiddenError("Insufficient permissions for this action")

            g.current_user_id = user_id
            g.current_user_role = user.role
            g.current_user = user
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def manager_or_admin_required(f):
    """Require manager or admin role"""
    return require_roles([UserRole.ADMIN, UserRole.MANAGER])(f)


def staff_required(f):
    """Require staff role (admin, manager, or operator)"""
    return require_roles([UserRole.ADMIN, UserRole.MANAGER, UserRole.OPERATOR])(f)


def require_staff_roles(*required_roles: str):
    """Require active staff account with at least one of the required staff roles."""

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            current_user_id = get_jwt_identity()
            from business_app.models.user import User
            from business_app.services.staff_service import StaffService

            user = User.query.get(current_user_id)
            if not user:
                raise NotFoundError("User not found", error_code="STAFF_USER_NOT_FOUND")

            status_value = user.status.value if hasattr(user.status, "value") else user.status
            if status_value != UserStatus.ACTIVE.value:
                raise ForbiddenError("Staff account is not active", error_code="STAFF_ACCOUNT_INACTIVE")

            staff_roles = StaffService._extract_staff_roles(user)
            if required_roles and not any(role in staff_roles for role in required_roles):
                raise ForbiddenError("User does not have a staff role", error_code="STAFF_NO_ROLE")

            # Block staff an admin has deactivated (DeliveryPerson.is_active / SalesAgentProfile.is_active).
            StaffService.assert_staff_active(user)

            g.current_user_id = current_user_id
            g.current_user = user
            g.current_staff_roles = staff_roles
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def verify_webhook_signature(
    header_name: str = "X-Bot-Webhook-Signature",
    secret_config_key: str = "BOT_WEBHOOK_SECRET",
):
    """Verify HMAC-SHA256 webhook signature for internal bot webhooks."""

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            signature = request.headers.get(header_name)
            if not signature:
                current_app.logger.warning("Webhook called without signature")
                return jsonify({"success": False, "message": "Missing webhook signature"}), 401

            webhook_secret = current_app.config.get(secret_config_key)
            if not webhook_secret:
                current_app.logger.error("%s not configured", secret_config_key)
                return jsonify({"success": False, "message": "Webhook not properly configured"}), 500

            body = request.get_data()
            expected_signature = hmac.new(str(webhook_secret).encode("utf-8"), body, hashlib.sha256).hexdigest()

            if not hmac.compare_digest(signature, expected_signature):
                current_app.logger.warning(
                    "Invalid webhook signature from %s",
                    request.remote_addr,
                )
                return jsonify({"success": False, "message": "Invalid signature"}), 401

            return f(*args, **kwargs)

        return decorated_function

    return decorator


def count_in_window(redis_client, key: str, window_seconds: int, *, sliding: bool = False) -> Tuple[int, int]:
    """Count one hit on the counter `key`; return (hits in this window, seconds until it ends).

    The counting rule of the request rate limiters here (`rate_limit`, `rate_limit_by_telegram_id`) and of the payment
    webhooks' per-provider limit, and, with `sliding`, of the wrong-password counters of sign-in and the wrong-code
    counter of phone sign-up (`AuthService`). Not the only one: the Telegram sign-in and Google Routes counters (INCR +
    `EXPIRE NX`) and the card-code attempts (`CardTokenService`, INCR + EXPIRE) each run their own in one MULTI, which
    is equally safe.

    Fixed window (the default): INCR and TTL run in one MULTI, so concurrent hits never read a stale count, and the key
    gets its window when INCR created it (count 1) or when it has no expiry (TTL -1). The second case heals a counter
    left without one (a worker that died between INCR and EXPIRE, or the old GET-then-INCR race), which would otherwise
    never reset and, once past its limit, refuse for good. Hits past the limit are counted too; the window still ends
    when it began to.

    `sliding`: every hit restarts the window, so the count runs out only `window_seconds` after the LAST hit. The
    attempt counters need that: the lock set at the limit lasts the same `window_seconds`, so the count never runs out
    before it (the sign-in lock is honoured only while its count is at the limit). INCR and EXPIRE run in one MULTI,
    so no worker can die between them, and a counter left without an expiry gets one at its next hit.

    Redis errors propagate: the caller decides whether to fail open.
    """
    pipe = redis_client.pipeline()
    pipe.incr(key)
    if sliding:
        pipe.expire(key, window_seconds)
        count, _ = pipe.execute()
        return count, window_seconds
    pipe.ttl(key)
    count, ttl = pipe.execute()
    if count == 1 or ttl == -1:
        redis_client.expire(key, window_seconds)
        ttl = window_seconds
    return count, ttl


def _count_request(
    name: str,
    identifier: str,
    identifier_type: str,
    max_requests: int,
    window_seconds: int,
    details: Optional[dict] = None,
) -> None:
    """Count one request in the fixed window `rate_limit:<name>:<identifier>`; raise RateLimitError past max_requests.

    Counts with `count_in_window`. Every refusal logs one line with the kind of key, never the key itself (an
    address, an account or a Telegram id). Fails open: if Redis is down, the request is allowed.
    """
    key = f"rate_limit:{name}:{identifier}"
    try:
        count, ttl = count_in_window(redis.from_url(current_app.config["REDIS_URL"]), key, window_seconds)
    except redis.RedisError as e:
        current_app.logger.warning(f"Redis unavailable for rate limiting: {e}")
        return

    if count > max_requests:
        current_app.logger.warning(
            "Rate limit refused %s (per %s): limit %d per %ds, retry after %ds",
            name,
            identifier_type,
            max_requests,
            window_seconds,
            ttl,
        )
        raise RateLimitError(
            f"Rate limit exceeded. Try again in {ttl} seconds.",
            details={"retry_after": ttl, "limit": max_requests, **(details or {})},
        )


RateLimitNumber = Union[int, str]


def _limit_number(value: RateLimitNumber) -> int:
    """A `rate_limit` number: the int itself, or the admin's setting of that name read now (spec 2026-12-13 §4)."""
    if isinstance(value, str):
        return int(get_setting(value))
    return value


def _check_limit_numbers(*values: RateLimitNumber) -> None:
    """An unregistered setting name fails at decoration time (import), not on the first request."""
    for value in values:
        if isinstance(value, str):
            REGISTRY[value]  # noqa: B018 - the KeyError names the typo


def rate_limit(max_requests: RateLimitNumber, window_seconds: RateLimitNumber, per: str = "ip"):
    """Rate limiting decorator.

    `max_requests` / `window_seconds` are numbers, or the names of int settings read on every request, so a
    Settings-page change applies to the next request: `@rate_limit("LOGIN_MAX_ATTEMPTS", "LOGIN_WINDOW_SECONDS")`.
    """
    _check_limit_numbers(max_requests, window_seconds)

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # Get identifier based on 'per' parameter
            identifier, identifier_type = request.remote_addr, "ip"
            if per == "user":
                try:
                    verify_jwt_in_request()
                    identifier, identifier_type = get_jwt_identity(), "user"
                except Exception:
                    pass

            _count_request(
                f.__name__, identifier, identifier_type, _limit_number(max_requests), _limit_number(window_seconds)
            )
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def rate_limit_by_telegram_id(max_requests: RateLimitNumber, window_seconds: RateLimitNumber):
    """
    Rate limiting decorator for telegram-login endpoint.

    Rate limits by telegram_id from request body instead of IP address,
    giving each Telegram user their own rate limit bucket.

    Args:
        max_requests: Maximum requests allowed per user (or an int setting's name, read per request)
        window_seconds: Time window in seconds (or an int setting's name, read per request)
    """
    _check_limit_numbers(max_requests, window_seconds)

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            # Extract telegram_id from request body
            data = request.get_json(silent=True) or {}
            telegram_id = data.get("telegram_id")

            if telegram_id:
                # Use telegram_id as identifier for per-user rate limiting
                identifier, identifier_type = f"telegram:{telegram_id}", "telegram"
            else:
                # Fall back to IP if no telegram_id provided
                identifier, identifier_type = f"ip:{request.remote_addr}", "ip"

            _count_request(
                f.__name__,
                identifier,
                identifier_type,
                _limit_number(max_requests),
                _limit_number(window_seconds),
                details={"identifier_type": "telegram_id" if telegram_id else "ip"},
            )
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def cache_response(ttl_setting: str, key_prefix: str = None):
    """Cache a JSON response in Redis, keyed on the language, for the seconds the int setting `ttl_setting` says.

        @cache_response("API_CACHE_BLOG_POST_SECONDS")

    The lifetime is read on every request (spec 2026-12-13 §4), so a Settings-page change applies to the next response
    cached; 0 turns the cache off for the route (nothing is read or written). An unregistered key fails here, at
    import, not on the first request.
    """
    REGISTRY[ttl_setting]  # noqa: B018 - the KeyError names the typo

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            timeout = int(get_setting(ttl_setting))
            if timeout <= 0:
                return f(*args, **kwargs)

            # Generate cache key from request path and query params
            from urllib.parse import urlencode

            query_string = urlencode(sorted(request.args.items()))

            # CRITICAL: Include language in cache key to prevent serving wrong language
            # Priority: URL param > g.language > session > default
            # Use improved helper to consistently detect language including Accept-Language header support
            from .helpers import get_current_language

            language = get_current_language()

            if key_prefix:
                cache_key = f"{key_prefix}:{language}:{request.path}:{query_string}:{hash(str(args) + str(kwargs))}"
            else:
                cache_key = f"response:{language}:{request.path}:{query_string}:{hash(str(args) + str(kwargs))}"

            current_app.logger.debug(f"[CACHE-RESPONSE] cache_key={cache_key}, lang={language}")

            try:
                redis_client = redis.from_url(current_app.config["REDIS_URL"])

                # Try to get from cache
                cached_response = redis_client.get(cache_key)
                if cached_response:
                    current_app.logger.debug(f"[CACHE-RESPONSE] HIT: {cache_key}")
                    cached_data = json.loads(cached_response)
                    response = jsonify(cached_data["data"])
                    response.status_code = cached_data["status_code"]
                    return response

                current_app.logger.debug(f"[CACHE-RESPONSE] MISS: {cache_key}")

                # Execute function and cache response
                result = f(*args, **kwargs)

                # Extract response data and status code
                if isinstance(result, tuple) and len(result) == 2:
                    # (response, status_code) tuple from jsonify()
                    response_obj, status_code = result
                    if hasattr(response_obj, "get_json"):
                        # Flask Response object
                        response_data = {"data": response_obj.get_json(), "status_code": status_code}
                    else:
                        # Plain dict response
                        response_data = {"data": response_obj, "status_code": status_code}
                elif hasattr(result, "get_json") and hasattr(result, "status_code"):
                    # Flask Response object without tuple
                    response_data = {"data": result.get_json(), "status_code": result.status_code}
                else:
                    # Plain response dict
                    response_data = {"data": result, "status_code": 200}

                redis_client.setex(cache_key, timeout, json.dumps(response_data, default=str))
                return result

            except (redis.RedisError, TypeError, ValueError):
                # If caching fails, just return the result
                return f(*args, **kwargs)

        return decorated_function

    return decorator


def invalidate_cache(pattern: str):
    """
    Invalidate cached data matching a pattern.

    Args:
        pattern: Cache key pattern to invalidate (e.g., 'loyalty:tiers', 'response:*:/api/v1/loyalty/tiers*')

    Usage:
        invalidate_cache('loyalty:tiers')  # Exact key
        invalidate_cache('response:*:/api/v1/loyalty/tiers*')  # Pattern with wildcards
    """
    try:
        redis_client = redis.from_url(current_app.config["REDIS_URL"])

        # Find all keys matching the pattern
        if "*" in pattern:
            # Pattern-based deletion
            keys = redis_client.keys(pattern)
            if keys:
                deleted = redis_client.delete(*keys)
                current_app.logger.info(f"[CACHE-INVALIDATE] Deleted {deleted} keys matching pattern: {pattern}")
            else:
                current_app.logger.debug(f"[CACHE-INVALIDATE] No keys found matching pattern: {pattern}")
        else:
            # Exact key deletion
            deleted = redis_client.delete(pattern)
            if deleted:
                current_app.logger.info(f"[CACHE-INVALIDATE] Deleted key: {pattern}")
            else:
                current_app.logger.debug(f"[CACHE-INVALIDATE] Key not found: {pattern}")

        # Also invalidate related response cache keys for API endpoints
        if "loyalty:tiers" in pattern:
            # Invalidate all cached /api/v1/loyalty/tiers responses (all languages)
            tier_response_keys = redis_client.keys("response:*:/api/v1/loyalty/tiers*")
            if tier_response_keys:
                redis_client.delete(*tier_response_keys)
                current_app.logger.info(
                    f"[CACHE-INVALIDATE] Deleted {len(tier_response_keys)} tier API response cache keys"
                )

    except redis.RedisError as e:
        current_app.logger.warning(f"[CACHE-INVALIDATE] Redis error: {e}")
    except Exception as e:
        current_app.logger.error(f"[CACHE-INVALIDATE] Unexpected error: {e}")


def log_request(f):
    """Log request details"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        current_app.logger.info(
            f"Request: {request.method} {request.path} "
            f"from {request.remote_addr} "
            f"User-Agent: {request.headers.get('User-Agent', 'Unknown')}"
        )
        return f(*args, **kwargs)

    return decorated_function


def validate_json(required_fields: List[str] = None):
    """Validate JSON request data"""

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not request.is_json:
                return jsonify({"error": "Content-Type must be application/json"}), 400

            data = request.get_json()
            if not data:
                return jsonify({"error": "Invalid JSON data"}), 400

            if required_fields:
                missing_fields = [field for field in required_fields if field not in data]
                if missing_fields:
                    return jsonify({"error": "Missing required fields", "missing_fields": missing_fields}), 400

            g.json_data = data
            return f(*args, **kwargs)

        return decorated_function

    return decorator


def handle_exceptions(f):
    """Handle exceptions and return JSON response - DEPRECATED: Use handle_api_exception instead"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Import the new error handler
        from .error_handlers import handle_api_exception

        # Apply the new error handler
        return handle_api_exception(f)(*args, **kwargs)

    return decorated_function


def require_loyalty_eligible(f):
    """Block users not eligible for the loyalty program. Apply AFTER @jwt_required()."""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        from flask_jwt_extended import get_jwt_identity
        from business_app.models.user import User
        from business_app.services.loyalty_service import LoyaltyService
        from business_app.utils.api_responses import error_response
        from business_app.utils.translations import get_translation

        user = User.query.get(get_jwt_identity())
        if not LoyaltyService.is_user_loyalty_eligible(user):
            return error_response(
                get_translation("api.loyalty.error.not_eligible"),
                status_code=403,
                data={"code": "loyalty_not_available"},
            )
        return f(*args, **kwargs)

    return decorated_function
