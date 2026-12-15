"""The bots' read of the admin's overrides (spec 2026-12-13 §3): no Flask, so each bot pulls the `app_settings` rows
through its own asyncpg pool and pushes them into the store with `set_snapshot`.

`load_settings_snapshot(db)` runs in `initialize()` BEFORE the handlers are built, so a restart-bound value takes the
override; `schedule_settings_refresh(application, db)` then re-reads every `SNAPSHOT_TTL_SECONDS` on the JobQueue.
A failed read keeps the last good snapshot; no `app_settings` table (the bot deployed before the migration ran) is
no overrides, logged once. `db` is the bot's `DatabaseManager` (anything with `fetchall`).
"""

from __future__ import annotations

import json
import logging

from shared.settings.store import SNAPSHOT_TTL_SECONDS, is_missing_table_error, mark_table_missing, set_snapshot

logger = logging.getLogger(__name__)

# APScheduler logs two INFO lines per run of every job; at one run per SNAPSHOT_TTL_SECONDS that is ~17k lines a day
# per bot for a job that does nothing visible. Its warnings (a missed run) and errors (a raising job) still pass.
APSCHEDULER_EXECUTOR_LOGGER = "apscheduler.executors.default"

SELECT_OVERRIDES = "SELECT key, value FROM app_settings"
JOB_NAME = "settings-snapshot-refresh"


class _QuietRefreshRuns(logging.Filter):
    """Drop APScheduler's routine INFO lines for the refresh job only; every other job and every warning stays."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno > logging.INFO or JOB_NAME not in record.getMessage()


def _quiet_refresh_run_logs() -> None:
    executor_logger = logging.getLogger(APSCHEDULER_EXECUTOR_LOGGER)
    if not any(isinstance(f, _QuietRefreshRuns) for f in executor_logger.filters):
        executor_logger.addFilter(_QuietRefreshRuns())


async def load_settings_snapshot(db) -> bool:
    """Read every override row and replace the snapshot. False (snapshot kept) when the read fails; no table at all is
    an empty snapshot (True)."""
    try:
        rows = await db.fetchall(SELECT_OVERRIDES)
        snapshot = {}
        for row in rows or ():
            value = row["value"]
            # asyncpg hands a json column back as its text unless a codec is registered.
            snapshot[row["key"]] = json.loads(value) if isinstance(value, str) else value
        set_snapshot(snapshot)
        return True
    except Exception as exc:  # noqa: BLE001 - a failed read keeps the last good snapshot
        if is_missing_table_error(exc):
            mark_table_missing()
            return True
        logger.warning("Settings snapshot load failed; keeping the last good one: %s", exc)
        return False


def schedule_settings_refresh(application, db, after_refresh=None) -> None:
    """Re-read the overrides every `SNAPSHOT_TTL_SECONDS` on the application's JobQueue.

    `after_refresh`: an optional coroutine function awaited after each successful read, for what a bot built once from
    a setting and must rebuild when it changes (the staff bot's command menu follows DEFAULT_LANGUAGE)."""
    if application.job_queue is None:
        logger.warning("No JobQueue: admin setting changes reach this bot only on restart")
        return

    _quiet_refresh_run_logs()

    async def _refresh(_context) -> None:
        if await load_settings_snapshot(db) and after_refresh is not None:
            await after_refresh()

    application.job_queue.run_repeating(
        _refresh, interval=SNAPSHOT_TTL_SECONDS, first=SNAPSHOT_TTL_SECONDS, name=JOB_NAME
    )
