"""The one rule for what a browser may open from our own address, and the filename header that goes with it."""

import pytest

from business_app.utils.file_response import opens_inline, safe_file_response


@pytest.mark.parametrize("mime", ["text/html", "image/svg+xml", "application/pdf", "image/png, text/html", None])
def test_downloads(app, mime):
    r = safe_file_response(b"x", mime=mime, filename="отчёт.pdf")

    assert not opens_inline(mime)
    assert r.headers["Content-Disposition"].startswith("attachment") and r.mimetype == "application/octet-stream"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    r.headers["Content-Disposition"].encode("latin-1")  # gunicorn refuses anything else


def test_png_opens_inline(app):
    r = safe_file_response(b"x", mime=" IMAGE/PNG; name=a.png", filename="a.png", content_length=1)

    assert opens_inline("image/png")
    assert r.mimetype == "image/png"
    assert r.headers["Content-Disposition"] == "inline; filename=a.png"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Content-Length"] == "1"


def test_control_characters_in_a_name_never_reach_the_header(app):
    r = safe_file_response(b"x", mime="application/pdf", filename="a\r\nb\x01c\x7f.pdf")

    assert r.headers["Content-Disposition"] == "attachment; filename=a__b_c_.pdf"
