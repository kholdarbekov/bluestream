"""The shared bounds and the deadlock counter of the Postgres race tests (lock audit L10).

`LOCK_WAIT_BOUND_S` is THE bound on every lock-wait poll (`_await_a_lock_waiter`, tests/integration/
test_customer_cancel_races_pg.py). The waits above it are derived from it: `_double_tap`
(tests/integration/test_bottle_transfer_races_pg_e2e.py) waits that long for the first side to reach its hold and holds
it up to 3x that; `_finish` joins each thread for 2x that. A side that meets the held row only after a whole request of
its own (a post-commit step) begins its wait late, and a loaded xdist run once stretched that past the old 10 s poll.

`deadlock_count` / `assert_no_new_deadlocks` are THE no-deadlock assertion of a race test, through the
`no_new_deadlocks` fixture (tests/integration/conftest.py): the database's own `pg_stat_database.deadlocks` does not
move across the test, whatever any response said (a 40P01 caught and retried, or swallowed into a 200, still counts).
Each test has a database of its own (`pg_app`).
"""

import time

from sqlalchemy import text

LOCK_WAIT_BOUND_S: float = 45.0

# A backend's counters reach `pg_stat_database` when it flushes its statistics, at the latest when it exits.
_COUNTER_FLUSH_WAIT_S = 2.0
_COUNTER_POLL_S = 0.2


def deadlock_count(pg_db) -> int:
    """`pg_stat_database.deadlocks` of this test's own database: every 40P01 Postgres detected in it."""
    with pg_db.engine.connect() as connection:
        return connection.execute(
            text("SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()")
        ).scalar_one()


def assert_no_new_deadlocks(pg_db, before: int) -> None:
    """The counter still reads `before`. The pool is disposed first, so every backend the test used exits and flushes
    its counters; the counter is then read until it moves or 2 s pass."""
    pg_db.session.remove()
    pg_db.engine.dispose()
    deadline = time.monotonic() + _COUNTER_FLUSH_WAIT_S
    after = deadlock_count(pg_db)
    while after == before and time.monotonic() < deadline:
        time.sleep(_COUNTER_POLL_S)
        after = deadlock_count(pg_db)
    assert after == before, f"{after - before} deadlock(s) (40P01) were detected in this test's database"
