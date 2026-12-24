"""POST /api/v1/admin/support/email/conversations/<id>/reply: what leaves for Brevo, and what is kept of it.

A mistake here emails a real person the wrong thing, or emails them twice. Only the HTTP call to Brevo is faked.
"""

import base64
import io
import json
import logging
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
import requests
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from urllib3 import HTTPSConnectionPool
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError, SSLError

from business_app.models.email_inbox import EmailAttachment, EmailConversation, EmailMessage
from business_app.models.support import SupportMessage, SupportMessageDeliveryStatus, SupportMessageDirection
from business_app.services import brevo_client
from business_app.services.email_inbox.file_store import MailFileStore
from shared.enums import UserRole
from shared.settings import get_setting
from tests.integration.pg_race_harness import await_a_lock_waiter, double_tap, finish, start_thread
from tests.integration.test_admin_support_email_api import (
    BASE,
    _Admin,
    _customer,
    _headers,
    _item,
    _receive,
    _service_class,
)
from tests.integration.test_admin_support_email_api import admin  # noqa: F401  (a fixture)
from tests.integration.test_email_inbound_api import INFO, SECRET, SUPPORT, _email, _files, _post
from tests.integration.test_email_inbound_api import _no_database_error, _nothing_personal_waits
from tests.integration.test_email_inbound_api import post, store_root  # noqa: F401  (fixtures)
from tests.integration.test_security_settings import _reset, _save
from tests.integration.test_security_settings import admin as settings_admin  # noqa: F401  (a fixture)
from tests.integration.test_support_admin_outbound import _conversation, _fake_telegram
from tests.notification_send_fakes import BREVO_URL

pytestmark = pytest.mark.integration

CONFIG = {
    "BREVO_API_KEY": "brevo-test-key",
    "BREVO_SENDER_NAME": "Aqua Element Support",
    "COMPANY_NAME": "Aqua Element",
    "COMPANY_EMAIL": INFO,
    "MAIL_SUPPORT_EMAIL": SUPPORT,
    "COMPANY_WEBSITE": "https://aqua-element.uz",
    "COMPANY_TELEGRAM_BOT_URL": "https://t.me/aqua_element_bot",
}
FOOTER = "-- \nAqua Element\nhttps://aqua-element.uz\nTelegram: https://t.me/aqua_element_bot"


@pytest.fixture(autouse=True)
def no_real_email(monkeypatch):
    """The test container holds a real Brevo key. pytest.fail, because the sender swallows an ordinary exception."""
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: pytest.fail("a real email was about to be sent"))


class _Brevo:
    """Stands in for `requests.post`. `answer` is (status, body), or an exception to raise."""

    def __init__(self):
        self.answer = (201, {"messageId": "<brevo-1@smtp-relay.example>"})
        self.calls = []
        self.during_the_call = lambda: None

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        self.during_the_call()
        if isinstance(self.answer, Exception):
            raise self.answer
        response = requests.Response()
        response.status_code, body = self.answer
        response._content = json.dumps(body).encode()
        return response

    @property
    def payload(self):
        assert len(self.calls) == 1, f"{len(self.calls)} emails were sent"
        return self.calls[0][1]["json"]


def _configured(app, monkeypatch):
    for key, value in CONFIG.items():
        monkeypatch.setitem(app.config, key, value)
    fake = _Brevo()
    monkeypatch.setattr(requests, "post", fake)
    return fake


@pytest.fixture
def brevo(app, monkeypatch, no_real_email):
    return _configured(app, monkeypatch)


def _reply_form(message, content, *, files=(), **fields):
    form = {"content": content, "reply_to_message_id": str(message.id), "reply_key": str(uuid4()), **fields}
    form["files"] = [(io.BytesIO(data), name) for name, data in files]
    return {name: value for name, value in form.items() if value is not None}


def _reply(admin, message, content="Here is our answer.", *, conversation_id=None, **fields):
    return admin.post(
        f"/conversations/{conversation_id or message.conversation_id}/reply",
        data=_reply_form(message, content, **fields),
        content_type="multipart/form-data",
    )


def _answer(resp):
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["data"]


def _replies():
    return EmailMessage.query.filter_by(direction=SupportMessageDirection.OUTBOUND).all()


def _nothing_happened(brevo, store_root):
    assert brevo.calls == []
    assert _replies() == []
    assert _files(store_root) == []


