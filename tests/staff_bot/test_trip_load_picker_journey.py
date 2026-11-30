"""Load water through the trip picker (spec 2026-11-25 §7.1), driven through the real dispatcher.

One button opens one message: a button per line the load screen publishes, each "—" until a number is typed. The
driver taps a line, types its number (1 or more), and the same message comes back with it; ✅ shows once a line has a
number and opens the trip once with every typed line. A lone line is asked at once, with Cancel under it (owner dev
review 2). The backend
answers are the recorded Task 13 fixtures, the copy is the seed's uz table, and every assertion is on the exact body
that reached the backend or the exact text the driver saw.
"""

from __future__ import annotations

import copy

import pytest

from staff_bot.handlers.delivery.bottle_collection import (
    MAX_BOTTLES_PER_SESSION,
    TRIP_PICKER_NUMBER,
    TRIP_PICKER_TAP,
)
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.staff_copy import curated
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    HUB,
    LOAD_SCREEN,
    RECEIVER_DRIVER_ID,
    SESSION_CURRENT,
    SESSION_OPEN,
    TRANSFER_RECIPIENTS,
    backend_calls,
    build_driver,
    open_cash_hub,
    sign_in,
    user_data,
)
from tests.staff_bot.test_staff_flow_state_and_escapes import fire_timeout

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CONVERSATION = "staff_bottle_loaded"
DRAFT = "pending_load_draft"

TITLE = "📦 Ombordan nima yukladingiz?\nMahsulotni bosing va sonini yozing."
NINETEEN_PROMPT = "19 litrlik suv: nechta yukladingiz? Son yozing."
TEN_PROMPT = "10 Litr suv: nechta yukladingiz? Son yozing."
# A Load number is 1 or more (owner dev review 2): its slip is the positive-number one.
SLIP = "Iltimos, musbat son kiriting."
TAP_FIRST = "Avval mahsulotni bosing, keyin sonini yozing."
EDIT_NOT_READ = curated("staff.trip.edit_not_read", "uz")
USE_LATEST = "Eng oxirgi xabardagi tugmalardan foydalaning."
CONFIRM, CANCEL, BACK = "✅ Tasdiqlash", "❌ Bekor qilish", "⬅️ Ro'yxatga qaytish"
PICKER_TAPS = ["staff_pick_load_0", "staff_pick_load_1", "staff_pick_load_ok", "staff_cash_hub"]
UNTYPED = ["💧 19 litrlik suv: —", "💧 10 Litr suv: —", CANCEL]


def recorded(name: str):
    return trip_fixture(name)["response"]


def refusal(name: str):
    """A recorded refusal, as the staff client hands it to the bot."""
    body = recorded(name)
    return staff_backend_failure(
        body["message"], status_code=body["status_code"], error_code=body["error_code"],
        details=body["details"], error_type=body["error"],
    )


def answer_in_turn(*replies):
    """Each call gets the next reply; the last one keeps answering after that."""
    pending = list(replies)

    def _answer(_call):
        return pending.pop(0) if len(pending) > 1 else pending[0]

    return _answer


def stripped(harness) -> list:
    """The messages whose buttons the bot took away (`editMessageReplyMarkup` with no markup), in order."""
    return [
        int(call.params["message_id"])
        for call in harness.telegram.of("editMessageReplyMarkup")
        if call.params.get("reply_markup") is None
    ]


def screen_without_ten_litre() -> dict:
    """The load screen after the admin unticked 10 L: the 19 L line alone."""
    screen = recorded("load_screen_free")
    screen["lines"] = screen["lines"][:1]
    screen["products"] = []
    return screen


async def uz_driver(monkeypatch, *load_screens):
    harness = await build_driver(monkeypatch, language="uz")
    harness.backend.route("GET", LOAD_SCREEN, answer_in_turn(*(load_screens or (recorded("load_screen_free"),))))
    driver_updates, labels = await sign_in(harness)
    await open_cash_hub(harness, driver_updates, labels, "uz")
    return harness, driver_updates, labels


