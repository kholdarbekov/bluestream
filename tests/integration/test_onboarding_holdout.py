"""Who is held out of the address and checkout reminders (spec 2026-12-10 §11, D9; contract C-7): the first
decision for a person wins, read from the earliest live address/cart row of the cluster, else the hash."""

from datetime import datetime, timedelta

import pytest

from business_app.services.onboarding_reminders.config import NudgeConfig
from business_app.services.onboarding_reminders.holdout import holdout_for, is_held_out, person_key
from shared.business_config import NUDGE_DEFAULTS
from tests.integration.nudge_builders import NOW, make_nudge
from tests.integration.reorder_reminder_builders import TASHKENT, link, make_customer

pytestmark = pytest.mark.integration


def T(d, h, m=0):
    """A local instant in December 2026."""
    return datetime(2026, 12, d, h, m, tzinfo=TASHKENT)


def cfg(**over):
    return NudgeConfig.from_mapping({**NUDGE_DEFAULTS, **over})


def test_a_first_episode_hashes_the_person_key(db):
    a = make_customer(db, telegram=True)
    assert holdout_for(a.id, [a.id], cfg(NUDGE_HOLDOUT_PERCENT=100), NOW) is True
    assert holdout_for(a.id, [a.id], cfg(NUDGE_HOLDOUT_PERCENT=0), NOW) is False


def test_the_first_decision_wins_after_a_later_link(db):
    a = make_customer(db, telegram=True)
    make_nudge(db, a, "address", status="closed", holdout=True, created_at=NOW - timedelta(days=5))
    b = make_customer(db, telegram=True)
    link(db, a, b)
    assert holdout_for(b.id, sorted([a.id, b.id]), cfg(NUDGE_HOLDOUT_PERCENT=0), NOW) is True


def test_the_earliest_live_row_is_the_one_copied(db):
    a = make_customer(db, telegram=True)
    make_nudge(db, a, "cart", status="closed", holdout=False, created_at=NOW - timedelta(days=9))
    make_nudge(db, a, "address", holdout=True, created_at=NOW - timedelta(days=2))
    assert holdout_for(a.id, [a.id], cfg(NUDGE_HOLDOUT_PERCENT=100), NOW) is False


def test_dry_run_rows_never_decide(db):
    a = make_customer(db, telegram=True)
    make_nudge(db, a, "address", is_dry_run=True, holdout=True, created_at=NOW - timedelta(days=3))
    assert holdout_for(a.id, [a.id], cfg(NUDGE_HOLDOUT_PERCENT=0), NOW) is False


def test_bot_kind_rows_never_decide(db):
    a = make_customer(db, telegram=True)
    make_nudge(db, a, "address_form", holdout=True, created_at=NOW - timedelta(days=3))
    assert holdout_for(a.id, [a.id], cfg(NUDGE_HOLDOUT_PERCENT=0), NOW) is False


def test_no_holdout_after_the_until_date(db):
    a = make_customer(db, telegram=True)
    until = cfg(NUDGE_HOLDOUT_PERCENT=100, NUDGE_HOLDOUT_UNTIL="2026-12-10")
    assert holdout_for(a.id, [a.id], until, NOW) is False  # NOW is 2026-12-11 local
    assert holdout_for(a.id, [a.id], until, T(10, 17)) is True  # the until day itself still holds out


def test_a_linked_person_hashes_the_canonical_key_not_an_account_key(db):
    a = make_customer(db, telegram=True)
    b = make_customer(db, telegram=True)
    canonical = link(db, a, b)
    canonical_key = person_key(("canonical", canonical.id))
    # A percent where the canonical bucket differs from an account's own bucket proves which key was hashed.
    for user in (a, b):
        for percent in range(1, 101):
            if is_held_out(canonical_key, percent) != is_held_out(person_key(("user", user.id)), percent):
                expected = is_held_out(canonical_key, percent)
                assert holdout_for(user.id, sorted([a.id, b.id]), cfg(NUDGE_HOLDOUT_PERCENT=percent), NOW) is expected
                return
    raise AssertionError("no percent separates the canonical key from the account keys")