# --- What is sent, and to whom -----------------------------------------------


@pytest.mark.parametrize("mailbox", [INFO, SUPPORT])
def test_reply_goes_from_the_address_written_to(db, post, admin, brevo, mailbox):
    message = _receive(
        post,
        _email(subject="Lab report", text="Please send it.", Message_ID="<m2@x>", References="<m1@x>"),
        envelope_to=mailbox,
    )

    _answer(_reply(admin, message, "Hello!\r\nHere it is.  "))

    url, request = brevo.calls[0]
    assert (url, request["headers"]["api-key"]) == (BREVO_URL, "brevo-test-key")
    assert request["timeout"] == get_setting("EMAIL_API_TIMEOUT_SECONDS")
    payload = brevo.payload
    head, _, quote = payload["textContent"].partition(f"\n\n{FOOTER}\n\n")
    assert head == "Hello!\nHere it is."
    assert re.fullmatch(r"dilnoza@example\.com, \d\d\.\d\d\.\d{4} \d\d:\d\d:\n> Please send it\.", quote)
    assert payload == {
        "sender": {"name": "Aqua Element Support", "email": mailbox},
        "to": [{"email": "dilnoza@example.com"}],
        "replyTo": {"email": mailbox},
        "subject": "Re: Lab report",
        "textContent": payload["textContent"],
        "htmlContent": payload["textContent"].replace(">", "&gt;").replace("\n", "<br>"),
        "headers": {"In-Reply-To": "<m2@x>", "References": "<m1@x> <m2@x>"},
        "tags": ["support-reply"],
    }


def test_the_brand_name_stands_in_for_an_empty_sender_name(app, post, admin, brevo, monkeypatch):
    monkeypatch.setitem(app.config, "BREVO_SENDER_NAME", "")
    _answer(_reply(admin, _receive(post, _email())))
    assert brevo.payload["sender"] == {"name": "Aqua Element", "email": INFO}


def test_reply_answers_the_named_email_not_the_newest(post, admin, brevo):
    named = _receive(
        post,
        _email(subject="First", text="One", Message_ID="<1@x>", Reply_To="office@example.com"),
        envelope_to=SUPPORT,
    )
    newer = _receive(
        post,
        _email(subject="Second", text="Two", Message_ID="<2@x>", Reply_To="attacker@example.org"),
        envelope_to=INFO,
    )
    thread = admin.data(f"/conversations/{named.conversation_id}/messages")
    assert thread["reply_target"]["message_id"] == newer.id

    _answer(_reply(admin, named))

    payload = brevo.payload
    assert payload["to"] == [{"email": "office@example.com"}]
    assert payload["sender"]["email"] == payload["replyTo"]["email"] == SUPPORT
    assert payload["subject"] == "Re: First"
    assert payload["headers"]["In-Reply-To"] == "<1@x>"
    assert "> One" in payload["textContent"] and "Two" not in payload["textContent"]


def test_the_addresses_shown_are_the_ones_used(post, admin, brevo):
    message = _receive(post, _email(Reply_To="office@example.com"), envelope_to="sales@aqua-element.uz")
    shown = admin.data(f"/conversations/{message.conversation_id}/messages")["reply_target"]

    _answer(_reply(admin, message))

    assert shown == {"message_id": message.id, "to": "office@example.com", "from": INFO}
    assert (brevo.payload["to"][0]["email"], brevo.payload["sender"]["email"]) == (shown["to"], shown["from"])


def test_reply_target_must_be_an_incoming_email_of_this_conversation(db, post, admin, brevo, store_root):
    message = _receive(post, _email(Message_ID="<1@x>"))
    stranger = _receive(post, _email(sender="akmal@example.com", Message_ID="<2@x>"))
    ours = EmailMessage(
        conversation_id=message.conversation_id, direction=SupportMessageDirection.OUTBOUND, message_key="ours"
    )
    db.session.add(ours)
    db.session.commit()

    for target in (stranger.id, ours.id, 999, 0, -1, "9" * 30, "abc", "", None):
        resp = _reply(admin, message, reply_to_message_id=target)
        assert resp.status_code == 400, target

    assert brevo.calls == []
    assert _replies() == [ours]


