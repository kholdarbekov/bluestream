"""The Delivered booking (spec 2026-11-18 §6.14): an accessory order's units leave the van only when it is delivered.

Every Delivered path reaches `OrderService.update_order_status` (the driver's tap, the Orders page, the Delivery page,
the legacy task, both bulk actions), whose DELIVERED branch calls `VanStockBooking.book_delivered` right after the trip
tally. It writes one `delivery` movement per accessory, from the van the delivering driver is on
(`VanStockService.vehicle_for`, read when Delivered is recorded) to the order, or refuses the whole transition with
`STOCK_NOT_ON_BOARD`.

Three answers, each decided here once:

* `book_block(order, driver_user_id)`: why this driver cannot hand these units over now (`{reason, lines}`), or None.
  `book_delivered` raises from it, the legacy route refuses from it before it queues anything, and the driver's card
  publishes it (read unlocked).
* `override_block(order, actor_user_id=, actor_role=, collector_user_id=)`: why this person may not mark it delivered
  anyway, or None. Every refusal publishes `details.can_override` from it, and the override path runs it.
* `refuse_if_blocked(order, actor_user_id=, actor_role=)`: the refusal itself, `book_block` and `override_block` put
  together.

**The override** (`book_delivered(..., override=True)`, spec §6.14): only the admin routes send it. When the van is
short it asks `override_block` and nothing else: `not_admin` is 403 `STOCK_OVERRIDE_FORBIDDEN`, `self_record` is 409
`STOCK_ACTION_BLOCKED`, `no_driver` and `not_collector` are the plain refusal (an override books onto a driver's van,
and the Delivery page's cash booking needs its actor to be a collector). Otherwise each
product books `found` for the missing units only (needed minus the van's holding) onto the van, or `unplaced` when the
driver is on no van, then the delivery, and opens one `delivered_unrecorded` case naming the delivery's driver.
`announce_opened_cases` posts them after the commit.

**What "short" compares.** Each product's units on the order against the van's holding (`StockBalances.on_vehicle`),
the number the refusal publishes as `on_board`. Never against `free_units`: those take off the units other stops under
way are promised, so a van with one pump and two such stops wanting it would refuse both stops, although the unit is
on the van and the ledger would take it off for the first; and the override would book a `found` unit for a unit the
van holds. The holding is also the ledger's own floor (`balance_below_zero`), so this is that refusal, said first and
in the driver's terms.
"""

from typing import Any, Dict, List, NamedTuple, Optional

from business_app import db
from business_app.models.order import Order
from business_app.models.van_stock import StockCase, StockMovement
from business_app.services.self_decision import is_self
from business_app.services.stock_ownership import accessory_needs
from business_app.services.van_stock.ledger import StockBalances, StockLedger
from business_app.utils import timezone_utils
from business_app.utils.exceptions import ConflictError, ForbiddenError
from shared.enums import StockCaseKind, StockCaseStatus, StockMovementType, StockPlace
from shared.staff_constants import STOCK_NOT_ON_BOARD_SHORT

# The one role allowed the override (spec §6.14): compared with the admin routes' role claim, nothing else.
_OVERRIDE_ROLE = "admin"

_MESSAGES = {
    "no_driver": "Assign a driver first",
    STOCK_NOT_ON_BOARD_SHORT: "The van does not hold the units this order needs",
}
_NO_VAN_MESSAGE = "The driver is on no van to deliver these units from"

# The reason on the `found` an override books (a code: the admin UI words it as `van_stock_reason_<code>`), and where
# the cases it opened wait for their after-commit alert.
FOUND_REASON = "delivered_unrecorded"
_OPENED_CASES_KEY = "van_stock_override_case_ids"


def delivery_key(order_id: int, product_id: int) -> str:
    """The idempotency key of an order's delivery movement for one product."""
    return f"deliver:{order_id}:{product_id}"


def found_key(order_id: int, product_id: int) -> str:
    """The idempotency key of the `found` an override books for an order's product."""
    return f"found-on-deliver:{order_id}:{product_id}"


class _Judgement(NamedTuple):
    vehicle_id: Optional[int]
    block: Optional[Dict[str, Any]]


