"""Shops with no agent (spec 2026-12-16 remove-from-staff §5.7).

A shop nobody is assigned to is on the plan of the agent who signed it up only while that person is an active sales
agent who has not left staff since. Every other unassigned shop is on nobody's plan, and the office finds it through
the No agent filter of the Outlets page, in the list and on the map. Which ownership shapes fall back is pinned in
test_sales_outlet_plan_self_decision.py.
"""

from datetime import UTC, datetime, timedelta

import pytest

from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.services.sales.outlet_service import OutletHandOver, OutletService
from tests.integration.sales_pay_builders import claim_headers, make_outlet, pay_call, refusal, staff_agent, utc_at
from tests.integration.staff_departure_builders import forbid_commit, make_departure

pytestmark = pytest.mark.integration

OUTLETS = "/api/v1/admin/sales/outlets"
AGENT_OUTLETS = "/api/v1/staff/sales/outlets"
PIN = (41.2856, 69.2036)
SIGNED_UP_AT = utc_at(2026, 9, 1, 9)
LEFT_AT = utc_at(2026, 9, 10, 18)
RETURNED_AT = utc_at(2026, 10, 5, 9)


def an_agent(db, name="Aziz", phone="+998901238601"):
    return staff_agent(db, phone=phone, first_name=name)


def switch_off(db, agent):
    SalesAgentProfile.query.filter_by(user_id=agent.id).one().is_active = False
    db.session.commit()


def listed(client, headers, **query):
    """The ids of the Outlets table's rows."""
    response = client.get(OUTLETS, headers=headers, query_string={"page": 1, "per_page": 20, **query})
    assert response.status_code == 200, response.get_data(as_text=True)
    return sorted(row["id"] for row in response.get_json()["data"]["items"])


def pinned(client, headers, **query):
    """The ids of the Outlets map's pins."""
    response = client.get(OUTLETS, headers=headers, query_string={"format": "pins", **query})
    assert response.status_code == 200, response.get_data(as_text=True)
    return sorted(pin["id"] for pin in response.get_json()["data"]["pins"])


def test_the_no_agent_filter_is_the_same_in_the_list_and_on_the_map(client, db, admin_user, admin_claim_headers):
    active, returned = an_agent(db), an_agent(db, "Bobur", "+998901238602")
    switched_off = an_agent(db, "Davron", "+998901238603")
    switch_off(db, switched_off)
    make_departure(db, returned, actor=admin_user, left_at=LEFT_AT, returned_at=RETURNED_AT)

    def shop(signed_up_by, *, assigned_to=None, stage="active"):
        return make_outlet(
            db, onboarded_by=signed_up_by, created_at=SIGNED_UP_AT, assigned_agent=assigned_to, stage=stage, pin=PIN
        ).id

    assigned = shop(switched_off, assigned_to=active)
    falls_back = shop(active)
    no_agent = [shop(switched_off), shop(None), shop(returned, stage="dormant")]

    for seen in (listed, pinned):
        assert seen(client, admin_claim_headers) == [assigned, falls_back, *no_agent]
        assert seen(client, admin_claim_headers, no_agent="true") == no_agent
        assert seen(client, admin_claim_headers, no_agent="1") == no_agent
        assert seen(client, admin_claim_headers, no_agent="true", stage="active") == no_agent[:2]
        assert seen(client, admin_claim_headers, no_agent="false") == [assigned, falls_back, *no_agent]


def test_a_released_shop_stays_released_after_the_agent_returns(app, client, db, admin_user, admin_claim_headers):
    aziz = an_agent(db)
    make_departure(db, aziz, actor=admin_user, left_at=LEFT_AT, returned_at=RETURNED_AT)
    released = make_outlet(db, onboarded_by=aziz, created_at=SIGNED_UP_AT)
    signed_up_since = make_outlet(db, onboarded_by=aziz, created_at=RETURNED_AT + timedelta(days=3))
    released.next_visit_due_at = signed_up_since.next_visit_due_at = datetime.now(UTC) - timedelta(days=1)
    db.session.commit()

    def due():
        response = client.get(
            AGENT_OUTLETS, headers=claim_headers(app, aziz, "sales_agent"), query_string={"scope": "due"}
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        return [row["id"] for row in response.get_json()["data"]["items"]]

    assert listed(client, admin_claim_headers, no_agent="true") == [released.id]
    assert due() == [signed_up_since.id]

    # An admin assigns it again (spec §11.5): only then is it on their plan.
    pay_call(client, "POST", f"{OUTLETS}/{released.id}/assign", admin_claim_headers, {"agent_user_id": aziz.id})

    assert listed(client, admin_claim_headers, no_agent="true") == []
    assert sorted(due()) == [released.id, signed_up_since.id]


def test_a_shop_cannot_be_given_to_a_deactivated_agent(client, db, admin_claim_headers):
    aziz, davron = an_agent(db), an_agent(db, "Davron", "+998901238603")
    switch_off(db, davron)
    ids = [
        make_outlet(db, onboarded_by=aziz, created_at=SIGNED_UP_AT, assigned_agent=aziz).id,
        make_outlet(db, onboarded_by=aziz, created_at=SIGNED_UP_AT).id,
    ]

    for path, body in (
        (f"{OUTLETS}/{ids[0]}/assign", {"agent_user_id": davron.id}),
        (f"{OUTLETS}/bulk-assign", {"district": "chilanzar", "agent_user_id": davron.id}),
    ):
        refusal(client, "POST", path, admin_claim_headers, body, status=400, code="SALES_AGENT_PROFILE_REQUIRED")
        db.session.expire_all()
        assert [db.session.get(Outlet, outlet_id).assigned_agent_user_id for outlet_id in ids] == [aziz.id, None], path


def test_a_shop_signed_up_by_a_returned_colleague_is_reported_as_no_agent(client, db, admin_user, admin_claim_headers):
    leaver, colleague = an_agent(db), an_agent(db, "Bobur", "+998901238602")
    make_departure(db, colleague, actor=admin_user, left_at=LEFT_AT, returned_at=RETURNED_AT)
    before = make_outlet(db, onboarded_by=colleague, created_at=SIGNED_UP_AT, assigned_agent=leaver).id
    since = make_outlet(
        db, onboarded_by=colleague, created_at=RETURNED_AT + timedelta(days=3), assigned_agent=leaver
    ).id

    with forbid_commit(db):
        result = OutletService.hand_over_outlets(leaver.id, to_agent_id=None, actor_id=admin_user.id)
    db.session.commit()

    assert result == OutletHandOver(moved_ids=[], no_agent_ids=[before], fallback_ids=[since])
    assert listed(client, admin_claim_headers, no_agent="true") == [before]


def test_due_owner_ids_costs_one_query_for_any_number_of_shops(db, count_queries):
    aziz, davron = an_agent(db), an_agent(db, "Davron", "+998901238603")
    switch_off(db, davron)

    def cost(shops):
        outlets = [
            make_outlet(db, onboarded_by=signer, created_at=SIGNED_UP_AT)
            for _ in range(shops // 2)
            for signer in (aziz, davron)
        ]
        expected = {outlet.id: aziz.id if outlet.onboarded_by_user_id == aziz.id else None for outlet in outlets}
        with count_queries() as counted:
            assert OutletService.due_owner_ids(outlets) == expected
        return counted.count

    assert cost(2) == cost(20) == 1