def test_an_email_with_nobody_to_write_to_is_400(post, admin, brevo, store_root):
    message = _receive(post, _email(sender=None), envelope_from="<>")

    assert _reply(admin, message).status_code == 400
    _nothing_happened(brevo, store_root)


# --- What is kept ------------------------------------------------------------


def test_the_reply_is_shown_in_the_thread_and_the_list(db, post, admin, admin_user, brevo):
    message = _receive(post, _email(subject="Lab report", Message_ID="<m2@x>", References="<m1@x>"))
    _receive(post, _email(sender="akmal@example.com", Message_ID="<a@x>"))

    key = "0F8FAD5B-D9CB-469F-A165-70867728950E"

    data = _answer(_reply(admin, message, "Our answer\n> with a line like a quote\nand an end", reply_key=key))

    assert data["delivery"] == {"success": True, "error": None}
    thread = admin.data(f"/conversations/{message.conversation_id}/messages")
    assert thread["items"][-1] == data["message"]
    assert data["message"] == {
        "id": data["message"]["id"],
        "direction": "outbound",
        "created_at": data["message"]["created_at"],
        "subject": "Re: Lab report",
        "content": "Our answer\n> with a line like a quote\nand an end",
        "quoted_text": None,
        "mailbox": INFO,
        "from_address": INFO,
        "reply_to_address": None,
        "to_address": "dilnoza@example.com",
        "cc": None,
        "sender_verified": None,
        "content_note": None,
        "delivery_status": "sent",
        "delivery_error": None,
        "sender_admin_id": admin_user.id,
        "attachments": [],
    }
    row = _replies()[0]
    assert row.message_key == "out:0f8fad5bd9cb469fa16570867728950e"
    assert row.provider_message_id == "brevo-1@smtp-relay.example"
    assert (row.in_reply_to, row.references) == ("<m2@x>", "<m1@x> <m2@x>")
    assert row.is_read is True

    first = admin.data("/conversations")["items"][0]
    assert first["sender_address"] == "dilnoza@example.com", "the reply brings its conversation up"
    assert first["last_message_preview"] == "Our answer\n> with a line like a quote\nand an end"
    assert (first["last_message_subject"], first["last_message_direction"]) == ("Re: Lab report", "outbound")
    assert first["unread_count"] == 1
    assert thread["reply_target"]["message_id"] == message.id


def test_the_reply_keeps_where_it_went(post, admin, brevo):
    """The answer may go elsewhere than to the sender, and a later email may name yet another address."""
    message = _receive(post, _email(Message_ID="<1@x>", Reply_To="Office@example.com"))
    _answer(_reply(admin, message))
    _receive(post, _email(Message_ID="<2@x>"))

    items = admin.data(f"/conversations/{message.conversation_id}/messages")["items"]

    assert [item["to_address"] for item in items] == [None, "office@example.com", None]
    assert brevo.payload["to"] == [{"email": "office@example.com"}]


def test_file_reply_is_sent_and_stored(db, post, admin, brevo, store_root):
    message = _receive(post, _email())
    long_name = "я" * 300 + ".PDF"

    data = _answer(_reply(admin, message, "", files=[("отчёт: май/2026.pdf", b"%PDF-1.4 \xff"), (long_name, b"two")]))

    names = ["отчёт_ май_2026.pdf", "я" * 251 + ".PDF"]
    assert brevo.payload["attachment"] == [
        {"name": names[0], "content": base64.b64encode(b"%PDF-1.4 \xff").decode()},
        {"name": names[1], "content": base64.b64encode(b"two").decode()},
    ]
    assert brevo.payload["textContent"].startswith("-- \n")
    first, second = data["message"]["attachments"]
    assert first == {
        "id": first["id"],
        "file_name": names[0],
        "mime_type": "application/pdf",
        "size": 10,
        "is_stored": True,
        "opens_inline": False,
    }
    assert second["file_name"] == names[1]
    assert admin.get(f"/attachments/{first['id']}").data == b"%PDF-1.4 \xff"
    assert len(_files(store_root)) == 2
    assert [row.message_id for row in EmailAttachment.query.all()] == [data["message"]["id"]] * 2
    assert _item(admin, "dilnoza@example.com")["last_message_preview"] == f"📎 {names[0]}"


