"""READ-ONLY measurement for route audit decision D9 (2026-12-12): how far do real drives in Tashkent sit from the
self-hosted OSRM free-flow minutes the published route totals use, and how long is a stop really?

Nothing is calibrated or written. The database is read inside a READ ONLY transaction (any write fails), rolled back
at the end. The OSRM `/table` calls go to the self-hosted instance only (never Google, never the public demo), one per
driver-day, and write no cache. (Starting the app refreshes the landing-page translation cache, as every app process
does at start-up.) Only the result goes to stdout; the app's start-up lines and logs go to stderr, so `> file` holds
the result alone and no log line (an OSRM URL carries door coordinates) ends up in it.

Run it on the server (the dev database has too few deliveries to say anything):

    docker compose exec -T business_app python - < scripts/measure_route_travel_calibration.py
    docker compose exec -T -e D9_DAYS=56 business_app python - < scripts/measure_route_travel_calibration.py
    docker compose exec -T -e D9_CSV=1 business_app python - < scripts/measure_route_travel_calibration.py > d9.csv

`D9_DAYS`: plan days to read before today (default: the weekly ETA fit's own window, `ETA_FIT_WINDOW_DAYS`). `D9_CSV=1`: print one CSV row per leg
instead of the summary (ids and times only: no names, addresses or coordinates).

THE PAIRS. Consecutive DELIVERED stops of one driver's plan day, read exactly as the weekly ETA fit reads them
(`eta_plan.calibration`: `_driver_days`, `_Stop.reliable`, `loads_in` + `_load_between`), so both measure the same
legs. P is the stop before, N the stop after:

    gap       = D_N - D_P        Delivered to Delivered: what the published model predicts as O + service
    dwell     = T_N - D_P        P's own after-work (bottle screen, cash) before the driver sets off
    drive     = A_N - T_N        On the way to Arrived: driving plus parking. The travel factor is fitted on this
    handover  = D_N - A_N        the real service time at N (the route counts ROUTE_SERVICE_TIME_MINUTES)
    O         = OSRM free-flow minutes from P's door to N's door (both doors as stamped on the Delivered rows)

A leg is left out (and counted) when: a stop is unreliable or a load falls between (as the fit); the driver moved a
THIRD delivery in between (On the way / Arrived / Failed: a detour the gap would hide); the driver did other work in
between (a try-out task, a stand-alone bottle collection, a cash hand-in); a door has no coordinates; OSRM could not
measure the pair. A leg with no own-driver On the way or Arrived tap on N keeps its gap but has no drive/handover.

A second, independent dataset needs no OSRM call: since the honest-ETA Phase 2, each own-driver On the way tap writes a
hidden `osrm_shadow_v1` promise (OSRM minutes from the driver's position). `DeliveryEtaService.s2_leg_rows` pairs it
with the real arrival: actual / OSRM there is the same factor, measured from the driver's position instead of a door.
"""

import csv
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from statistics import median

sys.path.insert(0, "/app")

from sqlalchemy import text  # noqa: E402

from business_app import create_app, db  # noqa: E402
from business_app.models.delivery import DeliveryStatusHistory  # noqa: E402
from business_app.services.delivery_eta_service import DeliveryEtaService  # noqa: E402
from business_app.services.eta_plan import calibration as cal  # noqa: E402
from business_app.services.eta_plan.common import minutes_between, percentile  # noqa: E402
from business_app.services.eta_plan.supply import loads_in  # noqa: E402
from business_app.utils import distance_matrix as dm  # noqa: E402
from business_app.utils.local_windows import work_day_bounds, work_day_of  # noqa: E402
from business_app.utils.timezone_utils import ensure_utc  # noqa: E402
from shared.enums import DeliveryStatus  # noqa: E402

DAYS = int(os.environ["D9_DAYS"]) if os.environ.get("D9_DAYS") else None  # None: the ETA fit's own window
AS_CSV = os.environ.get("D9_CSV") == "1"
# Theil-Sen weighs every pair of legs; above this many legs it reads an evenly spaced sample of them (memory).
THEIL_SEN_MAX_POINTS = 1500
# OSRM-minute bands the factor is reported by: a short hop is mostly parking, a long one mostly road.
OSRM_BANDS = ((0, 3), (3, 6), (6, 10), (10, 15), (15, 25), (25, 999))
THIRD_DELIVERY_MOVES = (DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED, DeliveryStatus.FAILED)

