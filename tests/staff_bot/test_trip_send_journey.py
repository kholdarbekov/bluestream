"""Hand over to a colleague through the trip picker (spec 2026-11-25 §7.1 "Send"), driven through the real dispatcher.

The send screen lists what the trip can hand over, one line per product with the 19 L line's empties right under it, as
the backend publishes them (`transferable`, the empties nested in their line), and Send all names the same lines, the 19
L full bottles and its empties each by the product (spec 2026-11-25 §16.2, R2). "Choose amounts" is the trip picker: one
button per line with something to hand over, each "—" until typed and showing its cap, a typed number (1 or more) per
tapped line, and ✅, shown once a line has a number, sends one transfer with every typed line; a lone line is asked at
once (owner dev review 2). The backend caps each number; its refusal comes first, then the send picker again with the
trip as it is now and every typed number kept. The backend answers are the recorded Task 13 fixtures, the copy is the
seed's uz table, and every assertion is on the exact body that reached the backend or the exact text the driver saw.
"""

from __future__ import annotations

import pytest

from staff_bot.handlers.delivery.bottle_collection import (
    BOTTLE_TRANSFER_SEND_CHOICE,
    TRIP_PICKER_NUMBER,
    TRIP_PICKER_TAP,
)
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    SESSION_CURRENT,
    TRANSFER_RECIPIENTS,
    TRANSFERS,
    backend_calls,
    build_driver,
    open_cash_hub,
    sign_in,
    user_data,
)
from tests.staff_bot.test_trip_load_picker_journey import answer_in_turn, recorded, refusal

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CONVERSATION = "staff_bottle_transfer"
PICKER = "pending_transfer_picker"
# The recorded transfers go to driver 2, Ahmad.
AHMAD = 2

SEND_PROMPT = "📦 Nimani topshirasiz?"
# session_open_mixed: 19 L 40 (and its 6 empties) and 10 L 12 can be handed over.
SEND_SCREEN_TAPS = ["staff_transfer_send_all", "staff_transfer_choose", "staff_cash_hub"]
TITLE = "📦 Nimani berasiz? (Ahmad)"
NINETEEN_PROMPT = "19 litrlik suv (to'la): nechta berasiz? Son yozing (ko'pi bilan 40)."
TEN_PROMPT = "10 Litr suv: nechta berasiz? Son yozing (ko'pi bilan 12)."
# A Send number is 1 or more (owner dev review 2): its slip is the positive-number one.
SLIP = "Iltimos, musbat son kiriting."
SEND, CANCEL = "✅ Yuborish", "❌ Bekor qilish"
PICKER_TAPS = ["staff_pick_send_0", "staff_pick_send_1", "staff_pick_send_2", "staff_pick_send_ok", "staff_cash_hub"]


def mixed_with(*, nineteen=None, ten_litre=None, empties=None) -> dict:
    """session_open_mixed with the `transferable` of some lines changed (and on board with it); `empties` is the 19 L
    line's nested empties block."""
    session = recorded("session_open_mixed")
    nineteen_line, ten_litre_line = session["lines"]
    for block, n in ((nineteen_line, nineteen), (ten_litre_line, ten_litre), (nineteen_line["empties"], empties)):
        if n is not None:
            block.update(transferable=n, on_board=n)
            if "free" in block:
                block["free"] = n
    return session


async def uz_sender(monkeypatch, *sessions):
    harness = await build_driver(monkeypatch, language="uz")
    harness.backend.route(
        "GET", SESSION_CURRENT, answer_in_turn(*(sessions or (recorded("session_open_mixed"),)))
    )
    harness.backend.route(
        "GET", TRANSFER_RECIPIENTS,
        lambda _call: [{"user_id": AHMAD, "name": "Ahmad", "bottle_status": "own_session"}],
    )
    driver_updates, labels = await sign_in(harness)
    await open_cash_hub(harness, driver_updates, labels, "uz")
    return harness, driver_updates


async def the_send_screen(harness, driver_updates):
    """Hand over → Ahmad: the send screen."""
    await harness.send(driver_updates.tap("staff_bottle_transfer_start"))
    await harness.send(driver_updates.tap(f"staff_transfer_driver_{AHMAD}"))
    assert harness.conversation_state(CONVERSATION) == BOTTLE_TRANSFER_SEND_CHOICE
    return harness.telegram.last_shown()


