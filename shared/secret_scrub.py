"""What a secret is, and what may never reach a log or Sentry, for every process: the backend (its log filter and
request-body logs, business_app/utils/logging_config.py and error_handlers.py; Sentry, business_app/utils/sentry.py;
the Celery tasks' secret and personal arguments, business_app/tasks/secret_arguments.py) and both bots
(telegram_bot/bot.py and staff_bot/bot.py hand Sentry `scrub_event` as it is). One rule, here, importing nothing of the
backend or the bots.

`names_hidden` is the union every sink asks: a secret (`names_a_secret`) or a customer's personal data
(`shared.personal_data.names_personal_data`; spec 2026-11-23 §4.5). `hide_named` hides by name at any depth;
`hide_in_text` hides in free text. A `None` or `''` under a personal name that is not a secret stays as it is (a
refusal log says the latitude was null).

`scrub_event` applies it to a Sentry event in three ways:

1. By name. Whatever sits under a hidden name becomes `[REDACTED]` and the name stays: in every frame's locals (an
   exception's frames, the `threads` stack `attach_stacktrace=True` adds to a logged error, a bare stacktrace), in
   extra, contexts, tags, the user (its `username` and `email` go; its `id` and `ip_address` stay), breadcrumb data and
   the request (body, headers, cookies).
2. By value. A secret a frame holds by name travels under other names: a sign-up code is also in the SMS text and in
   the provider call's `message`. Each such value is hidden wherever else the event shows it.
3. By shape, in every string (`hide_in_text`): a JWT, a `Bearer` value, a `name=value` or `name: value` pair whose
   name is hidden (a query, a cookie line, a dict's repr, a JSON line, free text), the token at the end of a Redis key
   that ends in one, the token in a link whose path carries one, and a URL's password
   (`shared.url_redaction.redact_event_urls`).
"""

import re
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple
from urllib.parse import unquote_plus

from sentry_sdk.utils import iter_event_frames

from shared.constants import STAFF_INVITE_START_PREFIX, WEB_LINK_START_PREFIX
from shared.personal_data import NAME_WORD, names_personal_data
from shared.redis_keyspace import RedisKeyspace
from shared.url_redaction import redact_event_urls

REDACTED = "[REDACTED]"

# ----------------------------------------------------------------------------------------------------------- names

# Anywhere in a name. `key` and `pin` are wide on purpose, fail closed: `api_key`, `X-Api-Key`, `merchantKey`,
# `pin_code`.
_SECRET_NAME_PARTS = (
    "password",
    "token",
    "secret",
    "key",
    "authorization",
    "cookie",
    "csrf",
    "credit_card",
    "card_number",
    "cvv",
    "pin",
    "ssn",
    "passport",
)
# A word of a name: a one-time code (`otp`, `otp_code`, `stored_otp`), a signature (a webhook's `signature`, Click's
# `sign_string` and `sign_source`, which carries the merchant's secret key).
_SECRET_WORDS = frozenset({"otp", "sign", "signature"})
# The whole name: `code` is the card's SMS code in api/payments.verify_card and Google's OAuth code; `session` is
# Flask's signed session cookie. A `session_id` names a session (a JWT claim, /auth/sessions/<session_id>) and stays.
_SECRET_WHOLE_NAMES = frozenset({"code", "session"})
# `<purpose>_code`: a code sent to prove a phone or an address (`verification_code`, `sms_code`, `confirmation_code`).
# Every other code is data and stays readable: `status_code`, `error_code`, `language_code`, `promo_code`,
# `verification_reason_code`.
_SECRET_CODE_PURPOSES = frozenset({"verification", "verify", "sms", "confirmation", "confirm"})


@lru_cache(maxsize=4096)
def names_a_secret(name: str) -> bool:
    """Whether what sits under `name` (a variable, a dict key, a header, a query or cookie name) is a secret."""
    lowered = name.lower()
    words = [word.lower() for word in NAME_WORD.findall(name)]
    return (
        any(part in lowered for part in _SECRET_NAME_PARTS)
        or lowered in _SECRET_WHOLE_NAMES
        or not _SECRET_WORDS.isdisjoint(words)
        or any(word in _SECRET_CODE_PURPOSES and after == "code" for word, after in zip(words, words[1:]))
    )


@lru_cache(maxsize=4096)
def names_hidden(name: str) -> bool:
    """Whether what sits under `name` never reaches a log, Sentry or a task log: a secret or personal data."""
    return names_a_secret(name) or names_personal_data(name)


