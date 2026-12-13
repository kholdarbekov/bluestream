"""One driver's route re-plans take turns (route audit 2026-12-12, B21; the bulk-action finding of batch 3).

A bulk action over a driver's stops publishes one re-plan per stop (`route_replan_dispatch` merges per transaction,
not across them), and a status tap, an assignment and location pings each publish their own. Run side by side on the
Celery workers, each fetched the same matrix, and the last to commit won. Now a re-plan runs only while it holds the
driver's turn:

- A run that finds the turn taken parks its request (the trigger label and the stops it names as left) and returns.
  A location ping is not parked: the run in progress has a recent position, and the next ping follows.
- The run holding the turn takes every request parked so far and re-plans once for all of them: the first parked
  trigger is its label, every named stop gets its card push. A trigger that is an explicit request for a fresh
  optimum (`explicit_triggers`: the driver's "Optimize route") replaces the label instead: merged under another
  label, it would be held back by the stability gate it exists to bypass (route audit 2026-12-12, D7).
- On release, if requests were parked meanwhile, it publishes one more re-plan to take them (`DRAIN_TRIGGER`).
  A request parked after that check finds the turn free and runs itself, so none is stranded.
- A run that fails and will be retried (`self.retry`) parks its request again and publishes nothing: the retry
  takes it, with everything parked since. A run that fails for good (soft time limit, retries spent, a crash) drops
  its own request, as a failed re-plan always did, but still hands the others' to a re-plan published
  `DRAIN_DELAY_AFTER_FAILURE_SECONDS` later, so a provider that is down is not hammered. A holder killed outright
  keeps the turn until its TTL; requests parked meanwhile wait for the driver's next re-plan.

Efficiency only: every re-plan checks the route again under its row lock before it writes
(`RouteOptimizationService._claim_route`). If Redis fails, the turn is not taken and the run goes ahead on its own
request (fail open).
"""

import logging
import uuid
from contextlib import contextmanager
from typing import Callable, Collection, Iterator, List, Optional, Tuple

from shared.redis_keyspace import RedisKeyspace

logger = logging.getLogger(__name__)

LOCATION_TRIGGER = "location_update"
# The label of the extra re-plan a run publishes on release when requests were parked during it. The requests it
# takes bring their own labels; this one is left only if another run took them first.
DRAIN_TRIGGER = "replan_drain"
# The turn outlives its holder by at most the re-plan task's hard time limit (`optimize_driver_route_task`).
TURN_TTL_SECONDS = 300
# Parked requests nobody took (every run failed) are dropped after this; the driver's next tap or ping re-plans.
PARKED_TTL_SECONDS = 3600
# How long after a run that failed for good the re-plan of the requests parked during it is published.
DRAIN_DELAY_AFTER_FAILURE_SECONDS = 60

Request = Tuple[str, List[int]]


