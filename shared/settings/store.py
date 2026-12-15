"""The process-local view of the admin's overrides, and `get_setting` (spec 2026-12-13 §3).

Every process holds one snapshot `{KEY: coerced override}` of the `app_settings` rows. A setting with no row reads
its def's `default()` — today's value — so a deploy with an empty table changes nothing.

Two ways to fill the snapshot:

* a pull loader (`set_loader`): backend and Celery register one in `create_app`. It is called on the first read
  and again whenever the snapshot is older than `SNAPSHOT_TTL_SECONDS`, or after `invalidate()` (the writer calls it
  after its commit, so the saving request sees its own change at once).
* a push (`set_snapshot`): the bots have no Flask; they read the rows through their asyncpg pool on start and every
  `SNAPSHOT_TTL_SECONDS` (`shared.settings.bot_sync`).

A loader failure keeps the last good snapshot (logged as a warning): after one successful load the process never
silently falls back to defaults. One case is not a failure: no `app_settings` table at all (code deployed before its
migration runs, a test database without the table) means no overrides — every setting reads its default, logged once
at INFO rather than a warning every `SNAPSHOT_TTL_SECONDS`. Thread-safe; re-entrant reads during a load see the current
snapshot.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from shared.settings.registry import REGISTRY
from shared.settings.types import FLASK_CONFIG, SettingDef, SettingValueError

logger = logging.getLogger(__name__)

# How long a process trusts its snapshot before re-reading the table. A code constant, not a setting.
SNAPSHOT_TTL_SECONDS = 10

# Postgres SQLSTATE undefined_table: psycopg2 (backend, Celery) names it `pgcode`, asyncpg (the bots) `sqlstate`.
UNDEFINED_TABLE_SQLSTATE = "42P01"

Loader = Callable[[], Iterable[Tuple[str, Any]]]

_lock = threading.RLock()
_local = threading.local()
_snapshot: Dict[str, Any] = {}
_loaded_at: Optional[float] = None
_loader: Optional[Loader] = None
_table_missing_logged = False


def set_loader(loader: Optional[Loader]) -> None:
    """Register the pull loader: a zero-arg callable returning `(key, raw_json)` pairs. The next read loads."""
    global _loader, _loaded_at
    with _lock:
        _loader = loader
        _loaded_at = None


def set_snapshot(rows: Mapping[str, Any]) -> None:
    """Replace the snapshot with `rows` (`{KEY: raw_json}`): the bots' push path."""
    global _snapshot, _loaded_at, _table_missing_logged
    built = _build(rows.items())
    with _lock:
        _snapshot = built
        _loaded_at = time.monotonic()
        _table_missing_logged = False


def is_missing_table_error(exc: BaseException) -> bool:
    """True when a read of `app_settings` failed because the table does not exist: Postgres `undefined_table`, or
    SQLite's "no such table". Looks through the errors it wraps (SQLAlchemy's `orig`, a `raise ... from`)."""
    seen = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if UNDEFINED_TABLE_SQLSTATE in (getattr(current, "pgcode", None), getattr(current, "sqlstate", None)):
            return True
        if type(current).__module__ == "sqlite3" and "no such table" in str(current):
            return True
        current = getattr(current, "orig", None) or current.__cause__
    return False


def mark_table_missing() -> None:
    """There is no `app_settings` table, so there are no overrides: empty the snapshot (every setting reads its
    default, as before the Settings page) and log it once at INFO. Logged again only after a read has found the table
    and it then goes missing again."""
    global _snapshot, _loaded_at, _table_missing_logged
    with _lock:
        _snapshot = {}
        _loaded_at = time.monotonic()
        if not _table_missing_logged:
            _table_missing_logged = True
            logger.info("No app_settings table (its migration has not run): every setting reads its default")


def invalidate() -> None:
    """Make the next read reload (the writer calls this after its commit)."""
    global _loaded_at
    with _lock:
        _loaded_at = None


def reset_snapshot() -> None:
    """Forget every override and when they were read; the loader stays. For tests: no test inherits another's rows."""
    global _snapshot, _loaded_at, _table_missing_logged
    with _lock:
        _snapshot = {}
        _loaded_at = None
        _table_missing_logged = False


def overrides() -> Dict[str, Any]:
    """A copy of the current snapshot (refreshed first if stale)."""
    return dict(_current())


def get_override(key: str) -> Tuple[bool, Any]:
    """`(True, value)` when the admin overrode `key`, else `(False, None)`. Unknown keys are never overridden."""
    snapshot = _current()
    if key in snapshot:
        return True, snapshot[key]
    return False, None


def get_setting(key: str) -> Any:
    """The value `key` has now: the admin's override, else today's default. Unknown key: `KeyError` (a bug)."""
    definition = REGISTRY[key]
    found, value = get_override(key)
    if found:
        return value
    return default_value(definition)


def default_value(definition: SettingDef) -> Any:
    """Today's value of a setting with no override: its `default()`, or the raw Flask config value."""
    if definition.default is FLASK_CONFIG:
        from flask import current_app, has_app_context

        if not has_app_context():
            raise RuntimeError(f"{definition.key} defaults to the Flask config and needs an app context")
        # dict.__getitem__, not the settings-aware overlay: the config class's own value.
        return dict.__getitem__(current_app.config, definition.key)
    return definition.default()


def _current() -> Dict[str, Any]:
    if _loader is None or getattr(_local, "loading", False):
        return _snapshot
    loaded_at = _loaded_at
    if loaded_at is not None and time.monotonic() - loaded_at < SNAPSHOT_TTL_SECONDS:
        return _snapshot
    with _lock:
        if _loaded_at is None or time.monotonic() - _loaded_at >= SNAPSHOT_TTL_SECONDS:
            _refresh()
        return _snapshot


def _refresh() -> None:
    """Call the loader under the lock. On failure keep the last good snapshot and retry after the TTL; no table at all
    is no overrides (`mark_table_missing`)."""
    global _snapshot, _loaded_at, _table_missing_logged
    _local.loading = True
    try:
        _snapshot = _build(_loader())
        _table_missing_logged = False
    except Exception as exc:  # noqa: BLE001 - any other loader failure keeps the last good snapshot
        if is_missing_table_error(exc):
            mark_table_missing()
        else:
            logger.warning(
                "Settings snapshot load failed; keeping the last good one (%s overrides): %s", len(_snapshot), exc
            )
    finally:
        _local.loading = False
        _loaded_at = time.monotonic()


def _build(rows: Iterable[Tuple[str, Any]]) -> Dict[str, Any]:
    """`{KEY: coerced}` for the registered keys among `rows`. A row that no longer coerces is skipped (its default
    applies) and logged; a key nothing registers (a removed def) is ignored."""
    built: Dict[str, Any] = {}
    for key, raw in rows:
        definition = REGISTRY.get(key)
        if definition is None:
            continue
        try:
            built[key] = definition.clean(raw)
        except SettingValueError as exc:
            logger.warning("Ignoring stored override %s=%r: %s", key, raw, exc)
    return built
