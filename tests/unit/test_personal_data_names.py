"""One personal-data rule (shared/personal_data.py), unioned with the secret rule (shared/secret_scrub.py), for every
log sink (spec 2026-11-23 §4.5, Q9).

The name table is the spec's two lists, verbatim, plus the accepted over-hides. The rules themselves are imported,
never restated here.
"""

import logging

import pytest

from business_app.utils.logging_config import SecuritySensitiveFilter, StructuredFormatter
from shared.personal_data import names_personal_data
from shared.secret_scrub import REDACTED, hide_in_text, hide_named, names_a_secret, names_hidden

pytestmark = pytest.mark.unit

# spec §4.5 "Hidden, for example", then the harmless over-hides spec §9 accepts.
HIDDEN = [
    "full_address",
    "fullAddress",
    "addresses",
    "delivery_address",
    "street_address",
    "house_number",
    "landmark",
    "apartment_number",
    "entrance",
    "floor_number",
    "intercom",
    "door_code",
    "latitude",
    "lng",
    "coords",
    "location",
    "phone",
    "phones",
    "phone_number",
    "customerPhone",
    "email",
    "username",
    "delivery_instructions",
    "deliveryInstructions",
    "birth_date",
    "first_name",
    "cardholder_name",
    "tax_id",
    "place_label",
    "delivery_notes",
    "search",
    "q",
    "address_title",
    "phone_masked",
    "storage_location",
]

# spec §4.5 "Readable, for example" (telegram_id and chat_id: owner answer Q9-a).
READABLE = [
    "id",
    "user_id",
    "address_id",
    "address_ids",
    "addressIdA",
    "delivery_address_id",
    "deliveryAddressId",
    "address_group_id",
    "address_count",
    "address_updated_at",
    "location_source",
    "address_type",
    "phone_verified",
    "is_phone_verified",
    "has_address",
    "email_notifications_enabled",
    "ip_address",
    "telegram_id",
    "chat_id",
    "district",
    "city",
    "country",
    "postal_code",
    "title",
    "name",
    "product_name",
    "holder",
    "notes",
    "comment",
    "message",
    "text",
    "status",
    "user_agent",
    "point_source",
    "confirm_duplicate",
]


def test_names_personal_data_matches_the_table():
    assert {name: names_personal_data(name) for name in HIDDEN + READABLE} == {
        **{name: True for name in HIDDEN},
        **{name: False for name in READABLE},
    }


@pytest.mark.parametrize("name", HIDDEN + READABLE + ["password", "access_token", "otp_code", "sms_code", "session"])
def test_names_hidden_is_the_union(name):
    assert names_hidden(name) is (names_a_secret(name) or names_personal_data(name))


def test_none_and_empty_stay_only_under_personal_names():
    """A refusal log says the latitude was null; a secret's emptiness is never told."""
    assert hide_named({"latitude": None, "landmark": "", "password": None, "token": ""}) == {
        "latitude": None,
        "landmark": "",
        "password": REDACTED,
        "token": REDACTED,
    }


def test_hide_named_reaches_arrays_nested_lists_and_camel_case():
    """Review Focus 3: a top-level JSON array, an address nested in a list, camelCase names."""
    assert hide_named([{"full_address": "Chilonzor 9", "id": 3}]) == [{"full_address": REDACTED, "id": 3}]
    assert hide_named({"items": [{"address": {"street": "x"}, "qty": 2}]}) == {
        "items": [{"address": REDACTED, "qty": 2}]
    }
    assert hide_named({"fullAddress": "x", "deliveryAddressId": 7, "latitude": None, "landmark": ""}) == {
        "fullAddress": REDACTED,
        "deliveryAddressId": 7,
        "latitude": None,
        "landmark": "",
    }


def test_hide_in_text_hides_both_pair_forms():
    assert hide_in_text("phone=+998901112233 id=4") == "phone=[REDACTED] id=4"
    assert (
        hide_in_text("{'full_address': 'Chilonzor 9, 12-uy', 'user_id': 5}")
        == "{'full_address': '[REDACTED]', 'user_id': 5}"
    )
    assert hide_in_text("Error: not found") == "Error: not found"


