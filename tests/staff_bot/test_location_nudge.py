"""The smart location nudge: a driver whose position is stale is asked, quietly, to tap the 📍 button.

The backend decides whether the driver is due (`GET /api/v1/staff/delivery/me/location-nudge`, which also publishes the
interval). The bot only asks on a navigation tap (a command, a main-menu label, a hub or route-card navigation
callback), never mid-flow, never with a sound, never two nudges alive in the chat, and backs off 20 -> 40 -> 80 minutes
while the driver ignores it. Driven through the real dispatcher; Telegram, the backend and Redis are the fakes.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from shared.redis_keyspace import KEYSPACE_TIERS, RedisKeyspace
from staff_bot.utils import location_nudge
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, staff_backend_failure
from tests.staff_bot.staff_copy import curated
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    _translation_table,
    build_staff,
    capture_errors,
    menu_label,
    sign_in,
)

NUDGE_ENDPOINT = "/api/v1/staff/delivery/me/location-nudge"
LOCATION_ENDPOINT = "/api/v1/staff/delivery/me/location"
NUDGE_TEXT = "Joylashuvingizni yangilang — pastdagi «📍 Joylashuvim» tugmasini bosing."
SHORT_ACK = "✅ <b>Joylashuv qabul qilindi</b>"
COPY_KEYS = (
    "staff.menu.share_location",
    "staff.delivery.location_nudge",
    "staff.delivery.location_received_short",
    "staff.delivery.location_received",
    "staff.delivery.route_recalculated",
    "staff.delivery.tap_to_see_optimized",
    "staff.help.text",
    "staff.help.delivery",
)
STATE_KEY = RedisKeyspace.staff_bot_location_nudge(DEFAULT_DRIVER_TELEGRAM_ID)


class _FakeRedis:
    """Just enough of redis.asyncio for set/get/delete with ex=."""

    def __init__(self):
        self.store = {}
        self.ttls = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value
        self.ttls[key] = ex

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, key):
        self.store.pop(key, None)


class _Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 11, 5, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, *, minutes=0, seconds=0):
        self.now += timedelta(minutes=minutes, seconds=seconds)


def _due(due=True, interval=1200):
    return lambda _call: {"due": due, "reason": "due" if due else "off_shift", "interval_seconds": interval}


async def _signed_in(monkeypatch, *, roles=("delivery_driver",), redis=True, nudge=None):
    """A signed-in staff member (uz), then Redis and the clock installed, so /start itself is not a probe."""
    table = _translation_table({
        (language, key): curated(key, language) for key in COPY_KEYS for language in ("en", "uz", "ru")
    })
    harness = await build_staff(monkeypatch, roles=list(roles), language="uz", translations=table)
    harness.errors = capture_errors(harness)
    staff, labels = await sign_in(harness)
    harness.redis = _FakeRedis() if redis else None
    monkeypatch.setattr(location_nudge, "_redis", harness.redis)
    harness.clock = _Clock()
    monkeypatch.setattr(location_nudge, "_now", harness.clock)
    harness.backend.route("GET", NUDGE_ENDPOINT, nudge or _due())
    harness.backend.route("POST", LOCATION_ENDPOINT, lambda _c: {"active_deliveries": []})
    harness.help_label = menu_label(labels, "staff.menu.help", "uz")
    return harness, staff


def _nudge_gets(harness):
    return [c for c in harness.backend.calls if c.method == "GET" and c.endpoint == NUDGE_ENDPOINT]


def _nudges(harness):
    return [c for c in harness.telegram.of("sendMessage") if c.text == NUDGE_TEXT]


def _state(harness):
    raw = harness.redis.store.get(STATE_KEY)
    return json.loads(raw) if raw else None


def _deleted_ids(harness):
    return [int(c.params["message_id"]) for c in harness.telegram.of("deleteMessage")]


def _edited_location(staff, latitude, longitude):
    """A live-location tick: Telegram edits the original location message."""
    return staff._build({
        "update_id": staff._next_update_id(),
        "edited_message": staff._message_envelope(
            location={"latitude": latitude, "longitude": longitude, "live_period": 3600},
            edit_date=1_700_000_100,
        ),
    })


@pytest.mark.unit
def test_nudge_state_key_is_declared_in_the_keyspace():
    assert RedisKeyspace.staff_bot_location_nudge(777) == "staff_bot:location_nudge:777"
    assert KEYSPACE_TIERS["staff_bot_location_nudge"].name == "TIER_CACHE"
    assert location_nudge.STATE_TTL_SECONDS == 24 * 3600


@pytest.mark.unit
def test_nudge_copy_seeded_in_three_languages():
    """Both keys are literal in staff_bot (so `/health`'s catalog guard requires them) and seeded with the owner's copy."""
    from pathlib import Path

    from staff_bot.i18n import Translation

    required = Translation._extract_literal_staff_keys(Path(location_nudge.__file__).resolve().parents[1])
    assert {"staff.delivery.location_nudge", "staff.delivery.location_received_short"} <= required
    assert {lang: curated("staff.delivery.location_nudge", lang) for lang in ("en", "uz", "ru")} == {
        "en": "Please update your location — tap «{button}» below.",
        "uz": "Joylashuvingizni yangilang — pastdagi «{button}» tugmasini bosing.",
        "ru": "Обновите местоположение — нажмите «{button}» внизу.",
    }
    assert {lang: curated("staff.delivery.location_received_short", lang) for lang in ("en", "uz", "ru")} == {
        "en": "Location received",
        "uz": "Joylashuv qabul qilindi",
        "ru": "Местоположение получено",
    }


@pytest.mark.integration
@pytest.mark.anyio
async def test_menu_tap_when_due_sends_one_silent_nudge(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)

    await harness.send(staff.text(harness.help_label))

    sends = harness.telegram.of("sendMessage")
    assert len(sends) == 2, [c.text for c in sends]
    reply, nudge = sends
    assert reply.text != NUDGE_TEXT, "the tap's own reply must come first"
    assert nudge.text == NUDGE_TEXT
    assert nudge.params["disable_notification"] is True
    assert "reply_markup" not in nudge.params, "the nudge must leave the driver's menu as it is"
    assert int(nudge.params["chat_id"]) == DEFAULT_DRIVER_TELEGRAM_ID
    assert len(_nudge_gets(harness)) == 1
    assert _nudge_gets(harness)[0].params is None
    state = _state(harness)
    assert state["due"] is True and state["interval"] == 1200 and state["ignored"] == 0
    assert state["message_id"] is not None and state["last_nudge_at"] == harness.clock.now.isoformat()
    assert harness.redis.ttls[STATE_KEY] == 24 * 3600
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_not_due_sends_nothing_and_caches_for_a_minute(monkeypatch):
    harness, staff = await _signed_in(monkeypatch, nudge=_due(False))

    await harness.send(staff.text(harness.help_label))
    assert len(_nudge_gets(harness)) == 1
    harness.clock.advance(seconds=30)
    await harness.send(staff.command("help"))
    assert len(_nudge_gets(harness)) == 1, "a not-due answer younger than a minute is reused"
    harness.clock.advance(seconds=31)
    await harness.send(staff.command("help"))
    assert len(_nudge_gets(harness)) == 2

    assert _nudges(harness) == []
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_cool_down_then_back_off(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)
    nudged_at = []
    nudge_ids = []
    minute = 0
    for tap_at in (0, 10, 21, 50, 62, 141, 143):
        harness.clock.advance(minutes=tap_at - minute)
        minute = tap_at
        before = len(_nudges(harness))
        await harness.send(staff.text(harness.help_label))
        if len(_nudges(harness)) > before:
            assert len(_nudges(harness)) == before + 1
            nudged_at.append(tap_at)
            if nudge_ids:
                assert _deleted_ids(harness)[-1] == nudge_ids[-1], "the previous nudge is taken back first"
            nudge_ids.append(_state(harness)["message_id"])
        alive = set(nudge_ids) - set(_deleted_ids(harness))
        assert len(alive) <= 1, f"two nudges alive at minute {tap_at}: {alive}"

    assert nudged_at == [0, 21, 62, 143]
    # The menu tap's own echo is deleted too (`_delete_menu_echo`); of the nudges, every one but the live one.
    assert [i for i in _deleted_ids(harness) if i in nudge_ids] == nudge_ids[:-1]
    assert _state(harness)["ignored"] == 3
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_share_deletes_the_nudge_and_resets_back_off(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)
    await harness.send(staff.text(harness.help_label))
    harness.clock.advance(minutes=21)
    await harness.send(staff.text(harness.help_label))
    assert len(_nudges(harness)) == 2 and _state(harness)["ignored"] == 1
    nudge_id = _state(harness)["message_id"]

    harness.clock.advance(minutes=1)
    harness.telegram.reset()
    await harness.send(staff.location(41.31, 69.28))

    assert _deleted_ids(harness) == [nudge_id]
    sends = harness.telegram.of("sendMessage")
    assert [c.text for c in sends] == [SHORT_ACK]
    keyboard = sends[0].reply_markup["keyboard"]
    assert keyboard[-1][0]["text"] == "📍 Joylashuvim" and keyboard[-1][0]["request_location"] is True
    state = _state(harness)
    assert state["ignored"] == 0 and state["message_id"] is None and state.get("checked_at") is None

    # The back-off is back to 20 minutes from the last nudge (minute 21): not at 40, yes at 42.
    harness.clock.advance(minutes=18)
    await harness.send(staff.text(harness.help_label))
    assert _nudges(harness) == []
    harness.clock.advance(minutes=2)
    await harness.send(staff.text(harness.help_label))
    assert len(_nudges(harness)) == 1
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_live_location_edit_counts_as_a_share_but_never_nudges(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)
    await harness.send(staff.text(harness.help_label))
    nudge_id = _state(harness)["message_id"]
    harness.telegram.reset()
    gets_before = len(_nudge_gets(harness))

    await harness.send(_edited_location(staff, 41.31, 69.28))

    assert _deleted_ids(harness) == [nudge_id]
    assert _nudges(harness) == []
    assert len(_nudge_gets(harness)) == gets_before
    texts = [c.text for c in harness.telegram.of("sendMessage")]
    assert SHORT_ACK not in texts, "a live stream keeps its own first-tick ACK"
    assert texts[0].startswith("✅ <b>Joylashuv qabul qilindi</b>\n")
    state = _state(harness)
    assert state["ignored"] == 0 and state["message_id"] is None
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_unarmed_share_without_nudge_keeps_the_two_message_ack(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)

    await harness.send(staff.location(41.31, 69.28))

    texts = [c.text for c in harness.telegram.of("sendMessage")]
    assert texts == [
        f"{SHORT_ACK}\n{curated('staff.delivery.route_recalculated', 'uz')}",
        f"🔍 {curated('staff.delivery.tap_to_see_optimized', 'uz')}",
    ]
    assert harness.telegram.of("deleteMessage") == []
    assert _nudge_gets(harness) == [], "a location is the answer, never a reason to ask"
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_mid_flow_tap_never_nudges(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)
    user_data = harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]
    user_data["pending_delivery_cash_flow"] = {"delivery_id": 9001}

    await harness.send(staff.command("help"))
    assert _nudge_gets(harness) == []
    assert _nudges(harness) == []

    user_data.pop("pending_delivery_cash_flow")
    await harness.send(staff.command("help"))
    assert len(_nudge_gets(harness)) == 1, "the same tap outside a flow does ask"
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_in_flow_callback_never_nudges(monkeypatch):
    harness, staff = await _signed_in(monkeypatch)

    await harness.send(staff.tap("staff_status_9001_picked_up"))
    assert _nudge_gets(harness) == []
    assert _nudges(harness) == []

    await harness.send(staff.tap("staff_back_to_main"))
    assert len(_nudge_gets(harness)) == 1, "a navigation callback does ask"
    assert len(_nudges(harness)) == 1


@pytest.mark.integration
@pytest.mark.anyio
async def test_operator_never_nudged(monkeypatch):
    harness, staff = await _signed_in(monkeypatch, roles=("operator",))

    await harness.send(staff.text(harness.help_label))
    await harness.send(staff.command("help"))

    assert _nudge_gets(harness) == []
    assert _nudges(harness) == []
    assert harness.redis.store == {}
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_no_redis_means_no_nudge_and_no_call(monkeypatch):
    harness, staff = await _signed_in(monkeypatch, redis=False)

    await harness.send(staff.text(harness.help_label))
    await harness.send(staff.command("help"))

    assert _nudge_gets(harness) == []
    assert _nudges(harness) == []
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_backend_error_is_silent(monkeypatch):
    harness, staff = await _signed_in(
        monkeypatch, nudge=lambda _call: staff_backend_failure("boom", status_code=500)
    )

    await harness.send(staff.text(harness.help_label))

    assert len(_nudge_gets(harness)) == 1
    assert _nudges(harness) == []
    assert [c.text for c in harness.telegram.of("sendMessage")] != []  # the tap's own reply still went out
    assert _state(harness)["due"] is False, "a failed check reads as not due, cached like one"
    assert not harness.errors


@pytest.mark.integration
@pytest.mark.anyio
async def test_unreadable_redis_means_no_nudge(monkeypatch):
    """Without the stored cool-down the bot cannot know it already asked, so it does not ask at all."""
    harness, staff = await _signed_in(monkeypatch)

    async def _broken_get(_key):
        raise ConnectionError("redis down")

    harness.redis.get = _broken_get

    await harness.send(staff.text(harness.help_label))
    await harness.send(staff.text(harness.help_label))

    assert _nudge_gets(harness) == []
    assert _nudges(harness) == []
    assert not harness.errors
