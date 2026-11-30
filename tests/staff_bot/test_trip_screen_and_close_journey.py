"""The trip screen and Return to warehouse (spec 2026-11-25 §7.1, §16.1-§16.3, §16.7), driven through the real
dispatcher.

"📊 Mening reysim" draws every line of the trip by one template from the backend's `lines` alone; the empties sit
inside the returnable line's block (R2). Close draws the same screen above the close picker: one number per line the
backend publishes `asked_at_close` on (B-27), the returnable line's number being full and empty bottles together
(R1). Every line starts at "—"; Close asks them one after another under the trip screen, ✅ shows (and is accepted)
only once each one has a number, and one close carries them all (owner dev review 2). The backend answers are the
recorded fixtures, the copy is the seed's uz table, and every assertion is on the exact body that reached the backend
or the exact text the driver saw.
"""

from __future__ import annotations

import pytest

from staff_bot.handlers.delivery.bottle_collection import (
    TRIP_PICKER_NUMBER,
    TRIP_PICKER_TAP,
)
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.staff_copy import curated
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    HUB,
    RECEIVER_DRIVER_ID,
    SESSION_CLOSE,
    SESSION_CURRENT,
    TRANSFER_RECIPIENTS,
    backend_calls,
    build_driver,
    open_cash_hub,
    sign_in,
    user_data,
)
from tests.staff_bot.test_staff_flow_state_and_escapes import fire_timeout
from tests.staff_bot.test_trip_load_picker_journey import answer_in_turn, recorded, refusal, stripped

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CONVERSATION = "staff_bottle_returned_wh"
DRAFT = "pending_return_draft"
SEND_PICKER = "pending_transfer_picker"

# session_open_nineteen_only: 19 L loaded 40 and 6 empties collected (the owner's dev-review photo).
NINETEEN_SCREEN = "\n".join([
    "🚚 Reys #TRP-0412 [Ochiq]",
    "💧 19 litrlik suv",
    "   Yuklangan 40 · Yetkazilgan 0",
    "   Mashinada 40 · joy bor 40",
    "   ♻️ Bo'sh idish: yig'ilgan 6 · mashinada 6",
])
# session_open_mixed: 19 L loaded 40, 10 L loaded 12, nothing delivered or handed over, 6 empties collected.
MIXED_SCREEN = "\n".join([
    NINETEEN_SCREEN,
    "💧 10 Litr suv",
    "   Yuklangan 12 · Yetkazilgan 0",
    "   Mashinada 12 · joy bor 12",
])
CLOSE_TITLE = "🏢 Omborga nima qaytardingiz?"
NINETEEN_PROMPT = "19 litrlik suv: to'la va bo'sh idishlarni birga sanang. Nechta qaytardingiz?"
TEN_PROMPT = "10 Litr suv: nechta qaytardingiz? Son yozing (0 ham bo'ladi)."
EVERY_LINE = "Har bir qatorga son yozing."
EDIT_NOT_READ = curated("staff.trip.edit_not_read", "uz")
SLIP = "Butun son yuboring: 0 yoki undan ko'p."
CONFIRM, CANCEL, BACK = "✅ Tasdiqlash", "❌ Bekor qilish", "⬅️ Ro'yxatga qaytish"
NINETEEN_BUTTON = "💧 19 litrlik suv (to'la + bo'sh): {}"
TEN_BUTTON = "💧 10 Litr suv: {}"
# No ✅ until every line has a number.
UNTYPED = [NINETEEN_BUTTON.format("—"), TEN_BUTTON.format("—"), CANCEL]
# close_answer_mixed: 19 L returned 55 full and empty together (3 short of 40 + 18), 10 L returned 11 (1 short).
CLOSED_MIXED = "\n".join([
    "✅ Reys yopildi (#TRP-0412)",
    "💧 19 litrlik suv: qaytarildi 55 (to'la + bo'sh) · farq 3 ⚠️",
    "💧 10 Litr suv: qaytarildi 11 · farq 1 ⚠️",
])
# Under the close's answer, the trip buttons of a driver whose trip is now closed (driver_hub_none, B-12).
AFTER_CLOSE_MENU = ["staff_bottle_session_load", "staff_cash_hub"]


