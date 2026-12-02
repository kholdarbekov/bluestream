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

The van at Load (spec 2026-11-18 §6.18, pre-flight F3/F6). The load picker (`load_picker`) also keeps ``"van"``:
``{"kind", "vehicles", "vehicle_id", "owner_name", "session_id"}``, drawn from the load screen's published `van_line`
and `vehicles` (the bot decides nothing about which van is preselected or busy): ``kind`` starts as the published one
("none", "preselected", "busy", "choose") and becomes "chosen" or "without" when the driver answers; ``vehicle_id`` is
the van the trip opens on. ``"empty_ok"`` is the picker's copy of that van row's published `empty_load_ok`: with it
the load is ready with nothing typed. A typed 0 stays refused (`min_value`).

The van-stock pickers (pre-flight F4; each conversation binds its own kind). Their lines are accessories and never
enter a trip's `lines`:
- "stock_count": the handover count of the van's accessories before the trip opens on it (`open_body` puts it in
  `handover_lines`). Every box is answered, 0 included, and it is blind: no expected figure (`sent` stays None).
- "stock_send": the 🚚 Give to a driver on another van (spec 2026-11-18 §6.17): one line per accessory with units free
  to give, each capped at the published `free` (`max_value`); at least one line, each 1 or more.
- "stock_receive": the receiver's blind count of a van-stock transfer: one box per product he was told of, every box
  answered, 0 included, no figure drawn.
"""

from typing import List, Optional

PICKER_KINDS = ("load", "close", "send", "count", "stock_count", "stock_send", "stock_receive")

# The pickers over a van's accessories, never over trip lines (the keyboard draws their lines as van stock).
STOCK_KINDS = ("stock_count", "stock_send", "stock_receive")

# Every line must be answered at Close, on the receiver's counts (water and van stock) and on a van-stock count: ✅
# waits for all of them. A load or a send (water or van stock) names only the lines it carries, so one line typed is
# enough (a line left out is 0 to the backend).
_EVERY_LINE_KINDS = ("close", "count", "stock_count", "stock_receive")

# The pickers that walk through their untyped lines one after another, asking each by itself.
_WALKING_KINDS = ("close", "stock_count", "stock_receive")

# The pickers whose line takes 1 or more: 0 of a line is that line left out, never a number typed on it.
_AT_LEAST_ONE_KINDS = ("load", "send", "stock_send")

# The one picker the bot caps at a published figure: the van-stock Give, at each accessory's `free` (spec 2026-11-18
# §6.17). Every other picker is capped by the backend alone (its refusal says which number was too high).
_CAPPED_KINDS = ("stock_send",)

# The van line's states while the driver has not answered it yet: nothing is asked or confirmed until he does.
_VAN_PENDING = ("busy", "choose")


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
    """The smallest number a line of a `kind` picker takes: 1 for a load or a send, the van-stock Give included (0 of
    a line is that line left out, never a number typed on it), 0 for a return or a count, the van-stock ones included
    (none of a line is a real answer)."""
    if kind not in PICKER_KINDS:
        raise ValueError(f"unknown trip picker {kind!r}")
    return 1 if kind in _AT_LEAST_ONE_KINDS else 0


def max_value(picker: dict, index: int) -> Optional[int]:
    """The largest number line `index` takes when the bot caps it: the van-stock Give's published `free` (its `cap`).
    None for every other picker: the handler's own bound applies and the backend caps the rest."""
    if picker["kind"] not in _CAPPED_KINDS:
        return None
    return picker["lines"][index]["cap"]


def ready(picker: dict) -> bool:
    """Whether ✅ may be offered: every line typed at Close and on the counts, at least one at Load and Send. A load
    is also ready with nothing typed when the chosen van's published flag allows an empty load (`empty_ok`), and never
    while the van line waits for the driver's answer (`van_pending`)."""
    if picker["kind"] in _EVERY_LINE_KINDS:
        return all_typed(picker)
    if van_pending(picker):
        return False
    return _any_typed(picker) or bool(picker.get("empty_ok"))


