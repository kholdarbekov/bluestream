import dataclasses
import re
import time
from pathlib import Path

import pytest

from business_app.services.email_inbox import mime_parser
from business_app.services.email_inbox.mime_parser import MAX_BODY_CHARS, parse_email, split_quoted
from shared.enums import EmailContentState

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"
FIXTURE_PATHS = sorted(FIXTURES.glob("*.eml"))
MEGABYTE = 1_000_000


def _load(name):
    return parse_email((FIXTURES / f"{name}.eml").read_bytes())


def _mail(*headers, body=b""):
    lines = [header if isinstance(header, bytes) else header.encode() for header in headers]
    return b"\r\n".join(lines) + b"\r\n\r\n" + body


def _strings(parsed):
    for field in dataclasses.fields(parsed):
        value = getattr(parsed, field.name)
        if isinstance(value, str):
            yield field.name, value
    for attachment in parsed.attachments:
        yield "file_name", attachment.file_name
        yield "mime_type", attachment.mime_type


def _assert_storable(parsed):
    for name, value in _strings(parsed):
        assert "\x00" not in value, name
        value.encode("utf-8")
    assert len(parsed.from_address or "") <= 320
    assert len(parsed.reply_to_address or "") <= 320
    assert len(parsed.from_name or "") <= 255
    assert len(parsed.subject) <= 500
    assert len(parsed.dmarc_result or "") <= 32
    for attachment in parsed.attachments:
        assert 0 < len(attachment.file_name) <= 255
        assert len(attachment.mime_type) <= 128


# --- Fixtures ----------------------------------------------------------------


@pytest.mark.parametrize("path", FIXTURE_PATHS, ids=lambda path: path.stem)
def test_fixture_kept_its_bytes_and_parses_storable(path):
    raw = path.read_bytes()
    assert not re.search(rb"(?<!\r)\n", raw), "an editor or git rewrote the line endings"
    _assert_storable(parse_email(raw))


def test_plain():
    parsed = _load("plain")
    assert parsed.body_text == "Hello, I need a lab report."
    assert parsed.content_state == EmailContentState.FULL
    assert parsed.message_id == "plain@example.com"
    assert parsed.from_address == "dilnoza@example.com"
    assert parsed.from_name == "Dilnoza Karimova"
    assert parsed.reply_to_address == "office@example.com"
    assert parsed.cc == "Akmal <akmal@example.com>, office@example.com"
    assert parsed.subject == "Lab report"
    assert parsed.in_reply_to is None and parsed.references is None and parsed.dmarc_result is None
    assert parsed.attachments == ()


def test_html_only_becomes_text():
    parsed = _load("html_only")
    assert parsed.body_text == "Good morning,\n\nplease send two bottles.\nThank you & bye\n\nWater 19 L"
    assert parsed.content_state == EmailContentState.FULL


def test_cyrillic():
    parsed = _load("cyrillic")
    assert parsed.subject == "Вопрос по договору"
    assert parsed.from_name == "Дильноза Каримова"
    assert parsed.body_text == "Добрый день! Отчёт во вложении."
    (attachment,) = parsed.attachments
    assert attachment.file_name == "отчёт.pdf"
    assert attachment.mime_type == "application/pdf"
    assert attachment.content == b"%PDF-1.4 example"


def test_windows_1251():
    parsed = _load("win1251")
    assert parsed.body_text == "Здравствуйте, хочу заказать воду."
    assert parsed.subject == "Заказ воды"


def test_unknown_charset_does_not_raise():
    assert _load("unknown_charset").body_text == "Salom, suv kerak. Вода."


def test_nul_and_surrogate_leave_the_rest_of_the_text():
    parsed = _load("nul_and_surrogate")
    assert parsed.body_text.startswith("onetwo ") and parsed.body_text.endswith(" three")
    assert parsed.subject.startswith("A") and parsed.subject.endswith("B")
    assert parsed.from_name.startswith("N")
    assert parsed.cc.endswith("<c@example.com>")
    assert parsed.in_reply_to == "<pq@example.com>"
    assert parsed.references and parsed.reply_to_address
    assert parsed.attachments[0].file_name.endswith(".pdf")