async def open_the_picker(harness, driver_updates) -> int:
    """The send screen's "Choose amounts"; return the id of the message the send picker lives in."""
    screen = await the_send_screen(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_transfer_choose"))
    picker = harness.telegram.last_shown()
    assert picker.text == TITLE
    assert int(picker.params["message_id"]) == int(screen.params["message_id"]), "the picker is a new message"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    return int(picker.params["message_id"])


async def type_line(harness, driver_updates, message_id: int, index: int, number: str):
    await harness.send(driver_updates.tap(f"staff_pick_send_{index}", message_id=message_id))
    await harness.send(driver_updates.text(number))


async def test_choose_amounts_offers_only_lines_with_something_to_send(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch)

    message_id = await open_the_picker(harness, driver_updates)

    picker = harness.telegram.last_shown()
    assert picker.button_labels() == [
        "💧 19 litrlik suv (to'la): — / 40", "♻️ 19 litrlik suv (bo'sh idish): — / 6", "💧 10 Litr suv: — / 12",
        CANCEL,
    ], "✅ before any number"
    assert picker.callback_data() == ["staff_pick_send_0", "staff_pick_send_1", "staff_pick_send_2", "staff_cash_hub"]

    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=message_id))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.callback_data()) == (NINETEEN_PROMPT, ["staff_pick_send_back"])
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert not backend_calls(harness, "POST", TRANSFERS), "a transfer was sent before ✅"


async def test_send_lists_the_empties_under_their_product(monkeypatch):
    """R2 (spec 2026-11-25 §16.2, §16.7): the empties are the 19 L line's own. The picker draws them right under its
    full bottles, named by the product, each capped at what the backend publishes; the body is unchanged (the full
    bottles in `lines`, the empties in `empty_quantity`)."""
    harness, driver_updates = await uz_sender(monkeypatch, mixed_with(nineteen=10, ten_litre=8, empties=18))
    harness.backend.route("POST", TRANSFERS, lambda _call: recorded("transfer_send_answer"))
    message_id = await open_the_picker(harness, driver_updates)
    assert harness.telegram.last_shown().button_labels() == [
        "💧 19 litrlik suv (to'la): — / 10", "♻️ 19 litrlik suv (bo'sh idish): — / 18", "💧 10 Litr suv: — / 8",
        CANCEL,
    ]

    await harness.send(driver_updates.tap("staff_pick_send_1", message_id=message_id))
    assert harness.telegram.last_shown().text == (
        "19 litrlik suv (bo'sh idish): nechta berasiz? Son yozing (ko'pi bilan 18)."
    )
    await harness.send(driver_updates.text("3"))
    await type_line(harness, driver_updates, message_id, 0, "5")
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [{
        "receiver_driver_id": AHMAD,
        "lines": [{"product_id": 2, "quantity": 5}],
        "empty_quantity": 3,
    }]


async def test_a_line_with_nothing_to_hand_over_is_not_offered(monkeypatch):
    """Every 10 L on the truck is promised to a stop (`transferable` 0): the picker asks only the 19 L and the
    empties."""
    harness, driver_updates = await uz_sender(monkeypatch, mixed_with(ten_litre=0))

    await open_the_picker(harness, driver_updates)

    assert harness.telegram.last_shown().button_labels() == [
        "💧 19 litrlik suv (to'la): — / 40", "♻️ 19 litrlik suv (bo'sh idish): — / 6", CANCEL,
    ]


async def test_the_picker_sends_one_transfer_with_lines(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch)
    answer = trip_fixture("transfer_send_answer")
    harness.backend.route("POST", TRANSFERS, lambda _call: answer["response"])
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 0, "5")
    await type_line(harness, driver_updates, message_id, 1, "3")
    await type_line(harness, driver_updates, message_id, 2, "2")
    assert harness.telegram.last_shown().button_labels() == [
        "💧 19 litrlik suv (to'la): 5 / 40", "♻️ 19 litrlik suv (bo'sh idish): 3 / 6", "💧 10 Litr suv: 2 / 12",
        SEND, CANCEL,
    ]
    assert not backend_calls(harness, "POST", TRANSFERS)

    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    sent = [call.data for call in backend_calls(harness, "POST", TRANSFERS)]
    assert sent == [{
        "receiver_driver_id": AHMAD,
        "lines": [{"product_id": 2, "quantity": 5}, {"product_id": 3, "quantity": 2}],
        "empty_quantity": 3,
    }]
    assert sent == [answer["request"]["body"]]
    receipt = harness.telegram.last_shown()
    assert receipt.text == (
        "✅ <b>O'tkazish boshlandi!</b>\n\n"
        "📦 <b>19 litrlik suv (to'la) 5 · 19 litrlik suv (bo'sh idish) 3 · 10 Litr suv 2</b>\n"
        "Qabul qiluvchi haydovchi tasdiqlash uchun bildirishnoma oladi.\nRaqam: <code>TRF-0001</code>"
    )
    assert int(receipt.params["message_id"]) == message_id, "the receipt is not the picker's message"
    assert "staff_bottle_transfers_pending" in receipt.callback_data()
    assert harness.conversation_state(CONVERSATION) is None
    for key in ("pending_transfer_flow", "pending_transfer_receiver_id", PICKER):
        assert key not in user_data(harness), f"{key} outlived the transfer it belonged to"

    # The picker is still in the chat: its ✅ cannot send a second transfer.
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))
    assert len(backend_calls(harness, "POST", TRANSFERS)) == 1


