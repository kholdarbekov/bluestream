"""Migration 7b3e9d1f4a62 on the real chain (spec §5.2 row corporate_contracts; plan R3, R4, O1): three columns, both
CHECKs by name and validated, the model and the migration writing one text each, and shared.contract_legal agreeing
with the database CHECK row by row. A CHECK violation is an IntegrityError at flush, and outlet approval's contract
step does not catch one (outlet_service.py:1830). The dual-write (Task 4) relies on tax_id_conforms never letting
one through."""

import pytest
from sqlalchemy import CheckConstraint, text
from sqlalchemy.exc import DataError, IntegrityError

from business_app.models.corporate import CorporateContract
from shared.contract_legal import LEGAL_FORMS, TAX_ID_MAX_LENGTH, tax_id_conforms
from tests.integration.test_sales_agent_pg_constraints import _constraint_def
from tests.unit.test_contract_legal import TAX_ID_CASES
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

TABLE = "corporate_contracts"
CHECKS = ("ck_corporate_contracts_legal_form", "ck_corporate_contracts_tax_id")
PREVIOUS_HEAD = "8c2f4e6a1d90"
TOO_LONG = "22001"  # string_data_right_truncation: Postgres refuses the length before any CHECK runs
CHECK_STATE = (
    "SELECT conname, convalidated FROM pg_constraint "
    "WHERE conrelid = 'corporate_contracts'::regclass AND contype = 'c' ORDER BY conname"
)
LEGAL_COLUMNS = (
    "SELECT column_name, data_type, character_maximum_length, is_nullable FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = 'corporate_contracts' "
    "AND column_name IN ('legal_name', 'legal_form', 'tax_id') ORDER BY column_name"
)


def _write(pg_db, owner, n, **legal):
    """One contract inserted with Core inside a SAVEPOINT: None when it lands, else the refusal (the violated
    constraint's name, or TOO_LONG)."""
    try:
        with pg_db.session.begin_nested():
            pg_db.session.execute(
                CorporateContract.__table__.insert().values(
                    user_id=owner.id, contract_number=f"LEGAL-{n}", name="Legal probe", **legal
                )
            )
    except IntegrityError as exc:
        return exc.orig.diag.constraint_name
    except DataError as exc:
        return exc.orig.pgcode
    return None


def test_the_three_columns_and_both_checks_exist_validated(pg_db):
    assert [tuple(row) for row in pg_db.session.execute(text(LEGAL_COLUMNS))] == [
        ("legal_form", "character varying", 20, "YES"),
        ("legal_name", "character varying", 255, "YES"),
        ("tax_id", "character varying", 14, "YES"),
    ]
    assert [tuple(row) for row in pg_db.session.execute(text(CHECK_STATE))] == [(name, True) for name in CHECKS]


def test_the_model_and_the_migration_write_one_text_each(pg_db):
    checks = {c.name: c for c in CorporateContract.__table__.constraints if isinstance(c, CheckConstraint)}
    assert set(checks) == set(CHECKS)
    connection = pg_db.session.connection()
    connection.exec_driver_sql(f"CREATE TEMP TABLE parity_{TABLE} (LIKE {TABLE})")
    for name, check in checks.items():
        connection.exec_driver_sql(f"ALTER TABLE parity_{TABLE} ADD CONSTRAINT {name} CHECK ({check.sqltext})")
        assert _constraint_def(pg_db, f"parity_{TABLE}", name) == _constraint_def(pg_db, TABLE, name), name
    pg_db.session.rollback()


def test_the_tax_id_check_agrees_with_tax_id_conforms(pg_db):
    owner = make_user(pg_db)
    outcomes = [
        (form, tax_id, _write(pg_db, owner, n, legal_form=form, tax_id=tax_id))
        for n, (form, tax_id, _conforms) in enumerate(TAX_ID_CASES)
    ]

    for form, tax_id, refused in outcomes:
        if tax_id_conforms(form, tax_id):
            assert refused is None, (form, tax_id, refused)
        elif len(tax_id) > TAX_ID_MAX_LENGTH:
            assert refused == TOO_LONG, (form, tax_id, refused)
        else:
            assert refused == "ck_corporate_contracts_tax_id", (form, tax_id, refused)
    assert {refused is None for *_, refused in outcomes} == {True, False}


def test_the_legal_form_check_takes_only_the_vocabulary(pg_db):
    owner = make_user(pg_db)
    accepted = [_write(pg_db, owner, n, legal_form=form) for n, form in enumerate((*LEGAL_FORMS, None))]
    refused = [
        _write(pg_db, owner, 100 + n, legal_form=form)
        for n, form in enumerate(("LLC", "OOO", "ООО", "", "llc ", "MChJ"))
    ]
    assert accepted == [None] * 6
    assert refused == ["ck_corporate_contracts_legal_form"] * 6


def test_downgrade_drops_the_three_columns_and_upgrade_restores_them_validated(pg_app, pg_db):
    """LOSSY by design (the docstring's rollback strategy): the old homes, users and outlets, stay the truth."""
    from flask_migrate import downgrade, upgrade

    owner = make_user(pg_db)
    assert _write(pg_db, owner, 1, legal_name="Aqua Element", legal_form="yatt", tax_id="12345678901234") is None
    pg_db.session.commit()
    contract_id = pg_db.session.execute(
        text("SELECT id FROM corporate_contracts WHERE contract_number = 'LEGAL-1'")
    ).scalar_one()
    pg_db.session.remove()  # no session may hold a lock the ALTER TABLE waits for

    downgrade(revision=PREVIOUS_HEAD)
    with pg_db.engine.connect() as conn:
        assert conn.execute(text(LEGAL_COLUMNS)).all() == []
        assert conn.execute(text(CHECK_STATE)).all() == []
        assert (
            conn.execute(text("SELECT count(*) FROM corporate_contracts WHERE id = :id"), {"id": contract_id}).scalar()
            == 1
        )

    upgrade(revision="head")
    with pg_db.engine.connect() as conn:
        assert [row[0] for row in conn.execute(text(LEGAL_COLUMNS))] == ["legal_form", "legal_name", "tax_id"]
        assert [tuple(row) for row in conn.execute(text(CHECK_STATE))] == [(name, True) for name in CHECKS]
        assert tuple(
            conn.execute(
                text("SELECT legal_name, legal_form, tax_id FROM corporate_contracts WHERE id = :id"),
                {"id": contract_id},
            ).one()
        ) == (None, None, None)
