"""Van stock rules the admin panel and the driver read, and the warehouse doors (spec 2026-11-18 §6.12, §6.16,
§6.19, §6.20).

Who answers for a van (`accountable_driver`), which van a driver delivers from (`vehicle_for`), who is on a van
(`drivers_on`, derived from `vehicle_for`), what a van can still promise (`free_units`) and what a driver's van lacks
for an order (`van_shortfall`) are decided here and only here, each read without a lock, and so are the refusals of
a count (`self_record`, `count_block`), of a load (`load_block`, with `todays_need` beside it) and of a case decision
(`case_rules`, with `case_move`: where each decision puts the units) and of a transfer between vans (`transfer_block`,
with `sending_van` / `receiving_van` and `can_give` beside it). Every write goes through the one ledger
(`van_stock/ledger.py`) under the product row lock; counts are submitted in `van_stock/counts.py`, loads and returns
in `van_stock/loads.py`, case decisions and explanations in `van_stock/cases.py`, transfers in
`van_stock/transfers.py`.
"""

from functools import cached_property
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import aliased

from business_app import db
from business_app.models.bottle import DriverBottleSession
from business_app.models.delivery import Delivery
from business_app.models.order import Order, OrderItem
from business_app.models.product import Product
from business_app.models.user import User
from business_app.models.van_stock import (
    StockCase,
    StockCount,
    StockCountLine,
    StockHolding,
    StockLoad,
    StockMovement,
    StockTransfer,
    StockTransferLine,
)
from business_app.models.vehicle import Vehicle
from business_app.serializers.sales_serializers import _iso
from business_app.serializers.van_stock_serializers import (
    NOTE_MAX_LENGTH,
    RECEIPT_REASONS,
    WRITE_OFF_REASONS,
    StockMovementListQuery,
    StockMovementRow,
)
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.self_decision import is_self, self_decision_refused
from business_app.services.stock_ownership import accessory_needs
from business_app.services.stock_permissions import STOCK_WRITE_OFF_PERMISSIONS
from business_app.services.van_stock.ledger import CASE_KINDS_HOLDING_UNITS, StockBalances, StockLedger
from business_app.utils import timezone_utils
from business_app.utils.decorators import has_admin_permission
from business_app.utils.exceptions import ValidationError
from business_app.utils.local_windows import local_date
from business_app.utils.state_validators import DRIVER_HELD_ORDER_STATUSES
from business_app.utils.transactions import transactional
from shared.enums import (
    STOCK_CASE_DECISIONS,
    DriverBottleSessionStatus,
    StockCaseDecision,
    StockCaseKind,
    StockCaseStatus,
    StockCountAnswer,
    StockCountKind,
    StockMovementType,
    StockPlace,
    StockTransferStatus,
    StockWriteOffReason,
)
from shared.staff_constants import StockNoVanReason, StockTransferBlock, VehicleOpenBlock


def labels_by_id(model, ids: Iterable[Optional[int]], label) -> Dict[int, str]:
    """`{id: label(row)}` for the non-null ids, one statement."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {row.id: label(row) for row in model.query.filter(model.id.in_(wanted)).all()}


def _movement_rows(movements: List[StockMovement]) -> List[Dict[str, Any]]:
    products = labels_by_id(Product, (m.product_id for m in movements), lambda p: p.name)
    vans = labels_by_id(Vehicle, (v for m in movements for v in (m.from_vehicle_id, m.to_vehicle_id)), lambda v: v.name)
    people = labels_by_id(
        User,
        (u for m in movements for u in (m.accountable_driver_id, m.delivering_driver_id, m.actor_user_id)),
        lambda u: u.full_name,
    )
    return [
        StockMovementRow(
            id=m.id,
            occurred_at=_iso(m.occurred_at),
            type=m.movement_type,
            product_id=m.product_id,
            product_name=products.get(m.product_id),
            quantity=m.quantity,
            from_place=m.from_place,
            from_vehicle_id=m.from_vehicle_id,
            from_vehicle_name=vans.get(m.from_vehicle_id),
            to_place=m.to_place,
            to_vehicle_id=m.to_vehicle_id,
            to_vehicle_name=vans.get(m.to_vehicle_id),
            accountable_driver_id=m.accountable_driver_id,
            accountable_driver_name=people.get(m.accountable_driver_id),
            delivering_driver_id=m.delivering_driver_id,
            delivering_driver_name=people.get(m.delivering_driver_id),
            actor_user_id=m.actor_user_id,
            actor_name=people.get(m.actor_user_id),
            order_id=m.order_id,
            count_id=m.count_id,
            case_id=m.case_id,
            transfer_id=m.transfer_id,
            load_id=m.load_id,
            reverses_movement_id=m.reverses_movement_id,
            reason=m.reason,
            unit_price=m.unit_price,
            notes=m.notes,
            flagged_self=bool(m.flagged_self),
        ).model_dump()
        for m in movements
    ]


class VanAnswer(NamedTuple):
    """Which van a driver delivers from: the van, or None with the reason the bot shows (a `StockNoVanReason` value:
    `no_trip`, `trip_no_vehicle`, `trip_reopened`)."""

    vehicle_id: Optional[int]
    reason: Optional[str]


class VanLine(NamedTuple):
    """One accessory on one van: its balance and the units on its drivers' stops under way."""

    on_board: int
    promised: int

    @property
    def difference(self) -> int:
        """The spec's free units: balance - promised, below zero when over-promised (`free_units`)."""
        return self.on_board - self.promised

    @property
    def free(self) -> int:
        """What the 🚚 screen and the van row publish: the difference clamped at 0, like the trip's `free_on_trip`."""
        return max(0, self.difference)

    def listed(self, product: Product) -> bool:
        """A driver screen / van row lists an accessory while it is active, or while the van has units of it on
        board or promised; a retired accessory with nothing on the van drops off."""
        return bool(product.is_active) or self.on_board != 0 or self.promised != 0


class VanFigures:
    """One van's figures, each read at most once and only when a line is asked for: its holding (one statement) and
    the units on stops of `drivers_on(vehicle)` already On the way or Arrived (`promised_stops_query`, one statement,
    per stop). THE source of `VanLine` (`van_lines`, `free_units`, `van_shortfall`) and of the holding `book_block`
    judges a per-request `VanState` against. Read-only, no lock."""

    def __init__(self, vehicle_id: int):
        self.vehicle_id = vehicle_id

    @cached_property
    def on_board(self) -> Dict[int, int]:
        """`{product id: units}` the van holds (a product it holds none of is absent)."""
        rows = db.session.query(StockHolding.product_id, StockHolding.quantity).filter(
            StockHolding.place == StockPlace.VEHICLE.value, StockHolding.vehicle_id == self.vehicle_id
        )
        return {int(product_id): int(quantity or 0) for product_id, quantity in rows}

    @cached_property
    def promised_by_stop(self) -> Dict[int, Dict[int, int]]:
        """`{delivery id: {product id: units}}` of the crew's stops under way (each delivery is one order's)."""
        drivers = VanStockService.drivers_on(self.vehicle_id)
        if not drivers:
            return {}
        rows = (
            BottleTrackingService.promised_stops_query(drivers)
            .join(OrderItem, OrderItem.order_id == Order.id)
            .with_entities(Delivery.id, OrderItem.product_id, func.sum(OrderItem.quantity))
            .group_by(Delivery.id, OrderItem.product_id)
        )
        stops: Dict[int, Dict[int, int]] = {}
        for delivery_id, product_id, units in rows:
            stops.setdefault(int(delivery_id), {})[int(product_id)] = int(units or 0)
        return stops

    def holding(self, product_ids: Iterable[int]) -> Dict[int, int]:
        """The van's balance of each of `product_ids` (0 for one it does not hold)."""
        return {product_id: self.on_board.get(product_id, 0) for product_id in product_ids}

    def line(self, product_id: int, *, exclude_delivery_id: Optional[int] = None) -> VanLine:
        """One accessory on this van; `exclude_delivery_id` leaves that stop's units out of the promised ones."""
        promised = sum(
            units.get(product_id, 0)
            for delivery_id, units in self.promised_by_stop.items()
            if delivery_id != exclude_delivery_id
        )
        return VanLine(self.on_board.get(product_id, 0), promised)


class VanState:
    """One driver's van for one request (`GET /staff/delivery/active`, the dispatch snapshot), as `DriverTripState`
    serves the trip side: `vehicle_for` and the van's figures, each read at most once and only when a row with an
    accessory asks. Every row's `van_shortfall` and the Delivered step's `book_block` read it. Read-only, no lock."""

    def __init__(self, driver_user_id: int):
        self.driver_user_id = int(driver_user_id)

    def serves(self, driver_user_id: Optional[int]) -> bool:
        return driver_user_id is not None and int(driver_user_id) == self.driver_user_id

    @cached_property
    def answer(self) -> VanAnswer:
        return VanStockService.vehicle_for(self.driver_user_id)

    @cached_property
    def figures(self) -> Optional[VanFigures]:
        """The van's figures, or None when the driver is on no van."""
        return VanFigures(self.answer.vehicle_id) if self.answer.vehicle_id is not None else None


def vehicle_ref(vehicle: Optional[Vehicle]) -> Optional[Dict[str, Any]]:
    """A van as every payload names it, `{id, name, plate_number}`, or None (the session payload's `vehicle`, the
    🚚 screen, the van-stock rows)."""
    return None if vehicle is None else {"id": vehicle.id, "name": vehicle.name, "plate_number": vehicle.plate_number}


def _accessories() -> List[Product]:
    """Every accessory, in the order the Van stock page and the 🚚 screen list them."""
    return Product.query.filter(Product.is_accessory).order_by(Product.name, Product.id).all()


def _pending_transfers(vehicle_id: int):
    """The van's transfers still waiting for the receiver, either way: sent from this van, or sent to a driver on it
    (`drivers_on`). A pending transfer has no `to_vehicle_id` yet; it is written at the receiver's answer (§6.17)."""
    to_this_van = StockTransfer.receiver_user_id.in_(VanStockService.drivers_on(vehicle_id))
    return StockTransfer.query.filter(
        StockTransfer.status == StockTransferStatus.PENDING.value,
        or_(StockTransfer.from_vehicle_id == vehicle_id, to_this_van),
    )


