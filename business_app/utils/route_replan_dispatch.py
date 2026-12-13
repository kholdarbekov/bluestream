"""After-commit re-plan of a driver's route whenever a stop joins or leaves it.

A driver's set of active stops changes in about a dozen places: the bot's accept, auto-assign, the
admin's assign / reassign / bulk assign, a dispatch-map move, a pool return, a reschedule, the
driver's own Delivered / Failed, and the admin's Delivered from the Delivery page, the Orders page
or a bulk action. Each of them already goes through the one membership SSOT,
`RouteOptimizationService.drop_from_route` / `splice_into_route`, inside its own transaction. Only
some of them then asked for a re-plan, so a driver who gained a stop from the admin, or whose stop
an admin marked delivered or failed, kept a route that still described the old set (route audit
2026-12-12, B6/B7).

The membership SSOT now parks the request here (`queue_route_replan`), so every path re-plans,
including callers that pass `commit=False` and commit later themselves. One request per driver per
transaction; the first trigger label wins.

Published only after the commit that changed the route, and dropped on a rollback. The commit
arms the queue (`after_commit`); the publish happens when the transaction has ended
(`after_transaction_end`), because no SQL may run inside `after_commit` itself and a task run in
eager mode (tests) queries at once. A SAVEPOINT's release or rollback is not the transaction's.

A stop that left the route by someone else's hand (an admin's Delivered / Failed / Returned) is
named on the request (`left_delivery_id`): the re-plan's card push then names it too, so a screen
of that stop the driver has open gives way, and the card is redrawn even when the re-plan itself
cannot run (no location yet, nothing routable). A driver's own tap names nothing: his own flow is
still on that stop's screens (cash, bottles).

Best-effort: a publish failure is logged and never reaches the committed change. The driver's next
tap or location update re-plans anyway.
"""

import logging
from typing import Dict, List, Optional, Tuple

from sqlalchemy import event

from business_app import db as _db

logger = logging.getLogger(__name__)

PENDING_KEY = "pending_route_replans"
ARMED_KEY = "armed_route_replans"

# Guard so repeated create_app() calls (tests) don't stack duplicate listeners.
_REGISTERED = False


def queue_route_replan(driver_id: int, trigger: str, *, left_delivery_id: Optional[int] = None) -> None:
    """Park one re-plan of `driver_id`'s route, published iff the current transaction commits.

    `left_delivery_id`: a stop someone other than the driver took off his route (see the module
    docstring). Every stop named in one transaction is kept."""
    pending = _db.session.info.setdefault(PENDING_KEY, {})
    _merge(pending, int(driver_id), trigger, [left_delivery_id] if left_delivery_id is not None else [])


def _merge(queue: Dict[int, Tuple[str, List[int]]], driver_id: int, trigger: str, left: List[int]) -> None:
    """One request per driver: the first trigger label wins, the named stops add up."""
    _first, named = queue.setdefault(driver_id, (trigger, []))
    for delivery_id in left:
        if int(delivery_id) not in named:
            named.append(int(delivery_id))


def _publish_replan(driver_id: int, trigger: str, left_delivery_ids: Optional[List[int]] = None) -> None:
    """THE publish of a re-plan."""
    from business_app.tasks.delivery_tasks import optimize_driver_route_task

    if left_delivery_ids:
        optimize_driver_route_task.delay(driver_id, trigger, left_delivery_ids)
    else:
        optimize_driver_route_task.delay(driver_id, trigger)


def register_route_replan_dispatch(db) -> None:
    """Attach the listeners to db.session once."""
    global _REGISTERED
    if _REGISTERED:
        return

    session_cls = db.session

    @event.listens_for(session_cls, "after_commit")
    def _arm_on_commit(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT release: the transaction has not committed yet
        pending = session.info.pop(PENDING_KEY, None)
        if pending:
            armed = session.info.setdefault(ARMED_KEY, {})
            for driver_id, (trigger, left) in pending.items():
                _merge(armed, driver_id, trigger, left)

    @event.listens_for(session_cls, "after_transaction_end")
    def _publish_when_ended(session, transaction):  # noqa: ANN001
        if transaction.parent is not None or transaction.nested:
            return
        armed = session.info.pop(ARMED_KEY, None)
        if not armed:
            return
        for driver_id, (trigger, left) in armed.items():
            try:
                if left:
                    _publish_replan(driver_id, trigger, left)
                else:
                    _publish_replan(driver_id, trigger)
            except Exception:  # best-effort — never break the committed change
                logger.exception("route re-plan publish failed driver=%s trigger=%s", driver_id, trigger)

    @event.listens_for(session_cls, "after_rollback")
    def _discard_on_rollback(session):  # noqa: ANN001
        if session.in_nested_transaction():
            return  # a SAVEPOINT rollback: the outer transaction may still commit what was queued before it
        session.info.pop(PENDING_KEY, None)

    _REGISTERED = True
