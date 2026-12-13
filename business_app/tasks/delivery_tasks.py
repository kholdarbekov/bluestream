"""
Delivery-related Celery tasks for the Water Business Platform
This file should be placed in business_app/tasks/delivery_tasks.py
"""

from celery import shared_task
from celery.exceptions import MaxRetriesExceededError, Retry, SoftTimeLimitExceeded
from celery.utils.log import get_task_logger
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService, TripUnits
from business_app.services.delivery_service import DeliveryService
from business_app.services.notification_service import NotificationService
from business_app.tasks.secret_arguments import personal, secret_arguments
from shared.enums import DeliveryStatus, UserRole, OrderStatus
from business_app import db
from business_app.utils.exceptions import ConflictError, ValidationError
from business_app.utils.state_validators import DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES
from business_app.utils.route_replan_turn import replan_turn
from business_app.utils.task_retry import retries_exhausted

logger = get_task_logger(__name__)

# The refusals `assign_delivery_driver(require_session=True)` raises when the filter's view of a driver's bottles went
# stale between the read and the locked write. Same answer as the filter's own: nobody can carry this order now.
_BOTTLE_REFUSAL_CODES = frozenset({"BOTTLE_SESSION_REQUIRED", "BOTTLE_SESSION_CAPACITY_EXCEEDED"})
NO_DRIVER_WITH_ENOUGH_BOTTLES = "no_driver_with_enough_bottles"


def _trip_units(order) -> Optional[TripUnits]:
    """What the order puts on the truck (18.9 L bottles and counted units), or None for an order that puts nothing."""
    if order is None:
        return None
    units = BottleTrackingService.trip_units_for_order(order)
    return units if units.any else None


def _can_carry(driver_user_id: int, trip_units: TripUnits, bottle_service: BottleTrackingService) -> bool:
    """Whether the driver's crew has every line of `trip_units` free. No effective trip means no: both auto-assign and
    the bot's accept require one. Never called for an order that puts nothing on the truck."""
    session = bottle_service.get_effective_session(driver_user_id)
    return session is not None and not bottle_service.trip_shortfall(session, trip_units)


def carry_refusal(driver_user_id: int, order, bottle_service: BottleTrackingService) -> Optional[Dict[str, Any]]:
    """Why the driver cannot carry the order, or None when he can (`can_carry`): `{"trip": <trip units>}` when his crew
    cannot carry the trip lines, else `{"van_shortfall": [...]}` when his van lacks free units of an accessory line."""
    from business_app.services.van_stock_service import VanStockService

    trip_units = _trip_units(order)
    if trip_units is not None and not _can_carry(driver_user_id, trip_units, bottle_service):
        return {"trip": trip_units}
    van_shortfall = VanStockService.van_shortfall(driver_user_id, order)
    return {"van_shortfall": van_shortfall} if van_shortfall else None


def can_carry(driver_user_id: int, order, bottle_service: BottleTrackingService) -> bool:
    """THE question auto-assign and the pool-insertion suggestion ask of a driver, for every order (spec 2026-11-18
    §6.14): the trip side (`_can_carry`; yes when the order puts nothing on the truck) and the van side (his van's free
    units cover every accessory line: an empty `VanStockService.van_shortfall`). Nothing else in those tasks decides
    it; `carry_refusal` says which side refused. The bot's accept is never refused for the van side: a short van only
    shows on his card (`van_shortfall`)."""
    return carry_refusal(driver_user_id, order, bottle_service) is None


