"""Admin delivery management service."""

from datetime import UTC, datetime, timedelta
from typing import Any, Dict, List, Optional

from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.orm import aliased, joinedload, selectinload

from business_app import db
from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
from business_app.models.order import Order, OrderItem
from business_app.models.user import User, UserAddress
from business_app.serializers.order_serializers import format_order_items_summary
from business_app.services.staff_service import StaffService
from business_app.services.delivery_assignment_service import DeliveryAssignmentService
from shared.enums import DeliveryStatus, OrderStatus
from business_app.utils.exceptions import NotFoundError, ValidationError
from business_app.utils.payment_projection import net_open_receivable_amount
from business_app.utils.state_validators import DELIVERY_POOL_UNASSIGNED_STATES


ACTIVE_DELIVERY_STATUSES = {
    DeliveryStatus.ASSIGNED,
    DeliveryStatus.PICKED_UP,
    DeliveryStatus.IN_TRANSIT,
    DeliveryStatus.ARRIVED,
}

# Targets the admin Update-status form may pick only once a driver owns the
# delivery: the driver-driven steps and their two outcomes.
ADMIN_DRIVER_REQUIRED_TARGETS = frozenset(ACTIVE_DELIVERY_STATUSES | {DeliveryStatus.DELIVERED, DeliveryStatus.FAILED})

# F6: the admin moves that must name an internal reason, because a return closes the
# order. `_apply_status_update` enforces it, and every row publishes it as
# `reason_required_statuses`, so the Delivery page keeps no copy.
ADMIN_DELIVERY_REASON_REQUIRED_STATUSES = frozenset({DeliveryStatus.RETURNED})