OTHER_WORK_SQL = text(
    """
    SELECT completed_by_user_id AS user_id, completed_at AS at FROM tryout_tasks
     WHERE completed_at >= :since AND completed_at < :until
    UNION ALL
    SELECT actor_user_id, occurred_at FROM bottle_ledger
     WHERE CAST(event_type AS TEXT) = 'standalone_collection' AND occurred_at >= :since AND occurred_at < :until
    UNION ALL
    SELECT driver_user_id, submitted_at FROM driver_cash_sessions
     WHERE submitted_at >= :since AND submitted_at < :until
    """
)


def _history(delivery_ids, since, until):
    """Every real move of these deliveries in the window: {delivery_id: [(status, at, actor, automatic, door)]}."""
    rows = (
        db.session.query(
            DeliveryStatusHistory.delivery_id,
            DeliveryStatusHistory.new_status,
            DeliveryStatusHistory.changed_at,
            DeliveryStatusHistory.changed_by,
            DeliveryStatusHistory.automatic,
            DeliveryStatusHistory.location_lat,
            DeliveryStatusHistory.location_lng,
        )
        .filter(
            DeliveryStatusHistory.delivery_id.in_(delivery_ids),
            DeliveryStatusHistory.old_status != DeliveryStatusHistory.new_status,
            DeliveryStatusHistory.changed_at >= since,
            DeliveryStatusHistory.changed_at < until,
        )
        .order_by(DeliveryStatusHistory.changed_at, DeliveryStatusHistory.id)
        .all()
    )
    out = defaultdict(list)
    for delivery_id, status, at, actor, automatic, lat, lng in rows:
        door = (lat, lng) if lat is not None and lng is not None else None
        out[delivery_id].append((status, ensure_utc(at), actor, bool(automatic), door))
    return out


def _driver_moves(driver_ids, since, until):
    """Each driver's own real moves into On the way / Arrived / Failed: {driver: [(at, delivery_id)]}."""
    rows = (
        db.session.query(DeliveryStatusHistory.changed_by, DeliveryStatusHistory.changed_at,
                         DeliveryStatusHistory.delivery_id)
        .filter(
            DeliveryStatusHistory.changed_by.in_(driver_ids),
            DeliveryStatusHistory.new_status.in_(THIRD_DELIVERY_MOVES),
            DeliveryStatusHistory.old_status != DeliveryStatusHistory.new_status,
            DeliveryStatusHistory.changed_at >= since,
            DeliveryStatusHistory.changed_at < until,
        )
        .all()
    )
    out = defaultdict(list)
    for actor, at, delivery_id in rows:
        out[actor].append((ensure_utc(at), delivery_id))
    return out


def _first(moves, status, after, before, actor):
    """The first own-driver move into `status` strictly between `after` and `before`: (at, automatic) or None."""
    for move_status, at, move_actor, automatic, _door in moves:
        if move_status == status and move_actor == actor and after < at < before:
            return at, automatic
    return None


def _door(moves, delivered_at, fallback):
    for status, at, _actor, _automatic, door in moves:
        if status == DeliveryStatus.DELIVERED and at == delivered_at and door is not None:
            return door
    return fallback


def _osrm_minutes(doors):
    """OSRM free-flow minutes between consecutive doors, None for a pair OSRM could not measure."""
    unmeasured = [None] * max(len(doors) - 1, 0)
    base = dm.osrm_selfhosted_base_url()
    if not base or len(doors) < 2:
        return unmeasured
    try:
        matrix, estimated = dm._osrm_matrix(
            list(doors), base_url=base, circuit_key=dm.OSRM_SELFHOSTED_CIRCUIT, provider_label="osrm_selfhosted"
        )
    except Exception as exc:  # noqa: BLE001 - one failed day must not lose the others
        print(f"osrm table failed for {len(doors)} doors: {type(exc).__name__}", file=sys.stderr)
        return unmeasured
    return [None if (k, k + 1) in estimated else matrix[(k, k + 1)]["duration_minutes"] for k in range(len(doors) - 1)]


def _spread(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "p25": round(percentile(values, 0.25), 3),
        "median": round(percentile(values, 0.5), 3),
        "p75": round(percentile(values, 0.75), 3),
    }


