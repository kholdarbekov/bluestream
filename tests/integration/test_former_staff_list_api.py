"""The Former staff list (spec 2026-12-16 remove-from-staff §5.8, §6.6), `GET /admin/staff/former`: one row for each
person who left and has not come back, what they were, what they hold again, and whether the reader may return them.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.staff_departure import StaffDeparture
from shared.enums import UserRole, UserStatus
from tests.integration.sales_pay_builders import pay_agent
from tests.integration.staff_departure_builders import (
    make_departure,
    remove_from_staff,
    return_to_staff,
    shop_of,
)
from tests.integration.test_admin_collected_cash_edit import seeded_cod  # noqa: F401  (`former` needs it)
from tests.integration.test_former_collector_cash_corrections import checked, correct, former  # noqa: F401  (fixtures)
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

URL = "/api/v1/admin/staff/former"
LEFT_AT = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)


def read(client, headers, **query) -> dict:
    """The whole answer to the GET the Former staff tab sends."""
    response = client.get(URL, query_string=query, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def rows(client, headers, **query) -> list:
    return read(client, headers, **query)["data"]["items"]


def listed(client, headers, **query) -> list:
    """The ids of the people on the page, in its order."""
    return [row["user_id"] for row in rows(client, headers, **query)]


def left(db, by, *, days=0, **columns):
    """A former operator, gone `days` after `LEFT_AT`, with `columns` set on the account."""
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    for name, value in columns.items():
        setattr(person, name, value)
    db.session.commit()
    make_departure(db, person, actor=by, left_at=LEFT_AT + timedelta(days=days))
    return person


def test_a_removed_person_is_listed_with_what_they_were(client, db, manager_user, manager_claim_headers):
    """An operator who also drove and sold: three shops go to nobody, and the profiles stay."""
    aziz = pay_agent(db, phone="+998901238601", first_name="Aziz")
    aziz.last_name = "Karimov"
    aziz.role, aziz.staff_roles = UserRole.OPERATOR, ["operator", "delivery_driver", "sales_agent"]
    db.session.commit()
    for _ in range(3):
        shop_of(db, aziz)
    aziz_id, manager_id = aziz.id, manager_user.id

    remove_from_staff(client, manager_claim_headers, aziz_id, reason="Moved to Samarkand", outlets_to=None)

    body = read(client, manager_claim_headers)
    db.session.expire_all()
    left_at = StaffDeparture.query.one().left_at.isoformat()
    assert body["data"]["items"] == [
        {
            "user_id": aziz_id,
            "name": "Aziz Karimov",
            "phone": "+998901238601",
            "status": "active",
            "roles_before": ["operator", "delivery_driver", "sales_agent"],
            "left_at": left_at,
            "left_by": {"id": manager_id, "name": "Malika Menejer"},
            "reason": "Moved to Samarkand",
            "last_working_day": None,
            "open_items": [],
            "can_return": True,
            "return_refusal": None,
            "has_agent_profile": True,
            "released_outlets": 3,
        }
    ]
    assert (body["meta"]["total"], body["meta"]["page"], body["meta"]["per_page"]) == (1, 1, 20)


def test_the_last_working_day_is_given(client, db, admin_user, admin_claim_headers):
    agent = pay_agent(db, phone="+998901238602", first_name="Sardor")
    make_departure(db, agent, actor=admin_user, left_at=LEFT_AT, last_working_day=date(2026, 10, 14))

    (row,) = rows(client, admin_claim_headers)

    assert row["last_working_day"] == "2026-10-14"


def test_current_staff_customers_and_returned_people_are_not_listed(
    client, db, admin_claim_headers, second_delivery_driver, sample_user, sales_agent_user, operator_user
):
    second_delivery_driver.status = UserStatus.INACTIVE
    DeliveryPerson.query.filter_by(user_id=second_delivery_driver.id).one().is_active = False
    db.session.commit()
    agent_id, operator_id = sales_agent_user.id, operator_user.id
    remove_from_staff(client, admin_claim_headers, agent_id)
    remove_from_staff(client, admin_claim_headers, operator_id)
    assert sorted(listed(client, admin_claim_headers)) == sorted([agent_id, operator_id])

    return_to_staff(client, admin_claim_headers, agent_id, ["sales_agent"])

    assert listed(client, admin_claim_headers) == [operator_id]


def test_a_person_removed_twice_is_one_row(client, db, admin_claim_headers, operator_user):
    operator_id = operator_user.id
    remove_from_staff(client, admin_claim_headers, operator_id, reason="First time")
    return_to_staff(client, admin_claim_headers, operator_id, ["delivery_driver"])
    remove_from_staff(client, admin_claim_headers, operator_id, reason="Second time")

    body = read(client, admin_claim_headers)

    (row,) = body["data"]["items"]
    assert (row["user_id"], row["reason"], body["meta"]["total"]) == (operator_id, "Second time", 1)
    # They came back as a driver: `users.role` stayed customer, and that is not a role they held.
    assert row["roles_before"] == ["delivery_driver"]
    assert (row["has_agent_profile"], row["released_outlets"]) == (False, 0)


def test_the_list_says_which_roles_this_admin_may_give(client, admin_claim_headers, manager_claim_headers):
    assert read(client, manager_claim_headers)["meta"]["assignable_roles"] == [
        "operator",
        "delivery_driver",
        "sales_agent",
    ]
    assert read(client, admin_claim_headers)["meta"]["assignable_roles"] == [
        "admin",
        "manager",
        "operator",
        "delivery_driver",
        "sales_agent",
    ]


def test_a_person_without_a_name_or_phone(client, db, admin_user, admin_claim_headers):
    nameless = {"first_name": None, "last_name": None}
    unnamed_manager = make_user(db, role=UserRole.MANAGER)
    unnamed_manager.first_name = unnamed_manager.last_name = None
    db.session.commit()
    by_phone = left(db, unnamed_manager, days=1, **nameless)
    telegram_only = left(db, admin_user, phone=None, telegram_id="930000401", **nameless)

    first, second = rows(client, admin_claim_headers)

    assert (first["user_id"], first["name"], first["phone"]) == (by_phone.id, by_phone.phone, by_phone.phone)
    assert first["left_by"] == {"id": unnamed_manager.id, "name": unnamed_manager.phone}
    assert (second["user_id"], second["name"], second["phone"]) == (telegram_only.id, f"#{telegram_only.id}", None)


def test_search_and_paging(client, db, admin_user, admin_claim_headers):
    alisher = left(db, admin_user, first_name="Алишер", last_name="Каримов", company_name="Zilol Savdo")
    bobur = left(db, admin_user, days=1, first_name="Bobur", last_name="Saidov")
    alisher_id, bobur_id, phone = alisher.id, bobur.id, alisher.phone

    assert listed(client, admin_claim_headers, search="Alisher") == [alisher_id]
    assert listed(client, admin_claim_headers, search=f"{phone[:4]} {phone[4:6]} {phone[6:]}") == [alisher_id]
    assert listed(client, admin_claim_headers, search="Zilol") == []  # not the company
    assert listed(client, admin_claim_headers, search="  ") == [bobur_id, alisher_id]

    first = read(client, admin_claim_headers, page=1, per_page=1)
    assert ([row["user_id"] for row in first["data"]["items"]], first["meta"]["total"]) == ([bobur_id], 2)
    assert listed(client, admin_claim_headers, page=2, per_page=1) == [alisher_id]
    assert listed(client, admin_claim_headers, page=0, per_page=0) == [bobur_id]  # the nearest page there is

    same_moment = [left(db, admin_user, days=1).id for _ in range(49)]
    most = read(client, admin_claim_headers, per_page=500)
    # Newest first; of those who left at one moment, the last written first.
    assert [row["user_id"] for row in most["data"]["items"]] == [*reversed(same_moment), bobur_id]
    assert (most["meta"]["per_page"], most["meta"]["total"]) == (50, 51)


def test_can_return_follows_the_actor(client, db, admin_claim_headers, manager_claim_headers):
    person_id = make_user(db, role=UserRole.MANAGER).id
    remove_from_staff(client, admin_claim_headers, person_id)

    def answer(headers):
        (row,) = rows(client, headers)
        return row["can_return"], row["return_refusal"]

    assert answer(manager_claim_headers) == (False, "admin_only")
    assert answer(admin_claim_headers) == (True, None)

    banned = client.put(
        f"/api/v1/admin/users/{person_id}/status",
        json={"status": "banned", "reason": "Asked to"},
        headers=admin_claim_headers,
    )
    assert banned.status_code == 200, banned.get_json()
    assert answer(admin_claim_headers) == (False, "account_banned")
    assert rows(client, admin_claim_headers)[0]["status"] == "banned"


def test_an_item_reopened_by_an_order_edit_is_shown(client, db, admin_claim_headers, former):  # noqa: F811
    (row,) = rows(client, admin_claim_headers)
    assert (row["user_id"], row["open_items"]) == (former.id, [])

    correct(client, admin_claim_headers, former)

    (row,) = rows(client, admin_claim_headers)
    # Reopening the session voids the earlier hand-in: the whole corrected sum is to be handed in again.
    assert row["open_items"] == [{"code": "cash_in_hand", "count": 1, "amount": 60000, "ids": [former.session_id]}]
    assert row["can_return"] is True  # an open item does not stop a return


def test_operators_and_customers_may_not_read_it(client, auth_headers, operator_auth_headers):
    for headers in (auth_headers, operator_auth_headers):
        assert client.get(URL, headers=headers).status_code == 403
