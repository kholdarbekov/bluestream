"""The shared bounds, helpers and deadlock counter of the Postgres race tests (lock audit L10; cleanup sweep A3-14).

Every race test imports its race helpers from here, never from another test module.

`LOCK_WAIT_BOUND_S` is THE bound on every lock-wait poll (`await_a_lock_waiter`). The waits above it are derived from
it: `double_tap` waits that long for the first side to reach its hold and holds it up to 3x that; `finish` joins each
thread for 2x that. A side that meets the held row only after a whole request of its own (a post-commit step) begins
its wait late, and a loaded xdist run once stretched that past the old 10 s poll.

`deadlock_count` / `assert_no_new_deadlocks` are THE no-deadlock assertion of a race test, through the
`no_new_deadlocks` fixture (tests/integration/conftest.py): the database's own `pg_stat_database.deadlocks` does not
move across the test, whatever any response said (a 40P01 caught and retried, or swallowed into a 200, still counts).
Each test has a database of its own (`pg_app`). `deadlock_count_on` is THE read of that counter, on any DBAPI
connection (test_place_concurrency_pg_e2e.py reads it on its own). test_pg_race_harness_pg.py pins the check itself.

The interleaving of a race is forced, not hoped for: `double_tap` (or a test's own events around `start_thread`)
holds one side at a named point and starts the other only then. Each thread pushes its own app context, so each has
its own session and its own Postgres connection, as two gunicorn workers would.
"""

import inspect
import threading
import time
import uuid
import warnings
from datetime import UTC, datetime
from typing import Any, Callable, Optional

from flask_jwt_extended import create_access_token
from sqlalchemy import text

from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.utils.password_security import hash_password
from shared.enums import UserStatus

LOCK_WAIT_BOUND_S: float = 45.0

# A backend flushes its statistics (its 40P01s among them) when it exits, and on PG17 it does so before it leaves
# `pg_stat_activity`: once no other backend of the test's database is listed, the counter holds every 40P01 the test
# made. A connection the test left open never exits, so the wait for that is bounded; the counter is then read once.
_BACKENDS_EXIT_WAIT_S = 5.0
_BACKENDS_POLL_S = 0.05


def deadlock_count_on(dbapi_connection) -> int:
    """`pg_stat_database.deadlocks` of the connection's own database: every 40P01 Postgres detected in it.

    * `pg_stat_clear_snapshot()` first: statistics are snapshotted once per transaction and the snapshot is cached,
      so a re-read in one transaction would return the first value forever.
    * `datname = current_database()`: the test's own database, so no other test's deadlocks leak in (or ours out).
    * The row must exist: a missing row would make every comparison vacuous."""
    with dbapi_connection.cursor() as cursor:
        cursor.execute("SELECT pg_stat_clear_snapshot()")
        cursor.execute("SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()")
        row = cursor.fetchone()
    assert row is not None, "pg_stat_database has no row for this database: the deadlock counter would read nothing"
    return int(row[0])


def deadlock_count(pg_db) -> int:
    """`deadlock_count_on` a pooled connection of this test's database."""
    connection = pg_db.engine.raw_connection()
    try:
        return deadlock_count_on(connection)
    finally:
        connection.close()


def _other_backends(dbapi_connection) -> int:
    """How many client backends of this connection's database, other than its own, are still connected."""
    with dbapi_connection.cursor() as cursor:
        cursor.execute("SELECT pg_stat_clear_snapshot()")
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
        )
        return cursor.fetchone()[0]


def assert_no_new_deadlocks(pg_db, before: int) -> None:
    """The counter still reads `before`. The pool is disposed first, so every backend the test returned to it exits
    and flushes its counters; the counter is read as soon as no other backend of the database is left, or once
    `_BACKENDS_EXIT_WAIT_S` has passed (a connection the test left open). That timeout is never silent: it warns with
    how many backends are still connected, since a 40P01 counted on one of them is not flushed yet and cannot be
    seen."""
    pg_db.session.remove()
    pg_db.engine.dispose()
    connection = pg_db.engine.raw_connection()
    try:
        deadline = time.monotonic() + _BACKENDS_EXIT_WAIT_S
        still_connected = _other_backends(connection)
        while still_connected and time.monotonic() < deadline:
            time.sleep(_BACKENDS_POLL_S)
            still_connected = _other_backends(connection)
        after = deadlock_count_on(connection)
    finally:
        connection.close()
    if still_connected:
        warnings.warn(
            f"{still_connected} backend(s) of this test's database were still connected after "
            f"{_BACKENDS_EXIT_WAIT_S} s: a connection the test left open. A deadlock (40P01) counted on one of them "
            "is not flushed yet, so the no-deadlock check could not see it.",
            stacklevel=2,
        )
    assert after == before, f"{after - before} deadlock(s) (40P01) were detected in this test's database"


# --------------------------------------------------------------------------- #
# The people a race needs
# --------------------------------------------------------------------------- #