def _needed(order: Order) -> Dict[int, int]:
    """`{product id: units}` of the order's accessory lines, a product on two lines summed (`accessory_needs`)."""
    return accessory_needs((item.product, item.quantity) for item in order.order_items)


def _names(order: Order) -> Dict[int, str]:
    return {item.product_id: item.product.name for item in order.order_items if item.product is not None}


def _driver_of(order: Order) -> Optional[int]:
    delivery = order.delivery
    return delivery.delivery_person_id if delivery is not None else None


def _judge(order: Order, driver_user_id: Optional[int], needed: Dict[int, int], van=None) -> _Judgement:
    """The van the units leave from, or why they cannot: the one rule behind `book_block` and `book_delivered`.

    `van` is the driver's per-request `VanState` (`book_block` on the driver's card only): his `vehicle_for` and the
    van's holding come from it instead of fresh reads. `book_delivered` never passes one: it reads both after its
    locks."""
    from business_app.services.van_stock_service import VanStockService  # that module imports the ledger

    def block(reason: str, on_board: Dict[int, int]) -> Dict[str, Any]:
        names = _names(order)
        return {
            "reason": reason,
            "lines": [
                {
                    "product_id": product_id,
                    "product_name": names.get(product_id),
                    "needed": needed[product_id],
                    "on_board": on_board.get(product_id, 0),
                }
                for product_id in sorted(needed)
                if needed[product_id] > on_board.get(product_id, 0)
            ],
        }

    if not needed:
        return _Judgement(None, None)
    if driver_user_id is None:
        return _Judgement(None, block("no_driver", {}))
    fresh = van is None or not van.serves(driver_user_id)
    answer = VanStockService.vehicle_for(driver_user_id) if fresh else van.answer
    if answer.vehicle_id is None:
        return _Judgement(None, block(answer.reason, {}))
    on_board = StockBalances.on_vehicle(needed, answer.vehicle_id) if fresh else van.figures.holding(needed)
    if any(needed[product_id] > on_board[product_id] for product_id in needed):
        return _Judgement(answer.vehicle_id, block(STOCK_NOT_ON_BOARD_SHORT, on_board))
    return _Judgement(answer.vehicle_id, None)


