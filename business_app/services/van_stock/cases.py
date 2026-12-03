"""Decisions on stock cases, the driver's written explanation and the Cases tab (spec 2026-11-18 §6.16).

A manager or admin decides a case (`decide`) under every accessory's product row (lock order: products, then the case
row), refused through the one rule `VanStockService.case_rules`: 409 `STOCK_CASE_DECISION_BLOCKED` with its
`block_code`, or 403 `STOCK_CASE_SELF_DECISION` from the shared self-decision rule (`check_self_decision`) for a
manager among the case's parties; an admin among them decides, flagged. Where the units go is
`VanStockService.case_move`, written through the one ledger. A charge also needs the named driver's explanation or a
witness note (422 `STOCK_CHARGE_EVIDENCE_REQUIRED`) and records units x the stored unit price: a record for the
accountant, never a deduction. Warehouse stock put onto a van ("Load was not recorded", Correct to N toward the van)
is a `StockLoad(kind=correction)`, flagged for the digest's ⚠️, that the van's driver answers like a load
(`StockLoads.announce`; ❌ opens a `load_disputed` case). After the commit every driver the case names is told
(`case_decided`, with any charge).

A driver the case names writes his explanation once (`explain`), stored with its time, onto every case explained
together with it (`VanStockService.explained_together`: a disputed load's open cases); the Cases tab (`page`) lists the
cases with their published rules and, for the charged list, the month's total by decision date.
"""

from typing import Any, Dict, Optional, Tuple

from sqlalchemy import func, or_

from business_app import db
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockLoad
from business_app.serializers.sales_serializers import _iso
from business_app.serializers.van_stock_serializers import StockCaseListQuery
from business_app.services.self_decision import check_self_decision
from business_app.services.van_stock.alerts import VanStockAlerts
from business_app.services.van_stock.ledger import StockLedger
from business_app.services.van_stock.loads import StockLoads
from business_app.services.van_stock_service import VanStockService, _concerning, _naming
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError, NotFoundError, UnprocessableError, ValidationError
from business_app.utils.local_windows import month_bounds, parse_month
from business_app.utils.transactions import transactional
from shared.enums import StockCaseDecision, StockCaseStatus, StockLoadKind, StockMovementType


def _not_found() -> NotFoundError:
    return NotFoundError("Case not found", error_code="STOCK_CASE_NOT_FOUND")


def _blocked(code: str) -> ConflictError:
    return ConflictError(
        "This decision cannot be taken on the case now",
        details={"block_code": code},
        error_code="STOCK_CASE_DECISION_BLOCKED",
    )


def _stale(message: str) -> ConflictError:
    return ConflictError(message, conflict_type="stale", error_code="STOCK_ANSWER_STALE")


def _lock_case(case_id: int) -> Optional[StockCase]:
    """The case's row, held until the transaction ends, read fresh; None when there is no such case."""
    return db.session.query(StockCase).filter(StockCase.id == case_id).with_for_update().populate_existing().first()


def _decided_payload(case: StockCase) -> Dict[str, Any]:
    """What the driver's `case_decided` message shows: the decision, and any recorded charge."""
    return {
        "case_id": case.id,
        "kind": case.kind,
        "decision": case.decision,
        "reason": case.decision_reason,
        "product_name": db.session.get(Product, case.product_id).name,
        "quantity": case.quantity,
        "vehicle_names": VanStockService.case_vehicle_names(case),
        "charge_amount": None if case.charge_amount is None else float(case.charge_amount),
    }


