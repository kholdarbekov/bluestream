"""`route_replan_dispatch`: a re-plan queued inside a transaction is published once that transaction commits.

The publish (`_publish_replan`) is replaced by a recorder that also runs a query, as the real task does at once when
Celery runs eagerly: SQLAlchemy refuses SQL inside `after_commit`, which is why the publish waits for the transaction
to end.
"""

import pytest
from sqlalchemy import text

from business_app import db
from business_app.utils import route_replan_dispatch
from business_app.utils.route_replan_dispatch import queue_route_replan

pytestmark = pytest.mark.unit


@pytest.fixture
def published(app, monkeypatch):
    calls = []

    def publish(driver_id, trigger, left_delivery_ids=None):
        call = (driver_id, trigger, db.session.execute(text("select 1")).scalar())
        calls.append(call + (left_delivery_ids,) if left_delivery_ids is not None else call)

    monkeypatch.setattr(route_replan_dispatch, "_publish_replan", publish)
    return calls


def test_published_once_the_transaction_commits_once_per_driver_first_label_kept(db, published):
    queue_route_replan(7, "admin_assign")
    queue_route_replan(7, "reassigned")
    queue_route_replan(9, "failed")
    assert published == []

    db.session.commit()

    assert published == [(7, "admin_assign", 1), (9, "failed", 1)]
    db.session.commit()
    assert len(published) == 2  # nothing left over for the next commit


def test_a_rollback_drops_the_queued_replan(db, published):
    db.session.execute(text("select 2"))  # inside a transaction, as every caller queues
    queue_route_replan(7, "delivery")
    db.session.rollback()
    db.session.commit()

    assert published == []


def test_a_savepoint_neither_publishes_nor_drops_what_the_transaction_queued(db, published):
    queue_route_replan(7, "delivery")
    savepoint = db.session.begin_nested()
    queue_route_replan(9, "pulled_back")
    savepoint.commit()
    assert published == []
    rolled_back = db.session.begin_nested()
    rolled_back.rollback()

    db.session.commit()

    assert published == [(7, "delivery", 1), (9, "pulled_back", 1)]


def test_a_publish_that_fails_never_reaches_the_committed_change(db, monkeypatch):
    def broken(driver_id, trigger):
        raise ConnectionError("broker down")

    monkeypatch.setattr(route_replan_dispatch, "_publish_replan", broken)
    queue_route_replan(7, "delivery")

    db.session.commit()  # does not raise


def test_the_stops_named_on_one_drivers_requests_add_up_and_the_first_label_stays(db, published):
    """An admin's bulk Delivered of two of one driver's stops: one re-plan, and its push names both."""
    queue_route_replan(7, "admin_delivered", left_delivery_id=31)
    queue_route_replan(7, "admin_failed", left_delivery_id=32)
    queue_route_replan(7, "admin_delivered", left_delivery_id=31)
    queue_route_replan(9, "delivery")

    db.session.commit()

    assert published == [(7, "admin_delivered", 1, [31, 32]), (9, "delivery", 1)]


def test_the_task_accepts_what_the_dispatcher_publishes(db, monkeypatch):
    """The publish binds to the worker task's real signature, with and without named stops."""
    import inspect

    from business_app.tasks.delivery_tasks import optimize_driver_route_task

    signature = inspect.signature(optimize_driver_route_task.run)
    bound = []
    monkeypatch.setattr(
        optimize_driver_route_task, "delay", lambda *a, **k: bound.append(dict(signature.bind(*a, **k).arguments))
    )

    route_replan_dispatch._publish_replan(7, "admin_delivered", [31])
    route_replan_dispatch._publish_replan(9, "delivery")

    assert bound == [
        {"driver_id": 7, "trigger": "admin_delivered", "left_delivery_ids": [31]},
        {"driver_id": 9, "trigger": "delivery"},
    ]
