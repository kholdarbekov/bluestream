"""REAL POSTGRES: a removal from staff, and a return, are one transaction each (spec 2026-12-16 remove-from-staff §6.3,
§5.9; the "all or nothing" global constraint).

`_Statements` listens on the engine to every statement, commit and rollback, with the DBAPI connection each ran on.
The removal's segment runs from its first NOWAIT lock to the first commit after its `INSERT INTO staff_departures` and
the `UPDATE user_sessions` of ending the logins, its last write; the return's from its first FOR NO KEY UPDATE to its
commit. Inside a segment:

1. Its own connection neither commits nor rolls back.
2. Another connection commits nothing but `INSERT INTO audit_logs`: the audit logger writes through a session of its
   own on purpose (business_app/utils/audit_logger.py `_log_to_database`), and `revoke_all` uses it before our commit.
3. (The removal.) A lock taken without NOWAIT, and every UPDATE and DELETE, names only tables a NOWAIT lock of the
   segment already took, save the rows held through a locked parent: `user_sessions` (the account), `tryout_tasks`
   (their try-out) and `sales_pay_statements` (their month). A row a settling core writes that
   `staff_departure.locks` does not take first fails here.

Run: bash scripts/precommit-backend-tests.sh -n0 tests/integration/test_staff_removal_one_transaction_pg_e2e.py
"""

import re
from contextlib import contextmanager

import pytest
import redis
from sqlalchemy import event

from business_app.models.delivery import DeliveryPerson
from business_app.models.sales import SalesAgentProfile
from business_app.models.staff_departure import StaffDeparture
from business_app.services.staff_departure.holdings import SETTLE_CODES
from business_app.services.session_revocation_service import SessionRevocationService
from tests.integration.pg_race_harness import admin_bearer
from tests.integration.staff_departure_builders import DEPARTURE_URL, ask_to_remove, every_row, return_to_staff
from tests.integration.staff_departure_races import everything_to_settle, ready_to_remove
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

# Rows a settling core writes under a lock on their parent, not on themselves.
HELD_THROUGH_A_PARENT = {"user_sessions", "tryout_tasks", "sales_pay_statements"}

_ROW_LOCK = re.compile(r"\bFOR (?:NO KEY UPDATE|UPDATE|KEY SHARE|SHARE)\b")
_LOCKED_OF = re.compile(
    r"\bFOR (?:NO KEY UPDATE|UPDATE|KEY SHARE|SHARE) OF ([\w, ]+?)(?:\s+NOWAIT|\s+SKIP LOCKED|\s*$)"
)
_NAMED = re.compile(r"\b(?:FROM|JOIN)\s+(\w+)")
_WRITE = re.compile(r"^\s*(UPDATE|DELETE FROM|INSERT INTO)\s+(\w+)")


class _Statements:
    """Every statement, commit and rollback on the engine while recording, as `(kind, connection, statement)`."""

    def __init__(self, engine):
        self.engine, self.seen = engine, []

    def _statement(self, conn, _cursor, statement, _parameters, _context, _executemany):
        self.seen.append(("sql", id(conn.connection.dbapi_connection), " ".join(statement.split())))

    def _commit(self, conn):
        self.seen.append(("commit", id(conn.connection.dbapi_connection), None))

    def _rollback(self, conn):
        self.seen.append(("rollback", id(conn.connection.dbapi_connection), None))

    @contextmanager
    def recording(self):
        listeners = [
            ("before_cursor_execute", self._statement),
            ("commit", self._commit),
            ("rollback", self._rollback),
        ]
        for name, listener in listeners:
            event.listen(self.engine, name, listener)
        try:
            yield self
        finally:
            for name, listener in listeners:
                event.remove(self.engine, name, listener)

    def segment(self, starts, *, ends_after=()):
        """`(its connection, where it starts, where it ends)`: from the first statement `starts` matches to the first
        commit on that connection once a statement starting with each of `ends_after` has run on it (at once when
        empty). The commit that ends it is not part of it."""
        start = next(i for i, (kind, _, sql) in enumerate(self.seen) if kind == "sql" and starts(sql))
        own = self.seen[start][1]
        after = max(
            [start]
            + [
                next(
                    i
                    for i, (kind, conn, sql) in enumerate(self.seen)
                    if i > start and kind == "sql" and conn == own and sql.startswith(prefix)
                )
                for prefix in ends_after
            ]
        )
        end = next(i for i, (kind, conn, _) in enumerate(self.seen) if i > after and kind == "commit" and conn == own)
        return own, start, end

    def assert_one_transaction(self, own, start, end):
        """Rules 1 and 2."""
        ended_inside, last = [], None
        for kind, conn, sql in self.seen[start:end]:
            if conn != own:
                continue
            if kind == "sql":
                last = sql
            else:
                ended_inside.append((kind, f"after {last[:120]}"))
        assert ended_inside == [], f"the transaction ended inside its segment: {ended_inside}"
        writes = {}  # each other connection's writes since it last ended a transaction
        for i, (kind, conn, sql) in enumerate(self.seen[:end]):
            if conn == own:
                continue
            if kind == "sql" and _WRITE.match(sql):
                writes.setdefault(conn, []).append(sql)
            elif kind != "sql":
                committed = writes.pop(conn, [])
                if kind == "commit" and i > start:
                    others = [sql for sql in committed if not sql.startswith("INSERT INTO audit_logs")]
                    assert others == [], f"another connection committed inside the segment: {others}"

    def assert_every_row_locked_first(self, own, start, end):
        """Rule 3."""
        locked, late = set(), []
        for kind, conn, sql in self.seen[start:end]:
            if kind != "sql" or conn != own:
                continue
            if _ROW_LOCK.search(sql):
                tables = _locked_tables(sql)
                if "NOWAIT" in sql:
                    locked |= tables
                elif not tables <= locked:
                    late.append((sorted(tables - locked), sql))
            write = _WRITE.match(sql)
            if write and write.group(1) != "INSERT INTO" and write.group(2) not in locked | HELD_THROUGH_A_PARENT:
                late.append(([write.group(2)], sql))
        assert late == [], f"rows written or locked without a NOWAIT lock first: {late}"


