"""The daily van-stock digest and the nightly integrity check (spec 2026-11-18 §6.21).

`VanStockDigest.post` is `van_stock.daily_digest`'s run (beat 09:00 Tashkent): one Slack post listing, for the previous
Tashkent day of the one clock (`local_day_bounds`), every §6.21 item, or nothing at all when there is nothing to list.
Its ages (24 h unanswered, 7 days, 30 days, the days left to a charge deadline) are measured from the same instant.

1. Yesterday's receipts, founds, loads, returns, corrections and write-offs, each with who recorded it (a load the
   office pushed by a case decision is `StockLoad.flagged`: ⚠️; an admin deciding a case he is party to: 🚩).
2. Yesterday's handovers: who opened a trip on which van after whom, with the handover count or "nothing on record".
3. Yesterday's van-to-van transfers (sent, or rejected, yesterday), rejected ones marked ❌.
4. Yesterday's "Not company stock" decisions, ⚠️.
5. Active accessories at or below "Alert at" (the one rule, `stock_ownership.stock_status_clause`).
6. Open cases, with the days left to a van shortage's charge deadline.
7. Counts, loads (returns, corrections) and transfers unanswered after `STOCK_UNANSWERED_DIGEST_HOURS`. A count or a
   load that waits for former staff is left out: they can never answer.
8. Recounts pending, and yesterday's recounts an admin made of his own count (🚩).
9. Vans holding units with no count for `VAN_COUNT_STALE_DAYS`.
10. The warehouse, holding units, not counted for `WAREHOUSE_COUNT_STALE_DAYS`.
11. Over-promised accessories (more on open orders than held).
12. Integrity drift (`StockIntegrity.drift`).

Every section runs a fixed number of statements, never one per van, product or row.

`StockIntegrity.post` is `van_stock.integrity_check`'s run (beat 03:30 Tashkent): it reports drift and fixes nothing.
Slack text is English and internal, in the house style of `alerts.py`.
"""

import os
from datetime import timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from sqlalchemy import and_, case, func, or_, select

from business_app import db
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import (
    StockCase,
    StockCount,
    StockHolding,
    StockLoad,
    StockMovement,
    StockTransfer,
    StockTransferLine,
)
from business_app.models.vehicle import Vehicle
from business_app.services.bottle_notifications import _slack_text
from business_app.services.staff_departure.former import former_staff_clause
from business_app.services.stock_ownership import stock_status_clause
from business_app.services.van_stock.alerts import ADMIN_STOCK_PATH, CASE_KIND_LABELS, admin_site, local_time, van_text
from business_app.services.van_stock.counts import StockCounts, count_lines
from business_app.services.van_stock.ledger import StockBalances
from business_app.services.van_stock_service import VanStockService, labels_by_id
from business_app.utils import slack_alerts, timezone_utils
from business_app.utils.local_windows import local_date, local_day_bounds
from shared.enums import (
    StockCaseDecision,
    StockCaseStatus,
    StockCountKind,
    StockLoadKind,
    StockMovementType,
    StockPlace,
    StockTransferStatus,
)
from shared.settings import get_setting

# The movements the digest lists as yesterday's recorded work, in the spec's order.
_RECORDED = (
    StockMovementType.RECEIPT.value,
    StockMovementType.FOUND.value,
    StockMovementType.LOAD.value,
    StockMovementType.RETURN.value,
    StockMovementType.CORRECTION.value,
    StockMovementType.WRITE_OFF.value,
)

_LOAD_WORDS = {
    StockLoadKind.LOAD.value: ("🚚 Load", "onto"),
    StockLoadKind.RETURN.value: ("↩️ Return", "from"),
    StockLoadKind.CORRECTION.value: ("✏️ Correction", "onto"),
}

