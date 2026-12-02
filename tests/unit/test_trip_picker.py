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
    STOCK_KINDS,
    accepts_edit,
    all_typed,
    body_lines,
    busy_vehicle,
    carry_values,
    carry_van,
    change_vehicle,
    choosable,
    choose_vehicle,
    chosen_vehicle,
    count_body,
    empties_value,
    first_to_ask,
    handover_products,
    has_list_to_return_to,
    lines_for_close,
    lines_for_count,
    lines_for_load,
    lines_for_send,
    lines_for_stock_count,
    lines_for_stock_send,
    load_picker,
    max_value,
    min_value,
    new_picker,
    next_to_ask,
    open_body,
    ready,
    set_awaiting,
    set_value,
    van_offered,
    van_pending,
    vehicle_row,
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


def test_there_are_seven_pickers_three_of_them_van_stock():
    assert PICKER_KINDS == ("load", "close", "send", "count", "stock_count", "stock_send", "stock_receive")
    assert STOCK_KINDS == ("stock_count", "stock_send", "stock_receive")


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


@pytest.mark.parametrize(
    "kind, smallest",
    [
        ("load", 1),
        ("send", 1),
        ("close", 0),
        ("count", 0),
        ("stock_count", 0),
        ("stock_send", 1),
        ("stock_receive", 0),
    ],
)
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


@pytest.mark.parametrize("kind", ["load", "close", "send", "count", "stock_count", "stock_send", "stock_receive"])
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
def test_only_close_and_the_stock_count_ask_the_next_line_by_itself(kind):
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


# --------------------------------------------------------------------------- #
# The van at Load (spec 2026-11-18 §6.18, pre-flight F3/F6): drawn from the load screen's `van_line` and `vehicles`
# --------------------------------------------------------------------------- #


def _one_line(screen: dict) -> dict:
    screen["lines"] = screen["lines"][:1]
    return screen


def test_a_load_screen_with_no_van_offers_none_and_opens_with_the_old_body():
    picker = load_picker(recorded("load_screen_free"))

    assert (picker["van"]["kind"], van_offered(picker), van_pending(picker), picker["empty_ok"]) == (
        "none",
        False,
        False,
        False,
    )
    assert chosen_vehicle(picker) is None
    set_value(picker, 0, 40)
    assert open_body(picker) == {"lines": [{"product_id": 2, "quantity": 40}]}


def test_the_preselected_van_is_chosen_and_its_published_flag_makes_an_empty_load_ready():
    """F3: with the van's `empty_load_ok` the picker is ready with nothing typed; the body names the van."""
    picker = load_picker(recorded("load_screen_free_with_van"))

    assert (picker["van"]["kind"], chosen_vehicle(picker)["id"], picker["empty_ok"]) == ("preselected", 1, True)
    assert ready(picker)
    assert open_body(picker) == {"lines": [], "vehicle_id": 1}


def test_an_empty_load_ok_one_line_picker_shows_its_buttons_instead_of_asking():
    assert first_to_ask(load_picker(_one_line(recorded("load_screen_free_with_van")))) is None
    assert first_to_ask(load_picker(_one_line(recorded("load_screen_free")))) == 0


def test_typing_zero_on_a_load_line_stays_refused_on_a_van():
    assert min_value(load_picker(recorded("load_screen_free_with_van"))["kind"]) == 1


def test_going_without_the_van_takes_its_flag_away_and_sends_a_null_van():
    picker = load_picker(recorded("load_screen_free_with_van"))

    choose_vehicle(picker, None)

    assert (picker["van"]["kind"], chosen_vehicle(picker), picker["empty_ok"], ready(picker)) == (
        "without",
        None,
        False,
        False,
    )
    set_value(picker, 1, 12)
    assert open_body(picker) == {"lines": [{"product_id": 3, "quantity": 12}], "vehicle_id": None}


def test_a_busy_van_waits_for_the_drivers_answer_before_any_number():
    """F6: Join or "not in this van" first; a lone line is not asked and nothing can be confirmed."""
    picker = load_picker(_one_line(recorded("load_screen_busy_van")))

    assert picker["van"] == {
        "kind": "busy",
        "vehicles": recorded("load_screen_busy_van")["vehicles"],
        "vehicle_id": None,
        "owner_name": "Ahmad",
        "session_id": 1,
    }
    assert van_pending(picker) and first_to_ask(picker) is None
    set_value(picker, 0, 40)
    assert not ready(picker)

    choose_vehicle(picker, None)
    assert not van_pending(picker) and ready(picker)


