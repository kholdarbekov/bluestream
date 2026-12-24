"""
Business App Package
Water delivery business management system
"""

import os
from datetime import datetime, UTC
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from sqlalchemy import text
from flask import Flask, jsonify, request, g, session, redirect
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_jwt_extended import JWTManager, verify_jwt_in_request, get_jwt_identity
from flask_cors import CORS
from flask_limiter import Limiter
from flask_caching import Cache
from flask_limiter.util import get_remote_address
import redis
from flasgger import Swagger
import click
from business_app.config import get_config
from business_app.config.settings_overlay import SettingsAwareFlask, make_override_loader
from business_app.utils.rate_limiting import get_ip_address, setting_limit
from shared.settings import set_loader as set_settings_loader
from business_app.utils.template_helpers import (
    register_asset_globals,
    register_multilingual_filters,
    register_multilingual_globals,
)

# ARCH-013: A SQLAlchemy MetaData naming convention lives in
# ``business_app/utils/db_naming.py`` (`NAMING_CONVENTION`). It is intentionally
# NOT installed here — see that module's docstring for the prod-DB rename
# blocker. Until that lands, going forward every new migration must pass an
# explicit ``name=`` to ``ForeignKeyConstraint`` / ``op.create_foreign_key`` /
# ``UniqueConstraint`` etc. so ``downgrade()`` can issue ``DROP CONSTRAINT``.
db = SQLAlchemy()
migrate = Migrate()
jwt = JWTManager()
cors = CORS()
# The fallback limit of every route without a Flask-Limiter limit of its own: the admin's RATELIMIT_DEFAULT, read per
# request (Flask-Limiter would read the RATELIMIT_DEFAULT config key once, at init_app; constructor limits win over it).
limiter = Limiter(key_func=get_remote_address, default_limits=[setting_limit("RATELIMIT_DEFAULT")])
cache = Cache()
redis_client = redis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))


def setup_logging(app):
    """Configure application logging with enhanced structured logging"""
    # Use the new enhanced logging system
    from business_app.utils.logging_config import setup_enhanced_logging

    setup_enhanced_logging(app)


