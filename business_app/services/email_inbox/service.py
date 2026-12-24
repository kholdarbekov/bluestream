"""The Email tab of the Support Inbox: one conversation per person who writes to one of our addresses."""

from __future__ import annotations

import hashlib
import logging
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import BinaryIO, Callable, Iterator, List, NamedTuple, Optional, Sequence, Tuple, Union
from uuid import UUID

from flask import current_app
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from business_app import db
from business_app.models.email_inbox import (
    HASH_KEY_PREFIX,
    EmailAttachment,
    EmailConversation,
    EmailMessage,
    dmarc_passed,
)
from business_app.models.support import SupportMessageDeliveryStatus, SupportMessageDirection
from business_app.models.user import User
from business_app.serializers.email_inbox_serializers import conversation_to_dict, message_to_dict
from business_app.services.brevo_client import send_brevo_email
from business_app.services.email_inbox.file_store import MailFileStore
from business_app.services.email_inbox.mime_parser import (
    ParsedAttachment,
    ParsedEmail,
    clean_address,
    one_line,
    parse_email,
    split_quoted,
    storable,
)
from business_app.services.email_inbox.reply_builder import (
    ReplyFile,
    build_reply_payload,
    check_reply,
    clean_reply_file,
    clean_reply_text,
)
from business_app.services.support_conversation_service import PREVIEW_LEN
from business_app.utils.exceptions import NotFoundError, ValidationError
from business_app.utils.failure_logging import current_failure
from business_app.utils.file_validation import FileValidator
from business_app.utils.user_search import build_name_match_clause
from shared.enums import EmailContentState, UserStatus
from shared.settings import get_setting

logger = logging.getLogger(__name__)

MAX_STORED_ATTACHMENTS = 20
MAX_MESSAGE_KEY_CHARS = 255  # EmailMessage.message_key
# The conversation of emails that name no sender at all.
UNKNOWN_SENDER = "unknown"
_CHECK_FIRST = "so the email may or may not have been sent. Check with the person before sending it again."
_STILL_PENDING = "This reply may still be on its way. Check the conversation before sending it again."
_LIKE_ESCAPE = "\\"
# Brevo's events that say an email did not arrive, and what to show when one gives no reason.
_NOT_DELIVERED = {
    "hard_bounce": "The email bounced",
    "soft_bounce": "The email bounced",
    "blocked": "The email was blocked",
    "invalid_email": "The address was refused",
    "invalid": "The address was refused",
    "error": "The email could not be delivered",
}


class Delivery(NamedTuple):
    """What became of the one attempt to send a reply: FAILED only when it certainly stayed here, PENDING when nobody
    knows. `error` is for the admin: Brevo's own words can hold an address."""

    status: SupportMessageDeliveryStatus
    error: Optional[str] = None
    provider_message_id: Optional[str] = None


class ReplyTarget(NamedTuple):
    """The email a reply answers, and the two addresses the reply uses."""

    message: EmailMessage
    to_address: str
    from_address: str


