"""One driver's re-plans take turns (`business_app/utils/route_replan_turn.py`), on the worker's real Redis."""

from unittest.mock import MagicMock

import pytest

from business_app import redis_client
from business_app.utils.route_replan_turn import (
    DRAIN_DELAY_AFTER_FAILURE_SECONDS,
    DRAIN_TRIGGER,
    ReplanTurn,
    replan_turn,
)
from shared.redis_keyspace import RedisKeyspace

pytestmark = pytest.mark.unit

DRIVER = 4242


@pytest.fixture(autouse=True)
def _clean(app):
    keys = [
        RedisKeyspace.route_replan_turn(DRIVER),
        RedisKeyspace.route_replan_parked(DRIVER),
        RedisKeyspace.route_replan_parked_left(DRIVER),
    ]
    redis_client.delete(*keys)
    yield
    redis_client.delete(*keys)


def _held_by_another_run():
    other = ReplanTurn(redis_client, DRIVER)
    assert other.acquire() is True
    return other


def test_a_run_with_the_turn_free_runs_its_own_request_and_leaves_nothing():
    drains = []
    with replan_turn(redis_client, DRIVER, "delivery", [7], publish_drain=lambda *a: drains.append(a)) as run:
        assert (run.trigger, run.left) == ("delivery", [7])
        assert redis_client.exists(RedisKeyspace.route_replan_turn(DRIVER))
    assert drains == []
    assert not redis_client.exists(RedisKeyspace.route_replan_turn(DRIVER))
    assert not redis_client.exists(RedisKeyspace.route_replan_parked(DRIVER))


def test_requests_made_while_a_run_holds_the_turn_are_parked_and_taken_in_one_run():
    other = _held_by_another_run()
    for trigger, left in (("admin_delivered", [11]), ("admin_failed", [12]), ("admin_delivered", [11])):
        with replan_turn(redis_client, DRIVER, trigger, left, publish_drain=MagicMock()) as run:
            assert run is None  # coalesced
    other.release()

    with replan_turn(redis_client, DRIVER, "accept", None, publish_drain=MagicMock()) as run:
        # The first parked label wins; every named stop is kept once.
        assert (run.trigger, run.left) == ("admin_delivered", [11, 12])


def test_a_location_ping_is_never_parked_but_its_run_takes_what_is_parked():
    other = _held_by_another_run()
    with replan_turn(redis_client, DRIVER, "location_update", None, publish_drain=MagicMock()) as run:
        assert run is None
    assert not redis_client.exists(RedisKeyspace.route_replan_parked(DRIVER))
    with replan_turn(redis_client, DRIVER, "in_transit", None, publish_drain=MagicMock()) as run:
        assert run is None
    other.release()

    with replan_turn(redis_client, DRIVER, "location_update", None, publish_drain=MagicMock()) as run:
        assert (run.trigger, run.left) == ("in_transit", [])


def test_a_request_parked_during_a_run_gets_one_more_run_on_release():
    drains = []
    with replan_turn(redis_client, DRIVER, "delivery", None, publish_drain=lambda *a: drains.append(a)) as run:
        assert run is not None
        with replan_turn(redis_client, DRIVER, "admin_delivered", [5], publish_drain=MagicMock()) as late:
            assert late is None
    assert drains == [(DRIVER, DRAIN_TRIGGER, 0)]
    assert not redis_client.exists(RedisKeyspace.route_replan_turn(DRIVER))  # released before the drain publish


def test_a_run_that_will_be_retried_parks_its_request_again_and_publishes_no_drain():
    drains = []
    with pytest.raises(RuntimeError):
        with replan_turn(redis_client, DRIVER, "admin_delivered", [9], publish_drain=lambda *a: drains.append(a)) as run:
            with replan_turn(redis_client, DRIVER, "admin_failed", [10], publish_drain=MagicMock()) as late:
                assert late is None
            run.failed(retrying=True)
            raise RuntimeError("provider down")
    assert drains == []  # the task's own retry takes them all
    assert ReplanTurn(redis_client, DRIVER).take() == ("admin_failed", [9, 10])


