"""REAL POSTGRES: a driver leaves the staff while a try-out task is on its way to him (spec 2026-12-16
remove-from-staff §6.4).

No write of a try-out task locked the driver it named, so a removal and that write never saw each other. Every one of
them now takes his DeliveryPerson row FOR KEY SHARE (his users row when he has no delivery profile) after the try-out's
row, and asks whether he may still drive:

* His own Accept asks again after its lock and answers what the staff-bot door answers: STAFF_NO_ROLE.
* The office naming him (Assign, a new task, a new try-out, the edit form) reads STAFF_DRIVER_NOT_FOUND.
* His late Handed over or Pickup still goes through, because the bottles really moved. The tap puts nobody on the task:
  what is left to collect goes to the pool.
* Completing a hand-off locks the try-out's product rows before the driver's row, as a trip open does with the
  accessories. The other order deadlocks with the open.

The removal and the race helpers are `staff_departure_races`, the harness is `pg_race_harness.double_tap`. Try-outs
are set up through `TryoutService.create_tryout` (setup only). Celery publishing (`enqueued`) is the only thing faked.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_departure_tryout_races_pg_e2e.py
"""

import re
import threading
from contextlib import contextmanager

import pytest
from sqlalchemy import event

from business_app.models.bottle import DriverBottleSession
from business_app.models.product import Product
from business_app.models.tryout import ProductTryout, TryoutTask
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.inventory_service import InventoryService
from business_app.services.tryout_service import TryoutService
from shared.enums import ProductCategoryKind, TryoutTaskStatus, TryoutTaskType, UserRole, UserType
from tests.integration._van_stock_helpers import make_accessory, make_van
from tests.integration.pg_race_harness import admin_bearer, bearer, double_tap, make_user, tables_waited_on
from tests.integration.staff_departure_races import ahead_of_a_removal, behind_a_removal, make_kamol
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.test_van_stock_races_pg_e2e import _opens_on
from tests.integration.trip_unit_builders import nineteen, trip_category, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

ACCEPT = "/api/v1/staff/tryout-tasks/{}/accept"
HANDOFF = "/api/v1/staff/tryout-tasks/{}/complete-handoff"
PICKUP = "/api/v1/staff/tryout-tasks/{}/record-pickup"
STAFF_TRYOUTS = "/api/v1/staff/tryouts"
ADMIN_TRYOUTS = "/api/v1/admin/tryouts"
ADMIN_ASSIGN = "/api/v1/admin/tryout-tasks/{}/assign"

OPEN, ASSIGNED, COMPLETED = TryoutTaskStatus.OPEN, TryoutTaskStatus.ASSIGNED, TryoutTaskStatus.COMPLETED
THE_HANDOFF, THE_PICKUP = TryoutTaskType.HANDOFF, TryoutTaskType.PICKUP


def _admin(pg_db):
    return make_user(pg_db, "+998901255601", role=UserRole.ADMIN, user_type=UserType.STAFF)


def _form(product_id, quantity=1, **fields):
    """The Try-outs page's form (`normalizeTryoutFormValues`) for one product."""
    return {
        "trial_contact": {"first_name": "Trial", "phone": "+998901255602", "preferred_language": "uz"},
        "address": {
            "label": "Try-out",
            "full_address": "3 Departure Street, Tashkent",
            "city": "Tashkent",
            "latitude": 41.3113,
            "longitude": 69.2799,
            "is_default": True,
        },
        "items": [{"product_id": product_id, "quantity": quantity}],
        "complete_handoff": False,
        **fields,
    }


def _a_tryout(admin, product_id, quantity=1, **fields):
    """A try-out the office made, its one task in the pool unless `fields` say otherwise: `(try-out id, task id)`,
    the task being the one still to do."""
    tryout = TryoutService.create_tryout(_form(product_id, quantity, **fields), admin.id)
    (task,) = [task for task in tryout.tasks if task.status in TryoutService.OPEN_TASK_STATUSES]
    return tryout.id, task.id


def _tasks(tryout_id):
    """`{task type: (status, driver)}` of a try-out."""
    tasks = TryoutTask.query.filter_by(tryout_id=tryout_id).all()
    assert len({task.task_type for task in tasks}) == len(tasks)
    return {task.task_type: (task.status, task.assigned_driver_user_id) for task in tasks}


@contextmanager
def _row_locks_of(pg_db, thread_name):
    """The tables whose rows the thread locks, in the order its statements ask for them."""
    asked = []

    def note(_connection, _cursor, statement, _parameters, _context, _executemany):
        if threading.current_thread().name != thread_name:
            return
        found = re.search(r"\bFROM (\w+)\b.*\bFOR (?:NO KEY UPDATE|UPDATE|KEY SHARE|SHARE)\b", statement, re.DOTALL)
        if found:
            asked.append(found.group(1))

    engine = pg_db.engine
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield asked
    finally:
        event.remove(engine, "before_cursor_execute", note)


def _assert_products_before_the_driver(asked):
    assert "products" in asked and "delivery_persons" in asked, asked
    assert asked.index("products") < asked.index("delivery_persons"), asked