def _kept_empty(name: str, value: Any) -> bool:
    """A `None` or `''` under a personal name that is not a secret stays, so a log can say the field was empty. Never
    compares the value itself: an object's `==` may raise, or build a SQLAlchemy expression with no truth value."""
    empty = value is None or (isinstance(value, str) and value == "")
    return empty and names_personal_data(name) and not names_a_secret(name)


# ---------------------------------------------------------------------------------------------------------- values

# The values under secret names that are looked for elsewhere in the event: at least 4 characters with a digit, as a
# code, a token and a password (the password rule demands one) have. A shorter value would match everywhere, and the
# names are wide (`key`, `pin`): a word such as `name` held by a loop's `key` stays where it is.
_SHORTEST_TRAVELLING_SECRET = 4
_DIGIT = re.compile(r"\d")
# Times and ids, never text: a code's digits can be a timestamp's microseconds or part of an id's hex.
_NOT_TEXT = frozenset({"timestamp", "start_timestamp", "event_id", "trace_id", "span_id", "parent_span_id"})


def worth_following(value: str) -> bool:
    """Whether a string found under a secret name is looked for elsewhere in an event (see above). The one rule for
    the frame locals here and for the nested values of a Celery task's secret arguments
    (business_app/tasks/secret_arguments.py)."""
    return len(value) >= _SHORTEST_TRAVELLING_SECRET and bool(_DIGIT.search(value))


def _remember(local: Any, travelling: Set[str]) -> None:
    """A secret frame local's value, to hide wherever else it appears. The SDK writes a string local as its repr
    (`'482913'`); anything else (a number, `None`, an object's repr) is not followed."""
    if isinstance(local, str) and len(local) >= 2 and local[0] == local[-1] and local[0] in "'\"":
        value = local[1:-1]
        if worth_following(value):
            travelling.add(value)


def _remember_typed(local: Any, travelling: Set[str]) -> None:
    """Each text typed into Telegram that a frame local shows (python-telegram-bot's repr of an update or a message),
    to hide wherever else it appears: a handler's `text = update.message.text`, an error message quoting it."""
    if isinstance(local, str) and _TELEGRAM_MESSAGE.search(local):
        for typed in _TYPED_INTO_TELEGRAM.finditer(local):
            _remember(typed["value"], travelling)


# ---------------------------------------------------------------------------------------------------------- shapes

# A JWT (a header `{"...` in base64url, a payload, a signature) and a `Bearer` token (RFC 6750 `b64token`; from eight
# characters, so prose such as "the bearer of" keeps its next word), anywhere in a string. A JWT starts only where no
# base64url character precedes it: `\b` would also start one before every `eyJ` that follows a `-` inside a long run,
# and each such start rescans the run to its end, quadratic on a string an attacker shapes ("-eyJ" * n).
_JWT = re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_BEARER = re.compile(r"(?P<kept>\b(?i:bearer)\s+)[A-Za-z0-9._~+/-]{8,}=*")
# Strings that end in the secret itself, kept readable up to it. Redis keys: a password-reset or email-verification
# token (`verification:<kind>:<token>`, which Sentry's Redis integration writes into every span and breadcrumb), a
# one-time web-to-Telegram sign-in link, a one-time staff invite. Page paths, every route of the site with a
# secret-named variable (tests/integration/test_sentry_one_secret_rule.py holds this list to the routes): the emailed
# password-reset link, the reorder reminder's unsubscribe link and its undo. The secret runs to a quote, whitespace or
# the next URL part.
_SECRET_AT_THE_END_OF = (
    r"(?<![\w:])verification:\w+:",
    r"(?<![\w:])" + re.escape(RedisKeyspace.customer_telegram_link("")),
    r"(?<![\w:])" + re.escape(RedisKeyspace.staff_bot_invite("")),
    r"/reset-password/",
    r"/reminders/unsubscribe/undo/",  # before its parent, which would take `undo` for the token
    r"/reminders/unsubscribe/",
    # The same one-time tokens as Telegram deep links (`https://t.me/<bot>?start=web_<token>`) and as the `/start`
    # message the bot then receives (`/start staff_invite_<token>`). Order and subscription links carry ids only.
    r"[?&]start=(?:%s)" % "|".join(map(re.escape, (WEB_LINK_START_PREFIX, STAFF_INVITE_START_PREFIX))),
    r"/start\s+(?:%s)" % "|".join(map(re.escape, (WEB_LINK_START_PREFIX, STAFF_INVITE_START_PREFIX))),
)
_SECRET_IN_SHAPE = re.compile(r"(?P<kept>%s)[^\s/?#'\"]+" % "|".join(_SECRET_AT_THE_END_OF))
# A value in quotes, hidden inside them so a JSON line stays JSON; `\"` and `\'` do not close it. A quote that never
# closes runs to the end of the text, so an unclosed quote is one match and never a rescan.
_QUOTED = r"'(?:[^'\\]|\\.)*'?|\"(?:[^\"\\]|\\.)*\"?"
# What a person typed into Telegram, in python-telegram-bot's repr of the message (a handler's `update` in Sentry's
# frame locals): `Message(..., text='Chilonzor 9-kvartal, 12-uy')`, and a photo's `caption`. A customer types streets,
# phones and codes there, whatever the screen (spec 2026-11-23 §4.5). Only in a string that holds a `Message(`:
# elsewhere `text` names a notice's own copy and stays readable. A button's label inside that repr goes too.
_TELEGRAM_MESSAGE = re.compile(r"(?<![\w.])Message\(")
_TYPED_INTO_TELEGRAM = re.compile(r"(?<=[(,\s])(?P<name>text|caption)=(?P<value>%s)" % _QUOTED)
# Where an unquoted value may stop: whitespace (only before the next pair, below), `,` `;` `|` a line break, a bracket.
_CLAUSE_STOPS = r"\s,;|()\[\]{}"
# The start of the next pair, after a space: `id: 4`, `'id': 4`, `id=4`.
_NEXT_PAIR = r"""['"]?[A-Za-z_][\w.-]*(?:['"]?[ \t]*:|[ \t]*=(?!=))"""


