"""A sales agent's messages reach current agents only (spec 2026-12-16 remove-from-staff §6.5, §11.8).

Staff bot messages go out after the write they report has committed, so the person they are about may have left by
then. Who may hear is the staff bot's own door (`StaffService.may_use_staff_bot_as`). News about an order goes to the
agent who placed it, else to the shop's current agent, else to nobody. News about a shop goes to its current agent
only. A penalty or a statement is that agent's own pay: theirs or nobody's.

Each message is caused through the route the store's bot or the admin page calls. Only the Celery publish is faked
(`spy_sales_pushes`).
"""

from datetime import date

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.order import Order
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.sales_pay import SalesPayPeriod, SalesPayStatement
from business_app.models.sales_visits import AgentOrderApproval
from shared.enums import OrderStatus, UserRole, UserStatus
from shared.staff_constants import (
    SALES_EVENT_AGENT_ORDER_APPROVED,
    SALES_EVENT_AGENT_ORDER_CONFIRMED,
    SALES_EVENT_OUTLET_REJECTED,
)
from tests.integration.sales_pay_builders import (
    APPROVALS,
    PROPOSALS_URL,
    incident_body,
    local_at,
    move_clock,
    october_world,
    pay_call,
    pay_route,
    place_two_same_day_orders,
    place_visit_order,
    spy_sales_pushes,
    staff_agent,
)
from tests.integration.sales_route_builders import approved_outlet, register_prospect
from tests.integration.test_staff_sales_outlets_api import OUTLETS

pytestmark = pytest.mark.integration

ADMIN_OUTLETS = "/api/v1/admin/sales/outlets"
PLACER_CHAT = "777000111"
SECOND_CHAT = "777000222"


def _leaves(db, agent, *, profile_on=False):
    """The account of somebody who is no longer staff: a customer with no staff role. The Telegram stays, because it
    is also their customer login."""
    agent.role = UserRole.CUSTOMER
    agent.staff_roles = []
    SalesAgentProfile.query.filter_by(user_id=agent.id).one().is_active = profile_on
    db.session.commit()


def _profile_off(db, agent):
    SalesAgentProfile.query.filter_by(user_id=agent.id).one().is_active = False
    db.session.commit()


def _account_inactive(db, agent):
    agent.status = UserStatus.INACTIVE
    db.session.commit()


def _disconnected(db, agent):
    agent.telegram_id = None
    db.session.commit()


@pytest.fixture
def placer(db, sales_agent_user):
    """The agent who signs the shop up and places its orders."""
    sales_agent_user.telegram_id = PLACER_CHAT
    db.session.commit()
    return sales_agent_user


@pytest.fixture
def second_agent(db):
    return staff_agent(db, phone="+998901238321", first_name="Bekzod", telegram_id=SECOND_CHAT)


@pytest.fixture
def shop(client, db, placer, sales_agent_auth_headers, operator_auth_headers):
    """A live shop on the placer's plan, whose customer account is in the customer bot."""
    outlet = db.session.get(Outlet, approved_outlet(client, sales_agent_auth_headers, operator_auth_headers)["id"])
    outlet.user.telegram_id = "555000111"
    db.session.commit()
    return outlet


def _assign(client, headers, outlet_id, agent):
    """The Outlets page's Assign."""
    pay_call(client, "POST", f"{ADMIN_OUTLETS}/{outlet_id}/assign", headers, {"agent_user_id": agent.id})


def _store_confirms(app, client, shop, order_id):
    """The Confirm button in the store's own customer bot."""
    with app.app_context():
        token = create_access_token(identity=str(shop.user_id))
    return pay_call(
        client,
        "POST",
        f"/api/v1/orders/{order_id}/agent-confirmation",
        {"Authorization": f"Bearer {token}"},
        {"action": "confirm"},
    )


def _order_news(shop, order_id):
    return {
        "outlet_id": shop.id,
        "outlet_name": "Bahor market",
        "order_id": order_id,
        "order_number": Order.query.get(order_id).order_number,
        "reason": None,
    }


# --------------------------------------------------------------------------- #
# An order: the agent who placed it, else the shop's current agent
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("happens", [_leaves, _disconnected], ids=["gone", "no_chat"])
def test_the_stores_answer_goes_to_the_shops_agent_when_the_placer_is_gone(
    app, client, db, monkeypatch, admin_claim_headers, sales_agent_auth_headers, placer, second_agent, shop,
    sample_product, happens,
):
    """Gone, or still an agent but with no Telegram connected: either way the placer cannot hear."""
    items = [{"product_id": sample_product.id, "quantity": 2}]
    placed = place_visit_order(client, sales_agent_auth_headers, shop, items, "cash")
    assert placed["confirmation"]["state"] == "pending_confirmation"
    order_id = placed["order"]["id"]
    _assign(client, admin_claim_headers, shop.id, second_agent)
    happens(db, placer)
    pushes = spy_sales_pushes(monkeypatch)

    answer = _store_confirms(app, client, shop, order_id)

    assert answer["confirmation"] == {"status": "confirmed"}
    assert pushes == [((int(SECOND_CHAT), SALES_EVENT_AGENT_ORDER_CONFIRMED, _order_news(shop, order_id)), {})]


