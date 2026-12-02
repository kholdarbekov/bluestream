"""💰 Cash hub and 📊 My trip drawn from the driver hub (spec 2026-11-25 §16.5, button audit B-1…B-13, S1), driven
through the real dispatcher.

Every trip button is decided by the backend: one `GET /api/v1/staff/driver/hub` read publishes the driver's role on a
trip and the actions open to them, and the bot only draws them. The hub shows exactly one of Load and Return (neither
for a co-driver) and ⛽ only while they hold trip cash; My trip and every trip answer show only what they can do now. A
failed hub read draws today's full menus (audit §0 rule 4), and a stale tap still gets today's refusal. The backend
answers are the recorded fixtures (`tests/fixtures/trip_lines/driver_hub_*.json`), the copy is the seed's uz table,
and every assertion is on the exact text and buttons the driver saw.
"""

from __future__ import annotations

import logging
from unittest.mock import call, create_autospec

import pytest

from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    AVAILABLE_DRIVERS,
    HUB,
    LOAD_SCREEN,
    SESSION_CLOSE,
    SESSION_CURRENT,
    SESSION_LEAVE,
    TRANSFER_RECIPIENTS,
    backend_calls,
    build_driver,
    menu_label,
    sign_in,
)
from tests.staff_bot.test_trip_load_picker_journey import answer_in_turn, recorded

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

# The 💰 hub's rows, by the callback each one sends.
RECONCILE, COD, EMPTIES = "staff_reconcile_session", "staff_cod_collect_menu", "staff_bottle_collect_menu"
HUB_LOAD, HUB_RETURN = "staff_bottle_log_loaded", "staff_bottle_return_warehouse"
MY_TRIP = "staff_bottle_my_accountability"
VAN_STOCK = "staff_van_stock"
ADD_EXPENSE, MY_EXPENSES, MAIN = "staff_expense_start", "staff_expense_list", "staff_back_to_main"
# My trip's rows.
LOAD, RETURN, HAND_OVER = "staff_bottle_session_load", "staff_bottle_session_return", "staff_bottle_transfer_start"
INVITE, JOIN, LEAVE = "bottles_invite_driver", "bottles_join_session", "bottles_leave_session"
INCOMING, MEMBERSHIP, BACK = "staff_bottle_transfers_pending", "bottles_membership_status", "staff_cash_hub"

FULL_TRIP_MENU = [LOAD, RETURN, HAND_OVER, INCOMING, JOIN, MEMBERSHIP, INVITE, BACK]

# driver_hub_owner / load_screen_already_open: 19 L loaded 40 with 6 empties collected, 10 L loaded 12.
OWNER_SCREEN = "\n".join([
    "🚚 Reys #TRP-0412 [Ochiq]",
    "💧 19 litrlik suv",
    "   Yuklangan 40 · Yetkazilgan 0",
    "   Mashinada 40 · joy bor 40",
    "   ♻️ Bo'sh idish: yig'ilgan 6 · mashinada 6",
    "💧 10 Litr suv",
    "   Yuklangan 12 · Yetkazilgan 0",
    "   Mashinada 12 · joy bor 12",
])
NO_TRIP = "Hozircha reys yo'q."


def hub(name: str, **trip_fields) -> dict:
    """A recorded hub answer; `trip_fields` replace fields of its `trip`."""
    answer = recorded(name)
    answer["trip"].update(trip_fields)
    return answer


async def uz_driver(monkeypatch, *hub_answers):
    """A signed-in uz driver whose hub reads answer `hub_answers` in turn (the last one keeps answering)."""
    harness = await build_driver(monkeypatch, language="uz")
    harness.backend.route("GET", HUB, answer_in_turn(*hub_answers))
    driver_updates, labels = await sign_in(harness)
    return harness, driver_updates, labels


