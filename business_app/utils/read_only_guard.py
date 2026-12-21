"""The one read-only guard for offline scripts (plan 2026-12-21 Phase 3, R6): READ ONLY transactions on Postgres, no
flush, no commit, no Celery publish. `begin_read_only` restarts the transaction after a failed statement (Postgres
aborts it)."""

from contextlib import contextmanager
from typing import Iterator
from unittest.mock import patch

from celery import Celery
from celery.app.task import Task
from sqlalchemy import event

from business_app import db


class WriteAttempted(RuntimeError):
    """The sweep tried to write a row, commit or publish a Celery task. The run stops; nothing was written."""


def _read_only(session, transaction, connection) -> None:
    """after_begin: every transaction the session opens is READ ONLY (on Postgres the SET must come first)."""
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")


def begin_read_only() -> None:
    """End the open transaction; the next one begins READ ONLY through `_read_only`."""
    db.session.rollback()


@contextmanager
def read_only_guard() -> Iterator[None]:
    """Three locks on one door: every transaction begins READ ONLY (an after_begin listener, so a rollback inside the
    sweep cannot open a read-write one) and refuses raw SQL writes; the session refuses any flush and any commit;
    Celery refuses to publish, through `delay` as well as `apply_async` (the suite stubs `delay` itself,
    conftest.py:483)."""

    def _no_flush(session, flush_context, instances):  # SQLAlchemy dispatches before_flush only when rows are pending
        pending = [
            f"{type(o).__name__}#{getattr(o, 'id', None)}" for o in (*session.new, *session.dirty, *session.deleted)
        ]
        raise WriteAttempted(f"flush of {pending}")  # class and id only: no names in the error

    def _no_commit(session):
        if not session.in_nested_transaction():  # a SAVEPOINT release is not a commit (forbid_commit's rule)
            raise WriteAttempted("commit")

    def _no_publish(*args, **kwargs):
        raise WriteAttempted("celery publish")

    event.listen(db.session, "after_begin", _read_only)
    event.listen(db.session, "before_flush", _no_flush)
    event.listen(db.session, "before_commit", _no_commit)
    try:
        with patch.object(Task, "delay", _no_publish), patch.object(Task, "apply_async", _no_publish), patch.object(
            Celery, "send_task", _no_publish
        ):
            begin_read_only()
            yield
    finally:
        db.session.rollback()
        event.remove(db.session, "after_begin", _read_only)
        event.remove(db.session, "before_flush", _no_flush)
        event.remove(db.session, "before_commit", _no_commit)