async def open_the_picker(harness, driver_updates) -> int:
    """Tap 📦 Load water; return the id of the message the picker lives in."""
    await harness.send(driver_updates.tap("staff_bottle_log_loaded"))
    picker = harness.telegram.last_shown()
    assert picker.text == TITLE
    return int(picker.params["message_id"])


async def type_line(harness, driver_updates, message_id: int, index: int, number: str):
    await harness.send(driver_updates.tap(f"staff_pick_load_{index}", message_id=message_id))
    await harness.send(driver_updates.text(number))


async def test_one_load_button_draws_the_picker_and_opens_once(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    # The answer's trip buttons come from the hub read after the open (the trip it just opened).
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_owner"))

    await harness.send(driver_updates.tap("staff_bottle_log_loaded"))

    picker = harness.telegram.last_shown()
    assert picker.text == TITLE
    assert picker.button_labels() == UNTYPED, "✅ before any number"
    assert picker.callback_data() == ["staff_pick_load_0", "staff_pick_load_1", "staff_cash_hub"]
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    message_id = int(picker.params["message_id"])

    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (
        NINETEEN_PROMPT, [BACK], ["staff_pick_load_back"],
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER

    await harness.send(driver_updates.text("40"))
    assert harness.telegram.last_shown().button_labels() == ["💧 19 litrlik suv: 40", "💧 10 Litr suv: —", CONFIRM, CANCEL]
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    await harness.send(driver_updates.tap("staff_pick_load_1", message_id=message_id))
    assert harness.telegram.last_shown().text == TEN_PROMPT
    await harness.send(driver_updates.text("12"))
    assert harness.telegram.last_shown().button_labels() == ["💧 19 litrlik suv: 40", "💧 10 Litr suv: 12", CONFIRM, CANCEL]
    assert not backend_calls(harness, "POST", SESSION_OPEN), "the load was posted before ✅"

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [
        {"lines": [{"product_id": 2, "quantity": 40}, {"product_id": 3, "quantity": 12}]}
    ]
    assert harness.telegram.last_shown().text == "✅ Reys ochildi (#TRP-0412)\n💧 19 litrlik suv: 40\n💧 10 Litr suv: 12"
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)
    assert len(backend_calls(harness, "GET", LOAD_SCREEN)) == 1
    assert not backend_calls(harness, "GET", SESSION_CURRENT)


async def test_the_picker_message_is_edited_in_place(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    message_id = await open_the_picker(harness, driver_updates)
    harness.telegram.reset()

    await type_line(harness, driver_updates, message_id, 0, "40")
    await type_line(harness, driver_updates, message_id, 1, "12")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    shown = harness.telegram.shown
    assert [call.method for call in shown] == ["editMessageText"] * 5
    assert {int(call.params["message_id"]) for call in shown} == {message_id}
    assert [call.text for call in shown] == [
        NINETEEN_PROMPT, TITLE, TEN_PROMPT, TITLE, "✅ Reys ochildi (#TRP-0412)\n💧 19 litrlik suv: 40\n💧 10 Litr suv: 12",
    ]
    assert not harness.telegram.of("deleteMessage"), "the picker deletes nothing the driver typed"


async def test_a_lone_product_is_asked_at_once_and_zero_is_no_load(monkeypatch):
    """Owner dev review 2: a load screen with one product leaves nothing to choose. Load water asks its number at
    once in the tapped message, with Cancel under it (there is no list to go back to); 0 is refused like any slip, and
    the number brings the picker back with ✅."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch, screen_without_ten_litre())
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_owner"))

    await harness.send(driver_updates.tap("staff_bottle_log_loaded"))

    prompt = harness.telegram.last_shown()
    assert prompt.method == "editMessageText", "the tapped message is not the one the prompt is drawn in"
    hub_id = int(prompt.params["message_id"])
    assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (
        NINETEEN_PROMPT, [CANCEL], ["staff_cash_hub"],
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert user_data(harness)[DRAFT]["message"][1] == hub_id

    harness.telegram.reset()
    await harness.send(driver_updates.text("0"))
    assert harness.telegram.texts() == [f"{SLIP}\n\n{NINETEEN_PROMPT}"]
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert user_data(harness)[DRAFT]["lines"][0]["value"] is None
    assert not backend_calls(harness, "POST", SESSION_OPEN)

    await harness.send(driver_updates.text("20"))
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), picker.callback_data(), int(picker.params["message_id"])) == (
        TITLE, ["💧 19 litrlik suv: 20", CONFIRM, CANCEL], ["staff_pick_load_0", "staff_pick_load_ok", "staff_cash_hub"],
        hub_id,
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=hub_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [
        {"lines": [{"product_id": 2, "quantity": 20}]}
    ]
    assert harness.conversation_state(CONVERSATION) is None


async def test_a_lone_products_cancel_leaves_the_load(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch, screen_without_ten_litre())
    await harness.send(driver_updates.tap("staff_bottle_log_loaded"))
    message_id = int(harness.telegram.last_shown().params["message_id"])

    await harness.send(driver_updates.tap("staff_cash_hub", message_id=message_id))

    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)
    assert not backend_calls(harness, "POST", SESSION_OPEN)


async def test_two_products_show_confirm_only_once_one_is_typed(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    message_id = await open_the_picker(harness, driver_updates)
    assert harness.telegram.last_shown().button_labels() == UNTYPED

    await harness.send(driver_updates.tap("staff_pick_load_1", message_id=message_id))
    assert harness.telegram.last_shown().button_labels() == [BACK]
    await harness.send(driver_updates.text("7"))
    assert harness.telegram.last_shown().button_labels() == ["💧 19 litrlik suv: —", "💧 10 Litr suv: 7", CONFIRM, CANCEL]

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [
        {"lines": [{"product_id": 3, "quantity": 7}]}
    ]


async def test_a_ten_litre_only_load_never_mentions_nineteen_in_the_body(monkeypatch):
    """Only 10 L typed: the 19 L line, left untyped, is left out of the body (the open reads it as 0), and the reply
    leaves the 0 line out."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    opened = recorded("open_answer_mixed")
    opened["lines"][0].update(loaded=0, on_board=0, free=0, transferable=0)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: copy.deepcopy(opened))
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 1, "12")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [
        {"lines": [{"product_id": 3, "quantity": 12}]}
    ]
    assert harness.telegram.last_shown().text == "✅ Reys ochildi (#TRP-0412)\n💧 10 Litr suv: 12"


