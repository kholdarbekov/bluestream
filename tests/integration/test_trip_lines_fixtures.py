"""The trip-line fixtures every bot and admin test reads (plan 2026-11-25 Task 13; spec 2026-11-25 §6.3, §6.4, §7).

This module is the ONE emitter of `tests/fixtures/trip_lines/<case>.json`. Each file holds

    {"case", "request": {"method", "path", "body"}, "status", "response": <the answer's `data`, or the whole
     refusal body when the answer is an error>}

taken through the real route with the body the staff bot (or the admin page) sends, on a world of two products named
as on dev ("19 litrlik suv", returnable, and "10 Litr suv", counted) and the drivers "Aziz" and "Ahmad". Only the
outbound calls are recorded: Celery (`enqueued`) and Slack (`slack`).

Determinism: no wall-clock value survives (a string under a key ending `_at`, or shaped like a timestamp, is
`<wall-clock>`; a refusal's `trace_id` and `request_id` are `<request-id>`); the product ids are renamed to 2 (the returnable) and 3 (the 10 L); every other id is renumbered from 1
per kind, in order of first appearance, in the path, the request and the answer alike (a van's own `id`, under
`vehicle` / `vehicles`, is a van id; an `open_trip_id` is a session id); every `session_ref` and
`transfer_ref` (route-created rows carry a uuid) becomes a fixed string per row (`TRP-0412-0000`, `TRP-0413-0000`,
`TRF-0001-0000`, ...); an id spelled in a message ("Product 2", "Session 1") follows its kind; the builders' sequence-numbered order numbers and street addresses are renumbered the same way.

Each test regenerates its file and fails when it differs (a stale fixture would let a bot test pass against answers
the backend no longer gives). Regenerate with `UPDATE_TRIP_LINES_FIXTURES=1`.

Readers (Tasks 10-19 of the revision-2 plan): the staff bot's Load, Close, Send and Count conversations and its trip screens
(`tests/staff_bot/*`, through `trip_fixture(name)` in `tests/staff_bot/conftest.py`), and the admin pages' Vitest
suites (Bottle tracking sessions and transfers, Products, Orders edit preview) in `admin_ui/src/__tests__/`.
The admin suites read only answers recorded through the admin routes (`admin_*`, `session_closed_*`,
`order_edit_preview_trip`), never a staff-route answer standing in for one.

The `load_screen_*_van` / `load_screen_handover` / `open_*_van*` cases (accessories plan Task 19) record the van keys
of the Load screen and the open on a van, for the staff bot's van line and handover count (Task 37), which adds
`load_screen_two_vans`, `open_answer_on_van_empty`, `open_answer_handover`, `open_refused_handover_count_changed` and
`join_request_on_van`.
`driver_hub_owner_crew_stock_under_way` and `joinable_on_van` (Task 21) record the owner's close refusal on the hub
and the join list's `vehicle`, for the bot's 🏢 Return and Join (Task 36). `driver_hub_stock_give_incoming`
(Task 22) records the hub's `stock` block with Give on and one incoming van-stock transfer, for the 🚚 / 🔄 / 📥
rows (Tasks 36-38).

Two cases carry a slice of an answer: `admin_product_returnable` and `admin_product_one_way` hold the product's row of
the `GET /admin/products` listing (the modal is filled from it), and `push_transfer_received` holds the payload
`push_bottle_event` was published with, `{"telegram_id", "event", "payload"}`, beside the send that caused it.
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pytest

from business_app.models.bottle import DriverBottleSession
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    bind,
    delivery_for,
    member,
    nineteen,
    order_with_lines,
    pushes,
    slack,
    staff_headers,
    strict,
    ten_litre,
    trip,
    trip_driver,
)

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "trip_lines"
UPDATE = os.environ.get("UPDATE_TRIP_LINES_FIXTURES") == "1"
API = "/api/v1"
STAFF = f"{API}/staff/bottles"
ADMIN = f"{API}/admin"

RETURNABLE_NAME = "19 litrlik suv"
ONE_WAY_NAME = "10 Litr suv"
RETURNABLE_STABLE_ID, ONE_WAY_STABLE_ID = 2, 3


# --------------------------------------------------------------------------- #
# The recorded exchange and its stable spelling
# --------------------------------------------------------------------------- #

_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_PERSON_WORDS = ("driver", "user", "sender", "receiver", "owner", "member", "by", "loadedby", "closedby")
_KEEP_AS_IS = ("telegram", "chat")
_VEHICLE_KEYS = ("vehicle", "vehicles")


@dataclass
class Call:
    """One request to record: `path` may hold `{kind}` slots, filled from `ids` (real ids, renamed in the file)."""

    method: str
    path: str
    headers: Dict[str, str]
    body: Optional[dict] = None
    ids: Dict[str, int] = field(default_factory=dict)
    root: str = "id"  # what a bare `id` key in the answer is: "session", "transfer", "product", ...
    pick: Optional[Callable[[Any], Any]] = None  # a slice of the answer's data (see the module docstring)
    after: Optional[Callable[[Any, List[tuple]], Any]] = None  # replaces the response (push payload)


class Stable:
    """Renames the ids, refs and stamps of one case, deterministically (first appearance, per kind)."""

    def __init__(self, products: Dict[int, int], drivers: List[tuple]):
        """`products` is {real id: stable id}; `drivers` lists each driver's (user id, phone), Aziz then Ahmad."""
        self.ids: Dict[str, Dict[int, int]] = {
            "product": dict(products),
            "person": {user_id: n for n, (user_id, _phone) in enumerate(drivers, start=1)},
        }
        self.counts: Dict[str, int] = {"product": max(products.values()), "person": len(drivers)}
        self.strings: Dict[str, Dict[str, str]] = {
            "session_ref": {},
            "transfer_ref": {},
            "order": {},
            "street": {},
            "phone": {phone: f"+99890000000{n}" for n, (_user_id, phone) in enumerate(drivers, start=1)},
        }

    @staticmethod
    def kind_of(key: str, root: str) -> Optional[str]:
        flat = key.replace("_", "").lower()
        if flat == "id":
            return root
        if not (flat.endswith("id") or flat.endswith("ids")) or any(word in flat for word in _KEEP_AS_IS):
            return None
        stem = flat[: -3] if flat.endswith("ids") else flat[:-2]
        if "product" in stem:
            return "product"
        if "orderitem" in stem:
            return "item"
        if "session" in stem or stem.endswith("trip"):
            return "session"
        if "vehicle" in stem:
            return "vehicle"
        if any(word in stem for word in _PERSON_WORDS):
            return "person"
        return stem or None

    def number(self, kind: str, real: int) -> int:
        table = self.ids.setdefault(kind, {})
        if real not in table:
            table[real] = self.counts.get(kind, 0) + 1
            self.counts[kind] = table[real]
        return table[real]

    def ref(self, table: str, value: str) -> str:
        names = self.strings[table]
        if value not in names:
            n = len(names)
            names[value] = f"TRP-{412 + n:04d}-0000" if table == "session_ref" else f"TRF-{1 + n:04d}-0000"
        return names[value]

    def text(self, value: str) -> str:
        def renumber(table: str, pattern: str, template: str, text: str) -> str:
            def one(match):
                names = self.strings[table]
                names.setdefault(match.group(0), template.format(len(names) + 1))
                return names[match.group(0)]

            return re.sub(pattern, one, text)

        for word, kind in (("Product", "product"), ("Session", "session"), ("Transfer", "transfer")):
            value = re.sub(rf"\b{word} (\d+)\b", lambda m, kind=kind, word=word: f"{word} {self.number(kind, int(m.group(1)))}", value)
        value = renumber("order", r"ORD-TRIP-\d+", "ORD-{:04d}", value)
        value = renumber("street", r"\d+ Test St", "{} Test St", value)
        return renumber("phone", r"\+998\d{9}", "+99890000010{}", value)

    def walk(self, value, root: str, key: str = ""):
        if isinstance(value, dict):
            inner = "vehicle" if key in _VEHICLE_KEYS else root  # a van's own `id`, under `vehicle` / `vehicles`
            return {k: self.walk(v, inner, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.walk(item, root, key) for item in value]
        if isinstance(value, str):
            if key in ("session_ref", "transfer_ref"):
                return self.ref(key, value)
            if key.endswith("_at") or _TIMESTAMP.match(value):
                return "<wall-clock>"
            if key in ("trace_id", "request_id"):
                return "<request-id>"
            return self.text(value)
        if isinstance(value, int) and not isinstance(value, bool):
            kind = self.kind_of(key, root)
            if kind is not None:
                return self.number(kind, value)
        return value

    def path(self, template: str, ids: Dict[str, int]) -> str:
        return template.format(**{kind: self.number(kind, real) for kind, real in ids.items()})


class World:
    """The two products and two drivers every case starts from, plus the clients that record."""

    def __init__(self, client, db, app, monkeypatch, enqueued, admin_headers, sample_category, sample_user):
        self.client, self.db, self.app, self.monkeypatch = client, db, app, monkeypatch
        self.enqueued, self.admin = enqueued, admin_headers
        self.customer = sample_user
        self.big = nineteen(db, sample_category)
        self.big.name = RETURNABLE_NAME
        self.small = ten_litre(db, sample_category)
        db.session.commit()
        self.aziz = trip_driver(db, "Aziz", telegram_id="900000001")
        self.ahmad = trip_driver(db, "Ahmad", telegram_id="900000002")

    def staff(self, driver) -> dict:
        return staff_headers(driver)

    def line(self, product, quantity: int) -> dict:
        return {"product_id": product.id, "quantity": quantity}

    def post(self, path: str, driver, body: dict):
        """A setup write through the real route, with the bot's body; it must succeed."""
        r = self.client.post(path, json=body, headers=self.staff(driver))
        assert r.status_code in (200, 201), r.get_data(as_text=True)
        return r.get_json()["data"]

    def send(self, giver, taker, body: dict) -> int:
        """The bot's send; the transfer's id."""
        return self.post(f"{STAFF}/transfers", giver, {"receiver_driver_id": taker.id, **body})["id"]

    def close(self, driver, body: dict) -> dict:
        return self.post(f"{STAFF}/session/close", driver, body)

    def record(self, call: Call) -> dict:
        stable = Stable(
            {self.big.id: RETURNABLE_STABLE_ID, self.small.id: ONE_WAY_STABLE_ID},
            [(self.aziz.id, self.aziz.phone), (self.ahmad.id, self.ahmad.phone)],
        )
        path = stable.path(call.path, call.ids)
        raw_path = call.path.format(**call.ids)
        r = self.client.open(raw_path, method=call.method, json=call.body, headers=call.headers)
        answer = r.get_json()
        if call.after is not None:
            data = call.after(answer, pushes(self.enqueued))
        elif r.status_code >= 400:
            data = answer
        else:
            data = answer["data"] if call.pick is None else call.pick(answer["data"])
        body = None if call.body is None else stable.walk(call.body, call.root)
        return {
            "request": {"method": call.method, "path": path, "body": body},
            "status": r.status_code,
            "response": stable.walk(data, call.root),
        }


# --------------------------------------------------------------------------- #
# The cases
# --------------------------------------------------------------------------- #


def load_screen_free(w):
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz))


