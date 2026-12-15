"""The admin's Settings-page values for the bots' limits, backend calls and fallback language reach the bots
(spec 2026-12-13, group `bots`).

Each test saves on the page the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then
the bot reads the saved rows the way it does in production: `shared.settings.bot_sync.load_settings_snapshot` runs
its own SQL, here against the real `app_settings` table the request wrote. The consumer is then driven for real:
the customer bot's catch-all text handler through the PTB dispatcher (its Redis-backed message limit), the real
`OTPRateLimiter` against Redis, and the real `Translation` classes of both bots. A reset brings today's behaviour back.
"""

import random

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import text

# Module-level, before anything below touches them, so `utils`, `i18n` and `config` resolve as the BOT's versions.
import bot as bot_module  # noqa: F401
import i18n as tg_i18n_module
import utils as utils_module
from shared.enums import UserStatus
from shared.settings import get_setting, store
from shared.settings.bot_sync import load_settings_snapshot
from staff_bot import i18n as staff_i18n_module
from tests.telegram_bot.ptb_harness import build_bot_harness
from tests.telegram_bot.test_support_and_text_routing import (
    SUPPORT_ENDPOINT,
    StatefulDatabase,
    _reconnect_the_rate_limiter_in_this_event_loop,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
LIMIT_REPLY = "Juda ko'p so'rov. Biroz kuting."


class AppSettingsTable:
    """The bot's SQL seam (`db_manager.fetchall`) answered by the real table the admin's save wrote."""

    def __init__(self, db):
        self.db = db

    async def fetchall(self, query, *args):
        return [dict(row._mapping) for row in self.db.session.execute(text(query))]


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def bot_reads_the_table(db, monkeypatch):
    """A bot process has no pull loader: it re-reads the rows on its JobQueue tick. Returns that tick."""
    monkeypatch.setattr(store, "_loader", None)
    table = AppSettingsTable(db)

    async def tick():
        assert await load_settings_snapshot(table) is True

    return tick


def _save(app, admin, changes):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _reset(app, admin, *keys):
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": list(keys)}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _fresh_customer_id():
    """A telegram id no earlier run left a Redis window for (the limiter counts in the shared test Redis)."""
    return random.randint(880_000_000, 889_999_999)


async def test_the_admins_message_limit_holds_back_a_customer_in_the_bot(app, admin, bot_reads_the_table, monkeypatch):
    _save(app, admin, {"TELEGRAM_RATE_LIMIT_REQUESTS": 2})
    await bot_reads_the_table()
    _reconnect_the_rate_limiter_in_this_event_loop(monkeypatch)
    bot = await build_bot_harness(
        monkeypatch,
        translations={"telegram.bot.rate_limit_exceeded": LIMIT_REPLY},
        database=StatefulDatabase(),
    )
    customer_id = _fresh_customer_id()
    customer = bot.updates(user_id=customer_id, chat_id=customer_id)

    for question in ("Salom", "Suv bormi?", "Javob bering"):
        await bot.send(customer.text(question))

    filed = [call.data["content"] for call in bot.backend.calls if call.endpoint == SUPPORT_ENDPOINT]
    assert filed == ["Salom", "Suv bormi?"], "the third message is over the admin's limit of 2"
    assert bot.telegram.texts() == [LIMIT_REPLY]

    # The admin resets it: today's 30 a minute again, on the bot's next settings read, no restart.
    _reset(app, admin, "TELEGRAM_RATE_LIMIT_REQUESTS")
    await bot_reads_the_table()
    await bot.send(customer.text("Rahmat"))
    assert [call.data["content"] for call in bot.backend.calls if call.endpoint == SUPPORT_ENDPOINT][-1] == "Rahmat"


async def test_the_limits_kill_switch_and_redis_down_mode_are_not_on_the_page(app, admin):
    """Kept off the page like the backend's RATELIMIT_ENABLED (docs/settings_exclusions.md §2.3): a save is refused."""
    response = app.test_client(use_cookies=False).patch(
        SETTINGS,
        json={"changes": {"TELEGRAM_RATE_LIMIT_ENABLED": False, "TELEGRAM_RATE_LIMIT_FAIL_MODE": "open"}},
        headers=admin,
    )
    assert response.status_code == 400, response.get_data(as_text=True)
    errors = response.get_json()["data"]["errors"]
    assert set(errors) == {"TELEGRAM_RATE_LIMIT_ENABLED", "TELEGRAM_RATE_LIMIT_FAIL_MODE"}


async def test_the_env_switch_off_lets_every_message_through(app, admin, bot_reads_the_table, monkeypatch):
    """TELEGRAM_RATE_LIMIT_ENABLED=false in the env (config.telegram.rate_limit_enabled) still switches the limit off,
    whatever limit the admin saved."""
    _save(app, admin, {"TELEGRAM_RATE_LIMIT_REQUESTS": 1})
    await bot_reads_the_table()
    monkeypatch.setattr(utils_module.config.telegram, "rate_limit_enabled", False)
    _reconnect_the_rate_limiter_in_this_event_loop(monkeypatch)
    bot = await build_bot_harness(monkeypatch, database=StatefulDatabase())
    customer_id = _fresh_customer_id()
    customer = bot.updates(user_id=customer_id, chat_id=customer_id)

    for question in ("bir", "ikki", "uch"):
        await bot.send(customer.text(question))

    assert [call.data["content"] for call in bot.backend.calls if call.endpoint == SUPPORT_ENDPOINT] == [
        "bir", "ikki", "uch",
    ]


async def test_the_admins_sms_code_limit_is_what_the_bot_enforces(app, admin, bot_reads_the_table, monkeypatch):
    limiter = utils_module.otp_rate_limiter
    for attribute in ("_redis", "_last_connect_attempt"):
        monkeypatch.setattr(limiter, attribute, None)
    monkeypatch.setattr(limiter, "_redis_available", False)
    customer_id = _fresh_customer_id()

    # No override: today's 3 codes per window.
    await bot_reads_the_table()
    assert [await limiter.allow_otp_request(customer_id) for _ in range(4)] == [True, True, True, False]

    _save(app, admin, {"TELEGRAM_OTP_RATE_LIMIT_REQUESTS": 5})
    await bot_reads_the_table()
    assert [await limiter.allow_otp_request(customer_id) for _ in range(2)] == [True, False], (
        "4 counted so far plus this one: the 5th is allowed, the 6th is refused"
    )


async def test_redis_down_follows_the_env_fail_mode(app, monkeypatch):
    """Both limiters read TELEGRAM_RATE_LIMIT_FAIL_MODE from the env (config.telegram.rate_limit_fail_mode) as before
    the Settings page: 'closed' (the default) refuses, 'open' lets through."""
    for limiter in (utils_module.rate_limiter, utils_module.otp_rate_limiter):
        monkeypatch.setattr(limiter, "_redis_available", False)
        monkeypatch.setattr(limiter, "_last_connect_attempt", None)
        monkeypatch.setattr(limiter, "_redis", _DeadRedis())
        monkeypatch.setattr(limiter, "_report_redis_failure", lambda reason: None)

    assert utils_module.config.telegram.rate_limit_fail_mode == "closed"
    assert await utils_module.rate_limiter.allow_request(1) is False
    assert await utils_module.otp_rate_limiter.allow_otp_request(1) is False

    monkeypatch.setattr(utils_module.config.telegram, "rate_limit_fail_mode", "open")
    for limiter in (utils_module.rate_limiter, utils_module.otp_rate_limiter):
        monkeypatch.setattr(limiter, "_last_connect_attempt", None)
    assert await utils_module.rate_limiter.allow_request(1) is True
    assert await utils_module.otp_rate_limiter.allow_otp_request(1) is True


class _DeadRedis:
    async def ping(self):
        raise ConnectionError("redis is down")


def _fresh_limiter(monkeypatch, limiter):
    """The real limiter singleton, reconnecting in this test's event loop (its memoised client is bound to the loop
    it was made on); the production sliding window then runs against the test Redis."""
    for attribute in ("_redis", "_last_connect_attempt"):
        monkeypatch.setattr(limiter, attribute, None)
    monkeypatch.setattr(limiter, "_redis_available", False)


async def test_both_limit_windows_are_as_long_as_the_admin_says(app, admin, bot_reads_the_table, monkeypatch):
    """Each window is how far back a limiter counts, and the life it gives its Redis counter."""
    from shared.redis_keyspace import RedisKeyspace

    message_limiter, code_limiter = utils_module.rate_limiter, utils_module.otp_rate_limiter
    _fresh_limiter(monkeypatch, message_limiter)
    _fresh_limiter(monkeypatch, code_limiter)

    async def windows():
        customer_id = _fresh_customer_id()
        assert await message_limiter.allow_request(customer_id) is True
        assert await code_limiter.allow_otp_request(customer_id) is True
        return (
            await message_limiter._redis.ttl(RedisKeyspace.bot_rate_limit(customer_id)),
            await code_limiter._redis.ttl(RedisKeyspace.bot_otp_rate_limit(customer_id)),
        )

    await bot_reads_the_table()
    message_window, code_window = await windows()
    assert 55 <= message_window <= 60 and 295 <= code_window <= 300, "no override: today's 60 s and 300 s"

    _save(app, admin, {"TELEGRAM_RATE_LIMIT_WINDOW": 7, "TELEGRAM_OTP_RATE_LIMIT_WINDOW": 120})
    await bot_reads_the_table()
    message_window, code_window = await windows()
    assert 2 <= message_window <= 7 and 115 <= code_window <= 120

    _reset(app, admin, "TELEGRAM_RATE_LIMIT_WINDOW", "TELEGRAM_OTP_RATE_LIMIT_WINDOW")
    await bot_reads_the_table()
    message_window, code_window = await windows()
    assert 55 <= message_window <= 60 and 295 <= code_window <= 300


class _CountingDeadRedis:
    def __init__(self):
        self.pings = 0

    async def ping(self):
        self.pings += 1
        raise ConnectionError("redis is down")


@pytest.mark.parametrize("limiter_name", ["rate_limiter", "otp_rate_limiter"])
async def test_redis_reconnect_tries_are_spaced_as_the_admin_says(
    app, admin, bot_reads_the_table, monkeypatch, limiter_name
):
    """After Redis dropped, a limiter tries to reconnect only once the admin's pause has passed since the last try."""
    from datetime import datetime, timedelta, timezone

    limiter = getattr(utils_module, limiter_name)
    redis = _CountingDeadRedis()
    monkeypatch.setattr(limiter, "_redis", redis)
    monkeypatch.setattr(limiter, "_redis_available", False)
    monkeypatch.setattr(limiter, "_report_redis_failure", lambda reason: None)

    async def reconnects_ten_seconds_after_a_failed_try():
        redis.pings = 0
        limiter._last_connect_attempt = datetime.now(timezone.utc) - timedelta(seconds=10)
        await limiter._ensure_redis()
        return redis.pings == 1

    await bot_reads_the_table()
    assert await reconnects_ten_seconds_after_a_failed_try() is False, "no override: today's 30 s pause"

    _save(app, admin, {"TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS": 5})
    await bot_reads_the_table()
    assert await reconnects_ten_seconds_after_a_failed_try() is True

    _reset(app, admin, "TELEGRAM_RATE_LIMIT_REDIS_RETRY_SECONDS")
    await bot_reads_the_table()
    assert await reconnects_ten_seconds_after_a_failed_try() is False


async def test_a_customers_profile_is_reused_as_long_as_the_admin_says(app, admin, bot_reads_the_table, monkeypatch):
    """`user_cache.get` serves a profile cached 100 s ago only while that is within the admin's reuse time."""
    from datetime import datetime, timedelta, timezone

    cache = utils_module.user_cache
    customer_id = _fresh_customer_id()
    profile = {"id": customer_id, "language": "uz"}

    def cached_100_seconds_ago():
        cache.cache[customer_id] = (profile, datetime.now(timezone.utc) - timedelta(seconds=100))
        return cache.get(customer_id)

    try:
        await bot_reads_the_table()
        assert cached_100_seconds_ago() == profile, "no override: today's 300 s"

        _save(app, admin, {"TELEGRAM_USER_CACHE_SECONDS": 60})
        await bot_reads_the_table()
        assert cached_100_seconds_ago() is None

        _save(app, admin, {"TELEGRAM_USER_CACHE_SECONDS": 0})
        await bot_reads_the_table()
        cache.set(customer_id, profile)
        assert cache.get(customer_id) is None, "0: the backend is read every time"

        _reset(app, admin, "TELEGRAM_USER_CACHE_SECONDS")
        await bot_reads_the_table()
        assert cached_100_seconds_ago() == profile
    finally:
        cache.remove(customer_id)


@pytest.mark.parametrize("translation_module", [tg_i18n_module, staff_i18n_module], ids=["customer", "staff"])
async def test_a_text_missing_in_the_readers_language_shows_in_the_admins_fallback(
    app, admin, bot_reads_the_table, translation_module
):
    catalogue = translation_module.Translation()
    catalogue.translations = {"en": {"menu.title": "Main menu"}, "ru": {"menu.title": "Главное меню"}, "uz": {}}

    await bot_reads_the_table()
    assert get_setting("FALLBACK_LANGUAGE") == "en"
    assert catalogue.get("menu.title", "uz") == "Main menu", "today: English"

    _save(app, admin, {"FALLBACK_LANGUAGE": "ru"})
    await bot_reads_the_table()
    assert catalogue.get("menu.title", "uz") == "Главное меню"

    _reset(app, admin, "FALLBACK_LANGUAGE")
    await bot_reads_the_table()
    assert catalogue.get("menu.title", "uz") == "Main menu"


async def test_the_page_refuses_a_language_the_bots_have_no_catalogue_for(app, admin):
    response = app.test_client(use_cookies=False).patch(
        SETTINGS, json={"changes": {"FALLBACK_LANGUAGE": "de"}}, headers=admin
    )
    assert response.status_code == 400
    assert "FALLBACK_LANGUAGE" in response.get_json()["data"]["errors"]
