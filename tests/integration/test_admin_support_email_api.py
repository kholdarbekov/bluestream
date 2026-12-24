"""The Email tab's reads under /api/v1/admin/support/email, over rows stored by the real receiving endpoint."""

import logging
from itertools import count

import pytest
from flask_jwt_extended import create_access_token
from flask_limiter import ExemptionScope
from sqlalchemy.exc import OperationalError

from business_app import limiter
from business_app.models.email_inbox import EmailAttachment, EmailConversation, EmailMessage
from business_app.models.support import SupportMessageDirection
from business_app.models.user import User
from shared.enums import UserRole, UserStatus

# post and store_root are fixtures.
from tests.integration.test_email_inbound_api import INFO, SECRET, SUPPORT, _email, _fixture, _post
from tests.integration.test_email_inbound_api import post, store_root  # noqa: F401

pytestmark = pytest.mark.integration

BASE = "/api/v1/admin/support/email"
ROUTES = [
    ("GET", "/conversations"),
    ("GET", "/conversations/1/messages"),
    ("POST", "/conversations/1/read"),
    ("POST", "/conversations/1/spam"),
    ("GET", "/attachments/1"),
]


_PHONES = count()


def _service_class():
    # Importing it needs an app context (file_validation builds itself at import).
    from business_app.services.email_inbox.service import EmailInboxService

    return EmailInboxService


def _headers(app, user, role):
    with app.app_context():
        token = create_access_token(identity=str(user.id), additional_claims={"role": role})
    return {"Authorization": f"Bearer {token}"}


def _customer(db, email, *, first_name="Dilnoza", last_name="Customer", status=UserStatus.ACTIVE):
    user = User(
        email=email,
        phone=f"+99890555{next(_PHONES):04d}",
        password_hash="x",
        first_name=first_name,
        last_name=last_name,
        role=UserRole.CUSTOMER,
        status=status,
    )
    db.session.add(user)
    db.session.commit()
    return user


class _Admin:
    def __init__(self, app, user):
        self.app, self.headers = app, _headers(app, user, "admin")

    def get(self, path, **query):
        return self.app.test_client().get(BASE + path, query_string=query, headers=self.headers)

    def post(self, path, **kwargs):
        return self.app.test_client().post(BASE + path, headers=self.headers, **kwargs)

    def data(self, path, **query):
        resp = self.get(path, **query)
        assert resp.status_code == 200, resp.get_data(as_text=True)
        return resp.get_json()["data"]

    def spam(self, conversation_id, is_spam):
        resp = self.post(f"/conversations/{conversation_id}/spam", json={"is_spam": is_spam})
        assert resp.status_code == 200, resp.get_data(as_text=True)
        return resp.get_json()["data"]


@pytest.fixture
def admin(app, db, admin_user):
    admin_user.status = UserStatus.ACTIVE
    db.session.commit()
    return _Admin(app, admin_user)


def _receive(post, raw, **options):
    resp = post(raw, **options)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return EmailMessage.query.filter_by(id=resp.get_json()["message_id"]).one()


def _verified(sender, subject, *, message_id, text="Hi", name=None):
    domain = sender.rpartition("@")[2]
    return _email(
        sender=f"{name} <{sender}>" if name else sender,
        subject=subject,
        text=text,
        Message_ID=f"<{message_id}@x>",
        Authentication_Results=f"mx.cloudflare.net; dmarc=pass header.from={domain}",
    )


def _item(admin, sender, **query):
    return next(item for item in admin.data("/conversations", **query)["items"] if item["sender_address"] == sender)


# --- The gate ----------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.CUSTOMER])
def test_manager_and_customer_get_403_on_every_route(app, db, post, role):
    _receive(post, _email(("a.txt", b"a")))
    user = _customer(db, "other@example.com")
    user.role = role
    db.session.commit()
    headers = _headers(app, user, role.value)

    for method, path in ROUTES:
        resp = app.test_client().open(BASE + path, method=method, headers=headers, json={"is_spam": True})
        assert resp.status_code == 403, f"{method} {path}: {resp.status_code}"
    assert EmailConversation.query.one().is_spam is False
    assert EmailMessage.query.one().is_read is False


@pytest.mark.parametrize("method, path", ROUTES)
def test_no_token_is_401(app, db, method, path):
    assert app.test_client().open(BASE + path, method=method).status_code == 401


