"""The trip picker's data (spec 2026-11-25 §7.1): one message, one button per trip line, numbers typed per line.

Every line comes from what the backend published (the load screen's `lines`, the trip's `lines` with the empties
nested in the returnable one, a transfer's `asked` lines), read here from the recorded fixtures. The picker decides
nothing about which lines a trip has; it keeps the numbers the driver typed, by product, across a redraw.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from staff_bot.utils.trip_picker import (
    PICKER_KINDS,
    accepts_edit,
    all_typed,
    body_lines,
    carry_values,
    empties_value,
    first_to_ask,
    has_list_to_return_to,
    lines_for_close,
    lines_for_count,
    lines_for_load,
    lines_for_send,
    min_value,
    new_picker,
    next_to_ask,
    ready,
    set_awaiting,
    set_value,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "trip_lines"


def recorded(name: str) -> dict:
    """The backend's answer in one recorded case."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["response"]


def picker_line(product_id, label, **overrides) -> dict:
    line = {
        "product_id": product_id, "label": label, "returnable": False, "empties": False, "empties_of": None,
        "full_suffix": False, "full_and_empty": False, "value": None, "cap": None, "sent": None,
    }
    line.update(overrides)
    return line


# The 19 L line's empties (spec 2026-11-25 §16.1 R2): no product of their own, named by the line they belong to.
EMPTIES = {
    "product_id": None, "label": "", "returnable": True, "empties": True, "empties_of": "19 litrlik suv",
    "full_suffix": False, "full_and_empty": False,
}


def test_there_are_four_pickers():
    assert PICKER_KINDS == ("load", "close", "send", "count")


def test_a_new_picker_awaits_no_number_and_has_no_message_yet():
    lines = [picker_line(2, "19 litrlik suv", value=0)]

    assert new_picker("load", lines) == {
        "kind": "load", "lines": lines, "awaiting": None, "message": None, "slip_message_id": None,
    }


def test_a_picker_of_another_kind_is_refused():
    with pytest.raises(ValueError):
        new_picker("fine", [])


def test_the_load_picker_lists_every_line_the_load_screen_publishes_untyped():
    """Owner dev review 2: a load line starts at "—", never 0; a line left untyped is left out of the body."""
    assert lines_for_load(recorded("load_screen_free")) == [
        picker_line(2, "19 litrlik suv", returnable=True),
        picker_line(3, "10 Litr suv"),
    ]


def test_the_close_picker_asks_one_number_per_line_from_blank():
    """Spec §16.1 (R1): the returnable line is one number, full and empty bottles together; no empties line."""
    assert lines_for_close(recorded("session_open_mixed")) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_and_empty=True),
        picker_line(3, "10 Litr suv"),
    ]


def test_lines_for_close_keeps_only_asked_lines():
    """B-27: Close asks the lines the backend publishes `asked_at_close` on, and nothing else. A 19 L line carried
    only by deliveries is shown on the trip screen but not asked; empties collected on a 10 L-only trip are asked in
    the 19 L number (Q1)."""
    assert lines_for_close(recorded("session_open_delivered_only")) == [picker_line(3, "10 Litr suv")]
    assert lines_for_close(recorded("session_open_ten_litre_with_empties")) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_and_empty=True),
        picker_line(3, "10 Litr suv"),
    ]
    assert lines_for_close(recorded("session_open_ten_litre_only")) == [picker_line(3, "10 Litr suv")]


def test_the_close_picker_leaves_out_a_line_with_no_product():
    """Pre-flight ruling 11: no product is returnable now, yet the trip still carries 18.9 L tallies on a line with
    no product. The body cannot name it, so the close does not ask it (the backend writes it 0 returned)."""
    session = recorded("session_open_mixed")
    session["lines"][0].update(product_id=None, product_name="Idishli suv")

    assert lines_for_close(session) == [picker_line(3, "10 Litr suv")]


