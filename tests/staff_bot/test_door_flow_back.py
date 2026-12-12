"""⬅️ Back on the at-door cash and bottle screens (spec 2026-12-11 driver-status-step-confirmations,
Task 2), driven through the real dispatcher.

On a cash order the cash screen IS the Delivered confirm, and the bottle prompt follows it; both used to end
in a Delivered PUT whatever the driver tapped. Each now leads with ⬅️ Back (`staff_door_back_{id}`): it files
nothing, drops the at-door flow (and its Redis marker, so a parked offer is delivered), and redraws the stop
as `staff_view_active_{id}` does. Back is the TOP row, where the Delivered button was, so the second tap of a
double tap lands on it. Only the Telegram transport, the backend's HTTP answers and Redis are faked.
"""

from __future__ import annotations

import pytest

from shared.redis_keyspace import RedisKeyspace
from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.utils import flow_state
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (
    active_row,
    build_driver,
    capture_errors,
    copy_for,
    sign_in,
    status_writes,
    texts,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ADDRESS = 55
DOOR_KEYS = (
    "staff.delivery.confirm_cash",
    "staff.delivery.edit_cash",
    "staff.delivery.no_cash_collected",
    "staff.delivery.enter_cash_amount",
    "staff.delivery.enter_partial_cash_reason",
    "staff.delivery.bottles_return_prompt",
    "staff.delivery.bottles_return_prompt_no_balance",
    "staff.delivery.bottles_all_returned",
    "staff.delivery.bottles_zero_returned",
    "staff.delivery.bottles_enter_count",
    "staff.delivery.bottles_none_returned",
    "staff.delivery.confirm_step.delivered",
    "staff.delivery.confirm_yes.delivered",
)
MARKER = RedisKeyspace.staff_bot_active_flow(DEFAULT_DRIVER_TELEGRAM_ID)
NO_CASH = dict(payment_method="payme", payment_status="paid", outstanding_amount=0, expected_cash_to_collect=0)
WITH_EMPTIES = dict(expected_returnable_bottles=2, customer_bottle_balance=2)


class _FakeRedis:
    """Enough of redis.asyncio for the flow marker (set/get/delete) and the offer drain (a pipeline)."""

    def __init__(self):
        self.store = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, key):
        self.store.pop(key, None)

    def pipeline(self, transaction=True):
        return _FakePipeline(self)


class _FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.ops = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def lrange(self, key, _start, _end):
        self.ops.append(("lrange", key))

    def delete(self, key):
        self.ops.append(("delete", key))

    async def execute(self):
        results = []
        for op, key in self.ops:
            if op == "lrange":
                results.append(list(self.redis.store.get(key) or []))
            else:
                self.redis.store.pop(key, None)
                results.append(1)
        return results


async def stop_at(monkeypatch, status: str = "arrived", **row_fields):
    """A signed-in en driver whose one stop, delivery 7 at address 55, is at ``status``, its detail open."""
    harness = await build_driver(monkeypatch, extra_keys=DOOR_KEYS)
    driver, _labels = await sign_in(harness)
    harness.redis = _FakeRedis()
    monkeypatch.setattr(flow_state, "_redis", harness.redis)
    harness.desk.active = [active_row(7, "BS-0007", status=status, delivery_address_id=ADDRESS, **row_fields)]
    harness.desk.serve(7)
    await harness.send(driver.tap("staff_view_active_7"))
    harness.telegram.reset()
    return harness, driver


def keyboard(markup) -> list[list[tuple[str, str]]]:
    return [[(button.text, button.callback_data) for button in row] for row in markup.inline_keyboard]


def shown_keyboard(call) -> list[list[tuple[str, str]]]:
    return [[(button["text"], button["callback_data"]) for button in row]
            for row in call.reply_markup["inline_keyboard"]]


def back_row(delivery_id: int = 7) -> list[tuple[str, str]]:
    return [(f"⬅️ {copy_for('staff.back')}", f"staff_door_back_{delivery_id}")]


def arrived_stop_detail() -> list[str]:
    """The ARRIVED stop's buttons, as `staff_view_active_7` draws them."""
    return [
        f"staff_status_7_delivered:{ADDRESS}",
        f"staff_status_7_failed:{ADDRESS}",
        "staff_navigate_7",
        "staff_active_deliveries",
    ]


def user_data(harness) -> dict:
    return harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]


