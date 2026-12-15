"""A failed delivery whose order's address is outside the delivery zone gets no new date (zone-refusal plan 2026-12-14
§3, §4.8, §12-1).

The backend publishes its answer on every failed-delivery card (`StaffService.failed_delivery_card` →
`redispatch_block_code`): the operator's list row (`GET /api/v1/staff/delivery/failed`) and the delivery-failed alert
(`POST /internal/delivery-failed`) alike. A card carrying ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE names the reason and has
no 📅 Pick a new date; a card drawn before that (a stale `staff_redispatch_do_<id>`) is answered by the one-row read's
400 with the same code, worded by the staff copy.

Driven through the real staff dispatcher and the real aiohttp webhook server; only the backend and Telegram are faked.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from aiohttp import test_utils

from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE
from staff_bot.config import config as staff_config
from staff_bot.webhook_server import StaffWebhookServer

from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_operator_redispatch_date_step_journey import (
    DELIVERY_ID,
    FAILED_LIST,
    FAILED_ONE,
    REDISPATCH_KEYS,
    _row,
)
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    LANGUAGES,
    _curated,
    _translation_table,
    build_staff,
    capture_errors,
    sign_in,
)
from tests.staff_bot.test_webhook_delivery_failed import (
    ALERT_KEYS,
    OPERATOR_CARD_EN,
    SECRET,
    _FakeRedis,
    _Hook,
    _payload,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ZONE_KEY = "staff.error.api.order_address_outside_zone"
# The delivery the alert payload names (test_webhook_delivery_failed.py's, not the list journey's).
DELIVERY_ID_ALERT = _payload()["delivery_id"]


def _table() -> dict:
    keys = (*REDISPATCH_KEYS, *ALERT_KEYS, ZONE_KEY)
    return _translation_table({(language, key): _curated(key, language) for key in keys for language in LANGUAGES})


def _zone_line(language: str = "en") -> str:
    return f"⚠️ {_curated(ZONE_KEY, language)}"


@pytest.fixture(autouse=True)
def _webhook_secret(monkeypatch):
    monkeypatch.setattr(staff_config.security, "webhook_secret", SECRET)


@pytest.fixture
async def operator(monkeypatch):
    harness = await build_staff(monkeypatch, roles=["operator"], translations=_table())
    harness.errors = capture_errors(harness)
    return harness


@asynccontextmanager
async def _webhook(monkeypatch, *, signed_in=False):
    """The staff bot's webhook server, serving HTTP, wired to a harness that speaks this file's copy."""
    harness = await build_staff(monkeypatch, roles=["operator"], language="en", translations=_table())
    staff = (await sign_in(harness))[0] if signed_in else None
    server = StaffWebhookServer()
    redis = _FakeRedis()

    async def _connect():
        server._redis, server._redis_connected = redis, True

    monkeypatch.setattr(server, "_init_redis", _connect)
    server.set_application(harness.application)
    await server.setup()
    async with test_utils.TestClient(test_utils.TestServer(server.app)) as client:
        yield _Hook(harness, server, redis, client, staff)


# ---------------------------------------------------------------------------
# The list card
# ---------------------------------------------------------------------------


async def test_a_listed_out_of_zone_row_names_the_reason_and_offers_no_date(operator):
    ops, _labels = await sign_in(operator)
    blocked = _row(redispatch_block_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    open_row = _row(DELIVERY_ID + 1, redispatch_block_code=None)
    operator.backend.route("GET", FAILED_LIST, lambda _call: {"items": [blocked, open_row], "total": 2})

    await operator.send(ops.tap("staff_redispatch_failed"))

    blocked_card, open_card = operator.telegram.of("sendMessage")
    assert blocked_card.text.splitlines()[-1] == _zone_line()
    assert blocked_card.params.get("parse_mode") == "HTML"
    assert blocked_card.callback_data() == [], "a card the backend would refuse a date offers none"
    assert "reply_markup" not in blocked_card.params
    assert _zone_line() not in open_card.text
    assert open_card.callback_data() == [f"staff_redispatch_do_{DELIVERY_ID + 1}_0"]
    assert operator.errors == []


async def test_a_card_from_before_the_field_keeps_its_date_button(operator):
    """A row with no `redispatch_block_code` key (an older backend) is drawn as before."""
    ops, _labels = await sign_in(operator)
    operator.backend.route("GET", FAILED_LIST, lambda _call: {"items": [_row()], "total": 1})

    await operator.send(ops.tap("staff_redispatch_failed"))

    (card,) = operator.telegram.of("sendMessage")
    assert card.callback_data() == [f"staff_redispatch_do_{DELIVERY_ID}_0"]
    assert _zone_line() not in card.text


async def test_a_stale_date_tap_is_answered_by_the_backends_zone_refusal(operator):
    """The card was drawn before the address moved out: the one-row read refuses with the code (400), and the card
    becomes the staff sentence with no buttons. No date is posted."""
    ops, _labels = await sign_in(operator)
    operator.backend.route(
        "GET",
        FAILED_ONE,
        lambda _call: staff_backend_failure(
            "This order's address is outside the delivery area.",
            status_code=400,
            error_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
            error_type="VALIDATION_ERROR",
        ),
    )

    await operator.send(ops.tap(f"staff_redispatch_do_{DELIVERY_ID}_0"))

    (edit,) = operator.telegram.of("editMessageText")
    assert edit.text == f"❌ {_curated(ZONE_KEY, 'en')}"
    assert edit.callback_data() == []
    assert [call.endpoint for call in operator.backend.calls if call.method == "POST"] == []
    assert operator.errors == []


# ---------------------------------------------------------------------------
# The delivery-failed alert
# ---------------------------------------------------------------------------


async def test_an_alert_for_an_out_of_zone_order_names_the_reason_and_keeps_only_the_list_button(monkeypatch):
    async with _webhook(monkeypatch) as hook:
        answer = await hook.post(_payload(redispatch_block_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE))

    assert answer == (200, {"success": True, "message": "Notification sent"})
    (sent,) = hook.harness.telegram.of("sendMessage")
    assert sent.text == f"{OPERATOR_CARD_EN}\n{_zone_line()}"
    assert sent.callback_data() == ["staff_redispatch_failed_new"]


@pytest.mark.parametrize("language", LANGUAGES)
async def test_an_admin_alert_names_the_reason_in_their_language(monkeypatch, language):
    async with _webhook(monkeypatch) as hook:
        await hook.post(
            _payload(
                is_operator=False,
                language=language,
                redispatch_block_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
            )
        )

    (sent,) = hook.harness.telegram.of("sendMessage")
    assert _zone_line(language) in sent.text.splitlines()
    assert "reply_markup" not in sent.params


async def test_an_alert_without_a_block_code_is_unchanged(monkeypatch):
    async with _webhook(monkeypatch) as hook:
        await hook.post(_payload(redispatch_block_code=None))

    (sent,) = hook.harness.telegram.of("sendMessage")
    assert sent.text == OPERATOR_CARD_EN
    assert sent.callback_data() == [f"staff_redispatch_do_{DELIVERY_ID_ALERT}_1", "staff_redispatch_failed_new"]
