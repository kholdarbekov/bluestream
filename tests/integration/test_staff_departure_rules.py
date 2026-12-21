"""Who is former staff, who may remove a person from staff and who may bring one back (spec 2026-12-16 §5.1, §6.1).

No route asks these rules yet, so they are called directly; the departure and return routes drive them over HTTP.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import aliased

from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_pay import SalesAgentPayTerms, SalesPayPlan
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.services.staff_departure.former import (
    former_staff_clause,
    is_former_staff,
    open_departure,
    refuse_former_staff,
)
from business_app.services.staff_departure.service import StaffDepartureService
from business_app.utils.exceptions import ConflictError
from shared.enums import UserRole, UserStatus
from tests.integration.sales_pay_builders import pay_agent
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

LEFT_AT = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
NEXT_WEEK = date.today() + timedelta(days=7)
AGENT_PHONE = "+998901230077"


def departure(db, person, by, *, returned=False, role_before="operator", staff_roles_before=("operator",), settled=None):
    row = StaffDeparture(
        user_id=person.id,
        left_at=LEFT_AT,
        left_by_user_id=by.id,
        reason="Found another job",
        role_before=role_before,
        staff_roles_before=list(staff_roles_before),
        status_before="active",
        user_type_before="individual",
        settled=settled or {},
        returned_at=LEFT_AT + timedelta(days=3) if returned else None,
        returned_by_user_id=by.id if returned else None,
    )
    db.session.add(row)
    db.session.commit()
    return row


def agent_with_terms(db, by):
    agent = pay_agent(db, phone=AGENT_PHONE, first_name="Sardor")
    plan = SalesPayPlan(name="Standard", created_by_user_id=by.id)
    db.session.add(plan)
    db.session.flush()
    db.session.add(
        SalesAgentPayTerms(
            agent_user_id=agent.id,
            effective_month=date(2026, 10, 1),
            base_salary=Decimal("3000000"),
            plan_id=plan.id,
            created_by_user_id=by.id,
        )
    )
    db.session.commit()
    return agent


def agent_with_a_start_date(db, _by):
    agent = pay_agent(db, phone=AGENT_PHONE, first_name="Sardor")
    db.session.query(SalesAgentProfile).filter_by(user_id=agent.id).one().employment_start_date = NEXT_WEEK
    db.session.commit()
    return agent


@pytest.fixture(params=[UserRole.ADMIN, UserRole.MANAGER], ids=["admin", "manager"])
def actor(request, db):
    return make_user(db, role=request.param)


def for_actor(actor, *, admin, manager):
    return admin if actor.is_admin else manager


# ---- who is former staff ------------------------------------------------------------------------------------------


def test_former_rule_and_its_sql_twin_agree(db):
    office = make_user(db, role=UserRole.ADMIN)
    never_left, away, returned, left_twice = (make_user(db) for _ in range(4))
    first = departure(db, away, office)
    departure(db, returned, office, returned=True)
    departure(db, left_twice, office, returned=True)
    second = departure(db, left_twice, office)

    people = (never_left, away, returned, left_twice)
    assert [is_former_staff(person.id) for person in people] == [False, True, False, True]
    assert [open_departure(person.id) for person in people] == [None, first, None, second]

    former = {away.id, left_twice.id}
    assert {user.id for user in User.query.filter(former_staff_clause())} == former
    person = aliased(User)
    assert {row.id for row in db.session.query(person.id).filter(former_staff_clause(person))} == former
    everyone_else = {user.id for user in User.query.filter(sa.not_(former_staff_clause()))}
    assert everyone_else == {office.id, never_left.id, returned.id}


def test_the_former_staff_clause_stands_beside_a_join_to_the_departures(db):
    """The clause's own departures row is not the query's: a list that joins the table still reads only open ones."""
    office = make_user(db, role=UserRole.ADMIN)
    away, returned = make_user(db), make_user(db)
    departure(db, away, office)
    departure(db, returned, office, returned=True)

    joined = db.session.query(User.id).join(StaffDeparture, StaffDeparture.user_id == User.id)
    assert [row.id for row in joined.filter(former_staff_clause())] == [away.id]


def test_refuse_former_staff(db):
    office = make_user(db, role=UserRole.ADMIN)
    named, phone_only, nameless = (make_user(db) for _ in range(3))
    phone_only.first_name = phone_only.last_name = None
    nameless.first_name = nameless.last_name = nameless.phone = None
    nameless.telegram_id = "930000077"
    db.session.commit()

    refuse_former_staff(named)  # never left: no refusal

    for person, name in ((named, named.full_name), (phone_only, phone_only.phone), (nameless, f"#{nameless.id}")):
        departure(db, person, office)
        with pytest.raises(ConflictError) as refused:
            refuse_former_staff(person)
        assert refused.value.error_code == "STAFF_FORMER"
        assert refused.value.details == {"user_id": person.id, "name": name}
        assert name in refused.value.message


# ---- who may remove -----------------------------------------------------------------------------------------------


def test_may_remove_refuses_a_customer_and_oneself(db, actor):
    assert StaffDepartureService.may_remove(actor, make_user(db)) == "not_staff"
    assert StaffDepartureService.may_remove(actor, actor) == "self"


def test_may_remove_refuses_the_only_active_admin(db):
    manager = make_user(db, role=UserRole.MANAGER)
    admin = make_user(db, role=UserRole.ADMIN)
    switched_off = make_user(db, role=UserRole.ADMIN)
    switched_off.status = UserStatus.INACTIVE
    db.session.commit()

    assert StaffDepartureService.may_remove(manager, admin) == "last_admin"
    assert StaffDepartureService.may_remove(manager, switched_off) == "admin_only"


def a_second_admin(db, _by):
    make_user(db, role=UserRole.ADMIN)
    return make_user(db, role=UserRole.ADMIN)


def a_manager(db, _by):
    return make_user(db, role=UserRole.MANAGER)


def a_manager_in_staff_roles_only(db, _by):
    return make_user(db, role=UserRole.OPERATOR, staff_roles=["operator", "manager"])


def a_driver(db, _by):
    return make_user(db, role=UserRole.DELIVERY_DRIVER, staff_roles=["delivery_driver"])


def an_agent_without_pay(db, _by):
    return pay_agent(db, phone=AGENT_PHONE, first_name="Sardor")


@pytest.mark.parametrize(
    "build, for_a_manager",
    [
        (a_second_admin, "admin_only"),
        (a_manager, "admin_only"),
        (a_manager_in_staff_roles_only, "admin_only"),
        (agent_with_terms, "admin_only"),
        (agent_with_a_start_date, "admin_only"),
        (a_driver, None),
        (an_agent_without_pay, None),
    ],
)
def test_may_remove_codes(db, actor, build, for_a_manager):
    subject = build(db, actor)
    assert StaffDepartureService.may_remove(actor, subject) == for_actor(actor, admin=None, manager=for_a_manager)


# ---- who may return -----------------------------------------------------------------------------------------------


def test_may_return_refuses_someone_who_has_not_left(db, actor):
    operator = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    assert StaffDepartureService.may_return(actor, operator) == "not_former_staff"

    departure(db, operator, actor, returned=True)
    assert StaffDepartureService.may_return(actor, operator) == "not_former_staff"


def test_may_return_refuses_oneself_and_a_banned_account(db, actor):
    departure(db, actor, actor)
    assert StaffDepartureService.may_return(actor, actor) == "self"

    banned = make_user(db)
    banned.status = UserStatus.BANNED
    departure(db, banned, actor, role_before="manager", staff_roles_before=[])
    assert StaffDepartureService.may_return(actor, banned) == "account_banned"


@pytest.mark.parametrize(
    "before, for_a_manager",
    [
        ({"role_before": "admin", "staff_roles_before": []}, "admin_only"),
        ({"role_before": "manager", "staff_roles_before": []}, "admin_only"),
        ({"role_before": "operator", "staff_roles_before": ["operator", "manager"]}, "admin_only"),
        (
            {
                "role_before": "sales_agent",
                "staff_roles_before": ["sales_agent"],
                "settled": {"employment_start_cleared": "2026-11-02"},
            },
            "admin_only",
        ),
        (
            {
                "role_before": "sales_agent",
                "staff_roles_before": ["sales_agent"],
                "settled": {"employment_start_cleared": None},
            },
            None,
        ),
        ({"role_before": "delivery_driver", "staff_roles_before": ["delivery_driver"]}, None),
    ],
    ids=["admin", "manager", "manager_in_staff_roles", "agent_start_cleared", "agent_without_pay", "driver"],
)
def test_may_return_codes(db, actor, before, for_a_manager):
    person = make_user(db)
    departure(db, person, actor, **before)
    assert StaffDepartureService.may_return(actor, person) == for_actor(actor, admin=None, manager=for_a_manager)


def test_may_return_reads_the_pay_terms_the_person_still_has(db, actor):
    agent = agent_with_terms(db, actor)
    agent.role, agent.staff_roles = UserRole.CUSTOMER, []
    departure(db, agent, actor, role_before="sales_agent", staff_roles_before=["sales_agent"])
    assert StaffDepartureService.may_return(actor, agent) == for_actor(actor, admin=None, manager="admin_only")


# ---- the record ---------------------------------------------------------------------------------------------------


def test_to_dict_publishes_every_column(db):
    office = make_user(db, role=UserRole.ADMIN)
    person = make_user(db)
    row = StaffDeparture(
        user_id=person.id,
        left_at=LEFT_AT,
        left_by_user_id=office.id,
        reason="Found another job",
        last_working_day=date(2026, 10, 19),
        role_before="sales_agent",
        staff_roles_before=["sales_agent", "operator"],
        status_before="inactive",
        user_type_before="staff",
        legal_data_before={"company_name": "Suv MChJ", "tax_id": "301234567"},
        settled={"items": [], "outlets_to": None},
    )
    db.session.add(row)
    db.session.flush()

    assert row.to_dict() == {
        "id": row.id,
        "user_id": person.id,
        "left_at": "2026-10-20T09:00:00+00:00",
        "left_by_user_id": office.id,
        "reason": "Found another job",
        "last_working_day": "2026-10-19",
        "role_before": "sales_agent",
        "staff_roles_before": ["sales_agent", "operator"],
        "status_before": "inactive",
        "user_type_before": "staff",
        "legal_data_before": {"company_name": "Suv MChJ", "tax_id": "301234567"},
        "settled": {"items": [], "outlets_to": None},
        "returned_at": None,
        "returned_by_user_id": None,
    }
    assert (row.user, row.left_by, row.returned_by) == (person, office, None)
