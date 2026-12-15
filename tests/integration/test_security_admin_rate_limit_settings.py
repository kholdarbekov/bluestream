"""The Settings page's payment, admin and general request limits (shared/settings/defs/security.py, sections
payment_rate_limits / admin_rate_limits / general_rate_limits), driven the way people meet them: the admin saves a
value through PATCH /api/v1/admin/settings, then the very next request of the real endpoint is held to it, with no
restart. With no saved value every endpoint keeps the limit its decorator held before the Settings page.

The `rate_limit` counts (Redis) are driven through the real endpoints; a counter already at the limit is refused before
the endpoint runs, so the admin-panel endpoints (reports, analytics exports) do no work here. Flask-Limiter is off in
tests (TestingConfig.RATELIMIT_ENABLED), so its two values are read from the real `business_app.limiter` the way its
per-request check reads them, as tests/integration/test_telegram_login_route.py does.
"""

import pytest
import redis
from flask_limiter import ExemptionScope
from flask_limiter.util import get_qualified_name
from limits import parse as parse_rate_limit

from business_app import limiter
from business_app.services.payment_service import PaymentService
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"
CLIENT_IP = "127.0.0.1"  # every request of the test client comes from this address

# The counts the decorators held as literals until the Settings page.
BEFORE_THE_SETTINGS_PAGE = {
    "payment_rate_limits": {
        "CARD_TOKENIZE_RATE_LIMIT": 10,
        "CARD_SAVE_RATE_LIMIT": 5,
        "CARD_CODE_SEND_RATE_LIMIT": 3,
        "CARD_CODE_VERIFY_RATE_LIMIT": 10,
        "PAYMENT_WEBHOOK_RATE_LIMIT": 60,
    },
    "admin_rate_limits": {
        "REPORT_EXPORT_RATE_LIMIT": 5,
        "CUSTOM_REPORT_RATE_LIMIT": 10,
        "ADMIN_BULK_ACTION_RATE_LIMIT": 10,
        "ORDER_BULK_ACTION_RATE_LIMIT": 5,
        "ORDER_EXPORT_RATE_LIMIT": 3,
        "ANNOUNCEMENT_RATE_LIMIT": 3,
        "BULK_NOTIFICATION_RATE_LIMIT": 1,
        "TEST_NOTIFICATION_RATE_LIMIT": 5,
        "BACKUP_RATE_LIMIT": 2,
        "SESSION_STATS_RATE_LIMIT": 50,
        "SESSION_CLEANUP_RATE_LIMIT": 5,
    },
    "general_rate_limits": {
        "SESSION_LIST_RATE_LIMIT": 100,
        "SESSION_REVOKE_RATE_LIMIT": 50,
        "UPLOADS_RATE_LIMIT": "5000/hour",  # the /uploads route's literal
        # RATELIMIT_DEFAULT: the environment's config class value, asserted below
    },
}


def _redis(app):
    return redis.from_url(app.config["REDIS_URL"])


def _save(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, keys):  # noqa: F811
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refusal(response, limit):
    assert response.status_code == 429, response.get_data(as_text=True)
    body = response.get_json()
    assert body["error"] == "RATE_LIMIT_EXCEEDED"
    assert body["details"]["limit"] == limit


@pytest.fixture
def counters(app):
    """Redis counters a test sets; each is deleted before and after (the test Redis DB is shared by the run)."""
    keys = []

    def use(key, value=None):
        _redis(app).delete(key)
        keys.append(key)
        if value is not None:
            _redis(app).set(key, value, ex=3600)
        return key

    yield use
    if keys:
        _redis(app).delete(*keys)


# --------------------------------------------------------------------------------------------------- zero rows


def test_with_no_saved_value_every_limit_is_what_its_endpoint_used_before(app, db, admin):  # noqa: F811
    rows = _rows(app, admin)
    for section, values in BEFORE_THE_SETTINGS_PAGE.items():
        for key, value in values.items():
            assert get_setting(key) == value, key
            row = rows[key]
            assert (row["group"], row["section"], row["apply"]) == ("security", section, "live"), key
            assert (row["default_value"], row["effective_value"]) == (value, value), key

    # The fallback limit is the environment's config class value (TestingConfig here), exactly as Flask-Limiter read it.
    configured = dict.__getitem__(app.config, "RATELIMIT_DEFAULT")
    assert rows["RATELIMIT_DEFAULT"]["section"] == "general_rate_limits"
    assert rows["RATELIMIT_DEFAULT"]["effective_value"] == configured
    with app.test_request_context("/"):
        assert [item.limit for item in limiter.limit_manager.default_limits] == [parse_rate_limit(configured)]


