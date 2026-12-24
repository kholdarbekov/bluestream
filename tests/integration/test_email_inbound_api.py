"""POST /api/v1/email/inbound: what the Cloudflare script sends, and what is stored of it.

A 5xx makes the sender's mail server try again, so it may only mean "try again could work": an email that can be stored
at all, however broken, is answered 200.
"""

import hashlib
import logging
from contextlib import contextmanager
from email.message import EmailMessage as OutgoingEmail
from pathlib import Path
from urllib.parse import quote

import pytest
import redis
from flask_limiter import ExemptionScope
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

from business_app import limiter
from business_app.models.email_inbox import EmailAttachment, EmailConversation, EmailMessage
from business_app.models.support import SupportMessageDirection
from business_app.services.email_inbox.file_store import MailFileStore
from shared.redis_keyspace import RedisKeyspace

from tests.integration.pg_race_harness import double_tap
from tests.integration.redis_fakes import DownRedis

pytestmark = pytest.mark.integration

URL = "/api/v1/email/inbound"
SECRET = "inbound-test-secret"
INFO = "info@aqua-element.uz"
SUPPORT = "support@aqua-element.uz"
SENDER = "dilnoza@example.com"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"
RATE_KEY = RedisKeyspace.webhook_provider_rate("email_inbound")


@pytest.fixture
def store_root(app, db, tmp_path, monkeypatch):
    root = tmp_path / "mail_files"
    monkeypatch.setitem(app.config, "MAIL_FILES_FOLDER", str(root))
    monkeypatch.setitem(app.config, "EMAIL_INBOUND_SECRET", SECRET)
    return root


@pytest.fixture
def post(app, store_root):
    return lambda raw, **options: _post(app, raw, **options)


@pytest.fixture
def rate_redis(app):
    return redis.from_url(app.config["REDIS_URL"])


def _post(app, raw, *, secret=SECRET, envelope_from=SENDER, envelope_to=INFO, forwarded="1", **more):
    headers = {
        "X-Email-From": quote(envelope_from),
        "X-Email-To": quote(envelope_to),
        "X-Email-Forwarded": forwarded,
        **more.pop("headers", {}),
    }
    if secret is not None:
        headers["X-Email-Secret"] = secret
    return app.test_client().post(URL, data=raw, headers=headers, **{"content_type": "message/rfc822", **more})


def _fixture(name):
    return (FIXTURES / f"{name}.eml").read_bytes()


def _email(*files, sender="Dilnoza Karimova <dilnoza@example.com>", subject="Files", text="See the files.", **headers):
    """An email with (name, content) attachments."""
    email = OutgoingEmail()
    if sender:
        email["From"] = sender
    email["To"] = INFO
    email["Subject"] = subject
    for name, value in headers.items():
        email[name.replace("_", "-")] = value
    email.set_content(text)
    for name, content in files:
        email.add_attachment(content, maintype="application", subtype="octet-stream", filename=name)
    return email.as_bytes()


def _files(root):
    return [path for path in root.rglob("*") if path.is_file()]


def _stored_message(resp, *, created=True):
    assert resp.status_code == 200, resp.get_data(as_text=True)
    message = EmailMessage.query.filter_by(id=resp.get_json()["message_id"]).one()
    assert resp.get_json() == {"message_id": message.id, "created": created}
    return message


# --- The gate ----------------------------------------------------------------


@pytest.mark.parametrize("secret", [None, "", "wrong", SECRET + "x", "s\xe9cret"])
def test_wrong_or_missing_secret_is_401(post, rate_redis, secret):
    resp = post(_fixture("plain"), secret=secret)

    assert resp.status_code == 401
    assert EmailMessage.query.count() == 0
    assert rate_redis.get(RATE_KEY) is None, "a stranger must not use up the limit"


@pytest.mark.parametrize("unset", [None, ""])
@pytest.mark.parametrize("sent", [None, "", SECRET])
def test_unset_secret_refuses_everything(app, post, monkeypatch, unset, sent):
    monkeypatch.setitem(app.config, "EMAIL_INBOUND_SECRET", unset)

    assert post(_fixture("plain"), secret=sent).status_code == 503
    assert EmailMessage.query.count() == 0


