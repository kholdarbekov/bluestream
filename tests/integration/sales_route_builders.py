"""Setup for the staff sales route tests: outlets and visits made through the routes the staff bot calls, or, where
the approval path that normally sets a stage is driven elsewhere, a row inserted directly. Nothing here decides a
rule."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from business_app.models.corporate import (
    CorporateContract,
    CorporateContractProductPrice,
    CorporateContractStatus,
    CorporatePrepaymentAccount,
    CorporatePrepaymentBalance,
)
from business_app.models.sales import Outlet, OutletContact
from business_app.models.user import UserAddress
from shared.enums import CorporateContractTrackingMode
from tests.integration.test_staff_sales_outlets_api import BOT_PAYLOAD, OUTLETS
from tests.unit.test_outlet_dedupe import PIN

WORKPLACE_PAYLOAD = {
    "name": "Yashnobod ofis",
    "outlet_type": "workplace",
    "contact": {"name": "Dilnoza opa", "phone": "+998901112299", "role": "owner"},
    "latitude": PIN[0],
    "longitude": PIN[1],
    "address_text": "Chilonzor 5-kvartal, 44",
    "district": "chilanzar",
    "class": "A",
}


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


def fund_business_account(db, user_id, product):
    """An active workplace contract that covers `product` and has prepaid units behind it.

    Mirrors tests/integration/test_order_create_business_account_default.py::covered_contract --
    the repo's precedent for "this workplace may really settle on its business account". Outlet
    approval mints the WORKPLACE customer but no contract (only grocery stores get the AMOUNT
    one), so the coverage is set up here exactly as an admin would have.
    """
    contract = CorporateContract(
        user_id=user_id,
        contract_number=f"WP-{uuid4().hex[:10]}",
        name="Workplace coverage",
        status=CorporateContractStatus.ACTIVE,
        start_date=datetime.now(UTC) - timedelta(days=1),
        currency="UZS",
        is_active=True,
        tracking_mode=CorporateContractTrackingMode.UNITS,
    )
    db.session.add(contract)
    db.session.flush()
    db.session.add(
        CorporateContractProductPrice(
            contract_id=contract.id,
            product_id=product.id,
            business_account_unit_price=Decimal("15000.00"),
            cash_unit_price=Decimal("15000.00"),
            is_prepayment_eligible=True,
            is_active=True,
        )
    )
    account = CorporatePrepaymentAccount(contract_id=contract.id, is_active=True)
    db.session.add(account)
    db.session.flush()
    db.session.add(
        CorporatePrepaymentBalance(
            account_id=account.id,
            product_id=product.id,
            prepaid_units=Decimal("50.00"),
            reserved_units=Decimal("0.00"),
            consumed_units=Decimal("0.00"),
            is_active=True,
        )
    )
    db.session.commit()
    # Bound to the outlet's address(es), as the admin binds it (spec 2026-12-07 §3: a contract prices only its bound addresses).
    from business_app.services.corporate_contract_service import CorporateContractService

    CorporateContractService().set_contract_addresses(contract.id, [a.id for a in UserAddress.query.filter_by(user_id=user_id)])
    db.session.commit()
    return contract
