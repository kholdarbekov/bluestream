"""Postgres-only guarantees of migration c5e2a7d10b93 (customer_nudges, spec 2026-12-10 §10.1).

Runs the real migration on a throwaway database and asserts each rule BY NAME: a probe that breaks
two rules would otherwise pass against a schema that lacks the one under test.
"""

import itertools
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from business_app.models.customer_nudge import (
    BOT_LADDER_KINDS,
    NUDGE_CLOSE_REASONS,
    NUDGE_KINDS,
    NUDGE_STATUSES,
    ONBOARDING_STEPS,
    ONCE_EVER_NUDGE_KINDS,
    CustomerNudge,
)
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.models.user import User
from tests.integration.test_reorder_reminder_pg_constraints import (
    _delete_user_is_refused,
    _episode,
    _order,
    _user as _owner_user,
)
from tests.integration.test_sales_agent_pg_constraints import (
    _constraint_def,
    _index_def,
    _quoted_literals,
    _rollback_on_named_integrity,
)

pytestmark = pytest.mark.integration

TABLE = "customer_nudges"
NOW = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
STEP_OF = {
    "registration": "phone",
    "address_form": "address",
    "registration_closed": "phone",
    "address": "address",
    "cart": "checkout",
}
CLOSED = {"status": "closed", "closed_at": NOW, "close_reason": "expired"}
_phones = itertools.count(900000601)


def _user(pg_db):
    user = User(phone=f"+998{next(_phones)}", password_hash="not-a-real-hash", first_name="Kamola")
    pg_db.session.add(user)
    pg_db.session.commit()
    return user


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


@pytest.mark.parametrize(
    "name, values",
    [
        ("ck_customer_nudges_kind", NUDGE_KINDS),
        ("ck_customer_nudges_status", NUDGE_STATUSES),
        ("ck_customer_nudges_step", ONBOARDING_STEPS),
        ("ck_customer_nudges_close_reason", NUDGE_CLOSE_REASONS),
        ("ck_customer_nudges_bot_kinds_live", BOT_LADDER_KINDS),
    ],
)
def test_the_migrations_frozen_vocabulary_matches_the_model(pg_db, name, values):
    definition = _constraint_def(pg_db, TABLE, name)
    assert definition is not None and _quoted_literals(definition) == set(values)


def test_one_open_is_the_named_partial_index(pg_db):
    definition = _index_def(pg_db, "uq_customer_nudges_one_open")
    assert definition.startswith("CREATE UNIQUE INDEX uq_customer_nudges_one_open")
    assert "(user_id, kind, is_dry_run)" in definition and "'open'" in definition


def test_once_ever_is_the_named_partial_index(pg_db):
    definition = _index_def(pg_db, "uq_customer_nudges_once_ever")
    assert "(user_id, kind)" in definition
    assert _quoted_literals(definition) == set(ONCE_EVER_NUDGE_KINDS) and "NOT is_dry_run" in definition


def test_second_open_live_cart_is_refused_by_name(pg_db):
    user = _user(pg_db)
    pg_db.session.add(_nudge(user))
    pg_db.session.commit()
    _rollback_on_named_integrity(
        pg_db, _nudge(user, anchor_at=NOW + timedelta(hours=1)), "uq_customer_nudges_one_open"
    )


def test_second_live_once_ever_row_is_refused_by_name(pg_db):
    user = _user(pg_db)
    pg_db.session.add(_nudge(user, "address", **CLOSED))
    pg_db.session.commit()
    _rollback_on_named_integrity(
        pg_db, _nudge(user, "address", anchor_at=NOW + timedelta(days=1)), "uq_customer_nudges_once_ever"
    )


def test_same_user_kind_anchor_and_mode_twice_is_refused_by_name(pg_db):
    user = _user(pg_db)
    pg_db.session.add(_nudge(user, **CLOSED))
    pg_db.session.commit()
    _rollback_on_named_integrity(pg_db, _nudge(user, **CLOSED), "uq_customer_nudges_user_kind_anchor_mode")