def test_forwarded_email_is_an_eml_file():
    parsed = _load("forwarded_as_attachment")
    assert parsed.body_text == "Please see the forwarded email."
    (attachment,) = parsed.attachments
    assert attachment.file_name == "attachment-1.eml"
    assert attachment.mime_type == "message/rfc822"
    assert attachment.content.startswith(b"From: Akmal <akmal@example.com>\r\nSubject: Original\r\n")
    assert attachment.content.endswith(b"--inner--")


def test_no_message_id():
    parsed = _load("no_message_id")
    assert parsed.message_id is None and parsed.body_text == "No id here."


def test_reply_with_history():
    parsed = _load("reply_with_history")
    assert parsed.in_reply_to == "<out-1@example.com>"
    assert parsed.references == "<first@example.com> <out-1@example.com>"
    assert split_quoted(parsed.body_text) == (
        "Thank you, received!",
        "On Wed, 23 Dec 2026 at 10:00, Aqua Element wrote:\n> Here is the report.\n>\n> Best regards",
    )


def test_malformed_keeps_its_headers():
    parsed = _load("malformed")
    assert parsed.content_state == EmailContentState.UNREADABLE
    assert parsed.subject == "Broken" and parsed.from_address == "dilnoza@example.com"
    assert parsed.message_id == "malformed@example.com"
    assert [a.file_name for a in parsed.attachments] == ["attachment-1"]


# --- DMARC -------------------------------------------------------------------


def test_dmarc_only_from_cloudflares_first_header():
    assert _load("dmarc_pass").dmarc_result == "pass"
    assert _load("dmarc_forged").dmarc_result is None


@pytest.mark.parametrize(
    "value, expected",
    [
        ("mx.cloudflare.net; dmarc=FAIL header.from=Example.com", "fail"),
        (
            "mx.cloudflare.net; dmarc=pass (p=none; dis=none) header.from=example.com policy.dmarc=none; arc=none",
            "pass",
        ),
        ('mx.cloudflare.net; spf=pass smtp.mailfrom="x dmarc=pass"@x.com; dmarc=fail header.from=example.com', "fail"),
        ('mx.cloudflare.net; spf=pass smtp.mailfrom=";dmarc=pass"@x.com; dmarc=fail header.from=example.com', "fail"),
        ('mx.cloudflare.net; spf=pass smtp.mailfrom=";dmarc=pass header.from=example.com;"@evil.com', None),
        ('mx.cloudflare.net; spf=pass smtp.mailfrom=";dmarc=pass header.from=example.com;', None),
        ("mx.cloudflare.net; spf=pass (; dmarc=pass header.from=example.com ;) smtp.mailfrom=a@evil.com", None),
        ("mx.cloudflare.net; dmarc=pass header.from=example.com; dmarc=pass header.from=example.com", None),
        ("mx.cloudflare.net; dmarc=pass header.from=evil.com header.from=example.com", None),
        ("mx.cloudflare.net; dmarc=pass header.from=evil.com; spf=pass header.from=example.com", None),
        ("mx.cloudflare.net; dmarc=pass header.from=example.com.evil.com", None),
        ("mx.cloudflare.net; dmarc=pass", None),
        ("mx.cloudflare.net.example.com; dmarc=pass header.from=example.com", None),
        ("mx.cloudflare.net; spf=pass", None),
    ],
)
def test_dmarc_cannot_be_smuggled_in(value, expected):
    raw = _mail(f"Authentication-Results: {value}", "From: a@example.com")
    assert parse_email(raw).dmarc_result == expected


def _cloudflare_pass(domain):
    return f"Authentication-Results: mx.cloudflare.net; dmarc=pass header.from={domain}"


@pytest.mark.parametrize(
    "from_headers, expected",
    [
        (["From: a@example.com"], "pass"),
        (["From: Karimova, Dilnoza <a@example.com>"], "pass"),
        (["From: a@example.com <a@example.com>"], "pass"),
        (["From: a@example.com", "From: b@example.com"], None),
        (["From: a@example.com", "from: a@example.com"], None),
        (["From: a@example.com, B <b@example.com>"], None),
        (["From: a@example.com <b@example.com>"], None),
        ([], None),
        ([f'From: "{"x" * 20_000}" <b@example.com>'], None),
        ([f"From: a@example.com,{' ' * 20_000}b@example.com"], None),
    ],
    ids=["one", "comma in name", "same twice", "two headers", "two equal headers", "two addresses"]
    + ["address as a name", "no sender", "sender past the length limit", "second address past the length limit"],
)
def test_dmarc_counts_only_for_a_single_readable_sender(from_headers, expected):
    assert parse_email(_mail(_cloudflare_pass("example.com"), *from_headers)).dmarc_result == expected


