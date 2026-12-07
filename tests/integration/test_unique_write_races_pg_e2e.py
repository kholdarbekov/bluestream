"""REAL POSTGRES: a raced unique write answers 409 "already changed", never a 500 (owner decisions 2026-12-04, O11).

Two admins saving one van name or plate at once, and one Receive dialog key posted for two products. The check before
the write (`vehicle_service._refuse_taken`, `StockLedger.move`'s replay read) reads what is committed, so both sides
can pass it; the unique index is the last line, and its violation is mapped by its constraint name
(`business_app.utils.integrity.violated_constraint`) to the code the check itself gives:

* `uq_vehicles_name` -> 409 `VEHICLE_NAME_TAKEN`, `uq_vehicles_plate_number` -> 409 `VEHICLE_PLATE_TAKEN` (a raced
  create says PLATE for a plate clash, not NAME);
* `uq_stock_movements_idempotency_key` -> 409 `STOCK_ACTION_BLOCKED` `idempotency_key_reused`.

Each race covers both interleavings, through the admin page's own routes and bodies, on threads with their own app
context, session and connection (two gunicorn workers):

* `held`: the late side is held right after its check passed; the other side commits; the late side then writes and
  meets the committed entry at once. Nothing is locked between them (that is the race), so `double_tap`, which proves
  a lock wait, does not fit the vans; the vans' hold is the test's own events around `start_thread`. The receipt's
  hold is `double_tap` at `StockLedger.move`: the first has written the key, the second passed its replay read and
  waits on the first's index entry.
* `holder`: another connection holds the unique entry uncommitted; the route passes its check, waits on the index
  entry (`await_a_lock_waiter`), and the holder commits.

Every test asserts the late side's exact code, the one row that carries the name, plate or key, and (the
`no_new_deadlocks` fixture) no 40P01.
"""

import threading
import uuid

import pytest
from sqlalchemy import text

from business_app.models.van_stock import StockMovement
from business_app.models.vehicle import Vehicle
from business_app.services import vehicle_service
from business_app.services.van_stock.ledger import StockBalances, StockLedger
from shared.enums import StockMovementType, StockPlace, UserRole, UserType
from tests.integration._van_stock_helpers import RECEIPTS, make_accessory, make_van
from tests.integration.pg_race_harness import (
    LOCK_WAIT_BOUND_S,
    admin_bearer,
    await_a_lock_waiter,
    double_tap,
    finish,
    make_user,
    start_thread,
)

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

VANS = "/api/v1/admin/vehicles"
VAN = VANS + "/{}"
SHAPES = ["held", "holder"]


def _admin(pg_db):
    return admin_bearer(make_user(pg_db, "+998901280001", role=UserRole.ADMIN, user_type=UserType.STAFF))


def _saves(van_id, headers, body):
    """The vans list's Edit dialog saved: `PUT /admin/vehicles/<id>` with the fields it changed."""
    return lambda client: client.put(VAN.format(van_id), json=body, headers=headers)


def _creates(headers, body):
    """The vans list's Add van dialog saved."""
    return lambda client: client.post(VANS, json=body, headers=headers)


def _held_after_the_check(pg_app, monkeypatch, *, late, other):
    """`late` runs until its `_refuse_taken` has passed and holds there; `other` runs to its end (committed); then
    `late` goes on and writes. Returns `(late, other)` as `(status, body)`."""
    passed, release = threading.Event(), threading.Event()
    original = vehicle_service._refuse_taken

    def held(*args, **kwargs):
        original(*args, **kwargs)
        if threading.current_thread().name == "late" and not passed.is_set():
            passed.set()
            assert release.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the late side"

    monkeypatch.setattr(vehicle_service, "_refuse_taken", held)
    answers, errors = {}, []
    late_thread = start_thread("late", pg_app, late, answers, errors, finally_set=passed)
    other_thread = start_thread("other", pg_app, other, answers, errors)
    late_thread.start()
    try:
        assert passed.wait(timeout=LOCK_WAIT_BOUND_S), "the late side never passed its check"
        assert errors == [], errors
        other_thread.start()
        finish(other_thread)
        assert late_thread.is_alive(), "the late side finished while it was held"
    finally:
        release.set()
        finish(late_thread, *([other_thread] if other_thread.ident else []))
    assert errors == [], errors
    return answers["late"], answers["other"]