@pytest.mark.parametrize(
    "kind, columns, constraint",
    [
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
    ],
)
def test_rows_outside_the_rules_are_refused_by_name(pg_db, kind, columns, constraint):
    _rollback_on_named_integrity(pg_db, _nudge(_user(pg_db), kind, **columns), constraint)


def test_a_dry_run_address_row_beside_a_live_one_commits(pg_db):
    user = _user(pg_db)
    pg_db.session.add_all(
        [
            _nudge(user, "address", **CLOSED),
            _nudge(user, "address", is_dry_run=True, anchor_at=NOW + timedelta(days=1)),
        ]
    )
    pg_db.session.commit()
    assert CustomerNudge.query.filter_by(user_id=user.id, kind="address").count() == 2


def test_deleting_a_customer_with_a_nudge_fails_loudly(pg_db):
    user = _user(pg_db)
    pg_db.session.add(_nudge(user))
    pg_db.session.commit()
    _delete_user_is_refused(pg_db, user.id, "fk_customer_nudges_user_id")


def test_the_migrated_table_matches_the_model_one_for_one(pg_db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    def include_object(obj, name, type_, reflected, compare_to):
        if type_ == "table":
            return name == TABLE
        return obj.table.name == TABLE

    context = MigrationContext.configure(
        pg_db.session.connection(),
        opts={"compare_type": True, "compare_server_default": True, "include_object": include_object},
    )
    assert compare_metadata(context, pg_db.metadata) == []


def test_the_event_link_index_exists(pg_db):
    assert "(nudge_id, created_at)" in _index_def(pg_db, "ix_reorder_reminder_events_nudge_created")


@pytest.mark.parametrize(
    "parents, is_dry_run, constraint",
    [
        ("both", False, "ck_reorder_reminder_events_one_parent"),
        ("none", True, "ck_reorder_reminder_events_unlinked_is_real"),
    ],
)
def test_an_event_has_at_most_one_parent_and_an_orphan_is_real(pg_db, parents, is_dry_run, constraint):
    user = _owner_user(pg_db)
    columns = {"user_id": user.id, "kind": "stop", "is_dry_run": is_dry_run}
    if parents == "both":
        nudge = _nudge(user)
        episode = _episode(user, _order(pg_db, user))
        pg_db.session.add_all([nudge, episode])
        pg_db.session.commit()
        columns.update(episode_id=episode.id, nudge_id=nudge.id)
    _rollback_on_named_integrity(pg_db, ReorderReminderEvent(**columns), constraint)


def test_a_nudge_linked_dry_run_event_commits(pg_db):
    user = _user(pg_db)
    nudge = _nudge(user, is_dry_run=True)
    pg_db.session.add(nudge)
    pg_db.session.commit()
    pg_db.session.add(
        ReorderReminderEvent(user_id=user.id, nudge_id=nudge.id, is_dry_run=True, kind="reminder_simulated")
    )
    pg_db.session.commit()

    assert ReorderReminderEvent.query.filter_by(nudge_id=nudge.id, is_dry_run=True).count() == 1


def test_deleting_a_nudge_with_events_fails_loudly(pg_db):
    from sqlalchemy.exc import IntegrityError

    user = _user(pg_db)
    nudge = _nudge(user)
    pg_db.session.add(nudge)
    pg_db.session.commit()
    pg_db.session.add(ReorderReminderEvent(user_id=user.id, nudge_id=nudge.id, kind="opened"))
    pg_db.session.commit()

    with pytest.raises(IntegrityError) as exc_info:
        pg_db.session.execute(text("DELETE FROM customer_nudges WHERE id = :id"), {"id": nudge.id})
        pg_db.session.flush()
    assert exc_info.value.orig.diag.constraint_name == "fk_reorder_reminder_events_nudge_id"
    pg_db.session.rollback()
