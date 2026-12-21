"""The driver's leftovers a removal settles (spec 2026-12-16 §5.3, §6.2), as cores that leave the commit to the caller:
his assigned stops, his open try-out tasks, the colleague's trip he rides on and his all-zero cash session.

Each core runs under `forbid_commit`. The removal's own route comes with a later task; what a route already does with
the same core is driven through that route here.
"""

from decimal import Decimal
from unittest.mock import patch

import pytest

from business_app.models.delivery import Delivery, DeliveryRoute, DeliveryStatusHistory
from business_app.models.payment import DriverCashHandoff, DriverCashSession
from business_app.models.tryout import ProductTryout, TrialContact, TryoutTask
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from business_app.utils.audit_logger import AuditEventType, AuditSeverity
from business_app.utils.exceptions import ConflictError
from shared.enums import (
    DeliveryStatus,
    DriverCashSessionStatus,
    DriverSessionMembershipStatus,
    OrderStatus,
    TryoutStatus,
    TryoutTaskStatus,
    TryoutTaskType,
)
from tests.integration._driver_expense_helpers import door_cash_on_trip
from tests.integration.staff_departure_builders import forbid_commit
from tests.integration.test_dispatch_return_to_pool import UNASSIGN, _route, _stop, route_driver  # noqa: F401
from tests.integration.test_leave_session_promised_stops_api import _crew, _members_stop
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (
    nineteen,
    order_with_lines,
    trip_category,
    trip_customer,
    trip_driver,
)

pytestmark = pytest.mark.integration

COMPLETE_TASK = "/api/v1/admin/tryout-tasks/{}/complete"
REASON = "Removed from staff"


def add(db, entry):
    db.session.add(entry)
    db.session.commit()
    return entry


# --------------------------------------------------------------------------- his assigned stops


