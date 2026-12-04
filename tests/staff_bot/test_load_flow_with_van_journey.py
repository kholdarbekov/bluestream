"""Load water on a van (spec 2026-11-18 §6.18, accessories Task 37), driven through the real dispatcher.

Load is the trip picker. Its title carries the van line the load screen publishes (`van_line`, `vehicles`): the
preselected van ("🚐 Damas 01A123BC") with 🔄 to change it or go without one, a busy van with 🤝 Join first and "I'm
not in this van", or the van list. A van whose row allows an empty load (`empty_load_ok`) shows ✅ with nothing typed;
a typed 0 is still refused. When the chosen van's row names `handover_count_products`, ✅ asks the blind handover count
(the `stock_count` picker) before the one open call, which carries `vehicle_id` and `handover_lines`. The only backend
read at Load is the load screen.

Every backend answer is a recorded fixture (`tests/integration/test_trip_lines_fixtures.py`), every sentence the
seed's uz copy, and every assertion is on the exact body that reached the backend or the exact text the driver saw.
"""

from __future__ import annotations

import copy

import pytest

from staff_bot.handlers.delivery.bottle_collection import TRIP_PICKER_NUMBER, TRIP_PICKER_TAP
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.staff_copy import curated, translation_table
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    BOTTLE_KEYS,
    HUB,
    JOIN_REQUEST,
    JOINABLE,
    LOAD_SCREEN,
    MENU_KEYS,
    SESSION_OPEN,
    TRANSFERS_PENDING,
    backend_calls,
    build_driver,
    open_cash_hub,
    sign_in,
    user_data,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CONVERSATION = "staff_bottle_loaded"
LOAD_DRAFT = "pending_load_draft"
COUNT_DRAFT = "pending_stock_count_picker"

VAN_KEYS = (
    "staff.trip.van_line_busy",
    "staff.trip.van_line_without",
    "staff.trip.van_choose_title",
    "staff.trip.van_change",
    "staff.trip.van_join",
    "staff.trip.van_not_in",
    "staff.trip.van_without",
    "staff.trip.handover_count_title",
    "staff.trip.stock_count_prompt",
    "staff.trip.receive_open_on_van_first",
    "staff.trip.van_block.vehicle_busy",
    "staff.trip.van_block.vehicle_inactive",
    "staff.trip.van_block.handover_count_changed",
    "staff.error.api.bottle_session_vehicle_blocked",
    "staff.delivery.pending_transfers_title",
    "staff.bottles.session_owner",
    "staff.bottles.unit_on_truck",
    "staff.bottles.join_session_confirm_title",
    "staff.bottles.join_session_confirm_note",
    "staff.bottles.confirm_join",
)

LOAD_TITLE = "📦 Ombordan nima yukladingiz?\nMahsulotni bosing va sonini yozing."
DAMAS = "🚐 Damas 01A123BC"
DAMAS_TITLE = f"{DAMAS}\n\n{LOAD_TITLE}"
WITHOUT_TITLE = f"🚐 Mashinasiz\n\n{LOAD_TITLE}"
CHOOSE_TITLE = "🚐 Bugun qaysi mashinada ishlaysiz?"
BUSY_TITLE = "🚐 Damas 01A123BC — Ahmad reysida"
HANDOVER_TITLE = "🚐 Damas 01A123BC — oxirgi javobgar: Ahmad\nMashinadagi tovarni sanang:"
PUMP_PROMPT = "Qo'l nasosi: mashinada nechta? Son yozing (0 ham bo'ladi)."
NINETEEN_PROMPT = "19 litrlik suv: nechta yukladingiz? Son yozing."
OPENED = "✅ Reys ochildi (#TRP-0412)"
RECEIVE_LINE = "Bugun mashinada ishlasangiz, avval reysni mashinada oching (0 ham bo'ladi)."
CONFIRM, CANCEL = "✅ Tasdiqlash", "❌ Bekor qilish"
CHANGE = "🔄 Boshqa / mashinasiz"
UNTYPED = ["💧 19 litrlik suv: —", "💧 10 Litr suv: —"]