def _clause_parts(stops: str = "") -> Tuple[str, str]:
    """The head and the tail of an unquoted value that runs to the end of its clause: `,` `;` `|` a line break, a
    closing bracket or quote it did not open, the start of the next pair, or the end of the text, and also any of
    `stops`. The head may be a flat tuple or list (`(41.3, 69.2)`); a nested one is found by `_hide_pairs`, which then
    reads only the tail after it. A bracket the value opens later (one level: `Bobur 3 (Yunusobod)`) is part of it, and
    so is a quote inside a word (`ko'chasi`, `O'tkir`); a quote before a stop or the end closes the string the value
    sits in (`'… address: Chilonzor 9'`); a bracket that never closes is a plain character. Every piece starts with a
    different character, or is tried before the one-character fallback, so the match never backtracks far and a
    hostile string is scanned in linear time."""
    stop = _CLAUSE_STOPS + stops
    inside = r"\n,;|" + stops
    sequence = r"\([^()\n]*\)|\[[^\[\]\n]*\]"
    bracketed = rf"\([^()\[\]{{}}{inside}]*\)|\[[^()\[\]{{}}{inside}]*\]"
    in_word_quote = rf"""['"](?=[^{stop}:'"])"""
    plain = rf"""[^{stop}'"]|{in_word_quote}"""
    head = rf"(?:{sequence}|{plain}|[(\[])"
    tail = rf"(?:{bracketed}|\{{[^()\[\]{{}}{inside}]*\}}|[ \t]+(?=[(\[]|{plain})(?!{_NEXT_PAIR})|{plain}|[(\[])*"
    return head, tail


class _ValueShape(NamedTuple):
    """How a pair's value is read: `value` from where it starts, `tail` after a nested sequence it starts with."""

    value: "re.Pattern[str]"
    tail: "re.Pattern[str]"


def _value_shape(stops: str = "") -> _ValueShape:
    head, tail = _clause_parts(stops)
    return _ValueShape(re.compile(r"%s|%s%s" % (_QUOTED, head, tail)), re.compile(tail))


# Spaces or tabs between a separator and its value (`phone= +998...`), unless what follows is the next pair.
_LEAD = re.compile(rf"[ \t]+(?!{_NEXT_PAIR})")


def _closing_brackets(text: str) -> Dict[int, int]:
    """For every opening bracket of `text` that closes, the index of the bracket that closes it: one pass, one stack,
    so a nested sequence (`[[69.2, 41.3], [69.3, 41.4]]`) is read to its balanced end in linear time."""
    closing: Dict[int, int] = {}
    opened: List[int] = []
    for index, character in enumerate(text):
        if character in "([{":
            opened.append(index)
        elif character in ")]}" and opened:
            closing[opened.pop()] = index
    return closing


