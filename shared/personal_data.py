"""What personal data is, by name, for every log sink of every process (spec 2026-11-23 §4.5, Q9). Standard library
only: the bots import it without the backend.

`names_personal_data` is a word rule over a name's words (`NAME_WORD`, lowercased): `fullAddress` is full, address;
`delivery_address_id` is delivery, address, id. `shared.secret_scrub.names_hidden` unions it with the secret rule, and
every sink asks that union.

Readable on purpose: ids, Telegram ids included (`telegram_id`, `chat_id`; owner answer Q9-a), the place a pin was
taken from (`location_source`), flags (`has_address`, `is_phone_verified`), and bare `name` (a product's, an outlet's).
"""

import re
from functools import lru_cache
from urllib.parse import unquote_plus

# The words of a name: `smsCode`, `OTPCode`, `X-Api-Key`, `fullAddress`, `delivery_address_id`.
NAME_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")

# A first word that makes the name a flag about personal data, never the data: `has_address`, `is_phone_verified`.
_FLAG_PREFIXES = frozenset({"is", "has", "can", "needs", "should", "allow", "allows"})
# Whole names that read like personal data and are not: the client's network address.
_NOT_PERSONAL = frozenset({"ip_address"})

# A word that names personal data, or its plural (`addresses`, `phones`)...
_PERSONAL_WORDS = (
    "address",
    "street",
    "house",
    "landmark",
    "apartment",
    "entrance",
    "floor",
    "intercom",
    "door",
    "latitude",
    "longitude",
    "lat",
    "lng",
    "lon",
    "coordinates",
    "coords",
    "location",
    "phone",
    "email",
    "username",
    "instructions",
    "birth",
)
_PERSONAL = frozenset(word + ending for word in _PERSONAL_WORDS for ending in ("", "s", "es"))
# ...unless a later word in the name says the name is about it, not it: `address_id`, `phone_verified`,
# `address_updated_at`, `location_source`, `email_notifications_enabled`.
_ABOUT = frozenset(
    {
        "id",
        "ids",
        "count",
        "index",
        "verified",
        "at",
        "notifications",
        "enabled",
        "source",
        "type",
        "status",
        "kind",
        "matches",
        "required",
        "exists",
    }
)
# `<owner> name`: a person's name (`first_name`, `cardholder_name`); bare `name` and `product_name` stay readable.
_NAME_OWNERS = frozenset(
    {
        "first",
        "last",
        "middle",
        "full",
        "customer",
        "user",
        "contact",
        "recipient",
        "cardholder",
        "holder",
        "person",
        "sender",
        "receiver",
    }
)
# Whole names: typed searches carry phones and names (`search`, `q`).
_PERSONAL_WHOLE_NAMES = frozenset({"tax_id", "display_label", "place_label", "delivery_notes", "search", "q"})


@lru_cache(maxsize=4096)
def names_personal_data(name: str) -> bool:
    """Whether what sits under `name` (a dict key, a log `extra`, a query or a `name: value` pair) is a customer's
    personal data: an address or its parts, a pin, a phone, an email, a person's name, a birth date."""
    words = [word.lower() for word in NAME_WORD.findall(name)]
    if not words:
        return False
    whole = "_".join(words)
    if words[0] in _FLAG_PREFIXES or whole in _NOT_PERSONAL:
        return False
    return (
        any(word in _PERSONAL and _ABOUT.isdisjoint(words[index + 1 :]) for index, word in enumerate(words))
        or any(owner in _NAME_OWNERS and after == "name" for owner, after in zip(words, words[1:]))
        or whole in _PERSONAL_WHOLE_NAMES
    )


def hide_personal_query(url: str) -> str:
    """`url` with the value of each query pair whose name `names_personal_data` names replaced by `[REDACTED]`: the
    path, the other pairs, their order and the fragment are kept as written. `?phone=%2B99890&name=Baraka` becomes
    `?phone=[REDACTED]&name=Baraka`."""
    from shared.secret_scrub import REDACTED  # lazy: secret_scrub imports this module

    base, hash_mark, fragment = url.partition("#")
    path, question, query = base.partition("?")
    if not question:
        return url

    def _hidden(pair: str) -> str:
        name, equals, _value = pair.partition("=")
        return f"{name}={REDACTED}" if equals and names_personal_data(unquote_plus(name)) else pair

    return f"{path}?{'&'.join(_hidden(pair) for pair in query.split('&'))}{hash_mark}{fragment}"
