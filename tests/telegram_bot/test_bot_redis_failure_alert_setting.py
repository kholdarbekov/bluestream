"""The admin's Redis failure alert interval (REDIS_FAILURE_ALERT_COOLDOWN_SECONDS, group `system`) reaches the bots.

Saved the way the admin UI saves it (`PATCH /api/v1/admin/settings`), read by the bot the way it reads in production
(`load_settings_snapshot` on its tick, against the real `app_settings` table), then the two bot paths that alert on a
Redis failure are driven: `shared.redis_failure.report_redis_failure` (token cache, flow state, webhooks of both bots)
and the customer bot's rate limiter. One alert went out a minute ago: with no override (300 s) the repeat stays quiet;
with the admin's 30 s it goes out.
"""

from datetime import datetime, timedelta, timezone

import pytest

import utils as utils_module
from shared import redis_failure
from tests.telegram_bot.test_bot_limit_and_language_settings import _save, admin, bot_reads_the_table  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _a_minute_ago():
    return datetime.now(timezone.utc) - timedelta(minutes=1)


def _shared_reporter_alerts(monkeypatch):
    """`report_redis_failure` once, a minute after the same failure was last alerted; returns what it logged."""
    monkeypatch.setattr(redis_failure, "_last_alert_at", {"token_manager.store_tokens:cache": _a_minute_ago()})
    logged = []
    monkeypatch.setattr(redis_failure.logger, "critical", lambda message, *args: logged.append(message % args))
    redis_failure.report_redis_failure("token_manager.store_tokens", "connection refused", tier="cache")
    return logged


def _rate_limiter_alerts(monkeypatch):
    limiter = utils_module.RateLimiter()
    limiter._last_fail_alert_at = _a_minute_ago()
    logged = []
    monkeypatch.setattr(utils_module.logger, "critical", lambda message, *args: logged.append(message % args))
    limiter._report_redis_failure("connection unavailable")
    return logged


async def test_the_bots_repeat_a_redis_failure_alert_after_the_admins_interval(
    app, admin, bot_reads_the_table, monkeypatch  # noqa: F811
):
    await bot_reads_the_table()
    assert _shared_reporter_alerts(monkeypatch) == [], "no override: one alert per 300 s, as before"
    assert _rate_limiter_alerts(monkeypatch) == []

    _save(app, admin, {"REDIS_FAILURE_ALERT_COOLDOWN_SECONDS": 30})
    await bot_reads_the_table()

    assert len(_shared_reporter_alerts(monkeypatch)) == 1
    assert len(_rate_limiter_alerts(monkeypatch)) == 1