def test_the_send_picker_offers_what_can_be_handed_over_capped_at_it_untyped():
    """The empties are the returnable line's own (spec §16.2): read from it, drawn right under it (V6). Every line
    starts untyped (owner dev review 2)."""
    assert lines_for_send(recorded("session_open_mixed")) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_suffix=True, cap=40),
        {**EMPTIES, "value": None, "cap": 6, "sent": None},
        picker_line(3, "10 Litr suv", cap=12),
    ]


def test_the_send_picker_leaves_out_a_line_with_no_product():
    """The send twin of pre-flight ruling 11: a line with no product cannot be named in the body (`product_id` is
    required), so Send does not offer it; "Send all" still hands it over."""
    session = recorded("session_open_mixed")
    session["lines"][0].update(product_id=None, product_name="Idishli suv")

    assert lines_for_send(session) == [
        {**EMPTIES, "empties_of": "Idishli suv", "value": None, "cap": 6, "sent": None},
        picker_line(3, "10 Litr suv", cap=12),
    ]


def test_the_send_picker_leaves_out_a_line_with_nothing_to_hand_over():
    session = recorded("session_open_mixed")
    session["lines"][1]["transferable"] = 0
    session["lines"][0]["empties"]["transferable"] = 0

    assert lines_for_send(session) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_suffix=True, cap=40),
    ]


def test_the_count_picker_asks_the_asked_lines_prefilled_with_what_was_sent():
    """The full line asks the full bottles alone; its empties (the full line's nested `empties`) right under it."""
    assert lines_for_count(recorded("transfers_pending_mixed")[0]) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_suffix=True, value=5, sent=5),
        {**EMPTIES, "value": 3, "cap": None, "sent": 3},
        picker_line(3, "10 Litr suv", value=2, sent=2),
    ]


def test_the_count_picker_for_an_empties_only_transfer_asks_only_the_empties():
    """Review Focus 3: 0 full and 5 empties sent. The full line is not asked, its empties are: the picker asks the
    empties line alone, and the `kind: "empty"` skew alias is not read (it would ask the empties twice)."""
    assert lines_for_count(recorded("transfer_pending_empties_only")[0]) == [
        {**EMPTIES, "value": 5, "cap": None, "sent": 5},
    ]


def test_the_count_picker_never_reads_the_skew_alias():
    """A transfer whose full line carries no nested empties asks no empties line, whatever the alias says."""
    transfer = recorded("transfers_pending_mixed")[0]
    transfer["lines"][0]["empties"] = None

    assert lines_for_count(transfer) == [
        picker_line(2, "19 litrlik suv", returnable=True, full_suffix=True, value=5, sent=5),
        picker_line(3, "10 Litr suv", value=2, sent=2),
    ]


def test_the_count_picker_leaves_out_the_lines_nobody_asked_about():
    assert lines_for_count(recorded("transfers_pending_ten_litre_only")[0]) == [
        picker_line(3, "10 Litr suv", value=6, sent=6),
    ]


def test_a_line_is_typed_when_it_has_a_number_and_zero_is_a_number():
    picker = new_picker("close", lines_for_close(recorded("session_open_mixed")))
    assert not all_typed(picker)

    set_value(picker, 1, 0)
    assert not all_typed(picker)

    set_value(picker, 0, 27)
    assert all_typed(picker)
    assert [line["value"] for line in picker["lines"]] == [27, 0]


def test_body_lines_send_every_typed_line_and_leave_the_untyped_out():
    """The backend reads a line left out as 0 (the open's "an omitted one at 0", the transfer's "a line left out
    sends none")."""
    picker = new_picker("load", lines_for_load(recorded("load_screen_free")))
    set_value(picker, 1, 12)

    assert body_lines(picker) == [{"product_id": 3, "quantity": 12}]

    set_value(picker, 0, 40)
    assert body_lines(picker) == [{"product_id": 2, "quantity": 40}, {"product_id": 3, "quantity": 12}]