async def test_an_all_zero_load_is_refused_and_the_picker_returns(monkeypatch):
    """✅ does not show before a number is typed; a ✅ tapped on an older message of the picker still reaches the
    backend with no line, and its refusal comes first, then the picker in a fresh message, still without ✅."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route(
        "POST", SESSION_OPEN, answer_in_turn(refusal("open_refused_empty"), recorded("open_answer_mixed"))
    )
    message_id = await open_the_picker(harness, driver_updates)
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [{"lines": []}]
    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == "❌ Qancha yuklaganingizni kiriting: kamida bitta son 0 dan katta bo'lishi kerak."
    assert (fresh.method, fresh.text, fresh.button_labels()) == ("sendMessage", TITLE, UNTYPED)
    assert stripped(harness) == [message_id], "the old picker message kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    # The fresh message is the picker now: the next number edits it.
    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    assert fresh_id != message_id
    harness.telegram.reset()
    await type_line(harness, driver_updates, fresh_id, 0, "40")
    assert {int(call.params["message_id"]) for call in harness.telegram.shown} == {fresh_id}
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)][1:] == [
        {"lines": [{"product_id": 2, "quantity": 40}]}
    ]


async def test_a_product_unticked_meanwhile_redraws_the_picker_keeping_numbers(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(
        monkeypatch, recorded("load_screen_free"), screen_without_ten_litre()
    )
    harness.backend.route(
        "POST", SESSION_OPEN, answer_in_turn(refusal("open_refused_not_counted"), recorded("open_answer_mixed"))
    )
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    await type_line(harness, driver_updates, message_id, 1, "5")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    assert len(backend_calls(harness, "GET", LOAD_SCREEN)) == 2, "the load screen was not read again"
    # The 10 L line is gone from the picker, and the driver is told why before it (D104): never a silent redraw.
    # The picker's own sentence, not the generic refusal: that one tells the driver to reopen the load screen, which
    # the bot has just redrawn for them.
    # One line is left and it still has its 40, so nothing is asked (fix round 2): the buttons show with ✅, and one
    # tap confirms.
    refused, fresh = harness.telegram.shown
    assert refused.text == "❌ Bu mahsulot endi reysda hisobga olinmaydi. Quyidagi ro'yxat yangilangan."
    assert "Yuklash ekranini qayta oching" not in refused.text
    assert (fresh.method, fresh.text, fresh.button_labels(), fresh.callback_data()) == (
        "sendMessage", TITLE, ["💧 19 litrlik suv: 40", CONFIRM, CANCEL],
        ["staff_pick_load_0", "staff_pick_load_ok", "staff_cash_hub"],
    )
    assert stripped(harness) == [message_id], "the old picker message kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert user_data(harness)[DRAFT]["awaiting"] is None

    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    assert fresh_id != message_id
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", SESSION_OPEN)] == [
        {"lines": [{"product_id": 2, "quantity": 40}, {"product_id": 3, "quantity": 5}]},
        {"lines": [{"product_id": 2, "quantity": 40}]},
    ]


async def test_a_stale_picker_tap_is_refused_out_loud(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: recorded("open_answer_mixed"))
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))
    assert len(backend_calls(harness, "POST", SESSION_OPEN)) == 1

    for stale in ("staff_pick_load_0", "staff_pick_load_ok", "staff_pick_load_back"):
        harness.telegram.reset()
        await harness.send(driver_updates.tap(stale, message_id=message_id))

        assert [call.params.get("text") for call in harness.telegram.visible_answers] == [
            curated("staff.cancelled", "uz")
        ], f"{stale} was not refused out loud"
        assert harness.telegram.last_shown().text == curated("staff.cancelled", "uz")
        assert harness.conversation_state(CONVERSATION) is None

    assert len(backend_calls(harness, "POST", SESSION_OPEN)) == 1, "a stale ✅ opened a second trip"


async def test_a_button_on_the_pickers_earlier_message_is_refused_and_the_picker_stays(monkeypatch):
    """After a redraw the old message still carries live-looking buttons, and its line numbers may name other lines
    now (10 L was unticked). A tap there is refused out loud; the picker in the fresh message keeps its numbers."""
    harness, driver_updates, _labels = await uz_driver(
        monkeypatch, recorded("load_screen_free"), screen_without_ten_litre()
    )
    harness.backend.route("POST", SESSION_OPEN, lambda _call: refusal("open_refused_not_counted"))
    old_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, old_id, 0, "40")
    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=old_id))
    fresh_id = int(user_data(harness)[DRAFT]["message"][1])
    assert fresh_id != old_id

    for stale in ("staff_pick_load_1", "staff_pick_load_0", "staff_pick_load_ok"):
        harness.telegram.reset()
        await harness.send(driver_updates.tap(stale, message_id=old_id))

        # A neutral pointer, never "Bekor qilindi": the load is still open on the fresh message.
        assert [call.params.get("text") for call in harness.telegram.visible_answers] == [USE_LATEST]
        assert not harness.telegram.shown, "the refusal rewrote a message"
        assert [
            (int(call.params["message_id"]), call.params.get("reply_markup"))
            for call in harness.telegram.of("editMessageReplyMarkup")
        ] == [(old_id, None)], "the old message kept its buttons, or the live picker lost its own"
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
        assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [40]

    assert len(backend_calls(harness, "POST", SESSION_OPEN)) == 1, "the old message's ✅ posted the load"


async def test_a_button_the_live_picker_no_longer_has_redraws_it(monkeypatch):
    """A line index past the picker's lines, on the live message (it could not be told apart): the neutral pointer,
    and the live picker drawn again with its numbers, never blanked while its state and draft stay armed."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_pick_load_7", message_id=message_id))

    assert [call.params.get("text") for call in harness.telegram.visible_answers] == [USE_LATEST]
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), int(picker.params["message_id"])) == (
        TITLE, ["💧 19 litrlik suv: 40", "💧 10 Litr suv: —", CONFIRM, CANCEL], message_id,
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [40, None]


@pytest.mark.parametrize(
    "typed, answer", [("text", TAP_FIRST), ("edited_text", EDIT_NOT_READ)], ids=["typed", "an-edit-of-an-earlier-number"],
)
async def test_a_number_typed_without_tapping_a_line_keeps_the_picker(monkeypatch, typed, answer):
    """The sequential habit of the old load: 40 on 19 L, then 12 typed straight away for 10 L. The picker asks for a
    tap first and keeps everything; it never falls through to the main menu, which would drop the draft. Telegram's
    Edit of a number already typed reaches the same handler; it is not read (fix round 1), and says so."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    harness.telegram.reset()

    await harness.send(getattr(driver_updates, typed)("12"))

    assert harness.telegram.texts() == [answer]
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert [line["value"] for line in user_data(harness)[DRAFT]["lines"]] == [40, None]

    await harness.send(driver_updates.tap("staff_pick_load_1", message_id=message_id))
    assert harness.telegram.last_shown().text == TEN_PROMPT
    await harness.send(driver_updates.text("12"))
    assert harness.telegram.last_shown().button_labels() == [
        "💧 19 litrlik suv: 40", "💧 10 Litr suv: 12", CONFIRM, CANCEL,
    ]


async def test_an_edit_while_a_number_is_asked_is_not_read(monkeypatch):
    """An edited message while a line is asked reaches the number handler as an `edited_message` update, whose
    `update.message` is None. It does not crash, and it is not the number (fix round 1): it edits an earlier message,
    not one just refused for this line, so the bot says edits are not read and asks the line again."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    harness.telegram.reset()

    await harness.send(driver_updates.edited_text("40"))

    assert harness.telegram.texts() == [f"{EDIT_NOT_READ}\n\n{NINETEEN_PROMPT}"]
    assert user_data(harness)[DRAFT]["lines"][0]["value"] is None
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER


async def test_an_edit_fixing_a_refused_slip_is_the_number(monkeypatch):
    """"0" is refused at Load; the driver edits that same message to "40": the fix is read on the line asked."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    slip = driver_updates.text("0")
    await harness.send(slip)

    await harness.send(driver_updates.edited_text("40", message_id=slip.message.message_id))

    assert harness.telegram.last_shown().button_labels()[0] == "💧 19 litrlik suv: 40"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP


async def test_a_number_that_is_not_a_load_is_refused_with_the_same_prompt(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))

    for slip in ("0", "fourty", "4o", "40.5", "-5", "  ", str(MAX_BOTTLES_PER_SESSION + 1), "40000000000"):
        harness.telegram.reset()
        await harness.send(driver_updates.text(slip))

        assert harness.telegram.last_shown().text == f"{SLIP}\n\n{NINETEEN_PROMPT}", f"{slip!r} was not refused"
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
        assert user_data(harness)[DRAFT]["lines"][0]["value"] is None, f"{slip!r} reached the picker"

    await harness.send(driver_updates.text(str(MAX_BOTTLES_PER_SESSION)))
    assert harness.telegram.last_shown().button_labels()[0] == f"💧 19 litrlik suv: {MAX_BOTTLES_PER_SESSION}"
    assert not backend_calls(harness, "POST", SESSION_OPEN)


async def test_back_returns_to_the_picker_with_the_numbers_kept(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    await harness.send(driver_updates.tap("staff_pick_load_1", message_id=message_id))

    await harness.send(driver_updates.tap("staff_pick_load_back", message_id=message_id))

    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), int(picker.params["message_id"])) == (
        TITLE, ["💧 19 litrlik suv: 40", "💧 10 Litr suv: —", CONFIRM, CANCEL], message_id,
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert user_data(harness)[DRAFT]["awaiting"] is None


async def test_a_trip_opened_elsewhere_meanwhile_ends_the_load_with_the_short_answer(monkeypatch):
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    harness.backend.route("POST", SESSION_OPEN, lambda _call: staff_backend_failure(
        "Driver already has an open bottle session", status_code=409, error_code="BOTTLE_SESSION_ALREADY_OPEN",
    ))
    harness.backend.route("GET", HUB, lambda _call: recorded("driver_hub_owner"))
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))

    answer = harness.telegram.last_shown()
    assert answer.text == "🚫 Sizda allaqachon ochiq reys bor. Yangi suv yuklashdan oldin uni yoping."
    # Under it, the open trip's buttons as the hub reads them now: Return, not Load again (B-12).
    assert answer.callback_data() == [
        "staff_bottle_session_return", "staff_bottle_transfer_start", "bottles_invite_driver", "staff_cash_hub",
    ]
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)


# ---------------------------------------------------------------------------
# One typed number reaches one picker (controller ruling 8)
# ---------------------------------------------------------------------------


SEND_PICKER = "pending_transfer_picker"


def a_trip_to_hand_over(harness):
    harness.backend.route("GET", SESSION_CURRENT, lambda _call: recorded("session_open_mixed"))
    harness.backend.route(
        "GET", TRANSFER_RECIPIENTS,
        lambda _call: [{"user_id": RECEIVER_DRIVER_ID, "name": "Ahmad", "bottle_status": "own_session"}],
    )


async def enter_the_send(harness, driver_updates) -> int:
    """Hand over → the colleague → Choose amounts: the send picker's buttons; return its message id."""
    await harness.send(driver_updates.tap("staff_bottle_transfer_start"))
    await harness.send(driver_updates.tap(f"staff_transfer_driver_{RECEIVER_DRIVER_ID}"))
    await harness.send(driver_updates.tap("staff_transfer_choose"))
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP
    return int(harness.telegram.last_shown().params["message_id"])


async def test_entering_the_send_drops_the_load_picker_and_the_number_reaches_only_the_send(monkeypatch):
    """The load picker is on screen with 40 on 19 L; the driver walks into Hand over instead. Entering it drops the
    load draft, so the number typed next changes the send alone, the old picker's buttons are dead, and the load's
    timeout, when it fires, says nothing and leaves the send's draft alone."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    a_trip_to_hand_over(harness)
    message_id = await open_the_picker(harness, driver_updates)
    await type_line(harness, driver_updates, message_id, 0, "40")
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP

    send_message_id = await enter_the_send(harness, driver_updates)
    assert DRAFT not in user_data(harness)

    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=send_message_id))
    await harness.send(driver_updates.text("5"))

    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP
    assert DRAFT not in user_data(harness)

    harness.telegram.reset()
    await fire_timeout(harness, CONVERSATION, driver_updates.text("5"))
    assert not harness.telegram.shown, "the displaced load spoke on its timeout"
    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5

    await harness.send(driver_updates.tap("staff_pick_load_ok", message_id=message_id))
    assert harness.telegram.last_shown().text == curated("staff.cancelled", "uz")
    assert not backend_calls(harness, "POST", SESSION_OPEN)


async def test_a_load_displaced_while_waiting_for_a_number_hands_it_to_the_live_picker(monkeypatch):
    """The load was waiting for the 19 L number when the driver walked into Hand over. The load's text state is
    still armed and is registered first, so it takes the next number: it hands it to the one live picker (the
    send's, which asks for a tap first) and ends, never saying the work is lost; the send's number is typed on its
    own picker after that."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    a_trip_to_hand_over(harness)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER

    send_message_id = await enter_the_send(harness, driver_updates)
    harness.telegram.reset()
    await harness.send(driver_updates.text("5"))

    assert harness.telegram.texts() == [TAP_FIRST]
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)
    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] is None
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP

    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=send_message_id))
    await harness.send(driver_updates.text("5"))
    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5
    assert not backend_calls(harness, "POST", SESSION_OPEN)


