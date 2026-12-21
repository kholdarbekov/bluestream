"""REAL POSTGRES: the Operators form saved while the person is being removed from staff (spec 2026-12-16
remove-from-staff §6.4). `StaffService.lock_account` makes the save wait for the removal and then read what it left:
a former staff member, so the save is refused (STAFF_FORMER) and nothing is given back.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_role_edit_race_pg_e2e.py
"""

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from shared.enums import UserRole, UserType
from tests.integration.pg_race_harness import make_user
from tests.integration.staff_departure_builders import add
from tests.integration.staff_departure_races import behind_a_removal
from tests.integration.test_van_stock_races_pg_e2e import _office
from tests.integration.trip_unit_builders import trip_driver

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]


def test_an_operator_edit_behind_a_removal_gives_nothing_back(pg_app, pg_db, monkeypatch):
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005801")
    kamol.staff_roles = ["delivery_driver", "operator"]
    pg_db.session.commit()
    kamol_id = kamol.id
    admin, headers = _office(pg_db, "+998901257011", UserRole.ADMIN)
    body = {"first_name": "Komil", "status": "active", "staff_roles": ["delivery_driver", "operator"]}

    (status, answer), waited_on = behind_a_removal(
        pg_app,
        pg_db,
        monkeypatch,
        admin,
        kamol_id,
        lambda client: client.put(f"/api/v1/admin/staff/operators/{kamol_id}", json=body, headers=headers),
    )

    assert (status, answer["data"]["error_code"], answer["message"]) == (
        409,
        "STAFF_FORMER",
        "Kamol is former staff. Use Return to staff",
    ), answer
    user = pg_db.session.get(User, kamol_id)
    assert (user.role, user.staff_roles, user.first_name) == (UserRole.CUSTOMER, [], "Kamol")
    assert DeliveryPerson.query.filter_by(user_id=kamol_id).one().is_active is False
    assert waited_on == ["delivery_persons"]


def _refusal(answer):
    """`(code, message)` of a refusal, from either error envelope of the admin API."""
    facts = answer if "error_code" in answer else (answer.get("data") or {})
    return facts.get("error_code"), answer.get("message")


def test_a_driver_edit_behind_a_removal_switches_nothing_on(pg_app, pg_db, monkeypatch):
    """E37: the Drivers form saved while the driver is being removed waits for the removal, then reads a former driver
    and refuses. Asked before the lock, its UPDATE would wait and then switch his profile back on."""
    kamol = trip_driver(pg_db, "Kamol", telegram_id="900005802")
    kamol_id = kamol.id
    profile_id = DeliveryPerson.query.filter_by(user_id=kamol_id).one().id
    admin, headers = _office(pg_db, "+998901257012", UserRole.ADMIN)
    body = {"full_name": "Komil", "is_active": True, "is_available": True}

    (status, answer), waited_on = behind_a_removal(
        pg_app,
        pg_db,
        monkeypatch,
        admin,
        kamol_id,
        lambda client: client.put(f"/api/v1/admin/staff/delivery-persons/{profile_id}", json=body, headers=headers),
    )

    assert (status, *_refusal(answer)) == (409, "STAFF_FORMER", "Kamol is former staff. Use Return to staff"), answer
    profile = DeliveryPerson.query.filter_by(user_id=kamol_id).one()
    assert (profile.is_active, profile.full_name) == (False, "Kamol")
    assert waited_on == ["delivery_persons"]


def test_an_agent_switch_on_behind_a_removal_switches_nothing_on(pg_app, pg_db, monkeypatch):
    """E37: Switch on, on the Sales agents page, while the agent is being removed waits for the removal, then reads a
    former agent and refuses. Asked before the lock, it would switch the profile of somebody with no role back on."""
    aziz = make_user(pg_db, "+998901257013", role=UserRole.SALES_AGENT, user_type=UserType.STAFF)
    aziz.first_name, aziz.last_name, aziz.staff_roles = "Aziz", None, ["sales_agent"]
    add(pg_db, SalesAgentProfile(user_id=aziz.id, districts=["chilanzar"], is_active=True))
    aziz_id = aziz.id
    admin, headers = _office(pg_db, "+998901257014", UserRole.ADMIN)

    (status, answer), waited_on = behind_a_removal(
        pg_app,
        pg_db,
        monkeypatch,
        admin,
        aziz_id,
        lambda client: client.put(
            f"/api/v1/admin/staff/sales-agents/{aziz_id}/active", json={"is_active": True}, headers=headers
        ),
    )

    assert (status, *_refusal(answer)) == (409, "STAFF_FORMER", "Aziz is former staff. Use Return to staff"), answer
    assert SalesAgentProfile.query.filter_by(user_id=aziz_id).one().is_active is False
    assert waited_on == ["users"]
