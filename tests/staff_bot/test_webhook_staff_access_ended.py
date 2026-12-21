"""POST /internal/staff-access-ended: the office removed a person from staff, and their session here ends at once (spec
2026-12-16 remove-from-staff §6.8).

Reached the way the backend reaches it: a real aiohttp server from `StaffWebhookServer.setup()`, a body signed with the
webhook secret, the real rate limiter and the real dedup (Redis is an in-memory fake). The person signed in through the
real dispatcher and is mid-shift; what is asserted is what Telegram received and what the bot still keeps. The copy is
the seed's.
"""

import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import test_utils

from staff_bot import webhook_server as webhook_module
from staff_bot.config import config as staff_config
from staff_bot.webhook_server import StaffWebhookServer

from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID as DRIVER
from tests.staff_bot.staff_copy import LANGUAGES, curated, translation_table
from tests.staff_bot.test_staff_access_ended import (
    ACCESS_ENDED,
    KEYBOARD_REMOVED,
    KEYS,
    deleted_messages,
    fill_the_session,
    remember_everything,
    take_the_role_away,
)
from tests.staff_bot.test_staff_bot_signs_in_again_after_revocation import _token_manager
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    LOGIN_ENDPOINT,
    _login_payload,
    backend_calls,
    build_staff,
    capture_errors,
    menu_label,
    sign_in,
    texts,
    user_data,
)
from tests.staff_bot.test_webhook_delivery_failed import _FakeRedis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ROUTE = "/internal/staff-access-ended"
# What a staff member made an admin reads (owner, 2026-12-17).
PROMOTED = "staff.telegram_disconnected"
SECRET = "staff-access-ended-webhook-test-secret"
# The body `staff.push_staff_access_ended` posts, with what `_send_staff_webhook` adds.
BODY = {
    "telegram_id": DRIVER,
    "user_id": 55,
    "event_id": "staff-access-ended:7",
    "event_timestamp": "2026-12-17T05:00:00+00:00",
}


def sign(raw: bytes) -> str:
    return hmac.new(SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()


@asynccontextmanager
async def a_driver_mid_shift(monkeypatch, *, language="en", removed=True):
    """A signed-in driver with everything the bot keeps about one, the removal committed unless `removed` is False, and
    the webhook server in front of the same bot."""
    monkeypatch.setattr(staff_config.security, "webhook_secret", SECRET)
    harness = await build_staff(
        monkeypatch, roles=["delivery_driver"], language=language, translations=translation_table(KEYS + (PROMOTED,))
    )
    errors = capture_errors(harness)
    staff, labels = await sign_in(harness)
    kept, tokens = remember_everything(monkeypatch), _token_manager()
    await fill_the_session(harness, kept, tokens)
    if removed:
        take_the_role_away(harness)

    server, dedup = StaffWebhookServer(), _FakeRedis()

    async def _connect():
        server._redis, server._redis_connected = dedup, True

    monkeypatch.setattr(server, "_init_redis", _connect)
    server.set_application(harness.application)
    await server.setup()
    async with test_utils.TestClient(test_utils.TestServer(server.app)) as client:
        yield SimpleNamespace(
            harness=harness, server=server, client=client, staff=staff, labels=labels, kept=kept, tokens=tokens,
            dedup=dedup,
        )
    assert not errors, errors


async def push(shift, *, signature=None, **changes):
    raw = json.dumps({**BODY, **changes}).encode("utf-8")
    response = await shift.client.post(
        ROUTE,
        data=raw,
        headers={"Content-Type": "application/json", "X-Bot-Webhook-Signature": signature or sign(raw)},
    )
    return response.status


def is_cleared(shift, language="en") -> bool:
    return (user_data(shift.harness), shift.kept.store, shift.tokens.redis.data) == ({"language": language}, {}, {})


def is_intact(shift) -> bool:
    """Signed in, and all of it still there: the token, the flow, the queued offer, the route card and the nudge."""
    return bool(
        user_data(shift.harness).get("authenticated") and len(shift.kept.store) == 4 and shift.tokens.redis.data
    )


@pytest.mark.parametrize("language", LANGUAGES)
async def test_the_session_is_cleared_and_the_keyboard_removed(monkeypatch, language):
    async with a_driver_mid_shift(monkeypatch, language=language) as shift:
        assert is_intact(shift)

        assert await push(shift) == 200

    (message,) = shift.harness.telegram.of("sendMessage")
    assert (int(message.params["chat_id"]), message.text) == (DRIVER, curated(ACCESS_ENDED, language))
    assert message.reply_markup == KEYBOARD_REMOVED
    assert is_cleared(shift, language)
    # The card shows customers' addresses, so its message goes from the chat too, and the nudge with it.
    assert deleted_messages(shift.harness) == [(DRIVER, 4100), (DRIVER, 4200)]


async def test_queued_offers_are_never_sent(monkeypatch):
    """Neither by the push nor by the next /start, which hands out what was held back while a driver was busy."""
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift) == 200
        await shift.harness.send(shift.staff.command("start"))

    everything_sent = json.dumps([call.params for call in shift.harness.telegram.calls], default=str)
    assert "BS-2002" not in everything_sent


