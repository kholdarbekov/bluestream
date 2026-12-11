"""The owner's idle windows (spec 2026-12-08 §3) are what the real bot declares."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import utils
from flow_timeouts import (
    ITEM_MANAGEMENT_TIMEOUT_S,
    PHONE_VERIFICATION_TIMEOUT_S,
    REGISTRATION_BACKSTOP_S,
    SUBSCRIPTION_CREATION_TIMEOUT_S,
    UPDATE_ITEM_TIMEOUT_S,
    WEB_LINK_CARD_TIMEOUT_S,
)
from handlers.profile import PHONE_OTP_ARMED_AT, ProfileHandlers
from shared.business_config import OTP_EXPIRY_SECONDS
from tests.telegram_bot.ptb_harness import build_bot_harness

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EXPECTED = {
    "registration": REGISTRATION_BACKSTOP_S,
    "phone_verification": PHONE_VERIFICATION_TIMEOUT_S,
    "subscription_creation": SUBSCRIPTION_CREATION_TIMEOUT_S,
    "item_management": ITEM_MANAGEMENT_TIMEOUT_S,
    "update_item": UPDATE_ITEM_TIMEOUT_S,
}


async def test_conversation_timeouts_match_owner_decisions(monkeypatch):
    bot = await build_bot_harness(monkeypatch)
    for name, seconds in EXPECTED.items():
        assert bot.conversation(name).conversation_timeout == seconds, name

    # The owner's literal values, stated once.
    assert REGISTRATION_BACKSTOP_S == 604800
    assert PHONE_VERIFICATION_TIMEOUT_S == 900
    assert SUBSCRIPTION_CREATION_TIMEOUT_S == 3600
    assert ITEM_MANAGEMENT_TIMEOUT_S == UPDATE_ITEM_TIMEOUT_S == 1800
    assert WEB_LINK_CARD_TIMEOUT_S == 600


def _ago(**kw) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


def test_pin_prompt_window_is_a_day():
    assert utils.AWAITING_LOCATION_STALE_MINUTES == 1440
    assert not utils.is_awaiting_location_stale(_ago(hours=23))
    assert utils.is_awaiting_location_stale(_ago(hours=25))


def test_bot_code_prompt_lives_as_long_as_its_code():
    assert OTP_EXPIRY_SECONDS == 300
    assert not ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=4)})
    assert ProfileHandlers.phone_code_expired({PHONE_OTP_ARMED_AT: _ago(minutes=6)})
