"""Raw email bytes to a ParsedEmail: pure, never raises, and every string fits a Postgres text column.

The bytes come from anyone on the internet, so every step is bounded: work that grows with the square of the input
would hold a web worker for minutes.
"""

from __future__ import annotations

import codecs
import itertools
import mimetypes
import os
import re
from dataclasses import dataclass
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesHeaderParser, BytesParser
from email.policy import EmailPolicy
from email.utils import getaddresses
from functools import cached_property
from html.parser import HTMLParser
from typing import Callable, Iterator, List, Optional, Tuple, TypeVar

from shared.enums import EmailContentState

MAX_BODY_CHARS = 100_000

# Column sizes in business_app/models/email_inbox.py.
MAX_ADDRESS_CHARS = 320
MAX_NAME_CHARS = 255
MAX_SUBJECT_CHARS = 500
MAX_FILE_NAME_CHARS = 255
MAX_MIME_TYPE_CHARS = 128

# Far above any real email of 10 MB; past them only the headers are read.
MAX_LINES = 500_000
MAX_PARTS = 200
MAX_HEADER_CHARS = 16_000
MAX_HEADER_BLOCK_BYTES = 256_000
MAX_HTML_CHARS = 500_000

MAX_ATTRIBUTION_LINES = 3

FORWARDED_EMAIL = "message/rfc822"

# Python's own codecs, never a real email charset. Decoding punycode takes quadratic time.
_PYTHON_ONLY_CODECS = {"punycode", "idna", "undefined", "unicode-escape", "raw-unicode-escape"}
# Only whole addresses, with a separator or nothing on each side.
_ADDRESS = re.compile(
    r"""(?<![^\s<>()\[\],;:"])[^\s<>()\[\],;:"@]{1,64}@[^\s<>()\[\],;:"@]{1,255}(?![^\s<>()\[\],;:"])"""
)
_FROM_LINE = re.compile(rb"(?:^|[\r\n])from[ \t]*:", re.IGNORECASE)
_YEAR_OR_ADDRESS = re.compile(r"@|(?<!\d)(?:19|20)\d\d(?!\d)")
_BLOCK_TAGS = {
    *("address", "article", "blockquote", "dd", "div", "dl", "dt", "footer", "h1", "h2", "h3", "h4", "h5", "h6"),
    *("header", "hr", "li", "ol", "p", "pre", "section", "table", "tr", "ul"),
}
_CELL_TAGS = {"td", "th"}
_HIDDEN_TAGS = {"script", "style", "title"}
# What mail programs write around an empty message: complete tags, and no attribute that could hold words or a link.
_EMPTY_LAYOUT = re.compile(
    r"""<!doctype\ html>
    | <meta\s+http-equiv="content-type"\s+content="text/html;\s*charset=[\w-]+"\s*/?>
    | </?(?:html|head|body|div|p|span|font|br|b|i|u|o:p)
      (?:\s+(?:dir|class|id|lang|style)=(?:"[^"<>]*"|'[^'<>]*'|[^\s"'<>]+))*\s*/?>
    | &nbsp;""",
    re.IGNORECASE | re.VERBOSE,
)

T = TypeVar("T")


@dataclass(frozen=True)
class ParsedAttachment:
    file_name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True)
class ParsedEmail:
    message_id: Optional[str]  # without <>
    from_address: Optional[str]  # lowercase
    from_name: Optional[str]
    reply_to_address: Optional[str]  # lowercase
    cc: Optional[str]
    subject: str  # one line
    in_reply_to: Optional[str]
    references: Optional[str]
    body_text: str
    attachments: Tuple[ParsedAttachment, ...]
    dmarc_result: Optional[str]
    content_state: str  # an EmailContentState value