def test_choosing_from_the_list_takes_that_vans_row_and_flag():
    picker = load_picker(recorded("load_screen_two_vans"))
    assert van_pending(picker) and not ready(picker)

    choose_vehicle(picker, 2)

    assert (picker["van"]["kind"], chosen_vehicle(picker)["name"], picker["empty_ok"]) == ("chosen", "Labo", True)
    assert open_body(picker) == {"lines": [], "vehicle_id": 2}


def test_a_van_not_on_the_list_is_refused():
    with pytest.raises(ValueError):
        choose_vehicle(load_picker(recorded("load_screen_two_vans")), 99)


def test_a_van_is_choosable_only_while_listed_with_no_block():
    """Fix round 1, Minor 1: one rule for the van list's tap and the redraw's carry (`carry_van`)."""
    screen = recorded("load_screen_two_vans")
    screen["vehicles"][1]["block_code"] = "vehicle_inactive"
    picker = load_picker(screen)

    assert (choosable(picker, 1), choosable(picker, 2), choosable(picker, 99)) == (True, False, False)
    assert vehicle_row(picker, 2)["name"] == "Labo" and vehicle_row(picker, 99) is None
    with pytest.raises(ValueError):
        choose_vehicle(picker, 2)
    with pytest.raises(ValueError):
        choose_vehicle(load_picker(recorded("load_screen_busy_van")), 1)


@pytest.mark.parametrize("screen", ["load_screen_two_vans", "load_screen_busy_van"])
def test_there_is_no_open_body_while_the_van_line_waits_for_the_driver(screen):
    """Fix round 1, Important 1: the open never names a van (or none) the driver did not answer."""
    picker = load_picker(recorded(screen))
    set_value(picker, 0, 40)

    assert not ready(picker)
    with pytest.raises(ValueError):
        open_body(picker)


def test_changing_the_van_after_a_number_leaves_nothing_to_open():
    """🔄 raced with ✅ on a preselected van that allows an empty load: no body until a van (or none) is picked."""
    picker = load_picker(recorded("load_screen_free_with_van"))
    set_value(picker, 0, 40)
    assert ready(picker)

    change_vehicle(picker)

    assert not ready(picker)
    with pytest.raises(ValueError):
        open_body(picker)


def test_changing_the_van_shows_the_list_again():
    picker = load_picker(recorded("load_screen_free_with_van"))

    change_vehicle(picker)

    assert (picker["van"]["kind"], chosen_vehicle(picker), picker["empty_ok"], van_pending(picker)) == (
        "choose",
        None,
        False,
        True,
    )


def test_the_handover_count_is_the_chosen_vans_published_products():
    assert handover_products(load_picker(recorded("load_screen_handover"))) == [
        {"name": "Qo'l nasosi", "product_id": 4},
    ]
    assert handover_products(load_picker(recorded("load_screen_free_with_van"))) == []
    without = load_picker(recorded("load_screen_handover"))
    choose_vehicle(without, None)
    assert handover_products(without) == []


def test_a_redraw_keeps_the_van_the_driver_chose_while_the_screen_still_lists_it_unblocked():
    old = load_picker(recorded("load_screen_two_vans"))
    choose_vehicle(old, 2)
    assert chosen_vehicle(carry_van(old, load_picker(recorded("load_screen_two_vans"))))["id"] == 2

    blocked_screen = recorded("load_screen_two_vans")
    blocked_screen["vehicles"][1]["block_code"] = "transfer_pending"
    assert carry_van(old, load_picker(blocked_screen))["van"]["kind"] == "choose"

    gone = load_picker(recorded("load_screen_two_vans"))
    choose_vehicle(gone, 2)
    assert carry_van(gone, load_picker(recorded("load_screen_free_with_van")))["van"]["kind"] == "preselected"

    without = load_picker(recorded("load_screen_free_with_van"))
    choose_vehicle(without, None)
    assert carry_van(without, load_picker(recorded("load_screen_handover")))["van"]["kind"] == "without"


def test_a_preselected_van_follows_the_screen_read_again():
    """The van went busy since the first read: the redraw draws the busy van line, not the old preselection."""
    preselected = load_picker(recorded("load_screen_free_with_van"))
    redrawn = carry_van(preselected, load_picker(recorded("load_screen_busy_van")))
    assert (redrawn["van"]["kind"], busy_vehicle(redrawn)["name"]) == ("busy", "Damas")