class AdminDeliveryService:
    """Business/query logic for admin delivery management."""

    # Every delivery status is a valid `?status=` filter on the Delivery page.
    # Derived, not hand-listed: a hand-written copy is how a new status (the
    # held `rescheduled`) turns the page's filter into a 400 "Invalid delivery
    # status".
    STATUS_ALIASES = {status.value: status for status in DeliveryStatus}

    ADMIN_ALLOWED_TRANSITIONS = {
        DeliveryStatus.SCHEDULED: {
            DeliveryStatus.PENDING,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.PENDING: {
            DeliveryStatus.ASSIGNED,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.ASSIGNED: {
            DeliveryStatus.PICKED_UP,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.PICKED_UP: {
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.FAILED,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.IN_TRANSIT: {
            DeliveryStatus.ARRIVED,
            DeliveryStatus.FAILED,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.ARRIVED: {
            DeliveryStatus.DELIVERED,
            DeliveryStatus.FAILED,
            DeliveryStatus.RETURNED,
        },
        DeliveryStatus.DELIVERED: set(),
        DeliveryStatus.FAILED: set(),
        DeliveryStatus.CANCELLED: set(),
        DeliveryStatus.RETURNED: set(),
        # Held for a later day (R3/R22 of the 2026-09-23 reschedule spec): no admin
        # move. A reschedule to today is the only early release, and only
        # OrderScheduleService puts a row here, so no set above lists it either.
        DeliveryStatus.RESCHEDULED: set(),
    }

    @staticmethod
    def allowed_status_transitions(delivery: Delivery) -> List[DeliveryStatus]:
        """The statuses the admin Update-status form may move ``delivery`` to.

        The ONE answer. `_apply_status_update` refuses anything outside it, and
        `serialize_delivery` publishes it as `allowed_status_transitions`, so the
        Delivery page's dropdown cannot offer a move the write path refuses. A
        driverless row loses the driver-driven targets, which the write path has
        always refused with "Assign a driver first". PENDING -> ASSIGNED, for
        example, is something only an assignment can do. Sorted by value so the
        published list is stable.
        """
        allowed = AdminDeliveryService.ADMIN_ALLOWED_TRANSITIONS.get(delivery.status, set())
        if not delivery.delivery_person_id:
            allowed = {status for status in allowed if status not in ADMIN_DRIVER_REQUIRED_TARGETS}
        return sorted(allowed, key=lambda status: status.value)

    @staticmethod
    def list_deliveries(
        *,
        page: int = 1,
        per_page: int = 20,
        search: str = "",
        status: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """List deliveries with filters and summary stats for the admin UI."""
        page = max(page, 1)
        per_page = min(max(per_page, 1), 100)

        query = AdminDeliveryService._build_filtered_query(
            search=search,
            status=status,
            start_date=start_date,
            end_date=end_date,
        )

        ordered_query = query.options(
            joinedload(Delivery.order).joinedload(Order.user),
            joinedload(Delivery.order).joinedload(Order.delivery_address),
            # `can_redispatch` reads it back through the order (`reschedule_block_code`).
            joinedload(Delivery.order).joinedload(Order.delivery),
            joinedload(Delivery.order).selectinload(Order.order_items).joinedload(OrderItem.product),
            joinedload(Delivery.delivery_person),
            selectinload(Delivery.status_history).joinedload(DeliveryStatusHistory.changed_by_user),
        ).order_by(Delivery.scheduled_date.desc(), Delivery.id.desc())

        pagination = ordered_query.paginate(page=page, per_page=per_page, error_out=False)
        summary = AdminDeliveryService._build_summary(query)

        return {
            "items": [AdminDeliveryService.serialize_delivery(delivery) for delivery in pagination.items],
            "page": pagination.page,
            "per_page": pagination.per_page,
            "total": pagination.total,
            "summary": summary,
        }

    @staticmethod
    def update_delivery(
        delivery_id: int, payload: Dict[str, Any], actor_id: int, *, actor_role: Optional[str] = None
    ) -> Dict[str, Any]:
        """Update delivery notes and/or status from the admin panel. ``actor_role`` is the caller's role claim
        (`StaffService.update_delivery_status`)."""
        payload = payload or {}
        # Locked and re-read before any branch decides: Picked up, Returned and a notes edit
        # alike. A customer may cancel an order a driver has accepted (F5, amended 2026-10-21),
        # and that cancel locks this row first too (Delivery, then Order). Read unlocked, a
        # "Returned" whose read came before the cancel committed wrote `returned` over it. The
        # Delivery alone: Postgres refuses FOR UPDATE on the nullable side of the eager outer
        # joins this read used to carry, so the relationships load lazily instead.
        delivery = Delivery.query.filter_by(id=delivery_id).with_for_update().populate_existing().one_or_none()
        if not delivery:
            raise NotFoundError("Delivery not found")

        notes_provided = "notes" in payload
        new_notes = payload.get("notes") if notes_provided else None
        requested_status = payload.get("status")
        status_changed = False

        if notes_provided:
            delivery.delivery_notes = (new_notes or "").strip() or None

        if requested_status:
            new_status = AdminDeliveryService._normalize_status(requested_status)
            if new_status != delivery.status:
                AdminDeliveryService._apply_status_update(
                    delivery=delivery,
                    new_status=new_status,
                    actor_id=actor_id,
                    notes=delivery.delivery_notes,
                    fail_reason=(payload.get("fail_reason") or "").strip() or None,
                    cash_collected=payload.get("cash_collected"),
                    reason=payload.get("reason"),
                    actor_role=actor_role,
                    override_missing_units=payload.get("override_missing_units") is True,
                )
                status_changed = True

        if notes_provided and not status_changed:
            delivery.updated_at = datetime.now(UTC)
            db.session.commit()

        return AdminDeliveryService.serialize_delivery(delivery)

    @staticmethod
    def assign_delivery(delivery_id: int, driver_user_id: int, *, actor_id: int) -> Delivery:
        """Hand a pool delivery to a driver (the Deliveries page's Assign).

        An admin assignment (spec A5): attributed to the admin, never judged on the driver's
        bottles and without a max-concurrent check. Thin wrapper over the canonical
        ``DeliveryAssignmentService.assign_driver`` SSOT with ``require_session=False``, so
        a held or failed row is still refused there. The customer-update task is enqueued
        after ``assign_driver`` has committed, and the driver's route card redraws silently:
        an assignment sends the driver no message (owner, 2026-12-11)."""
        from business_app.services.route_edit_service import RouteEditService
        from business_app.tasks.notification_tasks import send_delivery_update_task
        from shared.enums import AssignmentSource

        result = DeliveryAssignmentService.assign_driver(
            delivery_id,
            driver_user_id=driver_user_id,
            actor_id=actor_id,
            source=AssignmentSource.ADMIN_ASSIGN,
            require_session=False,
        )
        if result.changed and result.history_id is not None:
            try:
                send_delivery_update_task.delay(result.history_id)
            except Exception as notify_exc:
                current_app.logger.warning(
                    "Failed to enqueue assigned-delivery notification for delivery %s: %s",
                    delivery_id,
                    notify_exc,
                )
        if result.changed:
            # Best-effort through the same push the dispatch map uses: a bot outage is
            # logged there and never undoes the assignment.
            RouteEditService.refresh_route_card(driver_user_id)
        return result.delivery

    @staticmethod
    def reassign_delivery(delivery_id: int, new_person_id: int, actor_id: int) -> Delivery:
        """Reassign a delivery to a different delivery person (admin override).

        Thin wrapper over the canonical DeliveryAssignmentService.assign_driver
        SSOT (source=REASSIGN, allow_in_progress=True) so the bottle binding,
        COD-block, capacity, counter sync, and history are handled once. Neither
        driver gets a message: both route cards redraw silently once it commits. The losing
        driver's push names the stop, so a screen of it he has open gives way (the row may be
        in progress: picked up, in transit or at the door)."""
        from business_app.services.route_edit_service import RouteEditService
        from shared.enums import AssignmentSource

        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            raise NotFoundError("Delivery not found")
        if delivery.delivery_person_id == new_person_id:
            return delivery

        old_person_id = delivery.delivery_person_id

        new_profile = DeliveryPerson.query.filter_by(user_id=new_person_id).first()
        if not new_profile:
            raise NotFoundError("Delivery person not found")
        max_concurrent = new_profile.max_concurrent_deliveries or 3
        if StaffService.get_active_delivery_count(new_person_id) >= max_concurrent:
            raise ValidationError(f"Delivery person has reached max concurrent deliveries ({max_concurrent})")

        result = DeliveryAssignmentService.assign_driver(
            delivery_id,
            driver_user_id=new_person_id,
            actor_id=actor_id,
            source=AssignmentSource.REASSIGN,
            note=f"Reassigned from user {old_person_id} to user {new_person_id} by admin",
            allow_in_progress=True,
        )
        if result.changed:
            if old_person_id is not None:
                RouteEditService.refresh_route_card(old_person_id, delivery_id=delivery_id)
            RouteEditService.refresh_route_card(new_person_id)
        return result.delivery

    @staticmethod
    def serialize_delivery(delivery: Delivery) -> Dict[str, Any]:
        """Serialize a delivery record for the admin deliveries UI."""
        order = delivery.order
        customer = order.user if order else None
        address = order.delivery_address if order else None
        driver = delivery.delivery_person
        driver_profile = None
        if driver and getattr(driver, "delivery_person_profile", None):
            profile = driver.delivery_person_profile
            driver_profile = profile[0] if isinstance(profile, list) else profile

        history = sorted(
            list(delivery.status_history or []),
            key=lambda item: item.changed_at or datetime.min.replace(tzinfo=UTC),
        )

        return {
            "id": delivery.id,
            "delivery_id": AdminDeliveryService._format_delivery_code(delivery.id),
            "tracking_number": delivery.tracking_number,
            "order_id": delivery.order_id,
            "order_number": order.order_number if order else None,
            "status": AdminDeliveryService._status_value(delivery.status),
            # What the Delivery page may offer on this row. Each value is the write
            # path's own answer, so no button promises what its endpoint refuses.
            "allowed_status_transitions": [
                status.value for status in AdminDeliveryService.allowed_status_transitions(delivery)
            ],
            "can_redispatch": StaffService.redispatch_block_code(delivery) is None,
            # The moves the Update form must send with a `reason`, behind a confirm (F6).
            "reason_required_statuses": sorted(status.value for status in ADMIN_DELIVERY_REASON_REQUIRED_STATUSES),
            # AssignDeliveryModal takes Assign (POST /admin/staff/delivery/assign) for a
            # driverless row and Reassign (PUT .../reassign, the explicit admin
            # override) for an owned one.
            "can_assign": DeliveryAssignmentService.is_assignable(
                delivery.status, allow_in_progress=delivery.delivery_person_id is not None
            ),
            "priority": AdminDeliveryService._derive_priority(order, delivery),
            "customer_name": customer.full_name if customer else None,
            "customer_phone": customer.phone if customer else None,
            "driver_id": driver.id if driver else None,
            "driver_name": (getattr(driver_profile, "full_name", None) or (driver.full_name if driver else None)),
            "driver_phone": (getattr(driver_profile, "phone", None) or (driver.phone if driver else None)),
            "delivery_address": address.full_address if address else None,
            "delivery_instructions": address.delivery_instructions if address else None,
            "scheduled_date": delivery.scheduled_date.isoformat() if delivery.scheduled_date else None,
            "scheduled_time_slot": delivery.scheduled_time_slot,
            "estimated_delivery_time": (
                delivery.estimated_delivery_time.isoformat() if delivery.estimated_delivery_time else None
            ),
            "actual_delivery_time": (
                delivery.actual_delivery_time.isoformat() if delivery.actual_delivery_time else None
            ),
            "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
            "created_at": delivery.created_at.isoformat() if delivery.created_at else None,
            "updated_at": delivery.updated_at.isoformat() if delivery.updated_at else None,
            "distance_km": float(delivery.distance_km) if delivery.distance_km is not None else None,
            "estimated_duration_minutes": delivery.estimated_duration_minutes,
            "delivery_attempts": delivery.delivery_attempts or 0,
            "failed_delivery_reason": delivery.failed_delivery_reason,
            "notes": delivery.delivery_notes,
            "cash_collected": float(delivery.cash_collected) if delivery.cash_collected is not None else None,
            "order_total_amount": float(order.total_amount) if order and order.total_amount is not None else 0.0,
            "payment_method": (
                order.payment_method.value if order and getattr(order, "payment_method", None) else None
            ),
            "payment_status": (
                order.payment.status.value
                if order and getattr(order, "payment", None) and hasattr(order.payment.status, "value")
                else (str(order.payment.status) if order and getattr(order, "payment", None) else None)
            ),
            "amount_collected": (
                float(order.payment.amount_collected or 0) if order and getattr(order, "payment", None) else 0.0
            ),
            "outstanding_amount": (
                float(order.payment.outstanding_amount or 0) if order and getattr(order, "payment", None) else 0.0
            ),
            # What the driver is actually asked to collect — gross minus the
            # customer's own reserved prepayment. Same helper as the staff bot.
            "net_outstanding_amount": (
                float(net_open_receivable_amount(order.payment)) if order and getattr(order, "payment", None) else 0.0
            ),
            "items_summary": AdminDeliveryService._build_items_summary(order),
            "current_location": (
                {
                    "lat": delivery.current_location_lat,
                    "lng": delivery.current_location_lng,
                    "last_update": delivery.last_location_update.isoformat() if delivery.last_location_update else None,
                }
                if delivery.current_location_lat is not None and delivery.current_location_lng is not None
                else None
            ),
            "status_history": [
                {
                    "id": item.id,
                    "old_status": AdminDeliveryService._status_value(item.old_status),
                    "new_status": AdminDeliveryService._status_value(item.new_status),
                    "changed_at": item.changed_at.isoformat() if item.changed_at else None,
                    "notes": item.notes,
                    "reason": item.reason,
                    "changed_by": item.changed_by,
                    "changed_by_name": item.changed_by_user.full_name if item.changed_by_user else None,
                }
                for item in history
            ],
        }

    @staticmethod
    def _apply_status_update(
        *,
        delivery: Delivery,
        new_status: DeliveryStatus,
        actor_id: int,
        notes: Optional[str],
        fail_reason: Optional[str],
        cash_collected: Optional[Any],
        reason: Optional[str] = None,
        actor_role: Optional[str] = None,
        override_missing_units: bool = False,
    ) -> None:
        current_status = delivery.status
        if current_status not in AdminDeliveryService.ADMIN_ALLOWED_TRANSITIONS:
            raise ValidationError("Current delivery status is not supported")

        allowed_statuses = AdminDeliveryService.allowed_status_transitions(delivery)
        if new_status not in allowed_statuses:
            if new_status in AdminDeliveryService.ADMIN_ALLOWED_TRANSITIONS[current_status]:
                raise ValidationError("Assign a driver before updating this delivery status")
            allowed = ", ".join(status.value for status in allowed_statuses)
            raise ValidationError(
                f"Cannot transition delivery from {current_status.value} to {new_status.value}. "
                f"Allowed transitions: {allowed or 'none'}"
            )

        if new_status in {
            DeliveryStatus.PICKED_UP,
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.ARRIVED,
            DeliveryStatus.DELIVERED,
            DeliveryStatus.FAILED,
        }:
            metadata: Dict[str, Any] = {"notes": notes}
            if fail_reason:
                metadata["fail_reason"] = fail_reason
            if cash_collected is not None:
                metadata["cash_collected"] = cash_collected
            # A9: an admin move skips the free-full-bottle count, but the driver
            # must still be on a bottle trip.
            StaffService.update_delivery_status(
                delivery_id=delivery.id,
                new_status=new_status.value,
                staff_user_id=actor_id,
                metadata=metadata,
                enforce_bottle_capacity=False,
                actor_role=actor_role,
                override_missing_units=override_missing_units,
            )
            return

        # F6: a MOVE to returned names its reason. `update_delivery` calls this
        # only when the status changes, so "Edit notes" on a row that is already
        # returned never gets here and needs none. Checked before the first write
        # below, so a refusal leaves the row, its driver, its route slot and the
        # order as they were.
        if new_status in ADMIN_DELIVERY_REASON_REQUIRED_STATUSES:
            from business_app.services.order_service import OrderService

            reason = OrderService.require_admin_reason(reason)

        # The order dies: its Delivery (held since `update_delivery`'s entry), then its Order row with the Order rows
        # its credit may write, before this method's first write (`lock_for_dead_transition`, lock audit L2). The
        # driver's counters, the route row, the order and the credit are all written after them, as a Delivered of
        # the same customer writes them after its own Order rows.
        if new_status == DeliveryStatus.RETURNED and delivery.order_id is not None:
            from business_app.services.order_service import OrderService

            OrderService.lock_for_dead_transition(delivery.order_id)

        now = datetime.now(UTC)
        old_status = delivery.status
        previous_driver_id = delivery.delivery_person_id
        delivery.status = new_status
        delivery.updated_at = now

        # Moving a delivery back toward the pool (returned / scheduled / pending)
        # must release its driver, otherwise it becomes a stranded row: hidden
        # from the driver's active list (status filter) and from the pool
        # (unassigned filter). Mirrors StaffService.return_delivery_to_pool and
        # the assert_unassigned_for_pool_status invariant.
        if new_status in {DeliveryStatus.RETURNED, DeliveryStatus.SCHEDULED, DeliveryStatus.PENDING}:
            delivery.delivery_person_id = None

        # The driver's counters first: the sync takes his DeliveryPerson row (`StaffService.lock_driver_counter_rows`)
        # before the route row below, as a cancel does; a Delivered of his writes that row first and his route row
        # last, so the two queue on it (spec 2026-12-04 O9). THE lock order: the block above
        # `CashCollectionService.lock_order_rows`.
        if new_status == DeliveryStatus.RETURNED:
            AdminDeliveryService._release_driver_workload(delivery, driver_id=previous_driver_id)

        # Releasing the driver is only half of releasing the stop: the other
        # half is the planned sequence, which names the delivery by id and
        # notices nothing. Left behind, the delivery keeps a numbered slot on
        # the ex-driver's dispatch route and a vertex on their polyline —
        # doubly invisible for RETURNED, where the parent order also leaves
        # `ACTIVE_ORDER_STATUSES` and disappears from the order layer.
        #
        # The same call the assignment SSOTs make. This path writes
        # `delivery_person_id` directly rather than through them, so it needs
        # to be said here too.
        if previous_driver_id and delivery.delivery_person_id != previous_driver_id:
            from business_app.services.route_optimization_service import RouteOptimizationService

            RouteOptimizationService.drop_from_route(
                previous_driver_id,
                delivery.id,
                replan=RouteOptimizationService.exit_replan_trigger(new_status, by_driver=False),
                name_stop=True,
            )

        if new_status == DeliveryStatus.RETURNED:
            if delivery.order:
                order_pre_status = delivery.order.status
                delivery.order.status = OrderStatus.RETURNED
                delivery.order.updated_at = now

                # 🔴 THE ORDER JUST DIED, SO ITS MONEY MUST SETTLE HERE TOO.
                # This path writes `order.status` DIRECTLY rather than through
                # `OrderService.update_order_status`, because the order
                # transition table only permits RETURNED from OUT_FOR_DELIVERY
                # while a DELIVERY may be returned from SCHEDULED / PENDING /
                # ASSIGNED / PICKED_UP / IN_TRANSIT / ARRIVED — i.e. from orders
                # still CONFIRMED or PREPARING. Routing through
                # `update_order_status` would refuse most of this screen's own
                # workflow.
                #
                # What it must NOT do is re-implement the cascade. It used to
                # duplicate only the CASH half, so a customer who had paid by
                # Click and had their delivery marked RETURNED lost everything:
                # payment left COMPLETED with no credit event, marking codes
                # stranded RESERVED forever, and the fiscalization sweep still
                # free to file a tax receipt for a dead order. Since the admin
                # refund route was removed (owner's no-reversal rule), that state
                # had no in-app remedy at all.
                #
                # ONE expression, called from both places. It never commits, so
                # the `db.session.commit()` at the end of this method still owns
                # the boundary, and it is idempotent — which matters here,
                # because this path has no `_claim_status_transition` guard.
                from business_app.services.order_service import OrderService

                OrderService().settle_dead_order_side_effects(
                    delivery.order,
                    OrderStatus.RETURNED,
                    updated_by=actor_id,
                )

                # The direct write above skips `update_order_status`, and with it
                # the order's history row. Recorded here with the admin's reason
                # and NO note: the customer bot prints every history note on its
                # Track screen, and this delivery's notes are staff text (F6).
                # Not when the Orders page already returned the order and this is
                # the delivery catching up (spec §11): a second Returned row would
                # show twice on the Track screen and replace the closing reason.
                # The delivery's own history row below still keeps this reason.
                if order_pre_status != OrderStatus.RETURNED:
                    OrderService.record_status_history(
                        delivery.order.id,
                        order_pre_status,
                        OrderStatus.RETURNED,
                        actor_id,
                        None,
                        history_reason=reason,
                    )

        history = DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=old_status,
            new_status=new_status,
            changed_by=actor_id,
            changed_at=now,
            notes=notes or f"Updated via admin panel to {new_status.value}",
            # A return's reason is the admin's (F6). A move to failed records its
            # `fail_reason` through `StaffService.update_delivery_status` above.
            reason=reason if new_status in ADMIN_DELIVERY_REASON_REQUIRED_STATUSES else None,
        )
        db.session.add(history)
        db.session.commit()

    @staticmethod
    def _release_driver_workload(delivery: Delivery, *, driver_id: Optional[int] = None) -> None:
        # The caller may have already cleared delivery.delivery_person_id (when
        # returning the delivery toward the pool), so accept the previous driver
        # id explicitly and fall back to the live value otherwise.
        target = driver_id if driver_id is not None else delivery.delivery_person_id
        if not target:
            return
        StaffService.sync_active_delivery_counters([target])

    @staticmethod
    def _build_filtered_query(
        *,
        search: str,
        status: Optional[str],
        start_date: Optional[str],
        end_date: Optional[str],
    ):
        customer_user = aliased(User)
        driver_user = aliased(User)

        query = Delivery.query.join(Order, Delivery.order_id == Order.id)
        query = query.join(customer_user, Order.user_id == customer_user.id)
        query = query.outerjoin(UserAddress, Order.delivery_address_id == UserAddress.id)
        query = query.outerjoin(driver_user, Delivery.delivery_person_id == driver_user.id)

        if status:
            query = query.filter(Delivery.status == AdminDeliveryService._normalize_status(status))

        start_dt = AdminDeliveryService._parse_date_boundary(start_date, end_of_day=False)
        if start_dt:
            query = query.filter(Delivery.scheduled_date >= start_dt)

        end_dt = AdminDeliveryService._parse_date_boundary(end_date, end_of_day=True)
        if end_dt:
            query = query.filter(Delivery.scheduled_date <= end_dt)

        normalized_search = (search or "").strip()
        if normalized_search:
            term = f"%{normalized_search}%"
            query = query.filter(
                or_(
                    Delivery.tracking_number.ilike(term),
                    Order.order_number.ilike(term),
                    customer_user.first_name.ilike(term),
                    customer_user.last_name.ilike(term),
                    customer_user.phone.ilike(term),
                    driver_user.first_name.ilike(term),
                    driver_user.last_name.ilike(term),
                    driver_user.phone.ilike(term),
                    UserAddress.full_address.ilike(term),
                )
            )

        return query

    @staticmethod
    def _build_summary(query) -> Dict[str, Any]:
        total = query.count()
        grouped = query.with_entities(Delivery.status, func.count(Delivery.id)).group_by(Delivery.status).all()
        counts = {AdminDeliveryService._status_value(status): count for status, count in grouped}

        scheduled = counts.get(DeliveryStatus.SCHEDULED.value, 0)
        pending = counts.get(DeliveryStatus.PENDING.value, 0)
        active = sum(counts.get(status.value, 0) for status in ACTIVE_DELIVERY_STATUSES)
        delivered = counts.get(DeliveryStatus.DELIVERED.value, 0)
        failed = counts.get(DeliveryStatus.FAILED.value, 0)
        cancelled = counts.get(DeliveryStatus.CANCELLED.value, 0)
        returned = counts.get(DeliveryStatus.RETURNED.value, 0)
        terminal_total = delivered + failed + cancelled + returned

        # "Unassigned" means waiting in the pool for a driver: the claimable
        # statuses, not "anything driverless that is not finished". A held
        # `rescheduled` row is driverless too, but it waits for its day.
        unassigned_count = (
            query.filter(Delivery.delivery_person_id.is_(None))
            .filter(Delivery.status.in_(DELIVERY_POOL_UNASSIGNED_STATES))
            .count()
        )

        return {
            "total_deliveries": total,
            "scheduled_deliveries": scheduled,
            "pending_deliveries": pending,
            "assigned_deliveries": counts.get(DeliveryStatus.ASSIGNED.value, 0),
            "picked_up_deliveries": counts.get(DeliveryStatus.PICKED_UP.value, 0),
            "in_transit_deliveries": counts.get(DeliveryStatus.IN_TRANSIT.value, 0),
            "arrived_deliveries": counts.get(DeliveryStatus.ARRIVED.value, 0),
            "active_deliveries": active,
            "completed_deliveries": delivered,
            "failed_deliveries": failed,
            "cancelled_deliveries": cancelled,
            "returned_deliveries": returned,
            "rescheduled_deliveries": counts.get(DeliveryStatus.RESCHEDULED.value, 0),
            "unassigned_deliveries": unassigned_count,
            "completion_rate": round((delivered / terminal_total) * 100, 2) if terminal_total else 0.0,
            "status_breakdown": counts,
        }

    @staticmethod
    def _build_items_summary(order: Optional[Order]) -> str:
        """Compact one-line item summary for a delivery row.

        Delegates rather than re-deriving: the truncation and the "+N more"
        wording are the same rule the admin order serializer and the dispatch
        board render, and this used to be an independent copy of it that
        happened to agree on the format but not on the limit.
        """
        return format_order_items_summary(order)

    @staticmethod
    def _format_delivery_code(delivery_id: int) -> str:
        return f"DLV-{delivery_id:06d}"

    @staticmethod
    def _derive_priority(order: Optional[Order], delivery: Delivery) -> str:
        if order and getattr(order, "is_urgent", False):
            return "high"
        if delivery.delivery_attempts and delivery.delivery_attempts > 0:
            return "medium"
        if delivery.scheduled_date:
            now = datetime.now(UTC)
            # `scheduled_date` is `DateTime(timezone=True)`, but a value still
            # sitting in the identity map from an in-session write — or read
            # back from a backend that drops tzinfo — arrives naive, and
            # comparing it raises `TypeError: can't compare offset-naive and
            # offset-aware datetimes` from inside a serializer, turning an
            # ordinary admin status change into a 500. Assume UTC, which is
            # what every writer in this codebase stores.
            scheduled = delivery.scheduled_date
            if scheduled.tzinfo is None:
                scheduled = scheduled.replace(tzinfo=UTC)
            if scheduled <= now + timedelta(hours=2):
                return "medium"
        return "low"

    @staticmethod
    def _normalize_status(raw_status: str) -> DeliveryStatus:
        normalized = (raw_status or "").strip().lower()
        status = AdminDeliveryService.STATUS_ALIASES.get(normalized)
        if not status:
            valid_statuses = ", ".join(sorted(AdminDeliveryService.STATUS_ALIASES))
            raise ValidationError(f"Invalid delivery status. Valid values: {valid_statuses}")
        return status

    @staticmethod
    def _status_value(status: Optional[DeliveryStatus]) -> Optional[str]:
        if status is None:
            return None
        return status.value if hasattr(status, "value") else str(status)

    @staticmethod
    def _parse_date_boundary(value: Optional[str], *, end_of_day: bool) -> Optional[datetime]:
        if not value:
            return None

        try:
            if "T" in value:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            else:
                parsed = datetime.fromisoformat(value)
                if end_of_day:
                    parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
                else:
                    parsed = parsed.replace(hour=0, minute=0, second=0, microsecond=0)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed
        except ValueError as exc:
            field = "end_date" if end_of_day else "start_date"
            raise ValidationError(f"Invalid {field} format") from exc