def test_a_limit_out_of_range_or_one_the_limiter_cannot_parse_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"PAYMENT_WEBHOOK_RATE_LIMIT": 5, "BACKUP_RATE_LIMIT": 0})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert set(response.get_json()["data"]["errors"]) == {"PAYMENT_WEBHOOK_RATE_LIMIT", "BACKUP_RATE_LIMIT"}

    for key in ("RATELIMIT_DEFAULT", "UPLOADS_RATE_LIMIT"):
        response = _patch(app, admin, {key: "a thousand an hour"})
        assert response.status_code == 400, response.get_data(as_text=True)
        assert set(response.get_json()["data"]["errors"]) == {key}

    assert get_setting("PAYMENT_WEBHOOK_RATE_LIMIT") == 60
    assert get_setting("UPLOADS_RATE_LIMIT") == "5000/hour"


def test_a_fallback_or_uploads_limit_too_low_for_ordinary_browsing_is_refused(app, db, admin):  # noqa: F811
    """RATELIMIT_DEFAULT holds every page and API route without a limit of its own, sign-in and token renewal included:
    "1/day" would shut the shop and the admin panel for a day. Each limit in the string must allow 100 requests an hour
    (the uploads, 1000 views an hour); a burst limit beside an hourly one passes when it allows that much too."""
    for key, too_low in (
        ("RATELIMIT_DEFAULT", "1/day"),
        ("RATELIMIT_DEFAULT", "99/hour"),
        ("RATELIMIT_DEFAULT", "1/minute;1000/hour"),
        ("UPLOADS_RATE_LIMIT", "999/hour"),
        ("UPLOADS_RATE_LIMIT", "10/minute"),
    ):
        response = _patch(app, admin, {key: too_low})
        assert response.status_code == 400, response.get_data(as_text=True)
        errors = response.get_json()["data"]["errors"]
        assert set(errors) == {key}, too_low
        assert "at least" in errors[key], too_low

    _save(app, admin, {"RATELIMIT_DEFAULT": "100/hour", "UPLOADS_RATE_LIMIT": "20/minute;1000/hour"})
    assert (get_setting("RATELIMIT_DEFAULT"), get_setting("UPLOADS_RATE_LIMIT")) == ("100/hour", "20/minute;1000/hour")
    _save(app, admin, {"RATELIMIT_DEFAULT": "2/minute;100/hour"})
    _reset(app, admin, ["RATELIMIT_DEFAULT", "UPLOADS_RATE_LIMIT"])


def test_the_settings_page_itself_is_never_held_by_the_fallback_limit(app, db, admin):  # noqa: F811
    """A fallback limit saved too low must always be undoable from the page: its four routes are exempt from it, while
    an ordinary route without a limit of its own is not."""
    scope = limiter.limit_manager.exemption_scope
    for endpoint in ("list_settings", "update_settings", "reset_settings", "client_settings"):
        assert scope(app, f"admin_settings.{endpoint}", "admin_settings") & ExemptionScope.DEFAULT, endpoint
    assert not scope(app, "auth.refresh", "auth") & ExemptionScope.DEFAULT


# ---------------------------------------------------------------------------------------------- per address


def test_the_payment_webhook_is_held_to_the_saved_count_from_the_next_message(app, db, admin):  # noqa: F811
    """A Payme callback from an address that already sent 15 this minute: today's 60 lets it through to the endpoint's
    own checks (an unsigned call is turned away there, not by the limit); after the admin saves 10 the next one is
    refused at 10, before any payment work, with 503 + Retry-After (owner decision 1: a 429 would make the provider
    stop retrying)."""
    key = RedisKeyspace.webhook_address_rate(CLIENT_IP)
    limiter_redis = PaymentService().redis_client  # the endpoint counts in the payment service's webhook Redis
    limiter_redis.set(key, 15, ex=60)
    gateway = app.test_client(use_cookies=False)
    try:
        through = gateway.post("/api/v1/payments/webhook/payme", json={"id": 1, "method": "CheckPerformTransaction"})
        assert through.status_code not in (429, 503), through.get_data(as_text=True)

        _save(app, admin, {"PAYMENT_WEBHOOK_RATE_LIMIT": 10})
        refused = gateway.post("/api/v1/payments/webhook/payme", json={"id": 2, "method": "CheckPerformTransaction"})
        assert refused.status_code == 503, refused.get_data(as_text=True)
        assert refused.get_json() == {"error": "Address webhook rate limit exceeded", "provider": "payme"}
        assert 0 < int(refused.headers["Retry-After"]) <= 60
        assert int(limiter_redis.get(key)) == 17
    finally:
        limiter_redis.delete(key)


