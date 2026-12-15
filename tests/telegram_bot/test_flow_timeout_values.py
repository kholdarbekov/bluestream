"""The owner's idle windows (spec 2026-12-08 §3) are what the real bot declares."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import utils
from handlers.conversation_states import WEB_LINK_CONFIRM
from handlers.profile import PHONE_OTP_ARMED_AT, ProfileHandlers
from shared.business_config import OTP_EXPIRY_SECONDS
from shared.settings import get_setting
from tests.telegram_bot.ptb_harness import build_bot_harness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

# The owner's values (spec 2026-12-08 §3), now the defaults of their settings (shared/settings/defs/bots.py).
OWNER_DECISIONS = {
    "registration": ("REGISTRATION_BACKSTOP_S", 604800),
    "phone_verification": ("PHONE_VERIFICATION_TIMEOUT_S", 900),
    "subscription_creation": ("SUBSCRIPTION_CREATION_TIMEOUT_S", 3600),
    "item_management": ("ITEM_MANAGEMENT_TIMEOUT_S", 1800),
    "update_item": ("UPDATE_ITEM_TIMEOUT_S", 1800),
}


async def test_conversation_timeouts_match_owner_decisions(monkeypatch):
    """No override (an empty Settings page): every flow keeps the owner's idle window."""
    bot = await build_bot_harness(monkeypatch)
    for name, (key, seconds) in OWNER_DECISIONS.items():
        assert get_setting(key) == seconds, key
        assert bot.conversation(name).conversation_timeout == seconds, name
    assert get_setting("WEB_LINK_CARD_TIMEOUT_S") == 600
    assert bot.conversation("registration").timeout_for(WEB_LINK_CONFIRM) == 600


def _ago(**kw) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


def test_pin_prompt_window_is_a_day():
    assert get_setting("AWAITING_LOCATION_STALE_MINUTES") == 1440
    assert not utils.is_awaiting_location_stale(_ago(hours=23))
    assert utils.is_awaiting_location_stale(_ago(hours=25))


def test_bot_code_prompt_lives_as_long_as_its_code():
    assert OTP_EXPIRY_SECONDS == 300
    assert not ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=4)})
    assert ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=6)})


def test_bot_code_prompt_follows_the_admins_code_life():
    """The bot's store is pushed the admin's rows (shared.settings.bot_sync); the prompt reads the code life now."""
    from shared.settings import store

    store.set_snapshot({"OTP_EXPIRY_SECONDS": 120})
    assert ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=3)})
    assert not ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=1)})

    store.set_snapshot({})  # reset on the page: today's five minutes again
    assert not ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=3)})
