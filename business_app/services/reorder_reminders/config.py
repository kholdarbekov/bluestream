"""Reorder-reminder configuration: the tunables as one validated value (spec §11).

`shared/business_config.py` reads the environment and never raises, because both bots import it.
This module applies the RANGE rules, once, for every reader: the daily run, the send task, the
beat entry and the admin summary all build their `ReminderConfig` here, so an out-of-range value
reads the same everywhere. A bad value is logged and replaced by its default (an unknown mode
reads as `off`). Nothing raises: a typo in one knob must not stop the run, the worker or the beat
schedule (spec §11, review R18).

The knobs are admin-editable on the Settings page (shared/settings/defs/engagement.py), which refuses
on save what `knob_error` refuses here: one rule per knob, read leniently by the run and strictly by
the page. The page alone also caps the two step waits (`_PAGE_ONLY_RULES`): an .env value above the
cap is still honoured by the run, as it always was. `current_app.config` serves the admin's value
(business_app/config/settings_overlay.py).

The send window, 09:00 to 18:00 local (PP-265, spec §17), is a rule rather than a tunable: it lives in
`shared/send_windows.py` (`OUTBOUND`), which every sender asks.
"""

import datetime
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Optional

from flask import current_app

from shared.business_config import REMINDER_MODES, REORDER_REMINDER_DEFAULTS
from shared.redis_keyspace import REORDER_REMINDER_CLAIM_TTL_SECONDS

logger = logging.getLogger(__name__)

MODES = REMINDER_MODES
MODE_OFF, MODE_DRY_RUN, MODE_ON = MODES

# At most two reminders per lapse: the copy (R1, then a silent R2) and the *Later* button (R1 only)
# are written for no more (spec §11).
MAX_REMINDERS_CEILING = 2

# The daily run's own window: inside the send window, and early enough that the send task and its
# Telegram retries still finish before 18:00.
RUN_TIME_EARLIEST = datetime.time(9, 0)
RUN_TIME_LATEST = datetime.time(15, 59)

# An episode can sit on one step for GAP_DAYS (or SNOOZE_DAYS after a Later tap), and the step's
# send claim must outlive that wait, or the daily re-publish could send the same reminder twice
# (shared/redis_keyspace.py). So the Settings page keeps both waits below the claim's lifetime in days
# (`_PAGE_ONLY_RULES`); the run itself still honours a longer .env value, as it always did.
_MAX_STEP_WAIT_DAYS = REORDER_REMINDER_CLAIM_TTL_SECONDS // (24 * 60 * 60) - 1


@dataclass(frozen=True)
class ReminderConfig:
    mode: str
    fallback_days: int
    ratio: Decimal
    min_deliveries: int
    max_per_episode: int
    gap_days: int
    snooze_days: int
    escalate_after_days: int
    fresh_days: int
    live_order_grace_days: int
    local_time: datetime.time
    admin_ui_base_url: str

    @classmethod
    def from_mapping(cls, cfg: Mapping[str, Any]) -> "ReminderConfig":
        """Build the config from Flask config, or any mapping with the same keys.

        Never raises. A missing key reads as its default; an invalid value is logged and replaced
        by its default; an invalid mode reads as `off`; the reminder cap is clamped to 1..2.
        """
        return cls(
            mode=_mode(cfg),
            fallback_days=_number(cfg, "REORDER_REMINDER_FALLBACK_DAYS"),
            ratio=_number(cfg, "REORDER_REMINDER_RATIO"),
            min_deliveries=_number(cfg, "REORDER_REMINDER_MIN_DELIVERIES"),
            max_per_episode=_max_per_episode(cfg),
            gap_days=_number(cfg, "REORDER_REMINDER_GAP_DAYS"),
            snooze_days=_number(cfg, "REORDER_REMINDER_SNOOZE_DAYS"),
            escalate_after_days=_number(cfg, "REORDER_REMINDER_ESCALATE_AFTER_DAYS"),
            fresh_days=_number(cfg, "REORDER_REMINDER_FRESH_DAYS"),
            live_order_grace_days=_number(cfg, "REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS"),
            local_time=_run_time(cfg),
            admin_ui_base_url=_base_url(cfg),
        )

    @property
    def row_set_is_dry_run(self) -> bool:
        """Which row set is active (spec §9.1, §13): the dry-run rows in `dry_run`, the live rows in
        `on` and `off`. The ONE spelling of the rule (contract amendment 7): the engine, the
        actions, the worklist and the digest ask this property, never `mode == MODE_DRY_RUN`."""
        return self.mode == MODE_DRY_RUN


