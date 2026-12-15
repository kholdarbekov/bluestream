"""
JWT Token Management Service for Blue Stream Water Business Platform
"""

import logging
import redis
import json
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List, Mapping
from flask import current_app, request
from flask_jwt_extended import create_access_token, create_refresh_token, decode_token, get_jti
import jwt

from business_app.models.user import User
from shared.enums import UserRole
from shared.settings import get_setting
from shared.url_redaction import redact_url_credentials

logger = logging.getLogger(__name__)


def token_lifetime(key: str) -> timedelta:
    """`JWT_ACCESS_TOKEN_EXPIRES` or `JWT_REFRESH_TOKEN_EXPIRES` as a timedelta, read now.

    Both are Settings-page values (security group): the config classes hold whole seconds and so does an admin's
    override, so a saved lifetime applies to the next token minted. A timedelta (a test's monkeypatch) is taken as is.
    """
    value = current_app.config[key]
    return value if isinstance(value, timedelta) else timedelta(seconds=int(value))


def session_record_min_lifetime() -> timedelta:
    """How long a session's Redis record lives at the least: SESSION_RECORD_MIN_LIFETIME_DAYS (Settings > Security),
    read at each use. The record a refresh needs (`_validate_session`) and the session lists (GET /auth/sessions) keep
    a login this long, and the daily cleanup (`cleanup_expired_sessions`) deletes it once it is older than this and its
    refresh token has ended. A refresh token minted with a longer life (JWT_REFRESH_TOKEN_EXPIRES) keeps its record
    until its own exp, so neither value can end a login that already exists early."""
    return timedelta(days=get_setting("SESSION_RECORD_MIN_LIFETIME_DAYS"))


def _refresh_time_left(session: Mapping[str, Any]) -> timedelta:
    """How long the session's refresh token still lives, by the exp recorded at sign-in (`refresh_expires_at`); none
    for a record written before the exp was recorded."""
    expires_at = session.get("refresh_expires_at")
    if not expires_at:
        return timedelta(0)
    return max(datetime.fromisoformat(expires_at) - datetime.now(timezone.utc), timedelta(0))


class RefreshRefused(ValueError):
    """A routine refusal of the one refresh rule (`TokenService.refresh_access_token`): a revoked token or a
    session cut-off, an inactive or unknown account, an ended session, a token that is not a refresh token. It
    logs one INFO line; an unexpected failure keeps its traceback."""


class NotACustomerLogin(RefreshRefused):
    """The storefront renews a customer's login only (`TokenService.storefront_may_renew`). The admin UI signs in
    through the same `/auth/login`, so a staff login's cookies sit on the storefront's cookie domain: the
    storefront neither renews that login nor ends it."""


