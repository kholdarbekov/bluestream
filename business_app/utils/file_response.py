"""How a file from somebody else is handed to a browser: what may open in the page, and the headers that go with it."""

import re
from typing import Optional
from urllib.parse import quote

from flask import Response
from werkzeug.http import dump_options_header

# What a browser may open from our own address: these image types, and any one video or audio type. The type is the
# sender's word, so everything else is only downloaded: an SVG or an HTML page would run its script as the admin who
# opened it. The whole value must match, because a browser reads "video/mp4, text/html" as its last type.
_INLINE_TYPE = re.compile(r"image/(?:jpeg|png|gif|webp)|(?:video|audio)/[a-z0-9][a-z0-9.+-]*")
_DOWNLOAD_TYPE = "application/octet-stream"
# Gunicorn refuses a header that holds one of these.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _media_type(mime: Optional[str]) -> str:
    return (mime or "").split(";")[0].strip().lower()


def opens_inline(mime: Optional[str]) -> bool:
    return _INLINE_TYPE.fullmatch(_media_type(mime)) is not None


def safe_file_response(body, *, mime: Optional[str], filename: str, content_length: Optional[int] = None) -> Response:
    inline = opens_inline(mime)
    response = Response(body, mimetype=_media_type(mime) if inline else _DOWNLOAD_TYPE)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Disposition"] = _content_disposition_header(
        "inline" if inline else "attachment", filename
    )
    if content_length is not None:
        response.headers["Content-Length"] = str(content_length)
    return response


def _content_disposition_header(disposition: str, filename: str) -> str:
    """Build a `Content-Disposition` header that survives Werkzeug's
    `latin-1` header encoding even for a non-ASCII filename or one containing
    a double quote. Uses the RFC 5987 two-form `filename` / `filename*` pair,
    the same approach Werkzeug's own `send_file` uses."""
    filename = _CONTROL_CHARS.sub("_", filename)
    opts = {"filename": filename}
    try:
        filename.encode("ascii")
    except UnicodeEncodeError:
        opts = {
            "filename": filename.encode("ascii", "replace").decode(),
            "filename*": f"UTF-8''{quote(filename, safe='')}",
        }
    return dump_options_header(disposition, opts)
