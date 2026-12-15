"""The staff bot's token cache follows the Settings page (security group): it renews an access token
TOKEN_REFRESH_BUFFER_SECONDS before it ends, and keeps a cache entry only as long as its refresh token can renew the
login (the backend's JWT_REFRESH_TOKEN_EXPIRES, carried in the token's exp)."""

import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from shared import business_config
from tests.settings_overrides import push_settings
from staff_bot.token_manager import TokenManager

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


def _jwt_with_exp(exp: int) -> str:
    def _b64(payload: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")

    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'exp': exp})}.signature"


class _RecordingRedis:
    def __init__(self):
        self.ttls = {}

    async def setex(self, key, ttl, value):
        self.ttls[key] = ttl
        return True

    async def set(self, *_args, **_kwargs):
        return True

    async def delete(self, *_args):
        return 1


def _now():
    return int(datetime.now(timezone.utc).timestamp())


def _manager(access_left):
    manager = TokenManager("redis://localhost:6379/1")
    manager.redis = _RecordingRedis()
    manager._connected = True
    manager.get_cached_tokens = AsyncMock(return_value={
        "access_token": "old-access", "refresh_token": "good-refresh",
        "access_expires_at": _now() + access_left, "refresh_expires_at": _now() + 86400,
    })
    manager.store_tokens = AsyncMock(return_value=True)
    return manager


def _api():
    api = AsyncMock()
    api.refresh_token = AsyncMock(return_value=SimpleNamespace(
        success=True, status_code=200, data={"access_token": "new-access", "expires_in": 1800},
    ))
    return api


async def test_a_tap_renews_the_token_within_the_saved_early_renewal():
    assert business_config.TOKEN_REFRESH_BUFFER_SECONDS == 300
    # Zero rows: 600 s left is outside the 300 s renewal window, so the cached token is used.
    assert await _manager(600).get_valid_token(telegram_id=5101, api_client=_api()) == "old-access"


async def test_a_saved_longer_early_renewal_renews_sooner(monkeypatch):
    push_settings(monkeypatch, TOKEN_REFRESH_BUFFER_SECONDS=900)
    api = _api()

    assert await _manager(600).get_valid_token(telegram_id=5102, api_client=api) == "new-access"
    api.refresh_token.assert_awaited_once()


async def test_the_cache_entry_lives_as_long_as_the_refresh_token():
    manager = TokenManager("redis://localhost:6379/1")
    manager.redis = _RecordingRedis()
    manager._connected = True
    now = _now()

    await manager.store_tokens(5103, _jwt_with_exp(now + 1800), _jwt_with_exp(now + 7 * 86400))

    [ttl] = manager.redis.ttls.values()
    assert 7 * 86400 - 5 <= ttl <= 7 * 86400


async def test_an_undecodable_refresh_token_is_cached_only_for_the_access_lifetime():
    manager = TokenManager("redis://localhost:6379/1")
    manager.redis = _RecordingRedis()
    manager._connected = True

    await manager.store_tokens(5104, "not-a-jwt", "not-a-jwt-either", expires_in=1800)

    [ttl] = manager.redis.ttls.values()
    assert 1795 <= ttl <= 1800
