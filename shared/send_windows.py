"""The two send windows: the one place the "when may we message a customer" clock rules live.

Stdlib + `shared` only, because the backend and the Telegram bot both import it.

* `OUTBOUND`: advertising-style messages we start (PP-265): none before 09:00 or from 18:00 local. A sender
  refuses outside it, Celery expires an unsent task at its end, and a due time outside it moves to 09:00.
* `in_conversation_window()`: a nudge to someone already mid-flow; its bounds are the `ADDRESS_REMINDER_WINDOW_*` /
  `_NIGHT_SEND` settings (admin Settings page), read at the call so a saved change applies at the next sweep.

Start is inclusive, end exclusive, all in Tashkent time.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from shared.constants import DISPLAY_TIMEZONE
from shared.settings import get_setting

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


def in_conversation_window() -> SendWindow:
    """The window an in-conversation reminder (the bot's address-form and sign-up ladders) is held to, as the admin's
    Settings page has it now: from ADDRESS_REMINDER_WINDOW_START to (not at) _WINDOW_END, a due time outside it
    moving to the next ADDRESS_REMINDER_NIGHT_SEND."""
    return SendWindow(
        _clock(get_setting("ADDRESS_REMINDER_WINDOW_START")),
        _clock(get_setting("ADDRESS_REMINDER_WINDOW_END")),
        _clock(get_setting("ADDRESS_REMINDER_NIGHT_SEND")),
    )


def in_conversation_window_error(start: str, end: str, night_send: str) -> Optional[str]:
    """Why these "HH:MM" bounds make no window, as the sentence the Settings page shows, or None: the window must
    start before it ends (no window across midnight), and the night-time send time must fall inside it, else a
    deferred reminder would be moved to a time it may not be sent at."""
    start_at, end_at, night_at = _clock(start), _clock(end), _clock(night_send)
    if not start_at < end_at:
        return "The reminder hours must start before they end, within one day"
    if not start_at <= night_at < end_at:
        return f"The night-time send time must fall inside the reminder hours, from {start} to before {end}"
    return None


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
