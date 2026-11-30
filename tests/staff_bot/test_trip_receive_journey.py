"""Receive a handover through the inbox and the trip picker (spec 2026-11-25 §7.1 "Receive"), driven through the real
dispatcher.

The inbox row names who sent what, one fragment per line the sender put on the transfer (a line nobody asked about is
left out; the 19 L full bottles and its empties each by the product, spec 2026-11-25 §16.2), under the transfer's first
eight characters, and every button names the transfer it answers (B-26). "Enter other numbers" is the trip picker over
the transfer's `asked` lines only (owner Q2 default; the empties when the full line's nested `empties` is asked), each
pre-filled with the sent number and showing it (B23), a lone line asked at once (owner dev review 2); ✅ posts one
count with every line on the picker (`{"lines", "confirmed_empty"}`), and the answer names every line as counted and
as sent. The backend answers are the recorded Task 13 fixtures, the copy is the seed's uz table, and every assertion is
on the exact body that reached the backend or the exact text the driver saw.
"""

from __future__ import annotations

import pytest

from staff_bot.handlers.delivery.bottle_collection import TRIP_PICKER_NUMBER, TRIP_PICKER_TAP
from tests.staff_bot.conftest import trip_fixture
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_staff_bottle_flows_dispatcher import (
    TRANSFERS_PENDING,
    backend_calls,
    build_driver,
    menu_label,
    sign_in,
    user_data,
)
from tests.staff_bot.test_trip_load_picker_journey import recorded

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CONVERSATION = "staff_bottle_transfer_confirm"
PICKER = "pending_confirm_transfer_picker"
# The recorded transfer: id 1, Aziz to Ahmad.
TRANSFER_ID = 1
CONFIRM = f"/api/v1/staff/bottles/transfers/{TRANSFER_ID}/confirm"
COUNT_TAP = f"staff_transfer_custom_{TRANSFER_ID}"

INBOX_TITLE = "📥 <b>Kutilayotgan kiruvchi o'tkazmalar:</b>"
TITLE = "✏️ Nechta oldingiz?"
NINETEEN_PROMPT = "19 litrlik suv (to'la): nechta oldingiz? Son yozing (yuborilgan 5, 0 ham bo'ladi)."
TEN_PROMPT = "10 Litr suv: nechta oldingiz? Son yozing (yuborilgan 6, 0 ham bo'ladi)."
EMPTIES_PROMPT = "19 litrlik suv (bo'sh idish): nechta oldingiz? Son yozing (yuborilgan 5, 0 ham bo'ladi)."
NINETEEN_FULL, NINETEEN_EMPTIES = "19 litrlik suv (to'la)", "19 litrlik suv (bo'sh idish)"
SLIP = "Butun son yuboring: 0 yoki undan ko'p."
CONFIRM_LABEL, CANCEL, BACK = "✅ Tasdiqlash", "❌ Bekor qilish", "⬅️ Ro'yxatga qaytish"
COUNT_FLOW_KEYS = ("pending_confirm_transfer_id", PICKER)


def five_full_and_three_empties() -> dict:
    """transfers_pending_mixed as the backend publishes a transfer of 5 x 19 L and 3 empties: the 10 L line declared
    0 and not asked (the transfer `confirm_answer_disputed` counts)."""
    row = recorded("transfers_pending_mixed")[0]
    row["lines"][2].update(declared=0, asked=False)
    row["units"][0]["declared"] = 0
    return row


async def uz_receiver(monkeypatch, *rows):
    harness = await build_driver(monkeypatch, language="uz")
    harness.backend.route(
        "GET", TRANSFERS_PENDING, lambda _call: [dict(row) for row in (rows or (five_full_and_three_empties(),))],
    )
    driver_updates, labels = await sign_in(harness)
    return harness, driver_updates, labels