class EmailInboxService:
    def record_inbound(
        self, raw: bytes, *, envelope_from: str, envelope_to: str, gmail_copy: bool, truncated: bool
    ) -> Tuple[EmailMessage, bool]:
        """Store a received email and commit. Returns (message, False), changing nothing, if it is already stored."""
        email = parse_email(raw)
        email = replace(email, from_address=email.from_address or clean_address(envelope_from))
        if truncated:
            # Only the headers came: a file they describe would look like an empty one.
            email = replace(email, attachments=(), content_state=EmailContentState.HEADERS_ONLY)
        details = {
            "message_key": self._message_key(email, raw),
            "mailbox": clean_address(envelope_to),
            "gmail_copy": gmail_copy,
        }

        try:
            message, is_new = self._store_inbound(email, details)
        except IntegrityError:
            # A last resort: _wait_for_turn keeps two requests from storing one email.
            message, is_new = self._find_repeat(details["message_key"], email), False
            if message is None:
                raise
        if is_new:
            logger.info(
                "Email inbox: stored message %s (%d bytes, %d attachments)",
                message.id,
                len(raw),
                len(email.attachments),
            )
        return message, is_new

    # --- Reading in the admin inbox ------------------------------------------

    def list_conversations(self, *, page: int, per_page: int, search: Optional[str] = None, spam: bool = False) -> dict:
        query = EmailConversation.query.filter(EmailConversation.is_spam.is_(spam))
        if search:
            query = query.filter(self._search_filter(search))
        total = query.count()
        unread = (
            self._incoming_unread()
            .with_entities(EmailMessage.conversation_id.label("cid"), func.count(EmailMessage.id).label("unread"))
            .group_by(EmailMessage.conversation_id)
            .subquery()
        )
        rows = (
            query.outerjoin(unread, unread.c.cid == EmailConversation.id)
            .add_columns(func.coalesce(unread.c.unread, 0))
            # The id breaks ties, so a conversation is never repeated on, or missing from, the next page.
            .order_by(EmailConversation.last_message_at.desc().nullslast(), EmailConversation.id.desc())
            .limit(per_page)
            .offset((page - 1) * per_page)
            .all()
        )
        total_unread = (
            self._incoming_unread().join(EmailMessage.conversation).filter(EmailConversation.is_spam.is_(False)).count()
        )
        return {
            "items": self._conversation_dicts(rows),
            "total": total,
            "total_unread": total_unread,
            "page": page,
            "per_page": per_page,
        }

    def get_thread(self, conversation_id: int, *, page: int, per_page: int) -> dict:
        """Newest page first: page 1 is the latest ``per_page`` messages. Inside a page they run oldest to newest."""
        conversation = self._get_conversation(conversation_id)
        total = EmailMessage.query.filter_by(conversation_id=conversation_id).count()
        messages = (
            self._newest_first(conversation_id)
            .options(selectinload(EmailMessage.attachments))
            .limit(per_page)
            .offset((page - 1) * per_page)
            .all()
        )
        target = self.reply_target(conversation_id)
        return {
            "conversation": self._conversation_dict(conversation),
            "reply_target": target
            and {"message_id": target.message.id, "to": target.to_address, "from": target.from_address},
            "items": [message_to_dict(message) for message in reversed(messages)],
            "total": total,
            "page": page,
            "per_page": per_page,
        }

    def reply_target(self, conversation_id: int) -> Optional[ReplyTarget]:
        """What a reply answers: the latest incoming email, or None when it names nobody to write to."""
        latest = self._newest_first(conversation_id).filter_by(direction=SupportMessageDirection.INBOUND).first()
        return latest and self._target_of(latest)

    @staticmethod
    def _target_of(message: EmailMessage) -> Optional[ReplyTarget]:
        """The one place that picks the addresses, so the ones the admin sees are the ones used."""
        to_address = message.reply_to_address or message.from_address
        if not to_address:
            return None
        company_address = current_app.config["COMPANY_EMAIL"]
        our_addresses = {company_address.lower(), current_app.config["MAIL_SUPPORT_EMAIL"].lower()}
        written_to = (message.mailbox or "").lower()
        return ReplyTarget(message, to_address, message.mailbox if written_to in our_addresses else company_address)

    def send_reply(
        self,
        conversation_id: int,
        admin_id: int,
        *,
        content: str,
        reply_to_message_id: int,
        reply_key: UUID,
        files: Sequence[ReplyFile],
    ) -> dict:
        """Answer one incoming email. The reply is saved and committed first, then sent once: never retried, because a
        second try could email the person twice. For the same reason a reply_key seen before sends nothing."""
        self._get_conversation(conversation_id)
        message_key = f"out:{reply_key.hex}"
        _wait_for_turn("message", message_key)
        repeat = self._saved_reply(conversation_id, message_key)
        if repeat is not None:
            return repeat
        content = clean_reply_text(content)
        files = [clean_reply_file(file) for file in files]
        check_reply(content, files, allowed_extensions=get_setting("SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS"))
        target = self._named_target(conversation_id, reply_to_message_id)
        config = current_app.config
        payload = build_reply_payload(
            original=target.message,
            sender_email=target.from_address,
            sender_name=config["BREVO_SENDER_NAME"] or config["COMPANY_NAME"],
            to_email=target.to_address,
            content=content,
            files=[(name, data) for name, _, data in files],
            company_name=config["COMPANY_NAME"],
            website=config["COMPANY_WEBSITE"],
            bot_url=config["COMPANY_TELEGRAM_BOT_URL"],
        )
        try:
            saved = self._store_reply(conversation_id, admin_id, message_key, payload, content, files)
        except IntegrityError:
            # A last resort, as in record_inbound.
            repeat = self._saved_reply(conversation_id, message_key)
            if repeat is None:
                raise
            return repeat
        delivery = self._deliver(payload)
        self._record_delivery(saved["id"], delivery)
        logger.info(
            "Email inbox: admin %s, reply %s to message %s: %s (%d attachments)",
            admin_id,
            saved["id"],
            reply_to_message_id,
            delivery.status.value,
            len(files),
        )
        return {
            "message": {**saved, "delivery_status": delivery.status.value, "delivery_error": delivery.error},
            "delivery": {
                "success": delivery.status is SupportMessageDeliveryStatus.SENT,
                "error": delivery.error,
            },
        }

    @staticmethod
    def _saved_reply(conversation_id: int, message_key: str) -> Optional[dict]:
        """What send_reply answers for a reply that is already saved, or None."""
        reply = EmailMessage.query.filter_by(message_key=message_key).first()
        if reply is None:
            return None
        if reply.conversation_id != conversation_id or reply.direction is not SupportMessageDirection.OUTBOUND:
            raise ValidationError("This reply_key belongs to another message")
        logger.info("Email inbox: repeat of reply %s, not sent again", reply.id)
        error = reply.delivery_error
        if reply.delivery_status is SupportMessageDeliveryStatus.PENDING:
            error = error or _STILL_PENDING
        return {
            "message": message_to_dict(reply),
            "delivery": {"success": reply.delivery_status is SupportMessageDeliveryStatus.SENT, "error": error},
        }

    def _named_target(self, conversation_id: int, message_id: int) -> ReplyTarget:
        message = EmailMessage.query.filter_by(
            id=message_id, conversation_id=conversation_id, direction=SupportMessageDirection.INBOUND
        ).first()
        if message is None:
            raise ValidationError("The email to answer is not an incoming email of this conversation")
        target = self._target_of(message)
        if target is None:
            raise ValidationError("This email names no address to answer")
        return target

    def _store_reply(
        self,
        conversation_id: int,
        admin_id: int,
        message_key: str,
        payload: dict,
        content: str,
        files: Sequence[ReplyFile],
    ) -> dict:
        """Commit the reply as pending. Returns it as the API shows it: reading the row after the commit would open a
        transaction, which would then stay open during the call to Brevo."""
        headers = payload.get("headers", {})
        sender = payload["sender"]["email"]
        with self._files_with_rows(message_key) as save_file:
            attachments = [
                EmailAttachment(file_name=name, mime_type=mime_type, size=len(data), storage_path=save_file(data))
                for name, mime_type, data in files
            ]
            conversation = self._get_conversation(conversation_id, lock=True)
            # Or the foreign key would make the INSERT wait for this row, with the reply's text in it (_wait_for_turn).
            db.session.query(User.id).filter_by(id=admin_id).with_for_update(read=True, key_share=True).one()
            message = EmailMessage(
                conversation_id=conversation_id,
                direction=SupportMessageDirection.OUTBOUND,
                mailbox=sender,
                message_key=message_key,
                in_reply_to=headers.get("In-Reply-To"),
                references=headers.get("References"),
                from_address=sender,
                to_address=payload["to"][0]["email"],
                subject=payload["subject"],
                body_text=content,
                gmail_copy=False,
                sender_admin_id=admin_id,
                delivery_status=SupportMessageDeliveryStatus.PENDING,
                is_read=True,
                attachments=attachments,
            )
            db.session.add(message)
            db.session.flush()
            self._show_as_last(conversation, message, message.direction, message.created_at)
            saved = message_to_dict(message)
            db.session.commit()
        return saved

    @staticmethod
    def _deliver(payload: dict) -> Delivery:
        def failed(error: str) -> Delivery:
            return Delivery(SupportMessageDeliveryStatus.FAILED, error)

        def unknown(what_happened: str) -> Delivery:
            return Delivery(SupportMessageDeliveryStatus.PENDING, f"{what_happened}, {_CHECK_FIRST}")

        api_key = current_app.config["BREVO_API_KEY"]
        if not api_key:
            return failed("Email sending is not set up, so the email was not sent.")
        result = send_brevo_email(payload, api_key=api_key)
        if result["success"]:
            message_id = str(result["message_id"] or "").strip("<>")
            if not message_id:
                return unknown("Brevo's answer could not be read")
            return Delivery(SupportMessageDeliveryStatus.SENT, provider_message_id=message_id)
        status = result["status_code"]
        if status is None:
            if result["never_connected"]:
                return failed("Brevo could not be reached, so the email was not sent.")
            return unknown("Brevo gave no answer")
        if status >= 500:  # not a refusal: a gateway answers so when it lost track of the request
            return unknown(f"Brevo had a problem (HTTP {status})")
        return failed(f"Brevo refused the email (HTTP {status}), so it was not sent.")

    @staticmethod
    def _record_delivery(message_id: int, delivery: Delivery) -> None:
        """Never raises: the email may have left by now, and an error answer would make the admin send it again."""
        try:
            message = db.session.get(EmailMessage, message_id)
            message.delivery_status = delivery.status
            message.delivery_error = delivery.error
            message.provider_message_id = delivery.provider_message_id
            db.session.commit()
        except Exception:  # noqa: BLE001
            _log_and_go_on(f"what became of reply {message_id} was not saved ({delivery.status.value})")
            _roll_back()

    def apply_delivery_event(self, event: dict) -> bool:
        """What Brevo reports about one email, taken as it arrives from outside. True when it was one of our replies and
        its delivery status was set; every other email the system sends is reported too."""
        name, sent_id = event.get("event"), event.get("message-id")
        if not isinstance(name, str) or not isinstance(sent_id, str):
            return False
        if name == "delivered":
            status, error = SupportMessageDeliveryStatus.SENT, None
        elif name in _NOT_DELIVERED:
            reason = event.get("reason")
            reason = one_line(reason) if isinstance(reason, str) else ""
            status, error = SupportMessageDeliveryStatus.FAILED, (reason or _NOT_DELIVERED[name])[:500]
        else:
            return False
        provider_message_id = storable(sent_id).strip("<>")
        if not provider_message_id:
            return False
        try:
            # Locked, so that the UPDATE, which holds the reason, never waits (_wait_for_turn).
            reply = (
                EmailMessage.query.filter_by(
                    direction=SupportMessageDirection.OUTBOUND, provider_message_id=provider_message_id
                )
                .with_for_update()
                .first()
            )
            if reply is None:
                logger.debug("Email inbox: a delivery event names no reply of ours")
                return False
            reply.delivery_status, reply.delivery_error = status, error
            db.session.commit()
        except Exception:
            _roll_back()
            raise
        logger.info("Email inbox: reply %s is %s, by Brevo's report", reply.id, status.value)
        return True

    def mark_read(self, conversation_id: int) -> int:
        self._get_conversation(conversation_id)
        count = (
            self._incoming_unread()
            .filter(EmailMessage.conversation_id == conversation_id)
            .update({EmailMessage.is_read: True}, synchronize_session=False)
        )
        db.session.commit()
        return count

    def set_spam(self, conversation_id: int, is_spam: bool) -> dict:
        conversation = self._get_conversation(conversation_id, lock=True)
        if conversation.is_spam and not is_spam:
            # What the list shows stood still while the sender was spam.
            newest = self._newest_first(conversation_id).first()
            if newest is not None:
                self._show_as_last(conversation, newest, newest.direction, newest.created_at)
        conversation.is_spam = is_spam
        db.session.commit()
        logger.info("Email inbox: conversation %s spam=%s", conversation_id, is_spam)
        return self._conversation_dict(conversation)

    def open_attachment(self, attachment_id: int) -> Tuple[EmailAttachment, BinaryIO]:
        """The row and its open file, which the caller closes."""
        attachment = db.session.get(EmailAttachment, attachment_id)
        if attachment is None or not attachment.is_stored:
            raise NotFoundError("Attachment not found")
        return attachment, MailFileStore().open(attachment.storage_path)

    @staticmethod
    def _get_conversation(conversation_id: int, *, lock: bool = False) -> EmailConversation:
        """With lock, as it is now and until the commit: SQLAlchemy leaves a column out of its UPDATE when the value
        equals the one it read, so an older read could mix two requests' values."""
        conversation = db.session.get(
            EmailConversation, conversation_id, with_for_update=lock or None, populate_existing=lock
        )
        if conversation is None:
            raise NotFoundError("Conversation not found")
        return conversation

    @staticmethod
    def _newest_first(conversation_id: int):
        return EmailMessage.query.filter_by(conversation_id=conversation_id).order_by(
            EmailMessage.created_at.desc(), EmailMessage.id.desc()
        )

    @staticmethod
    def _incoming_unread():
        return EmailMessage.query.filter(
            EmailMessage.direction == SupportMessageDirection.INBOUND, EmailMessage.is_read.is_(False)
        )

    @classmethod
    def _search_filter(cls, search: str):
        def contains(column, text: str):
            for special in (_LIKE_ESCAPE, "%", "_"):
                text = text.replace(special, _LIKE_ESCAPE + special)
            return column.ilike(f"%{text}%", escape=_LIKE_ESCAPE)

        # What a matched conversation shows as its name: the account's, or its phone when it has none.
        account_label = or_(build_name_match_clause(search, contains=contains), contains(User.phone, search))
        return or_(
            contains(EmailConversation.sender_address, search),
            contains(EmailConversation.sender_name, search),
            # EXISTS, not a join: a conversation with several matching subjects is still one row.
            EmailConversation.messages.any(contains(EmailMessage.subject, search)),
            select(User.id).where(cls._is_customer_of(), account_label).correlate(EmailConversation).exists(),
        )

    @staticmethod
    def _is_customer_of():
        """SQL: the `User` may be shown as who writes in the `EmailConversation`. Only a verified sender has one, a
        deactivated account is nobody's, and a merged one no longer exists."""
        return and_(
            EmailConversation.sender_verified.is_(True),
            func.lower(User.email) == EmailConversation.sender_address,
            User.status != UserStatus.INACTIVE,
        )

    def _conversation_dict(self, conversation: EmailConversation) -> dict:
        unread_count = self._incoming_unread().filter(EmailMessage.conversation_id == conversation.id).count()
        return self._conversation_dicts([(conversation, unread_count)])[0]

    def _conversation_dicts(self, rows: Sequence[Tuple[EmailConversation, int]]) -> List[dict]:
        customers = self._match_customers([conversation for conversation, _ in rows])
        return [
            conversation_to_dict(conversation, customer=customers.get(conversation.id), unread_count=unread_count)
            for conversation, unread_count in rows
        ]

    @classmethod
    def _match_customers(cls, conversations: Sequence[EmailConversation]) -> dict:
        """{conversation id: account}, in one query. Addresses are unique only as written, so when several accounts
        differ in letter case the oldest one is taken."""
        matches = (
            db.session.query(EmailConversation.id, User)
            .join(User, cls._is_customer_of())
            .filter(EmailConversation.id.in_([conversation.id for conversation in conversations]))
            .order_by(User.id)
        )
        customers = {}
        for conversation_id, user in matches:
            customers.setdefault(conversation_id, user)
        return customers

    # --- Recording an incoming email -----------------------------------------

    @staticmethod
    def _message_key(email: ParsedEmail, raw: bytes) -> str:
        if email.message_id and len(email.message_id) <= MAX_MESSAGE_KEY_CHARS:
            return email.message_id
        return f"{HASH_KEY_PREFIX}{hashlib.sha256(raw).hexdigest()}"

    @staticmethod
    def _find_repeat(message_key: str, email: ParsedEmail) -> Optional[EmailMessage]:
        stored = EmailMessage.query.filter_by(message_key=message_key).first()
        if stored is not None:
            logger.info(
                "Email inbox: repeat of message %s (another sender: %s)",
                stored.id,
                stored.from_address != email.from_address,
            )
        return stored

    def _store_inbound(self, email: ParsedEmail, details: dict) -> Tuple[EmailMessage, bool]:
        """(message, whether it is new), committed."""
        message_key = details["message_key"]
        with self._files_with_rows(message_key) as save_file:
            _wait_for_turn("message", message_key)
            repeat = self._find_repeat(message_key, email)
            if repeat is not None:
                return repeat, False
            conversation = self._conversation_of(email)
            message = EmailMessage(
                conversation=conversation,
                direction=SupportMessageDirection.INBOUND,
                in_reply_to=email.in_reply_to,
                references=email.references,
                from_address=email.from_address,
                reply_to_address=email.reply_to_address,
                cc=email.cc,
                subject=email.subject,
                body_text=email.body_text,
                content_state=email.content_state,
                dmarc_result=email.dmarc_result,
                attachments=self._store_attachments(email.attachments, save_file, keep_files=not conversation.is_spam),
                **details,
            )
            db.session.add(message)
            db.session.commit()
        return message, True

    @staticmethod
    @contextmanager
    def _files_with_rows(message_key: str) -> Iterator[Callable[[bytes], str]]:
        """Files and rows together: gives a function that stores a file, and removes the files again when the block,
        which ends with the commit of the message with this key, fails."""
        store = MailFileStore()
        paths: List[str] = []

        def save_file(content: bytes) -> str:
            paths.append(store.save(content))
            return paths[-1]

        try:
            yield save_file
        except BaseException as failure:
            _roll_back()
            # After an IntegrityError a row with this key is another request's.
            if paths and (isinstance(failure, IntegrityError) or not _may_be_stored(message_key)):
                for path in paths:
                    try:
                        store.delete(path)
                    except Exception:  # noqa: BLE001
                        _log_and_go_on("a file without a row was not removed")
            raise

    def _conversation_of(self, email: ParsedEmail) -> EmailConversation:
        """The sender's conversation, new or known, brought up to date with this email."""
        conversation = self._get_conversation(self._conversation_id(email.from_address or UNKNOWN_SENDER), lock=True)
        verified = dmarc_passed(email.dmarc_result)
        # A name kept from before the first verified email may be one that anybody chose.
        if verified and not conversation.sender_verified:
            conversation.sender_name = email.from_name
        else:
            conversation.sender_name = email.from_name or conversation.sender_name
        conversation.sender_verified = verified
        # An email from a spam sender must not bring the conversation back up.
        if not conversation.is_spam:
            self._show_as_last(conversation, email, SupportMessageDirection.INBOUND, datetime.now(timezone.utc))
        return conversation

    @staticmethod
    def _conversation_id(sender: str) -> int:
        _wait_for_turn("sender", sender)
        find = select(EmailConversation.id).filter_by(sender_address=sender)
        conversation_id = db.session.scalar(find)
        if conversation_id is None:
            db.session.execute(
                insert(EmailConversation)
                .values(sender_address=sender)
                .on_conflict_do_nothing(index_elements=[EmailConversation.sender_address])
            )
            conversation_id = db.session.scalar(find)
        return conversation_id

    @classmethod
    def _show_as_last(
        cls,
        conversation: EmailConversation,
        email: Union[ParsedEmail, EmailMessage],
        direction: SupportMessageDirection,
        at: datetime,
    ) -> None:
        """Let the list show this email. The four fields describe one email together."""
        conversation.last_message_at = at
        conversation.last_message_preview = cls._preview(email)
        conversation.last_message_subject = email.subject
        conversation.last_message_direction = direction

    @staticmethod
    def _preview(email: Union[ParsedEmail, EmailMessage]) -> Optional[str]:
        new_text, _ = split_quoted(email.body_text)
        if new_text:
            return new_text[:PREVIEW_LEN]
        if email.attachments:
            return f"📎 {email.attachments[0].file_name}"[:PREVIEW_LEN]
        return None

    def _store_attachments(
        self,
        attachments: Sequence[ParsedAttachment],
        save_file: Callable[[bytes], str],
        *,
        keep_files: bool,
    ) -> List[EmailAttachment]:
        """A row for every file; one that is not kept has no storage_path."""
        rows = []
        for position, attachment in enumerate(attachments):
            storage_path = None
            if keep_files and position < MAX_STORED_ATTACHMENTS and not self._is_dangerous(attachment.file_name):
                storage_path = save_file(attachment.content)
            rows.append(
                EmailAttachment(
                    file_name=attachment.file_name,
                    mime_type=attachment.mime_type,
                    size=len(attachment.content),
                    storage_path=storage_path,
                )
            )
        return rows

    @staticmethod
    def _is_dangerous(file_name: str) -> bool:
        # Windows drops trailing dots and spaces, so "invoice.exe. ." is saved there as "invoice.exe".
        _, dot, extension = file_name.rstrip(". ").rpartition(".")
        return f"{dot}{extension}".lower() in FileValidator.DANGEROUS_EXTENSIONS


