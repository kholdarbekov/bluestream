"""corporate_contracts: legal_name, legal_form, tax_id and their two CHECKs

Revision ID: 7b3e9d1f4a62
Revises: 8c2f4e6a1d90
Create Date: 2026-12-22 10:00:00.000000

Spec: docs/superpowers/specs/2026-12-15-customer-type-per-address-design.md §5.2 (row corporate_contracts), §7 Phase 2.
Plan: docs/superpowers/plans/2026-12-21-customer-type-phase2-expand-shadow.md Task 2 (R3, R4, O1). Three nullable
columns, empty at first. create_contract fills them for new contracts, and scripts/backfill_contract_legal.py fills
existing ones. Nothing reads them before Phase 4.

The CHECKs are added NOT VALID and then VALIDATEd, after SET LOCAL lock_timeout = '5s' (spec §7 rules). Alembic runs a
whole `flask db upgrade` in one transaction (migrations/env.py) and the columns are new and NULL, so the split buys no
lock time today. It is kept because the spec asks for it. The rule texts are FROZEN copies of shared/contract_legal.py
as of this revision. tests/unit/test_contract_legal_schema.py pins them equal to the live module.

Rollback strategy:
    downgrade() drops both CHECKs by name, then the three columns. LOSSY: the contracts' legal name, form and tax ID
    are lost. users.company_name/tax_id and outlets.legal_form/tax_id, the old homes and still the truth in Phase 2,
    are untouched, so the backfill can rebuild them after a re-upgrade.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "7b3e9d1f4a62"
down_revision = "8c2f4e6a1d90"
branch_labels = None
depends_on = None

TABLE = "corporate_contracts"
LEGAL_FORM_CHECK_NAME = "ck_corporate_contracts_legal_form"
TAX_ID_CHECK_NAME = "ck_corporate_contracts_tax_id"

# Frozen 2026-12-22 (O1 defaults).
LEGAL_FORMS = ("llc", "yatt", "private_enterprise", "jsc", "other")
LEGAL_FORM_CHECK = "legal_form IS NULL OR legal_form IN ('llc', 'yatt', 'private_enterprise', 'jsc', 'other')"
TAX_ID_CHECK = (
    "CASE WHEN tax_id IS NULL THEN true "
    "WHEN legal_form IS NULL THEN tax_id ~ '^[0-9]{9,14}$' "
    "WHEN legal_form = 'llc' THEN tax_id ~ '^[0-9]{9}$' "
    "WHEN legal_form = 'yatt' THEN tax_id ~ '^([0-9]{9}|[0-9]{14})$' "
    "WHEN legal_form = 'private_enterprise' THEN tax_id ~ '^[0-9]{9}$' "
    "WHEN legal_form = 'jsc' THEN tax_id ~ '^[0-9]{9}$' "
    "WHEN legal_form = 'other' THEN tax_id ~ '^[0-9]{9,14}$' "
    "ELSE false END"
)


def upgrade():
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column("legal_name", sa.String(length=255), nullable=True))
    op.add_column(TABLE, sa.Column("legal_form", sa.String(length=20), nullable=True))
    op.add_column(TABLE, sa.Column("tax_id", sa.String(length=14), nullable=True))
    if not pg:
        return  # the chain runs only on Postgres; the SQLite suite builds its schema from the models
    for name, rule in ((LEGAL_FORM_CHECK_NAME, LEGAL_FORM_CHECK), (TAX_ID_CHECK_NAME, TAX_ID_CHECK)):
        op.create_check_constraint(name, TABLE, rule, postgresql_not_valid=True)
    for name in (LEGAL_FORM_CHECK_NAME, TAX_ID_CHECK_NAME):
        op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {name}")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
        for name in (TAX_ID_CHECK_NAME, LEGAL_FORM_CHECK_NAME):
            op.drop_constraint(name, TABLE, type_="check")
    for column in ("tax_id", "legal_form", "legal_name"):
        op.drop_column(TABLE, column)