class ReplanTurn:
    """The Redis side of one driver's turn. Every method is best-effort and logs a Redis failure."""

    def __init__(self, client, driver_id: int, explicit_triggers: Collection[str] = ()):
        self.client = client
        self.driver_id = int(driver_id)
        self.explicit_triggers = frozenset(explicit_triggers)
        self.token = uuid.uuid4().hex
        self.turn_key = RedisKeyspace.route_replan_turn(driver_id)
        self.parked_key = RedisKeyspace.route_replan_parked(driver_id)
        self.left_key = RedisKeyspace.route_replan_parked_left(driver_id)

    def park(self, trigger: str, left: List[int]) -> bool:
        """Add a request to the parked ones: the first trigger stays, unless this one is explicit (it replaces it);
        the named stops add up. False if Redis failed."""
        try:
            pipe = self.client.pipeline(transaction=True)
            if trigger in self.explicit_triggers:
                pipe.hset(self.parked_key, "trigger", trigger)
            else:
                pipe.hsetnx(self.parked_key, "trigger", trigger)
            pipe.expire(self.parked_key, PARKED_TTL_SECONDS)
            if left:
                pipe.sadd(self.left_key, *[int(delivery_id) for delivery_id in left])
                pipe.expire(self.left_key, PARKED_TTL_SECONDS)
            pipe.execute()
            return True
        except Exception:  # noqa: BLE001
            logger.warning("route_replan_turn: park failed driver=%s", self.driver_id, exc_info=True)
            return False

    def acquire(self) -> Optional[bool]:
        """True: this run holds the turn. False: another run does. None: Redis failed (run anyway)."""
        try:
            return bool(self.client.set(self.turn_key, self.token, nx=True, ex=TURN_TTL_SECONDS))
        except Exception:  # noqa: BLE001
            logger.warning("route_replan_turn: acquire failed driver=%s; running unserialised", self.driver_id)
            return None

    def take(self) -> Optional[Request]:
        """Every parked request, removed in one step, merged: (first trigger, named stops). None if none."""
        try:
            pipe = self.client.pipeline(transaction=True)
            pipe.hget(self.parked_key, "trigger")
            pipe.smembers(self.left_key)
            pipe.delete(self.parked_key, self.left_key)
            trigger, left, _deleted = pipe.execute()
        except Exception:  # noqa: BLE001
            logger.warning("route_replan_turn: take failed driver=%s", self.driver_id, exc_info=True)
            return None
        if trigger is None and not left:
            return None
        label = trigger.decode() if isinstance(trigger, bytes) else (trigger or DRAIN_TRIGGER)
        return label, sorted(int(delivery_id) for delivery_id in (left or ()))

    def release(self) -> None:
        """Give the turn back, only while it is still this run's."""
        try:
            if self.client.get(self.turn_key) == self.token.encode():
                self.client.delete(self.turn_key)
        except Exception:  # noqa: BLE001 - the TTL frees it anyway
            logger.warning("route_replan_turn: release failed driver=%s", self.driver_id, exc_info=True)

    def has_parked(self) -> bool:
        try:
            return bool(self.client.exists(self.parked_key, self.left_key))
        except Exception:  # noqa: BLE001
            return False


class ReplanRun:
    """What `replan_turn` hands the run holding the turn: the request to re-plan for. A run that fails says so
    (`failed`); see the module docstring for what happens to its request and the parked ones."""

    def __init__(self, turn: ReplanTurn, request: Request):
        self.turn = turn
        self.trigger, self.left = request
        self.outcome = "ok"  # "ok" | "retrying" | "failed"

    def failed(self, *, retrying: bool = False) -> None:
        self.outcome = "retrying" if retrying else "failed"
        # A location ping is never parked (module docstring): its retry re-runs it, and a parked
        # `location_update` label would be taken by the next status re-plan, which the location
        # debounce could then skip.
        if retrying and self.trigger != LOCATION_TRIGGER:
            self.turn.park(self.trigger, self.left)


@contextmanager
def replan_turn(
    client,
    driver_id: int,
    trigger: str,
    left: Optional[List[int]],
    *,
    publish_drain: Callable[[int, str, int], None],
    explicit_triggers: Collection[str] = (),
) -> Iterator[Optional[ReplanRun]]:
    """Yield the re-plan this run makes, or None when another run holds the driver's turn (this request is parked
    for it). See the module docstring. `publish_drain(driver_id, trigger, countdown)` publishes the extra re-plan on
    release, `countdown` seconds from now. `explicit_triggers`: labels that replace a parked one instead of yielding
    to it."""
    own: Request = (trigger, sorted({int(delivery_id) for delivery_id in (left or [])}))
    turn = ReplanTurn(client, driver_id, explicit_triggers)
    if trigger != LOCATION_TRIGGER:
        turn.park(*own)
    held = turn.acquire()
    if held is False:
        logger.info("route_replan_coalesced driver=%s trigger=%s", driver_id, trigger)
        yield None
        return
    run = ReplanRun(turn, (turn.take() or own) if held else own)
    try:
        yield run
    finally:
        if held:
            turn.release()
            if run.outcome != "retrying" and turn.has_parked():
                countdown = 0 if run.outcome == "ok" else DRAIN_DELAY_AFTER_FAILURE_SECONDS
                try:
                    publish_drain(int(driver_id), DRAIN_TRIGGER, countdown)
                except Exception:  # noqa: BLE001 - the parked requests wait for the driver's next re-plan
                    logger.warning("route_replan_turn: drain publish failed driver=%s", driver_id, exc_info=True)