# A query's `name=value` pair, after `?` or `&` (`/verify-email?token=`, `?phone=...&id=4`): the value ends at the next
# `&` or `#`, whitespace, a quote or `;`.
_QUERY_PAIR = re.compile(r"(?<=[?&])(?P<name>[^&=?#\s'\";]+)=(?P<value>%s|[^&#\s'\";]*)" % _QUOTED)
# Any other `name=value` pair, at the start of a string or after a quote, `;`, whitespace, `,`, `|` or an opening
# bracket: a query string on its own (`token=...&id=4`), a cookie line (`refresh_token_cookie=...; session=...`), free
# text (`retry with api_key=...`, `phone='+998...'`, `address=Chilonzor 9`, `user=5,password=...`,
# `retry(code=1,api_key=...)`, Postgres' `Key (phone)=(...)`). Each name run stops at the next place a pair may start,
# so no text is scanned twice. Its value (`_NAMED_VALUE`) is quoted, or runs to the end of its clause or to `&` or `#`.
_NAMED_PAIR = re.compile(r"(?:^|(?<=['\";\s,|(\[{]))(?P<name>[^&=?#\s'\";,|(\[{]+)=")
_NAMED_VALUE = _value_shape("&#")
# A `name: value` pair: a dict's repr (`{'full_address': '...'}`), a JSON line, free text (`saved address: Chilonzor
# 9`), and the spaced `name = value` the log filter always hid. The name starts with a letter or `_`, quoted or not.
# Its value (`_COLON_VALUE`) is quoted, or runs to the end of its clause (`_clause`, a tuple or a list included). A
# nested mapping (`{`) is not a value: its own names decide.
_COLON_PAIR = re.compile(r"(?<![\w-])(?P<open>['\"]?)(?P<name>[A-Za-z_][\w-]*)(?P=open)(?:[ \t]*:|[ \t]+=(?!=))[ \t]*")
_COLON_VALUE = _value_shape()
# An unquoted value that says "nothing": kept, like `None` and `''`, under a personal name that is not a secret.
_NOTHING = frozenset({"None", "null"})


def _hidden_value(name: str, value: str) -> str:
    """The value of a pair under a hidden `name` as a line may show it: REDACTED, inside its quotes when it has them;
    kept when it is empty under a personal name that is not a secret (`_kept_empty`). Nothing written after the
    separator is not an empty value (what follows is unknown), so it is hidden too."""
    quote = value[0] if value[:1] in ("'", '"') else ""
    closed = quote if quote and len(value) > 1 and value.endswith(quote) else ""
    shown = value[len(quote) : len(value) - len(closed)]
    if not quote and not shown:
        return REDACTED
    if _kept_empty(name, None if not quote and shown in _NOTHING else shown):
        return value
    return f"{quote}{REDACTED}{closed}"


def _hide_pairs(
    text: str,
    pair: "re.Pattern[str]",
    shape: _ValueShape,
    names: Callable[[str], bool],
    name_of: Callable[[str], str] = str,
    *,
    empty_is_a_value: bool,
) -> str:
    """`text` with the value of every `pair` whose name `names` hides replaced (`_hidden_value`). Only a hidden name's
    value is read and skipped: after spaces or tabs (`phone= +998...`, kept), a nested sequence to its balanced end
    (`_closing_brackets`, computed once) and then its clause's tail, else `shape.value`. After any other pair the scan
    goes on from its separator, so a pair inside a value that stays (`"items": [{"address": ...}]`) is found too.
    Every character is passed a bounded number of times, so the work is linear. `empty_is_a_value`: a pair whose value
    matches nothing (`latitude=` before the next pair) still hides what is there, nothing; a `name:` with no value is
    left alone."""
    shown, position = [], 0
    closing: Optional[Dict[int, int]] = None
    while True:
        found = pair.search(text, position)
        if found is None:
            break
        shown.append(text[position : found.end()])
        position = found.end()
        if not names(name_of(found["name"])):
            continue
        lead = _LEAD.match(text, position)
        start = lead.end() if lead else position
        end = None
        if text[start : start + 1] in ("(", "["):
            closing = _closing_brackets(text) if closing is None else closing
            if start in closing:
                end = shape.tail.match(text, closing[start] + 1).end()
        if end is None:
            written = shape.value.match(text, start)
            end = written.end() if written else None
        if end is None or end == start:
            if not empty_is_a_value:
                continue
            start = end = position
        shown.append(text[position:start] + _hidden_value(found["name"], text[start:end]))
        position = end
    shown.append(text[position:])
    return "".join(shown)