def test_pooling_a_stop_in_a_core_is_undone_by_a_rollback(
    db, sample_user, admin_user, route_driver, enqueued  # noqa: F811
):
    delivery = _stop(
        db,
        sample_user,
        "CORE-POOL",
        order_status=OrderStatus.CONFIRMED,
        status=DeliveryStatus.ASSIGNED,
        driver_id=route_driver.id,
    )
    delivery_id, driver_id, admin_id = delivery.id, route_driver.id, admin_user.id
    route_id = _route(db, driver_id, [delivery_id]).id

    with forbid_commit(db):
        before = StaffService.pool_held_delivery(delivery, admin_id, reason=REASON)

        assert before == (DeliveryStatus.ASSIGNED, driver_id)
        db.session.expire_all()  # what the core flushed, not what it left in memory
        row = db.session.get(Delivery, delivery_id)
        assert (row.status, row.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
        assert db.session.get(DeliveryRoute, route_id).optimized_order == []
        (moved,) = DeliveryStatusHistory.query.filter_by(delivery_id=delivery_id).all()
        assert (moved.old_status, moved.new_status, moved.changed_by, moved.notes, moved.reason) == (
            DeliveryStatus.ASSIGNED,
            DeliveryStatus.SCHEDULED,
            admin_id,
            "Returned to delivery pool for re-dispatch",
            REASON,
        )

    db.session.rollback()
    db.session.expire_all()
    row = db.session.get(Delivery, delivery_id)
    assert (row.status, row.delivery_person_id) == (DeliveryStatus.ASSIGNED, driver_id)
    assert db.session.get(DeliveryRoute, route_id).optimized_order == [delivery_id]
    assert DeliveryStatusHistory.query.filter_by(delivery_id=delivery_id).count() == 0
    assert enqueued == []


def test_the_pool_route_still_answers_and_commits(
    client, db, sample_user, admin_auth_headers, route_driver, enqueued  # noqa: F811
):
    delivery_id = _stop(
        db,
        sample_user,
        "ROUTE-POOL",
        order_status=OrderStatus.CONFIRMED,
        status=DeliveryStatus.ASSIGNED,
        driver_id=route_driver.id,
    ).id

    with patch("business_app.services.route_edit_service.notify_route_updated", autospec=True):
        response = client.post(
            UNASSIGN.format(id=delivery_id), json={"reason": "customer asked for later"}, headers=admin_auth_headers
        )

    assert response.status_code == 200, response.get_json()
    db.session.rollback()
    db.session.expire_all()
    row = db.session.get(Delivery, delivery_id)
    assert (row.status, row.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)


# --------------------------------------------------------------------------- his open try-out tasks


def _tryout(db) -> ProductTryout:
    contact = add(db, TrialContact(first_name="Olim", phone="+998901112277"))
    return add(db, ProductTryout(trial_contact_id=contact.id, status=TryoutStatus.SCHEDULED))


def _task(db, tryout, driver, kind, status) -> TryoutTask:
    return add(
        db, TryoutTask(tryout_id=tryout.id, task_type=kind, status=status, assigned_driver_user_id=driver.id)
    )


def test_a_drivers_open_tryout_tasks_go_to_everyone(db):
    driver = trip_driver(db, "Aziz", telegram_id="930000001")
    colleague = trip_driver(db, "Bobur", telegram_id="930000002")
    first, second = _tryout(db), _tryout(db)
    # Created against the order of their try-outs, so the answer's order is the try-outs', not the ids'.
    pickup = _task(db, second, driver, TryoutTaskType.PICKUP, TryoutTaskStatus.ASSIGNED)
    handoff = _task(db, first, driver, TryoutTaskType.HANDOFF, TryoutTaskStatus.ASSIGNED)
    done = _task(db, second, driver, TryoutTaskType.HANDOFF, TryoutTaskStatus.COMPLETED)
    theirs = _task(db, first, colleague, TryoutTaskType.PICKUP, TryoutTaskStatus.ASSIGNED)

    with forbid_commit(db):
        opened = TryoutService.open_driver_tasks(driver.id)

        assert opened == [handoff.id, pickup.id]
        db.session.expire_all()
        assert [(task.assigned_driver_user_id, task.status.value) for task in (handoff, pickup, done, theirs)] == [
            (None, "open"),
            (None, "open"),
            (driver.id, "completed"),
            (colleague.id, "assigned"),
        ]
        assert (first.status, second.status) == (TryoutStatus.SCHEDULED, TryoutStatus.SCHEDULED)
        assert TryoutService.open_driver_tasks(driver.id) == []

    db.session.rollback()
    assert (handoff.assigned_driver_user_id, handoff.status) == (driver.id, TryoutTaskStatus.ASSIGNED)


def test_a_pickup_created_after_release_is_open_too(client, db, admin_user, admin_claim_headers, sample_product):
    """The office completes the hand-off of someone who left. An admin does not drive, so the pickup it creates waits in
    the pool with no driver."""
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = 1
    db.session.commit()
    driver = trip_driver(db, "Aziz", telegram_id="930000001")
    tryout = TryoutService.create_tryout(
        {
            "trial_contact": {"first_name": "Olim", "phone": "+998901112277", "preferred_language": "uz"},
            "address": {"label": "Office", "full_address": "12 Sample Street", "city": "Tashkent", "is_default": True},
            "items": [{"product_id": sample_product.id, "quantity": 2}],
            "assigned_driver_user_id": driver.id,
            "complete_handoff": False,
        },
        admin_user.id,
    )
    tryout_id, (handoff_id,) = tryout.id, [task.id for task in tryout.tasks]
    with forbid_commit(db):
        assert TryoutService.open_driver_tasks(driver.id) == [handoff_id]
    db.session.commit()

    response = client.post(COMPLETE_TASK.format(handoff_id), json={}, headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    (pickup,) = TryoutTask.query.filter_by(tryout_id=tryout_id, task_type=TryoutTaskType.PICKUP).all()
    assert (pickup.assigned_driver_user_id, pickup.status.value) == (None, "open")


# --------------------------------------------------------------------------- the colleague's trip he rides on


def test_leaving_a_colleagues_trip_in_a_core(db):
    owner, member, _trip, membership = _crew(db)

    with forbid_commit(db):
        ended = BottleTrackingService().leave_trip_if_riding(member.id)

        assert ended.id == membership.id
        db.session.expire_all()
        assert (membership.status.value, membership.notes) == ("revoked", REASON)
        assert membership.left_at is not None
        # Nobody's passenger: the trip's owner, and now the member too.
        assert BottleTrackingService().leave_trip_if_riding(owner.id) is None
        assert BottleTrackingService().leave_trip_if_riding(member.id) is None

    db.session.rollback()
    assert (membership.status, membership.notes, membership.left_at) == (
        DriverSessionMembershipStatus.ACTIVE,
        None,
        None,
    )


def test_a_rider_with_a_stop_on_the_way_is_not_taken_off(db, sample_user, sample_product):
    _owner, member, trip, membership = _crew(db)
    _members_stop(db, sample_user, sample_product, member, trip, bottles=4, status=DeliveryStatus.IN_TRANSIT)

    with forbid_commit(db), pytest.raises(ConflictError) as refused:
        BottleTrackingService().leave_trip_if_riding(member.id)

    assert (refused.value.error_code, refused.value.details) == (
        "BOTTLE_SESSION_LEAVE_HAS_PROMISED_STOPS",
        {"count": 1},
    )
    db.session.refresh(membership)
    assert membership.status == DriverSessionMembershipStatus.ACTIVE


# --------------------------------------------------------------------------- his cash session


def test_an_all_zero_cash_session_closes_without_a_block(db, admin_user):
    driver = trip_driver(db, "Aziz", telegram_id="930000001")
    session = add(
        db,
        DriverCashSession(
            session_id="CORE-EMPTY",
            driver_user_id=driver.id,
            status=DriverCashSessionStatus.OVERDUE,
            blocked_from_cod=True,
            block_reason="Overdue",
        ),
    )
    session_id, driver_id, admin_id = session.id, driver.id, admin_user.id
    reconciliation = DriverReconciliationService()

    with patch("business_app.services.driver_reconciliation_service.audit_logger.log_event") as audited:
        with forbid_commit(db):
            closed = reconciliation.close_empty_session(driver_id, actor_user_id=admin_id, reason=REASON)

            assert closed == (session_id, "overdue")
            db.session.expire_all()
            assert (
                session.status,
                session.verified_cash,
                session.declared_variance,
                session.blocked_from_cod,
                session.block_reason,
                session.force_close_reason,
                session.submitted_by_user_id,
            ) == (DriverCashSessionStatus.FORCE_CLOSED, None, Decimal("0.00"), False, None, REASON, admin_id)
            # The next session is opened by a close at hand-in only.
            assert reconciliation.find_active_session(driver_id) is None
            assert reconciliation.close_empty_session(driver_id, actor_user_id=admin_id, reason=REASON) is None
        # Its row would survive a rollback, so the caller writes it after the commit.
        audited.assert_not_called()

        db.session.commit()
        reconciliation.audit_force_close(session, actor_user_id=admin_id, previous_status="overdue")

    audited.assert_called_once_with(
        event_type=AuditEventType.PAYMENT_PROCESSED,
        action="driver_cash_session_force_closed",
        severity=AuditSeverity.HIGH,
        resource_type="driver_cash_session",
        resource_id=str(session_id),
        additional_data={
            "driver_user_id": driver_id,
            "actor_user_id": admin_id,
            "previous_status": "overdue",
            "reason": REASON,
            "expected_cash_on_hand": 0.0,
            "declared_cash": 0.0,
            "declared_variance": 0.0,
            "verified_cash": None,
            "verified_variance": 0.0,
        },
    )


@pytest.mark.parametrize(
    ("handed_in", "status"),
    [(None, DriverCashSessionStatus.OPEN), (12000, DriverCashSessionStatus.PARTIAL)],
    ids=["collected", "handed in more than he collected"],
)
def test_a_session_with_any_cash_is_not_closed_by_the_core(db, admin_user, handed_in, status):
    """The second row is what voiding a collection after the hand-in leaves: less than nothing is left to hand in, and
    the session still holds money nobody has checked."""
    driver, customer = trip_driver(db, "Aziz", telegram_id="930000001"), trip_customer(db)
    order = order_with_lines(db, customer, [(nineteen(db, trip_category(db)), 10)])
    door_cash_on_trip(db, order, customer, driver, total=10000, cash=10000)
    session = DriverCashSession.query.filter_by(driver_user_id=driver.id).one()
    if handed_in is not None:
        add(db, DriverCashHandoff(driver_cash_session_id=session.id, amount=Decimal(handed_in)))
        session.status = status
        db.session.commit()
    assert session.status == status

    with forbid_commit(db), pytest.raises(ConflictError) as refused:
        DriverReconciliationService().close_empty_session(driver.id, actor_user_id=admin_user.id, reason=REASON)

    assert refused.value.error_code == "CASH_SESSION_NOT_EMPTY"
    db.session.expire_all()
    assert (session.status, session.force_close_reason) == (status, None)
