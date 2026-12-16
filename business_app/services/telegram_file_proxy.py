"""Stream a Telegram-hosted file on demand, by `file_id`.

We keep Telegram `file_id`s, never bytes: support attachments (customer bot) and visit photos
(staff bot, D27). A `file_id` works only through the bot that received it, so a proxy is built per
bot token. Telegram's `getFile` hands back a `file_path` that expires after roughly an hour, so
paths are cached in Redis just under that, under a per-caller namespace.

SECURITY: callers resolve the `file_id` from their own row, never from the request. Accepting a
caller-supplied file_id would turn a bot token into an open Telegram download proxy.
"""

import logging
import mimetypes
import os
import re
from typing import Optional
from urllib.parse import quote

import requests
from flask import Response, stream_with_context
from werkzeug.http import dump_options_header

from business_app import redis_client
from business_app.utils.exceptions import AttachmentUnavailableError
from business_app.utils.helpers import scrub_bot_token
from shared.settings import get_setting

logger = logging.getLogger(__name__)

# Telegram's own file_path lifetime is ~3600s; stay comfortably inside it.
FILE_PATH_TTL_SECONDS = 2700

# What a browser may open from our own address: these image types, and any one video or audio type. The type is the
# sender's word, so everything else is only downloaded: an SVG or an HTML page would run its script as the admin who
# opened it. The whole value must match, because a browser reads "video/mp4, text/html" as its last type.
_INLINE_TYPE = re.compile(r"image/(?:jpeg|png|gif|webp)|(?:video|audio)/[a-z0-9][a-z0-9.+-]*")
_DOWNLOAD_TYPE = "application/octet-stream"


class TelegramFileProxy:
    def __init__(self, token: Optional[str], *, cache_namespace: str):
        self._token = token
        self._cache_namespace = cache_namespace

    @property
    def _bot_token(self) -> str:
        if not self._token:
            raise AttachmentUnavailableError("Telegram bot token is not configured")
        return self._token

    def _scrub_token(self, text: str) -> str:
        """A `requests` connection/DNS/timeout error embeds the full request
        URL, which contains the bot token. Never let that reach a log line."""
        return scrub_bot_token(text, self._token)

    def resolve_file_path(self, file_id: str) -> str:
        cache_key = f"{self._cache_namespace}:tg_file_path:{file_id}"
        try:
            cached = redis_client.get(cache_key)
        except Exception as exc:
            logger.warning("Redis unavailable for Telegram file path cache: %s", exc)
            cached = None
        if cached:
            return cached.decode() if isinstance(cached, bytes) else cached

        # `params=` lets `requests` handle query-string encoding, so a file_id
        # containing `&`/`#`/etc. can never split the query string.
        url = f"https://api.telegram.org/bot{self._bot_token}/getFile"
        try:
            response = requests.get(
                url, params={"file_id": file_id}, timeout=get_setting("TELEGRAM_API_TIMEOUT_SECONDS")
            )
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise AttachmentUnavailableError(f"Telegram getFile failed: {self._scrub_token(str(exc))}")

        if not body.get("ok"):
            # A file id from another bot, or one Telegram has forgotten, lands here.
            raise AttachmentUnavailableError(body.get("description") or "Telegram rejected the file id")

        file_path = body["result"]["file_path"]
        try:
            redis_client.setex(cache_key, FILE_PATH_TTL_SECONDS, file_path)
        except Exception as exc:
            logger.warning("Could not cache Telegram file path: %s", exc)
        return file_path

    def stream(self, file_id: str, *, mime: Optional[str] = None, filename: Optional[str] = None) -> Response:
        file_path = self.resolve_file_path(file_id)
        download_url = f"https://api.telegram.org/file/bot{self._bot_token}/{file_path}"

        try:
            upstream = requests.get(
                download_url, stream=True, timeout=get_setting("TELEGRAM_FILE_DOWNLOAD_TIMEOUT_SECONDS")
            )
        except requests.RequestException as exc:
            raise AttachmentUnavailableError(f"Telegram download failed: {self._scrub_token(str(exc))}")
        if upstream.status_code >= 400:
            raise AttachmentUnavailableError(f"Telegram download returned {upstream.status_code}")

        declared = (mime or mimetypes.guess_type(file_path)[0] or "").split(";")[0].strip().lower()
        inline = _INLINE_TYPE.fullmatch(declared) is not None
        filename = filename or os.path.basename(file_path)
        disposition = "inline" if inline else "attachment"

        response = Response(
            stream_with_context(upstream.iter_content(chunk_size=8192)), mimetype=declared if inline else _DOWNLOAD_TYPE
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Disposition"] = self._content_disposition_header(disposition, filename)
        response.headers["Cache-Control"] = f"private, max-age={get_setting('ATTACHMENT_BROWSER_CACHE_SECONDS')}"
        content_length = upstream.headers.get("Content-Length")
        if content_length:
            response.headers["Content-Length"] = content_length
        # Without this, a client disconnect mid-stream abandons the generator
        # and the pooled upstream connection is only released at GC.
        response.call_on_close(upstream.close)
        return response

    @staticmethod
    def _content_disposition_header(disposition: str, filename: str) -> str:
        """Build a `Content-Disposition` header that survives Werkzeug's
        `latin-1` header encoding even for a non-ASCII filename or one containing
        a double quote. Uses the RFC 5987 two-form `filename` / `filename*` pair,
        the same approach Werkzeug's own `send_file` uses."""
        opts = {"filename": filename}
        try:
            filename.encode("ascii")
        except UnicodeEncodeError:
            opts = {
                "filename": filename.encode("ascii", "replace").decode(),
                "filename*": f"UTF-8''{quote(filename, safe='')}",
            }
        return dump_options_header(disposition, opts)
