"""Opening the bottle trip on a van (spec 2026-11-18 §6.18, lock order §6.20).

The trip is the van's shift: the driver who opens a trip on a van answers for it from that moment. The open itself
is `BottleTrackingService._open_bottle_session`; this module gives it the van's steps, in the one lock order every
open keeps, with or without a van (pre-flight F1):

  1. `lock_accessories`: the product row of every accessory a count has a box for (`VanStockService.count_products()`:
     every active one, and every retired one still holding units), in one id-ordered statement
     (`InventoryService.lock_product_rows`), so a Delivered, load, count or transfer of an accessory serializes with
     the open, and the handover count's boxes are all held before its write. Never the water the trip counts: that
     read stays behind the trips-table lock, as the 10 L build has it, since a water product row taken before the
     DeliveryPerson rows would cross the edit path (DeliveryPerson, Order, products).
  2. The DeliveryPerson rows of `drivers_to_lock` (the opener, the van's accountable driver and `drivers_on(van)`)
     in one user-id-ordered statement, then the depot anchor.
  3. The trips table (ROW EXCLUSIVE), then `refuse_blocked`: the van's row (`VehicleService.lock`), then
     `open_block`, given the ids step 1 locked: a box the count needs now that step 1 did not lock (read unlocked,
     the set can grow before the van's lock) refuses `handover_count_changed`, so the count never takes a product
     row after the DeliveryPerson rows.
  4. The trip insert, then `open_on_vehicle`: when the open asked a handover count, it is written first
     (`StockCounts.submit`, kind HANDOVER), under these locks and while the outgoing driver still answers for the van,
     so its movements name him; then the trip takes the van. The partial unique index
     `uq_driver_bottle_sessions_open_vehicle` is the backstop, its violation `vehicle_busy`.

After the open's commit, `announce` tells the outgoing and the incoming driver (`StockCounts.announce_handover`).
"""

from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.bottle import DriverBottleSession
from business_app.services.inventory_service import InventoryService
from business_app.services.van_stock.counts import StockCounts
from business_app.services.van_stock_service import VanStockService
from business_app.services.vehicle_service import VehicleService
from business_app.utils.exceptions import ConflictError
from shared.enums import StockCountKind
from shared.staff_constants import VehicleOpenBlock

# The van's one-open-trip index, as Postgres names it and as SQLite names the column it covers.
_OPEN_VEHICLE_INDEX = ("uq_driver_bottle_sessions_open_vehicle", "driver_bottle_sessions.vehicle_id")


def _blocked(code: str) -> ConflictError:
    return ConflictError(
        "A trip cannot be opened on this van now",
        details={"block_code": code},
        error_code="BOTTLE_SESSION_VEHICLE_BLOCKED",
    )


class VanStockTripOpen:
    @staticmethod
    def lock_accessories() -> List[int]:
        """Step 1: the product row of every `VanStockService.count_products()` (`InventoryService.lock_product_rows`):
        the boxes `handover_count_products` gives when a count is needed, accessories only. Returns the ids locked,
        sorted; `refuse_blocked` refuses a count needing any other."""
        ids = sorted(p.id for p in VanStockService.count_products())
        InventoryService.lock_product_rows(ids)
        return ids

    @staticmethod
    def drivers_to_lock(opener_id: int, vehicle_id: Optional[int]) -> List[int]:
        """Step 2's DeliveryPerson rows, sorted by user id: the opener's, and on a van its accountable driver's and its
        drivers' (`drivers_on`), so no stop of theirs moves into On the way during the check. Read unlocked: whoever
        takes the van meanwhile makes `open_block` refuse under the van's lock."""
        ids = {int(opener_id)}
        if vehicle_id is not None:
            accountable = VanStockService.accountable_driver(vehicle_id)
            if accountable is not None:
                ids.add(accountable)
            ids.update(VanStockService.drivers_on(vehicle_id))
        return sorted(ids)

    @staticmethod
    def refuse_blocked(
        vehicle_id: int,
        opener_id: int,
        handover_lines: Optional[List[Dict[str, Any]]],
        locked_product_ids: Iterable[int],
    ) -> None:
        """Step 3, after the trips-table lock: the van's row (`VehicleService.lock`, the lock its deactivation takes
        too), then `VanStockService.open_block` with the ids step 1 locked (`lock_accessories`). 409
        BOTTLE_SESSION_VEHICLE_BLOCKED with `details.block_code`."""
        VehicleService.lock(vehicle_id)
        block = VanStockService.open_block(
            vehicle_id, opener_id, handover_lines=handover_lines, locked_product_ids=locked_product_ids
        )
        if block is not None:
            raise _blocked(block)

    @staticmethod
    def open_on_vehicle(trip: DriverBottleSession, vehicle_id: int, lines: Optional[List[Dict[str, Any]]]) -> None:
        """Step 4, in the open's transaction, after the trip's insert: the trip takes the van (set at open only, never
        changed). The partial unique index refusing a second open trip on the van (a racer the van's lock did not
        hold back) is `vehicle_busy`, never a 500.

        `lines` is the handover count `open_block` checked against `handover_count_products`, so lines are sent
        exactly when a count is needed: the van's accountable driver is another driver and it holds units on record.
        The count is written BEFORE the trip takes the van (the trip's id exists since the insert): he is still the
        accountable driver, so the count names him as the outgoing driver (`StockCounts.submit`), its differences
        open van_short / van_over cases of his period, and a short count's `to_case` movement records him as its
        accountable driver (the ledger's fact of the moment). From the next statement the opener answers for the van.
        """
        if lines:
            StockCounts.submit(
                vehicle_id,
                lines,
                trip.driver_user_id,
                kind=StockCountKind.HANDOVER,
                answering_driver_id=VanStockService.accountable_driver(vehicle_id),
                incoming_driver_id=trip.driver_user_id,
                trip_id=trip.id,
            )
        trip.vehicle_id = vehicle_id
        try:
            db.session.flush()
        except IntegrityError as exc:
            if not any(name in str(exc.orig) for name in _OPEN_VEHICLE_INDEX):
                raise
            # `@transactional` (the open) rolls back the count too.
            raise _blocked(VehicleOpenBlock.VEHICLE_BUSY.value) from exc

    @staticmethod
    def announce(trip: DriverBottleSession) -> None:
        """After the open's commit: the handover count's pushes and case alerts (`StockCounts.announce_handover`);
        nothing for an open on no van or one that took no count."""
        if trip.vehicle_id is not None:
            StockCounts.announce_handover(trip.id)
