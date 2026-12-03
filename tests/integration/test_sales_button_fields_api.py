"""B-40..B-43: the sales buttons' fields, published by the backend and read from the real routes.

Every figure comes from the HTTP endpoint the staff bot calls, with the body it sends. A stage or
an outlet is set on the row directly only where the approval path that normally sets it is driven
elsewhere (tests/integration/test_staff_sales_visits_api.py).
"""
import pytest

from business_app.models.sales import OUTLET_STAGES, Outlet
from business_app.models.tryout import ProductTryout
from business_app.models.user import User
from business_app.services.sales.outlet_service import OutletService
from tests.integration.sales_route_builders import approved_outlet, outlet_row, start_visit
from tests.integration.test_staff_sales_outlets_api import OUTLETS
from tests.integration.test_staff_sales_visits_api import VISITS

pytestmark = pytest.mark.integration

CURRENT = f"{VISITS}/current"


def _tryouts(outlet_id: int) -> str:
    return f"{OUTLETS}/{outlet_id}/tryouts"


def _card(client, headers, outlet_id):
    response = client.get(f"{OUTLETS}/{outlet_id}", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]["outlet"]


def test_the_stages_a_tryout_is_offered_at_are_the_ones_the_card_publishes():
    assert OutletService.TRYOUT_STAGES == ("prospect", "activation_requested", "trial")


# Literal expectations, one per stage a human can be standing at: the three offered stages say
# yes, every other stage says "stage".
@pytest.mark.parametrize(
    "stage, can, reason",
    [
        ("prospect", True, None),
        ("activation_requested", True, None),
        ("trial", True, None),
        ("active", False, "stage"),
        ("at_risk", False, "stage"),
        ("dormant", False, "stage"),
        ("lost", False, "stage"),
    ],
)
def test_the_card_says_why_no_tryout_for_every_stage(
    client, db, sales_agent_auth_headers, sales_agent_user, sample_product, stage, can, reason
):
    assert set(OUTLET_STAGES) == {"prospect", "activation_requested", "trial", "active", "at_risk", "dormant", "lost"}
    outlet = outlet_row(db, sales_agent_user, name=f"Dokon {stage}", stage=stage)

    card = _card(client, sales_agent_auth_headers, outlet.id)

    assert (card["can_create_tryout"], card["tryout_blocked_reason"]) == (can, reason)
    response = client.post(
        _tryouts(outlet.id),
        json={"items": [{"product_id": sample_product.id, "quantity": 1}]},
        headers=sales_agent_auth_headers,
    )
    if can:
        assert response.status_code == 201, response.get_data(as_text=True)
    else:
        assert response.status_code == 400, response.get_data(as_text=True)
        assert response.get_json()["error_code"] == "SALES_TRYOUT_STAGE_INVALID"
        # The refusal wrote nothing: no try-out and no hand-off task, and the stage is where it was.
        assert ProductTryout.query.count() == 0
        assert Outlet.query.get(outlet.id).stage == stage