def parse_email(raw: bytes) -> ParsedEmail:
    """Never raises. What cannot be read is left empty, and content_state says so."""
    message, is_whole = _read_message(raw)
    from_name, from_address = _attempt(lambda: _read_address(message, "From"), (None, None))
    _, reply_to_address = _attempt(lambda: _read_address(message, "Reply-To"), (None, None))
    unread = ("", (), EmailContentState.UNREADABLE)
    body_text, attachments, content_state = _attempt(lambda: _read_content(message), unread) if is_whole else unread
    return ParsedEmail(
        message_id=_attempt(lambda: _read_message_id(message), None),
        from_address=from_address,
        from_name=from_name,
        reply_to_address=reply_to_address,
        cc=_header(message, "Cc"),
        subject=(_header(message, "Subject") or "")[:MAX_SUBJECT_CHARS],
        in_reply_to=_header(message, "In-Reply-To"),
        references=_header(message, "References"),
        body_text=body_text,
        attachments=attachments,
        dmarc_result=_attempt(lambda: _read_dmarc_result(raw, message, from_address), None),
        content_state=content_state,
    )


def clean_address(text: str) -> Optional[str]:
    """The address in lower case, or None when there is none to use."""
    address = one_line(text).lower()
    local_part, _, domain = address.rpartition("@")
    # Cutting a long address could turn it into somebody else's.
    return address if local_part and domain and len(address) <= MAX_ADDRESS_CHARS else None


def split_quoted(text: str) -> Tuple[str, Optional[str]]:
    """(new text, quoted history). History is the trailing run of ">" lines and the "... wrote:" above it."""
    lines = text.split("\n")
    start = len(lines)
    while start and (not lines[start - 1].strip() or lines[start - 1].startswith(">")):
        start -= 1
    if not any(line.startswith(">") for line in lines[start:]):
        return text, None
    start -= _attribution_height(lines[:start])
    new_text = "\n".join(lines[:start]).rstrip()
    if not new_text:
        return text, None
    return new_text, "\n".join(lines[start:]).strip()


def _attribution_height(lines: List[str]) -> int:
    """How many of the last lines introduce the quote below them, as in "On Monday, A <a@example.com> wrote:".

    Unsure means fewer: a visible attribution is harmless, a hidden answer is not.
    """
    if not lines or not lines[-1].rstrip().endswith(":"):
        return 0
    height = 1
    while height < min(MAX_ATTRIBUTION_LINES, len(lines)) and _is_wrapped_tail(lines[-height:]):
        line_above = lines[-height - 1]
        if line_above.startswith(">") or not _YEAR_OR_ADDRESS.search(line_above):
            break
        height += 1
    return height


def _is_wrapped_tail(lines: List[str]) -> bool:
    text = " ".join(lines)
    before_bracket, bracket, _ = text.partition(">")
    return not re.search(r"[@\d]", text) or bool(bracket and "<" not in before_bracket)


# --- Structure ---------------------------------------------------------------


class _PlainHeaderPolicy(EmailPolicy):
    """Hands out each header as one short, undecoded line.

    The default policy parses a header again on every read, recursively and in quadratic time for hostile values.
    """

    def header_fetch_parse(self, name, value):
        value = value[:MAX_HEADER_CHARS]
        if not value.isascii():
            value = _decode(value.encode("utf-8", "surrogateescape"), None)
        return " ".join(value.split())


_POLICY = _PlainHeaderPolicy()


class _Part(EmailMessage):
    @property
    def declared_type(self) -> str:
        return super().get_content_type()

    def get_content_type(self):
        # The feed parser asks this to decide whether to take a part apart. Forwarded emails and delivery reports stay
        # whole, as their original bytes: writing a parsed message back changes it, in quadratic time for long headers.
        declared_type = self.declared_type
        return "text/plain" if declared_type.startswith("message/") else declared_type

    @cached_property
    def file_name(self) -> str:
        return _attempt(lambda: one_line(_decode_words(self.get_filename(""))), "")


def _part_factory() -> Callable[..., _Part]:
    counter = itertools.count(1)

    def make_part(policy) -> _Part:
        if next(counter) > MAX_PARTS:
            raise ValueError("too many parts")
        return _Part(policy=policy)

    return make_part


