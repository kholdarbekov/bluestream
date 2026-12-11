"""The one writer of a customer nudge's close and advance (contract C-10): no other module sets `status =
"closed"`, `closed_at`, `close_reason` or a backend row's `touches_sent`. Never commits; the caller owns the
transaction."""

from datetime import datetime, timedelta
from typing import Optional

from business_app.models.customer_nudge import CustomerNudge
from business_app.services.onboarding_reminders.config import touch_offsets
from business_app.services.onboarding_reminders.eligibility import CART_ELSEWHERE
from business_app.services.reorder_reminders.events import record_event_at
from business_app.utils.timezone_utils import ensure_utc
from shared.send_windows import OUTBOUND, into_window


def close_nudge(
    nudge: CustomerNudge,
    reason: str,
    at: datetime,
    *,
    detail: Optional[str] = None,
    payload: Optional[dict] = None,
    actor_user_id: Optional[int] = None,
) -> None:
    """Close `nudge` for `reason` at `at` and append its `closed` event (detail defaults to the reason)."""
    nudge.status = "closed"
    nudge.closed_at = at
    nudge.close_reason = reason
    nudge.next_due_at = None
    record_event_at(
        at,
        user_id=nudge.user_id,
        kind="closed",
        nudge=nudge,
        detail=detail or reason,
        payload=payload,
        actor_user_id=actor_user_id,
    )


def close_for_never(nudge: CustomerNudge, reason: str, touch: int, at: datetime) -> None:
    """`evaluate` answered `Never(reason)` for touch `touch`: close `nudge` for `reason`. A `cart_elsewhere` close
    skips the touch (spec §6: the recipient does not hold the cart), so it also records `reminder_skipped` for it."""
    if reason == CART_ELSEWHERE:
        record_event_at(at, user_id=nudge.user_id, kind="reminder_skipped", nudge=nudge, step=touch, detail=reason)
    close_nudge(nudge, reason, at)


def advance_touch(nudge: CustomerNudge, touch: int, at: datetime) -> None:
    """Touch `touch` of a backend-kind row is spent (sent, simulated, skipped or failed): count it, then close the
    row `expired` after its last touch, else schedule the next one inside the outbound window. Bot-ladder rows count
    their touches from the bot's `sent` report instead."""
    offsets = touch_offsets(nudge.kind)
    nudge.touches_sent = touch
    if touch >= len(offsets):
        close_nudge(nudge, "expired", at)
        return
    # Written in UTC, as every writer stores an instant (SQLite would keep a Tashkent wall clock and read it as UTC).
    nudge.next_due_at = ensure_utc(into_window(OUTBOUND, ensure_utc(nudge.anchor_at) + timedelta(hours=offsets[touch])))
