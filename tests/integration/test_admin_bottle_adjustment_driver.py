"""An admin bottle adjustment can name a driver (spec 2026-12-08 Part 2).

No driver: the place's balance only, exactly as before. A driver on an open trip (his own, or one he co-drives):
+N counts N delivered on that trip, -N counts N empties collected from customers. Only an OPEN trip that was never
reopened can be named; a closed trip is never changed. A fractional N cannot name a driver (trip counters are whole
bottles). A replayed key records and tallies once, and must name the same driver.

The picker's list (`GET /admin/bottles/adjustment-drivers`) is computed by the same rule the write checks.

Driven through the routes the admin Bottle Tracking page calls, with the bodies it sends. Trips are opened, joined,
closed and reopened through the real service calls the staff bot and the order-edit path reach.
"""

from decimal import Decimal

import pytest
from sqlalchemy import update

from business_app.models.bottle import BottleLedger, DriverBottleSession
from business_app.services.bottle_tracking_service import BottleTrackingService
from shared.enums import BottleLedgerEventType, DriverBottleSessionStatus, UserRole
from tests.integration.test_journey_bottle_lifecycle import _staff

pytestmark = pytest.mark.integration

ADJUST = "/api/v1/admin/bottles/adjustment"
DRIVERS = "/api/v1/admin/bottles/adjustment-drivers"
# The dialog's per-opening token: a UUID with its dashes (the client token pattern allows 8-64 of A-Z a-z 0-9 _ -).
DIALOG_KEY = "3f2b8c1e-7a4d-4e9b-9c0a-5d6e7f8a9b0c"


def _driver(db, first_name):
    driver = _staff(db, UserRole.DELIVERY_DRIVER, driver_profile=True)
    driver.first_name = first_name
    driver.last_name = None
    db.session.commit()
    return driver


def _open_trip(db, driver, admin_user):
    """The staff bot's Load bottles."""
    BottleTrackingService().open_bottle_session(driver.id, bottles_loaded=10, actor_user_id=admin_user.id)
    db.session.commit()
    return DriverBottleSession.query.filter_by(driver_user_id=driver.id).one()


def _join(app, db, member, session):
    with app.test_request_context():
        BottleTrackingService().join_session(member.id, session.id)
    db.session.commit()


def _close(db, driver):
    BottleTrackingService().close_bottle_session(driver.id, 10)
    db.session.commit()


def _counters(db, session_id):
    db.session.expire_all()
    session = db.session.get(DriverBottleSession, session_id)
    return (session.bottles_delivered or 0, session.bottles_collected_from_customers or 0)


def _adjustments(address_id):
    return BottleLedger.query.filter_by(
        address_id=address_id, event_type=BottleLedgerEventType.ADMIN_ADJUSTMENT
    ).all()


def _post(client, headers, address_id, adjustment, **extra):
    return client.post(
        ADJUST,
        json={"addressId": address_id, "adjustment": adjustment, "notes": "left extra bottles", **extra},
        headers=headers,
    )


def _refused(response, status, code):
    assert response.status_code == status, response.get_json()
    assert response.get_json()["error_code"] == code


def test_no_driver_moves_balance_only(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    before = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3)

    assert response.status_code == 200, response.get_json()
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("3")
    assert _counters(db, session.id) == before
    (entry,) = _adjustments(user_address.id)
    assert entry.entry_metadata == {"source": "admin_adjustment"}


def test_plus_counts_delivered(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    delivered, collected = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id)

    assert response.status_code == 200, response.get_json()
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("3")
    assert _counters(db, session.id) == (delivered + 3, collected)
    (entry,) = _adjustments(user_address.id)
    assert entry.entry_metadata == {
        "source": "admin_adjustment",
        "driver_user_id": driver.id,
        "session_id": session.id,
        "driver_name": "Aziz",
    }


def test_minus_counts_collected(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    assert _post(client, admin_claim_headers, user_address.id, 5).status_code == 200
    delivered, collected = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, -2, driverUserId=driver.id)

    assert response.status_code == 200, response.get_json()
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("3")
    assert _counters(db, session.id) == (delivered, collected + 2)


