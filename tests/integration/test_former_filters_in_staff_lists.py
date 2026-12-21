"""The "Former" filter of the driver and the agent list (spec 2026-12-16 remove-from-staff §5.8, §6.6),
`GET /admin/staff/delivery-persons` and `GET /admin/staff/sales-agents`: who left is out of the lists and the cards by
default, alone under `status=former`, and next to everyone else with `include_former=true`, for the history filters.

Former here is "was removed, has the profile, does not hold the role": wider than the Former staff tab, which lists
open departures only. Everybody who left here left through the real route.
"""

from datetime import UTC, datetime

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales_visits import AgentOrderApproval
from business_app.utils.delivery_window import local_now
from shared.enums import OrderStatus, UserRole
from tests.integration.sales_pay_builders import (
    PENALTIES_URL,
    PENALTY_TYPE_NAMES,
    PENALTY_TYPES_URL,
    incident_body,
    make_visit,
    pay_agent,
    pay_call,
    start_pay,
)
from tests.integration.staff_departure_builders import add, remove_from_staff, return_to_staff, shop_of
from tests.integration.trip_unit_builders import (
    nineteen,
    order_with_lines,
    trip_category,
    trip_customer,
    trip_driver,
)
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
DRIVERS = f"{ADMIN}/staff/delivery-persons"
AGENTS = f"{ADMIN}/staff/sales-agents"


