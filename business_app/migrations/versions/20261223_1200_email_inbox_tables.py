"""email inbox: conversations, messages, attachments

Revision ID: 4a9c1e7b2d53
Revises: 7b3e9d1f4a62
Create Date: 2026-12-23 12:00:00.000000

Spec: docs/superpowers/specs/2026-12-23-support-inbox-email-tab-design.md §3.

The direction and delivery-status enums belong to the support tables (c1f2a3b4d5e6): referenced here, never created
or dropped.

Rollback strategy:
    downgrade() drops the three tables. LOSSY: every stored email and attachment record is lost.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "4a9c1e7b2d53"
down_revision = "7b3e9d1f4a62"
branch_labels = None
depends_on = None


def _timestamps():
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def upgrade():
    direction = postgresql.ENUM("inbound", "outbound", name="support_message_direction", create_type=False)
    delivery = postgresql.ENUM("pending", "sent", "failed", name="support_message_delivery_status", create_type=False)

    op.create_table(
        "email_conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sender_address", sa.String(length=320), nullable=False),
        sa.Column("sender_name", sa.String(length=255), nullable=True),
        sa.Column("is_spam", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sender_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_preview", sa.String(length=200), nullable=True),
        sa.Column("last_message_subject", sa.String(length=500), nullable=True),
        sa.Column("last_message_direction", direction, nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("sender_address", name="uq_email_conversations_sender_address"),
    )
    op.create_index("ix_email_conversations_last_message_at", "email_conversations", ["last_message_at"])

    op.create_table(
        "email_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Integer(),
            sa.ForeignKey("email_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("direction", direction, nullable=False),
        sa.Column("mailbox", sa.String(length=320), nullable=True),
        sa.Column("message_key", sa.String(length=255), nullable=False),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("in_reply_to", sa.Text(), nullable=True),
        sa.Column("references", sa.Text(), nullable=True),
        sa.Column("from_address", sa.String(length=320), nullable=True),
        sa.Column("reply_to_address", sa.String(length=320), nullable=True),
        sa.Column("to_address", sa.String(length=320), nullable=True),
        sa.Column("cc", sa.Text(), nullable=True),
        sa.Column("subject", sa.String(length=500), nullable=True),
        sa.Column("body_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("content_state", sa.String(length=16), nullable=False, server_default="full"),
        sa.Column("gmail_copy", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("dmarc_result", sa.String(length=32), nullable=True),
        sa.Column("sender_admin_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("delivery_status", delivery, nullable=True),
        sa.Column("delivery_error", sa.String(length=500), nullable=True),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        *_timestamps(),
        sa.UniqueConstraint("message_key", name="uq_email_messages_message_key"),
    )
    op.create_index("ix_email_messages_provider_message_id", "email_messages", ["provider_message_id"])
    op.create_index("idx_email_messages_conv_created", "email_messages", ["conversation_id", "created_at"])
    op.create_index("idx_email_messages_unread", "email_messages", ["conversation_id", "is_read"])

    op.create_table(
        "email_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "message_id",
            sa.Integer(),
            sa.ForeignKey("email_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("storage_path", sa.String(length=255), nullable=True),
        *_timestamps(),
    )
    op.create_index("ix_email_attachments_message_id", "email_attachments", ["message_id"])


def downgrade():
    # Dropping a table drops its indexes and constraints with it.
    op.drop_table("email_attachments")
    op.drop_table("email_messages")
    op.drop_table("email_conversations")
