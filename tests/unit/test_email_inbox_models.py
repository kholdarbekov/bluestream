"""The email tables' own guarantees: one conversation per sender, one row per received email, and no orphans."""

import pytest
from sqlalchemy.exc import IntegrityError

from business_app.models.email_inbox import EmailAttachment, EmailConversation, EmailMessage
from business_app.models.support import SupportMessageDirection

pytestmark = pytest.mark.unit


def _conversation(sender_address="buyer@example.com"):
    return EmailConversation(sender_address=sender_address)


def _message(conversation, message_key="<1@example.com>"):
    return EmailMessage(conversation=conversation, direction=SupportMessageDirection.INBOUND, message_key=message_key)


def test_a_sender_has_one_conversation(db):
    db.session.add(_conversation())
    db.session.commit()
    db.session.add(_conversation())

    with pytest.raises(IntegrityError, match="sender_address"):
        db.session.commit()


def test_a_message_key_is_stored_once(db):
    conversation = _conversation()
    db.session.add(_message(conversation))
    db.session.commit()
    db.session.add(_message(conversation))

    with pytest.raises(IntegrityError, match="message_key"):
        db.session.commit()


def test_deleting_a_conversation_deletes_its_messages_and_attachments(db):
    message = _message(_conversation())
    message.attachments.append(
        EmailAttachment(file_name="report.pdf", mime_type="application/pdf", size=3, storage_path="a/b")
    )
    db.session.add(message)
    db.session.commit()

    db.session.delete(message.conversation)
    db.session.commit()

    assert (EmailConversation.query.count(), EmailMessage.query.count(), EmailAttachment.query.count()) == (0, 0, 0)


def test_an_attachment_is_stored_only_when_it_has_a_path():
    assert EmailAttachment(storage_path="a/b").is_stored is True
    assert EmailAttachment(storage_path=None).is_stored is False