def test_co_driver_tallies_joined_trip(app, client, db, admin_claim_headers, admin_user, user_address):
    owner, member = _driver(db, "Aziz"), _driver(db, "Bobur")
    session = _open_trip(db, owner, admin_user)
    _join(app, db, member, session)
    delivered, collected = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 4, driverUserId=member.id)

    assert response.status_code == 200, response.get_json()
    assert _counters(db, session.id) == (delivered + 4, collected)
    (entry,) = _adjustments(user_address.id)
    assert (entry.entry_metadata["driver_user_id"], entry.entry_metadata["session_id"]) == (member.id, session.id)


def test_driver_without_trip_refused(client, db, admin_claim_headers, user_address):
    driver = _driver(db, "Aziz")

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id)

    _refused(response, 400, "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP")
    assert _adjustments(user_address.id) == []
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("0")


def test_reopened_trip_refused(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    _close(db, driver)
    BottleTrackingService().reopen_session(session.id, admin_user.id, reason="Order edited after delivery")
    before = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id)

    _refused(response, 400, "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP")
    assert _adjustments(user_address.id) == []
    assert _counters(db, session.id) == before


def test_closed_trip_refused_without_ledger_row(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    listed = client.get(DRIVERS, headers=admin_claim_headers)
    assert [row["driver_user_id"] for row in listed.get_json()["data"]["items"]] == [driver.id]
    _close(db, driver)
    before = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id)

    _refused(response, 400, "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP")
    assert _adjustments(user_address.id) == []
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("0")
    assert _counters(db, session.id) == before


def test_fractional_with_driver_refused(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    before = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 1.5, driverUserId=driver.id)

    _refused(response, 400, "BOTTLE_ADJUSTMENT_FRACTIONAL_WITH_DRIVER")
    assert _adjustments(user_address.id) == []
    assert _counters(db, session.id) == before
    # Without a driver a fractional adjustment is still taken, as before.
    assert _post(client, admin_claim_headers, user_address.id, 1.5).status_code == 200


def test_replay_same_key_one_row_one_tally(client, db, admin_claim_headers, admin_user, user_address):
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    delivered, collected = _counters(db, session.id)

    first = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id, idempotencyKey=DIALOG_KEY)
    second = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id, idempotencyKey=DIALOG_KEY)

    assert first.status_code == second.status_code == 200, (first.get_json(), second.get_json())
    assert first.get_json()["data"]["id"] == second.get_json()["data"]["id"]
    (entry,) = _adjustments(user_address.id)
    assert entry.idempotency_key == f"adjust:client:{admin_user.id}:{DIALOG_KEY}"
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("3")
    assert _counters(db, session.id) == (delivered + 3, collected)


def test_replay_key_other_driver_conflict(app, client, db, admin_claim_headers, admin_user, user_address):
    owner, member = _driver(db, "Aziz"), _driver(db, "Bobur")
    session = _open_trip(db, owner, admin_user)
    _join(app, db, member, session)
    assert _post(
        client, admin_claim_headers, user_address.id, 3, driverUserId=owner.id, idempotencyKey=DIALOG_KEY
    ).status_code == 200
    after_first = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=member.id, idempotencyKey=DIALOG_KEY)

    _refused(response, 409, "BOTTLE_ADJUSTMENT_KEY_CONFLICT")
    assert len(_adjustments(user_address.id)) == 1
    assert _counters(db, session.id) == after_first


