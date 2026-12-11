"""Nudge tunables: one literal each in shared/business_config.py, validated leniently by `NudgeConfig`.

Same four facts tests/unit/test_reorder_reminder_config.py pins (literal + default + type, Flask mirror,
derived by name in config/base.py, a malformed env value never breaks an import), then the range rules.
"""

import importlib
import logging
from datetime import date
from pathlib import Path

import pytest

from business_app.services.onboarding_reminders.config import (
    ACTIVE_NOW_MINUTES,
    REASON_RETENTION_DAYS,
    REGISTRATION_CLOSED_IDLE_HOURS,
    SPACING_HOURS,
    TOUCH_OFFSETS_HOURS,
    NudgeConfig,
    current_nudge_config,
)
from shared import business_config

pytestmark = pytest.mark.unit

CONFIG_LOGGER = "business_app.services.onboarding_reminders.config"

NUDGE_CONSTANTS = {  # name -> (spec default, exact type); DATA from spec §6, §10.4, §11
    "NUDGE_REGISTRATION_CLOSED_MODE": ("off", str),
    "NUDGE_ADDRESS_MODE": ("off", str),
    "NUDGE_CART_MODE": ("off", str),
    "NUDGE_CART_MAX_AGE_HOURS": (96, int),
    "NUDGE_HOLDOUT_PERCENT": (20, int),
    "NUDGE_HOLDOUT_UNTIL": ("", str),
}
BASE_CONFIG_PATH = Path(__file__).resolve().parents[2] / "business_app" / "config" / "base.py"
RESTORED = sorted(NUDGE_CONSTANTS) + ["REGISTRATION_REMINDER_MODE", "REMINDER_LATER_FLOOR_HOURS"]


@pytest.fixture
def restore_business_config():
    """`importlib.reload` rebinds the live module every bot imports by name; put it back."""
    originals = {name: getattr(business_config, name) for name in RESTORED if hasattr(business_config, name)}
    yield
    importlib.reload(business_config)
    for name, value in originals.items():
        setattr(business_config, name, value)


@pytest.fixture(autouse=True)
def capture_config_logger(caplog):
    """The `app` fixture sets `propagate = False` on the `business_app` logger, so attach caplog's handler
    to the module logger directly."""
    logger = logging.getLogger(CONFIG_LOGGER)
    logger.addHandler(caplog.handler)
    yield
    logger.removeHandler(caplog.handler)