class StockCases:
    @staticmethod
    def decide(
        case_id: int,
        actor_user_id: int,
        decision: str,
        *,
        note: str,
        reason: Optional[str] = None,
        quantity: Optional[int] = None,
        witness_note: Optional[str] = None,
    ) -> StockCase:
        """`POST /admin/van-stock/cases/<id>/decide`: decide the case, then tell its drivers and, for warehouse stock
        put onto a van, send the correction to the van's driver like a load. 404 `STOCK_CASE_NOT_FOUND`; 400 for a
        write-off with no reason or a Correct to N with no (or a non-correcting) N; 409 `STOCK_CASE_DECISION_BLOCKED`;
        403 `STOCK_CASE_SELF_DECISION`; 422 `STOCK_CHARGE_EVIDENCE_REQUIRED`."""
        case, correction = StockCases._decide(
            case_id, int(actor_user_id), StockCaseDecision(decision), note, reason, quantity, witness_note
        )
        payload = _decided_payload(case)
        for driver_id in dict.fromkeys(d for d in (case.driver_id, case.second_driver_id) if d is not None):
            VanStockAlerts.push(driver_id, "case_decided", payload)
        if correction is not None:
            StockLoads.announce(correction)
        return case

    @staticmethod
    @transactional
    def _decide(
        case_id: int,
        actor_user_id: int,
        decision: StockCaseDecision,
        note: str,
        reason: Optional[str],
        quantity: Optional[int],
        witness_note: Optional[str],
    ) -> Tuple[StockCase, Optional[StockLoad]]:
        case = db.session.get(StockCase, case_id)
        if case is None:
            raise _not_found()
        # Every accessory's row first (a correction onto a van is judged like a load, spec §6.20), then the case's.
        StockLedger.lock_products({p.id for p in VanStockService.accessories()} | {case.product_id})
        case = _lock_case(case_id)
        actor = db.session.get(User, actor_user_id)
        if decision.value not in VanStockService.case_decisions(case.kind):
            raise _blocked("decision_not_allowed")
        # N belongs to Correct to N only: a stray `quantity` on another decision is ignored, never judged.
        if decision is not StockCaseDecision.CORRECTED:
            quantity = None
        # The case's own blocks first (a decided case is `not_open` whatever N it was sent), then its fields.
        rules = VanStockService.case_rules(case, actor, quantity=quantity)
        block = next((b["block_code"] for b in rules["blocked_decisions"] if b["decision"] == decision.value), None)
        if block is not None and block != "self_decision":
            raise _blocked(block)
        # The shared rule: 403 for a manager among the case's parties; an admin among them decides, flagged.
        flagged = any(
            [
                check_self_decision(
                    party,
                    actor,
                    error_code="STOCK_CASE_SELF_DECISION",
                    message="You cannot decide a case about yourself",
                    details={"case_id": case.id},
                )
                for party in VanStockService.case_parties(case)
            ]
        )
        if decision is StockCaseDecision.WRITE_OFF and reason is None:
            raise ValidationError("A write-off needs a reason", details={"field": "reason"})
        if decision is StockCaseDecision.CORRECTED:
            VanStockService.correction_move(case, quantity)  # 400 for no N, or one that corrects nothing
        if decision is StockCaseDecision.CHARGE and not (case.explanation or witness_note):
            raise UnprocessableError(
                "A charge needs the driver's written explanation, or a note naming who witnessed that he refused one",
                details={"case_id": case.id},
                error_code="STOCK_CHARGE_EVIDENCE_REQUIRED",
            )
        if decision is StockCaseDecision.CHARGE and case.unit_price is None:
            # Every case stores that day's price when it opens: one without it is a broken record, never charged at 0.
            raise RuntimeError(f"stock case {case.id} has no unit price to charge")

        now = timezone_utils.get_utc_now()
        move = VanStockService.case_move(case, decision.value, quantity=quantity, reason=reason)
        correction = None
        if move is not None:
            if move.onto_van_from_warehouse:
                correction = StockLoad(
                    vehicle_id=move.to_vehicle_id,
                    kind=StockLoadKind.CORRECTION.value,
                    actor_user_id=actor.id,
                    accountable_driver_id=VanStockService.accountable_driver(move.to_vehicle_id),
                    case_id=case.id,
                    # ⚠️ in the digest, with who decided (`actor_user_id`).
                    flagged=True,
                )
                db.session.add(correction)
                db.session.flush()
            StockLedger.move(
                case.product_id,
                move.quantity,
                move.type,
                from_place=move.from_place,
                to_place=move.to_place,
                from_vehicle_id=move.from_vehicle_id,
                to_vehicle_id=move.to_vehicle_id,
                actor_user_id=actor.id,
                case_id=case.id,
                transfer_id=case.transfer_id,
                load_id=correction.id if correction is not None else None,
                reverses_movement_id=move.reverses_movement_id,
                reason=move.reason,
                unit_price=case.unit_price if move.type is StockMovementType.WRITE_OFF else None,
                notes=note,
                flagged_self=flagged,
            )
        case.status = StockCaseStatus.DECIDED.value
        case.decision = decision.value
        case.decision_reason = move.reason if move is not None else None
        if decision is StockCaseDecision.CHARGE:
            # Units x that day's cash price: a record for the accountant, never a deduction (no money moves).
            case.charge_amount = case.unit_price * case.quantity
            # The witness of a refused explanation belongs to the charge alone.
            case.witness_note = witness_note
        case.decided_by_user_id = actor.id
        case.decided_at = now
        case.flagged_self = flagged
        case.notes = note
        db.session.flush()
        return case, correction

    @staticmethod
    @transactional
    def explain(case_id: int, driver_user_id: int, text: str) -> Dict[str, Any]:
        """`POST /staff/stock/cases/<id>/explanation`: a driver the case names writes his explanation (the first one
        his own pair, `explanation`; a transfer case's other driver `second_explanation`), stored with its time.

        One explanation answers every case `VanStockService.explained_together` groups with the tapped one (a disputed
        load's open cases, B22): their rows are locked in ascending id (case rows only, no product row: `decide`
        holds one case row after the products and never waits on a sibling) and the text and one time are written
        onto each that names him and that he has not explained yet. A tapped case decided meanwhile still explains its
        open siblings: the prompt was for the load. Returns `{case_id, case_ids, explained_at}` (`case_ids`: the
        cases written).

        Given once: it is the record a charge may rest on, so when nothing is left to write (a second one, or one on
        decided cases) it is 409 `STOCK_ANSWER_STALE` and changes nothing. 404 `STOCK_CASE_NOT_FOUND` for a case that
        does not name him."""
        driver = int(driver_user_id)
        # Who a case names never changes, so the tapped case is resolved unlocked; only the rows written are locked.
        case = db.session.query(StockCase).filter(StockCase.id == case_id).populate_existing().first()
        if case is None or driver not in (case.driver_id, case.second_driver_id):
            raise _not_found()
        group = [c.id for c in VanStockService.explained_together(case)]
        members = (
            db.session.query(StockCase)
            .filter(StockCase.id.in_(group))
            .order_by(StockCase.id)
            .with_for_update()
            .populate_existing()
            .all()
        )
        now = timezone_utils.get_utc_now()
        written = []
        for member in members:
            if member.status != StockCaseStatus.OPEN.value or driver not in (member.driver_id, member.second_driver_id):
                continue
            first = member.driver_id == driver
            if (member.explanation if first else member.second_explanation) is not None:
                continue
            if first:
                member.explanation, member.explained_at = text, now
            else:
                member.second_explanation, member.second_explained_at = text, now
            written.append(member.id)
        if not written:
            raise _stale("This case is already explained or decided")
        db.session.flush()
        return {"case_id": case.id, "case_ids": written, "explained_at": _iso(now)}

    @staticmethod
    def row(case: StockCase, viewer: User) -> Dict[str, Any]:
        """One case as the Cases tab shows it."""
        return VanStockService.case_rows([case], viewer)[0]

    @staticmethod
    def page(params: StockCaseListQuery, viewer: User) -> Dict[str, Any]:
        """`GET /admin/van-stock/cases`: one page of cases, newest first, filtered by a van they concern, a driver they
        name, the Tashkent month of the decision (the payroll month), kind, decision, status and `id` (the `?case=` deep
        link). With `decision=charge`, `charged_total` is the filtered charges' sum (else null)."""
        query = StockCase.query
        if params.id is not None:
            query = query.filter(StockCase.id == params.id)
        if params.vehicle_id is not None:
            query = query.filter(or_(*_concerning(params.vehicle_id)))
        if params.driver_id is not None:
            query = query.filter(_naming(params.driver_id))
        if params.month is not None:
            start, end = month_bounds(parse_month(params.month))
            query = query.filter(StockCase.decided_at >= start, StockCase.decided_at < end)
        if params.kind is not None:
            query = query.filter(StockCase.kind == params.kind)
        if params.decision is not None:
            query = query.filter(StockCase.decision == params.decision)
        if params.status is not None:
            query = query.filter(StockCase.status == params.status)
        charged_total = None
        if params.decision == StockCaseDecision.CHARGE.value:
            total = query.with_entities(func.coalesce(func.sum(StockCase.charge_amount), 0)).scalar()
            charged_total = float(total)
        total_rows = query.count()
        cases = (
            query.order_by(StockCase.discovered_at.desc(), StockCase.id.desc())
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
            .all()
        )
        return {
            "items": VanStockService.case_rows(cases, viewer),
            "page": params.page,
            "per_page": params.per_page,
            "total": total_rows,
            "charged_total": charged_total,
        }
