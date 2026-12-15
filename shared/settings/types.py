"""`SettingDef`: one admin-editable setting, and the coercion + validation rule of its type.

Pure: imports nothing from Flask or the app, so every process (gunicorn, Celery, both bots) can load it.

A stored override is JSON. `SettingDef.coerce` turns what the admin UI sends (or what the `app_settings` row holds)
into the Python value consumers read, and raises `SettingValueError` with a human sentence when it cannot;
`SettingDef.check` then applies the def's own bounds and choices. `SettingDef.to_json` is the inverse of `coerce`
(a `Decimal` is stored as its string, everything else as itself).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping, Optional, Tuple, Union
from urllib.parse import urlsplit

SETTING_TYPES: Tuple[str, ...] = (
    "int",
    "float",
    "decimal",
    "bool",
    "str",
    "text",
    "url",
    "email",
    "time_hhmm",
    "enum",
    "int_list",
    "str_list",
    "json",
)
APPLY_MODES: Tuple[str, ...] = ("live", "restart")
# Every process that can read a setting; `services` and `restart_services` name these.
SERVICES: Tuple[str, ...] = ("business_app", "celery_worker", "celery_beat", "telegram_bot", "staff_bot", "admin_ui")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_TRUE = {"true", "1", "yes", "on"}
_FALSE = {"false", "0", "no", "off"}


class SettingValueError(ValueError):
    """A value a setting refuses. The message is the sentence shown next to the field."""


class _FlaskConfigDefault:
    """Sentinel `SettingDef.default`: "today's value is the raw `current_app.config[KEY]`".

    Keeps the per-environment config-class value (production vs development vs testing). Only backend/Celery
    readers may use such a def: the bots have no Flask config.
    """

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "FLASK_CONFIG"


FLASK_CONFIG = _FlaskConfigDefault()

CrossFieldValidator = Callable[[Any, Mapping[str, Any]], Optional[str]]


@dataclass(frozen=True)
class SettingDef:
    """One setting. `key` is the existing env/config name (UPPER_SNAKE)."""

    key: str
    group: str
    section: str
    type: str
    default: Union[Callable[[], Any], _FlaskConfigDefault]
    label: str
    description: str
    unit: Optional[str] = None
    min: Optional[Union[int, float]] = None
    max: Optional[Union[int, float]] = None
    choices: Optional[Tuple[Any, ...]] = None
    apply: str = "live"
    restart_services: Tuple[str, ...] = ()
    services: Tuple[str, ...] = ()
    # (value, effective) -> error sentence or None. `effective` maps EVERY registered key to the value it will have
    # after the save (overrides merged over defaults), so a rule can compare two settings. It runs only when this
    # def is saved/reset or when one of `depends_on` is (`SettingsService`), so one stale .env value elsewhere never
    # blocks an unrelated save.
    validate: Optional[CrossFieldValidator] = None
    # The other keys `validate` reads from `effective`: a save or reset of any of them re-runs this def's check and
    # rule too (registry asserts each key exists).
    depends_on: Tuple[str, ...] = ()
    warning: Optional[str] = None
    client: bool = False
    # Celery beat builds its schedule from this value once, at start (`celery_app.beat_settings`). The DB scheduler
    # compares those start values with the current ones on every sync and restarts beat when one differs
    # (`DBBackedScheduler`), so such a setting is live (`apply="live"`, "celery_beat" in `services`): it takes
    # effect within a few minutes with no restart by hand.
    beat_reload: bool = False

    def __post_init__(self):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", self.key):
            raise ValueError(f"setting key {self.key!r} must be UPPER_SNAKE")
        if self.type not in SETTING_TYPES:
            raise ValueError(f"{self.key}: unknown type {self.type!r}")
        if self.apply not in APPLY_MODES:
            raise ValueError(f"{self.key}: apply must be one of {APPLY_MODES}")
        if self.apply == "restart" and not self.restart_services:
            raise ValueError(f"{self.key}: a restart-bound setting must name its restart_services")
        unknown = set(self.services) | set(self.restart_services)
        unknown -= set(SERVICES)
        if unknown:
            raise ValueError(f"{self.key}: unknown services {sorted(unknown)}")
        if self.type == "enum" and not self.choices:
            raise ValueError(f"{self.key}: an enum needs choices")
        if not (self.default is FLASK_CONFIG or callable(self.default)):
            raise ValueError(f"{self.key}: default must be a zero-arg callable or FLASK_CONFIG")
        if not self.label or not self.description:
            raise ValueError(f"{self.key}: label and description are required")
        if self.beat_reload and (self.apply != "live" or "celery_beat" not in self.services):
            raise ValueError(f"{self.key}: beat_reload needs apply='live' and 'celery_beat' in services")
        if not isinstance(self.depends_on, tuple):
            raise ValueError(f"{self.key}: depends_on must be a tuple of keys")
        if self.depends_on and self.validate is None:
            raise ValueError(f"{self.key}: depends_on names the keys a validate rule reads; give it validate=")
        if self.key in self.depends_on:
            raise ValueError(f"{self.key}: depends_on lists the other keys its rule reads, not itself")

    # ── coercion ──────────────────────────────────────────────────────────

    def coerce(self, raw: Any) -> Any:
        """`raw` (JSON from the UI or the DB row) as this setting's Python value, or `SettingValueError`."""
        if raw is None:
            raise SettingValueError("A value is required")
        coerce = getattr(self, f"_coerce_{self.type}")
        return coerce(raw)

    def check(self, value: Any) -> None:
        """Bounds and choices of an already-coerced value; `SettingValueError` names the broken one."""
        if self.type in ("int", "float", "decimal"):
            self._check_bounds(value)
        elif self.type == "int_list":
            for item in value:
                self._check_bounds(item)
        if self.choices is not None and self.type != "enum":
            values = value if self.type in ("int_list", "str_list") else [value]
            for item in values:
                if item not in self.choices:
                    raise SettingValueError(f"{item!r} is not one of {list(self.choices)}")

    def clean(self, raw: Any) -> Any:
        """`coerce` then `check`: the value as it will be stored and read."""
        value = self.coerce(raw)
        self.check(value)
        return value

    def to_json(self, value: Any) -> Any:
        """The JSON form of a coerced value (what the DB row and the API carry)."""
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, tuple):
            return list(value)
        return value

    def _check_bounds(self, value) -> None:
        if self.min is not None and value < self.min:
            raise SettingValueError(f"Must be at least {self.min}")
        if self.max is not None and value > self.max:
            raise SettingValueError(f"Must be at most {self.max}")

    @staticmethod
    def _coerce_int(raw) -> int:
        if isinstance(raw, bool):
            raise SettingValueError("Must be a whole number")
        if isinstance(raw, int):
            return raw
        if isinstance(raw, float) and raw.is_integer():
            return int(raw)
        if isinstance(raw, str):
            try:
                return int(raw.strip())
            except ValueError:
                pass
        raise SettingValueError("Must be a whole number")

    @staticmethod
    def _coerce_float(raw) -> float:
        if isinstance(raw, bool):
            raise SettingValueError("Must be a number")
        value = None
        if isinstance(raw, (int, float)):
            value = float(raw)
        elif isinstance(raw, str):
            try:
                value = float(raw.strip())
            except ValueError:
                pass
        # NaN passes every bound (each comparison is False) and neither NaN nor ±inf is JSON a json column takes.
        if value is None or not math.isfinite(value):
            raise SettingValueError("Must be a number")
        return value

    @staticmethod
    def _coerce_decimal(raw) -> Decimal:
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
            raise SettingValueError("Must be a number")
        try:
            value = Decimal(str(raw).strip())
        except InvalidOperation:
            raise SettingValueError("Must be a number") from None
        if not value.is_finite():
            raise SettingValueError("Must be a number")
        return value

    @staticmethod
    def _coerce_bool(raw) -> bool:
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.strip().lower() in _TRUE | _FALSE:
            return raw.strip().lower() in _TRUE
        raise SettingValueError("Must be on or off")

    @staticmethod
    def _coerce_str(raw) -> str:
        if not isinstance(raw, str):
            raise SettingValueError("Must be text")
        return raw.strip()

    @staticmethod
    def _coerce_text(raw) -> str:
        if not isinstance(raw, str):
            raise SettingValueError("Must be text")
        return raw

    @staticmethod
    def _coerce_url(raw) -> str:
        if not isinstance(raw, str):
            raise SettingValueError("Must be a web address")
        value = raw.strip()
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise SettingValueError("Must be a web address starting with http:// or https://")
        return value

    @staticmethod
    def _coerce_email(raw) -> str:
        if not isinstance(raw, str) or not _EMAIL.match(raw.strip()):
            raise SettingValueError("Must be an email address")
        return raw.strip()

    @staticmethod
    def _coerce_time_hhmm(raw) -> str:
        if not isinstance(raw, str):
            raise SettingValueError("Must be a time as HH:MM")
        match = _HHMM.match(raw.strip())
        if not match:
            raise SettingValueError("Must be a time as HH:MM")
        return f"{int(match.group(1)):02d}:{match.group(2)}"

    def _coerce_enum(self, raw):
        if raw not in self.choices:
            raise SettingValueError(f"Must be one of {list(self.choices)}")
        return raw

    def _coerce_int_list(self, raw) -> list:
        items = self._list_items(raw)
        try:
            return [self._coerce_int(item) for item in items]
        except SettingValueError:
            raise SettingValueError("Must be a list of whole numbers") from None

    def _coerce_str_list(self, raw) -> list:
        items = self._list_items(raw)
        if not all(isinstance(item, str) for item in items):
            raise SettingValueError("Must be a list of text values")
        return [item.strip() for item in items if item.strip()]

    @staticmethod
    def _list_items(raw) -> list:
        """A JSON list as sent, or the comma-separated form an env var uses."""
        if isinstance(raw, (list, tuple)):
            return list(raw)
        if isinstance(raw, str):
            return [part.strip() for part in raw.split(",") if part.strip()]
        raise SettingValueError("Must be a list")

    @staticmethod
    def _coerce_json(raw):
        if not isinstance(raw, (dict, list)):
            raise SettingValueError("Must be a JSON object or list")
        return raw