# --------------------------------------------------------------------------- #
# His own Accept
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["removal", "accept"])
@pytest.mark.parametrize("profile", ["profile", "no_profile"])
def test_an_accept_and_a_removal(pg_app, pg_db, monkeypatch, enqueued, profile, first):  # noqa: F811
    """Kamol taps Accept on a pool hand-off while the office removes him. Behind the removal his tap passed the staff
    door before it waited, so it asks again and gets the door's answer. Ahead of it, the removal gives way."""
    admin = _admin(pg_db)
    kamol, his_table = make_kamol(pg_db, profile)
    kamol_id, headers = kamol.id, bearer(kamol)
    tryout_id, task_id = _a_tryout(admin, nineteen(pg_db, trip_category(pg_db)).id)

    def accepts(client):
        """What the staff bot sends for Accept."""
        return client.post(ACCEPT.format(task_id), json={}, headers=headers)

    if first == "removal":
        (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, accepts)
        assert (status, body.get("error_code")) == (403, "STAFF_NO_ROLE"), body
        assert _tasks(tryout_id) == {THE_HANDOFF: (OPEN, None)}
        assert waited_on == [his_table]
    else:
        status, body = ahead_of_a_removal(
            pg_app,
            pg_db,
            monkeypatch,
            admin,
            kamol_id,
            accepts,
            owner=BottleTrackingService,
            held_method="_lock_delivery_persons",
        )
        assert status == 200, body
        assert _tasks(tryout_id) == {THE_HANDOFF: (ASSIGNED, kamol_id)}


# --------------------------------------------------------------------------- #
# The office names him
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("write", ["assign", "create_task", "create_tryout", "update"])
def test_an_office_write_naming_a_driver_behind_his_removal(pg_app, pg_db, monkeypatch, enqueued, write):  # noqa: F811
    """The office picked Kamol while he was still listed. Behind his removal each of its four writes reads him gone,
    and leaves nothing behind."""
    kamol_id = trip_driver(pg_db, "Kamol", telegram_id="900005611").id
    water_id = nineteen(pg_db, trip_category(pg_db)).id
    admin = _admin(pg_db)
    headers = admin_bearer(admin)
    if write != "create_tryout":
        tryout_id, task_id = _a_tryout(admin, water_id)

    def writes(client):
        """What the Try-outs page sends (`tryoutService`)."""
        if write == "assign":
            body = {"assigned_driver_user_id": kamol_id}
            return client.put(ADMIN_ASSIGN.format(task_id), json=body, headers=headers)
        if write == "create_task":
            body = {"task_type": "pickup", "assigned_driver_user_id": kamol_id}
            return client.post(f"{ADMIN_TRYOUTS}/{tryout_id}/tasks", json=body, headers=headers)
        form = _form(water_id, assigned_driver_user_id=kamol_id)
        if write == "create_tryout":
            return client.post(ADMIN_TRYOUTS, json=form, headers=headers)
        return client.put(f"{ADMIN_TRYOUTS}/{tryout_id}", json={**form, "notes": "Call first"}, headers=headers)

    (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, writes)

    assert (status, body.get("error_code")) == (404, "STAFF_DRIVER_NOT_FOUND"), body
    if write == "create_tryout":
        assert (ProductTryout.query.count(), TryoutTask.query.count()) == (0, 0)
    else:
        assert _tasks(tryout_id) == {THE_HANDOFF: (OPEN, None)}
        assert pg_db.session.get(ProductTryout, tryout_id).notes is None
    assert waited_on == ["delivery_persons"]


# --------------------------------------------------------------------------- #
# His late Handed over and Pickup
# --------------------------------------------------------------------------- #


def test_a_handoff_completed_behind_his_own_removal_leaves_the_pickup_in_the_pool(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811
):
    """Kamol left one 18.9 L at the door and taps Handed over on the pool task while the office removes him. The bottle
    is there, so the tap is booked; the pickup it creates must wait for a driver who still works here."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005621")
    kamol_id, headers = kamol.id, bearer(kamol)
    water_id = nineteen(pg_db, trip_category(pg_db)).id
    admin = _admin(pg_db)
    tryout_id, task_id = _a_tryout(admin, water_id)
    stock_before = pg_db.session.get(Product, water_id).stock_quantity

    def hands_over(client):
        """What the staff bot sends for Handed over (`StaffAPIClient.complete_tryout_handoff`)."""
        return client.post(HANDOFF.format(task_id), json={}, headers=headers)

    (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, hands_over)

    assert status == 200, body
    assert _tasks(tryout_id) == {THE_HANDOFF: (COMPLETED, None), THE_PICKUP: (OPEN, None)}
    assert pg_db.session.get(Product, water_id).stock_quantity == stock_before - 1
    assert waited_on == ["delivery_persons"]


def test_a_part_pickup_behind_his_own_removal_leaves_the_rest_in_the_pool(
    pg_app, pg_db, monkeypatch, enqueued  # noqa: F811
):
    """Kamol collected 1 of the 2 bottles of a pool pickup while the office removes him. The bottle is booked; the task
    stays `open`, where another driver sees it. `assigned` to nobody would name a driver it does not have."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005631")
    kamol_id, headers = kamol.id, bearer(kamol)
    water_id = nineteen(pg_db, trip_category(pg_db)).id
    admin = _admin(pg_db)
    tryout_id, task_id = _a_tryout(admin, water_id, quantity=2, complete_handoff=True)
    assert _tasks(tryout_id)[THE_PICKUP] == (OPEN, None)

    def collects_one(client):
        """What the staff bot sends for a pickup (`StaffAPIClient.record_tryout_pickup`)."""
        body = {"pickups": [{"product_id": water_id, "units": 1}]}
        return client.post(PICKUP.format(task_id), json=body, headers=headers)

    (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, collects_one)

    assert status == 200, body
    assert body["data"]["tryout"]["outstanding_bottles_total"] == 1.0
    assert _tasks(tryout_id)[THE_PICKUP] == (OPEN, None)
    assert waited_on == ["delivery_persons"]