async def the_inbox(harness, driver_updates):
    """📥 Incoming transfers (a global handler)."""
    await harness.send(driver_updates.tap("staff_bottle_transfers_pending"))
    return harness.telegram.last_shown()


async def open_the_count(harness, driver_updates) -> int:
    """The inbox's "Enter other numbers"; return the id of the message the count picker lives in."""
    inbox = await the_inbox(harness, driver_updates)
    await harness.send(driver_updates.tap(COUNT_TAP, message_id=int(inbox.params["message_id"])))
    picker = harness.telegram.last_shown()
    assert picker.text == TITLE
    assert int(picker.params["message_id"]) == int(inbox.params["message_id"]), "the picker is a new message"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    return int(picker.params["message_id"])


async def type_line(harness, driver_updates, message_id: int, index: int, number: str):
    await harness.send(driver_updates.tap(f"staff_pick_count_{index}", message_id=message_id))
    await harness.send(driver_updates.text(number))


async def ask_the_lone_line(harness, driver_updates, prompt_text: str) -> int:
    """The inbox's "Enter other numbers" on a transfer with one asked line: its number is asked at once in the inbox's
    message, the sent number pre-filled, with the way back to the picker (it shows that number, with ✅); return that
    message's id."""
    inbox = await the_inbox(harness, driver_updates)
    await harness.send(driver_updates.tap(COUNT_TAP, message_id=int(inbox.params["message_id"])))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.button_labels(), prompt.callback_data()) == (
        prompt_text, [BACK], ["staff_pick_count_back"],
    )
    assert int(prompt.params["message_id"]) == int(inbox.params["message_id"]), "the prompt is a new message"
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    return int(prompt.params["message_id"])


async def test_the_inbox_names_every_sent_line_and_nothing_else(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch)

    inbox = await the_inbox(harness, driver_updates)

    assert inbox.text == (
        f"{INBOX_TITLE}\n\n📥 Aziz sizga yubordi: {NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3 [#TRF-0001]"
    )
    assert list(zip(inbox.button_labels(), inbox.callback_data()))[:3] == [
        (f"✅ Tasdiqlash: {NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3", f"staff_transfer_confirm_{TRANSFER_ID}"),
        ("✏️ Boshqa son · Aziz #TRF-0001", COUNT_TAP),
        ("❌ Rad etish · Aziz", f"staff_transfer_reject_{TRANSFER_ID}"),
    ]


async def test_the_inbox_names_a_ten_litre_line_the_sender_put_on_the_transfer(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, recorded("transfers_pending_mixed")[0])

    inbox = await the_inbox(harness, driver_updates)

    assert inbox.text == (
        f"{INBOX_TITLE}\n\n📥 Aziz sizga yubordi: {NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3 · 10 Litr suv 2 [#TRF-0001]"
    )


async def test_other_numbers_is_the_picker_over_the_asked_lines(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch)

    message_id = await open_the_count(harness, driver_updates)

    picker = harness.telegram.last_shown()
    assert picker.button_labels() == [
        f"💧 {NINETEEN_FULL}: 5 (yuborilgan 5)", f"♻️ {NINETEEN_EMPTIES}: 3 (yuborilgan 3)", CONFIRM_LABEL, CANCEL,
    ]
    assert picker.callback_data() == [
        "staff_pick_count_0", "staff_pick_count_1", "staff_pick_count_ok", "staff_cash_hub",
    ]
    assert user_data(harness)["pending_confirm_transfer_id"] == TRANSFER_ID

    await harness.send(driver_updates.tap("staff_pick_count_0", message_id=message_id))
    prompt = harness.telegram.last_shown()
    assert (prompt.text, prompt.callback_data()) == (NINETEEN_PROMPT, ["staff_pick_count_back"])
    assert int(prompt.params["message_id"]) == message_id
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER
    assert not backend_calls(harness, "POST", CONFIRM), "a count was posted before ✅"