async def uz_driver(monkeypatch, *sessions):
    harness = await build_driver(monkeypatch, language="uz")
    harness.backend.route(
        "GET", SESSION_CURRENT, answer_in_turn(*(sessions or (recorded("session_open_mixed"),)))
    )
    driver_updates, labels = await sign_in(harness)
    await open_cash_hub(harness, driver_updates, labels, "uz")
    return harness, driver_updates


async def trip_screen(harness, driver_updates) -> str:
    await harness.send(driver_updates.tap("staff_bottle_my_accountability"))
    return harness.telegram.last_shown().text


async def open_the_close(harness, driver_updates) -> int:
    """Tap 🏢 Return to warehouse: the trip screen with the first line asked under it; return the id of the message
    the close picker lives in."""
    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))
    prompt = harness.telegram.last_shown()
    assert prompt.text.startswith("🚚 Reys #TRP-0412 [Ochiq]\n")
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    return int(prompt.params["message_id"])


async def type_numbers(harness, driver_updates, *numbers: str):
    """Answer the lines Close asks one after another."""
    for number in numbers:
        await harness.send(driver_updates.text(number))


async def type_line(harness, driver_updates, message_id: int, index: int, number: str):
    await harness.send(driver_updates.tap(f"staff_pick_close_{index}", message_id=message_id))
    await harness.send(driver_updates.text(number))


# ---------------------------------------------------------------------------
# The trip screen
# ---------------------------------------------------------------------------


async def test_the_trip_screen_nests_the_empties(monkeypatch):
    """Spec §16.7's uz trip screen, word for word: the empties are a figure line of the 19 L block, not a block of
    their own."""
    session = recorded("session_open_mixed")
    session["lines"][0].update(delivered=25, transferred_out=5, on_board=10, free=6)
    session["lines"][0]["empties"].update(collected=18, on_board=18, transferable=18)
    session["lines"][1].update(delivered=4, on_board=8, free=8)
    harness, driver_updates = await uz_driver(monkeypatch, session)

    assert await trip_screen(harness, driver_updates) == "\n".join([
        "🚚 Reys #TRP-0412 [Ochiq]",
        "💧 19 litrlik suv",
        "   Yuklangan 40 · Yetkazilgan 25",
        "   Berilgan 5 · Olingan 0",
        "   Mashinada 10 · joy bor 6",
        "   ♻️ Bo'sh idish: yig'ilgan 18 · mashinada 18",
        "💧 10 Litr suv",
        "   Yuklangan 12 · Yetkazilgan 4",
        "   Mashinada 8 · joy bor 8",
    ])


async def test_the_trip_screen_draws_every_line_by_one_template(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch)

    assert await trip_screen(harness, driver_updates) == MIXED_SCREEN
    assert "Hozir mashinada" not in harness.telegram.last_shown().text


async def test_a_line_that_was_handed_over_shows_what_was_sent_and_received(monkeypatch):
    """Sent and received show on a line, and after the empties, only when one of them is not 0 (B22)."""
    session = recorded("session_open_mixed")
    session["lines"][0].update(transferred_out=5, on_board=35, free=35)
    session["lines"][0]["empties"].update(transferred_out=2, on_board=4)
    session["lines"][1].update(transferred_in=3, on_board=15, free=15)
    harness, driver_updates = await uz_driver(monkeypatch, session)

    assert await trip_screen(harness, driver_updates) == "\n".join([
        "🚚 Reys #TRP-0412 [Ochiq]",
        "💧 19 litrlik suv",
        "   Yuklangan 40 · Yetkazilgan 0",
        "   Berilgan 5 · Olingan 0",
        "   Mashinada 35 · joy bor 35",
        "   ♻️ Bo'sh idish: yig'ilgan 6 · mashinada 4 · berilgan 2 · olingan 0",
        "💧 10 Litr suv",
        "   Yuklangan 12 · Yetkazilgan 0",
        "   Berilgan 0 · Olingan 3",
        "   Mashinada 15 · joy bor 15",
    ])