@pytest.mark.parametrize(
    "text, hidden",
    [
        ("saved address: Chilonzor 9", "saved address: [REDACTED]"),
        ("address: Amir Temur ko'chasi 12, kv 4", "address: [REDACTED], kv 4"),
        ("address: ул. Амира Темура 12; позвонить", "address: [REDACTED]; позвонить"),
        ("first_name: O'tkir Karimov | order 5", "first_name: [REDACTED] | order 5"),
        ("full_name: Олим Каримов\nnext line", "full_name: [REDACTED]\nnext line"),
        ("address: Chilonzor 9, order_id: 41", "address: [REDACTED], order_id: 41"),
        ("phone: +998 90 111 22 33 id: 4", "phone: [REDACTED] id: 4"),
        ("(address: Bobur 3 (Yunusobod) dom) done", "(address: [REDACTED]) done"),
        ("{'landmark': Domofon 45}", "{'landmark': [REDACTED]}"),
        ("address = Chilonzor 9 ok, id=4", "address = [REDACTED], id=4"),
        ("address=Chilonzor 9 ok, id=4", "address=[REDACTED], id=4"),
        ("GET /x?phone=998901112233&id=4 sent", "GET /x?phone=[REDACTED]&id=4 sent"),
        ("token=abc123&id=4", "token=[REDACTED]&id=4"),
        ("'saved address: Chilonzor 9'", "'saved address: [REDACTED]'"),
        ("'Retried with api_key=abc123 for order TG_1'", "'Retried with api_key=[REDACTED]'"),
        # A pair after `,` `|` `(` (review fix round 2)
        ("user=5,password=hunter2", "user=5,password=[REDACTED]"),
        ("id=1,token=abc123", "id=1,token=[REDACTED]"),
        ("retry(code=1,api_key=sk_live_9)", "retry(code=[REDACTED],api_key=[REDACTED])"),
        ("a=1|phone=+99890", "a=1|phone=[REDACTED]"),
        ("lat=41.3,lng=69.2", "lat=[REDACTED],lng=[REDACTED]"),
        # A tuple or a list is one value
        ("location: (41.3, 69.2) id: 3", "location: [REDACTED] id: 3"),
        ("coords=(41.3, 69.2)", "coords=[REDACTED]"),
        ("coordinates=(41.311, 69.279) for order 5", "coordinates=[REDACTED]"),
        ("{'coords': (41.3, 69.2), 'id': 3}", "{'coords': [REDACTED], 'id': 3}"),
        ("location=[41.3, 69.2]", "location=[REDACTED]"),
        ("pin=(41.3,69.2)", "pin=[REDACTED]"),
        # Nothing written after `=` is not an empty value: it is hidden
        ("latitude= then", "latitude= [REDACTED]"),
        # A value after `=` and a space or a tab (review fix round 3)
        ("phone= +998901112233", "phone= [REDACTED]"),
        ("latitude= 41.3", "latitude= [REDACTED]"),
        ("full_address= Chilonzor 9-kvartal", "full_address= [REDACTED]"),
        ("phone=\t+998901112233", "phone=\t[REDACTED]"),
        ("latitude= id=4", "latitude=[REDACTED] id=4"),
        # Nested sequences are one value, to their balanced end
        ("coordinates: [[69.2, 41.3], [69.3, 41.4]]", "coordinates: [REDACTED]"),
        (
            '{"type": "Polygon", "coordinates": [[[69.2, 41.3], [69.3, 41.4]]], "id": 3}',
            '{"type": "Polygon", "coordinates": [REDACTED], "id": 3}',
        ),
        ("location: ((41.3, 69.2), 'x') id: 3", "location: [REDACTED] id: 3"),
        ("coords=[[1, 2], [3, 4]] id=5", "coords=[REDACTED] id=5"),
        # Postgres' unique-violation detail
        ("DETAIL:  Key (phone)=(+998901112233) already exists.", "DETAIL:  Key (phone)=[REDACTED]"),
        # A pair inside a value that stays is still found
        (
            '{"items": [{"address": "x", "qty": 2}], "note": "call phone: +998901112233"}',
            '{"items": [{"address": "[REDACTED]", "qty": 2}], "note": "call phone: [REDACTED]"}',
        ),
    ],
)
def test_hide_in_text_hides_an_unquoted_value_to_the_end_of_its_clause(text, hidden):
    """An unquoted value runs to its clause's end: `,` `;` `|` a newline, a closing bracket or quote it did not open
    (a quote inside a word stays: ko'chasi, O'tkir), or the next pair; a query's value ends at `&` as well."""
    assert hide_in_text(text) == hidden


