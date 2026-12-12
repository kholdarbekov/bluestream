"""On the way, Arrived and Delivered (no cash due) ask before they are filed (spec 2026-12-11
driver-status-step-confirmations), driven through the real dispatcher.

The confirm has two full-width rows, ⬅️ Back on top and ✅ Yes below, so the finger that double-taps a status
button lands on Back and files nothing. Yes carries the address the screen was drawn with (R10), so a confirm
tapped after `/start` still answers for it. Picked up stays one tap. The copy is the seed's.
"""

from __future__ import annotations

import pytest

from staff_bot.keyboards.delivery import DeliveryKeyboards
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (
    active_row,
    build_driver,
    capture_errors,
    copy_for,
    literal_fragments,
    sign_in,
    status_endpoint,
    status_writes,
    texts,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

STEPS = ("in_transit", "arrived", "delivered")
STEP_KEYS = tuple(f"staff.delivery.confirm_{kind}.{status}" for kind in ("step", "yes") for status in STEPS)
BOTTLE_KEYS = (
    "staff.delivery.bottles_return_prompt",
    "staff.delivery.bottles_return_prompt_no_balance",
    "staff.delivery.bottles_all_returned",
    "staff.delivery.bottles_zero_returned",
    "staff.delivery.bottles_enter_count",
    "staff.delivery.bottles_none_returned",
    "staff.delivery.no_cash_due_after_cod",
)
ADDRESS = 55


async def stop_at(monkeypatch, status: str, **row_fields):
    """A signed-in en driver whose one stop, delivery 7 at address 55, is at ``status``."""
    harness = await build_driver(monkeypatch, extra_keys=STEP_KEYS + BOTTLE_KEYS)
    driver, _labels = await sign_in(harness)
    harness.desk.active = [active_row(7, "BS-0007", status=status, delivery_address_id=ADDRESS, **row_fields)]
    harness.desk.serve(7)
    await harness.send(driver.tap("staff_view_active_7"))
    harness.telegram.reset()
    return harness, driver


def keyboard(markup) -> list[list[tuple[str, str]]]:
    """A keyboard as rows of (label, callback), the shape the driver sees."""
    return [[(button.text, button.callback_data) for button in row] for row in markup.inline_keyboard]


def shown_keyboard(call) -> list[list[tuple[str, str]]]:
    rows = call.reply_markup["inline_keyboard"]
    return [[(button["text"], button["callback_data"]) for button in row] for row in rows]


def arrived_updated() -> str:
    """The "✅ Status updated to: 📍 Arrived" line that closes the screen after a filed (or replayed) Arrived."""
    arrived = "📍 " + copy_for("staff.delivery.status.arrived")
    return "✅ " + copy_for("staff.delivery.status_updated").format(status=arrived)


# ---------------------------------------------------------------------------
# The keyboard and its callback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", STEPS)
async def test_keyboard_back_row_first_then_yes(monkeypatch, status):
    """Row 0 is Back to the stop, row 1 is Yes; the address suffix rides only on the address-bound steps."""
    await build_driver(monkeypatch, extra_keys=STEP_KEYS)

    rows = keyboard(DeliveryKeyboards.step_confirm("en", 7, status, address_id=ADDRESS))

    drawn = "" if status == "in_transit" else f":{ADDRESS}"
    assert rows == [
        [(f"⬅️ {copy_for('staff.back')}", "staff_view_active_7")],
        [(f"✅ {copy_for(f'staff.delivery.confirm_yes.{status}')}", f"staff_execute_status_7_{status}{drawn}")],
    ]


async def test_keyboard_for_any_other_status_keeps_the_generic_label(monkeypatch):
    await build_driver(monkeypatch, extra_keys=STEP_KEYS)

    rows = keyboard(DeliveryKeyboards.step_confirm("en", 7, "picked_up", address_id=ADDRESS))

    assert rows == [
        [(f"⬅️ {copy_for('staff.back')}", "staff_view_active_7")],
        [(f"✅ {copy_for('staff.confirm')}", "staff_execute_status_7_picked_up")],
    ]


def test_parse_execute_callback_round_trip():
    assert DeliveryKeyboards.parse_execute_callback("staff_execute_status_7_in_transit") == (7, "in_transit", None)
    assert DeliveryKeyboards.parse_execute_callback("staff_execute_status_7_arrived:55") == (7, "arrived", 55)


# ---------------------------------------------------------------------------
# The tap asks, Yes files
# ---------------------------------------------------------------------------


async def test_on_the_way_tap_asks_and_posts_nothing(monkeypatch):
    harness, driver = await stop_at(monkeypatch, "picked_up")
    errors = capture_errors(harness)

    await harness.send(driver.tap(f"staff_status_7_in_transit:{ADDRESS}"))

    assert not errors
    assert status_writes(harness) == []
    question = harness.telegram.last_shown()
    assert question.text.endswith(copy_for("staff.delivery.confirm_step.in_transit"))
    assert shown_keyboard(question) == keyboard(DeliveryKeyboards.step_confirm("en", 7, "in_transit"))


async def test_arrived_tap_asks_and_posts_nothing(monkeypatch):
    harness, driver = await stop_at(monkeypatch, "in_transit")
    errors = capture_errors(harness)

    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))

    assert not errors
    assert status_writes(harness) == []
    question = harness.telegram.last_shown()
    assert question.text.endswith(copy_for("staff.delivery.confirm_step.arrived"))
    assert shown_keyboard(question) == keyboard(
        DeliveryKeyboards.step_confirm("en", 7, "arrived", address_id=ADDRESS)
    )