def _read_message(raw: bytes) -> Tuple[_Part, bool]:
    """The message, and whether its content was read as well as its headers."""
    if max(raw.count(b"\n"), raw.count(b"\r")) <= MAX_LINES:
        message = _attempt(lambda: BytesParser(_part_factory(), policy=_POLICY).parsebytes(raw), None)
        if message is not None:
            return message, True
    headers = _whole_headers(raw)
    message = _attempt(lambda: BytesHeaderParser(_Part, policy=_POLICY).parsebytes(headers), None)
    return message or _Part(policy=_POLICY), False


def _whole_headers(raw: bytes) -> bytes:
    """The start of the email, without a last header that the limit cuts: half an address can be another address."""
    end = len(raw)
    if end > MAX_HEADER_BLOCK_BYTES:
        end = raw.rfind(b"\n", 0, MAX_HEADER_BLOCK_BYTES)
        while end > 0 and raw[end + 1 : end + 2] in (b" ", b"\t"):
            end = raw.rfind(b"\n", 0, end)
    return raw[: max(end, 0)]


# --- Headers -----------------------------------------------------------------


def _header(message: _Part, name: str) -> Optional[str]:
    return _attempt(lambda: one_line(_decode_words(message.get(name, ""))), "") or None


def _raw_header(message: _Part, name: str) -> str:
    return next((value for key, value in message.raw_items() if key.lower() == name.lower()), "")


def _read_addresses(message: _Part, name: str) -> List[Tuple[str, str]]:
    """(undecoded display name, lowercase address) pairs; the first is the one to use."""
    # Addresses are split before the encoded words are decoded: a decoded name may hold a comma or a bracket.
    if len(_raw_header(message, name)) > MAX_HEADER_CHARS:
        return []
    value = message.get(name, "")
    pairs = []
    for display_name, address in _attempt(lambda: getaddresses([value]), []):
        local_part, _, domain = address.rpartition("@")
        if local_part and domain:
            pairs.append((display_name, address))
    # The last one first: in "boss@example.com <real@example.com>" the brackets hold the address.
    pairs = pairs or [("", address) for address in reversed(_ADDRESS.findall(value))]
    return [(display_name, one_line(address).lower()) for display_name, address in pairs]


def _read_address(message: _Part, name: str) -> Tuple[Optional[str], Optional[str]]:
    """(display name, lowercase address) of the address to use from a header."""
    pairs = _read_addresses(message, name)
    if not pairs:
        return None, None
    display_name, address = pairs[0]
    return one_line(_decode_words(display_name))[:MAX_NAME_CHARS] or None, clean_address(address)


def _has_one_sender(raw: bytes, message: _Part) -> bool:
    # Counted in the raw headers: Python ends a line, or all headers, where other programs read on, and so can miss one.
    header_block = raw.partition(b"\r\n\r\n" if b"\r\n\r\n" in raw else b"\n\n")[0]
    # A bare CR ends a line for Python only, so the address read here may not be the one that was judged.
    if re.search(rb"\r(?!\n)", header_block) or len(_FROM_LINE.findall(header_block)) != 1:
        return False
    return len({address for _, address in _read_addresses(message, "From")}) == 1


def _read_message_id(message: _Part) -> Optional[str]:
    value = one_line(message.get("Message-ID", ""))
    bracketed = re.search(r"<([^<>]+)>", value)
    return (bracketed.group(1) if bracketed else value.strip("<>")).strip() or None