def test_drivers_list_matches_write_rule(app, client, db, admin_claim_headers, admin_user, user_address):
    owner, member = _driver(db, "Aziz"), _driver(db, "Bobur")
    reopened_driver, closed_driver = _driver(db, "Davron"), _driver(db, "Eldor")
    idle = _driver(db, "Farrux")
    session = _open_trip(db, owner, admin_user)
    _join(app, db, member, session)
    reopened = _open_trip(db, reopened_driver, admin_user)
    _close(db, reopened_driver)
    BottleTrackingService().reopen_session(reopened.id, admin_user.id, reason="Order edited after delivery")
    _open_trip(db, closed_driver, admin_user)
    _close(db, closed_driver)

    response = client.get(DRIVERS, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["items"] == [
        {
            "driver_user_id": owner.id,
            "name": "Aziz",
            "session_id": session.id,
            "session_ref": session.session_ref,
            "role": "owner",
        },
        {
            "driver_user_id": member.id,
            "name": "Bobur",
            "session_id": session.id,
            "session_ref": session.session_ref,
            "role": "co_driver",
        },
    ]
    # The write takes exactly the listed drivers.
    for driver in (owner, member):
        assert _post(client, admin_claim_headers, user_address.id, 1, driverUserId=driver.id).status_code == 200
    for driver in (reopened_driver, closed_driver, idle):
        _refused(
            _post(client, admin_claim_headers, user_address.id, 1, driverUserId=driver.id),
            400,
            "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP",
        )


def test_nameless_driver_reads_the_same_in_picker_and_ledger(client, db, admin_claim_headers, admin_user, user_address):
    """One display name for a driver: his full name, else his phone. The picker and the ledger row's audit snapshot
    read it from the same helper, so a driver with no name on file is his phone in both."""
    driver = _driver(db, "Aziz")
    driver.first_name = None
    db.session.commit()
    session = _open_trip(db, driver, admin_user)

    (listed,) = client.get(DRIVERS, headers=admin_claim_headers).get_json()["data"]["items"]
    response = _post(client, admin_claim_headers, user_address.id, 1, driverUserId=driver.id)

    assert response.status_code == 200, response.get_json()
    (entry,) = _adjustments(user_address.id)
    assert (listed["driver_user_id"], listed["session_id"]) == (driver.id, session.id)
    assert listed["name"] == entry.entry_metadata["driver_name"] == driver.phone


def test_trip_sealed_after_precheck_rolls_back_ledger_row(
    client, db, admin_claim_headers, admin_user, user_address, monkeypatch
):
    """A close that lands between the unlocked pre-check and the trip lock: the refusal rolls the ledger row back.

    The race is staged by sealing the trip right after the real ledger write, in the same transaction, the way a
    close committed meanwhile looks to the locked re-read."""
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    real_write = BottleTrackingService._create_ledger_entry_with_status

    def write_then_seal(self, **kwargs):
        written = real_write(self, **kwargs)
        db.session.execute(
            update(DriverBottleSession)
            .where(DriverBottleSession.id == session.id)
            .values(status=DriverBottleSessionStatus.CLOSED)
            .execution_options(synchronize_session=False)
        )
        return written

    monkeypatch.setattr(BottleTrackingService, "_create_ledger_entry_with_status", write_then_seal)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id)

    _refused(response, 400, "BOTTLE_ADJUSTMENT_NO_OPEN_TRIP")
    db.session.expire_all()
    assert _adjustments(user_address.id) == []
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("0")
    assert db.session.get(DriverBottleSession, session.id).status == DriverBottleSessionStatus.OPEN


@pytest.mark.parametrize("bad_key", ["tryout_transfer:42", "shared_place:7:own", "short", "x" * 65, "has space 123"])
def test_malformed_key_refused_without_ledger_row(client, db, admin_claim_headers, admin_user, user_address, bad_key):
    """A client key is a token, never a whole ledger key: one shaped like a server key cannot pre-claim it."""
    driver = _driver(db, "Aziz")
    session = _open_trip(db, driver, admin_user)
    before = _counters(db, session.id)

    response = _post(client, admin_claim_headers, user_address.id, 3, driverUserId=driver.id, idempotencyKey=bad_key)

    _refused(response, 400, "BOTTLE_IDEMPOTENCY_KEY_INVALID")
    assert _adjustments(user_address.id) == []
    assert BottleLedger.query.filter_by(idempotency_key=bad_key).count() == 0
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("0")
    assert _counters(db, session.id) == before


def test_keyed_adjustment_without_driver_replays_once(client, db, admin_claim_headers, admin_user, user_address):
    first = _post(client, admin_claim_headers, user_address.id, 2, idempotencyKey=DIALOG_KEY)
    second = _post(client, admin_claim_headers, user_address.id, 2, idempotencyKey=DIALOG_KEY)

    assert first.status_code == second.status_code == 200, (first.get_json(), second.get_json())
    (entry,) = _adjustments(user_address.id)
    assert entry.idempotency_key == f"adjust:client:{admin_user.id}:{DIALOG_KEY}"
    assert BottleTrackingService.get_place_balance(user_address.id) == Decimal("2")
