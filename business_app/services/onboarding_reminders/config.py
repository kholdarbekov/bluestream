"""Unfinished-flow reminder tunables: every reader builds a `NudgeConfig` here, so a bad value reads the same
everywhere. A bad value is logged and replaced by its default (an unknown mode reads as `off`). Nothing
raises: a typo in one knob must not stop the sweep, the worker or the beat schedule.

The literals live once in `shared/business_config.py` (`NUDGE_DEFAULTS`); the rule constants below are
fixed rules, not tunables.
"""

import datetime
import logging
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Tuple

from flask import current_app

from business_app.services.reorder_reminders.config import MODE_DRY_RUN, MODE_OFF, MODE_ON, MODES
from shared.business_config import NUDGE_DEFAULTS

logger = logging.getLogger(__name__)

__all__ = ["MODE_OFF", "MODE_DRY_RUN", "MODE_ON", "NudgeConfig", "current_nudge_config", "touch_offsets"]

# Hours after the flow went idle that touch 1 and touch 2 fall due.
TOUCH_OFFSETS_HOURS = (24, 72)
# The registration-closed reminder is one message ever, due at its anchor (D13).
REGISTRATION_CLOSED_OFFSETS_HOURS = (0,)
# A closed registration is nudged once the customer has been idle this long.
REGISTRATION_CLOSED_IDLE_HOURS = 72
# Two nudges to one customer are never closer together than this.
SPACING_HOURS = 24
# Activity within this many minutes means the customer is in the bot right now: no nudge.
ACTIVE_NOW_MINUTES = 10
# How long a recorded reason ("What stopped you?") is kept.
REASON_RETENTION_DAYS = 365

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
    """The hours after the anchor each touch of backend `kind` falls due; its length is the number of touches."""
    return REGISTRATION_CLOSED_OFFSETS_HOURS if kind == "registration_closed" else TOUCH_OFFSETS_HOURS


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


def _mode(cfg: Mapping[str, Any], key: str) -> str:
    raw = _raw(cfg, key)
    value = raw.strip().lower() if isinstance(raw, str) else None
    if value in MODES:
        return value
    return _invalid(key, raw, MODE_OFF)


def _cart_max_age_hours(cfg: Mapping[str, Any]) -> int:
    key = "NUDGE_CART_MAX_AGE_HOURS"
    raw = _raw(cfg, key)
    try:
        value = _as_int(raw)
    except (TypeError, ValueError):
        value = None
    if value is not None and value >= 1:
        return value
    return _invalid(key, raw, NUDGE_DEFAULTS[key])


def _holdout_percent(cfg: Mapping[str, Any]) -> int:
    key = "NUDGE_HOLDOUT_PERCENT"
    raw = _raw(cfg, key)
    try:
        value = _as_int(raw)
    except (TypeError, ValueError):
        return _invalid(key, raw, NUDGE_DEFAULTS[key])
    if 0 <= value <= 100:
        return value
    return _invalid(key, raw, min(100, max(0, value)))


def _holdout_until(cfg: Mapping[str, Any]) -> Optional[datetime.date]:
    key = "NUDGE_HOLDOUT_UNTIL"
    raw = _raw(cfg, key)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    try:
        return datetime.date.fromisoformat(raw.strip())
    except (AttributeError, ValueError):
        return _invalid(key, raw, None)
