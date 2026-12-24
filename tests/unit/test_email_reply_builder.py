"""The email a reply becomes: exactly what is handed to Brevo, and so what a customer reads."""

import base64
from datetime import datetime, timezone

import pytest

from business_app.models.email_inbox import EmailMessage
from business_app.services.email_inbox.reply_builder import build_reply_payload

pytestmark = pytest.mark.unit

SUPPORT = "support@aqua-element.uz"
BOT_URL = "https://t.me/aqua_element_bot"

EXPECTED_TEXT = (
    "Hello!\nThe report is attached.\n\n"
    "-- \nAqua Element\nhttps://aqua-element.uz\nTelegram: https://t.me/aqua_element_bot\n\n"
    "a@example.com, 24.12.2026 01:30:\n> Please send the report.\n> \n> Thanks"
)

EXPECTED_HTML = (
    "Hello!<br>The report is attached.<br><br>"
    "-- <br>Aqua Element<br>https://aqua-element.uz<br>Telegram: https://t.me/aqua_element_bot<br><br>"
    "a@example.com, 24.12.2026 01:30:<br>&gt; Please send the report.<br>&gt; <br>&gt; Thanks"
)


def _original(**fields):
    return EmailMessage(
        **{
            "message_key": "m2@example.com",
            "references": "<m1@example.com>",
            "from_address": "a@example.com",
            "subject": "Lab report",
            "body_text": "Please send the report.\n\nThanks\n\nOn 22.12.2026, Aqua Element wrote:\n> Older words",
            "created_at": datetime(2026, 12, 23, 20, 30, tzinfo=timezone.utc),
            **fields,
        }
    )


def _payload(original=None, **arguments):
    return build_reply_payload(
        **{
            "original": original or _original(),
            "sender_email": SUPPORT,
            "sender_name": "Aqua Element",
            "to_email": "a@example.com",
            "content": "Hello!\nThe report is attached.",
            "files": [],
            "company_name": "Aqua Element",
            "website": "https://aqua-element.uz",
            "bot_url": BOT_URL,
            **arguments,
        }
    )


def test_exact_payload(app):
    assert _payload() == {
        "sender": {"name": "Aqua Element", "email": SUPPORT},
        "to": [{"email": "a@example.com"}],
        "replyTo": {"email": SUPPORT},
        "subject": "Re: Lab report",
        "textContent": EXPECTED_TEXT,
        "htmlContent": EXPECTED_HTML,
        "headers": {"In-Reply-To": "<m2@example.com>", "References": "<m1@example.com> <m2@example.com>"},
        "tags": ["support-reply"],
    }


@pytest.mark.parametrize("subject", ["RE: x", "Re: x", "re : x", "Re:x"])
def test_re_is_not_doubled(app, subject):
    assert _payload(_original(subject=subject))["subject"] == subject


@pytest.mark.parametrize("subject", ["Report", "Regarding: water", "Re water"])
def test_a_word_that_only_starts_with_re_gets_one(app, subject):
    assert _payload(_original(subject=subject))["subject"] == f"Re: {subject}"


@pytest.mark.parametrize("subject", ["", None, " \n "])
def test_empty_subject(app, subject):
    assert _payload(_original(subject=subject))["subject"] == "Re: Aqua Element"


def test_a_long_subject_fits_its_column(app):
    assert _payload(_original(subject="я" * 500))["subject"] == "Re: " + "я" * 496


def test_subject_line_breaks_are_removed(app):
    payload = _payload(_original(subject="Lab\r\nBcc: victim@example.com\u2028report"))
    assert payload["subject"] == "Re: Lab Bcc: victim@example.com report"


