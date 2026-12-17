"""The Settings page's link lives, code attempts, form token life, request sizes, website request limits and session
health thresholds (shared/settings/defs/security.py, security chunk 6), driven the way people meet them: the admin
saves a value through PATCH /api/v1/admin/settings, then the next request of the real endpoint (the "Open on website"
sign-in, the "Connect Telegram" link, the staff invite, the bulk actions, the cart's product lookup, the CSRF token)
or the next run of the real task follows it, with no restart. With no saved value each keeps what its code held.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
import redis
from flask_limiter.util import get_qualified_name
from limits import parse as parse_rate_limit

from business_app import limiter
from business_app.models.user import UserSession
from business_app.services.card_token_service import CardTokenService
from business_app.tasks.session_tasks import cleanup_expired_sessions_task, session_cleanup_health_check
from shared.redis_keyspace import RedisKeyspace
from shared.settings import get_setting
from shared.telegram_login import TELEGRAM_LOGIN_PATH
from tests.integration.nudge_builders import NOW, nudge_clock_fixture  # noqa: F401  (fixture)
from tests.integration.reorder_reminder_builders import customer_headers, make_customer
from tests.integration.telegram_login_builders import telegram_signed
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)
from tests.integration.test_customer_page_auth import _jwt_set_cookies
from tests.integration.test_customer_telegram_link_api import _issue, _link_token
from tests.integration.test_session_revocation import refresh, sign_in
from tests.integration.test_web_password_reset_and_change import OLD_PASSWORD

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"
TELEGRAM_BOT_TOKEN = "123456:TEST-TOKEN"
TG_ID = 424242

# What each reader held as a literal or a constant until the Settings page.
BEFORE_THE_SETTINGS_PAGE = {
    "WEB_TELEGRAM_LINK_TTL_SECONDS": ("links", 600),
    "STAFF_INVITE_LINK_TTL_SECONDS": ("links", 900),
    "TELEGRAM_LOGIN_MAX_AGE_SECONDS": ("links", 300),
    "CARD_CODE_MAX_ATTEMPTS": ("codes", 3),
    "CARD_CODE_ATTEMPTS_TTL_SECONDS": ("codes", 600),
    "DELIVERY_PHOTO_MAX_BYTES": ("uploads", 5 * 1024 * 1024),
    "SESSION_HEALTH_MAX_SESSIONS": ("cleanup", 10000),
    "SESSION_HEALTH_MAX_EXPIRED_SESSIONS": ("cleanup", 1000),
    "SESSION_HEALTH_MAX_OLD_EXPIRED_SESSIONS": ("cleanup", 500),
    "SESSION_HEALTH_MAX_USERS_NEEDING_CLEANUP": ("cleanup", 100),
    "ADMIN_BULK_ACTION_MAX_ITEMS": ("request_sizes", 1000),
    "ORDER_BULK_ACTION_MAX_ORDERS": ("request_sizes", 100),
    "BULK_NOTIFICATION_MAX_RECIPIENTS": ("request_sizes", 1000),
    "TELEGRAM_LOGIN_IP_RATE_LIMIT": ("general_rate_limits", "20/hour"),
    "TELEGRAM_LOGIN_ACCOUNT_RATE_LIMIT": ("general_rate_limits", 10),
    "CHECK_DELIVERY_ADDRESS_RATE_LIMIT": ("general_rate_limits", "60/hour"),
    "CHECK_DELIVERY_COORDINATES_RATE_LIMIT": ("general_rate_limits", "600/hour"),
    "ONBOARDING_NUDGE_TAPS_PER_HOUR": ("general_rate_limits", 30),
}


def _redis(app):
    return redis.from_url(app.config["REDIS_URL"], decode_responses=True)


def _save(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, keys):  # noqa: F811
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refused_keys(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


@pytest.fixture
def counters(app):
    """`rate_limit` Redis counters a test passes through; deleted before and after (the test Redis DB is shared)."""
    keys = []

    def use(key):
        _redis(app).delete(key)
        keys.append(key)
        return key

    yield use
    if keys:
        _redis(app).delete(*keys)


# --------------------------------------------------------------------------------------------------------- zero rows


def test_with_no_saved_value_every_setting_is_what_its_reader_held_before(app, db, admin):  # noqa: F811
    rows = _rows(app, admin)
    for key, (section, value) in BEFORE_THE_SETTINGS_PAGE.items():
        assert get_setting(key) == value, key
        row = rows[key]
        assert (row["group"], row["section"], row["apply"]) == ("security", section, "live"), key
        assert (row["default_value"], row["effective_value"]) == (value, value), key

    # The form token life is the environment's config value (CSRF_TIME_LIMIT, else 3600), as Flask-WTF read it.
    configured = dict.__getitem__(app.config, "WTF_CSRF_TIME_LIMIT")
    assert (rows["WTF_CSRF_TIME_LIMIT"]["section"], rows["WTF_CSRF_TIME_LIMIT"]["effective_value"]) == (
        "tokens",
        configured,
    )
    assert app.test_client().get("/api/v1/csrf-token").get_json()["expires_in"] == configured


def test_values_out_of_range_are_refused_and_nothing_changes(app, db, admin):  # noqa: F811
    errors = _refused_keys(app, admin, {"TELEGRAM_LOGIN_MAX_AGE_SECONDS": 10, "ADMIN_BULK_ACTION_MAX_ITEMS": 0})
    assert set(errors) == {"TELEGRAM_LOGIN_MAX_AGE_SECONDS", "ADMIN_BULK_ACTION_MAX_ITEMS"}
    assert set(_refused_keys(app, admin, {"TELEGRAM_LOGIN_IP_RATE_LIMIT": "twenty an hour"})) == {
        "TELEGRAM_LOGIN_IP_RATE_LIMIT"
    }
    assert get_setting("TELEGRAM_LOGIN_MAX_AGE_SECONDS") == 300
    assert get_setting("TELEGRAM_LOGIN_IP_RATE_LIMIT") == "20/hour"


# ------------------------------------------------------------------------------------- website limits (per address)


def test_the_two_delivery_check_limits_follow_the_page_and_never_share_one_count(app, db, admin):  # noqa: F811
    """Flask-Limiter keys a route's count by the limit itself, so equal limits would merge the two buckets."""
    route = get_qualified_name(app.view_functions["frontend.public_check_delivery"])

    def limits_now(query):
        with app.test_request_context(f"/api/public/check-delivery?{query}"):
            return [item.limit for item in limiter.limit_manager.decorated_limits(route)]

    assert limits_now("address=Chilonzor") == [parse_rate_limit("60/hour")]
    assert limits_now("lat=41.31&lng=69.24") == [parse_rate_limit("600/hour")]

    # The same limit for both, however it is written, is refused, whichever key is saved (each rule reads the other).
    both = {"CHECK_DELIVERY_ADDRESS_RATE_LIMIT", "CHECK_DELIVERY_COORDINATES_RATE_LIMIT"}
    assert set(_refused_keys(app, admin, {"CHECK_DELIVERY_ADDRESS_RATE_LIMIT": "600 per hour"})) == both
    assert set(_refused_keys(app, admin, {"CHECK_DELIVERY_COORDINATES_RATE_LIMIT": "60/hour"})) == both

    _save(
        app, admin, {"CHECK_DELIVERY_ADDRESS_RATE_LIMIT": "30/hour", "CHECK_DELIVERY_COORDINATES_RATE_LIMIT": "90/hour"}
    )
    assert limits_now("address=Chilonzor") == [parse_rate_limit("30/hour")]
    assert limits_now("lat=41.31&lng=69.24") == [parse_rate_limit("90/hour")]

    _reset(app, admin, ["CHECK_DELIVERY_ADDRESS_RATE_LIMIT", "CHECK_DELIVERY_COORDINATES_RATE_LIMIT"])
    assert limits_now("address=Chilonzor") == [parse_rate_limit("60/hour")]


