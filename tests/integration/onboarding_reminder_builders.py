"""Builders for the backend reminder kinds' send and sweep suites (plan 2026-12-10, Phase 4 onwards).

The nudge row and its events come from `nudge_builders` (`make_nudge`, `nudge_events`), the customer and the
clock from `reorder_reminder_builders` (`make_customer`, `at`), and the bot recorder from
`customer_notice_builders` (`bot_fixture`, `BOT_BLOCKED`): imported, never copied. This module adds only what the
send path needs on top: the modes switch, the event projection the send tests compare, the faked email-claim
store, the customer an address reminder is for, and the sweep's publish recorder (`published`), its run-then-send
driver (`drive`) and row readers (`only_nudge`, `only_nudges`). A test module imports a fixture by its `*_fixture` name.
"""

from datetime import datetime
from typing import Callable, List, Optional, Tuple

import pytest
from flask import current_app

from business_app.models.customer_nudge import CustomerNudge
from business_app.models.user import User
from business_app.services.onboarding_reminders import config as nudge_config
from tests.integration.customer_notice_builders import BOT_BLOCKED, bot_fixture  # noqa: F401  (re-exported)
from tests.integration.nudge_builders import make_nudge, nudge_events  # noqa: F401  (re-exported)
from tests.integration.reorder_reminder_builders import FakeRedis, at, link, make_customer  # noqa: F401  (re-exported)

CHAT = "770000001"  # not used for asserts: payloads read user.telegram_id


def event_rows(nudge: CustomerNudge) -> List[Tuple[str, Optional[int], Optional[str], Optional[str]]]:
    """`(kind, step, channel, detail)` of the row's events, oldest first: a projection of `nudge_events`."""
    return [(event.kind, event.step, event.channel, event.detail) for event in nudge_events(nudge)]


@pytest.fixture(name="nudge_modes")
def nudge_modes_fixture(monkeypatch) -> Callable[..., None]:
    """`nudge_modes(address="on")` sets the running app's `NUDGE_ADDRESS_MODE` for this test only, the value
    `current_nudge_config()` reads; likewise `registration_closed=` and `cart=`. The running app is read at the
    call, so a test on `pg_db` switches the Postgres app's config."""

    def set_modes(**modes: str) -> None:
        for kind, mode in modes.items():
            monkeypatch.setitem(current_app.config, nudge_config._MODE_KEYS[kind], mode)

    return set_modes


@pytest.fixture(name="nudge_email_claims")
def nudge_email_claims_fixture(monkeypatch) -> FakeRedis:
    """`nudge_email_claims`: the store of the reminder email's (nudge, touch) claims, faked: the `redis_client` of
    the module that owns the one claim rule (`reorder_reminders.messaging.claim_email_once`) becomes a `FakeRedis`,
    so no test claims in the Redis DBs that test runs share (the claims are held 31 days). A test that can reach a
    reminder email uses it."""
    from business_app.services.reorder_reminders import messaging

    fake = FakeRedis()
    monkeypatch.setattr(messaging, "redis_client", fake)
    return fake


@pytest.fixture(name="published")
def published_fixture(monkeypatch) -> List[Tuple[int, int, datetime]]:
    """`published`: every `(nudge_id, touch, expires)` the hourly run published, in order. The engine's one publish
    seam (`engine._publish`) becomes a recorder with its exact signature; no Celery task is published."""
    from business_app.services.onboarding_reminders import engine

    calls: List[Tuple[int, int, datetime]] = []

    def publish(nudge_id: int, touch: int, expires: datetime) -> None:
        calls.append((nudge_id, touch, expires))

    monkeypatch.setattr(engine, "_publish", publish)
    return calls


@pytest.fixture(name="drive")
def drive_fixture(published) -> Callable[[datetime], dict]:
    """`drive(now)`: one hourly run at `now`, then the send task's body (`messaging.send_touch`) for each touch that
    run published, at the same `now`, as a worker would run it. Returns the run's summary."""
    from business_app.services.onboarding_reminders import engine, messaging

    def run(now: datetime) -> dict:
        start = len(published)
        summary = engine.run_hourly(now=now)
        for nudge_id, touch, _expires in published[start:]:
            messaging.send_touch(nudge_id, touch, now=now)
        return summary

    return run


def only_nudges(user: User, kind: str, *, is_dry_run: Optional[bool] = None) -> List[CustomerNudge]:
    """`user`'s rows of `kind` (live and dry run, or only one set), oldest first, re-read from the database."""
    query = CustomerNudge.query.filter_by(user_id=user.id, kind=kind)
    if is_dry_run is not None:
        query = query.filter_by(is_dry_run=is_dry_run)
    return query.order_by(CustomerNudge.id).populate_existing().all()


def only_nudge(user: User, kind: str, *, is_dry_run: Optional[bool] = None) -> CustomerNudge:
    """`user`'s one row of `kind` (fails when there is none or more than one)."""
    rows = only_nudges(user, kind, is_dry_run=is_dry_run)
    assert len(rows) == 1, rows
    return rows[0]


def address_customer(db, **fields) -> User:
    """A self-registered Telegram customer in English with a phone and nothing else: no address, no order, no
    cart, last seen in the bot long ago. `fields` override `make_customer`'s arguments."""
    defaults = {
        "telegram": True,
        "language": "en",
        "registration_source": "telegram",
        "last_bot_interaction": at(0, 9),
    }
    return make_customer(db, **{**defaults, **fields})
