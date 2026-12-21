"""REAL POSTGRES: a new contract carries its legal name, form and tax ID, and bad legal data never fails it
(spec 2026-12-15 §7 Phase 2 "Dual-write", §5.7 Outlets row; plan Task 4).

Driven through the doors the clients use: the staff bot creates the shop, the admin's Edit outlet modal types the
legal form and tax ID (the only writer of those two outlet columns), the bot requests activation, and the operator
(staff bot) or the admin (Outlets page) approves. The tax-ID CHECK exists only on Postgres (ruling R4), so every
case here runs on `pg_db`. A value that does not fit is written as NULL, and the contract shows on the computed
review list (`scripts/backfill_contract_legal.py::review_rows`, O2) and in one value-free log line.
"""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import current_app

from business_app.models.corporate import CorporateContract
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.services import corporate_contract_service as contracts_module
from shared.enums import EntitySubtype, UserRole, UserType
from tests.integration.contract_pricing_factory import make_workplace
from tests.integration.pg_race_harness import admin_bearer, bearer, make_user
from tests.integration.test_staff_sales_outlets_api import BOT_PAYLOAD, OUTLETS
from tests.log_capture import captured_records
from tests.unit.test_outlet_dedupe import FAR, _customer
from tests.unit.test_sales_agent_role import make_sales_agent_user

pytestmark = pytest.mark.integration

ADMIN_OUTLETS = "/api/v1/admin/sales/outlets"
CONTRACTS = "/api/v1/admin/corporate/contracts"
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backfill_contract_legal.py"
BOTH_BAD = {"outlet_tax_id_nonconforming", "owner_tax_id_nonconforming"}


def _world(pg_db):
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]  # `pg_app` is built without the suite's REDIS_URL
    agent = make_sales_agent_user(pg_db, phone="+998790000201", staff_roles=["sales_agent"])
    pg_db.session.add(SalesAgentProfile(user_id=agent.id, districts=["chilanzar"]))
    pg_db.session.commit()
    operator = make_user(pg_db, "+998790000202", role=UserRole.OPERATOR, user_type=UserType.STAFF)
    admin = make_user(pg_db, "+998790000203", role=UserRole.ADMIN, user_type=UserType.STAFF)
    return SimpleNamespace(
        client=current_app.test_client(), agent=bearer(agent), operator=bearer(operator), admin=admin_bearer(admin)
    )


def _shop(w, legal, payload=BOT_PAYLOAD):
    """The bot registers the shop, the admin types its legal data, the bot asks for activation."""
    created = w.client.post(OUTLETS, json=payload, headers=w.agent)
    assert created.status_code == 201, created.get_data(as_text=True)
    outlet_id = created.get_json()["data"]["outlet"]["id"]
    edited = w.client.put(f"{ADMIN_OUTLETS}/{outlet_id}", json=legal, headers=w.admin)
    assert edited.status_code == 200, edited.get_data(as_text=True)
    requested = w.client.post(f"{OUTLETS}/{outlet_id}/request-activation", headers=w.agent)
    assert requested.status_code == 200, requested.get_data(as_text=True)
    return outlet_id


def _approve(w, outlet_id, door, *, attach=False):
    if door == "staff":
        return w.client.post(
            f"{OUTLETS}/{outlet_id}/approve", json={"attach": True} if attach else {}, headers=w.operator
        )
    body = {"contract_number": None, "attach": attach}
    return w.client.post(f"{ADMIN_OUTLETS}/{outlet_id}/approve", json=body, headers=w.admin)


def _contract_of(pg_db, outlet_id):
    pg_db.session.expire_all()
    outlet = pg_db.session.get(Outlet, outlet_id)
    return CorporateContract.query.filter_by(user_id=outlet.user_id).one()