async def cash_hub(harness, driver_updates, labels):
    """Tap 💰 on the reply keyboard; the hub message the driver sees."""
    await harness.send(driver_updates.text(menu_label(labels, "staff.menu.cash", "uz")))
    return harness.telegram.last_shown()


async def my_trip(harness, driver_updates):
    await harness.send(driver_updates.tap(MY_TRIP))
    return harness.telegram.last_shown()


# ---------------------------------------------------------------------------
# 📊 My trip
# ---------------------------------------------------------------------------


async def test_my_trip_hides_load_while_a_trip_is_open(monkeypatch):
    """B-4, the owner's example: with their trip open My trip offers Return, Hand over and Invite, never Load. The
    screen is the hub's own trip: one read, no `/session/current`."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_owner"))

    screen = await my_trip(harness, driver_updates)

    assert screen.text == OWNER_SCREEN
    assert screen.callback_data() == [RETURN, HAND_OVER, INVITE, BACK]
    assert screen.button_labels() == [
        "🏢 Omborga qaytarish", "🔄 Boshqa haydovchiga berish", "👥 Hamkorni taklif qilish", "⬅️ Orqaga",
    ]
    assert len(backend_calls(harness, "GET", HUB)) == 1
    assert not backend_calls(harness, "GET", SESSION_CURRENT)


async def test_hand_over_hides_with_nothing_to_hand(monkeypatch):
    """B-6: everything on the truck is delivered, so there is nothing to hand over (`actions.hand_over` false).
    Return stays: the trip must still be closed, at 0 on board too (B-5)."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_owner_nothing_to_hand"))

    screen = await my_trip(harness, driver_updates)

    assert screen.callback_data() == [RETURN, INVITE, BACK]


async def test_incoming_is_counted_and_hidden_at_zero(monkeypatch):
    """B-7: 📥 shows only while transfers wait for them, with how many; at 0 it is not drawn."""
    harness, driver_updates, _labels = await uz_driver(
        monkeypatch, hub("driver_hub_owner", incoming_pending=2), hub("driver_hub_owner"),
    )

    waiting = await my_trip(harness, driver_updates)
    assert waiting.callback_data() == [RETURN, HAND_OVER, INVITE, INCOMING, BACK]
    assert waiting.button_labels()[3] == "📥 Kiruvchi o'tkazmalar (2)"

    none_waiting = await my_trip(harness, driver_updates)
    assert none_waiting.callback_data() == [RETURN, HAND_OVER, INVITE, BACK]


async def test_the_co_driver_sees_the_owners_trip_with_leave(monkeypatch):
    """B-9: a co-driver's My trip is the owner's truck, named, with 🚪 Leave and Back only; Leave posts the leave."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_co_driver"))
    harness.backend.route("POST", SESSION_LEAVE, lambda _call: {"status": "left"})

    screen = await my_trip(harness, driver_updates)

    assert screen.text == "\n".join([
        "🤝 <b>Faol hamkor reysi</b>",
        "",
        "👤 Reys egasi: <b>Ahmad</b>",
        "💧 19 litrlik suv: 40 · joy bor 40",
        "♻️ 19 litrlik suv (bo'sh idish): 4",
        "💧 10 Litr suv: 12 · joy bor 12",
    ])
    assert screen.callback_data() == [LEAVE, BACK]
    assert screen.button_labels() == ["🚪 Reysdan chiqish", "⬅️ Orqaga"]
    assert not backend_calls(harness, "GET", SESSION_CURRENT)

    await harness.send(driver_updates.tap(LEAVE))
    assert len(backend_calls(harness, "POST", SESSION_LEAVE)) == 1
    # The handler prefixes a ✅ the seeded copy already carries (pre-existing; not this screen's change).
    assert harness.telegram.last_shown().text.endswith("✅ Siz reysdan chiqdingiz.")


async def test_the_co_driver_sees_incoming_transfers_when_some_wait(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_co_driver", incoming_pending=1))

    screen = await my_trip(harness, driver_updates)

    assert screen.callback_data() == [LEAVE, INCOMING, BACK]
    assert screen.button_labels()[1] == "📥 Kiruvchi o'tkazmalar (1)"


@pytest.mark.parametrize(
    "fixture, expected",
    [("driver_hub_none", [LOAD, BACK]), ("driver_hub_none_joinable", [LOAD, JOIN, BACK])],
    ids=["nothing-joinable", "a-trip-to-join"],
)
async def test_join_shows_only_when_something_is_joinable(monkeypatch, fixture, expected):
    """B-11: without a trip My trip offers Load, and Join only when a colleague's trip is open to join."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub(fixture))

    screen = await my_trip(harness, driver_updates)

    assert screen.text == NO_TRIP
    assert screen.callback_data() == expected
    assert screen.button_labels()[0] == "📦 Suv yuklash"


