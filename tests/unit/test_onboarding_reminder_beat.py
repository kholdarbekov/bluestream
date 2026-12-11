"""The unfinished sign-up/address/checkout reminders' beat entry, task registration, rate limit, run lock and the
send task's retries (plan 2026-12-10 Task 14; contract C-10)."""

import sys
from unittest import mock

import pytest
from celery.exceptions import Retry
from celery.schedules import crontab

from business_app.services.customer_notices import RetryableNoticeError
from business_app.services.onboarding_reminders import engine, messaging
from business_app.tasks import onboarding_reminder_tasks  # importing it registers the named tasks
from shared.redis_keyspace import KEYSPACE_TIERS, RedisKeyspace, RedisUsageTier
from tests.integration.reorder_reminder_builders import FakeRedis
from tests.unit.test_delivery_service_business_rules import _patch_task_publish

pytestmark = pytest.mark.unit

RUN = onboarding_reminder_tasks.run_hourly_onboarding_reminders
SEND = onboarding_reminder_tasks.send_onboarding_touch
LOCK = RedisKeyspace.onboarding_reminders_run_lock()


@pytest.fixture(scope="module")
def celery_app_module(app):
    """Import `business_app.tasks.celery_app` once, handing `make_celery()` the pytest app (the
    same guard as tests/unit/test_reorder_reminder_beat.py)."""
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    return sys.modules[module_name]


@pytest.fixture(name="runs")
def runs_fixture(monkeypatch):
    """`engine.run_hourly`, replaced by a recorder: each call's `now` (None from the task) is kept."""
    calls = []

    def run_hourly(now=None):
        calls.append(now)
        return {"ladder_rows_expired": 0, "failed": False, "errors": 0, "kinds": {}}

    monkeypatch.setattr(engine, "run_hourly", run_hourly)
    return calls


def test_the_hourly_run_is_scheduled_at_minute_35(celery_app_module):
    assert celery_app_module.celery.conf.beat_schedule["nudges-hourly"] == {
        "task": "onboarding.run_hourly",
        "schedule": crontab(minute=35),
        "options": {"time_limit": 1800},
    }
    # A run killed at its time limit never leaves the lock held longer than a run may last.
    assert onboarding_reminder_tasks.RUN_LOCK_SECONDS == 1800
    assert {"onboarding.run_hourly", "onboarding.send_touch"} <= set(celery_app_module.celery.tasks)


def test_the_task_module_is_in_the_celery_include_list(celery_app_module):
    """Prod workers import only the `include` list: a module missing from it registers nothing."""
    assert "business_app.tasks.onboarding_reminder_tasks" in celery_app_module.celery.conf.include


def test_the_reason_purge_is_scheduled_daily(celery_app_module):
    assert celery_app_module.celery.conf.beat_schedule["nudge-reasons-purge-daily"] == {
        "task": "onboarding.purge_reasons",
        "schedule": crontab(hour=3, minute=40),
        "options": {"time_limit": 600},
    }
    assert "onboarding.purge_reasons" in celery_app_module.celery.tasks


def test_sends_are_rate_limited(celery_app_module):
    assert celery_app_module.celery.conf.task_annotations["onboarding.send_touch"] == {"rate_limit": "10/s"}


def test_the_run_lock_key_and_tier():
    assert RedisKeyspace.onboarding_reminders_run_lock() == "bs:onboarding_reminders:run_lock"
    assert KEYSPACE_TIERS["onboarding_reminders_run_lock"] is RedisUsageTier.TIER_RELIABILITY


def test_a_free_lock_runs_once_and_is_released(monkeypatch, runs):
    fake = FakeRedis()
    monkeypatch.setattr(onboarding_reminder_tasks, "redis_client", fake)

    assert RUN.run() == {"ladder_rows_expired": 0, "failed": False, "errors": 0, "kinds": {}}

    assert runs == [None]
    assert (fake.store, fake.expiries) == ({}, {LOCK: 1800})