def _units_on_vans(vehicle_ids: Iterable[int]) -> Dict[int, int]:
    """`{van id: units of every accessory}` of those of `vehicle_ids` that hold at least one unit. One statement."""
    rows = (
        db.session.query(StockHolding.vehicle_id, func.sum(StockHolding.quantity))
        .filter(
            StockHolding.place == StockPlace.VEHICLE.value,
            StockHolding.vehicle_id.in_(list(vehicle_ids)),
            StockHolding.quantity > 0,
        )
        .group_by(StockHolding.vehicle_id)
    )
    return {int(vehicle_id): int(units) for vehicle_id, units in rows}


def _ids(query, model) -> List[int]:
    """The ids of `model`'s rows the query finds, ascending."""
    return sorted(int(row_id) for (row_id,) in query.with_entities(model.id))


def _incoming_transfers(driver_user_id: int):
    """The transfers waiting for this driver's count (he is their receiver), oldest first: the 📥 inbox, the hub's
    `incoming_pending` and the 🚚 screen's `pending_transfers_in`."""
    return StockTransfer.query.filter(
        StockTransfer.status == StockTransferStatus.PENDING.value,
        StockTransfer.receiver_user_id == int(driver_user_id),
    ).order_by(StockTransfer.sent_at, StockTransfer.id)


def _outgoing_transfers(driver_user_id: int):
    """The transfers this driver sent that still wait for the receiver's count, oldest first: the 📥 inbox's 📤
    section (`StockTransfers.pending`), the hub's `outgoing_pending`, the 🚚 screen's `pending_transfers_out` and the
    deactivation guard (`holds_stock`). The cancel write guard (`StockTransfers._cancel`) is this predicate, re-checked
    under the transfer's row lock."""
    return StockTransfer.query.filter(
        StockTransfer.status == StockTransferStatus.PENDING.value,
        StockTransfer.sender_user_id == int(driver_user_id),
    ).order_by(StockTransfer.sent_at, StockTransfer.id)


def _van_open_trip(vehicle_id_column) -> List[Any]:
    """THE "van's open trip" conditions, against a van id column: OPEN and not reopened, as the partial unique index
    `uq_driver_bottle_sessions_open_vehicle` holds it (`open_trip`, `van_free_to_open`)."""
    return [
        DriverBottleSession.vehicle_id == vehicle_id_column,
        DriverBottleSession.status == DriverBottleSessionStatus.OPEN,
        DriverBottleSession.reopened_at.is_(None),
    ]