def test_no_header_value_carries_a_line_break(app):
    payload = _payload(
        _original(message_key="m2@x\r\nBcc: v@x", references="<m1@x>\r\nBcc: <v@x>", subject="a\nb"),
        sender_email="support@x\r\nBcc: v@x",
        sender_name="Aqua\r\nElement",
        to_email="a@x\nBcc: v@x",
        files=[("a\r\nb.pdf", b"x")],
    )
    headers = [
        *payload["sender"].values(),
        payload["to"][0]["email"],
        payload["replyTo"]["email"],
        payload["subject"],
        payload["attachment"][0]["name"],
        *payload.get("headers", {}).values(),
    ]
    assert [value for value in headers if len(value.splitlines()) != 1] == []


def test_html_is_escaped(app):
    payload = _payload(
        _original(body_text='<script>alert("1")</script>', from_address="<i>@example.com"),
        content="<b>5 > 3 & 'so'</b>",
        company_name="<u>Aqua</u>",
    )
    html = payload["htmlContent"]
    assert html.startswith("&lt;b&gt;5 &gt; 3 &amp; &#x27;so&#x27;&lt;/b&gt;<br><br>-- <br>&lt;u&gt;Aqua&lt;/u&gt;<br>")
    assert html.endswith("<br>&gt; &lt;script&gt;alert(&quot;1&quot;)&lt;/script&gt;")
    assert html.replace("<br>", "").count("<") == 0
    assert payload["textContent"].startswith("<b>5 > 3 & 'so'</b>\n")


@pytest.mark.parametrize(
    "message_key", ["sha256:" + "a" * 64, "two words@example.com", "лаб@example.com", "a>b@example.com"]
)
def test_no_threading_headers_without_a_message_id(app, message_key):
    assert "headers" not in _payload(_original(message_key=message_key))


@pytest.mark.parametrize(
    "references, in_reply_to, expected",
    [
        (None, None, "<m2@example.com>"),
        (None, "<m1@example.com>", "<m1@example.com> <m2@example.com>"),
        ("<m0@example.com> <m1@example.com>", "<m1@example.com>", "<m0@example.com> <m1@example.com> <m2@example.com>"),
        ("nonsense <m1@example.com> <two words> <", None, "<m1@example.com> <m2@example.com>"),
    ],
)
def test_references_continue_the_thread(app, references, in_reply_to, expected):
    headers = _payload(_original(references=references, in_reply_to=in_reply_to))["headers"]
    assert headers == {"In-Reply-To": "<m2@example.com>", "References": expected}


def test_long_references_lose_their_oldest_ids_whole(app):
    ids = [f"<{number:04d}@example.com>" for number in range(500)]
    kept = _payload(_original(references=" ".join(ids)))["headers"]["References"].split(" ")

    assert kept[-1] == "<m2@example.com>"
    assert kept[:-1] == ids[-len(kept[:-1]) :]
    assert 800 < len(" ".join(kept)) <= 900


def test_the_quote_is_at_most_10000_characters(app):
    text = _payload(_original(body_text="я" * 10_001))["textContent"]
    assert text.endswith("\n> " + "я" * 10_000)


@pytest.mark.parametrize("body_text", ["", "  \n"])
def test_nothing_is_quoted_when_the_email_had_no_text(app, body_text):
    assert _payload(_original(body_text=body_text))["textContent"].endswith(f"\nTelegram: {BOT_URL}")


def test_an_email_without_a_from_address_is_quoted_by_its_date(app):
    text = _payload(_original(from_address=None))["textContent"]
    assert "\n\n24.12.2026 01:30:\n> Please" in text
    assert "None" not in text


def test_only_files_starts_with_the_footer(app):
    payload = _payload(content="", files=[("a.pdf", b"x")])
    assert payload["textContent"].startswith("-- \nAqua Element\n")
    assert payload["htmlContent"].startswith("-- <br>Aqua Element<br>")


def test_files_are_base64(app):
    payload = _payload(files=[("отчёт.pdf", b"%PDF-1.4 \xff"), ("b.png", b"png")])
    assert payload["attachment"] == [
        {"name": "отчёт.pdf", "content": base64.b64encode(b"%PDF-1.4 \xff").decode()},
        {"name": "b.png", "content": "cG5n"},
    ]
