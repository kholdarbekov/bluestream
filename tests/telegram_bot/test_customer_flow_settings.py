"""The admin's Settings-page values for the customer bot's flow timeouts, saved flow answers and reminder sweep reach
the bot (spec 2026-12-13, group `bots`, sections customer_bot_flows and bot_reminder_sweep).

Each value is saved the way the admin UI saves it (`PATCH /api/v1/admin/settings` with an admin token) into the real
`app_settings` table. The bot then reads that table the way production does: `WaterBusinessBot.initialize()` runs
`load_settings_snapshot` through its own SQL seam BEFORE it builds the handlers and schedules the sweeps (the
restart-bound values), and the JobQueue refresh does the same for the live ones. A reset brings today's values back.
"""

import os
import uuid
from dataclasses import dataclass
from datetime import timedelta

import pytest
import redis.asyncio as aioredis

# Module-level, before anything below touches them, so `utils`, `i18n` and `config` resolve as the BOT's versions.
import bot as bot_module  # noqa: F401
from flow_persistence import RedisFlowPersistence
from handlers.conversation_states import WEB_LINK_CONFIRM
from shared.redis_keyspace import RedisKeyspace
from shared.settings import REGISTRY, get_setting
from shared.settings.bot_sync import SELECT_OVERRIDES
from tests.telegram_bot.ptb_harness import FakeDatabase
from tests.telegram_bot.test_bot_limit_and_language_settings import (  # noqa: F401  (fixtures)
    SETTINGS,
    AppSettingsTable,
    _reset,
    _save,
    admin,
    bot_reads_the_table,
)
from tests.telegram_bot.test_flows_survive_restart import initialize_production_bot

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

DAY = 24 * 3600

# The six conversations bound at build, and the key each reads.
CONVERSATION_KEYS = {
    "registration": "REGISTRATION_BACKSTOP_S",
    "phone_verification": "PHONE_VERIFICATION_TIMEOUT_S",
    "subscription_creation": "SUBSCRIPTION_CREATION_TIMEOUT_S",
    "item_management": "ITEM_MANAGEMENT_TIMEOUT_S",
    "update_item": "UPDATE_ITEM_TIMEOUT_S",
}
TODAY = {
    "REGISTRATION_BACKSTOP_S": 7 * DAY,
    "PHONE_VERIFICATION_TIMEOUT_S": 900,
    "SUBSCRIPTION_CREATION_TIMEOUT_S": 3600,
    "ITEM_MANAGEMENT_TIMEOUT_S": 1800,
    "UPDATE_ITEM_TIMEOUT_S": 1800,
}
ADMINS = {
    "REGISTRATION_BACKSTOP_S": 5 * DAY,
    "PHONE_VERIFICATION_TIMEOUT_S": 1200,
    "SUBSCRIPTION_CREATION_TIMEOUT_S": 7200,
    "ITEM_MANAGEMENT_TIMEOUT_S": 2400,
    "UPDATE_ITEM_TIMEOUT_S": 600,
}
SWEEPS = ("registration_sweep", "address_form_sweep")


@dataclass
class TableBackedDatabase(FakeDatabase):
    """The harness's SQL seam, with the `app_settings` read answered by the real table the admin's save wrote."""

    table: object = None

    async def fetchall(self, query, *args):
        if query == SELECT_OVERRIDES:
            return await self.table.fetchall(query, *args)
        return await super().fetchall(query, *args)


async def start_the_bot(monkeypatch, db):
    """A bot (re)start: the real `initialize()`, reading the overrides from the real table."""
    return await initialize_production_bot(monkeypatch, database=TableBackedDatabase(table=AppSettingsTable(db)))


def timeouts(application):
    conversations = {handler.name: handler for group in application.handlers.values() for handler in group
                     if getattr(handler, "name", None) in CONVERSATION_KEYS}
    found = {key: conversations[name].conversation_timeout for name, key in CONVERSATION_KEYS.items()}
    found["WEB_LINK_CARD_TIMEOUT_S"] = conversations["registration"].timeout_for(WEB_LINK_CONFIRM)
    return found


def sweep_intervals(application):
    return {name: application.job_queue.get_jobs_by_name(name)[0].job.trigger.interval for name in SWEEPS}


async def test_a_restart_builds_the_flows_and_sweeps_with_the_admins_values(app, db, admin, monkeypatch):
    # No override: the owner's idle windows and the ten-minute sweep, as before the Settings page.
    application = await start_the_bot(monkeypatch, db)
    assert timeouts(application) == {**TODAY, "WEB_LINK_CARD_TIMEOUT_S": 600}
    assert sweep_intervals(application) == dict.fromkeys(SWEEPS, timedelta(seconds=600))

    _save(app, admin, {**ADMINS, "WEB_LINK_CARD_TIMEOUT_S": 300, "REMINDER_LADDER_SWEEP_INTERVAL_SECONDS": 120})
    application = await start_the_bot(monkeypatch, db)
    assert timeouts(application) == {**ADMINS, "WEB_LINK_CARD_TIMEOUT_S": 300}
    assert sweep_intervals(application) == dict.fromkeys(SWEEPS, timedelta(seconds=120))

    _reset(app, admin, *ADMINS, "WEB_LINK_CARD_TIMEOUT_S", "REMINDER_LADDER_SWEEP_INTERVAL_SECONDS")
    application = await start_the_bot(monkeypatch, db)
    assert timeouts(application) == {**TODAY, "WEB_LINK_CARD_TIMEOUT_S": 600}
    assert sweep_intervals(application) == dict.fromkeys(SWEEPS, timedelta(seconds=600))


