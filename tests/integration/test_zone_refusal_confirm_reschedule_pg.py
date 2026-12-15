"""Zone refusal at confirm, reschedule and re-dispatch (owner decisions 2-5, 2026-12-14; plan docs/superpowers/plans/
2026-12-14-zone-refusal-build-plan.md §4.7, §4.8).

* Every confirm (`OrderService.update_order_status(..., CONFIRMED)`) refuses an open order that would get a NEW delivery
  at an address the zone refuses (`OrderZoneService.assert_confirmable`), BEFORE any lock, the status claim or the
  inventory confirmation: nothing is written, the Redis stock reservation stays, no `inventory_*` audit row. Driven on
  real Postgres, each request on its own thread and connection, read back on a fresh connection: the admin's single
  Confirm, the admin bulk confirm, and the order-approval queue's Approve (a `@handle_api_exception` route: 400 with
  the code at top level, never 500).
* Decision 4: an existing Delivery row is honoured. A PENDING order holding an out-of-zone delivery still goes back to
  the pool, and a held (`rescheduled`) out-of-zone row is still released on its day and offered to drivers.
* Decision 5: an out-of-zone order is never rescheduled. `GET /admin/orders/<id>` publishes `can_reschedule: false`
  with the code; the PATCH refuses with it (never a 500 for an order with no Delivery row) and changes nothing.
* Re-dispatch is a reschedule (§12-1 default: refuse). The operator list still shows the FAILED row (the SQL twin
  cannot test the polygon) and publishes `redispatch_block_code`; the one-row read, the re-dispatch and the admin
  Delivery page's `can_redispatch` give the same answer.

Addresses are moved outside with a core UPDATE, which the ORM's save-time zone listener never sees (a legacy row, or a
zone made smaller). Only external I/O is replaced: Celery publishes (recorded against each task's signature where a
publish is asserted), the staff-bot route push.
"""

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import current_app
from sqlalchemy import text

from business_app import redis_client
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.order import Order
from business_app.models.user import User, UserAddress
from business_app.services.order_service import OrderService
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE, order_address_outside_zone_message
from business_app.utils.password_security import hash_password
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, UserRole, UserStatus, UserType
from tests.integration.pg_race_harness import admin_bearer, finish, make_user, start_thread
from tests.integration.price_change_builders import bottles
from tests.integration.price_courtesy_builders import person, water
from tests.integration.test_operator_failed_delivery_api import FAILED_LIST, FAILED_ROW, _delivery
from tests.integration.test_redispatch_reschedules_to_today import (  # noqa: F401  (`enqueued`, `rostered_driver`)
    STAFF_REDISPATCH,
    _freeze_business_clock,
    enqueued,
    rostered_driver,
)
from tests.integration.test_scheduled_order_release_e2e import (  # noqa: F401  (`driver_on_shift`: a fixture)
    TZ,
    _confirm_scheduled_order,
    _hold,
    _local_today,
    driver_on_shift,
)
from tests.unit.test_delivery_service_business_rules import _task_spy

pytestmark = pytest.mark.integration

ADMIN_ORDERS = "/api/v1/admin/orders"
ADMIN_STATUS = "/api/v1/admin/orders/{}/status"
ADMIN_SCHEDULE = "/api/v1/admin/orders/{}/schedule"
ADMIN_BULK = "/api/v1/admin/bulk-actions"
ADMIN_DELIVERIES = "/api/v1/admin/deliveries"
APPROVALS = "/api/v1/admin/sales/order-approvals"
UNASSIGN = "/api/v1/admin/dispatch/stops/{id}/unassign"

# Samarkand: outside the zone.
OUTSIDE = (39.6542, 66.9597)


def _move_outside(db, address_id):
    """SETUP ONLY: re-pin a saved address in Samarkand with a core UPDATE, past the ORM's zone listener."""
    db.session.execute(
        UserAddress.__table__.update()
        .where(UserAddress.__table__.c.id == address_id)
        .values(latitude=OUTSIDE[0], longitude=OUTSIDE[1])
    )
    db.session.commit()
    db.session.expire_all()


def _code(body):
    """A refusal's code, wherever its route's envelope carries it (top level, or `data.error_code`)."""
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