def test_the_close_body_is_one_number_per_line_the_returnable_one_full_and_empty_together():
    picker = new_picker("close", lines_for_close(recorded("session_open_mixed")))
    set_value(picker, 0, 27)
    set_value(picker, 1, 7)

    assert body_lines(picker) == [{"product_id": 2, "quantity": 27}, {"product_id": 3, "quantity": 7}]


def test_body_lines_leave_out_the_empties_and_the_lines_not_typed():
    picker = new_picker("send", lines_for_send(recorded("session_open_mixed")))
    set_value(picker, 1, 3)
    set_value(picker, 2, 7)

    assert body_lines(picker) == [{"product_id": 3, "quantity": 7}]


def test_the_empties_number_is_the_empties_line_or_nothing():
    with_empties = new_picker("send", lines_for_send(recorded("session_open_mixed")))
    assert empties_value(with_empties) is None, "an untyped empties line is no number yet"
    set_value(with_empties, 1, 5)
    assert empties_value(with_empties) == 5

    assert empties_value(new_picker("send", lines_for_send(recorded("session_open_ten_litre_only")))) is None


def test_a_picker_keeps_values_by_product_across_a_redraw():
    old = new_picker("load", lines_for_load(recorded("load_screen_free")))
    set_value(old, 0, 40)
    set_value(old, 1, 12)
    screen = recorded("load_screen_free")
    screen["lines"] = screen["lines"][:1]

    new = carry_values(old, new_picker("load", lines_for_load(screen)))

    assert [(line["product_id"], line["value"]) for line in new["lines"]] == [(2, 40)]


def test_a_close_redraw_keeps_the_typed_numbers_and_gives_a_new_line_its_own_start():
    session = recorded("session_open_mixed")
    old = new_picker("close", lines_for_close({**session, "lines": session["lines"][:1]}))
    set_value(old, 0, 27)

    new = carry_values(old, new_picker("close", lines_for_close(session)))

    assert [(line["product_id"], line["value"]) for line in new["lines"]] == [(2, 27), (3, None)]


def test_a_send_redraw_keeps_the_empties():
    session = recorded("session_open_mixed")
    old = new_picker("send", lines_for_send({**session, "lines": session["lines"][:1]}))
    set_value(old, 0, 10)
    set_value(old, 1, 4)

    new = carry_values(old, new_picker("send", lines_for_send(session)))

    assert [(line["product_id"], line["empties"], line["value"]) for line in new["lines"]] == [
        (2, False, 10), (None, True, 4), (3, False, None),
    ]


# ---------------------------------------------------------------------------
# When the picker can be submitted, and which line it asks by itself (owner dev review 2)
# ---------------------------------------------------------------------------


def _picker(kind, n_lines, values=None):
    values = values or [None] * n_lines
    return new_picker(kind, [picker_line(i + 2, f"P{i}", value=value) for i, value in enumerate(values)])


@pytest.mark.parametrize("kind, smallest", [("load", 1), ("send", 1), ("close", 0), ("count", 0)])
def test_the_smallest_number_a_line_takes(kind, smallest):
    """A load or a send of 0 is no load or send of that line; returning or receiving none is a real answer."""
    assert min_value(kind) == smallest


def test_min_value_refuses_an_unknown_kind():
    with pytest.raises(ValueError):
        min_value("fine")


@pytest.mark.parametrize("kind", ["close", "count"])
def test_close_and_count_are_ready_once_every_line_is_typed(kind):
    picker = _picker(kind, 2)
    assert not ready(picker)
    set_value(picker, 0, 0)
    assert not ready(picker)
    set_value(picker, 1, 0)
    assert ready(picker)


@pytest.mark.parametrize("kind", ["load", "send"])
def test_load_and_send_are_ready_once_one_line_is_typed(kind):
    picker = _picker(kind, 2)
    assert not ready(picker)
    set_value(picker, 1, 3)
    assert ready(picker)