async def test_a_displaced_load_hands_the_number_to_the_send_line_being_asked(monkeypatch):
    """The load waits for a number, the driver enters the send and taps its 19 L line: the number typed next is
    caught by the displaced load first, which hands it to the send's asked line and ends."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    a_trip_to_hand_over(harness)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    send_message_id = await enter_the_send(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=send_message_id))
    harness.telegram.reset()

    await harness.send(driver_updates.text("5"))

    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5
    assert user_data(harness)[SEND_PICKER]["awaiting"] is None
    shown = harness.telegram.last_shown()
    assert (int(shown.params["message_id"]), shown.button_labels()[0]) == (send_message_id, "💧 19 litrlik suv (to'la): 5 / 40")
    assert harness.conversation_state(CONVERSATION) is None
    assert DRAFT not in user_data(harness)

    # The send's own conversation is still in its text state: the next number asks for a tap, nothing is lost.
    harness.telegram.reset()
    await harness.send(driver_updates.text("7"))
    assert harness.telegram.texts() == [TAP_FIRST]
    assert user_data(harness)[SEND_PICKER]["lines"][0]["value"] == 5
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_TAP


async def test_entering_the_load_drops_a_send_being_typed(monkeypatch):
    """The other way round: the send picker waits for the 19 L number, the driver opens Load water. The send's
    draft goes, and the number the driver types on the picker is the load's."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    a_trip_to_hand_over(harness)
    send_message_id = await enter_the_send(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=send_message_id))
    assert harness.conversation_state("staff_bottle_transfer") == TRIP_PICKER_NUMBER

    message_id = await open_the_picker(harness, driver_updates)
    assert "pending_transfer_flow" not in user_data(harness)
    await type_line(harness, driver_updates, message_id, 0, "40")

    assert user_data(harness)[DRAFT]["lines"][0]["value"] == 40
    assert SEND_PICKER not in user_data(harness)


