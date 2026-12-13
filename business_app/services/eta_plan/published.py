"""The engine's latest whole plan, kept for staff, and the one rule that says what each driver's stop shows (owner
decisions D13, 2026-12-13).

The owner chose to show the engine's times to staff now, before the Phase 3 gate, labelled as an estimate: the admin
dispatch panel and the staff bot's route card. Customers see none of it. This departs from the honest-ETA spec §5.3,
which ships §4.11's staff surfaces with Phase 3; nothing else of Phase 3 comes with it (no `deliveries` column, no
customer surface).

The writer (`save`) is the engine run: after it commits, it keeps its whole plan as one JSON value in Redis
(`RedisKeyspace.eta_plan_snapshot`, `SET … EX ETA_PLAN_SNAPSHOT_TTL_SECONDS`), every stop with a delivery row,
committed ones included, plus today's ride-along members. The TTL bounds how old a plan staff can see: past it, nothing
shows. The readers never read `DeliveryPromise` rows: the recorder skips the committed stop and records only moves.

The rule (`driver_times`) is decided here once and published as fields, so the panel and the bot only format them:

- A driver who rides along in someone else's car today shows nothing: the car is the owner's, and so are its times.
- A stop the engine plans on today's plan day (`work_day_of`, 05:00 to 05:00, as stored with the plan, never the
  board's midnight day) on this driver's own car gets its E: when the car is expected at the door.
- A stop the engine moves to a later plan day says "tomorrow" or "later", without a time, named against the calendar
  as staff read it: between midnight and 05:00 the next plan day is the calendar's today, and gets no label.
- Anything else shows nothing: an orphan, an unconfirmed stop, a stop not in the plan, no plan, the kill switch off,
  or a plan made before 05:00 opened the plan day it is read in.
- A time is shown only while the order it is shown in is the engine's: walking the driver's stops in the order the
  surface shows them, from the first of today's stops out of the engine's order, or the first stop the plan does not
  have for this driver (just assigned, or unplaced), no stop of today gets a time. Right after an admin saves a new
  order or assigns a stop, before the engine has planned it, the old times are withheld rather than shown beside
  stops they do not belong to. A stop that has left the list since the run (delivered, reassigned, cancelled) is
  dropped from the engine's order first: the stops after it keep their times.
- The finish is the E of the engine's last stop of the driver today that is still listed, shown only when every one
  of today's stops kept the engine's order (else it would describe another order).

Every instant is published as aware UTC ISO-8601 (`+00:00`); none of the names is on TimezoneMiddleware's list.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from flask import current_app

from business_app import redis_client
from business_app.services.eta_plan.planner import PlannedStop
from business_app.services.eta_plan.supply import Car
from business_app.utils.local_windows import local_date, work_day_of
from business_app.utils.timezone_utils import ensure_utc, get_utc_now
from shared.redis_keyspace import RedisKeyspace

logger = logging.getLogger(__name__)

TODAY = "today"
TOMORROW = "tomorrow"
LATER = "later"


@dataclass(frozen=True)
class DriverTimes:
    """What one driver's stops show. `arrivals`: delivery id to `(at, day)`, `at` an ISO instant for a "today" stop
    and None otherwise, `day` one of "today", "tomorrow", "later"; a stop not in it shows nothing. `finish_at`: the
    finish, or None. `planned_at`: when the plan was made, set when anything shows."""

    arrivals: Mapping[int, tuple] = field(default_factory=dict)
    finish_at: Optional[str] = None
    planned_at: Optional[str] = None

    def stop_fields(self, delivery_id: Optional[int]) -> Dict[str, Optional[str]]:
        """The two fields every surface publishes per stop, both None when the stop shows nothing."""
        at, day = self.arrivals.get(delivery_id, (None, None)) if delivery_id is not None else (None, None)
        return {"planned_arrival_at": at, "planned_arrival_day": day}


NOTHING = DriverTimes()


def save(planned: Iterable[PlannedStop], cars_today: Iterable[Car], now: datetime, today: date) -> None:
    """Keeps the run's whole plan for the staff surfaces. A stop without a delivery row is left out (nothing shows a
    stop by order). A failed write is logged and dropped: the run's promises are already committed, and the key's TTL
    takes the old plan away."""
    try:
        stops = {
            str(p.stop.delivery_id): {
                "car": p.driver_id,
                "holder": p.stop.driver_id,
                "day": p.plan_day.isoformat() if p.plan_day is not None else None,
                "at": p.expected_at.isoformat() if p.expected_at is not None else None,
                "ahead": p.stops_ahead,
                "orphan": p.orphan,
            }
            for p in planned
            if p.stop.delivery_id is not None
        }
        cars = list(cars_today)
        owners = {car.driver_id for car in cars}
        members = sorted({member for car in cars for member in car.member_ids} - owners)
        value = json.dumps(
            {"computed_at": now.isoformat(), "plan_today": today.isoformat(), "members": members, "stops": stops}
        )
        redis_client.set(
            RedisKeyspace.eta_plan_snapshot(), value, ex=current_app.config["ETA_PLAN_SNAPSHOT_TTL_SECONDS"]
        )
    except Exception:  # noqa: BLE001 - staff then see no times until the next run
        logger.warning("eta_plan: could not keep the plan for staff", exc_info=True)


def load() -> Optional[Dict[str, Any]]:
    """The latest kept plan, or None: none kept, expired, unreadable, Redis down, or the kill switch off. Read once
    per request and handed to `driver_times` for each driver."""
    if not current_app.config["ETA_SHADOW_ENGINE_ENABLED"]:
        return None
    try:
        raw = redis_client.get(RedisKeyspace.eta_plan_snapshot())
        if raw is None:
            return None
        return json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except Exception:  # noqa: BLE001 - CACHE tier: no plan, no times
        logger.warning("eta_plan: could not read the kept plan", exc_info=True)
        return None


def driver_times(
    plan: Optional[Mapping[str, Any]],
    driver_id: int,
    shown_order: Sequence[int],
    now: Optional[datetime] = None,
) -> DriverTimes:
    """What `driver_id`'s stops show, `shown_order` being the delivery ids in the order the surface lists them, as of
    `now` (the clock when None). The module docstring has the rule."""
    if not plan or driver_id is None or int(driver_id) in set(plan.get("members", ())):
        return NOTHING
    now = ensure_utc(now) if now is not None else get_utc_now()
    plan_today = date.fromisoformat(plan["plan_today"])
    if work_day_of(now) != plan_today:
        return NOTHING  # made before 05:00 opened the plan day it is read in: its "today" is over
    calendar_today = local_date(now)
    driver_id = int(driver_id)
    stops = plan.get("stops", {})
    shown = [int(did) for did in shown_order]
    listed = set(shown)
    # A stop that left the list since the run (delivered, reassigned, cancelled) no longer bars the ones after it.
    engine_today = [did for did in _engine_today(stops, driver_id, plan["plan_today"]) if did in listed]

    arrivals: Dict[int, tuple] = {}
    kept = 0
    in_order = True
    for did in shown:
        entry = stops.get(str(did))
        if entry is None or entry.get("holder") != driver_id:
            in_order = False  # a stop the plan does not have on this driver's list: it is not planned yet
            continue
        if entry.get("orphan") or entry.get("day") is None:
            continue  # the driver's, but on no car within the horizon: it moves no time of today's
        day = date.fromisoformat(entry["day"])
        if day > plan_today:
            label = _later_day_label(day, calendar_today)
            if label is not None:
                arrivals[did] = (None, label)
        elif day == plan_today and entry.get("at") is not None:
            # `engine_today` holds only the stops on the driver's own car, so this also refuses another car's.
            in_order = in_order and kept < len(engine_today) and engine_today[kept] == did
            if in_order:
                arrivals[did] = (entry["at"], TODAY)
                kept += 1
        else:
            in_order = False

    finish = stops[str(engine_today[-1])]["at"] if engine_today and in_order and kept == len(engine_today) else None
    return DriverTimes(arrivals, finish, plan.get("computed_at") if arrivals else None)


def _later_day_label(day: date, calendar_today: date) -> Optional[str]:
    """How a stop the engine moved past today's plan day is named, against the calendar: between midnight and 05:00
    the next plan day is the calendar's today, which is neither "tomorrow" nor "later", so it gets no label."""
    if day <= calendar_today:
        return None
    return TOMORROW if day == calendar_today + timedelta(days=1) else LATER


def _engine_today(stops: Mapping[str, Mapping[str, Any]], driver_id: int, plan_today: str) -> List[int]:
    """The driver's own stops the engine plans on its car today, in the engine's order."""
    mine = [
        (e["ahead"], int(did))
        for did, e in stops.items()
        if e.get("car") == driver_id
        and e.get("holder") == driver_id
        and e.get("day") == plan_today
        and e.get("at") is not None
        and e.get("ahead") is not None
    ]
    return [did for _, did in sorted(mine)]
