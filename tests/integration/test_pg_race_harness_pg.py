"""REAL POSTGRES: the race harness's own no-deadlock check (`pg_race_harness.assert_no_new_deadlocks`).

Every race test rests on it (the `no_new_deadlocks` fixture), so it is pinned here on its own:

* a real 40P01 in the test's database fails it;
* a clean test is checked promptly (`_PROMPTLY_S`), not after a fixed wait, and without running out its window;
* a connection a test leaves open and idle does not hang it: it waits at most `_BACKENDS_EXIT_WAIT_S` for the test's
  backends to exit, then reads the counter once and warns that it could not see past that connection; and a 40P01
  made on the connections the test returned is still caught;
* `double_tap(must_wait=False)` lets a second side that holds nothing in common run straight through, and reports a
  wait only when there is one (the default, which refuses such a race, is exercised by every race test).

This file does not use the `no_new_deadlocks` fixture: its first test makes a deadlock on purpose.
"""

import threading
import time
import warnings

import pytest
from sqlalchemy import text

from tests.integration.pg_race_harness import (
    _BACKENDS_EXIT_WAIT_S,
    LOCK_WAIT_BOUND_S,
    assert_no_new_deadlocks,
    deadlock_count,
    double_tap,
    tables_waited_on,
)

pytestmark = [pytest.mark.integration]

# "Promptly" for a check with nothing pending: well under the old fixed 2 s wait, with headroom for a loaded run.
_PROMPTLY_S = 1.5


def _two_rows(pg_db):
    """Two rows of a table of this test's own database, for two connections to lock."""
    with pg_db.engine.begin() as connection:
        connection.execute(text("CREATE TABLE harness_rows (id integer PRIMARY KEY)"))
        connection.execute(text("INSERT INTO harness_rows (id) VALUES (1), (2)"))


def _a_deliberate_deadlock(pg_db):
    """Two pooled connections lock rows 1 and 2 in opposite orders (a textbook ABBA), then go back to the pool, as a
    request's session returns its connection. Returns each side's outcome: "committed" or the SQLSTATE it got.

    The 40P01 is the hard case for the check: each connection first ends a transaction (its first statistics flush)
    and detects the deadlock well within a second of it (`deadlock_timeout` 100 ms), so Postgres holds the victim's
    count back (a backend flushes at most once a second while it lives) until its backend exits. Only a check that
    ends the backends and waits for them to exit sees it."""
    engine = pg_db.engine  # a thread has no app context
    took = {1: threading.Event(), 2: threading.Event()}
    outcome = {}

    def hold_then_cross(first, second):
        connection = engine.raw_connection()
        try:
            with connection.cursor() as cursor:
                # `deadlock_timeout` is superuser-only (PGC_SUSET): the test runner's Postgres role is a superuser. A
                # runner without one fails these two tests at their outcome assert (it names the SQLSTATE), never
                # passes them.
                cursor.execute("SET deadlock_timeout = '100ms'")
            connection.commit()
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM harness_rows WHERE id = %s FOR UPDATE", (first,))
            took[first].set()
            assert took[second].wait(timeout=LOCK_WAIT_BOUND_S), "the other side never took its row"
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM harness_rows WHERE id = %s FOR UPDATE", (second,))
            connection.commit()
            outcome[first] = "committed"
        except Exception as exc:  # noqa: BLE001 -- the outcome is asserted below
            outcome[first] = getattr(exc, "pgcode", None) or repr(exc)
            connection.rollback()
        finally:
            connection.close()

    threads = [threading.Thread(target=hold_then_cross, args=pair) for pair in ((1, 2), (2, 1))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2 * LOCK_WAIT_BOUND_S)
    assert not any(thread.is_alive() for thread in threads), "a side is still waiting: Postgres broke no deadlock"
    return outcome


def test_a_deliberate_deadlock_fails_the_check(pg_app, pg_db):
    _two_rows(pg_db)
    before = deadlock_count(pg_db)

    outcome = _a_deliberate_deadlock(pg_db)

    assert sorted(outcome.values()) == ["40P01", "committed"], outcome
    with pytest.raises(AssertionError, match="deadlock"):
        assert_no_new_deadlocks(pg_db, before)


