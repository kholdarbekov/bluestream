"""The Settings page's Bot log level (BOT_LOG_LEVEL, group `system`) reaches the staff bot (spec 2026-12-13 §8).

The staff bot sets up logging at import with the setting's default (the environment's LOG_LEVEL), then
`StaffBot.initialize()` reads the `app_settings` rows and sets logging up again when a saved level differs. Driven
through the real `initialize()` with only the bot's SQL seam faked; `setup_logging` is recorded, not run, so the test
process keeps its logging.
"""

import os

import pytest

from tests.staff_bot.test_settings_reach_the_staff_bot import SettingsStaffDatabase, initialize_staff_bot

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def logging_setups(monkeypatch):
    """Every `setup_logging` call the staff bot module makes from here on, by its keyword arguments."""
    from staff_bot import bot as bot_module

    calls = []
    monkeypatch.setattr(bot_module, "setup_logging", lambda **kwargs: calls.append(kwargs))
    return calls


async def test_zero_rows_keep_the_level_set_at_import(monkeypatch, logging_setups):
    from staff_bot import bot as bot_module

    await initialize_staff_bot(monkeypatch, SettingsStaffDatabase(settings={}))

    assert bot_module.log_level == os.getenv("LOG_LEVEL", "INFO")
    assert logging_setups == []


async def test_initialize_sets_logging_up_again_with_a_saved_level(monkeypatch, logging_setups):
    from staff_bot import bot as bot_module

    level = "ERROR" if bot_module.log_level != "ERROR" else "WARNING"

    await initialize_staff_bot(monkeypatch, SettingsStaffDatabase(settings={"BOT_LOG_LEVEL": level}))

    assert logging_setups == [{"log_level": level, "log_to_file": False}]