def recorded(name: str):
    return trip_fixture(name)["response"]


def refusal(name: str):
    """A recorded refusal, as the staff client hands it to the bot."""
    body = recorded(name)
    return staff_backend_failure(
        body["message"],
        status_code=body["status_code"],
        error_code=body["error_code"],
        details=body["details"],
        error_type=body["error"],
    )


def in_turn(*replies):
    """Each call gets the next reply; the last one keeps answering after that."""
    pending = [copy.deepcopy(reply) for reply in replies]

    def _answer(_call):
        return pending.pop(0) if len(pending) > 1 else copy.deepcopy(pending[0])

    return _answer


async def uz_driver(monkeypatch, *load_screens):
    """A uz driver at the Cash hub; each Load reads the next of `load_screens`."""
    harness = await build_driver(
        monkeypatch,
        language="uz",
        translations=translation_table(MENU_KEYS + BOTTLE_KEYS + VAN_KEYS),
    )
    harness.backend.route("GET", LOAD_SCREEN, in_turn(*load_screens))
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_owner"))
    driver_updates, labels = await sign_in(harness)
    await open_cash_hub(harness, driver_updates, labels, "uz")
    return harness, driver_updates


async def tap_load(harness, driver_updates):
    """📦 Load water; returns (what the driver saw, the picker message id, the backend calls made by the tap)."""
    before = len(harness.backend.calls)
    await harness.send(driver_updates.tap("staff_bottle_log_loaded"))
    shown = harness.telegram.last_shown()
    return shown, int(shown.params["message_id"]), before


def reads_before_the_open(harness, since: int) -> list:
    """Every GET the bot made from the Load tap until its first open."""
    reads = []
    for call in harness.backend.calls[since:]:
        if call.method == "POST" and call.endpoint == SESSION_OPEN:
            break
        if call.method == "GET":
            reads.append(call.endpoint)
    return reads


def opens(harness) -> list:
    return [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)]


def one_line(screen: dict) -> dict:
    screen["lines"] = screen["lines"][:1]
    return screen


async def type_line(harness, driver_updates, message_id: int, index: int, number: str):
    await harness.send(driver_updates.tap(f"staff_pick_load_{index}", message_id=message_id))
    await harness.send(driver_updates.text(number))


# --------------------------------------------------------------------------- #
# The preselected van
# --------------------------------------------------------------------------- #


