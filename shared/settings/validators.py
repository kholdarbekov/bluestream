"""Reusable `SettingDef.validate` rules: `(value, effective) -> error sentence | None` (spec 2026-12-13 §2).

Imported by every process (the defs are), so a rule that needs a backend-only library imports it when it runs: only
the backend's `SettingsService.update` calls `validate`.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional


def rate_limit_string(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A Flask-Limiter limit string ("10/minute", "10/minute;100/hour"), parsed the way the limiter will parse it.

    A def read through `setting_limit` (business_app/utils/rate_limiting.py) must use it: a string the limiter cannot
    parse would fail every request of the route it guards.
    """
    from limits import parse_many

    try:
        parsed = parse_many(value)
    except ValueError:
        parsed = []
    if not parsed:
        return 'Must be a rate limit such as "10/minute" or "10/minute;100/hour"'
    return None


def rate_limit_at_least(per_hour: int):
    """`rate_limit_string`, and every limit in the string lets one address make at least `per_hour` requests an hour
    on average ("2/second" and "100/hour" pass 100; "100/day" does not).

    For a limit every page or picture shares (RATELIMIT_DEFAULT, UPLOADS_RATE_LIMIT): one save of "1/day" would refuse
    the shop, the admin panel and its sign-in from every address for a whole day, with no way to undo it from the page.
    """

    def rule(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
        error = rate_limit_string(value, effective)
        if error:
            return error
        from limits import parse_many

        if any(item.amount * 3600 < per_hour * item.get_expiry() for item in parse_many(value)):
            return f"Every limit must allow at least {per_hour} requests an hour, such as \"{per_hour}/hour\""
        return None

    return rule


def celery_rate_string(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A Celery task `rate_limit`: a whole number of runs per second, minute or hour ("10/s", "30/m", "2/h"), the
    forms `celery.utils.time.rate` reads. A worker reads it once, at start (`celery_app.task_rate_annotations`), and
    Celery would read a malformed one as no limit at all or fail the worker's start, so it is refused on save."""
    if not _matches(r"[1-9]\d*/[smh]", value):
        return 'Must be a whole number of runs per second, minute or hour, such as "10/s", "30/m" or "100/h"'
    return None


def phone_number(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A real, dialable phone number (mobile or landline): the value is published on the website, its structured data
    and every transactional email, so a blank or free-text value must never go live."""
    from shared.validators import is_dialable_phone_number

    if not is_dialable_phone_number(value):
        return "Must be a phone number such as +998 71 200 00 00"
    return None


def required_text(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Not blank: for text every customer sees with no "leave it out" meaning (the brand name in page titles and emails,
    the postal line in email footers), where an empty value would print a gap."""
    if not str(value or "").strip():
        return "Must not be empty"
    return None


def company_tin(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """The company's TIN (STIR), by the same rule Click fiscalization applies before it sends a receipt
    (`shared.validators.is_company_tin`): a blank or mistyped value would fail every receipt."""
    from shared.validators import is_company_tin

    if not is_company_tin(value):
        return "Must be the company's 9-digit TIN (STIR), such as 123456789"
    return None


def ip_address_list(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Every entry is a single IP address (v4 or v6). A payment-webhook allow-list compares the caller's address with
    each entry exactly, so a range, a host name or a typo would match nothing and refuse every real callback. For the
    same reason an entry must be written the one way the server spells that address (an IPv6 address in lower case,
    with its zeros shortened): "2001:DB8::0001" is the same address as "2001:db8::1" but never equals it as text."""
    import ipaddress

    for entry in value:
        try:
            address = ipaddress.ip_address(entry)
        except ValueError:
            return f"{entry!r} is not an IP address; write each address on its own, such as 203.0.113.10"
        if str(address) != entry:
            return f"Write {entry!r} as {str(address)!r}, the way the server sees it"
    return None


def payment_callback_address_list(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """`ip_address_list`, and on a server whose config sets `PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED` (production) the
    list may not be empty: an empty payment-callback list means no address check at all, so one save could switch the
    check off. Elsewhere (development, tests) an empty list stays allowed. Runs only on a save or reset of the list,
    so a list that is empty today never blocks the page or the server's start."""
    error = ip_address_list(value, effective)
    if error or value:
        return error
    from flask import current_app, has_app_context

    if has_app_context() and current_app.config.get("PAYMENT_CALLBACK_ADDRESS_LISTS_REQUIRED"):
        return "The live server needs at least one address: an empty list accepts callbacks from any address"
    return None


CRON_FIELDS = ("minute", "hour", "day_of_month", "month_of_year", "day_of_week")


def crontab_from_expression(expression: Any):
    """A 5-field cron string ("minute hour day-of-month month day-of-week", e.g. "30 3 * * 0") as a Celery `crontab`.

    The one parse of a `*_CRON` setting: Celery beat builds its entry with it (business_app/tasks/celery_app.py) and
    `crontab_expression` refuses on save what it would refuse at beat start. `ValueError` when Celery cannot parse it.
    Celery is imported when it runs: the bots load the defs but never build a schedule.
    """
    from celery.schedules import crontab

    fields = str(expression or "").split()
    if len(fields) != len(CRON_FIELDS):
        raise ValueError(f"a cron schedule has {len(CRON_FIELDS)} fields, got {expression!r}")
    try:
        return crontab(**dict(zip(CRON_FIELDS, fields)))
    except Exception as exc:  # celery raises ValueError or its own ParseException
        raise ValueError(f"not a cron schedule: {expression!r} ({exc})") from None


def crontab_expression(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A cron string Celery beat can build an entry from (`crontab_from_expression`). A def read through it must use
    it: a string beat cannot parse would stop the whole beat schedule, backups included, from being built."""
    try:
        crontab_from_expression(value)
    except ValueError:
        return (
            "Must be a cron schedule of five fields: minute, hour, day of month, month, day of week "
            '(0 = Sunday), such as "0 3 * * 0" for Sundays at 03:00'
        )
    return None


def customer_send_time(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A daily "HH:MM" run that messages customers starts inside the outbound send window
    (`shared.send_windows.OUTBOUND`, PP-265): the window every customer send is held to, never a copy of it."""
    from shared.send_windows import OUTBOUND

    start, end = OUTBOUND.start.strftime("%H:%M"), OUTBOUND.end.strftime("%H:%M")
    if not start <= str(value) < end:
        return f"Must be from {start} to before {end}: customers may be messaged only in that window"
    return None


# A Telegram username: 5-32 characters, letters, digits and "_", starting with a letter (a bot's ends in "bot").
_TELEGRAM_BOT_USERNAME = r"[A-Za-z][A-Za-z0-9_]{1,28}[Bb][Oo][Tt]"
_TELEGRAM_BOT_URL = r"https://t\.me/" + _TELEGRAM_BOT_USERNAME
_TELEGRAM_CHANNEL_URL = r"https://t\.me/[A-Za-z][A-Za-z0-9_]{4,31}"
_INSTAGRAM_URL = r"https://(www\.)?instagram\.com/[A-Za-z0-9._]{1,30}/?"


def _matches(pattern: str, value: Any) -> bool:
    import re

    return re.fullmatch(pattern, str(value or "")) is not None


def telegram_bot_url(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """The customer bot's bare link, https://t.me/<username>: links append "?start=..." to it
    (`customer_links.bot_start_link`) and the website shows "@<username>" from its last part, so a trailing slash, a
    query or a username that is not a bot's would break every deep link and the handle."""
    if not _matches(_TELEGRAM_BOT_URL, value):
        return (
            "Must be the bot's link, https://t.me/ and its username ending in bot, such as "
            "https://t.me/aqua_element_bot"
        )
    return None


def telegram_bot_username(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A bot's bare username, without "@" or a link: the staff invite link is https://t.me/<username>?start=..."""
    if not _matches(_TELEGRAM_BOT_USERNAME, value):
        return "Must be the bot's username without @, ending in bot, such as blue_stream_group_staff_bot"
    return None


def telegram_channel_url(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A public Telegram channel's link, https://t.me/<username>: the website shows "@<username>" from its last part."""
    if not _matches(_TELEGRAM_CHANNEL_URL, value):
        return "Must be the channel's link, https://t.me/ and its username, such as https://t.me/aqua_element_uz"
    return None


def instagram_url(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """An Instagram profile link, https://www.instagram.com/<username>: the website shows "@<username>" from it."""
    if not _matches(_INSTAGRAM_URL, value):
        return "Must be the profile's link, such as https://www.instagram.com/aqua_element.uz"
    return None


# Optional company identity values (group `company`): each is published in the website's structured data only when set,
# so empty always passes; a value that is set must be one search engines and AI assistants can read.


def optional_url(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (left out) or a web address starting with http:// or https://, with no spaces or quotes: the value is
    printed inside the website's structured data and as a link."""
    from urllib.parse import urlsplit

    text = str(value or "")
    if not text:
        return None
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc or any(c.isspace() or c in "\"'<>" for c in text):
        return "Must be empty or a web address starting with https://"
    return None


def optional_iso_date(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (left out) or a real calendar date written YYYY-MM-DD, the form schema.org and sitemaps publish."""
    from datetime import date

    text = str(value or "")
    if not text:
        return None
    if _matches(r"\d{4}-\d{2}-\d{2}", text):
        try:
            date.fromisoformat(text)
            return None
        except ValueError:
            pass
    return "Must be empty or a date written YYYY-MM-DD, such as 2025-04-16"


def wikidata_id(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (left out) or a Wikidata item id, "Q" and digits: the website builds the record's link from it."""
    if value and not _matches(r"Q[1-9]\d*", value):
        return "Must be empty or a Wikidata item id, Q and digits, such as Q139719296"
    return None


def postal_code(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (left out) or an Uzbek postal code, 6 digits."""
    if value and not _matches(r"\d{6}", value):
        return "Must be empty or a 6-digit postal code, such as 100047"
    return None


def country_code(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """A two-letter ISO country code in capitals: the structured data always publishes it with the address."""
    if not _matches(r"[A-Z]{2}", value):
        return "Must be a two-letter country code in capitals, such as UZ"
    return None


def _coordinate(value: Any, other: Any, limit: int, name: str, other_name: str) -> Optional[str]:
    """Empty or a decimal degree within ±`limit`, set together with the other coordinate (the structured data
    publishes the location only when both are set, so one alone would silently publish nothing)."""
    import math

    text = str(value or "")
    if text:
        try:
            number = float(text)
        except ValueError:
            number = math.nan
        if not math.isfinite(number) or not -limit <= number <= limit:
            return f"Must be empty or the {name} in decimal degrees, from -{limit} to {limit}, such as 41.2995"
    if bool(text) != bool(str(other or "")):
        return f"Set the {name} and the {other_name} together, or leave both empty"
    return None


def geo_latitude(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The office's latitude (`_coordinate`); reads COMPANY_GEO_LONGITUDE."""
    return _coordinate(value, effective.get("COMPANY_GEO_LONGITUDE"), 90, "latitude", "longitude")


def geo_longitude(value: Any, effective: Mapping[str, Any]) -> Optional[str]:
    """The office's longitude (`_coordinate`); reads COMPANY_GEO_LATITUDE."""
    return _coordinate(value, effective.get("COMPANY_GEO_LATITUDE"), 180, "longitude", "latitude")


def opening_hours(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (no office hours shown) or specs the website's own parser reads (business_app.utils.opening_hours, the
    one parser of COMPANY_OPENING_HOURS): a spec it cannot read would be left out of the footer and the structured
    data without a word, so it is refused here, named."""
    from business_app.utils.opening_hours import unreadable_specs

    unreadable = unreadable_specs(value)
    if unreadable:
        named = ", ".join(f'"{spec}"' for spec in unreadable)
        return (
            f"Cannot read {named}: write days and times such as Mo-Sa 09:00-18:00, more than one separated by commas "
            "(Mo-Fr 09:00-18:00, Sa 10:00-16:00); days are Mo Tu We Th Fr Sa Su"
        )
    return None


# Search-engine and analytics ids (group `company`, section `search`): each is printed into every public page, inside a
# <script>, a URL or a meta tag, so a value that is set must be the bare id the service issues and nothing else.


def ga4_measurement_id(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (no Google Analytics) or a GA4 measurement id, "G-" and capitals/digits: base.html prints it inside the
    gtag <script> and the script's URL."""
    if value and not _matches(r"G-[A-Z0-9]+", value):
        return "Must be empty or a Google Analytics 4 measurement id, such as G-AB12CD34EF"
    return None


def yandex_metrica_id(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (no Yandex Metrica) or the counter's number: base.html prints it unquoted into the ym(...) call."""
    if value and not _matches(r"[1-9]\d*", value):
        return "Must be empty or a Yandex Metrica counter number, digits only, such as 98765432"
    return None


def site_verification_token(value: Any, _effective: Mapping[str, Any]) -> Optional[str]:
    """Empty (no meta tag) or the bare token a search console asks for: base.html prints the tag's name itself, so
    the "google-site-verification=" / "yandex-verification:" prefix the consoles show next to the token would be
    printed into the content and the check would fail."""
    if value and not _matches(r"[A-Za-z0-9_-]+", value):
        return (
            "Must be empty or the verification code alone (letters, digits, - and _), without the "
            "google-site-verification= or yandex-verification: prefix"
        )
    return None
