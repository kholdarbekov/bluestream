"""REAL POSTGRES: an outlet pin write (`AddressPinService.apply_pin_change(..., outlet=)`) and a sales agent's order at
the same outlet, interleaved for real (spec 2026-11-23 §4.3, ruling R-5a).

The agent's order (`VisitService.place_order`) locks the visit, then the OUTLET, and then inserts the order, whose
foreign key takes FOR KEY SHARE on the address. A pin write that locked the address FOR UPDATE before the outlet
would deadlock against it. So an outlet pin write locks the outlet FIRST, then the open orders (Delivery, Order),
then the address: the two queue on the outlet row instead.

The interleavings are forced, not hoped for: each side is held at a seam inside its transaction, the other is started
only then, and released only once a lock waiter is seen. Threads, waits and the held point follow
tests/integration/test_customer_cancel_races_pg.py.
"""

import os
import threading
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import current_app
from flask_jwt_extended import create_access_token
from sqlalchemy import text

from business_app.models.order import Order, OrderEditHistory
from business_app.models.product import Product, ProductCategory
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.user import User, UserAddress
from business_app.services.address_pin_service import AddressPinService
from business_app.services.order_address_change_service import OrderAddressChangeService
from business_app.services.order_service import OrderService
from business_app.services.sales.agent_order_approval_service import AgentOrderApprovalService
from business_app.services.sales.outlet_service import OutletService
from shared.enums import EntitySubtype, UserRole, UserType
from tests.integration.address_guard_geometry import at
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  fixture
from tests.integration.pg_race_harness import await_a_lock_waiter, finish, make_user, start_thread
from tests.integration.test_outlet_create import GROCERY
from tests.integration.test_sales_agent_order_hold_pg import _payload, _visit_at_order_step
from tests.unit.test_outlet_dedupe import PIN, _customer
from tests.unit.test_sales_agent_role import make_sales_agent_user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_new_deadlocks")]

ORDER_URL = "/api/v1/staff/sales/visits/{visit_id}/order"


