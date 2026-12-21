"""REAL POSTGRES: an admin gives a shop to an agent while that agent is being removed from staff.

A removal holds the agent's `sales_agent_profiles` row FOR UPDATE until it commits. The assign locks the same row
before it asks whether the agent is active (`OutletService._assert_agent`), so it waits for the removal and is then
refused. Without the lock it reads the agent as still active, and the shop goes to somebody who has just left.
"""

import os

import pytest
from flask import current_app
from sqlalchemy import text

from business_app.models.sales import Outlet
from shared.enums import UserRole, UserType
from tests.integration.pg_race_harness import admin_bearer, await_a_lock_waiter, finish, make_user, start_thread
from tests.integration.sales_pay_builders import make_outlet, staff_agent, utc_at

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_new_deadlocks")]


def test_an_assign_waits_for_a_removal_and_is_then_refused(pg_app, pg_db):
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]  # `pg_app` is built without the suite's
    admin = make_user(pg_db, "+998790000131", role=UserRole.ADMIN, user_type=UserType.STAFF)
    aziz = staff_agent(pg_db, phone="+998790000132", first_name="Aziz")
    davron = staff_agent(pg_db, phone="+998790000133", first_name="Davron")
    outlet = make_outlet(pg_db, onboarded_by=aziz, created_at=utc_at(2026, 9, 1, 9), assigned_agent=aziz)
    outlet_id, aziz_id, davron_id, headers = outlet.id, aziz.id, davron.id, admin_bearer(admin)
    pg_db.session.remove()

    answers, errors = {}, []
    assign = start_thread(
        "assign",
        pg_app,
        lambda client: client.post(
            f"/api/v1/admin/sales/outlets/{outlet_id}/assign", json={"agent_user_id": davron_id}, headers=headers
        ),
        answers,
        errors,
    )
    with pg_db.engine.connect() as removal:
        try:
            removal.execute(
                text("SELECT id FROM sales_agent_profiles WHERE user_id = :id FOR UPDATE"), {"id": davron_id}
            )
            removal.execute(
                text("UPDATE sales_agent_profiles SET is_active = false WHERE user_id = :id"), {"id": davron_id}
            )
            assign.start()
            assert await_a_lock_waiter(pg_db), f"the assign did not wait for the removal: {answers} {errors}"
            removal.commit()
        finally:
            removal.rollback()  # nothing to undo once committed; frees the row when an assertion failed
            finish(assign)

    assert errors == []
    status, body = answers["assign"]
    assert (status, body["error_code"]) == (400, "SALES_AGENT_PROFILE_REQUIRED"), body
    assert pg_db.session.get(Outlet, outlet_id).assigned_agent_user_id == aziz_id
