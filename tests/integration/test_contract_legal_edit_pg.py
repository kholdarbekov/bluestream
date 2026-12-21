"""REAL POSTGRES: the legal edit stores what the CHECK accepts and refuses before the CHECK can, also when two
admins race (Task 2, R4). Bodies are the Contracts page's (`_ui_payload`)."""

import os

import pytest
from flask import current_app
from sqlalchemy import text

from business_app.services.corporate_contract_service import CorporateContractService
from shared.enums import EntitySubtype, UserRole, UserType
from tests.integration.pg_race_harness import admin_bearer, double_tap, make_user
from tests.integration.test_contract_admin_edit_api import _ui_payload, form_start
from tests.integration.test_customer_kind_parity_script_pg import _contract, _person

pytestmark = pytest.mark.integration


def _legal_row(pg_db, contract_id):
    return tuple(
        pg_db.session.execute(
            text("SELECT legal_form, tax_id FROM corporate_contracts WHERE id = :id"), {"id": contract_id}
        ).one()
    )


def _world(pg_db, phone):
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    owner, office = _person(pg_db, user_type=UserType.ENTITY, subtype=EntitySubtype.WORKPLACE, company="Pg Co")
    contract = _contract(pg_db, owner, bind_to=office)
    form_start(contract, days_ago=30)  # a form-made start: the page's body then differs only by the legal change
    pg_db.session.commit()
    admin = make_user(pg_db, phone, role=UserRole.ADMIN, user_type=UserType.STAFF)
    return contract, admin, f"/api/v1/admin/corporate/contracts/{contract.id}"


def test_legal_edit_round_trip_on_postgres(pg_db):
    contract, admin, url = _world(pg_db, "+998790000311")
    client = current_app.test_client()
    unchanged = _ui_payload(contract)

    saved = client.put(
        url,
        json=_ui_payload(contract, legal_name="Pg Co", legal_form="yatt", tax_id="1234567890 1234"),
        headers=admin_bearer(admin),
    )
    refused = client.put(url, json=_ui_payload(contract, legal_form="llc"), headers=admin_bearer(admin))

    assert saved.status_code == 200, saved.get_json()
    assert refused.status_code == 400 and refused.get_json()["data"]["error_code"] == "CONTRACT_LEGAL_INVALID"
    assert _legal_row(pg_db, contract.id) == ("yatt", "12345678901234")
    pg_db.session.expire_all()
    assert _ui_payload(contract) == unchanged  # only the legal fields moved: the page's body is the same as before


def test_two_admins_legal_edits_are_checked_one_after_the_other(pg_app, pg_db, monkeypatch, no_new_deadlocks):
    """Stored yatt + 9 digits. A picks llc (fits 9 digits), B types 14 digits (fits yatt). Without the row lock both
    checks pass on the stored values and the later UPDATE breaks ck_corporate_contracts_tax_id: a 500."""
    contract, admin, url = _world(pg_db, "+998790000312")
    pg_db.session.execute(
        text(
            "UPDATE corporate_contracts SET legal_name = 'Pg Co', legal_form = 'yatt', "
            "tax_id = '123456789' WHERE id = :id"
        ),
        {"id": contract.id},
    )
    pg_db.session.commit()
    form_edit = _ui_payload(contract, legal_form="llc")
    tax_edit = _ui_payload(contract, tax_id="12345678901234")
    headers = admin_bearer(admin)

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=CorporateContractService,
        held_method="get_contract_by_id",
        first_tap=lambda client: client.put(url, json=form_edit, headers=headers),
        second_tap=lambda client: client.put(url, json=tax_edit, headers=headers),
    )

    assert first[0] == 200, first
    assert second[0] == 400 and second[1]["data"]["error_code"] == "CONTRACT_LEGAL_INVALID", second
    assert second[1]["data"]["details"] == {"field": "tax_id", "reason": "tax_id_nonconforming"}
    assert _legal_row(pg_db, contract.id) == ("llc", "123456789")
