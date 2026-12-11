"""The one run-lock protocol behind the scheduled runs (`business_app.utils.run_lock`): SET NX EX with a per-run
token, a skip when the lock is held or Redis is unreachable, and a release that drops the lock only while it is still
the run's own. The task-level tests (onboarding beat, reorder tasks) pin the same behaviour through each task."""

import logging

import pytest

from business_app.utils.run_lock import run_lock
from tests.integration.reorder_reminder_builders import FakeRedis, captured_logs

pytestmark = pytest.mark.unit

KEY = "bs:test:run_lock"
LOGGER = logging.getLogger("business_app.tests.run_lock")


def _lock(client):
    return run_lock(client, KEY, ttl=1800, logger=LOGGER, log_prefix="test_run")


def test_a_free_lock_is_taken_with_its_ttl_and_released_after_the_body():
    fake = FakeRedis()

    with _lock(fake) as skipped:
        assert skipped is None
        held = fake.get(KEY)

    assert held is not None and len(held) == 32  # the run's own uuid4 hex token
    assert (fake.store, fake.expiries) == ({}, {KEY: 1800})


def test_two_runs_take_different_tokens():
    fake, tokens = FakeRedis(), []
    for _ in range(2):
        with _lock(fake):
            tokens.append(fake.get(KEY))

    assert tokens[0] != tokens[1]


def test_a_held_lock_skips_and_is_left_alone(caplog):
    fake = FakeRedis()
    fake.set(KEY, "another-run", nx=True, ex=1800)

    with captured_logs(caplog, LOGGER, logging.WARNING):
        with _lock(fake) as skipped:
            assert skipped == {"skipped": "locked"}

    assert fake.get(KEY) == b"another-run"
    assert "test_run: another run holds the lock; run skipped" in caplog.text


def test_an_unreachable_redis_skips_and_logs_on_the_callers_logger(caplog):
    class DownRedis(FakeRedis):
        def set(self, key, value, nx=False, ex=None):
            raise ConnectionError("redis is down")

    with captured_logs(caplog, LOGGER):
        with _lock(DownRedis()) as skipped:
            assert skipped == {"skipped": "lock_unavailable"}

    assert "test_run: the run lock is unavailable; run skipped" in caplog.text
    assert "redis is down" in caplog.text


def test_a_run_that_outlived_its_lock_leaves_the_next_runs_lock_alone():
    fake = FakeRedis()

    with _lock(fake):
        fake.store[KEY] = b"next-run"

    assert fake.get(KEY) == b"next-run"


def test_the_lock_is_released_when_the_body_raises():
    fake = FakeRedis()

    with pytest.raises(RuntimeError, match="run crashed"):
        with _lock(fake):
            raise RuntimeError("run crashed")

    assert fake.store == {}


def test_a_failed_release_is_logged_never_raised(caplog):
    class NoDelete(FakeRedis):
        def delete(self, key):
            raise ConnectionError("redis went away")

    fake = NoDelete()
    with captured_logs(caplog, LOGGER, logging.WARNING):
        with _lock(fake) as skipped:
            assert skipped is None

    assert "test_run: could not release the run lock" in caplog.text
