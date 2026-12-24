"""POST /api/v1/email/brevo-events: what Brevo says became of the emails we sent.

Anyone can reach the URL. Every email the system sends is reported here, so most calls name an email that is no reply
of ours, and those change nothing.
"""

import json
import logging

import pytest
import redis
from flask_limiter import ExemptionScope
from sqlalchemy.exc import OperationalError

from business_app import limiter
from business_app.models.email_inbox import EmailMessage
from business_app.models.support import SupportMessageDeliveryStatus
from shared.redis_keyspace import RedisKeyspace
from tests.integration.redis_fakes import DownRedis
from tests.integration.test_admin_support_email_api import _receive
from tests.integration.test_admin_support_email_api import admin  # noqa: F401  (a fixture)
from tests.integration.test_admin_support_email_reply import _answer, _reply, brevo, no_real_email  # noqa: F401
from tests.integration.test_email_inbound_api import SENDER, _email
from tests.integration.test_email_inbound_api import post, rate_redis, store_root  # noqa: F401  (fixtures)

pytestmark = pytest.mark.integration

URL = "/api/v1/email/brevo-events"
SECRET = "brevo-webhook-test-secret"
RATE_KEY = RedisKeyspace.webhook_provider_rate("brevo_events")
MESSAGE_ID = "brevo-1@smtp-relay.example"  # what the faked Brevo answers to the reply
SENT, FAILED = SupportMessageDeliveryStatus.SENT, SupportMessageDeliveryStatus.FAILED


@pytest.fixture(autouse=True)
def webhook_secret(app, monkeypatch):
    monkeypatch.setitem(app.config, "BREVO_WEBHOOK_SECRET", SECRET)


@pytest.fixture
def reply(post, admin, brevo):  # noqa: F811
    """The id of a reply sent through the real endpoint, and the incoming email it answers."""
    incoming = _receive(post, _email())
    sent = _answer(_reply(admin, incoming))
    return sent["message"]["id"], incoming.id


def _call(app, body=None, *, authorization=f"Bearer {SECRET}", raw=None, content_type="application/json"):
    headers = {} if authorization is None else {"Authorization": authorization}
    data = raw if raw is not None else json.dumps(body)
    return app.test_client().post(URL, data=data, headers=headers, content_type=content_type)


def _event(name="hard_bounce", message_id=f"<{MESSAGE_ID}>", **more):
    return {"event": name, "message-id": message_id, "email": SENDER, "subject": "Re: Files", **more}


def _state(db, message_id):
    db.session.expire_all()
    message = db.session.get(EmailMessage, message_id)
    return message.delivery_status, message.delivery_error


def _accepted(resp):
    assert resp.status_code == 200, resp.get_data(as_text=True)


# --- The gate -----------------------------------------------------------------


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer", "Bearer ", "Bearer wrong", f"Bearer {SECRET}x", SECRET, f"Basic {SECRET}", "Bearer s\xe9cret"],
)
def test_wrong_or_missing_token_is_401(app, db, reply, rate_redis, authorization):  # noqa: F811
    rate_redis.delete(RATE_KEY)

    assert _call(app, _event(), authorization=authorization).status_code == 401

    assert _state(db, reply[0]) == (SENT, None)
    assert rate_redis.get(RATE_KEY) is None, "a stranger must not use up the limit"


@pytest.mark.parametrize("unset", [None, ""])
@pytest.mark.parametrize("authorization", [None, "Bearer ", f"Bearer {SECRET}"])
def test_unset_secret_refuses_everything(app, db, reply, monkeypatch, unset, authorization):
    monkeypatch.setitem(app.config, "BREVO_WEBHOOK_SECRET", unset)

    assert _call(app, _event(), authorization=authorization).status_code == 503
    assert _state(db, reply[0]) == (SENT, None)


def test_the_inbound_secret_does_not_open_it(app, db, reply):
    token = f"Bearer {app.config['EMAIL_INBOUND_SECRET']}"
    assert _call(app, _event(), authorization=token).status_code == 401


