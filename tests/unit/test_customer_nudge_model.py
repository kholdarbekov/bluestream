"""SQLite guarantees of the customer_nudges table (spec 2026-12-10 §10.1, contract C-4)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from business_app.models.customer_nudge import (
    BACKEND_NUDGE_KINDS,
    BOT_LADDER_KINDS,
    NUDGE_CLOSE_REASONS,
    NUDGE_KINDS,
    NUDGE_STATUSES,
    ONBOARDING_STEPS,
    ONCE_EVER_NUDGE_KINDS,
    CustomerNudge,
)
from shared.constants import NUDGE_REASON_CODES

pytestmark = pytest.mark.unit
NOW = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
STEP_OF = {
    "registration": "phone",
    "address_form": "address",
    "registration_closed": "phone",
    "address": "address",
    "cart": "checkout",
}
CLOSED = {"status": "closed", "closed_at": NOW, "close_reason": "expired"}


def _nudge(user, kind="cart", /, *, anchor_at=NOW, is_dry_run=False, status="open", **columns):
    values = {
        "user_id": user.id,
        "kind": kind,
        "anchor_at": anchor_at,
        "step": STEP_OF[kind],
        "status": status,
        "is_dry_run": is_dry_run,
    }
    values.update(columns)
    return CustomerNudge(**values)


def test_the_vocabularies_are_the_specs():
    assert NUDGE_KINDS == ("registration", "address_form", "registration_closed", "address", "cart")
    assert set(BOT_LADDER_KINDS) | set(BACKEND_NUDGE_KINDS) == set(NUDGE_KINDS)
    assert not set(BOT_LADDER_KINDS) & set(BACKEND_NUDGE_KINDS)
    assert set(ONCE_EVER_NUDGE_KINDS) == {"address", "registration_closed"} < set(BACKEND_NUDGE_KINDS)
    assert ONBOARDING_STEPS == ("phone", "address", "checkout")
    assert NUDGE_STATUSES == ("open", "closed")
    assert len(NUDGE_CLOSE_REASONS) == 15 and "form_ladder" not in NUDGE_CLOSE_REASONS
    assert NUDGE_REASON_CODES == ("price", "delivery_time", "payment", "phone_or_location", "just_looking", "later")


def test_a_new_row_gets_the_defaults(db, sample_user):
    row = _nudge(sample_user)
    db.session.add(row)
    db.session.commit()
    assert (row.touches_sent, row.is_dry_run, row.holdout, row.next_due_at, row.closed_at) == (0, False, False, None, None)


def test_raw_sql_gets_the_server_defaults(db, sample_user):
    db.session.execute(
        text(
            "INSERT INTO customer_nudges (user_id, kind, anchor_at, step, status, created_at, updated_at) "
            "VALUES (:uid, 'cart', :at, 'checkout', 'open', :at, :at)"
        ),
        {"uid": sample_user.id, "at": NOW},
    )
    row = db.session.execute(text("SELECT touches_sent, is_dry_run, holdout FROM customer_nudges")).one()
    assert tuple(row) == (0, 0, 0)


def test_one_open_row_per_kind_and_mode(db, sample_user):
    db.session.add_all([_nudge(sample_user), _nudge(sample_user, is_dry_run=True, anchor_at=NOW + timedelta(hours=1))])
    db.session.commit()
    db.session.add(_nudge(sample_user, anchor_at=NOW + timedelta(hours=2)))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        db.session.commit()
    db.session.rollback()


def test_a_closed_cart_episode_does_not_block_the_next(db, sample_user):
    db.session.add(_nudge(sample_user, **CLOSED))
    db.session.commit()
    db.session.add(_nudge(sample_user, anchor_at=NOW + timedelta(days=5)))
    db.session.commit()
    assert CustomerNudge.query.filter_by(user_id=sample_user.id, kind="cart").count() == 2


@pytest.mark.parametrize("kind", ONCE_EVER_NUDGE_KINDS)
def test_a_second_live_once_ever_row_is_refused_even_after_the_first_closed(db, sample_user, kind):
    db.session.add(_nudge(sample_user, kind, **CLOSED))
    db.session.commit()
    db.session.add(_nudge(sample_user, kind, anchor_at=NOW + timedelta(days=5)))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        db.session.commit()
    db.session.rollback()


@pytest.mark.parametrize("kind", ONCE_EVER_NUDGE_KINDS)
def test_dry_run_once_ever_rows_are_outside_the_rule(db, sample_user, kind):
    db.session.add_all(
        [
            _nudge(sample_user, kind, **CLOSED),
            _nudge(sample_user, kind, is_dry_run=True, anchor_at=NOW + timedelta(days=1), **CLOSED),
            _nudge(sample_user, kind, is_dry_run=True, anchor_at=NOW + timedelta(days=2)),
        ]
    )
    db.session.commit()
    assert CustomerNudge.query.filter_by(user_id=sample_user.id, kind=kind).count() == 3


def test_one_row_per_user_kind_anchor_and_mode(db, sample_user):
    db.session.add(_nudge(sample_user, **CLOSED))
    db.session.commit()
    db.session.add(_nudge(sample_user, **CLOSED))
    with pytest.raises(IntegrityError, match="UNIQUE"):
        db.session.commit()
    db.session.rollback()


ROWS_OUTSIDE_THE_RULES = [
    ("cart", {"kind": "sms"}, "ck_customer_nudges_kind"),
    ("cart", {"status": "paused"}, "ck_customer_nudges_status"),
    ("cart", {"step": "1"}, "ck_customer_nudges_step"),
    ("cart", {**CLOSED, "close_reason": "form_ladder"}, "ck_customer_nudges_close_reason"),
    ("cart", {"status": "closed", "close_reason": "expired"}, "ck_customer_nudges_closed"),
    ("cart", {"status": "closed", "closed_at": NOW}, "ck_customer_nudges_closed"),
    ("cart", {"closed_at": NOW, "close_reason": "expired"}, "ck_customer_nudges_closed"),
    ("registration", {"is_dry_run": True}, "ck_customer_nudges_bot_kinds_live"),
    ("address_form", {"is_dry_run": True}, "ck_customer_nudges_bot_kinds_live"),
    ("cart", {"touches_sent": -1}, "ck_customer_nudges_touches"),
]


@pytest.mark.parametrize("kind, columns, constraint", ROWS_OUTSIDE_THE_RULES)
def test_rows_outside_the_rules_are_refused(db, sample_user, kind, columns, constraint):
    db.session.add(_nudge(sample_user, kind, **columns))
    with pytest.raises(IntegrityError, match=constraint):
        db.session.commit()
    db.session.rollback()


@pytest.mark.parametrize("reason", NUDGE_CLOSE_REASONS)
def test_every_close_reason_is_accepted(db, sample_user, reason):
    db.session.add(_nudge(sample_user, **{**CLOSED, "close_reason": reason}))
    db.session.commit()


def test_customer_nudge_is_exported_from_the_models_package():
    from business_app.models import CustomerNudge as exported

    assert exported is CustomerNudge