def test_reply_is_saved_before_sending(db, post, admin, brevo, store_root):
    message = _receive(post, _email())
    seen = []

    def look():
        db.session.rollback()  # leaves only what was committed
        row = _replies()[0]
        seen.append((row.body_text, row.delivery_status, row.conversation.last_message_preview))
        seen.append(len(_files(store_root)))

    brevo.during_the_call = look
    _answer(_reply(admin, message, files=[("a.pdf", b"a")]))

    assert seen == [("Here is our answer.", SupportMessageDeliveryStatus.PENDING, "Here is our answer."), 1]
    assert _replies()[0].delivery_status is SupportMessageDeliveryStatus.SENT


def test_a_reply_to_a_hidden_sender_leaves_them_hidden(post, admin, brevo):
    message = _receive(post, _email())
    admin.spam(message.conversation_id, True)

    _answer(_reply(admin, message))

    assert admin.data("/conversations")["total"] == 0
    hidden = _item(admin, "dilnoza@example.com", spam="true")
    assert (hidden["is_spam"], hidden["last_message_direction"]) == (True, "outbound")


# --- What is refused ---------------------------------------------------------


@pytest.mark.parametrize("name", ["virus.exe", "report", "report.pdf.exe", "report.pdf.", "page.html", "pdf"])
def test_disallowed_type_is_400_and_nothing_is_sent(post, admin, brevo, store_root, name):
    resp = _reply(admin, _receive(post, _email()), files=[("good.pdf", b"ok"), (name, b"MZ")])

    assert resp.status_code == 400
    assert "Allowed types: doc, docx, jpeg, jpg, pdf, png, ppt, pptx, xls, xlsx" in resp.get_data(as_text=True)
    _nothing_happened(brevo, store_root)


@pytest.mark.parametrize("content", ["", "  \r\n ", "\x00", None])
def test_empty_reply_is_400(post, admin, brevo, store_root, content):
    assert _reply(admin, _receive(post, _email()), content).status_code == 400
    _nothing_happened(brevo, store_root)


def test_an_empty_file_is_400(post, admin, brevo, store_root):
    resp = _reply(admin, _receive(post, _email()), files=[("good.pdf", b"ok"), ("empty.pdf", b"")])

    assert resp.status_code == 400
    _nothing_happened(brevo, store_root)


def test_the_limits_on_text_and_files(post, admin, brevo, store_root):
    message = _receive(post, _email())
    longest = "\n".join(["я" * 99] * 200) + "."  # 20,000 characters; a browser sends each line break as two
    assert len(longest) == 20_000
    ten = [(f"{number}.pdf", b"x") for number in range(10)]

    assert _reply(admin, message, longest.replace("\n", "\r\n") + "!").status_code == 400
    assert _reply(admin, message, files=[*ten, ("11.pdf", b"x")]).status_code == 400
    _nothing_happened(brevo, store_root)

    _answer(_reply(admin, message, longest.replace("\n", "\r\n"), files=ten))
    assert _replies()[0].body_text == longest
    assert len(brevo.payload["attachment"]) == 10


def test_too_large_is_413(app, post, admin, brevo, store_root):
    message = _receive(post, _email())

    resp = _reply(admin, message, files=[("big.pdf", b"x" * app.config["MAX_CONTENT_LENGTH"])])

    assert resp.status_code == 413
    _nothing_happened(brevo, store_root)


def test_unknown_conversation_is_404(post, admin, brevo, store_root):
    message = _receive(post, _email())

    for conversation_id in (999, "9" * 30):
        assert _reply(admin, message, conversation_id=conversation_id).status_code == 404
    _nothing_happened(brevo, store_root)


@pytest.mark.parametrize("role, status", [("manager", 403), ("customer", 403), (None, 401)])
def test_only_an_admin_may_reply(app, db, post, brevo, store_root, role, status):
    message = _receive(post, _email())
    headers = {}
    if role:
        user = _customer(db, "other@example.com")
        user.role = UserRole(role)
        db.session.commit()
        headers = _headers(app, user, role)

    resp = app.test_client().post(
        f"{BASE}/conversations/{message.conversation_id}/reply",
        data={"content": "Hi", "reply_to_message_id": message.id, "reply_key": str(uuid4())},
        headers=headers,
    )

    assert resp.status_code == status
    _nothing_happened(brevo, store_root)


# --- The file types setting --------------------------------------------------