def parse_local_time(raw: Optional[str], default: str = "10:00") -> datetime.time:
    """`"HH:MM"` (local) as a time. A malformed value is logged and `default` is used; never raises."""
    parsed = _parse_hhmm(raw)
    if parsed is not None:
        return parsed
    logger.error("reorder_reminders: %r is not an HH:MM time; using %s", raw, default)
    return _parse_hhmm(default)


def current_config() -> ReminderConfig:
    """The running app's config. Read it once per run or per send, never per row."""
    return ReminderConfig.from_mapping(current_app.config)


def _raw(cfg: Mapping[str, Any], key: str) -> Any:
    return cfg.get(key, REORDER_REMINDER_DEFAULTS[key])


def _invalid(key: str, raw: Any, used: Any) -> Any:
    logger.error("reorder_reminders: %s=%r is invalid; using %r", key, raw, used)
    return used


def knob_error(key: str, raw: Any) -> Optional[str]:
    """Why `raw` is not a valid value of the reorder knob `key`, as the sentence the Settings page shows, or None.

    The ONE statement of each knob's range rule: `from_mapping` logs and replaces a value the run rule (`_run_error`)
    refuses (leniently, so a typo never stops the run), and the Settings page refuses it on save
    (shared/settings/defs/engagement.py), together with the page-only caps of `_PAGE_ONLY_RULES`.
    """
    error = _run_error(key, raw)
    if error is None and key in _PAGE_ONLY_RULES:
        valid, message = _PAGE_ONLY_RULES[key]
        return None if valid(_NUMBER_RULES[key][0](raw)) else message
    return error


def _run_error(key: str, raw: Any) -> Optional[str]:
    """The run's own rule for `key` (what `from_mapping` replaces with the default), as the page's sentence, or None."""
    if key == "REORDER_REMINDERS_MODE":
        mode = raw.strip().lower() if isinstance(raw, str) else None
        return None if mode in MODES else f"Must be one of {', '.join(MODES)}"
    if key == "REORDER_REMINDER_LOCAL_TIME":
        run_time = _parse_hhmm(raw)
        if run_time is not None and RUN_TIME_EARLIEST <= run_time <= RUN_TIME_LATEST:
            return None
        return f"Must be a time from {RUN_TIME_EARLIEST:%H:%M} to {RUN_TIME_LATEST:%H:%M}"
    convert, valid, message = _NUMBER_RULES[key]
    try:
        value = convert(raw)
    except (TypeError, ValueError, ArithmeticError):
        return message
    return None if valid(value) else message


def _number(cfg: Mapping[str, Any], key: str) -> Any:
    raw = _raw(cfg, key)
    convert = _NUMBER_RULES[key][0]
    if _run_error(key, raw) is None:
        return convert(raw)
    return _invalid(key, raw, convert(REORDER_REMINDER_DEFAULTS[key]))


def _as_int(raw: Any) -> int:
    if isinstance(raw, bool):
        raise TypeError("a boolean is not a day count")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        return int(raw.strip())
    raise TypeError(f"{type(raw).__name__} is not a day count")


def _as_decimal(raw: Any) -> Decimal:
    if isinstance(raw, bool):
        raise TypeError("a boolean is not a ratio")
    value = Decimal(str(raw).strip())
    if not value.is_finite():
        raise ValueError("the ratio must be finite")
    return value