def first_to_ask(picker: dict) -> Optional[int]:
    """The line the picker asks the moment it is drawn (on entry, or in the fresh message after a refusal), or None
    to show its buttons.

    - A load whose van line waits for the driver's answer (busy, or the van list) asks nothing: its buttons are the
      answer.
    - A one-line picker asks its line while it is untyped: there is nothing to choose. Once it has a number (a
      redraw after a refusal) the buttons show with ✅, so one tap confirms. The count is the exception: its line
      starts filled with what was sent, and the receiver chose "Enter other numbers", so it is asked anyway. A load
      on a van that allows an empty load (`empty_ok`) shows its buttons with ✅ instead: no number is needed.
    - Close and the van-stock counts ask their first untyped line (they walk through every line), so a line that
      appeared is asked at once.
    - Otherwise the buttons show.
    """
    if van_pending(picker):
        return None
    lone = len(picker["lines"]) == 1
    if lone and picker["kind"] == "load" and picker.get("empty_ok"):
        return None
    if lone and (picker["kind"] == "count" or picker["lines"][0]["value"] is None):
        return 0
    if picker["kind"] in _WALKING_KINDS:
        return _first_untyped(picker)
    return None


def next_to_ask(picker: dict) -> Optional[int]:
    """The line asked by itself after a number was typed: at Close and on the van-stock counts the next untyped line,
    None once every line has a number (the buttons then show, with ✅); every other picker shows its buttons again."""
    if picker["kind"] in _WALKING_KINDS:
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


# --------------------------------------------------------------------------- #
# The van at Load (spec 2026-11-18 §6.18)
# --------------------------------------------------------------------------- #


def _van_from_screen(screen: dict) -> dict:
    line = screen.get("van_line") or {}
    kind = line.get("kind") or "none"
    return {
        "kind": kind,
        "vehicles": list(screen.get("vehicles") or []),
        "vehicle_id": line.get("vehicle_id") if kind == "preselected" else None,
        "owner_name": line.get("owner_name"),
        "session_id": line.get("session_id"),
    }


def _sync_empty_ok(picker: dict) -> dict:
    picker["empty_ok"] = bool((chosen_vehicle(picker) or {}).get("empty_load_ok"))
    return picker


def load_picker(screen: dict) -> dict:
    """The load picker over the load screen's lines, with its van as the screen publishes it (`van_line`,
    `vehicles`) and that van's `empty_load_ok` copied as `empty_ok`."""
    picker = new_picker("load", lines_for_load(screen))
    picker["van"] = _van_from_screen(screen)
    return _sync_empty_ok(picker)


def chosen_vehicle(picker: dict) -> Optional[dict]:
    """The published row of the van the trip opens on, or None (no van, without one, or not answered yet)."""
    van = picker.get("van") or {}
    return next((row for row in van.get("vehicles") or [] if row["id"] == van.get("vehicle_id")), None)


def vehicle_row(picker: dict, vehicle_id: Optional[int]) -> Optional[dict]:
    """The load screen's published row of van `vehicle_id`, or None when it did not list it."""
    return next((row for row in (picker.get("van") or {}).get("vehicles") or [] if row["id"] == vehicle_id), None)


def choosable(picker: dict, vehicle_id: Optional[int]) -> bool:
    """THE rule of which van the driver may pick: one the load screen listed with no `block_code` (a blocked row says
    its reason instead). The van list's tap and the redraw's carry (`carry_van`) both read it."""
    row = vehicle_row(picker, vehicle_id)
    return row is not None and row.get("block_code") is None


def choose_vehicle(picker: dict, vehicle_id: Optional[int]) -> None:
    """The driver's answer to the van line: one of the published vans he may pick (`choosable`), or None for without
    a van (🔄's "without", or "I'm not in this van" under a busy one). Any other van is refused."""
    van = picker["van"]
    if vehicle_id is not None and not choosable(picker, vehicle_id):
        raise ValueError(f"van {vehicle_id!r} cannot be chosen from the load screen")
    van["kind"] = "without" if vehicle_id is None else "chosen"
    van["vehicle_id"] = vehicle_id
    _sync_empty_ok(picker)