def assert_left_the_door(harness):
    """Nothing filed, the stop redrawn, and no at-door state left to catch the next tap or text."""
    assert status_writes(harness) == []
    assert harness.telegram.last_shown().callback_data() == arrived_stop_detail()
    data = user_data(harness)
    for key in ("pending_delivery_cash_flow", "pending_status", "status_metadata"):
        assert key not in data, f"{key} survived Back: {data.get(key)!r}"
    assert MARKER not in harness.redis.store


# ---------------------------------------------------------------------------
# The keyboards
# ---------------------------------------------------------------------------


async def test_cash_screen_back_is_top_row(monkeypatch):
    await build_driver(monkeypatch, extra_keys=DOOR_KEYS)

    rows = keyboard(DeliveryKeyboards.cash_collection_options("en", 7, 45000))

    assert rows == [
        back_row(),
        [(f"✅ {copy_for('staff.delivery.confirm_cash').format(amount='45,000')}", "staff_cash_full_7")],
        [(f"✏️ {copy_for('staff.delivery.edit_cash')}", "staff_cash_partial_7")],
        [(f"❌ {copy_for('staff.delivery.no_cash_collected')}", "staff_cash_none_7")],
    ]


@pytest.mark.parametrize("suggested", [3, 0])
async def test_bottle_screen_back_is_top_row(monkeypatch, suggested):
    await build_driver(monkeypatch, extra_keys=DOOR_KEYS)

    rows = keyboard(DeliveryKeyboards.bottle_return_options("en", 7, suggested))

    enter = [(f"✏️ {copy_for('staff.delivery.bottles_enter_count')}", "staff_bottles_custom_7")]
    if suggested:
        assert rows == [
            back_row(),
            [(f"✅ {copy_for('staff.delivery.bottles_all_returned').format(count=3)}", "staff_bottles_full_7")],
            enter,
            [(f"❌ {copy_for('staff.delivery.bottles_none_returned')}", "staff_bottles_none_7")],
        ]
    else:
        assert rows == [
            back_row(),
            [(f"✅ {copy_for('staff.delivery.bottles_zero_returned')}", "staff_bottles_full_7")],
            enter,
        ]


# ---------------------------------------------------------------------------
# Back files nothing
# ---------------------------------------------------------------------------


async def test_back_on_cash_screen_files_nothing(monkeypatch):
    harness, driver = await stop_at(monkeypatch)
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    assert shown_keyboard(harness.telegram.last_shown())[0] == back_row()

    await harness.send(driver.tap("staff_door_back_7"))

    assert not errors
    assert_left_the_door(harness)


@pytest.mark.parametrize("path", ["confirm_cash", "typed_cash"])
async def test_back_on_bottle_prompt_after_cash_files_nothing(monkeypatch, path):
    """Review Focus 4: the driver settled the cash, reached the bottle prompt, and backed out. Nothing is filed,
    the flow and its Redis marker are gone, and a number typed next is not taken as a bottle count. The typed
    path is the one that arms the marker (✏️ Edit cash); ✅ Confirm cash never arms it."""
    harness, driver = await stop_at(monkeypatch, **WITH_EMPTIES)
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    if path == "confirm_cash":
        await harness.send(driver.tap("staff_cash_full_7"))
    else:
        await harness.send(driver.tap("staff_cash_partial_7"))
        await harness.send(driver.text("120000"))
        await harness.send(driver.text("Customer paid part, rest next week"))
        assert harness.redis.store.get(MARKER) == "pending_delivery_cash_flow"
    prompt = harness.telegram.last_shown()
    assert prompt.callback_data() == [
        "staff_door_back_7", "staff_bottles_full_7", "staff_bottles_custom_7", "staff_bottles_none_7",
    ]
    assert "pending_delivery_cash_flow" in user_data(harness)

    await harness.send(driver.tap("staff_door_back_7"))

    assert not errors
    assert_left_the_door(harness)

    harness.telegram.reset()
    await harness.send(driver.text("3"))

    assert status_writes(harness) == [], "a number typed after Back was filed as a bottle count"
    assert "pending_delivery_cash_flow" not in user_data(harness)
    at_door_prompts = {
        copy_for("staff.delivery.enter_partial_cash_reason"),
        copy_for("staff.delivery.enter_cash_amount"),
    }
    assert not at_door_prompts & set(texts(harness)), "a number typed after Back was read by the at-door flow"


