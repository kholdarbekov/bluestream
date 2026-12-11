"""Account merges move customer nudges to the survivor (spec §10 Merges, Task 11).

Private helper of `ReorderReminderActions.on_users_merged`: flushes, never commits (the merge owns its
transaction). `customer_nudges.user_id` is RESTRICT, so a row left naming the secondary would fail the merge.
The events' own `user_id` / `actor_user_id` move in `on_users_merged`.
"""

from datetime import datetime
from typing import Optional

from business_app import db
from business_app.models.customer_nudge import ONCE_EVER_NUDGE_KINDS, CustomerNudge
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.onboarding_reminders.episodes import close_nudge
from business_app.utils.timezone_utils import ensure_utc


def _fold_target(row: CustomerNudge, survivors: list) -> Optional[CustomerNudge]:
    """The survivor's row `row` duplicates, or None. A once-ever kind (both live) folds into the survivor's
    live row of the kind; any kind folds into the row with the same anchor and mode (the unique triple)."""
    if row.kind in ONCE_EVER_NUDGE_KINDS and not row.is_dry_run:
        for kept in survivors:
            if kept.kind == row.kind and not kept.is_dry_run:
                return kept
    for kept in survivors:
        if (kept.kind, ensure_utc(kept.anchor_at), kept.is_dry_run) == (
            row.kind,
            ensure_utc(row.anchor_at),
            row.is_dry_run,
        ):
            return kept
    return None


def _fold_duplicates(primary_id: int, secondary_id: int) -> None:
    survivors = CustomerNudge.query.filter(CustomerNudge.user_id == primary_id).all()
    for row in CustomerNudge.query.filter(CustomerNudge.user_id == secondary_id).all():
        target = _fold_target(row, survivors)
        if target is None:
            continue
        ReorderReminderEvent.query.filter(ReorderReminderEvent.nudge_id == row.id).update({"nudge_id": target.id})
        db.session.flush()
        db.session.delete(row)
        db.session.flush()


def _supersede_older_open(primary_id: int, secondary_id: int, at: datetime) -> None:
    open_rows = CustomerNudge.query.filter(
        CustomerNudge.user_id.in_((primary_id, secondary_id)), CustomerNudge.status == "open"
    ).all()
    groups: dict = {}
    for row in open_rows:
        groups.setdefault((row.kind, row.is_dry_run), []).append(row)
    for rows in groups.values():
        if len(rows) < 2:
            continue
        older = min(rows, key=lambda row: (ensure_utc(row.anchor_at), row.id))
        close_nudge(older, "superseded", at, payload={"merged_user_id": secondary_id})
    db.session.flush()


def merge_nudges(primary_id: int, secondary_id: int, at: datetime) -> None:
    """Fold duplicates, supersede the older of two open rows, then move the rest to `primary_id`."""
    _fold_duplicates(primary_id, secondary_id)
    _supersede_older_open(primary_id, secondary_id, at)
    CustomerNudge.query.filter(CustomerNudge.user_id == secondary_id).update({"user_id": primary_id})
    db.session.flush()