# ---------------------------------------------------------------------------
# 💰 Cash hub
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fixture, add_expense, expected",
    [
        ("driver_hub_owner", False, [RECONCILE, COD, EMPTIES, HUB_RETURN, MY_TRIP, MY_EXPENSES, MAIN]),
        ("driver_hub_owner", True, [RECONCILE, COD, EMPTIES, HUB_RETURN, MY_TRIP, ADD_EXPENSE, MY_EXPENSES, MAIN]),
        ("driver_hub_none", False, [RECONCILE, COD, EMPTIES, HUB_LOAD, MY_TRIP, MY_EXPENSES, MAIN]),
        ("driver_hub_co_driver", False, [RECONCILE, COD, EMPTIES, MY_TRIP, MY_EXPENSES, MAIN]),
        ("driver_hub_co_driver", True, [RECONCILE, COD, EMPTIES, MY_TRIP, ADD_EXPENSE, MY_EXPENSES, MAIN]),
    ],
    ids=["owner", "owner-holding-cash", "no-trip", "co-driver", "co-driver-holding-cash"],
)
async def test_the_cash_hub_shows_exactly_one_of_load_and_return(monkeypatch, fixture, add_expense, expected):
    """B-1: exactly one of 📦 Load and 🏢 Return, neither for a co-driver. B-2: ⛽ only while they hold trip cash.
    B-3: 🧾 reconciliation, 💸, ♻️, 📊 and 🧾 My expenses in every state."""
    answer = hub(fixture)
    answer["add_expense"] = add_expense
    harness, driver_updates, labels = await uz_driver(monkeypatch, answer)

    shown = await cash_hub(harness, driver_updates, labels)

    assert shown.callback_data() == expected
    by_tap = dict(zip(shown.callback_data(), shown.button_labels()))
    assert by_tap.get(HUB_RETURN, "🏢 Omborga qaytarish") == "🏢 Omborga qaytarish"
    assert by_tap.get(HUB_LOAD, "📦 Suv yuklash") == "📦 Suv yuklash"
    assert by_tap.get(ADD_EXPENSE, "⛽ Xarajat qo'shish") == "⛽ Xarajat qo'shish"
    assert len(backend_calls(harness, "GET", HUB)) == 1


# ---------------------------------------------------------------------------
# Every trip answer, stale taps, and a failed read
# ---------------------------------------------------------------------------