def _locked_tables(sql):
    """The tables a row-locking SELECT locks: its OF list, else every table its own FROM names (a subquery's are read,
    not locked)."""
    of = _LOCKED_OF.search(sql)
    if of:
        return {name.strip() for name in of.group(1).split(",")}
    outer, inner = sql.split(" FOR ")[0], None
    while inner != outer:
        inner, outer = outer, re.sub(r"\([^()]*\)", "", outer)
    return set(_NAMED.findall(outer))


@pytest.fixture
def settled_world(pg_app, pg_db, monkeypatch):
    """Aziz holding every leftover the removal settles, the office's bearer, and what the Remove dialog sends for him:
    his shops to nobody, and the last working day the preview offers."""
    ready_to_remove(monkeypatch)
    world = everything_to_settle(pg_db)
    world.headers = admin_bearer(world.admin)
    preview = pg_app.test_client().get(DEPARTURE_URL.format(world.user_id), headers=world.headers).get_json()["data"]
    world.body = {"outlets_to": None, "last_working_day": preview["last_working_day"]["default"]}
    pg_db.session.remove()
    return world


def _removes(client, world):
    return ask_to_remove(client, world.headers, world.user_id, **world.body)


def test_the_removal_is_one_transaction(pg_app, pg_db, enqueued, settled_world):  # noqa: F811
    statements = _Statements(pg_db.engine)

    with statements.recording():
        response = _removes(pg_app.test_client(), settled_world)

    assert response.status_code == 200, response.get_json()
    settled = [item["code"] for item in response.get_json()["data"]["departure"]["settled"]["items"]]
    assert settled == list(SETTLE_CODES), "the world must hold every leftover the removal settles"
    # Its last writes: the departure, then the logins ended (`revoke_all`).
    own, start, end = statements.segment(
        lambda sql: "NOWAIT" in sql, ends_after=("INSERT INTO staff_departures", "UPDATE user_sessions")
    )
    statements.assert_one_transaction(own, start, end)
    statements.assert_every_row_locked_first(own, start, end)


def test_a_failure_before_the_commit_leaves_everything(
    pg_app, pg_db, monkeypatch, enqueued, settled_world  # noqa: F811
):
    """Ending the logins is the removal's last step before its commit. When Redis refuses it, nothing of the removal
    is kept: every settle item, the roles and the profiles are exactly as before."""

    def refused(user_id, *, reason):
        raise redis.RedisError("Redis is down")

    monkeypatch.setattr(SessionRevocationService, "revoke_all", staticmethod(refused))
    before = every_row(pg_db)

    response = _removes(pg_app.test_client(), settled_world)

    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        409,
        "STAFF_DEPARTURE_BUSY",
        {"reason": "sessions"},
    ), body
    assert every_row(pg_db) == before


def test_the_return_is_one_transaction(pg_app, pg_db, enqueued, settled_world):  # noqa: F811
    """Aziz, an agent with pay terms, removed, comes back as an agent: his employment reopens in the same transaction
    as the rest."""
    removed = _removes(pg_app.test_client(), settled_world)
    assert removed.status_code == 200, removed.get_json()
    pg_db.session.remove()
    statements = _Statements(pg_db.engine)

    with statements.recording():
        return_to_staff(pg_app.test_client(), settled_world.headers, settled_world.user_id, ["sales_agent"])

    own, start, end = statements.segment(lambda sql: "FOR NO KEY UPDATE" in sql)
    statements.assert_one_transaction(own, start, end)
    pg_db.session.expire_all()
    assert StaffDeparture.query.one().returned_at is not None
    assert SalesAgentProfile.query.filter_by(user_id=settled_world.user_id).one().is_active is True
    assert DeliveryPerson.query.filter_by(user_id=settled_world.user_id).one().is_active is False
