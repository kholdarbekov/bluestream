"""customer_nudges: one row per unfinished sign-up / address / checkout episode

Revision ID: c5e2a7d10b93
Revises: a1c7e5d93b42
Create Date: 2026-12-10 12:00:00.000000

Spec: docs/superpowers/specs/2026-12-10-unfinished-signup-checkout-reminders-design.md §10.1.
The vocabularies below are frozen copies of business_app/models/customer_nudge.py; the Postgres
constraint tests pin them equal to the model.

Rollback strategy:
    downgrade() drops customer_nudges (its indexes go with it). LOSSY: every nudge episode is
    discarded; safe while all NUDGE_*_MODE are off and the bot has reported no ladder.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c5e2a7d10b93"
down_revision = "a1c7e5d93b42"
branch_labels = None
depends_on = None

_KINDS = ("registration", "address_form", "registration_closed", "address", "cart")
_BOT_LADDER_KINDS = ("registration", "address_form")
_ONCE_EVER_KINDS = ("address", "registration_closed")
_STEPS = ("phone", "address", "checkout")
_STATUSES = ("open", "closed")
_CLOSE_REASONS = (
    "completed",
    "ordered",
    "subscribed",
    "stopped",
    "blocked",
    "expired",
    "support",
    "declined",
    "excluded",
    "cart_kept",
    "cart_elsewhere",
    "reminded_in_bot",
    "already_reminded",
    "superseded",
    "cancelled",
)
_ONCE_EVER_WHERE = sa.text("kind IN ('address', 'registration_closed') AND NOT is_dry_run")
_OPEN_WHERE = sa.text("status = 'open'")


def _quoted(values):
    return ", ".join(f"'{v}'" for v in values)


def upgrade():
    op.create_table(
        "customer_nudges",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("anchor_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("step", sa.String(length=16), nullable=False),
        sa.Column("touches_sent", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("close_reason", sa.String(length=24), nullable=True),
        sa.Column("is_dry_run", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("holdout", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"kind IN ({_quoted(_KINDS)})", name="ck_customer_nudges_kind"),
        sa.CheckConstraint(f"status IN ({_quoted(_STATUSES)})", name="ck_customer_nudges_status"),
        sa.CheckConstraint(f"step IN ({_quoted(_STEPS)})", name="ck_customer_nudges_step"),
        sa.CheckConstraint(
            f"close_reason IS NULL OR close_reason IN ({_quoted(_CLOSE_REASONS)})",
            name="ck_customer_nudges_close_reason",
        ),
        sa.CheckConstraint(
            "(status = 'closed') = (closed_at IS NOT NULL AND close_reason IS NOT NULL)",
            name="ck_customer_nudges_closed",
        ),
        sa.CheckConstraint(
            f"kind NOT IN ({_quoted(_BOT_LADDER_KINDS)}) OR NOT is_dry_run", name="ck_customer_nudges_bot_kinds_live"
        ),
        sa.CheckConstraint("touches_sent >= 0", name="ck_customer_nudges_touches"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_customer_nudges_user_id", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "kind", "anchor_at", "is_dry_run", name="uq_customer_nudges_user_kind_anchor_mode"
        ),
    )
    op.create_index(
        "uq_customer_nudges_one_open",
        "customer_nudges",
        ["user_id", "kind", "is_dry_run"],
        unique=True,
        postgresql_where=_OPEN_WHERE,
        sqlite_where=_OPEN_WHERE,
    )
    op.create_index(
        "uq_customer_nudges_once_ever",
        "customer_nudges",
        ["user_id", "kind"],
        unique=True,
        postgresql_where=_ONCE_EVER_WHERE,
        sqlite_where=_ONCE_EVER_WHERE,
    )


def downgrade():
    op.drop_table("customer_nudges")