async def test_every_trip_answer_redraws_from_the_hub(monkeypatch):
    """B-12, V5: the answer to a close is drawn from a hub read made after it: the trip is gone, so Load is offered
    and Return and Hand over are not. 🏢 Return reads the hub too, before its picker, for a published close block
    (spec 2026-11-18 §6.18); it publishes none here."""
    harness, driver_updates, labels = await uz_driver(
        monkeypatch,
        hub("driver_hub_owner"),
        hub("driver_hub_owner"),
        hub("driver_hub_none"),
    )
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: recorded("session_open_mixed"))
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    await cash_hub(harness, driver_updates, labels)
    await harness.send(driver_updates.tap(HUB_RETURN))
    message_id = int(harness.telegram.last_shown().params["message_id"])
    for index, number in ((0, "55"), (1, "11")):
        await harness.send(driver_updates.tap(f"staff_pick_close_{index}", message_id=message_id))
        await harness.send(driver_updates.text(number))

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    answer = harness.telegram.last_shown()
    assert answer.text == "\n".join([
        "✅ Reys yopildi (#TRP-0412)",
        "💧 19 litrlik suv: qaytarildi 55 (to'la + bo'sh) · farq 3 ⚠️",
        "💧 10 Litr suv: qaytarildi 11 · farq 1 ⚠️",
    ])
    assert answer.callback_data() == [LOAD, BACK]
    order = [call.endpoint for call in harness.backend.calls if call.endpoint in (HUB, SESSION_CLOSE)]
    assert order == [HUB, HUB, SESSION_CLOSE, HUB], "the answer was not drawn from a read made after the close"


async def test_a_stale_load_tap_gets_the_refusal_under_the_state_aware_menu(monkeypatch):
    """Review Focus 1: a Load on an old message after the trip opened gets today's refusal, under the menu of the
    trip as it is (Return, Hand over, Invite), so the driver does not tap Load again in a loop."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_owner"))
    screen = recorded("load_screen_already_open")
    screen["open_session"]["started_at"] = "2026-08-21T06:30:00+00:00"
    harness.backend.route("GET", LOAD_SCREEN, lambda _call: screen)

    await harness.send(driver_updates.tap(HUB_LOAD))

    refusal = harness.telegram.last_shown()
    assert refusal.text == (
        "🚫 Yangi yuklash mumkin emas. Sizda 2026-08-21 06:30 da ochilgan reys bor:\n"
        "💧 19 litrlik suv: 40\n"
        "💧 10 Litr suv: 12\n\n"
        "Avval omborga qayting va reysni yoping."
    )
    assert refusal.callback_data() == [RETURN, HAND_OVER, INVITE, BACK]


@pytest.mark.parametrize(
    "failure",
    [staff_backend_failure("Internal server error", 500), staff_backend_failure("Connection refused", None)],
    ids=["a-5xx", "no-answer"],
)
async def test_a_failed_hub_read_draws_the_full_menus(monkeypatch, failure):
    """Review Focus 2 (audit §0 rule 4): when the hub cannot be read, 💰 is today's full hub (🏢 for Return) and
    My trip reads the trip as today and draws today's full menu with the co-driver rows; each write still refuses
    what it must. The one row it leaves out is 🤝 Join: `/session/current` shows the driver's own open trip, and a
    driver with a trip of their own cannot join another. Every refused read is logged with its status."""
    harness, driver_updates, labels = await uz_driver(monkeypatch, failure)
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: recorded("session_open_mixed"))
    # Importing the bot reconfigures logging (no propagation), so the module logger itself is recorded.
    base_logger = create_autospec(logging.Logger, instance=True)
    monkeypatch.setattr("staff_bot.handlers.base.logger", base_logger)

    shown = await cash_hub(harness, driver_updates, labels)
    assert shown.callback_data() == [
        RECONCILE,
        COD,
        EMPTIES,
        HUB_LOAD,
        HUB_RETURN,
        MY_TRIP,
        VAN_STOCK,
        ADD_EXPENSE,
        MY_EXPENSES,
        MAIN,
    ]
    assert shown.button_labels()[4] == "🏢 Omborga qaytarish"

    screen = await my_trip(harness, driver_updates)
    assert screen.text == OWNER_SCREEN
    assert screen.callback_data() == [item for item in FULL_TRIP_MENU if item != JOIN]

    refused = call.warning(
        "Driver hub read refused (status %s, error_code %s), drawing the full menus", failure.status_code, None,
    )
    assert [c for c in base_logger.mock_calls if c[0] == "warning"] == [refused, refused]


async def test_a_failed_hub_read_without_a_trip_keeps_join(monkeypatch):
    """The same failed read for a driver with no open trip (`/session/current` answers null): today's full menu,
    🤝 Join included."""
    harness, driver_updates, _labels = await uz_driver(
        monkeypatch, staff_backend_failure("Internal server error", 500),
    )
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: None)

    screen = await my_trip(harness, driver_updates)

    assert screen.text == NO_TRIP
    assert screen.callback_data() == FULL_TRIP_MENU


@pytest.mark.parametrize(
    "current, expected",
    [("session_open_mixed", [item for item in FULL_TRIP_MENU if item != JOIN]), (None, FULL_TRIP_MENU)],
    ids=["own-trip-open", "no-trip"],
)
async def test_a_trip_answer_after_a_failed_hub_read_follows_my_trips_fallback(monkeypatch, current, expected):
    """A trip answer whose hub read fails (here a stale Load's refusal) draws today's full menu, as My trip does: 🤝
    Join is left out when the driver's own `/session/current` read shows their open trip, and kept when it shows
    none."""
    harness, driver_updates, _labels = await uz_driver(
        monkeypatch, staff_backend_failure("Internal server error", 500),
    )
    screen = recorded("load_screen_already_open")
    screen["open_session"]["started_at"] = "2026-08-21T06:30:00+00:00"
    harness.backend.route("GET", LOAD_SCREEN, lambda _call: screen)
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: recorded(current) if current else None)

    await harness.send(driver_updates.tap(HUB_LOAD))

    refusal = harness.telegram.last_shown()
    assert refusal.text.startswith("🚫 Yangi yuklash mumkin emas.")
    assert refusal.callback_data() == expected
    assert len(backend_calls(harness, "GET", SESSION_CURRENT)) == 1


async def test_a_stale_hand_over_without_a_trip_says_so(monkeypatch):
    """S1: Hand over on an old message after the trip closed is answered in its own words (not "Nothing to close"),
    under the menu of a driver with no trip."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_none"))

    await harness.send(driver_updates.tap(HAND_OVER))

    answer = harness.telegram.last_shown()
    assert answer.text == "Sizda berish uchun ochiq reys yo'q."
    assert answer.callback_data() == [LOAD, BACK]
    assert not backend_calls(harness, "GET", TRANSFER_RECIPIENTS)


