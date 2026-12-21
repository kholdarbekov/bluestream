"""Postgres-only guarantees of migration 8c2f4e6a1d90 (staff departures), each asserted BY NAME on the migrated
schema. Every probe row breaks exactly one constraint."""

from datetime import UTC, datetime
from importlib import import_module

import pytest
from sqlalchemy import CheckConstraint, inspect, text

from business_app.models.staff_departure import StaffDeparture
from tests.integration.test_sales_agent_pg_constraints import (
    _constraint_def,
    _index_def,
    _rollback_on_named_integrity,
)
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

TABLE = "staff_departures"
NOW = datetime(2026, 12, 17, 7, 0, tzinfo=UTC)


def _departure(person, by, **overrides):
    values = {
        "user_id": person.id,
        "left_at": NOW,
        "left_by_user_id": by.id,
        "reason": "Left",
        "role_before": "operator",
        "staff_roles_before": ["operator"],
        "status_before": "active",
        "user_type_before": "individual",
        "settled": {},
    }
    values.update(overrides)
    return StaffDeparture(**values)


def test_the_migration_chains_on_the_previous_head():
    migration = import_module("business_app.migrations.versions.20261217_1200_add_staff_departures")
    assert migration.down_revision == "5a1d7c3e9b24"


def test_one_open_departure_per_person(pg_db):
    person, office, colleague = make_user(pg_db), make_user(pg_db), make_user(pg_db)
    first = _departure(person, office)
    pg_db.session.add_all([first, _departure(colleague, office)])  # one open row each
    pg_db.session.commit()
    _rollback_on_named_integrity(pg_db, _departure(person, office), "uq_staff_departures_open")

    first.returned_at, first.returned_by_user_id = NOW, office.id
    pg_db.session.commit()
    pg_db.session.add(_departure(person, office))
    pg_db.session.commit()
    assert StaffDeparture.query.filter_by(user_id=person.id).count() == 2


@pytest.mark.parametrize(
    "overrides, constraint",
    [
        ({"reason": "ab"}, "ck_staff_departures_reason_length"),
        ({"returned_at": NOW}, "ck_staff_departures_return_pair"),
        ({"returned_by_user_id": "OFFICE"}, "ck_staff_departures_return_pair"),
    ],
)
def test_departure_checks_by_name(pg_db, overrides, constraint):
    person, office = make_user(pg_db), make_user(pg_db)
    overrides = {key: office.id if value == "OFFICE" else value for key, value in overrides.items()}
    _rollback_on_named_integrity(pg_db, _departure(person, office, **overrides), constraint)


@pytest.mark.parametrize("column", ["user_id", "left_by_user_id", "returned_by_user_id"])
def test_a_departure_names_real_accounts(pg_db, column):
    person, office = make_user(pg_db), make_user(pg_db)
    overrides = {column: 999999999}
    if column == "returned_by_user_id":
        overrides["returned_at"] = NOW
    _rollback_on_named_integrity(pg_db, _departure(person, office, **overrides), f"fk_staff_departures_{column}")
    assert "ON DELETE" not in _constraint_def(pg_db, TABLE, f"fk_staff_departures_{column}")


def test_the_legal_copy_is_sql_null_when_there_was_none(pg_db):
    person, office = make_user(pg_db), make_user(pg_db)
    pg_db.session.add(_departure(person, office, legal_data_before=None))
    pg_db.session.commit()
    assert pg_db.session.execute(text(f"SELECT legal_data_before IS NULL FROM {TABLE}")).scalar() is True


def test_the_model_and_the_migration_agree(pg_db):
    """The table is written twice (the model, the frozen migration): same columns, checks and indexes."""
    dialect = pg_db.engine.dialect
    migrated = {
        column["name"]: (column["type"].compile(dialect), column["nullable"])
        for column in inspect(pg_db.engine).get_columns(TABLE)
    }
    assert migrated == {
        column.name: (column.type.compile(dialect), column.nullable) for column in StaffDeparture.__table__.columns
    }

    connection = pg_db.session.connection()
    connection.exec_driver_sql(f"CREATE TEMP TABLE parity_{TABLE} (LIKE {TABLE})")
    checks = [c for c in StaffDeparture.__table__.constraints if isinstance(c, CheckConstraint)]
    assert len(checks) == 2
    for check in checks:
        connection.exec_driver_sql(
            f"ALTER TABLE parity_{TABLE} ADD CONSTRAINT {check.name} CHECK ({check.sqltext})"
        )
        rendered = _constraint_def(pg_db, f"parity_{TABLE}", check.name)
        assert rendered == _constraint_def(pg_db, TABLE, check.name), check.name
    pg_db.session.rollback()

    assert {index.name for index in StaffDeparture.__table__.indexes} == {
        "uq_staff_departures_open",
        "ix_staff_departures_user_id",
    }
    assert "(user_id) WHERE (returned_at IS NULL)" in _index_def(pg_db, "uq_staff_departures_open")
    assert _index_def(pg_db, "ix_staff_departures_user_id").endswith("(user_id)")