async def test_a_changed_number_confirms_with_lines(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch)
    answer = trip_fixture("confirm_answer_disputed")
    harness.backend.route("POST", CONFIRM, lambda _call: answer["response"])
    message_id = await open_the_count(harness, driver_updates)

    await type_line(harness, driver_updates, message_id, 0, "4")
    assert harness.telegram.last_shown().button_labels() == [
        f"💧 {NINETEEN_FULL}: 4 (yuborilgan 5)", f"♻️ {NINETEEN_EMPTIES}: 3 (yuborilgan 3)", CONFIRM_LABEL, CANCEL,
    ]
    assert not backend_calls(harness, "POST", CONFIRM)

    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    sent = [call.data for call in backend_calls(harness, "POST", CONFIRM)]
    assert sent == [{"lines": [{"product_id": 2, "quantity": 4}], "confirmed_empty": 3}]
    assert sent == [answer["request"]["body"]]
    reply = harness.telegram.last_shown()
    assert reply.text == (
        "⚠️ <b>Sizning soningiz jo'natuvchinikidan farq qiladi.</b>\n\n"
        f"Jo'natuvchi ko'rsatdi: <b>{NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3</b>; "
        f"siz oldingiz: <b>{NINETEEN_FULL} 4 · {NINETEEN_EMPTIES} 3</b>.\n"
        "Admin xabardor qilindi. Reysingizga hal bo'lgunga qadar siz sanagan son yozildi."
    )
    assert int(reply.params["message_id"]) == message_id, "the answer is not the picker's message"
    assert "staff_bottle_transfers_pending" in reply.callback_data()
    assert harness.conversation_state(CONVERSATION) is None
    for key in COUNT_FLOW_KEYS:
        assert key not in user_data(harness), f"{key} outlived the count it belonged to"

    # The picker is still in the chat: its ✅ cannot post a second count.
    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))
    assert len(backend_calls(harness, "POST", CONFIRM)) == 1


async def test_every_asked_line_goes_with_its_number_the_ten_litre_too(monkeypatch):
    """Nothing typed: ✅ posts the sent numbers on every asked line, the 10 L line by its product."""
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, recorded("transfers_pending_mixed")[0])
    harness.backend.route("POST", CONFIRM, lambda _call: recorded("confirm_answer_disputed"))
    message_id = await open_the_count(harness, driver_updates)
    assert harness.telegram.last_shown().button_labels()[:3] == [
        f"💧 {NINETEEN_FULL}: 5 (yuborilgan 5)", f"♻️ {NINETEEN_EMPTIES}: 3 (yuborilgan 3)",
        "💧 10 Litr suv: 2 (yuborilgan 2)",
    ]

    await type_line(harness, driver_updates, message_id, 2, "1")
    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", CONFIRM)] == [{
        "lines": [{"product_id": 2, "quantity": 5}, {"product_id": 3, "quantity": 1}],
        "confirmed_empty": 3,
    }]


async def test_the_count_picker_for_an_empties_only_transfer(monkeypatch):
    """Review Focus 3: Aziz declared 0 full and 5 empties. The inbox names the empties alone, the picker asks only
    the empties line (not the full line, not the `kind: "empty"` alias a second time), and ✅ posts no product line:
    `{"lines": [], "confirmed_empty": 5}`, the body the backend accepts (Task 2)."""
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, recorded("transfer_pending_empties_only")[0])
    harness.backend.route("POST", CONFIRM, lambda _call: recorded("confirm_answer_disputed"))

    inbox = await the_inbox(harness, driver_updates)
    assert inbox.text == f"{INBOX_TITLE}\n\n📥 Aziz sizga yubordi: {NINETEEN_EMPTIES} 5 [#TRF-0001]"
    message_id = await ask_the_lone_line(harness, driver_updates, EMPTIES_PROMPT)
    await harness.send(driver_updates.tap("staff_pick_count_back", message_id=message_id))
    assert harness.telegram.last_shown().button_labels() == [
        f"♻️ {NINETEEN_EMPTIES}: 5 (yuborilgan 5)", CONFIRM_LABEL, CANCEL,
    ]

    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", CONFIRM)] == [{"lines": [], "confirmed_empty": 5}]


