"""Setup for the staff sales route tests: outlets and visits made through the routes the staff bot calls, or, where
the approval path that normally sets a stage is driven elsewhere, a row inserted directly. Nothing here decides a
rule."""

from business_app.models.sales import Outlet, OutletContact
from tests.integration.test_staff_sales_outlets_api import BOT_PAYLOAD, OUTLETS
from tests.unit.test_outlet_dedupe import PIN


def outlet_row(db, agent, *, name, stage="prospect", phone="+998901112266"):
    contact = OutletContact(name="Olim aka", role="owner", is_primary=True, phone=phone)
    outlet = Outlet(
        name=name,
        outlet_type="grocery_store",
        stage=stage,
        latitude=PIN[0],
        longitude=PIN[1],
        assigned_agent_user_id=agent.id,
        onboarded_by_user_id=agent.id,
        contacts=[contact],
    )
    db.session.add(outlet)
    db.session.commit()
    return outlet


def register_prospect(client, headers, payload=None):
    """A freshly registered shop: stage `prospect`, one primary contact, the outlet's own pin."""
    created = client.post(OUTLETS, json=payload or BOT_PAYLOAD, headers=headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    return created.get_json()["data"]["outlet"]


def approved_outlet(client, agent_headers, operator_headers, payload=None):
    """A live outlet: created by the agent, activated by the operator, so it carries BOTH a
    `user_id` and an `address_id` -- the two columns every money route gates on."""
    created = client.post(OUTLETS, json=payload or BOT_PAYLOAD, headers=agent_headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    outlet = created.get_json()["data"]["outlet"]
    requested = client.post(f"{OUTLETS}/{outlet['id']}/request-activation", headers=agent_headers)
    assert requested.status_code == 200, requested.get_data(as_text=True)
    approved = client.post(f"{OUTLETS}/{outlet['id']}/approve", json={}, headers=operator_headers)
    assert approved.status_code == 200, approved.get_data(as_text=True)
    return approved.get_json()["data"]["outlet"]


def start_visit(client, headers, outlet_id):
    started = client.post(f"{OUTLETS}/{outlet_id}/visits", headers=headers)
    assert started.status_code == 201, started.get_data(as_text=True)
    return started.get_json()["data"]["visit"]
