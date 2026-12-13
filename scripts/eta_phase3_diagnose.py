"""Read-only: why the shadow engine's S1 windows are wide, why "today" promises slip a day, and what drives the change
messages. A companion to `eta_phase3_gate_report.py`, for the last 28 plan days.

Run on the prod server:

    docker compose exec -T business_app python - < scripts/eta_phase3_diagnose.py > eta_diagnose.json

It reads inside a read-only transaction that is rolled back, and prints JSON only: local times, minutes, counts and
internal delivery and driver user ids and roster hours. No names, phones, addresses or coordinates.

It judges exactly the orders the accuracy report judges (each order's first engine promise, the same exclusions), using
the report's own functions, and adds per order: when it was placed, E, the window, when it was delivered, how late
against E, whether it slipped to a later day, and the change messages the §4.9 rule would have sent, with their reasons.
"""

import json
import sys
from collections import Counter, defaultdict
from datetime import timedelta

_stdout = sys.stdout
sys.stdout = sys.stderr  # app start-up prints; only the JSON goes to the real stdout
from business_app import create_app, db  # noqa: E402

app = create_app()


def _local(instant):
    from business_app.utils.timezone_utils import ensure_utc, utc_to_local
    from shared.constants import DISPLAY_TIMEZONE

    return utc_to_local(ensure_utc(instant), DISPLAY_TIMEZONE) if instant is not None else None


def _stamp(instant):
    local = _local(instant)
    return local.strftime("%Y-%m-%d %H:%M") if local is not None else None