async def test_a_ten_litre_only_trip_screen_has_no_nineteen_and_no_empties(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_ten_litre_only"))

    assert await trip_screen(harness, driver_updates) == "\n".join([
        "🚚 Reys #TRP-0412 [Ochiq]",
        "💧 10 Litr suv",
        "   Yuklangan 12 · Yetkazilgan 0",
        "   Mashinada 12 · joy bor 12",
    ])


async def test_a_ten_litre_trip_with_collected_empties_shows_the_returnable_line(monkeypatch):
    """R4/Q1: a 10 L-only trip that collected empties carries the 19 L line (the backend shows it), its full figures
    at 0 and its empties under it, and Close asks it, full and empty together."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_ten_litre_with_empties"))
    screen = "\n".join([
        "🚚 Reys #TRP-0412 [Ochiq]",
        "💧 19 litrlik suv",
        "   Yuklangan 0 · Yetkazilgan 0",
        "   Mashinada 0 · joy bor 0",
        "   ♻️ Bo'sh idish: yig'ilgan 6 · mashinada 6",
        "💧 10 Litr suv",
        "   Yuklangan 12 · Yetkazilgan 0",
        "   Mashinada 12 · joy bor 12",
    ])

    assert await trip_screen(harness, driver_updates) == screen

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.button_labels()) == (f"{screen}\n\n{NINETEEN_PROMPT}", [BACK])


async def test_a_closed_trip_shows_each_lines_return_the_returnable_one_full_and_empty(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_closed_mixed"))

    assert await trip_screen(harness, driver_updates) == "\n".join([
        "🚚 Reys #TRP-0412 [Yopiq]",
        "💧 19 litrlik suv",
        "   Yuklangan 40 · Yetkazilgan 0",
        "   Mashinada 40 · joy bor 0",
        "   ♻️ Bo'sh idish: yig'ilgan 18 · mashinada 18",
        "   Qaytarildi (to'la + bo'sh) 55 · Farq 3 ⚠️",
        "💧 10 Litr suv",
        "   Yuklangan 12 · Yetkazilgan 0",
        "   Mashinada 12 · joy bor 0",
        "   Qaytarildi 11 · Farq 1 ⚠️",
    ])


async def test_no_trip_yet_says_so(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, None)

    assert await trip_screen(harness, driver_updates) == "Hozircha reys yo'q."


# ---------------------------------------------------------------------------
# Close
# ---------------------------------------------------------------------------


async def test_close_sends_one_number_per_line(monkeypatch):
    """R1: one number per line, the 19 L one full and empty bottles together; one close carries them all, and the
    answer is each line's return and discrepancy (spec §16.7)."""
    harness, driver_updates = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_none"))

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))

    # Every line must be answered: Close asks the first at once, under the trip, then the next by itself.
    prompt = harness.telegram.last_shown()
    message_id = int(prompt.params["message_id"])
    harness.telegram.reset()
    for prompt_text, number in [(NINETEEN_PROMPT, "55"), (TEN_PROMPT, "11")]:
        assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (
            f"{MIXED_SCREEN}\n\n{prompt_text}", [BACK], ["staff_pick_close_back"],
        )
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
        await harness.send(driver_updates.text(number))
        prompt = harness.telegram.last_shown()
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), picker.callback_data()) == (
        f"{MIXED_SCREEN}\n\n{CLOSE_TITLE}",
        [NINETEEN_BUTTON.format(55), TEN_BUTTON.format(11), CONFIRM, CANCEL],
        ["staff_pick_close_0", "staff_pick_close_1", "staff_pick_close_ok", "staff_cash_hub"],
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert not backend_calls(harness, "POST", SESSION_CLOSE), "the close was posted before ✅"

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        trip_fixture("close_answer_mixed")["request"]["body"]
    ] == [{"lines": [{"product_id": 2, "quantity": 55}, {"product_id": 3, "quantity": 11}]}]
    result = harness.telegram.last_shown()
    assert (result.text, result.callback_data()) == (CLOSED_MIXED, AFTER_CLOSE_MENU)
    # One message all the way: each prompt, the picker, then the result.
    assert {int(call.params["message_id"]) for call in harness.telegram.shown} == {message_id}
    assert {call.method for call in harness.telegram.shown} == {"editMessageText"}
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)
    assert len(backend_calls(harness, "GET", SESSION_CURRENT)) == 1