async def test_a_line_left_untyped_is_left_out_of_the_body(monkeypatch):
    """The backend reads a line left out as none sent (`_record_bottle_transfer`: "a line left out sends none"; the
    transfer still keeps a unit line declared 0 for it)."""
    harness, driver_updates = await uz_sender(monkeypatch)
    harness.backend.route("POST", TRANSFERS, lambda _call: recorded("transfer_send_answer"))
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 0, "5")
    await type_line(harness, driver_updates, message_id, 1, "3")
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [{
        "receiver_driver_id": AHMAD,
        "lines": [{"product_id": 2, "quantity": 5}],
        "empty_quantity": 3,
    }]


async def test_empties_alone_send_no_product_line(monkeypatch):
    """Only the empties typed: ✅ shows, and the body is `lines: []` with the empties (an empties-only send)."""
    harness, driver_updates = await uz_sender(monkeypatch)
    harness.backend.route("POST", TRANSFERS, lambda _call: recorded("transfer_send_answer"))
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 1, "4")
    assert harness.telegram.last_shown().button_labels()[-2:] == [SEND, CANCEL]
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [
        {"receiver_driver_id": AHMAD, "lines": [], "empty_quantity": 4}
    ]


async def ask_the_lone_line(harness, driver_updates) -> int:
    """The send screen's "Choose amounts" on a trip with one line to hand over: its number is asked at once in the
    send screen's message, with Cancel under it; return that message's id."""
    screen = await the_send_screen(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_transfer_choose"))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (TEN_PROMPT, [CANCEL], ["staff_cash_hub"])
    assert int(prompt.params["message_id"]) == int(screen.params["message_id"]), "the prompt is a new message"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    return int(prompt.params["message_id"])


async def test_a_lone_line_is_asked_at_once_and_zero_is_no_send(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch, recorded("session_open_ten_litre_only"))
    harness.backend.route("POST", TRANSFERS, lambda _call: recorded("transfer_send_answer"))
    message_id = await ask_the_lone_line(harness, driver_updates)

    await harness.send(driver_updates.text("0"))
    assert harness.telegram.last_shown().text == f"{SLIP}\n\n{TEN_PROMPT}"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert user_data(harness)[PICKER]["lines"][0]["value"] is None

    await harness.send(driver_updates.text("5"))
    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), int(picker.params["message_id"])) == (
        TITLE, ["💧 10 Litr suv: 5 / 12", SEND, CANCEL], message_id,
    )
    assert not backend_calls(harness, "POST", TRANSFERS)

    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [
        {"receiver_driver_id": AHMAD, "lines": [{"product_id": 3, "quantity": 5}], "empty_quantity": 0}
    ]


async def test_a_trip_with_no_empties_sends_empty_quantity_zero(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch, recorded("session_open_ten_litre_only"))
    harness.backend.route("POST", TRANSFERS, lambda _call: recorded("transfer_send_answer"))
    message_id = await ask_the_lone_line(harness, driver_updates)

    await harness.send(driver_updates.text("4"))
    assert harness.telegram.last_shown().button_labels() == ["💧 10 Litr suv: 4 / 12", SEND, CANCEL]
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [
        {"receiver_driver_id": AHMAD, "lines": [{"product_id": 3, "quantity": 4}], "empty_quantity": 0}
    ]