# --- The list ----------------------------------------------------------------


def test_list_order_search_and_unread(post, admin):
    _receive(post, _email(sender="Akmal Aliev <akmal@example.com>", subject="Lab report", Message_ID="<1@x>"))
    _receive(post, _email(sender="Dilnoza <dilnoza@example.com>", subject="100% water", Message_ID="<2@x>"))
    _receive(post, _email(sender="Dilnoza <dilnoza@example.com>", subject="Lab report again", Message_ID="<3@x>"))
    _receive(post, _email(sender="b_c@example.com", subject="Back\\slash", text="Newest", Message_ID="<4@x>"))

    data = admin.data("/conversations")

    assert [item["sender_address"] for item in data["items"]] == [
        "b_c@example.com",
        "dilnoza@example.com",
        "akmal@example.com",
    ]
    assert (data["total"], data["total_unread"], data["page"], data["per_page"]) == (3, 4, 1, 20)
    first = data["items"][0]
    assert first == {
        "id": EmailConversation.query.filter_by(sender_address="b_c@example.com").one().id,
        "sender_address": "b_c@example.com",
        "name": None,
        "is_spam": False,
        "sender_verified": False,
        "customer": None,
        "last_message_at": first["last_message_at"],
        "last_message_preview": "Newest",
        "last_message_subject": "Back\\slash",
        "last_message_direction": "inbound",
        "unread_count": 1,
    }
    assert first["last_message_at"]
    assert data["items"][1]["unread_count"] == 2

    def found(search):
        result = admin.data("/conversations", search=search)
        assert result["total"] == len(result["items"])
        assert result["total_unread"] == 4, "the badge does not follow the search"
        return [item["sender_address"] for item in result["items"]]

    assert found("AKMAL@") == ["akmal@example.com"]
    assert found("aliev") == ["akmal@example.com"]
    # Two matching subjects in one conversation must not list it twice.
    assert found("lab report") == ["dilnoza@example.com", "akmal@example.com"]
    assert found("  100%  ") == ["dilnoza@example.com"]
    assert found("%") == ["dilnoza@example.com"]
    assert found("_") == ["b_c@example.com"]
    assert found("\\") == ["b_c@example.com"]
    assert found("nothing like this") == []

    second_page = admin.data("/conversations", page=2, per_page=2)
    assert [item["sender_address"] for item in second_page["items"]] == ["akmal@example.com"]
    assert (second_page["total"], second_page["page"], second_page["per_page"]) == (3, 2, 2)


@pytest.mark.parametrize(
    "query, page, per_page",
    [
        ({"page": "abc", "per_page": "x"}, 1, None),
        ({"page": "0", "per_page": "0"}, 1, 1),
        ({"page": "-3", "per_page": "-1"}, 1, 1),
        ({"per_page": "1000"}, 1, 100),
        ({"page": "", "per_page": "1.5"}, 1, None),
    ],
)
def test_bad_page_numbers_do_not_fail(post, admin, query, page, per_page):
    message = _receive(post, _email())

    for path, default in (("/conversations", 20), (f"/conversations/{message.conversation_id}/messages", 50)):
        data = admin.data(path, **query)
        assert (data["page"], data["per_page"]) == (page, per_page or default)
        assert len(data["items"]) == 1


def test_the_list_uses_as_many_queries_for_five_conversations_as_for_one(db, post, admin, count_queries):
    def add(number):
        sender = f"person{number}@example.com"
        _customer(db, sender)
        _receive(post, _verified(sender, "Hi", message_id=f"n{number}"))

    add(0)
    with count_queries() as one:
        assert len(admin.data("/conversations")["items"]) == 1
    for number in range(1, 5):
        add(number)
    with count_queries() as five:
        items = admin.data("/conversations")["items"]

    assert len(items) == 5 and all(item["customer"] for item in items)
    assert five.count == one.count


# --- The customer match ------------------------------------------------------


