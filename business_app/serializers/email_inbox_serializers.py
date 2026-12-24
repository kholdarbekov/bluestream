"""Shapes of the Support Inbox's Email tab: what the admin API takes and returns."""

from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field, StrictBool

from business_app.models.email_inbox import EmailAttachment, EmailConversation, EmailMessage, dmarc_passed
from business_app.models.support import SupportMessageDirection
from business_app.models.user import User
from business_app.services.email_inbox.mime_parser import split_quoted
from business_app.utils.constants import MAX_DB_INT
from business_app.utils.file_response import opens_inline
from shared.enums import EmailContentState


class EmailSpamRequest(BaseModel):
    is_spam: StrictBool


class EmailReplyForm(BaseModel):
    content: str = ""
    reply_to_message_id: int = Field(ge=1, le=MAX_DB_INT)
    # Made by the page for each reply an admin writes: the same one again is the same reply, and is not sent again.
    reply_key: UUID


def conversation_to_dict(conversation: EmailConversation, *, customer: Optional[User], unread_count: int) -> dict:
    """`customer` is the account the service matched to a verified sender, or None."""
    # On a match, the account's own label: the sender chose sender_name.
    name = customer.person_label if customer is not None else conversation.sender_name
    direction = conversation.last_message_direction
    return {
        "id": conversation.id,
        "sender_address": conversation.sender_address,
        "name": name,
        "is_spam": conversation.is_spam,
        "sender_verified": conversation.sender_verified,
        "customer": {"id": customer.id, "name": name} if customer is not None else None,
        "last_message_at": conversation.last_message_at.isoformat() if conversation.last_message_at else None,
        "last_message_preview": conversation.last_message_preview,
        "last_message_subject": conversation.last_message_subject,
        "last_message_direction": direction.value if direction else None,
        "unread_count": unread_count,
    }


def message_to_dict(message: EmailMessage) -> dict:
    content, quoted_text = split_quoted(message.body_text)
    is_incoming = message.direction is SupportMessageDirection.INBOUND
    return {
        "id": message.id,
        "direction": message.direction.value,
        "created_at": message.created_at.isoformat(),
        "subject": message.subject,
        "content": content,
        "quoted_text": quoted_text,
        "mailbox": message.mailbox,
        "from_address": message.from_address,
        "reply_to_address": message.reply_to_address,
        "to_address": message.to_address,
        "cc": message.cc,
        "sender_verified": dmarc_passed(message.dmarc_result) if is_incoming else None,
        "content_note": _content_note(message),
        "delivery_status": message.delivery_status.value if message.delivery_status else None,
        "delivery_error": message.delivery_error,
        "sender_admin_id": message.sender_admin_id,
        "attachments": [_attachment_to_dict(attachment) for attachment in message.attachments],
    }


def _content_note(message: EmailMessage) -> Optional[str]:
    """What to tell the admin when the text shown is not the whole email."""
    if message.content_state == EmailContentState.FULL:
        return None
    if message.content_state == EmailContentState.CUT:
        return "cut_see_gmail" if message.gmail_copy else "cut"
    return "see_gmail" if message.gmail_copy else "ask_resend"


def _attachment_to_dict(attachment: EmailAttachment) -> dict:
    return {
        "id": attachment.id,
        "file_name": attachment.file_name,
        "mime_type": attachment.mime_type,
        "size": attachment.size,
        "is_stored": attachment.is_stored,
        "opens_inline": opens_inline(attachment.mime_type),
    }
