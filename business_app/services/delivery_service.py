"""
Delivery service for the Water Business Platform
Handles delivery scheduling, route optimization, and tracking
"""

from datetime import datetime, timezone, timedelta, UTC
from decimal import Decimal
from typing import List, Dict, Any, Optional, Tuple
from flask import current_app

from business_app.models.delivery import (
    Delivery,
    DeliveryPerson,
    DeliveryStatusHistory,
    DeliveryTimeSlot,
)
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.utils.exceptions import ValidationError, NotFoundError, DeliveryError
from business_app.utils.state_validators import DELIVERY_POOL_UNASSIGNED_STATES, assert_delivery_person_for_status
from business_app.utils.constants import DeliveryType, DELIVERY_ZONES
from business_app.utils.delivery_window import window_slot_label
from shared.enums import DeliveryStatus, OrderStatus
from shared.status_transitions import is_valid_delivery_transition
from business_app.utils.helpers import (
    calculate_distance,
    get_time_slots,
)
from shared import business_config
from shared.constants import TASHKENT_COORDINATES
from business_app import db


class DeliveryService:
    """Service for managing deliveries"""

    def __init__(self):
        self.default_delivery_fee = current_app.config["DEFAULT_DELIVERY_FEE"]
        self.max_delivery_distance = current_app.config.get("DELIVERY_RADIUS_KM", 50)
        # NOT the same thing as WAREHOUSE_LATITUDE/LONGITUDE (route
        # optimization's last-resort start anchor, spec 8.5), even though
        # they happened to share a value before the warehouse config
        # existed. The warehouse sits at the southern edge of
        # TASHKENT_POLYGON coverage (~48.8km to the farthest coverage
        # vertex, against DELIVERY_RADIUS_KM=50 — ~1.2km of margin), so a
        # delivery-range circle centred there would put northern-Tashkent
        # addresses on the edge of rejection and wouldn't approximate the
        # coverage polygon at all. This distance-fee origin must stay the
        # geographic centre, not the depot.
        self.store_latitude = TASHKENT_COORDINATES["latitude"]
        self.store_longitude = TASHKENT_COORDINATES["longitude"]

    @staticmethod
    def _normalize_actor_id(actor_user_id: Optional[int]) -> Optional[int]:
        """Normalize JWT/string actor ids to integers for model comparisons."""
        if actor_user_id is None:
            return None
        return int(actor_user_id)

    def create_delivery(self, order_id: int, delivery_type: DeliveryType = DeliveryType.STANDARD) -> Delivery:
        """
        Create delivery for an order

        Args:
            order_id: Order ID
            delivery_type: Type of delivery (sets the ETA's travel allowance)

        Returns:
            Delivery object

        Raises:
            NotFoundError: If order not found
            ValidationError: If delivery cannot be created
        """
        order = Order.query.get(order_id)
        if not order:
            raise NotFoundError("Order not found")

        # Check if delivery already exists
        existing_delivery = Delivery.query.filter_by(order_id=order_id).first()
        if existing_delivery:
            raise ValidationError("Delivery already exists for this order")

        # Calculate delivery distance
        if not order.delivery_address:
            raise ValidationError("Order has no delivery address")

        distance = self._store_distance(order.delivery_address)

        # Check if within delivery range
        if distance > self.max_delivery_distance:
            raise DeliveryError(f"Delivery address is outside our delivery range ({self.max_delivery_distance} km)")

        # Determine delivery zone
        self._get_delivery_zone(distance)

        # Create delivery record. Its schedule columns come from the ONE writer
        # of them, which reschedule and release use too.
        delivery = Delivery(
            order_id=order_id,
            status=DeliveryStatus.SCHEDULED,
            distance_km=self.distance_km(order.delivery_address),
        )
        self.stamp_schedule(delivery, order, now=datetime.now(UTC), delivery_type=delivery_type)

        db.session.add(delivery)
        db.session.commit()

        self.offer_to_drivers(delivery)
        return delivery

    def _store_distance(self, address: UserAddress) -> float:
        """Kilometres from the distance-fee origin to the address, unrounded. The ONE
        expression of it: the range check and zone read it raw, `distance_km` rounds it."""
        return calculate_distance(self.store_latitude, self.store_longitude, address.latitude, address.longitude)

    def distance_km(self, address: UserAddress) -> float:
        """The `Delivery.distance_km` an order to this address stores. The one writer of that
        value, shared by `create_delivery` and the admin address change (D11)."""
        return round(self._store_distance(address), 2)

    def refresh_pool_eta(
        self, delivery: Delivery, *, now: datetime, delivery_type: DeliveryType = DeliveryType.STANDARD
    ) -> bool:
        """Re-stamp the ETA of a row in the pool from its stored distance; True when it did.

        A pool row gets `now` plus the travel allowance. Any other row is left
        untouched and False comes back, so each caller decides what a non-pool
        row's ETA should be (`stamp_schedule` clears it; the address change keeps it).
        """
        if delivery.status not in DELIVERY_POOL_UNASSIGNED_STATES:
            return False
        delivery.estimated_delivery_time = self._calculate_estimated_delivery_time(
            delivery.distance_km or 0.0, delivery_type, now=now
        )
        return True

    def stamp_schedule(
        self,
        delivery: Delivery,
        order: Order,
        *,
        now: datetime,
        delivery_type: DeliveryType = DeliveryType.STANDARD,
    ) -> None:
        """Write the order's schedule onto its delivery row.

        The ONE writer of a delivery's three schedule columns, shared by
        `create_delivery`, `OrderScheduleService.reschedule` and the release of a
        held row. The admin pages read three different columns
        (`scheduled_date`, `scheduled_time_slot`, `estimated_delivery_time`),
        and three writers are how those pages would come to disagree.

        The caller sets `delivery.status` FIRST, because the ETA depends on it. A
        row in (or entering) the pool gets `now` plus the travel allowance. Any
        other row, such as a held `rescheduled` one, gets NULL, which keeps the
        customer's Track screen from counting down hours to a day that has not
        come. A NULL ETA is not new: operator phone orders have always had one.

        Never commits, never queries.
        """
        delivery.scheduled_date = order.delivery_date or now
        delivery.scheduled_time_slot = window_slot_label(order.delivery_window_start, order.delivery_window_end)
        if not self.refresh_pool_eta(delivery, now=now, delivery_type=delivery_type):
            delivery.estimated_delivery_time = None

    def offer_to_drivers(self, delivery: Delivery) -> None:
        """Put a pool row in front of the drivers. Post-commit, best effort.

        Moved whole out of `create_delivery`, so that a held row released on its
        day and a reschedule that lands straight in the pool fan out exactly as a
        fresh order does. Every enqueue is wrapped: this runs after the caller's
        commit, so a broker hiccup here must never undo or abort anything.
        """
        # Schedule delivery assignment. Best-effort: for a fresh order this runs
        # after the commit, inside the Click Complete chain — a broker hiccup
        # here must not abort fiscalization/notifications (spec 2026-07-08
        # defect #6).
        try:
            self._schedule_delivery_assignment(delivery.id)
        except Exception as exc:  # noqa: BLE001
            current_app.logger.warning("Failed to schedule auto-assign for delivery %s: %s", delivery.id, exc)

        # New pool order fan-out (route-UX plan 2026-08-11, Task 13).
        # ONE enqueue: the evaluator decides whether one driver gets the
        # targeted §7 diversion offer, then itself enqueues the broadcast to
        # everyone else. Enqueuing both here produced two Accept buttons for
        # the diverted driver (§10 duplicate-message bug).
        if delivery.delivery_person_id is None:
            try:
                from ..tasks.delivery_tasks import evaluate_pool_insertion_suggestions_task

                evaluate_pool_insertion_suggestions_task.delay(delivery.id)
            except Exception as exc:  # noqa: BLE001
                # The evaluator is also the broadcast's producer — if we cannot
                # enqueue it, fall back to broadcasting directly so the pool
                # order is never invisible.
                current_app.logger.warning("Failed to enqueue pool eval for delivery %s: %s", delivery.id, exc)
                try:
                    from ..tasks.staff_tasks import notify_staff_new_order

                    notify_staff_new_order.delay(delivery.order_id)
                except Exception as exc2:  # noqa: BLE001
                    current_app.logger.warning(
                        "Failed to enqueue new-order broadcast for order %s: %s", delivery.order_id, exc2
                    )

    def assign_delivery_driver(self, delivery_id: int, driver_id: int, *, require_session: bool = False) -> Delivery:
        """Assign delivery to a driver (auto-assign / single-assign entrypoint).

        Thin wrapper over the canonical DeliveryAssignmentService.assign_driver
        SSOT; keeps this path's post-commit side effect, a silent route-card
        refresh (the re-plan is queued by `assign_driver` itself). The driver
        gets no message (owner, 2026-12-11).

        `require_session=True` (a session is required and its free full bottles must cover the order) is used
        by bot accept and auto-assign, and never by admin paths."""
        from business_app.services.delivery_assignment_service import DeliveryAssignmentService
        from shared.enums import AssignmentSource

        result = DeliveryAssignmentService.assign_driver(
            delivery_id,
            driver_user_id=driver_id,
            actor_id=driver_id,
            source=AssignmentSource.AUTO,
            note="Auto/admin assigned",
            require_session=require_session,
        )

        delivery = result.delivery
        if result.changed:
            self._refresh_driver_route_card(driver_id)
        return delivery

    def update_delivery_status(
        self,
        delivery_id: int,
        new_status: DeliveryStatus,
        driver_id: int = None,
        notes: str = None,
        current_location: Tuple[float, float] = None,
        sync_order_status: bool = True,
        commit: bool = True,
    ) -> Delivery:
        """Update delivery status

        Args:
            delivery_id: ID of the delivery to update
            new_status: New delivery status
            driver_id: Optional driver ID who made the update
            notes: Optional notes about the status change
            current_location: Optional current location tuple (lat, lon)
            sync_order_status: If True, update associated order status when delivery
                             is completed. Set to False when called from OrderService
                             to prevent circular callbacks.
            commit: When False the caller owns the transaction boundary —
                no commit is issued and post-commit side-effects
                (notification dispatch) are skipped so a rolled-back
                outer transaction does not fire stale events.
        """
        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            raise NotFoundError("Delivery not found")

        # Validate status transition
        if not self._is_valid_delivery_status_transition(delivery.status, new_status):
            raise ValidationError(f"Cannot change status from {delivery.status.value} to {new_status.value}")

        # ARCH-006: any state from ASSIGNED onward needs a delivery person on file.
        assert_delivery_person_for_status(delivery, new_status)

        # Bottle-session continuity guard. Mirrors the check in
        # StaffService.update_delivery_status — covers the driver-app and any
        # other callers that reach this path directly.
        if new_status in (
            DeliveryStatus.PICKED_UP,
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.ARRIVED,
            DeliveryStatus.DELIVERED,
            DeliveryStatus.FAILED,
        ):
            from .bottle_tracking_service import BottleTrackingService

            BottleTrackingService().assert_driver_can_progress_delivery(delivery, to_status=new_status)

        # Update delivery
        old_status = delivery.status
        delivery.status = new_status
        delivery.updated_at = datetime.now(timezone.utc)

        # Update status-specific fields
        self._update_delivery_status_fields(delivery, new_status, current_location)

        # A stop that left the driver's active set (the Orders page's or a bulk
        # Delivered, a cancel) re-plans his route once this commits, whoever
        # commits it (`commit=False` callers included). Only queued: the
        # re-plan drops the stop from the stored sequence itself. This path
        # does not write the route row, because a Delivered takes the driver's
        # route row last (THE lock order, `CashCollectionService`), after the
        # settlement its caller runs once this returns.
        from business_app.services.route_optimization_service import ACTIVE_DELIVERY_STATUSES, RouteOptimizationService

        if delivery.delivery_person_id and new_status not in ACTIVE_DELIVERY_STATUSES:
            from business_app.utils.route_replan_dispatch import queue_route_replan

            by_driver = driver_id is not None and driver_id == delivery.delivery_person_id
            queue_route_replan(
                delivery.delivery_person_id,
                RouteOptimizationService.exit_replan_trigger(new_status, by_driver=by_driver),
                left_delivery_id=None if by_driver else delivery.id,
            )

        # Create status history
        history = self._create_delivery_status_history(delivery_id, old_status, new_status, driver_id, notes)
        db.session.flush()

        if commit:
            db.session.commit()

            # Handle status-specific actions (notification dispatch + optional
            # order-status sync). Skipped when commit is deferred to the
            # caller so the orchestrator owns the post-commit work.
            self._handle_delivery_status_change(
                delivery,
                new_status,
                sync_order_status,
                history_id=history.id,
            )

        return delivery

    def begin_delivery_in_transit(
        self,
        delivery_id: int,
        *,
        actor_user_id: int = None,
        required_driver_id: int = None,
        notes: str = None,
        enforce_bottle_capacity: bool = True,
    ) -> Delivery:
        """Advance an assigned delivery directly to in-transit for legacy entrypoints.

        The driver app's Start counts the crew's free full bottles (spec A8). The admin bulk
        "mark in transit" passes ``enforce_bottle_capacity=False`` (A9): no count, but the
        driver must still be on a bottle trip.
        """
        actor_user_id = self._normalize_actor_id(actor_user_id)
        required_driver_id = self._normalize_actor_id(required_driver_id)
        # Locked and re-read: a customer may cancel an accepted (`assigned`) order since
        # 2026-10-21, and that cancel locks this row first. Read unlocked, a start whose read
        # came before the cancel committed wrote `in_transit` over it, leaving a live stop on a
        # cancelled order. Under the lock the order can be read as committed, too.
        delivery = Delivery.query.filter_by(id=delivery_id).with_for_update().populate_existing().one_or_none()
        if not delivery:
            raise NotFoundError("Delivery not found")

        if required_driver_id is not None and delivery.delivery_person_id != required_driver_id:
            raise NotFoundError("Delivery not found or not assigned")

        order = db.session.get(Order, delivery.order_id, populate_existing=True)
        if delivery.status != DeliveryStatus.ASSIGNED or order is None or order.status == OrderStatus.CANCELLED:
            raise ValidationError("Cannot start delivery at the current stage")

        from .bottle_tracking_service import BottleTrackingService

        BottleTrackingService().assert_driver_can_progress_delivery(
            delivery, to_status=DeliveryStatus.IN_TRANSIT, enforce_capacity=enforce_bottle_capacity
        )

        now = datetime.now(timezone.utc)
        delivery.status = DeliveryStatus.IN_TRANSIT
        delivery.updated_at = now
        delivery.route_data = delivery.route_data or {}
        delivery.route_data.setdefault("picked_up_at", now.isoformat())
        delivery.route_data["in_transit_at"] = now.isoformat()

        history = DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=DeliveryStatus.ASSIGNED,
            new_status=DeliveryStatus.IN_TRANSIT,
            changed_by=actor_user_id,
            changed_at=now,
            notes=notes or "Delivery started",
        )
        db.session.add(history)
        db.session.flush()
        # The stop he set off to leads his route now (D3 on a locked route, the
        # solver's committed-stop pin otherwise), as the staff bot's own
        # In transit re-plans it.
        if delivery.delivery_person_id:
            from business_app.utils.route_replan_dispatch import queue_route_replan

            queue_route_replan(delivery.delivery_person_id, DeliveryStatus.IN_TRANSIT.value)
        db.session.commit()

        self._enqueue_delivery_status_notification(history.id)
        return delivery

    def _capture_arrival_position(
        self,
        delivery: Delivery,
        history: DeliveryStatusHistory,
    ) -> Optional[Tuple[float, float]]:
        """Stamp the delivery's destination coords onto the status-history row
        and, on the delivery's own driver's tap, move the driver there.

        Called from ARRIVED/DELIVERED transitions. A driver who taps either is at
        this door, so it is where they are, whatever position is on record and
        however recent: a previous door, the depot's stamp or a shared pin. The
        next pin or live-location update overwrites it. Someone else's tap (an
        admin's, from the office) stamps the row and leaves the driver where
        they are. The decision is `history.changed_by == delivery_person_id`
        alone: the automatic arrival from the driver's shared location is
        recorded as the driver's own, so it moves the driver to the door too.

        `history.changed_by` is still the bot route's raw JWT identity here, a
        string, until the row is flushed.

        Returns the (lat, lng) it stamped, or None if no destination coords
        are available on the delivery's order address.
        """
        order = delivery.order
        addr = order.delivery_address if order else None
        if addr is None or addr.latitude is None or addr.longitude is None:
            return None

        lat, lng = addr.latitude, addr.longitude

        # Always populate the history columns: the leg start (R4,
        # `eta_plan.supply`) reads a delivered row's door from them, for the
        # customer ETA and the route's start alike.
        history.location_lat = lat
        history.location_lng = lng

        if self._normalize_actor_id(history.changed_by) != delivery.delivery_person_id:
            return (lat, lng)
        person = DeliveryPerson.query.filter_by(user_id=delivery.delivery_person_id).first()
        if person is not None:
            person.update_location(lat, lng)
        return (lat, lng)

    def mark_delivery_arrived(
        self,
        delivery_id: int,
        *,
        actor_user_id: int = None,
        required_driver_id: int = None,
        notes: str = None,
        automatic: bool = False,
    ) -> Delivery:
        """Mark an in-transit delivery as arrived via a canonical history event."""
        actor_user_id = self._normalize_actor_id(actor_user_id)
        required_driver_id = self._normalize_actor_id(required_driver_id)
        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            raise NotFoundError("Delivery not found")

        if required_driver_id is not None and delivery.delivery_person_id != required_driver_id:
            raise NotFoundError("Delivery not found or not assigned")

        if delivery.status != DeliveryStatus.IN_TRANSIT:
            raise ValidationError("Delivery must be in transit to mark as arrived")

        from .bottle_tracking_service import BottleTrackingService

        BottleTrackingService().assert_driver_can_progress_delivery(delivery, to_status=DeliveryStatus.ARRIVED)

        now = datetime.now(timezone.utc)
        delivery.status = DeliveryStatus.ARRIVED
        delivery.updated_at = now
        delivery.route_data = delivery.route_data or {}
        delivery.route_data["arrived_at"] = now.isoformat()

        history = DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=DeliveryStatus.IN_TRANSIT,
            new_status=DeliveryStatus.ARRIVED,
            changed_by=actor_user_id,
            changed_at=now,
            notes=notes or "Marked as arrived",
            automatic=automatic,
        )
        db.session.add(history)
        # Stamp the door onto the history row and, on the driver's own tap, move
        # the driver there, before flush so it's persisted atomically.
        self._capture_arrival_position(delivery, history)
        db.session.flush()
        db.session.commit()

        self._enqueue_delivery_status_notification(history.id)

        return delivery

    def mark_arrived_from_driver_location(
        self, driver_user_id: int, lat: float, lng: float, accuracy_m: Optional[float]
    ) -> Optional[Delivery]:
        """Mark the driver's nearest in-transit stop arrived when a shared location puts them at its door.

        Owner decision 2026-11-17: within AUTO_ARRIVAL_RADIUS_METERS of the stop, through the same step as the
        Arrived button: the customer gets the usual message, and the arrival is recorded as the driver's own
        (`changed_by` is the driver, `automatic` says it was not a tap) because the ETA engine counts only a driver's
        own move. R1: an unreported accuracy, or one worse than AUTO_ARRIVAL_MAX_ACCURACY_METERS, never arrives (a
        hand-placed pin proves nothing). R2: one stop per share, the nearest, a tie to the lower delivery id.
        R3': the candidates are read without a lock, so a share never waits on the driver's other stops; only the
        chosen row is locked, and re-read, so two simultaneous shares arrive it once (the second finds it ARRIVED).
        A refusal is expected and logged, never raised.
        """
        if accuracy_m is None or accuracy_m > business_config.AUTO_ARRIVAL_MAX_ACCURACY_METERS:
            return None

        candidates = (
            Delivery.query.join(Order, Delivery.order_id == Order.id)
            .join(UserAddress, Order.delivery_address_id == UserAddress.id)
            .filter(
                Delivery.delivery_person_id == driver_user_id,
                Delivery.status == DeliveryStatus.IN_TRANSIT,
                UserAddress.latitude.isnot(None),
                UserAddress.longitude.isnot(None),
            )
            .order_by(Delivery.id)
            .all()
        )
        radius_km = business_config.AUTO_ARRIVAL_RADIUS_METERS / 1000
        in_range = []
        for candidate in candidates:
            address = candidate.order.delivery_address
            distance_km = calculate_distance(lat, lng, address.latitude, address.longitude)
            if distance_km <= radius_km:
                in_range.append((distance_km, candidate.id))
        if not in_range:
            db.session.rollback()
            return None
        _, delivery_id = min(in_range)

        try:
            chosen = Delivery.query.filter_by(id=delivery_id).with_for_update().populate_existing().one_or_none()
            if (
                chosen is None
                or chosen.status != DeliveryStatus.IN_TRANSIT
                or chosen.delivery_person_id != driver_user_id
            ):
                # A concurrent share (or a tap) moved it first.
                db.session.rollback()
                return None
            return self.mark_delivery_arrived(
                delivery_id,
                actor_user_id=driver_user_id,
                required_driver_id=driver_user_id,
                notes="Automatically marked as arrived based on location tracking",
                automatic=True,
            )
        except (ValidationError, NotFoundError) as exc:
            current_app.logger.info(
                "Auto-arrival of delivery %s refused: %s", delivery_id, getattr(exc, "error_code", None) or exc
            )
            db.session.rollback()
            return None

    def calculate_delivery_fee(self, latitude: float, longitude: float, order_total: int) -> int:
        """Calculate the delivery fee for an order.

        Delivery is currently a single env-driven flat fee (DEFAULT_DELIVERY_FEE,
        0 = free). There is no amount-based free-delivery threshold. A future
        zone-based model can switch on the (latitude, longitude) using the
        existing DELIVERY_ZONES / _get_delivery_zone infrastructure.
        """
        return self.default_delivery_fee

    def order_delivery_fee(self, delivery_address: Optional[Dict[str, Any]], subtotal: Decimal) -> Decimal:
        """THE delivery fee of an order: what `OrderService.price_order` charges and every quote of that order shows.

        `delivery_address` is the dict an order is created with (its `latitude` / `longitude` are read), or None for a
        quote that has no address yet (the cart); `subtotal` is the net line total. No quote keeps its own fee rule:
        a premium override the cart once applied was never charged, so premium customers were quoted free delivery
        and charged the fee.
        """
        address = delivery_address or {}
        return Decimal(
            str(self.calculate_delivery_fee(address.get("latitude", 0), address.get("longitude", 0), subtotal))
        )

    def get_available_time_slots(
        self, date: datetime = None, delivery_type: DeliveryType = DeliveryType.STANDARD
    ) -> List[str]:
        """Get available delivery time slots for a date"""
        if date is None:
            date = datetime.now(UTC).date()

        # Get base time slots
        time_slots = get_time_slots()

        # For express delivery, filter to next few hours
        if delivery_type == DeliveryType.EXPRESS:
            now = datetime.now(UTC)
            if date == now.date():
                # Only show slots 2+ hours from now for express
                now.time()
                time_slots = [
                    slot for slot in time_slots if self._parse_time_slot(slot)[0] >= (now + timedelta(hours=2)).time()
                ]

        # Check capacity for each slot
        available_slots = []
        for slot in time_slots:
            if self._check_slot_capacity(date, slot):
                available_slots.append(slot)

        return available_slots

    def get_time_slot_availability(self, target_date) -> List[Dict[str, Any]]:
        """Return delivery slot capacity details for a specific booking date."""
        booking_rows = (
            db.session.query(
                Order.delivery_window_start,
                Order.delivery_window_end,
                db.func.count(Order.id),
            )
            .filter(
                Order.delivery_date >= target_date,
                Order.delivery_date < target_date + timedelta(days=1),
                # OPEN-ENDED WINDOWS ARE EXCLUDED ON PURPOSE — do not "restore"
                # them. "after 19:00", "until 10:00" and "anytime" book no fixed
                # slot, so they occupy none of one's capacity. This list is not a
                # report: `is_available` below gates which slots the web checkout
                # offers the customer, so counting an "after 19:00" order against
                # a 19:00-21:00 slot would hide a slot they may legitimately pick.
                # Only a CLOSED window has a slot identity at all.
                Order.delivery_window_start.isnot(None),
                Order.delivery_window_end.isnot(None),
            )
            .group_by(Order.delivery_window_start, Order.delivery_window_end)
            .all()
        )
        # Keyed by the WHOLE window, not by its start alone: two active slots may
        # share a start minute (09:00-12:00 and 09:00-18:00) and must not consume
        # each other's capacity. `DeliveryTimeSlot.start_time`/`end_time` are
        # "HH:MM" strings, so the key is rendered in that shape rather than
        # compared as times.
        bookings_by_window = {
            (start.strftime("%H:%M"), end.strftime("%H:%M")): count for start, end, count in booking_rows
        }

        slots_data = []
        for slot in DeliveryTimeSlot.query.filter_by(is_active=True).all():
            if not slot.is_available_on_date(target_date):
                continue

            current_bookings = bookings_by_window.get((slot.start_time, slot.end_time), 0)
            available_capacity = slot.max_orders - current_bookings
            delivery_fee = float(slot.delivery_fee)
            premium_fee = float(slot.premium_fee) if slot.is_premium else 0

            slots_data.append(
                {
                    "id": slot.id,
                    "name": slot.name,
                    "start_time": slot.start_time,
                    "end_time": slot.end_time,
                    "time_range": f"{slot.start_time}-{slot.end_time}",
                    "delivery_fee": delivery_fee,
                    "is_premium": slot.is_premium,
                    "premium_fee": premium_fee,
                    "total_fee": delivery_fee + premium_fee,
                    "available_capacity": available_capacity,
                    "is_available": available_capacity > 0,
                }
            )

        return slots_data

    def recurring_slot_choice(self, weekday: Optional[int], frequency: Optional[str] = None) -> Dict[str, Any]:
        """A RECURRING delivery's day-and-slot chooser (a subscription's): the active slots it can pick and the
        delivery days (`subscription_schedule.delivery_weekdays`, spec 2026-10-27 §6.4), the one place they are
        published. Every day picker offers only these days, and the save refuses any other.

        `weekday` is Python's `weekday()` (0 = Monday): only the slots offered that weekday. `None` lists
        every active slot, for a subscription whose delivery day is not a weekday (monthly) or is set by
        the slot itself (daily). With `frequency` the subscription schedule's own rule picks
        (`subscription_schedule.slot_offered_for`, the rule its save guard checks): a monthly delivery is
        offered only the slots available on every delivery day. No date means no capacity count; a
        single date is what `get_time_slot_availability` answers. The slot's own fees are not repeated
        here: a subscription order never applies them (`subscription_schedule.window_for`)."""
        from business_app.services import subscription_schedule
        from business_app.services.subscription_service import SubscriptionService

        frequency = SubscriptionService.frequency_filter(frequency)  # an unknown value is a 400
        delivery_days = subscription_schedule.delivery_weekdays()
        slots = DeliveryTimeSlot.query.filter_by(is_active=True).order_by(DeliveryTimeSlot.start_time).all()
        return {
            "time_slots": [
                {
                    "id": slot.id,
                    "name": slot.name,
                    "start_time": slot.start_time,
                    "end_time": slot.end_time,
                    "time_range": f"{slot.start_time}-{slot.end_time}",
                    "available_days": list(slot.available_days or []),
                }
                for slot in slots
                if (
                    subscription_schedule.slot_offered_for(slot, frequency, weekday, delivery_days=delivery_days)
                    if frequency is not None
                    else weekday is None or weekday in (slot.available_days or ())
                )
            ],
            "delivery_weekdays": sorted(delivery_days),
        }

    def track_delivery(self, tracking_code: str) -> Dict[str, Any]:
        """Get delivery tracking information"""
        delivery = Delivery.query.filter_by(tracking_code=tracking_code).first()
        if not delivery:
            raise NotFoundError("Delivery not found")

        return {
            "tracking_code": delivery.tracking_code,
            "status": delivery.status.value,
            "order_number": delivery.order.order_number,
            "estimated_delivery_time": (
                delivery.estimated_delivery_time.isoformat() if delivery.estimated_delivery_time else None
            ),
            "current_location": (
                {"latitude": delivery.current_latitude, "longitude": delivery.current_longitude}
                if delivery.current_latitude and delivery.current_longitude
                else None
            ),
            "delivery_address": {"street": delivery.delivery_address_street, "city": delivery.delivery_address_city},
            "driver": (
                {"name": f"{delivery.driver.first_name} {delivery.driver.last_name}", "phone": delivery.driver.phone}
                if delivery.driver
                else None
            ),
            "timeline": [
                {
                    "status": history.new_status.value,
                    "timestamp": history.changed_at.isoformat(),
                    "notes": history.notes,
                }
                for history in delivery.status_history
            ],
        }

    @staticmethod
    def compute_driver_metrics(deliveries: List[Delivery]) -> Dict[str, Any]:
        """Aggregate delivery performance metrics for a set of deliveries.

        Extracted from `generate_driver_performance_report` (delivery_tasks.py)
        so both the per-driver report task and
        `AnalyticsService._get_driver_performance_metrics` (fleet-wide
        aggregation) compute success rate / avg delivery time / rating the
        same way instead of duplicating the logic.
        """
        total_deliveries = len(deliveries)
        successful_deliveries = len([d for d in deliveries if d.status == DeliveryStatus.DELIVERED])
        failed_deliveries = len([d for d in deliveries if d.status == DeliveryStatus.FAILED])

        completed_deliveries = [d for d in deliveries if d.delivered_at and d.status == DeliveryStatus.DELIVERED]
        avg_delivery_time = 0

        if completed_deliveries:
            total_time = sum(
                (d.actual_delivery_time - d.scheduled_date).total_seconds()
                for d in completed_deliveries
                if d.actual_delivery_time
            )
            avg_delivery_time = total_time / len(completed_deliveries) / 60  # in minutes

        total_distance = sum(d.distance_km for d in deliveries if d.distance_km)

        ratings = [d.customer_rating for d in deliveries if d.customer_rating]
        avg_rating = sum(ratings) / len(ratings) if ratings else 0

        return {
            "total_deliveries": total_deliveries,
            "successful_deliveries": successful_deliveries,
            "failed_deliveries": failed_deliveries,
            "success_rate": round((successful_deliveries / total_deliveries * 100) if total_deliveries > 0 else 0, 2),
            "average_delivery_time_minutes": round(avg_delivery_time, 2),
            "total_distance_km": round(total_distance, 2),
            "average_rating": round(avg_rating, 2),
            "total_attempts": sum(d.delivery_attempts for d in deliveries),
        }

    def get_delivery_metrics(self, start_date: datetime = None, end_date: datetime = None) -> Dict[str, Any]:
        """Get delivery performance metrics"""
        query = Delivery.query

        if start_date:
            query = query.filter(Delivery.created_at >= start_date)
        if end_date:
            query = query.filter(Delivery.created_at <= end_date)

        deliveries = query.all()

        # Calculate metrics
        total_deliveries = len(deliveries)
        completed_deliveries = len([d for d in deliveries if d.status == DeliveryStatus.DELIVERED])
        failed_deliveries = len([d for d in deliveries if d.status == DeliveryStatus.FAILED])

        # Average delivery time
        completed_with_times = [d for d in deliveries if d.delivered_at and d.assigned_at]
        avg_delivery_time = None
        if completed_with_times:
            total_time = sum((d.delivered_at - d.assigned_at).total_seconds() for d in completed_with_times)
            avg_delivery_time = total_time / len(completed_with_times) / 60  # in minutes

        # On-time delivery rate
        on_time_deliveries = len([d for d in completed_with_times if d.delivered_at <= d.estimated_delivery_time])
        on_time_rate = (on_time_deliveries / len(completed_with_times)) * 100 if completed_with_times else 0

        return {
            "total_deliveries": total_deliveries,
            "completed_deliveries": completed_deliveries,
            "failed_deliveries": failed_deliveries,
            "completion_rate": (completed_deliveries / total_deliveries) * 100 if total_deliveries > 0 else 0,
            "failure_rate": (failed_deliveries / total_deliveries) * 100 if total_deliveries > 0 else 0,
            "average_delivery_time_minutes": round(avg_delivery_time, 2) if avg_delivery_time else None,
            "on_time_delivery_rate": round(on_time_rate, 2),
            "zone_breakdown": self._get_zone_breakdown(deliveries),
        }

    def optimize_routes(self, date: datetime = None) -> Dict[str, Any]:
        """Optimize delivery routes for a given date"""
        if date is None:
            date = datetime.now(UTC).date()

        # Get pending deliveries for the date
        start_of_day = datetime.combine(date, datetime.min.time())
        end_of_day = datetime.combine(date, datetime.max.time())

        deliveries = Delivery.query.filter(
            Delivery.status.in_([DeliveryStatus.PENDING, DeliveryStatus.ASSIGNED]),
            Delivery.created_at.between(start_of_day, end_of_day),
        ).all()

        if not deliveries:
            return {"message": "No deliveries to optimize", "routes": []}

        # Group deliveries by zone and create optimized routes
        routes = self._create_optimized_routes(deliveries)

        return {
            "date": date.isoformat(),
            "total_deliveries": len(deliveries),
            "routes": routes,
            "optimization_summary": {
                "total_routes": len(routes),
                "total_distance_km": sum(route["total_distance_km"] for route in routes),
                "estimated_total_time_hours": sum(route["estimated_time_hours"] for route in routes),
            },
        }

    def complete_delivery(
        self,
        delivery_id: int,
        driver_id: int = None,
        proof_photo: str = None,
        customer_signature: str = None,
        sync_order_status: bool = True,
        commit: bool = True,
    ) -> Delivery:
        """Mark delivery as completed

        Args:
            delivery_id: ID of the delivery to complete
            driver_id: Optional driver ID who completed the delivery
            proof_photo: Optional proof of delivery photo
            customer_signature: Optional customer signature
            sync_order_status: If True, update associated order status to DELIVERED.
                             Set to False when called from OrderService to prevent
                             circular callbacks.
            commit: When False the caller owns the transaction boundary;
                changes are flushed but not committed.
        """
        delivery = self.update_delivery_status(
            delivery_id,
            DeliveryStatus.DELIVERED,
            driver_id,
            "Delivery completed successfully",
            sync_order_status=sync_order_status,
            commit=commit,
        )

        # Add completion details
        delivery.delivered_at = datetime.now(timezone.utc)
        delivery.proof_of_delivery_photo = proof_photo
        delivery.customer_signature = customer_signature

        if commit:
            db.session.commit()

        return delivery

    def cancel_delivery(self, delivery_id: int, reason: str = None) -> Delivery:
        """Cancel delivery"""
        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            raise NotFoundError("Delivery not found")

        if delivery.status in [
            DeliveryStatus.PICKED_UP,
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.ARRIVED,
            DeliveryStatus.DELIVERED,
            DeliveryStatus.FAILED,
            DeliveryStatus.CANCELLED,
            DeliveryStatus.RETURNED,
        ]:
            raise ValidationError("Cannot cancel delivery once it is in progress or completed")

        delivery = self.update_delivery_status(
            delivery_id,
            DeliveryStatus.CANCELLED,
            notes=reason or "Delivery cancelled because the order was cancelled",
            sync_order_status=False,
        )
        pending_commit = False
        if reason:
            delivery.delivery_notes = reason
            pending_commit = True

        cancelled_driver_id = delivery.delivery_person_id
        if cancelled_driver_id:
            from business_app.services.staff_service import StaffService

            StaffService.sync_active_delivery_counters([cancelled_driver_id])
            pending_commit = True

        if pending_commit:
            db.session.commit()

        # Notify customer and driver. The driver's route is re-planned without the
        # stop once this commits: `update_delivery_status` took it off the route.
        self._notify_delivery_cancellation(delivery)

        return delivery

    # Private helper methods
    def _get_delivery_zone(self, distance_km: float) -> str:
        """Determine delivery zone based on distance"""
        for zone, info in DELIVERY_ZONES.items():
            if distance_km <= info["radius"]:
                return zone
        return "OUTER"

    def _calculate_estimated_delivery_time(
        self, distance_km: float, delivery_type: DeliveryType, *, now: datetime
    ) -> datetime:
        """Estimated delivery time, counted from `now` (the caller's clock, so a
        reschedule and a release stamp the same moment they record)."""
        if delivery_type == DeliveryType.EXPRESS:
            # Express: 1-2 hours
            estimated_minutes = 60 + (distance_km * 2)
        elif delivery_type == DeliveryType.EMERGENCY:
            # Emergency: 30-60 minutes
            estimated_minutes = 30 + distance_km
        else:
            # Standard: 2-4 hours
            estimated_minutes = 120 + (distance_km * 3)

        return now + timedelta(minutes=estimated_minutes)

    def _is_driver_available(self, driver_id: int) -> bool:
        """Check if driver is available for assignment.

        The historical concurrent-deliveries cap was removed when implicit
        route optimization was introduced — drivers may now claim as many
        deliveries as needed and the optimizer handles ordering. The
        `DeliveryPerson.max_concurrent_deliveries` column is preserved for a
        possible future per-driver admin override but is no longer enforced.
        """
        return True

    def _is_valid_delivery_status_transition(self, current: DeliveryStatus, new: DeliveryStatus) -> bool:
        """Check if delivery status transition is valid (delegates to shared.status_transitions)."""
        return is_valid_delivery_transition(current, new)

    def _update_delivery_status_fields(
        self, delivery: Delivery, new_status: DeliveryStatus, current_location: Tuple[float, float] = None
    ):
        """Update status-specific fields"""
        now = datetime.now(timezone.utc)

        if new_status == DeliveryStatus.ASSIGNED:
            delivery.assigned_at = now
        elif new_status == DeliveryStatus.PICKED_UP:
            delivery.picked_up_at = now
        elif new_status == DeliveryStatus.IN_TRANSIT:
            delivery.in_transit_at = now
        elif new_status == DeliveryStatus.ARRIVED:
            delivery.arrived_at = now
        elif new_status == DeliveryStatus.DELIVERED:
            delivery.delivered_at = now

        # Update current location if provided
        if current_location:
            delivery.current_latitude, delivery.current_longitude = current_location
            delivery.last_location_update = now

    def _create_delivery_status_history(
        self,
        delivery_id: int,
        old_status: DeliveryStatus,
        new_status: DeliveryStatus,
        changed_by: int = None,
        notes: str = None,
    ):
        """Create delivery status history record"""
        history = DeliveryStatusHistory(
            delivery_id=delivery_id,
            old_status=old_status,
            new_status=new_status,
            changed_by=changed_by,
            notes=notes,
            changed_at=datetime.now(timezone.utc),
        )

        db.session.add(history)
        return history

    def _handle_delivery_status_change(
        self, delivery: Delivery, new_status: DeliveryStatus, sync_order_status: bool = True, history_id: int = None
    ):
        """Handle actions when delivery status changes

        Args:
            delivery: The delivery object
            new_status: The new delivery status
            sync_order_status: If True, update associated order status when delivery
                             is completed. Set to False when this was triggered by
                             OrderService to prevent circular callbacks.
            history_id: Committed delivery status history ID for event-driven notifications.
        """
        # Send notifications
        if history_id is not None:
            self._enqueue_delivery_status_notification(history_id)

        # Update order status if delivery is completed AND sync is enabled.
        # Pass the delivering driver as the actor so COD cash settled at delivery
        # has a collector fallback (ck_payments_cash_completed_requires_collector).
        if new_status == DeliveryStatus.DELIVERED and sync_order_status:
            from .order_service import OrderService

            order_service = OrderService()
            order_service.update_order_status(
                delivery.order_id, OrderStatus.DELIVERED, updated_by=delivery.delivery_person_id
            )

    def _enqueue_delivery_status_notification(self, history_id: int):
        """Enqueue one canonical delivery-status notification for a committed history event."""
        from ..tasks.notification_tasks import send_delivery_update_task

        send_delivery_update_task.delay(history_id)

    def _schedule_delivery_assignment(self, delivery_id: int):
        """Schedule automatic delivery assignment"""
        from ..tasks.delivery_tasks import auto_assign_delivery_task

        # Assign delivery automatically after 5 minutes
        auto_assign_delivery_task.apply_async(args=[delivery_id], countdown=300)

    def _refresh_driver_route_card(self, driver_user_id: int):
        """Redraw the driver's route card, silently, with the stop he now owns.

        Not left to the optimize task alone: it pushes nothing when the driver
        has never shared a location or the solve is debounced. Best-effort, as
        every route push: a bot outage is logged and never undoes the assignment."""
        from business_app.services.route_edit_service import RouteEditService

        RouteEditService.refresh_route_card(driver_user_id)

    def _parse_time_slot(self, time_slot: str) -> Tuple[datetime.time, datetime.time]:
        """Parse time slot string into start and end times"""
        start_str, end_str = time_slot.split("-")
        start_time = datetime.strptime(start_str, "%H:%M").time()
        end_time = datetime.strptime(end_str, "%H:%M").time()
        return start_time, end_time

    def _check_slot_capacity(self, date: datetime.date, time_slot: str) -> bool:
        """Check if time slot has available capacity"""
        # Get deliveries scheduled for this slot
        start_of_day = datetime.combine(date, datetime.min.time())
        end_of_day = datetime.combine(date, datetime.max.time())

        slot_deliveries = Delivery.query.filter(
            Delivery.scheduled_time_slot == time_slot,
            Delivery.created_at.between(start_of_day, end_of_day),
            Delivery.status.notin_([DeliveryStatus.FAILED, DeliveryStatus.CANCELLED]),
        ).count()

        # Allow up to 20 deliveries per time slot
        return slot_deliveries < 20

    def _get_zone_breakdown(self, deliveries: List[Delivery]) -> Dict[str, int]:
        """Get delivery count breakdown by zone"""
        breakdown = {}
        for delivery in deliveries:
            zone = delivery.delivery_zone
            breakdown[zone] = breakdown.get(zone, 0) + 1
        return breakdown

    def _create_optimized_routes(self, deliveries: List[Delivery]) -> List[Dict[str, Any]]:
        """Create optimized delivery routes"""
        # Group by zone first
        zone_groups = {}
        for delivery in deliveries:
            zone = delivery.delivery_zone
            if zone not in zone_groups:
                zone_groups[zone] = []
            zone_groups[zone].append(delivery)

        routes = []
        for zone, zone_deliveries in zone_groups.items():
            # Simple optimization: sort by proximity
            optimized_order = self._optimize_delivery_order(zone_deliveries)

            route = {
                "zone": zone,
                "deliveries": [
                    {
                        "id": d.id,
                        "tracking_code": d.tracking_code,
                        "order_number": d.order.order_number,
                        "address": d.delivery_address_street,
                        "latitude": d.delivery_address_latitude,
                        "longitude": d.delivery_address_longitude,
                        "estimated_time": d.estimated_delivery_time.isoformat(),
                    }
                    for d in optimized_order
                ],
                "total_distance_km": self._calculate_route_distance(optimized_order),
                "estimated_time_hours": len(optimized_order) * 0.5,  # 30 minutes per delivery
            }
            routes.append(route)

        return routes

    def _optimize_delivery_order(self, deliveries: List[Delivery]) -> List[Delivery]:
        """Optimize order of deliveries using simple nearest neighbor algorithm"""
        if not deliveries:
            return []

        # Start from store location
        current_lat, current_lon = self.store_latitude, self.store_longitude
        remaining = deliveries.copy()
        optimized = []

        while remaining:
            # Find nearest delivery
            nearest = min(
                remaining,
                key=lambda d: calculate_distance(
                    current_lat, current_lon, d.delivery_address_latitude, d.delivery_address_longitude
                ),
            )

            optimized.append(nearest)
            remaining.remove(nearest)
            current_lat, current_lon = nearest.delivery_address_latitude, nearest.delivery_address_longitude

        return optimized

    def _calculate_route_distance(self, deliveries: List[Delivery]) -> float:
        """Calculate total distance for a delivery route"""
        if not deliveries:
            return 0

        total_distance = 0
        current_lat, current_lon = self.store_latitude, self.store_longitude

        for delivery in deliveries:
            distance = calculate_distance(
                current_lat, current_lon, delivery.delivery_address_latitude, delivery.delivery_address_longitude
            )
            total_distance += distance
            current_lat, current_lon = delivery.delivery_address_latitude, delivery.delivery_address_longitude

        # Add return distance to store
        total_distance += calculate_distance(current_lat, current_lon, self.store_latitude, self.store_longitude)

        return round(total_distance, 2)

    def get_delivery_zones(self) -> List[Dict[str, Any]]:
        """Return configured delivery zones for API/UI consumption."""
        zones = []
        for zone_name, info in DELIVERY_ZONES.items():
            zones.append(
                {
                    "name": zone_name,
                    "max_distance_km": info.get("max_distance", 0),
                    "fee": info.get("fee", self.default_delivery_fee),
                    "estimated_time_minutes": info.get("estimated_time", 0),
                }
            )
        return zones

    def _notify_delivery_cancellation(self, delivery: Delivery):
        """Notify about delivery cancellation"""
        from ..tasks.notification_tasks import notify_delivery_cancellation_task

        notify_delivery_cancellation_task.delay(delivery.id)