def test_customer_match_needs_a_verified_sender(db, post, admin):
    user = _customer(db, "Dilnoza@Example.com", first_name="Dilnoza", last_name="Customer")
    _customer(db, "akmal@example.com")
    _receive(post, _fixture("dmarc_pass"))
    _receive(post, _email(sender="Akmal Sender <akmal@example.com>"))

    matched = _item(admin, "dilnoza@example.com")
    assert matched["sender_verified"] is True
    assert matched["customer"] == {"id": user.id, "name": "Dilnoza Customer"}
    assert matched["name"] == "Dilnoza Customer"
    unmatched = _item(admin, "akmal@example.com")
    assert (unmatched["sender_verified"], unmatched["customer"], unmatched["name"]) == (False, None, "Akmal Sender")
    thread = admin.data(f"/conversations/{matched['id']}/messages")
    assert thread["conversation"] == matched


def test_unverified_email_in_a_verified_thread_clears_the_match(db, post, admin):
    _customer(db, "dilnoza@example.com")
    _receive(post, _fixture("dmarc_pass"))
    assert _item(admin, "dilnoza@example.com")["customer"]

    _receive(post, _fixture("dmarc_forged"))

    item = _item(admin, "dilnoza@example.com")
    assert (item["sender_verified"], item["customer"]) == (False, None)
    items = admin.data(f"/conversations/{item['id']}/messages")["items"]
    assert [message["sender_verified"] for message in items] == [True, False]


def test_a_deactivated_account_is_not_matched_and_the_oldest_of_several_is(db, post, admin):
    _customer(db, "Dilnoza@example.com", status=UserStatus.INACTIVE)
    _receive(post, _fixture("dmarc_pass"))
    assert _item(admin, "dilnoza@example.com")["customer"] is None

    older = _customer(db, "DILNOZA@example.com", first_name="Older", last_name=None)
    _customer(db, "dilnoza@EXAMPLE.com", first_name="Newer")

    assert _item(admin, "dilnoza@example.com")["customer"] == {"id": older.id, "name": "Older"}


def test_a_nameless_account_is_named_as_staff_screens_name_it(db, post, admin):
    user = _customer(db, "dilnoza@example.com", first_name=None, last_name=None)
    _receive(post, _fixture("dmarc_pass"))

    item = _item(admin, "dilnoza@example.com")
    assert item["customer"] == {"id": user.id, "name": user.phone}
    assert item["name"] == user.phone


@pytest.mark.parametrize("has_account", [True, False], ids=["with_account", "without_account"])
def test_a_forged_name_does_not_survive_the_first_verified_email(db, post, admin, has_account):
    user = _customer(db, "dilnoza@example.com", first_name=None, last_name=None) if has_account else None
    _receive(post, _email(sender="Director Umar <dilnoza@example.com>", Message_ID="<forged@x>"))
    assert _item(admin, "dilnoza@example.com")["name"] == "Director Umar"

    _receive(post, _verified("dilnoza@example.com", "Real", message_id="real"))

    item = _item(admin, "dilnoza@example.com")
    assert item["sender_verified"] is True
    assert item["name"] == (user.phone if has_account else None)
    assert item["customer"] == ({"id": user.id, "name": user.phone} if has_account else None)


def test_a_verified_thread_keeps_its_name_when_an_email_has_none(post, admin):
    _receive(post, _verified("dilnoza@example.com", "One", message_id="1", name="Dilnoza"))
    _receive(post, _verified("dilnoza@example.com", "Two", message_id="2"))

    assert _item(admin, "dilnoza@example.com")["name"] == "Dilnoza"


def test_search_finds_the_account_name_on_screen(db, post, admin):
    def found(search):
        data = admin.data("/conversations", search=search)
        assert data["total"] == len(data["items"])
        return sorted(item["sender_address"] for item in data["items"])

    _customer(db, "Gulbahor@Example.com", first_name="Gulbahor", last_name="Rahimova")
    nameless = _customer(db, "nameless@example.com", first_name=None, last_name=None)
    _customer(db, "forged@example.com", first_name="Sardor", last_name="Rahimova")
    _customer(db, "gone@example.com", first_name="Nodira", last_name="Rahimova", status=UserStatus.INACTIVE)
    for number, sender in enumerate(("gulbahor", "nameless", "gone")):
        _receive(post, _verified(f"{sender}@example.com", "Hi", message_id=str(number)))
    _receive(post, _email(sender="forged@example.com", Message_ID="<f@x>"))

    assert found("Rahimova") == ["gulbahor@example.com"], "not the unverified sender, nor the deactivated account"
    assert found("rahimova gulbahor") == ["gulbahor@example.com"]
    assert found("Рахимова") == ["gulbahor@example.com"], "the other alphabet, as the Users page searches"
    assert found(nameless.phone) == ["nameless@example.com"]
    # Still literal: none of these may stand for any name.
    for wildcard in ("%", "_", "Gul%", "R_himova"):
        assert found(wildcard) == [], wildcard


