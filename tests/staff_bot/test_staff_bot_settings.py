"""The admin's Settings-page values for the staff bot (spec 2026-12-13, group `bots`, sections staff_bot and
staff_screens) reach the staff bot.

Each value is saved the way the admin UI saves it (`PATCH /api/v1/admin/settings` with an admin token) into the real
`app_settings` table; the staff bot then reads the rows the way it does at start and on every JobQueue tick
(`load_settings_snapshot` over its `DatabaseManager`). The consumers are the production ones: the operator's screens
through the real PTB dispatcher, the flow timeout through the real `StaffBot.initialize()`, the mid-flow marker and the
pool-suggestion queue through `flow_state`, the send retries, the navigation link, the transfer inbox and the
slow-update log. With no override row each reads exactly the literal it replaced; a reset brings it back.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import text
from telegram.error import NetworkError

from shared.settings import REGISTRY, get_setting, store
from shared.settings.bot_sync import SELECT_OVERRIDES, load_settings_snapshot
from tests.staff_bot.test_operator_buttons_journey import (
    LANGUAGE,
    POOL,
    operator_bot,
    search_rows,
    serve_pool_pages,
    uz,
)
from tests.staff_bot.test_settings_reach_the_staff_bot import SettingsStaffDatabase, initialize_staff_bot
from tests.staff_bot.test_staff_operator_journey_dispatcher import SEARCH_ENDPOINT, backend_calls, menu_label

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"

# Each key and the literal its readers used before it became a setting.
TODAY = {
    "STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": 300,
    "STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS": 1800,
    "STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS": 900,
    "STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX": 5,
    "STAFF_BOT_TELEGRAM_MAX_RETRIES": 1,  # retries after the first try: two tries in all, as before
    "STAFF_BOT_TELEGRAM_RETRY_DELAY_SECONDS": 0.5,
    "STAFF_BOT_SLOW_UPDATE_SECONDS": 3.0,
    "STAFF_BOT_NAV_URL_MAX_STOPS": 5,
    "STAFF_BOT_COD_DEBTORS_PAGE_SIZE": 10,
    "STAFF_BOT_ORDER_POOL_PAGE_SIZE": 10,
    "STAFF_BOT_HISTORY_PAGE_SIZE": 10,
    "STAFF_BOT_REDISPATCH_LIST_LIMIT": 15,
    "STAFF_BOT_CLIENT_LIST_LIMIT": 10,
    "STAFF_BOT_RECENT_ORDERS_LIMIT": 15,
    "STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT": 10,
    "STAFF_BOT_INBOX_BUTTON_ROWS": 5,
}


@pytest.fixture
def admin(app, db, admin_user):
    from flask_jwt_extended import create_access_token

    from shared.enums import UserStatus

    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()
    with app.app_context():
        token = create_access_token(identity=str(admin_user.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _saved_rows(db) -> dict:
    """The `app_settings` rows as the staff bot's SQL reads them (asyncpg: a json column as its text)."""
    rows = db.session.execute(text(SELECT_OVERRIDES))
    return {row.key: json.loads(row.value) if isinstance(row.value, str) else row.value for row in rows}


class _AppSettingsTable:
    """The staff bot's `DatabaseManager.fetchall`, answered by the real table the admin's save wrote."""

    def __init__(self, db):
        self.db = db

    async def fetchall(self, query, *args):
        assert query == SELECT_OVERRIDES
        return [{"key": key, "value": json.dumps(value)} for key, value in _saved_rows(self.db).items()]


@pytest.fixture
def staff_bot_reads_the_table(db, monkeypatch):
    """A bot process has no pull loader: it re-reads the rows on its JobQueue tick. Returns that tick."""
    monkeypatch.setattr(store, "_loader", None)
    table = _AppSettingsTable(db)

    async def tick():
        assert await load_settings_snapshot(table) is True

    return tick


def _save(app, admin, changes):
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refused(app, admin, changes) -> dict:
    response = app.test_client(use_cookies=False).patch(SETTINGS, json={"changes": changes}, headers=admin)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def _reset(app, admin, *keys):
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": list(keys)}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


# ── zero rows: nothing changes ────────────────────────────────────────────


