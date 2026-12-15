"""An admin's Settings-page value reaches the staff bot (spec 2026-12-13 §3).

The real `StaffBot.initialize()`, with only its outside world stubbed (Telegram, the backend, Redis, the bot's SQL):
the `app_settings` rows are read through the bot's pool before any handler is built, and the JobQueue job re-reads
them every `SNAPSHOT_TTL_SECONDS`. The rows come back as asyncpg returns a json column: as its text.
"""

import json
from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from shared import business_config
from shared.settings import get_setting, store
from shared.settings.bot_sync import JOB_NAME, SELECT_OVERRIDES
from tests.staff_bot.ptb_harness import FakeStaffDatabase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@dataclass
class SettingsStaffDatabase(FakeStaffDatabase):
    settings: dict = field(default_factory=dict)
    fail: bool = False

    async def fetchall(self, query, *args):
        if query == SELECT_OVERRIDES:
            if self.fail:
                raise ConnectionError("the database went away")
            return [{"key": key, "value": json.dumps(value)} for key, value in self.settings.items()]
        return await super().fetchall(query, *args)


async def _nothing(*_args, **_kwargs):
    return None


async def initialize_staff_bot(monkeypatch, database):
    """`StaffBot.initialize()` itself; returns the bot. The handlers it builds are the production ones."""
    from shared.telegram_answered_callbacks import AnsweredCallbacksBot
    from staff_bot import bot as bot_module

    monkeypatch.setattr(store, "_loader", None)  # a bot process has no pull loader: only what it pushes
    monkeypatch.setenv("STAFF_SKIP_SCHEMA_CHECK", "true")
    monkeypatch.setattr(bot_module.config.telegram, "bot_token", "424242:STAFF-TEST-TOKEN")
    for method in ("connect", "disconnect", "execute", "fetchone", "fetchall", "fetchval"):
        monkeypatch.setattr(bot_module.db_manager, method, getattr(database, method))

    async def not_connected(self):
        return False

    async def me(self, *_args, **_kwargs):
        return type("Me", (), {"name": "@staff_test_bot", "id": 424242})()

    monkeypatch.setattr(bot_module.api_client, "start", _nothing)
    monkeypatch.setattr(bot_module.i18n, "load_translations", _nothing)
    monkeypatch.setattr(bot_module.webhook_server, "start", _nothing)
    monkeypatch.setattr(bot_module.TokenManager, "connect", not_connected)
    monkeypatch.setattr(AnsweredCallbacksBot, "get_me", me)
    monkeypatch.setattr(bot_module.StaffBot, "_setup_bot_commands", _nothing)
    # initialize() hands these modules the (absent) Redis; restored after the test.
    from staff_bot.utils import flow_state, location_nudge, new_order_pushes, route_card_state

    for module in (flow_state, route_card_state, new_order_pushes, location_nudge):
        monkeypatch.setattr(module, "_redis", getattr(module, "_redis", None), raising=False)

    staff_bot = bot_module.StaffBot()
    await staff_bot.initialize()
    return staff_bot


async def test_initialize_reads_the_overrides_before_the_handlers_and_the_job_keeps_them_fresh(monkeypatch):
    from staff_bot import bot as bot_module

    database = SettingsStaffDatabase(settings={"MIN_ORDER_AMOUNT": 50000})
    seen_by_handler_setup = []
    real_setup = bot_module.StaffBot._setup_handlers

    async def setup_handlers(self):
        seen_by_handler_setup.append(get_setting("MIN_ORDER_AMOUNT"))
        await real_setup(self)

    monkeypatch.setattr(bot_module.StaffBot, "_setup_handlers", setup_handlers)

    staff_bot = await initialize_staff_bot(monkeypatch, database)

    assert seen_by_handler_setup == [50000]
    assert staff_bot.application.handlers, "the production handlers were built"
    jobs = staff_bot.application.job_queue.get_jobs_by_name(JOB_NAME)
    assert len(jobs) == 1, jobs
    job = jobs[0]
    assert job.job.trigger.interval == timedelta(seconds=store.SNAPSHOT_TTL_SECONDS)

    database.settings = {"MIN_ORDER_AMOUNT": 35000}
    await job.callback(None)
    assert get_setting("MIN_ORDER_AMOUNT") == 35000

    database.fail = True
    await job.callback(None)
    assert get_setting("MIN_ORDER_AMOUNT") == 35000, "a failed read keeps the last good snapshot"

    database.fail = False
    database.settings = {}
    await job.callback(None)
    assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT


async def test_the_command_menu_follows_a_changed_default_language_with_no_restart(monkeypatch):
    """The global `/` menu (no language_code) is set at start in DEFAULT_LANGUAGE; the settings refresh that sees an
    admin's new DEFAULT_LANGUAGE re-sets it, and only then."""
    from shared.telegram_answered_callbacks import AnsweredCallbacksBot
    from staff_bot import bot as bot_module

    real_setup_bot_commands = bot_module.StaffBot._setup_bot_commands  # initialize_staff_bot stubs it
    database = SettingsStaffDatabase(settings={})
    staff_bot = await initialize_staff_bot(monkeypatch, database)

    global_menus = []

    async def set_my_commands(self, commands, language_code=None, *_args, **_kwargs):
        if language_code is None:
            global_menus.append([command.description for command in commands])
        return True

    monkeypatch.setattr(AnsweredCallbacksBot, "set_my_commands", set_my_commands)
    monkeypatch.setattr(bot_module.i18n, "get", lambda key, language=None, /, *a, **k: f"{language}:{key}")

    await real_setup_bot_commands(staff_bot)  # the start-up call initialize() makes
    start_language = get_setting("DEFAULT_LANGUAGE")
    assert global_menus == [[f"{start_language}:staff.command.{c}" for c in ("start", "menu", "help", "language")]]

    (job,) = staff_bot.application.job_queue.get_jobs_by_name(JOB_NAME)
    await job.callback(None)
    assert len(global_menus) == 1, "an unchanged language sets nothing"

    new_language = "ru" if start_language != "ru" else "en"
    database.settings = {"DEFAULT_LANGUAGE": new_language}
    await job.callback(None)
    assert global_menus[-1] == [f"{new_language}:staff.command.{c}" for c in ("start", "menu", "help", "language")]

    await job.callback(None)
    assert len(global_menus) == 2, "set once per change"