def test_hide_in_text_keeps_a_json_line_json():
    line = '{"landmark": "Domofon \\"45\\"", "latitude": null, "user_id": 5, "telegram_id": "777"}'

    assert hide_in_text(line) == '{"landmark": "[REDACTED]", "latitude": null, "user_id": 5, "telegram_id": "777"}'


def test_hide_in_text_hides_an_unclosed_quote_to_the_end_in_linear_time():
    """A quote that never closes (every later quote escaped) hides the rest of the string in one match. Linear by
    construction (each piece of a value starts with its own character; an unclosed quote runs to the end); the bound
    is 20x what a 300 000-character string takes, so it never flakes and still catches a quadratic scan (minutes)."""
    import time

    hostile = "phone: '" + "a: \\'x " * 40_000

    started = time.perf_counter()
    hidden = hide_in_text(hostile)
    elapsed = time.perf_counter() - started

    assert hidden == f"phone: '{REDACTED}"
    assert elapsed < 10.0, f"hiding took {elapsed:.2f}s"


@pytest.mark.parametrize(
    "hostile, hidden",
    [
        ("coordinates: " + "[" * 200_000 + "]" * 200_000, "coordinates: [REDACTED]"),
        ("coordinates: " + "[" * 300_000, None),
        ("location: " + "(1, " * 100_000, None),
        ("location: (" * 60_000, None),
    ],
    ids=["deep-balanced", "deep-unclosed", "open-tuples", "many-pairs"],
)
def test_nested_sequences_are_hidden_in_linear_time(hostile, hidden):
    """A depth counter over the text, computed once: deep or unclosed nesting stays linear (10 s bound, ~0.1 s run)."""
    import time

    started = time.perf_counter()
    result = hide_in_text(hostile)
    elapsed = time.perf_counter() - started

    if hidden is not None:
        assert result == hidden
    assert "1, 1" not in result
    assert elapsed < 10.0, f"hiding took {elapsed:.2f}s"


def _logged_line(logger_name, *args, method="warning", **kwargs):
    """One record through production's filter and formatter, as the file handlers write it."""
    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = _Capture(level=logging.DEBUG)
    handler.addFilter(SecuritySensitiveFilter())
    handler.setFormatter(StructuredFormatter())
    logger = logging.getLogger(logger_name)
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        getattr(logger, method)(*args, **kwargs)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    [line] = lines
    return line


def test_the_log_filter_hides_messages_and_extras():
    import json

    record = json.loads(
        _logged_line(
            "tests.personal_data",
            "saved address: %s",
            "Chilonzor 9",
            extra={"payload": {"landmark": "Domofon 45", "order_id": 9}},
        )
    )

    assert record["message"] == f"saved address: {REDACTED}"
    assert record["payload"] == {"landmark": REDACTED, "order_id": 9}


def test_the_log_filter_hides_a_string_extra_by_its_name_and_its_text():
    import json

    record = json.loads(
        _logged_line(
            "tests.personal_data",
            "refused",
            extra={"phone": "+998901112233", "detail": "phone=+998901112233", "telegram_id": "777"},
        )
    )

    assert (record["phone"], record["detail"], record["telegram_id"]) == (REDACTED, f"phone={REDACTED}", "777")


class _RaisingEq:
    """A value that cannot be compared (`==` raises)."""

    def __eq__(self, other):
        raise RuntimeError("no comparing")

    __hash__ = object.__hash__


class _NoTruth:
    """A SQLAlchemy-expression-like value: `==` builds an object whose truth is undefined."""

    def __eq__(self, other):
        return self

    def __bool__(self):
        raise TypeError("Boolean value of this clause is not defined")

    __hash__ = object.__hash__


def _cyclic():
    payload = {"order_id": 9}
    payload["self"] = payload
    return payload


@pytest.mark.parametrize(
    "name, value",
    [("payload", _cyclic()), ("latitude", _RaisingEq()), ("phone", _NoTruth())],
    ids=["cyclic", "raising-eq", "undefined-truth"],
)
def test_the_log_filter_never_raises_into_the_log_call_and_hides_what_it_cannot_read(name, value):
    import json

    record = json.loads(_logged_line("tests.personal_data", "refused", extra={name: value, "order_id": 9}))

    assert (record["message"], record[name], record["order_id"]) == ("refused", REDACTED, 9)


