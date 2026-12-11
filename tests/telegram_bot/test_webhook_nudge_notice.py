"""Bot webhook route: POST /internal/customer-notice, the three backend-sent nudge kinds (plan 2026-12-10 Task 26).

`nudge_registration_closed`, `nudge_address` and `nudge_cart` ride the customer-notice route: same HMAC check, the
payload checked before the claim, one Redis claim on `notice_id`, 410 for a blocked bot. The text is the shared
`nudge_copy` builders' (the real ones, not a copy of their rules), the buttons `CustomerNoticeKeyboards.nudge`.
"""

import json
import types
from pathlib import Path

import pytest
from telegram.error import Forbidden

from tests.telegram_bot.test_webhook_customer_notice import (  # noqa: F401  (fixtures + helpers)
    _buttons,
    _make_request,
    _redis,
    _sent,
    _webhook_env,
    ws,
    ws_module,
)

# AFTER the sibling import (it claims the bot's bare deps; seed_backend_translations puts /app first on sys.path).
import nudge_copy  # noqa: E402
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS  # noqa: E402
from shared.constants import NUDGE_REASON_CODES  # noqa: E402

# The three payloads exactly as the backend sends them (ids pinned to stand-ins: 11, 12, 13), written by
# tests/integration/test_onboarding_nudge_messaging.py::test_the_nudge_payloads_fixture_is_what_the_backend_sends
# (UPDATE_CUSTOMER_NOTICE_FIXTURES=1). No key set is restated here: a backend payload change shows up in this file.
SENT = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "customer_notices" / "nudges.json").read_text("utf-8")
)
_TRANSPORT = {"timestamp": "2027-01-06T04:35:00+00:00"}  # the webhook transport's own field, beside the payload
REG_CLOSED = dict(SENT["nudge_registration_closed"], **_TRANSPORT)
ADDRESS_T2 = dict(SENT["nudge_address"], **_TRANSPORT)
CART_T1 = dict(SENT["nudge_cart"], **_TRANSPORT)
ESCAPED_ITEMS = [{"name": "Pure Water 19L", "quantity": 2}, {"name": "Cups &lt;10&gt;", "quantity": 1}]
NUDGE_KEYS = sorted(k for k in BACKEND_TRANSLATIONS if k.startswith("telegram.nudge.")) + [
    "telegram.registration.phone_why"
]


def test_the_replayed_payloads_are_the_three_backend_kinds_in_english():
    assert sorted(SENT) == ["nudge_address", "nudge_cart", "nudge_registration_closed"]
    assert {payload["language"] for payload in SENT.values()} == {"en"}
    assert (REG_CLOSED["touch"], ADDRESS_T2["touch"], CART_T1["touch"]) == (1, 2, 1)


@pytest.mark.unit
@pytest.mark.anyio
async def test_registration_closed_renders_the_phone_step_with_continue_signup(ws):
    resp = await ws.customer_notice_handler(_make_request(REG_CLOSED))

    assert resp.status == 200
    kwargs = _sent(ws)
    assert kwargs["chat_id"] == REG_CLOSED["telegram_id"] and kwargs["parse_mode"] == "HTML"
    assert kwargs["text"] == nudge_copy.with_why_prompt(
        nudge_copy.phone_step_text("en", welcome_coins=REG_CLOSED["welcome_coins"], last_touch=True), "en", why=False
    )
    assert _buttons(kwargs) == [
        ("telegram.nudge.btn.continue_signup|en", "nudge_go_11"),
        ("telegram.nudge.btn.need_help|en", "nudge_help_11"),
        ("telegram.nudge.btn.stop|en", "rem_stop_11"),
    ]


@pytest.mark.unit
@pytest.mark.anyio
async def test_address_second_touch_adds_the_what_stopped_you_row(ws):
    await ws.customer_notice_handler(_make_request(ADDRESS_T2))

    kwargs = _sent(ws)
    assert kwargs["text"] == nudge_copy.with_why_prompt(nudge_copy.address_step_text("en", last_touch=True), "en", why=True)
    assert [data for _t, data in _buttons(kwargs)] == (
        ["nudge_go_12", "nudge_help_12", "rem_stop_12"] + [f"nudge_why_12_{code}" for code in NUDGE_REASON_CODES]
    )
    assert _buttons(kwargs)[0][0] == "telegram.nudge.btn.add_address|en"


