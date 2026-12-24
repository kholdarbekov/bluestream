"""What an email says, and whom it is for, never reaches Sentry: a reply from the Support Inbox, the customer's email it
quotes, and the notification emails, which leave through the same Brevo client.

A real Sentry client with production's options and hooks, recorded by a transport that never leaves the process.
"""

import json
import threading

import pytest
import requests
from werkzeug.test import EnvironBuilder, run_wsgi_app

from business_app.services import brevo_client
from business_app.services.email_inbox.file_store import MailFileStore
from tests.integration.test_admin_support_email_api import BASE, _receive
from tests.integration.test_admin_support_email_api import admin  # noqa: F401  (a fixture)
from tests.integration.test_admin_support_email_reply import _reply_form, brevo, no_real_email  # noqa: F401  (fixtures)
from tests.integration.test_email_inbound_api import SECRET, _email
from tests.integration.test_email_inbound_api import post, store_root  # noqa: F401  (fixtures)
from tests.integration.test_reorder_reminder_email import _send, email_customer, live_send, seeded_copy  # noqa: F401
from tests.integration.reorder_reminder_builders import email_claims_fixture  # noqa: F401  (a fixture)
from tests.integration.test_sentry_keeps_secrets_out import _frames, assert_carries_none_of
from tests.integration.test_sentry_keeps_secrets_out import sentry_sent  # noqa: F401  (a fixture)
from tests.integration.test_support_admin_outbound import _conversation, _fake_telegram

pytestmark = pytest.mark.integration


def _serve(app, environ, answers):
    app_iter, status, _ = run_wsgi_app(app, environ)
    answers.append((status, json.loads(b"".join(app_iter))))


def _request(app, path, headers, **body):
    """A POST on a thread of its own, as a web server makes it: Sentry reports every caller's variables, and the test
    client's hold the whole form."""
    answers = []
    environ = EnvironBuilder(path=path, method="POST", headers=headers, **body).get_environ()
    thread = threading.Thread(target=_serve, args=(app, environ, answers))
    thread.start()
    thread.join(60)
    return answers[0]


# Not near a function that runs during a request: Sentry sends the lines of code around each frame.
ANSWER, QUESTION, SUBJECT, FILE_NAME = "Giraffe answer", "Walrus question", "Zebra subject", "passport-scan.pdf"
PERSONAL = (ANSWER, QUESTION, SUBJECT, FILE_NAME, "dilnoza", "Dilnoza")


@pytest.fixture
def reply(app, post, admin, brevo, sentry_sent):  # noqa: F811
    """Sends one reply with a file, and forgets what Sentry was told before it."""
    message = _receive(post, _email(subject=SUBJECT, text=QUESTION))
    path = f"{BASE}/conversations/{message.conversation_id}/reply"

    def send():
        sentry_sent.envelopes.clear()
        form = _reply_form(message, ANSWER, files=[(FILE_NAME, b"%PDF")])
        return _request(app, path, admin.headers, data=form)

    return send


@pytest.mark.parametrize(
    "answer",
    [
        (400, {"code": "invalid_parameter", "message": "bad address dilnoza@example.com"}),
        (502, {}),
        requests.exceptions.ReadTimeout("HTTPSConnectionPool(host='api.brevo.com', port=443): Read timed out."),
    ],
    ids=["refused", "server_error", "no_answer"],
)
def test_a_reply_that_brevo_does_not_take_is_reported_without_its_text(reply, brevo, sentry_sent, answer):  # noqa: F811
    brevo.answer = answer

    status, body = reply()

    assert (status, body["data"]["delivery"]["success"]) == ("200 OK", False)
    [event] = sentry_sent.payloads("event")
    assert (event["logger"], event["level"]) == (brevo_client.logger.name, "error"), "the alert still fires"
    frames = list(_frames(event))
    assert "send_brevo_email" in [frame["function"] for frame in frames]
    assert [frame for frame in frames if "vars" in frame] == []
    assert_carries_none_of([event, *sentry_sent.payloads("transaction")], *PERSONAL)


