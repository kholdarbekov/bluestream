"""The customer bot's Sentry events hide secrets and the customer's personal data by the one rule the backend and the
staff bot apply: telegram_bot/bot.py hands Sentry `shared.secret_scrub.scrub_event` itself.

`scrub_event` is driven with events the real SDK builds from a failing handler: its frame locals, an SMS text holding a
code, a `Bearer` header, a cookie line, a reset link. Nothing is sent (tests/sentry_event_capture.py).
tests/telegram_bot/test_customer_bot_sentry_hides_personal_data.py holds bot.py to that hook.
"""

import secrets

import sentry_sdk

from shared.secret_scrub import scrub_event as before_send  # what telegram_bot/bot.py passes as `before_send`
from tests.sentry_event_capture import events_after, vars_of

REDACTED = "[REDACTED]"


def _a_code_check_that_fails(otp, sign_string, verification_code, phone):
    status_code = 409
    order_number = "TG_000095_26"
    sms_text = f"BlueStream: tasdiqlash kodi {otp}"  # noqa: F841 - Sentry reports the frame's locals
    raise RuntimeError(f"The backend answered {status_code} for order {order_number}")


def _a_backend_call_that_fails(auth_header, header_line, link):
    raise ConnectionError("The backend did not answer")


def _report(failing, **named):
    """The one event the bot reports for `failing(**named)` raising inside a handler. The caller's frame holds the
    arguments by the same names."""

    def act():
        try:
            failing(**named)
        except Exception:
            sentry_sdk.capture_exception()

    [event] = events_after(before_send, act)
    return event


def test_a_handlers_secrets_are_hidden_by_name_and_wherever_their_value_travels():
    code, proof, emailed = f"{secrets.randbelow(10**6):06d}", secrets.token_hex(16), secrets.token_urlsafe(24)

    event = _report(
        _a_code_check_that_fails, otp=code, sign_string=proof, verification_code=emailed, phone="+998901112233"
    )

    assert [secret for secret in (code, proof, emailed, "+998901112233") if secret in repr(event)] == []
    shown = vars_of(event, "_a_code_check_that_fails")
    assert shown["otp"] == shown["sign_string"] == shown["verification_code"] == REDACTED
    assert shown["phone"] == REDACTED  # personal data, in the customer bot
    assert shown["sms_text"] == f"'BlueStream: tasdiqlash kodi {REDACTED}'"
    assert (shown["status_code"], shown["order_number"]) == ("409", "'TG_000095_26'")
    assert event["exception"]["values"][0]["value"] == "The backend answered 409 for order TG_000095_26"


def test_a_bearer_value_cookie_pairs_and_a_reset_links_token_are_hidden_by_shape():
    jwt = "eyJhbGciOiJIUzI1NiJ9." + secrets.token_urlsafe(24) + "." + secrets.token_urlsafe(32)
    signed, opaque = secrets.token_urlsafe(32), secrets.token_urlsafe(24)

    event = _report(
        _a_backend_call_that_fails,
        auth_header=f"Bearer {jwt}",
        header_line=f"refresh_token_cookie={jwt}; session={signed}; lang=ru",
        link=f"https://bluestream.uz/reset-password/{opaque}",
    )

    assert [secret for secret in (jwt, signed, opaque) if secret in repr(event)] == []
    shown = vars_of(event, "_a_backend_call_that_fails")
    assert shown["auth_header"] == f"'Bearer {REDACTED}'"
    assert shown["header_line"] == f"'refresh_token_cookie={REDACTED}; session={REDACTED}; lang=ru'"
    assert shown["link"] == f"'https://bluestream.uz/reset-password/{REDACTED}'"