@pytest.mark.unit
@pytest.mark.anyio
async def test_cart_notice_lists_escaped_items_and_the_estimate(ws):
    await ws.customer_notice_handler(_make_request(CART_T1))

    kwargs = _sent(ws)
    text = kwargs["text"]
    assert text == nudge_copy.cart_step_text(
        "en", items=ESCAPED_ITEMS, estimate_total=CART_T1["estimate_total"], remaining=CART_T1["remaining"],
        last_touch=False,
    )
    assert CART_T1["estimate_total"] and "<10>" not in text
    assert _buttons(kwargs)[0] == ("telegram.nudge.btn.continue_order|en", "nudge_go_13")


@pytest.mark.unit
@pytest.mark.anyio
async def test_cart_notice_without_estimate_renders_items_only(ws):
    resp = await ws.customer_notice_handler(_make_request(dict(CART_T1, estimate_total=None)))

    assert resp.status == 200
    text = _sent(ws)["text"]
    assert "telegram.nudge.cart.estimate" not in text and "None" not in text
    assert text == nudge_copy.cart_step_text(
        "en", items=ESCAPED_ITEMS, estimate_total=None, remaining=CART_T1["remaining"], last_touch=False
    )


@pytest.mark.unit
@pytest.mark.anyio
async def test_the_english_cart_notice_reads_as_seeded(ws, monkeypatch):
    real = type(ws_module.i18n)
    monkeypatch.setattr(ws_module.i18n, "get", types.MethodType(real.get, ws_module.i18n))
    monkeypatch.setattr(
        ws_module.i18n, "translations",
        {lang: {key: BACKEND_TRANSLATIONS[key][lang] for key in NUDGE_KEYS} for lang in ("en", "uz", "ru")},
    )

    await ws.customer_notice_handler(_make_request(CART_T1))
    first = _sent(ws)["text"]
    await ws.customer_notice_handler(_make_request(dict(CART_T1, notice_id="nudge-13-9", last_touch=True)))
    last = _sent(ws)["text"]

    assert BACKEND_TRANSLATIONS["telegram.nudge.cart.body"]["en"] in first
    assert BACKEND_TRANSLATIONS["telegram.nudge.last.cart"]["en"] not in first
    assert BACKEND_TRANSLATIONS["telegram.nudge.last.cart"]["en"] in last
    assert "Cups &lt;10&gt;" in first


@pytest.mark.unit
@pytest.mark.anyio
@pytest.mark.parametrize(
    "change",
    [
        {"nudge_id": "abc"}, {"nudge_id": 0}, {"touch": 3}, {"touch": True}, {"step": "payment"},
        {"last_touch": "yes"}, {"items": "x"}, {"items": [{"name": "A"}]}, {"estimate_total": "12"},
        {"remaining": "x"},
    ],
    ids=str,
)
async def test_a_broken_nudge_payload_is_refused_before_the_claim(ws, change):
    resp = await ws.customer_notice_handler(_make_request(dict(CART_T1, **change)))

    assert resp.status == 400 and _redis(ws).store == {}
    ws.bot_app.bot.send_message.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.anyio
@pytest.mark.parametrize("welcome_coins", ["5000", 5000.5, True, [5000]], ids=repr)
async def test_a_non_integer_welcome_coins_is_refused_before_the_claim(ws, welcome_coins):
    resp = await ws.customer_notice_handler(_make_request(dict(REG_CLOSED, welcome_coins=welcome_coins)))

    assert resp.status == 400 and _redis(ws).store == {}
    ws.bot_app.bot.send_message.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.anyio
async def test_the_same_touch_is_sent_once_and_touch_two_is_its_own_notice(ws):
    for payload in (CART_T1, CART_T1, dict(CART_T1, notice_id="nudge-13-2", touch=2)):
        await ws.customer_notice_handler(_make_request(payload))

    assert ws.bot_app.bot.send_message.await_count == 2


@pytest.mark.unit
@pytest.mark.anyio
async def test_a_blocked_bot_answers_410_for_a_nudge_and_releases_the_claim(ws):
    ws.bot_app.bot.send_message.side_effect = Forbidden("bot was blocked by the user")

    resp = await ws.customer_notice_handler(_make_request(ADDRESS_T2))

    assert resp.status == 410 and _redis(ws).store == {}
