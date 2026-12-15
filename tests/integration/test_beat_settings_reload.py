"""A Settings-page value Celery beat builds its schedule from is live: beat restarts itself (spec 2026-12-13 §4).

`make_celery` builds `beat_schedule` from `celery_app.beat_settings(app)` and keeps those values; on every `sync()`
`DBBackedScheduler` re-reads them and, when one differs, flushes and `os._exit`s so the container's restart policy
respawns beat, which then builds the schedule from the admin's value. Driven through the real
`PATCH /api/v1/admin/settings`; only `os._exit` and the scheduler's file flush are stand-ins.
"""

import sys
from unittest import mock

import pytest
from celery.beat import PersistentScheduler
from celery.schedules import crontab

from shared import business_config
from shared.settings import REGISTRY, get_setting, store
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

SWEEP = "SCHEDULED_RELEASE_SWEEP_MINUTES"
RELEASE_ENTRY = "release-scheduled-orders"


@pytest.fixture
def celery_module(app, monkeypatch):
    """`business_app.tasks.celery_app` as beat holds it: built from the pytest app (imported once, as the other beat
    tests do), its start-time beat values restored after the test."""
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    module = sys.modules[module_name]
    monkeypatch.setattr(module, "_flask_app", app)
    monkeypatch.setattr(module, "_beat_settings", module.beat_settings(app))  # beat starts now
    return module


class BeatExited(BaseException):
    """What the stand-in `os._exit` raises: like the real one, nothing after it runs."""


@pytest.fixture
def scheduler(celery_module, monkeypatch):
    """A `DBBackedScheduler` past start-up: `exits` records `os._exit` codes, `flushes` the schedule-file syncs."""
    from business_app.tasks import db_scheduler

    beat = db_scheduler.DBBackedScheduler.__new__(db_scheduler.DBBackedScheduler)
    beat._loaded_schedule_version = None
    beat._read_schedule_version = lambda: None  # no marking-code bump in these tests
    beat.exits, beat.flushes = [], []

    def exit_process(code):
        beat.exits.append(code)
        raise BeatExited(code)

    monkeypatch.setattr(PersistentScheduler, "sync", lambda self: self.flushes.append(True))
    monkeypatch.setattr(db_scheduler.os, "_exit", exit_process)
    return beat


def test_the_sweep_setting_is_a_beat_reload_setting():
    definition = REGISTRY[SWEEP]
    assert definition.beat_reload and definition.apply == "live" and "celery_beat" in definition.services


def test_saving_a_beat_setting_restarts_beat_which_then_builds_the_admins_schedule(
    app, db, admin, celery_module, scheduler, monkeypatch  # noqa: F811
):
    assert celery_module._beat_settings[SWEEP] == business_config.SCHEDULED_RELEASE_SWEEP_MINUTES

    scheduler.sync()
    assert (scheduler.exits, len(scheduler.flushes)) == ([], 1), "nothing changed: beat keeps running"

    saved = _patch(app, admin, {SWEEP: 10})
    assert saved.status_code == 200, saved.get_data(as_text=True)
    assert saved.get_json()["data"]["restart_required"] == [], "beat restarts itself; the admin restarts nothing"

    with pytest.raises(BeatExited):
        scheduler.sync()
    assert scheduler.exits == [0]
    assert len(scheduler.flushes) == 2, "the schedule file is flushed before the exit"

    # The respawned beat: `make_celery` builds the release entry from the admin's value.
    rebuilt = celery_module.make_celery(app)
    assert rebuilt.conf.beat_schedule[RELEASE_ENTRY]["schedule"] == crontab(minute="*/10")
    assert celery_module._beat_settings[SWEEP] == 10

    scheduler.exits.clear()
    scheduler.sync()
    assert scheduler.exits == [], "built from the current value: no restart loop"


def test_a_failed_settings_read_never_restarts_beat(
    app, db, admin, celery_module, scheduler, monkeypatch  # noqa: F811
):
    assert _patch(app, admin, {SWEEP: 10}).status_code == 200
    assert get_setting(SWEEP) == 10
    # Beat started on 10 (every other beat_reload setting at its current value).
    monkeypatch.setattr(celery_module, "_beat_settings", {**celery_module._beat_settings, SWEEP: 10})

    def broken():
        raise ConnectionError("the database went away")

    monkeypatch.setattr(store, "_loader", broken)
    store.invalidate()

    scheduler.sync()
    assert scheduler.exits == [], "the last good snapshot (10) is kept, so nothing differs"


def test_a_marking_code_version_bump_still_restarts_beat(scheduler):
    scheduler._loaded_schedule_version = 3
    scheduler._read_schedule_version = lambda: 4

    with pytest.raises(BeatExited):
        scheduler.sync()

    assert scheduler.exits == [0]