def load_screen_already_open(w):
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12})
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def load_screen_co_driver(w):
    owned = trip(w.db, w.ahmad, bottles=40, units={w.small.id: 12})
    member(w.db, owned, w.aziz)
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def _van(w):
    return make_van(w.db)


def _on_van(w, driver, van):
    """`driver` opens a trip of 40 full on `van` through the real route, with the bot's body."""
    return w.post(
        f"{STAFF}/session/open", driver, {"lines": [w.line(w.big, 40)], "vehicle_id": van.id, "handover_lines": None}
    )


def load_screen_free_with_van(w):
    """One active van, nobody on it: preselected."""
    _van(w)
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def load_screen_busy_van(w):
    """The one van is on Ahmad's open trip: the busy van line, with the trip to join."""
    _on_van(w, w.ahmad, _van(w))
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def load_screen_handover(w):
    """Ahmad answers for the van and left 2 pumps on it: Aziz is asked the handover count (names only)."""
    _handover_van(w)
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def load_screen_two_vans(w):
    """Two free vans and Aziz answers for neither: he chooses (`van_line.kind` "choose"; Task 37's van list)."""
    _van(w)
    make_van(w.db, "Labo", "01B456CD")
    return Call("GET", f"{STAFF}/session/load-screen", w.staff(w.aziz), root="session")


