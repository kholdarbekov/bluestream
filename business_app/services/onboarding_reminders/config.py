"""Unfinished-flow reminder tunables: every reader builds a `NudgeConfig` here, so a bad value reads the same
everywhere. A bad value is logged and replaced by its default (an unknown mode reads as `off`). Nothing
raises: a typo in one knob must not stop the sweep, the worker or the beat schedule.

The literals live once in `shared/business_config.py` (`NUDGE_DEFAULTS`). The NUDGE_* knobs are admin-editable on
the Settings page (shared/settings/defs/engagement.py), which refuses on save what `knob_error` refuses here: one rule
per knob, read leniently by the sweep and strictly by the page. `current_app.config` serves the admin's value
(business_app/config/settings_overlay.py). The ladder's timing (NUDGE_TOUCH_OFFSETS_HOURS, the registration-closed
idle time, the spacing, the active-now pause, the reason retention) is on the same page, read through `get_setting`
where it is used; only the registration-closed reminder's single touch at its anchor is a fixed rule.
"""

import datetime
import logging
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Tuple

from flask import current_app

from business_app.services.reorder_reminders.config import MODE_DRY_RUN, MODE_OFF, MODE_ON, MODES
from shared.business_config import NUDGE_DEFAULTS, NUDGE_MAX_TOUCHES
from shared.settings import get_setting

logger = logging.getLogger(__name__)

__all__ = [
    "MODE_OFF",
    "MODE_DRY_RUN",
    "MODE_ON",
    "NudgeConfig",
    "current_nudge_config",
    "knob_error",
    "touch_offsets",
    "touch_offsets_error",
]

# The registration-closed reminder is one message ever, due at its anchor (D13).
REGISTRATION_CLOSED_OFFSETS_HOURS = (0,)

_MODE_KEYS = {
    "registration_closed": "NUDGE_REGISTRATION_CLOSED_MODE",
    "address": "NUDGE_ADDRESS_MODE",
    "cart": "NUDGE_CART_MODE",
}


@dataclass(frozen=True)
class NudgeConfig:
    modes: Mapping[str, str]
    cart_max_age_hours: int
    holdout_percent: int
    holdout_until: Optional[datetime.date]

    @classmethod
    def from_mapping(cls, cfg: Mapping[str, Any]) -> "NudgeConfig":
        """Build the config from Flask config, or any mapping with the same keys. Never raises."""
        return cls(
            modes={kind: _mode(cfg, key) for kind, key in _MODE_KEYS.items()},
            cart_max_age_hours=_cart_max_age_hours(cfg),
            holdout_percent=_holdout_percent(cfg),
            holdout_until=_holdout_until(cfg),
        )


def touch_offsets(kind: str) -> Tuple[int, ...]:
    """The hours after the anchor each touch of backend `kind` falls due; its length is the number of touches.
    The address and cart reminders' times are the Settings page's NUDGE_TOUCH_OFFSETS_HOURS, read now."""
    if kind == "registration_closed":
        return REGISTRATION_CLOSED_OFFSETS_HOURS
    return tuple(get_setting("NUDGE_TOUCH_OFFSETS_HOURS"))


def touch_offsets_error(offsets) -> Optional[str]:
    """Why `offsets` are not a reminder schedule, as the sentence the Settings page shows, or None: one or
    `NUDGE_MAX_TOUCHES` times (the bot renders no other touch), strictly rising."""
    offsets = list(offsets)
    if not 1 <= len(offsets) <= NUDGE_MAX_TOUCHES:
        return f"Give 1 to {NUDGE_MAX_TOUCHES} reminder times"
    if any(later <= earlier for earlier, later in zip(offsets, offsets[1:])):
        return "The reminder hours must rise, for example 24, 72"
    return None


def current_nudge_config() -> NudgeConfig:
    """The running app's config. Read it once per run or per send, never per row."""
    return NudgeConfig.from_mapping(current_app.config)


def _raw(cfg: Mapping[str, Any], key: str) -> Any:
    return cfg.get(key, NUDGE_DEFAULTS[key])


def _invalid(key: str, raw: Any, used: Any) -> Any:
    logger.error("onboarding_reminders: %s=%r is invalid; using %r", key, raw, used)
    return used


def _as_int(raw: Any) -> int:
    if isinstance(raw, bool):
        raise TypeError("a boolean is not a number")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        return int(raw.strip())
    raise TypeError(f"{type(raw).__name__} is not a number")


def knob_error(key: str, raw: Any) -> Optional[str]:
    """Why `raw` is not a valid value of the NUDGE_* knob `key`, as the sentence the Settings page shows, or None.

    The ONE statement of each knob's rule: `from_mapping` logs and replaces a value this refuses (leniently, so a
    typo never stops the sweep), and the Settings page refuses it on save (shared/settings/defs/engagement.py).
    """
    if key in _MODE_KEYS.values():
        mode = raw.strip().lower() if isinstance(raw, str) else None
        return None if mode in MODES else f"Must be one of {', '.join(MODES)}"
    if key == "NUDGE_CART_MAX_AGE_HOURS":
        value = _int_or_none(raw)
        return None if value is not None and value >= 1 else "Must be a whole number of hours, at least 1"
    if key == "NUDGE_HOLDOUT_PERCENT":
        value = _int_or_none(raw)
        return None if value is not None and 0 <= value <= 100 else "Must be a whole number from 0 to 100"
    if key == "NUDGE_HOLDOUT_UNTIL":
        return None if _holdout_date(raw) is not _INVALID else "Must be a date as YYYY-MM-DD, or empty for no end date"
    raise KeyError(key)


_INVALID = object()


def _int_or_none(raw: Any) -> Optional[int]:
    try:
        return _as_int(raw)
    except (TypeError, ValueError):
        return None


def _holdout_date(raw: Any) -> Any:
    """The holdout's end date, None for blank (no end date), `_INVALID` for anything else."""
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except (AttributeError, ValueError):
        return _INVALID


def _mode(cfg: Mapping[str, Any], key: str) -> str:
    raw = _raw(cfg, key)
    if knob_error(key, raw) is None:
        return raw.strip().lower()
    return _invalid(key, raw, MODE_OFF)


def _cart_max_age_hours(cfg: Mapping[str, Any]) -> int:
    key = "NUDGE_CART_MAX_AGE_HOURS"
    raw = _raw(cfg, key)
    if knob_error(key, raw) is None:
        return _as_int(raw)
    return _invalid(key, raw, NUDGE_DEFAULTS[key])


def _holdout_percent(cfg: Mapping[str, Any]) -> int:
    """Leniently CLAMPED to 0..100 (the Settings page refuses instead, via `knob_error`)."""
    key = "NUDGE_HOLDOUT_PERCENT"
    raw = _raw(cfg, key)
    value = _int_or_none(raw)
    if value is None:
        return _invalid(key, raw, NUDGE_DEFAULTS[key])
    if knob_error(key, raw) is None:
        return value
    return _invalid(key, raw, min(100, max(0, value)))


def _holdout_until(cfg: Mapping[str, Any]) -> Optional[datetime.date]:
    key = "NUDGE_HOLDOUT_UNTIL"
    raw = _raw(cfg, key)
    parsed = _holdout_date(raw)
    if parsed is _INVALID:
        return _invalid(key, raw, None)
    return parsed
