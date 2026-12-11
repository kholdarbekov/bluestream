"""reorder_reminder_events: link an event to a customer nudge

Revision ID: d6f3b8e21ca4
Revises: c5e2a7d10b93
Create Date: 2026-12-10 12:10:00.000000

Spec: docs/superpowers/specs/2026-12-10-unfinished-signup-checkout-reminders-design.md §10.2.
An event hangs on an episode OR a nudge: adds `nudge_id` (FK RESTRICT) and its index, widens the
kind vocabulary by the three nudge taps, relaxes `ck_reorder_reminder_events_unlinked_is_real` and
adds `ck_reorder_reminder_events_one_parent`. The vocabularies below are frozen copies of
business_app/models/reorder_reminder.py; the Postgres constraint tests pin them equal to the model.

Rollback strategy:
    downgrade() DELETES every nudge-linked event and every tap event (`continued`, `help_requested`,
    `reason_given`), then restores the old CHECKs and drops the column, FK and index. LOSSY: export
    those rows first if any nudge mode has been non-off.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d6f3b8e21ca4"
down_revision = "c5e2a7d10b93"
branch_labels = None
depends_on = None

EVENTS = "reorder_reminder_events"
EVENT_KINDS_BEFORE = (
    "opened",
    "reminder_queued",
    "reminder_sent",
    "reminder_failed",
    "reminder_skipped",
    "reminder_simulated",
    "later",
    "stop",
    "replied",
    "escalated",
    "suspended",
    "resumed",
    "resolved",
    "closed",
    "setting_changed",
    "blocked",
    "unblocked",
)
EVENT_KINDS_AFTER = EVENT_KINDS_BEFORE + ("continued", "help_requested", "reason_given")


def _quoted(values):
    return ", ".join(f"'{v}'" for v in values)


def upgrade():
    op.add_column(EVENTS, sa.Column("nudge_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_reorder_reminder_events_nudge_id", EVENTS, "customer_nudges", ["nudge_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_index("ix_reorder_reminder_events_nudge_created", EVENTS, ["nudge_id", "created_at"])
    op.drop_constraint("ck_reorder_reminder_events_kind", EVENTS, type_="check")
    op.create_check_constraint("ck_reorder_reminder_events_kind", EVENTS, f"kind IN ({_quoted(EVENT_KINDS_AFTER)})")
    op.drop_constraint("ck_reorder_reminder_events_unlinked_is_real", EVENTS, type_="check")
    op.create_check_constraint(
        "ck_reorder_reminder_events_unlinked_is_real",
        EVENTS,
        "episode_id IS NOT NULL OR nudge_id IS NOT NULL OR NOT is_dry_run",
    )
    op.create_check_constraint(
        "ck_reorder_reminder_events_one_parent", EVENTS, "episode_id IS NULL OR nudge_id IS NULL"
    )


def downgrade():
    op.execute(
        f"DELETE FROM {EVENTS} WHERE nudge_id IS NOT NULL " "OR kind IN ('continued', 'help_requested', 'reason_given')"
    )
    op.drop_constraint("ck_reorder_reminder_events_one_parent", EVENTS, type_="check")
    op.drop_constraint("ck_reorder_reminder_events_unlinked_is_real", EVENTS, type_="check")
    op.create_check_constraint(
        "ck_reorder_reminder_events_unlinked_is_real", EVENTS, "episode_id IS NOT NULL OR NOT is_dry_run"
    )
    op.drop_constraint("ck_reorder_reminder_events_kind", EVENTS, type_="check")
    op.create_check_constraint("ck_reorder_reminder_events_kind", EVENTS, f"kind IN ({_quoted(EVENT_KINDS_BEFORE)})")
    op.drop_index("ix_reorder_reminder_events_nudge_created", table_name=EVENTS)
    op.drop_constraint("fk_reorder_reminder_events_nudge_id", EVENTS, type_="foreignkey")
    op.drop_column(EVENTS, "nudge_id")