def test_impossible_numbers_do_not_fail(post, admin):
    huge = "9" * 30
    message = _receive(post, _email())

    for path in ("/conversations", f"/conversations/{message.conversation_id}/messages"):
        assert admin.data(path, page=huge)["items"] == []
    assert admin.get(f"/conversations/{huge}/messages").status_code == 404
    assert admin.post(f"/conversations/{huge}/read").status_code == 404
    assert admin.post(f"/conversations/{huge}/spam", json={"is_spam": True}).status_code == 404
    assert admin.get(f"/attachments/{huge}").status_code == 404


def test_a_nul_in_the_search_is_dropped(post, admin):
    _receive(post, _email())

    assert admin.data("/conversations", search="dil\x00noza")["total"] == 1
    assert admin.data("/conversations", search="\x00")["total"] == 1


# --- The thread --------------------------------------------------------------


def test_thread_shape(app, post, admin, admin_user, db, monkeypatch):
    monkeypatch.setitem(app.config, "MAIL_SUPPORT_EMAIL", SUPPORT)
    first = _receive(post, _email(sender="Dilnoza <dilnoza@example.com>", subject="First", Message_ID="<1@x>"))
    _receive(
        post,
        _email(
            ("photo.jpg", b"jpg"),
            ("virus.exe", b"MZ"),
            subject="Second",
            text="New words.\n\nOn Wed, 23 Dec 2026, Aqua Element wrote:\n> Old words.",
            Message_ID="<2@x>",
            Cc="Akmal <akmal@example.com>",
            Reply_To="office@example.com",
        ),
        envelope_to=SUPPORT,
    )
    reply = EmailMessage(
        conversation_id=first.conversation_id,
        direction=SupportMessageDirection.OUTBOUND,
        message_key="reply@x",
        mailbox=INFO,
        body_text="Our answer.",
        subject="Re: Second",
        sender_admin_id=admin_user.id,
        delivery_status="failed",
        delivery_error="bounced",
        is_read=True,
    )
    db.session.add(reply)
    db.session.commit()
    path = f"/conversations/{first.conversation_id}/messages"

    data = admin.data(path)

    assert set(data) == {"conversation", "reply_target", "items", "total", "page", "per_page"}
    assert (data["total"], data["page"], data["per_page"]) == (3, 1, 50)
    assert [message["subject"] for message in data["items"]] == ["First", "Second", "Re: Second"]
    _, second, ours = data["items"]
    photo, virus = EmailAttachment.query.order_by(EmailAttachment.id).all()
    assert second == {
        "id": second["id"],
        "direction": "inbound",
        "created_at": second["created_at"],
        "subject": "Second",
        "content": "New words.",
        "quoted_text": "On Wed, 23 Dec 2026, Aqua Element wrote:\n> Old words.",
        "mailbox": SUPPORT,
        "from_address": "dilnoza@example.com",
        "reply_to_address": "office@example.com",
        "to_address": None,
        "cc": "Akmal <akmal@example.com>",
        "sender_verified": False,
        "content_note": None,
        "delivery_status": None,
        "delivery_error": None,
        "sender_admin_id": None,
        "attachments": [
            {
                "id": photo.id,
                "file_name": "photo.jpg",
                "mime_type": "application/octet-stream",
                "size": 3,
                "is_stored": True,
                "opens_inline": False,
            },
            {
                "id": virus.id,
                "file_name": "virus.exe",
                "mime_type": "application/octet-stream",
                "size": 2,
                "is_stored": False,
                "opens_inline": False,
            },
        ],
    }
    assert second["created_at"]
    assert (ours["direction"], ours["sender_verified"], ours["content_note"]) == ("outbound", None, None)
    assert (ours["delivery_status"], ours["delivery_error"], ours["sender_admin_id"]) == (
        "failed",
        "bounced",
        admin_user.id,
    )

    newest = admin.data(path, per_page=2)
    older = admin.data(path, per_page=2, page=2)
    assert [message["subject"] for message in newest["items"]] == ["Second", "Re: Second"]
    assert [message["subject"] for message in older["items"]] == ["First"]
    # Older pages keep the reply target of the latest incoming email, not of the page.
    assert older["reply_target"] == newest["reply_target"] == data["reply_target"]
    assert data["reply_target"] == {"message_id": second["id"], "to": "office@example.com", "from": SUPPORT}


