"""`removal_refusal` on the rows of the four staff lists (spec 2026-12-16 remove-from-staff §5.1): why the person who
reads the list may not remove that row's person from staff, or null. The Remove button reads it, so no page works out
the rule; the preview and the removal ask the same rule again."""

from datetime import date

import pytest
from sqlalchemy import delete

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.user import User
from business_app.services.staff_departure.service import StaffDepartureService
from shared.enums import UserRole
from tests.integration.sales_pay_builders import pay_agent
from tests.integration.staff_departure_builders import DEPARTURE_URL, remove_from_staff
from tests.integration.test_staff_departure_rules import agent_with_terms
from tests.integration.trip_unit_builders import trip_driver
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
USERS = f"{ADMIN}/users"
DRIVERS = f"{ADMIN}/staff/delivery-persons"
OPERATORS = f"{ADMIN}/staff/operators"
AGENTS = f"{ADMIN}/staff/sales-agents"


def read(client, headers, url, **query) -> dict:
    response = client.get(url, query_string=query, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def refusals(client, headers, url, *, key, **query) -> dict:
    """`{user id: removal_refusal}` of the rows; `key` is where this list keeps the user id."""
    return {row[key]: row["removal_refusal"] for row in read(client, headers, url, **query)["items"]}


def test_the_users_list_says_who_may_be_removed(
    client, db, admin_user, manager_user, admin_claim_headers, manager_claim_headers
):
    customer = make_user(db)
    driver = trip_driver(db, "Aziz", telegram_id="930000701")
    agent = agent_with_terms(db, admin_user)
    other_manager = make_user(db, role=UserRole.MANAGER)
    people = [customer.id, driver.id, agent.id, other_manager.id, admin_user.id]

    rows = refusals(client, manager_claim_headers, USERS, key="id")
    assert [rows[person] for person in people] == ["not_staff", None, "admin_only", "admin_only", "last_admin"]
    assert rows[manager_user.id] == "self"

    people[-1] = make_user(db, role=UserRole.ADMIN).id
    rows = refusals(client, admin_claim_headers, USERS, key="id")
    assert [rows[person] for person in people] == ["not_staff", None, None, None, None]
    assert rows[admin_user.id] == "self"


def test_the_three_staff_lists_agree_with_the_preview(
    client, db, admin_user, manager_user, admin_claim_headers, manager_claim_headers
):
    driver, former = (trip_driver(db, name, telegram_id=f"93000071{n}") for n, name in enumerate(("Aziz", "Vali")))
    remove_from_staff(client, manager_claim_headers, former.id)
    operator = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    manager_too = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator", "manager"])
    for office in (admin_user, manager_user):
        office.staff_roles = ["operator"]
    paid, unpaid = agent_with_terms(db, admin_user), pay_agent(db, phone="+998901230078", first_name="Olim")
    starts_later = pay_agent(db, phone="+998901230079", first_name="Bobur")
    SalesAgentProfile.query.filter_by(user_id=starts_later.id).one().employment_start_date = date(2030, 1, 1)
    db.session.commit()
    # The driver row's own id is the profile's, which is somebody else's user id.
    assert DeliveryPerson.query.filter_by(user_id=driver.id).one().id != driver.id

    # `{user id: (what a manager reads, what the admin reads)}`
    expected = {
        (DRIVERS, "user_id"): {driver.id: (None, None), former.id: ("not_staff", "not_staff")},
        (OPERATORS, "id"): {
            operator.id: (None, None),
            manager_too.id: ("admin_only", None),
            manager_user.id: ("self", None),
            admin_user.id: ("last_admin", "self"),
        },
        (AGENTS, "user_id"): {
            unpaid.id: (None, None),
            paid.id: ("admin_only", None),
            starts_later.id: ("admin_only", None),
        },
    }
    for column, headers in enumerate((manager_claim_headers, admin_claim_headers)):
        for (url, key), people in expected.items():
            listed = refusals(client, headers, url, key=key, include_former="true")
            assert listed == {person: answers[column] for person, answers in people.items()}
            assert listed == {
                person: read(client, headers, DEPARTURE_URL.format(person))["refusal"] for person in listed
            }


def test_a_page_costs_a_constant_number_of_queries(client, db, manager_claim_headers, count_queries):
    def cost(drivers):
        with count_queries() as counter:
            rows = refusals(client, manager_claim_headers, DRIVERS, key="user_id")
        assert list(rows.values()) == [None] * drivers
        return counter.count

    for n in range(2):
        trip_driver(db, f"Driver {n}", telegram_id=f"93000072{n}")
    with_two = cost(2)
    for n in range(10):
        trip_driver(db, f"Driver {n}", telegram_id=f"93000073{n}")
    assert cost(12) == with_two


def test_an_account_merged_away_while_the_page_is_read_is_no_error(
    client, db, monkeypatch, admin_user, admin_claim_headers
):
    """E44: a customer's phone link deletes their bot account between the page's query and the refusals' own. The list
    still answers; the row of the account that is gone carries no refusal."""
    gone, kept = make_user(db), make_user(db)
    gone_id, kept_id = gone.id, kept.id
    original = StaffDepartureService.removal_refusals

    def merged_away_first(actor_id, user_ids):
        db.session.execute(delete(User).where(User.id == gone_id).execution_options(synchronize_session=False))
        return original(actor_id, user_ids)

    monkeypatch.setattr(StaffDepartureService, "removal_refusals", staticmethod(merged_away_first))

    rows = refusals(client, admin_claim_headers, USERS, key="id")

    assert (rows[gone_id], rows[kept_id], rows[admin_user.id]) == (None, "not_staff", "self")
