"""The route card and the stop detail draw only the buttons the backend would act on (spec 2026-11-25 §16.5, button
audit B-20…B-23), driven through the real dispatcher.

`/delivery/active` publishes what the bot reads: `route_summary.remaining` and `route_summary.route_locked` (B-20),
each row's `progress_block_code` and the payload's `joinable` (B-21, B-18), and each row's destination coordinates
(B-22). The bot hides a button the backend would refuse, and keeps every refusal for a stale tap. Picked up posts the
status in one tap (B-23, owner default); On the way, Arrived and Delivered ask first, and Failed asks the reason (spec
2026-12-11 driver-status-step-confirmations). The backend answers are the recorded fixtures
(`tests/fixtures/button_rules/`), and the copy is the seed's uz table.
"""

from __future__ import annotations

import pytest

from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (
    ACTIVE,
    DELIVERY_KEYS,
    build_driver,
    capture_errors,
    copy_for,
    sign_in,
    status_endpoint,
    status_writes,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LANGUAGE = "uz"
EXTRA_KEYS = (
    "staff.delivery.items",
    "staff.delivery.no_address",
    "staff.delivery.total_label",
    "staff.delivery.paid_label",
    "staff.delivery.paid_from_balance",
    "staff.delivery.cash_to_collect_now",
)
UZ_COPY = {key: copy_for(key, LANGUAGE) for key in DELIVERY_KEYS + EXTRA_KEYS}


def uz(key: str) -> str:
    return copy_for(key, LANGUAGE)


# The buttons, by the callback each one sends. The recorded stop is delivery 1 at address 1.
OPEN_STOP, ALL_STOPS, OPTIMIZE, REFRESH = (
    "staff_view_active_1", "staff_route_view_all", "staff_optimize_routes", "staff_route_refresh",
)
PICKED_UP, IN_TRANSIT, ARRIVED = "staff_status_1_picked_up:1", "staff_status_1_in_transit:1", "staff_status_1_arrived:1"
DELIVERED, FAILED = "staff_status_1_delivered:1", "staff_status_1_failed:1"
NAVIGATE, BACK = "staff_navigate_1", "staff_active_deliveries"
OPEN_TRIP, JOIN, MY_TRIP = "bottles_start_session", "bottles_join_session", "staff_bottle_my_accountability"


def active_answer(name: str, *, summary=None, payload=None, **row_fields) -> dict:
    """A recorded `/delivery/active` answer; `row_fields` replace fields of its one row, `summary` fields of its
    `route_summary` and `payload` fields of the body."""
    answer = button_fixture(name)["response"]
    answer["items"][0].update(row_fields)
    answer["route_summary"].update(summary or {})
    answer.update(payload or {})
    return answer


def second_stop(answer: dict) -> dict:
    """`answer` with a second stop (delivery 2) behind the first, and `remaining` 2."""
    row = dict(answer["items"][0], delivery_id=2, order_id=2, order_number="ORD-0002", is_next=False)
    answer["items"].append(row)
    answer["route_summary"].update(remaining=2, stops_total_today=2)
    return answer


async def driver_bot(monkeypatch, answer: dict):
    """A signed-in uz driver whose `/delivery/active` answers `answer`; delivery 1's status PUT is served."""
    harness = await build_driver(monkeypatch, language=LANGUAGE, translations=UZ_COPY)
    driver, _labels = await sign_in(harness)
    harness.backend.route("GET", ACTIVE, lambda _call: answer)
    harness.desk.serve(1)
    return harness, driver


async def open_card(harness, driver):
    harness.telegram.reset()
    await harness.send(driver.tap(BACK))
    return harness.telegram.last_shown()


async def open_stop(harness, driver):
    harness.telegram.reset()
    await harness.send(driver.tap(OPEN_STOP))
    return harness.telegram.last_shown()


# ---------------------------------------------------------------------------
# B-20: the route card
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "locked, stops, expected",
    [
        (True, 1, [OPEN_STOP, REFRESH]),
        (False, 1, [OPEN_STOP, REFRESH]),
        (True, 2, [OPEN_STOP, ALL_STOPS, REFRESH]),
        (False, 2, [OPEN_STOP, ALL_STOPS, OPTIMIZE, REFRESH]),
    ],
    ids=["single-locked", "single", "two-locked", "two"],
)
async def test_optimize_hides_when_locked_or_single(monkeypatch, locked, stops, expected):
    """`active_deliveries_single_locked`: 🧭 shows only on an unlocked route with two stops or more, and "All stops"
    only beyond one stop."""
    answer = active_answer("active_deliveries_single_locked", summary={"route_locked": locked})
    if stops == 2:
        answer = second_stop(answer)
    harness, driver = await driver_bot(monkeypatch, answer)

    card = await open_card(harness, driver)

    assert card.callback_data() == expected
    if stops == 2:
        assert f"📋 {uz('staff.route.all_stops_button').format(count=2)}" in card.button_labels()