# --------------------------------------------------------------------------- #
# Postgres harness: one request on its own thread, read back on a fresh connection
# --------------------------------------------------------------------------- #


def _on_its_own_thread(pg_app, call):
    """`call(client)` on its own thread, app context, session and connection; returns `(status, body)`."""
    answers, errors = {}, []
    thread = start_thread("request", pg_app, call, answers, errors)
    thread.start()
    finish(thread)
    assert errors == [], errors
    return answers["request"]


def _fresh(pg_db, sql, **params):
    with pg_db.engine.connect() as connection:
        return connection.execute(text(sql), params).all()


def _order_state(pg_db, order_id):
    """The order as a fresh connection reads it: status, history rows, delivery rows, `inventory_*` audit rows."""
    [(status,)] = _fresh(pg_db, "SELECT status FROM orders WHERE id = :id", id=order_id)
    [(history,)] = _fresh(pg_db, "SELECT count(*) FROM order_status_history WHERE order_id = :id", id=order_id)
    [(deliveries,)] = _fresh(pg_db, "SELECT count(*) FROM deliveries WHERE order_id = :id", id=order_id)
    [(audits,)] = _fresh(
        pg_db,
        "SELECT count(*) FROM audit_logs WHERE action LIKE 'inventory_%' AND resource_id = :id",
        id=str(order_id),
    )
    return {"status": status.lower(), "history": history, "deliveries": deliveries, "inventory_audits": audits}


def _reservations(order_id):
    return sorted(
        key.decode() if isinstance(key, bytes) else key
        for key in redis_client.keys(f"inventory_reservation:{order_id}:*")
    )


@pytest.fixture
def world(pg_app, pg_db, monkeypatch):
    """A customer with an in-zone home, the 18.9 L water, and an admin. `pg_app` is built without the suite's
    REDIS_URL; `create_order` reserves stock in Redis (the `pay_on_postgres` precedent)."""
    import os

    from business_app.services.notification_service import NotificationService

    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    monkeypatch.setattr(NotificationService, "send_notification", lambda *a, **k: None)
    product = water(pg_db, bottles(pg_db).p19)
    customer = person(pg_app, pg_db, "+998901282001")
    admin = make_user(pg_db, "+998901282009", role=UserRole.ADMIN, user_type=UserType.STAFF)
    return SimpleNamespace(product=product, customer=customer, admin_headers=admin_bearer(admin), admin_id=admin.id)


def _legacy_order(world, method, *, delivery_date=None):
    """SETUP: an order placed through the real `create_order` while its address was inside the zone (its Redis
    reservation and its creation rows are real). Returns the order id."""
    address = world.customer.address
    order = OrderService().create_order(
        world.customer.user.id,
        {
            "items": [{"product_id": world.product.id, "quantity": 2}],
            "delivery_address": {
                "delivery_address_id": address.id,
                "street": address.street_address,
                "longitude": address.longitude,
                "latitude": address.latitude,
            },
            "delivery_date": delivery_date,
            "payment_method": method,
            "order_source": "telegram",
        },
    )
    assert order.status == OrderStatus.PENDING
    return order.id


def _confirm(world, order_id):
    """The admin Orders page's Confirm: the request and body Orders.js sends."""
    return lambda client: client.put(
        ADMIN_STATUS.format(order_id),
        json={"status": "confirmed", "notes": "Confirmed by admin"},
        headers=world.admin_headers,
    )