@shared_task(bind=True, max_retries=3, default_retry_delay=300, time_limit=600, soft_time_limit=540)
def auto_assign_delivery_task(self, delivery_id: int):
    """Automatically assign delivery to available driver"""
    try:
        logger.info(f"Auto-assigning delivery {delivery_id}")

        # Lock delivery row to prevent concurrent assignment
        delivery = Delivery.query.with_for_update().get(delivery_id)
        if not delivery:
            logger.error(f"Delivery {delivery_id} not found")
            return {"success": False, "error": "Delivery not found"}

        # Check if delivery is still pending
        if delivery.status != DeliveryStatus.SCHEDULED:
            logger.info(f"Delivery {delivery_id} is no longer scheduled")
            return {"success": False, "error": "Delivery no longer scheduled"}

        # Find available drivers via the DeliveryPerson profile (matches the
        # pattern used by `evaluate_pool_insertion_suggestions_task`).
        candidate_drivers = DeliveryPerson.query.filter(
            DeliveryPerson.is_active.is_(True),
            DeliveryPerson.is_available.is_(True),
        ).all()
        available_drivers = [d for d in candidate_drivers if d.is_working_now]

        delivery_service = DeliveryService()

        # Find best driver based on proximity and availability
        best_driver = None
        min_distance = float("inf")

        import random
        from business_app.services.driver_reconciliation_service import DriverReconciliationService
        from shared.enums import PaymentMethod

        order = delivery.order
        order_pm = order.payment_method if order else None
        is_cash = order_pm == PaymentMethod.CASH or getattr(order_pm, "value", None) == "cash"
        recon = DriverReconciliationService() if is_cash else None

        # Every order needs a driver who can carry it (`can_carry`): a crew with every trip line free (spec A8) and a
        # van whose free units cover every accessory line (spec 2026-11-18 §6.14). Only an order that puts anything on
        # the trip requires a trip at assignment.
        trip_units = _trip_units(order)
        bottle_service = BottleTrackingService()
        cannot_carry: Dict[int, Dict[str, Any]] = {}  # driver user id -> why (`carry_refusal`, the `can_carry` rule)

        for driver in available_drivers:
            if is_cash and recon.is_driver_blocked_from_cod(driver.user_id):
                continue
            refusal = carry_refusal(driver.user_id, order, bottle_service)
            if refusal is not None:
                cannot_carry[driver.user_id] = refusal
                continue
            if delivery_service._is_driver_available(driver.user_id):
                # TODO: Replace with real GPS-based distance calculation when driver location tracking is implemented
                distance = random.uniform(1.0, 10.0)

                if distance < min_distance:
                    min_distance = distance
                    best_driver = driver

        if best_driver:
            # Assign delivery (assign_delivery_driver expects the User id). A bottle order is re-judged under the
            # locks: a stop taken or a session closed since the read above refuses here, and that is a shortfall.
            try:
                delivery_service.assign_delivery_driver(
                    delivery_id, best_driver.user_id, require_session=trip_units is not None
                )
            except ValidationError as exc:
                if exc.error_code not in _BOTTLE_REFUSAL_CODES:
                    raise
                logger.warning(
                    "Delivery %s: driver %s was refused at assignment (%s)",
                    delivery_id,
                    best_driver.user_id,
                    exc.error_code,
                )
                return {"success": False, "delivery_id": delivery_id, "error": NO_DRIVER_WITH_ENOUGH_BOTTLES}

            logger.info(f"Delivery {delivery_id} auto-assigned to driver {best_driver.user_id}")
            return {
                "success": True,
                "delivery_id": delivery_id,
                "driver_id": best_driver.user_id,
                "driver_name": best_driver.full_name,
            }
        elif cannot_carry:
            # Drivers are on shift but none can carry every line of the order (`can_carry`: the trip or the van).
            # Retrying changes nothing: the pool is re-offered (`reoffer_pool_deliveries_task`) the moment a session
            # opens, a co-driver joins or full bottles arrive, and a driver may still accept it from the pool.
            logger.warning("No driver can carry every line of delivery %s: %s", delivery_id, cannot_carry)
            return {"success": False, "delivery_id": delivery_id, "error": NO_DRIVER_WITH_ENOUGH_BOTTLES}
        else:
            logger.warning(f"No available drivers found for delivery {delivery_id}")
            # End this run's transaction before asking for the retry: it releases the row lock taken above. Under eager
            # Celery (dev) the retry runs at once, inline, on a new connection that asks for the same lock, and it
            # waited on this run until the hard time limit. This path wrote nothing.
            db.session.rollback()
            # Retry after 15 minutes
            try:
                raise self.retry(countdown=900)
            except MaxRetriesExceededError:
                logger.warning(
                    f"No available drivers for delivery {delivery_id}: "
                    "giving up after max retries, periodic re-enqueue will retry later"
                )
                return {"success": False, "error": "no_available_drivers_max_retries"}

    except Retry:
        # Retry scheduling is control flow, not a failure — let Celery handle it.
        raise
    except Exception as exc:
        logger.error(f"Auto-assignment failed for delivery {delivery_id}: {exc}")
        # Release the row lock before the retry, as on the no-driver path. Only what this run had not committed is
        # dropped: an assignment `assign_delivery_driver` already committed stays.
        db.session.rollback()
        if not retries_exhausted(self):
            raise self.retry(exc=exc)
        logger.error(f"Auto-assignment for delivery {delivery_id} exhausted retries; failing with the original error")
        # Surface the real cause instead of a MaxRetriesExceededError wrapper.
        raise exc