def _handover_van(w):
    """`load_screen_handover`'s van: Ahmad answers for it and left 2 pumps on it. Returns (van, pump)."""
    van = _van(w)
    pump = make_accessory(w.db)
    _on_van(w, w.ahmad, van)
    put_on_van(w.db, van, pump, 2)
    w.close(w.ahmad, {"lines": [w.line(w.big, 40)]})
    return van, pump


def open_answer_on_van_empty(w):
    """The bot's 0-water open on a van (`{"lines": [], "vehicle_id"}`): a pumps-only shift opens (Task 37)."""
    body = {"lines": [], "vehicle_id": _van(w).id}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body, root="session")


def open_answer_handover(w):
    """Aziz opens on `load_screen_handover`'s van with the handover count he typed (Task 37)."""
    van, pump = _handover_van(w)
    body = {
        "lines": [w.line(w.big, 40)],
        "vehicle_id": van.id,
        "handover_lines": [{"product_id": pump.id, "counted": 2}],
    }
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body, root="session")


def open_refused_handover_count_changed(w):
    """Aziz's Load screen asked no count, and Ahmad's pumps went on the van before his ✅: the open names
    `handover_count_changed` and the bot reads the Load screen again (Task 37)."""
    van, _pump = _handover_van(w)
    body = {"lines": [w.line(w.big, 40)], "vehicle_id": van.id}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body)


