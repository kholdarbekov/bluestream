"""THE "blocked the bot within 72 h of a reminder" figure: one rule for the lapsed-customer summary (spec 2026-10-09
§9.1) and the onboarding-reminders summary (spec 2026-12-10 §11).

A block is timed by the instant the customer blocked the bot, the `at` of its payload (the shape
`TelegramReachabilityService` writes), never by the event's `created_at`: that is when the report reached us, and a
report can come days late (a restart dropped the update; the recovery middleware told us on the customer's next
message). A window, when given, runs on the same instant.

Each summary is polled by every open page, so reminders are read only for the users who blocked, and not at all when
nobody did.
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from business_app import db
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.reorder_reminders.facts import id_chunks
from business_app.utils.timezone_utils import ensure_utc

logger = logging.getLogger(__name__)

BLOCK_AFTER_REMINDER = timedelta(hours=72)


def blocks_after_reminder(
    *, sent_kind: str, is_dry_run: bool, reminder_of: Any, since: Optional[datetime] = None
) -> int:
    """`blocked` events within BLOCK_AFTER_REMINDER after a reminder to the same user.

    A reminder is a `sent_kind` event (`reminder_sent`, or `reminder_simulated` for a dry run) in `is_dry_run`'s set
    whose `reminder_of` column (`ReorderReminderEvent.episode_id` for a lapse, `.nudge_id` for an onboarding nudge)
    is set. `since` limits the blocks counted (by their instant); None counts every block.
    """
    event = ReorderReminderEvent
    reported_query = db.session.query(event.id, event.user_id, event.payload).filter(event.kind == "blocked")
    if since is not None:
        # A report is never earlier than the block, so `created_at >= since` only narrows the read; the window
        # itself is applied to the block instant below.
        reported_query = reported_query.filter(event.created_at >= since)
    blocks: List[Tuple[int, datetime]] = []
    for event_id, user_id, payload in reported_query.all():
        blocked_at = block_instant(event_id, payload)
        if blocked_at is not None and (since is None or blocked_at >= since):
            blocks.append((user_id, blocked_at))
    if not blocks:
        return 0
    sent_at: Dict[int, List[datetime]] = {}
    for chunk in id_chunks({user_id for user_id, _ in blocks}):
        sends = db.session.query(event.user_id, event.created_at).filter(
            event.user_id.in_(chunk),
            event.kind == sent_kind,
            reminder_of.isnot(None),
            event.is_dry_run == is_dry_run,
        )
        if since is not None:
            sends = sends.filter(event.created_at >= since - BLOCK_AFTER_REMINDER)
        for user_id, created_at in sends.all():
            sent_at.setdefault(user_id, []).append(ensure_utc(created_at))
    return sum(
        1
        for user_id, blocked_at in blocks
        if any(
            timedelta(0) <= blocked_at - reminded_at <= BLOCK_AFTER_REMINDER for reminded_at in sent_at.get(user_id, ())
        )
    )


def block_instant(event_id: int, payload: Any) -> Optional[datetime]:
    """When the customer blocked the bot: the `at` of a `blocked` event's payload, in UTC. A payload that does not
    have that shape costs this one block (logged), never the summary. A warning, not an error: the summaries are
    polled, and one drifted event would otherwise log on every poll."""
    try:
        return ensure_utc(datetime.fromisoformat(payload["at"]))
    except (KeyError, TypeError, ValueError):
        logger.warning(
            "reorder_reminders: `blocked` event %s has an unreadable instant; not counted in blocks_after_reminder",
            event_id,
        )
        return None