def test_a_count_picker_prefilled_with_what_was_sent_is_ready_at_once():
    assert ready(new_picker("count", lines_for_count(recorded("transfers_pending_mixed")[0])))


@pytest.mark.parametrize("kind", ["load", "close", "send", "count"])
def test_a_picker_of_one_untyped_line_asks_it_at_once(kind):
    assert first_to_ask(_picker(kind, 1)) == 0


@pytest.mark.parametrize("kind", ["load", "close", "send"])
def test_a_picker_of_one_typed_line_shows_its_buttons(kind):
    """Fix round 2: a lone line that already has its number (a redraw after a refusal) is not asked again; the
    buttons show with ✅, so one tap confirms."""
    assert first_to_ask(_picker(kind, 1, [5])) is None


def test_the_count_asks_its_lone_line_although_it_starts_filled_with_what_was_sent():
    """The receiver chose "Enter other numbers": the sent number is a start, not their answer."""
    assert first_to_ask(_picker("count", 1, [5])) == 0
    assert first_to_ask(new_picker("count", lines_for_count(recorded("transfers_pending_ten_litre_only")[0]))) == 0


@pytest.mark.parametrize("kind", ["load", "send", "count"])
def test_a_picker_of_several_lines_shows_its_buttons(kind):
    assert first_to_ask(_picker(kind, 2)) is None


def test_close_asks_its_first_untyped_line_at_once():
    assert first_to_ask(_picker("close", 3)) == 0
    assert first_to_ask(_picker("close", 3, [7, None, None])) == 1


def test_close_walks_through_its_untyped_lines_and_stops_when_none_is_left():
    picker = _picker("close", 3)
    set_value(picker, 0, 4)
    assert next_to_ask(picker) == 1
    set_value(picker, 2, 0)
    assert next_to_ask(picker) == 1
    set_value(picker, 1, 0)
    assert next_to_ask(picker) is None


@pytest.mark.parametrize("kind", ["load", "send", "count"])
def test_only_close_asks_the_next_line_by_itself(kind):
    picker = _picker(kind, 3)
    set_value(picker, 0, 4)
    assert next_to_ask(picker) is None


def test_a_prompt_has_a_list_to_return_to_with_several_lines_or_a_typed_one():
    assert has_list_to_return_to(_picker("load", 2))
    assert not has_list_to_return_to(_picker("load", 1))
    assert has_list_to_return_to(_picker("close", 1, [0]))
    assert has_list_to_return_to(new_picker("count", lines_for_count(recorded("transfers_pending_ten_litre_only")[0])))


def test_an_edit_is_read_only_as_the_fix_of_the_slip_just_refused_for_the_line_being_asked():
    """Fix round 1: an Edit of an earlier number must never land on the line asked now (Close walks on after each
    number). Only the message just refused as a slip, for the line still asked, may be fixed by editing it."""
    picker = _picker("close", 2)
    set_awaiting(picker, 0)
    assert not accepts_edit(picker, 501), "an edit with no slip refused is read"

    picker["slip_message_id"] = 501
    assert accepts_edit(picker, 501)
    assert not accepts_edit(picker, 502), "an edit of another message is read"

    set_awaiting(picker, 1)
    assert picker["slip_message_id"] is None, "the slip outlived the line it was refused for"
    assert not accepts_edit(picker, 501)


def test_no_edit_is_read_while_no_line_is_asked():
    picker = _picker("load", 2)
    picker["slip_message_id"] = 501
    set_awaiting(picker, None)
    assert not accepts_edit(picker, 501)


def test_setting_the_same_line_again_also_forgets_the_slip():
    picker = _picker("close", 2)
    set_awaiting(picker, 0)
    picker["slip_message_id"] = 501
    set_awaiting(picker, 0)
    assert picker["slip_message_id"] is None


# ---------------------------------------------------------------------------
# The buttons, with the seed's uz copy
# ---------------------------------------------------------------------------