def test_a_run_that_failed_for_good_drops_its_request_but_hands_on_the_parked_ones_later():
    drains = []
    with pytest.raises(RuntimeError):
        with replan_turn(redis_client, DRIVER, "admin_delivered", [9], publish_drain=lambda *a: drains.append(a)) as run:
            with replan_turn(redis_client, DRIVER, "admin_failed", [10], publish_drain=MagicMock()) as late:
                assert late is None
            run.failed()
            raise RuntimeError("retries spent")
    assert drains == [(DRIVER, DRAIN_TRIGGER, DRAIN_DELAY_AFTER_FAILURE_SECONDS)]
    assert ReplanTurn(redis_client, DRIVER).take() == ("admin_failed", [10])


def test_a_run_that_failed_for_good_with_nothing_parked_publishes_nothing():
    drains = []
    with replan_turn(redis_client, DRIVER, "delivery", None, publish_drain=lambda *a: drains.append(a)) as run:
        run.failed()
    assert drains == []
    assert ReplanTurn(redis_client, DRIVER).take() is None


def test_a_turn_is_released_only_by_its_holder():
    first = ReplanTurn(redis_client, DRIVER)
    assert first.acquire() is True
    second = ReplanTurn(redis_client, DRIVER)
    assert second.acquire() is False
    second.release()
    assert redis_client.exists(RedisKeyspace.route_replan_turn(DRIVER))
    first.release()
    assert not redis_client.exists(RedisKeyspace.route_replan_turn(DRIVER))


def test_without_redis_the_run_goes_ahead_on_its_own_request():
    broken = MagicMock()
    broken.pipeline.side_effect = ConnectionError("redis down")
    broken.set.side_effect = ConnectionError("redis down")
    drains = []
    with replan_turn(broken, DRIVER, "admin_delivered", [3], publish_drain=lambda *a: drains.append(a)) as run:
        assert (run.trigger, run.left) == ("admin_delivered", [3])
    assert drains == []
    broken.delete.assert_not_called()


def test_an_explicit_request_parked_behind_others_keeps_its_label():
    """D7: the driver's "Optimize route" (`manual`) bypasses the stability gate. Parked behind an "accept", the
    merged run used to take the first label and was gated like any re-plan; now the explicit label wins, and a
    later ordinary request does not take it back."""
    other = _held_by_another_run()
    for trigger in ("accept", "manual", "delivery"):
        with replan_turn(
            redis_client, DRIVER, trigger, None, publish_drain=MagicMock(), explicit_triggers=("manual",)
        ) as run:
            assert run is None
    other.release()

    with replan_turn(
        redis_client, DRIVER, DRAIN_TRIGGER, None, publish_drain=MagicMock(), explicit_triggers=("manual",)
    ) as run:
        assert run.trigger == "manual"


def test_the_route_task_runs_a_parked_manual_request_under_its_own_label(monkeypatch):
    """The task wires THE explicit set (`EXPLICIT_REQUEST_TRIGGERS`) into its turn: a driver's Optimize tap
    queued while a pool Accept re-plans is run as `manual`, so the route he asked for is the fresh optimum."""
    from business_app.tasks import delivery_tasks

    seen = []
    monkeypatch.setattr(
        delivery_tasks, "_optimize_driver_route", lambda task, driver_id, trigger, left: seen.append(trigger) or {}
    )
    monkeypatch.setattr(delivery_tasks, "_publish_drain_replan", lambda *a, **k: None)
    # The task reads `business_app.redis_client` at call time; a later app fixture may have rebound it.
    monkeypatch.setattr("business_app.redis_client", redis_client)
    other = _held_by_another_run()
    assert delivery_tasks.optimize_driver_route_task.run(DRIVER, "accept")["reason"] == "coalesced"
    assert delivery_tasks.optimize_driver_route_task.run(DRIVER, "manual")["reason"] == "coalesced"
    other.release()

    delivery_tasks.optimize_driver_route_task.run(DRIVER, DRAIN_TRIGGER)
    assert seen == ["manual"]


def test_a_retried_location_ping_never_parks_its_label():
    """A ping's retry re-runs the ping itself; parked, its `location_update` label would be taken by the next status
    re-plan (`in_transit`), which the location debounce could then skip."""
    with replan_turn(redis_client, DRIVER, "location_update", None, publish_drain=MagicMock()) as run:
        run.failed(retrying=True)
    assert not redis_client.exists(RedisKeyspace.route_replan_parked(DRIVER))

    with replan_turn(redis_client, DRIVER, "in_transit", None, publish_drain=MagicMock()) as run:
        assert run.trigger == "in_transit"