def _latest_trip_id(vehicle_id):
    """THE "latest trip of this van": the id of its newest trip by `started_at`, any status, as a scalar subquery
    against a van id or a van id column (`_accountable`, `_vans_answered_by`)."""
    trip = aliased(DriverBottleSession)  # the enclosing query reads the trips table itself
    return (
        db.session.query(trip.id)
        .filter(trip.vehicle_id == vehicle_id)
        .order_by(trip.started_at.desc(), trip.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def _count_place(vehicle_id: Optional[int]):
    """The counts of one van, or of the warehouse (`None`)."""
    return StockCount.vehicle_id.is_(None) if vehicle_id is None else StockCount.vehicle_id == vehicle_id


def concerning(vehicle_id: int) -> List[Any]:
    """The conditions, any of which makes a case concern the van: it is on the van, or of a transfer sent from it or
    received onto it (a transfer case concerns both vans, spec §6.16; `to_vehicle_id` is written at the receiver's
    answer). The open-case refusals and the Cases tab's van filter both read it."""
    transfers = db.session.query(StockTransfer.id).filter(
        or_(StockTransfer.from_vehicle_id == vehicle_id, StockTransfer.to_vehicle_id == vehicle_id)
    )
    return [StockCase.vehicle_id == vehicle_id, StockCase.transfer_id.in_(transfers)]


def naming(driver_id: int) -> Any:
    """A case names a driver: the period's driver, or the other driver of a transfer case."""
    return or_(StockCase.driver_id == driver_id, StockCase.second_driver_id == driver_id)


def _open_cases(vehicle_id: int, *, naming_driver_id: Optional[int] = None):
    """The van's open cases (`concerning`). With `naming_driver_id`, also every open case naming that driver
    (`driver_id` or `second_driver_id`), on any van."""
    concerns = concerning(vehicle_id)
    if naming_driver_id is not None:
        concerns.append(naming(naming_driver_id))
    return StockCase.query.filter(StockCase.status == StockCaseStatus.OPEN.value, or_(*concerns))


# A count found more than the record: nothing moves until the case is decided, so the record still lacks the units.
_COUNT_OVER_KINDS = (StockCaseKind.VAN_OVER.value, StockCaseKind.WAREHOUSE_OVER.value)


def _open_over_cases(vehicle_id: Optional[int]):
    """This van's (None = the warehouse's) undecided cases of a count that found more than the record."""
    place = StockCase.vehicle_id.is_(None) if vehicle_id is None else StockCase.vehicle_id == vehicle_id
    return StockCase.query.filter(
        place, StockCase.kind.in_(_COUNT_OVER_KINDS), StockCase.status == StockCaseStatus.OPEN.value
    )


def _recount_pending(vehicle_id: Optional[int]):
    """The counts of this van (None = the warehouse) a driver disagreed with whose recount is not done yet."""
    return StockCount.query.filter(_count_place(vehicle_id), StockCount.recount_pending.is_(True))


class DriverStockBusiness(NamedTuple):
    """What a person still has to do with van stock (`VanStockService.driver_stock_business`). Every list holds
    distinct ids, ascending."""

    held_vehicle_ids: List[int]  # the vans he answers for that hold units
    held_units: int  # the units on them
    transfer_ids: List[int]  # pending: his own (sent or received), or of a van he answers for
    case_ids: List[int]  # open, naming him
    recount_ids: List[int]  # counts he disagreed with whose recount is not done
    waiting_count_ids: List[int]  # counts waiting for his answer
    waiting_load_ids: List[int]  # loads he has not answered


class CaseMove(NamedTuple):
    """The one movement a case decision writes (`VanStockService.case_move`)."""

    type: StockMovementType
    quantity: int
    from_place: StockPlace
    to_place: StockPlace
    from_vehicle_id: Optional[int] = None
    to_vehicle_id: Optional[int] = None
    reason: Optional[str] = None
    reverses_movement_id: Optional[int] = None

    @property
    def onto_van_from_warehouse(self) -> bool:
        """Warehouse stock put onto a van ("Load was not recorded", Correct to N toward the van): it goes to the van's
        driver like a load (spec §6.16), since a manager's write-off of that van's next shortage would otherwise work
        as a warehouse write-off."""
        return self.from_place is StockPlace.WAREHOUSE and self.to_place is StockPlace.VEHICLE


# The decisions that take units from the warehouse or a van, so can find too few there (`warehouse_short`,
# `sending_van_short`); every other decision moves units out of the case, or onto a place, or nothing.
_TAKES_FROM_A_BALANCE = (StockCaseDecision.LOAD_NOT_RECORDED.value, StockCaseDecision.CORRECTED.value)


def _money(value) -> Optional[float]:
    return None if value is None else float(value)


def _lawyer_note(case: StockCase, today) -> bool:
    """A chargeable case from its second month after discovery on (the day of discovery + 1 calendar month, on the
    Tashkent date, or on the decision's date once decided): the charge screen adds "check with the lawyer" (spec
    §6.16, §7 B: recovery by order reportedly within one month of discovery)."""
    if case.charge_deadline is None:
        return False
    on = local_date(case.decided_at) if case.decided_at is not None else today
    return on >= local_date(case.discovered_at) + relativedelta(months=1)


# The counts a load may follow (spec §6.13 step 1): an office count, or the recount that replaced a disputed one. A
# handover count is the receiving driver's, never a load's step 1 (§6.15).
_LOAD_STEP_ONE_KINDS = (StockCountKind.OFFICE.value, StockCountKind.RECOUNT.value)


class VanStockService:
    # The reasons a van cannot be taken out of service, in the order they are checked. The admin UI renders each
    # as `van_stock_vehicle_block_<reason>`; the vans list publishes the first as `deactivate_block_code`.
    HOLD_REASONS = ("holds_units", "open_trip", "transfer_pending", "open_case")

    @staticmethod
    def vehicle_holds_stock(vehicle_id: int) -> Optional[str]:
        """The first reason the van still has stock business (one of `HOLD_REASONS`), or None when it has none."""
        if _units_on_vans([vehicle_id]):
            return "holds_units"
        if VanStockService.open_trip(vehicle_id) is not None:
            return "open_trip"
        if _pending_transfers(vehicle_id).first() is not None:
            return "transfer_pending"
        if _open_cases(vehicle_id).first() is not None:
            return "open_case"
        return None

    @staticmethod
    def _vans_answered_by(driver_user_id: int) -> List[int]:
        """The vans this person answers for, ascending: every van whose own latest trip (`_latest_trip_id`) is his,
        which can be several. Unlike `accountable_driver` it does not ask whether he is still an active driver: a van
        he left loaded stays his after he is switched off. One statement."""
        rows = (
            db.session.query(Vehicle.id)
            .join(DriverBottleSession, DriverBottleSession.id == _latest_trip_id(Vehicle.id))
            .filter(DriverBottleSession.driver_user_id == int(driver_user_id))
            .order_by(Vehicle.id)
        )
        return [int(van_id) for (van_id,) in rows]

    @staticmethod
    def driver_stock_business(driver_user_id: int) -> DriverStockBusiness:
        """Everything in van stock this person still has to do with (`DriverStockBusiness`), for an active driver and
        for one already switched off. Read-only, no lock."""
        uid = int(driver_user_id)
        vans = VanStockService._vans_answered_by(uid)
        held = _units_on_vans(vans)
        transfers = [_outgoing_transfers(uid), _incoming_transfers(uid), *(_pending_transfers(van) for van in vans)]
        return DriverStockBusiness(
            held_vehicle_ids=sorted(held),
            held_units=sum(held.values()),
            transfer_ids=sorted({i for query in transfers for i in _ids(query, StockTransfer)}),
            case_ids=_ids(
                StockCase.query.filter(StockCase.status == StockCaseStatus.OPEN.value, naming(uid)), StockCase
            ),
            recount_ids=_ids(
                StockCount.query.filter(StockCount.recount_pending.is_(True), StockCount.answering_driver_id == uid),
                StockCount,
            ),
            waiting_count_ids=_ids(
                StockCount.query.filter(StockCount.awaiting_answer_clause(), StockCount.answering_driver_id == uid),
                StockCount,
            ),
            waiting_load_ids=_ids(
                StockLoad.query.filter(StockLoad.answer.is_(None), StockLoad.accountable_driver_id == uid), StockLoad
            ),
        )

    @staticmethod
    def holds_stock(driver_user_id: int) -> bool:
        """Whether the driver still has van-stock business that keeps him from being deactivated (spec §6.22): a van he
        answers for holds units or has a pending transfer, a pending transfer is his own (sender or receiver), or an
        open case names him (`driver_id` or `second_driver_id`). Read from `driver_stock_business`, whose pending
        recounts and unanswered counts and loads do not refuse it. The one driver-deactivation guard
        (`StaffService.assert_driver_can_be_deactivated`) is its only caller."""
        business = VanStockService.driver_stock_business(driver_user_id)
        return bool(business.held_vehicle_ids or business.transfer_ids or business.case_ids)

    # --- Who answers for a van, and which van a driver delivers from (spec §6.12) --------------------------------

    @staticmethod
    def open_trip(vehicle_id: int) -> Optional[DriverBottleSession]:
        """THE van's open trip: OPEN and not reopened, as the partial unique index
        `uq_driver_bottle_sessions_open_vehicle` holds it (`_van_open_trip`). A reopened trip carries no van for
        stock."""
        return DriverBottleSession.query.filter(*_van_open_trip(vehicle_id)).first()

    @staticmethod
    def van_free_to_open(driver_user_id: int) -> bool:
        """THE rule of the water-receive line ("open your trip on the van first", spec §6.18), the Load screen's and
        the hub's `van_free_to_open`: this driver may open a trip of his own (none of his own and none he co-drives,
        `BottleTrackingService.may_open_trip`, the reader the open refuses from) while some active van has no open trip
        (`_van_open_trip`)."""
        if not BottleTrackingService().may_open_trip(driver_user_id):
            return False
        busy = db.session.query(DriverBottleSession.id).filter(*_van_open_trip(Vehicle.id)).exists()
        return db.session.query(Vehicle.id).filter(Vehicle.is_active.is_(True), ~busy).first() is not None

    @staticmethod
    def _accountable(vehicle_id: int):
        """`(driver id, since)` of the van's latest trip (`_latest_trip_id`) while its driver is an active driver
        (`BottleTrackingService.active_drivers_query`), or None. One statement."""
        return (
            BottleTrackingService.active_drivers_query()
            .join(DriverBottleSession, DriverBottleSession.driver_user_id == User.id)
            .filter(DriverBottleSession.id == _latest_trip_id(vehicle_id))
            .with_entities(User.id, DriverBottleSession.started_at)
            .first()
        )

    @staticmethod
    def accountable_driver(vehicle_id: int) -> Optional[int]:
        """The driver who answers for the van: the opener of its latest trip, whatever that trip's status, while he
        is an active driver. Nobody sets or ends it; an empty van whose last driver was deactivated has none."""
        row = VanStockService._accountable(vehicle_id)
        return None if row is None else int(row[0])

    @staticmethod
    def vehicle_for(driver_user_id: int) -> VanAnswer:
        """The van this driver delivers from, worked out now, never stored: his effective trip's van (his own open
        trip or the one he co-drives); with no trip, the van of his latest trip while he still answers for it.

        This is the spec's literal reading (§6.12): with no trip, only his LATEST own trip is read. A later trip with
        no van (one opened by receiving a hand-off, say) gives `no_trip`, though he may still answer for an older van.
        """
        driver_user_id = int(driver_user_id)
        session = BottleTrackingService().get_effective_session(driver_user_id)
        if session is not None:
            if session.reopened_at is not None:
                return VanAnswer(None, StockNoVanReason.TRIP_REOPENED.value)
            if session.vehicle_id is None:
                return VanAnswer(None, StockNoVanReason.TRIP_NO_VEHICLE.value)
            return VanAnswer(session.vehicle_id, None)
        latest_van = (
            db.session.query(DriverBottleSession.vehicle_id)
            .filter(DriverBottleSession.driver_user_id == driver_user_id)
            .order_by(DriverBottleSession.started_at.desc(), DriverBottleSession.id.desc())
            .limit(1)
            .scalar()
        )
        if latest_van is not None and VanStockService.accountable_driver(latest_van) == driver_user_id:
            return VanAnswer(latest_van, None)
        return VanAnswer(None, StockNoVanReason.NO_TRIP.value)

    @staticmethod
    def drivers_on(vehicle_id: int) -> List[int]:
        """Every driver whose `vehicle_for` is this van, sorted: the crew of its open trip; with none, its
        accountable driver while his `vehicle_for` is this van."""
        session = VanStockService.open_trip(vehicle_id)
        if session is not None:
            return BottleTrackingService.crew_driver_ids(session)
        accountable = VanStockService.accountable_driver(vehicle_id)
        if accountable is not None and VanStockService.vehicle_for(accountable).vehicle_id == vehicle_id:
            return [accountable]
        return []

    @staticmethod
    def self_record(vehicle_id: int, actor_user_id: int) -> bool:
        """An office person acting on the van he answers for or rides in (spec §6.13, by user id, admins included):
        he is its accountable driver or in `drivers_on(vehicle)`."""
        actor = int(actor_user_id)
        if VanStockService.accountable_driver(vehicle_id) == actor:
            return True
        return actor in VanStockService.drivers_on(vehicle_id)

    @staticmethod
    def stop_under_way(vehicle_id: int) -> bool:
        """A stop of the van's drivers (`drivers_on`) carrying an accessory is On the way or Arrived
        (`stops_under_way`). A water-only stop never counts."""
        return VanStockService.stops_under_way(VanStockService.drivers_on(vehicle_id))

    @staticmethod
    def _stops_under_way_query(driver_ids: Iterable[int]):
        """THE "accessory stop under way" rule: the orders of these drivers' stops carrying an accessory (any, retired
        included) that are On the way or Arrived (`promised_stops_query`, the stops `van_lines` counts as promised).
        A water-only stop never counts. None for no driver."""
        ids = sorted({int(driver_id) for driver_id in driver_ids})
        if not ids:
            return None
        return (
            BottleTrackingService.promised_stops_query(ids)
            .join(OrderItem, OrderItem.order_id == Order.id)
            .join(Product, Product.id == OrderItem.product_id)
            .filter(Product.is_accessory, OrderItem.quantity > 0)
        )

    @staticmethod
    def stops_under_way(driver_ids: Iterable[int]) -> bool:
        """Whether one of these drivers has an accessory stop under way (`_stops_under_way_query`). One statement."""
        query = VanStockService._stops_under_way_query(driver_ids)
        return query is not None and query.with_entities(Order.id).first() is not None

    @staticmethod
    def stops_under_way_list(driver_ids: Iterable[int]) -> List[Dict[str, Any]]:
        """These drivers' accessory stops under way (`_stops_under_way_query`), `[{order_id, driver_name}]` by order
        id: the stops the owner's close is refused for and the force-close's Slack alert lists. Two statements."""
        query = VanStockService._stops_under_way_query(driver_ids)
        if query is None:
            return []
        rows = query.with_entities(Order.id, Delivery.delivery_person_id).distinct().order_by(Order.id).all()
        names = labels_by_id(User, (driver_id for _order_id, driver_id in rows), lambda user: user.full_name)
        return [{"order_id": order_id, "driver_name": names.get(driver_id)} for order_id, driver_id in rows]

    @staticmethod
    def van_lines(
        vehicle_id: int, product_ids: Iterable[int], *, exclude_delivery_id: Optional[int] = None
    ) -> Dict[int, VanLine]:
        """`{product id: VanLine}`: the van's balance and the units on stops of `drivers_on(vehicle)` already On the
        way or Arrived (`promised_stops_query`). `exclude_delivery_id` leaves that stop out, for a caller judging that
        one stop."""
        figures = VanFigures(vehicle_id)
        return {
            product_id: figures.line(product_id, exclude_delivery_id=exclude_delivery_id)
            for product_id in sorted(set(product_ids))
        }

    @staticmethod
    def free_units(vehicle_id: int, product_id: int, *, exclude_delivery_id: Optional[int] = None) -> int:
        """Units of one accessory the van can still promise: the raw difference (`VanLine.difference`), below zero
        when over-promised, for internal comparisons. Screens publish `VanLine.free`, clamped at 0."""
        lines = VanStockService.van_lines(vehicle_id, [product_id], exclude_delivery_id=exclude_delivery_id)
        return lines[product_id].difference

    @staticmethod
    def van_shortfall(
        driver_user_id: Optional[int],
        order: Order,
        *,
        lines: Optional[Iterable[Tuple[Product, int]]] = None,
        delivery_id: Optional[int] = None,
        van: Optional[VanState] = None,
    ) -> List[Dict[str, Any]]:
        """ "Before he goes" (spec §6.14): each accessory line of `order` the free units of the driver's van
        (`vehicle_for`) do not cover, `[{product_id, product_name, needed, free}]` in product order; [] when every line
        is covered, for an order with no accessory and for an order with no driver (`driver_user_id` None).

        `free` is the van's free units (`free_units`) without this order's own stop (`delivery_id`, else the order's
        delivery; as the trip side's `trip_shortfall` excludes it), so a stop under way with exactly its own unit on
        board is not short; published clamped at 0, like the 🚚 screen's. A driver on no van has 0 free of everything.

        `lines` (`[(product, quantity)]`) judges those lines in place of the order's own: the edit preview's lines after
        the edit. `van` is this driver's per-request `VanState`, so many rows read his van once; without it (or for
        another driver) the van is read for this call. Informational only, read unlocked: auto-assign and pool
        suggestions skip on it (`can_carry`), the driver's card, the dispatch row and the edit preview show it;
        nothing is refused for it."""
        if driver_user_id is None:
            return []
        pairs = list(lines) if lines is not None else [(item.product, item.quantity) for item in order.order_items]
        needed = accessory_needs(pairs)
        if not needed:
            return []
        names = {product.id: product.name for product, _ in pairs if product is not None}
        if van is None or not van.serves(driver_user_id):
            van = VanState(driver_user_id)
        if delivery_id is None and order.delivery is not None:
            delivery_id = order.delivery.id
        figures = van.figures
        short = []
        for product_id in sorted(needed):
            line = figures.line(product_id, exclude_delivery_id=delivery_id) if figures else VanLine(0, 0)
            if needed[product_id] > line.difference:
                short.append(
                    {
                        "product_id": product_id,
                        "product_name": names[product_id],
                        "needed": needed[product_id],
                        "free": line.free,
                    }
                )
        return short

    @staticmethod
    def mine(driver_user_id: int) -> Dict[str, Any]:
        """`GET /staff/stock/mine`: the van the driver delivers from (or the reason he has none), who answers for it
        and its accessories. Never an expected figure."""
        driver_user_id = int(driver_user_id)
        answer = VanStockService.vehicle_for(driver_user_id)
        vehicle = db.session.get(Vehicle, answer.vehicle_id) if answer.vehicle_id is not None else None
        accountable = VanStockService.accountable_driver(vehicle.id) if vehicle is not None else None
        lines = []
        if vehicle is not None:
            products = _accessories()
            figures = VanStockService.van_lines(vehicle.id, [p.id for p in products])
            lines = [
                {
                    "product_id": p.id,
                    "name": p.name,
                    "on_board": figures[p.id].on_board,
                    "promised": figures[p.id].promised,
                    "free": figures[p.id].free,
                }
                for p in products
                if figures[p.id].listed(p)
            ]
        return {
            "vehicle": vehicle_ref(vehicle),
            "reason": answer.reason,
            "is_accountable": accountable is not None and accountable == driver_user_id,
            "accountable_driver_name": labels_by_id(User, [accountable], lambda u: u.full_name).get(accountable),
            "lines": lines,
            # The last count the driver answers or made: an office count or a handover count, never a recount.
            "last_count": (
                VanStockService.last_count(vehicle.id, (StockCountKind.OFFICE, StockCountKind.HANDOVER))
                if vehicle is not None
                else None
            ),
            "cases_needing_explanation": VanStockService.cases_needing_explanation(driver_user_id),
            "pending_transfers_in": _incoming_transfers(driver_user_id).count(),
            "pending_transfers_out": _outgoing_transfers(driver_user_id).count(),
            "can_give": VanStockService.can_give(driver_user_id),
        }

    @staticmethod
    def hub_stock(driver_user_id: int) -> Dict[str, Any]:
        """The hub's `stock` block (`GET /staff/driver/hub`, pre-flight F5): the van-stock buttons, each from the
        function its screen or write path reads, so the bot re-derives none. `screen`: draw 🚚 (an active van exists;
        the screen itself explains a driver on no van). `give`: `can_give`, what `/staff/stock/mine` publishes and the
        transfer Send refuses from. `incoming_pending`: van-stock transfers waiting for his count (`/stock/mine`'s
        `pending_transfers_in`). `outgoing_pending`: his own sent transfers still waiting (`/stock/mine`'s
        `pending_transfers_out`; the 📥 inbox lists them with Cancel). `van_free_to_open`: `van_free_to_open(driver)`,
        the Load screen's. Read-only, no lock."""
        return {
            "screen": db.session.query(Vehicle.id).filter(Vehicle.is_active.is_(True)).first() is not None,
            "give": VanStockService.can_give(driver_user_id),
            "incoming_pending": _incoming_transfers(driver_user_id).count(),
            "outgoing_pending": _outgoing_transfers(driver_user_id).count(),
            "van_free_to_open": VanStockService.van_free_to_open(driver_user_id),
        }

    # --- Transfers between vans (spec §6.17) --------------------------------------------------------------------

    @staticmethod
    def sending_van(driver_user_id: int) -> Optional[int]:
        """The van this driver can give from: the van he delivers from (`vehicle_for`) when he is its accountable
        driver; else None (`not_accountable`)."""
        vehicle_id = VanStockService.vehicle_for(driver_user_id).vehicle_id
        if vehicle_id is None or VanStockService.accountable_driver(vehicle_id) != int(driver_user_id):
            return None
        return vehicle_id

    @staticmethod
    def receiving_van(driver_user_id: int) -> Optional[int]:
        """The van a transfer to this driver lands on now: the van he delivers from (`vehicle_for`) while it is
        active; else None (`receiver_no_vehicle`). Read at the Send and again at his answer, where it is written."""
        vehicle_id = VanStockService.vehicle_for(driver_user_id).vehicle_id
        vehicle = db.session.get(Vehicle, vehicle_id) if vehicle_id is not None else None
        return vehicle.id if vehicle is not None and vehicle.is_active else None

    @staticmethod
    def can_give(driver_user_id: int) -> bool:
        """The 🚚 Give: he answers for the van he delivers from (`sending_van`) and there is someone to give to (the
        recipients `transfer_recipients` lists)."""
        if VanStockService.sending_van(driver_user_id) is None:
            return False
        return bool(VanStockService._recipients(driver_user_id))

    @staticmethod
    def _recipients(driver_user_id: int) -> List[Dict[str, Any]]:
        """THE list of drivers a transfer can go to: `[{driver_id, name, vehicle_name}]`, every driver on another
        active van (`drivers_on`: its open trip's crew, or its accountable driver) who is an active driver
        (`BottleTrackingService.is_active_driver`, as `transfer_block` asks), vans by name and drivers by name."""
        own = VanStockService.vehicle_for(driver_user_id).vehicle_id
        vans = Vehicle.query.filter(Vehicle.is_active.is_(True)).order_by(Vehicle.name, Vehicle.id).all()
        on_van = {
            v.id: [d for d in VanStockService.drivers_on(v.id) if BottleTrackingService.is_active_driver(d)]
            for v in vans
            if v.id != own
        }
        names = labels_by_id(User, (d for drivers in on_van.values() for d in drivers), lambda u: u.full_name)
        return [
            {"driver_id": driver_id, "name": names.get(driver_id), "vehicle_name": vehicle.name}
            for vehicle in vans
            if vehicle.id in on_van
            for driver_id in sorted(on_van[vehicle.id], key=lambda d: (names.get(d) or "", d))
            if driver_id != int(driver_user_id)
        ]

    @staticmethod
    def transfer_recipients(driver_user_id: int) -> Dict[str, Any]:
        """`GET /staff/stock/transfers/recipients`: `{recipients, hint}` (`_recipients`). `hint` is `join_trip` when
        exactly one active van exists: giving pumps to another driver then means he joins the trip on it (spec §6.17);
        None otherwise."""
        one_van = Vehicle.query.filter(Vehicle.is_active.is_(True)).limit(2).count() == 1
        return {"recipients": VanStockService._recipients(driver_user_id), "hint": "join_trip" if one_van else None}

    @staticmethod
    def transfer_block(sender_id: int, receiver_id: int, lines: Iterable[Dict[str, int]]) -> Optional[str]:
        """Why this Send is refused now (a `StockTransferBlock` value), or None (spec §6.17, `STOCK_TRANSFER_BLOCKED`),
        in the spec's order:
        `not_accountable` (the sender does not answer for the van he delivers from, `sending_van`);
        `receiver_no_vehicle` (the receiver is on no active van, `receiving_van`, or is no active driver any more,
        `BottleTrackingService.is_active_driver`: a co-driver stays on his trip when he is deactivated);
        `same_vehicle` (he is on the sender's van); `open_case` (an open case concerns either van, `_open_cases`);
        `recount_pending` (either van's disputed count waits for its recount); `promised_to_stops` (a line's
        `quantity` is more than the sending van's `free_units`, the units it has not promised to its stops under
        way). Read under the Send's product locks."""
        sending = VanStockService.sending_van(sender_id)
        if sending is None:
            return StockTransferBlock.NOT_ACCOUNTABLE.value
        receiving = VanStockService.receiving_van(receiver_id)
        if receiving is None or not BottleTrackingService.is_active_driver(receiver_id):
            return StockTransferBlock.RECEIVER_NO_VEHICLE.value
        if receiving == sending:
            return StockTransferBlock.SAME_VEHICLE.value
        if any(_open_cases(van).first() is not None for van in (sending, receiving)):
            return StockTransferBlock.OPEN_CASE.value
        if any(_recount_pending(van).first() is not None for van in (sending, receiving)):
            return StockTransferBlock.RECOUNT_PENDING.value
        quantities = {int(line["product_id"]): int(line["quantity"]) for line in lines}
        figures = VanStockService.van_lines(sending, quantities)
        if any(quantities[product_id] > figures[product_id].difference for product_id in quantities):
            return StockTransferBlock.PROMISED_TO_STOPS.value
        return None

    # --- Opening the bottle trip on a van (spec §6.18) ---------------------------------------------------------------

    @staticmethod
    def handover_count_products(vehicle_id: int, opener_id: int) -> List[Dict[str, Any]]:
        """THE answer to "is a handover count needed": `[{product_id, name}]`, one box per `count_products()` (every
        active accessory and every retired one still holding units, the same boxes as an office count), when the van's
        accountable driver is someone other than the opener and the van holds at least one unit on record (any
        accessory's, retired included); else []. Names only, never a figure. `open_preview` publishes it and
        `open_block` compares the open's lines with it; nothing else decides it."""
        accountable = VanStockService.accountable_driver(vehicle_id)
        if accountable is None or accountable == int(opener_id):
            return []
        if not any(units > 0 for units in VanFigures(vehicle_id).on_board.values()):
            return []
        return [{"product_id": p.id, "name": p.name} for p in VanStockService.count_products()]

    @staticmethod
    def _van_block(vehicle_id: int, opener_id: int) -> Optional[str]:
        """Why this driver may not open a trip on this van now, the count aside (`open_block` adds it), or None. In
        the spec's order (§6.18): `vehicle_busy` (its open trip, `open_trip`), `vehicle_inactive` (or no such van),
        `stop_under_way` (an accessory stop of the opener or of `drivers_on(vehicle)` On the way or Arrived),
        `transfer_pending` (`_pending_transfers`), `recount_pending` (only when the opener is not its accountable
        driver). Open cases never block an open: they stay with their period. Each code is a `VehicleOpenBlock`
        value, the staff bot's copy family."""
        opener_id = int(opener_id)
        if VanStockService.open_trip(vehicle_id) is not None:
            return VehicleOpenBlock.VEHICLE_BUSY.value
        vehicle = db.session.get(Vehicle, vehicle_id)
        if vehicle is None or not vehicle.is_active:
            return VehicleOpenBlock.VEHICLE_INACTIVE.value
        if VanStockService.stops_under_way([opener_id, *VanStockService.drivers_on(vehicle_id)]):
            return VehicleOpenBlock.STOP_UNDER_WAY.value
        if _pending_transfers(vehicle_id).first() is not None:
            return VehicleOpenBlock.TRANSFER_PENDING.value
        if (
            VanStockService.accountable_driver(vehicle_id) != opener_id
            and _recount_pending(vehicle_id).first() is not None
        ):
            return VehicleOpenBlock.RECOUNT_PENDING.value
        return None

    @staticmethod
    def open_block(
        vehicle_id: int,
        opener_id: int,
        *,
        handover_lines: Optional[Iterable[Dict[str, Any]]],
        locked_product_ids: Iterable[int],
    ) -> Optional[str]:
        """Why the open of a trip on this van, with these handover lines, is refused now, or None: `_van_block`, then
        `handover_count_changed` when the lines' products are not exactly `handover_count_products` (the count need
        changed between the bot's preview and the open; the bot asks again), or when a product the count needs is not
        among `locked_product_ids`, the rows the open's step 1 locked (its set was read unlocked and grew since): the
        count must never take a product row after the open's DeliveryPerson rows. The open reads it under its locks
        and refuses with BOTTLE_SESSION_VEHICLE_BLOCKED."""
        block = VanStockService._van_block(vehicle_id, opener_id)
        if block is not None:
            return block
        needed = {p["product_id"] for p in VanStockService.handover_count_products(vehicle_id, opener_id)}
        if needed != {line["product_id"] for line in handover_lines or []}:
            return VehicleOpenBlock.HANDOVER_COUNT_CHANGED.value
        if needed - set(locked_product_ids):
            return VehicleOpenBlock.HANDOVER_COUNT_CHANGED.value
        return None

    @staticmethod
    def open_preview(driver_user_id: int) -> Dict[str, Any]:
        """The van keys of the Load screen (`BottleTrackingService.load_screen`), read once.

        `vehicles`: one row per active van, by name: `{id, name, plate_number, open_trip_id, open_trip_driver_name,
        accountable_driver_name, handover_count_products, block_code, empty_load_ok}`, `accountable_driver_name` the
        name of `accountable_driver` (the driver a handover count is taken from; null when the van has none),
        `block_code` from `_van_block` (the count the bot sends is the preview's own, so never
        `handover_count_changed`) and `empty_load_ok` true when the driver may open on it and an empty load is allowed
        there (`BottleTrackingService.empty_load_ok`).
        `preselected_vehicle_id`: the only van he can open on (no trip on it and `block_code` None), else the one such
        van he answers for, else None. `van_free_to_open`: `van_free_to_open(driver)` (the water-receive line).
        `van_line`: the van line the bot draws, `{kind, vehicle_id, owner_name, session_id}`: `none` (no active van),
        `preselected`, `busy` (the only active van, with a trip open on it: that trip's owner and id, for 🤝 Join) or
        `choose` (the driver picks from `vehicles`, each row with its block code; also when no van can be opened on).
        The membership refusal is not here: the load screen's `refusal` carries it, and then this is not read."""
        driver_user_id = int(driver_user_id)
        vans = Vehicle.query.filter(Vehicle.is_active.is_(True)).order_by(Vehicle.name, Vehicle.id).all()
        accountable = {vehicle.id: VanStockService.accountable_driver(vehicle.id) for vehicle in vans}
        names = labels_by_id(User, accountable.values(), lambda u: u.full_name)
        rows, answers_for = [], set()
        for vehicle in vans:
            trip = VanStockService.open_trip(vehicle.id)
            block = VanStockService._van_block(vehicle.id, driver_user_id)
            if accountable[vehicle.id] == driver_user_id:
                answers_for.add(vehicle.id)
            rows.append(
                {
                    **vehicle_ref(vehicle),
                    "open_trip_id": trip.id if trip is not None else None,
                    "open_trip_driver_name": trip.driver.full_name if trip is not None else None,
                    "accountable_driver_name": names.get(accountable[vehicle.id]),
                    "handover_count_products": VanStockService.handover_count_products(vehicle.id, driver_user_id),
                    "block_code": block,
                    "empty_load_ok": block is None and BottleTrackingService.empty_load_ok(vehicle.id),
                }
            )
        free = [row for row in rows if row["open_trip_id"] is None]
        # Preselection names only a van he can open on: no trip on it and nothing blocking him (controller ruling,
        # Task 19 fix round 1). A blocked free van stays a row with its block code, and he chooses.
        openable = [row for row in free if row["block_code"] is None]
        own_openable = [row for row in openable if row["id"] in answers_for]
        preselected = openable[0] if len(openable) == 1 else own_openable[0] if len(own_openable) == 1 else None
        line = {"kind": "none", "vehicle_id": None, "owner_name": None, "session_id": None}
        if preselected is not None:
            line.update(kind="preselected", vehicle_id=preselected["id"])
        elif len(rows) == 1 and not free:
            [row] = rows
            line.update(
                kind="busy",
                vehicle_id=row["id"],
                owner_name=row["open_trip_driver_name"],
                session_id=row["open_trip_id"],
            )
        elif rows:
            line.update(kind="choose")
        return {
            "vehicles": rows,
            "preselected_vehicle_id": preselected["id"] if preselected is not None else None,
            "van_free_to_open": VanStockService.van_free_to_open(driver_user_id),
            "van_line": line,
        }

    # --- Available to sell (spec §6.20) ---------------------------------------------------------------------------

    @staticmethod
    def sellable_many(product_ids: Iterable[int], exclude_order_id: Optional[int] = None) -> Dict[int, int]:
        """`{product id: available}` = warehouse + every van + in transit - units on open orders (every line summed;
        units in open cases are not available). Below zero when more is promised than held (over-promised)."""
        ids = sorted(set(product_ids))
        on_hand = StockBalances.on_hand(ids)
        promised = StockBalances.on_open_orders(ids, exclude_order_id)
        return {product_id: on_hand[product_id] - promised[product_id] for product_id in ids}

    @staticmethod
    def sellable(product_id: int, exclude_order_id: Optional[int] = None) -> int:
        """Units of one accessory still available to sell; `exclude_order_id` leaves that order's own lines out."""
        return VanStockService.sellable_many([product_id], exclude_order_id)[product_id]

    # --- The warehouse doors (spec §6.19) -------------------------------------------------------------------------

    @staticmethod
    @transactional
    def receive(
        product_id: int,
        quantity: int,
        reason: str,
        note: Optional[str],
        actor: User,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Units into the warehouse, from a supplier or already on the shelf when tracking started. The page's key
        makes a repeated post return the first receipt."""
        StockLedger.lock_products([product_id])
        movement = StockLedger.move(
            product_id,
            quantity,
            StockMovementType.RECEIPT,
            from_place=StockPlace.OUTSIDE,
            to_place=StockPlace.WAREHOUSE,
            actor_user_id=actor.id,
            idempotency_key=f"receipt:{idempotency_key}" if idempotency_key else None,
            reason=reason,
            notes=note,
        )
        return _movement_rows([movement])[0]

    @staticmethod
    @transactional
    def write_off(
        product_id: int,
        quantity: int,
        reason: str,
        note: Optional[str],
        actor: User,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Warehouse units written off at today's catalogue price (admins only: the route's permission)."""
        product = StockLedger.lock_products([product_id])[product_id]
        movement = StockLedger.move(
            product_id,
            quantity,
            StockMovementType.WRITE_OFF,
            from_place=StockPlace.WAREHOUSE,
            to_place=StockPlace.WRITTEN_OFF,
            actor_user_id=actor.id,
            idempotency_key=f"write_off:{idempotency_key}" if idempotency_key else None,
            reason=reason,
            unit_price=product.catalogue_unit_price if product.is_accessory else None,
            notes=note,
        )
        return _movement_rows([movement])[0]

    # --- Counts (spec §6.15) ---------------------------------------------------------------------------------------

    @staticmethod
    def accessories() -> List[Product]:
        """Every accessory, active or retired, in the page's order: what a count locks."""
        return _accessories()

    @staticmethod
    def count_products() -> List[Product]:
        """The products a count has one box for, in the page's order: every active accessory (even at 0 on record,
        spec §6.13 step 1), and every retired one still holding units anywhere (the warehouse, any van, in transit,
        an open case). The same set for every place counted, so the boxes never hint at what the place holds."""
        products = _accessories()
        ids = [p.id for p in products]
        on_hand = StockBalances.on_hand(ids)
        in_cases = StockBalances.in_cases(ids)
        return [p for p in products if p.is_active or on_hand[p.id] or in_cases[p.id]]

    @staticmethod
    def count_block(
        vehicle_id: Optional[int],
        actor_user_id: int,
        *,
        recount_of: Optional[int] = None,
        lines: Optional[Iterable[Dict[str, Any]]] = None,
    ) -> Optional[str]:
        """Why a count of this van (None = the warehouse) is refused now, or None. The Count screen publishes it and
        the submit refuses with it, under the product locks.

        `self_record`, `vehicle_inactive`, `stop_under_way`, `transfer_pending` (van only); `recount_pending` (a
        disputed count of this place waits for its recount, unless this count is that recount, `recount_of`);
        `over_case_open` (an earlier count of this place found more than the record and its case is undecided,
        `_open_over_cases`: the record still lacks those units, so this count would open a second case for them and
        deciding both would book them twice; a short case holds its units, so it never blocks);
        `count_lines_changed` (the submitted `lines`' products are not exactly `count_products()`, say one was
        switched on while the screen was open). The caller has refused an unknown van (`VEHICLE_NOT_FOUND`).
        """
        if vehicle_id is not None:
            if VanStockService.self_record(vehicle_id, actor_user_id):
                return "self_record"
            vehicle = db.session.get(Vehicle, vehicle_id)
            if vehicle is None or not vehicle.is_active:
                return "vehicle_inactive"
            if VanStockService.stop_under_way(vehicle_id):
                return "stop_under_way"
            if _pending_transfers(vehicle_id).first() is not None:
                return "transfer_pending"
        pending = _recount_pending(vehicle_id)
        if recount_of is not None:
            pending = pending.filter(StockCount.id != recount_of)
        if pending.first() is not None:
            return "recount_pending"
        if _open_over_cases(vehicle_id).first() is not None:
            return "over_case_open"
        if lines is not None:
            boxes = {p.id for p in VanStockService.count_products()}
            if {line["product_id"] for line in lines} != boxes:
                return "count_lines_changed"
        return None

    @staticmethod
    def is_own_recount(count: StockCount, actor_user_id: int) -> bool:
        """An admin recounting the count he made himself: allowed, but flagged and sent to Slack (spec §6.15). A
        manager who made the count is refused (`recount_block`'s `recount_by_counter`). The one self-decision rule."""
        actor = db.session.get(User, int(actor_user_id))
        return actor is not None and is_self(count.counter_user_id, actor.id) and actor.is_admin

    @staticmethod
    def recount_block(count_id: int, actor_user_id: int) -> Optional[str]:
        """Why this person may not recount the disputed count, or None (spec §6.15, one rule by user id).

        `not_disputed` (no such count, or one nobody is waiting to recount); `self_record` (he is the van's
        accountable driver or in `drivers_on`, the driver who disagreed, or the incoming driver of a handover count);
        `recount_by_counter` (he made the count and is not an admin: `self_decision_refused`). The place's other
        refusals are `count_block`'s.
        """
        actor = int(actor_user_id)
        count = db.session.get(StockCount, count_id)
        if count is None or not count.recount_pending:
            return "not_disputed"
        if count.vehicle_id is not None and VanStockService.self_record(count.vehicle_id, actor):
            return "self_record"
        if actor in (count.answering_driver_id, count.incoming_driver_id):
            return "self_record"
        user = db.session.get(User, actor)
        if user is not None and self_decision_refused(count.counter_user_id, user):
            return "recount_by_counter"
        return None

    # --- Loads (spec §6.13) ------------------------------------------------------------------------------------------

    @staticmethod
    def load_block(vehicle_id: int, count_id: Optional[int], actor_user_id: int) -> Optional[str]:
        """Why a load onto this van after the step-1 count `count_id` is refused now, or None: the Load form publishes
        it and the save refuses with it, under every accessory's product lock. In the spec's order (§6.13):

        `self_record`; `no_driver` (nobody answers for the van); `vehicle_inactive`; `open_case` (`_open_cases`: any
        open case on this van, from any driver's period, or of a transfer from or to it, or naming its accountable
        driver as `driver_id` or `second_driver_id`);
        `recount_pending`; `count_required` (`_load_count`: a handover count, or a count a load already followed,
        never serves); `stop_under_way`; `transfer_pending` (to or from the
        van); `handover_after_count` (the accountable driver now is not the one who answered the count). The caller
        has refused an unknown van (`VEHICLE_NOT_FOUND`). The first five are `load_block_before_count`'s.
        """
        block = VanStockService.load_block_before_count(vehicle_id, actor_user_id)
        if block is not None:
            return block
        accountable = VanStockService.accountable_driver(vehicle_id)
        count = VanStockService._load_count(vehicle_id, count_id)
        if count is None:
            return "count_required"
        if VanStockService.stop_under_way(vehicle_id):
            return "stop_under_way"
        if _pending_transfers(vehicle_id).first() is not None:
            return "transfer_pending"
        if count.answering_driver_id != accountable:
            return "handover_after_count"
        return None

    @staticmethod
    def load_block_before_count(vehicle_id: int, actor_user_id: int) -> Optional[str]:
        """`load_block`'s refusals that need no count, in its order, or None: `self_record` (by the asker's user id),
        `no_driver`, `vehicle_inactive`, `open_case`, `recount_pending`. The Van stock page publishes it per van
        (`load_block_code`), so the Load button is disabled before anyone counts a van that could not be loaded."""
        if VanStockService.self_record(vehicle_id, actor_user_id):
            return "self_record"
        accountable = VanStockService.accountable_driver(vehicle_id)
        if accountable is None:
            return "no_driver"
        vehicle = db.session.get(Vehicle, vehicle_id)
        if vehicle is None or not vehicle.is_active:
            return "vehicle_inactive"
        if _open_cases(vehicle_id, naming_driver_id=accountable).first() is not None:
            return "open_case"
        if _recount_pending(vehicle_id).first() is not None:
            return "recount_pending"
        return None

    @staticmethod
    def _load_count(vehicle_id: int, count_id: Optional[int]) -> Optional[StockCount]:
        """The step-1 count a load may follow, read fresh, or None (`count_required`): an office count or a recount of
        this van (never a handover count, nor an office count its driver disagreed with: its recount serves), not
        already followed by a load, and no movement has touched the van's balance after it.

        A count's own movements are not "after" it: its `to_case` rows at submit (and a supersede's `from_case`), and
        the movements of decisions on its own cases, so a load may follow straight after the decisions. "After" is
        `occurred_at > counted_at` on the one clock; a movement at the very instant of the count is read as before it.
        """
        if count_id is None:
            return None
        count = StockCount.query.filter(StockCount.id == count_id).populate_existing().first()
        if (
            count is None
            or count.vehicle_id != vehicle_id
            or count.kind not in _LOAD_STEP_ONE_KINDS
            or count.load_id is not None
            or (count.kind == StockCountKind.OFFICE.value and count.answer == StockCountAnswer.DISAGREED.value)
        ):
            return None
        own_cases = db.session.query(StockCase.id).filter(StockCase.count_id == count.id)
        moved_after = (
            db.session.query(StockMovement.id)
            .filter(
                or_(StockMovement.from_vehicle_id == vehicle_id, StockMovement.to_vehicle_id == vehicle_id),
                StockMovement.occurred_at > count.counted_at,
                or_(StockMovement.count_id.is_(None), StockMovement.count_id != count.id),
                or_(StockMovement.case_id.is_(None), StockMovement.case_id.not_in(own_cases)),
            )
            .first()
        )
        return None if moved_after is not None else count

    @staticmethod
    def todays_need(vehicle_id: int) -> Dict[int, int]:
        """`{accessory id: units}` on the open orders assigned to `drivers_on(vehicle)` that are due today: the
        delivery still with its driver (Assigned to Arrived), the order one a driver holds, and its `delivery_date`
        the Tashkent day of the one clock, or none (an as-soon-as-possible order is due today). The Load form's
        "today's orders need"."""
        # Imported here: the staff service will read van stock (Delivered), so this module must not import it at load.
        from business_app.services.staff_service import StaffService

        ids = [p.id for p in _accessories()]
        drivers = VanStockService.drivers_on(vehicle_id)
        if not drivers:
            return dict.fromkeys(ids, 0)
        today = local_date(timezone_utils.get_utc_now())
        # The shape of `BottleTrackingService.promised_stops_query` (order joined to its delivery, owned by one of the
        # van's drivers, the order one a driver holds, `DRIVER_HELD_ORDER_STATUSES`), widened from On the way /
        # Arrived to every delivery still with its driver and narrowed to today's (or undated) orders.
        orders = Order.query.join(Delivery, Delivery.order_id == Order.id).filter(
            Delivery.delivery_person_id.in_(drivers),
            Delivery.status.in_(StaffService.ACTIVE_DELIVERY_STATUSES),
            Order.status.in_(DRIVER_HELD_ORDER_STATUSES),
            or_(Order.delivery_date.is_(None), Order.delivery_date == today),
        )
        return StockBalances.on_orders(ids, orders)

    # --- The Van stock page's reads (spec §6.23) ------------------------------------------------------------------

    @staticmethod
    def last_count(
        vehicle_id: Optional[int], kinds: Optional[Iterable[StockCountKind]] = None
    ) -> Optional[Dict[str, Any]]:
        """The latest count of a van, or of the warehouse (`None`), of any kind unless `kinds` names them: when, of
        what kind, whether every product matched the record, and the driver's answer. Never an expected figure."""
        query = StockCount.query.filter(_count_place(vehicle_id))
        if kinds is not None:
            query = query.filter(StockCount.kind.in_([kind.value for kind in kinds]))
        count = query.order_by(StockCount.counted_at.desc(), StockCount.id.desc()).first()
        if count is None:
            return None
        return {
            "id": count.id,
            "kind": count.kind,
            "counted_at": _iso(count.counted_at),
            "matched": count.id not in VanStockService.counts_differing([count.id]),
            "answer": count.answer,
        }

    @staticmethod
    def counts_differing(count_ids: Iterable[int]) -> Set[int]:
        """THE "the count differed from the record" rule: the ids among `count_ids` with a product counted other than
        the record said, one statement. Every published `matched` (the last count, a count row) reads it."""
        ids = list(count_ids)
        if not ids:
            return set()
        rows = (
            db.session.query(StockCountLine.count_id)
            .filter(StockCountLine.count_id.in_(ids), StockCountLine.expected != StockCountLine.counted)
            .distinct()
            .all()
        )
        return {row[0] for row in rows}

    @staticmethod
    def _van_row(vehicle: Vehicle, products: List[Product], viewer_id: int) -> Dict[str, Any]:
        """One row of the page's vans table, as `viewer_id` sees it (`load_block_code`'s `self_record` is his)."""
        accountable = VanStockService._accountable(vehicle.id)
        session = VanStockService.open_trip(vehicle.id)
        crew = BottleTrackingService.crew_driver_ids(session) if session is not None else []
        names = labels_by_id(User, [accountable[0] if accountable else None, *crew], lambda u: u.full_name)
        lines = VanStockService.van_lines(vehicle.id, [p.id for p in products])
        return {
            **vehicle_ref(vehicle),
            "accountable_driver": (
                None
                if accountable is None
                else {"id": accountable[0], "name": names.get(accountable[0]), "since": _iso(accountable[1])}
            ),
            "open_trip": None if session is None else {"id": session.id, "crew": [names.get(i) for i in crew]},
            "lines": [
                {"product_id": p.id, "balance": lines[p.id].on_board, "free": lines[p.id].free}
                for p in products
                if lines[p.id].listed(p)
            ],
            "last_count": VanStockService.last_count(vehicle.id),
            "open_cases": _open_cases(vehicle.id).count(),
            "pending_transfers": _pending_transfers(vehicle.id).count(),
            "deactivate_block_code": VanStockService.vehicle_holds_stock(vehicle.id),
            "load_block_code": VanStockService.load_block_before_count(vehicle.id, viewer_id),
        }

    @staticmethod
    def overview(viewer_id: int) -> Dict[str, Any]:
        """`GET /admin/van-stock` for `viewer_id`: per accessory where its units are and what is still available, the
        warehouse, the active vans (`_van_row`) and the open-case count; and the Receive / Write off dialogs' choices,
        the routes' own (`RECEIPT_REASONS`, `WRITE_OFF_REASONS`, `NOTE_MAX_LENGTH`). The write-off right is the auth
        flag `can_write_off_stock`."""
        products = _accessories()
        ids = [p.id for p in products]
        warehouse = StockBalances.held(ids, StockPlace.WAREHOUSE)
        on_vans = StockBalances.held(ids, StockPlace.VEHICLE)
        in_transit = StockBalances.in_transit(ids)
        in_cases = StockBalances.in_cases(ids)
        promised = StockBalances.on_open_orders(ids)
        sellable = VanStockService.sellable_many(ids)
        rows = []
        for product in products:
            pid = product.id
            available = sellable[pid]
            rows.append(
                {
                    "product_id": pid,
                    "name": product.name,
                    "warehouse": warehouse[pid],
                    "on_vans": on_vans[pid],
                    "in_transit": in_transit[pid],
                    "in_cases": in_cases[pid],
                    "on_open_orders": promised[pid],
                    "available": available,
                    "alert_at": product.min_stock_level or 0,
                    "over_promised": available < 0,
                }
            )
        return {
            "products": rows,
            "warehouse": {"last_count": VanStockService.last_count(None)},
            "vans": [
                VanStockService._van_row(vehicle, products, viewer_id)
                for vehicle in Vehicle.query.filter(Vehicle.is_active.is_(True)).order_by(Vehicle.name, Vehicle.id)
            ],
            "open_cases_count": StockCase.query.filter(StockCase.status == StockCaseStatus.OPEN.value).count(),
            "receipt_reasons": list(RECEIPT_REASONS),
            "write_off_reasons": list(WRITE_OFF_REASONS),
            "note_max_length": NOTE_MAX_LENGTH,
        }

    # --- Cases (spec §6.16) ------------------------------------------------------------------------------------------

    @staticmethod
    def case_decisions(kind: str) -> Tuple[str, ...]:
        """The decisions a manager or admin may take on a case of this kind, in the table's order: §6.16's table
        (`STOCK_CASE_DECISIONS`) less `superseded`, which is the system's own closing of a count's cases."""
        return tuple(d for d in STOCK_CASE_DECISIONS[kind] if d != StockCaseDecision.SUPERSEDED.value)

    @staticmethod
    def case_parties(case: StockCase) -> List[int]:
        """Who is "self" on a case (spec §6.16), sorted: the drivers it names (`driver_id`, `second_driver_id`), the
        person who counted or recorded the movement that opened it, or made the override (`opened_by_user_id`, and the
        count's counter), and the incoming driver of a handover count (or of the handover count a recount replaced)."""
        ids = [case.driver_id, case.second_driver_id, case.opened_by_user_id]
        if case.count_id is not None:
            count = db.session.get(StockCount, case.count_id)
            ids += [count.counter_user_id, count.incoming_driver_id]
            if count.recount_of_id is not None:
                ids.append(db.session.get(StockCount, count.recount_of_id).incoming_driver_id)
        return sorted({int(i) for i in ids if i is not None})

    @staticmethod
    def case_rules(case: StockCase, viewer: User, *, quantity: Optional[int] = None) -> Dict[str, Any]:
        """What `viewer` may decide on the case now: `{can_decide, allowed_decisions, blocked_decisions: [{decision,
        block_code}]}` over `case_decisions(kind)`. The Cases tab publishes it and the decide route refuses with it.

        Every decision is blocked by `not_open` (decided or superseded); `self_decision` (a non-admin among
        `case_parties`: the shared self-decision rule; an admin is allowed and the decision flagged);
        `waiting_for_answer` (a count's case while `StockCount.cases_decidable` says no). Then each on its own:
        `admin_only` (a warehouse write-off, `STOCK_WRITE_OFF_PERMISSIONS`); `no_driver` (a charge on a case naming no
        driver, or warehouse stock put onto a van nobody answers for, so nobody could confirm it like a load);
        `charge_deadline_passed` (the Tashkent day of the one clock is after `charge_deadline`); `warehouse_short`
        (the decision takes more from the warehouse than it holds); `sending_van_short` (Correct to N takes more off a
        van than its `free_units`: a transfer's sending van, or the van a disputed load is corrected down on, so the
        ledger's `balance_below_zero` is never the first refusal). Correct to N is judged on `quantity` = N; with none
        (the page), its amount is not judged.
        """
        if case.status != StockCaseStatus.OPEN.value:
            common = "not_open"
        elif any(self_decision_refused(party, viewer) for party in VanStockService.case_parties(case)):
            common = "self_decision"
        elif case.count_id is not None and not db.session.get(StockCount, case.count_id).cases_decidable:
            common = "waiting_for_answer"
        else:
            common = None
        allowed, blocked = [], []
        for decision in VanStockService.case_decisions(case.kind):
            code = common or VanStockService._decision_block(case, decision, viewer, quantity)
            if code is None:
                allowed.append(decision)
            else:
                blocked.append({"decision": decision, "block_code": code})
        return {"can_decide": bool(allowed), "allowed_decisions": allowed, "blocked_decisions": blocked}

    @staticmethod
    def _decision_block(case: StockCase, decision: str, viewer: User, quantity: Optional[int]) -> Optional[str]:
        if (
            case.kind == StockCaseKind.WAREHOUSE_SHORT.value
            and decision == StockCaseDecision.WRITE_OFF.value
            and not has_admin_permission(viewer, STOCK_WRITE_OFF_PERMISSIONS)
        ):
            return "admin_only"
        if decision == StockCaseDecision.CHARGE.value and case.driver_id is None:
            return "no_driver"
        if (
            decision == StockCaseDecision.CHARGE.value
            and case.charge_deadline is not None
            and local_date(timezone_utils.get_utc_now()) > case.charge_deadline
        ):
            return "charge_deadline_passed"
        # Only these take units from a place that keeps a balance; Correct to N is judged on its N alone.
        if decision not in _TAKES_FROM_A_BALANCE or (
            decision == StockCaseDecision.CORRECTED.value and quantity is None
        ):
            return None
        move = VanStockService.case_move(case, decision, quantity=quantity)
        product_id = case.product_id
        if (
            move.from_place is StockPlace.WAREHOUSE
            and StockBalances.held([product_id], StockPlace.WAREHOUSE)[product_id] < move.quantity
        ):
            return "warehouse_short"
        if (
            move.from_place is StockPlace.VEHICLE
            and VanStockService.free_units(move.from_vehicle_id, product_id) < move.quantity
        ):
            return "sending_van_short"
        if move.onto_van_from_warehouse and VanStockService.accountable_driver(move.to_vehicle_id) is None:
            return "no_driver"
        return None

    @staticmethod
    def case_move(
        case: StockCase, decision: str, *, quantity: Optional[int] = None, reason: Optional[str] = None
    ) -> Optional["CaseMove"]:
        """Where a decision moves the case's units (spec §6.16 table), or None when nothing moves:

        Found / Counting error on a case holding units (van, transfer or warehouse short): back from the case to its
        van or the warehouse; Found on an over count: found onto it; Counting error there: nothing. Charge and Write
        off: the case's units written off (reason "charged", or `reason`). Load was not recorded: warehouse -> the van
        (van over), or a correction warehouse -> outside cancelling the delivered unit's `found` (delivered without a
        recorded unit). Correct to N: `correction_move`. Back to the sending van / The receiving van has them: from the
        case to that van. Recorded right and Not company stock move nothing."""
        chosen = StockCaseDecision(decision)
        units = case.quantity
        place = StockPlace.WAREHOUSE if case.vehicle_id is None else StockPlace.VEHICLE
        if chosen in (StockCaseDecision.FOUND, StockCaseDecision.COUNTING_ERROR):
            if case.kind in CASE_KINDS_HOLDING_UNITS:
                return CaseMove(
                    StockMovementType.FROM_CASE, units, StockPlace.CASE, place, to_vehicle_id=case.vehicle_id
                )
            if chosen is StockCaseDecision.FOUND:
                return CaseMove(
                    StockMovementType.FOUND, units, StockPlace.OUTSIDE, place, to_vehicle_id=case.vehicle_id
                )
            return None
        if chosen in (StockCaseDecision.CHARGE, StockCaseDecision.WRITE_OFF):
            why = StockWriteOffReason.CHARGED.value if chosen is StockCaseDecision.CHARGE else reason
            return CaseMove(StockMovementType.WRITE_OFF, units, StockPlace.CASE, StockPlace.WRITTEN_OFF, reason=why)
        if chosen is StockCaseDecision.LOAD_NOT_RECORDED:
            if case.kind == StockCaseKind.DELIVERED_UNRECORDED.value:
                return CaseMove(
                    StockMovementType.CORRECTION,
                    units,
                    StockPlace.WAREHOUSE,
                    StockPlace.OUTSIDE,
                    reverses_movement_id=VanStockService._delivered_found_id(case),
                )
            return CaseMove(
                StockMovementType.CORRECTION,
                units,
                StockPlace.WAREHOUSE,
                StockPlace.VEHICLE,
                to_vehicle_id=case.vehicle_id,
            )
        if chosen is StockCaseDecision.CORRECTED:
            return VanStockService.correction_move(case, quantity)
        if chosen in (StockCaseDecision.BACK_TO_SENDER, StockCaseDecision.RECEIVER_HAS_THEM):
            transfer = db.session.get(StockTransfer, case.transfer_id)
            back = chosen is StockCaseDecision.BACK_TO_SENDER
            van = transfer.from_vehicle_id if back else transfer.to_vehicle_id
            return CaseMove(StockMovementType.FROM_CASE, units, StockPlace.CASE, StockPlace.VEHICLE, to_vehicle_id=van)
        return None

    @staticmethod
    def decision_effects(case: StockCase) -> Dict[str, Dict[str, int]]:
        """What each decision on an open case would do to the balances, `{decision: {"warehouse": n, "vans": n}}`
        (signed; their sum is the change of the units on hand), read from `case_move`, the rule the decision runs.
        The decision dialog words it, so "Found" on an over count (new units, the warehouse untouched) never passes
        for a load. Correct to N is left out: its move depends on the N still to be typed. {} once decided."""
        if case.status != StockCaseStatus.OPEN.value:
            return {}
        effects = {}
        for decision in VanStockService.case_decisions(case.kind):
            if decision == StockCaseDecision.CORRECTED.value:
                continue
            move = VanStockService.case_move(case, decision)
            effects[decision] = {
                key: 0 if move is None else move.quantity * ((move.to_place is place) - (move.from_place is place))
                for key, place in (("warehouse", StockPlace.WAREHOUSE), ("vans", StockPlace.VEHICLE))
            }
        return effects

    @staticmethod
    def correction_move(case: StockCase, quantity: Optional[int]) -> "CaseMove":
        """Correct to N, where N is the right number (spec §6.16). 400 for no N, or one that corrects nothing.

        A disputed load (or return, or pushed correction): N against the recorded `case.quantity`; more moves the
        difference the way the load went, fewer moves it back. A transfer over: N is what was really sent, above the
        recorded number and at most what the receiver counted; the difference goes from the sending van to the
        receiving one."""
        if quantity is None:
            raise ValidationError("Correct to N needs the right number", details={"field": "quantity"})
        if case.kind == StockCaseKind.LOAD_DISPUTED.value:
            line = (
                StockMovement.query.filter_by(load_id=case.load_id, product_id=case.product_id)
                .order_by(StockMovement.id)
                .first()
            )
            recorded = case.quantity
            if quantity == recorded:
                raise ValidationError(
                    "Correct to N needs a number other than the recorded one",
                    details={"field": "quantity", "recorded": recorded},
                )
            went = (StockPlace(line.from_place), line.from_vehicle_id, StockPlace(line.to_place), line.to_vehicle_id)
            source, source_van, target, target_van = went if quantity > recorded else (went[2], went[3], *went[:2])
            return CaseMove(
                StockMovementType.CORRECTION,
                abs(quantity - recorded),
                source,
                target,
                from_vehicle_id=source_van,
                to_vehicle_id=target_van,
            )
        transfer = db.session.get(StockTransfer, case.transfer_id)
        line = StockTransferLine.query.filter_by(transfer_id=transfer.id, product_id=case.product_id).one()
        if not line.sent < quantity <= line.counted:
            raise ValidationError(
                "Correct to N is the number really sent: above the recorded one, at most what the receiver counted",
                details={"field": "quantity", "sent": line.sent, "counted": line.counted},
            )
        return CaseMove(
            StockMovementType.CORRECTION,
            quantity - line.sent,
            StockPlace.VEHICLE,
            StockPlace.VEHICLE,
            from_vehicle_id=transfer.from_vehicle_id,
            to_vehicle_id=transfer.to_vehicle_id,
        )

    @staticmethod
    def _delivered_found_id(case: StockCase) -> Optional[int]:
        """The `found` the override booked for the case's order and product (spec §6.14): the unit a "Load was not
        recorded" cancels. The override writes the found with the order's id and the case with the same order."""
        found = (
            db.session.query(StockMovement.id)
            .filter(
                StockMovement.movement_type == StockMovementType.FOUND.value,
                StockMovement.order_id == case.order_id,
                StockMovement.product_id == case.product_id,
            )
            .order_by(StockMovement.id.desc())
            .first()
        )
        return None if found is None else found[0]

    @staticmethod
    def case_vans_many(cases: Iterable[StockCase]) -> Dict[int, Tuple[Optional[int], Optional[int]]]:
        """`{case id: (from van id, to van id)}`: THE vans a case concerns. A transfer case: its transfer's sending and
        receiving vans (one statement for all of them); any other case: `(vehicle_id, None)` (None = the warehouse)."""
        cases = list(cases)
        transfer_ids = {c.transfer_id for c in cases if c.transfer_id is not None}
        transfers = (
            {t.id: t for t in StockTransfer.query.filter(StockTransfer.id.in_(transfer_ids)).all()}
            if transfer_ids
            else {}
        )
        return {
            c.id: (
                (transfers[c.transfer_id].from_vehicle_id, transfers[c.transfer_id].to_vehicle_id)
                if c.transfer_id is not None
                else (c.vehicle_id, None)
            )
            for c in cases
        }

    @staticmethod
    def case_vans(case: StockCase) -> Tuple[Optional[int], Optional[int]]:
        """`(from van id, to van id)` of one case (`case_vans_many`)."""
        return VanStockService.case_vans_many([case])[case.id]

    @staticmethod
    def case_vehicle_names(case: StockCase) -> List[str]:
        """The names of the vans a case concerns (`case_vans`), in order: one van, both vans of a transfer case, or
        none for a warehouse case. What every driver message names."""
        ids = [v for v in VanStockService.case_vans(case) if v is not None]
        names = labels_by_id(Vehicle, ids, lambda v: v.name)
        return [names[v] for v in ids]

    @staticmethod
    def explained_together(case: StockCase) -> List[StockCase]:
        """THE cases one explanation answers (B22): for a `load_disputed` case of a load, every OPEN `load_disputed`
        case of that load, by id (one per product, all answered by one ✍️); for any other case, the case itself.
        The ✍️ write (`StockCases.explain`), the request (`case_brief`) and the 🚚 list all ask this."""
        if case.kind != StockCaseKind.LOAD_DISPUTED.value or case.load_id is None:
            return [case]
        return (
            StockCase.query.filter(
                StockCase.kind == StockCaseKind.LOAD_DISPUTED.value,
                StockCase.load_id == case.load_id,
                StockCase.status == StockCaseStatus.OPEN.value,
            )
            .order_by(StockCase.id)
            .all()
        )

    @staticmethod
    def case_brief(case: StockCase) -> Dict[str, Any]:
        """A case as the driver is asked about it: the ✍️ request (`case_opened`) and his 🚚 screen's list. Cases
        explained together (`explained_together`, two or more) are one brief: `case_id` is the lowest one (the ✍️
        target, the backend fans the text out) and `lines` names each product `[{case_id, product_name, quantity}]`."""
        return VanStockService._brief(case, VanStockService.explained_together(case))

    @staticmethod
    def _brief(case: StockCase, group: List[StockCase]) -> Dict[str, Any]:
        """`case_brief` of `case`, given its `explained_together` group (a caller that already has it asks once)."""
        first = group[0] if len(group) > 1 else case
        products = labels_by_id(Product, (c.product_id for c in group + [first]), lambda p: p.name)
        brief = {
            "case_id": first.id,
            "kind": first.kind,
            "vehicle_names": VanStockService.case_vehicle_names(first),
            "product_name": products[first.product_id],
            "quantity": first.quantity,
            "discovered_at": _iso(first.discovered_at),
        }
        if len(group) > 1:
            brief["lines"] = [
                {"case_id": c.id, "product_name": products[c.product_id], "quantity": c.quantity} for c in group
            ]
        return brief

    @staticmethod
    def cases_needing_explanation(driver_user_id: int) -> List[Dict[str, Any]]:
        """The open cases naming the driver whose explanation for him is still empty (`case_brief`), oldest first;
        the cases one explanation answers (`explained_together`) are one brief."""
        driver = int(driver_user_id)
        cases = (
            StockCase.query.filter(
                StockCase.status == StockCaseStatus.OPEN.value,
                or_(
                    and_(StockCase.driver_id == driver, StockCase.explanation.is_(None)),
                    and_(StockCase.second_driver_id == driver, StockCase.second_explanation.is_(None)),
                ),
            )
            .order_by(StockCase.discovered_at, StockCase.id)
            .all()
        )
        briefs, covered = [], set()
        for case in cases:
            if case.id in covered:
                continue
            group = VanStockService.explained_together(case)
            covered.update(c.id for c in group)
            briefs.append(VanStockService._brief(case, group))
        return briefs

    @staticmethod
    def case_rows(cases: List[StockCase], viewer: User) -> List[Dict[str, Any]]:
        """The Cases tab's rows: the case, what the decision dialog shows (explanation, price, value, discovered date,
        charge deadline and the days left to it, the lawyer line), `case_rules` for `viewer` and `decision_effects`."""
        products = labels_by_id(Product, (c.product_id for c in cases), lambda p: p.name)
        case_vans = VanStockService.case_vans_many(cases)
        van_ids = {c.vehicle_id for c in cases} | {v for pair in case_vans.values() for v in pair}
        vans = {v.id: v for v in Vehicle.query.filter(Vehicle.id.in_(van_ids - {None})).all()}
        people = labels_by_id(
            User,
            (u for c in cases for u in (c.driver_id, c.second_driver_id, c.opened_by_user_id, c.decided_by_user_id)),
            lambda u: u.full_name,
        )
        today = local_date(timezone_utils.get_utc_now())
        return [
            {
                "id": case.id,
                "kind": case.kind,
                "status": case.status,
                "product_id": case.product_id,
                "product_name": products.get(case.product_id),
                "vehicle": vehicle_ref(vans.get(case.vehicle_id)),
                # The vans the case concerns (`case_vans`): a transfer case's sending and receiving vans.
                "from_vehicle": vehicle_ref(vans.get(case_vans[case.id][0])),
                "to_vehicle": vehicle_ref(vans.get(case_vans[case.id][1])),
                "driver_id": case.driver_id,
                "driver_name": people.get(case.driver_id),
                "second_driver_id": case.second_driver_id,
                "second_driver_name": people.get(case.second_driver_id),
                "opened_by_name": people.get(case.opened_by_user_id),
                "count_id": case.count_id,
                "load_id": case.load_id,
                "transfer_id": case.transfer_id,
                "order_id": case.order_id,
                "quantity": case.quantity,
                "discovered_at": _iso(case.discovered_at),
                "unit_price": _money(case.unit_price),
                "value": _money(case.unit_price * case.quantity if case.unit_price is not None else None),
                "charge_deadline": _iso(case.charge_deadline),
                "days_to_deadline": (
                    (case.charge_deadline - today).days
                    if case.charge_deadline is not None and case.status == StockCaseStatus.OPEN.value
                    else None
                ),
                "lawyer_note": _lawyer_note(case, today),
                "explanation": case.explanation,
                "explained_at": _iso(case.explained_at),
                "second_explanation": case.second_explanation,
                "second_explained_at": _iso(case.second_explained_at),
                "witness_note": case.witness_note,
                "decision": case.decision,
                "decision_reason": case.decision_reason,
                "charge_amount": _money(case.charge_amount),
                "decided_by_name": people.get(case.decided_by_user_id),
                "decided_at": _iso(case.decided_at),
                "flagged_self": bool(case.flagged_self),
                "notes": case.notes,
                "case_rules": VanStockService.case_rules(case, viewer),
                "decision_effects": VanStockService.decision_effects(case),
            }
            for case in cases
        ]

    @staticmethod
    def movements(params: StockMovementListQuery) -> Dict[str, Any]:
        """One page of the movement log, newest first, by product, van (either end), driver (accountable or
        delivering), type and Tashkent day."""
        query = StockMovement.query
        if params.product_id is not None:
            query = query.filter(StockMovement.product_id == params.product_id)
        if params.vehicle_id is not None:
            van = params.vehicle_id
            query = query.filter(or_(StockMovement.from_vehicle_id == van, StockMovement.to_vehicle_id == van))
        if params.driver_id is not None:
            query = query.filter(
                or_(
                    StockMovement.accountable_driver_id == params.driver_id,
                    StockMovement.delivering_driver_id == params.driver_id,
                )
            )
        if params.type is not None:
            query = query.filter(StockMovement.movement_type == params.type)
        window = params.occurred_window(timezone_utils.get_utc_now())
        if window is not None:
            query = query.filter(StockMovement.occurred_at >= window[0], StockMovement.occurred_at < window[1])
        total = query.count()
        movements = (
            query.order_by(StockMovement.occurred_at.desc(), StockMovement.id.desc())
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
            .all()
        )
        return {"items": _movement_rows(movements), "page": params.page, "per_page": params.per_page, "total": total}
