"""The trip picker: one message, one button per trip line, a number typed per line (spec 2026-11-25 §7.1).

Load, Close, Send and the receiver's "Enter other numbers" all ask the same question: how many of each water
product (and, on Send and the count, of the returnable product's empties). Each one draws a picker over the lines the
backend published for that screen (the load screen's `lines`, the trip's `lines` with their `asked_at_close` and
their nested `empties`, a transfer's `asked` lines) and decides nothing about which lines exist. This module is
the picker's data only; the handler draws it (`DeliveryKeyboards.trip_picker`) and posts it.

A picker is ``{"kind", "lines", "awaiting", "message", "slip_message_id"}``: the lines, the index of the line whose
number is being typed (None while the buttons are on screen; set through `set_awaiting`), the ``(chat id, message id)``
of the one message it is drawn in, and the id of the driver's message just refused as a slip for that line (the one
message an Edit may fix, `accepts_edit`).
The close handler adds ``"screen"``, the trip screen it draws above the close picker's question; the send handler
adds ``"receiver"``, the colleague's name its title says.
A line is ``{"product_id", "label", "returnable", "empties", "empties_of", "full_suffix", "full_and_empty", "value",
"cap", "sent"}``: the empties line has no product of its own and ``empties_of`` names the returnable line it belongs to
(spec 2026-11-25 §16.1 R2), drawn right under it; ``full_suffix`` names the returnable line's full bottles alone (Send
and the count), ``full_and_empty`` its full and empty bottles counted together (Close, §16.1); ``value`` None means
not typed yet (Load, Close and Send start there; the count starts at what was sent).

The rules of when the picker may be submitted (`ready`), the smallest number a line takes (`min_value`), which line
it asks by itself (`first_to_ask`, `next_to_ask`) and whether a typing prompt has a list to go back to
(`has_list_to_return_to`) live here only: the handler and the keyboard call them (owner dev review 2, 2026-11-30).
"""

from typing import List, Optional

PICKER_KINDS = ("load", "close", "send", "count")

# Every line must be answered at Close, and the receiver's count posts every asked line: ✅ waits for all of them. A
# load or a send names only the lines it carries, so one line typed is enough (a line left out is 0 to the backend).
_EVERY_LINE_KINDS = ("close", "count")


def _line(product_id, label, *, returnable=False, empties=False, empties_of=None, full_suffix=False,
          full_and_empty=False, value=None, cap=None, sent=None) -> dict:
    return {
        "product_id": product_id, "label": label or "", "returnable": bool(returnable), "empties": empties,
        "empties_of": empties_of, "full_suffix": full_suffix, "full_and_empty": full_and_empty, "value": value,
        "cap": cap, "sent": sent,
    }


def _empties_line(product_label, **fields) -> dict:
    """The empties of the returnable product `product_label`: its bottles coming back, never a product of their own
    (spec 2026-11-25 §16.1 R2)."""
    return _line(None, "", returnable=True, empties=True, empties_of=product_label, **fields)


def new_picker(kind: str, lines: List[dict]) -> dict:
    if kind not in PICKER_KINDS:
        raise ValueError(f"unknown trip picker {kind!r}")
    return {"kind": kind, "lines": lines, "awaiting": None, "message": None, "slip_message_id": None}


def set_awaiting(picker: dict, index: Optional[int]) -> None:
    """Ask line `index` (None: the buttons). The slip refused for the line asked before is forgotten with it."""
    picker["awaiting"] = index
    picker["slip_message_id"] = None


def accepts_edit(picker: dict, message_id: int) -> bool:
    """Whether an Edit of the driver's message `message_id` is read as the number: only when it fixes the message
    just refused as a slip for the line still asked. Any other Edit is of a number already taken, and Close has moved
    on to the next line since, so reading it would put the number on the wrong line."""
    return picker["awaiting"] is not None and picker.get("slip_message_id") == message_id


def set_value(picker: dict, index: int, n: int) -> None:
    picker["lines"][index]["value"] = n


def all_typed(picker: dict) -> bool:
    return all(line["value"] is not None for line in picker["lines"])


def _any_typed(picker: dict) -> bool:
    return any(line["value"] is not None for line in picker["lines"])


def _first_untyped(picker: dict) -> Optional[int]:
    return next((index for index, line in enumerate(picker["lines"]) if line["value"] is None), None)


def min_value(kind: str) -> int:
    """The smallest number a line of a `kind` picker takes: 1 for a load or a send (0 of a line is that line left
    out, never a number typed on it), 0 for a return or a count (none of a line is a real answer)."""
    if kind not in PICKER_KINDS:
        raise ValueError(f"unknown trip picker {kind!r}")
    return 1 if kind in ("load", "send") else 0


def ready(picker: dict) -> bool:
    """Whether ✅ may be offered: every line typed at Close and on the count, at least one at Load and Send."""
    if picker["kind"] in _EVERY_LINE_KINDS:
        return all_typed(picker)
    return _any_typed(picker)