def test_over_the_limit_is_503_with_retry_after(post, rate_redis):
    rate_redis.set(RATE_KEY, 299, ex=42)
    assert post(_fixture("plain")).status_code == 200

    resp = post(_fixture("cyrillic"))

    assert resp.status_code == 503
    assert 0 < int(resp.headers["Retry-After"]) <= 42
    assert EmailMessage.query.count() == 1


def test_redis_failure_lets_the_email_in(post, monkeypatch):
    monkeypatch.setattr(redis, "from_url", lambda *args, **kwargs: DownRedis())

    _stored_message(post(_fixture("plain")))


def test_the_general_limit_does_not_apply(app):
    """It counts per address, and every email comes from Cloudflare."""
    scope = limiter.limit_manager.exemption_scope(app, "email_inbox.receive_email", "email_inbox")
    assert scope & ExemptionScope.DEFAULT


# --- What is stored ----------------------------------------------------------


def test_plain_email_is_stored(post):
    message = _stored_message(
        post(_fixture("plain"), envelope_from="bounce@mailer.example.com", envelope_to="Info@Aqua-Element.uz")
    )

    conversation = EmailConversation.query.one()
    assert message.conversation_id == conversation.id
    assert message.direction is SupportMessageDirection.INBOUND
    assert message.is_read is False
    assert message.mailbox == INFO
    assert message.message_key == "plain@example.com"
    assert message.from_address == SENDER
    assert message.reply_to_address == "office@example.com"
    assert message.cc == "Akmal <akmal@example.com>, office@example.com"
    assert message.subject == "Lab report"
    assert message.body_text == "Hello, I need a lab report."
    assert message.content_state == "full"
    assert message.gmail_copy is True
    assert message.delivery_status is None
    assert conversation.sender_address == SENDER
    assert conversation.sender_name == "Dilnoza Karimova"
    assert conversation.is_spam is False
    assert conversation.last_message_at is not None
    assert conversation.last_message_preview == "Hello, I need a lab report."
    assert conversation.last_message_subject == "Lab report"
    assert conversation.last_message_direction is SupportMessageDirection.INBOUND


def test_a_failed_gmail_copy_is_remembered(post):
    assert _stored_message(post(_fixture("plain"), forwarded="0")).gmail_copy is False


@pytest.mark.parametrize(
    "content_type", ["application/x-www-form-urlencoded", "multipart/form-data; boundary=sep", "application/json"]
)
def test_any_content_type_is_read_as_the_raw_email(post, content_type):
    message = _stored_message(post(_fixture("plain"), content_type=content_type))
    assert message.body_text == "Hello, I need a lab report."


def test_repeat_delivery_changes_nothing(post, store_root):
    raw = _email(("report.pdf", b"%PDF-1.4"), Message_ID="<repeat@example.com>")
    first = _stored_message(post(raw))
    last_message_at = first.conversation.last_message_at

    repeat = _stored_message(post(raw, forwarded="0"), created=False)

    assert repeat.id == first.id
    assert repeat.gmail_copy is True
    assert EmailConversation.query.one().last_message_at == last_message_at
    assert EmailMessage.query.count() == 1
    assert len(_files(store_root)) == 1


def test_one_email_to_both_addresses_is_stored_once(post):
    first = _stored_message(post(_fixture("plain"), envelope_to=INFO))
    second = _stored_message(post(_fixture("plain"), envelope_to=SUPPORT), created=False)

    assert second.id == first.id
    assert EmailMessage.query.one().mailbox == INFO


@pytest.mark.parametrize("sender, differs", [(SENDER, False), ("akmal@example.com", True)])
def test_a_repeat_leaves_a_trace(app, post, caplog, sender, differs):
    first = _stored_message(post(_email(Message_ID="<same@x>")))
    caplog.set_level(logging.INFO, logger=app.logger.name)
    app.logger.addHandler(caplog.handler)
    try:
        _stored_message(post(_email(sender=sender, Message_ID="<same@x>")), created=False)
    finally:
        app.logger.removeHandler(caplog.handler)

    assert f"repeat of message {first.id} (another sender: {differs})" in caplog.text
    assert "example.com" not in caplog.text


def test_no_message_id_is_deduplicated_by_content(post):
    raw = _fixture("no_message_id")
    message = _stored_message(post(raw))

    assert message.message_key == f"sha256:{hashlib.sha256(raw).hexdigest()}"
    _stored_message(post(raw), created=False)
    _stored_message(post(raw + b"One more line.\r\n"))