def test_over_the_limit_is_429_with_retry_after(app, db, reply, rate_redis):  # noqa: F811
    rate_redis.set(RATE_KEY, 300, ex=42)

    resp = _call(app, _event())

    assert resp.status_code == 429
    assert 0 < int(resp.headers["Retry-After"]) <= 42
    assert _state(db, reply[0]) == (SENT, None)


def test_the_inbound_url_still_answers_503_past_its_limit(post, rate_redis):  # noqa: F811
    rate_redis.set(RedisKeyspace.webhook_provider_rate("email_inbound"), 300, ex=42)

    resp = post(_email())

    assert resp.status_code == 503
    assert 0 < int(resp.headers["Retry-After"]) <= 42


def test_redis_failure_lets_the_event_in(app, db, reply, monkeypatch):
    monkeypatch.setattr(redis, "from_url", lambda *args, **kwargs: DownRedis())

    _accepted(_call(app, _event()))

    assert _state(db, reply[0])[0] == FAILED


def test_the_general_limit_does_not_apply(app):
    scope = limiter.limit_manager.exemption_scope(app, "email_inbox.receive_brevo_events", "email_inbox")
    assert scope & ExemptionScope.DEFAULT


# --- What an event does -------------------------------------------------------


@pytest.mark.parametrize(
    "name,plain",
    [
        ("hard_bounce", "The email bounced"),
        ("soft_bounce", "The email bounced"),
        ("blocked", "The email was blocked"),
        ("invalid_email", "The address was refused"),
        ("invalid", "The address was refused"),
        ("error", "The email could not be delivered"),
    ],
)
@pytest.mark.parametrize(
    "extra,stored",
    [({"reason": "550 5.1.1 no such\r\n user"}, "550 5.1.1 no such user"), ({}, None)],
    ids=["reason", "no_reason"],
)
def test_a_bounce_marks_the_reply_not_delivered(app, db, admin, reply, name, plain, extra, stored):  # noqa: F811
    _accepted(_call(app, _event(name, **extra)))

    assert _state(db, reply[0]) == (FAILED, stored or plain)
    conversation_id = db.session.get(EmailMessage, reply[1]).conversation_id
    shown = admin.data(f"/conversations/{conversation_id}/messages")["items"][-1]
    assert (shown["delivery_status"], shown["delivery_error"]) == ("failed", stored or plain)


@pytest.mark.parametrize(
    "reason,stored",
    [
        ("x" * 600, "x" * 500),
        ("a\x00b\ud800c", "ab?c"),
        (" \x00 ", "The email bounced"),
        (550, "The email bounced"),
        ({"code": 550}, "The email bounced"),
        (None, "The email bounced"),
    ],
    ids=["long", "unstorable", "blank", "number", "object", "null"],
)
def test_the_reason_is_made_storable(app, db, reply, reason, stored):
    _accepted(_call(app, _event(reason=reason)))

    assert _state(db, reply[0]) == (FAILED, stored)


def test_a_later_delivered_marks_it_sent_again(app, db, reply):
    _accepted(_call(app, _event("soft_bounce", reason="mailbox full")))
    _accepted(_call(app, _event("delivered")))

    assert _state(db, reply[0]) == (SENT, None)


@pytest.mark.parametrize("name,status,error", [("delivered", SENT, None), ("blocked", FAILED, "The email was blocked")])
def test_a_report_settles_a_reply_that_was_not_confirmed(app, db, reply, name, status, error):
    row = db.session.get(EmailMessage, reply[0])
    row.delivery_status, row.delivery_error = SupportMessageDeliveryStatus.PENDING, "Brevo gave no answer"
    db.session.commit()

    _accepted(_call(app, _event(name)))

    assert _state(db, reply[0]) == (status, error)


@pytest.mark.parametrize("message_id", [MESSAGE_ID, f"<{MESSAGE_ID}>"])
def test_the_id_matches_with_and_without_brackets(app, db, reply, message_id):
    _accepted(_call(app, _event(message_id=message_id)))

    assert _state(db, reply[0])[0] == FAILED