def _read_dmarc_result(raw: bytes, message: _Part, from_address: Optional[str]) -> Optional[str]:
    """Cloudflare's own verdict, or None unless it is about the domain of from_address.

    Cloudflare adds its header on top, so any later one is the sender's claim.
    """
    value = message.get("Authentication-Results", "").lower()
    if not from_address or not re.match(r"mx\.cloudflare\.net[\s;]", value) or not _has_one_sender(raw, message):
        return None
    # Quoted strings and comments repeat what the sender chose, such as the envelope address.
    value = re.sub(r'"(?:[^"\\]|\\.)*"', "", value)
    value = re.sub(r"\([^()]*\)", "", value)
    clauses = [clause.split() for clause in value.split(";") if clause.strip().startswith("dmarc=")]
    if '"' in value or len(clauses) != 1:
        return None
    result = re.fullmatch(r"dmarc=(\w{1,32})", clauses[0][0])
    judged_domains = [word.removeprefix("header.from=") for word in clauses[0] if word.startswith("header.from=")]
    if not result or judged_domains != [from_address.rpartition("@")[2]]:
        return None
    return result.group(1)


# --- Content -----------------------------------------------------------------


def _read_content(message: _Part) -> Tuple[str, Tuple[ParsedAttachment, ...], str]:
    """Every part is either shown as text or returned as a file, so nothing in an email disappears without a trace."""
    reader = _TextReader()
    text = reader.read(message)
    leaves = list(_leaves(message))
    files = [part for part in leaves if _is_attachment(part) or not (reader.is_covered(part) or _is_empty(part))]
    reads = [_attempt(lambda: _read_attachment(part, number), None) for number, part in enumerate(files, start=1)]

    has_broken_container = any(part.get_content_maintype() == "multipart" and not _is_empty(part) for part in leaves)
    if reader.has_failed or has_broken_container or None in reads:
        state = EmailContentState.UNREADABLE
    elif reader.has_cut or len(text) > MAX_BODY_CHARS:
        state = EmailContentState.CUT
    else:
        state = EmailContentState.FULL
    return text[:MAX_BODY_CHARS], tuple(filter(None, reads)), state


def _leaves(part: _Part) -> Iterator[_Part]:
    if not part.is_multipart():
        yield part
        return
    for child in part.get_payload():
        yield from _leaves(child)


def _payload(part: _Part) -> bytes:
    return part.get_payload(decode=True)


def _is_empty(part: _Part) -> bool:
    return _attempt(lambda: not _payload(part).strip(), False)


def _is_attachment(part: _Part) -> bool:
    return bool(
        part.declared_type == FORWARDED_EMAIL or part.get_content_disposition() == "attachment" or part.file_name
    )


def _read_attachment(part: _Part, number: int) -> ParsedAttachment:
    mime_type = one_line(part.declared_type)[:MAX_MIME_TYPE_CHARS]
    name = part.file_name
    if not name:
        name = f"attachment-{number}{mimetypes.guess_extension(mime_type) or ''}"
    if mime_type == FORWARDED_EMAIL and not name.lower().endswith(".eml"):
        name += ".eml"
    return ParsedAttachment(cut_file_name(name), mime_type, _payload(part))


def cut_file_name(name: str) -> str:
    """At most as long as its column, with the extension kept."""
    if len(name) <= MAX_FILE_NAME_CHARS:
        return name
    stem, extension = os.path.splitext(name)
    if len(extension) >= MAX_FILE_NAME_CHARS:
        return name[:MAX_FILE_NAME_CHARS]
    return stem[: MAX_FILE_NAME_CHARS - len(extension)] + extension