@pytest.mark.parametrize("key", sorted(TODAY))
def test_with_no_override_each_setting_is_the_literal_its_readers_used(key, monkeypatch):
    monkeypatch.delenv(key, raising=False)
    definition = REGISTRY[key]
    assert definition.group == "bots"
    assert definition.services == ("staff_bot",)
    assert definition.default() == TODAY[key] == get_setting(key)
    value = definition.coerce(definition.to_json(definition.default()))
    definition.check(value)  # today's value is in bounds
    if definition.validate is not None:  # and passes its own rule against today's other values
        effective = {other: REGISTRY[other].default() for other in definition.depends_on}
        assert definition.validate(value, effective) is None


def test_the_slow_update_threshold_still_defaults_to_the_env_value(monkeypatch):
    """Before the page the threshold was read from the env on every update: a host that set it keeps its value."""
    monkeypatch.setenv("STAFF_BOT_SLOW_UPDATE_SECONDS", "7.5")
    assert get_setting("STAFF_BOT_SLOW_UPDATE_SECONDS") == 7.5


# ── the operator's screens, through the real dispatcher ──────────────────


async def test_the_operator_screens_show_as_many_rows_as_the_admin_says(app, admin, staff_bot_reads_the_table,
                                                                         monkeypatch):
    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", SEARCH_ENDPOINT, lambda _call: {"items": search_rows(12), "total": 12})
    serve_pool_pages(harness, {"pages": 1})
    search = menu_label(labels, "staff.menu.search_client", LANGUAGE)
    new_orders = menu_label(labels, "staff.menu.new_orders", LANGUAGE)

    async def client_cards_shown():
        await harness.send(ops.text(search))
        harness.telegram.reset()
        await harness.send(ops.text("Mijoz"))
        _header, *cards, trailer = harness.telegram.shown
        return len(cards), trailer.text

    async def pool_page_size_asked():
        await harness.send(ops.text(new_orders))
        return backend_calls(harness, "GET", POOL)[-1].params["per_page"]

    await staff_bot_reads_the_table()
    assert await client_cards_shown() == (10, uz("staff.operator.showing_n_of_total", shown=10, total=12))
    assert await pool_page_size_asked() == 10, "no override: today's 10 per page"

    _save(app, admin, {"STAFF_BOT_CLIENT_LIST_LIMIT": 4, "STAFF_BOT_ORDER_POOL_PAGE_SIZE": 3})
    await staff_bot_reads_the_table()
    assert await client_cards_shown() == (4, uz("staff.operator.showing_n_of_total", shown=4, total=12))
    assert await pool_page_size_asked() == 3

    _reset(app, admin, "STAFF_BOT_CLIENT_LIST_LIMIT", "STAFF_BOT_ORDER_POOL_PAGE_SIZE")
    await staff_bot_reads_the_table()
    assert await client_cards_shown() == (10, uz("staff.operator.showing_n_of_total", shown=10, total=12))
    assert await pool_page_size_asked() == 10
    assert harness.errors == []


# ── the flow timeout: bound when the handlers are built (restart) ─────────


def _conversation_timeouts(staff_bot) -> set:
    from telegram.ext import ConversationHandler

    return {
        handler.conversation_timeout
        for handlers in staff_bot.application.handlers.values()
        for handler in handlers
        if isinstance(handler, ConversationHandler)
    }


async def test_every_staff_flow_takes_the_admins_timeout_at_start(app, db, admin, monkeypatch):
    staff_bot = await initialize_staff_bot(monkeypatch, SettingsStaffDatabase(settings=_saved_rows(db)))
    assert _conversation_timeouts(staff_bot) == {300}, "no override: today's 300 s on every flow"

    _save(app, admin, {"STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": 900})
    staff_bot = await initialize_staff_bot(monkeypatch, SettingsStaffDatabase(settings=_saved_rows(db)))
    assert _conversation_timeouts(staff_bot) == {900}
    assert REGISTRY["STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS"].restart_services == ("staff_bot",)