def test_an_email_that_only_the_constraint_recognises_is_a_repeat(post, store_root, monkeypatch):
    from business_app.services.email_inbox.service import EmailInboxService  # its import needs an app context

    raw = _email(("a.txt", b"a"), Message_ID="<1@x>")
    first = _stored_message(post(raw))
    find, looks = EmailInboxService._find_repeat, []

    def miss_the_first_time(*args):
        looks.append(args)
        return find(*args) if len(looks) > 1 else None

    monkeypatch.setattr(EmailInboxService, "_find_repeat", staticmethod(miss_the_first_time))

    assert _stored_message(post(raw), created=False).id == first.id
    assert (EmailMessage.query.count(), len(_files(store_root))) == (1, 1)


def test_a_long_message_id_is_replaced_by_the_hash(post):
    longest = _email(Message_ID=f"<{'a' * 243}@example.com>")
    too_long = _email(Message_ID=f"<{'a' * 244}@example.com>")

    assert _stored_message(post(longest)).message_key == f"{'a' * 243}@example.com"
    assert _stored_message(post(too_long)).message_key == f"sha256:{hashlib.sha256(too_long).hexdigest()}"


def test_same_sender_same_conversation_any_letter_case(post):
    first = _stored_message(post(_email(sender="Dilnoza <DILNOZA@Example.com>", subject="One")))
    second = _stored_message(post(_email(sender="dilnoza@example.com", subject="Two")))

    conversation = EmailConversation.query.one()
    assert first.conversation_id == second.conversation_id == conversation.id
    assert conversation.sender_address == SENDER
    assert conversation.sender_name == "Dilnoza", "an email without a name keeps the last known one"
    assert conversation.last_message_subject == "Two"


def test_the_newest_name_is_shown(post):
    post(_email(sender="Dilnoza <dilnoza@example.com>"))
    post(_email(sender="Dilnoza Karimova <dilnoza@example.com>", subject="Again"))

    assert EmailConversation.query.one().sender_name == "Dilnoza Karimova"


def test_verified_follows_the_latest_email(post):
    _stored_message(post(_fixture("dmarc_pass")))
    assert EmailConversation.query.one().sender_verified is True

    assert _stored_message(post(_fixture("dmarc_forged"))).dmarc_result is None
    assert EmailConversation.query.one().sender_verified is False


def test_missing_from_uses_the_envelope(post):
    raw = _email(
        sender=None, Authentication_Results="mx.cloudflare.net; dmarc=pass header.from=example.com", Message_ID="<a@b>"
    )
    message = _stored_message(post(raw, envelope_from="Dilnoza+лаб@Example.com"))

    assert message.from_address == "dilnoza+лаб@example.com"
    assert message.conversation.sender_address == "dilnoza+лаб@example.com"
    assert message.conversation.sender_verified is False, "anyone can choose the envelope sender"


@pytest.mark.parametrize("envelope_from", ["", "a" * 310 + "@example.com", "<>", "@example.com", "dilnoza@", "dilnoza"])
def test_no_usable_sender_goes_to_the_unknown_conversation(post, envelope_from):
    message = _stored_message(post(_email(sender=None), envelope_from=envelope_from))

    assert message.from_address is None
    assert message.conversation.sender_address == "unknown"


def test_the_preview_leaves_out_the_quoted_history(post):
    message = _stored_message(post(_fixture("reply_with_history")))

    assert ">" in message.body_text
    assert ">" not in message.conversation.last_message_preview
    assert message.body_text.startswith(message.conversation.last_message_preview)


def test_the_preview_is_cut_or_names_the_first_file(post):
    post(_email(text="я" * 300))
    assert EmailConversation.query.one().last_message_preview == "я" * 200

    post(_email(("report.pdf", b"%PDF"), ("b.pdf", b"%PDF"), text="", subject="Only files"))
    assert EmailConversation.query.one().last_message_preview == "📎 report.pdf"

    post(_email(text="", subject="Nothing"))
    assert EmailConversation.query.one().last_message_preview is None


# --- Attachments -------------------------------------------------------------