def join_request_on_van(w):
    """Aziz taps 🤝 Join on the busy van's line: the join request to Ahmad's trip on it (Task 37)."""
    opened = _on_van(w, w.ahmad, _van(w))
    return Call(
        "POST",
        f"{STAFF}/session/join-request",
        w.staff(w.aziz),
        {"session_id": opened["id"]},
        root="session",
    )


def open_answer_on_van(w):
    body = {"lines": [w.line(w.big, 40), w.line(w.small, 12)], "vehicle_id": _van(w).id, "handover_lines": None}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body, root="session")


def open_refused_vehicle_busy(w):
    van = _van(w)
    _on_van(w, w.ahmad, van)
    body = {"lines": [w.line(w.big, 40)], "vehicle_id": van.id, "handover_lines": None}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body)


def open_answer_mixed(w):
    body = {"lines": [w.line(w.big, 40), w.line(w.small, 12)]}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body, root="session")


def open_refused_empty(w):
    body = {"lines": [w.line(w.big, 0), w.line(w.small, 0)]}
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), body)


def open_refused_not_counted(w):
    w.small.counted_on_bottle_trip = False
    w.db.session.commit()
    return Call("POST", f"{STAFF}/session/open", w.staff(w.aziz), {"lines": [w.line(w.small, 5)]})


def session_open_mixed(w):
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=6)
    return Call("GET", f"{STAFF}/session/current", w.staff(w.aziz), root="session")


def session_open_ten_litre_only(w):
    trip(w.db, w.aziz, units={w.small.id: 12})
    return Call("GET", f"{STAFF}/session/current", w.staff(w.aziz), root="session")


def session_open_nineteen_only(w):
    """A real open of 18.9 L alone: the route also makes a 10 L row at 0 the trip never carried, which `lines` leaves
    out and the old `units` key keeps. Then 6 empties collected."""
    opened = w.post(f"{STAFF}/session/open", w.aziz, {"lines": [w.line(w.big, 40)]})
    w.db.session.get(DriverBottleSession, opened["id"]).bottles_collected_from_customers = 6
    w.db.session.commit()
    return Call("GET", f"{STAFF}/session/current", w.staff(w.aziz), root="session")









def session_closed_mixed(w):
    """Aziz's finished trip (40 full and 12 of the 10 L loaded, 18 empties collected) closed with ONE combined count for
    the returnable line: 38 full and 17 empties are 55."""
    opened = trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=18)
    w.close(w.aziz, {"lines": [w.line(w.big, 55), w.line(w.small, 11)]})
    return Call("GET", f"{ADMIN}/bottles/sessions/{{session}}", w.admin, ids={"session": opened.id}, root="session")


def close_answer_mixed(w):
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=18)
    body = {"lines": [w.line(w.big, 55), w.line(w.small, 11)]}
    return Call("POST", f"{STAFF}/session/close", w.staff(w.aziz), body, root="session")


