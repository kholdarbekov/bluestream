"""Postgres-only guarantee of the address-move-origin migration: five nullable columns, no backfill."""

from importlib import import_module

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration


def test_the_migration_chains_on_the_accessories_head():
    migration = import_module("business_app.migrations.versions.20261123_1200_address_move_origin")
    assert migration.down_revision == "4e7a1c9b2d63"


def test_the_migration_adds_five_nullable_columns(pg_db):
    inspector = sa.inspect(pg_db.engine)
    orders = {c["name"]: c for c in inspector.get_columns("orders")}
    addresses = {c["name"]: c for c in inspector.get_columns("addresses")}

    for column in (orders["delivered_pin_latitude"], orders["delivered_pin_longitude"]):
        assert column["nullable"] is True
    for name in ("move_anchor_latitude", "move_anchor_longitude", "move_anchor_at"):
        assert addresses[name]["nullable"] is True
    assert addresses["move_anchor_at"]["type"].timezone is True
