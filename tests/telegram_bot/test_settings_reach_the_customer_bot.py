"""An admin's Settings-page value reaches the customer bot (spec 2026-12-13 §3).

The bot has no Flask: `WaterBusinessBot.initialize()` reads the `app_settings` rows through its asyncpg pool BEFORE any
handler is built, then a JobQueue job re-reads them every `SNAPSHOT_TTL_SECONDS`. Driven here through the real
`initialize()` and the real refresh job, with only the bot's SQL seam faked (the rows come back the way asyncpg hands
a json column back: as its text); the last test reads them from a real Postgres table through the bot's own
`DatabaseManager`.
"""

import json
from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from shared import business_config
from shared.settings import get_setting, store
from shared.settings.bot_sync import JOB_NAME, SELECT_OVERRIDES, load_settings_snapshot, schedule_settings_refresh
from tests.telegram_bot.ptb_harness import FakeDatabase, build_bot_harness, menu_already_installed
from tests.telegram_bot.test_cart_and_quantity_journeys import (
    TRANSLATIONS,
    WATER_ID,
    ServerCart,
    build_catalogue,
    deliberate_retap,
    install_cart_backend,
    t,
)
from tests.telegram_bot.test_flows_survive_restart import initialize_production_bot
from utils import format_price

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

DEFAULT_MINIMUM = business_config.MIN_ORDER_AMOUNT


@dataclass
class SettingsDatabase(FakeDatabase):
    """The harness's SQL seam plus the `app_settings` table: `rows` as `{KEY: value}`, or a read that fails."""

    settings: dict = field(default_factory=dict)
    fail: bool = False
    settings_reads: int = 0

    async def fetchall(self, query, *args):
        if query == SELECT_OVERRIDES:
            self.settings_reads += 1
            if self.fail:
                raise ConnectionError("the database went away")
            # asyncpg returns a json column as its text.
            return [{"key": key, "value": json.dumps(value)} for key, value in self.settings.items()]
        return await super().fetchall(query, *args)


@pytest.fixture(autouse=True)
def no_backend_loader(monkeypatch):
    """A bot process has no pull loader (that is the backend's `create_app`): its snapshot is only what it pushes."""
    monkeypatch.setattr(store, "_loader", None)


def refresh_job(application):
    jobs = application.job_queue.get_jobs_by_name(JOB_NAME)
    assert len(jobs) == 1, jobs
    return jobs[0]


async def test_initialize_reads_the_overrides_before_the_handlers_and_the_job_keeps_them_fresh(monkeypatch):
    import bot as bot_module

    database = SettingsDatabase(settings={"MIN_ORDER_AMOUNT": 50000})
    seen_by_handler_setup = []
    real_setup = bot_module.WaterBusinessBot._setup_handlers

    async def setup_handlers(self):
        seen_by_handler_setup.append(get_setting("MIN_ORDER_AMOUNT"))
        await real_setup(self)

    monkeypatch.setattr(bot_module.WaterBusinessBot, "_setup_handlers", setup_handlers)

    application = await initialize_production_bot(monkeypatch, database=database)

    # Read once, before the handlers were built: a value bound at start takes the override.
    assert seen_by_handler_setup == [50000]
    assert get_setting("MIN_ORDER_AMOUNT") == 50000

    job = refresh_job(application)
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
    assert get_setting("MIN_ORDER_AMOUNT") == DEFAULT_MINIMUM, "a reset row reads today's default again"
    assert database.settings_reads == 4


async def test_the_cart_screen_follows_the_admins_minimum_order_amount(monkeypatch):
    """The customer's cart: the checkout button and the 'add N more' line follow the admin's minimum, without a
    restart, and come back when the admin resets it."""
    import database as database_module

    database = SettingsDatabase()
    bot = await build_bot_harness(monkeypatch, translations=TRANSLATIONS, database=database)
    cart = ServerCart(build_catalogue())
    install_cart_backend(bot.backend, cart)
    await menu_already_installed(bot)
    user = bot.updates()
    schedule_settings_refresh(bot.application, database_module.db_manager)
    job = refresh_job(bot.application)

    cart.set(WATER_ID, 2)
    subtotal = cart.subtotal()
    assert DEFAULT_MINIMUM <= subtotal < 50000

    await deliberate_retap(bot, user.tap("cart_view"))
    assert "cart_checkout" in bot.telegram.last_shown().callback_data()

    database.settings = {"MIN_ORDER_AMOUNT": 50000}  # the admin saves on the Settings page
    await job.callback(None)
    await deliberate_retap(bot, user.tap("cart_view"))

    below = bot.telegram.last_shown()
    assert "cart_checkout" not in below.callback_data()
    assert t(
        "telegram.cart_min_order_warning",
        min_amount=format_price(50000),
        remaining=format_price(50000 - subtotal),
    ) in below.text

    database.settings = {}  # the admin resets it
    await job.callback(None)
    await deliberate_retap(bot, user.tap("cart_view"))
    assert "cart_checkout" in bot.telegram.last_shown().callback_data()


async def test_the_bots_database_manager_reads_a_real_app_settings_row(monkeypatch):
    """The SQL and the json decoding against Postgres, through the bot's own `DatabaseManager` and asyncpg pool."""
    import database as database_module
    from sqlalchemy import create_engine, text

    from tests.integration.conftest import transient_pg_database

    with transient_pg_database("bot_settings") as url:
        engine = create_engine(url)
        with engine.begin() as connection:
            # The columns `load_settings_snapshot` reads, typed as the migration types them.
            connection.execute(text("CREATE TABLE app_settings (key VARCHAR(100) PRIMARY KEY, value JSON NOT NULL)"))
            connection.execute(text("""INSERT INTO app_settings VALUES ('MIN_ORDER_AMOUNT', '45000'::json)"""))
        engine.dispose()

        asyncpg_url = url.replace("postgresql+psycopg2://", "postgresql://")
        monkeypatch.setattr(database_module.config.database, "url", asyncpg_url)
        monkeypatch.setattr(database_module.DatabaseManager, "POOL_MIN_SIZE", 1)
        manager = database_module.DatabaseManager()
        await manager.connect()
        try:
            assert await load_settings_snapshot(manager) is True
        finally:
            await manager.disconnect()

    assert get_setting("MIN_ORDER_AMOUNT") == 45000
