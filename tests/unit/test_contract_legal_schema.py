"""Migration 7b3e9d1f4a62 keeps FROZEN copies of shared/contract_legal.py (a migration never imports a live rule);
the model builds its CHECKs from the live module. Both are pinned here, so a change to O1 (TAX_ID_PATTERNS) or to
LEGAL_FORMS fails until the frozen copy follows. The migrated schema itself: tests/integration/
test_contract_legal_pg_constraints.py."""

from importlib import import_module

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from business_app.models.corporate import CorporateContract
from business_app.models.sales import _quoted
from shared.contract_legal import LEGAL_FORMS, tax_id_check_sql
from tests.unit.test_sales_pay_vocabulary import _check_sql

pytestmark = pytest.mark.unit

MIGRATION = "business_app.migrations.versions.20261222_1000_add_contract_legal_fields"


def test_the_migration_chains_on_the_previous_head():
    migration = import_module(MIGRATION)
    assert (migration.revision, migration.down_revision) == ("7b3e9d1f4a62", "8c2f4e6a1d90")


def test_the_frozen_copies_equal_the_live_rule():
    migration = import_module(MIGRATION)
    assert migration.LEGAL_FORMS == LEGAL_FORMS
    assert migration.LEGAL_FORM_CHECK == f"legal_form IS NULL OR legal_form IN ({_quoted(migration.LEGAL_FORMS)})"
    assert migration.TAX_ID_CHECK == tax_id_check_sql()
    assert (migration.LEGAL_FORM_CHECK_NAME, migration.TAX_ID_CHECK_NAME) == (
        "ck_corporate_contracts_legal_form",
        "ck_corporate_contracts_tax_id",
    )


def test_the_model_declares_the_columns_and_the_migrations_texts():
    migration = import_module(MIGRATION)
    columns = CorporateContract.__table__.c
    shapes = {
        name: (columns[name].type.length, columns[name].nullable) for name in ("legal_name", "legal_form", "tax_id")
    }
    assert shapes == {"legal_name": (255, True), "legal_form": (20, True), "tax_id": (14, True)}
    assert _check_sql(CorporateContract, migration.LEGAL_FORM_CHECK_NAME) == migration.LEGAL_FORM_CHECK
    assert _check_sql(CorporateContract, migration.TAX_ID_CHECK_NAME) == migration.TAX_ID_CHECK


def test_sqlite_builds_the_legal_form_check_and_skips_the_tax_id_check(db, sample_user):
    """R4: SQLite has no `~`, so create_all leaves the tax-ID CHECK out; the IN list is portable and enforced."""
    ddl = db.session.execute(
        text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'corporate_contracts'")
    ).scalar()
    assert "ck_corporate_contracts_legal_form" in ddl
    assert "ck_corporate_contracts_tax_id" not in ddl

    with pytest.raises(IntegrityError, match="ck_corporate_contracts_legal_form"):
        db.session.execute(
            CorporateContract.__table__.insert().values(
                user_id=sample_user.id, contract_number="LF-1", name="Probe", legal_form="LLC"
            )
        )
    db.session.rollback()