_SEED_SCRIPT = ROOT / "scripts" / "seed_staff_translations.py"


@pytest.fixture
def uz_copy(monkeypatch):
    """`i18n.get` answers from the seed's curated uz values, rendered by production's own renderer."""
    from shared.i18n_rendering import render_translation
    from staff_bot.i18n import i18n

    spec = importlib.util.spec_from_file_location("seed_staff_translations", _SEED_SCRIPT)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)

    def _get(key, language=None, *args, **kwargs):
        value = seed._curated_value(key, "uz")
        assert value, f"{key} is not seeded"
        return render_translation(key, value, args, kwargs)

    monkeypatch.setattr(i18n, "get", _get)


def _buttons(markup):
    return [(button.text, button.callback_data) for row in markup.inline_keyboard for button in row]


def test_the_load_buttons_read_each_line_and_its_number(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("load", lines_for_load(recorded("load_screen_free")))
    set_value(picker, 0, 40)

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("💧 19 litrlik suv: 40", "staff_pick_load_0"),
        ("💧 10 Litr suv: —", "staff_pick_load_1"),
        ("✅ Tasdiqlash", "staff_pick_load_ok"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_an_untyped_load_picker_has_no_confirm(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("load", lines_for_load(recorded("load_screen_free")))

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("💧 19 litrlik suv: —", "staff_pick_load_0"),
        ("💧 10 Litr suv: —", "staff_pick_load_1"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_close_buttons_show_a_dash_until_typed_and_the_returnable_line_reads_full_and_empty(uz_copy):
    """✅ only once every line has a number (owner dev review 2)."""
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("close", lines_for_close(recorded("session_open_mixed")))
    set_value(picker, 0, 55)

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("💧 19 litrlik suv (to'la + bo'sh): 55", "staff_pick_close_0"),
        ("💧 10 Litr suv: —", "staff_pick_close_1"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]

    set_value(picker, 1, 0)
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker))[1:] == [
        ("💧 10 Litr suv: 0", "staff_pick_close_1"),
        ("✅ Tasdiqlash", "staff_pick_close_ok"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_send_buttons_show_each_cap_and_the_send_label(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("send", lines_for_send(recorded("session_open_mixed")))
    set_value(picker, 1, 2)

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("💧 19 litrlik suv (to'la): — / 40", "staff_pick_send_0"),
        ("♻️ 19 litrlik suv (bo'sh idish): 2 / 6", "staff_pick_send_1"),
        ("💧 10 Litr suv: — / 12", "staff_pick_send_2"),
        ("✅ Yuborish", "staff_pick_send_ok"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_count_buttons_show_what_was_sent(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("count", lines_for_count(recorded("transfers_pending_mixed")[0]))
    set_value(picker, 0, 4)

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker))[:3] == [
        ("💧 19 litrlik suv (to'la): 4 (yuborilgan 5)", "staff_pick_count_0"),
        ("♻️ 19 litrlik suv (bo'sh idish): 3 (yuborilgan 3)", "staff_pick_count_1"),
        ("💧 10 Litr suv: 2 (yuborilgan 2)", "staff_pick_count_2"),
    ]


def test_a_prompt_with_a_list_to_return_to_offers_back(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("load", lines_for_load(recorded("load_screen_free")))

    assert _buttons(DeliveryKeyboards.trip_picker_prompt("uz", picker)) == [
        ("⬅️ Ro'yxatga qaytish", "staff_pick_load_back"),
    ]


def test_a_prompt_with_no_list_to_return_to_offers_cancel(uz_copy):
    """One line, nothing typed: "Back to the list" would draw a list of one untyped line with no ✅."""
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    screen = recorded("load_screen_free")
    screen["lines"] = screen["lines"][:1]
    picker = new_picker("load", lines_for_load(screen))

    assert _buttons(DeliveryKeyboards.trip_picker_prompt("uz", picker)) == [
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]