def test_new_type_does_not_widen_other_uploads(app, db, post, admin, brevo, monkeypatch):
    _answer(_reply(admin, _receive(post, _email()), files=[("prices.xlsx", b"PK")]))
    assert brevo.payload["attachment"][0]["name"] == "prices.xlsx"

    conversation_id = _conversation("telegram_customer@example.com")
    posts = _fake_telegram(monkeypatch)
    before = SupportMessage.query.count()
    resp = app.test_client().post(
        f"/api/v1/admin/support/conversations/{conversation_id}/attachment",
        headers=admin.headers,
        data={"file": (io.BytesIO(b"PK"), "prices.xlsx")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert (posts, SupportMessage.query.count()) == ([], before)


def test_the_saved_file_types_are_obeyed_and_published(app, db, post, admin, brevo, settings_admin):
    def published():
        resp = app.test_client(use_cookies=False).get("/api/v1/admin/settings/client", headers=settings_admin)
        return resp.get_json()["data"]["SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS"]

    message = _receive(post, _email())
    assert published() == ["png", "jpg", "jpeg", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx"]

    _save(app, settings_admin, {"SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS": ["pdf"]})
    try:
        assert published() == ["pdf"]
        refused = _reply(admin, message, files=[("a.png", b"x")])
        assert refused.status_code == 400
        assert "Allowed types: pdf" in refused.get_data(as_text=True)
    finally:
        _reset(app, settings_admin, ["SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS"])
    _answer(_reply(admin, message, files=[("a.png", b"x")]))


# --- Delivery ----------------------------------------------------------------


UNSURE = "so the email may or may not have been sent. Check with the person before sending it again."


def _connection_error(reason):
    """As requests raises it, with urllib3's own error inside."""
    return requests.exceptions.ConnectionError(MaxRetryError(HTTPSConnectionPool("api.brevo.com"), "/", reason))


@pytest.mark.parametrize(
    "answer, status, error",
    [
        (
            (400, {"message": "bad address dilnoza@example.com", "code": "invalid_parameter"}),
            "failed",
            "Brevo refused the email (HTTP 400), so it was not sent.",
        ),
        ((429, {}), "failed", "Brevo refused the email (HTTP 429), so it was not sent."),
        (
            _connection_error(NewConnectionError(None, "Connection refused")),
            "failed",
            "Brevo could not be reached, so the email was not sent.",
        ),
        (
            requests.exceptions.ConnectTimeout("dilnoza@example.com"),
            "failed",
            "Brevo could not be reached, so the email was not sent.",
        ),
        ((502, {}), "pending", f"Brevo had a problem (HTTP 502), {UNSURE}"),
        (requests.exceptions.ReadTimeout("dilnoza@example.com"), "pending", f"Brevo gave no answer, {UNSURE}"),
        (
            requests.exceptions.ConnectionError(ProtocolError("Connection aborted.", ConnectionResetError())),
            "pending",
            f"Brevo gave no answer, {UNSURE}",
        ),
        (_connection_error(SSLError("bad record")), "pending", f"Brevo gave no answer, {UNSURE}"),
        (requests.exceptions.ChunkedEncodingError("cut off"), "pending", f"Brevo gave no answer, {UNSURE}"),
        ((200, {}), "pending", f"Brevo's answer could not be read, {UNSURE}"),
        ((200, ["<html>"]), "pending", f"Brevo's answer could not be read, {UNSURE}"),
    ],
    ids=[
        *(
            "refused",
            "slow_down",
            "not_connected",
            "connect_timeout",
            "server_error",
            "read_timeout",
            "connection_lost",
        ),
        *("tls", "answer_cut_off", "no_message_id", "not_brevos_answer"),
    ],
)
def test_only_a_certain_refusal_is_failed(post, admin, brevo, store_root, answer, status, error):
    message = _receive(post, _email())
    again = {"files": [("a.pdf", b"a")], "reply_key": str(uuid4())}
    brevo.answer = answer

    data = _answer(_reply(admin, message, **again))

    assert data["delivery"] == {"success": False, "error": error}
    assert (data["message"]["delivery_status"], data["message"]["delivery_error"]) == (status, error)
    row = _replies()[0]
    assert (row.delivery_status, row.delivery_error) == (SupportMessageDeliveryStatus(status), error)
    assert (row.body_text, row.provider_message_id) == ("Here is our answer.", None)

    assert _answer(_reply(admin, message, **again)) == data
    assert len(brevo.calls) == 1, "a second try could email the person twice"

    # On purpose, after checking: the same text under a key of its own.
    brevo.answer = (201, {"messageId": "<b2@x>"})
    assert _answer(_reply(admin, message, files=again["files"]))["delivery"] == {"success": True, "error": None}
    assert (len(brevo.calls), len(_replies())) == (2, 2)


@pytest.mark.parametrize("key", [None, ""])
def test_a_missing_key_is_a_failed_delivery(app, post, admin, brevo, monkeypatch, key):
    monkeypatch.setitem(app.config, "BREVO_API_KEY", key)

    data = _answer(_reply(admin, _receive(post, _email())))

    error = "Email sending is not set up, so the email was not sent."
    assert data["delivery"] == {"success": False, "error": error}
    assert (data["message"]["delivery_status"], data["message"]["delivery_error"]) == ("failed", error)
    assert brevo.calls == []
    assert _replies()[0].delivery_status is SupportMessageDeliveryStatus.FAILED


def test_a_sent_reply_is_reported_as_sent_even_when_that_cannot_be_saved(db, post, admin, brevo, monkeypatch):
    """An error here would make the admin send it again."""
    message = _receive(post, _email())
    commit = db.session.commit

    def fail():
        raise OperationalError("UPDATE", {}, Exception("connection lost"))

    brevo.during_the_call = lambda: monkeypatch.setattr(db.session, "commit", fail)

    data = _answer(_reply(admin, message))

    monkeypatch.setattr(db.session, "commit", commit)
    assert data["delivery"] == {"success": True, "error": None}
    assert data["message"]["delivery_status"] == "sent"
    assert len(brevo.calls) == 1
    assert _replies()[0].delivery_status is SupportMessageDeliveryStatus.PENDING


@pytest.mark.parametrize("broken", ["database", "disk"])
def test_a_reply_that_cannot_be_saved_is_not_sent(db, post, admin, brevo, store_root, monkeypatch, broken):
    message = _receive(post, _email(text="Before"))
    save = MailFileStore.save

    def fail_to_commit():
        assert len(_files(store_root)) == 2, "files are written before the rows"
        raise OperationalError("INSERT", {}, Exception("connection lost"))

    def fail_on_the_second(self, content):
        if _files(store_root):
            raise OSError("No space left on device")
        return save(self, content)

    with monkeypatch.context() as patch:
        if broken == "database":
            patch.setattr(db.session, "commit", fail_to_commit)
        else:
            patch.setattr(MailFileStore, "save", fail_on_the_second)
        assert _reply(admin, message, files=[("a.pdf", b"a"), ("b.pdf", b"b")]).status_code == 500

    _nothing_happened(brevo, store_root)
    assert EmailConversation.query.one().last_message_preview == "Before"


def test_nothing_personal_in_the_logs(app, db, post, admin, brevo, monkeypatch, caplog):
    message = _receive(post, _email(subject="Zebra subject", text="Walrus body"))
    files = [("passport-scan.pdf", b"%PDF")]
    # A variable, because the log keeps the lines of code the error went through.
    refusal = OperationalError("INSERT", {"body": "Giraffe answer"}, Exception("dilnoza@example.com"))
    loggers = (app.logger, brevo_client.logger)
    for logger in loggers:
        caplog.set_level(logging.DEBUG, logger=logger.name)
        logger.addHandler(caplog.handler)
    try:
        _answer(_reply(admin, message, "Giraffe answer", files=files))
        brevo.answer = (400, {"message": "refused", "email": "dilnoza@example.com"})
        _answer(_reply(admin, message, "Giraffe answer", files=files))
        with monkeypatch.context() as patch:

            def fail():
                raise refusal

            patch.setattr(db.session, "commit", fail)
            assert _reply(admin, message, "Giraffe answer", files=files).status_code == 500
    finally:
        for logger in loggers:
            logger.removeHandler(caplog.handler)

    formatter = logging.Formatter()
    lines = "\n".join(formatter.format(record) for record in caplog.records)
    assert f"reply {_replies()[0].id}" in lines
    assert "failed: OperationalError" in lines
    for personal in ("dilnoza", "example.com", INFO, "zebra", "walrus", "giraffe", "passport", "brevo-test-key"):
        assert personal not in lines.lower()


# --- The same reply twice -----------------------------------------------------


@pytest.mark.parametrize("reply_key", [None, "", "abc", "1", "0f8fad5b-d9cb-469f-a165-70867728950"])
def test_a_reply_needs_a_key(post, admin, brevo, store_root, reply_key):
    assert _reply(admin, _receive(post, _email()), reply_key=reply_key).status_code == 400
    _nothing_happened(brevo, store_root)


@pytest.mark.parametrize(
    "answer", [(201, {"messageId": "<b@x>"}), (400, {}), (502, {})], ids=["sent", "failed", "pending"]
)
def test_a_repeat_sends_nothing_and_answers_as_the_first_did(
    app, post, admin, brevo, store_root, settings_admin, answer
):
    message = _receive(post, _email())
    again = {"files": [("a.png", b"x")], "reply_key": str(uuid4())}
    brevo.answer = answer
    first = _answer(_reply(admin, message, **again))

    _save(app, settings_admin, {"SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS": ["pdf"]})
    try:
        repeat = _answer(_reply(admin, message, **again))
    finally:
        _reset(app, settings_admin, ["SUPPORT_EMAIL_ATTACHMENT_EXTENSIONS"])

    assert repeat == first
    assert (len(brevo.calls), len(_replies()), len(_files(store_root))) == (1, 1, 1)


def test_a_repeat_while_the_first_is_on_its_way(post, admin, brevo):
    message = _receive(post, _email())
    key = str(uuid4())
    repeats = []

    def press_again():
        brevo.during_the_call = lambda: None
        repeats.append(_answer(_reply(admin, message, reply_key=key)))

    brevo.during_the_call = press_again
    first = _answer(_reply(admin, message, reply_key=key))

    assert repeats[0]["message"] == {**first["message"], "delivery_status": "pending"}
    assert repeats[0]["delivery"] == {
        "success": False,
        "error": "This reply may still be on its way. Check the conversation before sending it again.",
    }
    assert first["delivery"]["success"] is True
    assert (len(brevo.calls), len(_replies())) == (1, 1)


def test_a_repeat_that_only_the_constraint_recognises_sends_nothing(post, admin, brevo, store_root, monkeypatch):
    message = _receive(post, _email())
    again = {"files": [("a.png", b"x")], "reply_key": str(uuid4())}
    first = _answer(_reply(admin, message, **again))
    service = _service_class()
    find, looks = service._saved_reply, []

    def miss_the_first_time(*args):
        looks.append(args)
        return find(*args) if len(looks) > 1 else None

    monkeypatch.setattr(service, "_saved_reply", staticmethod(miss_the_first_time))

    assert _answer(_reply(admin, message, **again)) == first
    assert (len(brevo.calls), len(_replies()), len(_files(store_root))) == (1, 1, 1)


def test_a_key_used_in_another_conversation_is_400(post, admin, brevo):
    first = _receive(post, _email(Message_ID="<1@x>"))
    second = _receive(post, _email(sender="akmal@example.com", Message_ID="<2@x>"))
    key = str(uuid4())
    _answer(_reply(admin, first, reply_key=key))

    assert _reply(admin, second, reply_key=key).status_code == 400
    assert (len(brevo.calls), len(_replies())) == (1, 1)


# --- Real Postgres: column sizes, and what is held while Brevo is called -----


def test_postgres_keeps_nothing_open_while_brevo_is_called(pg_app, pg_db, tmp_path, monkeypatch):
    monkeypatch.setitem(pg_app.config, "MAIL_FILES_FOLDER", str(tmp_path / "mail_files"))
    monkeypatch.setitem(pg_app.config, "EMAIL_INBOUND_SECRET", SECRET)
    brevo = _configured(pg_app, monkeypatch)
    staff = _customer(pg_db, "admin@example.com")
    staff.role = UserRole.ADMIN
    pg_db.session.commit()
    message = _receive(lambda raw, **options: _post(pg_app, raw, **options), _email(subject="я" * 500))
    seen = []

    def look():
        with pg_db.engine.connect() as connection:
            seen.append(
                connection.execute(
                    text("SELECT delivery_status::text FROM email_messages WHERE direction = 'outbound'")
                ).scalar_one()
            )
            connection.execute(text("SELECT id FROM email_conversations FOR UPDATE NOWAIT"))
            seen.append(
                connection.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
                    )
                ).scalar_one()
            )

    brevo.during_the_call = look

    data = _answer(_reply(_Admin(pg_app, staff), message, "Nul \x00 here", files=[("отчёт.pdf", b"%PDF")]))

    assert seen == ["pending", 0]
    assert data["delivery"] == {"success": True, "error": None}
    assert data["message"]["content"] == "Nul  here"
    assert data["message"]["subject"] == "Re: " + "я" * 496
    pg_db.session.expire_all()
    assert _replies()[0].provider_message_id == "brevo-1@smtp-relay.example"


@pytest.fixture
def pg_reply(pg_app, pg_db, tmp_path, monkeypatch):
    """(faked Brevo, a function that posts one reply to a stored email, that reply's admin)."""
    monkeypatch.setitem(pg_app.config, "MAIL_FILES_FOLDER", str(tmp_path / "mail_files"))
    monkeypatch.setitem(pg_app.config, "EMAIL_INBOUND_SECRET", SECRET)
    brevo = _configured(pg_app, monkeypatch)
    staff = _customer(pg_db, "admin@example.com")
    staff.role = UserRole.ADMIN
    pg_db.session.commit()
    admin = _Admin(pg_app, staff)
    received = _receive(lambda raw, **options: _post(pg_app, raw, **options), _email())
    message = SimpleNamespace(id=received.id, conversation_id=received.conversation_id)
    admin_id = staff.id
    pg_db.session.commit()

    def reply(key):
        return _reply(admin, message, "Giraffe answer", files=[("a.pdf", b"a")], reply_key=key)

    return brevo, reply, admin_id


def test_postgres_sends_two_presses_at_the_same_moment_once(pg_app, pg_db, tmp_path, monkeypatch, pg_reply):
    """The second comes while the first is between its look and its commit. Nothing may be settled by a constraint."""
    brevo, reply, _ = pg_reply
    key = str(uuid4())
    waits = []

    def look(db):
        waits.append(True)
        _nothing_personal_waits(db, "giraffe")

    with _no_database_error(pg_db):
        answers = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=MailFileStore,
            held_method="save",
            first_tap=lambda _client: reply(key),
            second_tap=lambda _client: reply(key),
            on_waiter_seen=look,
            must_wait=False,
        )

    assert [status for status, _ in answers] == [200, 200]
    first, second = (body["data"] for _, body in answers)
    assert waits == [True]
    assert first["delivery"]["success"] is True
    assert second["message"]["id"] == first["message"]["id"]
    pg_db.session.expire_all()
    assert (len(brevo.calls), len(_replies()), EmailAttachment.query.count()) == (1, 1, 1)
    assert len(_files(tmp_path / "mail_files")) == 1
    assert _replies()[0].delivery_status is SupportMessageDeliveryStatus.SENT