# key -> (convert, valid, the sentence for a value `valid` refuses): the run rule. Read by `_run_error` and `knob_error`
_NUMBER_RULES = {
    "REORDER_REMINDER_FALLBACK_DAYS": (_as_int, lambda value: value >= 1, "Must be at least 1 day"),
    "REORDER_REMINDER_RATIO": (_as_decimal, lambda value: value > 1, "Must be greater than 1"),
    "REORDER_REMINDER_MIN_DELIVERIES": (_as_int, lambda value: value >= 2, "Must be at least 2 deliveries"),
    "REORDER_REMINDER_MAX_PER_EPISODE": (
        _as_int,
        lambda value: 1 <= value <= MAX_REMINDERS_CEILING,
        f"Must be from 1 to {MAX_REMINDERS_CEILING} reminders",
    ),
    "REORDER_REMINDER_GAP_DAYS": (_as_int, lambda value: value >= 1, f"Must be from 1 to {_MAX_STEP_WAIT_DAYS} days"),
    "REORDER_REMINDER_SNOOZE_DAYS": (
        _as_int,
        lambda value: value >= 1,
        f"Must be from 1 to {_MAX_STEP_WAIT_DAYS} days",
    ),
    "REORDER_REMINDER_ESCALATE_AFTER_DAYS": (_as_int, lambda value: value >= 0, "Must be 0 days or more"),
    "REORDER_REMINDER_FRESH_DAYS": (_as_int, lambda value: value >= 0, "Must be 0 days or more"),
    "REORDER_REMINDER_LIVE_ORDER_GRACE_DAYS": (_as_int, lambda value: value >= 1, "Must be at least 1 day"),
}

# key -> (valid, sentence): what the Settings page refuses on save beyond the run rule above. The run keeps honouring
# such a value from .env (it always did); only a page save is held to it. Owner question: cap the run too?
_PAGE_ONLY_RULES = {
    "REORDER_REMINDER_GAP_DAYS": (
        lambda value: value <= _MAX_STEP_WAIT_DAYS,
        f"Must be from 1 to {_MAX_STEP_WAIT_DAYS} days",
    ),
    "REORDER_REMINDER_SNOOZE_DAYS": (
        lambda value: value <= _MAX_STEP_WAIT_DAYS,
        f"Must be from 1 to {_MAX_STEP_WAIT_DAYS} days",
    ),
}


def _mode(cfg: Mapping[str, Any]) -> str:
    key = "REORDER_REMINDERS_MODE"
    raw = _raw(cfg, key)
    if _run_error(key, raw) is None:
        return raw.strip().lower()
    return _invalid(key, raw, MODE_OFF)


def _max_per_episode(cfg: Mapping[str, Any]) -> int:
    """Leniently CLAMPED to 1..MAX_REMINDERS_CEILING (the Settings page refuses instead, via `knob_error`)."""
    key = "REORDER_REMINDER_MAX_PER_EPISODE"
    raw = _raw(cfg, key)
    try:
        value = _as_int(raw)
    except (TypeError, ValueError):
        return _invalid(key, raw, REORDER_REMINDER_DEFAULTS[key])
    clamped = min(max(value, 1), MAX_REMINDERS_CEILING)
    if clamped != value:
        _invalid(key, value, clamped)
    return clamped


def _run_time(cfg: Mapping[str, Any]) -> datetime.time:
    key = "REORDER_REMINDER_LOCAL_TIME"
    raw = _raw(cfg, key)
    default = REORDER_REMINDER_DEFAULTS[key]
    if _parse_hhmm(raw) is None:
        return parse_local_time(raw, default)  # logs the malformed value, then the default
    if _run_error(key, raw) is None:
        return _parse_hhmm(raw)
    return _invalid(key, raw, parse_local_time(default))


def _base_url(cfg: Mapping[str, Any]) -> str:
    key = "ADMIN_UI_BASE_URL"
    raw = _raw(cfg, key)
    if isinstance(raw, str) and raw.strip().lower().startswith(("https://", "http://")):
        return raw.strip().rstrip("/")
    return _invalid(key, raw, REORDER_REMINDER_DEFAULTS[key])


def _parse_hhmm(raw: Any) -> Optional[datetime.time]:
    if not isinstance(raw, str):
        return None
    parts = raw.strip().split(":")
    if len(parts) != 2 or not (1 <= len(parts[0]) <= 2 and len(parts[1]) == 2):
        return None
    if not all(part.isdigit() for part in parts):
        return None
    hour, minute = int(parts[0]), int(parts[1])
    if hour > 23 or minute > 59:
        return None
    return datetime.time(hour, minute)
