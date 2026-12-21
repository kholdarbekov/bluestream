"""Blind counts of a van or the warehouse (spec 2026-11-18 §6.15), and the cases their differences open (§6.16).

The driver answers a count (`answer`): Agree leaves its cases for a manager (decidable now,
`StockCount.cases_decidable`); Disagree closes the count's open cases by themselves as superseded (a short count's units
go back to the van), marks the count `recount_pending` and tells Slack. A second office person recounts it (`submit`
with `recount_of_id`, refused through `VanStockService.recount_block`), or an admin his own count, flagged: the recount
is blind and final, its cases name the disputed count's driver, and he is told. The office may close a count its driver
has not answered (`close_answer`, spec 2026-12-16 §5.4): its cases are decidable now, a later answer is stale, and after
the commit the driver is told he no longer needs to answer it (`count_closed`).

The Count screen gets empty boxes, one per `VanStockService.count_products()` (every active accessory, and every
retired one still holding units), and never an expected figure (`dialog`). `submit` takes every accessory's product
row (`InventoryService.lock_product_rows`), refuses through
`VanStockService.count_block`, reads the expected figure = the place's balance under that lock, writes one line per
product and opens a case per differing product. A short van or warehouse moves the missing units into the case
(`CASE_KINDS_HOLDING_UNITS`); an over count moves nothing until a manager decides it. After the commit the van's
accountable driver is told the count (matches included) and every new case is announced (`VanStockAlerts`).

A driver opening a trip on a van another driver answers for, with units on record, makes the HANDOVER count (§6.18):
`submit` with `kind=HANDOVER`, in the open's transaction and under its locks (`VanStockTripOpen`). Its cases name the
outgoing driver, who answers it like an office count; after the open's commit he is told the count
(`handover_count`) and the incoming driver its result (`handover_result`, `announce_handover`). The Handovers tab
(`handovers`) lists the van trips where the driver changed, with that count or none.

`discovered_at` and `counted_at` are one instant of the one clock (`timezone_utils.get_utc_now()`), read once.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple

from dateutil.relativedelta import relativedelta

from sqlalchemy import func

from business_app import db
from business_app.models.bottle import DriverBottleSession
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockCount, StockCountLine
from business_app.models.vehicle import Vehicle
from business_app.serializers.sales_serializers import _iso
from business_app.serializers.van_stock_serializers import StockCountListQuery, StockHandoverListQuery
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.alerts import VanStockAlerts
from business_app.services.van_stock.ledger import CASE_KINDS_HOLDING_UNITS, StockBalances, StockLedger
from business_app.services.van_stock_service import VanStockService, labels_by_id, vehicle_ref
from business_app.services.vehicle_service import VehicleService
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError, NotFoundError
from business_app.utils.local_windows import local_date
from business_app.utils.transactions import transactional
from shared.enums import (
    StockCaseDecision,
    StockCaseKind,
    StockCaseStatus,
    StockCountAnswer,
    StockCountKind,
    StockMovementType,
    StockPlace,
)
from shared.settings import get_setting


def charge_deadline(discovered_at):
    """The last day a van shortage may be charged: the Tashkent date of discovery + `STOCK_CHARGE_DEADLINE_MONTHS`
    calendar months (clamped to the month's end). Months go on the local date, never on the UTC instant."""
    return local_date(discovered_at) + relativedelta(months=get_setting("STOCK_CHARGE_DEADLINE_MONTHS"))


def _case_kind(vehicle_id: Optional[int], difference: int) -> StockCaseKind:
    if vehicle_id is None:
        return StockCaseKind.WAREHOUSE_SHORT if difference < 0 else StockCaseKind.WAREHOUSE_OVER
    return StockCaseKind.VAN_SHORT if difference < 0 else StockCaseKind.VAN_OVER


def _place(vehicle_id: Optional[int]) -> StockPlace:
    return StockPlace.WAREHOUSE if vehicle_id is None else StockPlace.VEHICLE


def _vehicle(vehicle_id: Optional[int]) -> Optional[Vehicle]:
    """The van (404 `VEHICLE_NOT_FOUND` for an unknown id), or None for the warehouse."""
    return VehicleService.get(vehicle_id) if vehicle_id is not None else None


def _not_found() -> NotFoundError:
    return NotFoundError("Count not found", error_code="STOCK_COUNT_NOT_FOUND")


def _stale() -> ConflictError:
    return ConflictError(
        "This count was already answered or closed", conflict_type="stale", error_code="STOCK_ANSWER_STALE"
    )


def count_lines(count_ids: Iterable[int]) -> Dict[int, List[Tuple[StockCountLine, Product]]]:
    """`{count id: [(line, product)]}`, each count's lines in the page's product order."""
    ids = list(count_ids)
    found: Dict[int, List[Tuple[StockCountLine, Product]]] = {i: [] for i in ids}
    if not ids:
        return found
    rows = (
        db.session.query(StockCountLine, Product)
        .join(Product, Product.id == StockCountLine.product_id)
        .filter(StockCountLine.count_id.in_(ids))
        .order_by(Product.name, Product.id)
        .all()
    )
    for line, product in rows:
        found[line.count_id].append((line, product))
    return found


def _line_row(line: StockCountLine, product: Product) -> Dict[str, Any]:
    """One product of a count as the admin pages show it after submit: expected vs counted."""
    return {
        "product_id": product.id,
        "name": product.name,
        "expected": line.expected,
        "counted": line.counted,
        "difference": line.counted - line.expected,
    }


def _rows(counts: List[StockCount]) -> List[Dict[str, Any]]:
    """The published counts: expected vs counted per product, whether every product matched the record
    (`counts_differing`, the one rule) and the cases each opened (after submit only)."""
    lines = count_lines(c.id for c in counts)
    differing = VanStockService.counts_differing(c.id for c in counts)
    vans = {v.id: v for v in Vehicle.query.filter(Vehicle.id.in_({c.vehicle_id for c in counts} - {None})).all()}
    people = labels_by_id(
        User,
        (u for c in counts for u in (c.counter_user_id, c.answering_driver_id, c.answer_closed_by_user_id)),
        lambda u: u.person_label,
    )
    cases: Dict[int, List[StockCase]] = {c.id: [] for c in counts}
    for case in StockCase.query.filter(StockCase.count_id.in_(list(cases))).order_by(StockCase.id).all():
        cases[case.count_id].append(case)
    return [
        {
            "id": count.id,
            "kind": count.kind,
            "vehicle": vehicle_ref(vans.get(count.vehicle_id)),
            "counter_name": people.get(count.counter_user_id),
            "answering_driver_name": people.get(count.answering_driver_id),
            "counted_at": _iso(count.counted_at),
            "answer": count.answer,
            "can_close_answer": count.awaits_answer,
            "answer_closed": (
                None
                if count.answer_closed_at is None
                else {
                    "at": _iso(count.answer_closed_at),
                    "by_name": people.get(count.answer_closed_by_user_id),
                    "reason": count.answer_closed_reason,
                }
            ),
            "matched": count.id not in differing,
            # An admin's recount of his own count (spec §6.15): the stored flag the Slack alert and the digest read.
            "flagged_self": bool(count.flagged_self),
            "lines": [_line_row(line, product) for line, product in lines[count.id]],
            "cases": [
                {
                    "id": case.id,
                    "kind": case.kind,
                    "product_id": case.product_id,
                    "quantity": case.quantity,
                    "status": case.status,
                }
                for case in cases[count.id]
            ],
        }
        for count in counts
    ]


def _driver_lines(count: StockCount) -> List[Dict[str, Any]]:
    """A count as a driver's message shows it: the counted figure per product, and the record's figure only where it
    differs ("(qaydda 3)", spec §6.15)."""
    return [
        {
            "product_name": product.name,
            "counted": line.counted,
            "expected_if_different": line.expected if line.expected != line.counted else None,
        }
        for line, product in count_lines([count.id])[count.id]
    ]


def _count_recorded_payload(count: StockCount) -> Dict[str, Any]:
    """What the answering driver's `count_recorded` message shows (`_driver_lines`)."""
    vehicle = db.session.get(Vehicle, count.vehicle_id) if count.vehicle_id is not None else None
    counter = db.session.get(User, count.counter_user_id)
    return {
        "count_id": count.id,
        "kind": count.kind,
        "vehicle_name": vehicle.name if vehicle is not None else None,
        "plate_number": vehicle.plate_number if vehicle is not None else None,
        "counter_name": counter.full_name if counter is not None else None,
        "counted_at": _iso(count.counted_at),
        "lines": _driver_lines(count),
    }


def _handover_payloads(count: StockCount) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The handover count's two messages (spec §6.18): to the outgoing driver, who answers it (`handover_count`,
    answered through `POST /staff/stock/counts/<id>/answer`), and its result to the incoming driver who counted
    (`handover_result`)."""
    vehicle = db.session.get(Vehicle, count.vehicle_id)
    people = labels_by_id(User, (count.answering_driver_id, count.incoming_driver_id), lambda u: u.full_name)
    lines = _driver_lines(count)
    return (
        {
            "count_id": count.id,
            "vehicle_name": vehicle.name,
            "incoming_driver_name": people.get(count.incoming_driver_id),
            "lines": lines,
        },
        {
            "count_id": count.id,
            "vehicle_name": vehicle.name,
            "outgoing_driver_name": people.get(count.answering_driver_id),
            "lines": lines,
        },
    )


class StockCounts:
    @staticmethod
    def dialog(vehicle_id: Optional[int], actor_user_id: int, recount_of_id: Optional[int] = None) -> Dict[str, Any]:
        """`GET /admin/van-stock/counts/new`: the blind Count screen. The boxes and why a count (or, with
        `recount_of_id`, that recount) is refused now; never a balance or an expected figure."""
        vehicle = _vehicle(vehicle_id)
        return {
            "vehicle": vehicle_ref(vehicle),
            "products": [{"product_id": p.id, "name": p.name} for p in VanStockService.count_products()],
            "block_code": StockCounts._block(vehicle_id, actor_user_id, recount_of_id),
        }

    @staticmethod
    def submit(
        vehicle_id: Optional[int],
        lines: List[Dict[str, int]],
        actor_user_id: int,
        *,
        kind: StockCountKind = StockCountKind.OFFICE,
        recount_of_id: Optional[int] = None,
        answering_driver_id: Optional[int] = None,
        incoming_driver_id: Optional[int] = None,
        trip_id: Optional[int] = None,
    ) -> StockCount:
        """Record a blind count of a van (or the warehouse) and open its cases; tell the driver and Slack after the
        commit. With `recount_of_id` it is the recount of that disputed count (kind `recount`). Refused with 409
        `STOCK_ACTION_BLOCKED` and `details.block_code` (`recount_block`, `count_block`).

        `kind=HANDOVER` is the trip open's count (spec §6.18): `actor_user_id` and `incoming_driver_id` are the
        opener, `answering_driver_id` the outgoing driver (its cases name him), `trip_id` the trip being opened. It is
        written in the open's transaction, under the open's locks, and refused by nothing here: `open_block` decided
        the open under those same locks, and `count_block`'s codes are the office's (`STOCK_ACTION_BLOCKED`), never a
        driver route's. Nothing is told here: the open announces it after its own commit (`announce_handover`)."""
        if kind is StockCountKind.HANDOVER:
            if recount_of_id is not None:
                raise ValueError("A handover count is never a recount: it takes no recount_of_id")
            count, _case_ids = StockCounts._write(
                vehicle_id,
                lines,
                actor_user_id,
                kind,
                None,
                answering_driver_id=answering_driver_id,
                incoming_driver_id=incoming_driver_id,
                trip_id=trip_id,
            )
            return count
        if recount_of_id is not None:
            kind = StockCountKind.RECOUNT
        count, case_ids = StockCounts._record(vehicle_id, lines, actor_user_id, kind, recount_of_id)
        if count.answering_driver_id is not None:
            VanStockAlerts.push(count.answering_driver_id, "count_recorded", _count_recorded_payload(count))
        if count.flagged_self:
            VanStockAlerts.own_recount(count.id)
        for case_id in case_ids:
            VanStockAlerts.case_opened(case_id)
        return count

    @staticmethod
    @transactional
    def _record(
        vehicle_id: Optional[int],
        lines: List[Dict[str, int]],
        actor_user_id: int,
        kind: StockCountKind,
        recount_of_id: Optional[int],
    ) -> Tuple[StockCount, List[int]]:
        """An office count or a recount, in its own transaction (`_write`)."""
        return StockCounts._write(vehicle_id, lines, actor_user_id, kind, recount_of_id)

    @staticmethod
    def _write(
        vehicle_id: Optional[int],
        lines: List[Dict[str, int]],
        actor_user_id: int,
        kind: StockCountKind,
        recount_of_id: Optional[int],
        *,
        answering_driver_id: Optional[int] = None,
        incoming_driver_id: Optional[int] = None,
        trip_id: Optional[int] = None,
    ) -> Tuple[StockCount, List[int]]:
        """Write the count, its lines and its cases in the caller's transaction: `(count, new case ids)`."""
        now = timezone_utils.get_utc_now()
        _vehicle(vehicle_id)
        submitted = {line["product_id"]: line["counted"] for line in lines}
        handover = kind is StockCountKind.HANDOVER
        disputed = None
        if handover:
            # The open took exactly these rows at its step 1 (`VanStockTripOpen.lock_accessories`: `count_products()`,
            # which `open_block` matched the lines against): re-requested here, never a new row after the open's
            # DeliveryPerson rows.
            products = InventoryService.lock_product_rows(submitted)
        else:
            # Every accessory's row, retired ones too: whether one holds units (so gets a box) is settled under the
            # lock.
            products = InventoryService.lock_product_rows(
                {p.id for p in VanStockService.accessories()} | set(submitted)
            )
            disputed = StockCounts._lock_count(recount_of_id) if recount_of_id is not None else None
            block = StockCounts._block(vehicle_id, actor_user_id, recount_of_id, lines=lines)
            if block is not None:
                raise ConflictError(
                    "This count cannot be recorded now",
                    details={"block_code": block},
                    error_code="STOCK_ACTION_BLOCKED",
                )
        # Expected = the place's balance now, under the product locks: every writer of it holds the same rows.
        ids = sorted(submitted)
        if vehicle_id is None:
            expected = StockBalances.held(ids, StockPlace.WAREHOUSE)
        else:
            expected = StockBalances.on_vehicle(ids, vehicle_id)
        if disputed is not None:
            # The recount's cases name the disputed count's period driver, who is told; it settles the dispute.
            driver_id = disputed.answering_driver_id
            disputed.recount_pending = False
        elif handover:
            # The outgoing driver's period ends at this count: he answers it and its cases name him.
            driver_id = answering_driver_id
        else:
            driver_id = VanStockService.accountable_driver(vehicle_id) if vehicle_id is not None else None

        count = StockCount(
            vehicle_id=vehicle_id,
            kind=kind.value,
            counter_user_id=actor_user_id,
            answering_driver_id=driver_id,
            incoming_driver_id=incoming_driver_id,
            incoming_session_id=trip_id,
            counted_at=now,
            recount_of_id=recount_of_id,
            flagged_self=disputed is not None and VanStockService.is_own_recount(disputed, actor_user_id),
        )
        db.session.add(count)
        db.session.flush()
        case_ids = []
        for product_id in ids:
            db.session.add(
                StockCountLine(
                    count_id=count.id,
                    product_id=product_id,
                    expected=expected[product_id],
                    counted=submitted[product_id],
                )
            )
            difference = submitted[product_id] - expected[product_id]
            if difference:
                case_ids.append(
                    StockCounts._open_case(count, products[product_id], difference, driver_id, actor_user_id, now)
                )
        db.session.flush()
        return count, case_ids

    @staticmethod
    def _open_case(count, product, difference, driver_id, actor_user_id, now) -> int:
        """One case for one product's difference, naming the period's driver; a short count's units go into it."""
        case_kind = _case_kind(count.vehicle_id, difference)
        case = StockCase(
            kind=case_kind.value,
            product_id=product.id,
            vehicle_id=count.vehicle_id,
            driver_id=driver_id,
            opened_by_user_id=actor_user_id,
            count_id=count.id,
            quantity=abs(difference),
            discovered_at=now,
            unit_price=product.catalogue_unit_price,
            charge_deadline=charge_deadline(now) if case_kind is StockCaseKind.VAN_SHORT else None,
            status=StockCaseStatus.OPEN.value,
        )
        db.session.add(case)
        db.session.flush()
        if case.kind in CASE_KINDS_HOLDING_UNITS:
            StockLedger.move(
                product.id,
                case.quantity,
                StockMovementType.TO_CASE,
                from_place=_place(count.vehicle_id),
                from_vehicle_id=count.vehicle_id,
                to_place=StockPlace.CASE,
                actor_user_id=actor_user_id,
                count_id=count.id,
                case_id=case.id,
            )
        return case.id

    @staticmethod
    def _lock_count(count_id: int) -> Optional[StockCount]:
        """The count's row, held until the transaction ends, read fresh; None when there is no such count. Taken after
        the product rows (lock order: products, then the count)."""
        return (
            db.session.query(StockCount).filter(StockCount.id == count_id).with_for_update().populate_existing().first()
        )

    @staticmethod
    def _block(
        vehicle_id: Optional[int],
        actor_user_id: int,
        recount_of_id: Optional[int],
        *,
        lines: Optional[List[Dict[str, int]]] = None,
    ) -> Optional[str]:
        """Why this count is refused now, or None: for a recount, first `recount_block` (and the disputed count
        must be of this place), then the place's own `count_block` with that recount allowed past `recount_pending`."""
        if recount_of_id is not None:
            block = VanStockService.recount_block(recount_of_id, actor_user_id)
            if block is None and db.session.get(StockCount, recount_of_id).vehicle_id != vehicle_id:
                block = "not_disputed"
            if block is not None:
                return block
        return VanStockService.count_block(vehicle_id, actor_user_id, recount_of=recount_of_id, lines=lines)

    @staticmethod
    def announce_handover(trip_id: int) -> None:
        """After the trip open's commit: the outgoing driver gets the handover count to answer (`handover_count`), the
        incoming driver its result (`handover_result`), and each case it opened is announced. Nothing when the open
        took no count. Never raises for a publish (`VanStockAlerts`)."""
        count = StockCount.query.filter_by(incoming_session_id=trip_id, kind=StockCountKind.HANDOVER.value).first()
        if count is None:
            return
        to_outgoing, to_incoming = _handover_payloads(count)
        VanStockAlerts.push(count.answering_driver_id, "handover_count", to_outgoing)
        VanStockAlerts.push(count.incoming_driver_id, "handover_result", to_incoming)
        for case in StockCase.query.filter_by(count_id=count.id).order_by(StockCase.id).all():
            VanStockAlerts.case_opened(case.id)

    @staticmethod
    def answer(count_id: int, driver_user_id: int, answer: StockCountAnswer) -> StockCount:
        """`POST /staff/stock/counts/<id>/answer`: the answering driver agrees or disagrees, once.

        Disagree on an office or handover count supersedes its open cases (a short one's units go back to the van),
        sets `recount_pending` and tells Slack after the commit. A recount is final: its answer is only recorded.
        404 `STOCK_COUNT_NOT_FOUND` for a count that is not his; 409 `STOCK_ANSWER_STALE` for a second answer, for one
        after the office closed the count (`close_answer`), and for a Disagree once any case of the count has been
        decided.
        """
        count = StockCounts._answer(count_id, int(driver_user_id), answer)
        if answer is StockCountAnswer.DISAGREED and count.kind != StockCountKind.RECOUNT.value:
            VanStockAlerts.count_disputed(count.id)
        return count

    @staticmethod
    @transactional
    def _answer(count_id: int, driver_user_id: int, answer: StockCountAnswer) -> StockCount:
        count = db.session.get(StockCount, count_id)
        if count is None or count.answering_driver_id != driver_user_id:
            raise _not_found()
        supersede = answer is StockCountAnswer.DISAGREED and count.kind != StockCountKind.RECOUNT.value
        if supersede:
            # Every accessory's row first (lock order, as `_record`), then the count's own row.
            InventoryService.lock_product_rows({p.id for p in VanStockService.accessories()})
        count = StockCounts._lock_count(count_id)
        if not count.awaits_answer:
            raise _stale()
        if (
            supersede
            and StockCase.query.filter(
                StockCase.count_id == count_id, StockCase.status != StockCaseStatus.OPEN.value
            ).first()
        ):
            raise ConflictError(
                "A case of this count is already decided", conflict_type="stale", error_code="STOCK_ANSWER_STALE"
            )
        now = timezone_utils.get_utc_now()
        count.answer = answer.value
        count.answered_at = now
        if supersede:
            count.recount_pending = True
            open_cases = StockCase.query.filter_by(count_id=count_id, status=StockCaseStatus.OPEN.value)
            for case in open_cases.order_by(StockCase.id).all():
                if case.kind in CASE_KINDS_HOLDING_UNITS:
                    StockLedger.move(
                        case.product_id,
                        case.quantity,
                        StockMovementType.FROM_CASE,
                        from_place=StockPlace.CASE,
                        to_place=_place(count.vehicle_id),
                        to_vehicle_id=count.vehicle_id,
                        actor_user_id=driver_user_id,
                        count_id=count_id,
                        case_id=case.id,
                    )
                case.status = StockCaseStatus.SUPERSEDED.value
                case.decision = StockCaseDecision.SUPERSEDED.value
                case.decided_at = now
        db.session.flush()
        return count

    @staticmethod
    def close_answer(count_id: int, actor_user_id: int, reason: str) -> StockCount:
        """`POST /admin/van-stock/counts/<id>/close-answer`: the office stops waiting for the driver (spec 2026-12-16
        §5.4), before or after 24 hours. Its cases are decidable now; `answer` stays NULL, so nothing reads "agreed",
        and a charge still needs its evidence. No units move, so only the count's row is locked. 404
        `STOCK_COUNT_NOT_FOUND`; 409 `STOCK_ANSWER_STALE` unless the count waits for its driver (`awaits_answer`).

        After the commit the driver who was to answer it is told he no longer needs to (`count_closed`:
        `{id, vehicle_name, counted_at}`; the reason is the office's own note and is not sent), through
        `VanStockAlerts.push`, which never raises for the publish."""
        count = StockCounts._close_answer(count_id, actor_user_id, reason)
        vehicle = db.session.get(Vehicle, count.vehicle_id) if count.vehicle_id is not None else None
        payload = {
            "id": count.id,
            "vehicle_name": vehicle.name if vehicle is not None else None,
            "counted_at": _iso(count.counted_at),
        }
        VanStockAlerts.push(count.answering_driver_id, "count_closed", payload)
        return count

    @staticmethod
    @transactional
    def _close_answer(count_id: int, actor_user_id: int, reason: str) -> StockCount:
        count = StockCounts._lock_count(count_id)
        if count is None:
            raise _not_found()
        if not count.awaits_answer:
            raise _stale()
        count.answer_closed_at = timezone_utils.get_utc_now()
        count.answer_closed_by_user_id = actor_user_id
        count.answer_closed_reason = reason
        db.session.flush()
        return count

    @staticmethod
    def row(count: StockCount) -> Dict[str, Any]:
        """One count as the page shows it after submit: expected vs counted, and its cases."""
        return _rows([count])[0]

    @staticmethod
    def page(params: StockCountListQuery) -> Dict[str, Any]:
        """`GET /admin/van-stock/counts`: one page of counts, newest first, of one van, of the warehouse
        (`place=warehouse`) or of every place; `id` narrows it to that one count (the `?count=` deep link)."""
        query = StockCount.query
        if params.id is not None:
            query = query.filter(StockCount.id == params.id)
        if params.place == "warehouse":
            query = query.filter(StockCount.vehicle_id.is_(None))
        elif params.vehicle_id is not None:
            query = query.filter(StockCount.vehicle_id == params.vehicle_id)
        total = query.count()
        counts = (
            query.order_by(StockCount.counted_at.desc(), StockCount.id.desc())
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
            .all()
        )
        return {"items": _rows(counts), "page": params.page, "per_page": params.per_page, "total": total}

    @staticmethod
    def handover_trips(vehicle_id: Optional[int] = None):
        """THE "the driver changed on the van" rule: `(changed, query)`, where `changed` is the subquery of every trip
        on a van (or on `vehicle_id`) with its previous trip's driver on that van, by `started_at` then id (the order
        `accountable_driver` reads), and `query` selects its rows whose previous driver is another one. The Handovers
        tab and the daily digest read it."""
        trip = DriverBottleSession
        previous = func.lag(trip.driver_user_id).over(partition_by=trip.vehicle_id, order_by=(trip.started_at, trip.id))
        trips = db.session.query(
            trip.id.label("trip_id"),
            trip.vehicle_id.label("vehicle_id"),
            trip.started_at.label("started_at"),
            trip.driver_user_id.label("driver_id"),
            previous.label("previous_driver_id"),
        ).filter(trip.vehicle_id.isnot(None))
        if vehicle_id is not None:
            trips = trips.filter(trip.vehicle_id == vehicle_id)
        changed = trips.subquery()
        query = db.session.query(changed).filter(
            changed.c.previous_driver_id.isnot(None), changed.c.previous_driver_id != changed.c.driver_id
        )
        return changed, query

    @staticmethod
    def handovers(params: StockHandoverListQuery) -> Dict[str, Any]:
        """`GET /admin/van-stock/handovers`, the Handovers tab: one page, newest first, of the trips on a van (or on
        `vehicle_id`) whose previous trip on that van, by `started_at` then id (the order `accountable_driver` reads),
        had another driver. Each row: `{trip_id, vehicle, started_at, driver, previous_driver, count,
        nothing_on_record}` with the handover count the open took (`{id, lines, answer}`, expected vs counted), or
        None and `nothing_on_record` true: no count was asked (`handover_count_products`: the van held nothing on
        record, or nobody answered for it any more)."""
        changed, query = StockCounts.handover_trips(params.vehicle_id)
        total = query.count()
        rows = (
            query.order_by(changed.c.started_at.desc(), changed.c.trip_id.desc())
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
            .all()
        )
        counts = {
            count.incoming_session_id: count
            for count in StockCount.query.filter(
                StockCount.kind == StockCountKind.HANDOVER.value,
                StockCount.incoming_session_id.in_([row.trip_id for row in rows]),
            ).all()
        }
        lines = count_lines(count.id for count in counts.values())
        vans = {v.id: v for v in Vehicle.query.filter(Vehicle.id.in_({row.vehicle_id for row in rows})).all()}
        drivers = (i for row in rows for i in (row.driver_id, row.previous_driver_id))
        people = labels_by_id(User, drivers, lambda u: u.full_name)
        items = []
        for row in rows:
            count = counts.get(row.trip_id)
            items.append(
                {
                    "trip_id": row.trip_id,
                    "vehicle": vehicle_ref(vans.get(row.vehicle_id)),
                    "started_at": _iso(row.started_at),
                    "driver": {"id": row.driver_id, "name": people.get(row.driver_id)},
                    "previous_driver": {"id": row.previous_driver_id, "name": people.get(row.previous_driver_id)},
                    "count": (
                        None
                        if count is None
                        else {
                            "id": count.id,
                            "lines": [_line_row(line, product) for line, product in lines[count.id]],
                            "answer": count.answer,
                        }
                    ),
                    "nothing_on_record": count is None,
                }
            )
        return {"items": items, "page": params.page, "per_page": params.per_page, "total": total}