def _line(xs, ys):
    """Least squares y = a + b*x, and Theil-Sen (median of pairwise slopes; robust to taps made late)."""
    if len(xs) < 3:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    every = -(-len(xs) // THEIL_SEN_MAX_POINTS)  # ceil: an evenly spaced sample of at most that many
    sx, sy = xs[::every], ys[::every]
    slopes = [(sy[j] - sy[i]) / (sx[j] - sx[i]) for i in range(len(sx)) for j in range(i + 1, len(sx)) if sx[j] != sx[i]]
    tb = median(slopes) if slopes else None
    ta = median(y - tb * x for x, y in zip(sx, sy)) if tb is not None else None
    return {
        "least_squares": {"per_osrm_minute": round(b, 3), "plus_minutes": round(my - b * mx, 2)},
        "theil_sen": None if tb is None else {"per_osrm_minute": round(tb, 3), "plus_minutes": round(ta, 2)},
    }


def _band(minutes):
    for low, high in OSRM_BANDS:
        if low <= minutes < high:
            return f"{low}-{high if high < 999 else '+'}"
    return None


def measure(now):
    if DAYS is None:
        since, until = cal._window(now)
    else:
        today = work_day_of(now)
        since, until = work_day_bounds(today - timedelta(days=DAYS))[0], work_day_bounds(today)[0]
    excluded = Counter()
    days = cal._driver_days(since, until, excluded)
    driver_ids = sorted({driver_id for driver_id, _ in days})
    loads = loads_in(driver_ids, (since, until))
    delivery_ids = sorted({stop.tap.delivery_id for day in days.values() for stop in day.stops})
    history = _history(delivery_ids, since, until) if delivery_ids else {}
    moves = _driver_moves(driver_ids, since, until) if driver_ids else {}
    other_work = defaultdict(list)
    for user_id, at in db.session.execute(OTHER_WORK_SQL, {"since": since, "until": until}):
        other_work[user_id].append(ensure_utc(at))

    legs = []
    for (driver_id, plan_day), day in sorted(days.items()):
        candidates = []
        for before, after in pairwise(day.stops):
            if not (before.reliable and after.reliable):
                excluded["d9_unreliable_stop"] += 1
                continue
            d_p, d_n = before.tap.at, after.tap.at
            if cal._load_between(loads.get(driver_id, ()), d_p, d_n):
                excluded["d9_reload"] += 1
                continue
            third = [did for at, did in moves.get(driver_id, ()) if d_p < at < d_n
                     and did not in (before.tap.delivery_id, after.tap.delivery_id)]
            if third:
                excluded["d9_third_delivery_between"] += 1
                continue
            if any(d_p < at < d_n for at in other_work.get(driver_id, ())):
                excluded["d9_other_work_between"] += 1
                continue
            door_p = _door(history.get(before.tap.delivery_id, ()), d_p, before.tap.point)
            door_n = _door(history.get(after.tap.delivery_id, ()), d_n, after.tap.point)
            if door_p is None or door_n is None:
                excluded["d9_no_door"] += 1
                continue
            candidates.append((before, after, door_p, door_n))
        if not candidates:
            continue
        # One /table per driver-day over the doors involved; each leg reads its own (P, N) pair from it.
        doors = []
        for _b, _a, door_p, door_n in candidates:
            doors += [door_p, door_n]
        minutes = _osrm_minutes(doors)
        for k, (before, after, _door_p, _door_n) in enumerate(candidates):
            osrm = minutes[2 * k]
            if osrm is None:
                excluded["d9_osrm_unmeasured"] += 1
                continue
            d_p, d_n = before.tap.at, after.tap.at
            n_moves = history.get(after.tap.delivery_id, ())
            on_the_way = _first(n_moves, DeliveryStatus.IN_TRANSIT, d_p, d_n, driver_id)
            arrived = _first(n_moves, DeliveryStatus.ARRIVED, on_the_way[0] if on_the_way else d_p, d_n, driver_id)
            legs.append({
                "driver_id": driver_id,
                "plan_day": plan_day.isoformat(),
                "from_delivery_id": before.tap.delivery_id,
                "delivery_id": after.tap.delivery_id,
                "delivered_at": d_n.isoformat(),
                "hour_band": cal._hour_band(d_n),
                "osrm_minutes": round(osrm, 2),
                "gap_minutes": round(minutes_between(d_p, d_n), 2),
                "dwell_minutes": round(minutes_between(d_p, on_the_way[0]), 2) if on_the_way else None,
                "drive_minutes": round(minutes_between(on_the_way[0], arrived[0]), 2)
                if on_the_way and arrived else None,
                "handover_minutes": round(minutes_between(arrived[0], d_n), 2) if arrived else None,
                "auto_arrival": arrived[1] if arrived else None,
            })
    return since, until, legs, excluded


def summarise(since, until, legs, excluded, service_minutes):
    with_drive = [leg for leg in legs if leg["drive_minutes"] is not None and leg["osrm_minutes"] > 0]
    ratio = lambda leg: leg["drive_minutes"] / leg["osrm_minutes"]  # noqa: E731
    by = lambda key: {  # noqa: E731
        str(value): _spread([ratio(leg) for leg in with_drive if key(leg) == value])
        for value in sorted({key(leg) for leg in with_drive}, key=str)
    }
    gap_fit = _line([leg["osrm_minutes"] for leg in legs], [leg["gap_minutes"] for leg in legs])
    drive_fit = _line([leg["osrm_minutes"] for leg in with_drive], [leg["drive_minutes"] for leg in with_drive])

    shadow = []
    for leg in DeliveryEtaService.s2_leg_rows(start=since, end=until):
        arrival = leg.arrival
        if arrival is None or leg.shadow_expected_at is None:
            continue
        osrm = minutes_between(leg.tapped_at, leg.shadow_expected_at)
        if osrm > 0:
            row = {"actual_over_osrm": minutes_between(leg.tapped_at, arrival) / osrm}
            if leg.expected_at is not None:
                google = minutes_between(leg.tapped_at, leg.expected_at)
                if google > 0:
                    row["google_over_osrm"] = google / osrm
            shadow.append(row)

    return {
        "window": {"from": since.isoformat(), "to": until.isoformat()},
        "legs": len(legs),
        "legs_with_on_the_way_and_arrived": len(with_drive),
        "excluded": dict(+excluded),
        "model_today": {"travel": "OSRM free-flow minutes x 1.0", "service_minutes_per_stop": service_minutes},
        "drive_over_osrm": {
            "all": _spread([ratio(leg) for leg in with_drive]),
            "by_local_hour_band": by(lambda leg: leg["hour_band"]),
            "by_osrm_minutes": by(lambda leg: _band(leg["osrm_minutes"])),
            "by_auto_arrival": by(lambda leg: leg["auto_arrival"]),
        },
        "drive_vs_osrm_line": drive_fit,
        "gap_vs_osrm_line": gap_fit,
        "gap_minus_osrm": _spread([leg["gap_minutes"] - leg["osrm_minutes"] for leg in legs]),
        "dwell_minutes": _spread([leg["dwell_minutes"] for leg in legs if leg["dwell_minutes"] is not None]),
        "handover_minutes": _spread([leg["handover_minutes"] for leg in legs if leg["handover_minutes"] is not None]),
        "shadow_dataset_from_driver_position": {
            "actual_over_osrm": _spread([row["actual_over_osrm"] for row in shadow]),
            "google_over_osrm": _spread([row["google_over_osrm"] for row in shadow if "google_over_osrm" in row]),
        },
        "how_to_read": (
            "drive_over_osrm.median is the travel factor a calibration would apply (drive = On the way to Arrived, "
            "so parking is in it). handover_minutes.median is the real service time against service_minutes_per_stop. "
            "gap_vs_osrm_line: plus_minutes is what the model calls service (it also holds dwell); per_osrm_minute "
            "is the factor if the gap alone were fitted. Nothing here is applied."
        ),
    }


def main():
    # Everything but the result goes to stderr: `create_app` prints, and the app's log handlers write to whatever
    # stdout is when they are made.
    result_out, sys.stdout = sys.stdout, sys.stderr
    try:
        app = create_app()
        with app.app_context():
            db.session.execute(text("SET TRANSACTION READ ONLY"))
            try:
                since, until, legs, excluded = measure(datetime.now(timezone.utc))
                if AS_CSV:
                    writer = csv.DictWriter(result_out, fieldnames=list(legs[0]) if legs else ["no_legs"])
                    writer.writeheader()
                    writer.writerows(legs)
                else:
                    service = float(app.config.get("ROUTE_SERVICE_TIME_MINUTES", 0))
                    summary = summarise(since, until, legs, excluded, service)
                    print(json.dumps(summary, indent=2, default=str), file=result_out)
            finally:
                db.session.rollback()
    finally:
        sys.stdout = result_out


if __name__ == "__main__":
    main()