def test_a_flow_timeout_longer_than_the_busy_marker_is_refused(app, db, admin):
    """The mid-flow marker must outlive the flow it mirrors, or a pool suggestion lands mid-flow. A save of the
    timeout alone re-runs the marker's rule (depends_on)."""
    errors = _refused(app, admin, {"STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": 2400})
    assert errors["STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS"] == (
        "Must be at least the staff bot's flow timeout (2400 seconds), or a driver still inside a flow could get a "
        "pool suggestion in the middle of it"
    )
    errors = _refused(
        app, admin, {"STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS": 300, "STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": 600}
    )
    assert "STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS" in errors

    both = {"STAFF_BOT_CONVERSATION_TIMEOUT_SECONDS": 2400, "STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS": 3600}
    _save(app, admin, both)
    assert _saved_rows(db) == both


# ── the mid-flow marker and the held pool suggestions ─────────────────────


class _RecordingRedis:
    """The calls `flow_state` makes on Redis, recorded."""

    def __init__(self):
        self.calls = []

    async def set(self, key, value, ex=None):
        self.calls.append(("set", ex))

    def pipeline(self, transaction=False):
        return _RecordingPipeline(self.calls)


class _RecordingPipeline:
    def __init__(self, calls):
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def lpush(self, key, value):
        pass

    def ltrim(self, key, start, end):
        self.calls.append(("ltrim", end))

    def expire(self, key, seconds):
        self.calls.append(("expire", seconds))

    async def execute(self):
        return []


async def test_the_busy_marker_and_the_held_suggestions_live_as_long_as_the_admin_says(
    app, admin, staff_bot_reads_the_table, monkeypatch
):
    from staff_bot.utils import flow_state

    redis = _RecordingRedis()
    monkeypatch.setattr(flow_state, "_redis", redis)

    async def written():
        redis.calls.clear()
        await flow_state.mark_active(4242, "cash")
        assert await flow_state.queue_pool_suggestion(4242, {"delivery_id": 7}) is True
        return redis.calls

    await staff_bot_reads_the_table()
    assert await written() == [("set", 1800), ("ltrim", 4), ("expire", 900)], "no override: 30 min, newest 5, 15 min"

    _save(app, admin, {
        "STAFF_BOT_ACTIVE_FLOW_TTL_SECONDS": 600,
        "STAFF_BOT_POOL_SUGGESTION_QUEUE_MAX": 2,
        "STAFF_BOT_POOL_SUGGESTION_TTL_SECONDS": 120,
    })
    await staff_bot_reads_the_table()
    assert await written() == [("set", 600), ("ltrim", 1), ("expire", 120)]


# ── send retries, the navigation link, the inbox, the slow-update log ─────


class _FlakyTap:
    """A tap whose answer Telegram never acknowledges (a network error each time)."""

    def __init__(self):
        self.answers = 0

    async def answer(self, *_args, **_kwargs):
        self.answers += 1
        raise NetworkError("connection reset")


