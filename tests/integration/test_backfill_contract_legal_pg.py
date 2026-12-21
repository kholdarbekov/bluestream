"""scripts/backfill_contract_legal.py on the migrated chain (spec §7 Phase 2 "Backfill" and "Verify after backfill";
plan Task 3, O2, Review Focus 4). The script is loaded by path and given the test's own Connection (plan, review_rows)
or DATABASE_URL (main, the runbook's path). It never overwrites a set value, and its output never carries a name or a
tax ID."""

import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from business_app.models.corporate import CorporateContract, CorporateContractAddress, CorporateContractStatus
from business_app.models.sales import Outlet
from shared.contract_legal import REVIEW_REASONS
from shared.enums import CorporateContractTrackingMode, EntitySubtype
from tests.integration.contract_pricing_factory import make_workplace
from tests.integration.staff_departure_builders import every_row
from tests.unit.test_shared_modules_load_without_the_backend import _load_without_the_backend
from tests.zone_address_builders import in_zone_address

pytestmark = pytest.mark.integration

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backfill_contract_legal.py"
NINE, FOURTEEN = "123456789", "12345678901234"
SPEC_REASONS = ["outlet_tax_id_nonconforming", "owner_tax_id_nonconforming"]


@pytest.fixture(scope="module")
def backfill():
    spec = importlib.util.spec_from_file_location("backfill_contract_legal", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _owner(pg_db, *, company_name, tax_id=None):
    owner, address = make_workplace(pg_db, subtype=EntitySubtype.GROCERY_STORE)
    owner.company_name, owner.tax_id = company_name, tax_id
    pg_db.session.commit()
    return owner, address


def _outlet(pg_db, owner, address, *, legal_form=None, tax_id=None):
    pg_db.session.add(
        Outlet(
            name=f"Shop {address.id}",
            outlet_type="grocery_store",
            stage="active",
            user_id=owner.id,
            address_id=address.id,
            legal_form=legal_form,
            tax_id=tax_id,
        )
    )
    pg_db.session.commit()


def _contract(pg_db, owner, *bound, name="19 litrlik suv", inn="", **legal):
    """A contract bound at `bound`, in that order: the first binding is the source outlet's address."""
    contract = CorporateContract(
        user_id=owner.id,
        contract_number=f"BF-{uuid4().hex[:10]}",
        name=name,
        status=CorporateContractStatus.ACTIVE,
        bank_details={"inn": inn},
        tracking_mode=CorporateContractTrackingMode.AMOUNT,
        **legal,
    )
    pg_db.session.add(contract)
    pg_db.session.flush()
    for address in bound:
        pg_db.session.add(CorporateContractAddress(contract_id=contract.id, address_id=address.id))
        pg_db.session.flush()
    pg_db.session.commit()
    return contract


def _spec_world(pg_db):
    """Spec §7 Phase 2: an outlet 'MChJ' / 'AB-123'. Approval copied the outlet tax ID onto the user too
    (outlet_service.py:968). Plus a clean office whose owner typed a dashed 9-digit STIR."""
    shop, shop_address = _owner(pg_db, company_name="Shop 7", tax_id="AB-123")
    _outlet(pg_db, shop, shop_address, legal_form="MChJ", tax_id="AB-123")
    spec = _contract(pg_db, shop, shop_address, name="Shop 7 (sales agent onboarding)")
    office, office_address = _owner(pg_db, company_name="Aqua Element", tax_id="123-456-789")
    return spec, _contract(pg_db, office, office_address)


def _stored(pg_db):
    pg_db.session.rollback()
    sql = "SELECT id, legal_name, legal_form, tax_id FROM corporate_contracts ORDER BY id"
    return [tuple(row) for row in pg_db.session.execute(text(sql))]


def _run(pg_db, backfill, capsys, *argv):
    pg_db.session.rollback()  # the script opens its own connection
    code = backfill.main(list(argv))
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured


def test_the_dry_run_plans_lists_the_review_and_writes_nothing(
    pg_db, backfill, ephemeral_pg_database, monkeypatch, capsys
):
    spec, clean = _spec_world(pg_db)
    nameless_owner, _ = _owner(pg_db, company_name=None)
    nameless = _contract(pg_db, nameless_owner, name="suv")  # dev contract 6's shape
    before = every_row(pg_db)

    assert backfill.plan(pg_db.session.connection()) == [
        {
            "id": spec.id,
            "legal_name": "Shop 7",
            "legal_form": "llc",
            "tax_id": None,
            "fields_to_fill": ["legal_name", "legal_form"],
            "fields_skipped": [],
            "review_reasons": SPEC_REASONS,
        },
        {
            "id": clean.id,
            "legal_name": "Aqua Element",
            "legal_form": None,
            "tax_id": NINE,
            "fields_to_fill": ["legal_name", "tax_id"],
            "fields_skipped": [],
            "review_reasons": [],
        },
        {
            "id": nameless.id,
            "legal_name": "suv",
            "legal_form": None,
            "tax_id": None,
            "fields_to_fill": ["legal_name"],
            "fields_skipped": [],
            "review_reasons": ["legal_name_from_contract_name"],
        },
    ]
    review = [
        {"contract_id": spec.id, "review_reasons": SPEC_REASONS},
        {"contract_id": nameless.id, "review_reasons": ["legal_name_from_contract_name"]},
    ]
    assert backfill.review_rows(pg_db.session.connection()) == review

    monkeypatch.setenv("DATABASE_URL", ephemeral_pg_database)
    code, out, captured = _run(pg_db, backfill, capsys)  # the runbook's dry run: no flag
    assert code == 0
    assert out == {
        "applied": False,
        "contracts": 3,
        "to_fill": {"legal_name": 3, "legal_form": 1, "tax_id": 1},
        "fills": [
            {"contract_id": spec.id, "fields": ["legal_name", "legal_form"]},
            {"contract_id": clean.id, "fields": ["legal_name", "tax_id"]},
            {"contract_id": nameless.id, "fields": ["legal_name"]},
        ],
        "skipped": [],
        "review": review,
        "legal_name_null_ids": [spec.id, clean.id, nameless.id],
    }
    for value in ("Shop 7", "Aqua Element", "AB-123", "AB123", NINE, "suv"):
        assert value not in captured.out + captured.err
    assert every_row(pg_db) == before


def test_apply_fills_only_null_columns_and_a_second_apply_writes_nothing(
    pg_db, backfill, ephemeral_pg_database, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", ephemeral_pg_database)
    spec, clean = _spec_world(pg_db)
    dual_owner, _ = _owner(pg_db, company_name="Other Co", tax_id="987654321")
    dual = _contract(pg_db, dual_owner, legal_name="Set By Dual Write", legal_form="jsc")  # tax_id still NULL
    pair_owner, pair_address = _owner(pg_db, company_name="Pair Co")
    _outlet(pg_db, pair_owner, pair_address, legal_form="OOO")
    pair = _contract(pg_db, pair_owner, pair_address, tax_id=FOURTEEN)  # 'llc' + 14 digits would break the CHECK

    code, out, _ = _run(pg_db, backfill, capsys, "--apply")

    assert code == 0
    assert out["written"] == {"contracts_updated": 4, "legal_name": 3, "legal_form": 1, "tax_id": 2, "failed": []}
    assert out["skipped"] == [{"contract_id": pair.id, "fields": ["legal_form"]}]
    assert out["legal_name_null_ids"] == []  # spec: SELECT id FROM corporate_contracts WHERE legal_name IS NULL → 0
    assert _stored(pg_db) == [
        (spec.id, "Shop 7", "llc", None),
        (clean.id, "Aqua Element", None, NINE),
        (dual.id, "Set By Dual Write", "jsc", "987654321"),
        (pair.id, "Pair Co", None, FOURTEEN),
    ]

    between_owner, _ = _owner(pg_db, company_name="Other Name", tax_id="111111111")
    between = _contract(pg_db, between_owner, legal_name="Dual Name", legal_form="yatt", tax_id=FOURTEEN)
    before = every_row(pg_db)

    code, again, _ = _run(pg_db, backfill, capsys, "--apply")

    assert code == 0
    assert again["written"] == {"contracts_updated": 0, "legal_name": 0, "legal_form": 0, "tax_id": 0, "failed": []}
    assert every_row(pg_db) == before
    assert _stored(pg_db)[-1] == (between.id, "Dual Name", "yatt", FOURTEEN)


def test_review_rows_carry_ids_and_codes_and_the_first_bound_outlet_is_the_source(pg_db, backfill):
    chain, first_address = _owner(pg_db, company_name="Shop Chain")
    branch_address = in_zone_address(pg_db, chain.id, title="Branch")
    pg_db.session.commit()
    _outlet(pg_db, chain, first_address, legal_form="Kooperativ", tax_id=NINE)  # the lower outlet id
    _outlet(pg_db, chain, branch_address, legal_form="MChJ", tax_id="987654321")
    contract = _contract(pg_db, chain, branch_address, first_address, inn="111111111")  # the branch is bound first
    quiet_owner, quiet_address = _owner(pg_db, company_name="Quiet Co")
    _outlet(pg_db, quiet_owner, quiet_address, legal_form="OOO", tax_id="555555555")  # same owner, address not bound
    quiet = _contract(pg_db, quiet_owner)

    rows = {row["id"]: row for row in backfill.plan(pg_db.session.connection())}
    assert (rows[contract.id]["legal_form"], rows[contract.id]["tax_id"]) == ("llc", "987654321")
    assert (rows[quiet.id]["legal_form"], rows[quiet.id]["tax_id"], rows[quiet.id]["review_reasons"]) == (
        None,
        None,
        [],
    )
    review = backfill.review_rows(pg_db.session.connection())
    assert review == [{"contract_id": contract.id, "review_reasons": ["inn_differs", "several_outlets"]}]
    assert all(set(row) == {"contract_id", "review_reasons"} for row in review)
    assert all(set(row["review_reasons"]) <= set(REVIEW_REASONS) for row in review)


def test_a_refused_contract_exits_1_and_the_others_are_still_written(
    pg_db, backfill, ephemeral_pg_database, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", ephemeral_pg_database)
    bad_owner, _ = _owner(pg_db, company_name="Bad Pair Co")
    bad = _contract(pg_db, bad_owner)
    good_owner, _ = _owner(pg_db, company_name="Good Co")
    good = _contract(pg_db, good_owner)
    real_plan = backfill.plan

    def plan_with_a_bad_pair(conn):  # a row the real plan never proposes: an LLC with a 14-digit tax ID
        return [
            (
                dict(row, legal_form="llc", tax_id=FOURTEEN, fields_to_fill=["legal_name", "legal_form", "tax_id"])
                if row["id"] == bad.id
                else row
            )
            for row in real_plan(conn)
        ]

    monkeypatch.setattr(backfill, "plan", plan_with_a_bad_pair)
    code, out, captured = _run(pg_db, backfill, capsys, "--apply")

    assert code == 1
    assert out["written"]["failed"] == [
        {"contract_id": bad.id, "error": "CheckViolation", "constraint": "ck_corporate_contracts_tax_id"}
    ]
    assert out["written"]["contracts_updated"] == 1
    assert f"FAILED: 1 contract(s) not filled: {bad.id}" in captured.err
    assert FOURTEEN not in captured.out + captured.err
    assert _stored(pg_db) == [(bad.id, None, None, None), (good.id, "Good Co", None, None)]


def test_main_without_a_database_url_exits_1(backfill, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert backfill.main([]) == 1
    assert "DATABASE_URL is not set" in capsys.readouterr().err


def test_the_script_never_imports_business_app():
    result = _load_without_the_backend("scripts.backfill_contract_legal")
    assert result.returncode == 0, result.stderr
