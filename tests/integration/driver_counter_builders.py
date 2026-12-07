"""Setup-only builders and the apps' calls for the races on a driver's DeliveryPerson row (spec
docs/superpowers/specs/2026-12-04-owner-decisions-batch-design.md §4.8-§4.9: test_driver_counter_races_pg_e2e.py and
test_returned_vs_delivered_lock_order_pg_e2e.py).

Plain functions take `db`, so the Postgres races call them with `pg_db`. Nothing here decides a rule: rows are inserted
as the routes would have left them, and the production code is what the tests assert. The request builders return
`call(client)` for `pg_race_harness.double_tap`, with the bodies the admin page and the staff bot send.
"""

import os
from decimal import Decimal

from flask import current_app

from business_app.models.delivery import DeliveryPerson
from business_app.models.payment import Payment
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, PaymentStatus
from staff_bot.api_client import StaffAPIClient
from tests.integration.pg_race_harness import admin_bearer, bearer
from tests.integration.trip_unit_builders import bind, delivery_for, order_with_lines

ADMIN_ASSIGN = "/api/v1/admin/staff/delivery/assign/{}"
ADMIN_REASSIGN = "/api/v1/admin/staff/delivery/reassign/{}"
ADMIN_DELIVERY = "/api/v1/admin/deliveries/{}"
STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
STAFF_PREPARING = "/api/v1/staff/orders/{}/preparing"

_ON_THE_ROAD = (DeliveryStatus.PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED)


def use_suite_redis():
    """`pg_app` is built without the suite's REDIS_URL; a Returned releases stock reservations in Redis."""
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]


def cash_stop(db, product, customer, driver, *, bottles, status, session=None):
    """A `bottles` x `product` cash order of `customer`'s and its delivery at `status`, held by `driver` (None: in the
    pool), bound to the trip `session` (None: never bound), with its PENDING cash payment. Returns the delivery."""
    order = order_with_lines(
        db,
        customer,
        [(product, bottles)],
        status=OrderStatus.OUT_FOR_DELIVERY if status in _ON_THE_ROAD else OrderStatus.CONFIRMED,
        payment_method=PaymentMethod.CASH,
    )
    delivery = delivery_for(db, order, driver, status)
    if session is not None:
        bind(db, session, order, driver)
    db.session.add(
        Payment(
            order_id=order.id,
            user_id=order.user_id,
            payment_method=PaymentMethod.CASH,
            amount=order.total_amount,
            amount_collected=Decimal("0.00"),
            outstanding_amount=order.total_amount,
            currency="UZS",
            status=PaymentStatus.PENDING,
            payment_id=f"PAY-COUNTER-{order.id}",
        )
    )
    db.session.commit()
    return delivery


def set_counters(db, driver_id, **values):
    """The driver's cached counters as the race starts."""
    profile = DeliveryPerson.query.filter_by(user_id=driver_id).one()
    for name, value in values.items():
        setattr(profile, name, value)
    db.session.commit()


def counters_of(db, driver_id):
    """`(current_active_deliveries, total_deliveries, successful_deliveries)` as committed."""
    db.session.expire_all()
    row = DeliveryPerson.query.filter_by(user_id=driver_id).one()
    return row.current_active_deliveries, row.total_deliveries, row.successful_deliveries


# --------------------------------------------------------------------------- #
# The apps' calls
# --------------------------------------------------------------------------- #


def admin_assigns(admin, delivery_id, driver_id):
    """The Deliveries page's Assign (`staffService.assignDelivery`)."""
    headers = admin_bearer(admin)
    body = {"delivery_person_id": driver_id}
    return lambda client: client.post(ADMIN_ASSIGN.format(delivery_id), json=body, headers=headers)


def admin_reassigns(admin, delivery_id, driver_id):
    """The Deliveries page's Reassign (`staffService.reassignDelivery`)."""
    headers = admin_bearer(admin)
    body = {"new_delivery_person_id": driver_id}
    return lambda client: client.put(ADMIN_REASSIGN.format(delivery_id), json=body, headers=headers)


def admin_returns(admin, delivery_id, reason):
    """What Delivery.js `handleUpdateSubmit` sends for a move to Returned: the status, the row's notes, the reason."""
    headers = admin_bearer(admin)
    body = {"status": "returned", "notes": None, "reason": reason}
    return lambda client: client.put(ADMIN_DELIVERY.format(delivery_id), json=body, headers=headers)


def staff_taps(user, delivery_id, status, metadata=None):
    """The staff bot's status tap, with the body `StaffAPIClient` sends."""
    headers = bearer(user)
    body = StaffAPIClient.delivery_status_body(status, metadata)
    return lambda client: client.put(STAFF_STATUS.format(delivery_id), json=body, headers=headers)


def cash_delivered(driver, delivery_id, cash):
    """The bot's Delivered on a cash stop: the cash the driver typed, no empties back."""
    return staff_taps(driver, delivery_id, "delivered", {"cash_collected": cash, "bottles_returned": 0})


def marks_preparing(operator, order_id):
    """The staff bot's "Mark preparing" (`StaffAPIClient.mark_order_preparing`): no body."""
    headers = bearer(operator)
    return lambda client: client.put(STAFF_PREPARING.format(order_id), headers=headers)
