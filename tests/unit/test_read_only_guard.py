"""The read-only guard the offline scripts share (plan 2026-12-21 Phase 3, Task 7). SQLite: the flush, commit and
publish locks; the Postgres READ ONLY transaction is proven by the two scripts' pg tests."""

import sys
from unittest import mock

import pytest
from celery.app.task import Task

import scripts.audit_customer_kind_parity as parity
from business_app.models.user import User
from business_app.utils.read_only_guard import WriteAttempted, begin_read_only, read_only_guard

pytestmark = pytest.mark.unit


@pytest.fixture
def business_celery(app):
    """The business Celery app, `celery` (business_app/tasks/celery_app.py:615). Importing that module builds an app,
    so `create_app` hands it the pytest app (the workaround of tests/unit/test_delivery_reminders_retired.py)."""
    module_name = "business_app.tasks.celery_app"
    if module_name not in sys.modules:
        with mock.patch("business_app.create_app", return_value=app):
            import business_app.tasks.celery_app  # noqa: F401
    return sys.modules[module_name].celery


def test_the_parity_script_uses_the_shared_guard():
    assert parity.read_only_guard is read_only_guard and parity.WriteAttempted is WriteAttempted
    assert parity.begin_read_only is begin_read_only  # its _error_row restarts the transaction through it


def test_flush_commit_and_publish_are_refused(db, business_celery):
    with read_only_guard():
        db.session.add(User(email="ro@example.com", password_hash="x" * 60, first_name="R"))
        with pytest.raises(WriteAttempted, match=r"flush of \['User#None'\]"):
            db.session.flush()
        db.session.rollback()
        User.query.count()  # a transaction is open, so commit() reaches before_commit
        with pytest.raises(WriteAttempted, match="commit"):
            db.session.commit()
        with pytest.raises(WriteAttempted, match="celery publish"):
            business_celery.send_task("noop")
        with db.session.begin_nested():  # a SAVEPOINT release is not a commit
            pass


class _Noop(Task):
    name = "tests.read_only_guard.noop"

    def run(self):
        return None


@pytest.mark.parametrize("publish", ["delay", "apply_async"])
def test_a_task_publish_is_refused_either_way(db, publish):
    """`delay` and `apply_async` are patched on Task itself, so every task class inherits the refusal; after the block
    the suite's own stub (conftest.py) answers again."""
    task = _Noop()
    with read_only_guard():
        with pytest.raises(WriteAttempted, match="celery publish"):
            getattr(task, publish)()
    getattr(task, publish)()  # the suite's stub: no publish, no refusal


def test_the_guard_is_gone_after_the_block(db):
    with read_only_guard():
        pass
    db.session.add(User(email="after@example.com", password_hash="x" * 60, first_name="A"))
    db.session.commit()
    assert User.query.filter_by(email="after@example.com").count() == 1