def read(client, headers, url, **query) -> dict:
    response = client.get(url, query_string=query, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def listed(client, headers, url, **query) -> dict:
    """`{user id: is_former}` of the rows, which `meta.total` counts."""
    body = read(client, headers, url, **query)
    rows = body["data"]["items"]
    assert body["meta"]["total"] == len(rows)
    return {row["user_id"]: row["is_former"] for row in rows}


def summary(client, headers, url, **query) -> dict:
    return read(client, headers, url, **query)["meta"]["summary"]


def save(client, headers, url, body) -> dict:
    response = client.put(url, json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


@pytest.fixture
def drivers(client, db, manager_claim_headers):
    """The ids of three drivers: one works, one is switched off, one was removed."""
    works, off, former = (
        trip_driver(db, name, telegram_id=f"93000050{n}") for n, name in enumerate(("Aziz", "Bobur", "Vali"))
    )
    for person, rating in ((works, 4), (former, 2)):
        DeliveryPerson.query.filter_by(user_id=person.id).one().average_rating = rating
    db.session.commit()
    ids = works.id, off.id, former.id
    profile_id = DeliveryPerson.query.filter_by(user_id=off.id).one().id
    save(client, manager_claim_headers, f"{DRIVERS}/{profile_id}", {"is_active": False})
    remove_from_staff(client, manager_claim_headers, former.id)
    return ids


@pytest.fixture
def agents(client, db, manager_claim_headers):
    """The ids of three agents: one works, one is switched off, one was removed."""
    ids = tuple(
        pay_agent(db, phone=f"+99890123870{n}", first_name=name).id for n, name in enumerate(("Aziz", "Bobur", "Vali"))
    )
    save(client, manager_claim_headers, f"{AGENTS}/{ids[1]}/active", {"is_active": False})
    remove_from_staff(client, manager_claim_headers, ids[2])
    return ids


# --------------------------------------------------------------------------- drivers


def test_driver_list_leaves_former_out_by_default(client, db, manager_claim_headers, drivers):
    works, off, _former = drivers

    assert listed(client, manager_claim_headers, DRIVERS) == {works: False, off: False}
    assert listed(client, manager_claim_headers, DRIVERS, status="active") == {works: False}
    assert listed(client, manager_claim_headers, DRIVERS, status="inactive") == {off: False}

    before = summary(client, manager_claim_headers, DRIVERS)
    assert (before["total_drivers"], before["active_drivers"], before["available_drivers"]) == (2, 1, 1)
    remove_from_staff(client, manager_claim_headers, off)
    assert summary(client, manager_claim_headers, DRIVERS) == {**before, "total_drivers": 1}


def test_driver_list_former_only_and_together(client, manager_claim_headers, drivers):
    works, off, former = drivers

    assert listed(client, manager_claim_headers, DRIVERS, status="former") == {former: True}
    assert listed(client, manager_claim_headers, DRIVERS, include_former="true") == {
        works: False,
        off: False,
        former: True,
    }
    assert listed(client, manager_claim_headers, DRIVERS, include_former="false") == {works: False, off: False}
    # A status says which people, so it wins.
    assert listed(client, manager_claim_headers, DRIVERS, status="inactive", include_former="true") == {off: False}


def test_the_driver_cards_do_not_move_with_the_filter(client, db, manager_claim_headers, drivers):
    """Even a former driver whose profile somebody switched on again counts in no card."""
    profile = DeliveryPerson.query.filter_by(user_id=drivers[2]).one()
    profile.is_active = profile.is_available = True
    db.session.commit()

    cards = summary(client, manager_claim_headers, DRIVERS)

    assert (cards["total_drivers"], cards["active_drivers"], cards["available_drivers"]) == (2, 1, 1)
    assert cards["avg_rating"] == 4
    for query in ({"status": "former"}, {"include_former": "true"}, {"status": "inactive"}):
        assert summary(client, manager_claim_headers, DRIVERS, **query) == cards
    assert listed(client, manager_claim_headers, DRIVERS, status="active") == {drivers[0]: False}


def test_a_left_over_profile_without_a_departure_stays_in_the_driver_list(client, db, manager_claim_headers):
    """The Roles tab reads this list, and is the only place to give them the role again."""
    person = make_user(db, role=UserRole.CUSTOMER, staff_roles=[])
    add(db, DeliveryPerson(user_id=person.id, full_name="Left Over", phone=person.phone, is_active=False))
    person_id = person.id

    assert listed(client, manager_claim_headers, DRIVERS) == {person_id: False}
    assert listed(client, manager_claim_headers, DRIVERS, status="former") == {}

    answer = save(
        client, manager_claim_headers, f"{ADMIN}/staff/users/{person_id}/roles", {"staff_roles": ["delivery_driver"]}
    )
    assert answer["staff_roles"] == ["delivery_driver"]


def test_someone_back_in_another_role_is_a_former_driver(client, manager_claim_headers, drivers):
    works, off, former = drivers
    return_to_staff(client, manager_claim_headers, former, ["operator"])

    assert listed(client, manager_claim_headers, DRIVERS, status="former") == {former: True}
    assert listed(client, manager_claim_headers, DRIVERS) == {works: False, off: False}
    assert read(client, manager_claim_headers, f"{ADMIN}/staff/former")["data"]["items"] == []

    save(
        client,
        manager_claim_headers,
        f"{ADMIN}/staff/users/{former}/roles",
        {"staff_roles": ["operator", "delivery_driver"]},
    )
    assert listed(client, manager_claim_headers, DRIVERS) == {works: False, off: False, former: False}
    assert listed(client, manager_claim_headers, DRIVERS, status="former") == {}


def test_a_former_drivers_profile_still_opens(client, manager_claim_headers, drivers):
    for user_id, is_former in ((drivers[0], False), (drivers[2], True)):
        profile_id = DeliveryPerson.query.filter_by(user_id=user_id).one().id
        person = read(client, manager_claim_headers, f"{DRIVERS}/{profile_id}")["data"]["delivery_person"]
        assert (person["user_id"], person["is_former"]) == (user_id, is_former)


# --------------------------------------------------------------------------- agents


def test_agent_list_does_the_same(client, manager_claim_headers, agents):
    works, off, former = agents

    assert listed(client, manager_claim_headers, AGENTS) == {works: False, off: False}
    assert listed(client, manager_claim_headers, AGENTS, status="active") == {works: False}
    assert listed(client, manager_claim_headers, AGENTS, status="inactive") == {off: False}
    assert listed(client, manager_claim_headers, AGENTS, status="former") == {former: True}
    assert listed(client, manager_claim_headers, AGENTS, include_former="true") == {
        works: False,
        off: False,
        former: True,
    }
    assert listed(client, manager_claim_headers, AGENTS, status="inactive", include_former="true") == {off: False}
    assert listed(client, manager_claim_headers, AGENTS, status="former", search="Vali") == {former: True}
    assert listed(client, manager_claim_headers, AGENTS, status="former", search="Aziz") == {}

    for query in ({}, {"status": "active"}, {"status": "inactive"}, {"status": "former"}, {"include_former": "true"}):
        assert summary(client, manager_claim_headers, AGENTS, **query)["total_agents"] == 2


def test_a_former_agents_profile_still_opens(client, manager_claim_headers, agents):
    for user_id, is_former in ((agents[0], False), (agents[2], True)):
        agent = read(client, manager_claim_headers, f"{AGENTS}/{user_id}")["data"]["sales_agent"]
        assert (agent["user_id"], agent["is_former"]) == (user_id, is_former)


def test_a_former_agents_history_still_filters(client, db, admin_user, admin_claim_headers, manager_claim_headers):
    """The visit, the held order and the penalty of somebody who left, next to a colleague's of each."""
    people = [pay_agent(db, phone=f"+99890123871{n}", first_name=name) for n, name in enumerate(("Vali", "Aziz"))]
    start_pay(client, admin_user, admin_claim_headers, *people)
    now, today = datetime.now(UTC), local_now().date().isoformat()
    type_body = {"names": PENALTY_TYPE_NAMES, "default_amount": 50000}
    type_id = pay_call(client, "POST", PENALTY_TYPES_URL, admin_claim_headers, type_body, status=201)["type"]["id"]
    water = nineteen(db, trip_category(db))
    written = {}
    for agent in people:
        agent.last_name = "Karimov"
        db.session.commit()
        shop = shop_of(db, agent)
        visit = make_visit(db, outlet_id=shop.id, agent_user_id=agent.id, started_at=now)
        order = order_with_lines(db, trip_customer(db), [(water, 1)], status=OrderStatus.PENDING)
        add(
            db,
            AgentOrderApproval(
                order_id=order.id,
                outlet_id=shop.id,
                agent_user_id=agent.id,
                earlier_order_ids=[],
                requested_at=now,
                status="pending",
            ),
        )
        body = incident_body(agent, type_id, today)
        penalty = pay_call(client, "POST", PENALTIES_URL, admin_claim_headers, body, status=201)["penalty"]
        written[agent.first_name] = agent.id, visit.id, order.id, penalty["id"]
    agent_id, visit_id, order_id, penalty_id = written["Vali"]
    remove_from_staff(client, admin_claim_headers, agent_id, outlets_to=None, last_working_day=today)

    def rows(url, headers, key="items"):
        return read(client, headers, url, agent_id=agent_id)["data"][key]

    (visit,) = rows(f"{ADMIN}/sales/visits", manager_claim_headers, key="visits")
    assert (visit["id"], visit["agent_name"]) == (visit_id, "Vali Karimov")
    (approval,) = rows(f"{ADMIN}/sales/order-approvals", manager_claim_headers)
    assert (approval["order_id"], approval["agent"]) == (order_id, {"id": agent_id, "name": "Vali Karimov"})
    (penalty,) = rows(PENALTIES_URL, admin_claim_headers)
    assert (penalty["id"], penalty["agent"]) == (penalty_id, {"user_id": agent_id, "name": "Vali Karimov"})


# --------------------------------------------------------------------------- both


@pytest.mark.parametrize("url, people", [(DRIVERS, "drivers"), (AGENTS, "agents")])
def test_the_flag_costs_one_query_for_the_page(client, request, manager_claim_headers, count_queries, url, people):
    request.getfixturevalue(people)

    def cost(per_page):
        with count_queries() as counter:
            rows = read(client, manager_claim_headers, url, include_former="true", per_page=per_page)["data"]["items"]
        assert len(rows) == per_page
        return counter.count

    assert cost(3) == cost(1)
