"""Loads onto a van and returns from it (spec 2026-11-18 §6.13), and the driver's answer to them (§6.16).

A load is step 2 after a blind office count (step 1, `van_stock/counts.py`): the Load form (`form`) shows, for every
product a count has a box for (`VanStockService.count_products()`: the active accessories and the retired ones still
holding units), what is on the van after the count and what today's orders of its drivers need, with the refusal
(`VanStockService.load_block`). The save (`load`) takes every accessory's product row, refuses through `load_block`
and, when the warehouse holds too few, `warehouse_short`; then writes one `StockLoad` and one `load` movement per line
(warehouse -> van) and marks the count as followed. A return (`take_back`) needs no count and is refused only for
`self_record`: one `StockLoad(kind=return)` and one `return` movement per line (van -> warehouse).

After the commit the van's accountable driver gets `load_recorded` (`announce`, the one sender, which a decision's
correction reuses). He answers once (`answer`), under every accessory's product lock: Correct is recorded; Not correct
opens one `load_disputed` case per line (its product, the recorded quantity, `load_id`), announced together through
`VanStockAlerts.load_disputed` after the commit (one Slack post, one ✍️ request), and the van's loads wait until every
one is decided. `answered_at` and `discovered_at` are one instant of the one clock (`timezone_utils.get_utc_now()`).
"""

from typing import Any, Dict, List, Optional, Tuple

from business_app import db
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockCount, StockLoad, StockMovement
from business_app.models.vehicle import Vehicle
from business_app.services.van_stock.alerts import VanStockAlerts
from business_app.services.van_stock.ledger import StockBalances, StockLedger
from business_app.services.van_stock_service import VanStockService, labels_by_id, vehicle_ref
from business_app.services.vehicle_service import VehicleService
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError, NotFoundError
from business_app.utils.transactions import transactional
from shared.enums import StockCaseKind, StockCaseStatus, StockLoadAnswer, StockLoadKind, StockMovementType, StockPlace


def _blocked(code: str, **details) -> ConflictError:
    return ConflictError(
        "This stock action cannot be recorded now",
        details={"block_code": code, **details},
        error_code="STOCK_ACTION_BLOCKED",
    )


def _lines(stock_load: StockLoad) -> List[Tuple[Product, int]]:
    """`[(product, units)]` the load moved, in the page's product order: its movements are its lines."""
    return (
        db.session.query(Product, StockMovement.quantity)
        .join(StockMovement, StockMovement.product_id == Product.id)
        .filter(StockMovement.load_id == stock_load.id)
        .order_by(Product.name, Product.id)
        .all()
    )


def _on_board(vehicle_id: int) -> List[Dict[str, Any]]:
    """What the van holds now, the accessories it holds none of left out: the "Mashinada: …" reply."""
    products = VanStockService.accessories()
    held = StockBalances.on_vehicle([p.id for p in products], vehicle_id)
    return [{"product_name": p.name, "quantity": held[p.id]} for p in products if held[p.id] > 0]