# --------------------------------------------------------------------------- #
# The van-stock count (F4): the handover count at Load, reused by the van-stock receive (Task 38)
# --------------------------------------------------------------------------- #


def _stock_count(n: int = 2) -> dict:
    products = [{"product_id": 4 + i, "name": f"A{i}"} for i in range(n)]
    return new_picker("stock_count", lines_for_stock_count(products))


def test_the_stock_count_is_blind_one_untyped_box_per_published_product():
    assert lines_for_stock_count(recorded("load_screen_handover")["vehicles"][0]["handover_count_products"]) == [
        picker_line(4, "Qo'l nasosi"),
    ]


def test_the_stock_count_is_ready_only_once_every_box_has_a_number_zero_included():
    picker = _stock_count()
    assert not ready(picker)
    set_value(picker, 0, 0)
    assert not ready(picker)
    set_value(picker, 1, 3)
    assert ready(picker)
    assert count_body(picker) == [{"product_id": 4, "counted": 0}, {"product_id": 5, "counted": 3}]


def test_the_stock_count_walks_through_its_boxes():
    picker = _stock_count(3)
    assert first_to_ask(picker) == 0
    set_value(picker, 0, 1)
    assert next_to_ask(picker) == 1
    set_value(picker, 1, 0)
    set_value(picker, 2, 2)
    assert next_to_ask(picker) is None
    assert first_to_ask(_stock_count(1)) == 0


def test_the_open_body_carries_the_handover_count_beside_the_water_lines_never_in_them():
    """F4: accessory lines never enter the open's `lines`."""
    load = load_picker(recorded("load_screen_handover"))
    set_value(load, 0, 40)
    count = new_picker("stock_count", lines_for_stock_count(handover_products(load)))
    set_value(count, 0, 2)

    assert open_body(load, count) == {
        "lines": [{"product_id": 2, "quantity": 40}],
        "vehicle_id": 1,
        "handover_lines": [{"product_id": 4, "counted": 2}],
    }