def _integrity_error():
    """A real SQLAlchemy IntegrityError as Postgres raises it for a duplicate phone (statement, parameters, detail)."""
    from sqlalchemy.exc import IntegrityError

    detail = (
        'duplicate key value violates unique constraint "uq_users_phone"\nDETAIL:  Key (phone)=(%s) already exists.'
    )
    statement = "INSERT INTO users (phone, full_address) VALUES (%(phone)s, %(full_address)s)"
    parameters = {"phone": RAW_PHONE, "full_address": RAW_LINE}
    return IntegrityError(statement, parameters, Exception(detail % RAW_PHONE))


RAW_PHONE = "+998901112233"
RAW_LINE = "Chilonzor 9-kvartal, 12-uy"


def _raise_integrity_error():
    raise _integrity_error()


def test_an_exceptions_text_and_traceback_are_hidden_in_a_json_line():
    import json

    try:
        _raise_integrity_error()
    except Exception:
        line = _logged_line("tests.personal_data", "could not save the customer", method="exception")

    assert RAW_PHONE not in line and "Chilonzor" not in line
    exception = json.loads(line)["exception"]
    assert exception["type"] == "IntegrityError"
    assert "Key (phone)=[REDACTED]\n" in exception["message"]
    assert "'phone': '[REDACTED]', 'full_address': '[REDACTED]'" in exception["message"]
    assert any("Key (phone)=[REDACTED]" in part for part in exception["traceback"])


def test_an_exceptions_traceback_is_hidden_in_a_plain_line():
    """The console's human format writes the traceback from `exc_text`."""
    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = _Capture(level=logging.DEBUG)
    handler.addFilter(SecuritySensitiveFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger = logging.getLogger("tests.personal_data.plain")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        try:
            _raise_integrity_error()
        except Exception:
            logger.exception("could not save the customer")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)

    [line] = lines
    assert RAW_PHONE not in line and "Chilonzor" not in line
    assert "Key (phone)=[REDACTED]\n" in line


@pytest.mark.parametrize("logger_name", ["security", "performance", "business", "database", "flask.app", "celery"])
def test_every_handler_production_logging_sets_up_carries_the_filter(app, logger_name):
    handlers = logging.getLogger(logger_name).handlers

    assert handlers
    assert all(any(isinstance(f, SecuritySensitiveFilter) for f in handler.filters) for handler in handlers)


def test_a_record_is_filtered_once_however_many_handlers_carry_the_filter(monkeypatch):
    import json

    from business_app.utils import logging_config

    calls = []
    real = logging_config.hide_in_text
    monkeypatch.setattr(logging_config, "hide_in_text", lambda text, *a, **k: calls.append(text) or real(text, *a, **k))
    record = logging.LogRecord("tests", logging.WARNING, __file__, 1, "saved address: %s", ("Chilonzor 9",), None)
    record.payload = {"landmark": "Domofon 45"}

    first, second = SecuritySensitiveFilter(), SecuritySensitiveFilter()
    assert first.filter(record)
    one_pass = list(calls)
    assert second.filter(record) and first.filter(record)

    assert one_pass[0] == "saved address: Chilonzor 9" and calls == one_pass
    assert record.getMessage() == f"saved address: {REDACTED}"
    line = json.loads(StructuredFormatter().format(record))
    assert line["payload"] == {"landmark": REDACTED}
    assert not [key for key in line if "filtered" in key]


def test_a_message_cached_raw_by_an_unfiltered_handler_never_reaches_the_json_line():
    """`logging.Formatter.format` caches the raw message on the record (`record.message`); a filtered JSON handler after
    it must still write the hidden one."""
    import json

    lines = []

    class _Capture(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    plain = _Capture(level=logging.DEBUG)
    plain.setFormatter(logging.Formatter("%(message)s"))
    structured = _Capture(level=logging.DEBUG)
    structured.addFilter(SecuritySensitiveFilter())
    structured.setFormatter(StructuredFormatter())
    logger = logging.getLogger("tests.personal_data.stale")
    level = logger.level
    logger.addHandler(plain)
    logger.addHandler(structured)
    logger.setLevel(logging.DEBUG)
    try:
        logger.warning("saved address: %s", "Chilonzor 9")
    finally:
        logger.removeHandler(plain)
        logger.removeHandler(structured)
        logger.setLevel(level)

    record = json.loads(lines[1])
    assert record["message"] == f"saved address: {REDACTED}"
    assert "Chilonzor" not in lines[1]


def test_an_extra_cannot_mark_a_record_as_already_filtered():
    import json

    record = json.loads(
        _logged_line("tests.personal_data", "saved address: %s", "Chilonzor 9", extra={"_secret_scrub_filtered": True})
    )

    assert record["message"] == f"saved address: {REDACTED}"