def test_the_open_on_website_per_address_limit_follows_the_page(app, db, admin):  # noqa: F811
    route = get_qualified_name(app.view_functions["frontend.telegram_login_page"])

    def limits_now():
        with app.test_request_context(TELEGRAM_LOGIN_PATH):
            return [item.limit for item in limiter.limit_manager.decorated_limits(route)]

    assert limits_now() == [parse_rate_limit("20/hour")]
    _save(app, admin, {"TELEGRAM_LOGIN_IP_RATE_LIMIT": "5/minute"})
    assert limits_now() == [parse_rate_limit("5/minute")]


# ------------------------------------------------------------------------------------------- "Open on website"


@pytest.fixture
def telegram_customer(app, db, sample_user, monkeypatch):
    """sample_user with Telegram account TG_ID; the bot token signs the taps; no replay mark or counter left over."""
    monkeypatch.setitem(app.config, "TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    sample_user.telegram_id = str(TG_ID)
    db.session.commit()

    def _clean():
        r = _redis(app)
        for key in list(r.scan_iter(match="bs:telegram_login_*")):
            r.delete(key)

    _clean()
    yield sample_user
    _clean()


def _tap(app, age_seconds, now=None):
    """The bot's "Open on website" button as Telegram opens it, `age_seconds` before `now` (default: the clock now)."""
    auth_date = (int(time.time()) if now is None else now) - age_seconds
    fields = {"id": str(TG_ID), "first_name": "Ali", "auth_date": str(auth_date)}
    signed = telegram_signed(fields, TELEGRAM_BOT_TOKEN)
    query = "&".join(f"{key}={value}" for key, value in [("next", "/my-account"), *signed.items()])
    return app.test_client().get(f"{TELEGRAM_LOGIN_PATH}?{query}")


def test_the_open_on_website_life_follows_the_page(app, db, admin, telegram_customer):  # noqa: F811
    stale = _tap(app, 400)
    assert stale.status_code == 403 and not _jwt_set_cookies(stale)  # older than the 300 s it had

    _save(app, admin, {"TELEGRAM_LOGIN_MAX_AGE_SECONDS": 600})
    assert _jwt_set_cookies(_tap(app, 401))  # signed in
    replay_marks = list(_redis(app).scan_iter(match="bs:telegram_login_hash:*"))
    assert len(replay_marks) == 1 and 600 < _redis(app).ttl(replay_marks[0]) <= 630  # the life + 30 s of skew


def test_the_open_on_website_sign_ins_per_customer_follow_the_page(app, db, admin, telegram_customer):  # noqa: F811
    _save(app, admin, {"TELEGRAM_LOGIN_ACCOUNT_RATE_LIMIT": 2})

    # Three different taps: ages from ONE instant. Each tap reading the clock afresh repeats an auth_date (so a hash)
    # whenever a slow request lets the second tick over, and a repeated hash is a replay (200, no cookies), not a 429.
    now = int(time.time())
    answers = [_tap(app, seconds, now) for seconds in (1, 2, 3)]

    assert [bool(_jwt_set_cookies(answer)) for answer in answers] == [True, True, False]
    assert answers[2].status_code == 429


# ------------------------------------------------------------------------------------------------ links and codes


def test_the_connect_telegram_link_life_follows_the_page(app, db, admin, sample_user, auth_token):  # noqa: F811
    _save(app, admin, {"WEB_TELEGRAM_LINK_TTL_SECONDS": 1200})

    resp = _issue(app, auth_token)

    assert resp.status_code == 200 and resp.get_json()["data"]["expires_in"] == 1200
    ttl = _redis(app).ttl(RedisKeyspace.customer_telegram_link(_link_token(resp)))
    assert 1190 < ttl <= 1200


def test_the_staff_invite_life_follows_the_page(app, db, admin, sample_user):  # noqa: F811
    sample_user.staff_roles = ["delivery_driver"]
    db.session.commit()

    def invite(**extra):
        response = app.test_client(use_cookies=False).post(
            "/api/v1/admin/staff/invite-link",
            json={"user_id": sample_user.id, "role": "delivery_driver", **extra},
            headers=admin,
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        data = response.get_json()["data"]
        return data["expires_in_seconds"], _redis(app).ttl(RedisKeyspace.staff_bot_invite(data["invite_token"]))

    seconds, ttl = invite()
    assert seconds == 900 and 890 < ttl <= 900

    _save(app, admin, {"STAFF_INVITE_LINK_TTL_SECONDS": 7200})
    seconds, ttl = invite()
    assert seconds == 7200 and 7190 < ttl <= 7200


def test_a_caller_cannot_choose_the_staff_invite_life(app, db, admin, sample_user):  # noqa: F811
    """Owner decision 40i (2026-12-14): the API took a `ttl_seconds` from the body (the admin UI never sends one), so
    any caller could mint a week-long invite past the page's value. Longer or shorter, the page's value applies."""
    sample_user.staff_roles = ["delivery_driver"]
    db.session.commit()

    for asked in (604800, 60, "junk"):
        response = app.test_client(use_cookies=False).post(
            "/api/v1/admin/staff/invite-link",
            json={"user_id": sample_user.id, "role": "delivery_driver", "ttl_seconds": asked},
            headers=admin,
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        data = response.get_json()["data"]
        assert data["expires_in_seconds"] == 900, asked
        assert 890 < _redis(app).ttl(RedisKeyspace.staff_bot_invite(data["invite_token"])) <= 900


def test_wrong_card_codes_follow_the_page(app, db, admin):  # noqa: F811
    service = CardTokenService(payme_provider=None, redis_client=_redis(app))
    token = "card-token-settings-test"
    key = service._get_verification_attempts_key(token)
    _redis(app).delete(key)
    try:
        assert service.get_verification_attempts_remaining(token) == 3
        _save(app, admin, {"CARD_CODE_MAX_ATTEMPTS": 5, "CARD_CODE_ATTEMPTS_TTL_SECONDS": 1800})
        assert service.get_verification_attempts_remaining(token) == 5
        assert service.increment_verification_attempts(token) == 4
        assert 1790 < _redis(app).ttl(key) <= 1800
    finally:
        _redis(app).delete(key)


def test_the_form_token_life_follows_the_page(app, db, admin):  # noqa: F811
    _save(app, admin, {"WTF_CSRF_TIME_LIMIT": 1800})
    assert app.test_client().get("/api/v1/csrf-token").get_json()["expires_in"] == 1800


SEVEN_DAYS = 7 * 86400  # SESSION_RECORD_MIN_LIFETIME_DAYS with no saved value (owner decision 19; 30 before)


def _session_keys(app, user):
    return list(_redis(app).scan_iter(match=f"session:{user.id}:*"))


def _clear_sessions(app, user):
    for key in _session_keys(app, user):
        _redis(app).delete(key)


def test_a_session_record_lives_seven_days_or_until_its_login_ends(app, db, admin, sample_user):  # noqa: F811
    """A refresh needs the session's Redis record (`_validate_session`). With no saved value the record lives 7 days,
    production's login lifetime (TestingConfig's login lasts 2 h); a login lifetime saved longer than that keeps the
    record until the refresh token's own exp."""

    def record_ttl():
        _clear_sessions(app, sample_user)
        sign_in(app, sample_user.email, OLD_PASSWORD)
        (key,) = _session_keys(app, sample_user)
        return _redis(app).ttl(key)

    assert SEVEN_DAYS - 10 < record_ttl() <= SEVEN_DAYS

    _save(app, admin, {"JWT_REFRESH_TOKEN_EXPIRES": 40 * 86400})
    assert 40 * 86400 - 10 < record_ttl() <= 40 * 86400
    _clear_sessions(app, sample_user)


def test_shortening_the_login_lifetime_never_ends_a_login_that_already_exists(
    app, db, admin, sample_user  # noqa: F811
):
    """A 40-day login made 35 days ago keeps its end time when the admin shortens the lifetime to a day: the daily
    cleanup keeps its record and the next refresh is answered. A record past both its 7 days and its token's exp
    (or one written before the exp was recorded) is cleaned as before."""
    _clear_sessions(app, sample_user)
    _save(app, admin, {"JWT_REFRESH_TOKEN_EXPIRES": 40 * 86400})
    tokens = sign_in(app, sample_user.email, OLD_PASSWORD)
    (key,) = _session_keys(app, sample_user)
    record = json.loads(_redis(app).get(key))
    record["created_at"] = (datetime.now(timezone.utc) - timedelta(days=35)).isoformat()
    _redis(app).set(key, json.dumps(record), keepttl=True)

    _save(app, admin, {"JWT_REFRESH_TOKEN_EXPIRES": 86400})
    cleanup_expired_sessions_task.run()

    assert _redis(app).exists(key)
    response = refresh(app, tokens)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert 40 * 86400 - 60 < _redis(app).ttl(key) <= 40 * 86400

    # Past its token's exp too: cleaned. So is a 35-day-old record that never recorded an exp.
    record["refresh_expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    _redis(app).set(key, json.dumps(record))
    cleanup_expired_sessions_task.run()
    assert not _redis(app).exists(key)

    del record["refresh_expires_at"]
    _redis(app).set(key, json.dumps(record))
    cleanup_expired_sessions_task.run()
    assert not _redis(app).exists(key)
    _clear_sessions(app, sample_user)


# ------------------------------------------------------------------------------------------------- request sizes


def test_the_admin_bulk_action_size_follows_the_page(app, db, admin, admin_user, counters):  # noqa: F811
    counters(f"rate_limit:perform_bulk_action:{admin_user.id}")
    _save(app, admin, {"ADMIN_BULK_ACTION_MAX_ITEMS": 2})

    response = app.test_client(use_cookies=False).post(
        "/api/v1/admin/bulk-actions",
        json={"action": "activate", "target_type": "user", "target_ids": [1, 2, 3]},
        headers=admin,
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert "Maximum 2 items" in response.get_data(as_text=True)


def test_the_order_bulk_action_size_follows_the_page(app, db, admin, admin_user, counters):  # noqa: F811
    counters(f"rate_limit:bulk_order_action:{admin_user.id}")
    _save(app, admin, {"ORDER_BULK_ACTION_MAX_ORDERS": 2})

    response = app.test_client(use_cookies=False).post(
        "/api/v1/orders/bulk-action", json={"action": "confirm", "order_ids": [1, 2, 3]}, headers=admin
    )

    assert response.status_code == 400, response.get_data(as_text=True)


def test_the_bulk_notification_size_follows_the_page(app, db, admin, counters):  # noqa: F811
    counters("rate_limit:send_bulk_notification:127.0.0.1")
    _save(app, admin, {"BULK_NOTIFICATION_MAX_RECIPIENTS": 2})

    response = app.test_client(use_cookies=False).post(
        "/api/v1/notifications/bulk-send", json={"user_ids": [1, 2, 3], "template_code": "any"}, headers=admin
    )

    assert response.status_code == 400, response.get_data(as_text=True)
    assert "max 2" in response.get_data(as_text=True)


def test_the_cart_product_lookup_takes_a_full_cart(app, db, admin, sample_product):  # noqa: F811
    """POST /products/bulk (cart.js, checkout.js) takes as many products as a cart may hold: MAX_CART_ITEMS, never
    fewer than the 50 it always took (a browser cart may already hold more lines than a lowered cap)."""
    url = "/api/v1/products/bulk"
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 50}).status_code == 200
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 51}).status_code == 400

    _save(app, admin, {"MAX_CART_ITEMS": 2})
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 50}).status_code == 200
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 51}).status_code == 400

    # The staff basket may never be below the order limit (owner decision 17), so it rises with it.
    _save(app, admin, {"MAX_ORDER_ITEMS": 60, "MAX_CART_ITEMS": 60, "BASKET_ITEMS_MAX": 60})
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 60}).status_code == 200
    assert app.test_client().post(url, json={"product_ids": [sample_product.id] * 61}).status_code == 400