async def test_yes_posts_once_with_address(monkeypatch):
    harness, driver = await stop_at(monkeypatch, "in_transit")
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))

    await harness.send(driver.tap(f"staff_execute_status_7_arrived:{ADDRESS}"))

    assert not errors
    assert status_writes(harness) == [
        (status_endpoint(7), {"status": "arrived", "delivery_address_id": ADDRESS}),
    ]
    after = harness.telegram.last_shown()
    assert after.text.endswith(arrived_updated())
    assert f"staff_status_7_delivered:{ADDRESS}" in after.callback_data()


async def test_yes_after_start_keeps_address(monkeypatch):
    """Review Focus 2: `/start` drops `pending_status`; the Yes button itself still names the address."""
    harness, driver = await stop_at(monkeypatch, "in_transit")
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))
    await harness.send(driver.command("start"))

    await harness.send(driver.tap(f"staff_execute_status_7_arrived:{ADDRESS}"))

    assert not errors
    assert status_writes(harness) == [
        (status_endpoint(7), {"status": "arrived", "delivery_address_id": ADDRESS}),
    ]
    assert harness.telegram.last_shown().text.endswith(arrived_updated())


async def test_bottle_prompt_after_start_keeps_address(monkeypatch):
    """No cash due, empties to take back: Delivered asks, `/start` drops `pending_status`, and the Yes
    (which names the address) opens the bottle prompt. Its completion still files for the drawn address."""
    harness, driver = await stop_at(
        monkeypatch, "arrived",
        payment_method="payme", payment_status="paid", outstanding_amount=0, expected_cash_to_collect=0,
        expected_returnable_bottles=2, customer_bottle_balance=2,
    )
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))
    await harness.send(driver.command("start"))

    await harness.send(driver.tap(f"staff_execute_status_7_delivered:{ADDRESS}"))

    assert status_writes(harness) == []
    assert harness.telegram.last_shown().callback_data() == [
        "staff_door_back_7", "staff_bottles_full_7", "staff_bottles_custom_7", "staff_bottles_none_7",
    ]

    await harness.send(driver.tap("staff_bottles_full_7"))

    assert not errors
    assert status_writes(harness) == [
        (status_endpoint(7), {
            "status": "delivered",
            "metadata": {
                "cash_collected": 0,
                "notes": copy_for("staff.delivery.no_cash_due_after_cod"),
                "bottles_returned": 2,
            },
            "delivery_address_id": ADDRESS,
        }),
    ]