class TokenService:
    """Service for managing JWT tokens and sessions"""

    _instance = None
    _initialized = False

    def __new__(cls):
        """Singleton pattern to ensure only one instance exists"""
        if cls._instance is None:
            cls._instance = super(TokenService, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        # Only initialize once (singleton pattern)
        if TokenService._initialized:
            return

        # Initialize Redis connection for token blacklist and session management
        self.redis_client = None
        self.redis_available = False
        self._in_memory_blacklist = {}  # Changed to dict to store expiry times
        self._initialize_redis()

        TokenService._initialized = True

    def _initialize_redis(self):
        """Initialize Redis connection with proper fallback"""
        try:
            # Try to get Redis URL from Flask config first, then environment
            import os

            redis_url = None
            try:
                redis_url = current_app.config.get("REDIS_URL")
            except RuntimeError:
                # No application context available
                pass

            if not redis_url:
                redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

            self.redis_client = redis.from_url(redis_url, decode_responses=True)
            # Test connection
            self.redis_client.ping()
            self.redis_available = True
            # Only log on initial connection or reconnection
            if not hasattr(self, "_redis_connected"):
                logger.info(f"Redis connected successfully to {redact_url_credentials(redis_url)}")
                self._redis_connected = True
        except Exception as e:
            # Only log if this is first connection attempt or status changed
            if not hasattr(self, "_redis_connected") or self.redis_available:
                logger.warning(f"Redis not available, using in-memory blacklist: {redact_url_credentials(str(e))}")
            self.redis_available = False
            self.redis_client = None
            self._redis_connected = False

    @staticmethod
    def _normalize_user_lookup_id(user_id: Any) -> Any:
        """Normalize JWT subject values before using them in ORM lookups."""
        if isinstance(user_id, str):
            normalized = user_id.strip()
            if normalized.isdigit():
                return int(normalized)
            return normalized
        return user_id

    def generate_tokens(self, user: User, additional_claims: Optional[Dict] = None) -> Dict[str, Any]:
        """
        Generate access and refresh tokens for a user

        Args:
            user: User object
            additional_claims: Additional claims to include in the token

        Returns:
            Dictionary with access_token, refresh_token, and metadata
        """
        try:
            # Prepare additional claims
            claims = {
                "user_id": user.id,
                "email": user.email,
                "role": user.role.value if hasattr(user.role, "value") else user.role,
                "status": user.status.value if hasattr(user.status, "value") else user.status,
                "verified": user.is_verified,
                "platform": getattr(request, "platform", "web"),
                "ip": request.remote_addr,  # the customer (ProxyFix); X-Forwarded-For's leading entries are typed
                "user_agent": request.headers.get("User-Agent", ""),
                "issued_at": datetime.now(timezone.utc).isoformat(),
                "session_id": self._generate_session_id(user.id),
            }

            if additional_claims:
                claims.update(additional_claims)

            # Get token expiration times from configuration
            access_token_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
            refresh_token_expires = token_lifetime("JWT_REFRESH_TOKEN_EXPIRES")

            # Create tokens with configured expiration times
            access_token = create_access_token(
                identity=str(user.id), expires_delta=access_token_expires, additional_claims=claims
            )

            refresh_token = create_refresh_token(
                identity=str(user.id),
                expires_delta=refresh_token_expires,
                additional_claims={
                    "user_id": user.id,
                    "session_id": claims["session_id"],
                    "platform": claims["platform"],
                },
            )

            # Store session information
            refresh_exp = jwt.decode(refresh_token, options={"verify_signature": False})["exp"]
            self._store_session_info(
                user.id,
                claims["session_id"],
                {
                    "platform": claims["platform"],
                    "ip": claims["ip"],
                    "user_agent": claims["user_agent"],
                    "created_at": claims["issued_at"],
                    "refresh_expires_at": datetime.fromtimestamp(refresh_exp, timezone.utc).isoformat(),
                    "access_token_jti": get_jti(access_token),
                    "refresh_token_jti": get_jti(refresh_token),
                },
            )

            # Update user's last login
            user.last_login = datetime.now(timezone.utc)
            user.last_platform_activity = claims["platform"]

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "Bearer",
                "expires_in": int(access_token_expires.total_seconds()),
                "session_id": claims["session_id"],
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "role": user.role.value if hasattr(user.role, "value") else user.role,
                    "verified": user.is_verified,
                },
            }

        except Exception:
            logger.exception("Failed to generate tokens for user %s", user.id)
            raise

    @staticmethod
    def decode_refresh_token(refresh_token: str, csrf_value: Optional[str] = None) -> Dict[str, Any]:
        """The claims of a refresh token, as every refresh door reads them (this service and
        `AuthService.refresh_token`). `decode_token` checks the signature, the expiry and, given a CSRF value,
        the double-submit value, but never the token's type, so an access token handed in as a refresh token
        is refused here."""
        claims = decode_token(refresh_token, csrf_value=csrf_value)
        if claims.get("type") != "refresh":
            raise RefreshRefused("Not a refresh token")
        return claims

    @staticmethod
    def storefront_may_renew(user: User) -> bool:
        """The one rule for the storefront's renewals (customer page auth and `POST /auth/refresh-cookie`): a
        customer's login only. A customer-role user who is staff is not one: staff routes read their roles from
        the database, so a revived customer-role access token would still open them. Staff means either reading:
        the storefront's (`User.is_staff_user`, where a stored user type of individual or entity wins over
        `staff_roles`) or the staff gate's and staff login's (`StaffService._extract_staff_roles`, whatever the
        user type). Both are asked, so a user typed individual who holds staff roles is refused too."""
        from business_app.services.staff_service import StaffService  # lazy: it imports the session services

        return (
            getattr(user.role, "value", user.role) == UserRole.CUSTOMER.value
            and not user.is_staff_user
            and not StaffService._extract_staff_roles(user)
        )

    def refresh_access_token(
        self, refresh_token: str, csrf_value: Optional[str] = None, *, storefront: bool = False
    ) -> Dict[str, Any]:
        """
        Generate new access token using refresh token

        Args:
            refresh_token: Valid refresh token
            csrf_value: The browser's readable CSRF half of a refresh cookie, when the caller read one; the
                token's double-submit value must equal it (customer page auth, `page_auth._renewed_access_token`)
            storefront: The storefront is renewing (customer page auth, `POST /auth/refresh-cookie`): a login
                `storefront_may_renew` refuses raises `NotACustomerLogin` as soon as the token is read, before
                the revocation, account and session checks and before anything is minted

        Returns:
            Dictionary with new access_token and metadata

        Raises:
            RefreshRefused: a routine refusal (logged at INFO), `NotACustomerLogin` among them
        """
        from business_app.services.auth_service import may_sign_in  # lazy: AuthService imports TokenService
        from business_app.services.session_revocation_service import SessionRevocationService  # lazy: it imports us

        try:
            # Decode refresh token to get claims (and, given a CSRF value, check it against the token's)
            claims = self.decode_refresh_token(refresh_token, csrf_value=csrf_value)
            user_id = claims["sub"]
            lookup_user_id = self._normalize_user_lookup_id(user_id)
            session_id = claims.get("session_id")

            user = User.query.get(lookup_user_id)
            if storefront and user is not None and not self.storefront_may_renew(user):
                raise NotACustomerLogin(
                    f"the storefront renews customers only (role {getattr(user.role, 'value', user.role)})"
                )

            # decode_token checks no revocation: the one rule the blocklist loader applies
            if SessionRevocationService.is_revoked(claims):
                raise RefreshRefused("Refresh token is revoked")

            if not may_sign_in(user):
                raise RefreshRefused("User not found or inactive")

            # Validate session
            if not self._validate_session(lookup_user_id, session_id):
                raise RefreshRefused("Invalid session")

            # Get access token expiration from configuration
            access_token_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")

            # Generate new access token
            new_claims = {
                "user_id": user.id,
                "email": user.email,
                "role": user.role.value if hasattr(user.role, "value") else user.role,
                "status": user.status.value if hasattr(user.status, "value") else user.status,
                "verified": user.is_verified,
                "platform": claims.get("platform", "web"),
                "ip": request.remote_addr,
                "user_agent": request.headers.get("User-Agent", ""),
                "issued_at": datetime.now(timezone.utc).isoformat(),
                "session_id": session_id,
            }
            # Preserve staff context across refreshes for staff-bot tokens.
            if getattr(user, "staff_roles", None):
                new_claims["staff_roles"] = user.staff_roles

            access_token = create_access_token(
                identity=str(user.id), expires_delta=access_token_expires, additional_claims=new_claims
            )

            # Update session info
            self._update_session_info(
                lookup_user_id,
                session_id,
                {"last_refresh": datetime.now(timezone.utc).isoformat(), "access_token_jti": get_jti(access_token)},
            )

            return {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": int(access_token_expires.total_seconds()),
                "session_id": session_id,
            }

        except (RefreshRefused, jwt.ExpiredSignatureError) as refusal:
            logger.info("Token refresh refused: %s", refusal)
            raise
        except Exception:
            logger.exception("Failed to refresh token")
            raise

    def end_login(self, claims: Dict[str, Any]) -> None:
        """Log out the login a verified access or refresh token belongs to (`POST /auth/logout`).

        The token is blacklisted until it expires, which the one revocation rule
        (`SessionRevocationService.is_revoked`) refuses on every signed-in request and every refresh, and the
        login's session is removed, so its refresh token is refused by `refresh_access_token` too."""
        remaining = timedelta(seconds=max(int(claims["exp"] - datetime.now(timezone.utc).timestamp()), 1))
        self.blacklist_token(claims["jti"], expires_delta=remaining)
        session_id = claims.get("session_id")
        if session_id:
            self._remove_session_info(self._normalize_user_lookup_id(claims["sub"]), session_id)

    def end_cookie_logins(self, cookies: Mapping[str, str]) -> None:
        """`end_login` for each JWT cookie a browser sent whose signature and expiry check out (an expired or
        forged one has no login left to end): `POST /auth/logout` once the request proved a login, and the
        sign-out page `frontend.logout`."""
        for config_key in ("JWT_ACCESS_COOKIE_NAME", "JWT_REFRESH_COOKIE_NAME"):
            token = cookies.get(current_app.config[config_key])
            if not token:
                continue
            try:
                claims = decode_token(token)
            except Exception:  # noqa: BLE001 - expired, forged or garbage: nothing to end
                continue
            self.end_login(claims)

    def blacklist_token(
        self, token_jti: str, expires_delta: Optional[timedelta] = None, token: Optional[str] = None
    ) -> bool:
        """
        Add token to blacklist with proper TTL matching token expiration

        Args:
            token_jti: JTI (JWT ID) of the token to blacklist
            expires_delta: How long to keep token in blacklist (defaults to calculated expiry)
            token: The actual token to extract expiry from (optional)

        Returns:
            True if successfully blacklisted
        """
        try:
            # Calculate proper expiry time
            if expires_delta:
                expiry_seconds = int(expires_delta.total_seconds())
            elif token:
                # Extract expiry from token itself
                try:
                    claims = decode_token(token)
                    exp_timestamp = claims.get("exp")
                    if exp_timestamp:
                        now = datetime.now(timezone.utc)
                        exp_datetime = datetime.fromtimestamp(exp_timestamp, tz=timezone.utc)
                        remaining_time = exp_datetime - now
                        expiry_seconds = max(int(remaining_time.total_seconds()), 1)  # At least 1 second
                    else:
                        # Fallback to default access token expiry
                        default_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
                        expiry_seconds = int(default_expires.total_seconds())
                except Exception as e:
                    logger.warning(f"Could not extract token expiry, using default: {e}")
                    default_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
                    expiry_seconds = int(default_expires.total_seconds())
            else:
                # Default to access token expiry from config
                default_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
                expiry_seconds = int(default_expires.total_seconds())

            if self.redis_available:
                # Store in Redis with proper expiration
                return self.redis_client.setex(
                    f"blacklist:{token_jti}", expiry_seconds, datetime.now(timezone.utc).isoformat()
                )
            else:
                # Store in memory with expiry time (not persistent across restarts)
                expiry_time = datetime.now(timezone.utc) + timedelta(seconds=expiry_seconds)
                self._in_memory_blacklist[token_jti] = expiry_time
                return True

        except Exception:
            logger.exception("Failed to blacklist token %s", token_jti)
            return False

    def is_token_blacklisted(self, token_jti: str) -> bool:
        """
        Check if token is blacklisted

        Args:
            token_jti: JTI (JWT ID) of the token to check

        Returns:
            True if token is blacklisted
        """
        try:
            if self.redis_available:
                is_blacklisted = bool(self.redis_client.exists(f"blacklist:{token_jti}"))
                if is_blacklisted:
                    logger.debug(f"Token {token_jti} found in Redis blacklist")
                return is_blacklisted
            else:
                # Check in-memory blacklist with expiry
                if token_jti in self._in_memory_blacklist:
                    expiry_time = self._in_memory_blacklist[token_jti]
                    if datetime.now(timezone.utc) < expiry_time:
                        logger.debug(f"Token {token_jti} found in in-memory blacklist")
                        return True
                    else:
                        # Token has expired, remove it from blacklist
                        del self._in_memory_blacklist[token_jti]
                        return False
                return False

        except Exception:
            logger.exception("Failed to check blacklist for token %s", token_jti)
            # Fail open: return False to avoid authentication disruption
            # In stricter environments, you might want to fail closed (return True)
            return False

    def blacklist_token_by_string(self, token: str) -> bool:
        """
        Blacklist a token using the token string itself

        Args:
            token: The JWT token string to blacklist

        Returns:
            True if successfully blacklisted
        """
        try:
            # Decode token to get JTI
            claims = decode_token(token)
            token_jti = claims["jti"]

            # Blacklist with proper expiry extracted from token
            return self.blacklist_token(token_jti, token=token)

        except Exception:
            logger.exception("Failed to blacklist token by string")
            return False

    def revoke_user_tokens(self, user_id: int) -> bool:
        """
        Revoke all tokens for a user (password reset, merge, role change)

        Args:
            user_id: User ID

        Returns:
            True if successfully revoked
        """
        try:
            sessions = self.get_user_sessions(user_id)

            for session in sessions:
                # Blacklist access and refresh tokens for this session with proper expiry
                if "access_token_jti" in session:
                    # Use access token expiry for access token
                    access_expires = token_lifetime("JWT_ACCESS_TOKEN_EXPIRES")
                    self.blacklist_token(session["access_token_jti"], expires_delta=access_expires)

                if "refresh_token_jti" in session:
                    # Use refresh token expiry for refresh token
                    refresh_expires = token_lifetime("JWT_REFRESH_TOKEN_EXPIRES")
                    self.blacklist_token(session["refresh_token_jti"], expires_delta=refresh_expires)

                # Remove session info
                self._remove_session_info(user_id, session["session_id"])

            return True

        except Exception:
            logger.exception("Failed to revoke tokens for user %s", user_id)
            return False

    def validate_token_integrity(self, token: str) -> Dict[str, Any]:
        """
        Validate token integrity and return claims

        Args:
            token: JWT token to validate

        Returns:
            Dictionary with validation result and claims
        """
        from business_app.services.auth_service import may_sign_in  # lazy: AuthService imports TokenService
        from business_app.services.session_revocation_service import SessionRevocationService  # lazy: it imports us

        try:
            # Decode token
            claims = decode_token(token)
            user_id = claims["sub"]
            lookup_user_id = self._normalize_user_lookup_id(user_id)
            session_id = claims.get("session_id")

            # decode_token checks no revocation: the one rule the blocklist loader applies
            if SessionRevocationService.is_revoked(claims):
                return {"valid": False, "reason": "Token is revoked", "error_code": "TOKEN_BLACKLISTED"}

            # Check user status
            user = User.query.get(lookup_user_id)
            if not user:
                return {"valid": False, "reason": "User not found", "error_code": "USER_NOT_FOUND"}

            if not may_sign_in(user):
                return {"valid": False, "reason": "User account is not active", "error_code": "USER_INACTIVE"}

            # Validate session if session_id is present
            if session_id and not self._validate_session(lookup_user_id, session_id):
                return {"valid": False, "reason": "Invalid session", "error_code": "INVALID_SESSION"}

            return {"valid": True, "claims": claims, "user": user}

        except jwt.ExpiredSignatureError:
            return {"valid": False, "reason": "Token has expired", "error_code": "TOKEN_EXPIRED"}
        except jwt.InvalidTokenError as e:
            return {"valid": False, "reason": f"Invalid token: {str(e)}", "error_code": "TOKEN_INVALID"}
        except Exception:
            logger.exception("Token validation error")
            return {"valid": False, "reason": "Token validation failed", "error_code": "VALIDATION_FAILED"}

    def get_user_sessions(self, user_id: int) -> List[Dict[str, Any]]:
        """
        Get all active sessions for a user

        Args:
            user_id: User ID

        Returns:
            List of session dictionaries
        """
        try:
            if not self.redis_available:
                return []

            pattern = f"session:{user_id}:*"
            session_keys = self.redis_client.keys(pattern)

            sessions = []
            for key in session_keys:
                session_data = self.redis_client.get(key)
                if session_data:
                    session = json.loads(session_data)
                    session["session_id"] = key.split(":")[-1]
                    sessions.append(session)

            return sorted(sessions, key=lambda x: x.get("created_at", ""), reverse=True)

        except Exception:
            logger.exception("Failed to get sessions for user %s", user_id)
            return []

    def cleanup_expired_sessions(self) -> int:
        """
        Clean up expired sessions and blacklisted tokens

        Returns:
            Number of cleaned up items
        """
        cleaned_count = 0

        try:
            # Clean up expired in-memory blacklist entries
            if not self.redis_available:
                now = datetime.now(timezone.utc)
                expired_tokens = [
                    token_jti for token_jti, expiry_time in self._in_memory_blacklist.items() if now >= expiry_time
                ]
                for token_jti in expired_tokens:
                    del self._in_memory_blacklist[token_jti]
                    cleaned_count += 1

                logger.info(f"Cleaned up {cleaned_count} expired in-memory blacklist entries")
                return cleaned_count

            # Clean up expired blacklist entries (Redis handles this automatically with TTL)
            # Clean up expired sessions
            pattern = "session:*"
            session_keys = self.redis_client.keys(pattern)

            for key in session_keys:
                session_data = self.redis_client.get(key)
                if session_data:
                    session = json.loads(session_data)
                    created_at = datetime.fromisoformat(session.get("created_at", ""))

                    # Older than the record's least life, and its refresh token has ended
                    age = datetime.now(timezone.utc) - created_at
                    if age > session_record_min_lifetime() and _refresh_time_left(session) == timedelta(0):
                        self.redis_client.delete(key)
                        cleaned_count += 1

            logger.info(f"Cleaned up {cleaned_count} expired sessions")
            return cleaned_count

        except Exception:
            logger.exception("Failed to cleanup expired sessions")
            return 0

    def _generate_session_id(self, user_id: int) -> str:
        """Generate unique session ID"""
        import uuid

        return f"{user_id}_{uuid.uuid4().hex[:16]}"

    @staticmethod
    def _session_record_ttl(session: Mapping[str, Any]) -> int:
        """Seconds a session's Redis record lives from now: `session_record_min_lifetime()`, or until its refresh
        token's own exp when that is later, so the record a refresh needs (`_validate_session`) never ends before it."""
        return int(max(session_record_min_lifetime(), _refresh_time_left(session)).total_seconds())

    def _store_session_info(self, user_id: int, session_id: str, session_data: Dict) -> bool:
        """Store session information"""
        try:
            if not self.redis_available:
                return True

            key = f"session:{user_id}:{session_id.split('_')[-1]}"
            return self.redis_client.setex(key, self._session_record_ttl(session_data), json.dumps(session_data))
        except Exception as e:
            logger.warning(f"Failed to store session info: {e}")
            # Don't fail registration due to session storage issues
            return True

    def _update_session_info(self, user_id: int, session_id: str, updates: Dict) -> bool:
        """Update existing session information"""
        try:
            if not self.redis_available:
                return True

            key = f"session:{user_id}:{session_id.split('_')[-1]}"
            existing_data = self.redis_client.get(key)

            if existing_data:
                session_data = json.loads(existing_data)
                session_data.update(updates)
                return self.redis_client.setex(key, self._session_record_ttl(session_data), json.dumps(session_data))

            return False
        except Exception:
            logger.exception("Failed to update session info")
            return False

    def _validate_session(self, user_id: int, session_id: str) -> bool:
        """Validate if session exists and is active"""
        try:
            if not self.redis_available:
                return True  # Skip validation if Redis unavailable

            key = f"session:{user_id}:{session_id.split('_')[-1]}"
            return self.redis_client.exists(key)
        except Exception:
            logger.exception("Failed to validate session")
            return False

    def _remove_session_info(self, user_id: int, session_id: str) -> bool:
        """Remove session information"""
        try:
            if not self.redis_available:
                return True

            key = f"session:{user_id}:{session_id.split('_')[-1]}"
            return self.redis_client.delete(key) > 0
        except Exception:
            logger.exception("Failed to remove session info")
            return False