async def test_the_preselected_van_is_in_the_title_and_typing_goes_straight_through(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_on_van"))

    picker, message_id, since = await tap_load(harness, driver_updates)

    assert picker.text == DAMAS_TITLE
    # The van allows an empty load: ✅ is there before any number.
    assert picker.button_labels() == [*UNTYPED, CHANGE, CONFIRM, CANCEL]
    assert picker.callback_data() == [
        "staff_pick_load_0",
        "staff_pick_load_1",
        "staff_load_van_change",
        "staff_pick_load_ok",
        "staff_cash_hub",
    ]

    await type_line(harness, driver_updates, message_id, 0, "40")
    await type_line(harness, driver_updates, message_id, 1, "12")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [
        {"lines": [{"product_id": 2, "quantity": 40}, {"product_id": 3, "quantity": 12}], "vehicle_id": 1}
    ]
    assert reads_before_the_open(harness, since) == [LOAD_SCREEN], "Load made a read besides the load screen"
    assert harness.telegram.last_shown().text == (f"{OPENED}\n💧 19 litrlik suv: 40\n💧 10 Litr suv: 12\n{DAMAS}")
    assert harness.conversation_state(CONVERSATION) is None
    assert LOAD_DRAFT not in user_data(harness)


async def test_no_water_on_a_van_opens_from_the_first_confirm(monkeypatch):
    """A pumps-only shift: ✅ with nothing typed sends no line and the van (F3)."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_on_van_empty"))

    _picker, message_id, _since = await tap_load(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [], "vehicle_id": 1}]
    assert harness.telegram.last_shown().text == f"{OPENED}\n{DAMAS}"


async def test_a_lone_line_on_a_van_shows_its_buttons_and_zero_is_still_refused(monkeypatch):
    """With the van's empty-load flag a one-line picker shows ✅ instead of asking at once; a typed 0 is a slip."""
    harness, driver_updates = await uz_driver(monkeypatch, one_line(recorded("load_screen_free_with_van")))

    picker, message_id, _since = await tap_load(harness, driver_updates)

    assert picker.button_labels() == [UNTYPED[0], CHANGE, CONFIRM, CANCEL]
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    await harness.send(driver_updates.text("0"))
    assert harness.telegram.last_shown().text == "\n\n".join(
        [curated("staff.delivery.invalid_bottle_count", "uz"), NINETEEN_PROMPT]
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert user_data(harness)[LOAD_DRAFT]["lines"][0]["value"] is None


# --------------------------------------------------------------------------- #
# 🔄 Another van, or without one
# --------------------------------------------------------------------------- #


async def test_change_then_without_a_van_needs_a_number_and_sends_a_null_van(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    _picker, message_id, since = await tap_load(harness, driver_updates)

    await harness.send(driver_updates.tap("staff_load_van_change", message_id=message_id))
    listed = harness.telegram.last_shown()
    assert (listed.text, listed.button_labels(), listed.callback_data()) == (
        CHOOSE_TITLE,
        [DAMAS, "Mashinasiz", CANCEL],
        ["staff_load_van_1", "staff_load_van_none", "staff_cash_hub"],
    )
    assert int(listed.params["message_id"]) == message_id, "the van list is not the picker's own message"

    await harness.send(driver_updates.tap("staff_load_van_none", message_id=message_id))
    without = harness.telegram.last_shown()
    assert (without.text, without.button_labels()) == (
        WITHOUT_TITLE,
        [*UNTYPED, CHANGE, CANCEL],
    ), "✅ without a van before any number"

    await type_line(harness, driver_updates, message_id, 0, "40")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [{"product_id": 2, "quantity": 40}], "vehicle_id": None}]
    assert reads_before_the_open(harness, since) == [LOAD_SCREEN]
    assert harness.telegram.last_shown().text == f"{OPENED}\n💧 19 litrlik suv: 40\n💧 10 Litr suv: 12"


async def test_a_refused_empty_load_on_a_van_brings_the_picker_back(monkeypatch):
    """An empty load stays the backend's to refuse (spec §6.18 "0 water on a van"): its refusal, then the picker again
    in a fresh message, with its van."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: refusal("open_refused_empty"))
    _picker, message_id, _since = await tap_load(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [], "vehicle_id": 1}]
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == f"❌ {curated('staff.error.api.bottle_session_empty_load', 'uz')}"
    assert (fresh.method, fresh.text, fresh.button_labels()) == (
        "sendMessage",
        DAMAS_TITLE,
        [*UNTYPED, CHANGE, CONFIRM, CANCEL],
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP


async def test_a_confirm_without_a_van_and_without_a_number_posts_nothing(monkeypatch):
    """✅ submits only a picker that can be submitted (owner ruling): one tapped before the driver went without the van
    redraws the picker as it is now, without ✅, and nothing reaches the backend."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    _picker, message_id, _since = await tap_load(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_load_van_change", message_id=message_id))
    await harness.send(driver_updates.tap("staff_load_van_none", message_id=message_id))

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == []
    shown = harness.telegram.last_shown()
    assert (shown.text, shown.button_labels()) == (WITHOUT_TITLE, [*UNTYPED, CHANGE, CANCEL])
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP


async def test_a_confirm_raced_with_change_redraws_the_van_choice_and_opens_nothing(monkeypatch):
    """Fix round 1, Important 1: ✅ was on screen (a van that allows an empty load), the driver tapped 🔄 and then ✅
    on the same message before the van list landed. The trip must not open without a van he never chose: nothing
    is posted and the van choice is drawn again."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free_with_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    _picker, message_id, _since = await tap_load(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    await harness.send(driver_updates.tap("staff_load_van_change", message_id=message_id))
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [], "the trip opened on a van the driver never chose"
    shown = harness.telegram.last_shown()
    assert (shown.text, shown.button_labels()) == (CHOOSE_TITLE, [DAMAS, "Mashinasiz", CANCEL])
    assert int(shown.params["message_id"]) == message_id
    assert user_data(harness)[LOAD_DRAFT]["lines"][0]["value"] == 40, "the typed number was lost"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP


async def test_the_van_list_opens_on_the_van_the_driver_picks(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_two_vans"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_on_van_empty"))

    listed, message_id, _since = await tap_load(harness, driver_updates)
    assert (listed.text, listed.button_labels()) == (
        CHOOSE_TITLE,
        [DAMAS, "🚐 Labo 01B456CD", "Mashinasiz", CANCEL],
    )

    await harness.send(driver_updates.tap("staff_load_van_2", message_id=message_id))
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels()) == (
        f"🚐 Labo 01B456CD\n\n{LOAD_TITLE}",
        [*UNTYPED, CHANGE, CONFIRM, CANCEL],
    )
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [], "vehicle_id": 2}]


async def test_a_blocked_van_in_the_list_says_why_and_stays_on_the_list(monkeypatch):
    screen = recorded("load_screen_two_vans")
    screen["vehicles"][1].update(block_code="vehicle_inactive", empty_load_ok=False)
    harness, driver_updates = await uz_driver(monkeypatch, screen)
    _listed, message_id, _since = await tap_load(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_load_van_2", message_id=message_id))

    [answer] = harness.telegram.of("answerCallbackQuery")
    assert answer.params["text"] == curated("staff.trip.van_block.vehicle_inactive", "uz")
    assert not harness.telegram.shown, "the list was redrawn for a van that cannot be chosen"
    assert user_data(harness)[LOAD_DRAFT]["van"]["kind"] == "choose"


async def test_a_van_row_with_an_unknown_block_code_reads_the_generic_sentence(monkeypatch):
    screen = recorded("load_screen_two_vans")
    screen["vehicles"][1].update(block_code="something_new", empty_load_ok=False)
    harness, driver_updates = await uz_driver(monkeypatch, screen)
    _listed, message_id, _since = await tap_load(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_load_van_2", message_id=message_id))

    [answer] = harness.telegram.of("answerCallbackQuery")
    assert answer.params["text"] == curated("staff.error.api.bottle_session_vehicle_blocked", "uz")


# --------------------------------------------------------------------------- #
# A busy van
# --------------------------------------------------------------------------- #


async def test_a_busy_van_offers_join_first_and_join_asks_the_trips_owner(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_busy_van"))
    harness.backend.route("GET", JOINABLE, lambda _call: recorded("joinable_on_van"))
    harness.backend.route("POST", JOIN_REQUEST, lambda _call: recorded("join_request_on_van"))

    busy, message_id, _since = await tap_load(harness, driver_updates)

    assert (busy.text, busy.button_labels(), busy.callback_data()) == (
        BUSY_TITLE,
        ["🤝 Ahmad reysiga qo'shilish", "Men bu mashinada emasman", CANCEL],
        ["bottles_join_confirm_1", "staff_load_van_none", "staff_cash_hub"],
    )

    await harness.send(driver_updates.tap("bottles_join_confirm_1", message_id=message_id))
    confirm = harness.telegram.last_shown()
    assert DAMAS in confirm.text, "the join screen does not name the van"
    assert LOAD_DRAFT not in user_data(harness), "the load stayed armed behind the join"
    assert harness.conversation_state(CONVERSATION) is None

    await harness.send(driver_updates.tap("bottles_join_request_1"))
    assert [call.data for call in backend_calls(harness, "POST", JOIN_REQUEST)] == [{"session_id": 1}]
    assert opens(harness) == []


async def test_a_join_tapped_on_an_older_message_leaves_the_live_load_armed(monkeypatch):
    """Fix round 1, Minor 4: 🤝 from a message that is not the live picker's is pointed at the live one; the load
    stays armed and no join screen is read."""
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_busy_van"))
    harness.backend.route("GET", JOINABLE, lambda _call: recorded("joinable_on_van"))
    _busy, message_id, _since = await tap_load(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("bottles_join_confirm_1", message_id=message_id + 50))

    [answer] = harness.telegram.of("answerCallbackQuery")
    assert answer.params["text"] == curated("staff.trip.use_latest_message", "uz")
    assert LOAD_DRAFT in user_data(harness), "a stale 🤝 dropped the live load"
    assert not backend_calls(harness, "GET", JOINABLE)
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP


async def test_not_in_this_van_opens_his_own_trip_without_one(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_busy_van"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    _busy, message_id, _since = await tap_load(harness, driver_updates)

    await harness.send(driver_updates.tap("staff_load_van_none", message_id=message_id))
    assert harness.telegram.last_shown().text == WITHOUT_TITLE
    await type_line(harness, driver_updates, message_id, 1, "12")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [{"product_id": 3, "quantity": 12}], "vehicle_id": None}]


async def test_a_co_driver_is_refused_before_any_number(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_co_driver"))

    refused, _message_id, _since = await tap_load(harness, driver_updates)

    assert refused.text.startswith("Siz Ahmadning reysidasiz. O'z reysingizni ochish uchun avval undan chiqing.")
    assert harness.conversation_state(CONVERSATION) is None
    assert LOAD_DRAFT not in user_data(harness)


# --------------------------------------------------------------------------- #
# The handover count
# --------------------------------------------------------------------------- #


async def test_the_handover_count_is_asked_after_confirm_and_posted_with_the_open(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_handover"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_handover"))
    _picker, message_id, since = await tap_load(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert opens(harness) == [], "the trip opened before the handover count"
    asked = harness.telegram.last_shown()
    # One box: asked at once, under the van and who answered for it; blind (no figure to count against).
    assert (asked.text, asked.button_labels()) == (f"{HANDOVER_TITLE}\n\n{PUMP_PROMPT}", [CANCEL])
    assert int(asked.params["message_id"]) == message_id
    assert LOAD_DRAFT not in user_data(harness) and COUNT_DRAFT in user_data(harness)

    await harness.send(driver_updates.text("-1"))
    assert harness.telegram.last_shown().text == "\n\n".join(
        [curated("staff.delivery.invalid_count_zero_ok", "uz"), PUMP_PROMPT]
    )
    await harness.send(driver_updates.text("2"))
    counted = harness.telegram.last_shown()
    assert (counted.text, counted.button_labels()) == (HANDOVER_TITLE, ["🧰 Qo'l nasosi: 2", CONFIRM, CANCEL])

    await harness.send(driver_updates.tap("staff_pick_stock_count_ok", message_id=message_id))

    assert opens(harness) == [
        {
            "lines": [{"product_id": 2, "quantity": 40}],
            "vehicle_id": 1,
            "handover_lines": [{"product_id": 4, "counted": 2}],
        }
    ]
    assert reads_before_the_open(harness, since) == [LOAD_SCREEN]
    assert harness.telegram.last_shown().text == f"{OPENED}\n💧 19 litrlik suv: 40\n{DAMAS}"
    assert COUNT_DRAFT not in user_data(harness)


async def test_a_handover_count_of_zero_is_an_answer(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_handover"))
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_handover"))
    _picker, message_id, _since = await tap_load(harness, driver_updates)

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))
    await harness.send(driver_updates.text("0"))
    await harness.send(driver_updates.tap("staff_pick_stock_count_ok", message_id=message_id))

    assert opens(harness) == [{"lines": [], "vehicle_id": 1, "handover_lines": [{"product_id": 4, "counted": 0}]}]


async def test_a_changed_count_need_reads_the_load_screen_again_and_asks_again(monkeypatch):
    """The open answers `handover_count_changed` (pumps went on the van after the load screen was read): the load
    screen is read again, the reason shown, and the picker drawn again with the numbers and the van kept; its ✅ now
    asks the handover count, and the second open carries it."""
    harness, driver_updates = await uz_driver(
        monkeypatch,
        recorded("load_screen_free_with_van"),
        recorded("load_screen_handover"),
    )
    harness.backend.route(
        "POST",
        SESSION_OPEN,
        in_turn(refusal("open_refused_handover_count_changed"), recorded("open_answer_handover")),
    )
    _picker, message_id, _since = await tap_load(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert len(backend_calls(harness, "GET", LOAD_SCREEN)) == 2, "the load screen was not read again"
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == f"❌ {curated('staff.trip.van_block.handover_count_changed', 'uz')}"
    assert (fresh.method, fresh.text, fresh.button_labels()) == (
        "sendMessage",
        DAMAS_TITLE,
        ["💧 19 litrlik suv: 40", UNTYPED[1], CHANGE, CONFIRM, CANCEL],
    )
    # The fresh message is the picker now.
    fresh_id = int(user_data(harness)[LOAD_DRAFT]["message"][1])
    assert fresh_id != message_id

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=fresh_id))
    assert harness.telegram.last_shown().text == f"{HANDOVER_TITLE}\n\n{PUMP_PROMPT}"
    await harness.send(driver_updates.text("2"))
    await harness.send(driver_updates.tap("staff_pick_stock_count_ok", message_id=fresh_id))

    assert opens(harness) == [
        {"lines": [{"product_id": 2, "quantity": 40}], "vehicle_id": 1},
        {
            "lines": [{"product_id": 2, "quantity": 40}],
            "vehicle_id": 1,
            "handover_lines": [{"product_id": 4, "counted": 2}],
        },
    ]


async def test_another_block_code_says_its_own_reason_and_draws_the_van_as_it_is_now(monkeypatch):
    harness, driver_updates = await uz_driver(
        monkeypatch,
        recorded("load_screen_free_with_van"),
        recorded("load_screen_busy_van"),
    )
    harness.backend.route("POST", SESSION_OPEN, lambda _call: refusal("open_refused_vehicle_busy"))
    _picker, message_id, _since = await tap_load(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == f"❌ {curated('staff.trip.van_block.vehicle_busy', 'uz')}"
    assert (fresh.text, fresh.callback_data()) == (
        BUSY_TITLE,
        ["bottles_join_confirm_1", "staff_load_van_none", "staff_cash_hub"],
    )


# --------------------------------------------------------------------------- #
# The join list and the water-receive screen
# --------------------------------------------------------------------------- #


async def test_the_join_list_names_the_van(monkeypatch):
    harness, driver_updates = await uz_driver(monkeypatch, recorded("load_screen_free"))
    harness.backend.route("GET", JOINABLE, lambda _call: recorded("joinable_on_van"))

    await harness.send(driver_updates.tap("bottles_join_session"))

    assert DAMAS in harness.telegram.last_shown().text.split("\n")


@pytest.mark.parametrize("screen, shown", [("load_screen_free_with_van", True), ("load_screen_free", False)])
async def test_the_water_receive_screen_says_to_open_on_the_van_exactly_when_a_van_is_free_to_open(
    monkeypatch,
    screen,
    shown,
):
    harness, driver_updates = await uz_driver(monkeypatch, recorded(screen))
    harness.backend.route("GET", TRANSFERS_PENDING, lambda _call: recorded("transfers_pending_mixed"))

    await harness.send(driver_updates.tap("staff_bottle_transfers_pending"))

    inbox = harness.telegram.last_shown().text
    assert recorded(screen)["van_free_to_open"] is shown
    assert (RECEIVE_LINE in inbox) is shown
    if shown:
        assert inbox.endswith(f"\n\n{RECEIVE_LINE}")