def test_attachments_are_private_files(post, store_root):
    message = _stored_message(post(_email(("Договор 2026.pdf", b"%PDF-1.4 contract"), ("empty.txt", b""))))

    contract, empty = message.attachments
    assert (contract.file_name, contract.mime_type, contract.size) == (
        "Договор 2026.pdf",
        "application/octet-stream",
        len(b"%PDF-1.4 contract"),
    )
    assert "pdf" not in contract.storage_path and "2026.pdf" not in contract.storage_path
    assert (store_root / contract.storage_path).read_bytes() == b"%PDF-1.4 contract"
    assert empty.is_stored and empty.size == 0
    assert len(_files(store_root)) == 2


@pytest.mark.parametrize("name", ["invoice.exe", "INVOICE.EXE", "report.pdf.js", "invoice.exe. .", ".htaccess"])
def test_dangerous_attachment_is_listed_not_stored(post, store_root, name):
    message = _stored_message(post(_email((name, b"MZ"), ("exe", b"a file named exe"))))

    dangerous, harmless = message.attachments
    assert dangerous.file_name == name
    assert dangerous.size == 2
    assert dangerous.storage_path is None
    assert harmless.is_stored
    assert len(_files(store_root)) == 1


def test_twenty_first_attachment_is_listed_not_stored(post, store_root):
    message = _stored_message(post(_email(*((f"{number}.txt", b"x") for number in range(1, 22)))))

    assert [attachment.is_stored for attachment in message.attachments] == [True] * 20 + [False]
    assert message.attachments[20].file_name == "21.txt"
    assert len(_files(store_root)) == 20


# --- Broken, large and unwanted email ----------------------------------------


@pytest.mark.parametrize("content_type", ["message/rfc822", "application/json"])
def test_too_large_is_413(app, post, content_type):
    raw = _fixture("plain") + b"x" * app.config["MAX_CONTENT_LENGTH"]

    assert post(raw, content_type=content_type).status_code == 413
    assert EmailMessage.query.count() == 0


def test_truncated_email(post, store_root):
    raw = (
        b"From: dilnoza@example.com\r\nSubject: Large scan\r\nMessage-ID: <large@example.com>\r\n"
        b'Content-Type: application/pdf; name="scan.pdf"\r\n\r\n'
    )
    message = _stored_message(post(raw, headers={"X-Email-Truncated": "1"}))

    assert message.content_state == "headers_only"
    assert message.subject == "Large scan"
    assert message.body_text == ""
    assert message.attachments == [], "the headers alone would show it as an empty file"
    assert _files(store_root) == []


def test_unparseable_email_is_stored_and_accepted(post, store_root):
    message = _stored_message(post(_fixture("malformed")))

    assert message.content_state == "unreadable"
    assert message.subject == "Broken"
    assert len(message.attachments) == 1
    assert len(_files(store_root)) == 1


def test_database_failure_leaves_no_files(app, db, post, store_root, monkeypatch):
    raw = _email(("report.pdf", b"%PDF-1.4"))

    def fail():
        assert len(_files(store_root)) == 1, "files are written before the rows"
        raise OperationalError("INSERT", {}, Exception("connection lost"))

    with monkeypatch.context() as patch:
        patch.setattr(db.session, "commit", fail)
        assert post(raw).status_code == 500

    assert _files(store_root) == []
    assert EmailMessage.query.count() == EmailConversation.query.count() == 0
    _stored_message(post(raw))


@pytest.fixture
def lost_confirmation(db, monkeypatch):
    """The database saves the rows, and the connection drops before it can say so."""
    commit = db.session.commit

    def commit_and_fail():
        monkeypatch.setattr(db.session, "commit", commit)
        commit()
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    monkeypatch.setattr(db.session, "commit", commit_and_fail)


def test_files_stay_when_only_the_confirmation_is_lost(post, store_root, lost_confirmation):
    raw = _email(("contract.pdf", b"%PDF-1.4"), Message_ID="<lost@x>")

    assert post(raw).status_code == 500

    attachment = EmailAttachment.query.one()
    assert (store_root / attachment.storage_path).read_bytes() == b"%PDF-1.4"
    _stored_message(post(raw), created=False)


def test_files_stay_when_nobody_can_say_whether_the_rows_were_saved(db, post, store_root, monkeypatch):
    def refuse(conn, cursor, statement, *args):
        if "FROM email_messages" in statement:
            raise OperationalError("SELECT", {}, Exception("connection lost"))

    def fail():
        event.listen(db.engine, "before_cursor_execute", refuse)
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    try:
        with monkeypatch.context() as patch:
            patch.setattr(db.session, "commit", fail)
            assert post(_email(("a.txt", b"a"))).status_code == 500
    finally:
        event.remove(db.engine, "before_cursor_execute", refuse)

    assert len(_files(store_root)) == 1, "a stray file is better than a lost document"