# --------------------------------------------------------------------------------------------- per-customer taps


def test_reminder_taps_per_customer_follow_the_page(app, client, db, admin, nudge_clock, counters):  # noqa: F811
    nudge_clock(NOW)
    user = make_customer(db, telegram=True)
    counters(f"rate_limit:record_nudge_tap:{user.id}")
    _save(app, admin, {"ONBOARDING_NUDGE_TAPS_PER_HOUR": 5})

    statuses = [
        client.post(
            "/api/v1/onboarding/nudge-taps",
            headers=customer_headers(app, user),
            json={"action": "continued", "ladder": "registration"},
        ).status_code
        for _ in range(6)
    ]

    assert statuses == [200] * 5 + [429]


# ------------------------------------------------------------------------------------------- session health check


def test_the_session_health_check_warns_at_the_saved_thresholds(app, db, admin, sample_user):  # noqa: F811
    now = datetime.now(timezone.utc)
    for n in range(3):
        db.session.add(
            UserSession(user_id=sample_user.id, session_token=f"health-{n}", expires_at=now + timedelta(hours=1))
        )
    db.session.commit()

    assert session_cleanup_health_check.run()["status"] == "healthy"

    _save(app, admin, {"SESSION_HEALTH_MAX_SESSIONS": 2})
    result = session_cleanup_health_check.run()
    assert result["status"] == "warning"
    assert [line for line in result["warnings"] if line.startswith("High number of total sessions")]
