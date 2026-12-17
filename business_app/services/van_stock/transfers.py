"""Transfers of accessories between two vans (spec 2026-11-18 §6.17), their cases (§6.16) and the timeout alert.

**Send** (`send`): only a van's accountable driver gives (`VanStockService.sending_van`), to a driver on another
active van (`transfer_recipients`), each line capped at the sending van's free units. The refusals are one function,
`VanStockService.transfer_block` (409 `STOCK_TRANSFER_BLOCKED` with `details.block_code`). The transfer and its lines
are written PENDING first, then one `transfer_send` movement per line, van -> in transit: the ledger's projection reads
the pending lines, so neither van can deliver the units while they travel. The receiver is pushed `transfer_incoming`
with the product names only.

**Answer** (`answer`): the receiver counts blind, one number per product he was told of, or rejects (❌ Olmadim).
Where the units land is worked out now, `VanStockService.receiving_van(receiver)`, and written on the transfer
(`to_vehicle_id`); on no van he cannot accept (`receiver_no_vehicle`) but can still reject. Per line: what he counted
(at most what was sent) lands on his van (`transfer_receive`); a shortfall goes from transit into a `transfer_short`
case (`to_case`); a surplus opens a `transfer_over` case holding nothing (Correct to N moves it from the sending van).
Both cases name the sender (`driver_id`) and the receiver (`second_driver_id`), and are announced through
`VanStockAlerts.case_opened`. A reject, or the sender's **Cancel** while pending (`cancel`), returns every line from
transit to the sending van (`transfer_return`); a reject alerts Slack at once. The office may cancel a pending one too
(`office_cancel`, spec 2026-12-16 §5.4), which also records who and why. Both drivers, and the landing van's
accountable driver, are pushed `transfer_outcome` with both numbers. An answer or cancel to a transfer that is no
longer pending is 409 `STOCK_ANSWER_STALE`; one to a transfer that is not his is 404 `STOCK_TRANSFER_NOT_FOUND`.

**Locks** (spec §6.20; a stock action has no entry row): the transfer's lines are read unlocked to know its products;
then every accessory's product row (`StockLedger.lock_products`, so `vehicle_for` and accountability are stable: a
trip open on a van holds them all); then the vans' holding rows (by van id, then product id); then the transfer row
FOR UPDATE, where it is checked PENDING again; then the new case rows.

**Timeout** (`send_due_alerts`, `van_stock.transfer_alerts` every 15 minutes): a transfer still PENDING
`STOCK_TRANSFER_ALERT_HOURS` after `sent_at`, not yet alerted, is claimed (`alert_sent_at`, committed first, so it is
never alerted twice), then Slack is told once and both drivers get `transfer_reminder` (no numbers: the receiver still
counts blind). Every time is the one clock, `timezone_utils.get_utc_now()`.
"""

import logging
from datetime import timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from business_app import db
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import StockCase, StockHolding, StockTransfer, StockTransferLine
from business_app.models.vehicle import Vehicle
from business_app.serializers.sales_serializers import _iso
from business_app.serializers.van_stock_serializers import StockTransferListQuery
from business_app.services.van_stock.alerts import VanStockAlerts
from business_app.services.van_stock.ledger import StockLedger
from business_app.services.van_stock_service import (
    VanStockService,
    _incoming_transfers,
    _outgoing_transfers,
    labels_by_id,
    vehicle_ref,
)
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from business_app.utils.transactions import transactional
from shared.enums import StockCaseKind, StockCaseStatus, StockMovementType, StockPlace, StockTransferStatus
from shared.settings import get_setting
from shared.staff_constants import StockTransferBlock

logger = logging.getLogger(__name__)


def _blocked(code: str) -> ConflictError:
    return ConflictError(
        "This van-stock transfer cannot be made now",
        details={"block_code": code},
        error_code="STOCK_TRANSFER_BLOCKED",
    )


def _not_found() -> NotFoundError:
    return NotFoundError("Transfer not found", error_code="STOCK_TRANSFER_NOT_FOUND")


def _stale() -> ConflictError:
    return ConflictError(
        "This transfer was already answered or cancelled", conflict_type="stale", error_code="STOCK_ANSWER_STALE"
    )


def _lines(transfer_id: int) -> List[Tuple[Product, StockTransferLine]]:
    """`[(product, line)]` of a transfer, in the screens' product order (by name)."""
    return (
        db.session.query(Product, StockTransferLine)
        .join(StockTransferLine, StockTransferLine.product_id == Product.id)
        .filter(StockTransferLine.transfer_id == transfer_id)
        .order_by(Product.name, Product.id)
        .all()
    )