def test_an_error_on_the_reply_route_is_reported_without_the_form(reply, sentry_sent, monkeypatch):  # noqa: F811
    def fail(self, content):
        raise OSError("No space left on device")

    monkeypatch.setattr(MailFileStore, "save", fail)

    assert reply()[0] == "500 INTERNAL SERVER ERROR"

    [event] = sentry_sent.payloads("event")
    assert event["request"]["url"].endswith("/reply") and "data" not in event["request"]
    assert any("vars" in frame for frame in _frames(event)), "only the Brevo client's events lose them"
    assert_carries_none_of([event, *sentry_sent.payloads("transaction")], *PERSONAL)


def test_the_trace_of_a_sent_reply_carries_no_form(reply, sentry_sent):  # noqa: F811
    assert reply()[1]["data"]["delivery"]["success"] is True

    assert sentry_sent.payloads("event") == []
    [transaction] = sentry_sent.payloads("transaction")
    assert transaction["request"]["method"] == "POST" and "data" not in transaction["request"]
    assert_carries_none_of(transaction, *PERSONAL)


def test_the_trace_of_a_telegram_reply_carries_no_text(app, db, admin, sentry_sent, monkeypatch):  # noqa: F811
    path = f"/api/v1/admin/support/conversations/{_conversation('telegram_customer@example.com')}/reply"
    _fake_telegram(monkeypatch)

    assert _request(app, path, admin.headers, json={"content": ANSWER})[0] == "200 OK"

    [transaction] = sentry_sent.payloads("transaction")
    assert "data" not in transaction["request"]
    assert_carries_none_of(transaction, ANSWER)


@pytest.fixture
def brevo_event(app, db, monkeypatch, sentry_sent):  # noqa: F811
    """One report from Brevo, which names the person written to and the subject."""
    monkeypatch.setitem(app.config, "BREVO_WEBHOOK_SECRET", SECRET)
    body = {"event": "hard_bounce", "message-id": "<a@x>", "email": "dilnoza@example.com", "subject": SUBJECT}
    headers = {"Authorization": f"Bearer {SECRET}"}

    def send():
        sentry_sent.envelopes.clear()
        return _request(app, "/api/v1/email/brevo-events", headers, json=body)

    return send


def test_the_trace_of_a_brevo_event_carries_no_body(brevo_event, sentry_sent):  # noqa: F811
    assert brevo_event()[0] == "200 OK"

    [transaction] = sentry_sent.payloads("transaction")
    assert transaction["request"]["method"] == "POST" and "data" not in transaction["request"]
    assert_carries_none_of(transaction, *PERSONAL)


def test_an_error_on_a_brevo_event_is_reported_without_the_body(brevo_event, sentry_sent, monkeypatch):  # noqa: F811
    def fail():
        raise OSError("No space left on device")

    monkeypatch.setattr("business_app.api.email_inbox.get_email_inbox_service", fail)

    assert brevo_event()[0] == "429 TOO MANY REQUESTS"

    [event] = sentry_sent.payloads("event")
    assert event["request"]["url"].endswith("/brevo-events") and "data" not in event["request"]
    assert_carries_none_of([event, *sentry_sent.payloads("transaction")], *PERSONAL)


def test_a_notification_email_brevo_refuses_is_reported_without_its_text(
    db, seeded_copy, email_customer, live_send, sentry_sent  # noqa: F811
):
    refused = requests.Response()
    refused.status_code, refused._content = 400, json.dumps({"code": "invalid_parameter"}).encode()
    live_send.return_value = refused

    _send(email_customer)

    sent = live_send.call_args.kwargs["json"]
    events = sentry_sent.payloads("event")
    assert brevo_client.logger.name in [event["logger"] for event in events]
    assert_carries_none_of(
        events, sent["to"][0]["email"], sent["to"][0]["name"], sent["subject"], "last water delivery"
    )