def test_an_image_attachment_opens_inline(post, admin):
    message = _receive(post, _email(Message_ID="<img@x>"))
    message.attachments.append(EmailAttachment(file_name="a.png", mime_type="image/png", size=1))

    attachment = admin.data(f"/conversations/{message.conversation_id}/messages")["items"][0]["attachments"][0]

    assert attachment["opens_inline"] is True


@pytest.mark.parametrize(
    "path, method",
    [("/conversations/999/messages", "GET"), ("/conversations/999/read", "POST"), ("/conversations/999/spam", "POST")],
)
def test_unknown_conversation_is_404(app, admin, path, method):
    resp = admin.get(path) if method == "GET" else admin.post(path, json={"is_spam": True})

    assert resp.status_code == 404


@pytest.mark.parametrize(
    "gmail_copy, unread_note, cut_note", [("1", "see_gmail", "cut_see_gmail"), ("0", "ask_resend", "cut")]
)
def test_content_notes(post, admin, gmail_copy, unread_note, cut_note):
    truncated = b"From: dilnoza@example.com\r\nSubject: Large\r\nMessage-ID: <large@x>\r\n\r\n"
    _receive(post, truncated, forwarded=gmail_copy, headers={"X-Email-Truncated": "1"})
    _receive(post, _fixture("malformed"), forwarded=gmail_copy)
    _receive(post, _email(text="word " * 30_000, Message_ID="<cut@x>"), forwarded=gmail_copy)
    _receive(post, _email(Message_ID="<full@x>"), forwarded=gmail_copy)

    notes = {}
    for conversation in EmailConversation.query.all():
        for message in admin.data(f"/conversations/{conversation.id}/messages")["items"]:
            stored = EmailMessage.query.filter_by(id=message["id"]).one()
            notes[stored.content_state] = message["content_note"]

    assert notes == {"headers_only": unread_note, "unreadable": unread_note, "cut": cut_note, "full": None}


# --- Where a reply goes ------------------------------------------------------


@pytest.mark.parametrize(
    "envelope_to, sent_from",
    [
        (SUPPORT, SUPPORT),
        (INFO, INFO),
        ("SUPPORT@Aqua-Element.uz", SUPPORT),
        ("sales@aqua-element.uz", INFO),
        ("", INFO),
    ],
)
def test_reply_target_uses_reply_to_and_mailbox(app, post, admin, monkeypatch, envelope_to, sent_from):
    monkeypatch.setitem(app.config, "COMPANY_EMAIL", INFO)
    monkeypatch.setitem(app.config, "MAIL_SUPPORT_EMAIL", "Support@Aqua-Element.uz")
    message = _receive(post, _email(Message_ID="<r@x>"), envelope_to=envelope_to)

    target = admin.data(f"/conversations/{message.conversation_id}/messages")["reply_target"]

    assert target == {"message_id": message.id, "to": "dilnoza@example.com", "from": sent_from}


def test_no_reply_target_without_an_address(post, admin):
    message = _receive(post, _email(sender=None), envelope_from="")

    data = admin.data(f"/conversations/{message.conversation_id}/messages")

    assert data["conversation"]["sender_address"] == "unknown"
    assert data["reply_target"] is None


# --- Read and spam -----------------------------------------------------------


def test_read_marks_incoming_messages_only(db, post, admin):
    first = _receive(post, _email(Message_ID="<1@x>"))
    _receive(post, _email(Message_ID="<2@x>"))
    _receive(post, _email(sender="akmal@example.com", Message_ID="<3@x>"))
    ours = EmailMessage(
        conversation_id=first.conversation_id,
        direction=SupportMessageDirection.OUTBOUND,
        message_key="ours@x",
        is_read=False,
    )
    db.session.add(ours)
    db.session.commit()
    path = f"/conversations/{first.conversation_id}/read"

    assert admin.post(path).get_json()["data"] == {"marked_read": 2}
    assert admin.post(path).get_json()["data"] == {"marked_read": 0}
    db.session.expire_all()
    assert ours.is_read is False
    data = admin.data("/conversations")
    assert data["total_unread"] == 1
    assert _item(admin, "dilnoza@example.com")["unread_count"] == 0