def test_a_clean_test_is_checked_promptly(pg_app, pg_db):
    _two_rows(pg_db)
    before = deadlock_count(pg_db)
    pg_db.session.execute(text("SELECT id FROM harness_rows WHERE id = 1 FOR UPDATE"))
    pg_db.session.commit()

    started = time.monotonic()
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "still connected" warning: it did not run out its window
        assert_no_new_deadlocks(pg_db, before)

    # It returns as soon as the backends are gone (tens of ms), not after a fixed wait: the old check slept 2 s.
    assert time.monotonic() - started < _PROMPTLY_S


def test_an_idle_connection_left_open_still_lets_the_check_finish(pg_app, pg_db):
    before = deadlock_count(pg_db)
    left_open = pg_db.engine.raw_connection()
    try:
        with left_open.cursor() as cursor:
            cursor.execute("SELECT 1")
        left_open.commit()

        started = time.monotonic()
        with pytest.warns(UserWarning, match=r"1 backend\(s\) of this test's database were still connected"):
            assert_no_new_deadlocks(pg_db, before)

        assert time.monotonic() - started < _BACKENDS_EXIT_WAIT_S + 1
    finally:
        left_open.close()


def test_a_deadlock_is_still_caught_while_an_idle_connection_is_left_open(pg_app, pg_db):
    _two_rows(pg_db)
    before = deadlock_count(pg_db)
    left_open = pg_db.engine.raw_connection()
    try:
        with left_open.cursor() as cursor:
            cursor.execute("SELECT 1")
        left_open.commit()
        outcome = _a_deliberate_deadlock(pg_db)
        assert sorted(outcome.values()) == ["40P01", "committed"], outcome

        started = time.monotonic()
        with pytest.raises(AssertionError, match="deadlock"), pytest.warns(UserWarning, match="still connected"):
            assert_no_new_deadlocks(pg_db, before)

        assert time.monotonic() - started < _BACKENDS_EXIT_WAIT_S + 1
    finally:
        left_open.close()


# --------------------------------------------------------------------------- #
# double_tap(must_wait=False)
# --------------------------------------------------------------------------- #


class _Hold:
    """The named point `double_tap` holds the first side at."""

    @staticmethod
    def reached():
        return None


class _Answer:
    """What a tap returns in place of a response: the two things `start_thread` reads."""

    status_code = 200

    @staticmethod
    def get_json():
        return {}


def _locks_row(row_id, *, hold=False):
    """A tap that locks `harness_rows` row `row_id` FOR UPDATE in its own session, reaches `_Hold.reached` when `hold`,
    and commits."""
    from flask import current_app

    def tap(_client):
        db = current_app.extensions["sqlalchemy"]
        db.session.execute(text("SELECT id FROM harness_rows WHERE id = :id FOR UPDATE"), {"id": row_id})
        if hold:
            _Hold.reached()
        db.session.commit()
        return _Answer()

    return tap


def test_must_wait_false_lets_a_second_side_with_nothing_in_common_run_through(pg_app, pg_db, monkeypatch):
    _two_rows(pg_db)
    seen = []

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=_Hold,
        held_method="reached",
        first_tap=_locks_row(1, hold=True),
        second_tap=_locks_row(2),
        on_waiter_seen=lambda db: seen.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert (first[0], second[0], seen) == (200, 200, [])


def test_must_wait_false_still_reports_a_wait(pg_app, pg_db, monkeypatch):
    _two_rows(pg_db)
    seen = []

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=_Hold,
        held_method="reached",
        first_tap=_locks_row(1, hold=True),
        second_tap=_locks_row(1),
        on_waiter_seen=lambda db: seen.append(tables_waited_on(db)),
        must_wait=False,
    )

    assert (first[0], second[0], seen) == (200, 200, [["harness_rows"]])