def session_open_ten_litre_with_empties(w):
    """Q1: a trip that loaded 10 L alone and then took 6 empties back shows the 19 L line (empties only), asked at close."""
    trip(w.db, w.aziz, units={w.small.id: 12}, collected=6)
    return Call("GET", f"{STAFF}/session/current", w.staff(w.aziz), root="session")


def session_open_delivered_only(w):
    """A 19 L line that is shown (3 delivered) but not asked at close: the trip loaded none and took no empties."""
    opened = trip(w.db, w.aziz, units={w.small.id: 12})
    opened.bottles_delivered = 3
    w.db.session.commit()
    return Call("GET", f"{STAFF}/session/current", w.staff(w.aziz), root="session")


def transfer_pending_empties_only(w):
    """Aziz hands Ahmad 5 empties and no full bottle: the receiver's list shows only the empties to count."""
    _aziz_loaded(w)
    w.send(w.aziz, w.ahmad, {"lines": [], "empty_quantity": 5})
    return Call("GET", f"{STAFF}/transfers/pending", w.staff(w.ahmad), root="transfer")


def _hub(w, driver):
    return Call("GET", f"{API}/staff/driver/hub", w.staff(driver), root="session")


def driver_hub_owner(w):
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=6)
    return _hub(w, w.aziz)


def driver_hub_owner_nothing_to_hand(w):
    opened = trip(w.db, w.aziz, bottles=5)
    opened.bottles_delivered = 5
    w.db.session.commit()
    return _hub(w, w.aziz)


def driver_hub_co_driver(w):
    owned = trip(w.db, w.ahmad, bottles=40, units={w.small.id: 12}, collected=4)
    member(w.db, owned, w.aziz)
    return _hub(w, w.aziz)


def driver_hub_none(w):
    return _hub(w, w.aziz)


def driver_hub_none_joinable(w):
    trip(w.db, w.ahmad, bottles=40, units={w.small.id: 12})
    return _hub(w, w.aziz)


def driver_hub_owner_crew_stock_under_way(w):
    """Aziz opened on the van and Ahmad co-drives; Ahmad is On the way with a pump from the van: the owner's close
    refusal is published before the close picker (`close_block_code`, `close_block_details.stops`; Task 21)."""
    van = _van(w)
    opened = _on_van(w, w.aziz, van)
    pump = make_accessory(w.db)
    put_on_van(w.db, van, pump, 2)
    member(w.db, w.db.session.get(DriverBottleSession, opened["id"]), w.ahmad)
    order = order_with_lines(w.db, w.customer, [(pump, 1)], status=OrderStatus.OUT_FOR_DELIVERY)
    delivery_for(w.db, order, w.ahmad, DeliveryStatus.IN_TRANSIT)
    return _hub(w, w.aziz)


def driver_hub_stock_give_incoming(w):
    """Aziz answers for the Damas, Ahmad for the Labo; Ahmad sent Aziz one pump: the hub's `stock` block draws 🚚,
    Give (another van has a driver to give to) and one incoming van-stock transfer (Task 22, for Tasks 36-38)."""
    van, labo = _van(w), make_van(w.db, "Labo", "01B456CD")
    _on_van(w, w.aziz, van)
    _on_van(w, w.ahmad, labo)
    pump = make_accessory(w.db)
    put_on_van(w.db, labo, pump, 2)
    body = {"receiver_id": w.aziz.id, "lines": [{"product_id": pump.id, "quantity": 1}]}
    sent = w.client.post(f"{API}/staff/stock/transfers", json=body, headers=w.staff(w.ahmad))
    assert sent.status_code == 201, sent.get_json()
    return _hub(w, w.aziz)


def joinable_on_van(w):
    """Ahmad's trip is on the van: the join list names it (`vehicle`; Task 21)."""
    _on_van(w, w.ahmad, _van(w))
    return Call("GET", f"{STAFF}/sessions/joinable", w.staff(w.aziz), root="session")


def close_refused_incomplete(w):
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=18)
    return Call("POST", f"{STAFF}/session/close", w.staff(w.aziz), {"lines": [w.line(w.big, 38)]})


def membership_mixed(w):
    owned = trip(w.db, w.ahmad, bottles=40, units={w.small.id: 12}, collected=4)
    member(w.db, owned, w.aziz)
    return Call("GET", f"{STAFF}/session/membership", w.staff(w.aziz), root="session")