@shared_task(bind=True, max_retries=3, time_limit=600, soft_time_limit=540)
def generate_driver_performance_report(self, driver_id: int, start_date: str, end_date: str):
    """Generate performance report for a specific driver"""
    try:
        logger.info(f"Generating performance report for driver {driver_id}")

        start_dt = datetime.fromisoformat(start_date)
        end_dt = datetime.fromisoformat(end_date)

        # Get driver's deliveries. A cancelled delivery is not one of the driver's.
        deliveries = Delivery.query.filter(
            Delivery.delivery_person_id == driver_id,
            Delivery.created_at.between(start_dt, end_dt),
            Delivery.status.notin_(DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES),
        ).all()

        if not deliveries:
            return {"success": False, "error": "No deliveries found for this period"}

        # Calculate metrics via the shared helper (also used by
        # AnalyticsService._get_driver_performance_metrics for fleet-wide
        # aggregation) so both stay consistent.
        metrics = DeliveryService.compute_driver_metrics(deliveries)

        report = {
            "driver_id": driver_id,
            "period": {"start_date": start_date, "end_date": end_date},
            "metrics": metrics,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

        # Send report to driver and management
        driver = User.query.get(driver_id)
        if driver:
            notification_service = NotificationService()
            notification_service.send_notification(
                driver_id,
                "performance_report",
                template_data={
                    "report_period": f"{start_date} to {end_date}",
                    "total_deliveries": metrics["total_deliveries"],
                    "success_rate": report["metrics"]["success_rate"],
                    "avg_rating": report["metrics"]["average_rating"],
                },
            )

        logger.info(f"Performance report generated for driver {driver_id}")
        return report

    except Exception as exc:
        logger.error(f"Failed to generate driver performance report: {exc}")
        raise self.retry(exc=exc)


@shared_task(time_limit=600, soft_time_limit=540)
def monitor_delivery_delays():
    """Monitor deliveries for delays and send alerts"""
    try:
        logger.info("Monitoring delivery delays")

        # Get deliveries that are overdue
        now = datetime.now(timezone.utc)
        overdue_deliveries = Delivery.query.filter(
            Delivery.estimated_delivery_time < now,
            Delivery.status.in_([DeliveryStatus.ASSIGNED, DeliveryStatus.IN_TRANSIT, DeliveryStatus.PICKED_UP]),
        ).all()

        notification_service = NotificationService()
        alerts_sent = 0

        for delivery in overdue_deliveries:
            try:
                delay_minutes = (now - delivery.estimated_delivery_time).total_seconds() / 60

                # Send alert to management for significant delays (>12 hours)
                if delay_minutes > 12 * 60:
                    # Send alert to operations team
                    admin_users = User.query.filter(User.role.in_([UserRole.ADMIN, UserRole.MANAGER])).all()

                    for admin in admin_users:
                        notification_service.send_notification(
                            admin.id,
                            "delivery_delay_alert",
                            template_data={
                                "delivery_id": delivery.id,
                                "order_number": delivery.order.order_number,
                                "delay_minutes": int(delay_minutes),
                                "driver_name": (
                                    f"{delivery.delivery_person.first_name} {delivery.delivery_person.last_name}"
                                    if delivery.delivery_person
                                    else "Unassigned"
                                ),
                                "customer_phone": delivery.order.user.phone,
                            },
                        )

                    alerts_sent += 1

            except Exception as e:
                logger.error(f"Failed to send delay alert for delivery {delivery.id}: {e}")
                continue

        logger.info(f"Sent {alerts_sent} delivery delay alerts")
        return {"alerts_sent": alerts_sent, "overdue_deliveries": len(overdue_deliveries)}

    except Exception as e:
        logger.error(f"Failed to monitor delivery delays: {e}")
        return {"error": str(e)}


def _push_route_updated(driver_id, trigger, event_id, *, materiality=None, delivery_id=None):
    """One silent route-card push for `optimize_driver_route_task`. Best-effort."""
    from business_app.utils.bot_webhook import notify_route_updated

    named = {"delivery_id": delivery_id} if delivery_id is not None else {}
    try:
        notify_route_updated(
            driver_id, sound=False, materiality=materiality, trigger=trigger, event_id=event_id, **named
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("route_updated webhook push failed driver=%s: %s", driver_id, exc)


@shared_task(bind=True, max_retries=3, default_retry_delay=30, time_limit=300, soft_time_limit=270)
def optimize_driver_route_task(self, driver_id: int, trigger: str = "auto", left_delivery_ids=None):
    """Recompute the optimal delivery sequence for a driver.

    Persists the result to `DeliveryRoute.optimized_order` and pushes a
    "/internal/route-updated" webhook to the staff bot so any open menu
    refreshes. `trigger` is a human-readable label ("accept", "manual",
    "cancel", "pool_insert") for log/observability.

    `left_delivery_ids`: stops someone other than the driver took off his
    route (`route_replan_dispatch`). The push names each, so a screen of that
    stop gives way, and it goes out even when nothing could be re-planned.

    One driver's re-plans take turns (`business_app/utils/route_replan_turn.py`):
    while another run holds the turn this request is parked for it and the
    task returns `coalesced`; the run holding it re-plans once for every
    request parked so far.
    """
    from business_app import redis_client

    from business_app.services.route_optimization_service import EXPLICIT_REQUEST_TRIGGERS

    with replan_turn(
        redis_client,
        driver_id,
        trigger,
        left_delivery_ids,
        publish_drain=_publish_drain_replan,
        explicit_triggers=EXPLICIT_REQUEST_TRIGGERS,
    ) as run:
        if run is None:
            return {"optimized": False, "reason": "coalesced", "driver_id": driver_id, "trigger": trigger}
        try:
            return _optimize_driver_route(self, driver_id, run.trigger, run.left)
        except SoftTimeLimitExceeded:
            # Soft limit hit: abort gracefully so the hard limit never SIGKILLs the
            # worker mid-commit. A blind retry would just re-run the same slow I/O.
            run.failed()
            db.session.rollback()
            logger.warning("Route optimization for driver %s exceeded soft time limit; skipping", driver_id)
            return {"optimized": False, "reason": "time_budget_exceeded"}
        except Retry:
            # `self.retry` scheduled a re-run: it takes this request again, with
            # everything parked since.
            run.failed(retrying=True)
            raise
        except BaseException:
            run.failed()  # retries spent, or a crash: this request is dropped
            raise


def _publish_drain_replan(driver_id: int, trigger: str, countdown: int = 0) -> None:
    """The extra re-plan `replan_turn` publishes for requests parked during a run."""
    if countdown:
        optimize_driver_route_task.apply_async((driver_id, trigger), countdown=countdown)
    else:
        optimize_driver_route_task.delay(driver_id, trigger)


def _optimize_driver_route(task, driver_id: int, trigger: str, left_delivery_ids) -> Dict[str, Any]:
    """The re-plan itself, run while this task holds the driver's turn."""
    try:
        from business_app.services.route_optimization_service import RouteOptimizationService

        service = RouteOptimizationService()
        route = service.optimize_for_driver(driver_id, trigger=trigger)

        if route is None:
            for left_id in left_delivery_ids or []:
                _push_route_updated(
                    driver_id, trigger, f"route_updated:{task.request.id}:{left_id}", delivery_id=left_id
                )
            # `last_skip_reason` is set only for the debounced-location_update
            # path (route-UX plan §4.5) and a re-plan that gave up because the
            # route kept moving under it; every other None cause (no active
            # deliveries, no shared location) keeps the pre-existing generic
            # label. Distinguishing them lets those rates be counted from task
            # results instead of only from service logs.
            # getattr, not a direct attribute access: some tests substitute a
            # minimal service stub that only implements optimize_for_driver.
            skip_reason = getattr(service, "last_skip_reason", None)
            return {"optimized": False, "reason": skip_reason or "no_active_deliveries"}

        # Every route push is silent (owner, 2026-12-11): the card redraws
        # without a sound, whatever changed. The materiality verdict still
        # travels in the payload and the task result, for logs.
        materiality = (route.extra_data or {}).get("materiality") or {}
        # Stable across a `self.retry()` re-run (Celery keeps the same task id
        # across retries of one dispatch), so a retried push dedups against
        # the original on the bot side instead of minting a fresh event_id and
        # double-sending (Task 8 review fix 1). Mirrors `staff_tasks.py`'s
        # `f"...:{self.request.id}"`.
        if left_delivery_ids:
            for left_id in left_delivery_ids:
                _push_route_updated(
                    driver_id,
                    trigger,
                    f"route_updated:{task.request.id}:{left_id}",
                    materiality=materiality,
                    delivery_id=left_id,
                )
        else:
            _push_route_updated(driver_id, trigger, f"route_updated:{task.request.id}", materiality=materiality)

        return {
            "optimized": True,
            "driver_id": driver_id,
            "trigger": trigger,
            "sounded": False,
            "delivery_count": len(route.optimized_order or []),
            "total_distance_km": route.total_distance_km,
            # TRAVEL + a flat per-stop service-time allowance, not travel
            # alone (route_optimization_service.py::_sum_route_metrics, spec
            # 8.4 — final review round, I5). No consumer of this task result
            # renders it to a user today (every caller uses `.delay()` and
            # discards the return value; only tests and Flower's task-result
            # view read it), so the number itself is left as-is — this note
            # exists so it isn't mistaken for pure drive time by whoever
            # looks at it next.
            "estimated_duration_minutes": route.estimated_duration_minutes,
            "matrix_source": (route.extra_data or {}).get("matrix_source"),
        }

    except SoftTimeLimitExceeded:
        raise  # handled by the task, which holds the turn
    except Exception as exc:
        db.session.rollback()
        logger.error(f"Route optimization failed for driver {driver_id}: {exc}")
        raise task.retry(exc=exc)


@shared_task(bind=True, time_limit=60, soft_time_limit=50)
def refresh_driver_route_card_task(self, driver_id: int, delivery_id: int):
    """Refresh, silently, the pinned route card of a driver whose stop `delivery_id` was cancelled.

    Owner, 2026-10-22: no sound and no alert when an order is cancelled. Published after the
    cancel commits (`business_app/utils/route_card_refresh_dispatch.py`). It re-solves nothing:
    the cascade already dropped the stop from the route, and the card reads `/delivery/active`,
    which leaves cancelled deliveries out. Not `optimize_driver_route_task`: nothing needs
    re-solving, and that task pushes nothing once the last stop is gone.

    It does re-MEASURE the stops that are left, in their order (`remeasure_current_route`): the
    drop flagged the route's figures stale, so the dispatch panel shows its km/min totals and legs
    as approximate until a measurement lands, and nothing else would correct them before the
    driver's next tap. The card's "finish ~HH:MM" does not depend on it: it is the ETA engine's
    (`eta_plan.published`, owner decision D13). Best-effort: a failed measurement must not cost
    the driver the redraw.

    The push names the cancelled stop, so the bot can take back a borrowed screen showing it.
    Best-effort, like every route push: `notify_route_updated` never raises, and answers False
    when the driver has no Telegram link or the bot is unreachable. The event id is the task id,
    stable across a redelivery.
    """
    from business_app.services.route_optimization_service import ORDER_CANCELLED_TRIGGER, RouteOptimizationService
    from business_app.utils.bot_webhook import notify_route_updated

    try:
        RouteOptimizationService().remeasure_current_route(driver_id)
    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        logger.warning("route re-measure after cancel failed driver=%s: %s", driver_id, exc)

    return notify_route_updated(
        driver_id,
        sound=False,
        trigger=ORDER_CANCELLED_TRIGGER,
        event_id=f"route_updated:{self.request.id}",
        delivery_id=delivery_id,
    )


@shared_task(bind=True, max_retries=3, default_retry_delay=30, time_limit=60, soft_time_limit=50)
def evaluate_pool_insertion_suggestions_task(self, delivery_id: int):
    """Diversion evaluator + single broadcast fan-out for a new pool delivery.

    For each active driver WITH a committed stop, computes the §7 diversion
    gain; if the best gain clears ROUTE_DIVERSION_MIN_GAIN_MINUTES, that ONE
    driver gets the targeted offer. It then ALWAYS enqueues the new-order
    broadcast, excluding the diverted driver — so nobody ever receives two
    Accept buttons for the same order (§10 duplicate-message bug). Diversion
    failures degrade to a full broadcast, never to silence. A delivery that
    is no longer claimable when this RUNS (taken, or moved to a later day
    since it was queued) gets neither.
    """
    try:
        from flask import current_app
        from business_app.models.delivery import DeliveryPerson
        from business_app.services.route_optimization_service import RouteOptimizationService
        from business_app.services.staff_service import StaffService
        from business_app.utils.bot_webhook import notify_pool_insertion_suggestion
        from business_app.tasks.staff_tasks import notify_staff_new_order

        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            return {"suggested": False, "reason": "delivery_not_found"}
        if delivery.delivery_person_id is not None:
            return {"suggested": False, "reason": "already_assigned"}
        # Queued post-commit as the delivery landed in the pool, and an admin
        # can move the order to a later day before this runs. A RESCHEDULED row
        # is driverless but not claimable (R3). This task is the single
        # broadcast fan-out, so stopping here stops the offer AND the broadcast.
        if not StaffService.is_delivery_claimable(delivery):
            return {"suggested": False, "reason": "not_claimable"}

        best: Dict[str, Any] = {}
        try:
            min_gain = float(current_app.config.get("ROUTE_DIVERSION_MIN_GAIN_MINUTES", 8.0))
            # Candidate drivers: active + available + currently working hours
            # + not muted + account active -- the SAME filter set the
            # broadcast applies (staff_tasks.py's notify_staff_new_order),
            # so a muted/deactivated driver can't receive the targeted push
            # either (review fix 6: this is now the only targeted push).
            candidates = (
                DeliveryPerson.query.join(User, User.id == DeliveryPerson.user_id)
                .filter(
                    DeliveryPerson.is_active.is_(True),
                    DeliveryPerson.is_available.is_(True),
                    DeliveryPerson.notifications_muted.is_(False),
                    User.status == "active",
                )
                .all()
            )
            candidates = [c for c in candidates if c.is_working_now]
            # The same question auto-assign asks (`can_carry`): a driver whose crew cannot carry the trip lines could
            # not accept it either, and one whose van lacks the order's accessories is not offered it.
            bottle_service = BottleTrackingService()
            candidates = [c for c in candidates if can_carry(c.user_id, delivery.order, bottle_service)]
            service = RouteOptimizationService()
            for cand in candidates:
                gain_info = service.compute_diversion_gain(cand.user_id, delivery_id)
                if gain_info is None or gain_info["gain_minutes"] < min_gain:
                    continue
                if not best or gain_info["gain_minutes"] > best["gain_minutes"]:
                    best = {"driver_id": cand.user_id, **gain_info}
        except Exception as exc:  # noqa: BLE001 — degrade to full broadcast
            logger.error("diversion eval failed for delivery %s: %s", delivery_id, exc)
            best = {}

        # Only exclude the driver from the broadcast once the targeted push
        # actually reached them (review fix 1): `_send_staff_bot_webhook`
        # never raises, it returns False on a non-2xx/rate-limit/connection
        # failure, so blindly excluding on `best` alone could leave the
        # single best-fit driver with NEITHER message.
        diverted_driver_id = None
        try:
            if best:
                order_no = delivery.order.order_number if delivery.order else str(delivery.order_id)
                sent = False
                try:
                    sent = notify_pool_insertion_suggestion(
                        driver_id=best["driver_id"],
                        delivery_id=delivery_id,
                        order_no=order_no,
                        detour_km=0.0,
                        detour_minutes=round(best["gain_minutes"]),
                        gain_minutes=round(best["gain_minutes"], 1),
                        committed_order_number=best["committed_order_number"],
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("diversion offer webhook push failed: %s", exc)
                if sent:
                    diverted_driver_id = best["driver_id"]
                    logger.info(
                        "diversion_offered delivery=%s driver=%s gain_min=%.1f vs=%s",
                        delivery_id,
                        best["driver_id"],
                        best["gain_minutes"],
                        best["committed_order_number"],
                    )
                else:
                    logger.warning(
                        "diversion offer not delivered delivery=%s driver=%s -- " "falling back to full broadcast",
                        delivery_id,
                        best["driver_id"],
                    )
        finally:
            # ALWAYS hand off to the broadcast (review fix 4): the eval loop
            # above makes one real matrix call per candidate driver inside a
            # 50s soft time limit, so a worker kill or any unexpected
            # exception in the offer-push block must never strand this
            # enqueue -- a pool order must never go undiscoverable. The
            # diverted driver is excluded only when they actually received
            # the targeted offer, so exactly one message per driver carries
            # an Accept button.
            try:
                notify_staff_new_order.delay(delivery.order_id, exclude_driver_user_id=diverted_driver_id)
            except Exception as exc:  # noqa: BLE001
                logger.error("new-order broadcast enqueue failed for order %s: %s", delivery.order_id, exc)

        if best:
            return {"suggested": True, **best}
        return {"suggested": False, "reason": "no_diversion_gain"}

    except Exception as exc:
        logger.error(f"Pool insertion eval failed for delivery {delivery_id}: {exc}")
        raise self.retry(exc=exc)


@shared_task(time_limit=600, soft_time_limit=540)
def optimize_daily_delivery_routes():
    """Optimize delivery routes for all drivers daily"""
    try:
        logger.info("Optimizing daily delivery routes")

        # Every driver with work to sequence, PLUS every driver holding a route
        # row for today.
        #
        # The second half is not redundant. Starting from the deliveries alone
        # meant the sweep could only ever find drivers who still had some — so
        # the one driver guaranteed to need repair, the one whose stops were
        # all reassigned away and whose stored sequence therefore describes
        # nobody's work, was precisely the one it could never reach. Their
        # phantom route survived every nightly run.
        #
        # `ACTIVE_DELIVERY_STATUSES` rather than a hand-listed trio: ARRIVED is
        # an active status everywhere else in the routing code and was missing
        # here, so a driver whose last remaining stop was ARRIVED got skipped too.
        from business_app.models.delivery import DeliveryRoute
        from business_app.services.route_optimization_service import (
            ACTIVE_DELIVERY_STATUSES,
            _driver_day_start_utc,
        )

        with_active_work = (
            db.session.query(Delivery.delivery_person_id)
            .filter(
                Delivery.status.in_(ACTIVE_DELIVERY_STATUSES),
                Delivery.delivery_person_id.isnot(None),
            )
            .distinct()
        )
        with_todays_route = (
            db.session.query(DeliveryRoute.delivery_person_id)
            .filter(DeliveryRoute.route_date >= _driver_day_start_utc())
            .distinct()
        )
        # Deduplicated in Python, not by SQL UNION: the two queries are already
        # cheap and indexed, and a stable, sorted order keeps the task log
        # readable and the enqueue order deterministic.
        active_drivers = sorted(
            {driver_id for (driver_id,) in with_active_work.all()}
            | {driver_id for (driver_id,) in with_todays_route.all() if driver_id is not None}
        )

        optimized_count = 0

        for driver_id in active_drivers:
            try:
                optimize_driver_route_task.delay(driver_id)
                optimized_count += 1
            except Exception as e:
                logger.error(f"Failed to optimize route for driver {driver_id}: {e}")
                continue

        logger.info(f"Initiated route optimization for {optimized_count} drivers")
        return {"optimized_drivers": optimized_count}

    except Exception as e:
        logger.error(f"Daily route optimization failed: {e}")
        return {"error": str(e)}


@shared_task(bind=True, max_retries=2, time_limit=600, soft_time_limit=540, **secret_arguments(details=personal))
def handle_delivery_exception_task(self, delivery_id: int, exception_type: str, details: Dict[str, Any]):
    """Handle delivery exceptions (delays, issues, etc.)"""
    try:
        logger.info(f"Handling delivery exception for delivery {delivery_id}: {exception_type}")

        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            logger.error(f"Delivery {delivery_id} not found")
            return {"success": False, "error": "Delivery not found"}

        notification_service = NotificationService()

        if exception_type == "delay":
            # Handle delivery delay
            new_eta = datetime.fromisoformat(details.get("new_eta", datetime.now(timezone.utc).isoformat()))
            delay_reason = details.get("reason", "Traffic conditions")

            delivery.estimated_delivery_time = new_eta
            delivery.updated_at = datetime.now(timezone.utc)

            # Notify customer about delay
            notification_service.send_notification(
                delivery.order.user_id,
                "delivery_delayed",
                template_data={
                    "order_number": delivery.order.order_number,
                    "new_eta": new_eta.strftime("%H:%M"),
                    "delay_reason": delay_reason,
                    "tracking_number": delivery.tracking_number,
                },
            )

        elif exception_type == "vehicle_breakdown":
            # Reassign to another driver
            auto_assign_delivery_task.delay(delivery_id)

            # Notify customer about reassignment
            notification_service.send_notification(
                delivery.order.user_id,
                "delivery_reassigned",
                template_data={
                    "order_number": delivery.order.order_number,
                    "reason": "Technical issue with delivery vehicle",
                },
            )

        db.session.commit()

        logger.info(f"Delivery exception handled for delivery {delivery_id}: {exception_type}")
        return {"success": True, "exception_type": exception_type, "delivery_id": delivery_id}

    except Exception as exc:
        logger.error(f"Failed to handle delivery exception: {exc}")
        # End the transaction before the retry, as auto-assign does: the new delivery time was flushed by the next query
        # and holds the delivery row, which a dev (eager) retry asks for again at once, inline, on a new connection.
        db.session.rollback()
        raise self.retry(exc=exc)


@shared_task(
    bind=True,
    max_retries=3,
    time_limit=600,
    soft_time_limit=540,
    **secret_arguments(confirmation_data=personal),
)
def process_delivery_confirmation_task(self, delivery_id: int, confirmation_data: Dict[str, Any]):
    """Process delivery confirmation with photos and signature"""
    try:
        logger.info(f"Processing delivery confirmation for delivery {delivery_id}")

        delivery = Delivery.query.get(delivery_id)
        if not delivery:
            logger.error(f"Delivery {delivery_id} not found")
            return {"success": False, "error": "Delivery not found"}

        # Extract confirmation data
        photos = confirmation_data.get("photos", [])
        signature = confirmation_data.get("signature")
        notes = confirmation_data.get("notes")
        customer_present = confirmation_data.get("customer_present", True)

        from business_app.services.bottle_tracking_service import BottleTrackingService
        from business_app.services.order_service import OrderService

        # A Delivered's entry locks first (lock audit L5), as the driver's tap takes them
        # (`StaffService.update_delivery_status`, staff_service.py:1969-1978): the guard below may late-bind the order
        # onto the driver's trip, and that INSERT's key check holds the Order row, which a reschedule holding the
        # Delivery waits on while this task would wait on its Delivery (to deliver it, or, on a duplicate run for an
        # order already delivered, to write the confirmation artifacts below). Taken on every run, as the tap takes it
        # on every Delivered. The lock re-reads the Delivery and the Order (`lock_delivery_then_order`,
        # populate_existing, the same instances), so every check below reads them as committed under the lock.
        OrderService.lock_for_delivered(delivery.order_id)

        # Verify bottle-session continuity early so we fail fast instead of
        # retrying through the full OrderService path. Strict mode raises;
        # legacy mode logs a warning. Same guard runs again inside
        # delivery_service.update_delivery_status as a safety net.
        BottleTrackingService().assert_driver_can_progress_delivery(delivery, to_status=DeliveryStatus.DELIVERED)

        # Always transition through OrderService so cash-order inventory deduction
        # and status history run consistently.
        if delivery.order.status != OrderStatus.DELIVERED:
            # Pass the delivering driver as the actor so COD cash settled at
            # delivery always has a collector fallback.
            OrderService().update_order_status(
                delivery.order_id, OrderStatus.DELIVERED, updated_by=delivery.delivery_person_id
            )
            db.session.refresh(delivery)

        # Persist delivery confirmation artifacts after status transition.
        if photos:
            delivery.delivery_confirmation_photos = photos
        if signature:
            delivery.recipient_signature = signature
        if notes:
            delivery.delivery_notes = notes
        if not customer_present:
            note_suffix = "Customer not present at handoff"
            delivery.delivery_notes = (
                f"{delivery.delivery_notes}; {note_suffix}" if delivery.delivery_notes else note_suffix
            )

        db.session.commit()

        # Send completion notification to customer
        notification_service = NotificationService()
        notification_service.send_notification(
            delivery.order.user_id,
            "delivery_completed",
            template_data={
                "order_number": delivery.order.order_number,
                "delivered_at": delivery.delivered_at.strftime("%Y-%m-%d %H:%M"),
                "tracking_number": delivery.tracking_number,
            },
        )

        # Request customer feedback
        request_delivery_feedback_task.delay(delivery_id)

        logger.info(f"Delivery {delivery_id} marked as completed")
        return {"success": True, "delivery_id": delivery_id, "completed_at": delivery.delivered_at.isoformat()}

    except ValidationError as exc:
        # Invariant violation (e.g. bottle-session mismatch) — retrying
        # won't fix it. Fail the task so the caller / operator sees it.
        logger.error(
            "Validation error processing delivery confirmation %s: %s",
            delivery_id,
            exc,
        )
        return {"success": False, "delivery_id": delivery_id, "error": str(exc)}
    except ConflictError as exc:
        # STOCK_NOT_ON_BOARD only: the van does not hold the order's accessories (spec 2026-11-18 §6.14), and a retry
        # cannot load the van, so end the transaction the claim opened and fail the task. Every other conflict (a
        # BOTTLE_SCOPE_LOCK_TIMEOUT from the trip tally, free seconds later) keeps the retry below.
        if exc.error_code != "STOCK_NOT_ON_BOARD":
            return _retry_delivery_confirmation(self, exc)
        db.session.rollback()
        logger.error("Delivery confirmation %s refused: %s (%s)", delivery_id, exc, exc.error_code)
        return {"success": False, "delivery_id": delivery_id, "error": str(exc), "error_code": exc.error_code}
    except Exception as exc:
        return _retry_delivery_confirmation(self, exc)


def _retry_delivery_confirmation(task, exc: Exception):
    """`process_delivery_confirmation_task`'s retry for a failure a later run may not meet."""
    logger.error(f"Failed to process delivery confirmation: {exc}")
    # End the transaction before the retry, as auto-assign does: `update_order_status` claimed the order row (an
    # UPDATE) and does not roll back on its own, and a dev (eager) retry claims it again at once, inline, on a new
    # connection. Only what this run had not committed is dropped.
    db.session.rollback()
    raise task.retry(exc=exc)


@shared_task(time_limit=600, soft_time_limit=540)
def request_delivery_feedback_task(delivery_id: int):
    """Request customer feedback for completed delivery"""
    try:
        logger.info(f"Requesting feedback for delivery {delivery_id}")

        delivery = Delivery.query.get(delivery_id)
        if not delivery or delivery.status != DeliveryStatus.DELIVERED:
            return {"success": False, "error": "Invalid delivery for feedback"}

        # Send feedback request after 1 hour delay
        notification_service = NotificationService()
        notification_service.send_notification(
            delivery.order.user_id,
            "delivery_feedback_request",
            template_data={
                "order_number": delivery.order.order_number,
                "driver_name": f"{delivery.delivery_person.first_name} {delivery.delivery_person.last_name}",
                "feedback_link": f"/feedback/delivery/{delivery.tracking_number}",
            },
            delay_minutes=60,
        )

        logger.info(f"Feedback request sent for delivery {delivery_id}")
        return {"success": True, "delivery_id": delivery_id}

    except Exception as e:
        logger.error(f"Failed to request delivery feedback: {e}")
        return {"error": str(e)}
