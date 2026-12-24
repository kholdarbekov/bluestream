"""The one HTTP call to Brevo's transactional email API. Only `requests.post` is faked."""

import json
from unittest.mock import patch

import pytest
import requests

from business_app.services import brevo_client
from business_app.services.brevo_client import send_brevo_email
from shared.secret_scrub import hide_in_text
from shared.settings import get_setting
from tests.notification_send_fakes import BREVO_URL

pytestmark = pytest.mark.unit

POST = "business_app.services.brevo_client.requests.post"
PAYLOAD = {"to": [{"email": "person@example.com"}], "subject": "Hello", "htmlContent": "<p>Hi</p>"}


def _response(status, body):
    """A REAL `requests.Response`: falsy for a 4xx/5xx, and its own `raise_for_status` raises."""
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def test_success_returns_the_message_id(app):
    with patch(POST, return_value=_response(201, {"messageId": "<brevo-1>"})) as post:
        result = send_brevo_email(PAYLOAD, api_key="brevo-test-key")

    assert result == {"success": True, "message_id": "<brevo-1>", "status_code": 201}
    post.assert_called_once_with(
        BREVO_URL,
        headers={"accept": "application/json", "api-key": "brevo-test-key", "content-type": "application/json"},
        json=PAYLOAD,
        timeout=get_setting("EMAIL_API_TIMEOUT_SECONDS"),
    )


@pytest.mark.parametrize("status", [400, 429, 503])
def test_refusal_carries_the_status(app, status):
    with patch(POST, return_value=_response(status, {"message": f"refused with {status}"})):
        result = send_brevo_email(PAYLOAD, api_key="brevo-test-key")

    assert result["success"] is False and result["status_code"] == status
    assert f"refused with {status}" in result["error"]


def test_timeout_is_a_failure_without_status(app):
    with patch(POST, side_effect=requests.exceptions.Timeout("timed out")):
        result = send_brevo_email(PAYLOAD, api_key="brevo-test-key")

    assert result["success"] is False and result["status_code"] is None
    assert result["error"] == "timed out"


@pytest.mark.parametrize("content", [b"", b"<html>", b"[]", b"null"])
def test_an_accepted_email_is_a_success_whatever_the_answer_says(app, content):
    """Called a failure, it would be sent again."""
    accepted = _response(201, {})
    accepted._content = content
    with patch(POST, return_value=accepted):
        result = send_brevo_email(PAYLOAD, api_key="brevo-test-key")

    assert result == {"success": True, "message_id": None, "status_code": 201}


@pytest.mark.parametrize(
    "body, logged",
    [
        (
            {"code": "invalid_parameter", "message": "bad person@example.com"},
            "Brevo API error: HTTP 400, invalid_parameter",
        ),
        ({"code": "bad person@example.com"}, "Brevo API error: HTTP 400, no code"),
        ({"message": "bad person@example.com"}, "Brevo API error: HTTP 400, no code"),
        (["person@example.com"], "Brevo API error: HTTP 400, no code"),
    ],
)
def test_the_error_log_holds_the_status_and_the_code_only(app, caplog, body, logged):
    # The app's loggers do not reach caplog's root handler, so it listens on this one.
    brevo_client.logger.addHandler(caplog.handler)
    try:
        with patch(POST, return_value=_response(400, body)):
            result = send_brevo_email(PAYLOAD, api_key="brevo-test-key")
    finally:
        brevo_client.logger.removeHandler(caplog.handler)

    assert [record.getMessage() for record in caplog.records] == [logged]
    assert hide_in_text(logged) == logged, "the log filter must leave it readable"
    assert result["error"] == f"Email API error: {body}"