def test_a_held_lock_skips_the_run(monkeypatch, runs):
    fake = FakeRedis()
    fake.set(LOCK, "another-run", nx=True, ex=1800)
    monkeypatch.setattr(onboarding_reminder_tasks, "redis_client", fake)

    assert RUN.run() == {"skipped": "locked"}

    assert (runs, fake.get(LOCK)) == ([], b"another-run")


def test_an_unavailable_lock_skips_the_run(monkeypatch, runs):
    class DownRedis(FakeRedis):
        def set(self, key, value, nx=False, ex=None):
            raise ConnectionError("Redis is down")

    monkeypatch.setattr(onboarding_reminder_tasks, "redis_client", DownRedis())

    assert RUN.run() == {"skipped": "lock_unavailable"}

    assert runs == []


def test_a_run_that_outlived_its_lock_leaves_the_next_runs_lock_alone(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(onboarding_reminder_tasks, "redis_client", fake)

    def run_hourly(now=None):
        fake.store[LOCK] = b"next-run"
        return {}

    monkeypatch.setattr(engine, "run_hourly", run_hourly)

    RUN.run()

    assert fake.get(LOCK) == b"next-run"


def _bot_unreachable(monkeypatch):
    """`messaging.send_touch` raising what `customer_notices` raises when the bot did not answer; its calls kept."""
    calls = []

    def send_touch(nudge_id, touch, now=None):
        calls.append((nudge_id, touch, now))
        raise RetryableNoticeError("customer notice nudge-7-1: bot answered 502")

    monkeypatch.setattr(messaging, "send_touch", send_touch)
    return calls


def _record_retries(monkeypatch):
    """Replace `SEND.retry` (through the task's instance dict) with a recorder that raises Celery's `Retry`, as the
    real one does. Returns the keyword arguments of each call."""
    retries = []

    def fake_retry(*args, **kwargs):
        retries.append(kwargs)
        raise Retry()

    _patch_task_publish(monkeypatch, SEND, "retry", fake_retry)
    return retries


@pytest.mark.parametrize("retries_so_far, countdown", [(0, 60), (1, 120), (2, 240)])
def test_a_bot_outage_retries_with_backoff(monkeypatch, retries_so_far, countdown):
    calls = _bot_unreachable(monkeypatch)
    retries = _record_retries(monkeypatch)

    SEND.push_request(retries=retries_so_far)
    try:
        with pytest.raises(Retry):
            SEND.run(7, 1)
    finally:
        SEND.pop_request()

    assert calls == [(7, 1, None)]
    assert [call["countdown"] for call in retries] == [countdown]
    assert isinstance(retries[0]["exc"], RetryableNoticeError)


def test_a_bot_outage_gives_up_after_the_last_retry_without_recording(monkeypatch):
    calls = _bot_unreachable(monkeypatch)
    retries = _record_retries(monkeypatch)

    SEND.push_request(retries=3)
    try:
        assert SEND.run(7, 1) == "failed:bot_unreachable"
    finally:
        SEND.pop_request()

    assert (calls, retries) == ([(7, 1, None)], [])


def test_a_send_returns_the_touch_outcome(monkeypatch):
    calls = []

    def send_touch(nudge_id, touch, now=None):
        calls.append((nudge_id, touch, now))
        return "sent"

    monkeypatch.setattr(messaging, "send_touch", send_touch)

    assert SEND.run(7, 1) == "sent"
    assert calls == [(7, 1, None)]


def test_the_runs_one_publish_seam_hands_the_send_task_its_exact_args(monkeypatch):
    """`engine._publish` is the run's only Celery publish (the sweep suites record it): one `apply_async` of
    `onboarding.send_touch` with `args=[nudge_id, touch]` and the window's end as `expires`, nothing else."""
    from datetime import datetime, timezone

    calls = []
    _patch_task_publish(monkeypatch, SEND, "apply_async", lambda *args, **kwargs: calls.append((args, kwargs)))
    expires = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)

    engine._publish(7, 2, expires)

    assert calls == [((), {"args": [7, 2], "expires": expires})]
