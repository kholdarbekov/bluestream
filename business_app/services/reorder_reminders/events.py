"""The reorder-reminder event log's one writer (spec 2026-10-09 §10 `reorder_reminder_events`).

Append-only rows that are also the metrics source. `record_event` only ADDS to the session: the
caller owns the transaction, so an event commits or rolls back with the state change it describes.
"""

from datetime import datetime
from typing import Optional

from business_app import db
from business_app.models.customer_nudge import CustomerNudge
from business_app.models.reorder_reminder import (
    CHANNELS,
    EVENT_KINDS,
    ReorderReminderEpisode,
    ReorderReminderEvent,
)

# A `reminder_failed` detail the staff surfaces read by name (worklist history, 30-day metrics): a copy that found
# another copy's email claim. The step was handled, not failed. Lives here, in the leaf log writer, so the generic
# customer-notice module can name it without importing the engine's messaging module.
DETAIL_ALREADY_CLAIMED = "already_claimed"


def record_event(
    *,
    user_id: int,
    kind: str,
    episode: Optional[ReorderReminderEpisode] = None,
    nudge: Optional[CustomerNudge] = None,
    is_dry_run: Optional[bool] = None,
    step: Optional[int] = None,
    channel: Optional[str] = None,
    detail: Optional[str] = None,
    payload: Optional[dict] = None,
    actor_user_id: Optional[int] = None,
) -> ReorderReminderEvent:
    """Add one event to the session; never commits.

    An event hangs on an episode or a nudge, never both. `is_dry_run` defaults to the parent's flag,
    else False. An event takes its parent's mode, so passing the opposite one is refused. An event
    with no parent records a real customer action (a setting change, a block, a Stop with no
    episode) and is never dry-run (§10), so asking for one is a programming error. Unknown vocabulary is refused here,
    at the call site, rather than at a later flush.
    """
    if kind not in EVENT_KINDS:
        raise ValueError(f"Unknown reorder-reminder event kind: {kind!r}")
    if channel is not None and channel not in CHANNELS:
        raise ValueError(f"Unknown reorder-reminder channel: {channel!r}")
    if episode is not None and nudge is not None:
        raise ValueError("An event hangs on an episode or a nudge, not both")
    parent = episode if episode is not None else nudge
    if parent is not None and is_dry_run is not None and bool(is_dry_run) != bool(parent.is_dry_run):
        raise ValueError("An event takes its episode's or nudge's mode: is_dry_run contradicts it")
    if is_dry_run is None:
        is_dry_run = bool(parent.is_dry_run) if parent is not None else False
    if parent is None and is_dry_run:
        raise ValueError("An event with no episode or nudge records a real customer action and is never dry-run")
    event = ReorderReminderEvent(
        user_id=user_id,
        episode=episode,
        nudge=nudge,
        is_dry_run=is_dry_run,
        kind=kind,
        step=step,
        channel=channel,
        detail=detail,
        payload=payload,
        actor_user_id=actor_user_id,
    )
    db.session.add(event)
    return event


def record_event_at(at: Optional[datetime], **fields) -> ReorderReminderEvent:
    """`record_event`, stamped with the caller's clock.

    Every writer (the run, the send task, the customer actions) reads `now` once and passes it, so
    an event's `created_at` is the moment the decision was made: the 30-minute re-publish check and
    the "blocked within 3 days of a reminder" metric compare these stamps. None keeps the column
    default (the wall clock).
    """
    event = record_event(**fields)
    if at is not None:
        event.created_at = at
    return event