def _logged(caplog) -> str:
    return " ".join(r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("name", sorted(NUDGE_CONSTANTS))
def test_business_config_defines_each_nudge_knob_with_its_spec_default(monkeypatch, restore_business_config, name):
    default, expected_type = NUDGE_CONSTANTS[name]
    monkeypatch.delenv(name, raising=False)

    reloaded = importlib.reload(business_config)

    assert getattr(reloaded, name) == default
    assert type(getattr(reloaded, name)) is expected_type
    assert reloaded.NUDGE_DEFAULTS[name] == default


@pytest.mark.parametrize("name", sorted(NUDGE_CONSTANTS))
def test_flask_config_mirrors_each_nudge_knob(app, name):
    assert app.config[name] == getattr(business_config, name)


def test_base_config_derives_each_nudge_knob_by_name():
    source = BASE_CONFIG_PATH.read_text(encoding="utf-8")

    missing = [name for name in NUDGE_CONSTANTS if f"{name} = business_config.{name}" not in source]

    assert missing == []


def test_a_malformed_nudge_number_is_logged_and_never_breaks_the_import(monkeypatch, restore_business_config, caplog):
    monkeypatch.setenv("NUDGE_CART_MAX_AGE_HOURS", "ninety")

    with caplog.at_level(logging.ERROR, logger="shared.business_config"):
        reloaded = importlib.reload(business_config)

    assert reloaded.NUDGE_CART_MAX_AGE_HOURS == 96
    assert "NUDGE_CART_MAX_AGE_HOURS" in _logged(caplog)


@pytest.mark.parametrize(
    "raw, expected", [(None, "on"), ("off", "off"), (" OFF ", "off"), ("on", "on"), ("dry_run", "on"), ("0", "on")]
)
def test_registration_reminder_mode_is_on_or_off_and_a_typo_reads_on(
    monkeypatch, restore_business_config, caplog, raw, expected
):
    if raw is None:
        monkeypatch.delenv("REGISTRATION_REMINDER_MODE", raising=False)
    else:
        monkeypatch.setenv("REGISTRATION_REMINDER_MODE", raw)

    with caplog.at_level(logging.ERROR, logger="shared.business_config"):
        reloaded = importlib.reload(business_config)

    assert reloaded.REGISTRATION_REMINDER_MODE == expected
    if raw in ("dry_run", "0"):
        assert "REGISTRATION_REMINDER_MODE" in _logged(caplog)


def test_later_floor_is_24_hours():
    assert business_config.REMINDER_LATER_FLOOR_HOURS == 24


def test_ladder_open_bound_is_last_offset_plus_close_after_last_plus_one_night(monkeypatch):
    assert business_config.ladder_open_bound_hours() == 96  # 48 + 24 + 24
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_OFFSETS_HOURS", (3, 24, 60))
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS", 30)
    assert business_config.ladder_open_bound_hours() == 114  # read at call time, not frozen at import


def test_ladder_open_bound_is_never_below_the_form_close_plus_one_night(monkeypatch):
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_OFFSETS_HOURS", (3, 24, 30))
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS", 24)
    monkeypatch.setattr(business_config, "ADDRESS_FORM_CLOSE_HOURS", 72)
    assert business_config.ladder_open_bound_hours() == 96  # max(30 + 24, 72) + 24


def test_ladder_open_bound_with_no_offsets_falls_back_to_close_after_last(monkeypatch):
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_OFFSETS_HOURS", ())
    monkeypatch.setattr(business_config, "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS", 24)
    monkeypatch.setattr(business_config, "ADDRESS_FORM_CLOSE_HOURS", 10)
    assert business_config.ladder_open_bound_hours() == 48  # max(0 + 24, 10) + 24


def test_defaults_build_the_shipped_config():
    cfg = NudgeConfig.from_mapping(business_config.NUDGE_DEFAULTS)

    assert dict(cfg.modes) == {"registration_closed": "off", "address": "off", "cart": "off"}
    assert (cfg.cart_max_age_hours, cfg.holdout_percent, cfg.holdout_until) == (96, 20, None)
    assert NudgeConfig.from_mapping({}) == cfg  # a missing key reads as its default


@pytest.mark.parametrize(
    "raw, expected", [(" DRY_RUN ", "dry_run"), ("on", "on"), ("loud", "off"), (None, "off"), (3, "off")]
)
def test_a_mode_is_off_dry_run_or_on_and_anything_else_reads_off(raw, expected):
    assert NudgeConfig.from_mapping({"NUDGE_CART_MODE": raw}).modes["cart"] == expected


@pytest.mark.parametrize("raw, expected", [("120", 120), (120, 120), ("0", 96), (-5, 96), ("abc", 96), (True, 96)])
def test_cart_max_age_must_be_a_positive_hour_count(raw, expected):
    assert NudgeConfig.from_mapping({"NUDGE_CART_MAX_AGE_HOURS": raw}).cart_max_age_hours == expected


@pytest.mark.parametrize("raw, expected", [(20, 20), ("0", 0), (150, 100), (-3, 0), ("x", 20)])
def test_holdout_percent_is_clamped_to_0_100(raw, expected):
    assert NudgeConfig.from_mapping({"NUDGE_HOLDOUT_PERCENT": raw}).holdout_percent == expected


@pytest.mark.parametrize("raw, expected", [("2027-03-10", date(2027, 3, 10)), ("", None), (None, None), ("10/03/2027", None)])
def test_holdout_until_is_an_iso_date_or_none(raw, expected):
    assert NudgeConfig.from_mapping({"NUDGE_HOLDOUT_UNTIL": raw}).holdout_until == expected


def test_every_invalid_value_is_logged_and_nothing_raises(caplog):
    with caplog.at_level(logging.ERROR, logger=CONFIG_LOGGER):
        NudgeConfig.from_mapping(
            {"NUDGE_ADDRESS_MODE": "loud", "NUDGE_HOLDOUT_PERCENT": 150, "NUDGE_HOLDOUT_UNTIL": "soon"}
        )

    logged = _logged(caplog)
    assert all(k in logged for k in ("NUDGE_ADDRESS_MODE", "NUDGE_HOLDOUT_PERCENT", "NUDGE_HOLDOUT_UNTIL"))


def test_current_nudge_config_reads_the_running_app(app, monkeypatch):
    monkeypatch.setitem(app.config, "NUDGE_ADDRESS_MODE", "dry_run")

    assert current_nudge_config().modes["address"] == "dry_run"


def test_rule_constants():
    assert (
        TOUCH_OFFSETS_HOURS,
        REGISTRATION_CLOSED_IDLE_HOURS,
        SPACING_HOURS,
        ACTIVE_NOW_MINUTES,
        REASON_RETENTION_DAYS,
    ) == ((24, 72), 72, 24, 10, 365)
