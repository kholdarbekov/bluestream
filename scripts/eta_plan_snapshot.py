"""Read-only: the honest-ETA engine's plan as of now, car by car and stop by stop, without recording anything.

Run on the prod server, ideally a few times on a working day (for example about 10:30, 13:00 and 16:00):

    docker compose exec -T business_app python - < scripts/eta_plan_snapshot.py > eta_plan_$(date +%H%M).json

It builds the plan exactly as an engine run does (`cars_for_day`, `plannable_stops`, `current_params`, `build_plan`)
inside a read-only transaction that is rolled back. It writes no promise row, no Redis key and takes no lock. It prints
JSON only: local times, minutes, kilometres between stops, bottle counts and internal user/delivery/order ids. No names,
phones, addresses or coordinates.

Per car and plan day: its start, end, roster end, whether it is working, started, available, its bottles. Per stop, in
the car's order: whether a driver holds it, its bottles, the km from the previous point and the minutes between the
previous stop's expected time and its own, the reload flag, E, and the customer's window.
"""

import json
import sys
from collections import defaultdict
from datetime import timedelta

_stdout = sys.stdout
sys.stdout = sys.stderr  # app start-up prints; only the JSON goes to the real stdout
from business_app import create_app, db  # noqa: E402

app = create_app()


def _stamp(instant):
    from business_app.utils.timezone_utils import ensure_utc, utc_to_local
    from shared.constants import DISPLAY_TIMEZONE

    if instant is None:
        return None
    return utc_to_local(ensure_utc(instant), DISPLAY_TIMEZONE).strftime("%Y-%m-%d %H:%M")


def _params(params):
    raw = params._asdict() if hasattr(params, "_asdict") else dict(vars(params))
    return {key: value for key, value in raw.items() if key != "window_buckets"}


with app.app_context():
    db.session.execute(db.text("SET TRANSACTION READ ONLY"))
    from flask import current_app

    from business_app.services.eta_plan.demand import plannable_stops
    from business_app.services.eta_plan.engine import _memoised_km
    from business_app.services.eta_plan.params import current_params
    from business_app.services.eta_plan.planner import build_plan
    from business_app.services.eta_plan.supply import cars_for_day
    from business_app.utils.helpers import get_warehouse_coordinates
    from business_app.utils.local_windows import work_day_of
    from business_app.utils.timezone_utils import get_utc_now

    config = current_app.config
    now = get_utc_now()
    today = work_day_of(now)
    days = [today + timedelta(days=offset) for offset in range(config["ETA_UNCONFIRMED_HORIZON_DAYS"] + 1)]
    cars_by_day = {day: cars_for_day(day, now) for day in days}
    stops = plannable_stops(now)
    params = current_params(now)
    depot = get_warehouse_coordinates()
    km = _memoised_km()
    planned = build_plan(cars_by_day, stops, params, now, depot, km=km, config=config)

    by_car = defaultdict(list)
    loose = []
    for planned_stop in planned:
        if planned_stop.driver_id is None:
            loose.append(planned_stop)
        else:
            by_car[(planned_stop.plan_day, planned_stop.driver_id)].append(planned_stop)

    cars = []
    for day in days:
        for car in cars_by_day[day]:
            sequence = sorted(by_car.get((day, car.driver_id), []), key=lambda p: p.stops_ahead)
            previous_point = car.origin if day == today else depot
            previous_at = None
            rows = []
            for planned_stop in sequence:
                stop = planned_stop.stop
                leg_km = (
                    round(km(previous_point, stop.point), 1)
                    if previous_point is not None and stop.point is not None
                    else None
                )
                rows.append(
                    {
                        "ahead": planned_stop.stops_ahead,
                        "delivery_id": stop.delivery_id,
                        "order_id": stop.order_id,
                        "status": stop.status.value if stop.status is not None else None,
                        "held_by": stop.driver_id,
                        "committed": getattr(stop, "committed", None),
                        "route_index": getattr(stop, "route_index", None),
                        "pool_rank": getattr(stop, "pool_rank", None),
                        "placed": _stamp(stop.created_at),
                        "bottles": stop.bottles,
                        "km_from_previous": leg_km,
                        "reload_before": planned_stop.reload_before,
                        "expected": _stamp(planned_stop.expected_at),
                        "minutes_after_previous": (
                            round((planned_stop.expected_at - previous_at).total_seconds() / 60)
                            if previous_at is not None and planned_stop.expected_at is not None
                            else None
                        ),
                        "customer_window": [_stamp(stop.window_start), _stamp(stop.window_end)],
                        "not_before": _stamp(stop.not_before),
                        "has_door": stop.point is not None,
                    }
                )
                previous_point = stop.point if stop.point is not None else previous_point
                previous_at = planned_stop.expected_at
            cars.append(
                {
                    "plan_day": day.isoformat(),
                    "driver_id": car.driver_id,
                    "member_ids": list(car.member_ids),
                    "working": car.working,
                    "started": car.started,
                    "available": car.available,
                    "start_at": _stamp(car.start_at),
                    "start_is_load": car.start_is_load,
                    "end_at": _stamp(car.end_at),
                    "roster_end_at": _stamp(car.roster_end_at),
                    "origin_at": _stamp(car.origin_at),
                    "origin_is_depot_leg": car.leg_from_depot,
                    "bottles_on_board": car.bottles_on_board,
                    "full_load": car.full_load,
                    "reloaded_today": car.reloaded_today,
                    "stops": rows,
                }
            )

    out = {
        "generated_at": _stamp(now),
        "plan_today": today.isoformat(),
        "params_source": params.source,
        "params": _params(params),
        "tunables": {
            key: config.get(key)
            for key in sorted(config)
            if key.startswith("ETA_") and not key.endswith(("_KEY", "_SECRET", "_TOKEN", "_PASSWORD"))
        },
        "stops_waiting": len(stops),
        "cars": cars,
        "no_car": [
            {
                "delivery_id": p.stop.delivery_id,
                "order_id": p.stop.order_id,
                "status": p.stop.status.value if p.stop.status is not None else None,
                "held_by": p.stop.driver_id,
                "orphan": p.orphan,
                "plan_day": p.plan_day.isoformat() if p.plan_day else None,
                "placed": _stamp(p.stop.created_at),
            }
            for p in loose
        ],
    }
    db.session.rollback()

sys.stdout = _stdout
print(json.dumps(out, indent=2, default=str))