def test_spam_hides_and_undo_restores(post, admin):
    message = _receive(post, _email(subject="Before", text="Old words", Message_ID="<1@x>"))
    _receive(post, _email(sender="akmal@example.com", Message_ID="<a@x>"))
    conversation_id = message.conversation_id

    marked = admin.spam(conversation_id, True)
    assert marked["is_spam"] is True
    assert (marked["last_message_subject"], marked["unread_count"]) == ("Before", 1)
    _receive(post, _email(("offer.pdf", b"%PDF"), subject="Buy now", text="", Message_ID="<2@x>"))

    data = admin.data("/conversations")
    assert [item["sender_address"] for item in data["items"]] == ["akmal@example.com"]
    assert (data["total"], data["total_unread"]) == (1, 1)
    hidden = admin.data("/conversations", spam="true")
    assert [item["id"] for item in hidden["items"]] == [conversation_id]
    assert (hidden["total"], hidden["total_unread"]) == (1, 1), "the badge never counts spam"
    assert hidden["items"][0]["last_message_subject"] == "Before"
    assert admin.data("/conversations", spam="true", search="buy")["total"] == 1
    assert admin.data("/conversations", spam="true", search="akmal")["total"] == 0
    assert admin.data("/conversations", search="buy")["total"] == 0

    restored = admin.spam(conversation_id, False)

    assert restored["is_spam"] is False
    assert restored["last_message_subject"] == "Buy now"
    assert restored["last_message_preview"] == "📎 offer.pdf"
    assert restored["last_message_direction"] == "inbound"
    assert restored["last_message_at"] > marked["last_message_at"]
    data = admin.data("/conversations")
    assert [item["id"] for item in data["items"]][0] == conversation_id
    assert data["total_unread"] == 3
    assert admin.data("/conversations", spam="true")["total"] == 0


@pytest.mark.parametrize("body", [{}, {"is_spam": "true"}, {"is_spam": 1}, {"is_spam": None}, [True]])
def test_spam_needs_a_boolean(post, admin, body):
    message = _receive(post, _email())

    resp = admin.post(f"/conversations/{message.conversation_id}/spam", json=body)

    assert resp.status_code == 400
    assert EmailConversation.query.one().is_spam is False


# --- Attachments -------------------------------------------------------------


def test_html_attachment_downloads(post, admin):
    content = b"<script>alert(1)</script>"
    message = _receive(post, _email(("Счёт.html", content)))
    attachment = message.attachments[0]
    attachment.mime_type = "text/html"

    resp = admin.get(f"/attachments/{attachment.id}")

    assert resp.status_code == 200
    assert resp.data == content
    assert resp.content_length == len(content)
    assert resp.mimetype == "application/octet-stream"
    assert resp.headers["Content-Disposition"].startswith("attachment")
    assert "filename*=UTF-8''%D0%A1" in resp.headers["Content-Disposition"]
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_the_attachment_file_is_closed_after_streaming(app, post, admin, monkeypatch):
    attachment = _receive(post, _email(("a.txt", b"abc"))).attachments[0]
    opened = []
    open_attachment = _service_class().open_attachment

    def remember(self, attachment_id):
        row, handle = open_attachment(self, attachment_id)
        opened.append(handle)
        return row, handle

    monkeypatch.setattr(_service_class(), "open_attachment", remember)

    resp = admin.get(f"/attachments/{attachment.id}")
    assert resp.data == b"abc"
    resp.close()

    assert opened[0].closed


def test_the_content_length_is_the_files_own(post, admin, store_root):
    attachment = _receive(post, _email(("a.txt", b"abcdef"))).attachments[0]
    (store_root / attachment.storage_path).write_bytes(b"abc")

    resp = admin.get(f"/attachments/{attachment.id}")

    assert (resp.content_length, resp.data) == (3, b"abc")