async def test_the_invite_refusal_offers_load(monkeypatch):
    """B-13: an Invite tapped without a trip of their own is refused, and the remedy opens one (📦 Load) instead of
    leading back to My trip, where the same Invite would be."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, hub("driver_hub_none"))
    harness.backend.route(
        "GET", AVAILABLE_DRIVERS,
        lambda _call: staff_backend_failure(
            "You must have an open bottle session to invite co-drivers", 409,
            error_code="BOTTLE_SESSION_REQUIRED_TO_INVITE",
        ),
    )

    await harness.send(driver_updates.tap(INVITE))

    screen = harness.telegram.last_shown()
    assert screen.text == "❌ Hamkor haydovchilarni taklif qilishdan oldin o'z reysingizni oching."
    assert screen.callback_data() == [LOAD, MAIN]
    assert screen.button_labels() == ["📦 Suv yuklash", "⬅️ Orqaga"]

    await harness.send(driver_updates.tap(LOAD))
    assert backend_calls(harness, "GET", LOAD_SCREEN), "the remedy did not start a load"


def test_the_hub_fixtures_are_the_recorded_route():
    """The answers fed above are the recorded `/staff/driver/hub` reads, not hand-written."""
    for name in ("driver_hub_owner", "driver_hub_owner_nothing_to_hand", "driver_hub_co_driver",
                 "driver_hub_none", "driver_hub_none_joinable"):
        assert trip_fixture(name)["request"] == {"method": "GET", "path": HUB, "body": None}
