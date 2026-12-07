"""The company's vans (spec 2026-11-18 §6.12): list, create, edit, take out of service.

A van with stock business (units on it, an open trip, a pending transfer, an open case) is never taken out of service:
`VanStockService.vehicle_holds_stock` answers, and the list publishes that answer per row as `deactivate_block_code`
so the admin page's button and this write cannot disagree.
"""

from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.user import User
from business_app.models.vehicle import Vehicle
from business_app.services.van_stock_service import VanStockService
from business_app.utils.exceptions import ConflictError, NotFoundError
from business_app.utils.integrity import violated_constraint
from business_app.utils.transactions import transactional

_UNSET: Any = object()


def _row(vehicle: Vehicle) -> Dict[str, Any]:
    return {
        "id": vehicle.id,
        "name": vehicle.name,
        "plate_number": vehicle.plate_number,
        "is_active": vehicle.is_active,
        "deactivate_block_code": VanStockService.vehicle_holds_stock(vehicle.id) if vehicle.is_active else None,
    }


def _lock(vehicle_id: int) -> Optional[Vehicle]:
    """THE van row lock: FOR NO KEY UPDATE, re-read (None when there is no such van). A trip's open on the van
    (`VanStockTripOpen.refuse_blocked`) and taking it out of service (`update`, `deactivate`) both take it before
    they check, so they serialize on it: whichever comes second reads what the first committed. NO KEY UPDATE, not
    FOR UPDATE: it conflicts with itself and with an UPDATE of the row, but not with the FOR KEY SHARE a row naming
    the van takes as it is inserted (a Delivered's movement, a load), so such a path never waits on it while it holds
    what the lock holder waits for. A no-op lock on SQLite."""
    return db.session.get(Vehicle, vehicle_id, with_for_update={"key_share": True}, populate_existing=True)


def _get(vehicle_id: int, *, lock: bool = False) -> Vehicle:
    vehicle = _lock(vehicle_id) if lock else db.session.get(Vehicle, vehicle_id)
    if vehicle is None:
        raise NotFoundError("Vehicle not found", error_code="VEHICLE_NOT_FOUND")
    return vehicle


def _name_taken() -> ConflictError:
    return ConflictError("A van with this name already exists", error_code="VEHICLE_NAME_TAKEN")


def _plate_taken() -> ConflictError:
    return ConflictError("A van with this plate number already exists", error_code="VEHICLE_PLATE_TAKEN")


_TAKEN_BY_CONSTRAINT = {"uq_vehicles_name": _name_taken, "uq_vehicles_plate_number": _plate_taken}


def _refuse_taken(name: Optional[str], plate_number: Optional[str], *, except_id: Optional[int]) -> None:
    """Name or plate already on another van -> 409 (the unique indexes are the last line; this gives the code)."""
    if name is not None:
        query = Vehicle.query.filter(Vehicle.name == name)
        if except_id is not None:
            query = query.filter(Vehicle.id != except_id)
        if query.first():
            raise _name_taken()
    if plate_number is not None:
        query = Vehicle.query.filter(Vehicle.plate_number == plate_number)
        if except_id is not None:
            query = query.filter(Vehicle.id != except_id)
        if query.first():
            raise _plate_taken()


def _taken_conflict(exc: IntegrityError) -> Optional[ConflictError]:
    """The 409 `_refuse_taken` would have given, for a write that lost the race on a van's unique name or plate
    (another admin committed it after this one's check passed); None for any other constraint (a fault: re-raised)."""
    build = _TAKEN_BY_CONSTRAINT.get(violated_constraint(exc))
    return build() if build is not None else None


def _flush_refusing_taken() -> None:
    """Flush a van's write; a lost race on its name or plate is the 409 `_taken_conflict` names."""
    try:
        db.session.flush()
    except IntegrityError as exc:
        db.session.rollback()
        conflict = _taken_conflict(exc)
        if conflict is None:
            raise
        raise conflict from exc


def _refuse_if_holds_stock(vehicle: Vehicle) -> None:
    reason = VanStockService.vehicle_holds_stock(vehicle.id)
    if reason:
        raise ConflictError(
            "This van still has stock business and cannot be taken out of service",
            details={"reason": reason},
            error_code="VEHICLE_HOLDS_STOCK",
        )


class VehicleService:
    @staticmethod
    def get(vehicle_id: int) -> Vehicle:
        """The van, or 404 `VEHICLE_NOT_FOUND`: the one lookup every van route refuses an unknown id with."""
        return _get(vehicle_id)

    @staticmethod
    def lock(vehicle_id: int) -> Optional[Vehicle]:
        """The van's row, locked (`_lock`), or None when there is no such van."""
        return _lock(vehicle_id)

    @staticmethod
    def list() -> List[Dict[str, Any]]:
        return [_row(v) for v in Vehicle.query.order_by(Vehicle.is_active.desc(), Vehicle.name, Vehicle.id).all()]

    @staticmethod
    @transactional
    def create(name: str, plate_number: Optional[str], actor: User) -> Vehicle:
        _refuse_taken(name, plate_number, except_id=None)
        vehicle = Vehicle(name=name, plate_number=plate_number, is_active=True, created_by_user_id=actor.id)
        db.session.add(vehicle)
        _flush_refusing_taken()
        return vehicle

    @staticmethod
    @transactional
    def update(
        vehicle_id: int,
        *,
        name: Optional[str] = None,
        plate_number: Any = _UNSET,
        is_active: Optional[bool] = None,
        actor: User,
    ) -> Vehicle:
        """Only what the caller names changes; `plate_number=None` clears the plate. The van's row is locked first
        (`_lock`), so taking it out of service and a trip's open on it serialize."""
        vehicle = _get(vehicle_id, lock=True)
        _refuse_taken(
            name if name is not None and name != vehicle.name else None,
            plate_number if plate_number is not _UNSET and plate_number != vehicle.plate_number else None,
            except_id=vehicle.id,
        )
        if is_active is False and vehicle.is_active:
            _refuse_if_holds_stock(vehicle)
        if name is not None:
            vehicle.name = name
        if plate_number is not _UNSET:
            vehicle.plate_number = plate_number
        if is_active is not None:
            vehicle.is_active = is_active
        _flush_refusing_taken()
        return vehicle

    @staticmethod
    @transactional
    def deactivate(vehicle_id: int, actor: User) -> Vehicle:
        """Take the van out of service, unless it has stock business (`_refuse_if_holds_stock`), read under its row
        lock (`_lock`), so a trip opening on it either commits first and is seen, or waits and reads it inactive."""
        vehicle = _get(vehicle_id, lock=True)
        if vehicle.is_active:
            _refuse_if_holds_stock(vehicle)
            vehicle.is_active = False
            db.session.flush()
        return vehicle

    @staticmethod
    def row(vehicle: Vehicle) -> Dict[str, Any]:
        """The published row of a van, as the list shows it."""
        return _row(vehicle)