@pytest.mark.parametrize("typed", ["text", "edited_text"], ids=["typed", "an-edit"])
async def test_a_load_displaced_with_no_live_picker_answers_a_number_or_an_edit_without_raising(monkeypatch, typed):
    """The load waits for the 19 L number when the driver taps Hand over: entering it drops every picker draft and
    the send has no picker yet (the colleague list). The load's text state is still armed and takes the next
    message, a typed number or an Edit of an earlier one (an `edited_message` update, whose `update.message` is
    None): it ends without raising and posts nothing, and a typed one is answered as timed out."""
    harness, driver_updates, _labels = await uz_driver(monkeypatch)
    a_trip_to_hand_over(harness)
    errors = []

    async def record(_update, context):
        errors.append(context.error)

    harness.application.add_error_handler(record)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_load_0", message_id=message_id))
    await harness.send(driver_updates.tap("staff_bottle_transfer_start"))
    assert DRAFT not in user_data(harness)
    harness.telegram.reset()

    await harness.send(getattr(driver_updates, typed)("40"))

    assert errors == []
    assert harness.conversation_state(CONVERSATION) is None
    assert harness.telegram.texts() == [curated("staff.flow_timed_out", "uz")]
    assert not backend_calls(harness, "POST", SESSION_OPEN)