class _TextReader:
    """The text a person reads in an email."""

    def __init__(self):
        self.has_cut = False
        self.has_failed = False
        # For the whole email, not for each part: converting HTML is the slowest step.
        self._html_chars_left = MAX_HTML_CHARS
        self._covered = set()

    def is_covered(self, part: _Part) -> bool:
        """Whether the part is in the text, says the same as the text, or is an empty message."""
        return id(part) in self._covered

    def read(self, part: _Part) -> str:
        if not part.is_multipart():
            text = _attempt(lambda: self._read_leaf(part), None)
            self.has_failed = self.has_failed or text is None
            return text or ""
        children = part.get_payload()
        if part.declared_type == "multipart/alternative":
            # The same message in several formats.
            plain_first = sorted(children, key=lambda child: child.declared_type != "text/plain")
            text = next(filter(None, map(self.read, plain_first)), "")
            if text:
                self._covered.update(id(leaf) for leaf in _leaves(part) if leaf.declared_type == "text/html")
            return text
        return "\n\n".join(filter(None, map(self.read, children)))

    def _read_leaf(self, part: _Part) -> str:
        content_type = part.declared_type
        if content_type not in ("text/plain", "text/html") or _is_attachment(part):
            return ""
        text = _decode(_payload(part), part.get_content_charset())
        is_empty_message = True
        if content_type == "text/html":
            html, self._html_chars_left = text[: self._html_chars_left], max(0, self._html_chars_left - len(text))
            is_cut = len(html) < len(text)
            self.has_cut = self.has_cut or is_cut
            text = _html_to_text(html)
            # Judged by the source: the HTML parser drops what stands in a comment or an unfinished tag.
            is_empty_message = not is_cut and not text.strip() and not _EMPTY_LAYOUT.sub("", html).strip()
        text = storable(text).replace("\r\n", "\n").replace("\r", "\n").strip()
        if text or is_empty_message:
            self._covered.add(id(part))
        return text


class _HtmlText(HTMLParser):
    """Collects the text of an HTML email. Python's own parser, because BeautifulSoup needs quadratic time for markup
    such as many <br> followed by closing tags."""

    def __init__(self):
        super().__init__()
        self.pieces: List[str] = []
        self._hidden_tag: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        if tag in _HIDDEN_TAGS:
            self._hidden_tag = self._hidden_tag or tag
        self.pieces.append("\n" if tag == "br" else self._edge(tag))

    def handle_endtag(self, tag):
        if tag == self._hidden_tag:
            self._hidden_tag = None
        self.pieces.append(self._edge(tag))

    def handle_data(self, data):
        if self._hidden_tag is None:
            self.pieces.append(re.sub(r"\s+", " ", data))

    @staticmethod
    def _edge(tag: str) -> str:
        return "\n" if tag in _BLOCK_TAGS else " " if tag in _CELL_TAGS else ""


def _html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.pieces).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))


# --- Text --------------------------------------------------------------------


def _attempt(read: Callable[[], T], fallback: T) -> T:
    try:
        return read()
    except Exception:
        return fallback


def _decode(content: bytes, charset: Optional[str]) -> str:
    """The declared charset, else UTF-8, else Windows-1251, which older Russian mail programs send undeclared."""
    declared = _known_charset(charset)
    for encoding in filter(None, (declared, "utf-8")):
        try:
            return content.decode(encoding)
        except (LookupError, ValueError):
            continue
    try:
        return content.decode(declared or "cp1251", "replace")
    except (LookupError, ValueError):
        return content.decode("cp1251", "replace")


def _known_charset(charset: Optional[str]) -> Optional[str]:
    try:
        name = codecs.lookup(charset or "").name.replace("_", "-")
    except (LookupError, ValueError):
        return None
    # 8-bit text labelled ASCII is mislabelled, so it is treated as undeclared.
    return None if name == "ascii" or name in _PYTHON_ONLY_CODECS else name


def _decode_words(value: str) -> str:
    """Decode =?charset?B?...?= words. Neighbours are joined first: some programs split a letter between two words."""
    try:
        chunks = decode_header(value)
    except Exception:
        return value
    text = ""
    for chunk, charset in chunks:
        if isinstance(chunk, str):
            text += chunk
        elif charset is None:
            text += chunk.decode("raw-unicode-escape", "replace")  # how decode_header writes the plain text around
        else:
            text += _decode(chunk, charset)
    return text


def storable(text: str) -> str:
    """Postgres refuses NUL characters and lone surrogates."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def one_line(text: str) -> str:
    """Without any line break, so that it can stand in an email header."""
    return " ".join(storable(text).split())