_TRANSFER_OUTCOMES = {
    StockTransferStatus.PENDING.value: "not answered yet",
    StockTransferStatus.RECEIVED.value: "received",
    StockTransferStatus.DIFFERENT.value: "received with a difference",
    StockTransferStatus.REJECTED.value: "rejected",
    StockTransferStatus.CANCELLED.value: "cancelled",
}

_COUNT_WORDS = {
    StockCountKind.OFFICE.value: "count",
    StockCountKind.HANDOVER.value: "handover count",
    StockCountKind.RECOUNT.value: "recount",
}

# Places outside the company's stock: units come in from them and leave to them. Every other place is inside.
_OUTSIDE_PLACES = (StockPlace.OUTSIDE.value, StockPlace.ORDER.value, StockPlace.WRITTEN_OFF.value)


class _Window(NamedTuple):
    """The digest's day and its one instant: `[start, end)` is the previous Tashkent day of `now`."""

    now: Any
    day: Any
    start: Any
    end: Any

    def has(self, column):
        return and_(column >= self.start, column < self.end)


def _window() -> _Window:
    now = timezone_utils.get_utc_now()
    day = local_date(now) - timedelta(days=1)
    start, end = local_day_bounds(day)
    return _Window(now, day, start, end)


def _when(value) -> str:
    return local_time(value).strftime("%Y-%m-%d %H:%M")


def _date(value) -> str:
    return local_time(value).strftime("%Y-%m-%d")


def _people(ids: Iterable[Optional[int]]) -> Dict[int, str]:
    return labels_by_id(User, ids, lambda u: _slack_text(u.full_name or f"user {u.id}"))


def _products(ids: Iterable[Optional[int]]) -> Dict[int, str]:
    return labels_by_id(Product, ids, lambda p: _slack_text(p.name))


def _vans(ids: Iterable[Optional[int]]) -> Dict[int, str]:
    return labels_by_id(Vehicle, ids, van_text)


def _place(place: str, vehicle_id: Optional[int], vans: Dict[int, str]) -> str:
    if place == StockPlace.VEHICLE.value:
        return vans.get(vehicle_id, "a van")
    return {
        StockPlace.WAREHOUSE.value: "the warehouse",
        StockPlace.TRANSIT.value: "in transit",
        StockPlace.CASE.value: "a case",
        StockPlace.UNPLACED.value: "no van",
    }.get(place, place.replace("_", " "))


def _by(name: Optional[str]) -> str:
    return f" — by {name or 'nobody on record'}"


def _items(pairs: Iterable[tuple]) -> str:
    return ", ".join(f"{name} ×{quantity}" for name, quantity in pairs)


class Drift(NamedTuple):
    """One accessory whose log and places disagree: what the log says is inside (in from outside, minus out to an
    order, written off or outside), what the places hold, and what sits `unplaced` (always 0 when the log is sound)."""

    product_id: int
    name: str
    logged: int
    held: int
    unplaced: int