def _wait_for_turn(kind: str, name: str) -> None:
    """From here to the commit, one request at a time for this message or sender: the message first, then the sender.

    Simultaneous requests must meet here and nowhere else. Postgres logs each statement that fails, and in production
    each one that waits for more than a second (log_lock_waits), with all its values: an address, a whole email. This
    statement holds only a number.
    """
    if db.engine.dialect.name == "postgresql":  # SQLite takes one writer at a time
        number = int.from_bytes(hashlib.sha256(f"{kind}:{name}".encode()).digest()[:8], "big", signed=True)
        db.session.execute(select(func.pg_advisory_xact_lock(number)))


# --- Cleaning up after a failure: nothing here may raise, or it would hide that failure -------------------------------


def _log_and_go_on(problem: str) -> None:
    # A warning: production sends an error to Sentry with the variables of every caller, the text of an email included.
    logger.warning("Email inbox: %s: %s", problem, current_failure())


def _roll_back() -> None:
    try:
        db.session.rollback()
    except Exception:  # noqa: BLE001
        _log_and_go_on("the rollback failed")


def _may_be_stored(message_key: str) -> bool:
    """Whether the message was committed after all, its confirmation lost on the way. Yes when nobody can say: a stray
    file is better than a lost document."""
    try:
        # A connection of its own: the session may still hold the rows that it failed to commit.
        with db.engine.connect() as connection:
            query = select(EmailMessage.id).where(EmailMessage.message_key == message_key)
            return connection.execute(query).first() is not None
    except Exception:  # noqa: BLE001
        _log_and_go_on("whether a message was saved is not known, so its files stay")
        return True