def pending_from(*senders) -> list:
    """transfers_pending_mixed once per sender, each its own transfer: id 1, 2, ... with its own ref."""
    rows = []
    for number, sender in enumerate(senders, start=1):
        row = recorded("transfers_pending_mixed")[0]
        row.update(id=number, sender_name=sender, transfer_ref=f"TRF-{number:04d}-0000")
        rows.append(row)
    return rows


async def test_every_inbox_row_names_its_sender(monkeypatch):
    """B-26: with several transfers waiting, every button says whose transfer it answers, so the receiver can count or
    reject the right one: ✏️ by sender and ref, Reject by sender."""
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, *pending_from("Aziz", "Bobur", "Dilshod"))

    inbox = await the_inbox(harness, driver_updates)

    lines = f"{NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3 · 10 Litr suv 2"
    assert list(zip(inbox.button_labels(), inbox.callback_data())) == [
        (f"✅ Tasdiqlash: {lines}", "staff_transfer_confirm_1"),
        ("✏️ Boshqa son · Aziz #TRF-0001", "staff_transfer_custom_1"),
        ("❌ Rad etish · Aziz", "staff_transfer_reject_1"),
        (f"✅ Tasdiqlash: {lines}", "staff_transfer_confirm_2"),
        ("✏️ Boshqa son · Bobur #TRF-0002", "staff_transfer_custom_2"),
        ("❌ Rad etish · Bobur", "staff_transfer_reject_2"),
        (f"✅ Tasdiqlash: {lines}", "staff_transfer_confirm_3"),
        ("✏️ Boshqa son · Dilshod #TRF-0003", "staff_transfer_custom_3"),
        ("❌ Rad etish · Dilshod", "staff_transfer_reject_3"),
        ("⬅️ Orqaga", "staff_cash_hub"),
    ]


async def test_past_five_transfers_the_inbox_says_how_many_more(monkeypatch):
    """B-26: seven waiting. Every row is listed in the text, the first five get their buttons, then one "+2" row that
    does nothing when tapped (before, the last two were left out silently)."""
    senders = ("Aziz", "Bobur", "Dilshod", "Eldor", "Farrux", "G'ayrat", "Hamid")
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, *pending_from(*senders))

    inbox = await the_inbox(harness, driver_updates)

    assert [line for line in inbox.text.split("\n") if "sizga yubordi" in line] == [
        f"📥 {sender} sizga yubordi: {NINETEEN_FULL} 5 · {NINETEEN_EMPTIES} 3 · 10 Litr suv 2 [#TRF-{n:04d}]"
        for n, sender in enumerate(senders, start=1)
    ]
    buttons = list(zip(inbox.button_labels(), inbox.callback_data()))
    assert [label for label, _data in buttons if label.startswith("✏️ ")] == [
        f"✏️ Boshqa son · {sender} #TRF-{n:04d}" for n, sender in enumerate(senders[:5], start=1)
    ]
    assert buttons[-2:] == [("+2", "noop"), ("⬅️ Orqaga", "staff_cash_hub")]
    await harness.send(driver_updates.tap("noop", message_id=int(inbox.params["message_id"])))
    assert not backend_calls(harness, "POST", CONFIRM)


async def test_a_transfer_with_no_empties_asked_counts_empties_as_zero(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, recorded("transfers_pending_ten_litre_only")[0])
    harness.backend.route("POST", CONFIRM, lambda _call: recorded("confirm_answer_disputed"))
    message_id = await ask_the_lone_line(harness, driver_updates, TEN_PROMPT)

    await harness.send(driver_updates.text("5"))
    assert harness.telegram.last_shown().button_labels() == ["💧 10 Litr suv: 5 (yuborilgan 6)", CONFIRM_LABEL, CANCEL]
    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", CONFIRM)] == [
        {"lines": [{"product_id": 3, "quantity": 5}], "confirmed_empty": 0}
    ]