async def test_a_card_without_its_summary_draws_todays_buttons(monkeypatch):
    """An answer with no `route_summary` (an older backend) keeps every card button."""
    answer = active_answer("active_deliveries_single_locked")
    del answer["route_summary"]
    harness, driver = await driver_bot(monkeypatch, answer)

    card = await open_card(harness, driver)

    assert card.callback_data() == [OPEN_STOP, ALL_STOPS, OPTIMIZE, REFRESH]


# ---------------------------------------------------------------------------
# B-21 / B-18: a blocked forward step
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code, joinable, reason_key, remedy",
    [
        ("BOTTLE_SESSION_REQUIRED", False, "staff.error.api.bottle_session_required", [OPEN_TRIP]),
        ("BOTTLE_SESSION_REQUIRED", True, "staff.error.api.bottle_session_required", [OPEN_TRIP, JOIN]),
        ("BOTTLE_SESSION_CAPACITY_EXCEEDED", False, "staff.error.api.bottle_session_capacity_exceeded", [MY_TRIP]),
    ],
    ids=["required-nothing-to-join", "required-joinable", "capacity"],
)
async def test_a_blocked_step_shows_the_remedy_and_keeps_failed(monkeypatch, code, joinable, reason_key, remedy):
    """`active_deliveries_blocked`: the stop reads why under its card, and the remedy takes Picked up's place. Join
    shows only when the payload's `joinable` says a trip is open to join; ❌ Failed stays (no trip guard on it)."""
    clear = active_answer("active_deliveries_blocked", progress_block_code=None)
    harness, driver = await driver_bot(monkeypatch, clear)
    unblocked = await open_stop(harness, driver)
    assert unblocked.callback_data() == [PICKED_UP, FAILED, NAVIGATE, BACK]

    blocked = active_answer("active_deliveries_blocked", progress_block_code=code, payload={"joinable": joinable})
    harness.backend.route("GET", ACTIVE, lambda _call: blocked)
    detail = await open_stop(harness, driver)

    assert detail.text == f"{unblocked.text}\n\n⚠️ {uz(reason_key)}"
    assert detail.callback_data() == [*remedy, FAILED, NAVIGATE, BACK]
    assert status_writes(harness) == []


async def test_a_blocked_stop_without_joinable_keeps_join(monkeypatch):
    """An answer that publishes no `joinable` keeps today's 🤝 Join beside ▶️ Open trip."""
    answer = active_answer("active_deliveries_blocked")
    del answer["joinable"]
    harness, driver = await driver_bot(monkeypatch, answer)

    detail = await open_stop(harness, driver)

    assert detail.callback_data() == [OPEN_TRIP, JOIN, FAILED, NAVIGATE, BACK]


async def test_a_stale_picked_up_on_a_blocked_stop_is_still_refused(monkeypatch):
    """A Picked up left on a message drawn before the block: the PUT goes, and the refusal brings the remedy."""
    harness, driver = await driver_bot(monkeypatch, active_answer("active_deliveries_blocked"))
    harness.desk.status_outcomes[1] = staff_backend_failure(
        "No open bottle session", status_code=400, error_code="BOTTLE_SESSION_REQUIRED", details={"joinable": False},
    )
    await open_stop(harness, driver)

    harness.telegram.reset()
    await harness.send(driver.tap(PICKED_UP))

    assert status_writes(harness) == [(status_endpoint(1), {"status": "picked_up"})]
    refusal = harness.telegram.last_shown()
    assert refusal.text == f"❌ {uz('staff.error.api.bottle_session_required')}"
    assert refusal.callback_data() == [OPEN_TRIP]