def _name(user_id: Optional[int]) -> Optional[str]:
    return labels_by_id(User, [user_id], lambda u: u.person_label).get(user_id)


def _van_name(vehicle_id: Optional[int]) -> Optional[str]:
    vehicle = db.session.get(Vehicle, vehicle_id) if vehicle_id is not None else None
    return vehicle.name if vehicle is not None else None


def _products(transfer: StockTransfer) -> List[Dict[str, Any]]:
    """The products of a transfer, names only: what the receiver is told before he counts."""
    return [{"product_id": product.id, "name": product.name} for product, _line in _lines(transfer.id)]


def _incoming_row(transfer: StockTransfer) -> Dict[str, Any]:
    """A transfer as its receiver sees it while it waits: who gives and which products, NEVER the sent numbers (spec
    §6.17: he types what he received). The inbox row and the `transfer_incoming` push."""
    return {
        "id": transfer.id,
        "sender_name": _name(transfer.sender_user_id),
        "products": _products(transfer),
        "sent_at": _iso(transfer.sent_at),
    }


def _outgoing_row(transfer: StockTransfer) -> Dict[str, Any]:
    """A transfer as its sender sees it while it waits: to whom, and what he sent."""
    return {
        "id": transfer.id,
        "receiver_name": _name(transfer.receiver_user_id),
        "lines": [
            {"product_id": product.id, "name": product.name, "quantity": line.sent}
            for product, line in _lines(transfer.id)
        ],
        "sent_at": _iso(transfer.sent_at),
    }


def _outcome(transfer: StockTransfer) -> Dict[str, Any]:
    """How a transfer ended, with both numbers: the answer's and the cancel's reply, and the `transfer_outcome`
    push. `cancelled_by_office` tells an office cancel from the sender's own, so the drivers read who cancelled."""
    return {
        "transfer_id": transfer.id,
        "status": transfer.status,
        "cancelled_by_office": transfer.cancelled_by_user_id is not None,
        "sender_name": _name(transfer.sender_user_id),
        "receiver_name": _name(transfer.receiver_user_id),
        "from_vehicle_name": _van_name(transfer.from_vehicle_id),
        "to_vehicle_name": _van_name(transfer.to_vehicle_id),
        "lines": [
            {"product_id": product.id, "name": product.name, "sent": line.sent, "counted": line.counted}
            for product, line in _lines(transfer.id)
        ],
    }


def _accessory_ids(product_ids: Iterable[int]) -> List[int]:
    """The lines' product ids, refused (400) unless each is one a count has a box for (`count_products`: every active
    accessory and every retired one still holding units). The bot sends only published accessory rows (pre-flight
    F20); `StockLedger.move` stays the one place that refuses a non-accessory product."""
    ids = sorted(set(product_ids))
    known = {p.id for p in VanStockService.count_products()}
    unknown = [product_id for product_id in ids if product_id not in known]
    if unknown:
        raise ValidationError("Only van-stock products can be transferred", details={"product_ids": unknown})
    return ids


def _lock_products(product_ids: Iterable[int]) -> None:
    """Every accessory's product row, and these (spec §6.20 step 2): what `vehicle_for`, accountability and the
    free units are read under."""
    StockLedger.lock_products({p.id for p in VanStockService.accessories()} | set(product_ids))


