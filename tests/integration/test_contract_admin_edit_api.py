"""The admin's contract edit (plan 2026-12-21 Phase 3, Task 2; O4, O6, O7, R4, R9), through
PUT /api/v1/admin/corporate/contracts/<id> with the payload the Contracts page builds (buildContractPayload)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from business_app import db as _db
from business_app.models.audit import AuditLog
from business_app.models.corporate import CorporateContract
from business_app.services.corporate_contract_service import CorporateContractService
from shared.contract_legal import LEGAL_FORMS
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace

pytestmark = pytest.mark.integration
BASE = "/api/v1/admin/corporate/contracts"
COPY = CorporateContractService.REFUSAL_COPY


@pytest.fixture
def world(db, sample_product):
    user, _office = make_workplace(db)
    contract, _ = make_contract(db, user, sample_product)
    form_start(contract)
    contract.legal_name, contract.legal_form, contract.tax_id = "Dual Price Co", None, None
    _db.session.commit()
    return user, contract


def form_start(contract, days_ago=1):
    """A contract saved from the Contracts page starts at midnight UTC: the form sends a date, never a time. The
    factories' `now - N days` start carries a time of day, which the page's first save would move to midnight."""
    day = (datetime.now(UTC) - timedelta(days=days_ago)).date()
    contract.start_date = datetime(day.year, day.month, day.day, tzinfo=UTC)


def _ui_payload(contract, **changes):
    """The body the page sends on an edit: handleOpenEditModal fills the form from the stored contract (the detail
    GET's `to_dict`), then buildContractPayload (CorporateContracts.js) builds it. Empty dates are left out
    (`values.end_date || undefined`); legal keys only when touched (R4), so they come in `changes`."""
    stored = contract.to_dict()
    bank = stored.get("bank_details") or {}
    payload = {
        "user_id": stored["user_id"],
        "contract_number": stored["contract_number"],
        "name": stored["name"],
        "status": stored["status"],
        "currency": stored.get("currency") or "UZS",
        "notes": stored.get("notes") or "",
        "is_active": stored["is_active"] is not False,
        "is_loyalty_points_eligible": stored["is_loyalty_points_eligible"] is True,
        "allows_debt": stored["allows_debt"] is True,
        "bank_details": {key: bank.get(key) or "" for key in ("account_number", "bank_name", "mfo", "inn")},
    }
    for field in ("start_date", "end_date"):
        if stored.get(field):
            payload[field] = stored[field].split("T")[0]
    return {**payload, **changes}


def _put(app, admin_user, contract, payload):
    return app.test_client().put(f"{BASE}/{contract.id}", json=payload, headers=admin_headers(app, admin_user))


def _stored(contract_id):
    _db.session.expire_all()
    c = _db.session.get(CorporateContract, contract_id)
    return c.user_id, c.contract_number, c.legal_name, c.legal_form, c.tax_id


def _refused(resp, code, text, details=None):
    body = resp.get_json()
    assert resp.status_code == 400, body
    assert body["errors"] == [text]
    assert body["data"]["error_code"] == code
    assert body["data"].get("details") == details


def test_edit_saves_the_legal_fields_the_admin_touched(app, world, admin_user):
    _user, contract = world
    resp = _put(
        app,
        admin_user,
        contract,
        _ui_payload(contract, legal_name="  Dual Price Co LLC ", legal_form="llc", tax_id="123 456-789"),
    )
    assert resp.status_code == 200, resp.get_json()
    shown = resp.get_json()["data"]["contract"]
    assert (shown["legal_name"], shown["legal_form"], shown["tax_id"]) == ("Dual Price Co LLC", "llc", "123456789")
    assert _stored(contract.id)[2:] == ("Dual Price Co LLC", "llc", "123456789")


def test_a_save_without_legal_keys_keeps_them(app, world, admin_user):
    _user, contract = world
    contract.legal_name = None  # a stored gap never blocks an unrelated save (R4)
    _db.session.commit()
    assert _put(app, admin_user, contract, _ui_payload(contract, notes="Gate 2")).status_code == 200
    assert _stored(contract.id)[2:] == (None, None, None)


@pytest.mark.parametrize(
    "legal, field, reason, text",
    [
        ({"legal_name": "  "}, "legal_name", "legal_name_required", "Enter the legal name."),
        (
            {"legal_name": "x" * 256},
            "legal_name",
            "legal_name_too_long",
            "The legal name is too long: at most 255 characters.",
        ),
        ({"legal_form": "OOO"}, "legal_form", "legal_form_unknown", "Choose a legal form from the list."),
        (
            {"legal_form": "llc", "tax_id": "12345678901234"},
            "tax_id",
            "tax_id_nonconforming",
            COPY["api.corporate.error.tax_id_nonconforming"],
        ),
    ],
)
def test_a_legal_refusal_names_the_field_and_writes_nothing(app, world, admin_user, legal, field, reason, text):
    _user, contract = world
    before = _stored(contract.id)
    _refused(
        _put(app, admin_user, contract, _ui_payload(contract, **legal)),
        "CONTRACT_LEGAL_INVALID",
        text,
        {"field": field, "reason": reason},
    )
    assert _stored(contract.id) == before


def test_form_only_change_rechecks_the_stored_tax_id(app, world, admin_user):  # Review Focus 1
    _user, contract = world
    contract.legal_form, contract.tax_id = "yatt", "12345678901234"
    _db.session.commit()
    _refused(
        _put(app, admin_user, contract, _ui_payload(contract, legal_form="llc")),
        "CONTRACT_LEGAL_INVALID",
        COPY["api.corporate.error.tax_id_nonconforming"],
        {"field": "tax_id", "reason": "tax_id_nonconforming"},
    )
    assert _stored(contract.id)[3:] == ("yatt", "12345678901234")


def test_the_contact_is_locked(app, world, admin_user, db):
    user, contract = world
    other, _ = make_workplace(db)
    text = "A contract's customer can't be changed. End this contract and create a new one for the other customer."
    _refused(_put(app, admin_user, contract, _ui_payload(contract, user_id=other.id)), "CONTRACT_CONTACT_LOCKED", text)
    _refused(_put(app, admin_user, contract, _ui_payload(contract, user_id=None)), "CONTRACT_CONTACT_LOCKED", text)
    assert _put(app, admin_user, contract, _ui_payload(contract, user_id=str(user.id))).status_code == 200
    assert _stored(contract.id)[0] == user.id


def test_the_number_is_locked(app, world, admin_user):
    _user, contract = world
    number = contract.contract_number
    _refused(
        _put(app, admin_user, contract, _ui_payload(contract, contract_number="C-NEW")),
        "CONTRACT_NUMBER_LOCKED",
        "A contract's number can't be changed.",
    )
    assert _put(app, admin_user, contract, _ui_payload(contract, contract_number=f" {number} ")).status_code == 200
    assert _stored(contract.id)[1] == number


def test_a_stored_number_with_spaces_still_saves(app, world, admin_user):
    """create_contract stores the number as typed, spaces included; the edit form re-sends it from its disabled
    input. The lock compares both sides stripped, so such a contract can still be edited and ended (F1)."""
    _user, contract = world
    contract.contract_number = f"{contract.contract_number} "
    _db.session.commit()
    resp = _put(app, admin_user, contract, _ui_payload(contract, notes="Gate 2"))
    assert resp.status_code == 200, resp.get_json()
    assert _stored(contract.id)[1] == contract.contract_number  # stored as it was, never rewritten
    _refused(
        _put(app, admin_user, contract, _ui_payload(contract, contract_number="C-OTHER ")),
        "CONTRACT_NUMBER_LOCKED",
        "A contract's number can't be changed.",
    )


def test_a_body_without_the_customer_or_the_number_skips_the_locks(app, world, admin_user):
    _user, contract = world
    body = {k: v for k, v in _ui_payload(contract, notes="Gate 3").items() if k not in ("user_id", "contract_number")}
    resp = _put(app, admin_user, contract, body)
    assert resp.status_code == 200, resp.get_json()
    assert _stored(contract.id)[:2] == (contract.user_id, contract.contract_number)


def test_a_save_writes_one_audit_row_without_names_or_notes(app, world, admin_user):
    _user, contract = world
    resp = _put(
        app,
        admin_user,
        contract,
        _ui_payload(
            contract, status="suspended", notes="call Rustam first", legal_name="Dual Price Co LLC", legal_form="llc"
        ),
    )
    assert resp.status_code == 200, resp.get_json()
    row = AuditLog.query.filter_by(
        resource_type="corporate_contract", resource_id=str(contract.id), action="corporate_contract_updated"
    ).one()
    assert row.old_values == {"status": "active", "legal_form": None}
    assert row.new_values == {"status": "suspended", "legal_form": "llc"}
    assert row.additional_data["changed_fields"] == ["legal_form", "legal_name", "notes", "status"]
    assert row.additional_data["actor_user_id"] == admin_user.id
    dumped = json.dumps([row.old_values, row.new_values, row.additional_data])
    assert "Rustam" not in dumped and "Dual Price Co" not in dumped


def test_an_unchanged_save_writes_no_audit_row(app, world, admin_user):
    _user, contract = world
    assert _put(app, admin_user, contract, _ui_payload(contract)).status_code == 200
    # Only this task's actions: make_contract's binding already wrote a corporate_contract_addresses_set row.
    assert (
        AuditLog.query.filter(
            AuditLog.resource_type == "corporate_contract",
            AuditLog.resource_id == str(contract.id),
            AuditLog.action.in_(("corporate_contract_updated", "corporate_contract_ended")),
        ).count()
        == 0
    )


def test_detail_publishes_the_legal_fields_and_the_form_choices(app, world, admin_user):
    _user, contract = world
    contract.legal_form, contract.tax_id = "llc", "123456789"
    _db.session.commit()
    data = app.test_client().get(f"{BASE}/{contract.id}", headers=admin_headers(app, admin_user)).get_json()["data"]
    assert (data["contract"]["legal_name"], data["contract"]["legal_form"], data["contract"]["tax_id"]) == (
        "Dual Price Co",
        "llc",
        "123456789",
    )
    assert data["legal_form_choices"] == list(LEGAL_FORMS)