def _backfill():
    """Task 3's script, loaded by path."""
    spec = importlib.util.spec_from_file_location("backfill_contract_legal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _review(pg_db, contract_id):
    """The review rows naming this contract, as reason sets (Task 3's computed list, O2)."""
    rows = _backfill().review_rows(pg_db.session.connection())
    pg_db.session.rollback()
    return [set(row["review_reasons"]) for row in rows if row["contract_id"] == contract_id]


def _review_lines(records):
    return [r for r in records if r.getMessage().startswith("contract_legal_review ")]


def _assert_value_free(lines, *values):
    for record in lines:
        assert record.getMessage() == (
            f"contract_legal_review contract_id={record.contract_id} reasons={','.join(record.review_reasons)}"
        )
        written = repr((record.getMessage(), record.args, record.contract_id, record.review_reasons))
        assert all(value not in written for value in values), written


@pytest.mark.parametrize("door", ["staff", "admin"])
def test_the_spec_approval_maps_the_form_and_lists_the_bad_tax_id(pg_app, pg_db, door):
    """Spec §7 Phase 2: MChJ + AB-123 → 200, legal_form 'llc', tax_id NULL, one review row. `_create_customer` copies
    'AB-123' onto the new account too (it passes the user validator), so both tax-ID sources are listed."""
    w = _world(pg_db)
    outlet_id = _shop(w, {"legal_form": "MChJ", "tax_id": "AB-123"})

    with captured_records(contracts_module.logger) as records:
        approved = _approve(w, outlet_id, door)

    assert approved.status_code == 200, approved.get_data(as_text=True)
    assert approved.get_json()["data"]["outlet"]["stage"] == "active"
    contract = _contract_of(pg_db, outlet_id)
    assert (contract.legal_name, contract.legal_form, contract.tax_id) == ("Bahor market", "llc", None)
    assert _review(pg_db, contract.id) == [BOTH_BAD]
    lines = _review_lines(records)
    assert [(r.contract_id, set(r.review_reasons)) for r in lines] == [(contract.id, BOTH_BAD)]
    _assert_value_free(lines, "AB-123", "AB123", "Bahor", "MChJ")


@pytest.mark.parametrize("door", ["staff", "admin"])
def test_a_conforming_outlet_tax_id_is_copied_and_lists_nothing(pg_app, pg_db, door):
    w = _world(pg_db)
    outlet_id = _shop(w, {"legal_form": "MChJ", "tax_id": "123456789"})

    with captured_records(contracts_module.logger) as records:
        approved = _approve(w, outlet_id, door)

    assert approved.status_code == 200, approved.get_data(as_text=True)
    contract = _contract_of(pg_db, outlet_id)
    assert (contract.legal_name, contract.legal_form, contract.tax_id) == ("Bahor market", "llc", "123456789")
    assert _review(pg_db, contract.id) == []
    assert _review_lines(records) == []


@pytest.mark.parametrize(
    "legal, form, tax_id, reasons",
    [
        pytest.param({"legal_form": "ООО", "tax_id": "123456789"}, "llc", "123456789", None, id="cyrillic-ooo-maps"),
        pytest.param(
            {"legal_form": "Кооператив", "tax_id": "123456789"},
            None,
            "123456789",
            {"legal_form_unmapped"},
            id="cyrillic-unmapped",
        ),
        pytest.param({"legal_form": "MChJ", "tax_id": "12345678901234567890"}, "llc", None, BOTH_BAD, id="20-chars"),
        pytest.param({"legal_form": "MChJ", "tax_id": "12345678901234"}, "llc", None, BOTH_BAD, id="14-digits-llc"),
    ],
)
def test_garbage_legal_data_never_fails_approval(pg_app, pg_db, legal, form, tax_id, reasons):
    """Review Focus 2. Every value reaches the contract step (each passes the user validator on the way), and none
    may 500 there: the 14-digit ID under an LLC form is exactly the pair the CHECK refuses."""
    w = _world(pg_db)
    outlet_id = _shop(w, legal)

    with captured_records(contracts_module.logger) as records:
        approved = _approve(w, outlet_id, "staff")

    assert approved.status_code == 200, approved.get_data(as_text=True)
    contract = _contract_of(pg_db, outlet_id)
    assert (contract.legal_form, contract.tax_id) == (form, tax_id)
    assert _review(pg_db, contract.id) == ([reasons] if reasons else [])
    lines = _review_lines(records)
    assert [set(r.review_reasons) for r in lines] == ([reasons] if reasons else [])
    _assert_value_free(lines, legal["tax_id"], legal["legal_form"])


def test_a_slash_tax_id_on_a_linked_account_never_fails_the_contract_step(pg_app, pg_db):
    """A new account refuses '123/456789' at the customer step (D-c), so the slash reaches the contract step only
    when approval silently links an existing grocery customer that has no outlet."""
    w = _world(pg_db)
    outlet_id = _shop(w, {"legal_form": "MChJ", "tax_id": "123/456789"})
    _customer(pg_db, BOT_PAYLOAD["contact"]["phone"], company="Bahor", subtype=EntitySubtype.GROCERY_STORE)

    with captured_records(contracts_module.logger) as records:
        approved = _approve(w, outlet_id, "admin")

    assert approved.status_code == 200, approved.get_data(as_text=True)
    contract = _contract_of(pg_db, outlet_id)
    assert (contract.legal_name, contract.legal_form, contract.tax_id) == ("Bahor", "llc", None)
    assert _review(pg_db, contract.id) == [{"outlet_tax_id_nonconforming"}]
    lines = _review_lines(records)
    assert [set(r.review_reasons) for r in lines] == [{"outlet_tax_id_nonconforming"}]
    _assert_value_free(lines, "123/456789", "123456789")


def test_a_branch_approval_writes_no_legal_fields(pg_app, pg_db):
    """A branch joins the chain's contract (`outlet_service.py:1812`) without `create_contract`. Phase 2 copies
    nothing onto that contract; the review list shows that two outlets now sit under it."""
    w = _world(pg_db)
    first_id = _shop(w, {"legal_form": "MChJ", "tax_id": "123456789"})
    assert _approve(w, first_id, "staff").status_code == 200
    contract = _contract_of(pg_db, first_id)
    assert (contract.legal_name, contract.legal_form, contract.tax_id) == ("Bahor market", "llc", "123456789")

    branch_payload = {
        **BOT_PAYLOAD,
        "name": "Bahor market 2",
        "latitude": FAR[0],
        "longitude": FAR[1],
        "address_text": "Yunusobod 4-kvartal, 7",
        "force": True,
    }
    branch_id = _shop(w, {"legal_form": "YaTT", "tax_id": "98765432101234"}, payload=branch_payload)
    with captured_records(contracts_module.logger) as records:
        attached = _approve(w, branch_id, "staff", attach=True)

    assert attached.status_code == 200, attached.get_data(as_text=True)
    joined = _contract_of(pg_db, branch_id)
    assert joined.id == contract.id
    assert (joined.legal_name, joined.legal_form, joined.tax_id) == ("Bahor market", "llc", "123456789")
    assert _review_lines(records) == []
    [reasons] = _review(pg_db, contract.id)
    assert "several_outlets" in reasons


@pytest.mark.parametrize("inn, reasons", [("", None), ("987654321", {"inn_differs"})], ids=["no-inn", "inn-differs"])
def test_admin_contract_create_fills_legal_fields_from_the_owner(pg_app, pg_db, inn, reasons):
    """The Contracts page's create body (`buildContractPayload`). The owner's company and 9-digit tax ID fill the
    contract; the form's `bank_details.inn` is never copied (O3), only listed when it differs."""
    w = _world(pg_db)
    user, office = make_workplace(pg_db)
    user.tax_id = "123456789"
    pg_db.session.commit()
    body = {
        "user_id": user.id,
        "contract_number": f"LEGAL-{inn or 'NONE'}",
        "name": "Ofis suvi",
        "status": "active",
        "currency": "UZS",
        "notes": "",
        "address_ids": [office.id],
        "is_active": True,
        "is_loyalty_points_eligible": False,
        "allows_debt": False,
        "bank_details": {"account_number": "", "bank_name": "", "mfo": "", "inn": inn},
    }

    with captured_records(contracts_module.logger) as records:
        created = w.client.post(CONTRACTS, json=body, headers=w.admin)

    assert created.status_code == 201, created.get_data(as_text=True)
    pg_db.session.expire_all()
    contract = CorporateContract.query.filter_by(contract_number=body["contract_number"]).one()
    assert (contract.legal_name, contract.legal_form, contract.tax_id) == ("Dual Price Co", None, "123456789")
    assert _review(pg_db, contract.id) == ([reasons] if reasons else [])
    lines = _review_lines(records)
    assert [set(r.review_reasons) for r in lines] == ([reasons] if reasons else [])
    _assert_value_free(lines, "123456789", "987654321", "Dual Price Co")


def test_a_numeric_contract_name_from_a_direct_api_call_still_creates_the_contract(pg_app, pg_db):
    """The create route reads raw JSON with no schema, so a caller may send `"name": 5`. Postgres casts it into the
    varchar column as before Phase 2; the dual-write reads it as text and never raises (owner with no company)."""
    w = _world(pg_db)
    user, office = make_workplace(pg_db)
    user.company_name = None
    pg_db.session.commit()
    body = {
        "user_id": user.id,
        "contract_number": "LEGAL-NUMERIC-NAME",
        "name": 5,
        "status": "active",
        "currency": "UZS",
        "address_ids": [office.id],
        "is_active": True,
    }

    created = w.client.post(CONTRACTS, json=body, headers=w.admin)

    assert created.status_code == 201, created.get_data(as_text=True)
    pg_db.session.expire_all()
    contract = CorporateContract.query.filter_by(contract_number=body["contract_number"]).one()
    assert (contract.name, contract.legal_name, contract.legal_form, contract.tax_id) == ("5", "5", None, None)
    assert _review(pg_db, contract.id) == [{"legal_name_from_contract_name"}]


def test_an_admin_contract_on_an_outlet_address_equals_what_the_backfill_plans(pg_app, pg_db):
    """R11: one source rule, two writers. The Contracts page binds a contract at a shop's address; the dual-write
    reads that outlet exactly as the backfill's plan() does for the same contract, so they propose the same values."""
    w = _world(pg_db)
    user, shop = make_workplace(pg_db, subtype=EntitySubtype.GROCERY_STORE)
    user.tax_id = "987654321"
    pg_db.session.add(
        Outlet(
            name="Shop R11",
            outlet_type="grocery_store",
            stage="active",
            user_id=user.id,
            address_id=shop.id,
            legal_form="OOO",
            tax_id="123456789",
        )
    )
    pg_db.session.commit()
    body = {
        "user_id": user.id,
        "contract_number": "LEGAL-R11",
        "name": "Do'kon suvi",
        "status": "active",
        "currency": "UZS",
        "notes": "",
        "address_ids": [shop.id],
        "is_active": True,
        "is_loyalty_points_eligible": False,
        "allows_debt": False,
        "bank_details": {"account_number": "", "bank_name": "", "mfo": "", "inn": ""},
    }

    created = w.client.post(CONTRACTS, json=body, headers=w.admin)

    assert created.status_code == 201, created.get_data(as_text=True)
    pg_db.session.expire_all()
    contract = CorporateContract.query.filter_by(contract_number=body["contract_number"]).one()
    stored = (contract.legal_name, contract.legal_form, contract.tax_id)
    [planned] = [row for row in _backfill().plan(pg_db.session.connection()) if row["id"] == contract.id]
    pg_db.session.rollback()
    assert stored == (planned["legal_name"], planned["legal_form"], planned["tax_id"])
    assert stored == ("Dual Price Co", "llc", "123456789")  # the outlet's form and tax ID come first (spec §7)
    assert planned["fields_to_fill"] == []
    assert planned["review_reasons"] == ["tax_id_sources_differ"]