# --------------------------------------------------------------------------- #
# §4.7 every confirm refuses a zone-held order and writes nothing
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("method,future_dated", [("cash", True), ("click", False)], ids=["future-dated-cash", "click"])
def test_the_admin_confirm_refuses_a_zone_held_order_and_writes_nothing(pg_app, pg_db, world, method, future_dated):
    delivery_date = datetime.now(TZ).date() + timedelta(days=2) if future_dated else None
    order_id = _legacy_order(world, method, delivery_date=delivery_date)
    _move_outside(pg_db, world.customer.address.id)
    before, reserved = _order_state(pg_db, order_id), _reservations(order_id)
    assert reserved

    status, body = _on_its_own_thread(pg_app, _confirm(world, order_id))

    assert status == 400, body
    assert (body["errors"], _code(body)) == ([order_address_outside_zone_message()], ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    # Unchanged: still pending, no history row, no delivery, and none of the confirm's `inventory_*` audit rows
    # (only the reservation's, written at creation).
    assert _order_state(pg_db, order_id) == before
    assert before["status"] == "pending" and before["deliveries"] == 0
    assert _reservations(order_id) == reserved


def test_the_in_zone_control_confirms(pg_app, pg_db, world):
    order_id = _legacy_order(world, "cash")

    status, body = _on_its_own_thread(pg_app, _confirm(world, order_id))

    assert status == 200, body
    assert _order_state(pg_db, order_id)["status"] == "confirmed"


def test_the_admin_bulk_confirm_refuses_the_zone_held_row_and_confirms_the_other(pg_app, pg_db, world):
    # Future-dated, so the confirm itself would create no delivery: only the §4.7 guard can refuse it (an undated
    # order would also meet create_delivery's backstop, which answers with the same code).
    held_id = _legacy_order(world, "cash", delivery_date=datetime.now(TZ).date() + timedelta(days=2))
    _move_outside(pg_db, world.customer.address.id)
    other = person(pg_app, pg_db, "+998901282002")
    world_other = SimpleNamespace(**{**vars(world), "customer": other})
    ok_id = _legacy_order(world_other, "cash")
    before, reserved = _order_state(pg_db, held_id), _reservations(held_id)
    assert reserved

    status, body = _on_its_own_thread(
        pg_app,
        # What adminService.performBulkAction posts for the Orders page's bulk Confirm.
        lambda client: client.post(
            ADMIN_BULK,
            json={"action": "confirm", "target_type": "order", "target_ids": [held_id, ok_id], "parameters": {}},
            headers=world.admin_headers,
        ),
    )

    assert status == 200, body
    results = body["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (1, 1)
    assert results["errors"] == [{"order_id": held_id, "error": order_address_outside_zone_message()}]
    assert _order_state(pg_db, held_id) == before
    assert _reservations(held_id) == reserved
    assert _order_state(pg_db, ok_id)["status"] == "confirmed"


def test_the_order_approval_queue_refuses_a_zone_held_agent_order_with_a_400(pg_app, pg_db, monkeypatch):
    """OA2 Approve confirms the held agent order; its address is outside the zone now. A `@handle_api_exception`
    route: 400 VALIDATION_ERROR with the code at top level (was 422 DELIVERY_ERROR), the hold still pending, its
    Redis reservation kept. The order is dated two days ahead, so its confirm would create no delivery: only the §4.7
    guard can refuse it."""
    from business_app.models.sales_visits import Visit
    from business_app.services.sales.visit_service import VisitService
    from tests.integration.test_sales_agent_order_hold_pg import (
        HELD,
        _headers,
        _payload,
        _visit_at_order_step,
        _world,
    )

    sales = _world(pg_db)
    VisitService.place_order(
        pg_db.session.get(Visit, _visit_at_order_step(sales.agent_ids[0], sales.outlet_id)),
        _payload(sales.product_id),
        sales.agent_ids[0],
    )
    held, held_state = VisitService.place_order(
        pg_db.session.get(Visit, _visit_at_order_step(sales.agent_ids[1], sales.outlet_id)),
        {**_payload(sales.product_id), "delivery_date": (datetime.now(TZ).date() + timedelta(days=2)).isoformat()},
        sales.agent_ids[1],
    )
    assert held_state == HELD
    held_id = held.id
    _move_outside(pg_db, held.delivery_address_id)
    before, reserved = _order_state(pg_db, held_id), _reservations(held_id)
    assert reserved
    manager_headers = _headers(pg_app, sales.manager_id, "manager")

    status, body = _on_its_own_thread(
        pg_app, lambda client: client.post(f"{APPROVALS}/{held_id}/approve", json={}, headers=manager_headers)
    )

    assert status == 400, body
    assert (body["error"], body["error_code"]) == ("VALIDATION_ERROR", ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    assert _order_state(pg_db, held_id) == before
    assert _reservations(held_id) == reserved
    [(approval_status,)] = _fresh(pg_db, "SELECT status FROM agent_order_approvals WHERE order_id = :id", id=held_id)
    assert approval_status == "pending"


# --------------------------------------------------------------------------- #
# Decision 4: existing Delivery rows are honoured
# --------------------------------------------------------------------------- #


@pytest.fixture
def route_driver(db):
    user = User(
        email="zone-route-driver@example.com",
        phone="+998900002401",
        first_name="Zona",
        last_name="Driver",
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        status=UserStatus.ACTIVE,
        is_verified=True,
        password_hash=hash_password("DriverPassword123!"),
    )
    db.session.add(user)
    db.session.flush()
    db.session.add(
        DeliveryPerson(
            user_id=user.id,
            full_name="Zona Driver",
            phone=user.phone,
            is_active=True,
            is_available=True,
            working_hours_start="00:00",
            working_hours_end="23:59",
        )
    )
    db.session.commit()
    return user


def test_return_to_pool_still_repools_a_pending_order_holding_an_out_of_zone_delivery(
    client, db, sample_user, user_address, admin_claim_headers, route_driver, enqueued  # noqa: F811
):
    order = Order(
        user_id=sample_user.id,
        order_number="ZONE-RTP-1",
        status=OrderStatus.PENDING,
        subtotal=50000,
        total_amount=50000,
        payment_method=PaymentMethod.CASH,
        order_source="admin",
        delivery_address_id=user_address.id,
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=route_driver.id,
        status=DeliveryStatus.ASSIGNED,
        scheduled_date=datetime.now(timezone.utc),
        scheduled_time_slot="anytime",
    )
    db.session.add(delivery)
    db.session.commit()
    delivery_id, order_id = delivery.id, order.id
    _move_outside(db, user_address.id)

    with patch("business_app.services.route_edit_service.notify_route_updated", autospec=True):
        response = client.post(
            UNASSIGN.format(id=delivery_id), json={"reason": "customer asked for later"}, headers=admin_claim_headers
        )

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Delivery, delivery_id).status == DeliveryStatus.SCHEDULED
    assert db.session.get(Order, order_id).status == OrderStatus.CONFIRMED


def test_a_held_out_of_zone_row_is_still_released_on_its_day_and_offered(
    app, db, driver_on_shift, monkeypatch  # noqa: F811
):
    from business_app.tasks import delivery_tasks
    from business_app.tasks.order_tasks import release_due_scheduled_orders

    new_day = _local_today() + timedelta(days=1)
    order_id = _confirm_scheduled_order(app, driver_on_shift, new_day, window_end=time(18, 0))
    delivery_id = _hold(app, order_id)
    _move_outside(db, db.session.get(Order, order_id).delivery_address_id)
    auto_assign = _task_spy(monkeypatch, delivery_tasks.auto_assign_delivery_task, "apply_async")
    evaluator = _task_spy(monkeypatch, delivery_tasks.evaluate_pool_insertion_suggestions_task, "delay")
    after_open = datetime.combine(new_day, time(8, 30), tzinfo=TZ).astimezone(timezone.utc)

    with patch("business_app.services.order_schedule_service.get_utc_now", return_value=after_open):
        result = release_due_scheduled_orders()

    assert (result["released"], result["failed"]) == (1, 0), result
    assert auto_assign == [((delivery_id,), {}, {"countdown": 300})]
    assert evaluator == [((delivery_id,), {})]
    db.session.expire_all()
    assert db.session.get(Delivery, delivery_id).status == DeliveryStatus.SCHEDULED


# --------------------------------------------------------------------------- #
# Decision 5: reschedule
# --------------------------------------------------------------------------- #


def _admin_order(client, headers, order_id):
    response = client.get(f"{ADMIN_ORDERS}/{order_id}", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]["order"]


def _reschedule(client, headers, order_id, day):
    """What RescheduleOrderModal PATCHes."""
    return client.patch(
        ADMIN_SCHEDULE.format(order_id),
        json={
            "delivery_date": day.isoformat(),
            "delivery_window_start": None,
            "delivery_window_end": None,
            "reason": "Customer asked",
        },
        headers=headers,
    )


@pytest.mark.parametrize("shape", ["no_delivery_row", "held_row"])
def test_an_out_of_zone_order_is_never_rescheduled(app, client, db, admin_user, admin_claim_headers, shape):
    """(a) a future-dated zone-held order with NO Delivery row: the refusal is the coded 400, never the 500 the
    generic refusal branch would raise reading a missing delivery; (b) an order with a held (`rescheduled`) row."""
    new_day = _local_today() + timedelta(days=2)
    order_id = _confirm_scheduled_order(app, admin_user.id, new_day)
    order = db.session.get(Order, order_id)
    if shape == "no_delivery_row":
        order.status = OrderStatus.PENDING
        order.payment_method = PaymentMethod.CLICK
        order.online_payable_since = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
        db.session.commit()
    else:
        _hold(app, order_id)
    _move_outside(db, db.session.get(Order, order_id).delivery_address_id)
    before = db.session.get(Order, order_id)
    before_date, before_payable = before.delivery_date, before.online_payable_since

    published = _admin_order(client, admin_claim_headers, order_id)
    response = _reschedule(client, admin_claim_headers, order_id, new_day + timedelta(days=1))

    assert (published["can_reschedule"], published["reschedule_block_code"]) == (
        False,
        ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
    )
    assert response.status_code == 400, response.get_data(as_text=True)
    assert _code(response.get_json()) == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    db.session.expire_all()
    after = db.session.get(Order, order_id)
    assert (after.delivery_date, after.online_payable_since) == (before_date, before_payable)


# --------------------------------------------------------------------------- #
# §12-1: the staff re-dispatch of a FAILED out-of-zone delivery
# --------------------------------------------------------------------------- #


def _deliveries_page(client, headers):
    response = client.get(ADMIN_DELIVERIES, query_string={"per_page": 100}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return {item["id"]: item for item in response.get_json()["data"]["items"]}


def test_the_failed_list_the_one_row_read_the_redispatch_and_the_delivery_page_agree(
    client,
    db,
    monkeypatch,
    sample_user,
    rostered_driver,  # noqa: F811
    operator_auth_headers,
    admin_claim_headers,
    enqueued,  # noqa: F811
):
    today = _freeze_business_clock(monkeypatch, time(12, 0)).date()
    outside = _delivery(db, sample_user, rostered_driver, "ORD-ZONE-OUT", due=today)
    inside = _delivery(db, sample_user, rostered_driver, "ORD-ZONE-IN", due=today)
    outside_id, inside_id = outside.id, inside.id
    _move_outside(db, outside.order.delivery_address_id)

    listed = client.get(FAILED_LIST, headers=operator_auth_headers)
    one_row = client.get(FAILED_ROW.format(outside_id), headers=operator_auth_headers)
    redispatched = client.post(
        STAFF_REDISPATCH.format(outside_id), json={"delivery_date": today.isoformat()}, headers=operator_auth_headers
    )
    page = _deliveries_page(client, admin_claim_headers)

    assert listed.status_code == 200, listed.get_data(as_text=True)
    rows = {row["delivery_id"]: row for row in listed.get_json()["data"]["items"]}
    assert {delivery_id: rows[delivery_id]["redispatch_block_code"] for delivery_id in rows} == {
        outside_id: ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
        inside_id: None,
    }
    assert (one_row.status_code, _code(one_row.get_json())) == (400, ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    assert (redispatched.status_code, _code(redispatched.get_json())) == (400, ORDER_ADDRESS_OUTSIDE_ZONE_CODE)
    assert (page[outside_id]["can_redispatch"], page[inside_id]["can_redispatch"]) == (False, True)
    db.session.expire_all()
    assert db.session.get(Delivery, outside_id).status == DeliveryStatus.FAILED

    # The in-zone control is re-dispatched.
    control = client.post(
        STAFF_REDISPATCH.format(inside_id), json={"delivery_date": today.isoformat()}, headers=operator_auth_headers
    )
    assert control.status_code == 200, control.get_data(as_text=True)
    db.session.expire_all()
    assert db.session.get(Delivery, inside_id).status != DeliveryStatus.FAILED