def register_blueprints(app: Flask):
    """Register application blueprints"""
    from business_app.api.auth import auth_bp
    from business_app.api.products import products_bp
    from business_app.api.orders import orders_bp
    from business_app.api.carts import cart_bp
    from business_app.api.payments import payments_bp
    from business_app.api.delivery import delivery_bp
    from business_app.api.subscriptions import subscriptions_bp
    from business_app.api.loyalty import loyalty_bp
    from business_app.api.notifications import notifications_bp
    from business_app.api.analytics import analytics_bp
    from business_app.api.admin import admin_bp
    from business_app.api.session_management import session_management_bp
    from business_app.api.translations import translations_bp
    from business_app.api.blog import blog_bp
    from business_app.api.addresses import addresses_bp
    from business_app.api.bot import bot_bp
    from business_app.api.staff import staff_bp
    from business_app.api.admin_tryouts import admin_tryouts_bp
    from business_app.api.admin_bottles import admin_bottles_bp
    from business_app.api.admin_dispatch import admin_dispatch_bp
    from business_app.api.admin_sales import admin_sales_bp
    from business_app.api.admin_sales_pay import admin_sales_pay_bp
    from business_app.api.staff_tryouts import staff_tryouts_bp
    from business_app.api.staff_sales import staff_sales_bp
    from business_app.api.support import support_bp
    from business_app.api.email_inbox import email_inbox_bp
    from business_app.api.admin_support_email import admin_support_email_bp
    from business_app.api.reorder_reminders import reorder_reminders_bp
    from business_app.api.onboarding import onboarding_bp
    from business_app.api.admin_reorder_reminders import admin_reorder_reminders_bp
    from business_app.api.admin_eta import admin_eta_bp
    from business_app.api.admin_onboarding_reminders import admin_onboarding_reminders_bp
    from business_app.api.admin_shared_place import admin_shared_place_bp
    from business_app.api.admin_price_changes import admin_price_changes_bp
    from business_app.api.admin_driver_expenses import admin_driver_expenses_bp
    from business_app.api.admin_van_stock import admin_van_stock_bp
    from business_app.api.admin_settings import admin_settings_bp
    from business_app.api.admin_staff_departure import admin_staff_departure_bp
    from business_app.frontend import frontend_bp

    # API blueprints
    api_prefix = app.config["API_PREFIX"]
    app.register_blueprint(auth_bp, url_prefix=f"{api_prefix}/auth")
    app.register_blueprint(products_bp, url_prefix=f"{api_prefix}/products")
    app.register_blueprint(orders_bp, url_prefix=f"{api_prefix}/orders")
    app.register_blueprint(cart_bp, url_prefix=f"{api_prefix}/cart")
    app.register_blueprint(payments_bp, url_prefix=f"{api_prefix}/payments")
    app.register_blueprint(delivery_bp, url_prefix=f"{api_prefix}/delivery")
    app.register_blueprint(subscriptions_bp, url_prefix=f"{api_prefix}/subscriptions")
    app.register_blueprint(loyalty_bp, url_prefix=f"{api_prefix}/loyalty")
    app.register_blueprint(notifications_bp, url_prefix=f"{api_prefix}/notifications")
    app.register_blueprint(analytics_bp, url_prefix=f"{api_prefix}/analytics")
    app.register_blueprint(admin_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(session_management_bp, url_prefix=f"{api_prefix}/session")
    app.register_blueprint(blog_bp, url_prefix=f"{api_prefix}/blog")
    app.register_blueprint(addresses_bp, url_prefix=f"{api_prefix}/addresses")
    app.register_blueprint(bot_bp, url_prefix=f"{api_prefix}/bot")
    app.register_blueprint(translations_bp, url_prefix=f"{api_prefix}/translations")
    app.register_blueprint(staff_bp, url_prefix=f"{api_prefix}/staff")
    app.register_blueprint(admin_tryouts_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_bottles_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_dispatch_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_sales_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_sales_pay_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(staff_tryouts_bp, url_prefix=f"{api_prefix}/staff")
    app.register_blueprint(staff_sales_bp, url_prefix=f"{api_prefix}/staff")
    app.register_blueprint(support_bp, url_prefix=f"{api_prefix}/support")
    app.register_blueprint(email_inbox_bp, url_prefix=f"{api_prefix}/email")
    app.register_blueprint(admin_support_email_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(reorder_reminders_bp, url_prefix=f"{api_prefix}/reorder-reminders")
    app.register_blueprint(onboarding_bp, url_prefix=f"{api_prefix}/onboarding")
    app.register_blueprint(admin_reorder_reminders_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_eta_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_onboarding_reminders_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_shared_place_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_price_changes_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_driver_expenses_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_van_stock_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_settings_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(admin_staff_departure_bp, url_prefix=f"{api_prefix}/admin")
    app.register_blueprint(frontend_bp)


def register_error_handlers(app):
    """Register application error handlers"""
    # Import and register the new standardized error handlers
    from business_app.utils.error_handlers import register_error_handlers as register_new_handlers

    register_new_handlers(app)


def register_cli_commands(app):
    """Register CLI commands"""

    # Register timezone management commands
    from business_app.cli.timezone_commands import register_timezone_commands

    register_timezone_commands(app)

    @app.cli.command()
    def init_db():
        """Initialize the database"""
        from flask_migrate import upgrade

        upgrade()
        click.echo("Database initialized.")

    @app.cli.command()
    def seed_data():
        """Seed initial data"""
        from scripts.seed_data import seed_all_data

        seed_all_data()
        click.echo("Database seeded.")

    @app.cli.command()
    def create_admin():
        """Create admin user"""
        from business_app.services.auth_service import AuthService

        phone = click.prompt("Admin phone")
        email = click.prompt("Admin email")
        password = click.prompt("Admin password", hide_input=True)

        admin_user = AuthService.create_admin_user(phone, email, password)
        click.echo(f"Admin user created: {admin_user.email}")

    # Initialize configuration CLI commands
    from business_app.cli import init_app as init_cli

    init_cli(app)


# Frontend pages a LINK opens in the language the link names (`?lang=`), whatever the visitor's
# browser prefers: the reorder-reminder email's unsubscribe page. The hook below strips the default
# language from a frontend URL with a 301 (after remembering it in the session, so the clean URL then
# opens in that language); this endpoint keeps its `?lang=` so the language rides on the link itself.
FRONTEND_LINK_LANGUAGE_ENDPOINTS = frozenset({"frontend.reminders_unsubscribe"})

# Documents that read the same in every language: never redirected to a language URL, and never store a language in
# the session.
FRONTEND_LANGUAGE_NEUTRAL_ENDPOINTS = frozenset({"frontend.llms_txt"})


def _remember_frontend_language(lang: str) -> None:
    """Keep `lang` as the visitor's language for the session, so a reload or the next page stays in it.

    The session only: the signed-in customer's stored `preferred_language` is never touched here."""
    if session.get("language") != lang:
        session["language"] = lang
        session.permanent = True
        session.modified = True


def setup_request_handlers(app):
    """Setup request context handlers"""

    @app.before_request
    def before_request():
        """Execute before each request - Check URL params, session, and user preferences

        Language detection priority (highest to lowest):
        1. URL parameter (?lang=uz) - for explicit language switching
        2. Session language - most recent user preference from language switcher (PRIORITY)
        3. User's DB preferred_language - fallback for logged-in users
        4. Accept-Language header - browser preference
        5. Default language (uz)
        """
        # Set request start time for performance monitoring
        g.start_time = datetime.now(UTC)

        # Use incoming X-Request-ID for distributed tracing, or generate one
        import uuid

        g.request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())[:8]

        # Skip logging for healthcheck endpoints and static assets
        is_healthcheck = request.path in ["/health", "/healthz", "/api/health"]
        is_static = request.path.startswith("/static/")
        not is_healthcheck and not is_static

        lang = None
        lang_source = None  # Track where the language came from

        # DEBUG: Log all available language sources
        url_lang = request.args.get("lang", None)
        session_lang = session.get("language")
        language_neutral = request.endpoint in FRONTEND_LANGUAGE_NEUTRAL_ENDPOINTS

        # Keep default language URLs clean: /path (not /path?lang=<default>).
        # This reduces duplicate URL variants for crawlers and canonical signals.
        default_language = app.config["DEFAULT_LANGUAGE"]
        if (
            request.method in ("GET", "HEAD")
            and request.endpoint
            and request.endpoint.startswith("frontend.")
            and not request.path.startswith("/api/")
            and url_lang == default_language
            and request.endpoint not in FRONTEND_LINK_LANGUAGE_ENDPOINTS
            and not language_neutral
        ):
            parsed_url = urlsplit(request.url)
            filtered_query = [
                (key, value)
                for key, value in parse_qsl(parsed_url.query, keep_blank_values=True)
                if not (key == "lang" and value == default_language)
            ]
            cleaned_url = urlunsplit(
                (
                    parsed_url.scheme,
                    parsed_url.netloc,
                    parsed_url.path,
                    urlencode(filtered_query, doseq=True),
                    parsed_url.fragment,
                )
            )
            # `?lang=uz` is dropped from the URL, not forgotten: the clean URL must open in Uzbek.
            _remember_frontend_language(default_language)
            return redirect(cleaned_url, code=301)

        # 1. Check URL parameter first (highest priority)
        if url_lang and url_lang in app.config["LANGUAGES"]:
            lang = url_lang
            lang_source = "URL parameter"

        # 2. Check session language (from set-language endpoint) - PRIORITY over DB
        # This ensures explicit user language changes via UI take immediate effect
        if not lang:

            if session_lang and session_lang in app.config["LANGUAGES"]:
                lang = session_lang
                lang_source = "Session"

        # 3. Check if user is logged in and has a preferred language in DB
        # This is a fallback for logged-in users who haven't set a session preference
        if not lang:
            try:
                verify_jwt_in_request(optional=True)
                current_user_id = get_jwt_identity()
                if current_user_id:
                    from business_app.models.user import User

                    user = User.query.get(current_user_id)
                    if user:
                        if user.preferred_language and user.preferred_language in app.config["LANGUAGES"]:
                            lang = user.preferred_language
                            lang_source = "User DB preference"
            except Exception:
                pass  # Continue with other methods

        # 4. Fall back to browser Accept-Language header
        if not lang:
            full_browser_lang = request.headers.get("Accept-Language", "")
            if full_browser_lang and full_browser_lang[:2] in app.config["LANGUAGES"]:
                lang = full_browser_lang[:2]
                lang_source = "Accept-Language header"

        # 5. Use default language if nothing else worked
        if not lang or lang not in app.config["LANGUAGES"]:
            lang = default_language
            lang_source = "Default"

        # Keep non-default language URLs explicit to avoid cookie-only language variants.
        # Use temporary redirects because this is session/user-preference dependent.
        frontend_lang_redirect_exclusions = {
            "frontend.set_language_route",
            "frontend.sitemap_index",
            "frontend.sitemap_static",
            "frontend.sitemap_products",
            "frontend.sitemap_blog",
            "frontend.google_products_feed",
        }
        if (
            request.method in ("GET", "HEAD")
            and request.endpoint
            and request.endpoint.startswith("frontend.")
            and not request.path.startswith("/api/")
            and request.endpoint not in frontend_lang_redirect_exclusions
            and not url_lang
            and lang != default_language
            and lang_source in {"Session", "User DB preference", "Accept-Language header"}
            and not language_neutral
        ):
            parsed_url = urlsplit(request.url)
            existing_query = parse_qsl(parsed_url.query, keep_blank_values=True)
            localized_query = existing_query + [("lang", lang)]
            localized_url = urlunsplit(
                (
                    parsed_url.scheme,
                    parsed_url.netloc,
                    parsed_url.path,
                    urlencode(localized_query, doseq=True),
                    parsed_url.fragment,
                )
            )
            return redirect(localized_url, code=302)

        # Set the language in request context
        g.language = lang
        g.language_source = lang_source or "Unknown"

        # Persist resolved language for frontend requests so reloads remain stable
        # even when JWT/session source availability changes between requests.
        endpoint = request.endpoint or ""
        if endpoint.startswith("frontend.") and not language_neutral:
            _remember_frontend_language(lang)

    @app.after_request
    def after_request(response):
        """Execute after each request"""
        # Note: Security headers are now handled by SecurityHeadersMiddleware

        # Echo request ID for distributed tracing
        if hasattr(g, "request_id"):
            response.headers["X-Request-ID"] = g.request_id

        # Optional diagnostics for production language behavior (Settings page, read per request).
        if app.config["LANGUAGE_DEBUG_HEADERS"]:
            response.headers["X-App-Language"] = getattr(g, "language", "")
            response.headers["X-App-Language-Source"] = getattr(g, "language_source", "")

        # Add performance monitoring
        if hasattr(g, "start_time"):
            duration = (datetime.now(UTC) - g.start_time).total_seconds() * 1000
            response.headers["X-Response-Time"] = f"{duration:.2f}ms"

        # Add Cache-Control headers for dynamic content
        # This prevents browsers from caching the page when language changes
        if "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"

        # Ensure Vary includes all language-affecting request headers.
        # This prevents proxy/CDN cache cross-talk between languages.
        vary_value = response.headers.get("Vary", "")
        vary_parts = {part.strip() for part in vary_value.split(",") if part.strip()}
        vary_parts.update({"Cookie", "Accept-Language"})
        response.headers["Vary"] = ", ".join(sorted(vary_parts))

        # ===================================================================
        # JWT Implicit Token Refresh (Flask-JWT-Extended recommended approach)
        # https://flask-jwt-extended.readthedocs.io/en/stable/refreshing_tokens.html
        # ===================================================================
        # Auto-refresh tokens that are within 30 minutes of expiring.
        # This prevents users from being logged out during active sessions.
        try:
            from flask_jwt_extended import get_jwt, get_jwt_identity, create_access_token, set_access_cookies
            from datetime import timedelta, timezone

            # Never attach a refreshed per-user auth cookie to a publicly
            # cacheable response (e.g. the anonymous /.well-known/api-catalog):
            # a shared/CDN cache could otherwise cross-serve one user's token.
            if "public" in response.headers.get("Cache-Control", ""):
                return response

            # One cookie writer per response (spec 2026-10-27 §9). A response that already sets the access cookie
            # (a sign-in's `set_login_cookies`, a logout's unset) is never re-minted from the token the request came
            # with: the language hook may have verified another login's cookie, which would follow the new login's.
            access_cookie = f"{app.config['JWT_ACCESS_COOKIE_NAME']}="
            if any(header.startswith(access_cookie) for header in response.headers.getlist("Set-Cookie")):
                return response

            # Only an access token is extended. On a route that verified a refresh token (the refresh routes,
            # Log out) the request's token is that refresh token, and re-minting it would hand out an access
            # cookie the route itself refused or already set (a staff login on `/auth/refresh-cookie`).
            if get_jwt().get("type") != "access":
                return response

            exp_timestamp = get_jwt()["exp"]
            now = datetime.now(timezone.utc)
            target_timestamp = datetime.timestamp(now + timedelta(minutes=30))

            if target_timestamp > exp_timestamp:
                # Token is within 30 minutes of expiring - refresh it
                # IMPORTANT: Preserve original claims (especially 'role') when refreshing
                # Otherwise admin users lose their role and get 403 Forbidden errors
                jwt_data = get_jwt()

                # Never extend a login this request logged out, or one its account's sessions were
                # ended after (the one session-revocation rule, spec 2026-10-19 R9)
                from business_app.services.session_revocation_service import SessionRevocationService

                if not SessionRevocationService.may_extend(jwt_data):
                    return response

                additional_claims = {
                    key: jwt_data[key]
                    for key in ["user_id", "email", "role", "status", "verified", "platform", "session_id"]
                    if key in jwt_data
                }
                access_token = create_access_token(identity=get_jwt_identity(), additional_claims=additional_claims)
                set_access_cookies(response, access_token)
                app.logger.info(
                    f"JWT auto-refreshed for user {get_jwt_identity()} with role={additional_claims.get('role')}"
                )
        except (RuntimeError, KeyError):
            # No valid JWT in request (anonymous user, API call, etc.)
            # Just return the original response
            pass
        except Exception as e:
            # Log unexpected errors but don't break the response
            app.logger.warning(f"JWT auto-refresh error: {e}")

        return response

    @app.teardown_appcontext
    def close_db(error):
        """Close database connections safely"""
        try:
            # Remove session - this returns connections to the pool
            # SQLAlchemy handles rollback automatically if there was an error
            db.session.remove()
        except Exception as e:
            # Log but don't re-raise - connection may already be corrupted/closed
            # This prevents cascade failures during teardown
            app.logger.warning(f"Error during session cleanup: {e}")


def setup_jwt_handlers(app):
    """Setup JWT-related handlers.

    The five 401 answers below (expired, invalid, missing, revoked, unknown user) say the login itself is not
    usable, so each carries `reauth: true`: the storefront's `apiRequest` (static/js/pages/base.js) renews the
    login and repeats the request on that answer only, and hands any other 401 (a wrong password) back to the
    page that asked."""

    @jwt.user_identity_loader
    def user_identity_lookup(identity):
        """
        Normalize JWT identity into a string for RFC-compliant `sub` claim.
        """
        if identity is None:
            raise ValueError("JWT identity cannot be None")
        return str(identity)

    @jwt.additional_claims_loader
    def add_issue_time_claim(identity):
        """Every token the app mints, access and refresh alike, carries its issue time in
        milliseconds: the session cut-off compares it (`SessionRevocationService`, owner decision R9b)."""
        from business_app.services.session_revocation_service import issue_time_claims

        return issue_time_claims()

    @jwt.expired_token_loader
    def expired_token_callback(jwt_header, jwt_payload):
        # Routine session expiry (validly-signed token past exp) — expected, not a warning.
        app.logger.info(f'JWT Expired Token: user_id={jwt_payload.get("user_id")}, exp={jwt_payload.get("exp")}')
        return jsonify({"error": "Token Expired", "message": "The token has expired.", "reauth": True}), 401

    @jwt.invalid_token_loader
    def invalid_token_callback(error):
        app.logger.warning(f"JWT Invalid Token Error: {error} (type={type(error).__name__})")
        return jsonify({"error": "Invalid Token", "message": "The token is invalid.", "reauth": True}), 401

    @jwt.unauthorized_loader
    def missing_token_callback(error):
        from flask import request

        # Anonymous request with no token at all (e.g. browser probing /auth/profile
        # before login) — expected, not a warning.
        app.logger.info(
            "JWT Missing Token: %s | cookies=%s, has_auth_header=%s, has_csrf_header=%s, has_csrf_cookie=%s",
            error,
            list(request.cookies.keys()),
            bool(request.headers.get("Authorization")),
            bool(request.headers.get("X-CSRF-TOKEN")),
            bool(request.cookies.get("csrf_access_token")),
        )
        return (
            jsonify(
                {
                    "error": "Authorization Required",
                    "message": "Request does not contain an access token.",
                    "reauth": True,
                }
            ),
            401,
        )

    @jwt.revoked_token_loader
    def revoked_token_callback(jwt_header, jwt_payload):
        app.logger.warning(f"JWT Revoked Token: jti={jwt_payload.get('jti')}, sub={jwt_payload.get('sub')}")
        return jsonify({"error": "Token Revoked", "message": "The token has been revoked.", "reauth": True}), 401

    @jwt.user_lookup_loader
    def user_lookup_callback(_jwt_header, jwt_payload):
        """
        Resolve the JWT `sub` claim to a User row. Returning None makes
        flask-jwt-extended invoke `user_lookup_error_loader` below, which
        returns 401 — so stale tokens for deleted/merged users trigger
        client-side re-auth instead of leaking through as 404s from each
        endpoint's own `User.query.get(...)`.
        """
        from business_app.models.user import User

        identity = jwt_payload.get("sub")
        try:
            user_id = int(identity)
        except (TypeError, ValueError):
            return None
        return User.query.get(user_id)

    @jwt.user_lookup_error_loader
    def user_lookup_error_callback(_jwt_header, jwt_payload):
        app.logger.warning(f"JWT identity does not resolve to a user: sub={jwt_payload.get('sub')}")
        return (
            jsonify({"error": "User Not Found", "message": "Token identity is no longer valid.", "reauth": True}),
            401,
        )

    @jwt.token_in_blocklist_loader
    def check_if_token_revoked(jwt_header, jwt_payload):
        """
        Callback to check if a JWT token has been revoked.
        This is called on every request that requires JWT authentication, with the one rule
        `SessionRevocationService.is_revoked`: a blacklisted token, or one issued before its
        account's sessions were ended (a password reset, an account merge, a role
        change).

        Args:
            jwt_header: The header of the JWT
            jwt_payload: The payload/claims of the JWT

        Returns:
            True if token is revoked, False otherwise
        """
        jti = jwt_payload["jti"]

        try:
            from business_app.services.session_revocation_service import SessionRevocationService

            is_revoked = SessionRevocationService.is_revoked(jwt_payload)

            if is_revoked:
                app.logger.info(f"Blocked revoked token with JTI: {jti}")

            return is_revoked

        except Exception as e:
            app.logger.error(f"Error checking token revocation for JTI {jti}: {e}")
            # Fail open to prevent authentication disruption
            # In production, you might want to fail closed (return True)
            return False


def create_app(config_class=None):
    """
    Create Flask application factory
    """
    # Flask builds `app.config` as a `SettingsAwareConfig`: a registered key answers with the admin's override
    # (Settings page, spec 2026-12-13 §3), anything else exactly as before.
    app = SettingsAwareFlask(__name__)
    # The config's name only: a dict config would print every value, its passwords and keys included
    config_name = getattr(config_class, "__name__", type(config_class).__name__)
    print(f"!!! CREATE_APP CALLED - app id: {id(app)}, config_class: {config_name}")

    def _apply_config_from_instance(config_instance):
        """Copy readable non-callable attributes from config instance."""
        for attr in dir(config_instance):
            if attr.startswith("_"):
                continue
            try:
                value = getattr(config_instance, attr)
            except Exception:
                # Skip attributes that can't be accessed during startup
                continue
            if callable(value):
                continue
            app.config[attr] = value

    # Always load baseline environment config first so app has required defaults.
    baseline_config_class = get_config()
    _apply_config_from_instance(baseline_config_class())

    # Overlay with provided config (class or dict)
    if config_class:
        if isinstance(config_class, type):
            _apply_config_from_instance(config_class())
        else:
            # Handle dictionary-style config (for backward compatibility)
            app.config.update(config_class)
            config_class = type("Config", (), config_class)
    else:
        config_class = baseline_config_class

    # Initialize configuration with app-specific setup
    if hasattr(config_class, "init_app"):
        config_class.init_app(app)
    else:
        # Legacy validation for backward compatibility
        if not app.testing:
            if hasattr(config_class, "validate_secret_key"):
                config_class.validate_secret_key()
            if hasattr(config_class, "validate_debug_mode"):
                config_class.validate_debug_mode()
            if hasattr(config_class, "validate_production_settings"):
                config_class.validate_production_settings()

    # Additional environment validation on startup
    if not app.testing:
        from business_app.utils.env_validator import validate_environment_startup

        validation_passed = validate_environment_startup(app)

        # In production, fail hard if validation doesn't pass
        if not validation_passed and os.environ.get("FLASK_ENV") == "production":
            raise RuntimeError("Environment validation failed in production")

    # Jinja2 template behavior controls.
    # Important: Jinja cache is compiled-template cache, not rendered HTML cache.
    force_auto_reload = bool(app.config.get("JINJA_FORCE_AUTO_RELOAD", False))
    disable_jinja_cache = bool(app.config.get("JINJA_DISABLE_CACHE", False))

    app.config["TEMPLATES_AUTO_RELOAD"] = bool(app.debug or force_auto_reload)
    app.jinja_env.auto_reload = app.config["TEMPLATES_AUTO_RELOAD"]

    if app.debug or disable_jinja_cache:
        app.jinja_env.cache = None
        app.jinja_env.cache_size = 0
        if hasattr(app.jinja_loader, "_mapping"):
            app.jinja_loader._mapping = {}

    # Initialize extensions with app
    db.init_app(app)
    # The admin's setting overrides are read from `app_settings`, on a connection of their own (spec 2026-12-13 §3).
    set_settings_loader(make_override_loader(app))
    from business_app.utils.category_cache_dispatch import register_category_cache_dispatch
    from business_app.utils.eta_recompute_dispatch import register_eta_recompute_dispatch
    from business_app.utils.indexnow_dispatch import register_indexnow_dispatch
    from business_app.utils.loyalty_award_dispatch import register_loyalty_award_dispatch
    from business_app.utils.payment_confirmation_dispatch import (
        register_payment_confirmation_dispatch,
    )
    from business_app.utils.reorder_reminder_dispatch import register_reorder_reminder_dispatch
    from business_app.utils.route_card_refresh_dispatch import register_route_card_refresh_dispatch
    from business_app.utils.route_replan_dispatch import register_route_replan_dispatch
    from business_app.utils.shared_place_case_dispatch import register_shared_place_case_dispatch
    from business_app.utils.van_stock_zero_dispatch import register_van_stock_zero_dispatch

    register_loyalty_award_dispatch(db)
    register_payment_confirmation_dispatch(db)
    register_reorder_reminder_dispatch(db)
    register_route_card_refresh_dispatch(db)
    register_route_replan_dispatch(db)
    register_eta_recompute_dispatch(db)
    register_shared_place_case_dispatch(db)
    register_indexnow_dispatch(db)
    register_category_cache_dispatch(db)
    register_van_stock_zero_dispatch(db)
    migrate.init_app(app, db, directory="business_app/migrations")
    jwt.init_app(app)
    cors.init_app(app, origins=app.config["CORS_ORIGINS"], supports_credentials=True)
    limiter.init_app(app)
    cache.init_app(app)

    # Initialize enhanced Swagger documentation
    from business_app.utils.swagger_config import get_swagger_template, get_swagger_config

    swagger_config = get_swagger_config()
    swagger_template = get_swagger_template()

    # Override config route if specified
    if "API_DOCS_URL" in app.config:
        swagger_config["specs_route"] = app.config["API_DOCS_URL"]

    Swagger(app, config=swagger_config, template=swagger_template)

    # Setup logging
    setup_logging(app)

    # Setup monitoring
    from business_app.utils.monitoring import setup_monitoring

    setup_monitoring(app)

    # Setup Prometheus metrics (INF-003). Registers /metrics in Prometheus
    # text-format so Prometheus can scrape `flask_*` request metrics and the
    # `payment_webhook_*` / DB-pool gauges that the BlueStream dashboards
    # depend on. The legacy JSON /metrics route in monitoring.py was removed
    # because Flask serves first-registered matching rules — the JSON one was
    # silently winning over this exporter despite the registration order.
    from business_app.utils.prometheus_metrics import setup_prometheus_metrics, ensure_multiproc_dir

    ensure_multiproc_dir(app)
    setup_prometheus_metrics(app)

    # Setup security headers
    from business_app.utils.security_headers import setup_security_headers, setup_csp_reporting

    setup_security_headers(app)
    setup_csp_reporting(app)

    # Setup CSRF protection
    from business_app.utils.csrf_protection import setup_csrf_protection

    setup_csrf_protection(app)

    # Setup password security
    from business_app.utils.password_security import setup_password_security

    setup_password_security(app)

    # Setup timezone handling
    from business_app.middleware.timezone_middleware import TimezoneMiddleware
    from business_app.utils.timezone_utils import setup_timezone_filters

    TimezoneMiddleware(app)
    setup_timezone_filters(app)

    # Register blueprints
    register_blueprints(app)

    # Register multilingual template helpers
    register_multilingual_filters(app)
    register_multilingual_globals(app)
    register_asset_globals(app)

    # Register error handlers
    register_error_handlers(app)

    # Register CLI commands
    register_cli_commands(app)

    # Request handlers
    setup_request_handlers(app)

    # JWT handlers
    setup_jwt_handlers(app)

    # Initialize service factory
    from business_app.utils.service_factory import init_service_factory

    init_service_factory(app)

    # Last registered teardown hook = first to run: the shadow reads while db.session is open.
    from business_app.services.customer_kind_shadow import init_customer_kind_shadow

    init_customer_kind_shadow(app)

    # ARCH-001: enforce SoftDeleteMixin via a global query filter so any model
    # adopting the mixin automatically excludes deleted_at IS NOT NULL rows.
    from business_app.utils.soft_delete import install_soft_delete_filter

    install_soft_delete_filter()

    # Register health check endpoint (exempt from rate limiting)
    @app.route("/health")
    @limiter.exempt
    def health_check():
        """Health check endpoint - exempt from rate limiting for monitoring systems"""
        try:
            # Check database connection
            db.session.execute(text("SELECT 1"))

            # Check Redis connection
            redis_client.ping()

            return jsonify(
                {
                    "status": "healthy",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "version": "1.0.0",
                    "services": {"database": "ok", "redis": "ok"},
                }
            )
        except Exception as e:
            app.logger.error(f"Health check failed: {e}")
            return jsonify({"status": "unhealthy", "timestamp": datetime.now(UTC).isoformat(), "error": str(e)}), 503

    # Serve uploaded files (a high limit of its own for images, Settings > Security)
    @app.route("/uploads/<path:filename>")
    @limiter.limit(setting_limit("UPLOADS_RATE_LIMIT"), key_func=get_ip_address)
    def uploaded_file(filename):
        """Serve uploaded files from the uploads directory"""
        from flask import send_from_directory
        import os

        # Use the same upload path as FileStorageService
        upload_folder = app.config.get("UPLOAD_FOLDER", "uploads/")
        if os.path.isabs(upload_folder):
            uploads_dir = os.path.abspath(upload_folder)
        else:
            project_root = os.path.abspath(os.path.join(app.root_path, os.pardir))
            uploads_dir = os.path.abspath(os.path.join(project_root, upload_folder))
        return send_from_directory(uploads_dir, filename)

    # Warm translation cache on app startup (within app context)
    with app.app_context():
        try:
            from business_app.utils.translations import translation_service

            # Warm landing page translations (highest traffic, rarely changes)
            # These are cached for 3 days, significantly reducing DB load
            result = translation_service.warm_cache_for_category("landing")
            if result.get("success"):
                app.logger.info(
                    f"Landing cache warmed: {result.get('count')} translations " f"(TTL: {result.get('ttl_seconds')}s)"
                )
            else:
                app.logger.warning(f"Landing cache warming failed: {result.get('reason')}")

            # Optionally warm UI translations (admin dashboard, moderate changes)
            # Uncomment to pre-load UI translations on startup
            # result = translation_service.warm_cache_for_category('ui')
            # if result.get('success'):
            #     app.logger.info(
            #         f"UI cache warmed: {result.get('count')} translations "
            #         f"(TTL: {result.get('ttl_seconds')}s)"
            #     )

        except Exception as e:
            # Don't fail app startup if cache warming fails
            app.logger.error(f"Translation cache warming error: {e}", exc_info=True)

    print(f"!!! CREATE_APP FINISHED - app id: {id(app)}, app.config['DEBUG']: {app.config.get('DEBUG')}")
    return app