def test_a_list_is_applied_item_by_item(app, db, reply):
    _accepted(_call(app, ["junk", None, _event(message_id="someone-else@x"), _event(reason="gone"), {}]))

    assert _state(db, reply[0]) == (FAILED, "gone")


def test_an_incoming_email_is_never_marked(app, db, reply):
    incoming = db.session.get(EmailMessage, reply[1])
    incoming.provider_message_id = "incoming@x"  # nothing writes one today
    db.session.commit()

    _accepted(_call(app, _event(message_id="<incoming@x>")))

    assert _state(db, reply[1]) == (None, None)


@pytest.mark.parametrize(
    "body",
    [
        _event(message_id="<unknown@x>"),
        _event(message_id=None),
        _event(message_id=""),
        _event(message_id="<>"),
        _event(message_id=7),
        _event(message_id=[MESSAGE_ID]),
        _event("opened"),
        _event("deferred"),
        _event("spam"),
        _event(None),
        _event(["hard_bounce"]),
        _event({"hard_bounce": 1}),
        {},
        [],
        [[_event()]],
        "hard_bounce",
        7,
        None,
        True,
    ],
)
def test_anything_else_is_accepted_and_changes_nothing(app, db, reply, body):
    _accepted(_call(app, body))

    assert _state(db, reply[0]) == (SENT, None)


@pytest.mark.parametrize(
    "raw,content_type",
    [(b"not json", "application/json"), (b"", "application/json"), (b"\xff\xfe\x00", "text/plain")],
)
def test_a_body_that_is_not_json_is_accepted(app, db, reply, raw, content_type):
    _accepted(_call(app, raw=raw, content_type=content_type))

    assert _state(db, reply[0]) == (SENT, None)


def test_the_body_is_read_as_json_whatever_the_content_type(app, db, reply):
    _accepted(_call(app, _event(), content_type="text/plain"))

    assert _state(db, reply[0])[0] == FAILED


def test_an_event_that_failed_is_asked_for_again_and_then_applied(app, db, reply, monkeypatch):
    commit, rollback, rollbacks = db.session.commit, db.session.rollback, []
    commits = iter([commit])  # the first item is saved, the second is not

    def commit_once():
        next(commits, fail)()

    def fail():
        raise OperationalError("UPDATE", {}, Exception("the database is gone"))

    def counted_rollback():
        rollbacks.append(True)
        rollback()

    body = [_event("soft_bounce", reason="first"), _event(reason="second")]
    with monkeypatch.context() as patch:
        patch.setattr(db.session, "commit", commit_once)
        patch.setattr(db.session, "rollback", counted_rollback)
        resp = _call(app, body)

    assert (resp.status_code, resp.headers["Retry-After"]) == (429, "60")
    assert rollbacks, "the session is rolled back before the answer"
    assert _state(db, reply[0]) == (FAILED, "first")

    _accepted(_call(app, body))

    assert _state(db, reply[0]) == (FAILED, "second")


def test_a_database_failure_is_429_and_nothing_personal_is_logged(app, db, reply, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=app.logger.name)
    app.logger.addHandler(caplog.handler)  # it does not propagate to caplog's own
    refusal = OperationalError("UPDATE", {"error": "Walrus reason"}, Exception(f"Key (email)=({SENDER})"))

    def fail():
        raise refusal

    try:
        with monkeypatch.context() as patch:
            patch.setattr(db.session, "commit", fail)
            assert _call(app, _event(reason=f"Walrus reason {SENDER}")).status_code == 429
        _accepted(_call(app, _event(reason=f"Walrus reason {SENDER}")))
        _accepted(_call(app, _event(message_id="<unknown@x>", reason="Walrus reason")))
        _call(app, _event(), authorization="Bearer wrong")
    finally:
        app.logger.removeHandler(caplog.handler)

    formatter = logging.Formatter()
    lines = "\n".join(formatter.format(record) for record in caplog.records).lower()
    assert f"reply {reply[0]}" in lines
    assert "operationalerror" in lines
    for personal in ("dilnoza", "example.com", "walrus", "re: files", SECRET):
        assert personal not in lines
