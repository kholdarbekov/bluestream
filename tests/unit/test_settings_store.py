"""The settings store and the type rules (spec 2026-12-13 §2-§3): coercion per type, the 10 s snapshot, keep-last-good
on a failed load, unknown keys, and the bots' push path."""

import asyncio
import logging
from decimal import Decimal

import pytest

from shared import business_config
from shared.settings import REGISTRY, SettingDef, SettingValueError, get_setting, store
from shared.settings import bot_sync
from shared.settings.bot_sync import load_settings_snapshot


def _def(type_, **extra):
    return SettingDef(key="SAMPLE", group="orders", section="s", type=type_, default=lambda: None, label="L",
                      description="D", **extra)


@pytest.fixture
def clock(monkeypatch):
    """The store's monotonic clock, moved by hand."""
    now = {"t": 1000.0}
    monkeypatch.setattr(store.time, "monotonic", lambda: now["t"])
    return now


@pytest.fixture
def loader():
    """A pull loader whose rows (or failure) the test sets; counts its calls. The real one is put back after."""
    state = {"rows": [], "fail": None, "calls": 0}

    def _load():
        state["calls"] += 1
        if state["fail"]:
            raise state["fail"]
        return list(state["rows"])

    previous = store._loader
    store.set_loader(_load)
    yield state
    store.set_loader(previous)


# ── coercion ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "type_, raw, expected",
    [
        ("int", 25000, 25000),
        ("int", "25000", 25000),
        ("int", 25000.0, 25000),
        ("float", "1.5", 1.5),
        ("decimal", "0.25", Decimal("0.25")),
        ("decimal", 3, Decimal("3")),
        ("bool", True, True),
        ("bool", "off", False),
        ("str", "  +998 90 000 00 00 ", "+998 90 000 00 00"),
        ("text", " two\nlines ", " two\nlines "),
        ("url", "https://aqua-element.uz/x", "https://aqua-element.uz/x"),
        ("email", "info@aqua-element.uz", "info@aqua-element.uz"),
        ("time_hhmm", "9:05", "09:05"),
        ("int_list", [1, "2", 3.0], [1, 2, 3]),
        ("int_list", "24,48", [24, 48]),
        ("str_list", ["a", " b ", ""], ["a", "b"]),
        ("json", {"a": 1}, {"a": 1}),
    ],
)
def test_each_type_coerces_what_the_ui_or_the_row_holds(type_, raw, expected):
    assert _def(type_).clean(raw) == expected


@pytest.mark.parametrize(
    "type_, raw",
    [
        ("int", True),
        ("int", "12a"),
        ("int", 1.5),
        ("float", "x"),
        ("float", "nan"),                 # NaN passes every min/max comparison; a json column refuses it
        ("float", float("nan")),
        ("float", "inf"),
        ("float", float("-inf")),
        ("decimal", "NaN"),
        ("bool", "maybe"),
        ("str", 5),
        ("url", "aqua-element.uz"),
        ("email", "nobody"),
        ("time_hhmm", "24:00"),
        ("int_list", ["a"]),
        ("json", "text"),
        ("int", None),
    ],
)
def test_each_type_refuses_what_it_cannot_read(type_, raw):
    with pytest.raises(SettingValueError):
        _def(type_).clean(raw)


def test_bounds_and_choices_are_checked():
    bounded = _def("int", min=1, max=59)
    assert bounded.clean(59) == 59
    with pytest.raises(SettingValueError, match="at least 1"):
        bounded.clean(0)
    with pytest.raises(SettingValueError, match="at most 59"):
        bounded.clean(60)
    with pytest.raises(SettingValueError):
        _def("enum", choices=("google", "osrm")).clean("here")
    assert _def("enum", choices=("google", "osrm")).clean("osrm") == "osrm"
    assert _def("decimal").to_json(Decimal("0.25")) == "0.25"


def test_a_def_states_its_restart_services_and_a_real_group():
    with pytest.raises(ValueError):
        SettingDef(key="X", group="orders", section="s", type="int", default=lambda: 1, label="L",
                   description="D", apply="restart")
    with pytest.raises(ValueError):
        SettingDef(key="lower", group="orders", section="s", type="int", default=lambda: 1, label="L", description="D")
    assert REGISTRY["SCHEDULED_RELEASE_SWEEP_MINUTES"].beat_reload is True
    # beat_reload: beat restarts itself, so the def is live and names celery_beat among its readers.
    with pytest.raises(ValueError, match="beat_reload"):
        SettingDef(key="X", group="system", section="s", type="int", default=lambda: 1, label="L", description="D",
                   beat_reload=True, services=("celery_worker",))
    with pytest.raises(ValueError, match="beat_reload"):
        SettingDef(key="X", group="system", section="s", type="int", default=lambda: 1, label="L", description="D",
                   beat_reload=True, apply="restart", restart_services=("celery_beat",), services=("celery_beat",))