async def test_a_lone_line_is_asked_at_once_and_zero_is_a_count(monkeypatch):
    """Owner dev review 2: one asked line leaves nothing to choose; receiving none of it is a real answer."""
    harness, driver_updates, _labels = await uz_receiver(monkeypatch, recorded("transfers_pending_ten_litre_only")[0])
    harness.backend.route("POST", CONFIRM, lambda _call: recorded("confirm_answer_disputed"))
    message_id = await ask_the_lone_line(harness, driver_updates, TEN_PROMPT)

    await harness.send(driver_updates.text("0"))

    picker = harness.telegram.last_shown()
    assert (picker.text, picker.button_labels(), int(picker.params["message_id"])) == (
        TITLE, ["💧 10 Litr suv: 0 (yuborilgan 6)", CONFIRM_LABEL, CANCEL], message_id,
    )
    assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_TAP
    assert not backend_calls(harness, "POST", CONFIRM)

    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    assert [call.data for call in backend_calls(harness, "POST", CONFIRM)] == [
        {"lines": [{"product_id": 3, "quantity": 0}], "confirmed_empty": 0}
    ]


async def test_a_slip_is_refused_with_the_same_prompt_and_the_number_kept(monkeypatch):
    harness, driver_updates, _labels = await uz_receiver(monkeypatch)
    message_id = await open_the_count(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_count_0", message_id=message_id))

    for slip in ("besh", "-1", "2.5"):
        await harness.send(driver_updates.text(slip))
        assert harness.telegram.last_shown().text == f"{SLIP}\n\n{NINETEEN_PROMPT}", slip
        assert harness.conversation_state(CONVERSATION) == TRIP_PICKER_NUMBER, slip

    assert user_data(harness)[PICKER]["lines"][0]["value"] == 5
    assert not backend_calls(harness, "POST", CONFIRM)


async def test_a_refused_count_says_why_and_drops_the_count(monkeypatch):
    """Confirmed from another phone a moment ago: the backend's reason replaces the picker, with the session menu;
    the count is spent."""
    harness, driver_updates, _labels = await uz_receiver(monkeypatch)
    harness.backend.route("POST", CONFIRM, lambda _call: staff_backend_failure(
        "Transfer is not pending", 409, error_code="BOTTLE_TRANSFER_NOT_PENDING",
    ))
    message_id = await open_the_count(harness, driver_updates)

    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))

    screen = harness.telegram.last_shown()
    assert screen.text == "❌ Bu o'tkazma allaqachon ko'rib chiqilgan."
    assert int(screen.params["message_id"]) == message_id
    assert "staff_bottle_transfers_pending" in screen.callback_data()
    assert harness.conversation_state(CONVERSATION) is None
    for key in COUNT_FLOW_KEYS:
        assert key not in user_data(harness)


async def test_a_menu_tap_on_the_count_drops_it_and_its_buttons_post_nothing(monkeypatch):
    harness, driver_updates, labels = await uz_receiver(monkeypatch)
    message_id = await open_the_count(harness, driver_updates)
    await harness.send(driver_updates.tap("staff_pick_count_0", message_id=message_id))

    await harness.send(driver_updates.text(menu_label(labels, "staff.menu.cash", "uz")))

    assert harness.conversation_state(CONVERSATION) is None
    for key in COUNT_FLOW_KEYS:
        assert key not in user_data(harness), f"{key} outlived the count the receiver walked away from"
    await harness.send(driver_updates.text("4"))
    await harness.send(driver_updates.tap("staff_pick_count_ok", message_id=message_id))
    assert not backend_calls(harness, "POST", CONFIRM), "a count the receiver walked away from was posted"