# ---------------------------------------------------------------------------
# B-22: Navigate needs coordinates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["destination_latitude", "destination_longitude"])
async def test_navigate_hides_without_coordinates(monkeypatch, missing):
    """A stop with either coordinate null draws no 📍 Navigate; a stale Navigate tap still says there is no
    address."""
    harness, driver = await driver_bot(
        monkeypatch, active_answer("active_deliveries_single_locked", **{missing: None}),
    )

    detail = await open_stop(harness, driver)

    assert detail.callback_data() == [PICKED_UP, FAILED, BACK]

    harness.telegram.reset()
    await harness.send(driver.tap(NAVIGATE))
    assert [call.text for call in harness.telegram.shown] == [uz("staff.delivery.no_address")]


# ---------------------------------------------------------------------------
# B-23 / 2026-12-11: Picked up in one tap; On the way and Arrived ask first
# ---------------------------------------------------------------------------


async def test_picked_up_posts_without_a_confirm(monkeypatch):
    """Picked up posts on the tap. On the way and Arrived each draw "⬅️ Back" over "✅ Yes" and write nothing until
    Yes, which posts the body the one tap used to send (Arrived with the address the screen was drawn with); the next
    step is on the same message. Delivered opens the cash step and Failed the reasons, writing nothing."""
    harness, driver = await driver_bot(monkeypatch, active_answer("active_deliveries_single_locked"))
    errors = capture_errors(harness)
    await open_stop(harness, driver)

    for tap, yes, shown_status, next_step in (
        (PICKED_UP, None, f"📦 {uz('staff.delivery.status.picked_up')}", IN_TRANSIT),
        (IN_TRANSIT, "staff_execute_status_1_in_transit", f"🚚 {uz('staff.delivery.status.in_transit')}", ARRIVED),
        (ARRIVED, "staff_execute_status_1_arrived:1", f"📍 {uz('staff.delivery.status.arrived')}", DELIVERED),
    ):
        harness.telegram.reset()
        writes = len(status_writes(harness))
        await harness.send(driver.tap(tap))
        if yes is not None:
            [question] = harness.telegram.shown
            assert question.callback_data() == [OPEN_STOP, yes]
            assert len(status_writes(harness)) == writes
            harness.telegram.reset()
            await harness.send(driver.tap(yes))
        [after] = harness.telegram.shown
        assert after.text.endswith(f"✅ {uz('staff.delivery.status_updated').format(status=shown_status)}")
        assert after.callback_data() == [next_step, FAILED, NAVIGATE, BACK]

    assert not errors
    assert status_writes(harness) == [
        (status_endpoint(1), {"status": "picked_up"}),
        (status_endpoint(1), {"status": "in_transit"}),
        (status_endpoint(1), {"status": "arrived", "delivery_address_id": 1}),
    ]

    harness.telegram.reset()
    await harness.send(driver.tap(DELIVERED))
    assert harness.telegram.last_shown().callback_data() == [
        "staff_door_back_1", "staff_cash_full_1", "staff_cash_partial_1", "staff_cash_none_1",
    ]
    await harness.send(driver.tap(FAILED))
    assert harness.telegram.last_shown().text.endswith(uz("staff.delivery.select_fail_reason"))
    assert len(status_writes(harness)) == 3


async def test_a_confirm_drawn_before_the_change_still_posts(monkeypatch):
    """A "Confirm?" message drawn before B-23 carries `staff_execute_status_1_picked_up` (no address): still
    registered, one PUT."""
    harness, driver = await driver_bot(monkeypatch, active_answer("active_deliveries_single_locked"))
    await open_stop(harness, driver)

    await harness.send(driver.tap("staff_execute_status_1_picked_up"))

    assert status_writes(harness) == [(status_endpoint(1), {"status": "picked_up"})]
