"""Turning a backend refusal into words: detail copy and the backend's reason."""
from dataclasses import dataclass, field
from html import escape
from typing import Any, Mapping, Optional

from shared.api_errors import RAW_EXCEPTION_ERROR_TYPES
from staff_bot.i18n import i18n

# Backend sentences that say nothing a person can act on.
GENERIC_SERVER_MESSAGES = frozenset({"validation failed", "an unexpected error occurred"})
BACKEND_REASON_MAX_CHARS = 300
# What `{lines}` is filled with first, to see whether a copy has the slot (no translation contains it).
_LINES_SLOT = "\x00lines\x00"


@dataclass(frozen=True)
class DetailLines:
    """A ``details`` list rendered one line per item, into an ``ErrorDetailCopy``'s ``{lines}``, or under its copy
    on a new line when the copy has no ``{lines}`` (a code's plain sentence serves as the copy).

    ``field`` names the list in ``details``; each item is rendered with ``key``, ``placeholders`` mapping each
    ``{placeholder}`` of that copy to the item's field (as ``ErrorDetailCopy.placeholders`` does for ``details``).
    The lines are joined with newlines. An empty or missing list, or an item missing a field, means the copy does not
    apply."""

    field: str
    key: str
    placeholders: Mapping[str, str]


@dataclass(frozen=True)
class ErrorDetailCopy:
    """Copy for one error code that names the backend's numbers.

    ``placeholders`` maps each ``{placeholder}`` in ``key``'s copy to the
    ``details`` field the backend publishes for it. ``formats`` names how a
    value is rendered: ``"money"`` (``format_currency``) or ``"delivery_status"``
    (``format_delivery_status``); unnamed values are shown as-is. Used only when
    EVERY field is present, so an older backend that sends no details falls back
    to the plain key.

    ``when`` maps a ``details`` field to the value it must hold for this copy to
    apply, for one code whose sentence depends on what the backend names (a
    transfer refused for its full bottles or for its empties). A refusal that
    lacks the field, or holds another value, falls through to the next spec.

    ``lines`` renders a list the backend publishes (``DetailLines``) into the
    copy's ``{lines}``, or under a copy that has none.
    """

    key: str
    placeholders: Mapping[str, str]
    formats: Mapping[str, str] = field(default_factory=dict)
    when: Mapping[str, Any] = field(default_factory=dict)
    lines: Optional[DetailLines] = None


def _format_value(value: Any, fmt: Optional[str], language: str) -> str:
    # Imported here: formatters imports i18n, and this module is imported by
    # handlers/base.py at import time.
    from staff_bot.utils.formatters import format_currency, format_delivery_status

    if fmt == "money":
        return format_currency(value, language=language)
    if fmt == "delivery_status":
        return format_delivery_status(str(value), language)
    return str(value)


def _fill(
    placeholders: Mapping[str, str], source: Mapping, formats: Mapping[str, str], language: str, html: bool
) -> Optional[dict]:
    """``{placeholder: rendered value}`` from ``source``, or None when a field is missing."""
    values = {}
    for placeholder, source_field in placeholders.items():
        if source.get(source_field) is None:
            return None
        rendered = _format_value(source[source_field], formats.get(placeholder), language)
        values[placeholder] = escape(rendered, quote=False) if html else rendered
    return values


def _render_lines(spec: DetailLines, details: Mapping, language: str, html: bool) -> Optional[str]:
    items = details.get(spec.field)
    if not isinstance(items, list) or not items:
        return None
    rendered = []
    for item in items:
        values = _fill(spec.placeholders, item, {}, language, html) if isinstance(item, Mapping) else None
        if values is None:
            return None
        rendered.append(i18n.get(spec.key, language, **values))
    return "\n".join(rendered)


def render_detail_copy(spec: ErrorDetailCopy, details: Any, language: str, *, html: bool = False) -> Optional[str]:
    """``spec``'s copy filled from ``details``, or None when a field is missing."""
    if not isinstance(details, Mapping):
        return None
    if any(details.get(detail_field) != expected for detail_field, expected in spec.when.items()):
        return None
    values = _fill(spec.placeholders, details, spec.formats, language, html)
    if values is None:
        return None
    if spec.lines is None:
        return i18n.get(spec.key, language, **values)
    lines = _render_lines(spec.lines, details, language, html)
    if lines is None:
        return None
    # A copy with a `{lines}` slot places them; a copy without one (a code's plain sentence) has them under it.
    text = i18n.get(spec.key, language, **values, lines=_LINES_SLOT)
    if _LINES_SLOT in text:
        return text.replace(_LINES_SLOT, lines)
    return f"{text}\n{lines}"


def displayable_backend_reason(status_code: Any, error_type: Any, server_message: Any) -> Optional[str]:
    """The backend's own sentence, if it is one a person should read.

    Owner ruling 2026-09-24: when the bot has no translated copy for a refusal,
    show the backend's reason rather than a generic "check the data". Only 4xx
    business refusals qualify: 401 belongs to the session layer, 429 has its
    own copy, and a 5xx or a raw Python exception's ``str()`` is internals.
    """
    if not isinstance(server_message, str) or not isinstance(status_code, int):
        return None
    if not 400 <= status_code < 500 or status_code in (401, 429):
        return None
    if isinstance(error_type, str) and error_type in RAW_EXCEPTION_ERROR_TYPES:
        return None
    reason = " ".join(server_message.split())
    if not reason or reason.lower() in GENERIC_SERVER_MESSAGES:
        return None
    if len(reason) > BACKEND_REASON_MAX_CHARS:
        reason = reason[: BACKEND_REASON_MAX_CHARS - 1].rstrip() + "…"
    return reason


class GeocoderUnavailable(Exception):
    """The geocoder itself failed (5xx or transport) — not "no such address"."""

    def __init__(self, response):
        super().__init__(getattr(response, "error", "geocoder unavailable"))
        self.response = response


def geocoder_down(response) -> bool:
    status = getattr(response, "status_code", None)
    return not getattr(response, "success", False) and (status is None or (isinstance(status, int) and status >= 500))
