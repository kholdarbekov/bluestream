"""staff_departures: one row per removal of a person from staff

Revision ID: 8c2f4e6a1d90
Revises: 5a1d7c3e9b24
Create Date: 2026-12-17 12:00:00.000000

Spec: docs/superpowers/specs/2026-12-16-remove-from-staff-design.md §6.1. A new, empty table. No backfill: people who
were only deactivated before this are still staff and are removed with the button.

Rollback strategy:
    downgrade() drops staff_departures (its indexes go with it). LOSSY: who left, when, why, what they were and what
    the removal settled is lost, and nobody is former staff any more. The accounts stay the ordinary customers the
    removals made them.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "8c2f4e6a1d90"
down_revision = "5a1d7c3e9b24"
branch_labels = None
depends_on = None

_OPEN = sa.text("returned_at IS NULL")


def upgrade():
    op.create_table(
        "staff_departures",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_by_user_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("last_working_day", sa.Date(), nullable=True),
        sa.Column("role_before", sa.String(length=20), nullable=False),
        sa.Column("staff_roles_before", sa.JSON(), nullable=False),
        sa.Column("status_before", sa.String(length=30), nullable=False),
        sa.Column("user_type_before", sa.String(length=20), nullable=False),
        sa.Column("legal_data_before", sa.JSON(), nullable=True),
        sa.Column("settled", sa.JSON(), nullable=False),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("returned_by_user_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("length(reason) BETWEEN 3 AND 500", name="ck_staff_departures_reason_length"),
        sa.CheckConstraint(
            "(returned_at IS NULL) = (returned_by_user_id IS NULL)", name="ck_staff_departures_return_pair"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_staff_departures_user_id"),
        sa.ForeignKeyConstraint(["left_by_user_id"], ["users.id"], name="fk_staff_departures_left_by_user_id"),
        sa.ForeignKeyConstraint(["returned_by_user_id"], ["users.id"], name="fk_staff_departures_returned_by_user_id"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_staff_departures_open",
        "staff_departures",
        ["user_id"],
        unique=True,
        postgresql_where=_OPEN,
        sqlite_where=_OPEN,
    )
    op.create_index("ix_staff_departures_user_id", "staff_departures", ["user_id"])


def downgrade():
    op.drop_table("staff_departures")