async def test_a_one_line_return_asks_it_at_once_under_the_trip(monkeypatch):
    """The owner's dev-review photo: the trip carries the 19 L line alone. Return to warehouse draws the trip with
    the close prompt under it and Cancel (no ✅ before a number, no list to go back to); 0 is a real return; the
    number brings the picker with ✅, and ✅ closes."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_nineteen_only"))
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_none"))

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))

    prompt = harness.telegram.last_shown()
    assert prompt.method == "editMessageText"
    assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (
        f"{NINETEEN_SCREEN}\n\n{NINETEEN_PROMPT}", [CANCEL], ["staff_cash_hub"],
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    message_id = int(prompt.params["message_id"])

    await harness.send(driver_updates.text("0"))

    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), int(picker.params["message_id"])) == (
        f"{NINETEEN_SCREEN}\n\n{CLOSE_TITLE}", [NINETEEN_BUTTON.format(0), CONFIRM, CANCEL], message_id,
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert not backend_calls(harness, "POST", SESSION_CLOSE)

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 0}]}
    ]
    assert harness.conversation_state(CONVERSATION) is None


async def test_a_two_line_return_walks_the_lines_and_back_shows_no_confirm_before_the_last(monkeypatch):
    """Close asks the first line at once and the second by itself after the first number. "Back to the list" before
    the last number draws the picker without ✅; tapping the untyped line, its number brings ✅."""
    harness, driver_updates = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    message_id = await open_the_close(harness, driver_updates)
    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{NINETEEN_PROMPT}"

    await type_numbers(harness, driver_updates, "55")
    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{TEN_PROMPT}"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER

    await harness.send(driver_updates.tap("staff_pick_close_back", message_id=message_id))
    assert harness.telegram.last_shown().button_labels() == [
        NINETEEN_BUTTON.format(55), TEN_BUTTON.format("—"), CANCEL,
    ]

    await type_line(harness, driver_updates, message_id, 1, "0")
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels()) == (
        f"{MIXED_SCREEN}\n\n{CLOSE_TITLE}", [NINETEEN_BUTTON.format(55), TEN_BUTTON.format(0), CONFIRM, CANCEL],
    )
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 55}, {"product_id": 3, "quantity": 0}]}
    ]


async def test_the_returnable_close_prompt_says_full_and_empty(monkeypatch):
    """V7: the 19 L line's button reads "(to'la + bo'sh)" and its typing prompt asks to count both together; a
    one-way line keeps the plain prompt."""
    harness, driver_updates = await uz_driver(monkeypatch)
    message_id = await open_the_close(harness, driver_updates)

    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{NINETEEN_PROMPT}"
    await harness.send(driver_updates.tap("staff_pick_close_back", message_id=message_id))
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels()) == (f"{MIXED_SCREEN}\n\n{CLOSE_TITLE}", UNTYPED)
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    await harness.send(driver_updates.tap("staff_pick_close_1", message_id=message_id))
    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{TEN_PROMPT}"


async def test_close_lists_only_asked_lines(monkeypatch):
    """B-27: the 19 L line carried only by deliveries stays on the trip screen above the picker, but the backend
    does not ask it (`asked_at_close` false), so Close has one button and the body names only the 10 L line."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_delivered_only"))
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))

    prompt = harness.telegram.last_shown()
    assert prompt.button_labels() == [CANCEL]
    assert prompt.text.endswith(f"\n\n{TEN_PROMPT}")
    assert prompt.text.splitlines()[1:3] == ["💧 19 litrlik suv", "   Yuklangan 0 · Yetkazilgan 3"]
    message_id = int(prompt.params["message_id"])
    await type_numbers(harness, driver_updates, "11")
    assert harness.telegram.last_shown().button_labels() == [TEN_BUTTON.format(11), CONFIRM, CANCEL]
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 3, "quantity": 11}]}
    ]


async def test_a_line_that_balances_reads_farq_0_with_a_tick(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch)
    closed = recorded("close_answer_mixed")
    closed["lines"][0].update(returned=58, discrepancy=0)
    closed["lines"][1].update(returned=13, discrepancy=-1)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: closed)
    message_id = await open_the_close(harness, driver_updates)
    await type_numbers(harness, driver_updates, "58", "13")

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert harness.telegram.last_shown().text == "\n".join([
        "✅ Reys yopildi (#TRP-0412)",
        "💧 19 litrlik suv: qaytarildi 58 (to'la + bo'sh) · farq 0 ✅",
        "💧 10 Litr suv: qaytarildi 13 · farq -1 ⚠️",
    ])


