"""The two send windows: the one place the "when may we message a customer" clock rules live.

Stdlib + `shared` only, because the backend and the Telegram bot both import it.

* `OUTBOUND`: advertising-style messages we start (PP-265): none before 09:00 or from 18:00 local. A sender
  refuses outside it, Celery expires an unsent task at its end, and a due time outside it moves to 09:00.
* `IN_CONVERSATION`: a nudge to someone already mid-flow; its bounds are the `ADDRESS_REMINDER_*` knobs.

Start is inclusive, end exclusive, all in Tashkent time.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from shared.business_config import (
    ADDRESS_REMINDER_NIGHT_SEND,
    ADDRESS_REMINDER_WINDOW_END,
    ADDRESS_REMINDER_WINDOW_START,
)
from shared.constants import DISPLAY_TIMEZONE

TASHKENT = ZoneInfo(DISPLAY_TIMEZONE)


@dataclass(frozen=True)
class SendWindow:
    start: time
    end: time
    defer_to: time  # where a due time outside the window moves to


def _clock(hhmm: str) -> time:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return time(hour, minute)


# PP-265: no advertising message before 09:00 or from 18:00 local. The send task refuses outside it, and
# Celery expires an unsent task at its end.
OUTBOUND = SendWindow(time(9, 0), time(18, 0), time(9, 0))
IN_CONVERSATION = SendWindow(
    _clock(ADDRESS_REMINDER_WINDOW_START), _clock(ADDRESS_REMINDER_WINDOW_END), _clock(ADDRESS_REMINDER_NIGHT_SEND)
)


def _local(at: datetime) -> datetime:
    """`at` in Tashkent time; a naive instant reads as UTC."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(TASHKENT)


def in_window(window: SendWindow, now: datetime) -> bool:
    """Is `now` from `window.start` up to (not at) `window.end`, local time?"""
    return window.start <= _local(now).time() < window.end


def into_window(window: SendWindow, due: datetime) -> datetime:
    """`due`, or the next `window.defer_to` when it falls outside the window; aware, Tashkent time."""
    local = _local(due)
    if local.time() < window.start:
        return datetime.combine(local.date(), window.defer_to, tzinfo=TASHKENT)
    if local.time() >= window.end:
        return datetime.combine(local.date() + timedelta(days=1), window.defer_to, tzinfo=TASHKENT)
    return local


def window_end(window: SendWindow, now: datetime) -> datetime:
    """`window.end` on the local day of `now`, as aware UTC: a published send's Celery `expires`."""
    local = _local(now)
    return datetime.combine(local.date(), window.end, tzinfo=TASHKENT).astimezone(timezone.utc)