async def test_a_menu_tap_after_the_push_says_the_same(monkeypatch):
    """The keyboard is still drawn on another device."""
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift) == 200
        shift.harness.telegram.reset()

        await shift.harness.send(shift.staff.text(menu_label(shift.labels, "staff.menu.active_deliveries")))

    assert texts(shift.harness) == [curated(ACCESS_ENDED)]


async def test_a_session_a_restart_wiped_is_cleared_too(monkeypatch):
    """`user_data` has no entry for them, and the push does not make one."""
    async with a_driver_mid_shift(monkeypatch) as shift:
        shift.harness.application.drop_user_data(DRIVER)

        assert await push(shift) == 200
        assert DRIVER not in shift.harness.application.user_data

    assert (shift.kept.store, shift.tokens.redis.data) == ({}, {})
    assert texts(shift.harness) == [curated(ACCESS_ENDED)]


async def test_someone_who_already_returned_keeps_their_session(monkeypatch):
    """A late retry: the stored roles say driver again."""
    async with a_driver_mid_shift(monkeypatch, removed=False) as shift:
        assert shift.harness.database.staff_user["staff_roles"] == '["delivery_driver"]'

        assert await push(shift) == 200

        assert is_intact(shift)
    assert shift.harness.telegram.calls == []


async def test_a_blocked_chat_is_still_cleared(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        shift.harness.telegram.fail("sendMessage", "Forbidden: bot was blocked by the user", status=403)

        assert await push(shift) == 200

        assert is_cleared(shift)
        assert len(shift.dedup.store) == 1  # nobody can reach them, so the push is not tried again


async def test_a_failed_send_is_502_and_the_retry_goes_through(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        shift.harness.telegram.fail("sendMessage", "Bad Request: something went wrong")
        assert await push(shift) == 502
        assert is_cleared(shift)

        shift.harness.telegram.clear_failures()
        shift.harness.telegram.reset()
        assert await push(shift) == 200

    assert texts(shift.harness) == [curated(ACCESS_ENDED)]
    assert is_cleared(shift)


async def test_a_database_that_is_away_is_502_and_the_retry_ends_the_session(monkeypatch):
    """Nothing was cleared yet, so the slot must be free again for the retry."""
    async with a_driver_mid_shift(monkeypatch) as shift:
        read = webhook_module.db_manager.fetchone

        async def _refuse(_query, *_args):
            raise RuntimeError("Database not connected")

        monkeypatch.setattr(webhook_module.db_manager, "fetchone", _refuse)
        assert await push(shift) == 502
        assert is_intact(shift) and shift.harness.telegram.calls == []

        monkeypatch.setattr(webhook_module.db_manager, "fetchone", read)
        assert await push(shift) == 200
        assert is_cleared(shift)

    assert texts(shift.harness) == [curated(ACCESS_ENDED)]


async def test_a_repeated_event_id_is_sent_once(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert [await push(shift), await push(shift)] == [200, 200]

    assert texts(shift.harness) == [curated(ACCESS_ENDED)]


async def test_a_bad_signature_changes_nothing(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift, signature="0" * 64) == 401

        assert is_intact(shift)
        assert shift.dedup.store == {}
    assert shift.harness.telegram.calls == []


async def test_a_body_without_a_chat_is_refused(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift, telegram_id=None) == 400

        assert is_intact(shift)
        assert shift.dedup.store == {}
    assert shift.harness.telegram.calls == []


async def test_a_bot_that_is_not_up_yet_is_503(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        shift.server.set_application(None)
        assert await push(shift) == 503

        shift.server.set_application(shift.harness.application)
        assert await push(shift) == 200


async def test_the_door_is_rate_limited(monkeypatch):
    # Frozen clock: no token refills between posts, so the burst of 60 is exact.
    monkeypatch.setattr(webhook_module, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    async with a_driver_mid_shift(monkeypatch) as shift:
        statuses = [await push(shift) for _ in range(61)]

    assert statuses == [200] * 60 + [429]


async def test_after_a_return_the_bot_signs_them_in(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift) == 200
        shift.harness.telegram.reset()
        shift.harness.database.staff_user["staff_roles"] = '["delivery_driver"]'
        shift.harness.backend.route("POST", LOGIN_ENDPOINT, lambda _call: _login_payload(["delivery_driver"], "en"))

        await shift.harness.send(shift.staff.command("start"))

    assert len(backend_calls(shift.harness, "POST", LOGIN_ENDPOINT)) == 1
    assert texts(shift.harness) == [
        curated("staff.login_success").format(name="Aziz", role=curated("staff.role.delivery_driver"))
    ]
    assert shift.harness.telegram.last_shown().button_labels() == shift.labels
    assert user_data(shift.harness)["authenticated"] is True


# --------------------------------------------------------------------------- a promotion to admin (owner, 2026-12-17)


def promote(shift, monkeypatch):
    """What the bot meets after `staff.push_staff_telegram_disconnected` was queued: the account kept its staff roles
    and its language, but no longer has this Telegram. A read by the chat finds nobody; a read by the account's id
    finds it."""
    row = shift.harness.database.staff_user
    row.update(telegram_id=None, role="admin")

    def found(query, args) -> bool:
        if "telegram_id = $1" in query:
            return row["telegram_id"] == args[0]
        if "id = $1" in query:
            return row["id"] == args[0]
        return True

    async def fetchone(query, *args):
        return dict(row) if "FROM users" in query and found(query, args) else None

    async def fetchval(query, *args):
        return row.get("preferred_language") if "preferred_language" in query and found(query, args) else None

    monkeypatch.setattr(webhook_module.db_manager, "fetchone", fetchone)
    monkeypatch.setattr(webhook_module.db_manager, "fetchval", fetchval)


@pytest.mark.parametrize("language", LANGUAGES)
async def test_a_promotion_clears_the_chat_and_says_why(monkeypatch, language):
    """In the account's own language: the chat's Telegram is no longer on it."""
    async with a_driver_mid_shift(monkeypatch, language=language, removed=False) as shift:
        promote(shift, monkeypatch)

        assert await push(shift, reason="promoted") == 200

    (message,) = shift.harness.telegram.of("sendMessage")
    assert (int(message.params["chat_id"]), message.text) == (DRIVER, curated(PROMOTED, language))
    assert message.reply_markup == KEYBOARD_REMOVED
    assert is_cleared(shift, language)
    assert deleted_messages(shift.harness) == [(DRIVER, 4100), (DRIVER, 4200)]


async def test_a_chat_linked_again_keeps_its_session(monkeypatch):
    """A late retry: an admin's invite linked the Telegram to the staff account again."""
    async with a_driver_mid_shift(monkeypatch, removed=False) as shift:
        promote(shift, monkeypatch)
        shift.harness.database.staff_user["telegram_id"] = str(DRIVER)

        assert await push(shift, reason="promoted") == 200

        assert is_intact(shift)
    assert shift.harness.telegram.calls == []


async def test_left_said_out_loud_reads_as_a_removal(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift, reason="left") == 200

        assert is_cleared(shift)
    assert texts(shift.harness) == [curated(ACCESS_ENDED)]


async def test_an_unknown_reason_is_refused(monkeypatch):
    async with a_driver_mid_shift(monkeypatch) as shift:
        assert await push(shift, reason="fired") == 400

        assert is_intact(shift)
        assert shift.dedup.store == {}
    assert shift.harness.telegram.calls == []


async def test_both_texts_are_required_by_health():
    """/health reports a missing translation of either, as it does for their neighbours."""
    from staff_bot.i18n import i18n

    assert {ACCESS_ENDED, PROMOTED} <= i18n.get_required_staff_keys(force_refresh=True)
