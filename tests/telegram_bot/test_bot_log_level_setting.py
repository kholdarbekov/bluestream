"""The Settings page's Bot log level (BOT_LOG_LEVEL, group `system`) reaches the customer bot (spec 2026-12-13 §8).

The bot sets up logging at import with the setting's default (the environment's LOG_LEVEL), before it can read the
`app_settings` rows; `WaterBusinessBot.initialize()` reads them and sets logging up again when a saved level differs.
Driven through the real `initialize()` (only the bot's SQL seam faked) and through the admin's real save
(`PATCH /api/v1/admin/settings`) read back by the bot's own snapshot load. `setup_logging` is recorded, not run, so
the test process keeps its logging.
"""

import os

import pytest

from shared.settings import REGISTRY, get_setting, store
from tests.telegram_bot.test_bot_limit_and_language_settings import SETTINGS, admin, bot_reads_the_table  # noqa: F401
from tests.telegram_bot.test_flows_survive_restart import initialize_production_bot
from tests.telegram_bot.test_settings_reach_the_customer_bot import SettingsDatabase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def logging_setups(monkeypatch):
    """Every `setup_logging` call the bot module makes from here on, by its keyword arguments."""
    import bot as bot_module

    monkeypatch.setattr(store, "_loader", None)  # a bot process has no pull loader: only what it pushes
    calls = []
    monkeypatch.setattr(bot_module, "setup_logging", lambda **kwargs: calls.append(kwargs))
    return calls


def _another_level():
    import bot as bot_module

    return "ERROR" if bot_module.log_level != "ERROR" else "WARNING"


def test_the_default_is_the_environments_log_level(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    assert REGISTRY["BOT_LOG_LEVEL"].default() == "WARNING"
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert REGISTRY["BOT_LOG_LEVEL"].default() == "INFO"


async def test_zero_rows_keep_the_level_set_at_import(monkeypatch, logging_setups):
    import bot as bot_module

    await initialize_production_bot(monkeypatch, database=SettingsDatabase(settings={}))

    assert bot_module.log_level == os.getenv("LOG_LEVEL", "INFO")
    assert logging_setups == []


async def test_initialize_sets_logging_up_again_with_a_saved_level(monkeypatch, logging_setups):
    level = _another_level()

    await initialize_production_bot(monkeypatch, database=SettingsDatabase(settings={"BOT_LOG_LEVEL": level}))

    assert logging_setups == [{"log_level": level, "log_to_file": False}]


async def test_the_admins_save_names_both_bots_and_reaches_the_bot(
    app, admin, bot_reads_the_table, logging_setups  # noqa: F811
):
    import bot as bot_module

    level = _another_level()
    response = app.test_client(use_cookies=False).patch(
        SETTINGS, json={"changes": {"BOT_LOG_LEVEL": level}}, headers=admin
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert sorted(response.get_json()["data"]["restart_required"]) == ["staff_bot", "telegram_bot"]

    await bot_reads_the_table()
    assert get_setting("BOT_LOG_LEVEL") == level
    bot_module.apply_saved_log_level()
    assert logging_setups == [{"log_level": level, "log_to_file": False}]