def _behind_a_holder(pg_app, pg_db, statement, params, route):
    """Another connection runs `statement` (it takes a unique entry) and stays open; `route` passes its check, waits
    on that entry, and the holder commits. Returns the route's `(status, body)`."""
    answers, errors = {}, []
    connection = pg_db.engine.connect()
    try:
        connection.execute(text(statement), params)
        thread = start_thread("route", pg_app, route, answers, errors)
        thread.start()
        try:
            assert await_a_lock_waiter(pg_db), "the route did not wait on the held unique entry"
            assert thread.is_alive(), "the route finished while the holder held the entry"
        finally:
            connection.commit()
            finish(thread)
    finally:
        connection.close()
    assert errors == [], errors
    return answers["route"]


def _vans(pg_db):
    pg_db.session.expire_all()
    return {van.id: (van.name, van.plate_number) for van in Vehicle.query.order_by(Vehicle.id)}


# --------------------------------------------------------------------------- #
# Vans: one name, one plate
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("shape", SHAPES)
def test_a_raced_rename_to_one_name_answers_409(pg_app, pg_db, monkeypatch, shape):
    headers = _admin(pg_db)
    van_1, van_2 = make_van(pg_db, "Labo 1", "01A111AA").id, make_van(pg_db, "Damas", "01B222BB").id
    renames_van_1 = _saves(van_1, headers, {"name": "Labo 2"})

    if shape == "held":
        (late_status, late_body), (other_status, other_body) = _held_after_the_check(
            pg_app, monkeypatch, late=renames_van_1, other=_saves(van_2, headers, {"name": "Labo 2"})
        )
        assert other_status == 200, other_body
        assert other_body["data"]["name"] == "Labo 2"
    else:
        late_status, late_body = _behind_a_holder(
            pg_app, pg_db, "UPDATE vehicles SET name = 'Labo 2' WHERE id = :id", {"id": van_2}, renames_van_1
        )

    assert late_status == 409, late_body
    assert late_body["error_code"] == "VEHICLE_NAME_TAKEN"
    assert _vans(pg_db) == {van_1: ("Labo 1", "01A111AA"), van_2: ("Labo 2", "01B222BB")}


@pytest.mark.parametrize("shape", SHAPES)
def test_a_raced_plate_clash_answers_409_plate_taken(pg_app, pg_db, monkeypatch, shape):
    headers = _admin(pg_db)
    van_1, van_2 = make_van(pg_db, "Labo", "01A111AA").id, make_van(pg_db, "Damas", "01B222BB").id
    replates_van_1 = _saves(van_1, headers, {"plate_number": "01C333CC"})

    if shape == "held":
        (late_status, late_body), (other_status, other_body) = _held_after_the_check(
            pg_app, monkeypatch, late=replates_van_1, other=_saves(van_2, headers, {"plate_number": "01C333CC"})
        )
        assert other_status == 200, other_body
        assert other_body["data"]["plate_number"] == "01C333CC"
    else:
        late_status, late_body = _behind_a_holder(
            pg_app,
            pg_db,
            "UPDATE vehicles SET plate_number = '01C333CC' WHERE id = :id",
            {"id": van_2},
            replates_van_1,
        )

    assert late_status == 409, late_body
    assert late_body["error_code"] == "VEHICLE_PLATE_TAKEN"
    assert _vans(pg_db) == {van_1: ("Labo", "01A111AA"), van_2: ("Damas", "01C333CC")}


