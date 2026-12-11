"""Shared by the bot reminder-ladder tests: the ladder's one frozen clock and a sweep run at a given time.

The ladder (`telegram_bot/reminder_ladder.py`) reads time only through `reminder_ladder._now()`; tests freeze it here.
"""

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram.ext import CallbackContext

import reminder_ladder
from shared.constants import DISPLAY_TIMEZONE
from tests.telegram_bot.ptb_harness import backend_failure

TASHKENT = ZoneInfo(DISPLAY_TIMEZONE)
# A weekday noon in Tashkent: every reminder of the period falls inside the day window as it is due.
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=TASHKENT)


class Clock:
    def __init__(self, now: datetime):
        self.now = now


def frozen_ladder_clock(monkeypatch, now: datetime) -> Clock:
    """Freeze `reminder_ladder._now` at `now`; move it with `clock.now = ...`."""
    clock = Clock(now)
    monkeypatch.setattr(reminder_ladder, "_now", lambda: clock.now)
    return clock


async def run_sweep(bot, spec, clock: Clock, when: datetime) -> list:
    """Run `spec`'s sweep at `when`, as the bot's JobQueue does; return what it sent to Telegram."""
    clock.now = when
    bot.telegram.reset()
    await reminder_ladder.sweep(spec, CallbackContext(bot.application))
    return [call for call in bot.telegram.calls if call.method != "getMe"]


LADDER = "/api/v1/bot/reminder-ladder"
BACKGROUND_TASK_PREFIXES = ("ladder-report-", "touch-activity")


class LadderBackend:
    """Routes the ladder endpoint on a harness; `bodies` are the exact JSON bodies, in order."""

    def __init__(self, bot, *, send=True, reason=None, welcome_coins=None, down=False):
        """`send=False` answers `may_send` with the backend's refusal `reason` as given (`stopped`, `blocked`, or None
        for a "no" with no reason); a test may flip `send` later (the customer switched reminders back on)."""
        self.bodies: list[dict] = []
        self.send, self._welcome_coins, self._down = send, welcome_coins, down
        self._reason = reason
        bot.backend.route("POST", LADDER, self._answer)

    def _answer(self, call):
        self.bodies.append(call.data)
        if self._down:
            return backend_failure("unavailable", 503)
        if call.data["action"] == "may_send":
            return {"data": {"send": self.send, "reason": self._reason, "welcome_coins": self._welcome_coins}}
        return {"data": {}}


async def settle_background() -> None:
    """Await the bot's fire-and-forget report and activity tasks (named "ladder-report-*", "touch-activity")."""
    for _ in range(5):
        pending = [
            task for task in asyncio.all_tasks()
            if task is not asyncio.current_task() and task.get_name().startswith(BACKGROUND_TASK_PREFIXES)
        ]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)