# ── reads ────────────────────────────────────────────────────────────────

def test_an_unknown_key_is_a_programming_error():
    with pytest.raises(KeyError):
        get_setting("NO_SUCH_SETTING")


def test_no_override_reads_todays_value(loader):
    assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT


def test_an_override_wins_and_is_coerced(loader):
    loader["rows"] = [("MIN_ORDER_AMOUNT", "35000"), ("REMOVED_SETTING", 1)]
    assert get_setting("MIN_ORDER_AMOUNT") == 35000
    assert store.overrides() == {"MIN_ORDER_AMOUNT": 35000}   # a key nothing registers is ignored


def test_a_stored_value_that_no_longer_validates_falls_back_to_the_default(loader):
    loader["rows"] = [("SCHEDULED_RELEASE_SWEEP_MINUTES", 600)]
    assert get_setting("SCHEDULED_RELEASE_SWEEP_MINUTES") == business_config.SCHEDULED_RELEASE_SWEEP_MINUTES


def test_the_snapshot_is_trusted_for_ten_seconds_then_reloaded(loader, clock):
    loader["rows"] = [("MIN_ORDER_AMOUNT", 30000)]
    assert get_setting("MIN_ORDER_AMOUNT") == 30000
    loader["rows"] = [("MIN_ORDER_AMOUNT", 40000)]
    clock["t"] += store.SNAPSHOT_TTL_SECONDS - 0.1
    assert get_setting("MIN_ORDER_AMOUNT") == 30000
    assert loader["calls"] == 1
    clock["t"] += 0.2
    assert get_setting("MIN_ORDER_AMOUNT") == 40000
    assert loader["calls"] == 2


def test_invalidate_reloads_on_the_next_read(loader, clock):
    loader["rows"] = [("MIN_ORDER_AMOUNT", 30000)]
    assert get_setting("MIN_ORDER_AMOUNT") == 30000
    loader["rows"] = []
    store.invalidate()
    assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT


def test_a_failed_load_keeps_the_last_good_snapshot(loader, clock, caplog):
    caplog.set_level(logging.WARNING, logger=store.logger.name)
    loader["rows"] = [("MIN_ORDER_AMOUNT", 30000)]
    assert get_setting("MIN_ORDER_AMOUNT") == 30000
    loader["fail"] = RuntimeError("database is down")
    clock["t"] += store.SNAPSHOT_TTL_SECONDS + 1
    assert get_setting("MIN_ORDER_AMOUNT") == 30000          # never silently back to the default
    assert "database is down" in caplog.text
    calls = loader["calls"]
    assert get_setting("MIN_ORDER_AMOUNT") == 30000
    assert loader["calls"] == calls                           # the failure waits out the TTL before retrying


def test_a_read_during_a_load_sees_the_current_snapshot(loader):
    def reentrant():
        get_setting("MIN_ORDER_AMOUNT")                       # e.g. a config read while the loader runs
        return [("MIN_ORDER_AMOUNT", 30000)]

    store.set_loader(reentrant)
    assert get_setting("MIN_ORDER_AMOUNT") == 30000


def test_the_bots_push_the_rows_they_read(loader):
    store.set_loader(None)

    class Pool:
        rows = [{"key": "MIN_ORDER_AMOUNT", "value": "45000"}]   # asyncpg hands json back as text

        async def fetchall(self, query):
            assert query == "SELECT key, value FROM app_settings"
            return self.rows

    assert asyncio.run(load_settings_snapshot(Pool())) is True
    assert get_setting("MIN_ORDER_AMOUNT") == 45000

    class Broken:
        async def fetchall(self, query):
            raise ConnectionError("pool closed")

    assert asyncio.run(load_settings_snapshot(Broken())) is False
    assert get_setting("MIN_ORDER_AMOUNT") == 45000          # kept