def _aziz_loaded(w):
    return trip(w.db, w.aziz, bottles=10, units={w.small.id: 8}, collected=18)


def transfer_send_answer(w):
    _aziz_loaded(w)
    body = {"receiver_driver_id": w.ahmad.id, "lines": [w.line(w.big, 5), w.line(w.small, 2)], "empty_quantity": 3}
    return Call("POST", f"{STAFF}/transfers", w.staff(w.aziz), body, root="transfer")


def transfer_refused_full_cap(w):
    _aziz_loaded(w)
    body = {"receiver_driver_id": w.ahmad.id, "lines": [w.line(w.big, 11)]}
    return Call("POST", f"{STAFF}/transfers", w.staff(w.aziz), body)


def transfers_pending_mixed(w):
    _aziz_loaded(w)
    w.send(w.aziz, w.ahmad, {"lines": [w.line(w.big, 5), w.line(w.small, 2)], "empty_quantity": 3})
    return Call("GET", f"{STAFF}/transfers/pending", w.staff(w.ahmad), root="transfer")


def transfers_pending_ten_litre_only(w):
    _aziz_loaded(w)
    w.send(w.aziz, w.ahmad, {"lines": [w.line(w.small, 6)]})
    return Call("GET", f"{STAFF}/transfers/pending", w.staff(w.ahmad), root="transfer")


def _disputed(w, sent: dict, counted: dict) -> DriverBottleSession:
    """Aziz sends Ahmad `sent`; Ahmad's own trip is open and counts `counted`: DISPUTED. Aziz's (the sender's) trip."""
    sender = _aziz_loaded(w)
    trip(w.db, w.ahmad, bottles=2, units={w.small.id: 1})
    transfer_id = w.send(w.aziz, w.ahmad, sent)
    answer = w.post(f"{STAFF}/transfers/{transfer_id}/confirm", w.ahmad, counted)
    assert answer["status"] == "disputed"
    return sender


def _mixed_dispute(w) -> DriverBottleSession:
    """5 of 19 L, 2 of 10 L and 3 empties sent; 4 of 19 L counted. Aziz's trip."""
    return _disputed(
        w,
        {"lines": [w.line(w.big, 5), w.line(w.small, 2)], "empty_quantity": 3},
        {"lines": [w.line(w.big, 4), w.line(w.small, 2)], "confirmed_empty": 3},
    )


def admin_transfer_disputed_ten_litre_only(w):
    _disputed(w, {"lines": [w.line(w.small, 6)]}, {"lines": [w.line(w.small, 5)]})
    return Call("GET", f"{ADMIN}/bottles/transfers", w.admin, root="transfer")


def admin_transfer_disputed(w):
    _mixed_dispute(w)
    return Call("GET", f"{ADMIN}/bottles/transfers", w.admin, root="transfer")


def admin_session_open_mixed(w):
    """The trip drawer's answer for Aziz's open trip (19 L and 10 L lines, empties collected) with the disputed send
    of `admin_transfer_disputed` under `transfers_out`."""
    sender = _mixed_dispute(w)
    return Call("GET", f"{ADMIN}/bottles/sessions/{{session}}", w.admin, ids={"session": sender.id}, root="session")


def push_transfer_received(w):
    _aziz_loaded(w)
    body = {"receiver_driver_id": w.ahmad.id, "lines": [w.line(w.big, 5), w.line(w.small, 2)], "empty_quantity": 3}

    def published(_answer, pushed):
        [(telegram_id, event, payload)] = pushed
        return {"telegram_id": telegram_id, "event": event, "payload": payload}

    return Call("POST", f"{STAFF}/transfers", w.staff(w.aziz), body, root="transfer", after=published)


def confirm_answer_disputed(w):
    _aziz_loaded(w)
    trip(w.db, w.ahmad, bottles=2)
    transfer_id = w.send(w.aziz, w.ahmad, {"lines": [w.line(w.big, 5)], "empty_quantity": 3})
    body = {"lines": [w.line(w.big, 4)], "confirmed_empty": 3}
    return Call(
        "POST", f"{STAFF}/transfers/{{transfer}}/confirm", w.staff(w.ahmad), body,
        ids={"transfer": transfer_id}, root="transfer",
    )