async def test_back_on_no_cash_bottle_prompt(monkeypatch):
    harness, driver = await stop_at(monkeypatch, **NO_CASH, **WITH_EMPTIES)
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    await harness.send(driver.tap(f"staff_execute_status_7_delivered:{ADDRESS}"))
    assert harness.telegram.last_shown().callback_data()[0] == "staff_door_back_7"
    assert status_writes(harness) == []

    await harness.send(driver.tap("staff_door_back_7"))

    assert not errors
    assert_left_the_door(harness)


async def test_double_tap_delivered_lands_on_back(monkeypatch):
    """Review Focus 1: Delivered is the stop's top row, so the second tap hits the cash screen's top row."""
    harness, driver = await stop_at(monkeypatch)
    await harness.send(driver.tap("staff_view_active_7"))
    assert harness.telegram.last_shown().callback_data()[0] == f"staff_status_7_delivered:{ADDRESS}"

    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    second_tap = harness.telegram.last_shown().reply_markup["inline_keyboard"][0][0]["callback_data"]
    await harness.send(driver.tap(second_tap))

    assert second_tap == "staff_door_back_7"
    assert status_writes(harness) == []


# ---------------------------------------------------------------------------
# Back leaves only the TAPPED stop's flow (final review, fix 1)
# ---------------------------------------------------------------------------


async def test_back_for_another_stop_leaves_the_armed_flow_alone(monkeypatch):
    """A ⬅️ Back on an old message of stop 7 while stop 8's cash step waits for a typed amount: stop 8's flow,
    its status step and the Redis marker stay, nothing is filed, and stop 7 is drawn as its own view draws it.
    The amount typed next is still taken by stop 8's flow."""
    harness, driver = await stop_at(monkeypatch)
    harness.desk.active.append(active_row(8, "BS-0008", status="arrived", delivery_address_id=ADDRESS))
    harness.desk.serve(7, 8)
    errors = capture_errors(harness)
    await harness.send(driver.tap("staff_view_active_8"))
    await harness.send(driver.tap(f"staff_status_8_delivered:{ADDRESS}"))
    await harness.send(driver.tap("staff_cash_partial_8"))
    assert harness.redis.store.get(MARKER) == "pending_delivery_cash_flow"
    armed = {key: dict(user_data(harness)[key]) for key in ("pending_delivery_cash_flow", "pending_status")}
    assert armed == {
        "pending_delivery_cash_flow": {"delivery_id": 8, "flow_type": "partial"},
        "pending_status": {"delivery_id": 8, "new_status": "delivered", "flow_address_id": ADDRESS},
    }

    await harness.send(driver.tap("staff_door_back_7"))

    assert not errors
    assert status_writes(harness) == []
    assert harness.telegram.last_shown().callback_data() == arrived_stop_detail()
    data = user_data(harness)
    assert {key: data.get(key) for key in armed} == armed
    assert harness.redis.store.get(MARKER) == "pending_delivery_cash_flow"

    harness.telegram.reset()
    await harness.send(driver.text("120000"))

    assert texts(harness)[-1] == copy_for("staff.delivery.enter_partial_cash_reason")


async def test_back_keeps_the_marker_while_another_marker_flow_is_armed(monkeypatch):
    """Stop 7's bottle prompt is open and the driver then started typing his reconciliation count (a flow that
    arms the marker). Back leaves the door, but the reconciliation flow and the marker it owns stay."""
    harness, driver = await stop_at(monkeypatch, **NO_CASH, **WITH_EMPTIES)
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    await harness.send(driver.tap(f"staff_execute_status_7_delivered:{ADDRESS}"))
    assert user_data(harness)["pending_delivery_cash_flow"]["delivery_id"] == 7
    await harness.send(driver.tap("staff_reconcile_submit"))
    assert harness.redis.store.get(MARKER) == "pending_reconciliation_flow"

    await harness.send(driver.tap("staff_door_back_7"))

    assert not errors
    assert status_writes(harness) == []
    assert harness.telegram.last_shown().callback_data() == arrived_stop_detail()
    data = user_data(harness)
    for key in ("pending_delivery_cash_flow", "pending_status", "status_metadata"):
        assert key not in data, f"{key} survived Back: {data.get(key)!r}"
    assert data["pending_reconciliation_flow"] == {"action": "submit"}
    assert harness.redis.store.get(MARKER) == "pending_reconciliation_flow"