def test_postgres_shows_no_personal_text_while_a_row_is_locked(pg_app, pg_db, monkeypatch, pg_reply):
    """Somebody else holds the admin's account, which the reply's foreign key needs, or the reply a report is about."""
    _, reply, admin_id = pg_reply
    monkeypatch.setitem(pg_app.config, "BREVO_WEBHOOK_SECRET", SECRET)
    report = {"event": "blocked", "message-id": "brevo-1@smtp-relay.example", "reason": "Giraffe dilnoza@example.com"}

    def report_it():
        return pg_app.test_client().post(
            "/api/v1/email/brevo-events", json=report, headers={"Authorization": f"Bearer {SECRET}"}
        )

    for locked, call in (
        (f"SELECT id FROM users WHERE id = {admin_id} FOR UPDATE", lambda _client: reply(str(uuid4()))),
        ("SELECT id FROM email_messages WHERE direction = 'outbound' FOR UPDATE", lambda _client: report_it()),
    ):
        answers, errors = {}, []
        with pg_db.engine.connect() as holder:
            assert holder.execute(text(locked)).all()
            thread = start_thread("waiting", pg_app, call, answers, errors)
            thread.start()
            try:
                assert await_a_lock_waiter(pg_db)
                _nothing_personal_waits(pg_db, "giraffe", "dilnoza")
            finally:
                holder.rollback()
                finish(thread)
        assert (answers["waiting"][0], errors) == (200, [])
    pg_db.session.expire_all()
    assert _replies()[0].delivery_error == "Giraffe dilnoza@example.com"
