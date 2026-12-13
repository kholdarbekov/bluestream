"""Write model for admin route editing.

Owns sequencing and override bookkeeping ONLY. Every side effect with business
rules attached — giving a driver ownership of a delivery, taking it away —
delegates to the existing single sources of truth
(`DeliveryAssignmentService.assign_driver`, `StaffService.return_delivery_to_pool`)
so their invariants are enforced once, here as everywhere else.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from business_app import db
from business_app.models.delivery import Delivery, DeliveryRoute
from business_app.services.delivery_assignment_service import DeliveryAssignmentService
from business_app.services.route_optimization_service import RouteOptimizationService, RouteVersion
from business_app.services.staff_service import StaffService
from business_app.utils.bot_webhook import notify_route_updated
from business_app.utils.exceptions import NotFoundError, ValidationError
from shared.enums import AssignmentSource

logger = logging.getLogger(__name__)


class RouteStaleError(ValidationError):
    """The route moved under the admin while they were editing it.

    Carries the live delivery-id set so the caller can hand the UI something
    to reconcile against instead of a bare error.
    """

    def __init__(self, message: str, current_delivery_ids: List[int]):
        super().__init__(message, error_code="DISPATCH_ROUTE_STALE")
        self.current_delivery_ids = current_delivery_ids


class RouteEditService:
    """Admin-driven edits to a driver's planned stop sequence."""

    # ----- sequence ---------------------------------------------------------

    @classmethod
    def set_stop_order(
        cls,
        *,
        driver_id: int,
        ordered_delivery_ids: List[int],
        pinned: Optional[Dict[str, Any]],
        actor_id: int,
        expected_delivery_ids: List[int],
    ) -> DeliveryRoute:
        """Persist an admin-authored stop sequence and lock the route.

        `expected_delivery_ids` is what the admin's screen was showing. If the
        driver's live active set has moved on since, this raises rather than
        writing a sequence that could resurrect a completed stop. Checked twice:
        before the measurement, and again under the route row's lock just before
        the write (route audit B13), because a Delivered can commit while the
        provider measures.
        """
        service = RouteOptimizationService()
        active = service.active_deliveries(driver_id)
        live_ids = [d.id for d in active]
        live_set = set(live_ids)

        if set(expected_delivery_ids or []) != live_set:
            raise RouteStaleError("This route changed while you were editing it", current_delivery_ids=live_ids)
        if set(ordered_delivery_ids) != live_set:
            raise RouteStaleError(
                "The submitted sequence does not cover the driver's active deliveries",
                current_delivery_ids=live_ids,
            )
        if len(set(ordered_delivery_ids)) != len(ordered_delivery_ids):
            raise ValidationError(
                "The submitted sequence contains duplicate stops",
                error_code="DISPATCH_DUPLICATE_STOP",
            )

        route = service.current_route(driver_id)
        if route is None:
            raise NotFoundError("This driver has no route for today", error_code="DISPATCH_ROUTE_NOT_FOUND")

        # The stop the driver is already driving to stays first unless the admin
        # pinned another stop to slot 0 (owner decision D3, 2026-12-12): the
        # same rule a locked route follows after every trigger. The panel keeps
        # that row first; this covers a screen that was open before he set off.
        # A pin the admin left on that stop further down is released with it
        # (`admin_pins`), so it never reads later as an admin's slot-0 pin.
        committed = service.get_committed_stop(driver_id)
        committed_id = committed.id if committed is not None else None
        pins = service.admin_pins(pinned, ordered_delivery_ids, committed_id)
        ordered_delivery_ids = service.hoist_committed(ordered_delivery_ids, pins, committed_id)
        stale_seq = RouteVersion.of(route, live_set).stale_seq

        # Measured BEFORE the row is touched: once an attribute is dirty, any
        # query inside the measurement autoflushes the UPDATE and holds the
        # row lock across the provider call, blocking the driver's own
        # Delivered tap on this route for as long as the matrix takes.
        #
        # Measured from where the driver is NOW (`measure_sequence`), never
        # from the start of the last solve: that point is wherever the driver
        # was when the route was last optimised, possibly hours and many stops
        # ago. Best-effort: without a measurement the save still stands and
        # the previous figures are flagged stale; the UI reads
        # `extra_data.metrics_stale`.
        measurement = service.measure_sequence(driver_id, list(ordered_delivery_ids), active)

        # Then the row, locked and re-read, and what the save was based on as it
        # is now. The lock is held for this write only, never across the
        # provider call. Refused, as a stale screen is, when the stops changed,
        # when something flagged the figures stale meanwhile (an address or pin
        # change: the measurement drove to the old door), or when the driver set
        # off to another stop (D3 would lead with that one).
        route = service.current_route(driver_id, lock=True)
        if route is None:
            db.session.rollback()
            raise NotFoundError("This driver has no route for today", error_code="DISPATCH_ROUTE_NOT_FOUND")
        live_now = service.active_delivery_ids(driver_id)
        committed_now = service.get_committed_stop(driver_id)
        if (
            live_now != live_set
            or RouteVersion.of(route, live_now).stale_seq != stale_seq
            or (committed_now.id if committed_now is not None else None) != committed_id
        ):
            db.session.rollback()
            raise RouteStaleError("This route changed while you were editing it", current_delivery_ids=sorted(live_now))

        changed = list(route.optimized_order or []) != list(ordered_delivery_ids)
        route.optimized_order = list(ordered_delivery_ids)
        route.pinned_stops = service.clamp_pins(pins, ordered_delivery_ids)
        route.manual_override = True
        route.overridden_by = actor_id
        route.overridden_at = datetime.now(timezone.utc)
        service.apply_measurement(route, measurement)
        db.session.commit()

        logger.info(
            "dispatch_route_reordered driver=%s route=%s actor=%s n=%d pins=%d changed=%s",
            driver_id,
            route.id,
            actor_id,
            len(ordered_delivery_ids),
            len(route.pinned_stops or {}),
            changed,
        )

        # A save that changed nothing must not ping the driver. Dispatch saves
        # while planning; a no-op ping trains drivers to ignore the real ones.
        if changed:
            cls.refresh_route_card(driver_id)
        return route

    @classmethod
    def reoptimize(cls, *, driver_id: int, actor_id: int) -> Optional[DeliveryRoute]:
        """Drop the manual lock and re-solve from scratch ("Reset to optimal")."""
        route = RouteOptimizationService().optimize_for_driver(
            driver_id, trigger="admin_dispatch_reset", respect_override=False
        )
        logger.info(
            "dispatch_route_reset driver=%s actor=%s route=%s",
            driver_id,
            actor_id,
            route.id if route else None,
        )
        # `optimize_for_driver` computed and persisted the real materiality
        # verdict on `route.extra_data['materiality']` — pass it through
        # instead of letting `refresh_route_card` fabricate one. `route`
        # is None only when the re-solve found nothing to optimize (no
        # active deliveries / no driver location); there is genuinely no
        # verdict to report in that case.
        materiality = (route.extra_data or {}).get("materiality") if route is not None else None
        cls.refresh_route_card(driver_id, materiality=materiality)
        return route

    # ----- driver push ------------------------------------------------------

    @staticmethod
    def refresh_route_card(
        driver_id: int,
        *,
        delivery_id: Optional[int] = None,
        materiality: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Redraw the driver's route card. THE route push every synchronous caller goes through.

        Best-effort: a webhook failure must not roll back a persisted edit.
        Silent, like every route push: the driver's card redraws without a sound.

        `delivery_id`: the stop that just left THIS driver's route (a dispatch
        move, a pool return, an admin reassign, a reschedule), passed for the
        losing driver only. The bot then treats it as an order cancel's push
        (owner, 2026-10-22): a screen of that stop gives way to the card and
        its at-door flow is cleared. Without it a borrowed card blocks the
        push, and the driver who lost the stop would keep its live buttons
        with nothing telling him, since no message names the stop any more
        (owner, 2026-12-11). Omitted for the gaining driver and every other push.

        `materiality` defaults to None (no verdict): callers that never
        re-solved the route (a hand-authored sequence save, a stop move, a
        pool return, an admin assign) have no materiality to report, and `notify_route_updated`
        omits those keys entirely rather than fabricating False for them.
        """
        extra: Dict[str, Any] = {}
        if delivery_id is not None:
            extra["delivery_id"] = delivery_id
        if materiality is not None:
            extra["materiality"] = materiality
        try:
            notify_route_updated(driver_id, **extra)
        except Exception as exc:  # noqa: BLE001
            logger.warning("route-updated push failed driver=%s: %s", driver_id, exc)

    # ----- assignment -------------------------------------------------------

    @classmethod
    def move_stop(
        cls,
        *,
        delivery_id: int,
        to_driver_id: int,
        actor_id: int,
        position: Optional[int] = None,
    ) -> Delivery:
        """Hand a stop to another driver.

        Delegates ownership to `DeliveryAssignmentService.assign_driver`, which
        may legitimately REFUSE (COD-blocked driver, non-claimable status). That
        exception propagates untouched: the caller shows the real reason and the
        route is left exactly as it was.
        """
        delivery = Delivery.query.get(delivery_id)
        if delivery is None:
            raise NotFoundError("Delivery not found", error_code="STAFF_DELIVERY_NOT_FOUND")

        from_driver_id = delivery.delivery_person_id
        if from_driver_id == to_driver_id:
            raise ValidationError("This stop is already on that driver's route", error_code="DISPATCH_SAME_DRIVER")

        DeliveryAssignmentService.assign_driver(
            delivery_id,
            driver_user_id=to_driver_id,
            actor_id=actor_id,
            source=AssignmentSource.ADMIN_DISPATCH,
            note=f"Moved via dispatch map by admin {actor_id}",
            allow_in_progress=True,
            # The slot the dispatcher dropped the stop at, written in the same
            # transaction as the ownership change; without one the stop joins
            # unsequenced and the re-plan `assign_driver` queues places it.
            route_position=position,
        )

        logger.info(
            "dispatch_stop_moved delivery=%s from=%s to=%s actor=%s position=%s",
            delivery_id,
            from_driver_id,
            to_driver_id,
            actor_id,
            position,
        )

        # Neither driver gets a message (owner, 2026-12-11): both route cards redraw silently.
        # The losing driver's push names the stop, so a screen of it he has open gives way.
        if from_driver_id is not None:
            cls.refresh_route_card(from_driver_id, delivery_id=delivery_id)
        cls.refresh_route_card(to_driver_id)
        return delivery

    @classmethod
    def return_stop_to_pool(
        cls,
        *,
        delivery_id: int,
        actor_id: int,
        reason: Optional[str] = None,
    ) -> Delivery:
        """Take a stop off a driver and put it back in the unassigned pool."""
        delivery = Delivery.query.get(delivery_id)
        if delivery is None:
            raise NotFoundError("Delivery not found", error_code="STAFF_DELIVERY_NOT_FOUND")

        from_driver_id = delivery.delivery_person_id

        delivery = StaffService.return_delivery_to_pool(
            delivery_id,
            actor_id,
            reason=reason,
            notes="Returned to pool from the dispatch map",
        )

        # `return_delivery_to_pool` takes the stop off the driver's sequence as
        # part of the same transaction that clears the owner, so this path is
        # left with the one thing it uniquely owns: redrawing the driver's route
        # card, silently. No message names the order that left (owner, 2026-12-11), so
        # the push names the stop instead: a screen of it the driver has open gives way.
        if from_driver_id is not None:
            cls.refresh_route_card(from_driver_id, delivery_id=delivery_id)

        logger.info(
            "dispatch_stop_pooled delivery=%s from=%s actor=%s reason=%s",
            delivery_id,
            from_driver_id,
            actor_id,
            reason,
        )
        return delivery
