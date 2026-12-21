"""What "Remove from staff" would do (spec 2026-12-16 §5.1, §6.6), through the route the dialog reads,
`GET /admin/staff/users/<id>/departure`. It only reads: the removal itself asks the same rules again."""

import pytest

from business_app.models.sales import SalesAgentProfile
from shared.enums import DeliveryStatus, EntitySubtype, UserRole, UserStatus, UserType
from tests.integration.driver_counter_builders import cash_stop
from tests.integration.sales_pay_builders import (
    PROPOSALS_URL,
    add_penalty_type,
    close_and_approve,
    incident_body,
    local_at,
    make_outlet,
    move_clock,
    pay_agent,
    pay_call,
    pay_route,
    pay_world,
)
from tests.integration.trip_unit_builders import nineteen, trip_category, trip_customer
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

URL = "/api/v1/admin/staff/users/{}/departure"
NO_SHOPS = {"count": 0, "agents": []}
NO_LAST_DAY = {"needed": False, "default": None, "earliest": None, "kept": None, "clears_start": None}


def preview(client, headers, user_id) -> dict:
    response = client.get(URL.format(user_id), headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def row(code, ids, *, count=None, amount=None) -> dict:
    return {"code": code, "count": len(ids) if count is None else count, "amount": amount, "ids": ids}


def choice(user, name) -> dict:
    return {"user_id": user.id, "full_name": user.full_name, "name": name}


def test_preview_of_a_driver_with_work(client, db, admin_claim_headers, second_delivery_driver, count_queries):
    driver, customer, water = second_delivery_driver, trip_customer(db), nineteen(db, trip_category(db))
    assigned, on_the_way = (
        cash_stop(db, water, customer, driver, bottles=2, status=status)
        for status in (DeliveryStatus.ASSIGNED, DeliveryStatus.IN_TRANSIT)
    )

    with count_queries() as queries:
        data = preview(client, admin_claim_headers, driver.id)

    assert data["blocks"] == [row("stops_in_progress", [on_the_way.id])]
    assert data["settles"] == [row("stops_assigned", [assigned.id]), row("profiles", [], count=1)]
    assert (data["refusal"], data["can_remove"]) == (None, False)
    written = [sql for sql in queries.statements if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert written == []


def test_preview_clean_operator(client, db, admin_claim_headers, operator_user):
    operator_user.status = UserStatus.ACTIVE
    db.session.commit()

    assert preview(client, admin_claim_headers, operator_user.id) == {
        "user": {
            "id": operator_user.id,
            "full_name": "Operator User",
            "name": "Operator User",
            "phone": "+998901234571",
            "status": "active",
            "roles": ["operator"],
        },
        "refusal": None,
        "can_remove": True,
        "blocks": [],
        "settles": [],
        "notes": [],
        "outlets": NO_SHOPS,
        "last_working_day": NO_LAST_DAY,
        "customer_type_after": {"user_type": "individual", "company_name": None, "tax_id": None},
        "status_after": "active",
    }


def test_preview_names_every_role_and_a_person_without_a_name(client, db, admin_claim_headers):
    """Roles come from both columns, in one fixed order. A person is never shown blank."""
    person = make_user(db, role=UserRole.MANAGER, staff_roles=["sales_agent", "manager", "operator"])
    person.first_name = person.last_name = None
    db.session.commit()

    user = preview(client, admin_claim_headers, person.id)["user"]
    assert user["roles"] == ["manager", "operator", "sales_agent"]
    assert (user["full_name"], user["name"]) == (person.full_name, person.phone)

    person.phone, person.telegram_id = None, "930000078"
    db.session.commit()
    user = preview(client, admin_claim_headers, person.id)["user"]
    assert (user["phone"], user["name"]) == (None, f"#{person.id}")


def test_preview_refusals(client, db, manager_user, manager_claim_headers):
    """A refusal is an answer, not an error. Two active admins, so the one asked about is not the last."""
    _, admin = (make_user(db, role=UserRole.ADMIN) for _ in range(2))
    customer = make_user(db)

    for person, refusal in ((admin, "admin_only"), (manager_user, "self"), (customer, "not_staff")):
        data = preview(client, manager_claim_headers, person.id)
        assert (data["refusal"], data["blocks"], data["can_remove"]) == (refusal, [], False)

    unknown = client.get(URL.format(999999), headers=manager_claim_headers)
    assert unknown.status_code == 404
    assert unknown.get_json()["error_code"] == "STAFF_USER_NOT_FOUND"


def test_preview_is_for_managers_and_admins(client, sample_user, auth_headers, operator_auth_headers):
    for headers in (auth_headers, operator_auth_headers):
        assert client.get(URL.format(sample_user.id), headers=headers).status_code == 403


def test_preview_last_day(
    client, db, monkeypatch, admin_user, admin_claim_headers, manager_claim_headers, sales_agent_user
):
    """Pay set-up is an admin's only: a manager is told nothing about it, not even its dates (C15)."""
    world = pay_world(
        db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, employment_start="2026-10-05"
    )
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    move_clock(world, local_at(2026, 12, 16, 12))

    assert preview(client, admin_claim_headers, sales_agent_user.id)["last_working_day"] == {
        "needed": True,
        "default": "2026-12-16",
        "earliest": "2026-11-01",
        "kept": None,
        "clears_start": None,
    }
    assert preview(client, manager_claim_headers, sales_agent_user.id)["last_working_day"] == NO_LAST_DAY

    newcomer = pay_agent(db, phone="+998901230077", first_name="Aziz")
    pay_route(world, "PUT", f"/agents/{newcomer.id}/employment", {"start": "2026-12-23", "end": None})
    assert preview(client, admin_claim_headers, newcomer.id)["last_working_day"] == {
        **NO_LAST_DAY,
        "clears_start": "2026-12-23",
    }
    assert preview(client, manager_claim_headers, newcomer.id)["last_working_day"] == NO_LAST_DAY


@pytest.mark.parametrize(
    ("account", "type_after", "status_after"),
    [
        (
            {"user_type": UserType.STAFF, "entity_subtype": EntitySubtype.GROCERY_STORE, "company_name": "Oasis"},
            {"user_type": "entity", "company_name": None, "tax_id": None},
            "active",
        ),
        (
            {"user_type": UserType.STAFF, "company_name": "Oasis", "tax_id": "301234567"},
            {"user_type": "individual", "company_name": "Oasis", "tax_id": "301234567"},
            "active",
        ),
        (
            {"user_type": UserType.INDIVIDUAL},
            {"user_type": "individual", "company_name": None, "tax_id": None},
            "active",
        ),
        (
            {"user_type": UserType.INDIVIDUAL, "status": UserStatus.INACTIVE},
            {"user_type": "individual", "company_name": None, "tax_id": None},
            "active",
        ),
        (
            {"user_type": UserType.INDIVIDUAL, "status": UserStatus.BANNED},
            {"user_type": "individual", "company_name": None, "tax_id": None},
            "banned",
        ),
        (
            {"user_type": UserType.INDIVIDUAL, "status": UserStatus.PENDING_VERIFICATION},
            {"user_type": "individual", "company_name": None, "tax_id": None},
            "pending_verification",
        ),
    ],
    ids=["store", "company without a subtype", "individual", "inactive", "banned", "not verified"],
)
def test_preview_customer_after(client, db, admin_claim_headers, account, type_after, status_after):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    for field, value in account.items():
        setattr(person, field, value)
    db.session.commit()

    data = preview(client, admin_claim_headers, person.id)

    assert data["customer_type_after"] == type_after
    assert data["status_after"] == status_after


def test_preview_agents_to_choose(client, db, admin_claim_headers, sales_agent_user):
    sales_agent_user.status = UserStatus.ACTIVE
    colleague = pay_agent(db, phone="+998901230077", first_name="Aziz")
    nameless = pay_agent(db, phone="+998901230078", first_name=None)
    nameless.last_name = None
    switched_off = pay_agent(db, phone="+998901230079", first_name="Olim")
    SalesAgentProfile.query.filter_by(user_id=switched_off.id).one().is_active = False
    db.session.commit()
    assert preview(client, admin_claim_headers, sales_agent_user.id)["outlets"] == NO_SHOPS

    for _ in range(2):
        make_outlet(db, onboarded_by=colleague, created_at=local_at(2026, 10, 1), assigned_agent=sales_agent_user)

    assert preview(client, admin_claim_headers, sales_agent_user.id)["outlets"] == {
        "count": 2,
        "agents": [choice(colleague, colleague.full_name), choice(nameless, "+998901230078")],
    }


def test_manager_does_not_see_pay_notes(
    client, db, monkeypatch, admin_user, admin_claim_headers, manager_claim_headers, sales_agent_user
):
    """An agent with an unpaid October, made an operator. A manager sees that a penalty is undecided, and no figure."""
    world = pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)
    penalty_type = add_penalty_type(world, default_amount=150000)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 2))
    incident = incident_body(sales_agent_user, penalty_type, "2026-11-02")
    proposal = pay_call(client, "POST", PROPOSALS_URL, manager_claim_headers, incident, status=201)["proposal"]
    sales_agent_user.role, sales_agent_user.staff_roles = UserRole.OPERATOR, ["operator"]
    SalesAgentProfile.query.filter_by(user_id=sales_agent_user.id).one().is_active = False
    db.session.commit()

    for_admin = preview(client, admin_claim_headers, sales_agent_user.id)["notes"]
    for_manager = preview(client, manager_claim_headers, sales_agent_user.id)["notes"]

    undecided = row("penalties_undecided", [proposal["id"]])
    assert [(note["code"], note["amount"]) for note in for_admin] == [
        ("pay_owed", 3000000.0),
        ("penalties_undecided", None),
    ]
    assert for_manager == [undecided]