async def test_yes_on_already_arrived_stop_is_a_replay(monkeypatch):
    """Review Focus 3: auto-arrival filed Arrived between the question and Yes. The refusal names the status
    already held, so the driver sees "✅ Arrived" and no error."""
    harness, driver = await stop_at(monkeypatch, "in_transit")
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))
    harness.desk.active[0]["status"] = "arrived"
    harness.desk.status_outcomes[7] = staff_backend_failure(
        "Cannot transition from 'arrived' to 'arrived'. Allowed transitions: ['delivered', 'failed']",
        status_code=400, error_code="STAFF_INVALID_STATUS_TRANSITION",
        details={"current_status": "arrived", "requested_status": "arrived"},
    )
    harness.telegram.reset()

    await harness.send(driver.tap(f"staff_execute_status_7_arrived:{ADDRESS}"))

    assert not errors
    after = harness.telegram.last_shown()
    assert after.text.endswith(arrived_updated())
    assert f"staff_status_7_delivered:{ADDRESS}" in after.callback_data()
    for fragment in literal_fragments("staff.error.api.status_transition_refused_detail"):
        assert not any(fragment in text for text in texts(harness)), texts(harness)


async def test_back_returns_to_stop_without_post(monkeypatch):
    harness, driver = await stop_at(monkeypatch, "in_transit")
    errors = capture_errors(harness)
    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))
    harness.telegram.reset()

    await harness.send(driver.tap("staff_view_active_7"))

    assert not errors
    assert status_writes(harness) == []
    assert harness.telegram.last_shown().callback_data() == [
        f"staff_status_7_arrived:{ADDRESS}",
        f"staff_status_7_failed:{ADDRESS}",
        "staff_navigate_7",
        "staff_active_deliveries",
    ]


async def test_picked_up_still_one_tap(monkeypatch):
    harness, driver = await stop_at(monkeypatch, "assigned")

    await harness.send(driver.tap(f"staff_status_7_picked_up:{ADDRESS}"))

    assert status_writes(harness) == [(status_endpoint(7), {"status": "picked_up"})]


async def test_delivered_no_cash_uses_step_confirm(monkeypatch):
    """No cash due: Delivered asks "Delivered this order?" and Yes files it with the drawn address."""
    harness, driver = await stop_at(
        monkeypatch, "arrived",
        payment_method="payme", payment_status="paid", outstanding_amount=0, expected_cash_to_collect=0,
    )
    errors = capture_errors(harness)

    await harness.send(driver.tap(f"staff_status_7_delivered:{ADDRESS}"))

    assert status_writes(harness) == []
    question = harness.telegram.last_shown()
    assert question.text.endswith(copy_for("staff.delivery.confirm_step.delivered"))
    assert shown_keyboard(question) == keyboard(
        DeliveryKeyboards.step_confirm("en", 7, "delivered", address_id=ADDRESS)
    )

    await harness.send(driver.tap(f"staff_execute_status_7_delivered:{ADDRESS}"))

    assert not errors
    assert status_writes(harness) == [
        (status_endpoint(7), {"status": "delivered", "delivery_address_id": ADDRESS}),
    ]


async def test_double_tap_on_a_status_lands_on_back(monkeypatch):
    """Review Focus 1: the second tap of a double tap hits where the status button was, which is Back's row."""
    harness, driver = await stop_at(monkeypatch, "picked_up")
    detail_row = 0  # On the way is the stop's first row
    await harness.send(driver.tap("staff_view_active_7"))
    assert harness.telegram.last_shown().callback_data()[detail_row] == f"staff_status_7_in_transit:{ADDRESS}"

    await harness.send(driver.tap(f"staff_status_7_in_transit:{ADDRESS}"))

    assert shown_keyboard(harness.telegram.last_shown())[detail_row] == [
        (f"⬅️ {copy_for('staff.back')}", "staff_view_active_7"),
    ]
    assert status_writes(harness) == []


async def test_old_messages(monkeypatch):
    """Review Focus 5: a pre-B-23 Yes (no suffix) still files once; a B-23-era status button now asks."""
    harness, driver = await stop_at(monkeypatch, "picked_up")

    await harness.send(driver.tap("staff_execute_status_7_in_transit"))

    assert status_writes(harness) == [(status_endpoint(7), {"status": "in_transit"})]

    harness.desk.active[0]["status"] = "in_transit"
    await harness.send(driver.tap(f"staff_status_7_arrived:{ADDRESS}"))

    assert len(status_writes(harness)) == 1
    assert harness.telegram.last_shown().text.endswith(copy_for("staff.delivery.confirm_step.arrived"))