def test_a_managers_decision_on_a_held_order_follows_the_same_rule(
    client, db, monkeypatch, admin_claim_headers, manager_claim_headers, sales_agent_auth_headers, placer, second_agent,
    shop, sample_product,
):
    _, held_id = place_two_same_day_orders(client, sales_agent_auth_headers, shop, sample_product, units=(4, 3))
    _assign(client, admin_claim_headers, shop.id, second_agent)
    _leaves(db, placer)
    pushes = spy_sales_pushes(monkeypatch)

    approval = pay_call(client, "POST", f"{APPROVALS}/{held_id}/approve", manager_claim_headers, {})["approval"]

    assert approval["status"] == "approved"
    hold = AgentOrderApproval.query.filter_by(order_id=held_id).one()
    assert pushes == [
        (
            (int(SECOND_CHAT), SALES_EVENT_AGENT_ORDER_APPROVED, _order_news(shop, held_id)),
            {"event_id": f"order-approval:{hold.id}:approved"},
        )
    ]


def test_nobody_is_told_when_the_shop_has_no_current_agent(
    app, client, db, monkeypatch, sales_agent_auth_headers, placer, shop, sample_product
):
    items = [{"product_id": sample_product.id, "quantity": 2}]
    order_id = place_visit_order(client, sales_agent_auth_headers, shop, items, "cash")["order"]["id"]
    _leaves(db, placer)
    pushes = spy_sales_pushes(monkeypatch)

    answer = _store_confirms(app, client, shop, order_id)

    assert answer["confirmation"] == {"status": "confirmed"}
    assert answer["order"]["status"] == OrderStatus.CONFIRMED.value
    assert pushes == []


# --------------------------------------------------------------------------- #
# A shop: its current agent, never the person who signed it up
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "happens, told",
    [(None, True), (_profile_off, False), (_account_inactive, False), (_leaves, False)],
    ids=["current", "profile_off", "account_inactive", "gone"],
)
def test_outlet_news_goes_only_to_a_current_agent(
    client, db, monkeypatch, admin_claim_headers, sales_agent_auth_headers, placer, second_agent, happens, told
):
    """The placer, a current agent with a chat, signed the shop up; the second agent has it now. When the second agent
    may not hear, the placer is not told instead."""
    outlet_id = register_prospect(client, sales_agent_auth_headers)["id"]
    pay_call(client, "POST", f"{OUTLETS}/{outlet_id}/request-activation", sales_agent_auth_headers)
    _assign(client, admin_claim_headers, outlet_id, second_agent)
    if happens is not None:
        happens(db, second_agent)
    pushes = spy_sales_pushes(monkeypatch)

    rejected = pay_call(
        client, "POST", f"{ADMIN_OUTLETS}/{outlet_id}/reject", admin_claim_headers, {"reason": "Incomplete"}
    )["outlet"]

    assert (rejected["stage"], rejected["rejected_reason"]) == ("prospect", "Incomplete")
    news = {"outlet_id": outlet_id, "outlet_name": "Bahor market", "reason": "Incomplete"}
    assert pushes == ([((int(SECOND_CHAT), SALES_EVENT_OUTLET_REJECTED, news), {})] if told else [])


# --------------------------------------------------------------------------- #
# Pay: that agent, or nobody
# --------------------------------------------------------------------------- #


def test_a_penalty_is_not_pushed_to_someone_who_left(
    client, db, monkeypatch, admin_user, admin_claim_headers, manager_claim_headers, sales_agent_user
):
    world = october_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)
    proposal = pay_call(
        client, "POST", PROPOSALS_URL, manager_claim_headers,
        incident_body(sales_agent_user, world.penalty_type_id, "2026-10-14"), status=201,
    )["proposal"]
    _leaves(db, sales_agent_user)
    pushes = spy_sales_pushes(monkeypatch)

    confirmed = pay_route(world, "POST", f"/penalties/{proposal['id']}/confirm", {})["penalty"]

    assert confirmed["status"] == "confirmed"
    assert pushes == []


@pytest.mark.parametrize("profile_on", [False, True], ids=["profile_off", "profile_left_on"])
def test_a_statement_is_not_pushed_to_someone_who_left(
    client, db, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, profile_on
):
    world = october_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)
    move_clock(world, local_at(2026, 11, 2, 10))
    pay_route(world, "POST", "/periods/2026-10/close")
    _leaves(db, sales_agent_user, profile_on=profile_on)
    pushes = spy_sales_pushes(monkeypatch)

    pay_route(world, "POST", "/periods/2026-10/approve")

    october = SalesPayPeriod.query.filter_by(month_start=date(2026, 10, 1)).one()
    assert october.status == "approved"
    statements = SalesPayStatement.query.filter_by(period_id=october.id)
    assert [row.agent_user_id for row in statements] == [sales_agent_user.id]
    assert pushes == []
