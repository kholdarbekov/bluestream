"""Reading the customer-kind shadow (Phase 2, Task 9): one app context per served request, as gunicorn and Celery's
ContextTask give, so the teardown flush runs; its lines read back as their fields."""

import logging
import re
from datetime import date, datetime

from business_app import db
from business_app.models.user import UserAddress
from business_app.services import customer_kind_shadow

SHADOW_LOGGER = logging.getLogger(customer_kind_shadow.__name__)
FIELDS = (
    "decision",
    "match",
    "old",
    "new",
    "user_id",
    "address_id",
    "order_id",
    "contract_old",
    "contract_new",
    "expected_diff",
    "site",
)
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?")
# Random tokens only: a hyphenated uuid, or a run of 8+ hex characters with at least one letter a-f (a uuid hex or
# its slice). An all-digit run is never masked, so money written as text, phones and ids stay exact.
_RANDOM = re.compile(
    r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b"
    r"|\b(?=[0-9A-Fa-f]*[A-Fa-f])[0-9A-Fa-f]{8,}\b"
)


def served(app, call):
    """`call(client)` in an app context of its own. At its exit Flask's teardown runs, the shadow's flush first.
    Commit the world before serving: on SQLite the request's session shares the test's connection."""
    with app.app_context():
        return call(app.test_client(use_cookies=False))


def extra_address(user, title):
    """Another pinned, in-zone address of `user`, made AFTER its contract: so no contract is bound to it."""
    address = UserAddress(
        user_id=user.id,
        title=title,
        full_address=f"{title} 1",
        street_address=f"{title} 1",
        city="Tashkent",
        latitude=41.31,
        longitude=69.28,
    )
    db.session.add(address)
    db.session.commit()
    return address


def shadow_lines(records):
    """Each `customer_kind_shadow decision=...` record as `{field: extra value, "level": levelno}`."""
    return [
        dict({field: getattr(r, field) for field in FIELDS}, level=r.levelno)
        for r in records
        if r.getMessage().startswith("customer_kind_shadow decision=")
    ]


def shadow_errors(records):
    return [r for r in records if r.getMessage().startswith("customer_kind_shadow_error ")]


def flush_lines(records):
    """Each per-flush `customer_kind_shadow_flush` record as `{records, dropped, duration_ms}` (its extra values)."""
    return [
        {field: getattr(r, field) for field in ("records", "dropped", "duration_ms")}
        for r in records
        if r.getMessage().startswith("customer_kind_shadow_flush ")
    ]


def comparable(value):
    """`value` with clock readings and random tokens (uuids, hex runs with a letter) masked, so two runs of one world
    compare equal. Numbers stay exact, inside strings too: money, phones and ids never hide behind a mask."""
    if isinstance(value, (datetime, date)):
        return "<time>"
    if isinstance(value, str):
        return _RANDOM.sub("<random>", _TIME.sub("<time>", value))
    if isinstance(value, dict):
        return {key: comparable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [comparable(item) for item in value]
    return value