def test_the_session_list_count_applies_to_both_lists_each_in_its_own_bucket(app, db, admin, counters):  # noqa: F811
    """GET /session/sessions (own) and GET /session/admin/sessions (everyone's) both read SESSION_LIST_RATE_LIMIT;
    spending it on one does not spend the other, and a reset gives back today's 100."""
    counters(f"rate_limit:get_user_sessions:{CLIENT_IP}")
    counters(f"rate_limit:get_all_sessions:{CLIENT_IP}")
    browser = app.test_client(use_cookies=False)
    _save(app, admin, {"SESSION_LIST_RATE_LIMIT": 1})

    first = browser.get("/api/v1/session/sessions", headers=admin)
    assert first.status_code != 429, first.get_data(as_text=True)
    _refusal(browser.get("/api/v1/session/sessions", headers=admin), 1)

    other = browser.get("/api/v1/session/admin/sessions", headers=admin)
    assert other.status_code != 429, other.get_data(as_text=True)
    _refusal(browser.get("/api/v1/session/admin/sessions", headers=admin), 1)

    _reset(app, admin, ["SESSION_LIST_RATE_LIMIT"])
    assert browser.get("/api/v1/session/sessions", headers=admin).status_code != 429


# ----------------------------------------------------------------------------------------------- per account


def test_the_report_count_holds_the_reports_page_and_the_analytics_export_apart(
    app, db, admin, admin_user, counters  # noqa: F811
):
    """adminService.js generateReport (POST /admin/reports/generate) and POST /analytics/export share
    REPORT_EXPORT_RATE_LIMIT, each in its own per-account bucket. With 3 reports spent this half hour (under today's
    5), the admin saves 3: the next report is refused at 3 before any report work, and the export bucket is untouched
    until exports are spent too."""
    reports = counters(f"rate_limit:generate_report:{admin_user.id}", 3)
    exports = counters(f"rate_limit:export_analytics:{admin_user.id}")
    browser = app.test_client(use_cookies=False)

    _save(app, admin, {"REPORT_EXPORT_RATE_LIMIT": 3})
    _refusal(browser.post("/api/v1/admin/reports/generate", json={"report_type": "sales"}, headers=admin), 3)
    assert int(_redis(app).get(reports)) == 4
    assert _redis(app).get(exports) is None

    _redis(app).set(exports, 3, ex=1800)
    _refusal(
        browser.post("/api/v1/analytics/export", json={"report_type": "sales", "date_range": {}}, headers=admin), 3
    )


# ------------------------------------------------------------------------------------------- Flask-Limiter


def test_the_fallback_and_uploads_limits_follow_the_page_from_the_next_request(app, db, admin):  # noqa: F811
    route = get_qualified_name(app.view_functions["uploaded_file"])

    def limits_now():
        """What Flask-Limiter's per-request check resolves now: the fallback and the /uploads route's own limit."""
        with app.test_request_context("/uploads/products/a.jpg"):
            fallback = [item.limit for item in limiter.limit_manager.default_limits]
            return fallback, [item.limit for item in limiter.limit_manager.decorated_limits(route)]

    configured = dict.__getitem__(app.config, "RATELIMIT_DEFAULT")
    assert limits_now() == ([parse_rate_limit(configured)], [parse_rate_limit("5000/hour")])

    _save(app, admin, {"RATELIMIT_DEFAULT": "20/minute", "UPLOADS_RATE_LIMIT": "300/minute"})
    assert limits_now() == ([parse_rate_limit("20/minute")], [parse_rate_limit("300/minute")])

    _reset(app, admin, ["RATELIMIT_DEFAULT", "UPLOADS_RATE_LIMIT"])
    assert limits_now() == ([parse_rate_limit(configured)], [parse_rate_limit("5000/hour")])
