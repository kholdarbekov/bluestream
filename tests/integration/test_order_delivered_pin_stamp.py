"""A Delivered copies the address pin onto the order, raw (address-guard follow-ups, Task 3).

Every door that drives an order to DELIVERED reaches the same `_update_status_fields` arm, so each one is driven
through the route its client calls, with the body that client sends. Only Celery publishing is faked.
"""

import pytest

from business_app import db
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.tasks.delivery_tasks import process_delivery_confirmation_task
from shared.enums import DeliveryStatus as S
from shared.enums import OrderStatus
from staff_bot.api_client import StaffAPIClient
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.address_guard_geometry import BASE
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  fixture

pytestmark = pytest.mark.integration

STAFF_STATUS = "/api/v1/staff/delivery/{}/status"
ORDER_STATUS = "/api/v1/admin/orders/{}/status"
BULK = "/api/v1/admin/bulk-actions"
COMPLETE = "/api/v1/delivery/driver/complete/{}"
MY_ADDRESSES = "/api/v1/auth/addresses"
USER_ADDRESSES = "/api/v1/admin/users/{}/addresses"


def _bulk(client, headers, target_type, ids):
    return client.post(
        BULK,
        json={"action": "mark_delivered", "target_type": target_type, "target_ids": ids, "reason": "test"},
        headers=headers,
    )


def _drive(door, app, client, admin_claim_headers, driver, seed, enqueued):
    if door == "driver":
        return client.put(
            STAFF_STATUS.format(seed.delivery_id),
            json=StaffAPIClient.delivery_status_body("delivered"),
            headers=driver_headers(app, driver),
        )
    if door == "admin_orders":
        return client.put(
            ORDER_STATUS.format(seed.order_id),
            json={"status": "delivered"},
            headers=admin_claim_headers,
        )
    if door == "bulk_order":
        return _bulk(client, admin_claim_headers, "order", [seed.order_id])
    if door == "bulk_delivery":
        return _bulk(client, admin_claim_headers, "delivery", [seed.delivery_id])
    response = client.post(
        COMPLETE.format(seed.delivery_id),
        json={"notes": "Handed to the customer", "customer_present": True},
        headers=driver_headers(app, driver),
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    [(_name, args, _kwargs)] = [c for c in enqueued if c[0] == process_delivery_confirmation_task.name]
    process_delivery_confirmation_task(*args)
    return response


@pytest.mark.parametrize("door", ["driver", "admin_orders", "bulk_order", "bulk_delivery", "completion"])
def test_every_delivered_door_stamps_the_address_pin(
    door, app, client, db, user_address, rostered_driver, local_noon, admin_claim_headers, enqueued  # noqa: F811
):
    # Every door needs the driver at the door: a PICKED_UP delivery is refused by all five.
    seed = _seed(user_address, rostered_driver, S.ARRIVED, local_noon.date())

    response = _drive(door, app, client, admin_claim_headers, rostered_driver, seed, enqueued)

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.expire_all()
    order = db.session.get(Order, seed.order_id)
    assert order.status == OrderStatus.DELIVERED
    assert (order.delivered_pin_latitude, order.delivered_pin_longitude) == BASE


def test_a_pinless_address_stamps_nothing(
    app, client, db, user_address, rostered_driver, local_noon, admin_claim_headers  # noqa: F811
):
    user_address.latitude = user_address.longitude = None
    db.session.commit()
    seed = _seed(user_address, rostered_driver, S.ARRIVED, local_noon.date())

    response = client.put(
        ORDER_STATUS.format(seed.order_id), json={"status": "delivered"}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    db.session.expire_all()
    order = db.session.get(Order, seed.order_id)
    assert (order.status, order.delivered_pin_latitude, order.delivered_pin_longitude) == (
        OrderStatus.DELIVERED,
        None,
        None,
    )


def test_the_anchor_is_never_published(client, db, user_address, auth_headers, admin_claim_headers):
    user_address.move_anchor_latitude, user_address.move_anchor_longitude = BASE
    db.session.commit()
    rows = client.get(MY_ADDRESSES, headers=auth_headers).get_json()["data"]["addresses"]
    admin = client.get(USER_ADDRESSES.format(user_address.user_id), headers=admin_claim_headers)
    assert admin.status_code == 200, admin.get_data(as_text=True)
    payload = admin.get_json()["data"]
    admin_rows = payload["addresses"] if isinstance(payload, dict) else payload

    assert rows and admin_rows
    for row in rows + admin_rows:
        assert not [k for k in row if k.startswith(("move_anchor", "delivered_pin"))]