def capacity_refusal_nineteen(w):
    strict(w.app, w.monkeypatch, True)
    trip(w.db, w.aziz, bottles=2)
    order = order_with_lines(w.db, w.customer, [(w.big, 3)])
    delivery = delivery_for(w.db, order, None, DeliveryStatus.SCHEDULED)
    return Call(
        "POST", f"{API}/staff/delivery/accept/{{delivery}}", w.staff(w.aziz), ids={"delivery": delivery.id},
    )


def admin_sessions_page(w):
    """Aziz's finished trips (mixed, 19 L alone, 10 L only, and a swap: 2 full missing, 2 empties too many) and an open one."""
    trip(w.db, w.aziz, bottles=40, units={w.small.id: 12}, collected=18)
    w.close(w.aziz, {"lines": [w.line(w.big, 55), w.line(w.small, 11)]})
    trip(w.db, w.aziz, bottles=40, collected=18)
    w.close(w.aziz, {"lines": [w.line(w.big, 27)]})
    trip(w.db, w.aziz, units={w.small.id: 6})
    w.close(w.aziz, {"lines": [w.line(w.small, 6)]})
    trip(w.db, w.aziz, bottles=10, collected=5)
    w.close(w.aziz, {"lines": [w.line(w.big, 13)]})
    trip(w.db, w.ahmad, bottles=20, units={w.small.id: 9}, collected=4)
    return Call("GET", f"{ADMIN}/bottles/sessions", w.admin, root="session")


def admin_sessions_page_ten_litre_only(w):
    """The Driver trips list with one open trip that carries 10 L alone (the force-close modal is filled from its row)."""
    trip(w.db, w.aziz, units={w.small.id: 12})
    return Call("GET", f"{ADMIN}/bottles/sessions", w.admin, root="session")


def _no_returnable_product(w):
    """The office turns the one returnable product off: no product names the trip's returnable line any more, so the
    line keeps its bottle tallies with no product id and the generic name (`returnable_line_head`)."""
    w.big.tracks_returnable_bottles = False
    w.big.returnable_bottles_per_unit = 0
    w.db.session.commit()


def admin_sessions_page_no_returnable_product(w):
    """The Driver trips list after the returnable product was turned off: a finished 19 L + 10 L trip, whose returnable
    line has no product id and is named generically."""
    trip(w.db, w.aziz, bottles=10, units={w.small.id: 6}, collected=5)
    w.close(w.aziz, {"lines": [w.line(w.big, 15), w.line(w.small, 6)]})
    _no_returnable_product(w)
    return Call("GET", f"{ADMIN}/bottles/sessions", w.admin, root="session")


def admin_transfer_disputed_no_returnable_product(w):
    """`admin_transfer_disputed`'s send read after the returnable product was turned off: its full line, empties
    nested, has no product id (Resolve keeps the old body) and the generic name."""
    _mixed_dispute(w)
    _no_returnable_product(w)
    return Call("GET", f"{ADMIN}/bottles/transfers", w.admin, root="transfer")


def _product_row(w, product):
    return lambda data: next(item for item in data["items"] if item["id"] == product.id)


def admin_product_returnable(w):
    return Call("GET", f"{ADMIN}/products", w.admin, root="product", pick=_product_row(w, w.big))


def admin_product_one_way(w):
    return Call("GET", f"{ADMIN}/products", w.admin, root="product", pick=_product_row(w, w.small))


def order_edit_preview_trip(w):
    from datetime import UTC, datetime, timedelta

    from business_app.models.bottle import DriverBottleSessionUnit
    from shared.enums import OrderStatus

    s = trip(w.db, w.aziz, bottles=10, units={w.small.id: 12})
    for line in DriverBottleSessionUnit.query.filter_by(session_id=s.id):
        line.created_at = datetime.now(UTC) - timedelta(hours=2)
    order = order_with_lines(w.db, w.customer, [(w.big, 3), (w.small, 2)], status=OrderStatus.DELIVERED)
    delivered = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    delivery = delivery_for(w.db, order, w.aziz, DeliveryStatus.DELIVERED)
    delivery.delivered_at = delivery.actual_delivery_time = delivered
    w.db.session.commit()
    bind(w.db, s, order, w.aziz)
    quantities = {w.big.id: 5, w.small.id: 1}
    body = {
        "items": [
            {"orderItemId": i.id, "productId": i.product_id, "quantity": quantities.get(i.product_id, i.quantity)}
            for i in order.order_items
        ],
        "reason": "Customer changed the order at the door",
    }
    return Call("POST", f"{ADMIN}/orders/{{order}}/edit-preview", w.admin, body, ids={"order": order.id}, root="order")


