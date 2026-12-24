"""Flask-Limiter helpers: limits that are Settings-page values, the client-address key and the exemption decorator.

No import of `business_app` at module level: `business_app/__init__.py` imports `setting_limit` to build `limiter`.
"""

from functools import cache
from typing import Callable

from flask import request

from shared.settings import REGISTRY, get_setting


@cache
def setting_limit(key: str) -> Callable[[], str]:
    """A Flask-Limiter limit that is the admin's setting `key`, read on every request (spec 2026-12-13 §4).

        @limiter.limit(setting_limit("REMINDERS_UNSUBSCRIBE_RATE_LIMIT"))

    Flask-Limiter calls a callable `limit_value` per request, so a Settings-page change applies to the next request
    with no restart. The def is a "str" whose `validate` is `shared.settings.validators.rate_limit_string`. An
    unregistered key fails here, at import, not on the first request.

    One callable per key (cached): the global `limiter` keeps a route's limits in a set of `LimitGroup`s, which compare
    by their limit callable and key function. The /uploads route is decorated inside `create_app`, so a second
    `create_app` in one process (the test suite builds many) re-adds its limit; with the same callable and the
    module-level `get_ip_address` the group is equal and the set keeps one, instead of one more per app built.
    """
    REGISTRY[key]  # noqa: B018 - a KeyError at decoration time names the typo

    def limit() -> str:
        return str(get_setting(key))

    limit.__name__ = f"setting_limit_{key.lower()}"
    return limit


def get_ip_address():
    """The client address ProxyFix resolved (the customer); X-Forwarded-For's first entry is what the client typed"""
    return request.remote_addr


# Convenience function to exempt endpoints from rate limiting
def exempt_from_rate_limit(func):
    """Exempt an endpoint from rate limiting (e.g., health checks)"""
    from business_app import limiter  # imported here: business_app/__init__.py builds `limiter` with setting_limit

    return limiter.exempt(func)


def exempt_from_default_limit(func):
    """Exempt a route from Flask-Limiter's fallback limit only (RATELIMIT_DEFAULT, Settings > Security > General
    request limits); its `rate_limit` counts (business_app/utils/decorators.py) still apply. Not for a route with a
    `@limiter.limit` of its own: Flask-Limiter drops a route's own limits too once it is exempt in any scope.

    Put it right under the route decorator. Used by:
    * the admin panel's auto-refreshing reads (each one's ADMIN_*_POLL_SECONDS, Settings > System > Admin panel): they
      need an admin login, and every admin in one office shares one address, so at today's refresh speeds the
      support inbox alone would spend most of the hourly fallback limit (owner decision 4, 2026-12-14);
    * the payment providers' webhook, whose own two limits answer 503 + Retry-After: a 429 would make Click or Payme
      stop retrying a payment confirmation (owner decision 1, 2026-12-14);
    * the inbound email endpoint, where every call comes from Cloudflare; its own limit answers 503 + Retry-After, so
      that the sender's mail server tries again.
    """
    from flask_limiter import ExemptionScope

    from business_app import limiter  # imported here: business_app/__init__.py builds `limiter` with setting_limit

    return limiter.exempt(flags=ExemptionScope.DEFAULT)(func)