class StockLoads:
    @staticmethod
    def form(vehicle_id: int, count_id: Optional[int], actor_user_id: int) -> Dict[str, Any]:
        """`GET /admin/van-stock/vehicles/<id>/load-form`: Load step 2, one box per product a count has a box for
        (`count_products`), with what is on the van after the count and what today's orders need, and why the load is
        refused now (`load_block`). The save accepts the same products."""
        VehicleService.get(vehicle_id)
        products = VanStockService.count_products()
        ids = [p.id for p in products]
        on_van = StockBalances.on_vehicle(ids, vehicle_id)
        need = VanStockService.todays_need(vehicle_id)
        return {
            "lines": [
                {"product_id": p.id, "name": p.name, "on_van_after_count": on_van[p.id], "todays_need": need[p.id]}
                for p in products
            ],
            "block_code": VanStockService.load_block(vehicle_id, count_id, actor_user_id),
        }

    @staticmethod
    def load(vehicle_id: int, count_id: Optional[int], lines: List[Dict[str, int]], actor_user_id: int) -> StockLoad:
        """Warehouse -> van after the step-1 count, the driver told after the commit. 409 `STOCK_ACTION_BLOCKED` with
        `details.block_code` from `load_block`, or `warehouse_short` (and `product_id`) when the warehouse holds fewer
        than a line asks."""
        stock_load = StockLoads._book(vehicle_id, StockLoadKind.LOAD, lines, actor_user_id, count_id)
        StockLoads.announce(stock_load)
        return stock_load

    @staticmethod
    def take_back(vehicle_id: int, lines: List[Dict[str, int]], actor_user_id: int) -> StockLoad:
        """Van -> warehouse: what the office physically took off the van. No count, never blocked by a case or a
        recount; refused only for `self_record` (and by the ledger's `balance_below_zero` when the van holds fewer)."""
        stock_load = StockLoads._book(vehicle_id, StockLoadKind.RETURN, lines, actor_user_id, None)
        StockLoads.announce(stock_load)
        return stock_load

    @staticmethod
    @transactional
    def _book(
        vehicle_id: int,
        kind: StockLoadKind,
        lines: List[Dict[str, int]],
        actor_user_id: int,
        count_id: Optional[int],
    ) -> StockLoad:
        VehicleService.get(vehicle_id)
        quantities = {line["product_id"]: line["quantity"] for line in lines}
        # Every accessory's row first: `load_block` reads the van's driver, stops and transfers, which those rows
        # serialize (a trip open on the van holds them, §6.20); then the count, re-read under them.
        products = StockLedger.lock_products({p.id for p in VanStockService.accessories()} | set(quantities))
        if kind is StockLoadKind.LOAD:
            block = VanStockService.load_block(vehicle_id, count_id, actor_user_id)
            outbound = (StockMovementType.LOAD, StockPlace.WAREHOUSE, None, StockPlace.VEHICLE, vehicle_id)
        else:
            block = "self_record" if VanStockService.self_record(vehicle_id, actor_user_id) else None
            outbound = (StockMovementType.RETURN, StockPlace.VEHICLE, vehicle_id, StockPlace.WAREHOUSE, None)
        if block is not None:
            raise _blocked(block)
        movement_type, from_place, from_vehicle_id, to_place, to_vehicle_id = outbound
        ids = sorted(quantities)
        if kind is StockLoadKind.LOAD:
            # Every line against the warehouse before anything is written. A non-accessory line is the ledger's own
            # refusal (`STOCK_PRODUCT_NOT_ACCESSORY`), never "short".
            warehouse = StockBalances.held(ids, StockPlace.WAREHOUSE)
            for product_id in ids:
                if products[product_id].is_accessory and warehouse[product_id] < quantities[product_id]:
                    raise _blocked("warehouse_short", product_id=product_id)

        stock_load = StockLoad(
            vehicle_id=vehicle_id,
            kind=kind.value,
            actor_user_id=actor_user_id,
            accountable_driver_id=VanStockService.accountable_driver(vehicle_id),
            count_id=count_id if kind is StockLoadKind.LOAD else None,
        )
        db.session.add(stock_load)
        db.session.flush()
        for product_id in ids:
            StockLedger.move(
                product_id,
                quantities[product_id],
                movement_type,
                from_place=from_place,
                from_vehicle_id=from_vehicle_id,
                to_place=to_place,
                to_vehicle_id=to_vehicle_id,
                actor_user_id=actor_user_id,
                load_id=stock_load.id,
            )
        if kind is StockLoadKind.LOAD:
            # The count served this load: the next load needs its own count.
            db.session.get(StockCount, count_id).load_id = stock_load.id
        db.session.flush()
        return stock_load

    @staticmethod
    def announce(stock_load: StockLoad) -> None:
        """`load_recorded` to the van's accountable driver at the load, after the commit: who, which van and what,
        for his ✅ To'g'ri / ❌ Noto'g'ri. A van with no driver, or a driver with no chat, gets nothing."""
        vehicle = db.session.get(Vehicle, stock_load.vehicle_id)
        actor = db.session.get(User, stock_load.actor_user_id)
        VanStockAlerts.push(
            stock_load.accountable_driver_id,
            "load_recorded",
            {
                "load_id": stock_load.id,
                "kind": stock_load.kind,
                "actor_name": actor.full_name if actor is not None else None,
                "vehicle_name": vehicle.name,
                "plate_number": vehicle.plate_number,
                "lines": [{"product_name": p.name, "quantity": n} for p, n in _lines(stock_load)],
            },
        )

    @staticmethod
    def row(stock_load: StockLoad) -> Dict[str, Any]:
        """One load or return as the page shows it after the save."""
        driver = stock_load.accountable_driver_id
        return {
            "id": stock_load.id,
            "kind": stock_load.kind,
            "vehicle": vehicle_ref(db.session.get(Vehicle, stock_load.vehicle_id)),
            "count_id": stock_load.count_id,
            "accountable_driver_name": labels_by_id(User, [driver], lambda u: u.full_name).get(driver),
            "answer": stock_load.answer,
            "lines": [{"product_id": p.id, "name": p.name, "quantity": n} for p, n in _lines(stock_load)],
        }

    @staticmethod
    def answer(load_id: int, driver_user_id: int, answer: StockLoadAnswer) -> Dict[str, Any]:
        """`POST /staff/stock/loads/<id>/answer`: the load's accountable driver answers once.

        Returns `{load_id, answer, disputed_case_ids, on_board: [{product_name, quantity}]}` for the "Qayd qilindi.
        Mashinada: …" reply. Not correct opens one `load_disputed` case per line, announced together after the commit
        (`VanStockAlerts.load_disputed`: one Slack post and one ✍️ for the load).
        404 `STOCK_LOAD_NOT_FOUND` for a load that is not his; 409 `STOCK_ANSWER_STALE` for a second answer.
        """
        stock_load, case_ids = StockLoads._answer(load_id, int(driver_user_id), answer)
        if case_ids:
            VanStockAlerts.load_disputed(stock_load.id)
        return {
            "load_id": stock_load.id,
            "answer": stock_load.answer,
            "disputed_case_ids": case_ids,
            "on_board": _on_board(stock_load.vehicle_id),
        }

    @staticmethod
    @transactional
    def _answer(load_id: int, driver_user_id: int, answer: StockLoadAnswer) -> Tuple[StockLoad, List[int]]:
        stock_load = db.session.get(StockLoad, load_id)
        if stock_load is None or stock_load.accountable_driver_id != driver_user_id:
            raise NotFoundError("Load not found", error_code="STOCK_LOAD_NOT_FOUND")
        # Every accessory's row first (spec §6.20, the count answer's order), then the load's own row.
        StockLedger.lock_products({p.id for p in VanStockService.accessories()})
        stock_load = (
            db.session.query(StockLoad).filter(StockLoad.id == load_id).with_for_update().populate_existing().one()
        )
        if stock_load.answer is not None:
            raise ConflictError(
                "This load was already answered", conflict_type="stale", error_code="STOCK_ANSWER_STALE"
            )
        now = timezone_utils.get_utc_now()
        stock_load.answer = answer.value
        stock_load.answered_at = now
        case_ids = StockLoads._open_disputed_cases(stock_load, now) if answer is StockLoadAnswer.NOT_CORRECT else []
        db.session.flush()
        return stock_load, case_ids

    @staticmethod
    def _open_disputed_cases(stock_load: StockLoad, now) -> List[int]:
        """One `load_disputed` case per line of the load, in the page's order: its product and the recorded quantity,
        linked to the load (`load_id`), so Recorded right and Correct to N each act on one product (§6.16). Each
        names the answering driver; the recorder opened it (the self set of a decision). No units move into them."""
        cases = [
            StockCase(
                kind=StockCaseKind.LOAD_DISPUTED.value,
                product_id=product.id,
                vehicle_id=stock_load.vehicle_id,
                driver_id=stock_load.accountable_driver_id,
                opened_by_user_id=stock_load.actor_user_id,
                load_id=stock_load.id,
                quantity=quantity,
                discovered_at=now,
                unit_price=product.catalogue_unit_price,
                status=StockCaseStatus.OPEN.value,
            )
            for product, quantity in _lines(stock_load)
        ]
        db.session.add_all(cases)
        db.session.flush()
        return [case.id for case in cases]