def change_vehicle(picker: dict) -> None:
    """🔄: the van list again, the van chosen so far forgotten until the driver picks."""
    picker["van"].update(kind="choose", vehicle_id=None)
    _sync_empty_ok(picker)


def van_pending(picker: dict) -> bool:
    """Whether the load's van line still waits for the driver's answer (a busy van, or the van list)."""
    return (picker.get("van") or {}).get("kind") in _VAN_PENDING


def van_offered(picker: dict) -> bool:
    """Whether the load screen offered any van: then the open names the van, `null` for without one."""
    return (picker.get("van") or {}).get("kind", "none") != "none"


def handover_products(picker: dict) -> List[dict]:
    """The chosen van's published `handover_count_products` (`[{product_id, name}]`): the boxes of the handover count
    asked after ✅, before the trip opens; [] when none is asked."""
    return list((chosen_vehicle(picker) or {}).get("handover_count_products") or [])


def busy_vehicle(picker: dict) -> Optional[dict]:
    """The published row of the busy van the van line names: the row whose open trip is the line's `session_id`."""
    van = picker.get("van") or {}
    return next((row for row in van.get("vehicles") or [] if row.get("open_trip_id") == van.get("session_id")), None)


def carry_van(old: dict, new: dict) -> dict:
    """`new` (a load picker read again after a refusal) with the driver's own answer on `old`: without a van, or the
    van he picked from the list while `new`'s screen still lists it with no block. A van the screen preselected is
    not carried: the screen read again publishes the van line as it is now (busy, blocked, or preselected again)."""
    van = old.get("van") or {}
    if van.get("kind") == "without" and van_offered(new):
        choose_vehicle(new, None)
    elif van.get("kind") == "chosen" and choosable(new, van.get("vehicle_id")):
        choose_vehicle(new, van["vehicle_id"])
    return new


def open_body(load: dict, count: Optional[dict] = None) -> dict:
    """The open's body: the typed water `lines`; `vehicle_id` when the load screen offered a van (null for without
    one); and `handover_lines` from the handover `count` when one was asked. Accessories never go in `lines`.

    Refused (ValueError) while the van line waits for the driver's answer (`van_pending`): a trip's van never
    changes, so the open must never name a van, or none, that he did not pick."""
    if van_pending(load):
        raise ValueError("the van line waits for the driver's answer: there is no open body yet")
    body = {"lines": body_lines(load)}
    if van_offered(load):
        body["vehicle_id"] = load["van"]["vehicle_id"]
    if count is not None:
        body["handover_lines"] = count_body(count)
    return body


# --------------------------------------------------------------------------- #
# The van-stock count
# --------------------------------------------------------------------------- #


def lines_for_stock_count(products) -> List[dict]:
    """One untyped box per published product (`[{product_id, name}]`), blind: no figure to count against. The
    handover count's boxes and the van-stock receive's (the products the transfer's incoming row names)."""
    return [_line(product["product_id"], product.get("name")) for product in products or []]


def lines_for_stock_send(mine: dict) -> List[dict]:
    """The van-stock Give's lines: each accessory `GET /staff/stock/mine` lists with units free to give, untyped and
    capped at its published `free` (the units not promised to the van's stops under way). An accessory with none free
    has nothing to give, as a water line with nothing transferable is not offered (`lines_for_send`)."""
    return [
        _line(line["product_id"], line.get("name"), cap=line["free"])
        for line in mine.get("lines") or []
        if (line.get("free") or 0) > 0
    ]


def count_body(picker: dict) -> List[dict]:
    """The van-stock count's lines, `[{product_id, counted}]`, every box (`ready` waits for all of them)."""
    return [{"product_id": line["product_id"], "counted": line["value"]} for line in picker["lines"]]