def first_to_ask(picker: dict) -> Optional[int]:
    """The line the picker asks the moment it is drawn (on entry, or in the fresh message after a refusal), or None
    to show its buttons.

    - A one-line picker asks its line while it is untyped: there is nothing to choose. Once it has a number (a
      redraw after a refusal) the buttons show with ✅, so one tap confirms. The count is the exception: its line
      starts filled with what was sent, and the receiver chose "Enter other numbers", so it is asked anyway.
    - Close asks its first untyped line (Close walks through every line), so a line that appeared is asked at once.
    - Otherwise the buttons show.
    """
    if len(picker["lines"]) == 1 and (picker["kind"] == "count" or picker["lines"][0]["value"] is None):
        return 0
    if picker["kind"] == "close":
        return _first_untyped(picker)
    return None


def next_to_ask(picker: dict) -> Optional[int]:
    """The line asked by itself after a number was typed: at Close the next untyped line, None once every line has
    a number (the buttons then show, with ✅); every other picker shows its buttons again."""
    if picker["kind"] == "close":
        return _first_untyped(picker)
    return None


def has_list_to_return_to(picker: dict) -> bool:
    """Whether a typing prompt offers "Back to the list": only when the list says something the prompt does not,
    several lines or a number already typed. Otherwise the prompt offers Cancel."""
    return len(picker["lines"]) > 1 or _any_typed(picker)


def body_lines(picker: dict) -> List[dict]:
    """The request's `lines`: every product line with a number, 0 included (the empties go in their own field). An
    untyped line is left out: the open reads it as 0, a transfer as none sent."""
    return [
        {"product_id": line["product_id"], "quantity": line["value"]}
        for line in picker["lines"]
        if not line["empties"] and line["value"] is not None
    ]


def empties_value(picker: dict) -> Optional[int]:
    """The number typed on the empties line, or None when there is no such line or it is not typed yet."""
    return next((line["value"] for line in picker["lines"] if line["empties"]), None)


def _carry_key(line: dict) -> tuple:
    return ("empties",) if line["empties"] else ("product", line["product_id"])


def carry_values(old: dict, new: dict) -> dict:
    """`new` with the numbers typed on `old` for the lines it still lists, matched by product (and the empties).

    A redraw after a refusal (a product unticked meanwhile, a line that appeared meanwhile) keeps what the driver
    typed; a line that is gone takes its number with it, and a new line keeps its own start.
    """
    typed = {_carry_key(line): line["value"] for line in old["lines"] if line["value"] is not None}
    for line in new["lines"]:
        if _carry_key(line) in typed:
            line["value"] = typed[_carry_key(line)]
    return new


def lines_for_load(screen: dict) -> List[dict]:
    """Every line the load screen publishes, each untyped: a load needs no number on a product it does not carry
    (a line left untyped is left out of the body, which the backend opens at 0)."""
    return [
        _line(line["product_id"], line.get("product_name"), returnable=line.get("returnable"))
        for line in screen.get("lines") or []
    ]


def lines_for_close(session: dict) -> List[dict]:
    """The lines the backend asks at Close (`asked_at_close`, B-27), each untyped: one number per line, the
    returnable line's being its full and empty bottles together (spec 2026-11-25 §16.1).

    A line the backend does not ask is written 0 returned by it. A line with no product (18.9 L tallies left on a trip
    after no product is returnable any more) cannot be named in the body, so it is not asked either: the backend
    writes it 0 returned and its discrepancy shows the loss (pre-flight ruling 11)."""
    return [
        _line(
            line["product_id"], line.get("product_name"), returnable=line.get("returnable"),
            full_and_empty=bool(line.get("returnable")),
        )
        for line in session.get("lines") or []
        if line.get("asked_at_close") and line["product_id"] is not None
    ]


def lines_for_send(session: dict) -> List[dict]:
    """The lines with something to hand over, each untyped and capped at its published `transferable`; the returnable
    line's empties right under it when they can be handed over (spec 2026-11-25 §16.2, V6). A line with no product
    cannot be named in the body, so it is not offered, as at Close (pre-flight ruling 11); "Send all" still hands it
    over."""
    lines = []
    for line in session.get("lines") or []:
        if (line.get("transferable") or 0) > 0 and line["product_id"] is not None:
            lines.append(_line(
                line["product_id"], line.get("product_name"), returnable=line.get("returnable"),
                full_suffix=bool(line.get("returnable")), cap=line["transferable"],
            ))
        empties = line.get("empties")
        if empties and (empties.get("transferable") or 0) > 0:
            lines.append(_empties_line(line.get("product_name"), cap=empties["transferable"]))
    return lines


def lines_for_count(transfer: dict) -> List[dict]:
    """The transfer's asked lines, each pre-filled with what the sender declared (and showing it): the returnable
    line's full bottles, then right under it its empties when the full line's nested `empties` is asked (spec
    2026-11-25 §16.2). A full line not asked whose empties are (an empties-only transfer) asks the empties alone. The
    `kind: "empty"` entry is the old bot's alias of those empties and is not read."""
    lines = []
    for line in transfer.get("lines") or []:
        if line.get("kind") == "empty":
            continue
        if line.get("asked"):
            lines.append(_line(
                line.get("product_id"), line.get("product_name"), returnable=line.get("returnable"),
                full_suffix=bool(line.get("returnable")), value=line.get("declared"), sent=line.get("declared"),
            ))
        empties = line.get("empties")
        if empties and empties.get("asked"):
            declared = empties.get("declared")
            lines.append(_empties_line(line.get("product_name"), value=declared, sent=declared))
    return lines
