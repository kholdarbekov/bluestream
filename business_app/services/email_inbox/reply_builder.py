"""An admin's answer to an incoming email, as the payload for Brevo's email API. Pure: sends and stores nothing."""

from __future__ import annotations

import base64
import re
from html import escape
from typing import Collection, Dict, List, Optional, Sequence, Tuple

from business_app.models.email_inbox import EmailMessage
from business_app.services.email_inbox.mime_parser import (
    MAX_MIME_TYPE_CHARS,
    MAX_SUBJECT_CHARS,
    cut_file_name,
    one_line,
    split_quoted,
    storable,
)
from business_app.utils.exceptions import ValidationError
from business_app.utils.helpers import is_allowed_file, sanitize_filename
from business_app.utils.timezone_utils import format_datetime_for_user
from shared.constants import DISPLAY_TIMEZONE

MAX_REPLY_CHARS = 20_000
MAX_REPLY_FILES = 10
MAX_QUOTE_CHARS = 10_000
# With the header's name, within the 998 characters that one line of an email may have.
MAX_REFERENCES_CHARS = 900

_MESSAGE_ID = r"[!-;=?-~]+"  # printable ASCII without a space, "<" or ">"

ReplyFile = Tuple[str, str, bytes]  # name, MIME type, content


def clean_reply_text(content: str) -> str:
    return storable(content).replace("\r\n", "\n").replace("\r", "\n").strip()


def clean_reply_file(file: ReplyFile) -> ReplyFile:
    # Not `secure_filename`, which drops every Cyrillic letter.
    name, mime_type, data = file
    return (
        cut_file_name(one_line(sanitize_filename(name))),
        one_line(mime_type or "")[:MAX_MIME_TYPE_CHARS] or "application/octet-stream",
        data,
    )


def check_reply(content: str, files: Sequence[ReplyFile], *, allowed_extensions: Collection[str]) -> None:
    """Raise ValidationError unless this cleaned text and these cleaned files may be sent."""
    if not content and not files:
        raise ValidationError("Write a message or attach a file")
    if len(content) > MAX_REPLY_CHARS:
        raise ValidationError(f"The message must be at most {MAX_REPLY_CHARS} characters")
    if len(files) > MAX_REPLY_FILES:
        raise ValidationError(f"At most {MAX_REPLY_FILES} files can be attached")
    for name, _, data in files:
        if not is_allowed_file(name, allowed_extensions):
            raise ValidationError(f"File type not allowed. Allowed types: {', '.join(sorted(allowed_extensions))}")
        if not data:
            raise ValidationError("An attached file is empty")


def build_reply_payload(
    *,
    original: EmailMessage,
    sender_email: str,
    sender_name: str,
    to_email: str,
    content: str,
    files: Sequence[Tuple[str, bytes]],
    company_name: str,
    website: str,
    bot_url: str,
) -> dict:
    """The reply to `original`. No value that becomes a header can carry a line break, which could add a header."""
    footer = f"-- \n{company_name}\n{website}\nTelegram: {bot_url}"
    text = "\n\n".join(filter(None, (content, footer, _quote(original))))
    payload = {
        "sender": {"name": one_line(sender_name), "email": one_line(sender_email)},
        "to": [{"email": one_line(to_email)}],
        "replyTo": {"email": one_line(sender_email)},
        "subject": _subject(original.subject, company_name),
        "textContent": text,
        "htmlContent": escape(text).replace("\n", "<br>"),
        "tags": ["support-reply"],
    }
    headers = _threading_headers(original)
    if headers:
        payload["headers"] = headers
    if files:
        payload["attachment"] = [
            {"name": one_line(name), "content": base64.b64encode(data).decode("ascii")} for name, data in files
        ]
    return payload


def _subject(original_subject: Optional[str], company_name: str) -> str:
    subject = one_line(original_subject or "") or one_line(company_name)
    if not re.match(r"re\s*:", subject, re.IGNORECASE):
        subject = f"Re: {subject}"
    return subject[:MAX_SUBJECT_CHARS]


def _quote(original: EmailMessage) -> str:
    new_text, _ = split_quoted(original.body_text)
    if not new_text.strip():
        return ""
    received_at = format_datetime_for_user(original.created_at, "%d.%m.%Y %H:%M", DISPLAY_TIMEZONE)
    introduction = ", ".join(filter(None, (original.from_address, received_at)))
    return "\n".join([f"{introduction}:", *(f"> {line}" for line in new_text[:MAX_QUOTE_CHARS].split("\n"))])


def _threading_headers(original: EmailMessage) -> Dict[str, str]:
    """What keeps the reply in the same thread (RFC 5322, 3.6.4)."""
    message_id = original.message_id
    if message_id is None or not re.fullmatch(_MESSAGE_ID, message_id):
        return {}
    answered = f"<{message_id}>"
    thread: List[str] = re.findall(f"<{_MESSAGE_ID}>", original.references or original.in_reply_to or "")
    thread.append(answered)
    while len(" ".join(thread)) > MAX_REFERENCES_CHARS:
        del thread[0]
    return {"In-Reply-To": answered, "References": " ".join(thread)}