def _refused(app, admin, changes):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def test_the_page_refuses_timeouts_that_break_each_other(app, admin):
    """Each rule sits on one def and names it; a save of the other key alone runs it too (`depends_on`)."""
    # The sign-up may not outlive its saved answers, whichever of the two is saved.
    assert set(_refused(app, admin, {"REGISTRATION_BACKSTOP_S": 8 * DAY})) == {"REGISTRATION_BACKSTOP_S"}
    assert set(_refused(app, admin, {"USER_DATA_TTL_SECONDS": 6 * DAY})) == {"REGISTRATION_BACKSTOP_S"}
    # Nor end before the bot's reminders can close it: today the 48 h reminder, held back up to a day for the night,
    # plus its 24 h to answer and two 10-minute sweeps (the reminder's and the close's) = 96 h 20 min...
    lowest = 96 * 3600 + 2 * 600
    assert _refused(app, admin, {"REGISTRATION_BACKSTOP_S": lowest - 1}) == {"REGISTRATION_BACKSTOP_S": (
        f"Must be at least {lowest} seconds (about 96 hours), the latest the bot's reminders can close an unfinished "
        "sign-up (its last reminder held back overnight, plus the reminder checks), or the sign-up would end before "
        "its reminders do"
    )}
    _save(app, admin, {"REGISTRATION_BACKSTOP_S": lowest})
    _reset(app, admin, "REGISTRATION_BACKSTOP_S")
    # ...also when the reminders' close is what moves (an engagement key saved on its own)...
    assert set(_refused(app, admin, {"ADDRESS_FORM_CLOSE_HOURS": 200})) == {"REGISTRATION_BACKSTOP_S"}
    # ...or the sweep that acts on it, saved on its own against a backstop at today's bound.
    _save(app, admin, {"REGISTRATION_BACKSTOP_S": lowest})
    assert set(_refused(app, admin, {"REMINDER_LADDER_SWEEP_INTERVAL_SECONDS": 900})) == {"REGISTRATION_BACKSTOP_S"}
    _reset(app, admin, "REGISTRATION_BACKSTOP_S")

    # The phone step outlives its code.
    _save(app, admin, {"PHONE_VERIFICATION_TIMEOUT_S": 300})
    assert set(_refused(app, admin, {"OTP_EXPIRY_SECONDS": 500})) == {"PHONE_VERIFICATION_TIMEOUT_S"}
    # A new subscription outlives the product step inside it.
    assert set(_refused(app, admin, {"ITEM_MANAGEMENT_TIMEOUT_S": 5400})) == {"SUBSCRIPTION_CREATION_TIMEOUT_S"}
    assert set(_refused(app, admin, {"SUBSCRIPTION_CREATION_TIMEOUT_S": 1200})) == {"SUBSCRIPTION_CREATION_TIMEOUT_S"}

    # Moved together, the rules hold: accepted.
    _save(app, admin, {"REGISTRATION_BACKSTOP_S": 10 * DAY, "USER_DATA_TTL_SECONDS": 10 * DAY})
    _save(app, admin, {"OTP_EXPIRY_SECONDS": 500, "PHONE_VERIFICATION_TIMEOUT_S": 600})
    _save(app, admin, {"ITEM_MANAGEMENT_TIMEOUT_S": 5400, "SUBSCRIPTION_CREATION_TIMEOUT_S": 5400})


@pytest.fixture
async def namespace():
    name = f"test-flow-ttl-{uuid.uuid4().hex}"
    yield name
    client = aioredis.from_url(os.environ["REDIS_URL"])
    try:
        keys = [key async for key in client.scan_iter(match=f"{name}:*")]
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()


async def test_saved_flow_answers_live_as_long_as_the_admin_says(app, admin, bot_reads_the_table, namespace):
    """Bound when the bot builds its persistence at start, after the settings read, so a new answer life applies at
    the same restart as the sign-up backstop it must cover (a running bot keeps writing with the life it started with).
    """
    key = f"{namespace}:{RedisKeyspace.bot_flow_user_data(4242)}"
    client = aioredis.from_url(os.environ["REDIS_URL"])
    built = []

    async def restart_and_save(step):
        await bot_reads_the_table()
        persistence = RedisFlowPersistence(os.environ["REDIS_URL"], namespace=namespace)
        built.append(persistence)
        await persistence.update_user_data(4242, {"step": step})
        return persistence

    try:
        running = await restart_and_save("street")
        assert 7 * DAY - 5 <= await client.ttl(key) <= 7 * DAY

        _save(app, admin, {"REGISTRATION_BACKSTOP_S": 10 * DAY, "USER_DATA_TTL_SECONDS": 10 * DAY})
        await bot_reads_the_table()
        assert get_setting("USER_DATA_TTL_SECONDS") == 10 * DAY
        await running.update_user_data(4242, {"step": "entrance"})
        assert 7 * DAY - 5 <= await client.ttl(key) <= 7 * DAY, "before the restart: the life the bot started with"

        await restart_and_save("building")
        assert 10 * DAY - 5 <= await client.ttl(key) <= 10 * DAY

        _reset(app, admin, "REGISTRATION_BACKSTOP_S", "USER_DATA_TTL_SECONDS")
        await restart_and_save("apartment")
        assert 7 * DAY - 5 <= await client.ttl(key) <= 7 * DAY
        assert REGISTRY["USER_DATA_TTL_SECONDS"].apply == "restart"
        backstop = REGISTRY["REGISTRATION_BACKSTOP_S"]
        assert REGISTRY["USER_DATA_TTL_SECONDS"].restart_services == backstop.restart_services
    finally:
        await client.aclose()
        for persistence in built:
            if persistence._client is not None:
                await persistence._client.aclose()