async def test_confirm_with_an_untyped_line_is_refused_in_the_bot(monkeypatch):
    """✅ does not show before every line has a number; one tapped on an older message is still refused in the bot,
    and a fresh message asks the untyped line at once (fix round 1), as Close does on entry."""
    harness, driver_updates = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    message_id = await open_the_close(harness, driver_updates)
    await type_numbers(harness, driver_updates, "55")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert not backend_calls(harness, "POST", SESSION_CLOSE), "a close with an untyped line was posted"
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == EVERY_LINE
    assert (fresh.method, fresh.text, fresh.button_labels()) == (
        "sendMessage", f"{MIXED_SCREEN}\n\n{TEN_PROMPT}", [BACK],
    )
    assert stripped(harness) == [message_id], "the old picker message (the trip screen) kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert user_data(harness)[DRAFT]["awaiting"] == 1

    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    await type_numbers(harness, driver_updates, "11")
    assert harness.telegram.last_shown().button_labels() == [
        NINETEEN_BUTTON.format(55), TEN_BUTTON.format(11), CONFIRM, CANCEL,
    ]
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 55}, {"product_id": 3, "quantity": 11}]}
    ]
    assert harness.telegram.last_shown().text == CLOSED_MIXED


async def test_an_only_nineteen_trip_closes_without_a_ten_litre_line(monkeypatch):
    """Spec §13 #2 on the trip a real 18.9 L-only open gives: the close picker asks the 19 L line alone, full and
    empty together, and ✅ posts that one number."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_nineteen_only"))
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))
    prompt = harness.telegram.last_shown()
    assert prompt.button_labels() == [CANCEL]
    assert "10 Litr" not in prompt.text, "the trip screen above Close draws a product the trip never carried"
    message_id = int(prompt.params["message_id"])

    await type_numbers(harness, driver_updates, "46")
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 46}]}
    ]


async def test_a_line_that_appeared_meanwhile_redraws_the_close_picker(monkeypatch):
    """The trip read at Close had the 19 L line alone; by ✅ the 10 L line is on it too. The backend refuses the
    close as incomplete, the bot reads the trip again and redraws the picker over every line it asks now, the 19 L
    number kept: the fresh message asks the new 10 L line at once (fix round 1)."""
    harness, driver_updates = await uz_driver(
        monkeypatch, recorded("session_open_nineteen_only"), recorded("session_open_mixed"),
    )
    harness.backend.route(
        "POST", SESSION_CLOSE,
        answer_in_turn(refusal("close_refused_incomplete"), recorded("close_answer_mixed")),
    )
    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))
    prompt = harness.telegram.last_shown()
    assert prompt.button_labels() == [CANCEL]
    message_id = int(prompt.params["message_id"])
    await type_numbers(harness, driver_updates, "38")
    assert harness.telegram.last_shown().button_labels() == [NINETEEN_BUTTON.format(38), CONFIRM, CANCEL]
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        trip_fixture("close_refused_incomplete")["request"]["body"]
    ] == [{"lines": [{"product_id": 2, "quantity": 38}]}]
    assert len(backend_calls(harness, "GET", SESSION_CURRENT)) == 2, "the trip was not read again"
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == "❌ " + curated("staff.error.api.bottle_session_return_incomplete", "uz")
    assert (fresh.method, fresh.text, fresh.button_labels()) == (
        "sendMessage", f"{MIXED_SCREEN}\n\n{TEN_PROMPT}", [BACK],
    )
    assert stripped(harness) == [message_id], "the old picker message (the trip screen) kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [38, None]

    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    assert fresh_id != message_id
    await type_numbers(harness, driver_updates, "11")
    picker = harness.telegram.last_shown()
    assert (int(picker.params["message_id"]), picker.button_labels()) == (
        fresh_id, [NINETEEN_BUTTON.format(38), TEN_BUTTON.format(11), CONFIRM, CANCEL],
    )
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)][1:] == [
        {"lines": [{"product_id": 2, "quantity": 38}, {"product_id": 3, "quantity": 11}]}
    ]
    assert harness.conversation_state(CONVERSATION) is None


@pytest.mark.parametrize(
    "error_code, message",
    [
        ("TRIP_LINE_NOT_ASKED", "Product 3 was not loaded or received on this trip"),
        ("TRIP_UNIT_NOT_COUNTED", "Product 3 is not counted on this trip"),
    ],
)
async def test_a_line_gone_from_the_close_meanwhile_redraws_the_close_picker(monkeypatch, error_code, message):
    """The trip read at Close asked the 19 L and the 10 L lines; by ✅ the 10 L line is no longer asked (or no longer
    on the trip). The backend refuses the number typed for it; the bot says the list changed, reads the trip again
    and redraws the picker over the lines it asks now, the 19 L number kept, instead of ending the close."""
    harness, driver_updates = await uz_driver(
        monkeypatch, recorded("session_open_mixed"), recorded("session_open_nineteen_only"),
    )
    harness.backend.route(
        "POST", SESSION_CLOSE,
        answer_in_turn(
            staff_backend_failure(
                message, status_code=400, error_code=error_code, details={"product_id": 3},
                error_type="VALIDATION_ERROR",
            ),
            recorded("close_answer_mixed"),
        ),
    )
    message_id = await open_the_close(harness, driver_updates)
    await type_numbers(harness, driver_updates, "38", "5")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 2, "quantity": 38}, {"product_id": 3, "quantity": 5}]}
    ]
    assert len(backend_calls(harness, "GET", SESSION_CURRENT)) == 2, "the trip was not read again"
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == "❌ " + curated("staff.trip.unit_not_counted_redrawn", "uz")
    assert fresh.method == "sendMessage"
    assert fresh.text.endswith(f"\n\n{CLOSE_TITLE}")
    assert fresh.button_labels() == [NINETEEN_BUTTON.format(38), CONFIRM, CANCEL]
    assert stripped(harness) == [message_id], "the old picker message (the trip screen) kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)][1:] == [
        {"lines": [{"product_id": 2, "quantity": 38}]}
    ]
    assert harness.conversation_state(CONVERSATION) is None


async def test_a_line_with_no_product_is_not_asked_on_close(monkeypatch):
    """Pre-flight ruling 11: no product is returnable now, yet the trip still carries 18.9 L tallies under a line
    with no product. The close cannot name it, so the picker leaves it out (the backend writes it 0 returned)."""
    session = recorded("session_open_mixed")
    session["lines"][0].update(product_id=None, product_name="Idishli suv")
    harness, driver_updates = await uz_driver(monkeypatch, session)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))

    prompt = harness.telegram.last_shown()
    assert (prompt.button_labels(), prompt.text.endswith(f"\n\n{TEN_PROMPT}")) == ([CANCEL], True)
    assert "💧 Idishli suv" in prompt.text.splitlines(), "the trip screen above the picker still shows the line"
    message_id = int(prompt.params["message_id"])
    await type_numbers(harness, driver_updates, "11")
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 3, "quantity": 11}]}
    ]


async def test_a_ten_litre_only_close_asks_the_ten_litre_line_alone(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("session_open_ten_litre_only"))
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    message_id = await open_the_close(harness, driver_updates)
    prompt = harness.telegram.last_shown()
    assert (prompt.text.endswith(f"\n\n{TEN_PROMPT}"), prompt.button_labels()) == (True, [CANCEL])

    await type_numbers(harness, driver_updates, "11")
    assert harness.telegram.last_shown().button_labels() == [TEN_BUTTON.format(11), CONFIRM, CANCEL]
    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_CLOSE)] == [
        {"lines": [{"product_id": 3, "quantity": 11}]}
    ]


async def test_a_number_that_is_not_a_return_is_refused_with_the_same_prompt(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch)
    await open_the_close(harness, driver_updates)

    for slip in ("-1", "o", "3.5", "40000000000"):
        harness.telegram.reset()
        await harness.send(driver_updates.text(slip))

        assert harness.telegram.last_shown().text == f"{SLIP}\n\n{NINETEEN_PROMPT}", f"{slip!r} was not refused"
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
        assert user_data(harness)[DRAFT]["lines"][0]["value"] is None, f"{slip!r} reached the picker"
    assert not backend_calls(harness, "POST", SESSION_CLOSE)


async def test_no_trip_to_close_asks_nothing(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, None)

    await harness.send(driver_updates.tap("staff_bottle_return_warehouse"))

    assert harness.telegram.last_shown().text == curated("staff.delivery.no_active_bottle_session", "uz")
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)


# ---------------------------------------------------------------------------
# An edited message (fix round 1)
# ---------------------------------------------------------------------------


async def test_an_edit_of_an_earlier_number_changes_nothing(monkeypatch):
    """Close walks on after each number, so an Edit of the 19 L "5" arrives while the 10 L line is asked. Read as an
    answer it would write 6 on the 10 L line. It changes nothing: the bot says edits are not read and asks the 10 L
    line again."""
    harness, driver_updates = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_CLOSE, lambda _call: recorded("close_answer_mixed"))
    await open_the_close(harness, driver_updates)
    five = driver_updates.text("5")
    await harness.send(five)
    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{TEN_PROMPT}"
    harness.telegram.reset()

    await harness.send(driver_updates.edited_text("6", message_id=five.message.message_id))

    assert harness.telegram.texts() == [f"{EDIT_NOT_READ}\n\n{TEN_PROMPT}"]
    draft = user_data(harness)[DRAFT]
    assert [line["value"] for line in draft["lines"]] == [5, None]
    assert draft["awaiting"] == 1
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert not backend_calls(harness, "POST", SESSION_CLOSE)

    # The line still asked takes the next number.
    await type_numbers(harness, driver_updates, "11")
    assert harness.telegram.last_shown().button_labels() == [
        NINETEEN_BUTTON.format(5), TEN_BUTTON.format(11), CONFIRM, CANCEL,
    ]


async def test_an_edit_that_fixes_the_slip_just_refused_is_read(monkeypatch):
    """"2o" is refused for the 19 L line; the driver edits that same message to "20": the fix is read on the 19 L
    line, and Close asks the 10 L line next. A second edit of it, now answered, is not read."""
    harness, driver_updates = await uz_driver(monkeypatch)
    await open_the_close(harness, driver_updates)
    slip = driver_updates.text("2o")
    await harness.send(slip)
    assert harness.telegram.last_shown().text == f"{SLIP}\n\n{NINETEEN_PROMPT}"

    await harness.send(driver_updates.edited_text("20", message_id=slip.message.message_id))

    assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [20, None]
    assert harness.telegram.last_shown().text == f"{MIXED_SCREEN}\n\n{TEN_PROMPT}"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER

    harness.telegram.reset()
    await harness.send(driver_updates.edited_text("21", message_id=slip.message.message_id))
    assert harness.telegram.texts() == [f"{EDIT_NOT_READ}\n\n{TEN_PROMPT}"]
    assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [20, None]


# ---------------------------------------------------------------------------
# One typed number reaches one picker (controller ruling 8), with Close as the armed picker
# ---------------------------------------------------------------------------


async def test_entering_the_send_drops_the_close_picker_and_the_number_reaches_only_the_send(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch)
    harness.backend.route(
        "GET", TRANSFER_RECIPIENTS,
        lambda _call: [{"user_id": RECEIVER_DRIVER_ID, "name": "Ahmad", "bottle_status": "own_session"}],
    )
    message_id = await open_the_close(harness, driver_updates)
    await type_numbers(harness, driver_updates, "38")
    # Close asks the 10 L line by itself now; Back shows the picker's buttons, the 19 L number kept.
    await harness.send(driver_updates.tap("staff_pick_close_back", message_id=message_id))
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    await harness.send(driver_updates.tap("staff_bottle_transfer_start"))
    await harness.send(driver_updates.tap(f"staff_transfer_driver_{RECEIVER_DRIVER_ID}"))
    await harness.send(driver_updates.tap("staff_transfer_choose"))
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP
    assert DRAFT not in user_data(harness)
    send_message_id = int(harness.telegram.last_shown().params["message_id"])

    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=send_message_id))
    await harness.send(driver_updates.text("5"))

    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP
    harness.telegram.reset()
    await fire_timeout(harness, CONVERSATION, driver_updates.text("5"))
    assert not harness.telegram.shown, "the displaced close spoke on its timeout"
    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5

    await harness.send(driver_updates.tap("staff_pick_close_ok", message_id=message_id))
    assert harness.telegram.last_shown().text == curated("staff.cancelled", "uz")
    assert not backend_calls(harness, "POST", SESSION_CLOSE)