class StockIntegrity:
    @staticmethod
    def drift() -> List[Drift]:
        """Every accessory (retired ones too) whose ledger does not add up, read-only.

        For each: receipts + founds - deliveries - write-offs - cancelled founds (every movement in from `outside`,
        minus every movement out to an `order`, `written_off` or `outside`), against warehouse + every van + every
        open case's units + every pending transfer's lines; and the units `unplaced` must net to 0 (a found there is
        delivered at once). Six statements, whatever the number of products."""
        products = VanStockService.accessories()
        ids = [p.id for p in products]
        if not ids:
            return []
        inbound = and_(StockMovement.from_place.in_(_OUTSIDE_PLACES), StockMovement.to_place.not_in(_OUTSIDE_PLACES))
        outbound = and_(StockMovement.from_place.not_in(_OUTSIDE_PLACES), StockMovement.to_place.in_(_OUTSIDE_PLACES))
        logged = {
            row.product_id: row
            for row in db.session.query(
                StockMovement.product_id,
                func.sum(case((inbound, StockMovement.quantity), (outbound, -StockMovement.quantity), else_=0)).label(
                    "logged"
                ),
                func.sum(
                    case(
                        (StockMovement.to_place == StockPlace.UNPLACED.value, StockMovement.quantity),
                        (StockMovement.from_place == StockPlace.UNPLACED.value, -StockMovement.quantity),
                        else_=0,
                    )
                ).label("unplaced"),
            )
            .filter(StockMovement.product_id.in_(ids))
            .group_by(StockMovement.product_id)
            .all()
        }
        warehouse = StockBalances.held(ids, StockPlace.WAREHOUSE)
        vans = StockBalances.held(ids, StockPlace.VEHICLE)
        cases = StockBalances.in_cases(ids)
        transit = StockBalances.in_transit(ids)
        drifts = []
        for product in products:
            row = logged.get(product.id)
            ledger = int(row.logged or 0) if row is not None else 0
            unplaced = int(row.unplaced or 0) if row is not None else 0
            held = warehouse[product.id] + vans[product.id] + cases[product.id] + transit[product.id]
            if ledger != held or unplaced:
                drifts.append(Drift(product.id, _slack_text(product.name), ledger, held, unplaced))
        return drifts

    @staticmethod
    def line(drift: Drift) -> str:
        unplaced = f", {drift.unplaced} unplaced" if drift.unplaced else ""
        return f"🧮 Integrity drift: {drift.name} — the log says {drift.logged}, the places hold {drift.held}{unplaced}"

    @staticmethod
    def post() -> int:
        """`van_stock.integrity_check`'s run: one Slack post listing every drifting accessory, or none. Fixes nothing.
        Returns how many drift."""
        drifts = StockIntegrity.drift()
        if drifts:
            timestamp = local_time(timezone_utils.get_utc_now()).strftime("%Y-%m-%d %H:%M:%S %z")
            slack_alerts.send_slack_alert(
                "\n".join(
                    [
                        f"🧮 *Van stock integrity check* — {len(drifts)} product(s) drift; nothing was changed",
                        *(StockIntegrity.line(d) for d in drifts),
                        f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}",
                        f"Action: {admin_site()}{ADMIN_STOCK_PATH}",
                    ]
                )
            )
        return len(drifts)