@pytest.mark.parametrize("shape", SHAPES)
def test_creating_a_van_with_a_taken_plate_names_the_plate(pg_app, pg_db, monkeypatch, shape):
    """A raced create whose plate another van took answers PLATE, not NAME (its name is free)."""
    headers = _admin(pg_db)
    van_2 = make_van(pg_db, "Damas", "01B222BB").id
    creates_nexia = _creates(headers, {"name": "Nexia", "plate_number": "01C333CC"})

    if shape == "held":
        (late_status, late_body), (other_status, other_body) = _held_after_the_check(
            pg_app, monkeypatch, late=creates_nexia, other=_saves(van_2, headers, {"plate_number": "01C333CC"})
        )
        assert other_status == 200, other_body
    else:
        late_status, late_body = _behind_a_holder(
            pg_app,
            pg_db,
            "UPDATE vehicles SET plate_number = '01C333CC' WHERE id = :id",
            {"id": van_2},
            creates_nexia,
        )

    assert late_status == 409, late_body
    assert late_body["error_code"] == "VEHICLE_PLATE_TAKEN"
    assert _vans(pg_db) == {van_2: ("Damas", "01C333CC")}


def test_renaming_a_van_to_its_own_name_is_ok(pg_app, pg_db):
    """Review Focus 4: a van saved with its own name and plate is no clash, on the real unique indexes."""
    headers = _admin(pg_db)
    van = make_van(pg_db, "Labo", "01A111AA").id
    make_van(pg_db, "Damas", "01B222BB")

    response = pg_app.test_client().put(
        VAN.format(van), json={"name": "Labo", "plate_number": "01A111AA"}, headers=headers
    )

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"] == {
        "id": van,
        "name": "Labo",
        "plate_number": "01A111AA",
        "is_active": True,
        "deactivate_block_code": None,
    }


# --------------------------------------------------------------------------- #
# Receive: one dialog key, two products
# --------------------------------------------------------------------------- #


def _receives(headers, product_id, key):
    """The Van stock page's Receive dialog saved, with the dialog's own key."""
    return lambda client: client.post(
        RECEIPTS,
        json={"product_id": product_id, "quantity": 3, "reason": "supplier", "note": "", "idempotency_key": key},
        headers=headers,
    )


@pytest.mark.parametrize("shape", SHAPES)
def test_one_page_key_on_two_products_answers_409(pg_app, pg_db, monkeypatch, shape):
    headers = _admin(pg_db)
    pump = make_accessory(pg_db, name="Qo'l nasosi").id
    handle = make_accessory(pg_db, name="Dasta").id
    key = uuid.uuid4().hex

    if shape == "held":
        (first_status, first_body), (late_status, late_body) = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            held_method="move",
            first_tap=_receives(headers, pump, key),
            second_tap=_receives(headers, handle, key),
            owner=StockLedger,
        )
        assert first_status == 201, first_body
    else:
        late_status, late_body = _behind_a_holder(
            pg_app,
            pg_db,
            "INSERT INTO stock_movements (product_id, quantity, movement_type, from_place, to_place, flagged_self, "
            "idempotency_key, occurred_at, created_at) "
            "VALUES (:product, 3, :type, :source, :target, false, :key, now(), now())",
            {
                "product": pump,
                "type": StockMovementType.RECEIPT.value,
                "source": StockPlace.OUTSIDE.value,
                "target": StockPlace.WAREHOUSE.value,
                "key": f"receipt:{key}",
            },
            _receives(headers, handle, key),
        )

    assert late_status == 409, late_body
    assert (late_body["error_code"], late_body["details"]) == (
        "STOCK_ACTION_BLOCKED",
        {"block_code": "idempotency_key_reused"},
    )
    pg_db.session.expire_all()
    keyed = StockMovement.query.filter_by(idempotency_key=f"receipt:{key}").all()
    assert [(m.product_id, m.quantity) for m in keyed] == [(pump, 3)]
    assert StockBalances.on_hand([handle])[handle] == 0