async def test_a_slip_is_refused_with_the_same_prompt_and_the_number_kept_off(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch)
    message_id = await open_the_picker(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_send_0", message_id=message_id))

    for slip in ("0", "besh", "-1", "2.5"):
        await harness.send(driver_updates.text(slip))
        assert harness.telegram.last_shown().text == f"{SLIP}\n\n{NINETEEN_PROMPT}", slip
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER, slip

    assert user_data(harness)[PICKER]["lines"][0]["value"] is None
    assert not backend_calls(harness, "POST", TRANSFERS)


async def test_send_all_lists_only_non_zero_lines(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch, recorded("session_open_ten_litre_only"))

    screen = await the_send_screen(harness, driver_updates)

    assert screen.text == f"{SEND_PROMPT}\n💧 10 Litr suv: 12"
    assert screen.button_labels() == ["📦 Hammasini yuborish (10 Litr suv 12)", "Sonini tanlash", "⬅️ Orqaga"]
    assert screen.callback_data() == SEND_SCREEN_TAPS


async def test_the_send_screen_names_every_line_the_trip_can_hand_over(monkeypatch):
    harness, driver_updates = await uz_sender(monkeypatch, mixed_with(ten_litre=0))

    screen = await the_send_screen(harness, driver_updates)

    assert screen.text == f"{SEND_PROMPT}\n💧 19 litrlik suv: 40\n♻️ 19 litrlik suv (bo'sh idish): 6"
    assert screen.button_labels()[0] == (
        "📦 Hammasini yuborish (19 litrlik suv (to'la) 40 · 19 litrlik suv (bo'sh idish) 6)"
    )


async def test_empties_alone_are_named_as_the_returnable_products(monkeypatch):
    """Every full 19 L bottle is delivered but 6 empties ride on the truck: the send screen's only line is the 19 L
    product's empties, named like the picker names them, never a bare "Bo'sh idish" (spec 2026-11-25 §16.2 R2)."""
    harness, driver_updates = await uz_sender(monkeypatch, mixed_with(nineteen=0, ten_litre=0))

    screen = await the_send_screen(harness, driver_updates)

    assert screen.text == f"{SEND_PROMPT}\n♻️ 19 litrlik suv (bo'sh idish): 6"
    assert screen.button_labels()[0] == "📦 Hammasini yuborish (19 litrlik suv (bo'sh idish) 6)"


async def test_an_over_cap_full_send_reads_the_product_sentence(monkeypatch):
    """Eleven 19 L typed against ten that can be handed over: the backend refuses by product, for the returnable
    line too. The sentence comes first, then the same send picker again in a fresh message, read from the trip as it
    is now, with every number the driver typed kept; the old picker message loses its buttons. The colleague stays
    picked; the driver lowers the one line and sends."""
    session = mixed_with(nineteen=10)
    harness, driver_updates = await uz_sender(monkeypatch, session)
    harness.backend.route(
        "POST", TRANSFERS, answer_in_turn(refusal("transfer_refused_full_cap"), recorded("transfer_send_answer")),
    )
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 0, "11")
    await type_line(harness, driver_updates, message_id, 1, "3")
    harness.telegram.reset()
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)] == [{
        "receiver_driver_id": AHMAD,
        "lines": [{"product_id": 2, "quantity": 11}],
        "empty_quantity": 3,
    }]
    refused, fresh = harness.telegram.shown
    assert refused.text == "❌ 19 litrlik suv: reysingizda faqat 10 ta bor."
    assert (fresh.method, fresh.text, fresh.button_labels(), fresh.callback_data()) == (
        "sendMessage", TITLE,
        [
            "💧 19 litrlik suv (to'la): 11 / 10", "♻️ 19 litrlik suv (bo'sh idish): 3 / 6", "💧 10 Litr suv: — / 12",
            SEND, CANCEL,
        ],
        PICKER_TAPS,
    )
    assert [
        (int(call.params["message_id"]), call.params.get("reply_markup"))
        for call in harness.telegram.of("editMessageReplyMarkup")
    ] == [(message_id, None)], "the old picker message kept its buttons"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert user_data(harness)["pending_transfer_receiver_id"] == AHMAD
    fresh_id = int(user_data(harness)[PICKER]["message"][1])
    assert fresh_id != message_id

    await type_line(harness, driver_updates, fresh_id, 0, "10")
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=fresh_id))
    assert [call.data for call in backend_calls(harness, "POST", TRANSFERS)][1:] == [{
        "receiver_driver_id": AHMAD,
        "lines": [{"product_id": 2, "quantity": 10}],
        "empty_quantity": 3,
    }]
    assert harness.conversation_state(CONVERSATION) is None


async def test_an_older_backends_full_refusal_keeps_its_full_bottles_sentence(monkeypatch):
    """During a restart the backend may still be the one before the change: its `kind: full` refusal names no
    product, so the bot keeps the full-bottles sentence."""
    old = trip_fixture("transfer_refused_full_cap")["response"]
    harness, driver_updates = await uz_sender(monkeypatch, mixed_with(nineteen=10))
    harness.backend.route("POST", TRANSFERS, lambda _call: staff_backend_failure(
        old["message"], status_code=old["status_code"], error_code=old["error_code"],
        details={"kind": "full", "requested": 11, "available": 10, "validation_errors": []}, error_type=old["error"],
    ))
    message_id = await open_the_picker(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 0, "11")
    await harness.send(driver_updates.tap("staff_pick_send_ok", message_id=message_id))

    refused, fresh = harness.telegram.shown[-2:]
    assert refused.text == "❌ Sizda faqat 10 ta to'la idish bor."
    assert (fresh.text, fresh.button_labels()[0]) == (TITLE, "💧 19 litrlik suv (to'la): 11 / 10")
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