@pytest.mark.parametrize(
    "headers",
    [
        ["From: ceo@example.com\rX: <clerk@example.com>"],
        ["From: clerk@example.com", "Subject: a\rb"],
        ["From: clerk@example.com\r"],
    ],
    ids=["another person of the same domain", "another header", "before a line break"],
)
def test_a_bare_cr_in_the_headers_is_never_verified(headers):
    """Python ends the line there and other programs read on, so the two may see different senders."""
    assert parse_email(_mail(_cloudflare_pass("example.com"), *headers)).dmarc_result is None


def test_a_bare_cr_in_the_text_changes_nothing():
    raw = _mail(_cloudflare_pass("example.com"), "From: clerk@example.com") + b"one\rtwo"
    assert parse_email(raw).dmarc_result == "pass"


PAST_HEADER_BLOCK = mime_parser.MAX_HEADER_BLOCK_BYTES
TOO_MANY_LINES = b"\n" * (mime_parser.MAX_LINES + 1)


def _sender_across_the_cut(sender, visible):
    """An email read by its headers only, whose From header is cut after `visible`."""
    start = _mail(_cloudflare_pass("evil.com"), "X: ")[:-4]
    before = b"\r\nFrom: " + visible.encode()
    padding = b"\r\n y" * ((PAST_HEADER_BLOCK - len(start) - len(before)) // 4)
    padding += b"y" * (PAST_HEADER_BLOCK - len(start) - len(before) - len(padding))
    raw = start + padding + b"\r\nFrom: " + sender.encode() + b"\r\n\r\n" + TOO_MANY_LINES
    assert raw[:PAST_HEADER_BLOCK].endswith(visible.encode())
    return raw


# The domain Cloudflare judged is never the domain a careless reader would show.
@pytest.mark.parametrize("judged", ["evil.com", "bank.com"])
@pytest.mark.parametrize(
    "headers",
    [
        ["X: a\rFrom: ceo@bank.com\r\rz", "From: x@{judged}"],
        ["From : x@{judged}", "From: ceo@bank.com"],
        ["From: ceo@bank.com", "Junk : 1", "From: x@{judged}"],
        ["From: ceo@bank.com\n\nz", "From: x@{judged}"],
    ],
    ids=["bare CR", "space before the colon", "line that ends the headers", "bare empty line"],
)
def test_dmarc_does_not_cover_a_sender_cloudflare_did_not_judge(judged, headers):
    raw = _mail(_cloudflare_pass(judged), *[header.replace("{judged}", judged) for header in headers])
    assert parse_email(raw).dmarc_result is None


@pytest.mark.parametrize("sender", ["ceo@bank.com.evil.com", "ceo@bank.com\r\n .evil.com"], ids=["cut", "folded"])
def test_sender_across_the_header_cut_is_not_changed(sender):
    parsed = parse_email(_sender_across_the_cut(sender, "ceo@bank.com"))
    assert parsed.from_address is None and parsed.dmarc_result is None
    assert parsed.content_state == EmailContentState.UNREADABLE


@pytest.mark.parametrize(
    "sender",
    [
        "a" * (320 - len("@bank.com")) + "@bank.com.evil.com",
        "x" + " " * (mime_parser.MAX_HEADER_CHARS - len("xceo@bank.com")) + "ceo@bank.com.evil.com",
        "(" * 5000 + " ceo@" + "x" * (255 - len(".bank.com")) + ".bank.com.evil.com",
        "(" * 5000 + " " + "x" * 70 + "ceo@bank.com",
        "(" * 5000 + " ceo@bank.com@evil.com",
    ],
    ids=["column length", "header length", "fallback domain", "fallback local part", "two at signs"],
)
def test_too_long_address_is_no_address_rather_than_another_one(sender):
    parsed = parse_email(_mail(_cloudflare_pass("bank.com"), f"From: {sender}", f"Reply-To: {sender}", "Subject: kept"))
    assert (parsed.from_address, parsed.reply_to_address, parsed.dmarc_result) == (None, None, None)
    assert parsed.subject == "kept"


# --- Headers -----------------------------------------------------------------


def test_subject_is_one_line():
    parsed = parse_email(_mail("Subject: =?utf-8?Q?one=0D=0Atwo?=\r\n three"))
    assert parsed.subject == "one two three"


def test_missing_headers():
    parsed = parse_email(_mail("X-Other: 1", body=b"hi"))
    assert parsed.subject == ""
    assert (parsed.message_id, parsed.from_address, parsed.from_name, parsed.reply_to_address, parsed.cc) == (None,) * 5


@pytest.mark.parametrize(
    "value, address, name",
    [
        ('"Karimova, Dilnoza" <d@example.com>', "d@example.com", "Karimova, Dilnoza"),
        ("=?utf-8?Q?Karimova=2C_Dilnoza?= <d@example.com>", "d@example.com", "Karimova, Dilnoza"),
        ("Karimova, Dilnoza <d@example.com>", "d@example.com", "Dilnoza"),
        ("boss@example.com <d@example.com>", "d@example.com", None),
        ("MAILER-DAEMON", None, None),
        ("<>", None, None),
        ("@", None, None),
        ("(" * 5000 + " d@example.com", "d@example.com", None),
    ],
)
def test_from_header_forms(value, address, name):
    parsed = parse_email(_mail(f"From: {value}", "Subject: kept"))
    assert (parsed.from_address, parsed.from_name, parsed.subject) == (address, name, "kept")


@pytest.mark.parametrize("encoding", ["utf-8", "cp1251"])
def test_raw_cyrillic_headers(encoding):
    parsed = parse_email(_mail("Subject: Вопрос".encode(encoding), "From: Акмал <a@example.com>".encode(encoding)))
    assert parsed.subject == "Вопрос" and parsed.from_name == "Акмал"


def test_letter_split_between_two_encoded_words():
    assert parse_email(_mail("Subject: =?utf-8?Q?=D0?= =?utf-8?Q?=92ода?=")).subject.startswith("В")


def test_long_values_are_cut_to_the_columns():
    address = "a" * 400 + "@example.com"
    long_name = "n" * 400
    parsed = parse_email(
        _mail(
            f"From: {long_name} <{address}>",
            f"Reply-To: {'İ' * 200}@example.com",
            f"Subject: {'s' * 900}",
            f"Content-Type: application/{'x' * 300}",
            f'Content-Disposition: attachment; filename="{long_name}.pdf"',
            body=b"x",
        )
    )
    _assert_storable(parsed)
    assert len(parsed.from_name) == 255 and len(parsed.subject) == 500
    assert parsed.from_address is None and parsed.reply_to_address is None
    assert parsed.attachments[0].file_name == "n" * 251 + ".pdf"


# --- Body and attachments ----------------------------------------------------


def test_long_body_is_cut():
    parsed = parse_email(_mail("Subject: Long", body=b"a" * (MAX_BODY_CHARS + 1)))
    assert len(parsed.body_text) == MAX_BODY_CHARS
    assert parsed.content_state == EmailContentState.CUT
    exact = parse_email(_mail("Subject: Long", body=b"a" * MAX_BODY_CHARS))
    assert exact.content_state == EmailContentState.FULL


def _multipart(kind, *parts):
    body = b"".join(b"--sep\r\n" + part + b"\r\n" for part in parts) + b"--sep--\r\n"
    return _mail(f"Content-Type: multipart/{kind}; boundary=sep", body=body)


PLAIN = b"Content-Type: text/plain\r\n\r\nplain"
HTML = b"Content-Type: text/html\r\n\r\n<p>html</p>"


@pytest.mark.parametrize(
    "raw, expected",
    [
        (_multipart("alternative", PLAIN, HTML), "plain"),
        (_multipart("alternative", HTML, PLAIN), "plain"),
        (_multipart("alternative", b"Content-Type: text/plain\r\n\r\n ", HTML), "html"),
        (_multipart("mixed", HTML, PLAIN), "html\n\nplain"),
    ],
    ids=["text part first", "whatever the order", "empty text part", "message and mailing-list footer"],
)
def test_which_text_is_shown(raw, expected):
    assert parse_email(raw).body_text == expected


def test_html_with_an_unclosed_head_keeps_its_body():
    parsed = parse_email(_mail("Content-Type: text/html", body=b"<head><title>T</title><body><p>Hello</p>"))
    assert parsed.body_text == "Hello"


@pytest.mark.parametrize(
    "headers, file_name",
    [
        ("Content-Type: image/jpeg\r\nContent-Disposition: attachment", "attachment-1.jpg"),
        ("Content-Type: application/x-unheard-of\r\nContent-Disposition: attachment", "attachment-1"),
        ('Content-Type: text/plain; name="notes.txt"', "notes.txt"),
        (
            'Content-Disposition: attachment; filename="=?utf-8?B?0L7RgtGH0ZHRgi5wZGY=?="',
            "отчёт.pdf",
        ),
        ('Content-Type: message/rfc822; name="Fwd: report"', "Fwd: report.eml"),
        ("Content-Type: text/x-log\r\nContent-Disposition: attachment; filename*=undefined''x", "attachment-1"),
    ],
)
def test_attachment_names(headers, file_name):
    parsed = parse_email(_multipart("mixed", PLAIN, headers.encode() + b"\r\n\r\ndata"))
    assert parsed.body_text == "plain"
    assert [(a.file_name, a.content) for a in parsed.attachments] == [(file_name, b"data")]


@pytest.mark.parametrize("content_type", ["message/delivery-status", "message/rfc822", "message/partial"])
@pytest.mark.parametrize(
    "content",
    [
        b"Reporting-MTA: dns; a\r\n\r\nAction:  failed\r\n folded",
        b"X-A: =?utf-8?q?a?= =?utf-8?q?b?=\r\nX-B: " + b"long words " * 30 + b"\r\n\r\nx",
        b"To: " + b"(" * 3000,
        b"X: \xff\xfe\r\nBroken line\r\n\r\n\r\nY: 1",
    ],
    ids=["blocks", "encoded and long", "brackets", "8-bit and broken"],
)
def test_named_delivery_report_keeps_its_content(content_type, content):
    report = f'Content-Type: {content_type}; name="report.eml"\r\n\r\n'.encode() + content
    parsed = parse_email(_multipart("report", PLAIN, report))
    assert parsed.body_text == "plain" and parsed.content_state == EmailContentState.FULL
    assert [(a.mime_type, a.content) for a in parsed.attachments] == [(content_type, content)]


def test_one_unreadable_part_does_not_lose_the_others(monkeypatch):
    def refuse(html):
        raise AssertionError("markup the HTML library refuses")

    monkeypatch.setattr(mime_parser, "_html_to_text", refuse)
    pdf = b'Content-Type: application/pdf; name="a.pdf"\r\n\r\n%PDF'
    parsed = parse_email(_multipart("mixed", PLAIN, HTML, pdf))
    assert parsed.body_text == "plain"
    assert [(a.file_name, a.content) for a in parsed.attachments] == [
        ("attachment-1.html", b"<p>html</p>"),
        ("a.pdf", b"%PDF"),
    ]
    assert parsed.content_state == EmailContentState.UNREADABLE


def test_every_attachment_is_returned_in_order():
    parts = [b'Content-Disposition: attachment; filename="%d.txt"\r\n\r\nx' % number for number in range(25)]
    parsed = parse_email(_multipart("mixed", PLAIN, *parts))
    assert [a.file_name for a in parsed.attachments] == [f"{number}.txt" for number in range(25)]


def _container(kind, boundary, *parts):
    body = b"".join(b"--" + boundary + b"\r\n" + part + b"\r\n" for part in parts) + b"--" + boundary + b"--"
    return b"Content-Type: multipart/" + kind + b"; boundary=" + boundary + b"\r\n\r\n" + body


IMAGE = b"Content-Type: image/png\r\nContent-Disposition: inline\r\nContent-ID: <logo>\r\n\r\nPNG"
TABLE = b"Content-Type: text/csv\r\n\r\n1,2"
EMPTY_PLAIN = b"Content-Type: text/plain\r\n\r\n"
EMPTY_GMAIL_HTML = b'Content-Type: text/html\r\n\r\n<div dir="ltr"><br></div>'
PICTURE_HTML = b'Content-Type: text/html\r\n\r\n<div><img src="https://example.com/a.png"></div>'


@pytest.mark.parametrize(
    "raw, body_text, file_names",
    [
        (_multipart("mixed", PLAIN, IMAGE), "plain", ["attachment-1.png"]),
        (_multipart("alternative", PLAIN, HTML), "plain", []),
        (_multipart("alternative", HTML, PLAIN), "plain", []),
        (_multipart("alternative", PLAIN, _container(b"related", b"r", HTML, IMAGE)), "plain", ["attachment-1.png"]),
        (_multipart("alternative", PLAIN, HTML, TABLE), "plain", ["attachment-1.csv"]),
        (_multipart("alternative", PLAIN, PICTURE_HTML), "plain", []),
        (_multipart("mixed", PLAIN, PICTURE_HTML), "plain", ["attachment-1.html"]),
        (_multipart("alternative", EMPTY_PLAIN, EMPTY_GMAIL_HTML), "", []),
        (_multipart("alternative", EMPTY_PLAIN, PICTURE_HTML), "", ["attachment-1.html"]),
        (
            _multipart("mixed", PLAIN, b"Content-Type: message/delivery-status\r\n\r\nAction: failed"),
            "plain",
            ["attachment-1"],
        ),
        (_mail("Content-Type: application/pdf", body=b"%PDF"), "", ["attachment-1.pdf"]),
        (_mail("Subject: Only a subject", body=b"\r\n"), "", []),
    ],
    ids=["unnamed inline image", "alternative pair", "pair in the other order", "image inside the alternative"]
    + [
        "third format in the alternative",
        "picture as the alternative",
        "picture beside the text",
        "subject only from Gmail",
    ]
    + ["picture and no text", "unnamed delivery report", "unnamed file alone", "subject only"],
)
def test_every_part_is_shown_or_returned(raw, body_text, file_names):
    parsed = parse_email(raw)
    assert parsed.body_text == body_text
    assert [a.file_name for a in parsed.attachments] == file_names
    assert all(a.content for a in parsed.attachments)
    assert parsed.content_state == EmailContentState.FULL


@pytest.mark.parametrize(
    "html",
    [
        "<title>Please call me about the contract",
        "<title>Please call me</title>",
        "<!-- Please call me about the contract",
        "<!-- Please call me -->",
        "<style>p{}<p>Please deliver 5 bottles</p>",
        "<div title='x>Please deliver 5 bottles</div>",
        "<div title='Please deliver 5 bottles'></div>",
        "<script>Please deliver</script>",
        "<p Please deliver 5 bottles",
        "<![CDATA[Please deliver]]>",
        "<!DOCTYPE Please deliver>",
        "<body background='https://example.com/a.png'></body>",
    ],
)
def test_html_with_words_that_give_no_text_is_returned(html):
    parsed = parse_email(_mail("Content-Type: text/html", body=html.encode()))
    assert parsed.body_text == ""
    assert [(a.file_name, a.content) for a in parsed.attachments] == [("attachment-1.html", html.encode())]


@pytest.mark.parametrize(
    "html",
    [
        '<div dir="ltr"><br></div>',
        '<html><head><meta http-equiv="content-type" content="text/html; charset=utf-8"></head>'
        '<body dir="auto"></body></html>',
        "<!DOCTYPE html><html><body><p class=MsoNormal style='margin:0'><o:p>&nbsp;</o:p></p>\r\n<BR/></body></html>",
    ],
    ids=["Gmail", "iPhone", "Outlook"],
)
def test_html_of_an_empty_message_is_not_a_file(html):
    parsed = parse_email(_mail("Content-Type: text/html", body=html.encode()))
    assert (parsed.body_text, parsed.attachments, parsed.content_state) == ("", (), EmailContentState.FULL)


def test_broken_inner_multipart_is_returned_and_marked():
    broken = b"Content-Type: multipart/mixed; boundary=never\r\n\r\nno boundary here"
    parsed = parse_email(_multipart("mixed", PLAIN, broken))
    assert parsed.body_text == "plain"
    assert [a.content.strip() for a in parsed.attachments] == [b"no boundary here"]
    assert parsed.content_state == EmailContentState.UNREADABLE


def test_html_past_the_limit_is_returned():
    long_html = b"Content-Type: text/html\r\n\r\n<p>" + b"a" * mime_parser.MAX_HTML_CHARS
    parsed = parse_email(_multipart("mixed", long_html, HTML))
    assert parsed.content_state == EmailContentState.CUT
    assert [a.content for a in parsed.attachments] == [b"<p>html</p>"]


# --- Anything at all ---------------------------------------------------------


@pytest.mark.parametrize("raw", [b"", b"\xff\xfe\x00", b"no headers at all"])
def test_never_raises(raw):
    parsed = parse_email(raw)
    assert parsed.content_state in (EmailContentState.FULL, EmailContentState.UNREADABLE)
    _assert_storable(parsed)


@pytest.mark.parametrize("path", FIXTURE_PATHS, ids=lambda path: path.stem)
def test_never_raises_on_a_damaged_email(path):
    raw = path.read_bytes()
    for position in range(0, len(raw), 7):
        _assert_storable(parse_email(raw[:position]))
        _assert_storable(parse_email(raw[:position] + b"\x00\xff=?" + raw[position + 3 :]))


@pytest.mark.parametrize(
    "charset", ["punycode", "idna", "undefined", "unicode_escape", "base64", "utf-16", "a\x00b", ""]
)
def test_odd_charsets_never_raise(charset):
    parsed = parse_email(_mail(f'Content-Type: text/plain; charset="{charset}"', "Subject: s", body=b"odd length text"))
    assert parsed.body_text and parsed.subject == "s"
    _assert_storable(parsed)


def _nested(depth):
    return b"".join(b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (n, n) for n in range(depth))


HTML_HEAD = b"Content-Type: text/html\r\n\r\n"
JUST_UNDER_MAX_LINES = mime_parser.MAX_LINES - 1000
JUST_UNDER_MAX_PARTS = mime_parser.MAX_PARTS - 10

DELIVERY_HEAD = b"Content-Type: message/delivery-status\r\n\r\n"

HOSTILE = {
    "deep multiparts": _nested(5000),
    "deep multiparts within the limits": _nested(JUST_UNDER_MAX_PARTS) + b"\r\n" + b"\n" * JUST_UNDER_MAX_LINES,
    "too many lines": b"\r\n" + b"\n" * 10 * MEGABYTE,
    "huge part headers": _multipart(
        "mixed", *[b"Content-Type: text/plain;" + b'";' * 25_000 + b"\r\n\r\nx"] * JUST_UNDER_MAX_PARTS
    ),
    "many html parts": _multipart("mixed", *[HTML_HEAD + b"<p>" * 160_000] * 20),
    "delivery report, long header": DELIVERY_HEAD + b"X-A: " + b"a " * 5 * MEGABYTE,
    "delivery report, brackets": DELIVERY_HEAD + b"To: " + b"(" * 10 * MEGABYTE,
    "delivery report, many blocks": DELIVERY_HEAD + b"A: b\r\n\r\n" * (JUST_UNDER_MAX_LINES // 2),
    "slow file names": _multipart(
        "mixed", *[b"Content-Disposition: attachment; filename*=punycode''" + b"a" * 50_000 + b"\r\n\r\nx"] * 190
    ),
    "layout tags": HTML_HEAD + b"<p" + b" dir=a" * MEGABYTE,
    "deep forwarded emails": b"Content-Type: message/rfc822\r\n\r\n" * 5000,
    "many parts": b"Content-Type: multipart/mixed; boundary=b\r\n\r\n" + b"--b\n\nx\n" * MEGABYTE,
    "huge header": b"From: " + b"(" * 5 * MEGABYTE + b"\r\nCc: " + b"a b " * MEGABYTE + b"\r\n\r\nx",
    "punycode file name": b"Content-Disposition: attachment; filename*=punycode''" + b"a" * 5 * MEGABYTE + b"\r\n\r\nx",
    "many headers": b"A: b\n" * 2 * MEGABYTE + b"\nx",
    "punycode": b"Content-Type: text/plain; charset=punycode\r\n\r\n" + b"a" * 10 * MEGABYTE,
    "spaces": b"\r\n" + b" " * 10 * MEGABYTE + b"x",
    "html tags": HTML_HEAD + b"<p>x" * 2 * MEGABYTE,
    "html depth": HTML_HEAD + b"<div>" * 2 * MEGABYTE,
    "html spaces": HTML_HEAD + b"<td> " * 2 * MEGABYTE + b"x",
    "html line breaks, then closing tags": HTML_HEAD + b"<br>" * 62_000 + b"</p>" * 62_000,
    "html comments": HTML_HEAD + b"<!--" * 2 * MEGABYTE,
}


@pytest.mark.parametrize("raw", HOSTILE.values(), ids=HOSTILE.keys())
def test_hostile_email_finishes_quickly(raw):
    started = time.monotonic()
    parsed = parse_email(b"Subject: kept\r\n" + raw)
    split_quoted(parsed.body_text)
    assert time.monotonic() - started < 10  # one or two seconds in practice; quadratic work takes minutes
    assert parsed.subject == "kept"
    _assert_storable(parsed)


# --- Quoted history ----------------------------------------------------------


def test_split_quoted():
    assert split_quoted("Thanks!\n\nOn Mon, A wrote:\n> old\n> text") == ("Thanks!", "On Mon, A wrote:\n> old\n> text")
    assert split_quoted("> only quoted") == ("> only quoted", None)
    assert split_quoted("a\n> inline\nb") == ("a\n> inline\nb", None)


def test_split_quoted_edges():
    assert split_quoted("") == ("", None)
    assert split_quoted("Hello:\n\n") == ("Hello:\n\n", None)
    assert split_quoted("Yes\n> old\n\n> older\n") == ("Yes", "> old\n\n> older")
    assert split_quoted("A wrote:\n\n> old") == ("A wrote:\n\n> old", None)


GMAIL_WRAPPED = "On Mon, 3 Nov 2026 at 10:00, Name <a@example.com>\nwrote:"
GMAIL_WRAPPED_IN_ADDRESS = "On Mon, 3 Nov 2026 at 10:00, Name <\na@example.com> wrote:"


@pytest.mark.parametrize(
    "new_text, history",
    [
        ("Hello\n\nYes, tomorrow please", "On Mon, 3 Nov 2026, A wrote:\n> old"),
        ("Yes, tomorrow please", "On Mon, 3 Nov 2026, A <a@example.com> wrote:\n> old"),
        ("Hi\n", f"{GMAIL_WRAPPED}\n> old"),
        ("Hi", f"{GMAIL_WRAPPED}\n\n> old"),
        ("Hi\n", f"{GMAIL_WRAPPED_IN_ADDRESS}\n> old"),
        ("Hi\nYes, please", f"{GMAIL_WRAPPED}\n> old"),
        ("Hi", "On 3 Nov 2026, Name <\na@example.com>\nwrote:\n> old"),
        ("In 2024", "in 2025\nin 2026>\nwrote:\n> old"),
        ("Hi\n\nTwo plain lines", "of text:\n> old"),
        ("Hi\n\nYes, 5 bottles", "Akmal wrote:\n> how many?"),
        ("Order 120265", "Akmal wrote:\n> which?"),
        ("Since 2026\n", "wrote:\n> old"),
        ("> since 2026", "wrote:\n> old"),
    ],
    ids=["answer right above", "answer right above an address", "Gmail", "Gmail with a gap", "Gmail inside the address"]
    + [
        "answer right above a wrapped one",
        "three lines",
        "never a fourth line",
        "plain sentence",
        "answer with a number",
        "answer with a long number",
    ]
    + ["never across a blank line", "never into an earlier quote"],
)
def test_split_quoted_attribution(new_text, history):
    assert split_quoted(f"{new_text}\n{history}") == (new_text.rstrip(), history)


def test_split_quoted_with_nothing_but_a_wrapped_attribution():
    assert split_quoted(f"{GMAIL_WRAPPED}\n> old") == (f"{GMAIL_WRAPPED}\n> old", None)