def test_the_card_says_why_no_tryout(client, db, sales_agent_auth_headers, sales_agent_user, sample_product):
    no_phone = outlet_row(db, sales_agent_user, name="Telefonsiz", phone=None)
    active = outlet_row(db, sales_agent_user, name="Faol dokon", stage="active")
    body = {"items": [{"product_id": sample_product.id, "quantity": 1}]}

    card = _card(client, sales_agent_auth_headers, no_phone.id)
    assert (card["can_create_tryout"], card["tryout_blocked_reason"]) == (False, "no_phone")
    refused = client.post(_tryouts(no_phone.id), json=body, headers=sales_agent_auth_headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_TRYOUT_PHONE_REQUIRED"

    card = _card(client, sales_agent_auth_headers, active.id)
    assert (card["can_create_tryout"], card["tryout_blocked_reason"]) == (False, "stage")
    refused = client.post(_tryouts(active.id), json=body, headers=sales_agent_auth_headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_TRYOUT_STAGE_INVALID"

    # A try-out left at a prospect moves it to trial, and the card in the reply stays offerable.
    prospect = outlet_row(db, sales_agent_user, name="Yangi dokon")
    created = client.post(_tryouts(prospect.id), json=body, headers=sales_agent_auth_headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    reply_card = created.get_json()["data"]["outlet"]
    assert (reply_card["stage"], reply_card["can_create_tryout"], reply_card["tryout_blocked_reason"]) == (
        "trial",
        True,
        None,
    )


@pytest.mark.parametrize("stage", ["active", "at_risk", "dormant", "lost"])
def test_an_outlet_past_the_tryout_stages_without_a_phone_is_refused_for_its_stage(
    client, db, sales_agent_auth_headers, sales_agent_user, sample_product, stage
):
    """An outlet that already orders (or stopped) and has no contact phone: a phone would not bring a try-out back, so
    the card and the write give the stage as the reason, never "add a phone" (the bot then draws no phone line)."""
    outlet = outlet_row(db, sales_agent_user, name=f"Telefonsiz {stage}", stage=stage, phone=None)

    card = _card(client, sales_agent_auth_headers, outlet.id)
    assert (card["can_create_tryout"], card["tryout_blocked_reason"], card["can_set_phone"]) == (False, "stage", False)

    refused = client.post(
        _tryouts(outlet.id),
        json={"items": [{"product_id": sample_product.id, "quantity": 1}]},
        headers=sales_agent_auth_headers,
    )
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_TRYOUT_STAGE_INVALID"
    assert ProductTryout.query.count() == 0


def test_a_tryout_create_on_an_active_outlet_without_a_phone_names_the_stage(
    client, db, sales_agent_auth_headers, sales_agent_user, sample_product
):
    """D7: stage is checked before phone, so the bot gets the code whose remedy is a different outlet card, never
    "add a phone" for an outlet a phone cannot bring back to the try-out stages."""
    outlet = outlet_row(db, sales_agent_user, name="Faol telefonsiz", stage="active", phone=None)

    refused = client.post(
        _tryouts(outlet.id),
        json={"items": [{"product_id": sample_product.id, "quantity": 1}]},
        headers=sales_agent_auth_headers,
    )

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_TRYOUT_STAGE_INVALID"
    assert ProductTryout.query.count() == 0


def test_rows_name_the_agents_open_visit_elsewhere(client, db, sales_agent_auth_headers, sales_agent_user):
    here = outlet_row(db, sales_agent_user, name="A dokon")
    there = outlet_row(db, sales_agent_user, name="B dokon")

    def rows():
        listed = client.get(OUTLETS, headers=sales_agent_auth_headers)
        assert listed.status_code == 200, listed.get_data(as_text=True)
        return {row["name"]: row for row in listed.get_json()["data"]["items"]}

    assert {name: row["agent_open_visit"] for name, row in rows().items()} == {"A dokon": None, "B dokon": None}
    assert _card(client, sales_agent_auth_headers, there.id)["agent_open_visit"] is None

    visit_id = start_visit(client, sales_agent_auth_headers, here.id)["id"]
    expected = {"visit_id": visit_id, "outlet_id": here.id, "outlet_name": "A dokon"}

    listed = rows()
    # Both rows name the one visit, so the row of the OTHER shop can say where the agent is.
    assert listed["A dokon"]["agent_open_visit"] == expected
    assert listed["B dokon"]["agent_open_visit"] == expected
    assert (listed["A dokon"]["open_visit_id"], listed["B dokon"]["open_visit_id"]) == (visit_id, None)
    card = _card(client, sales_agent_auth_headers, there.id)
    assert card["agent_open_visit"] == expected
    assert card["open_visit_id"] is None
    current = client.get(CURRENT, headers=sales_agent_auth_headers).get_json()["data"]
    assert current["outlet"]["agent_open_visit"] == expected
    assert current["outlet"]["open_visit_id"] == visit_id


def test_a_trial_visit_cannot_order(client, db, sales_agent_auth_headers, sales_agent_user):
    trial = outlet_row(db, sales_agent_user, name="Sinov dokon", stage="trial")
    start_visit(client, sales_agent_auth_headers, trial.id)

    current = client.get(CURRENT, headers=sales_agent_auth_headers)

    assert current.status_code == 200, current.get_data(as_text=True)
    data = current.get_json()["data"]
    assert (data["can_order"], data["order_blocked_reason"]) == (False, "not_active")
    # The write path refuses with the code the field's twin names.
    refused = client.get(f"{OUTLETS}/{trial.id}/payment-methods", headers=sales_agent_auth_headers)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "SALES_OUTLET_NOT_ACTIVE"


def test_a_live_visit_can_order_unless_no_rail_is_offered(
    client, db, sales_agent_auth_headers, operator_auth_headers
):
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers)
    start_visit(client, sales_agent_auth_headers, outlet["id"])

    data = client.get(CURRENT, headers=sales_agent_auth_headers).get_json()["data"]
    assert (data["can_order"], data["order_blocked_reason"]) == (True, None)

    # The same customer, offered no rail (a legacy entity with no subtype).
    User.query.get(outlet["user_id"]).entity_subtype = None
    db.session.commit()
    data = client.get(CURRENT, headers=sales_agent_auth_headers).get_json()["data"]
    assert (data["can_order"], data["order_blocked_reason"]) == (False, "no_payment_method")
    methods = client.get(f"{OUTLETS}/{outlet['id']}/payment-methods", headers=sales_agent_auth_headers)
    assert methods.get_json()["data"]["methods"] == []


def test_next_is_false_at_an_exact_multiple(client, db, sales_agent_auth_headers, sales_agent_user):
    for index in range(40):
        db.session.add(
            Outlet(
                name=f"Dokon {index:02d}",
                outlet_type="grocery_store",
                stage="prospect",
                assigned_agent_user_id=sales_agent_user.id,
                onboarded_by_user_id=sales_agent_user.id,
            )
        )
    db.session.commit()

    def page(number):
        response = client.get(OUTLETS, headers=sales_agent_auth_headers, query_string={"page": number})
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        return len(body["data"]["items"]), body["meta"]["has_next"], body["meta"]["total"]

    assert page(1) == (20, True, 40)
    assert page(2) == (20, False, 40)
