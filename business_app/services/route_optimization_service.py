"""
Route optimization service.

Computes the stop sequence for a driver's active deliveries from a distance
matrix (`MapsService.get_distance_matrix`) with THE solver
(`business_app/services/route_solver.py`: exact up to
`ROUTE_EXACT_SOLVER_MAX_STOPS` stops, a local-search heuristic above).
The result is persisted to `DeliveryRoute.optimized_order` so the staff bot's
"My active deliveries" can render the list in the right order with a "Next
stop" badge on top.

Also exposes `compute_diversion_gain(driver_id, new_delivery_id)` to evaluate
whether a freshly-pooled order is enough of a win to offer the driver a "go
here first" diversion ahead of their already-committed stop (spec §7). Used
by the pool-arrival webhook flow.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryRoute, DeliveryStatusHistory
from business_app.services import route_solver
from business_app.services.maps_service import MapsService
from business_app.utils.distance_matrix import STRAIGHT_LINE_SOURCE
from business_app.utils.exceptions import ExternalServiceError
from business_app.utils.route_replan_dispatch import queue_route_replan
from shared import business_config
from shared.constants import DISPLAY_TIMEZONE
from shared.enums import DeliveryStatus

logger = logging.getLogger(__name__)

Point = Tuple[float, float]

ACTIVE_DELIVERY_STATUSES = (
    DeliveryStatus.ASSIGNED,
    DeliveryStatus.PICKED_UP,
    DeliveryStatus.IN_TRANSIT,
    DeliveryStatus.ARRIVED,
)

# Statuses that mean "the driver has started driving to / is at this stop".
COMMITTED_STATUSES = (DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED)

# A stop the driver has not begun: these are the candidates for "the next
# stop" the driver cares about. IN_TRANSIT/ARRIVED stops are already started.
UNSTARTED_STATUSES = (DeliveryStatus.ASSIGNED, DeliveryStatus.PICKED_UP)

# Triggers that mean "the driver themselves caused this re-optimization".
# Spec 2026-08-11 §5.1 set plus the two Task-9 status-trigger labels.
# "arrival" is kept defensively even though Task 2 removed its emitters.
DRIVER_INITIATED_TRIGGERS = frozenset(
    {"arrival", "delivery", "failed", "location_update", "manual", "accept", "picked_up", "in_transit"}
)

# Triggers that mean a human explicitly asked for a fresh optimal sequence
# right now — "Optimize routes" (driver) / "Reset to optimal" (dispatch).
# Spec §4.4 (amended): these bypass the hysteresis gate entirely, even for an
# unchanged set. Deliberately narrower than DRIVER_INITIATED_TRIGGERS: the two
# constants answer different questions (should we notify? vs. did a human ask
# for THIS re-solve?) and must not be merged or derived from one another.
# "location_update"/"accept"/"delivery" are driver-CAUSED but are not requests
# to re-optimize — they stay gated.
EXPLICIT_REQUEST_TRIGGERS = ("manual", "admin_dispatch_reset")

# Triggers whose cause was already announced to the driver by its own message (the admin's
# address change sends "Address changed"). Recorded in the materiality verdict for logs; the
# route push that follows is silent, as every route push is (owner, 2026-12-11).
# Deliberately in neither DRIVER_INITIATED_TRIGGERS nor EXPLICIT_REQUEST_TRIGGERS: the driver
# did not cause it and nobody asked for a fresh optimum, so hysteresis and the manual-override
# policy still apply.
ADDRESS_CHANGE_TRIGGER = "address_change"
ANNOUNCED_TRIGGERS = frozenset({ADDRESS_CHANGE_TRIGGER})

# The silent route-card refresh after one of the driver's stops was cancelled
# (`refresh_driver_route_card_task`). A label only, for logs and the push's `trigger` field: that
# push never re-solves and is always silent, so it belongs to none of the gate sets above.
ORDER_CANCELLED_TRIGGER = "order_cancelled"

# The re-plan after a stop was taken back off a driver: a pool return or a reschedule
# (`StaffService._pull_back_delivery`). A label only; see `exit_replan_trigger` for a stop that
# left by its status.
PULLED_BACK_TRIGGER = "pulled_back"

LOCATION_FRESH_DEFAULT_SECONDS = 1800  # 30 min

# Uncertainty radius, in metres, beyond which a reported fix is refused outright
# rather than stored. Re-sorting a route around a point that could be half a
# kilometre away yields a worse sequence than keeping the older-but-precise fix
# we already hold, so the write is rejected and the previous position survives.
# Override per-environment with DRIVER_LOCATION_MAX_ACCURACY_METERS.
LOCATION_MAX_ACCURACY_DEFAULT_METERS = 500

# How many times a slow route writer (a re-plan, a re-measure) starts over when the route or its stops changed
# while it was measuring (`RouteMoved`). Each attempt re-reads everything; the distance matrix is usually cached by
# then, so a retry is cheap. Past this the writer gives up and leaves the route to the next trigger.
ROUTE_WRITE_ATTEMPTS = 3

# `last_skip_reason` of a writer that gave up after `ROUTE_WRITE_ATTEMPTS`.
ROUTE_MOVED_REASON = "route_moved"


def _driver_day_start_utc(now: Optional[datetime] = None) -> datetime:
    """Start of the driver's working day, normalized to UTC.

    SSOT for "today" across this module. The business day is LOCAL
    (DISPLAY_TIMEZONE), not UTC: in Tashkent (UTC+5) a UTC-midnight boundary is
    05:00 local, so "today" ran 05:00 yesterday -> 05:00 today. That was wrong
    in both directions every morning between 00:00 and 05:00 — a delivery
    finished at 04:45 local counted as yesterday (so the start point fell
    through to the warehouse instead of the driver's real last position), while
    one finished at 08:00 the PREVIOUS local day still counted as today
    (anchoring the route on a ~20h-old GPS fix).

    Timestamps are stored in UTC, so the local midnight is converted back
    before being compared against a column.

    `now` defaults to the wall clock. It is passed explicitly by callers that
    must answer for a specific instant rather than for "right now" — the sales
    due list (`ReplenishmentService.local_day_end_utc`) and its frozen-time
    tests. Keeping that an argument here, instead of a second local-midnight
    expression in the caller, keeps the boundary defined exactly once.
    """
    local_tz = ZoneInfo(current_app.config.get("DISPLAY_TIMEZONE", DISPLAY_TIMEZONE))
    reference = _ensure_aware(now).astimezone(local_tz) if now is not None else datetime.now(local_tz)
    local_midnight = reference.replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc)


def _ensure_aware(dt: Optional[datetime]) -> Optional[datetime]:
    """Treat naive timestamps as UTC. PostgreSQL preserves tz on DateTime(timezone=True),
    SQLite (used in tests) does not — without this normalization a stored
    `datetime.now(UTC)` round-trips as naive and breaks the >= comparisons below."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class RouteMoved(Exception):
    """The route row, or the set of stops it covers, changed while a slow writer was measuring it.

    Raised by `RouteOptimizationService._claim_route`; the writer rolls back and starts over
    (`_retry_on_route_moved`)."""


@dataclass(frozen=True)
class RouteVersion:
    """What a slow route writer read before its provider calls, compared again under the row lock before it writes
    (route audit 2026-12-12, B11/B12/B13).

    A re-plan measures for seconds. A write from that measurement is only safe while nothing it read has changed: an
    admin's save in the meantime (order, pins, the lock), a stop that joined or left (the active set, which the
    Orders page and the bulk actions change without touching the route row), or anything that flagged the figures
    stale (`stale_seq`: an address or pin change moves a stop without changing the set, and a measurement from the
    old door must not be written as fresh over that flag). The figures themselves are not compared: a writer that
    changes them changes one of the above too, or re-measures from the same inputs."""

    route_id: Optional[int]
    order: Tuple[int, ...]
    pins: Tuple[Tuple[str, int], ...]
    manual_override: bool
    overridden_at: Optional[datetime]
    stale_seq: int
    active_ids: FrozenSet[int]

    @classmethod
    def of(cls, route: Optional[DeliveryRoute], active_ids: Iterable[int]) -> "RouteVersion":
        active = frozenset(int(did) for did in active_ids)
        if route is None:
            return cls(None, (), (), False, None, 0, active)
        return cls(
            route.id,
            tuple(int(did) for did in (route.optimized_order or [])),
            tuple(sorted((str(k), int(v)) for k, v in (route.pinned_stops or {}).items())),
            bool(route.manual_override),
            route.overridden_at,
            int((route.extra_data or {}).get("stale_seq") or 0),
            active,
        )


class RouteOptimizationService:
    """Computes and persists optimal driver routes.

    Concurrency (route audit 2026-12-12, batch 4). A route row has fast writers and slow ones:
    - Fast: the membership edits inside a status or assignment transaction (`drop_from_route`,
      `splice_into_route`). They read the row FOR UPDATE (`current_route(lock=True)`), last in THE lock order, so
      a concurrent save is re-read, never overwritten from a stale copy.
    - Slow: a re-plan (`optimize_for_driver`), a re-measure (`remeasure_current_route`), an admin's save
      (`RouteEditService.set_stop_order`). They measure first, holding no lock (the provider call takes seconds),
      then lock the row and check that nothing they read has moved (`_claim_route`, `RouteVersion`) before
      writing. A re-plan or re-measure whose inputs moved starts over; a save whose stops moved is refused.
    Re-plan tasks for one driver also take turns (`business_app/utils/route_replan_turn.py`), so a bulk action's
    re-plans run once, not once per worker."""

    def __init__(self):
        self.maps = MapsService()
        # Set only on the debounced-skip path of `optimize_for_driver`, and
        # reset at the top of every call. Lets a caller (the Celery task)
        # report an accurate reason for a `None` result without `optimize_
        # for_driver` widening its `Optional[DeliveryRoute]` return contract
        # — every existing caller/test that pattern-matches on `is None` /
        # `is not None` stays untouched.
        self.last_skip_reason: Optional[str] = None

    # ----- public API -------------------------------------------------------

    def optimize_for_driver(
        self,
        driver_id: int,
        *,
        traffic: bool = True,
        trigger: str = "auto",
        respect_override: bool = True,
    ) -> Optional[DeliveryRoute]:
        """Compute and persist the optimal sequence for `driver_id`.

        Returns the upserted DeliveryRoute, or None when no optimization can
        be performed:
          - driver has no active deliveries; or
          - none of the delivery addresses can be geocoded; or
          - we have no driver location to optimize from (location_status =
            "missing"). Driver-current-location is a hard precondition for
            route optimization — without it any sequence we produce is just
            a guess. Caller is expected to prompt the driver to share
            location and try again.

        When the route carries a dispatch override (`manual_override`) and
        `respect_override` is True, the admin's sequence wins: see
        `_apply_override_policy`. Pass `respect_override=False` for the
        explicit "Reset to optimal" action, which clears the override.

        Commits its own work; call it with nothing pending in the session. If
        the route or its stops change while it measures, it starts over
        (`_retry_on_route_moved`).
        """
        self.last_skip_reason = None
        return self._retry_on_route_moved(
            driver_id,
            "optimize",
            lambda: self._optimize_once(driver_id, traffic=traffic, trigger=trigger, respect_override=respect_override),
        )

    def _retry_on_route_moved(self, driver_id: int, writer: str, attempt: Callable[[], Any]) -> Any:
        """Run `attempt` until it writes without the route moving under it (`RouteMoved`), at most
        `ROUTE_WRITE_ATTEMPTS` times. Each retry starts from a rolled-back session, so it re-reads everything.
        Giving up returns None with `last_skip_reason = ROUTE_MOVED_REASON`: the change that kept moving the route
        queued or made its own re-plan or measurement."""
        for number in range(1, ROUTE_WRITE_ATTEMPTS + 1):
            try:
                return attempt()
            except RouteMoved:
                db.session.rollback()
                logger.info("route_write_conflict driver=%s writer=%s attempt=%d", driver_id, writer, number)
        logger.warning("route_write_gave_up driver=%s writer=%s attempts=%d", driver_id, writer, ROUTE_WRITE_ATTEMPTS)
        self.last_skip_reason = ROUTE_MOVED_REASON
        return None

    def _claim_route(self, driver_id: int, seen: RouteVersion) -> Optional[DeliveryRoute]:
        """Today's route row, locked FOR UPDATE and re-read, after checking that neither it nor the driver's active
        stops changed since `seen` was read. Raises `RouteMoved` if they did.

        Called by a slow writer after its provider calls and right before it writes, with nothing else pending in
        the session: it then holds only this row, for milliseconds, so a Delivered waiting on the row (THE lock
        order takes it last) waits only that long. None when the driver still has no route row."""
        route = self.current_route(driver_id, lock=True)
        if RouteVersion.of(route, self.active_delivery_ids(driver_id)) != seen:
            raise RouteMoved()
        return route

    def _optimize_once(
        self,
        driver_id: int,
        *,
        traffic: bool,
        trigger: str,
        respect_override: bool,
    ) -> Optional[DeliveryRoute]:
        """One attempt of `optimize_for_driver`."""
        deliveries = self._load_active_deliveries(driver_id)
        if not deliveries:
            logger.info("route_optimize: driver=%s has no active deliveries", driver_id)
            # No active deliveries means the stored sequence names nothing this
            # driver still has, so it is cleared — NOT only when the route
            # carried a manual override.
            #
            # That override condition is why the reassignment bug outlived
            # every attempt to fix itself. `manual_override` is false on
            # essentially every route in production (it is set only by a hand
            # edit in the dispatch map), so the branch that would have emptied
            # a stripped driver's route was, in practice, unreachable: the
            # driver kept the full original list, the panel kept listing it and
            # the map kept drawing it, for the rest of the day.
            #
            # The override bookkeeping still only applies to an override: a
            # spent one must not outlive its delivery set and silently bind a
            # future, unrelated one.
            existing_route = self.current_route(driver_id, lock=True)
            if self.active_delivery_ids(driver_id):
                raise RouteMoved()  # a stop joined since the read above
            if existing_route is not None and (existing_route.optimized_order or existing_route.manual_override):
                existing_route.optimized_order = []
                existing_route.pinned_stops = {}
                # The totals measured the stops that just left.
                self.mark_metrics_stale(existing_route)
                if existing_route.manual_override:
                    existing_route.manual_override = False
                    existing_route.overridden_by = None
                    existing_route.overridden_at = None
            db.session.commit()
            return None

        # Hard precondition: we need a real driver location. We accept both
        # "fresh" and "stale" — once the driver has shared location at all,
        # it's a sensible start point even if older than the freshness
        # threshold. Only "missing" (never shared) blocks optimization.
        loc_status = self._location_status(driver_id)
        if loc_status == "missing":
            logger.info(
                "route_optimize: driver=%s has no shared location (status=missing) — skipping",
                driver_id,
            )
            self._prune_departed(driver_id, {d.id for d in deliveries})
            return None

        existing_route = self.current_route(driver_id)
        # What this attempt is based on, checked again under the row lock just
        # before it writes (`_claim_route`).
        seen = RouteVersion.of(existing_route, (d.id for d in deliveries))
        stored_order: List[int] = [
            int(x) for x in ((existing_route.optimized_order or []) if existing_route is not None else [])
        ]
        # The published sequence of the stops he still has. A stop that left by
        # a path that does not edit the route (the Orders page, a bulk action:
        # those only queue this re-plan, THE lock order forbids the route-row
        # write) is still listed in `stored_order`; it is left out here, so the
        # stability gate weighs the stops he still has, exactly as after the
        # driver's own Delivered (which drops the stop first).
        active_ids = {d.id for d in deliveries}
        prev_order_raw: List[int] = [did for did in stored_order if did in active_ids]

        # Only stops with coordinates can be routed: the solver, a locked
        # route's measurement and the geometry all skip the rest. Every
        # comparison below is made against THIS set, never the raw one. A stop
        # whose address can never be geocoded stays in the raw active set
        # forever without ever landing in `optimized_order`, so a raw comparison
        # never matched: the location debounce never held for that driver's
        # whole shift, and a locked route took its "grew" branch on every
        # trigger (route audit 2026-12-12, B18).
        # An admin's save lists such a stop in the order too (the panel shows
        # it), so it is left out of BOTH sides.
        self._geocode_missing_addresses(deliveries)
        unroutable = {d.id for d in deliveries if self._delivery_point(d) is None}
        deliveries = [d for d in deliveries if d.id not in unroutable]
        if not deliveries:
            logger.warning("route_optimize: driver=%s no deliveries with usable coords", driver_id)
            if not respect_override and existing_route is not None and existing_route.manual_override:
                # "Reset to optimal" drops the lock even with nothing to solve:
                # `_upsert_route`, which drops it with a solve, is not reached.
                route = self._claim_route(driver_id, seen)
                self._drop_override(route)
                db.session.commit()
            self._prune_departed(driver_id, active_ids)
            return None
        prev_order_raw = [did for did in prev_order_raw if did not in unroutable]
        # A departed stop still listed counts as a change here: the stored
        # route still names it, so a ping must not hold that route back.
        set_unchanged = {d.id for d in deliveries} == set(stored_order) - unroutable

        # Debounce (spec §4.5) applies ONLY to a stationary-ping re-plan, locked
        # route or not: the routable set must be UNCHANGED from what's already
        # published: a set change is always re-planned (whether its new order
        # is published is the stability gate's call, below). A stop that joined is never in
        # `optimized_order` until a re-plan places it (`splice_into_route`), so
        # a ping can never sit on a set nobody has solved yet. A locked route is
        # re-measured from the driver's position on every other trigger, so
        # without this a stationary ping would cost it a matrix call, a commit
        # and a card redraw each time.
        if trigger == "location_update" and set_unchanged and self._should_debounce_location_trigger(driver_id):
            locked = existing_route is not None and existing_route.manual_override and respect_override
            logger.info("route_optimize_debounced driver=%s trigger=location_update locked=%d", driver_id, int(locked))
            self.last_skip_reason = "location_debounced"
            return None

        pinned_by_delivery: Dict[str, int] = {}
        keep_override = False

        if existing_route is not None and existing_route.manual_override:
            if respect_override:
                settled = self._apply_override_policy(existing_route, deliveries, seen, keep_ids=unroutable)
                if settled is not None:
                    self._stamp_materiality(
                        settled,
                        prev_order=prev_order_raw,
                        deliveries=deliveries,
                        trigger=trigger,
                    )
                    db.session.commit()
                    return settled
                # Falls through: stops joined a route the admin PINNED stops on,
                # so we re-solve the unpinned stops and splice the pins back into
                # their slots (owner decision D4, 2026-12-12).
                #
                # Pin safety invariant (route-UX plan 2026-08-11 §4.4): this is
                # the only way `keep_override=True` is reached, and only because
                # the routable set strictly grew. The stability gate below
                # checks `not keep_override` explicitly (since D7 it also runs
                # when the set grew), so it can never fire here: an admin's
                # pinned route can never be silently re-sequenced OR have its
                # pins clamped/dropped by the gate's suppression path. Do not
                # weaken that guard without re-deriving this.
                #
                # The pins are read as the override policy read them
                # (`admin_pins`): re-anchored to the stops still on the route,
                # so a departed stop's slot-0 pin no longer refuses the anchor,
                # and slots count the stops this solve places.
                routable_ids = {d.id for d in deliveries}
                driving_to_now = self.get_committed_stop(driver_id)
                pinned_by_delivery = self.admin_pins(
                    existing_route.pinned_stops,
                    [did for did in stored_order if did in routable_ids],
                    driving_to_now.id if driving_to_now is not None else None,
                )
                keep_override = True
            # Else "Reset to optimal": `_upsert_route` (keep_override=False)
            # drops the lock with the fresh solve, in one write. Nothing is
            # written before the matrix call below: a dirty row would autoflush
            # and hold its lock across the provider call.

        # --- Anchor rule (route-UX plan 2026-08-11, spec §4.2, amended) -----
        # With a committed stop, the TAIL is solved FROM the committed stop's
        # fixed coordinates and the committed stop is pinned at position 0 —
        # this is what stops a newly-arrived stop from jumping ahead of the
        # one the driver is already driving to, and what makes the tail
        # matrix repeat (and hit the Redis cache) across solves instead of
        # missing every time because point 0 used to be the moving driver.
        #
        # The PERSISTED route still describes what's left to drive from where
        # the driver actually is: `start_location_*` stays the driver's own
        # position (never the committed stop's), and the persisted totals are
        # the tail metrics PLUS the driver -> committed-stop leg, priced with
        # its own small 2-point matrix call below (the matrix-only call
        # `annotate_active_items` makes for its next-leg ETA; neither asks
        # Google) rather than folded into the tail matrix — folding it in
        # would put the moving driver point back into the tail's cache key
        # and defeat the anchor's whole point.
        committed, committed_point, is_anchored = self._resolve_anchor(driver_id, deliveries, pinned_by_delivery)
        driver_point, driver_source = self._resolve_start_point(driver_id)
        # Read with the start, before any provider call: the debounce measures
        # the driver's later moves against the position this solve started from
        # (route audit B21), not one that arrived while the matrix was fetched.
        last_driver_location = self._driver_location_snapshot(driver_id)
        # The stop the driver is driving to, as the bot marks it (▶️), even when
        # an admin's slot-0 pin keeps it from anchoring the solve: what a
        # locked route publishes too (`_apply_override_policy`).
        driving_to = committed if committed is not None and any(d.id == committed.id for d in deliveries) else None
        if is_anchored:
            start_point, start_source = committed_point, "committed_stop"
        else:
            committed = None
            start_point, start_source = driver_point, driver_source

        delivery_points = [self._delivery_point(d) for d in deliveries]
        all_points = [start_point] + delivery_points

        matrix, source = self.maps.get_distance_matrix(all_points, traffic=traffic)

        # Solve-local pins: the admin's override pins (when the set grew)
        # plus the committed stop at slot 0 — over its own pin, if the admin
        # pinned it elsewhere, as `hoist_committed` moves it on a locked route.
        # `_resolve_anchor` already refused the anchor when another stop holds
        # slot 0. The committed pin is DERIVED each solve and is never
        # persisted into route.pinned_stops (`admin_pins` released its own pin
        # from further down; a slot-0 pin on it is the admin's and stays).
        solving_pins: Dict[str, int] = dict(pinned_by_delivery)
        if committed is not None:
            solving_pins[str(committed.id)] = 0

        # Translate delivery-id pins into matrix indices (index 0 is the start).
        pinned_positions = {
            idx + 1: int(solving_pins[str(d.id)]) for idx, d in enumerate(deliveries) if str(d.id) in solving_pins
        }
        order = self._solve(matrix, pinned_positions)

        # `order` includes index 0 (start). Strip it; the rest are delivery indices in [1..N].
        route_indices = [i - 1 for i in order if i != 0]
        optimized_delivery_ids = [deliveries[i].id for i in route_indices]

        total_km, total_min = self._sum_route_metrics(matrix, order)

        # --- Stability gate (spec §4.4; owner decision D7, 2026-12-12) -------
        # The previous order is kept unless the fresh solve beats it by
        # `ROUTE_RESEQUENCE_MIN_GAIN_*`. On an unchanged set "the previous
        # order" is the published one; when stops joined, it is the published
        # one with each joiner at its cheapest slot (`_kept_path`), so a new
        # stop no longer reshuffles the stops the driver already knows unless
        # that saves real time.
        #
        # Both orders are costed on the SAME `matrix` snapshot (fetched once,
        # above); costing the previous order on an older, persisted snapshot
        # would let provider jitter leak into the comparison (the §10
        # two-snapshot bug, fixed in the insertion path by this plan's
        # Task 12). This runs BEFORE the driver->committed leg is priced and
        # added below, so that leg (a fixed cost independent of tail order)
        # never appears on one side of the comparison and not the other.
        #
        # Never gated:
        # - A human who explicitly asked for a fresh optimum right now — "Reset
        #   to optimal" (admin_dispatch_reset) / "Optimize routes" (manual).
        #   Without this, RouteEditService.reoptimize clears the manual-override
        #   lock but can silently re-publish the very sequence the admin just
        #   asked to discard: the lock clears, the button appears to do nothing.
        # - A pinned locked route that grew (`keep_override`): the pins are
        #   spliced back by the solve itself; the kept order knows nothing of
        #   them, so suppressing to it could move or drop an admin's pin
        #   (route-UX plan 2026-08-11 §4.4 pin safety invariant). Do not remove
        #   this guard without re-deriving that invariant.
        # - A first solve (nothing published yet, or every published stop left).
        if trigger not in EXPLICIT_REQUEST_TRIGGERS and not keep_override and prev_order_raw:
            idx_of = {d.id: i + 1 for i, d in enumerate(deliveries)}
            kept_path = self._kept_path(
                matrix,
                prev_order_raw,
                idx_of,
                committed.id if committed is not None else None,
            )
            id_at = {i: did for did, i in idx_of.items()}
            kept_ids = [id_at[i] for i in kept_path[1:]]
            kept_respects_pins = all(
                int(slot) < len(kept_ids) and kept_ids[int(slot)] == int(did) for did, slot in solving_pins.items()
            )
            if (
                kept_respects_pins
                and kept_ids != optimized_delivery_ids
                and self._keeps_order(matrix, kept_path, order, driver_id=driver_id)
            ):
                optimized_delivery_ids = kept_ids
                total_km, total_min = self._sum_route_metrics(matrix, kept_path)

        # Per-stop hops along the sequence actually published (after the
        # hysteresis gate may have kept the previous one), from the same matrix
        # as the totals.
        index_of = {d.id: i + 1 for i, d in enumerate(deliveries)}
        legs = self._path_legs(
            matrix,
            [0] + [index_of[did] for did in optimized_delivery_ids],
            [None] + [d.id for d in deliveries],
        )

        driver_leg_guessed = False
        if committed is not None:
            # The tail matrix above never contains the driver's live point
            # (that's the anchor's whole point — see the comment above), so
            # the persisted total is missing the leg the driver is actually
            # driving right now. Price it with one small, separate 2-point
            # call — the same matrix-only pattern `annotate_active_items`
            # uses for the next-leg ETA, never Google — and degrade to
            # tail-only metrics if it fails rather than raise: a missing leg
            # cost is better than a broken route.
            #
            # Index 0 of the tail matrix is the committed stop's own door, so
            # the tail's first hop is not a drive the driver makes. It is
            # replaced by the driver -> committed leg when that leg was priced
            # and the committed stop does lead the sequence; otherwise that
            # stop shows no leg rather than one measured from the wrong place.
            driver_leg: List[Dict[str, Any]] = []
            try:
                leg_matrix, leg_source = self.maps.get_distance_matrix([driver_point, committed_point], traffic=traffic)
                leg = leg_matrix[(0, 1)]
                total_km += leg.get("distance_km") or 0.0
                total_min += leg.get("duration_minutes") or 0.0
                # A straight-line guess still counts towards the totals (a
                # missing leg would understate them), so the route's figures
                # are then approximate as a whole (`fallback` below): the panel
                # marks every figure, this leg included, as an estimate.
                driver_leg_guessed = leg_source == STRAIGHT_LINE_SOURCE
                driver_leg = [
                    {
                        "delivery_id": committed.id,
                        "from_delivery_id": None,
                        "distance_km": leg.get("distance_km"),
                        "duration_minutes": leg.get("duration_minutes"),
                    }
                ]
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "route_optimize: driver->committed leg distance failed driver=%s: %s",
                    driver_id,
                    exc,
                )
            leads = bool(legs) and legs[0]["delivery_id"] == committed.id
            legs = (driver_leg if leads else []) + legs[1:]

        materiality = self.compute_materiality(
            prev_order=prev_order_raw,
            new_order=optimized_delivery_ids,
            deliveries=deliveries,
            trigger=trigger,
        )

        route = self._upsert_route(
            driver_id=driver_id,
            seen=seen,
            start_point=driver_point,
            optimized_delivery_ids=optimized_delivery_ids,
            total_km=total_km,
            total_min=total_min,
            keep_override=keep_override,
            pinned=pinned_by_delivery,
            extra={
                "matrix_source": source,
                "start_source": start_source,
                "trigger": trigger,
                "traffic": traffic,
                # Approximate when the matrix fell back to the straight line, or
                # when only the driver -> committed leg did (counted in the
                # totals above, so they are partly a guess too).
                "fallback": source == STRAIGHT_LINE_SOURCE or driver_leg_guessed,
                "committed_delivery_id": driving_to.id if driving_to is not None else None,
                "materiality": materiality,
                "last_driver_location": last_driver_location,
                "legs": legs,
            },
        )

        logger.info(
            "route_optimized driver=%s n=%d total_km=%.2f total_min=%.1f matrix=%s start=%s trigger=%s pins=%d",
            driver_id,
            len(optimized_delivery_ids),
            total_km,
            total_min,
            source,
            start_source,
            trigger,
            len(pinned_positions),
        )
        return route

    def _apply_override_policy(
        self,
        route: DeliveryRoute,
        deliveries: List[Delivery],
        seen: RouteVersion,
        keep_ids: Iterable[int] = (),
    ) -> Optional[DeliveryRoute]:
        """Decide what a locked (admin-ordered) route does about the current
        stops. `deliveries` are the routable ones (stops with coordinates).
        `keep_ids` are active stops that cannot be routed (no coordinates): an
        admin's save lists them, so they keep their slot, and their pin, in
        the order even though nothing can measure them.

        Returns the settled route, or None when the caller must re-solve: stops
        joined a route the admin pinned stops on (owner decision D4,
        2026-12-12: the unpinned stops are re-solved around the pins).

        Otherwise the admin's order stands and is never re-solved:
        - Stops that left are dropped; the rest keep their order.
        - Stops that joined are each inserted at their cheapest slot in that
          order (owner decision D5 = A, 2026-12-12), never ahead of the stop
          the driver is driving to. Until a measurement places them they stay
          unsequenced, so the next trigger tries again.
        - The stop the driver is driving to (`get_committed_stop`) moves to the
          front unless the admin pinned slot 0 (owner decision D3,
          `hoist_committed`), so the panel, the bot's next stop and the ETA
          engine all name the same current stop. That holds when it is itself
          the stop that joined.

        The sequence is then re-measured from where the route starts now
        (`measure_sequence`, owner decision D1 2026-12-12, reversing plan
        2026-08-11 §4.4's "no matrix call on override"). Without that the route
        kept the start point and totals of its last solve for the rest of the
        day. The matrix is fetched before any attribute of the row is written,
        so an autoflush cannot hold the row lock across the provider call.

        `committed_delivery_id` is refreshed too: a route anchored on a stop
        that then completes would otherwise keep naming it as "committed".

        Writes only after `_claim_route` finds nothing moved since `seen`, and
        does not commit: the caller stamps the materiality and commits once.
        """
        active_ids = {d.id for d in deliveries}
        keep = {int(did) for did in keep_ids}
        existing = [int(did) for did in (route.optimized_order or [])]
        surviving = [did for did in existing if did in active_ids or did in keep]
        added = sorted(active_ids - set(surviving))
        committed = self.get_committed_stop(route.delivery_person_id)
        committed_id = committed.id if committed is not None and committed.id in active_ids else None
        pins = self.admin_pins(route.pinned_stops, surviving, committed_id)
        if added and pins:
            return None

        if committed_id in added:
            # The stop he is driving to joined this route (a dispatch move or a
            # reassign with no slot). It leads (D3), so it is never a candidate
            # for a cheapest slot behind stops he is not driving to.
            added.remove(committed_id)
            surviving = surviving + [committed_id]
        order = self.hoist_committed(surviving, pins, committed_id)
        hoisted = order != surviving
        head_is_committed = committed_id is not None and bool(order) and order[0] == committed_id
        measurement = self.measure_sequence(
            route.delivery_person_id,
            [did for did in order if did not in keep],
            deliveries,
            insert=added,
            insert_from=1 if head_is_committed else 0,
        )
        if measurement is not None:
            order = self._restore_kept(order, measurement["order"], keep)

        route = self._claim_route(route.delivery_person_id, seen)
        route.optimized_order = order
        route.pinned_stops = self.clamp_pins(pins, order)
        self.apply_measurement(route, measurement)
        self._sync_committed_delivery_id(route, committed)
        logger.info(
            "route_override_settled driver=%s route=%s removed=%s added=%s hoisted=%s n=%d measured=%s",
            route.delivery_person_id,
            route.id,
            sorted(set(existing) - active_ids),
            added,
            hoisted,
            len(order),
            measurement is not None,
        )
        return route

    @staticmethod
    def hoist_committed(order: List[int], pinned: Optional[Dict[str, Any]], committed_id: Optional[int]) -> List[int]:
        """`order` with the stop the driver is driving to moved to the front
        (owner decision D3, 2026-12-12), unless the admin pinned a stop to
        slot 0. `pinned` describes `order` (slots as indexes into it).

        The rule the solver already follows on a route nobody locked (the
        committed stop is pinned at slot 0, `optimize_for_driver`), applied to
        a sequence an admin wrote: a locked route after each trigger
        (`_apply_override_policy`) and an admin's save
        (`RouteEditService.set_stop_order`). The other stops keep their order;
        a pin moves with its stop (`clamp_pins`).
        """
        order = [int(did) for did in order]
        if committed_id is None or committed_id not in order or order[0] == committed_id:
            return order
        if not RouteOptimizationService.committed_leads(pinned, committed_id):
            return order
        return [committed_id] + [did for did in order if did != committed_id]

    @classmethod
    def admin_pins(
        cls, pinned: Optional[Dict[str, Any]], order: Iterable[int], committed_id: Optional[int]
    ) -> Dict[str, int]:
        """A locked route's pins as every decision about it reads them: re-anchored to `order` (the stops the
        decision is about, in the route's order: `clamp_pins`, so a stop that left takes its pin with it) and
        without a pin the stop the driver is driving to has outgrown (`release_committed_pin`). The ONE pin set of
        the override policy, the re-solve around pins and a diversion offer."""
        return cls.release_committed_pin(cls.clamp_pins(pinned, [int(did) for did in order]), committed_id)

    @classmethod
    def release_committed_pin(cls, pinned: Optional[Dict[str, Any]], committed_id: Optional[int]) -> Dict[str, int]:
        """`pinned` without the pin of the stop the driver is driving to, when that stop leads (`committed_leads`)
        from a slot other than 0. The stop moves to the front (D3); kept, its pin would be re-anchored there and
        then read as an admin's slot-0 pin, so the next stop he set off to could never lead (review of batch 5). A
        slot-0 pin on it is the admin's own and stays."""
        pins = {str(did): int(slot) for did, slot in (pinned or {}).items()}
        key = str(committed_id)
        if committed_id is not None and pins.get(key, 0) != 0 and cls.committed_leads(pins, committed_id):
            del pins[key]
        return pins

    @staticmethod
    def committed_leads(pinned: Optional[Dict[str, Any]], committed_id: Optional[int]) -> bool:
        """Whether the stop the driver is driving to may lead the route: yes unless the admin pinned ANOTHER stop
        to slot 0 (owner decision D3). Its own pin elsewhere does not hold it back; it moves to the front with its
        pin. THE rule behind both `hoist_committed` (a sequence an admin wrote) and `_resolve_anchor` (a solve), so
        a locked route and a re-solved one never disagree about the head (route audit 2026-12-12, B9)."""
        if committed_id is None:
            return False
        return not any(int(slot) == 0 and str(did) != str(committed_id) for did, slot in (pinned or {}).items())

    @staticmethod
    def _restore_kept(order: List[int], measured: List[int], keep: Set[int]) -> List[int]:
        """`measured` (the routable stops in their measured order, joiners
        placed) with each kept, unroutable stop of `order` back at its own
        slot. A routable slot of `order` takes the next measured stop; measured
        stops left over (the joiners) follow at the end, in measured order."""
        if not keep:
            return list(measured)
        rest = iter(measured)
        merged = []
        for did in order:
            if did in keep:
                merged.append(did)
            else:
                nxt = next(rest, None)
                if nxt is not None:
                    merged.append(nxt)
        merged.extend(rest)
        return merged

    def _sync_committed_delivery_id(self, route: DeliveryRoute, committed: Optional[Delivery]) -> None:
        """Refresh `extra_data["committed_delivery_id"]` to the driver's
        CURRENT committed stop (`get_committed_stop`, read by the caller).
        Callers own the commit boundary — this only mutates `route.extra_data`
        in place (no-op, no write, if the value is already correct)."""
        current = committed.id if committed is not None else None
        extra = dict(route.extra_data or {})
        if extra.get("committed_delivery_id") != current:
            extra["committed_delivery_id"] = current
            route.extra_data = extra

    def compute_diversion_gain(
        self,
        driver_id: int,
        new_delivery_id: int,
        *,
        traffic: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Minutes saved by visiting `new_delivery_id` BEFORE the committed
        stop instead of after it (spec §7). None when the driver has no
        committed stop (no offer is ever made then — the optimizer just does
        the right thing silently), no usable coordinates exist, or the
        driver has never shared a location.

        Both options are costed on ONE matrix snapshot with THE solver
        (`_solve`, minutes objective) — the §10 two-snapshot and two-objective
        bugs must not be reintroduced here. Each option fixes only its head
        (the committed stop, or the new one), and the solver sequences the
        rest FROM that head (route audit B10: the rest used to be sequenced
        from the driver's position and the head spliced in afterwards).

        A locked route is costed the way it will really be driven (owner
        decision D12, 2026-12-12), see `_diversion_options`.

        "Is this driver anchored, and on what" comes from `_resolve_anchor`,
        the ONE definition shared with `optimize_for_driver` — never a second
        inline copy of the rule.
        """
        active = self._load_active_deliveries(driver_id)
        if not active:
            return None
        if self._location_status(driver_id) == "missing":
            return None

        new_delivery = Delivery.query.get(new_delivery_id)
        if new_delivery is None:
            return None
        self._geocode_missing_addresses([new_delivery] + active)

        new_point = self._delivery_point(new_delivery)
        if new_point is None:
            return None
        active = [d for d in active if self._delivery_point(d) is not None]

        # A locked route's pins, read as the re-plan after an Accept reads them
        # (`admin_pins` over the stops still on the route).
        route = self.current_route(driver_id)
        locked = route is not None and bool(route.manual_override)
        active_ids = {d.id for d in active}
        surviving = [
            int(did) for did in ((route.optimized_order or []) if route is not None else []) if int(did) in active_ids
        ]
        pinned = route.pinned_stops if locked else None
        committed, committed_point, is_anchored = self._resolve_anchor(
            driver_id, active, self.clamp_pins(pinned, surviving)
        )
        if not is_anchored:
            return None
        admin_pins = self.admin_pins(pinned, surviving, committed.id)

        person = DeliveryPerson.query.filter_by(user_id=driver_id).first()
        if person is None or person.current_location_lat is None or person.current_location_lng is None:
            return None
        origin = (person.current_location_lat, person.current_location_lng)

        tail = [d for d in active if d.id != committed.id]
        points = [origin, committed_point] + [self._delivery_point(d) for d in tail] + [new_point]
        matrix, _source = self.maps.get_distance_matrix(points, traffic=traffic)

        index_of = {committed.id: 1, **{d.id: i + 2 for i, d in enumerate(tail)}}
        committed_first, new_first = self._diversion_options(
            matrix,
            index_of=index_of,
            committed_id=committed.id,
            new_delivery_id=new_delivery.id,
            new_idx=len(points) - 1,
            published_order=surviving,
            locked=locked,
            admin_pins=admin_pins,
        )
        gain = self._sum_path_minutes(matrix, committed_first) - self._sum_path_minutes(matrix, new_first)
        return {
            "gain_minutes": gain,
            "committed_delivery_id": committed.id,
            "committed_order_number": (committed.order.order_number if committed.order else str(committed.order_id)),
        }

    def _diversion_options(
        self,
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        *,
        index_of: Dict[int, int],
        committed_id: int,
        new_delivery_id: int,
        new_idx: int,
        published_order: List[int],
        locked: bool,
        admin_pins: Dict[str, Any],
    ) -> Tuple[List[int], List[int]]:
        """The two paths a diversion offer compares, on `matrix` (index 0 = the
        driver, `index_of` = each active stop's index): the committed stop
        first, or the new stop first. Each is the route the driver will really
        be given: after he accepts, and after he then sets off to the new stop.
        `published_order`: the route's stored order, over the active stops.

        - A route nobody locked is re-planned when the new stop joins
          (`optimize_for_driver`, trigger "accept"): the stability gate (owner
          decision D7) keeps the published order with the joined stops at
          their cheapest slots (`_kept_path`) unless a solve with the committed
          stop at slot 0 beats it by `_keeps_order`'s threshold. That is
          "committed first". When he then sets off to the new stop, it leads,
          which the published order does not satisfy, so that re-plan is a
          fresh solve with the new stop at slot 0.
        - A locked route (owner decision D12, 2026-12-12) is re-planned once
          when the new stop joins: around the admin's pins (D4; `admin_pins`,
          read the same way), or, without pins, in the admin's order with the
          joined stops at their cheapest slots after the committed one (D5,
          `_apply_override_policy`). That is "committed first". When the driver
          then sets off to the new stop, it is not re-solved: the new stop
          moves to the front (D3, `hoist_committed`), unless the admin pinned
          another stop first, in which case the route stays as it is and the
          offer saves nothing.
        """
        committed_idx = index_of[committed_id]
        if not locked:
            committed_first = self._solve(matrix, {committed_idx: 0})
            if published_order:
                kept = self._kept_path(matrix, published_order, {**index_of, new_delivery_id: new_idx}, committed_id)
                # Weighed from the committed stop, as the re-plan weighs it (it
                # is anchored there: index 0 is that door); the leg to it is
                # the same in both, but it would dilute the ratio threshold.
                if kept[1:2] == [committed_idx] and self._keeps_order(matrix, kept[1:], committed_first[1:]):
                    committed_first = kept
            return committed_first, self._solve(matrix, {new_idx: 0})

        if admin_pins:
            pins = {index_of[int(did)]: int(slot) for did, slot in admin_pins.items() if int(did) in index_of}
            committed_first = self._solve(matrix, {**pins, committed_idx: 0})
        else:
            order = list(published_order)
            if committed_id not in order:
                order.append(committed_id)  # it joined the locked route; it leads all the same (D3)
            order = self.hoist_committed(order, {}, committed_id)
            path = [0] + [index_of[did] for did in order]
            for joined in sorted(set(index_of) - set(order)):
                path = self._cheapest_insertion(matrix, path, index_of[joined], first_slot=1)
            committed_first = self._cheapest_insertion(matrix, path, new_idx, first_slot=1)

        # The pins the route keeps after the Accept (`_upsert_route` re-anchors
        # them to its new order), as the override policy reads them once the
        # new stop is the one he is driving to.
        kept = {str(index_of[int(did)]): int(slot) for did, slot in admin_pins.items() if int(did) in index_of}
        after = self.admin_pins(kept, committed_first[1:], new_idx)
        if not self.committed_leads(after, new_idx):
            return committed_first, committed_first
        return committed_first, [0, new_idx] + [i for i in committed_first[1:] if i != new_idx]

    # ----- internal helpers -------------------------------------------------

    def _load_active_deliveries(self, driver_id: int) -> List[Delivery]:
        return (
            Delivery.query.filter(
                Delivery.delivery_person_id == driver_id,
                Delivery.status.in_(ACTIVE_DELIVERY_STATUSES),
            )
            .order_by(Delivery.id.asc())
            .all()
        )

    def current_route(
        self, driver_id: int, *, now: Optional[datetime] = None, lock: bool = False
    ) -> Optional[DeliveryRoute]:
        """Today's route row for this driver, newest first. Public: the dispatch
        read/write services need the same row this service upserts into.

        `now` is the instant "today" is read at (default: the wall clock); the
        ETA engine passes the one it plans for.

        `lock`: for a writer. The row is locked FOR UPDATE and re-read
        (`populate_existing`), so the write starts from what is committed now,
        never from a copy the session read before another writer committed (see
        the class docstring)."""
        today_start = _driver_day_start_utc(now)
        query = DeliveryRoute.query.filter(
            DeliveryRoute.delivery_person_id == driver_id,
            DeliveryRoute.route_date >= today_start,
        ).order_by(DeliveryRoute.created_at.desc())
        if lock:
            query = query.with_for_update().populate_existing()
        return query.first()

    @staticmethod
    def lock_routes(driver_ids: Iterable[Optional[int]], *, now: Optional[datetime] = None) -> None:
        """Lock today's route rows of several drivers, in ascending driver id, FOR UPDATE.

        THE order of a transaction that writes more than one route row (an
        assignment: the losing and the gaining driver; a pin move: every driver
        holding one of the address's stops). Taken once, before the first of
        them, so two such transactions queue instead of each holding one row and
        waiting for the other's (40P01). The writes that follow re-request rows
        the transaction already holds (`current_route(lock=True)`)."""
        ids = sorted({int(driver_id) for driver_id in driver_ids if driver_id is not None})
        if len(ids) < 2:
            return
        (
            DeliveryRoute.query.filter(
                DeliveryRoute.delivery_person_id.in_(ids),
                DeliveryRoute.route_date >= _driver_day_start_utc(now),
            )
            .order_by(DeliveryRoute.delivery_person_id, DeliveryRoute.id)
            .with_for_update()
            .all()
        )

    def active_delivery_ids(self, driver_id: int) -> Set[int]:
        """Ids of the driver's active deliveries (the set `active_deliveries` returns), read fresh."""
        return {
            int(row[0])
            for row in db.session.query(Delivery.id).filter(
                Delivery.delivery_person_id == driver_id,
                Delivery.status.in_(ACTIVE_DELIVERY_STATUSES),
            )
        }

    def active_deliveries(self, driver_id: int) -> List[Delivery]:
        """The driver's active delivery set — public.

        RouteEditService's staleness guard MUST use the same definition of
        "active" this service optimises over. A second, divergent copy of that
        filter is a correctness bug waiting to happen, so it is exposed rather
        than reimplemented.
        """
        return self._load_active_deliveries(driver_id)

    def get_committed_stop(self, driver_id: int, *, now: Optional[datetime] = None) -> Optional[Delivery]:
        """The driver's committed stop (spec 2026-08-11 §4.1), or None.

        Among active deliveries whose status is IN_TRANSIT or ARRIVED, the one
        whose most recent transition INTO its current status is latest by
        DeliveryStatusHistory.changed_at. Defined by recency of STARTING, not
        by optimized_order position — that is what lets a driver start any
        stop (free start order, §6.4) without an IN_TRANSIT→ASSIGNED edge.

        Bounded by COMMITTED_STOP_MAX_AGE_HOURS: a delivery whose most recent
        transition into its current status is older than that no longer
        counts as committed — it is still active and still gets routed, it
        just stops anchoring the route (a delivery that never completes must
        not pin itself to position 0 forever). Applied identically in the
        primary path and the defensive fallback below so the two never
        disagree.

        `now` is the instant the age bound counts back from (default: the wall
        clock); the ETA engine passes the one it plans for.
        """
        max_age_hours = current_app.config.get("COMMITTED_STOP_MAX_AGE_HOURS", 12)
        reference = _ensure_aware(now) if now is not None else datetime.now(timezone.utc)
        threshold = reference - timedelta(hours=max_age_hours)

        row = (
            db.session.query(
                DeliveryStatusHistory.delivery_id,
                func.max(DeliveryStatusHistory.changed_at).label("committed_at"),
            )
            .join(Delivery, Delivery.id == DeliveryStatusHistory.delivery_id)
            .filter(
                Delivery.delivery_person_id == driver_id,
                Delivery.status.in_(COMMITTED_STATUSES),
                DeliveryStatusHistory.new_status == Delivery.status,
                DeliveryStatusHistory.changed_at >= threshold,
            )
            .group_by(DeliveryStatusHistory.delivery_id)
            .order_by(
                func.max(DeliveryStatusHistory.changed_at).desc(),
                # Deterministic tiebreak on an exact-timestamp collision. The
                # grouped column itself, so it stays legal under Postgres's
                # strict GROUP BY (no non-aggregated, non-grouped column).
                DeliveryStatusHistory.delivery_id.desc(),
            )
            .first()
        )
        if row is not None:
            return Delivery.query.get(row.delivery_id)
        # Defensive fallback: an IN_TRANSIT/ARRIVED delivery with NO matching
        # history row at all (created/transitioned outside the status
        # services). `updated_at` is only a trustworthy proxy for "when did
        # this transition happen" in that no-history case; a delivery that
        # DOES have a matching history row must be judged by that row alone
        # (already done above) — never re-admitted here, since `updated_at`
        # bumps on unrelated field writes (e.g. GPS pings) and would make a
        # month-stale delivery look fresh again. Hence the NOT EXISTS guard.
        history_exists_for_current_status = DeliveryStatusHistory.query.filter(
            DeliveryStatusHistory.delivery_id == Delivery.id,
            DeliveryStatusHistory.new_status == Delivery.status,
        ).exists()
        return (
            Delivery.query.filter(
                Delivery.delivery_person_id == driver_id,
                Delivery.status.in_(COMMITTED_STATUSES),
                Delivery.updated_at >= threshold,
                ~history_exists_for_current_status,
            )
            .order_by(Delivery.updated_at.desc(), Delivery.id.desc())
            .first()
        )

    def _resolve_anchor(
        self, driver_id: int, deliveries: List[Delivery], admin_pins: Optional[Dict[str, Any]] = None
    ) -> Tuple[Optional[Delivery], Optional[Point], bool]:
        """The anchor rule's ONE definition (spec §4.2; extracted 2026-08-12
        review fix). `optimize_for_driver` and `compute_diversion_gain` both
        derive "is this route anchored, and on what" from this single call —
        never from an inline copy of the expression. A second copy was
        exactly the drift this plan exists to prevent: if §4.2 ever grows a
        condition applied to only one copy, a diversion offer could end up
        measured from GPS while the solve anchors on the committed stop,
        silently reintroducing the U-turn suggestion this whole plan exists
        to prevent.

        Returns `(committed, committed_point, is_anchored)`. `committed`/
        `committed_point` may be non-None even when `is_anchored` is False
        (a committed stop exists but isn't a member of `deliveries`) —
        callers must gate on `is_anchored`, never on `committed is not None`
        alone.

        `admin_pins`: the pins of a locked route the caller solves around. A
        stop the admin pinned to slot 0 that is not the committed one leads
        instead (`committed_leads`), so the route is not anchored: the solve
        starts from the driver, not from a door he is not driving to first,
        and no driver->committed leg is added on top (route audit B9: 35 km
        published for a 15.8 km route). Decided here, before any matrix is
        fetched, so the start, the totals and `committed_delivery_id` (None)
        all follow from it.
        """
        committed = self.get_committed_stop(driver_id)
        committed_point = self._delivery_point(committed) if committed is not None else None
        is_anchored = (
            committed is not None
            and committed_point is not None
            and any(d.id == committed.id for d in deliveries)
            and self.committed_leads(admin_pins, committed.id)
        )
        return committed, committed_point, is_anchored

    def _should_debounce_location_trigger(self, driver_id: int) -> bool:
        """Skip a location_update re-solve when the last solve is fresh OR the
        driver barely moved since it (spec §4.5). Applies ONLY to
        trigger='location_update' — status transitions move the anchor and
        must always solve. State lives in the route row; no Redis needed.

        "Last solve" is the last MEASUREMENT (`metrics_measured_at`): a locked
        route is re-measured without being re-solved, and its figures are just
        as fresh. `last_optimized_at` is the fallback for rows written before
        that field existed. Figures already flagged stale are never debounced:
        the ping is then the cheapest chance to correct them.

        A driver who barely moved is still not debounced when the route's
        start has moved: the start is the ETA plan's leg start
        (`_resolve_start_point`), which can change with time alone — a fresh
        position becomes the start once it is newer than the depot departure
        (load + loading allowance), so a driver waiting at a petrol station
        after loading would otherwise keep a depot start while the customer
        ETA already starts from him."""
        route = self.current_route(driver_id)
        if route is None:
            return False
        extra = route.extra_data or {}
        if extra.get("metrics_stale"):
            return False
        last_at_raw = extra.get("metrics_measured_at") or extra.get("last_optimized_at")
        if last_at_raw:
            try:
                last_at = _ensure_aware(datetime.fromisoformat(last_at_raw))
                window = int(current_app.config.get("ROUTE_OPTIMIZE_DEBOUNCE_SECONDS", 60))
                if (datetime.now(timezone.utc) - last_at).total_seconds() < window:
                    return True
            except (TypeError, ValueError):
                pass
        last_loc = extra.get("last_driver_location")
        person = DeliveryPerson.query.filter_by(user_id=driver_id).first()
        if last_loc and person and person.current_location_lat is not None and person.current_location_lng is not None:
            from business_app.utils.helpers import calculate_distance

            moved_m = (
                calculate_distance(
                    float(last_loc[0]),
                    float(last_loc[1]),
                    person.current_location_lat,
                    person.current_location_lng,
                )
                * 1000.0
            )
            min_move = float(current_app.config.get("ROUTE_OPTIMIZE_MIN_MOVE_METERS", 150))
            if moved_m < min_move and not self._start_moved(route, min_move):
                return True
        return False

    def _start_moved(self, route: DeliveryRoute, min_move_m: float) -> bool:
        """The start the rule gives now is `min_move_m` or more from the start
        the route was last measured from. DB reads only: no matrix call."""
        from business_app.utils.helpers import calculate_distance

        if route.start_location_lat is None or route.start_location_lng is None:
            return True
        point, _ = self._resolve_start_point(route.delivery_person_id)
        moved_km = calculate_distance(route.start_location_lat, route.start_location_lng, point[0], point[1])
        return moved_km * 1000.0 >= min_move_m

    @staticmethod
    def _first_unstarted(order_ids: List[int], status_by_id: Dict[int, Any]) -> Optional[int]:
        """First id in `order_ids` whose CURRENT status is unstarted.
        Ids absent from `status_by_id` (completed / cancelled / unassigned)
        are skipped — they can never be 'the next stop'."""
        for did in order_ids:
            if status_by_id.get(int(did)) in UNSTARTED_STATUSES:
                return int(did)
        return None

    def compute_materiality(
        self,
        *,
        prev_order: List[int],
        new_order: List[int],
        deliveries: List[Delivery],
        trigger: str,
    ) -> Dict[str, Any]:
        """The published materiality verdict (spec §5.1). Persisted to
        DeliveryRoute.extra_data['materiality'] — the ONLY representation;
        the Celery gate, the webhook and the bot read it, never re-derive it."""
        status_by_id = {d.id: d.status for d in deliveries}
        prev_ids = [int(x) for x in (prev_order or [])]
        new_ids = [int(x) for x in (new_order or [])]
        return {
            "head_changed": self._first_unstarted(prev_ids, status_by_id)
            != self._first_unstarted(new_ids, status_by_id),
            "set_changed": set(prev_ids) != set(new_ids),
            "sequence_changed": prev_ids != new_ids,
            "driver_initiated": trigger in DRIVER_INITIATED_TRIGGERS,
            "announced": trigger in ANNOUNCED_TRIGGERS,
            "trigger": trigger,
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }

    def _stamp_materiality(
        self,
        route: DeliveryRoute,
        *,
        prev_order: List[int],
        deliveries: List[Delivery],
        trigger: str,
    ) -> None:
        """Merge a fresh materiality verdict into an already-settled route
        (the manual-override early-return paths, which bypass _upsert_route).
        Does not commit."""
        merged = dict(route.extra_data or {})
        merged["materiality"] = self.compute_materiality(
            prev_order=prev_order,
            new_order=[int(x) for x in (route.optimized_order or [])],
            deliveries=deliveries,
            trigger=trigger,
        )
        route.extra_data = merged

    def delivery_point(self, delivery: Delivery) -> Optional[Point]:
        """A delivery's destination coordinates, or None — public for the same
        reason as `active_deliveries`."""
        return self._delivery_point(delivery)

    @staticmethod
    def clamp_pins(pinned: Optional[Dict[str, Any]], ordered_ids: List[int]) -> Dict[str, int]:
        """Drop pins whose delivery left the route, then re-anchor each
        surviving pin to its actual 0-based index within `ordered_ids`.

        Pin values are a literal position within `optimized_order` (Task 1's
        contract), so after a shrink the correct new value is wherever that
        delivery actually landed in the shrunk sequence — NOT a rank among
        the other surviving pins. Without this, a pin recorded at slot 2 on
        a 3-stop route would point past the end of a 2-stop one, and
        the solver would clamp it to "last" — silently promoting a
        mid-route pin to the final stop.
        """
        if not pinned:
            return {}
        alive = {str(did) for did in ordered_ids}
        index_of = {str(did): idx for idx, did in enumerate(ordered_ids)}
        return {k: index_of[str(k)] for k in pinned if str(k) in alive}

    @staticmethod
    def exit_replan_trigger(status: DeliveryStatus, *, by_driver: bool) -> str:
        """The re-plan label when a stop leaves a route by its status (Delivered,
        Failed, a cancel): `delivery` / `failed` for the driver's own tap, which
        `DRIVER_INITIATED_TRIGGERS` counts as his, and `admin_<status>` for
        anyone else's. A label for logs and the push only; every re-plan runs
        the same way."""
        if by_driver:
            return "delivery" if status is DeliveryStatus.DELIVERED else status.value
        return f"admin_{status.value}"

    # ----- route membership bookkeeping -------------------------------------
    #
    # `optimized_order` is a plain JSON id list: no foreign key, no trigger,
    # nothing that notices when the delivery it names changes hands. Keeping it
    # truthful is therefore a deliberate act, and it used to be performed by
    # exactly one of the ten-odd code paths that can change ownership — the
    # dispatch map's own move button. Everything else (the admin reassign
    # modal, a bulk action, a driver claiming in the staff bot, an auto-assign
    # retry) moved the delivery and left the id behind.
    #
    # These two methods are that act, expressed once. `DeliveryAssignmentService`
    # and `StaffService` — the SSOTs for gaining and losing a delivery — call
    # them, so the bookkeeping now happens wherever ownership changes rather
    # than wherever someone remembered. Neither commits: the caller owns the
    # transaction, and an assignment plus its route edit must land together or
    # not at all.

    @classmethod
    def drop_from_route(
        cls, driver_id: Optional[int], delivery_id: int, *, replan: Optional[str], name_stop: bool = False
    ) -> bool:
        """Take a delivery off `driver_id`'s current route. True if it moved.

        A driver with no route row today has no sequence to correct; the
        re-plan builds one from the stops he has left.

        `replan` is the trigger label of the re-plan this queues for after the
        commit (`route_replan_dispatch`): the stops that are left are re-solved,
        or on a locked route re-measured in the admin's order. Required, so a
        new caller has to decide; None for a caller that refreshes the route
        itself (an order cancel's silent card refresh re-measures it) or whose
        stop was no longer on the live route.

        `name_stop`: someone other than the driver took the stop off (an
        admin's Delivered / Failed / Returned); the re-plan's card push names
        it (`route_replan_dispatch`). Needs `replan`.
        """
        if driver_id is None:
            return False
        if replan is not None:
            queue_route_replan(driver_id, replan, left_delivery_id=delivery_id if name_stop else None)
        route = cls().current_route(driver_id, lock=True)
        if route is None:
            return False
        return cls._narrow_route(route, [did for did in (route.optimized_order or []) if did != delivery_id])

    @classmethod
    def _narrow_route(cls, route: DeliveryRoute, surviving: List[int]) -> bool:
        """Cut `route`'s sequence down to `surviving` (a subset of it, in its
        order). True if anything left. Does not commit."""
        if len(surviving) == len(route.optimized_order or []):
            return False
        route.optimized_order = surviving
        # A pin is an instruction about a stop this driver no longer has;
        # leaving it re-anchors it onto whatever later occupies that slot.
        route.pinned_stops = cls.clamp_pins(route.pinned_stops, surviving)
        cls.mark_metrics_stale(route)
        return True

    def _prune_departed(self, driver_id: int, active_ids: Set[int]) -> None:
        """A re-plan that cannot run (no location yet, no stop with
        coordinates) still takes the stops that left off the route, and flags
        its figures stale, and commits. The Orders page and the bulk actions
        only queue a re-plan when a stop leaves (THE lock order keeps them off
        the route row), so without this the route kept naming the finished
        stop with figures that read as current.

        Decided on the row locked and the active set read again under that
        lock, never on `active_ids` alone: a stop that joined since the caller
        read it is not pruned. `active_ids` only spares the lock when nothing
        listed has left."""
        route = self.current_route(driver_id)
        if route is None or all(int(did) in active_ids for did in (route.optimized_order or [])):
            return
        route = self.current_route(driver_id, lock=True)
        live = self.active_delivery_ids(driver_id)
        self._narrow_route(route, [int(did) for did in (route.optimized_order or []) if int(did) in live])
        db.session.commit()  # also ends the row lock when nothing left

    @classmethod
    def splice_into_route(
        cls, driver_id: int, delivery_id: int, position: Optional[int] = None, *, replan: str
    ) -> bool:
        """Put a delivery onto `driver_id`'s route. True if the stored sequence changed.

        Without a `position` the stop is NOT written into the sequence (owner
        decision D4, 2026-12-12): it stays unsequenced until the re-plan queued
        here places it. Readers already list an unsequenced stop after the
        sequenced ones (`DispatchService.sequence_active_stops`, the bot's
        `annotate_active_items`). Appending it used to make the next solve see
        an unchanged set, so a locked route never placed it and the location
        debounce could hold it back. The route's figures no longer cover every
        stop, so they are flagged stale either way.

        With a `position` (a stop dropped at a slot on the dispatch map) the
        admin has placed it, and that slot is written.
        """
        queue_route_replan(driver_id, replan)
        route = cls().current_route(driver_id, lock=True)
        if route is None:
            return False
        cls.mark_metrics_stale(route)
        if position is None:
            return False
        sequence = [did for did in (route.optimized_order or []) if did != delivery_id]
        index = max(0, min(int(position), len(sequence)))
        sequence.insert(index, delivery_id)
        if sequence == list(route.optimized_order or []):
            return False
        route.optimized_order = sequence
        route.pinned_stops = cls.clamp_pins(route.pinned_stops, sequence)
        return True

    # ----- measuring a fixed sequence ---------------------------------------

    def measure_sequence(
        self,
        driver_id: int,
        ordered_delivery_ids: List[int],
        deliveries: List[Delivery],
        *,
        insert: List[int] = (),
        insert_from: int = 0,
        traffic: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Distance and time of driving `ordered_delivery_ids`, in that order,
        from where the route starts now (`_resolve_start_point`). Never
        re-sequences; never writes.

        The one measurement of a sequence somebody else decided: a locked
        route after each trigger (`_apply_override_policy`) and an admin's
        save (`RouteEditService.set_stop_order`). It prices the path the
        solver's own totals price — `[driver] + stops`, travel plus the flat
        per-stop service time (`_sum_route_metrics`) — from the same start
        rule (`_resolve_start_point`), so a measured route and a solved one
        mean the same thing by "122 km · 221 min".

        `insert`: stops that joined a locked route. Each is placed at its
        cheapest slot in the order (`_cheapest_insertion`, travel only, on the
        same matrix), never before slot `insert_from`; the others keep their
        order. The result's `order` is the measured sequence.

        Stops without coordinates are skipped, exactly as the solver and the
        geometry endpoint skip them, and are absent from `order`. Returns None
        when nothing can be measured (no measurable stop, provider error): the
        caller then keeps the previous figures and flags them stale
        (`apply_measurement`).
        """
        by_id = {d.id: d for d in deliveries}

        def located(ids):
            found = []
            for raw_id in ids:
                delivery = by_id.get(int(raw_id))
                point = self._delivery_point(delivery) if delivery is not None else None
                if point is not None:
                    found.append((delivery.id, point))
            return found

        stops = located(ordered_delivery_ids)
        joining = located(insert)
        points = [point for _, point in stops + joining]
        if not points:
            return None
        try:
            start_point, start_source = self._resolve_start_point(driver_id)
            driver_location = self._driver_location_snapshot(driver_id)
            matrix, source = self.maps.get_distance_matrix([start_point] + points, traffic=traffic)
            path = list(range(len(stops) + 1))
            for node in range(len(stops) + 1, len(points) + 1):
                path = self._cheapest_insertion(matrix, path, node, first_slot=insert_from)
            id_at = [None] + [did for did, _ in stops + joining]
            km, minutes = self._sum_route_metrics(matrix, path)
            legs = self._path_legs(matrix, path, id_at)
        except Exception as exc:  # noqa: BLE001
            logger.warning("route_measure_failed driver=%s n=%d: %s", driver_id, len(points), exc)
            return None
        return {
            "order": [id_at[node] for node in path[1:]],
            "start_point": start_point,
            "km": km,
            "minutes": minutes,
            "extra": {
                "matrix_source": source,
                "fallback": source == STRAIGHT_LINE_SOURCE,
                "start_source": start_source,
                "last_driver_location": driver_location,
                "legs": legs,
            },
        }

    def _kept_path(
        self,
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        previous: List[int],
        index_of: Dict[int, int],
        committed_id: Optional[int],
    ) -> List[int]:
        """The path that keeps the published order (owner decision D7): the
        stops of `previous` in their order, each stop of `index_of` not in it
        at its cheapest slot, in id order (as a locked route takes joiners,
        D5). The stop the driver is driving to, when it is one of the joiners,
        leads (D3) and is never passed by another joiner. `index_of` maps every
        stop being placed to its matrix index (0 = the start).

        The one definition of "the order we would keep", shared by the
        re-plan's gate (`_optimize_once`) and the diversion offer's
        committed-first option (`_diversion_options`), which models it.
        """
        order = [did for did in previous if did in index_of]
        joined = sorted(set(index_of) - set(order))
        if committed_id is not None and committed_id in joined:
            joined.remove(committed_id)
            order = [committed_id] + order
        first_slot = 1 if committed_id is not None and order and order[0] == committed_id else 0
        path = [0] + [index_of[did] for did in order]
        for did in joined:
            path = self._cheapest_insertion(matrix, path, index_of[did], first_slot=first_slot)
        return path

    def _keeps_order(
        self,
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        kept_path: List[int],
        fresh_path: List[int],
        *,
        driver_id: Optional[int] = None,
    ) -> bool:
        """THE stability threshold: True when the fresh solve does not beat the
        kept order by both `ROUTE_RESEQUENCE_MIN_GAIN_MINUTES` and
        `ROUTE_RESEQUENCE_MIN_GAIN_RATIO`. Travel only on both sides (see
        `_sum_route_metrics`): the flat per-stop service time would otherwise
        silently retune the threshold."""
        kept_min = self._sum_path_minutes(matrix, kept_path)
        gain = kept_min - self._sum_path_minutes(matrix, fresh_path)
        min_gain = float(current_app.config["ROUTE_RESEQUENCE_MIN_GAIN_MINUTES"])
        min_ratio = float(current_app.config["ROUTE_RESEQUENCE_MIN_GAIN_RATIO"])
        keep = gain < min_gain or (kept_min > 0 and (gain / kept_min) < min_ratio)
        if keep and driver_id is not None:
            logger.info(
                "route_resequence_suppressed driver=%s gain_min=%.2f prev_min=%.1f",
                driver_id,
                gain,
                kept_min,
            )
        return keep

    @staticmethod
    def _cheapest_insertion(
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        path: List[int],
        node: int,
        *,
        first_slot: int = 0,
        weight: str = "duration_minutes",
    ) -> List[int]:
        """`path` (start at index 0) with `node` inserted where it adds the
        least travel, at delivery slot `first_slot` or later. Ties go to the
        earliest slot. Travel only, like every sequencing decision: the flat
        per-stop service time is the same wherever the stop goes."""
        best_pos, best_cost = len(path), None
        for pos in range(max(1, first_slot + 1), len(path) + 1):
            before = path[pos - 1]
            cost = matrix[(before, node)][weight]
            if pos < len(path):
                after = path[pos]
                cost += matrix[(node, after)][weight] - matrix[(before, after)][weight]
            if best_cost is None or cost < best_cost - 1e-9:
                best_pos, best_cost = pos, cost
        return path[:best_pos] + [node] + path[best_pos:]

    @staticmethod
    def _path_legs(
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        path: List[int],
        delivery_id_at: List[Optional[int]],
    ) -> List[Dict[str, Any]]:
        """One entry per hop of `path`, naming the delivery it ARRIVES at and
        the one it leaves (`from_delivery_id`, None for the route's start).

        `delivery_id_at[i]` is the delivery at matrix index `i` (None for the
        start). Travel only, as measured by the same matrix as the totals: the
        totals are these hops plus the flat per-stop service time. Each leg
        carries both ends, so a reader never pairs legs with stops by
        position — a stop without coordinates is simply absent — and the
        dispatch panel can tell whether a draft order still has this hop.
        """
        return [
            {
                "delivery_id": delivery_id_at[path[k + 1]],
                "from_delivery_id": delivery_id_at[path[k]],
                "distance_km": matrix[(path[k], path[k + 1])]["distance_km"],
                "duration_minutes": matrix[(path[k], path[k + 1])]["duration_minutes"],
            }
            for k in range(len(path) - 1)
        ]

    def remeasure_current_route(self, driver_id: int) -> Optional[DeliveryRoute]:
        """Re-measure today's route exactly as it is sequenced, and commit.

        For a path that changed the route's stops without asking for a re-solve
        (an order cancel drops its stop and only redraws the card, owner
        2026-10-22): the figures follow the stops that are left, the order is
        never touched. No route row, or nothing left on it: nothing to measure.
        Starts over if the route or its stops move while it measures.
        """
        self.last_skip_reason = None
        return self._retry_on_route_moved(driver_id, "remeasure", lambda: self._remeasure_once(driver_id))

    def _remeasure_once(self, driver_id: int) -> Optional[DeliveryRoute]:
        """One attempt of `remeasure_current_route`."""
        route = self.current_route(driver_id)
        if route is None or not route.optimized_order:
            return route
        order = [int(did) for did in route.optimized_order]
        deliveries = self._load_active_deliveries(driver_id)
        seen = RouteVersion.of(route, (d.id for d in deliveries))
        measurement = self.measure_sequence(driver_id, order, deliveries)
        route = self._claim_route(driver_id, seen)
        self.apply_measurement(route, measurement)
        # A routable stop that joined and is not sequenced yet (D4) is not in
        # these figures: they stay flagged until the re-plan places it.
        if any(d.id not in order and self._delivery_point(d) is not None for d in deliveries):
            self.mark_metrics_stale(route)
        db.session.commit()
        return route

    def apply_measurement(self, route: DeliveryRoute, measurement: Optional[Dict[str, Any]]) -> None:
        """Write a `measure_sequence` result onto `route`, or — when there is
        none — keep the previous figures and flag them stale. The start point
        and the totals only ever change together. Does not commit."""
        if measurement is None:
            self.mark_metrics_stale(route)
            return
        self._write_metrics(
            route,
            start_point=measurement["start_point"],
            km=measurement["km"],
            minutes=measurement["minutes"],
            extra=measurement["extra"],
        )

    @staticmethod
    def _write_metrics(
        route: DeliveryRoute,
        *,
        start_point: Point,
        km: float,
        minutes: float,
        extra: Dict[str, Any],
    ) -> None:
        """THE writer of a route's measured figures: start point, totals, the
        per-stop `legs`, and the `extra_data` that qualifies them. A solve (`_upsert_route`) and a
        re-measure (`apply_measurement`) both land here, so every fresh
        measurement clears `metrics_stale` and stamps `metrics_measured_at` —
        the instant the totals were measured from, which the location debounce
        reads.
        """
        route.start_location_lat = start_point[0]
        route.start_location_lng = start_point[1]
        route.total_distance_km = km
        route.estimated_duration_minutes = int(round(minutes))
        merged = dict(route.extra_data or {})
        merged.update(extra)
        merged["metrics_stale"] = False
        merged["metrics_measured_at"] = datetime.now(timezone.utc).isoformat()
        route.extra_data = merged

    @staticmethod
    def _driver_location_snapshot(driver_id: int) -> Optional[List[float]]:
        """The driver's position on record as `[lat, lng]`, or None — what the
        location debounce measures movement against (`last_driver_location`)."""
        person = DeliveryPerson.query.filter_by(user_id=driver_id).first()
        if person is None or person.current_location_lat is None or person.current_location_lng is None:
            return None
        return [person.current_location_lat, person.current_location_lng]

    @staticmethod
    def mark_metrics_stale(route: DeliveryRoute) -> None:
        """A stop moving on or off a route invalidates its distance/duration
        figures without a full re-solve.

        Deliberately no external matrix call: an assignment must not depend on
        the routing provider being up. The dispatch panel reads
        `extra_data.metrics_stale` and qualifies the number instead of showing
        it as confidently current.
        """
        extra = dict(route.extra_data or {})
        # Counted, never reset (a measurement merges into `extra_data`): a slow
        # writer that read the route before this flag compares the count under
        # the row lock (`RouteVersion`) and starts over.
        extra["stale_seq"] = int(extra.get("stale_seq") or 0) + 1
        extra["metrics_stale"] = True
        route.extra_data = extra

    def _delivery_point(self, delivery: Delivery) -> Optional[Point]:
        order = delivery.order
        if order is None:
            return None
        addr = order.delivery_address
        if addr is None or addr.latitude is None or addr.longitude is None:
            return None
        return (addr.latitude, addr.longitude)

    def _geocode_missing_addresses(self, deliveries: List[Delivery]) -> None:
        """Fill in lat/lng on UserAddress rows that lack them. Best-effort.

        Every geocoder call is made before any row is written (route audit
        B13): a written address would autoflush at the next query and hold its
        row lock across the remaining provider calls. The write then fills only
        an address that still has no coordinates, so a pin an admin set in the
        meantime is never overwritten by a guess."""
        missing: Dict[int, Tuple[str, str]] = {}
        for d in deliveries:
            order = d.order
            addr = order.delivery_address if order is not None else None
            if addr is None or (addr.latitude is not None and addr.longitude is not None):
                continue
            missing[addr.id] = (addr.full_address or addr.street_address or "", addr.city or "Tashkent")
        if not missing:
            return
        found: Dict[int, Tuple[float, float]] = {}
        for address_id, (address, city) in missing.items():
            try:
                geocoded = self.maps.geocode_address(address=address, city=city)
            except (ExternalServiceError, Exception) as exc:  # noqa: BLE001
                logger.warning("geocode failed for address_id=%s: %s", address_id, exc)
                continue
            lat, lng = geocoded.get("latitude"), geocoded.get("longitude")
            if lat is not None and lng is not None:
                found[address_id] = (lat, lng)
        from business_app.models.user import UserAddress

        try:
            for address_id, (lat, lng) in found.items():
                UserAddress.query.filter(
                    UserAddress.id == address_id,
                    or_(UserAddress.latitude.is_(None), UserAddress.longitude.is_(None)),
                ).update({"latitude": lat, "longitude": lng}, synchronize_session=False)
            db.session.commit()  # expires the session's copies: the next read sees the written coordinates
        except Exception as exc:  # noqa: BLE001
            db.session.rollback()
            logger.warning("commit after geocoding failed: %s", exc)

    @staticmethod
    def _resolve_start_point(driver_id: int) -> Tuple[Point, str]:
        """Where the driver's route starts, and the label the route row stores as `start_source`.

        The customer ETA's leg start (R4, `eta_plan.supply.leg_start_for_driver`), so a route and the ETA never start
        from two places (route-engine audit 2026-12-12, D2): a fresh position newer than the leg's start, else the
        door of the crew's last own delivered stop today or the depot it last left today; a car not on the road yet
        leaves the depot once loaded. Never a route row's start, of any day.
        """
        from business_app.services.eta_plan.supply import leg_start_for_driver  # supply imports this module

        leg = leg_start_for_driver(driver_id, datetime.now(timezone.utc))
        return leg.point, leg.source

    # ----- sequencing -------------------------------------------------------

    @staticmethod
    def _solve(
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        pins: Optional[Dict[int, int]] = None,
    ) -> List[int]:
        """The stop sequence for `matrix` from index 0, each pinned matrix index at its delivery slot: THE solver
        (`route_solver.solve`, minutes objective), exact up to `ROUTE_EXACT_SOLVER_MAX_STOPS` stops. Every sequencing
        decision of this service goes through here, so a route and a diversion offer are never solved two ways."""
        return route_solver.solve(matrix, pins=pins, exact_max=business_config.ROUTE_EXACT_SOLVER_MAX_STOPS)

    @staticmethod
    def _sum_path_km(matrix: Dict[Tuple[int, int], Dict[str, float]], path: List[int]) -> float:
        return sum(matrix[(path[i], path[i + 1])]["distance_km"] for i in range(len(path) - 1))

    @staticmethod
    def _sum_path_minutes(matrix: Dict[Tuple[int, int], Dict[str, float]], path: List[int]) -> float:
        return sum(matrix[(path[i], path[i + 1])]["duration_minutes"] for i in range(len(path) - 1))

    @classmethod
    def _sum_route_metrics(
        cls,
        matrix: Dict[Tuple[int, int], Dict[str, float]],
        path: List[int],
    ) -> Tuple[float, float]:
        """Route totals = travel + flat per-stop service time (spec 8.4).

        `path` includes the start node at index 0, so stops served =
        len(path) - 1. A constant per stop is added to every candidate
        sequence equally, so it can never change which sequence the solver
        prefers — it belongs in TOTALS, never in the matrix. This helper is
        the ONLY place route totals are computed (`optimize_for_driver` and
        `measure_sequence` both call it), so the fold
        applies to both writers — SSOT. Insertion/diversion deltas
        (`_sum_path_km`/`_sum_path_minutes`, `compute_diversion_gain`) stay
        travel-only on purpose: they measure a detour/gain THRESHOLD, not a
        published total, and a constant per stop would either retune the
        threshold silently or cancel out unnoticed.
        """
        km = cls._sum_path_km(matrix, path)
        minutes = cls._sum_path_minutes(matrix, path)
        service_minutes = float(current_app.config.get("ROUTE_SERVICE_TIME_MINUTES", 4.0))
        stops = max(len(path) - 1, 0)
        return km, minutes + service_minutes * stops

    # ----- persistence ------------------------------------------------------

    def _upsert_route(
        self,
        *,
        driver_id: int,
        start_point: Point,
        optimized_delivery_ids: List[int],
        total_km: float,
        total_min: float,
        extra: Dict[str, Any],
        seen: RouteVersion,
        keep_override: bool = False,
        pinned: Optional[Dict[str, int]] = None,
    ) -> DeliveryRoute:
        """Write a solve onto today's route row, creating it if the driver has
        none, once `_claim_route` finds nothing moved since `seen`. One row per
        driver and day (`uq_delivery_routes_driver_route_date`): a row another
        writer created since `seen` makes this attempt start over.

        `pinned`: with `keep_override`, the admin's pins the solve honoured
        (`admin_pins`); they are kept, re-anchored to the new order."""
        today_start = _driver_day_start_utc()
        route = self._claim_route(driver_id, seen)
        if route is None:
            route = DeliveryRoute(
                name=f"Auto route {today_start.strftime('%Y-%m-%d')} driver={driver_id}",
                delivery_person_id=driver_id,
                start_location_lat=start_point[0],
                start_location_lng=start_point[1],
                route_date=today_start,
                status="planned",
            )
            db.session.add(route)
            try:
                db.session.flush()
            except IntegrityError as exc:
                raise RouteMoved() from exc

        route.optimized_order = optimized_delivery_ids
        if keep_override:
            # The admin's pins were honoured in the sequence above; keep the
            # lock (and re-clamp, since the set changed) so the next trigger
            # doesn't quietly re-sequence what dispatch decided.
            route.manual_override = True
            route.pinned_stops = self.clamp_pins(pinned, optimized_delivery_ids)
        else:
            self._drop_override(route)
        self._write_metrics(
            route,
            start_point=start_point,
            km=total_km,
            minutes=total_min,
            extra={**extra, "last_optimized_at": datetime.now(timezone.utc).isoformat()},
        )

        db.session.commit()
        return route

    @staticmethod
    def _drop_override(route: DeliveryRoute) -> None:
        """Clear the admin's lock and pins. Does not commit."""
        route.manual_override = False
        route.pinned_stops = {}
        route.overridden_by = None
        route.overridden_at = None

    # ----- read API for the bot --------------------------------------------

    def annotate_active_items(
        self,
        driver_id: int,
        items: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Sort `items` by the driver's optimized order and add per-item flags.

        Mutates and returns the same list (item shape from the existing
        /delivery/active builder — must contain `delivery_id`,
        `destination_latitude`, `destination_longitude`).

        The first item also carries the next-leg ETA, read from the distance
        matrix ONLY. This never calls Google Routes (owner rule 2026-11-03):
        it runs on every driver location update and Google is paid. Google
        serves the customer's "on the way" estimate alone, under a daily cap
        (`google_routes.get_traffic_aware_leg`).
        """
        # TODAY's route only (§10 fix): the unfiltered newest-row read could
        # render yesterday's sequence as today's plan. current_route is the
        # single definition of "the driver's route row" — reuse it.
        route = self.current_route(int(driver_id))
        order_map: Dict[int, int] = {}
        if route and route.optimized_order:
            for pos, did in enumerate(route.optimized_order):
                order_map[did] = pos

        items.sort(key=lambda it: (order_map.get(it.get("delivery_id"), 1_000_000), it.get("delivery_id") or 0))

        for idx, it in enumerate(items):
            it["route_position"] = order_map.get(it.get("delivery_id"))
            it["is_next"] = idx == 0
            it["eta_minutes_from_current_location"] = None
            it["distance_km_to_next"] = None
            it["eta_source"] = None
            it["eta_suppressed"] = False

        if items:
            top = items[0]
            dest_lat = top.get("destination_latitude")
            dest_lng = top.get("destination_longitude")
            # Only compute next-leg ETA when we have a real, fresh driver
            # location, and measure it FROM that location: this is "from
            # where you are now", not the route's start (which, for a driver
            # who has not loaded yet, is the depot — `_resolve_start_point`).
            # The bot already knows to suppress these fields when
            # location_status isn't "fresh".
            if dest_lat is not None and dest_lng is not None and self._location_status(int(driver_id)) == "fresh":
                try:
                    start_point = tuple(self._driver_location_snapshot(int(driver_id)))
                    # The distance matrix ONLY, never Google Routes (owner
                    # rule 2026-11-03): this block runs on every driver
                    # location update and Google is paid. Google's one job is
                    # the customer's "on the way" estimate
                    # (`google_routes.get_traffic_aware_leg`, daily-capped).
                    matrix, source = self.maps.get_distance_matrix([start_point, (dest_lat, dest_lng)], traffic=True)
                    if source == STRAIGHT_LINE_SOURCE:
                        # Honest-ETA rule (spec 8.4): a straight-line
                        # estimate must never render as a measured ETA.
                        # The decision is DECIDED HERE and published as a
                        # field; values stay None so no client can show
                        # them. The bot reads `eta_suppressed`, it never
                        # re-derives the rule (SSOT).
                        top["eta_suppressed"] = True
                    else:
                        top["eta_minutes_from_current_location"] = round(matrix[(0, 1)]["duration_minutes"])
                        top["distance_km_to_next"] = round(matrix[(0, 1)]["distance_km"], 1)
                        # `eta_source` is a PROVENANCE field: the matrix
                        # names the provider that measured it, a cache hit
                        # included (never the tier name "cache").
                        top["eta_source"] = source
                except Exception as exc:  # noqa: BLE001
                    logger.warning("next-leg ETA failed driver=%s: %s", driver_id, exc)
                    # Distinguish "computed then errored" from "nothing
                    # computed" (final review round, I4): both previously
                    # left `(eta_suppressed=False, eta_source=None)`,
                    # indistinguishable from "driver has no fresh GPS" to a
                    # Plan 3 consumer. `eta_suppressed` stays False — this is
                    # NOT the honest-ETA-suppression case, it's a failure.
                    #
                    # Null the value fields too (residuals round, item 4): the
                    # `try` block can raise AFTER partially populating them —
                    # e.g. `distance_km_to_next` raising right after
                    # `eta_minutes_from_current_location` was already
                    # assigned. Without
                    # this, `eta_source="error"` could coexist with a real
                    # (partial) ETA — a fourth, undocumented state. The
                    # published contract stays exactly three states.
                    top["eta_minutes_from_current_location"] = None
                    top["distance_km_to_next"] = None
                    top["eta_source"] = "error"
        return items

    def location_status(self, driver_id: int) -> str:
        """Public wrapper for current location freshness."""
        return self._location_status(driver_id)

    def _location_status(self, driver_id: int) -> str:
        person = DeliveryPerson.query.filter_by(user_id=driver_id).first()
        return self.location_status_for_person(person)

    @staticmethod
    def location_status_for_person(person: Optional[DeliveryPerson], *, now: Optional[datetime] = None) -> str:
        """Freshness status for an ALREADY-LOADED `DeliveryPerson` row.

        Same rule as `_location_status`/`location_status` — factored out so a
        caller that already has the row in hand (e.g. DispatchService._drivers,
        which loads every active driver in one query) doesn't pay a second
        per-driver query just to reach the same three values. `_location_status`
        delegates here too, so there is exactly one implementation of this rule;
        if it ever drifted, the dispatch map would silently disagree with what
        the driver's own bot shows.

        `now` defaults to the wall clock. The ETA plan's supply passes the one
        instant its whole recompute answers for, so a fix is judged fresh as of
        that instant and not as of whenever this line happens to run.
        """
        if not person or person.current_location_lat is None or person.last_location_update is None:
            return "missing"
        fresh_seconds = current_app.config.get("DRIVER_LOCATION_FRESH_SECONDS", LOCATION_FRESH_DEFAULT_SECONDS)
        reference = _ensure_aware(now) if now is not None else datetime.now(timezone.utc)
        threshold = reference - timedelta(seconds=fresh_seconds)
        return "fresh" if _ensure_aware(person.last_location_update) >= threshold else "stale"

    def route_locked(self, driver_id: int) -> bool:
        """Dispatch has locked today's route for this driver (the route's `manual_override`)."""
        return self._is_locked(self.current_route(driver_id))

    @staticmethod
    def _is_locked(route: Optional[DeliveryRoute]) -> bool:
        return bool(route is not None and route.manual_override)

    def build_route_summary(self, driver_id: int, remaining_count: int, *, finish_eta: Optional[str]) -> Dict[str, Any]:
        """Card-header numbers for the staff bot's route card (Phase 3 Task 1).

        Published as a FIELD so the bot never re-derives progress, the
        committed stop, or a finish estimate (CLAUDE.md SSOT). `finish_eta`
        is the caller's: the engine's expected arrival at the driver's last
        stop today (`eta_plan.published.driver_times`, owner decision D13),
        the same rule the dispatch panel's `planned_finish_at` comes from,
        None when nothing is shown. The road measurement's duration plays no
        part in it any more.

        TIMEZONE TRAP for consumers: both values leave this method in UTC,
        but `TimezoneMiddleware._convert_response_datetimes` rewrites any
        response key literally named `updated_at`, at any nesting depth, into
        DISPLAY_TIMEZONE. `finish_eta` is not on that field list. So over the
        wire `updated_at` arrives at +05:00 and `finish_eta` arrives as UTC —
        parse both as tz-aware and never assume a `Z` suffix.
        """
        day_start_utc = _driver_day_start_utc()

        completed_today = Delivery.query.filter(
            Delivery.delivery_person_id == driver_id,
            Delivery.status == DeliveryStatus.DELIVERED,
            Delivery.delivered_at >= day_start_utc,
        ).count()

        route = self.current_route(driver_id)
        extra = dict(route.extra_data or {}) if route is not None else {}
        committed_id = extra.get("committed_delivery_id")
        updated_at = extra.get("last_optimized_at")

        return {
            "remaining": int(remaining_count),
            "stops_completed_today": int(completed_today),
            "stops_total_today": int(completed_today) + int(remaining_count),
            "committed_delivery_id": committed_id,
            "finish_eta": finish_eta,
            "updated_at": updated_at,
            "route_locked": self._is_locked(route),
        }
