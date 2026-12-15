"""Rate limits that are Settings-page values resolve per request (spec 2026-12-13 §4).

`limiter.limit(setting_limit("KEY"))` hands Flask-Limiter a callable limit (it calls it on every request), and the
`rate_limit` decorator accepts setting names for its numbers; a change applies to the next request, no restart. No
route is migrated yet (the security group will), so the defs here are test ones, on a small app of their own: the
real Flask-Limiter with memory storage and the real Redis counter of `rate_limit`.
"""

import os

import pytest
from flask import Flask, jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from business_app.utils.decorators import rate_limit
from business_app.utils.exceptions import RateLimitError
from business_app.utils.rate_limiting import setting_limit
from shared.settings import REGISTRY, SettingDef, store
from shared.settings.validators import rate_limit_string
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

LIMIT = SettingDef(
    key="TEST_LOOKUP_RATE_LIMIT", group="security", section="rate_limits", type="str", default=lambda: "2/minute",
    label="Lookup limit", description="Test limit string.", validate=rate_limit_string, services=("business_app",),
)
MAX_REQUESTS = SettingDef(
    key="TEST_LOOKUP_MAX_REQUESTS", group="security", section="rate_limits", type="int", default=lambda: 2,
    label="Lookup attempts", description="Test attempts.", min=1, max=1000, services=("business_app",),
)
WINDOW = SettingDef(
    key="TEST_LOOKUP_WINDOW_SECONDS", group="security", section="rate_limits", type="int", default=lambda: 60,
    label="Lookup window", description="Test window.", min=1, max=86400, services=("business_app",),
)


@pytest.fixture
def registered(monkeypatch):
    for definition in (LIMIT, MAX_REQUESTS, WINDOW):
        monkeypatch.setitem(REGISTRY, definition.key, definition)


@pytest.fixture
def limited_app(registered, monkeypatch):
    monkeypatch.setattr(store, "_loader", None)  # the overrides are what the test pushes
    app = Flask(__name__)
    app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")

    @app.route("/limited")
    @limiter.limit(setting_limit(LIMIT.key))
    def limited():
        return "ok"

    @app.route("/counted")
    @rate_limit(MAX_REQUESTS.key, WINDOW.key)
    def counted():
        return "ok"

    @app.errorhandler(RateLimitError)
    def refused(error):
        return jsonify(message=str(error)), 429

    return app


def _statuses(client, path, count):
    return [client.get(path).status_code for _ in range(count)]


def test_a_flask_limiter_limit_follows_the_setting_on_the_next_request(limited_app):
    client = limited_app.test_client()
    assert _statuses(client, "/limited", 3) == [200, 200, 429]

    store.set_snapshot({LIMIT.key: "5/minute"})  # the admin raises it
    assert _statuses(client, "/limited", 1) == [200]


def test_the_rate_limit_decorator_reads_its_numbers_from_settings_per_request(limited_app):
    client = limited_app.test_client()
    assert _statuses(client, "/counted", 3) == [200, 200, 429]

    store.set_snapshot({MAX_REQUESTS.key: 5})
    assert _statuses(client, "/counted", 2) == [200, 200]
    assert _statuses(client, "/counted", 1) == [429]


def test_a_misspelt_setting_name_fails_when_the_route_is_declared(registered):
    with pytest.raises(KeyError):
        setting_limit("TEST_NO_SUCH_LIMIT")
    with pytest.raises(KeyError):
        rate_limit("TEST_NO_SUCH_MAX", 60)


def test_the_settings_page_refuses_a_limit_the_limiter_cannot_parse(app, db, admin, registered):  # noqa: F811
    refused = _patch(app, admin, {LIMIT.key: "ten a minute"})
    assert refused.status_code == 400
    assert refused.get_json()["data"]["errors"] == {
        LIMIT.key: 'Must be a rate limit such as "10/minute" or "10/minute;100/hour"'
    }

    assert _patch(app, admin, {LIMIT.key: "10/minute;100/hour"}).status_code == 200


def test_building_another_app_keeps_one_uploads_limit(app, monkeypatch):
    """The /uploads route is declared inside `create_app`, on the process-wide `limiter`. A second app built in the same
    process (the suite builds many) must not stack another copy of its limit: Flask-Limiter checks and counts every copy,
    and the list it keeps for the route grew by one per app built."""
    from flask_limiter.util import get_qualified_name

    from business_app import create_app, limiter
    from tests.app_configs import sqlite_app_config

    monkeypatch.setattr(store, "_loader", store._loader)  # the new app registers its own loader; give the old one back
    route = get_qualified_name(app.view_functions["uploaded_file"])

    def uploads_limits():
        with app.test_request_context("/uploads/products/a.jpg"):
            return [str(item.limit) for item in limiter.limit_manager.decorated_limits(route)]

    assert uploads_limits() == ["5000 per 1 hour"]
    create_app(sqlite_app_config(app.config["REDIS_URL"]))
    assert uploads_limits() == ["5000 per 1 hour"]
