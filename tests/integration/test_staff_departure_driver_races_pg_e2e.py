"""REAL POSTGRES: a driver leaves the staff while someone gives him work (spec 2026-12-16 remove-from-staff).

Each request below decided "he is a driver" before it waited, or never asked. The removal (its route; or
`staff_departure_races.StandInRemoval` where he is on a trip, which the removal refuses: the accessory product rows,
then his DeliveryPerson row FOR UPDATE, or his users row when he has no delivery profile, then his users row) and every
way to give him something now queue on one row, and whoever comes second reads what the first committed:

* An assignment (auto-assign, the office's Assign) re-reads his profile under its lock: STAFF_DRIVER_NOT_FOUND.
* His own trip open asks again after its lock and answers what the staff-bot door answers: STAFF_NO_ROLE.
* A join (the owner's Approve or Invite) asks again after its lock: the owner reads BOTTLE_JOIN_REQUEST_STALE, never a
  STAFF_ACCOUNT_* code, which the staff bot would take for the owner's own refusal.
* A bottle send takes the receiver's row FOR KEY SHARE before the sender's trip: BOTTLE_TRANSFER_RECEIVER_INVALID.
* A van-stock send and a load already wait on the accessory product rows. The send also refuses a co-driver who is no
  longer an active driver: `receiver_no_vehicle`. The load finds nobody answering for the van: `no_driver`.

"Removal first" records the tables the second request is seen waiting on. "Removal second" proves the removal never
waits: it gives way with 409 STAFF_DEPARTURE_BUSY and the request finishes as if alone. The harness is the one of
test_bottle_transfer_races_pg_e2e.py: forced interleavings, one thread, app context, session and connection per side,
bounded waits, and no deadlock detected in the test's database (`no_new_deadlocks`). Celery publishing (`enqueued`)
is the only thing faked.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_departure_driver_races_pg_e2e.py
"""

from types import SimpleNamespace

import pytest

