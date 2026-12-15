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
    NudgeConfig,
    current_nudge_config,
    knob_error,
    touch_offsets,
    touch_offsets_error,
)
from shared import business_config
from shared.settings import get_setting, store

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
RESTORED = sorted(NUDGE_CONSTANTS) + ["REGISTRATION_REMINDER_MODE"]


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


@pytest.fixture
def pushed_settings(monkeypatch):
    """`pushed_settings({KEY: value})`: the admin's overrides as a bot process holds them (no pull loader)."""
    monkeypatch.setattr(store, "_loader", None)
    return store.set_snapshot


def test_later_floor_is_24_hours_with_nothing_saved(pushed_settings):
    pushed_settings({})
    assert get_setting("REMINDER_LATER_FLOOR_HOURS") == 24
    assert not hasattr(business_config, "REMINDER_LATER_FLOOR_HOURS")  # the Settings-page def is its one home


def test_ladder_open_bound_is_last_offset_plus_close_after_last_plus_one_night(pushed_settings):
    pushed_settings({})
    assert business_config.ladder_open_bound_hours() == 96  # 48 + 24 + 24
    pushed_settings({"ADDRESS_REMINDER_OFFSETS_HOURS": [3, 24, 60], "ADDRESS_REMINDER_CLOSE_AFTER_LAST_HOURS": 30})
    assert business_config.ladder_open_bound_hours() == 114  # the admin's values, read at call time


def test_ladder_open_bound_is_never_below_the_form_close_plus_one_night(pushed_settings):
    pushed_settings({"ADDRESS_REMINDER_OFFSETS_HOURS": [3, 24, 30], "ADDRESS_FORM_CLOSE_HOURS": 72})
    assert business_config.ladder_open_bound_hours() == 96  # max(30 + 24, 72) + 24


def test_ladder_open_bound_with_no_offsets_falls_back_to_close_after_last(pushed_settings):
    pushed_settings({"ADDRESS_REMINDER_OFFSETS_HOURS": [], "ADDRESS_FORM_CLOSE_HOURS": 10})
    assert business_config.ladder_open_bound_hours() == 48  # max(0 + 24, 10) + 24


@pytest.mark.parametrize(
    "offsets, form_close, min_gap, error",
    [
        ((3, 24, 48), 72, 12, None),  # today's ladder
        ((), 10, 12, None),  # no reminders at all
        ((0, 1, 2), 72, 0, None),  # the runbook's quick dev ladder
        ((3,), 4, 72, None),  # one reminder: no gap to respect
        ((3, 24, 48, 60, 70, 71), 72, 0, "At most 5 reminders"),
        ((3, 24, 24), 72, 0, "The reminder hours must rise, for example 3, 24, 48"),
        ((24, 3), 72, 0, "The reminder hours must rise, for example 3, 24, 48"),
        ((3, 24, 48), 48, 12, "The form must close after the last reminder: more than 48 hours"),
        (
            (3, 24, 48),
            72,
            22,
            "The minimum gap between reminders must be at most 21 hours, the smallest step between them",
        ),
    ],
)
def test_the_address_ladder_rule_the_settings_page_refuses_a_save_by(offsets, form_close, min_gap, error):
    assert business_config.address_ladder_error(offsets, form_close, min_gap) == error


@pytest.mark.parametrize(
    "key, raw, error",
    [
        ("NUDGE_CART_MODE", "dry_run", None),
        ("NUDGE_ADDRESS_MODE", "loud", "Must be one of off, dry_run, on"),
        ("NUDGE_CART_MAX_AGE_HOURS", 1, None),
        ("NUDGE_CART_MAX_AGE_HOURS", 0, "Must be a whole number of hours, at least 1"),
        ("NUDGE_HOLDOUT_PERCENT", 0, None),
        ("NUDGE_HOLDOUT_PERCENT", 100, None),
        ("NUDGE_HOLDOUT_PERCENT", 101, "Must be a whole number from 0 to 100"),
        ("NUDGE_HOLDOUT_UNTIL", "", None),
        ("NUDGE_HOLDOUT_UNTIL", "2027-03-24", None),
        ("NUDGE_HOLDOUT_UNTIL", "soon", "Must be a date as YYYY-MM-DD, or empty for no end date"),
    ],
)
def test_knob_error_is_the_rule_the_settings_page_refuses_a_save_by(key, raw, error):
    """The same rule `from_mapping` applies leniently (the range tests below): one statement of each knob's range."""
    assert knob_error(key, raw) == error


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


def test_the_ladder_timing_defaults_are_the_former_rule_constants():
    """With nothing saved on the Settings page the ladder keeps the values it had as code constants."""
    assert (
        touch_offsets("address"),
        touch_offsets("cart"),
        touch_offsets("registration_closed"),
        get_setting("NUDGE_REGISTRATION_CLOSED_IDLE_HOURS"),
        get_setting("NUDGE_SPACING_HOURS"),
        get_setting("NUDGE_ACTIVE_NOW_MINUTES"),
        get_setting("NUDGE_REASON_RETENTION_DAYS"),
    ) == ((24, 72), (24, 72), (0,), 72, 24, 10, 365)


@pytest.mark.parametrize(
    "offsets, error",
    [
        ([24, 72], None),
        ([48], None),
        ([], "Give 1 to 2 reminder times"),
        ([24, 48, 96], "Give 1 to 2 reminder times"),
        ([72, 24], "The reminder hours must rise, for example 24, 72"),
        ([24, 24], "The reminder hours must rise, for example 24, 72"),
    ],
)
def test_touch_offsets_error(offsets, error):
    assert touch_offsets_error(offsets) == error