def _lock_holdings(vehicle_ids: Iterable[Optional[int]], product_ids: Iterable[int]) -> None:
    """The vans' holding rows of these products, FOR UPDATE, by van id then product id: the order every stock action
    takes `stock_holdings` in (§6.20 step 3: before the transfer row and the case rows). A van with no row of a product
    yet gets one inserted by the ledger, under the product lock."""
    vans = sorted({v for v in vehicle_ids if v is not None})
    ids = sorted(set(product_ids))
    if not vans or not ids:
        return
    (
        StockHolding.query.filter(
            StockHolding.place == StockPlace.VEHICLE.value,
            StockHolding.vehicle_id.in_(vans),
            StockHolding.product_id.in_(ids),
        )
        .order_by(StockHolding.vehicle_id, StockHolding.product_id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def _lock_transfer(transfer_id: int) -> StockTransfer:
    """The transfer's row, held until the transaction ends, read fresh; stale unless still PENDING."""
    transfer = (
        db.session.query(StockTransfer)
        .filter(StockTransfer.id == transfer_id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if transfer.status != StockTransferStatus.PENDING.value:
        raise _stale()
    return transfer


def _back_to_sender(transfer: StockTransfer, actor_user_id: int) -> None:
    """Every line from transit back onto the sending van (a reject or a cancel). The status is already off PENDING,
    so the projection no longer counts the lines in transit."""
    for product, line in sorted(_lines(transfer.id), key=lambda pair: pair[0].id):
        StockLedger.move(
            product.id,
            line.sent,
            StockMovementType.TRANSFER_RETURN,
            from_place=StockPlace.TRANSIT,
            to_place=StockPlace.VEHICLE,
            to_vehicle_id=transfer.from_vehicle_id,
            actor_user_id=actor_user_id,
            transfer_id=transfer.id,
        )


class StockTransfers:
    # --- Send ---------------------------------------------------------------------------------------------------

    @staticmethod
    def send(sender_id: int, receiver_id: int, lines: List[Dict[str, int]]) -> Dict[str, Any]:
        """`POST /staff/stock/transfers`: van -> in transit, the receiver told after the commit. Returns the sender's
        outgoing row. 400 for a line that is no van-stock product; 409 `STOCK_TRANSFER_BLOCKED` (`transfer_block`)."""
        transfer = StockTransfers._send(int(sender_id), int(receiver_id), lines)
        VanStockAlerts.push(transfer.receiver_user_id, "transfer_incoming", _incoming_row(transfer))
        return _outgoing_row(transfer)

    @staticmethod
    @transactional
    def _send(sender_id: int, receiver_id: int, lines: List[Dict[str, int]]) -> StockTransfer:
        quantities = {int(line["product_id"]): int(line["quantity"]) for line in lines}
        ids = _accessory_ids(quantities)
        _lock_products(ids)
        block = VanStockService.transfer_block(sender_id, receiver_id, lines)
        if block is not None:
            raise _blocked(block)
        sending = VanStockService.sending_van(sender_id)
        _lock_holdings([sending], ids)
        # Lines and status before the movements: the ledger's projection reads the pending lines (in transit).
        transfer = StockTransfer(
            from_vehicle_id=sending,
            sender_user_id=sender_id,
            receiver_user_id=receiver_id,
            status=StockTransferStatus.PENDING.value,
            sent_at=timezone_utils.get_utc_now(),
        )
        db.session.add(transfer)
        db.session.flush()
        db.session.add_all(
            StockTransferLine(transfer_id=transfer.id, product_id=product_id, sent=quantities[product_id])
            for product_id in ids
        )
        db.session.flush()
        for product_id in ids:
            StockLedger.move(
                product_id,
                quantities[product_id],
                StockMovementType.TRANSFER_SEND,
                from_place=StockPlace.VEHICLE,
                from_vehicle_id=sending,
                to_place=StockPlace.TRANSIT,
                actor_user_id=sender_id,
                transfer_id=transfer.id,
            )
        return transfer

    # --- Reads ----------------------------------------------------------------------------------------------------

    @staticmethod
    def pending(driver_user_id: int) -> Dict[str, Any]:
        """`GET /staff/stock/transfers/pending`: `{incoming, outgoing}`, oldest first. `incoming` are the transfers
        waiting for his count (`_incoming_row`: products, no numbers); `outgoing` his own still pending
        (`_outgoing_row`: with the numbers he sent)."""
        driver = int(driver_user_id)
        return {
            "incoming": [_incoming_row(t) for t in _incoming_transfers(driver).all()],
            "outgoing": [_outgoing_row(t) for t in _outgoing_transfers(driver).all()],
        }

    @staticmethod
    def page(params: StockTransferListQuery) -> Dict[str, Any]:
        """`GET /admin/van-stock/transfers`: one page of transfers, newest first, by `status` and `id` (the `?transfer=`
        deep link). A fixed number of statements whatever the page size (people, vans and lines each read once).
        `age_hours`: how long a pending transfer has waited for the receiver's answer, whole hours on the one clock
        (`timezone_utils.get_utc_now()`); None once answered."""
        query = StockTransfer.query
        if params.id is not None:
            query = query.filter(StockTransfer.id == params.id)
        if params.status is not None:
            query = query.filter(StockTransfer.status == params.status)
        total = query.count()
        transfers = (
            query.order_by(StockTransfer.sent_at.desc(), StockTransfer.id.desc())
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
            .all()
        )
        people = labels_by_id(
            User,
            (u for t in transfers for u in (t.sender_user_id, t.receiver_user_id, t.cancelled_by_user_id)),
            lambda u: u.person_label,
        )
        vans = {
            v.id: v
            for v in Vehicle.query.filter(
                Vehicle.id.in_({v for t in transfers for v in (t.from_vehicle_id, t.to_vehicle_id)} - {None})
            ).all()
        }
        lines: Dict[int, List[Dict[str, Any]]] = {t.id: [] for t in transfers}
        if transfers:
            rows = (
                db.session.query(StockTransferLine, Product)
                .join(Product, Product.id == StockTransferLine.product_id)
                .filter(StockTransferLine.transfer_id.in_(list(lines)))
                .order_by(Product.name, Product.id)
            )
            for line, product in rows:
                lines[line.transfer_id].append(
                    {"product_id": product.id, "name": product.name, "sent": line.sent, "counted": line.counted}
                )
        now = timezone_utils.get_utc_now()

        def age_hours(transfer: StockTransfer) -> Optional[int]:
            if transfer.status != StockTransferStatus.PENDING.value or transfer.sent_at is None:
                return None
            sent_at = timezone_utils.ensure_utc(transfer.sent_at)
            return max(0, int((now - sent_at).total_seconds() // 3600))

        items = [
            {
                "id": t.id,
                "status": t.status,
                "from_vehicle": vehicle_ref(vans.get(t.from_vehicle_id)),
                "to_vehicle": vehicle_ref(vans.get(t.to_vehicle_id)),
                "sender_id": t.sender_user_id,
                "sender_name": people.get(t.sender_user_id),
                "receiver_id": t.receiver_user_id,
                "receiver_name": people.get(t.receiver_user_id),
                "sent_at": _iso(t.sent_at),
                "answered_at": _iso(t.answered_at),
                "alert_sent_at": _iso(t.alert_sent_at),
                # Both null unless the office cancelled it (`office_cancel`).
                "cancelled_by_name": people.get(t.cancelled_by_user_id),
                "cancel_reason": t.cancel_reason,
                "age_hours": age_hours(t),
                "lines": lines[t.id],
            }
            for t in transfers
        ]
        return {"items": items, "page": params.page, "per_page": params.per_page, "total": total}

    # --- The receiver's answer, and a cancel: the sender's or the office's ------------------------------------------

    @staticmethod
    def answer(
        transfer_id: int, receiver_id: int, *, counted: Optional[List[Dict[str, int]]] = None, reject: bool = False
    ) -> Dict[str, Any]:
        """`POST /staff/stock/transfers/<id>/answer`: his blind count (`counted`, one line per product sent) or his
        reject. Returns `_outcome`. After the commit: each new case announced, a reject posted to Slack, and
        `transfer_outcome` pushed to both drivers and the landing van's accountable driver."""
        transfer, case_ids = StockTransfers._answer(int(transfer_id), int(receiver_id), counted, reject)
        for case_id in case_ids:
            VanStockAlerts.case_opened(case_id)
        if reject:
            VanStockAlerts.transfer_rejected(transfer.id)
        # The landing van's accountable driver is told too (spec §6.17); a reject lands nothing.
        landing_driver = None if reject else VanStockService.accountable_driver(transfer.to_vehicle_id)
        return StockTransfers._tell(transfer, transfer.sender_user_id, transfer.receiver_user_id, landing_driver)

    @staticmethod
    @transactional
    def _answer(
        transfer_id: int, receiver_id: int, counted: Optional[List[Dict[str, int]]], reject: bool
    ) -> Tuple[StockTransfer, List[int]]:
        transfer = db.session.get(StockTransfer, transfer_id)
        if transfer is None or transfer.receiver_user_id != receiver_id:
            raise _not_found()
        sent = {product.id: line.sent for product, line in _lines(transfer_id)}
        _lock_products(sent)
        landing = VanStockService.receiving_van(receiver_id)
        _lock_holdings([transfer.from_vehicle_id, landing], sent)
        transfer = _lock_transfer(transfer_id)
        now = timezone_utils.get_utc_now()
        if reject:
            transfer.status = StockTransferStatus.REJECTED.value
            transfer.to_vehicle_id = landing
            transfer.answered_at = now
            db.session.flush()
            _back_to_sender(transfer, receiver_id)
            return transfer, []

        if landing is None:
            raise _blocked(StockTransferBlock.RECEIVER_NO_VEHICLE.value)
        if landing == transfer.from_vehicle_id:
            raise _blocked(StockTransferBlock.SAME_VEHICLE.value)
        numbers = {int(line["product_id"]): int(line["counted"]) for line in counted or []}
        if set(numbers) != set(sent):
            raise ValidationError(
                "Count every product of the transfer, and nothing else",
                details={"product_ids": sorted(sent)},
            )
        lines = {line.product_id: line for _product, line in _lines(transfer_id)}
        for product_id, line in lines.items():
            line.counted = numbers[product_id]
        matched = all(numbers[product_id] == sent[product_id] for product_id in sent)
        transfer.status = (StockTransferStatus.RECEIVED if matched else StockTransferStatus.DIFFERENT).value
        transfer.to_vehicle_id = landing
        transfer.answered_at = now
        # Status before the movements: the lines are no longer in transit for the projection.
        db.session.flush()
        case_ids = []
        for product_id in sorted(sent):
            landed = min(sent[product_id], numbers[product_id])
            if landed:
                StockLedger.move(
                    product_id,
                    landed,
                    StockMovementType.TRANSFER_RECEIVE,
                    from_place=StockPlace.TRANSIT,
                    to_place=StockPlace.VEHICLE,
                    to_vehicle_id=landing,
                    actor_user_id=receiver_id,
                    transfer_id=transfer.id,
                )
            difference = numbers[product_id] - sent[product_id]
            if difference:
                case = StockTransfers._open_case(transfer, product_id, difference, now)
                case_ids.append(case.id)
                if difference < 0:
                    StockLedger.move(
                        product_id,
                        -difference,
                        StockMovementType.TO_CASE,
                        from_place=StockPlace.TRANSIT,
                        to_place=StockPlace.CASE,
                        actor_user_id=receiver_id,
                        transfer_id=transfer.id,
                        case_id=case.id,
                    )
        return transfer, case_ids

    @staticmethod
    def _open_case(transfer: StockTransfer, product_id: int, difference: int, now) -> StockCase:
        """A `transfer_short` (the rest of what was sent, held by the case) or `transfer_over` (holding nothing) case
        naming both drivers: the sender (`driver_id`, his van's accountable driver) and the receiver
        (`second_driver_id`, who counted, so also the one who opened it). It concerns both vans through `transfer_id`;
        `vehicle_id` stays null, as for every transfer case."""
        case = StockCase(
            kind=(StockCaseKind.TRANSFER_SHORT if difference < 0 else StockCaseKind.TRANSFER_OVER).value,
            product_id=product_id,
            vehicle_id=None,
            driver_id=transfer.sender_user_id,
            second_driver_id=transfer.receiver_user_id,
            opened_by_user_id=transfer.receiver_user_id,
            transfer_id=transfer.id,
            quantity=abs(difference),
            discovered_at=now,
            unit_price=db.session.get(Product, product_id).catalogue_unit_price,
            status=StockCaseStatus.OPEN.value,
        )
        db.session.add(case)
        db.session.flush()
        return case

    @staticmethod
    def cancel(transfer_id: int, sender_id: int) -> Dict[str, Any]:
        """`POST /staff/stock/transfers/<id>/cancel`: the sender takes it back while pending, transit -> his van.
        Returns `_outcome`; both drivers are pushed `transfer_outcome`. No Slack: the digest lists it."""
        transfer = StockTransfers._cancel(int(transfer_id), int(sender_id))
        return StockTransfers._tell(transfer, transfer.sender_user_id, transfer.receiver_user_id)

    @staticmethod
    @transactional
    def _cancel(transfer_id: int, sender_id: int) -> StockTransfer:
        transfer = db.session.get(StockTransfer, transfer_id)
        if transfer is None or transfer.sender_user_id != sender_id:
            raise _not_found()
        return StockTransfers._cancel_pending(transfer, sender_id)

    @staticmethod
    def office_cancel(transfer_id: int, actor_user_id: int, reason: str) -> Dict[str, Any]:
        """`POST /admin/van-stock/transfers/<id>/cancel`: the office takes a pending transfer back for the sender (spec
        2026-12-16 §5.4), as his own cancel does, and the row records who and why. Returns `_outcome`; both drivers are
        pushed `transfer_outcome`. 404 `STOCK_TRANSFER_NOT_FOUND`; 409 `STOCK_ANSWER_STALE` once it is answered or
        cancelled."""
        transfer = StockTransfers._office_cancel(transfer_id, actor_user_id, reason)
        return StockTransfers._tell(transfer, transfer.sender_user_id, transfer.receiver_user_id)

    @staticmethod
    @transactional
    def _office_cancel(transfer_id: int, actor_user_id: int, reason: str) -> StockTransfer:
        transfer = db.session.get(StockTransfer, transfer_id)
        if transfer is None:
            raise _not_found()
        transfer = StockTransfers._cancel_pending(transfer, actor_user_id)
        transfer.cancelled_by_user_id = actor_user_id
        transfer.cancel_reason = reason
        return transfer

    @staticmethod
    def _cancel_pending(transfer: StockTransfer, actor_user_id: int) -> StockTransfer:
        """Both cancels, in the caller's transaction: the locks, the PENDING check under them, `cancelled`, and every
        line from transit back onto the sending van, moved by `actor_user_id`."""
        transfer_id = transfer.id
        sent = [product.id for product, _line in _lines(transfer_id)]
        _lock_products(sent)
        _lock_holdings([transfer.from_vehicle_id], sent)
        transfer = _lock_transfer(transfer_id)
        transfer.status = StockTransferStatus.CANCELLED.value
        # The moment it stopped waiting (the digest's time for a cancel).
        transfer.answered_at = timezone_utils.get_utc_now()
        db.session.flush()
        _back_to_sender(transfer, actor_user_id)
        return transfer

    @staticmethod
    def _tell(transfer: StockTransfer, *user_ids: Optional[int]) -> Dict[str, Any]:
        """`transfer_outcome` to each of these drivers once, after the commit; returns the outcome."""
        outcome = _outcome(transfer)
        for user_id in dict.fromkeys(u for u in user_ids if u is not None):
            VanStockAlerts.push(user_id, "transfer_outcome", outcome)
        return outcome

    # --- The timeout alert ------------------------------------------------------------------------------------------

    @staticmethod
    def send_due_alerts() -> int:
        """`van_stock.transfer_alerts`: each transfer still PENDING `STOCK_TRANSFER_ALERT_HOURS` after it was sent and
        not yet alerted is claimed (`alert_sent_at`, committed first: two overlapping runs never alert it twice), then
        posted to Slack and `transfer_reminder` is pushed to both drivers. When Slack refuses or fails, the claim is
        released (`alert_sent_at` cleared), so the next run retries. Returns how many were claimed."""
        claimed = StockTransfers._claim_due()
        for transfer_id in claimed:
            if not VanStockAlerts.transfer_unanswered(transfer_id):
                # Slack refused or failed: the next run tries again (a repeated reminder push is accepted).
                StockTransfers._release_alert(transfer_id)
            transfer = db.session.get(StockTransfer, transfer_id)
            reminder = {
                "transfer_id": transfer.id,
                "sender_name": _name(transfer.sender_user_id),
                "receiver_name": _name(transfer.receiver_user_id),
                "products": _products(transfer),
                "sent_at": _iso(transfer.sent_at),
            }
            VanStockAlerts.push(transfer.sender_user_id, "transfer_reminder", {**reminder, "role": "sender"})
            VanStockAlerts.push(transfer.receiver_user_id, "transfer_reminder", {**reminder, "role": "receiver"})
        return len(claimed)

    @staticmethod
    @transactional
    def _release_alert(transfer_id: int) -> None:
        """Clear `alert_sent_at` of a transfer whose Slack post did not go out, so the next run alerts it again."""
        StockTransfer.query.filter(StockTransfer.id == transfer_id).update(
            {StockTransfer.alert_sent_at: None}, synchronize_session="fetch"
        )

    @staticmethod
    @transactional
    def _claim_due() -> List[int]:
        now = timezone_utils.get_utc_now()
        due = (
            StockTransfer.query.filter(
                StockTransfer.status == StockTransferStatus.PENDING.value,
                StockTransfer.sent_at <= now - timedelta(hours=get_setting("STOCK_TRANSFER_ALERT_HOURS")),
                StockTransfer.alert_sent_at.is_(None),
            )
            .order_by(StockTransfer.id)
            .with_for_update(skip_locked=True)
            .all()
        )
        for transfer in due:
            transfer.alert_sent_at = now
        db.session.flush()
        return [transfer.id for transfer in due]
