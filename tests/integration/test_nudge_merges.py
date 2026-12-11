"""Task 11: an account merge moves customer nudges (and their events) to the survivor (spec §10 Merges).

Every case goes through `auto_link_accounts`, the entry every merge caller uses (the same `_merge` as
test_reorder_reminder_merges). On Postgres the RESTRICT FK `fk_customer_nudges_user_id` and the once-ever
unique index would fail a merge that missed a row.
"""

from datetime import timedelta

import pytest

from business_app.models.customer_nudge import ONCE_EVER_NUDGE_KINDS, CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from tests.integration.nudge_builders import NOW, event_tuples, make_nudge, nudge_state, sent_event
from tests.integration.reorder_reminder_builders import sends_fixture, store_fixture  # noqa: F401
from tests.integration.test_reorder_reminder_merges import DIRECTIONS, _account, _merge

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("label, primary_source, secondary_source", DIRECTIONS, ids=[r[0] for r in DIRECTIONS])
def test_merge_moves_nudges_and_their_events_to_the_survivor(store, sends, label, primary_source, secondary_source):
    primary = _account(store, primary_source, "Keep", -500)
    secondary = _account(store, secondary_source, "Gone", -300)
    row = make_nudge(store, secondary, "cart", status="closed", touches_sent=2)
    sent_event(store, secondary, NOW - timedelta(hours=30), nudge=row)
    sent_event(store, secondary, NOW - timedelta(hours=20), nudge=row, step=2)
    sent_event(store, secondary, NOW - timedelta(hours=10), nudge=row, kind="stop")
    row_id, survivor, gone = row.id, primary.id, secondary.id

    result = _merge(store, primary, secondary)

    assert result["success"] is True, result
    assert CustomerNudge.query.filter_by(user_id=gone).count() == 0
    moved = CustomerNudge.query.filter_by(id=row_id).one()
    assert moved.user_id == survivor
    events = ReorderReminderEvent.query.filter_by(nudge_id=row_id).all()
    assert sorted(e.kind for e in events) == ["reminder_sent", "reminder_sent", "stop"]
    assert {e.user_id for e in events} == {survivor}


def test_merge_closes_the_older_of_two_open_nudges_superseded(store):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    old = make_nudge(store, primary, "cart", anchor_at=NOW - timedelta(hours=40))
    new = make_nudge(store, secondary, "cart", anchor_at=NOW - timedelta(hours=10))
    dry_p = make_nudge(store, primary, "cart", is_dry_run=True, anchor_at=NOW - timedelta(hours=40))
    dry_s = make_nudge(store, secondary, "cart", is_dry_run=True, anchor_at=NOW - timedelta(hours=10))

    assert _merge(store, primary, secondary)["success"] is True

    assert (nudge_state(old)[:2], nudge_state(new)[:2]) == (("closed", "superseded"), ("open", None))
    assert (nudge_state(dry_p)[:2], nudge_state(dry_s)[:2]) == (("closed", "superseded"), ("open", None))
    assert event_tuples(old)[-1] == ("closed", "superseded", None, None)


def test_merge_supersedes_older_secondary_row_too(store):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    old = make_nudge(store, secondary, "cart", anchor_at=NOW - timedelta(hours=40))
    new = make_nudge(store, primary, "cart", anchor_at=NOW - timedelta(hours=10))
    survivor = primary.id

    assert _merge(store, primary, secondary)["success"] is True

    assert (nudge_state(old)[:2], nudge_state(new)[:2]) == (("closed", "superseded"), ("open", None))
    assert CustomerNudge.query.filter_by(id=old.id).one().user_id == survivor
    assert {e.user_id for e in ReorderReminderEvent.query.filter_by(nudge_id=old.id)} == {survivor}


def test_merge_supersedes_bot_ladder_rows_too(store):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    old = make_nudge(store, primary, "registration", touches_sent=2, anchor_at=NOW - timedelta(hours=40))
    new = make_nudge(store, secondary, "registration", touches_sent=1, anchor_at=NOW - timedelta(hours=10))

    assert _merge(store, primary, secondary)["success"] is True

    assert (nudge_state(old)[:2], nudge_state(new)[:2]) == (("closed", "superseded"), ("open", None))
    assert (CustomerNudge.query.filter_by(id=old.id).one().touches_sent, CustomerNudge.query.filter_by(id=new.id).one().touches_sent) == (2, 1)


@pytest.mark.parametrize("kind", ONCE_EVER_NUDGE_KINDS)
@pytest.mark.parametrize("secondary_status", ["closed", "open"])
def test_merge_folds_once_ever_rows_into_the_survivors(store, kind, secondary_status):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    keep = make_nudge(store, primary, kind, status="closed", touches_sent=2)
    gone = make_nudge(store, secondary, kind, status=secondary_status, touches_sent=1, anchor_at=NOW - timedelta(hours=50))
    sent_event(store, secondary, NOW - timedelta(hours=30), nudge=gone)
    gone_id, keep_id, survivor = gone.id, keep.id, primary.id

    result = _merge(store, primary, secondary)

    assert result["success"] is True, result
    assert store.session.get(CustomerNudge, gone_id) is None
    assert [(e.kind, e.nudge_id, e.user_id) for e in ReorderReminderEvent.query.filter_by(kind="reminder_sent")] == [
        ("reminder_sent", keep_id, survivor)
    ]
    assert nudge_state(keep)[:2] == ("closed", "expired")


def test_dry_run_once_ever_rows_move_without_folding(store):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    keep = make_nudge(store, primary, "address", status="closed", is_dry_run=True, anchor_at=NOW - timedelta(hours=60))
    gone = make_nudge(store, secondary, "address", status="closed", is_dry_run=True, anchor_at=NOW - timedelta(hours=30))
    survivor = primary.id

    assert _merge(store, primary, secondary)["success"] is True

    assert sorted(r.user_id for r in CustomerNudge.query.filter(CustomerNudge.id.in_((keep.id, gone.id)))) == [survivor, survivor]


def test_rows_with_the_same_anchor_fold_instead_of_colliding(store):
    primary = _account(store, "web", "Keep", -500)
    secondary = _account(store, "telegram", "Gone", -300)
    anchor = NOW - timedelta(hours=30)
    keep = make_nudge(store, primary, "cart", status="closed", anchor_at=anchor)
    gone = make_nudge(store, secondary, "cart", status="closed", anchor_at=anchor)
    sent_event(store, secondary, NOW - timedelta(hours=20), nudge=gone)
    gone_id, keep_id = gone.id, keep.id

    assert _merge(store, primary, secondary)["success"] is True

    assert store.session.get(CustomerNudge, gone_id) is None
    assert [e.nudge_id for e in ReorderReminderEvent.query.filter_by(kind="reminder_sent")] == [keep_id]
