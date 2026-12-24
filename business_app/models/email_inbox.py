from __future__ import annotations

from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import relationship

from business_app import db
from business_app.models import TimestampMixin
from business_app.models.support import SupportMessageDeliveryStatus, SupportMessageDirection, _enum_col


# Starts the message_key of an incoming email whose Message-ID is missing or too long: the rest is a hash.
HASH_KEY_PREFIX = "sha256:"


def dmarc_passed(result: Optional[str]) -> bool:
    """Whether an incoming email proved that it comes from its From address."""
    return result == "pass"


class EmailConversation(db.Model, TimestampMixin):
    __tablename__ = "email_conversations"
    __table_args__ = (UniqueConstraint("sender_address", name="uq_email_conversations_sender_address"),)

    id = Column(Integer, primary_key=True)
    sender_address = Column(String(320), nullable=False)
    sender_name = Column(String(255), nullable=True)
    is_spam = Column(Boolean, nullable=False, default=False, server_default=false())
    # dmarc_passed() of the latest incoming email.
    sender_verified = Column(Boolean, nullable=False, default=False, server_default=false())
    last_message_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_message_preview = Column(String(200), nullable=True)
    last_message_subject = Column(String(500), nullable=True)
    last_message_direction = _enum_col(SupportMessageDirection, "support_message_direction", nullable=True)

    messages = relationship(
        "EmailMessage",
        back_populates="conversation",
        order_by="EmailMessage.created_at",
        cascade="all, delete-orphan",
    )


class EmailMessage(db.Model, TimestampMixin):
    __tablename__ = "email_messages"
    __table_args__ = (
        UniqueConstraint("message_key", name="uq_email_messages_message_key"),
        Index("idx_email_messages_conv_created", "conversation_id", "created_at"),
        Index("idx_email_messages_unread", "conversation_id", "is_read"),
    )

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("email_conversations.id", ondelete="CASCADE"), nullable=False)
    direction = _enum_col(SupportMessageDirection, "support_message_direction", nullable=False)
    # Our own address: the one written to, or the one replied from.
    mailbox = Column(String(320), nullable=True)
    message_key = Column(String(255), nullable=False)
    provider_message_id = Column(String(255), nullable=True, index=True)
    in_reply_to = Column(Text, nullable=True)
    references = Column(Text, nullable=True)
    # The address actually used as the sender: the From header, else the envelope sender.
    from_address = Column(String(320), nullable=True)
    reply_to_address = Column(String(320), nullable=True)
    # Where a reply of ours was sent; None on an incoming email.
    to_address = Column(String(320), nullable=True)
    cc = Column(Text, nullable=True)
    subject = Column(String(500), nullable=True)
    body_text = Column(Text, nullable=False, default="", server_default="")
    # One of: full, cut, headers_only, unreadable.
    content_state = Column(String(16), nullable=False, default="full", server_default="full")
    gmail_copy = Column(Boolean, nullable=False, default=True, server_default=true())
    dmarc_result = Column(String(32), nullable=True)
    sender_admin_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    delivery_status = _enum_col(SupportMessageDeliveryStatus, "support_message_delivery_status", nullable=True)
    delivery_error = Column(String(500), nullable=True)
    is_read = Column(Boolean, nullable=False, default=False, server_default=false())

    conversation = relationship("EmailConversation", back_populates="messages")
    sender_admin = relationship("User", foreign_keys=[sender_admin_id])
    attachments = relationship(
        "EmailAttachment",
        back_populates="message",
        order_by="EmailAttachment.id",
        cascade="all, delete-orphan",
    )

    @property
    def message_id(self) -> Optional[str]:
        """An incoming email's own Message-ID without <>, or None when it is not known."""
        return None if self.message_key.startswith(HASH_KEY_PREFIX) else self.message_key


class EmailAttachment(db.Model, TimestampMixin):
    __tablename__ = "email_attachments"

    id = Column(Integer, primary_key=True)
    message_id = Column(Integer, ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False, index=True)
    file_name = Column(String(255), nullable=False)
    mime_type = Column(String(128), nullable=False)
    size = Column(BigInteger, nullable=False)
    storage_path = Column(String(255), nullable=True)

    message = relationship("EmailMessage", back_populates="attachments")

    @property
    def is_stored(self) -> bool:
        return self.storage_path is not None
