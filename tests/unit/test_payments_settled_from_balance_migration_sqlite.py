"""Migration `b4e7a2c9d031` (payments.settled_from_balance) runs both ways on SQLite, the suite's database.

The upgrade and downgrade go through `op.batch_alter_table`, which on SQLite recreates `payments` (a CHECK cannot be
altered in place there). This drives the module's own `upgrade()` / `downgrade()` against a fresh in-memory schema
built from the models (head-shaped), so the batch path is proven where Postgres's plain `ALTER TABLE` is not used.
"""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

import business_app.models  # noqa: F401  (registers every table on db.metadata)
from business_app import db

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "business_app"
    / "migrations"
    / "versions"
    / "20261203_1200_payments_settled_from_balance.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("_payments_settled_from_balance_migration", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _payments_columns(conn):
    return {column["name"] for column in inspect(conn).get_columns("payments")}


def _payments_sql(conn):
    return conn.execute(text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'payments'")).scalar_one()


@pytest.mark.unit
def test_the_migration_chains_on_the_admin_ui_page_owned_keys_head():
    migration = _load_migration()
    assert (migration.revision, migration.down_revision) == ("b4e7a2c9d031", "5d3b9e1a7c24")


@pytest.mark.unit
def test_downgrade_then_upgrade_on_sqlite():
    migration = _load_migration()
    engine = create_engine("sqlite://")
    db.metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
                assert "settled_from_balance" not in _payments_columns(conn)
                assert "settled_from_balance" not in _payments_sql(conn)
                assert "ck_payments_cash_completed_requires_collector" in _payments_sql(conn)

                migration.upgrade()
                assert "settled_from_balance" in _payments_columns(conn)
                payments_sql = _payments_sql(conn)
                assert "settled_from_balance" in payments_sql
                # The column AND the relaxed CHECK: the flag is the CHECK's last disjunct.
                assert "OR collected_by IS NOT NULL OR settled_from_balance" in payments_sql
                assert "ck_payments_cash_completed_requires_collector" in payments_sql
    finally:
        engine.dispose()