CASES: Dict[str, Callable[[World], Call]] = {
    fn.__name__: fn
    for fn in (
        load_screen_free,
        load_screen_already_open,
        load_screen_co_driver,
        load_screen_free_with_van,
        load_screen_busy_van,
        load_screen_handover,
        load_screen_two_vans,
        open_answer_mixed,
        open_answer_on_van,
        open_answer_on_van_empty,
        open_answer_handover,
        open_refused_vehicle_busy,
        open_refused_handover_count_changed,
        join_request_on_van,
        open_refused_empty,
        open_refused_not_counted,
        session_open_mixed,
        session_open_ten_litre_only,
        session_open_nineteen_only,
        session_open_ten_litre_with_empties,
        session_open_delivered_only,
        session_closed_mixed,
        close_answer_mixed,
        close_refused_incomplete,
        membership_mixed,
        transfer_send_answer,
        transfer_refused_full_cap,
        transfers_pending_mixed,
        transfers_pending_ten_litre_only,
        transfer_pending_empties_only,
        driver_hub_owner,
        driver_hub_owner_nothing_to_hand,
        driver_hub_co_driver,
        driver_hub_none,
        driver_hub_none_joinable,
        driver_hub_owner_crew_stock_under_way,
        driver_hub_stock_give_incoming,
        joinable_on_van,
        admin_transfer_disputed_ten_litre_only,
        push_transfer_received,
        confirm_answer_disputed,
        capacity_refusal_nineteen,
        admin_sessions_page,
        admin_sessions_page_ten_litre_only,
        admin_sessions_page_no_returnable_product,
        admin_transfer_disputed_no_returnable_product,
        admin_session_open_mixed,
        admin_transfer_disputed,
        admin_product_returnable,
        admin_product_one_way,
        order_edit_preview_trip,
    )
}

EXPECTED_STATUS = {
    "open_answer_mixed": 201,
    "open_answer_on_van": 201,
    "open_answer_on_van_empty": 201,
    "open_answer_handover": 201,
    "open_refused_vehicle_busy": 409,
    "open_refused_handover_count_changed": 409,
    "open_refused_empty": 400,
    "open_refused_not_counted": 400,
    "close_refused_incomplete": 400,
    "transfer_send_answer": 201,
    "transfer_refused_full_cap": 400,
    "push_transfer_received": 201,
    "capacity_refusal_nineteen": 400,
}


@pytest.fixture
def world(client, db, app, monkeypatch, enqueued, slack, admin_claim_headers, sample_category, sample_user):  # noqa: F811
    return World(client, db, app, monkeypatch, enqueued, admin_claim_headers, sample_category, sample_user)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_fixture_is_what_the_endpoint_answers(world, case):
    recorded = {"case": case, **world.record(CASES[case](world))}
    path = FIXTURES / f"{case}.json"

    assert recorded["status"] == EXPECTED_STATUS.get(case, 200), json.dumps(recorded["response"], indent=1)
    if UPDATE:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(recorded, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert path.exists(), f"{path} is missing: run with UPDATE_TRIP_LINES_FIXTURES=1"
    saved = json.loads(path.read_text("utf-8"))
    assert saved["status"] == recorded["status"]
    assert saved["request"] == json.loads(json.dumps(recorded["request"])), f"{path.name} is stale (request)"
    assert saved["response"] == json.loads(json.dumps(recorded["response"])), (
        f"{path.name} is stale: regenerate it with UPDATE_TRIP_LINES_FIXTURES=1 and re-run the suites"
    )
    assert saved["case"] == case


def test_every_case_has_a_fixture_and_nothing_else_is_there():
    assert {p.stem for p in FIXTURES.glob("*.json")} == set(CASES) if FIXTURES.exists() else not UPDATE