async def test_the_staff_bot_retries_a_send_as_the_admin_says(app, admin, staff_bot_reads_the_table, monkeypatch):
    from staff_bot.handlers import base

    pauses = []

    async def no_wait(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(base.asyncio, "sleep", no_wait)

    async def tries():
        pauses.clear()
        tap = _FlakyTap()
        assert await base.safe_callback_answer(tap, "ok", show_alert=False) is False
        return tap.answers, pauses[:]

    await staff_bot_reads_the_table()
    assert await tries() == (2, [0.5]), "no override: two tries, half a second apart"

    _save(app, admin, {"STAFF_BOT_TELEGRAM_MAX_RETRIES": 3, "STAFF_BOT_TELEGRAM_RETRY_DELAY_SECONDS": 1.5})
    await staff_bot_reads_the_table()
    assert await tries() == (4, [1.5, 3.0, 4.5]), "3 retries: four tries in all"

    _save(app, admin, {"STAFF_BOT_TELEGRAM_MAX_RETRIES": 0})
    await staff_bot_reads_the_table()
    assert await tries() == (1, []), "0: no retry"


async def test_the_navigation_link_and_the_inbox_follow_the_admins_counts(app, admin, staff_bot_reads_the_table):
    from staff_bot.handlers.delivery.route_card import build_multi_stop_nav_url
    from staff_bot.keyboards.delivery import DeliveryKeyboards

    stops = [{"destination_latitude": 41.0 + n / 100, "destination_longitude": 69.2} for n in range(8)]
    transfers = [{"id": n, "sender_name": f"Haydovchi {n}", "declared_quantity": 2} for n in range(1, 8)]

    def stops_in_link():
        return build_multi_stop_nav_url(stops).split("rtext=~")[1].split("&")[0].count("~") + 1

    def answered_transfers():
        buttons = [
            button.callback_data
            for row in DeliveryKeyboards.pending_transfer_list("uz", transfers).inline_keyboard
            for button in row
        ]
        return len([data for data in buttons if data.startswith("staff_transfer_confirm_")]), "noop" in buttons

    await staff_bot_reads_the_table()
    assert (stops_in_link(), answered_transfers()) == (5, (5, True)), "no override: 5 stops, 5 transfers + '+2'"

    _save(app, admin, {"STAFF_BOT_NAV_URL_MAX_STOPS": 8, "STAFF_BOT_INBOX_BUTTON_ROWS": 7})
    await staff_bot_reads_the_table()
    assert (stops_in_link(), answered_transfers()) == (8, (7, False))


async def test_the_slow_update_warning_uses_the_admins_threshold(app, admin, staff_bot_reads_the_table, monkeypatch):
    from unittest.mock import MagicMock

    from telegram.ext import Application

    from staff_bot import bot as staff_bot_module
    from tests.staff_bot.test_staff_bot_startup_timing import _build_application, _real_update

    monkeypatch.delenv("STAFF_BOT_SLOW_UPDATE_SECONDS", raising=False)
    logger = MagicMock()
    monkeypatch.setattr(staff_bot_module, "logger", logger)

    async def takes_most_of_a_second(self, update):
        await asyncio.sleep(0.6)

    monkeypatch.setattr(Application, "process_update", takes_most_of_a_second)
    app_under_test = _build_application()

    await staff_bot_reads_the_table()
    await app_under_test.process_update(_real_update())
    assert logger.info.called and not logger.warning.called, "no override: 3 s, a 0.6 s update is normal"

    logger.reset_mock()
    _save(app, admin, {"STAFF_BOT_SLOW_UPDATE_SECONDS": 0.5})
    await staff_bot_reads_the_table()
    await app_under_test.process_update(_real_update())
    assert logger.warning.called
    assert "threshold 0.5s" in logger.warning.call_args.args[0] % logger.warning.call_args.args[1:]


# ── the rest of the list lengths and page sizes, through the real dispatcher ──


def _failed_rows(count: int) -> list:
    """`count` deliveries awaiting a new date, shaped as the recorded failed-delivery row."""
    from tests.staff_bot.conftest import button_fixture

    row = button_fixture("failed_delivery_short_window")["response"]["delivery"]
    return [{**row, "delivery_id": n, "order_number": f"ORD-9{n:03d}"} for n in range(1, count + 1)]


def _recent_rows(count: int) -> list:
    return [
        {"id": n, "order_number": f"ORD-8{n:03d}", "status": "pending", "customer_name": f"Mijoz{n}",
         "total_amount": 30000, "created_at": "2031-03-14T09:00:00"}
        for n in range(1, count + 1)
    ]


async def test_the_operators_reassign_and_recent_lists_show_as_many_as_the_admin_says(
    app, admin, staff_bot_reads_the_table, monkeypatch
):
    from tests.staff_bot.test_operator_buttons_journey import FAILED_LIST

    harness, ops, labels = await operator_bot(monkeypatch)
    harness.backend.route("GET", FAILED_LIST, lambda _call: {"items": _failed_rows(20), "total": 20})
    harness.backend.route("GET", "/api/v1/staff/operator/orders/recent", lambda _call: _recent_rows(20))
    redispatch = menu_label(labels, "staff.menu.redispatch_failed", LANGUAGE)

    async def cards(send):
        harness.telegram.reset()
        await send()
        return len([message for message in harness.telegram.shown if (message.text or "").startswith("📦")])

    async def reassign_cards():
        return await cards(lambda: harness.send(ops.text(redispatch)))

    async def recent_cards():
        return await cards(lambda: harness.send(ops.tap("staff_recent_orders")))

    await staff_bot_reads_the_table()
    assert (await reassign_cards(), await recent_cards()) == (15, 15), "no override: today's 15 and 15"

    _save(app, admin, {"STAFF_BOT_REDISPATCH_LIST_LIMIT": 4, "STAFF_BOT_RECENT_ORDERS_LIMIT": 6})
    await staff_bot_reads_the_table()
    assert (await reassign_cards(), await recent_cards()) == (4, 6)

    _reset(app, admin, "STAFF_BOT_REDISPATCH_LIST_LIMIT", "STAFF_BOT_RECENT_ORDERS_LIMIT")
    await staff_bot_reads_the_table()
    assert (await reassign_cards(), await recent_cards()) == (15, 15)
    assert harness.errors == []


def test_the_operators_lists_cannot_be_set_longer_than_the_backend_sends(app, admin):
    """The client search and recent orders answer at most 20 rows, the reassign list 25: a larger value would change
    nothing, so the page refuses it."""
    errors = _refused(app, admin, {
        "STAFF_BOT_CLIENT_LIST_LIMIT": 21, "STAFF_BOT_RECENT_ORDERS_LIMIT": 21, "STAFF_BOT_REDISPATCH_LIST_LIMIT": 26,
    })
    assert set(errors) == {"STAFF_BOT_CLIENT_LIST_LIMIT", "STAFF_BOT_RECENT_ORDERS_LIMIT",
                           "STAFF_BOT_REDISPATCH_LIST_LIMIT"}
    _save(app, admin, {
        "STAFF_BOT_CLIENT_LIST_LIMIT": 20, "STAFF_BOT_RECENT_ORDERS_LIMIT": 20, "STAFF_BOT_REDISPATCH_LIST_LIMIT": 25,
    })


async def test_the_drivers_lists_follow_the_admins_sizes(app, admin, staff_bot_reads_the_table, monkeypatch):
    """The cash screen's debtors and the history ask the backend for the admin's page size; the bottle collection
    search lists the admin's number of customers."""
    from tests.staff_bot import test_staff_bottle_flows_dispatcher as bottles

    harness = await bottles.build_driver(monkeypatch)
    errors = bottles.capture_errors(harness)
    debtors = "/api/v1/staff/customers/with-open-cod"
    history = "/api/v1/staff/delivery/history"
    harness.backend.route("GET", debtors, lambda _call: {"items": [], "pagination": {"page": 1, "pages": 1}})
    harness.backend.route("GET", history, lambda _call: {"items": [], "pagination": {"page": 1, "pages": 1}})
    harness.backend.route("GET", bottles.CUSTOMER_SEARCH, lambda _call: [
        {"id": 500 + n, "first_name": f"Kamola{n}", "last_name": "Yusupova", "phone": f"+99890123{n:04d}"}
        for n in range(15)
    ])
    driver, labels = await bottles.sign_in(harness)

    async def sizes():
        await harness.send(driver.tap("staff_cod_collect_menu"))
        await harness.send(driver.tap("staff_delivery_history"))
        await bottles.open_cash_hub(harness, driver, labels)
        await harness.send(driver.tap("staff_bottle_collect_menu"))
        await harness.send(driver.text("Kamola"))
        found = [data for data in harness.telegram.last_shown().callback_data()
                 if data.startswith("staff_bottle_customer_")]
        return (
            bottles.backend_calls(harness, "GET", debtors)[-1].params["per_page"],
            bottles.backend_calls(harness, "GET", history)[-1].params["per_page"],
            len(found),
        )

    await staff_bot_reads_the_table()
    assert await sizes() == (10, 10, 10), "no override: today's 10, 10 and 10"

    _save(app, admin, {
        "STAFF_BOT_COD_DEBTORS_PAGE_SIZE": 3,
        "STAFF_BOT_HISTORY_PAGE_SIZE": 7,
        "STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT": 4,
    })
    await staff_bot_reads_the_table()
    assert await sizes() == (3, 7, 4)

    _reset(app, admin, "STAFF_BOT_COD_DEBTORS_PAGE_SIZE", "STAFF_BOT_HISTORY_PAGE_SIZE",
           "STAFF_BOT_BOTTLE_SEARCH_RESULTS_LIMIT")
    await staff_bot_reads_the_table()
    assert await sizes() == (10, 10, 10)
    assert errors == []