def _hide_shapes(text: str, names: Callable[[str], bool]) -> str:
    """`text` with every secret in shape, the text typed into a Telegram message, and every `name=value` pair under a
    hidden name replaced."""

    def _query_pair(pair: "re.Match[str]") -> str:
        if not names(unquote_plus(pair["name"])):
            return pair[0]
        return f"{pair['name']}={_hidden_value(unquote_plus(pair['name']), pair['value'])}"

    def _typed(pair: "re.Match[str]") -> str:
        return f"{pair['name']}={_hidden_value(pair['name'], pair['value'])}"

    if _TELEGRAM_MESSAGE.search(text):
        text = _TYPED_INTO_TELEGRAM.sub(_typed, text)
    text = _BEARER.sub(rf"\g<kept>{REDACTED}", _JWT.sub(REDACTED, text))
    text = _QUERY_PAIR.sub(_query_pair, _SECRET_IN_SHAPE.sub(rf"\g<kept>{REDACTED}", text))
    return _hide_pairs(text, _NAMED_PAIR, _NAMED_VALUE, names, unquote_plus, empty_is_a_value=True)


def hide_in_text(text: str, names: Callable[[str], bool] = names_hidden) -> str:
    """Free text (a log message, a string in an event) with every secret in shape and the value of every
    `name=value` and `name: value` pair whose name `names` hides replaced (see the patterns above)."""
    return _hide_pairs(_hide_shapes(text, names), _COLON_PAIR, _COLON_VALUE, names, empty_is_a_value=False)


# ----------------------------------------------------------------------------------------------------------- event


def hide_named(value: Any) -> Any:
    """`value` (a request body, a log `extra`, a JSON array) with whatever sits under a hidden name (`names_hidden`), at
    any depth, replaced by REDACTED; a `None` or `''` under a personal name that is not a secret stays."""
    return _hide_named(value, names_hidden)


def _hide_named(value: Any, names: Callable[[str], bool], travelling: Optional[Set[str]] = None) -> Any:
    """`value` with whatever sits under a name `names` hides, at any depth, replaced by REDACTED, except an empty value
    under a personal name that is not a secret (`_kept_empty`). Frame locals pass `travelling`, which collects each
    string so hidden."""
    if isinstance(value, dict):
        hidden = {}
        for key, item in value.items():
            if isinstance(key, str) and names(key) and not _kept_empty(key, item):
                if travelling is not None:
                    _remember(item, travelling)
                hidden[key] = REDACTED
            else:
                hidden[key] = _hide_named(item, names, travelling)
        return hidden
    if isinstance(value, list):
        return [_hide_named(item, names, travelling) for item in value]
    return value


def _hide_text(value: Any, travelling: Iterable[str], names: Callable[[str], bool]) -> Any:
    """`value` with every travelling secret and every secret in shape replaced, in every string at any depth."""
    if isinstance(value, str):
        for secret in travelling:
            value = value.replace(secret, REDACTED)
        return hide_in_text(value, names)
    if isinstance(value, dict):
        return {key: item if key in _NOT_TEXT else _hide_text(item, travelling, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_hide_text(item, travelling, names) for item in value]
    return value


def scrub_event(
    event: Dict[str, Any], hint: Optional[Dict[str, Any]] = None, *, names: Callable[[str], bool] = names_hidden
) -> Dict[str, Any]:
    """The event with no secret and no personal data left in it, by name, by value and by shape (see the module
    docstring). Usable as a `before_send` as it is. `names` replaces the rule for one process."""
    for section in ("extra", "contexts", "tags", "user"):
        if isinstance(event.get(section), dict):
            event[section] = _hide_named(event[section], names)

    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "headers", "cookies"):  # the query string is text: `_hide_text` reads its pairs
            if isinstance(request.get(key), (dict, list)):  # a JSON body may be a top-level array
                request[key] = _hide_named(request[key], names)

    travelling: Set[str] = set()
    for frame in iter_event_frames(event):  # an exception's, the logged error's thread, a bare stacktrace
        if isinstance(frame.get("vars"), dict):
            for local in frame["vars"].values():
                _remember_typed(local, travelling)
            frame["vars"] = _hide_named(frame["vars"], names, travelling)

    for crumb in (event.get("breadcrumbs") or {}).get("values") or []:
        if isinstance(crumb.get("data"), dict):
            crumb["data"] = _hide_named(crumb["data"], names)

    longest_first = sorted(travelling, key=len, reverse=True)  # a secret inside a longer one goes with it
    return redact_event_urls(_hide_text(event, longest_first, names))
