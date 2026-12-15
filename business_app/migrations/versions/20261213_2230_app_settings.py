"""app_settings: the admin's overrides of registered settings

Revision ID: 3f8b6d2a9c41
Revises: 7c2e9a4d1f60
Create Date: 2026-12-13 22:30:00.000000

Admin Settings page (docs/superpowers/specs/2026-12-13-admin-settings-page-design.md §1). One row per setting an
admin overrode; no row means today's value (env, config class, code literal), so the upgrade itself changes no
behaviour. `key` is a `shared.settings.REGISTRY` key, `value` its JSON form.

Rollback strategy:
    downgrade() drops the table: every override is lost and every setting reads its default again.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "3f8b6d2a9c41"
down_revision = "7c2e9a4d1f60"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by_id"], ["users.id"], name="fk_app_settings_updated_by_id_users", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("key", name="pk_app_settings"),
    )


def downgrade():
    op.drop_table("app_settings")