def make_user(pg_db, phone, *, role, user_type):
    user = User(
        email=f"cancel-pickup-{uuid.uuid4().hex[:8]}@example.com",
        phone=phone,
        password_hash=hash_password("TestPassword123!"),
        first_name="Race",
        last_name=role.value.title(),
        user_type=user_type,
        role=role,
        status=UserStatus.ACTIVE,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    pg_db.session.add(user)
    pg_db.session.commit()
    return user


def bearer(driver):
    token = create_access_token(identity=str(driver.id))
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def admin_bearer(admin):
    """The admin page's bearer: the role claim the panel's routes read."""
    token = create_access_token(identity=str(admin.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


# --------------------------------------------------------------------------- #
# Who waits on what
# --------------------------------------------------------------------------- #


def lock_waiters(pg_db) -> int:
    """How many connections to this database are waiting on a lock right now. A fresh connection
    per read: `pg_stat_activity` is a snapshot taken once per transaction."""
    with pg_db.engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        ).scalar_one()


def await_a_lock_waiter(pg_db, timeout: float = LOCK_WAIT_BOUND_S) -> bool:
    """Whether a connection is seen waiting on a lock within `timeout` (THE bound, `LOCK_WAIT_BOUND_S`). The bound is
    generous because the side under test may meet the held row only after a whole request of its own."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if lock_waiters(pg_db):
            return True
        time.sleep(0.05)
    return False


def tables_waited_on(pg_db):
    """The tables whose rows the connections now waiting on a lock are queued for: a row-lock waiter holds (or queues
    for) the row's tuple lock while it waits for the holder's transaction."""
    with pg_db.engine.connect() as connection:
        return sorted(
            relname
            for (relname,) in connection.execute(
                text(
                    "SELECT DISTINCT c.relname FROM pg_locks t JOIN pg_class c ON c.oid = t.relation "
                    "WHERE t.locktype = 'tuple' "
                    "AND t.database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                    "AND t.pid IN (SELECT pid FROM pg_locks WHERE NOT granted)"
                )
            )
        )


# --------------------------------------------------------------------------- #
# The two sides of a race
# --------------------------------------------------------------------------- #


def start_thread(name, pg_app, call, answers, errors, finally_set=None):
    """`call(client)` on its own thread, app context, session and connection. Its answer lands in
    `answers[name]`; anything it raises lands in `errors`. `finally_set` is set however it ends,
    so the other side is never left waiting."""

    def run():
        with pg_app.app_context():
            try:
                response = call(pg_app.test_client())
                answers[name] = (response.status_code, response.get_json())
            except Exception as exc:  # noqa: BLE001 -- named by the assertion that reads `errors`
                errors.append(f"{name}: {exc!r}")
            finally:
                if finally_set is not None:
                    finally_set.set()

    return threading.Thread(target=run, name=name)


def _a_lock_waiter_or_the_end_of(thread, pg_db, timeout: float = LOCK_WAIT_BOUND_S) -> bool:
    """`double_tap(must_wait=False)`: True once a connection is seen waiting on a lock, False once `thread` has ended
    without one being seen. Neither within `timeout` (THE bound) fails."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if lock_waiters(pg_db):
            return True
        if not thread.is_alive():
            return False
        time.sleep(0.05)
    raise AssertionError("the second tap neither finished nor waited on a lock")


def finish(*threads):
    for thread in threads:
        thread.join(timeout=2 * LOCK_WAIT_BOUND_S)
    assert not any(thread.is_alive() for thread in threads), "a thread is still waiting: a lock was never released"


def double_tap(
    pg_app,
    pg_db,
    monkeypatch,
    *,
    held_method,
    first_tap,
    second_tap,
    owner=BottleTrackingService,
    on_waiter_seen: Optional[Callable[[Any], None]] = None,
    must_wait: bool = True,
):
    """Run `first_tap`, hold it right after its first call of `owner.<held_method>` returns, start `second_tap`, and
    prove the second waits on a lock the first holds. A staticmethod is held as one. `on_waiter_seen(pg_db)` runs once,
    while the second is seen waiting and the first still holds. Returns each tap's `(status, body)`.

    `must_wait=False` is for a race whose second side may also run straight through (the code under test, before its
    fix, held nothing the second needs): the first is released once the second either finishes or is seen waiting,
    `on_waiter_seen` running only in the second case; the test then asserts the outcome (and, through
    `on_waiter_seen`, whether and where it waited)."""
    first_holds = threading.Event()
    release_the_first = threading.Event()
    original = getattr(owner, held_method)

    def held(*args, **kwargs):
        result = original(*args, **kwargs)
        if threading.current_thread().name == "first" and not first_holds.is_set():
            first_holds.set()
            # Above the lock-wait poll, so the first never lets go while the second may still be on its way to the row.
            assert release_the_first.wait(timeout=3 * LOCK_WAIT_BOUND_S), "the test never released the first tap"
        return result

    is_static = isinstance(inspect.getattr_static(owner, held_method), staticmethod)
    monkeypatch.setattr(owner, held_method, staticmethod(held) if is_static else held)
    answers, errors = {}, []
    first = start_thread("first", pg_app, first_tap, answers, errors, finally_set=first_holds)
    second = start_thread("second", pg_app, second_tap, answers, errors)

    first.start()
    try:
        assert first_holds.wait(timeout=LOCK_WAIT_BOUND_S), "the first tap never reached its hold point"
        assert errors == [], errors
        second.start()
        if must_wait:
            assert await_a_lock_waiter(pg_db), "the second tap did not wait: nothing holds the row it reads"
            waiting = True
        else:
            waiting = _a_lock_waiter_or_the_end_of(second, pg_db)
        if waiting:
            if on_waiter_seen is not None:
                on_waiter_seen(pg_db)
            assert second.is_alive(), "the second tap finished while the first one held the row"
    finally:
        release_the_first.set()
        finish(first, *([second] if second.ident else []))

    assert errors == []
    return answers["first"], answers["second"]