class VanStockDigest:
    # --- 1. Yesterday's recorded work -------------------------------------------------------------------------------

    @staticmethod
    def _recorded(w: _Window) -> List[str]:
        rows = (
            db.session.query(StockMovement, StockLoad)
            .outerjoin(StockLoad, StockLoad.id == StockMovement.load_id)
            .filter(w.has(StockMovement.occurred_at), StockMovement.movement_type.in_(_RECORDED))
            .order_by(StockMovement.occurred_at, StockMovement.id)
            .all()
        )
        movements = [m for m, _load in rows]
        products = _products(m.product_id for m in movements)
        people = _people(m.actor_user_id for m in movements)
        vans = _vans(v for m in movements for v in (m.from_vehicle_id, m.to_vehicle_id))
        by_type: Dict[str, List[str]] = {kind: [] for kind in _RECORDED}
        loads: Dict[int, List] = {}
        for movement, stock_load in rows:
            if stock_load is not None:
                loads.setdefault(stock_load.id, [stock_load, movement, []])[2].append(
                    (products.get(movement.product_id), movement.quantity)
                )
                continue
            by_type[movement.movement_type].append(VanStockDigest._movement_line(movement, products, people, vans))
        for stock_load, first, lines in loads.values():
            word, toward = _LOAD_WORDS[stock_load.kind]
            van = vans.get(stock_load.vehicle_id, "a van")
            case_ref = f" (case #{stock_load.case_id})" if stock_load.case_id is not None else ""
            by = _by(people.get(first.actor_user_id))
            text = f"{word} #{stock_load.id} {toward} {van}{case_ref}: {_items(lines)}{by}"
            if stock_load.flagged:
                text = f"⚠️ {text}"
            by_type[first.movement_type].append(text + VanStockDigest._own(first))
        return [line for kind in _RECORDED for line in by_type[kind]]

    @staticmethod
    def _own(movement: StockMovement) -> str:
        return " 🚩 decided on his own case" if movement.flagged_self else ""

    @staticmethod
    def _movement_line(m: StockMovement, products, people, vans) -> str:
        item = f"{products.get(m.product_id)} ×{m.quantity}"
        source = _place(m.from_place, m.from_vehicle_id, vans)
        target = _place(m.to_place, m.to_vehicle_id, vans)
        case_ref = f" (case #{m.case_id})" if m.case_id is not None else ""
        if m.movement_type == StockMovementType.RECEIPT.value:
            text = f"📥 Receipt: {item} into {target}"
        elif m.movement_type == StockMovementType.FOUND.value:
            text = f"🔎 Found: {item} on {target}{case_ref}"
        elif m.movement_type == StockMovementType.WRITE_OFF.value:
            reason = f", {m.reason.replace('_', ' ')}" if m.reason else ""
            text = f"🗑 Write-off: {item} from {source}{case_ref}{reason}"
        else:
            text = f"✏️ {m.movement_type.replace('_', ' ').capitalize()}: {item}, {source} → {target}{case_ref}"
        return text + _by(people.get(m.actor_user_id)) + VanStockDigest._own(m)

    # --- 2. Yesterday's handovers -----------------------------------------------------------------------------------

    @staticmethod
    def _handovers(w: _Window) -> List[str]:
        changed, query = StockCounts.handover_trips()
        rows = query.filter(w.has(changed.c.started_at)).order_by(changed.c.started_at, changed.c.trip_id).all()
        if not rows:
            return []
        counts = {
            count.incoming_session_id: count
            for count in StockCount.query.filter(
                StockCount.kind == StockCountKind.HANDOVER.value,
                StockCount.incoming_session_id.in_([row.trip_id for row in rows]),
            ).all()
        }
        lines = count_lines(count.id for count in counts.values())
        people = _people(i for row in rows for i in (row.driver_id, row.previous_driver_id))
        vans = _vans(row.vehicle_id for row in rows)
        out = []
        for row in rows:
            count = counts.get(row.trip_id)
            if count is None:
                result = "nothing on record"
            else:
                counted = "; ".join(
                    f"{_slack_text(product.name)} {line.counted} counted, {line.expected} on record"
                    for line, product in lines[count.id]
                )
                result = f"handover count #{count.id}: {counted}"
            out.append(
                f"🔁 Handover: {people.get(row.driver_id)} opened a trip on {vans.get(row.vehicle_id)} after "
                f"{people.get(row.previous_driver_id)} — {result}"
            )
        return out

    # --- 3. Yesterday's transfers -----------------------------------------------------------------------------------

    @staticmethod
    def _transfers(w: _Window) -> List[str]:
        transfers = (
            StockTransfer.query.filter(
                or_(
                    w.has(StockTransfer.sent_at),
                    and_(StockTransfer.status == StockTransferStatus.REJECTED.value, w.has(StockTransfer.answered_at)),
                )
            )
            .order_by(StockTransfer.sent_at, StockTransfer.id)
            .all()
        )
        if not transfers:
            return []
        lines: Dict[int, List[tuple]] = {t.id: [] for t in transfers}
        for name, transfer_id, sent in (
            db.session.query(Product.name, StockTransferLine.transfer_id, StockTransferLine.sent)
            .join(StockTransferLine, StockTransferLine.product_id == Product.id)
            .filter(StockTransferLine.transfer_id.in_(list(lines)))
            .order_by(Product.name, Product.id)
            .all()
        ):
            lines[transfer_id].append((_slack_text(name), sent))
        people = _people(i for t in transfers for i in (t.sender_user_id, t.receiver_user_id))
        vans = _vans(v for t in transfers for v in (t.from_vehicle_id, t.to_vehicle_id))
        out = []
        for t in transfers:
            rejected = t.status == StockTransferStatus.REJECTED.value
            onto = f" ({vans.get(t.to_vehicle_id)})" if t.to_vehicle_id is not None else ""
            out.append(
                f"{'❌' if rejected else '🔀'} Transfer #{t.id}: {people.get(t.sender_user_id)} "
                f"({vans.get(t.from_vehicle_id)}) → {people.get(t.receiver_user_id)}{onto}: {_items(lines[t.id])} — "
                f"{_TRANSFER_OUTCOMES[t.status]}"
            )
        return out

    # --- 4. Yesterday's "Not company stock" decisions -----------------------------------------------------------------

    @staticmethod
    def _not_company_stock(w: _Window) -> List[str]:
        cases = (
            StockCase.query.filter(
                StockCase.decision == StockCaseDecision.NOT_COMPANY_STOCK.value, w.has(StockCase.decided_at)
            )
            .order_by(StockCase.decided_at, StockCase.id)
            .all()
        )
        if not cases:
            return []
        products = _products(c.product_id for c in cases)
        people = _people(i for c in cases for i in (c.driver_id, c.decided_by_user_id))
        vans = _vans(c.vehicle_id for c in cases)
        return [
            f"⚠️ Not company stock: case #{c.id} {products.get(c.product_id)} ×{c.quantity}, "
            f"{vans.get(c.vehicle_id, 'no van')}, driver {people.get(c.driver_id, 'none')} — decided by "
            f"{people.get(c.decided_by_user_id)}{' 🚩 his own case' if c.flagged_self else ''}"
            for c in cases
        ]

    # --- 5 and 11. Alert at, over-promised ------------------------------------------------------------------------

    @staticmethod
    def _availability() -> List[str]:
        products = VanStockService.accessories()
        if not products:
            return []
        available = VanStockService.sellable_many(p.id for p in products)
        at_or_below = {
            p.id
            for p in Product.query.filter(
                Product.is_accessory,
                Product.is_active.is_(True),
                or_(stock_status_clause("low_stock"), stock_status_clause("out_of_stock")),
            ).with_entities(Product.id)
        }
        out = []
        for p in products:
            # An over-promised product is listed once, as over-promised.
            if p.id in at_or_below and available[p.id] >= 0:
                out.append(
                    f"📉 At or below Alert at: {_slack_text(p.name)} — {available[p.id]} available, "
                    f"Alert at {p.min_stock_level or 0}"
                )
        for p in products:
            if available[p.id] < 0:
                out.append(
                    f"🔴 Over-promised: {_slack_text(p.name)} — {-available[p.id]} more on open orders than held"
                )
        return out

    # --- 6. Open cases ----------------------------------------------------------------------------------------------

    @staticmethod
    def _open_cases(w: _Window) -> List[str]:
        cases = (
            StockCase.query.filter(StockCase.status == StockCaseStatus.OPEN.value)
            .order_by(StockCase.discovered_at, StockCase.id)
            .all()
        )
        if not cases:
            return []
        case_vans = VanStockService.case_vans_many(cases)
        products = _products(c.product_id for c in cases)
        people = _people(i for c in cases for i in (c.driver_id, c.second_driver_id))
        vans = _vans(v for pair in case_vans.values() for v in pair)
        today = local_date(w.now)
        out = []
        for c in cases:
            from_id, to_id = case_vans[c.id]
            where = vans.get(from_id, "the warehouse") if to_id is None else f"{vans.get(from_id)} → {vans.get(to_id)}"
            who = ", ".join(people[i] for i in (c.driver_id, c.second_driver_id) if i in people) or "none"
            if c.charge_deadline is not None:
                days = (c.charge_deadline - today).days
                left = f"{days} days left to charge" if days >= 0 else f"charge deadline passed {-days} days ago"
            else:
                left = f"open since {_date(c.discovered_at)}"
            out.append(
                f"📂 Open case #{c.id} {CASE_KIND_LABELS[c.kind]}: {products.get(c.product_id)} ×{c.quantity}, "
                f"{where}, driver {who} — {left}"
            )
        return out

    # --- 7. Unanswered after 24 h -----------------------------------------------------------------------------------

    @staticmethod
    def _unanswered(w: _Window) -> List[str]:
        hours = get_setting("STOCK_UNANSWERED_DIGEST_HOURS")
        cutoff = w.now - timedelta(hours=hours)
        counts = (
            StockCount.query.join(User, User.id == StockCount.answering_driver_id)
            .filter(StockCount.awaiting_answer_clause(), StockCount.counted_at <= cutoff, ~former_staff_clause())
            .order_by(StockCount.counted_at, StockCount.id)
            .all()
        )
        loads = (
            StockLoad.query.join(User, User.id == StockLoad.accountable_driver_id)
            .filter(StockLoad.answer.is_(None), StockLoad.created_at <= cutoff, ~former_staff_clause())
            .order_by(StockLoad.created_at, StockLoad.id)
            .all()
        )
        transfers = (
            StockTransfer.query.filter(
                StockTransfer.status == StockTransferStatus.PENDING.value, StockTransfer.sent_at <= cutoff
            )
            .order_by(StockTransfer.sent_at, StockTransfer.id)
            .all()
        )
        if not (counts or loads or transfers):
            return []
        people = _people(
            [c.answering_driver_id for c in counts]
            + [load.accountable_driver_id for load in loads]
            + [t.receiver_user_id for t in transfers]
        )
        vans = _vans([c.vehicle_id for c in counts] + [load.vehicle_id for load in loads])
        out = [
            f"⏳ Unanswered {hours} h: {_COUNT_WORDS[c.kind]} #{c.id} of {vans.get(c.vehicle_id, 'the warehouse')} — "
            f"{people.get(c.answering_driver_id)}, counted {_when(c.counted_at)}"
            for c in counts
        ]
        out += [
            f"⏳ Unanswered {hours} h: {load.kind} #{load.id} of {vans.get(load.vehicle_id)} — "
            f"{people.get(load.accountable_driver_id)}, recorded {_when(load.created_at)}"
            for load in loads
        ]
        out += [
            f"⏳ Unanswered {hours} h: transfer #{t.id} — {people.get(t.receiver_user_id)}, sent {_when(t.sent_at)}"
            for t in transfers
        ]
        return out

    # --- 8. Recounts ----------------------------------------------------------------------------------------------

    @staticmethod
    def _recounts(w: _Window) -> List[str]:
        pending = (
            StockCount.query.filter(StockCount.recount_pending.is_(True))
            .order_by(StockCount.counted_at, StockCount.id)
            .all()
        )
        own = (
            StockCount.query.filter(StockCount.flagged_self.is_(True), w.has(StockCount.counted_at))
            .order_by(StockCount.counted_at, StockCount.id)
            .all()
        )
        if not (pending or own):
            return []
        people = _people(i for c in pending + own for i in (c.answering_driver_id, c.counter_user_id))
        vans = _vans(c.vehicle_id for c in pending + own)
        out = [
            f"🔁 Recount pending: {_COUNT_WORDS[c.kind]} #{c.id} of {vans.get(c.vehicle_id, 'the warehouse')} — "
            f"{people.get(c.answering_driver_id)} disagreed"
            for c in pending
        ]
        out += [
            f"🚩 Own recount: #{c.id} of {vans.get(c.vehicle_id, 'the warehouse')} by {people.get(c.counter_user_id)}, "
            f"who made count #{c.recount_of_id}"
            for c in own
        ]
        return out

    # --- 9 and 10. Places not counted ---------------------------------------------------------------------------------

    @staticmethod
    def _uncounted(w: _Window) -> List[str]:
        held = (
            select(StockHolding.vehicle_id, func.sum(StockHolding.quantity).label("units"))
            .where(StockHolding.place == StockPlace.VEHICLE.value)
            .group_by(StockHolding.vehicle_id)
            .having(func.sum(StockHolding.quantity) > 0)
            .subquery()
        )
        last = (
            select(StockCount.vehicle_id, func.max(StockCount.counted_at).label("counted_at"))
            .where(StockCount.vehicle_id.isnot(None))
            .group_by(StockCount.vehicle_id)
            .subquery()
        )
        van_days = get_setting("VAN_COUNT_STALE_DAYS")
        van_cutoff = w.now - timedelta(days=van_days)
        vans = (
            db.session.query(Vehicle, held.c.units, last.c.counted_at)
            .join(held, held.c.vehicle_id == Vehicle.id)
            .outerjoin(last, last.c.vehicle_id == Vehicle.id)
            .filter(or_(last.c.counted_at.is_(None), last.c.counted_at < van_cutoff))
            .order_by(Vehicle.name, Vehicle.id)
            .all()
        )
        out = [
            f"🕐 No count for {van_days} days: {van_text(van)} holds {units} units — "
            f"{'last counted ' + _date(counted_at) if counted_at is not None else 'never counted'}"
            for van, units, counted_at in vans
        ]
        warehouse_units, warehouse_counted = db.session.query(
            select(func.coalesce(func.sum(StockHolding.quantity), 0))
            .where(StockHolding.place == StockPlace.WAREHOUSE.value)
            .scalar_subquery(),
            select(func.max(StockCount.counted_at)).where(StockCount.vehicle_id.is_(None)).scalar_subquery(),
        ).one()
        if warehouse_counted is not None:
            warehouse_counted = timezone_utils.ensure_utc(warehouse_counted)
        warehouse_days = get_setting("WAREHOUSE_COUNT_STALE_DAYS")
        warehouse_cutoff = w.now - timedelta(days=warehouse_days)
        if warehouse_units and (warehouse_counted is None or warehouse_counted < warehouse_cutoff):
            out.append(
                f"🏬 Warehouse not counted for {warehouse_days} days: holds {warehouse_units} units — "
                f"{'last counted ' + _date(warehouse_counted) if warehouse_counted is not None else 'never counted'}"
            )
        return out

    # --- The post -----------------------------------------------------------------------------------------------------

    @staticmethod
    def lines(w: Optional[_Window] = None) -> List[str]:
        """Every item line of the digest for the previous Tashkent day of the one clock, in §6.21's order."""
        w = w or _window()
        return [
            *VanStockDigest._recorded(w),
            *VanStockDigest._handovers(w),
            *VanStockDigest._transfers(w),
            *VanStockDigest._not_company_stock(w),
            *VanStockDigest._availability(),
            *VanStockDigest._open_cases(w),
            *VanStockDigest._unanswered(w),
            *VanStockDigest._recounts(w),
            *VanStockDigest._uncounted(w),
            *(StockIntegrity.line(d) for d in StockIntegrity.drift()),
        ]

    @staticmethod
    def post() -> int:
        """`van_stock.daily_digest`'s run: one Slack post of `lines()` under the day's heading, or nothing when there
        is nothing to list. Returns the number of item lines."""
        w = _window()
        lines = VanStockDigest.lines(w)
        if lines:
            timestamp = local_time(w.now).strftime("%Y-%m-%d %H:%M:%S %z")
            slack_alerts.send_slack_alert(
                "\n".join(
                    [
                        f"📋 *Van stock digest* — {w.day.isoformat()}",
                        *lines,
                        f"Time: {timestamp} | Env: {os.environ.get('FLASK_ENV', 'unknown')}",
                        f"Action: {admin_site()}{ADMIN_STOCK_PATH}",
                    ]
                )
            )
        return len(lines)