def test_a_preselected_van_draws_its_line_and_change_button_above_the_lines(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = load_picker(recorded("load_screen_free_with_van"))

    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("💧 19 litrlik suv: —", "staff_pick_load_0"),
        ("💧 10 Litr suv: —", "staff_pick_load_1"),
        ("🔄 Boshqa / mashinasiz", "staff_load_van_change"),
        ("✅ Tasdiqlash", "staff_pick_load_ok"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_a_busy_van_offers_join_first_then_not_in_this_van(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    assert _buttons(DeliveryKeyboards.trip_picker("uz", load_picker(recorded("load_screen_busy_van")))) == [
        ("🤝 Ahmad reysiga qo'shilish", "bottles_join_confirm_1"),
        ("Men bu mashinada emasman", "staff_load_van_none"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_van_list_names_every_published_van_and_without_a_van(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    assert _buttons(DeliveryKeyboards.trip_picker("uz", load_picker(recorded("load_screen_two_vans")))) == [
        ("🚐 Damas 01A123BC", "staff_load_van_1"),
        ("🚐 Labo 01B456CD", "staff_load_van_2"),
        ("Mashinasiz", "staff_load_van_none"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_stock_count_buttons_show_no_expected_figure(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("stock_count", lines_for_stock_count([{"product_id": 4, "name": "Qo'l nasosi"}]))
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("🧰 Qo'l nasosi: —", "staff_pick_stock_count_0"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]
    set_value(picker, 0, 0)
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker))[:2] == [
        ("🧰 Qo'l nasosi: 0", "staff_pick_stock_count_0"),
        ("✅ Tasdiqlash", "staff_pick_stock_count_ok"),
    ]


# --------------------------------------------------------------------------- #
# The van-stock Give (kind "stock_send") and the receiver's blind count (kind "stock_receive"), Task 38
# --------------------------------------------------------------------------- #

# `GET /staff/stock/mine`'s `lines` (`VanStockService.mine`): each accessory on the van, its units promised to stops
# under way and the published `free` the Give is capped at.
MINE_LINES = {
    "lines": [
        {"product_id": 5, "name": "Ko'tarish dastagi", "on_board": 5, "promised": 0, "free": 5},
        {"product_id": 4, "name": "Qo'l nasosi", "on_board": 3, "promised": 3, "free": 0},
        {"product_id": 6, "name": "Krujka", "on_board": 2, "promised": 1, "free": 1},
    ],
}
# `GET /staff/stock/transfers/pending`'s incoming row (`_incoming_row`): who gives and which products, no numbers.
INCOMING_ROW = {
    "id": 7,
    "sender_name": "Aziz",
    "sent_at": "2026-11-19T07:00:00+00:00",
    "products": [{"product_id": 4, "name": "Qo'l nasosi"}, {"product_id": 5, "name": "Ko'tarish dastagi"}],
}


def test_the_stock_send_offers_each_accessory_with_free_units_capped_at_them_untyped():
    """F4: the Give is capped at the published `free`; an accessory with none free has nothing to give."""
    assert lines_for_stock_send(MINE_LINES) == [
        picker_line(5, "Ko'tarish dastagi", cap=5),
        picker_line(6, "Krujka", cap=1),
    ]
    assert lines_for_stock_send({"lines": []}) == []
    assert lines_for_stock_send({}) == []


def test_the_stock_send_is_capped_at_free_and_no_other_picker_is_capped_by_the_bot():
    picker = new_picker("stock_send", lines_for_stock_send(MINE_LINES))
    assert [max_value(picker, index) for index in range(2)] == [5, 1]
    send = new_picker("send", lines_for_send(recorded("session_open_mixed")))
    assert max_value(send, 0) is None, "the water send stays capped by the backend alone"
    assert max_value(_stock_count(1), 0) is None


def test_the_stock_send_is_ready_once_one_line_has_a_number_and_sends_only_typed_lines():
    picker = new_picker("stock_send", lines_for_stock_send(MINE_LINES))
    assert not ready(picker)
    assert first_to_ask(picker) is None, "two lines: the buttons, not a question"
    set_value(picker, 1, 1)
    assert ready(picker)
    assert next_to_ask(picker) is None, "a send never walks through its lines"
    assert body_lines(picker) == [{"product_id": 6, "quantity": 1}]


def _stock_receive(row=INCOMING_ROW) -> dict:
    return new_picker("stock_receive", lines_for_stock_count(row["products"]))


def test_the_stock_receive_is_blind_one_untyped_box_per_product_he_was_told_of():
    picker = _stock_receive()
    assert picker["lines"] == [picker_line(4, "Qo'l nasosi"), picker_line(5, "Ko'tarish dastagi")]
    assert all(line["sent"] is None and line["cap"] is None for line in picker["lines"]), "a figure is drawn"


def test_the_stock_receive_walks_every_box_and_is_ready_only_when_each_has_a_number_zero_included():
    picker = _stock_receive()
    assert first_to_ask(picker) == 0
    assert not ready(picker)
    set_value(picker, 0, 0)
    assert next_to_ask(picker) == 1
    assert not ready(picker)
    set_value(picker, 1, 2)
    assert next_to_ask(picker) is None
    assert ready(picker)
    assert count_body(picker) == [{"product_id": 4, "counted": 0}, {"product_id": 5, "counted": 2}]


def test_the_stock_receive_buttons_show_no_figure_and_offer_olmadim(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = _stock_receive({**INCOMING_ROW, "products": INCOMING_ROW["products"][:1]})
    picker["transfer_id"] = 7
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("🧰 Qo'l nasosi: —", "staff_pick_stock_receive_0"),
        ("❌ Olmadim", "stock_receive_reject_7"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]
    set_value(picker, 0, 0)
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("🧰 Qo'l nasosi: 0", "staff_pick_stock_receive_0"),
        ("✅ Tasdiqlash", "staff_pick_stock_receive_ok"),
        ("❌ Olmadim", "stock_receive_reject_7"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]


def test_the_stock_send_buttons_show_each_cap_and_the_send_label(uz_copy):
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    picker = new_picker("stock_send", lines_for_stock_send(MINE_LINES))
    set_value(picker, 0, 2)
    assert _buttons(DeliveryKeyboards.trip_picker("uz", picker)) == [
        ("🧰 Ko'tarish dastagi: 2 / 5", "staff_pick_stock_send_0"),
        ("🧰 Krujka: — / 1", "staff_pick_stock_send_1"),
        ("✅ Yuborish", "staff_pick_stock_send_ok"),
        ("❌ Bekor qilish", "staff_cash_hub"),
    ]