def test_a_failing_cleanup_neither_stops_nor_hides_the_failure(app, db, post, store_root, monkeypatch, caplog):
    delete = MailFileStore.delete
    asked = []

    def fail_the_first(self, path):
        asked.append(path)
        if len(asked) == 1:
            raise PermissionError("delete")
        delete(self, path)

    def fail_to_commit():
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    def fail_to_roll_back():
        raise RuntimeError("rollback")

    app.logger.addHandler(caplog.handler)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(MailFileStore, "delete", fail_the_first)
            patch.setattr(db.session, "commit", fail_to_commit)
            patch.setattr(db.session, "rollback", fail_to_roll_back)
            assert post(_email(("a.txt", b"a"), ("b.txt", b"b"), ("c.txt", b"c"))).status_code == 500
    finally:
        app.logger.removeHandler(caplog.handler)
        db.session.rollback()

    assert len(asked) == 3 and len(_files(store_root)) == 1
    assert "Recording an inbound email failed: OperationalError" in caplog.text


def test_disk_failure_stores_nothing(post, store_root, monkeypatch):
    save = MailFileStore.save

    def fail_on_the_second(self, content):
        if _files(store_root):
            raise OSError("No space left on device")
        return save(self, content)

    monkeypatch.setattr(MailFileStore, "save", fail_on_the_second)

    assert post(_email(("a.txt", b"a"), ("b.txt", b"b"))).status_code == 500
    assert _files(store_root) == []
    assert EmailMessage.query.count() == EmailConversation.query.count() == 0


def test_spam_sender(db, post, store_root):
    post(_email(subject="First"))
    conversation = EmailConversation.query.one()
    conversation.is_spam = True
    db.session.commit()
    last_message_at = conversation.last_message_at

    message = _stored_message(post(_email(("offer.pdf", b"%PDF"), subject="Second", text="Buy")))

    assert message.body_text == "Buy"
    assert [(file.file_name, file.storage_path) for file in message.attachments] == [("offer.pdf", None)]
    assert _files(store_root) == []
    conversation = EmailConversation.query.one()
    assert conversation.is_spam is True
    assert conversation.last_message_at == last_message_at
    assert conversation.last_message_subject == "First", "the last_* fields describe one email together"


# --- Logs --------------------------------------------------------------------


def test_nothing_personal_in_the_logs(app, db, post, monkeypatch, caplog):
    raw = _email(("passport-scan.pdf", b"%PDF"), subject="Zebra subject", text="Walrus body")
    caplog.set_level(logging.DEBUG, logger=app.logger.name)
    app.logger.addHandler(caplog.handler)  # it does not propagate to caplog's own
    refusal = OperationalError("INSERT", {"sender": SENDER, "raw": raw}, Exception(f"Key (sender_address)=({SENDER})"))

    def fail():
        raise refusal

    try:
        message = _stored_message(post(raw))
        post(raw, secret="wrong")
        with monkeypatch.context() as patch:
            patch.setattr(db.session, "commit", fail)
            assert post(raw + b"\r\n").status_code == 500
    finally:
        app.logger.removeHandler(caplog.handler)

    formatter = logging.Formatter()
    lines = "\n".join(formatter.format(record) for record in caplog.records)
    assert f"message {message.id}" in lines
    assert "OperationalError" in lines
    for personal in ("dilnoza", "karimova", "example.com", INFO, "zebra", "walrus", "passport", SECRET):
        assert personal not in lines.lower()


# --- Real Postgres: refuses what SQLite takes, and two web workers at once ---


@pytest.fixture
def pg_post(pg_app, tmp_path, monkeypatch):
    monkeypatch.setitem(pg_app.config, "MAIL_FILES_FOLDER", str(tmp_path / "mail_files"))
    monkeypatch.setitem(pg_app.config, "EMAIL_INBOUND_SECRET", SECRET)
    return lambda raw, **options: _post(pg_app, raw, **options)