def _world(pg_db):
    """A grocery store an agent onboarded onto its customer's address (the outlet holds it), a visit at its order
    step, one product in stock, and an admin to move the pin."""
    # `pg_app` is built without the suite's REDIS_URL, and `create_order` reserves stock in Redis: the precedent of
    # test_sales_agent_order_hold_pg.py.
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    category = ProductCategory(name="Water", description="Water products", is_active=True)
    pg_db.session.add(category)
    pg_db.session.flush()
    product = Product(
        name="Pure Water 19L",
        category_id=category.id,
        size="19L",
        volume=19.0,
        volume_unit="L",
        base_price=Decimal("15000.00"),
        stock_quantity=100,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    pg_db.session.add(product)
    pg_db.session.commit()
    admin = make_user(pg_db, "+998790000121", role=UserRole.ADMIN, user_type=UserType.STAFF)
    agent = make_sales_agent_user(pg_db, phone="+998790000122", staff_roles=["sales_agent"])
    pg_db.session.add(SalesAgentProfile(user_id=agent.id, districts=["chilanzar"]))
    customer = _customer(pg_db, "+998790000123", company="Bahor", subtype=EntitySubtype.GROCERY_STORE)
    address = UserAddress(
        user_id=customer.id, full_address="Chilonzor 5", latitude=PIN[0], longitude=PIN[1], is_default=True
    )
    pg_db.session.add(address)
    pg_db.session.commit()
    outlet = OutletService.create(agent.id, dict(GROCERY), link_user_id=customer.id)
    assert outlet.address_id == address.id, "the outlet must hold the customer's address"
    visit_id = _visit_at_order_step(agent.id, outlet.id)
    return SimpleNamespace(
        admin_id=admin.id,
        address_id=address.id,
        outlet_id=outlet.id,
        visit_id=visit_id,
        product_id=product.id,
        agent_headers={
            "Authorization": f"Bearer {create_access_token(identity=str(agent.id))}",
            "Content-Type": "application/json",
        },
    )


def _move(pg_app, pg_db, world, target, answers, errors, finally_set=None):
    """The outlet pin write, on its own thread, app context and session; its outcome lands in `answers["move"]`."""

    def run():
        with pg_app.app_context():
            try:
                AddressPinService.apply_pin_change(
                    pg_db.session.get(UserAddress, world.address_id),
                    {"latitude": target[0], "longitude": target[1]},
                    actor=pg_db.session.get(User, world.admin_id),
                    customer_rules=False,
                    outlet=pg_db.session.get(Outlet, world.outlet_id),
                )
                answers["move"] = "moved"
            except Exception as exc:  # noqa: BLE001 -- named by the assertion that reads `errors`
                errors.append(f"move: {exc!r}")
            finally:
                if finally_set is not None:
                    finally_set.set()

    return threading.Thread(target=run, name="move")


def _order(pg_app, world, answers, errors, finally_set=None):
    """The agent's order at the outlet, as the staff bot posts it."""
    return start_thread(
        "agent",
        pg_app,
        lambda client: client.post(
            ORDER_URL.format(visit_id=world.visit_id), json=_payload(world.product_id), headers=world.agent_headers
        ),
        answers,
        errors,
        finally_set=finally_set,
    )


def _held_on(thread_name, reached, release, real):
    """`real`, except that its first call on `thread_name` signals `reached` and waits for `release`."""

    def held(*args, **kwargs):
        if threading.current_thread().name == thread_name and not reached.is_set():
            reached.set()
            assert release.wait(timeout=30), f"the test never released {thread_name}"
        return real(*args, **kwargs)

    return held


def _address_is_free_for_an_order(pg_db, address_id) -> bool:
    """Whether an order insert naming the address could take its FOR KEY SHARE right now, asked on a connection of
    its own without waiting."""
    with pg_db.engine.connect() as connection:
        try:
            connection.execute(text("SELECT id FROM addresses WHERE id = :id FOR KEY SHARE NOWAIT"), {"id": address_id})
            return True
        except Exception:  # noqa: BLE001 -- a lock-not-available error is the answer
            return False
        finally:
            connection.rollback()


def _assert_both_finished(pg_db, world, answers, errors, target):
    assert errors == [], errors
    assert answers["move"] == "moved"
    agent_status, agent_body = answers["agent"]
    assert agent_status == 201, agent_body
    pg_db.session.expire_all()
    address = pg_db.session.get(UserAddress, world.address_id)
    outlet = pg_db.session.get(Outlet, world.outlet_id)
    assert (address.latitude, address.longitude) == pytest.approx(target)
    assert (outlet.latitude, outlet.longitude) == pytest.approx(target)
    order = Order.query.filter_by(visit_id=world.visit_id).one()
    assert order.delivery_address_id == world.address_id
    return order


def test_a_pin_write_queues_behind_an_agent_order_holding_the_outlet(
    pg_app, pg_db, monkeypatch, address_fanout, audit_events  # noqa: F811
):
    """The agent holds the outlet (and has yet to insert its order); the pin write starts and must wait on the
    outlet BEFORE it locks the address, so the order insert's FOR KEY SHARE on the address still goes through. The
    pin write then finds the agent's committed order and redirects it."""
    world = _world(pg_db)
    target = at(100, origin=PIN)
    agent_holds_the_outlet, release_the_agent = threading.Event(), threading.Event()
    monkeypatch.setattr(
        AgentOrderApprovalService,
        "same_day_agent_order_ids",
        staticmethod(
            _held_on(
                "agent", agent_holds_the_outlet, release_the_agent, AgentOrderApprovalService.same_day_agent_order_ids
            )
        ),
    )
    answers, errors = {}, []
    agent = _order(pg_app, world, answers, errors, finally_set=agent_holds_the_outlet)
    move = _move(pg_app, pg_db, world, target, answers, errors)

    agent.start()
    try:
        assert agent_holds_the_outlet.wait(timeout=30), "the agent never reached its outlet lock"
        assert errors == [], errors
        move.start()
        assert await_a_lock_waiter(pg_db), "the pin write did not wait on the outlet"
        assert move.is_alive(), "the pin write finished while the agent held the outlet"
        assert _address_is_free_for_an_order(pg_db, world.address_id), "the waiting pin write holds the address"
    finally:
        release_the_agent.set()
        finish(agent, *([move] if move.ident else []))

    order = _assert_both_finished(pg_db, world, answers, errors, target)
    rows = OrderEditHistory.query.filter_by(order_id=order.id).all()
    assert [row.reason for row in rows] == [AddressPinService.ADMIN_REASON]
    assert rows[0].diff["pin_moved_m"] == 100


def test_a_pin_write_and_an_agent_order_each_holding_their_first_lock_both_finish(
    pg_app, pg_db, monkeypatch, address_fanout, audit_events  # noqa: F811
):
    """A liveness check, not proof of the lock order (the first test is that proof): the agent holds its visit (its
    first lock) and the pin write holds the outlet (its first) and everything after it; the agent then queues on the
    outlet, and both finish once the pin write commits."""
    world = _world(pg_db)
    target = at(100, origin=PIN)
    agent_holds_the_visit, release_the_agent = threading.Event(), threading.Event()
    move_holds_its_locks, release_the_move = threading.Event(), threading.Event()
    monkeypatch.setattr(
        OrderService,
        "get_user_and_address_for_order",
        _held_on("agent", agent_holds_the_visit, release_the_agent, OrderService.get_user_and_address_for_order),
    )
    monkeypatch.setattr(
        OrderAddressChangeService,
        "snapshot",
        staticmethod(_held_on("move", move_holds_its_locks, release_the_move, OrderAddressChangeService.snapshot)),
    )
    answers, errors = {}, []
    agent = _order(pg_app, world, answers, errors, finally_set=agent_holds_the_visit)
    move = _move(pg_app, pg_db, world, target, answers, errors, finally_set=move_holds_its_locks)

    agent.start()
    try:
        assert agent_holds_the_visit.wait(timeout=30), "the agent never reached its visit lock"
        move.start()
        assert move_holds_its_locks.wait(timeout=30), "the pin write never took its locks"
        assert errors == [], errors
        release_the_agent.set()
        assert await_a_lock_waiter(pg_db), "the agent did not wait on the outlet"
        assert agent.is_alive(), "the agent finished while the pin write held the outlet"
    finally:
        release_the_agent.set()
        release_the_move.set()
        finish(agent, *([move] if move.ident else []))

    order = _assert_both_finished(pg_db, world, answers, errors, target)
    # The order was placed after the move committed: nothing to redirect.
    assert OrderEditHistory.query.filter_by(order_id=order.id).count() == 0