from business_app.models.bottle import DriverBottleSession, DriverBottleTransfer, DriverSessionMembership
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.van_stock import StockLoad, StockTransfer
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.staff_service import StaffService
from business_app.tasks.delivery_tasks import auto_assign_delivery_task
from business_app.utils.exceptions import ForbiddenError, NotFoundError
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverSessionMembershipStatus,
    UserRole,
    UserStatus,
    UserType,
)
from tests.integration._van_stock_helpers import make_accessory, make_van, put_on_van, ride_along, trip_on_van
from tests.integration.driver_counter_builders import admin_assigns, cash_stop
from tests.integration.pg_race_harness import bearer, double_tap, make_user, tables_waited_on
from tests.integration.staff_departure_races import (
    ahead_of_a_removal,
    behind_a_removal,
    behind_the_stand_in,
    make_kamol,
    office,
)
from tests.integration.test_bottle_transfer_races_pg_e2e import (
    APPROVE_JOIN,
    INVITE,
    OPEN_SESSION,
    TRANSFERS,
    _depot_anchor,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.test_van_stock_races_pg_e2e import (
    _blocked,
    _counts,
    _in_the_warehouse,
    _in_warehouse,
    _loads,
    _now,
    _office,
    _on_van,
    _sends,
)
from tests.integration.trip_unit_builders import nineteen, pushes, trip, trip_category, trip_customer, trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


# --------------------------------------------------------------------------- #
# An assignment
# --------------------------------------------------------------------------- #


def _a_pool_stop(pg_db):
    """Kamol, on shift with 10 full bottles on his trip, and a 2-bottle cash stop in the pool: `(driver id, delivery
    id)`."""
    driver = trip_driver(pg_db, "Kamol", telegram_id="900005001")
    trip(pg_db, driver, bottles=10)
    water = nineteen(pg_db, trip_category(pg_db))
    stop = cash_stop(pg_db, water, trip_customer(pg_db), None, bottles=2, status=DeliveryStatus.SCHEDULED)
    return driver.id, stop.id


def _held_by(pg_db, delivery_id):
    delivery = pg_db.session.get(Delivery, delivery_id)
    return delivery.status, delivery.delivery_person_id


def test_auto_assign_behind_a_removal_assigns_nobody(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """The task loads every driver on shift, picks Kamol and only then locks him: the lock hands back the rows the
    session already holds unless it re-reads them."""
    driver_id, delivery_id = _a_pool_stop(pg_db)

    def auto_assigns(_client):
        """The worker's run. A refusal leaves the task as the exception it retries with."""
        try:
            result = auto_assign_delivery_task.run(delivery_id)
        except NotFoundError as exc:
            body = {"error_code": exc.error_code}
            return SimpleNamespace(status_code=404, get_json=lambda: body)
        return SimpleNamespace(status_code=200, get_json=lambda: result)

    (status, body), waited_on = behind_the_stand_in(pg_app, pg_db, monkeypatch, driver_id, auto_assigns)

    assert waited_on == ["delivery_persons"]
    assert (status, body) == (404, {"error_code": "STAFF_DRIVER_NOT_FOUND"})
    assert _held_by(pg_db, delivery_id) == (DeliveryStatus.SCHEDULED, None)


def test_an_admin_assign_behind_a_removal_is_refused(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """The office's Assign never loads the driver before its lock, so it has always read him fresh: this pins it. The
    route answers every refusal of an assignment 400 with the code in `data`."""
    admin = make_user(pg_db, "+998901255009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    driver_id, delivery_id = _a_pool_stop(pg_db)

    (status, body), waited_on = behind_the_stand_in(
        pg_app, pg_db, monkeypatch, driver_id, admin_assigns(admin, delivery_id, driver_id)
    )

    assert waited_on == ["delivery_persons"]
    assert (status, body["data"]) == (400, {"error_code": "STAFF_DRIVER_NOT_FOUND"}), body
    assert _held_by(pg_db, delivery_id) == (DeliveryStatus.SCHEDULED, None)


# --------------------------------------------------------------------------- #
# His own trip open, and a join of another driver's trip
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("first", ["removal", "open"])
@pytest.mark.parametrize("profile", ["profile", "no_profile"])
def test_a_trip_open_and_a_removal(pg_app, pg_db, monkeypatch, enqueued, profile, first):  # noqa: F811
    """Kamol taps Load at the depot while the office removes him. Both lock his row first. Behind the removal his tap
    passed the staff door before it waited, so the open asks again and gives the door's answer; nothing of it stays,
    the depot anchor included. Ahead of it, the removal gives way."""
    admin = office(pg_db)
    kamol, his_table = make_kamol(pg_db, profile)
    kamol_id, headers = kamol.id, bearer(kamol)
    anchor_before = _depot_anchor(kamol_id) if profile == "profile" else None

    def opens(client):
        """What the staff bot sends for Kamol's Load."""
        return client.post(OPEN_SESSION, json={"bottles_loaded": 10}, headers=headers)

    if first == "removal":
        (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, kamol_id, opens)
        assert waited_on == [his_table]
    else:
        status, body = ahead_of_a_removal(
            pg_app,
            pg_db,
            monkeypatch,
            admin,
            kamol_id,
            opens,
            owner=BottleTrackingService,
            held_method="_lock_delivery_persons",
        )

    his_trips = [(t.status, t.bottles_loaded) for t in DriverBottleSession.query.filter_by(driver_user_id=kamol_id)]
    if first == "removal":
        assert (status, body.get("error_code")) == (403, "STAFF_NO_ROLE"), body
        assert his_trips == []
        if profile == "profile":
            assert _depot_anchor(kamol_id) == anchor_before
    else:
        assert status == 201, body
        assert his_trips == [(DriverBottleSessionStatus.OPEN, 10)]


@pytest.mark.parametrize(
    "banned, customer, code",
    [
        (True, True, "STAFF_ACCOUNT_INACTIVE"),
        (False, True, "STAFF_NO_ROLE"),
        (False, False, "STAFF_ACCOUNT_DEACTIVATED"),
    ],
)
def test_the_open_asks_again_in_the_staff_doors_words(pg_app, pg_db, banned, customer, code):
    """Kamol's delivery profile is off; he may also have lost the role, and his account be banned. Asked again after
    the lock (`assert_driver_still_active`), he gets what the door (`require_staff_roles`) answers a fresh tap: the same
    code, the same text, in the same order."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005103")
    kamol_id, headers = kamol.id, bearer(kamol)
    StaffService.assert_driver_still_active(kamol_id)
    DeliveryPerson.query.filter_by(user_id=kamol_id).one().is_active = False
    if banned:
        kamol.status = UserStatus.BANNED
    if customer:
        kamol.role, kamol.staff_roles = UserRole.CUSTOMER, []
    pg_db.session.commit()

    door = pg_app.test_client().post(OPEN_SESSION, json={"bottles_loaded": 10}, headers=headers)
    with pytest.raises(ForbiddenError) as refused:
        StaffService.assert_driver_still_active(kamol_id)

    body = door.get_json()
    assert (door.status_code, body["error_code"]) == (403, code), body
    assert (refused.value.error_code, refused.value.message) == (code, body["message"])


@pytest.mark.parametrize("answer", ["approve", "invite"])
@pytest.mark.parametrize("profile", ["profile", "no_profile"])
def test_a_join_and_a_removal(pg_app, pg_db, monkeypatch, enqueued, profile, answer):  # noqa: F811
    """Olim takes Kamol onto his trip (✅ on his request, or an invite) while the office removes Kamol. Olim reads that
    the request is no longer valid: a STAFF_ACCOUNT_* code here would read as a refusal of Olim's own account."""
    owner = trip_driver(pg_db, "Olim", telegram_id="900005102")
    owner_headers = bearer(owner)
    admin = office(pg_db)
    kamol, his_table = make_kamol(pg_db, profile)
    kamol_id = kamol.id
    trip_id = trip(pg_db, owner, bottles=40).id

    def approves(client):
        """What the staff bot sends when Olim taps Approve on Kamol's request."""
        return client.post(APPROVE_JOIN, json={"session_id": trip_id, "requester_id": kamol_id}, headers=owner_headers)

    def invites(client):
        """What the staff bot sends when Olim picks Kamol to invite."""
        return client.post(INVITE, json={"member_driver_id": kamol_id}, headers=owner_headers)

    (status, body), waited_on = behind_a_removal(
        pg_app, pg_db, monkeypatch, admin, kamol_id, {"approve": approves, "invite": invites}[answer]
    )

    assert waited_on == [his_table]
    assert (status, body.get("error_code")) == (409, "BOTTLE_JOIN_REQUEST_STALE"), body
    assert DriverSessionMembership.query.filter_by(status=DriverSessionMembershipStatus.ACTIVE).count() == 0
    assert pushes(enqueued) == []


# --------------------------------------------------------------------------- #
# A bottle send to him
# --------------------------------------------------------------------------- #


def _sends_five_full(sender, receiver_id):
    """What the staff bot sends for 5 full bottles."""
    headers = bearer(sender)
    body = {"receiver_driver_id": receiver_id, "full_quantity": 5, "empty_quantity": 0}
    return lambda client: client.post(TRANSFERS, json=body, headers=headers)


@pytest.mark.parametrize("first", ["removal", "send"])
def test_a_bottle_send_and_a_removal_of_the_receiver(pg_app, pg_db, monkeypatch, enqueued, first):  # noqa: F811
    """Aziz (7 full) hands Kamol 5 while the office removes Kamol. The send holds Kamol's row FOR KEY SHARE: behind a
    removal it reads him gone; ahead of one the removal gives way."""
    admin = office(pg_db)
    sender = trip_driver(pg_db, "Aziz", telegram_id="900005201")
    receiver_id = trip_driver(pg_db, "Kamol", telegram_id="900005202").id
    trip_id = trip(pg_db, sender, bottles=7).id
    sends = _sends_five_full(sender, receiver_id)

    if first == "removal":
        (status, body), waited_on = behind_a_removal(pg_app, pg_db, monkeypatch, admin, receiver_id, sends)
        assert waited_on == ["delivery_persons"]
    else:
        # Held after the send has read (and locked) the truck, before it books anything.
        status, body = ahead_of_a_removal(
            pg_app,
            pg_db,
            monkeypatch,
            admin,
            receiver_id,
            sends,
            owner=BottleTrackingService,
            held_method="_transfer_recipients_query",
        )

    sent_from = pg_db.session.get(DriverBottleSession, trip_id)
    if first == "removal":
        assert (status, body.get("error_code")) == (400, "BOTTLE_TRANSFER_RECEIVER_INVALID"), body
        assert DriverBottleTransfer.query.count() == 0
        assert (sent_from.bottles_transferred_out, sent_from.transferable_full) == (0, 7)
    else:
        assert status == 201, body
        assert [(t.receiver_driver_id, t.declared_quantity) for t in DriverBottleTransfer.query] == [(receiver_id, 5)]
        assert (sent_from.bottles_transferred_out, sent_from.transferable_full) == (5, 2)


def test_two_sends_to_one_receiver_with_no_profile_do_not_wait(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """Aziz and Bobur each hand bottles to Kamol, who has no delivery profile. Each holds his users row only to keep a
    removal, an open and a join out, so FOR SHARE: two such holders never wait for each other, as two FOR KEY SHARE
    holders of a DeliveryPerson row never do."""
    receiver_id = make_kamol(pg_db, "no_profile")[0].id
    taps = []
    for name, telegram_id in (("Aziz", "900005211"), ("Bobur", "900005212")):
        sender = trip_driver(pg_db, name, telegram_id=telegram_id)
        trip(pg_db, sender, bottles=7)
        taps.append(_sends_five_full(sender, receiver_id))
    waited_on = []

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        held_method="_transfer_recipients_query",
        first_tap=taps[0],
        second_tap=taps[1],
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert waited_on == []
    assert (first[0], second[0]) == (201, 201), (first, second)


# --------------------------------------------------------------------------- #
# Van stock: a send to him, a load onto the van he answers for
# --------------------------------------------------------------------------- #


def test_a_van_stock_send_behind_a_removal(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """Aziz (van 1, 2 pumps) gives Kamol a pump. Kamol co-drives Bobur's open trip on van 2 and is being removed. The
    send waits on the pump's row; his membership still says he is on van 2, but he is no driver any more."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="900005301")
    bobur = trip_driver(pg_db, "Bobur", telegram_id="900005302")
    admin = office(pg_db)
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005303")
    kamol_id = kamol.id
    pump = make_accessory(pg_db)
    pump_id = pump.id
    van_1, van_2 = make_van(pg_db), make_van(pg_db, "Labo", "01B456CD")
    van_1_id = van_1.id
    trip_on_van(pg_db, aziz, van_1, status="closed")
    put_on_van(pg_db, van_1, pump, 2)
    ride_along(pg_db, trip_on_van(pg_db, bobur, van_2), kamol)

    answer, waited_on = behind_a_removal(
        pg_app, pg_db, monkeypatch, admin, kamol_id, _sends(aziz, kamol_id, [(pump_id, 1)])
    )

    assert waited_on == ["products"]
    _blocked(answer, "receiver_no_vehicle", "STOCK_TRANSFER_BLOCKED")
    assert StockTransfer.query.count() == 0
    assert _on_van(van_1_id, pump_id) == 2


def test_a_load_behind_a_removal(pg_app, pg_db, monkeypatch, enqueued):  # noqa: F811
    """A manager counted Kamol's van and loads a pump onto it while the office removes Kamol. The load has always read
    who answers for the van under the accessory product rows: this pins that a removal taking them first is seen."""
    admin = office(pg_db)
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005401")
    kamol_id = kamol.id
    _manager, headers = _office(pg_db, "+998901255401", UserRole.MANAGER)
    pump_id = make_accessory(pg_db).id
    van = make_van(pg_db)
    van_id = van.id
    trip_on_van(pg_db, kamol, van, status="closed")
    _in_warehouse(headers, pump_id, 1)
    status, body = _now(_counts(headers, van_id, [(pump_id, 0)]))
    assert status == 201, body

    answer, waited_on = behind_a_removal(
        pg_app, pg_db, monkeypatch, admin, kamol_id, _loads(headers, van_id, body["data"]["id"], [(pump_id, 1)])
    )

    assert waited_on == ["products"]
    _blocked(answer, "no_driver")
    assert StockLoad.query.count() == 0
    assert (_in_the_warehouse(pump_id), _on_van(van_id, pump_id)) == (1, 0)