def test_the_refresh_job_runs_quietly_but_its_warnings_and_other_jobs_still_log(caplog, monkeypatch):
    executor_logger = logging.getLogger(bot_sync.APSCHEDULER_EXECUTOR_LOGGER)
    # A bot test earlier in the worker leaves the filter on this process-wide logger: start as a fresh bot process does.
    monkeypatch.setattr(executor_logger, "filters", [])

    class JobQueue:
        def __init__(self):
            self.jobs = []

        def run_repeating(self, callback, interval, first, name):
            self.jobs.append((name, interval))

    class Application:
        job_queue = JobQueue()

    bot_sync.schedule_settings_refresh(Application(), db=None)
    bot_sync.schedule_settings_refresh(Application(), db=None)   # a second bot start adds no second filter
    assert Application.job_queue.jobs == [("settings-snapshot-refresh", 10)] * 2
    assert len(executor_logger.filters) == 1

    with caplog.at_level(logging.INFO, logger=bot_sync.APSCHEDULER_EXECUTOR_LOGGER):
        executor_logger.info('Running job "settings-snapshot-refresh (trigger: interval[0:00:10])"')
        executor_logger.info('Job "settings-snapshot-refresh (trigger: interval[0:00:10])" executed successfully')
        executor_logger.info('Running job "address_form_sweep (trigger: interval[0:10:00])"')
        executor_logger.warning('Run time of job "settings-snapshot-refresh" was missed by 0:00:03')
    assert [r.getMessage() for r in caplog.records] == [
        'Running job "address_form_sweep (trigger: interval[0:10:00])"',
        'Run time of job "settings-snapshot-refresh" was missed by 0:00:03',
    ]


# ── no app_settings table yet (code deployed before its migration; a test database without the table) ────────────

def _no_such_table():
    """The error a read of a missing `app_settings` raises, from a real database (SQLite here; Postgres's
    `undefined_table` is the same rule by SQLSTATE)."""
    from sqlalchemy import create_engine, text

    with create_engine("sqlite://").connect() as connection:
        try:
            connection.execute(text("SELECT key, value FROM app_settings"))
        except Exception as exc:  # noqa: BLE001 - the error is the point
            return exc
    raise AssertionError("the read of a missing table did not fail")


def _store_records(caplog):
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == store.logger.name]


def test_no_table_means_no_overrides_logged_once_not_every_ten_seconds(loader, clock, caplog):
    caplog.set_level(logging.INFO, logger=store.logger.name)
    loader["fail"] = _no_such_table()

    for _ in range(3):                                        # three TTLs of the deploy window
        assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT
        clock["t"] += store.SNAPSHOT_TTL_SECONDS + 1
    assert loader["calls"] == 3
    assert [level for level, _ in _store_records(caplog)] == ["INFO"]

    loader["fail"] = None                                     # the migration ran and the admin saved a value
    loader["rows"] = [("MIN_ORDER_AMOUNT", 30000)]
    assert get_setting("MIN_ORDER_AMOUNT") == 30000

    loader["fail"] = _no_such_table()                         # the table goes (a downgrade): no overrides, said again
    clock["t"] += store.SNAPSHOT_TTL_SECONDS + 1
    assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT
    assert [level for level, _ in _store_records(caplog)] == ["INFO", "INFO"]


def test_only_a_missing_table_is_read_as_no_overrides():
    assert store.is_missing_table_error(_no_such_table())
    assert not store.is_missing_table_error(RuntimeError("database is down"))
    assert not store.is_missing_table_error(ConnectionError("no such table, said the proxy"))   # not SQLite's own


def test_the_backend_loader_on_a_database_without_the_table_reads_defaults_without_a_warning(app, clock, caplog):
    """The loader `create_app` registers, on the session app's database before any test created its tables."""
    from business_app import db

    caplog.set_level(logging.INFO, logger=store.logger.name)
    with app.app_context():
        db.drop_all()
        for _ in range(2):
            assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT
            clock["t"] += store.SNAPSHOT_TTL_SECONDS + 1
    assert [level for level, _ in _store_records(caplog)] == ["INFO"]


def test_a_bot_without_the_table_reads_defaults_and_says_so_once(loader, caplog):
    caplog.set_level(logging.INFO, logger=store.logger.name)
    store.set_loader(None)
    store.set_snapshot({"MIN_ORDER_AMOUNT": 45000})

    class NoTable:
        async def fetchall(self, query):
            raise _no_such_table()

    assert asyncio.run(load_settings_snapshot(NoTable())) is True
    assert asyncio.run(load_settings_snapshot(NoTable())) is True
    assert get_setting("MIN_ORDER_AMOUNT") == business_config.MIN_ORDER_AMOUNT
    assert [level for level, _ in _store_records(caplog)] == ["INFO"]
    assert not [r for r in caplog.records if r.name == bot_sync.logger.name]
