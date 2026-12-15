"""Cache lifetimes on the Settings page (group `system`, section `caches`, spec 2026-12-13 §8): the backend's Redis
translation cache per key category, the `@cache_response` API caches and the public pages' `Cache-Control: max-age`.

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then drives the real
consumer: `get_translation` writing the Redis cache, the public API routes the bot and website call, and the public
machine-readable pages. With no override rows every consumer does what it did before the page existed.
"""

import pytest
import redis
from flask import current_app

from business_app.models.loyalty import LoyaltyProgram
from business_app.models.translation import Translation
from business_app.utils.translations import translation_service
from shared.settings import get_setting
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

TODAYS_VALUES = {
    "TRANSLATION_CACHE_TTL_LANDING_SECONDS": 259200,
    "TRANSLATION_CACHE_TTL_UI_SECONDS": 86400,
    "TRANSLATION_CACHE_TTL_TELEGRAM_SECONDS": 3600,
    "TRANSLATION_CACHE_TTL_EMAIL_SECONDS": 86400,
    "TRANSLATION_CACHE_TTL_SMS_SECONDS": 86400,
    "TRANSLATION_CACHE_TTL_GENERAL_SECONDS": 3600,
    "API_CACHE_CATEGORIES_SECONDS": 300,
    "API_CACHE_FEATURED_PRODUCTS_SECONDS": 600,
    "API_CACHE_POPULAR_PRODUCTS_SECONDS": 1800,
    "API_CACHE_BLOG_LIST_SECONDS": 300,
    "API_CACHE_BLOG_POST_SECONDS": 600,
    "API_CACHE_LOYALTY_SECONDS": 3600,
    "API_CACHE_NOTIFICATION_TEMPLATES_SECONDS": 3600,
    "WEB_API_CATALOG_CACHE_SECONDS": 3600,
    "WEB_CHECK_DELIVERY_CACHE_SECONDS": 300,
    "WEB_LOYALTY_FEED_CACHE_SECONDS": 900,
}

IN_ZONE = (41.31, 69.28)  # central Tashkent


def test_zero_rows_keep_todays_values(app):
    assert {key: get_setting(key) for key in TODAYS_VALUES} == TODAYS_VALUES


def _redis():
    return redis.from_url(current_app.config["REDIS_URL"])


def _saved(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _ttl(pattern):
    keys = _redis().keys(pattern)
    assert len(keys) == 1, keys
    return _redis().ttl(keys[0])


# ── Translation cache ─────────────────────────────────────────────────────


def _translation(db, key, value):
    db.session.add(Translation(key=key, language="uz", value=value, category=key.split(".")[0], is_active=True))
    db.session.commit()


def test_translation_cache_lifetime_follows_the_keys_category(app, db, admin):  # noqa: F811
    _translation(db, "landing.cachetest.title", "Toza suv")
    _translation(db, "email.cachetest.subject", "Buyurtma")
    _translation(db, "cachetest_undotted", "Salom")

    # Zero rows: landing keeps 3 days, an undotted key the general hour.
    assert translation_service.get_translation("landing.cachetest.title", "uz") == "Toza suv"
    assert 3600 < _ttl("translations:uz:landing.cachetest.title") <= 259200
    assert translation_service.get_translation("cachetest_undotted", "uz") == "Salom"
    assert 600 < _ttl("translations:uz:cachetest_undotted") <= 3600

    _redis().flushdb()
    _saved(
        app,
        admin,
        {"TRANSLATION_CACHE_TTL_LANDING_SECONDS": 120, "TRANSLATION_CACHE_TTL_GENERAL_SECONDS": 600},
    )

    translation_service.get_translation("landing.cachetest.title", "uz")
    translation_service.get_translation("email.cachetest.subject", "uz")
    translation_service.get_translation("cachetest_undotted", "uz")
    assert 0 < _ttl("translations:uz:landing.cachetest.title") <= 120
    assert 600 < _ttl("translations:uz:email.cachetest.subject") <= 86400  # its own key, untouched
    assert 120 < _ttl("translations:uz:cachetest_undotted") <= 600


def test_translation_cache_lifetime_has_a_floor(app, admin):  # noqa: F811
    response = _patch(app, admin, {"TRANSLATION_CACHE_TTL_UI_SECONDS": 10})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert get_setting("TRANSLATION_CACHE_TTL_UI_SECONDS") == 86400


# ── API response cache (@cache_response) ──────────────────────────────────


@pytest.fixture
def program(db):
    row = LoyaltyProgram(
        name="Aqua Club", is_active=True, is_default=True, uzs_per_point=250,
        signup_bonus=200, referral_bonus=500, birthday_bonus=200,
        points_expiry_days=365, min_redemption_points=200,
    )
    db.session.add(row)
    db.session.commit()
    return row


PROGRAMS = "/api/v1/loyalty/programs?lang=en"
PROGRAMS_KEYS = "response:*:/api/v1/loyalty/programs*"


def _program_names(app):
    response = _client(app).get(PROGRAMS)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_api_response_cache_lifetime_is_the_setting(app, db, admin, program):  # noqa: F811
    _program_names(app)
    assert 600 < _ttl(PROGRAMS_KEYS) <= 3600  # zero rows: an hour, as before

    _redis().flushdb()
    _saved(app, admin, {"API_CACHE_LOYALTY_SECONDS": 90})
    _program_names(app)
    assert 0 < _ttl(PROGRAMS_KEYS) <= 90


def test_api_response_cache_zero_turns_the_route_cache_off(app, db, admin, program):  # noqa: F811
    first = _program_names(app)
    assert _redis().keys(PROGRAMS_KEYS)  # cached under the default

    _saved(app, admin, {"API_CACHE_LOYALTY_SECONDS": 0})
    program.name = "Aqua Club Plus"
    db.session.commit()

    # The entry cached before the change is not served: 0 reads nothing and writes nothing.
    second = _program_names(app)
    assert "Aqua Club Plus" in str(second) and "Aqua Club Plus" not in str(first)
    _redis().flushdb()
    _program_names(app)
    assert _redis().keys(PROGRAMS_KEYS) == []


def test_api_response_cache_refuses_more_than_a_day(app, admin):  # noqa: F811
    response = _patch(app, admin, {"API_CACHE_CATEGORIES_SECONDS": 86401})
    assert response.status_code == 400, response.get_data(as_text=True)


# ── Public pages' Cache-Control ───────────────────────────────────────────


def test_public_pages_max_age_is_the_setting(app, db, admin, program):  # noqa: F811
    check_delivery = f"/api/public/check-delivery?lat={IN_ZONE[0]}&lng={IN_ZONE[1]}"
    pages = {
        "/.well-known/api-catalog": ("WEB_API_CATALOG_CACHE_SECONDS", 3600),
        check_delivery: ("WEB_CHECK_DELIVERY_CACHE_SECONDS", 300),
        "/api/public/loyalty.json": ("WEB_LOYALTY_FEED_CACHE_SECONDS", 900),
    }

    def cache_control(path):
        response = _client(app).get(path)
        assert response.status_code == 200, (path, response.get_data(as_text=True)[:300])
        return response.headers["Cache-Control"]

    for path, (_key, today) in pages.items():
        assert cache_control(path) == f"public, max-age={today}"

    _saved(app, admin, {key: index * 60 for index, (key, _today) in enumerate(pages.values())})

    for index, path in enumerate(pages):
        assert cache_control(path) == f"public, max-age={index * 60}"