class VanStockBooking:
    @staticmethod
    def book_block(order: Order, driver_user_id: Optional[int], *, van=None) -> Optional[Dict[str, Any]]:
        """Why `driver_user_id` cannot hand over this order's accessories now: `{reason, lines}` (`reason` one of
        `no_driver`, `short`, `no_trip`, `trip_no_vehicle`, `trip_reopened`; `lines` the products the van lacks,
        `{product_id, product_name, needed, on_board}`), or None (nothing to book, or the van holds every unit).

        It judges every accessory line of the order. `book_delivered` shares the rule (`_judge`) but skips the
        products already booked for this order (their movement is replayed, never judged again).

        Takes no lock. `book_delivered` runs `_judge` under the product locks, where it is decisive; the legacy route
        and the driver's card read it unlocked, the card from its per-request `VanState` (`van`)."""
        return _judge(order, driver_user_id, _needed(order), van).block

    @staticmethod
    def override_block(
        order: Order,
        *,
        actor_user_id: Optional[int],
        actor_role: Optional[str],
        collector_user_id: Optional[int] = None,
    ) -> Optional[str]:
        """The one answer to "may this person mark it delivered anyway?": None when he may, else why not.

        * `not_admin`: the actor's role claim is not admin. The staff bot, the legacy route and the bulk actions pass
          no role, so they never qualify.
        * `no_driver`: the order has no driver; the office assigns one first (an override books onto a driver's van).
        * `self_record`: the actor is the delivery's driver, or answers for or rides in that driver's van
          (`VanStockService.self_record`): the override books units onto the van he rides in (spec §6.13).
        * `not_collector`: the request records `collector_user_id` as the cash collector at the door (the Delivery
          page's actor on an order it settles in cash) and the collector rule refuses him
          (`CashCollectionService.may_collect_cash`): the Delivered could never be recorded there. None (the Orders
          page, which records no collector) is never asked.
        """
        from business_app.models.user import User
        from business_app.services.cash_collection_service import CashCollectionService
        from business_app.services.van_stock_service import VanStockService

        if actor_role != _OVERRIDE_ROLE:
            return "not_admin"
        driver = _driver_of(order)
        if driver is None:
            return "no_driver"
        if is_self(driver, actor_user_id):
            return "self_record"
        vehicle_id = VanStockService.vehicle_for(driver).vehicle_id
        if (
            vehicle_id is not None
            and actor_user_id is not None
            and VanStockService.self_record(vehicle_id, actor_user_id)
        ):
            return "self_record"
        if collector_user_id is not None and not CashCollectionService.may_collect_cash(
            db.session.get(User, int(collector_user_id))
        ):
            return "not_collector"
        return None

    @staticmethod
    def refuse_if_blocked(order: Order, *, actor_user_id: Optional[int], actor_role: Optional[str] = None) -> None:
        """Raise 409 `STOCK_NOT_ON_BOARD` (`details`: `book_block`'s `{reason, lines}` and `can_override`) when the
        order's driver cannot hand its accessories over now. Takes no lock and writes nothing."""
        VanStockBooking._refuse(
            order, _judge(order, _driver_of(order), _needed(order)).block, actor_user_id, actor_role
        )

    @staticmethod
    def _refuse(
        order: Order, block: Optional[Dict[str, Any]], actor_user_id, actor_role, collector_user_id=None
    ) -> None:
        if block is None:
            return
        can_override = (
            VanStockBooking.override_block(
                order, actor_user_id=actor_user_id, actor_role=actor_role, collector_user_id=collector_user_id
            )
            is None
        )
        raise ConflictError(
            _MESSAGES.get(block["reason"], _NO_VAN_MESSAGE),
            error_code="STOCK_NOT_ON_BOARD",
            details={**block, "can_override": can_override},
        )

    @staticmethod
    def book_delivered(
        order: Order,
        *,
        updated_by: Optional[int],
        actor_role: Optional[str] = None,
        override: bool = False,
        collector_user_id: Optional[int] = None,
    ) -> List[StockMovement]:
        """Book the order's accessories off the delivering driver's van: one `delivery` movement per product, van ->
        order, keyed `deliver:{order_id}:{product_id}`, naming the van's accountable driver, the delivering driver and
        `updated_by`. Returns them in product order; an order with no accessory returns [] and touches nothing.

        The caller holds the order's product rows (`OrderService.lock_for_delivered`), so the van read here
        (`vehicle_for`, after those locks) and its holding are what the booking moves. Refuses the whole transition
        with `refuse_if_blocked`'s 409. A product already booked for this order is not judged again: its movement is
        replayed through the ledger (the same row back; a different quantity is refused there).

        `override`: the admin's "Mark delivered anyway" (module docstring). Judged only when the van is short.
        `collector_user_id`: who this request records as the cash collector at the door (`override_block`).
        """
        needed = _needed(order)
        if not needed:
            return []
        booked = {
            movement.product_id: movement
            for movement in StockMovement.query.filter(
                StockMovement.idempotency_key.in_([delivery_key(order.id, product_id) for product_id in needed])
            )
        }
        driver = _driver_of(order)
        pending = {product_id: units for product_id, units in needed.items() if product_id not in booked}
        judgement = _judge(order, driver, pending)
        missing = VanStockBooking._missing_units(
            order, judgement, override, updated_by, actor_role, collector_user_id=collector_user_id
        )

        actor = int(updated_by) if updated_by is not None else None
        movements = []
        for product_id in sorted(needed):
            replay = booked.get(product_id)
            units = missing.get(product_id)
            if units is not None and judgement.vehicle_id is None:
                _found, delivered = StockLedger.found_and_deliver_unplaced(
                    product_id,
                    needed[product_id],
                    actor_user_id=actor,
                    order_id=order.id,
                    delivery_id=order.delivery.id,
                    delivering_driver_id=driver,
                    found_key=found_key(order.id, product_id),
                    delivery_key=delivery_key(order.id, product_id),
                    reason=FOUND_REASON,
                )
                movements.append(delivered)
                continue
            if units is not None:
                StockLedger.move(
                    product_id,
                    units,
                    StockMovementType.FOUND,
                    from_place=StockPlace.OUTSIDE,
                    to_place=StockPlace.VEHICLE,
                    to_vehicle_id=judgement.vehicle_id,
                    actor_user_id=actor,
                    idempotency_key=found_key(order.id, product_id),
                    order_id=order.id,
                    reason=FOUND_REASON,
                )
            movements.append(
                StockLedger.move(
                    product_id,
                    needed[product_id],
                    StockMovementType.DELIVERY,
                    from_place=StockPlace.VEHICLE,
                    from_vehicle_id=replay.from_vehicle_id if replay is not None else judgement.vehicle_id,
                    to_place=StockPlace.ORDER,
                    actor_user_id=actor,
                    idempotency_key=delivery_key(order.id, product_id),
                    order_id=order.id,
                    delivery_id=order.delivery.id,
                    delivering_driver_id=driver,
                )
            )
        VanStockBooking._open_cases(order, missing, judgement.vehicle_id, driver, actor)
        return movements

    @staticmethod
    def _missing_units(
        order: Order,
        judgement: _Judgement,
        override: bool,
        actor_user_id,
        actor_role: Optional[str],
        *,
        collector_user_id: Optional[int] = None,
    ) -> Dict[int, int]:
        """`{product id: units the van lacks}` the override will book as found; {} when nothing is short. Without the
        override, or when `override_block` says no, the transition is refused here."""
        if judgement.block is None:
            return {}
        if not override:
            VanStockBooking._refuse(order, judgement.block, actor_user_id, actor_role, collector_user_id)
        why_not = VanStockBooking.override_block(
            order, actor_user_id=actor_user_id, actor_role=actor_role, collector_user_id=collector_user_id
        )
        if why_not == "not_admin":
            raise ForbiddenError(
                "Only an admin may mark this delivered without the units on record",
                error_code="STOCK_OVERRIDE_FORBIDDEN",
            )
        if why_not == "self_record":
            raise ConflictError(
                "You cannot record units onto the van you ride in",
                details={"block_code": "self_record"},
                error_code="STOCK_ACTION_BLOCKED",
            )
        if why_not is not None:  # no_driver, not_collector: the plain refusal
            VanStockBooking._refuse(order, judgement.block, actor_user_id, actor_role, collector_user_id)
        return {line["product_id"]: line["needed"] - line["on_board"] for line in judgement.block["lines"]}

    @staticmethod
    def _open_cases(
        order: Order, missing: Dict[int, int], vehicle_id: Optional[int], driver: Optional[int], actor: Optional[int]
    ) -> None:
        """One `delivered_unrecorded` case per product the override booked, naming the delivery's driver; the order id
        ties it to its `found` (Task 12's "Load was not recorded" reverses that one)."""
        if not missing:
            return
        now = timezone_utils.get_utc_now()
        names = {item.product_id: item.product for item in order.order_items if item.product is not None}
        cases = [
            StockCase(
                kind=StockCaseKind.DELIVERED_UNRECORDED.value,
                product_id=product_id,
                vehicle_id=vehicle_id,
                driver_id=driver,
                opened_by_user_id=actor,
                order_id=order.id,
                quantity=units,
                discovered_at=now,
                unit_price=names[product_id].catalogue_unit_price,
                status=StockCaseStatus.OPEN.value,
            )
            for product_id, units in sorted(missing.items())
        ]
        db.session.add_all(cases)
        db.session.flush()
        db.session.info.setdefault(_OPENED_CASES_KEY, []).extend(case.id for case in cases)

    @staticmethod
    def announce_opened_cases() -> None:
        """After the commit: publish the alert of every case an override opened in this transaction
        (`VanStockAlerts.case_opened`, the one place that posts Slack and asks the driver to explain). A case a
        rollback took back is gone and skipped. Never raises."""
        from business_app.services.van_stock.alerts import VanStockAlerts

        for case_id in db.session.info.pop(_OPENED_CASES_KEY, []):
            if db.session.get(StockCase, case_id) is not None:
                VanStockAlerts.case_opened(case_id)