def test_unstored_or_missing_attachment_is_404(post, admin, store_root):
    message = _receive(post, _email(("virus.exe", b"MZ"), ("gone.txt", b"gone")))
    unstored, gone = message.attachments
    (store_root / gone.storage_path).unlink()

    for attachment_id in (unstored.id, gone.id, 999):
        assert admin.get(f"/attachments/{attachment_id}").status_code == 404


# --- Limits and failures -----------------------------------------------------


@pytest.mark.parametrize("path", ["/conversations", "/conversations/7/messages"])
def test_polled_reads_are_exempt_from_the_default_limit(app, path):
    endpoint, _ = app.url_map.bind("localhost").match(BASE + path, method="GET")
    scope = limiter.limit_manager.exemption_scope(app, endpoint, endpoint.rsplit(".", 1)[0])
    assert scope & ExemptionScope.DEFAULT


def test_a_failure_is_logged_without_its_text(app, admin, monkeypatch, caplog):
    # A variable, because the log keeps the lines of code the error went through.
    typed = "zebra" + "@example.com"

    def fail(*args, **kwargs):
        raise OperationalError("SELECT", {"search": typed}, Exception(typed))

    for name in ("list_conversations", "get_thread", "mark_read", "set_spam", "open_attachment"):
        monkeypatch.setattr(_service_class(), name, fail, raising=False)
    caplog.set_level(logging.DEBUG, logger=app.logger.name)
    app.logger.addHandler(caplog.handler)
    try:
        for method, path in ROUTES:
            resp = admin.get(path, search=typed) if method == "GET" else admin.post(path, json={"is_spam": True})
            assert resp.status_code == 500, path
    finally:
        app.logger.removeHandler(caplog.handler)

    failures = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(failures) == len(ROUTES)
    formatter = logging.Formatter()
    lines = "\n".join(formatter.format(record) for record in failures)
    assert lines.count("failed: OperationalError") == len(ROUTES)
    assert "zebra" not in lines


# --- Real Postgres: its ILIKE, lower() and enums are not SQLite's ------------


def test_postgres_answers_every_read(pg_app, pg_db, tmp_path, monkeypatch):
    monkeypatch.setitem(pg_app.config, "MAIL_FILES_FOLDER", str(tmp_path / "mail_files"))
    monkeypatch.setitem(pg_app.config, "EMAIL_INBOUND_SECRET", SECRET)
    staff = _customer(pg_db, "admin@example.com")
    staff.role = UserRole.ADMIN
    pg_db.session.commit()
    customer = _customer(pg_db, "Dilnoza@Example.com")
    admin = _Admin(pg_app, staff)
    for raw in (_fixture("dmarc_pass"), _email(("a.txt", b"a"), sender="b_c@example.com", subject="100% Вода")):
        assert _post(pg_app, raw).status_code == 200

    data = admin.data("/conversations")
    assert (data["total"], data["total_unread"]) == (2, 2)
    assert [item["customer"] and item["customer"]["id"] for item in data["items"]] == [None, customer.id]
    for search, sender in (("%", "b_c@example.com"), ("_", "b_c@example.com"), ("вода", "b_c@example.com")):
        assert [item["sender_address"] for item in admin.data("/conversations", search=search)["items"]] == [sender]
    assert admin.data("/conversations", search="\\")["total"] == 0
    for search in ("Customer", "dilnoza customer", "Диль\x00ноза"):
        found = admin.data("/conversations", search=search)
        assert [item["customer"]["id"] for item in found["items"]] == [customer.id], search
    assert admin.data("/conversations", search="\x00")["total"] == 2
    assert admin.data("/conversations", page="9" * 30, per_page=100)["items"] == []
    assert admin.get(f"/conversations/{'9' * 30}/messages").status_code == 404

    conversation_id = data["items"][0]["id"]
    thread = admin.data(f"/conversations/{conversation_id}/messages")
    assert thread["reply_target"]["to"] == "b_c@example.com"
    attachment_id = thread["items"][0]["attachments"][0]["id"]
    assert admin.get(f"/attachments/{attachment_id}").data == b"a"
    assert admin.post(f"/conversations/{conversation_id}/read").get_json()["data"] == {"marked_read": 1}
    assert admin.spam(conversation_id, True)["is_spam"] is True
    assert admin.data("/conversations", spam="true")["total"] == 1
    assert admin.spam(conversation_id, False)["last_message_subject"] == "100% Вода"