def _quantiles(values):
    from business_app.services.eta_plan.common import percentile

    if not values:
        return None
    return {f"p{int(q * 100)}": round(percentile(values, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)} | {"n": len(values)}


with app.app_context():
    db.session.execute(db.text("SET TRANSACTION READ ONLY"))
    from business_app.models.delivery_promise import DeliveryPromise
    from business_app.models.eta_model_fit import EtaModelFit
    from business_app.services.eta_plan import report as R
    from business_app.services.eta_plan.calibration import actual_arrivals
    from business_app.services.eta_plan.changes import messages_that_would_send
    from business_app.services.eta_plan.common import minutes_between
    from business_app.services.eta_plan.scope import engine_rows_filter
    from business_app.utils.local_windows import local_date, work_day_bounds, work_day_of
    from business_app.utils.timezone_utils import ensure_utc, ensure_utc_or_none, get_utc_now

    now = get_utc_now()
    today = local_date(now)
    start = today - timedelta(days=27)
    range_from, range_to = work_day_bounds(start)[0], work_day_bounds(today)[1]

    firsts = R._first_promises(range_from, range_to)
    deliveries = R._deliveries({first.delivery_id for first in firsts})
    dated_ids = R._dated_order_ids(range_from, range_to) | {
        d.order_id
        for d in deliveries.values()
        if R._held_for_release(d.order.created_at, d.order.delivery_date, d.created_at)
    }
    arrivals = actual_arrivals(deliveries)
    judged = []
    for first in firsts:
        delivery = deliveries[first.delivery_id]
        if delivery.order_id in dated_ids:
            continue
        if R._category(delivery, first, arrivals.get(delivery.id), now) is None:
            judged.append((delivery, first, arrivals.get(delivery.id)))

    ids = [first.delivery_id for _, first, _ in judged]
    set_off = R._first_set_off(ids)
    rows_by_delivery = defaultdict(list)
    if ids:
        for row in (
            DeliveryPromise.query.filter(DeliveryPromise.delivery_id.in_(ids), engine_rows_filter())
            .order_by(DeliveryPromise.computed_at, DeliveryPromise.id)
            .all()
        ):
            rows_by_delivery[row.delivery_id].append(row)

    # The last delivered tap of each plan day, by anyone's own driver: when the fleet actually stopped that day.
    last_drop = {}
    promised_ids = {
        delivery_id
        for (delivery_id,) in db.session.query(DeliveryPromise.delivery_id)
        .filter(DeliveryPromise.computed_at >= range_from)
        .distinct()
    }
    for arrival in actual_arrivals(promised_ids).values():
        day = work_day_of(arrival)
        last_drop[day] = max(last_drop.get(day, arrival), arrival)

    out_rows = []
    late_all, late_same_day, late_rolled = [], [], []
    reasons = Counter()
    messages_per_order = Counter()
    rows_per_order = []
    for delivery, first, arrival in judged:
        expected = ensure_utc_or_none(first.expected_at)
        window_start = ensure_utc_or_none(first.window_start)
        window_end = ensure_utc(first.window_end)
        until = set_off.get(delivery.id) or arrival or now
        sent = messages_that_would_send(rows_by_delivery[delivery.id], until=until)
        messages_per_order[min(len(sent), 4)] += 1
        reasons.update(message.reason for message in sent)
        rows_per_order.append(len(rows_by_delivery[delivery.id]))
        late = minutes_between(expected, arrival) if expected is not None and arrival is not None else None
        rolled = arrival is not None and expected is not None and local_date(arrival) > local_date(expected)
        if late is not None:
            late_all.append(late)
            (late_rolled if rolled else late_same_day).append(late)
        plan_day = work_day_of(expected) if expected is not None else None
        out_rows.append(
            {
                "delivery_id": delivery.id,
                "placed": _stamp(delivery.order.created_at),
                "first_computed": _stamp(first.computed_at),
                "day_kind": first.day_kind,
                "expected": _stamp(expected),
                "window": [_stamp(window_start), _stamp(window_end)],
                "window_minutes": round(minutes_between(window_start, window_end)) if window_start else None,
                "stops_ahead": first.stops_ahead,
                "started": first.day_started,
                "drivers_working": first.drivers_working,
                "customer_window": [
                    str(delivery.order.delivery_window_start) if delivery.order.delivery_window_start else None,
                    str(delivery.order.delivery_window_end) if delivery.order.delivery_window_end else None,
                ],
                "delivered": _stamp(arrival),
                "late_vs_expected_min": round(late) if late is not None else None,
                "kept": arrival is not None and arrival <= window_end,
                "slipped_a_day": rolled,
                "fleet_last_drop_that_plan_day": _stamp(last_drop.get(plan_day)) if plan_day else None,
                "engine_rows": len(rows_by_delivery[delivery.id]),
                "messages": [[_stamp(m.at), m.reason] for m in sent],
            }
        )

    # Per plan day and driver: when they really started and stopped (their own picked_up / delivered taps), next to the
    # start and end the engine assumed for them that day (`supply._typical_times`, R3: the median first pickup and the
    # 75th-percentile last drop of their recent days, before roster capping), and their roster hours as they are now.
    from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
    from business_app.services.eta_plan.common import moved_into
    from business_app.services.eta_plan.supply import _typical_times
    from shared.enums import DeliveryStatus

    def _clock(minutes):
        if minutes is None:
            return None
        minutes = round(minutes)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"  # past local midnight of the plan day; may pass 24:00

    def _since_midnight(instant, day):
        local = _local(instant)
        return (local.date() - day).days * 1440 + local.hour * 60 + local.minute

    real = defaultdict(lambda: {"first_pickup": None, "last_drop": None, "delivered": 0})
    for driver_id, status, changed_at in (
        db.session.query(
            DeliveryStatusHistory.changed_by, DeliveryStatusHistory.new_status, DeliveryStatusHistory.changed_at
        )
        .join(Delivery, Delivery.id == DeliveryStatusHistory.delivery_id)
        .filter(
            DeliveryStatusHistory.changed_by == Delivery.delivery_person_id,
            moved_into(DeliveryStatusHistory, DeliveryStatus.PICKED_UP)
            | moved_into(DeliveryStatusHistory, DeliveryStatus.DELIVERED),
            DeliveryStatusHistory.changed_at >= range_from,
            DeliveryStatusHistory.changed_at < range_to,
        )
    ):
        at = ensure_utc(changed_at)
        day = work_day_of(at)
        entry = real[(day, driver_id)]
        minutes = _since_midnight(at, day)
        if status is DeliveryStatus.PICKED_UP:
            entry["first_pickup"] = min(
                minutes, entry["first_pickup"] if entry["first_pickup"] is not None else minutes
            )
        else:
            entry["last_drop"] = max(minutes, entry["last_drop"] if entry["last_drop"] is not None else minutes)
            entry["delivered"] += 1
    roster = {
        person.user_id: {
            "hours": f"{person.working_hours_start}-{person.working_hours_end}",
            "active": person.is_active,
            "available": person.is_available,
        }
        for person in DeliveryPerson.query.all()
    }
    typical_by_day = {}
    driver_days = []
    for day, driver_id in sorted(real):
        if day not in typical_by_day:
            typical_by_day[day] = _typical_times(day)
        typical = typical_by_day[day]
        entry = real[(day, driver_id)]
        driver_days.append(
            {
                "plan_day": day.isoformat(),
                "driver_id": driver_id,
                "real_first_pickup": _clock(entry["first_pickup"]),
                "real_last_drop": _clock(entry["last_drop"]),
                "delivered": entry["delivered"],
                "engine_typical_start": _clock(typical.starts.get(driver_id, typical.fleet_start)),
                "engine_typical_end": _clock(typical.ends.get(driver_id, typical.fleet_end)),
                "engine_used_fleet_times": driver_id not in typical.ends,
                "roster_now": roster.get(driver_id),
            }
        )

    fits = [
        {
            "fitted_at": _stamp(fit.fitted_at),
            "data_from": _stamp(fit.data_from),
            "data_to": _stamp(fit.data_to),
            "window_buckets": (fit.params or {}).get("window_buckets"),
            "rows_used": fit.rows_used,
            "kept_previous": fit.kept_previous,
        }
        for fit in EtaModelFit.query.order_by(EtaModelFit.fitted_at).all()
    ]
    out = {
        "generated_at": now.isoformat(),
        "range": [start.isoformat(), today.isoformat()],
        "summary": {
            "judged": len(judged),
            "late_vs_expected_minutes": {
                "all": _quantiles(late_all),
                "same_day": _quantiles(late_same_day),
                "slipped_a_day": _quantiles(late_rolled),
            },
            "slipped_a_day_share": round(len(late_rolled) / len(late_all), 3) if late_all else None,
            "messages_per_order": {str(k) if k < 4 else "4+": v for k, v in sorted(messages_per_order.items())},
            "message_reasons": dict(reasons),
            "engine_rows_per_order": _quantiles(rows_per_order),
        },
        "fits": fits,
        "driver_days": driver_days,
        "rows": out_rows,
    }
    db.session.rollback()

sys.stdout = _stdout
print(json.dumps(out, indent=2, default=str))