# --------------------------------------------------------------------------- #
# The products come before the driver
# --------------------------------------------------------------------------- #


def _a_tryout_pump(pg_db):
    """SETUP ONLY: a pump that became an accessory after its try-out was made (the item check refuses an accessory).
    Returns its hand-off task's id, the task in the pool."""
    pump = make_accessory(pg_db, tryout=True)
    pump.category.kind = ProductCategoryKind.WATER.value
    pg_db.session.commit()
    _tryout_id, task_id = _a_tryout(_admin(pg_db), pump.id)
    pump.category.kind = ProductCategoryKind.ACCESSORY.value
    pg_db.session.commit()
    return task_id


@pytest.mark.parametrize("first", ["handoff", "open"])
def test_a_handoff_of_an_accessory_and_a_trip_open_do_not_deadlock(
    pg_app, pg_db, monkeypatch, enqueued, first  # noqa: F811
):
    """Kamol taps Load on a van and Handed over on a pool hand-off of a pump, at once. The open takes every accessory's
    product row, then his DeliveryPerson row FOR UPDATE. The hand-off falls back to him as the driver, so it takes
    both rows too, and must take them in that order."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005641")
    kamol_id, headers = kamol.id, bearer(kamol)
    task_id = _a_tryout_pump(pg_db)
    waited_on = []
    taps = {
        "handoff": lambda client: client.post(HANDOFF.format(task_id), json={}, headers=headers),
        "open": _opens_on(kamol, make_van(pg_db).id),
    }
    second = "open" if first == "handoff" else "handoff"

    with _row_locks_of(pg_db, "first" if first == "handoff" else "second") as asked:
        answers = dict(
            zip(
                (first, second),
                double_tap(
                    pg_app,
                    pg_db,
                    monkeypatch,
                    owner=InventoryService,
                    held_method="lock_product_rows",
                    first_tap=taps[first],
                    second_tap=taps[second],
                    on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
                ),
            )
        )

    assert waited_on == [["products"]]
    assert answers["handoff"][0] == 200, answers["handoff"][1]
    assert answers["open"][0] == 201, answers["open"][1]
    pg_db.session.expire_all()
    handoff = pg_db.session.get(TryoutTask, task_id)
    assert (handoff.status, handoff.assigned_driver_user_id) == (COMPLETED, kamol_id)
    assert DriverBottleSession.query.filter_by(driver_user_id=kamol_id).count() == 1
    _assert_products_before_the_driver(asked)


@pytest.mark.parametrize("door", ["staff_create", "office_create", "office_edit"])
def test_every_other_way_to_complete_a_handoff_locks_the_products_first(pg_app, pg_db, enqueued, door):  # noqa: F811
    """A try-out made as already handed over (the driver's own, or the office's naming him) and an edit that completes
    the hand-off and names him book the same rows, so they take them in the same order."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005651")
    kamol_id = kamol.id
    water_id = nineteen(pg_db, trip_category(pg_db)).id
    admin = _admin(pg_db)
    form = _form(water_id, complete_handoff=True, assigned_driver_user_id=kamol_id)
    method, url, body, headers = "POST", ADMIN_TRYOUTS, form, admin_bearer(admin)
    if door == "staff_create":
        # The staff bot names no driver and no hand-off: the route and the service add both.
        url, headers = STAFF_TRYOUTS, bearer(kamol)
        body = {key: form[key] for key in ("trial_contact", "address", "items")}
    elif door == "office_edit":
        tryout_id, _task_id = _a_tryout(admin, water_id)
        method, url = "PUT", f"{ADMIN_TRYOUTS}/{tryout_id}"

    with _row_locks_of(pg_db, threading.current_thread().name) as asked:
        response = pg_app.test_client().open(url, method=method, json=body, headers=headers)

    assert response.status_code == (200 if door == "office_edit" else 201), response.get_json()
    pg_db.session.expire_all()
    assert _tasks(response.get_json()["data"]["tryout"]["id"]) == {
        THE_HANDOFF: (COMPLETED, kamol_id),
        THE_PICKUP: (ASSIGNED, kamol_id),
    }
    _assert_products_before_the_driver(asked)