@pytest.mark.usefixtures("pg_db")
def test_postgres_takes_every_broken_email(pg_post):
    fixtures = sorted(FIXTURES.glob("*.eml"))
    for path in fixtures:
        assert pg_post(path.read_bytes()).status_code == 200, path.stem
    assert EmailMessage.query.count() == len(fixtures)

    message = _stored_message(
        pg_post(
            _email(sender=None), envelope_from="a\x00@example.com", envelope_to="info\x00@aqua-element.uz" + "x" * 400
        )
    )
    assert message.from_address == "a@example.com"
    assert message.mailbox is None


@contextmanager
def _no_database_error(db):
    """Postgres logs a statement that fails with every value in it, and caplog cannot see that log."""
    errors = []

    def note(context):
        errors.append(repr(context.original_exception))

    event.listen(db.engine, "handle_error", note)
    try:
        yield
    finally:
        event.remove(db.engine, "handle_error", note)
    assert errors == []


def _nothing_personal_waits(pg_db, *personal):
    """Production's Postgres also logs a statement that waits for more than a second (log_lock_waits)."""
    with pg_db.engine.connect() as connection:
        waiting = connection.execute(
            text("SELECT query FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
        ).scalars()
        statements = " ".join(waiting).lower()
    assert statements, "nothing waits"
    for value in personal:
        assert value.lower() not in statements, statements


@pytest.mark.parametrize(
    "second_sender, second_id, stored",
    [
        (SENDER, "first", (1, 1)),
        (SENDER, "second", (1, 2)),
        ("akmal@example.com", "first", (1, 1)),
        ("akmal@example.com", "second", (2, 2)),
    ],
    ids=["one_email_twice", "two_first_emails", "two_senders_one_message_id", "two_senders"],
)
def test_two_deliveries_at_the_same_moment(
    pg_app, pg_db, pg_post, tmp_path, monkeypatch, second_sender, second_id, stored
):
    """The second comes while the first is between its look and its commit. Nothing may be settled by a constraint."""
    waits = []

    def look(db):
        waits.append(True)
        _nothing_personal_waits(db, "dilnoza", "akmal", "zebra", "walrus")

    def deliver(sender, message_id):
        raw = _email(
            ("a.txt", b"a"),
            sender=f"Karimova <{sender}>",
            subject="Zebra subject",
            text="Walrus body",
            Message_ID=f"<{message_id}@example.com>",
        )
        return lambda _client: pg_post(raw)

    with _no_database_error(pg_db):
        answers = double_tap(
            pg_app,
            pg_db,
            monkeypatch,
            owner=MailFileStore,
            held_method="save",
            first_tap=deliver(SENDER, "first"),
            second_tap=deliver(second_sender, second_id),
            on_waiter_seen=look,
            must_wait=False,
        )

    conversations, messages = stored
    assert [(status, body["created"]) for status, body in answers] == [(200, True), (200, messages == 2)]
    assert waits == ([] if conversations == 2 else [True]), "only the same email or the same sender waits"
    pg_db.session.expire_all()
    assert EmailConversation.query.count() == conversations
    assert EmailMessage.query.count() == EmailAttachment.query.count() == messages
    assert len(_files(tmp_path / "mail_files")) == messages


def test_two_emails_at_the_same_moment_leave_no_forged_name_on_a_verified_sender(pg_app, pg_db, pg_post, monkeypatch):
    """The real email writes the name the row already had, which SQLAlchemy leaves out of its UPDATE: read before the
    forged email's commit, the row would keep the forged name and gain the real one's proof."""
    _stored_message(pg_post(_email(sender="Dilnoza <dilnoza@example.com>", Message_ID="<0@x>")))
    real = _email(
        ("a.txt", b"a"),  # storing it is where the real email is held, after it has read the conversation
        sender="Dilnoza <dilnoza@example.com>",
        Message_ID="<1@x>",
        Authentication_Results="mx.cloudflare.net; dmarc=pass header.from=example.com",
    )
    forged = _email(sender="Director <dilnoza@example.com>", Message_ID="<2@x>")

    answers = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=MailFileStore,
        held_method="save",
        first_tap=lambda _client: pg_post(real),
        second_tap=lambda _client: pg_post(forged),
        must_wait=False,
    )

    assert [status for status, _ in answers] == [200, 200]
    pg_db.session.expire_all()
    conversation = EmailConversation.query.one()
    assert (conversation.sender_name, conversation.sender_verified) == ("Director", False), "the last one, whole"
