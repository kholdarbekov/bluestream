"""A sales visit at an outlet whose address is outside the delivery zone offers no order (zone-refusal plan 2026-12-14
§3, §4.6, §2.2).

The backend publishes the answer on the visit (`can_order: false`, `order_blocked_reason: "outside_delivery_zone"`):
the order step draws only ⏭ No order and Abandon, with the reason line. An order step drawn before the outlet's
address moved out is answered by the place-order 400 with ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE, worded by the staff
copy, and the visit stays open on the confirm screen.

Driven through the real staff dispatcher; only the backend and Telegram are faked. The copy is the seed's.
"""

from __future__ import annotations

import pytest

from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE
from staff_bot.i18n import i18n
from staff_bot.keyboards.sales import ORDER_BLOCKED_REASONS

from tests.staff_bot import test_sales_buttons_journey as buttons_journey
from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_sales_buttons_journey import _SEED, _staff, uz
from tests.staff_bot.test_sales_hub_journey import _agent, _alerts, _calls, _curated
from tests.staff_bot.test_sales_visit_journey import CONV, CURRENT
from tests.staff_bot.test_sales_visit_orders_journey import (
    CLOSE,
    ORDER,
    V_CONFIRM,
    _freeze_today,
    _to_order,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LANGUAGES = ("en", "uz", "ru")
ZONE_REASON = "outside_delivery_zone"
ZONE_BLOCKED_KEY = f"staff.sales.order_blocked.{ZONE_REASON}"
STAFF_ZONE_KEYS = (
    "staff.error.api.order_address_outside_zone",
    "staff.operator.address_outside_zone_tag",
    "staff.sales.order_blocked.outside_delivery_zone",
)


async def test_an_out_of_zone_outlet_offers_no_order_and_says_why(monkeypatch):
    """Resumed on the order step: only ⏭ No order and Abandon, and the reason line the backend named."""
    # The seed's own copy for this reason joins the buttons journey's table (which predates it).
    monkeypatch.setattr(buttons_journey, "EXTRA_KEYS", (*buttons_journey.EXTRA_KEYS, ZONE_BLOCKED_KEY))
    harness, ops = await _staff(monkeypatch)
    body = button_fixture("sales_visit_current_trial")["response"]
    body["visit"]["current_step"] = "order"
    body["can_order"] = False
    body["order_blocked_reason"] = ZONE_REASON
    harness.backend.route("GET", CURRENT, lambda _call: body)

    await harness.send(ops.tap("staff_sales_visit_resume"))

    screen = harness.telegram.last_shown()
    assert screen.callback_data() == ["staff_sales_v_noorder", "staff_sales_v_abandon"]
    assert screen.text.endswith(f"\n⚠️ {uz(ZONE_BLOCKED_KEY)}")


async def test_a_stale_order_tap_reads_the_zone_refusal_and_keeps_the_visit_open(monkeypatch):
    """The order step was drawn while the outlet was in the zone; the place-order answers 400 with the code."""
    harness, ops, _labels = await _agent(monkeypatch, extra_keys=("staff.error.api.order_address_outside_zone",))
    _freeze_today(monkeypatch)
    await _to_order(harness, ops)
    harness.backend.route(
        "POST",
        ORDER,
        lambda _call: staff_backend_failure(
            "This outlet's address is outside the delivery area.",
            400,
            error_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
            error_type="VALIDATION_ERROR",
        ),
    )

    await harness.send(ops.tap("staff_sales_v_ordersugg"))
    await harness.send(ops.tap("staff_sales_v_day_tomorrow"))
    await harness.send(ops.tap("staff_sales_v_skip_notes"))
    await harness.send(ops.tap("staff_sales_v_orderconfirm"))

    copy = _curated("staff.error.api.order_address_outside_zone")
    assert any(copy in alert for alert in _alerts(harness)), _alerts(harness)
    assert len(_calls(harness, "POST", ORDER)) == 1
    assert _calls(harness, "POST", CLOSE) == []
    assert harness.conversation_state(CONV) == V_CONFIRM


# ---------------------------------------------------------------------------
# Seed parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", STAFF_ZONE_KEYS)
def test_every_zone_key_ships_in_every_language(key):
    values = {language: _SEED._curated_value(key, language) for language in LANGUAGES}
    assert all(values.values()), f"{key} is missing a language: {values}"
    assert len(set(values.values())) == len(LANGUAGES), f"{key} repeats a language's copy: {values}"


def test_the_zone_reason_is_one_the_order_step_prints_and_health_requires():
    assert ZONE_REASON in ORDER_BLOCKED_REASONS
    required = i18n.get_required_staff_keys(force_refresh=True)
    for key in STAFF_ZONE_KEYS:
        assert key in required, f"{key} is not in the /health key list"
