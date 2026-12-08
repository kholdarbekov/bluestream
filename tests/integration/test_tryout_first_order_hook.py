"""A try-out customer's first order picks up the trial bottles (spec 2026-12-08 §1.1, §1.2).

When an account places its first order ever, each handed-off, pending try-out whose contact phone is the account's
moves its trial bottles onto the account's normal bottle balance; one with no outlet is converted to the account too.
Driven through the routes that place orders: the customer's own (`POST /api/v1/orders/`, the bot and the website), the
admin Orders page's create (`POST /api/v1/admin/orders`) and the operator bot's phone order
(`POST /api/v1/staff/operator/orders`). The driver's door card and Delivered tap are the
staff routes the staff bot calls.
"""

import logging
from decimal import Decimal
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.bottle import BottleLedger, DriverBottleSession
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.sales import Outlet
from business_app.models.shared_place_case import SharedPlaceCase
from business_app.models.tryout import ProductTryout, TryoutBottleLedger, TryoutTask
from business_app.models.user import UserAddress
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services import tryout_service
from business_app.services.tryout_service import TryoutService
from shared.enums import (
    BottleLedgerEventType,
    TryoutBottleLedgerEventType,
    TryoutOutcome,
    TryoutStatus,
    TryoutTaskStatus,
    TryoutTaskType,
)
from staff_bot.api_client import StaffAPIClient
from tests.integration.reorder_reminder_builders import captured_logs
from tests.integration.tier_discount_factory import post_order, verify_phone
from tests.unit.test_tryout_service import _build_payload

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/admin/orders"
ORDER_STATUS = "/api/v1/admin/orders/{}/status"
ASSIGN = "/api/v1/admin/staff/delivery/assign/{}"
PHONE_ORDER = "/api/v1/staff/operator/orders"
ACTIVE = "/api/v1/staff/delivery/active"
STATUS = "/api/v1/staff/delivery/{}/status"

# The try-out's pin and written line; a point ~5.5 km away (never the same place).
SNAP_LAT, SNAP_LNG = 41.320000, 69.280000
FAR_LAT, FAR_LNG = 41.360000, 69.240000
SNAP_LINE = "12 Sample Street"


@pytest.fixture
def returnable_product(db, sample_product):
    sample_product.is_tryout_eligible = True
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = Decimal("1.00")
    sample_product.stock_quantity = 50
    db.session.commit()
    return sample_product


@pytest.fixture
def home(db, sample_user):
    """The customer's own address at the try-out's place (same pin, same line)."""
    return _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)


def _address(db, user_id, *, line, lat, lng, is_default=False):
    address = UserAddress(
        user_id=user_id,
        title="Saved",
        full_address=line,
        street_address=line,
        city="Tashkent",
        latitude=lat,
        longitude=lng,
        is_default=is_default,
    )
    db.session.add(address)
    db.session.commit()
    return address


def _tryout(db, product, actor_id, phone, *, quantity=2, outlet_id=None):
    """A handed-off try-out of `quantity` returnable units at SNAP for the contact `phone` (SETUP)."""
    payload = _build_payload(product.id, quantity=quantity)
    payload["address"]["latitude"] = SNAP_LAT
    payload["address"]["longitude"] = SNAP_LNG
    payload["trial_contact"]["phone"] = phone
    tryout = TryoutService.create_tryout(payload, actor_id, source="admin")
    if outlet_id is not None:
        tryout.outlet_id = outlet_id
        db.session.commit()
    return tryout.id


def _place(client, headers, user_id, address_id, product, quantity=2):
    """The admin Orders page's create modal (2 units: the minimum order amount is above one)."""
    response = client.post(
        ORDERS,
        json={
            "user_id": user_id,
            "delivery_address_id": address_id,
            "payment_method": "cash",
            "delivery_notes": "",
            "items": [{"product_id": product.id, "quantity": quantity}],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]["order"]["id"]


def _bearer(user):
    return {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}", "Content-Type": "application/json"}


def _fresh(db, tryout_id):
    db.session.expire_all()
    return db.session.get(ProductTryout, tryout_id)


def _transfer_rows():
    return BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).all()


def _pickups(tryout_id):
    return TryoutTask.query.filter_by(tryout_id=tryout_id, task_type=TryoutTaskType.PICKUP).all()


def _assert_untouched(db, tryout_id):
    tryout = _fresh(db, tryout_id)
    assert tryout.first_order_id is None
    assert tryout.outcome == TryoutOutcome.PENDING
    assert tryout.converted_user_id is None
    assert tryout.status == TryoutStatus.ACTIVE
    assert [task.status for task in _pickups(tryout_id)] == [TryoutTaskStatus.OPEN]
    assert _transfer_rows() == []


def _to_driver(client, admin_headers, order_id, driver):
    """The admin confirms the order and assigns its delivery to `driver` (the Orders and Deliveries pages)."""
    confirmed = client.put(ORDER_STATUS.format(order_id), json={"status": "confirmed"}, headers=admin_headers)
    assert confirmed.status_code == 200, confirmed.get_json()
    delivery = Delivery.query.filter_by(order_id=order_id).one()
    assigned = client.post(ASSIGN.format(delivery.id), json={"delivery_person_id": driver.id}, headers=admin_headers)
    assert assigned.status_code == 200, assigned.get_json()
    return delivery.id


def _door_card(client, driver, delivery_id):
    response = client.get(ACTIVE, headers=_bearer(driver))
    assert response.status_code == 200, response.get_json()
    (card,) = [item for item in response.get_json()["data"]["items"] if item["delivery_id"] == delivery_id]
    return card


def _converted_first_order(client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product):
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)
    order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)
    return tryout_id, order_id


def test_first_order_converts_and_moves_bottles(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    tryout_id, order_id = _converted_first_order(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
    )

    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
    (row,) = _transfer_rows()
    assert (row.user_id, row.address_id, row.quantity) == (sample_user.id, home.id, Decimal("2"))
    tryout = _fresh(db, tryout_id)
    assert tryout.outcome == TryoutOutcome.CONVERTED
    assert tryout.status == TryoutStatus.CLOSED
    assert tryout.first_order_id == order_id
    assert tryout.converted_user_id == sample_user.id
    assert tryout.converted_at is not None
    assert [task.status for task in _pickups(tryout_id)] == [TryoutTaskStatus.CANCELLED]
    # The account's default address is never changed by the hook.
    assert UserAddress.query.filter_by(user_id=sample_user.id, is_default=True).one().id == home.id

    delivery_id = _to_driver(client, admin_claim_headers, order_id, second_delivery_driver)
    card = _door_card(client, second_delivery_driver, delivery_id)
    assert card["customer_bottle_balance"] == 2
    assert card["tryout_bottles_in_balance"] == 2


def test_outlet_tryout_moves_bottles_not_converted(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    outlet = Outlet(name="Oasis market", outlet_type="grocery_store", stage="trial", onboarded_by_user_id=admin_user.id)
    db.session.add(outlet)
    db.session.commit()
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone, outlet_id=outlet.id)

    order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    tryout = _fresh(db, tryout_id)
    assert tryout.outcome == TryoutOutcome.PENDING
    assert tryout.first_order_id == order_id
    assert tryout.converted_user_id is None
    assert tryout.converted_at is None
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
    assert [task.status for task in _pickups(tryout_id)] == [TryoutTaskStatus.CANCELLED]


def test_two_tryouts_both_transfer(client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product):
    first = _tryout(db, returnable_product, admin_user.id, sample_user.phone, quantity=2)
    second = _tryout(db, returnable_product, admin_user.id, sample_user.phone, quantity=1)

    order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    assert BottleTrackingService.get_place_balance(home.id) == Decimal("3")
    for tryout_id in (first, second):
        tryout = _fresh(db, tryout_id)
        assert (tryout.outcome, tryout.first_order_id, tryout.converted_user_id) == (
            TryoutOutcome.CONVERTED,
            order_id,
            sample_user.id,
        )
    assert len(_transfer_rows()) == 2


def test_existing_customer_order_does_nothing(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    earlier = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)
    cancelled = client.put(
        ORDER_STATUS.format(earlier),
        json={"status": "cancelled", "notes": "", "reason": "Customer changed their mind"},
        headers=admin_claim_headers,
    )
    assert cancelled.status_code == 200, cancelled.get_json()
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)

    _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    _assert_untouched(db, tryout_id)
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("0")


def test_second_order_does_nothing_more(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    tryout_id, order_id = _converted_first_order(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
    )
    # A second try-out handed off after the first order: the account is no longer new, so it is left alone.
    later = _tryout(db, returnable_product, admin_user.id, sample_user.phone, quantity=1)

    _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    assert _fresh(db, tryout_id).first_order_id == order_id
    assert len(_transfer_rows()) == 1
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
    assert _fresh(db, later).first_order_id is None
    assert _fresh(db, later).outcome == TryoutOutcome.PENDING


def test_other_place_order_keeps_bottles_at_tryout_address(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    office = _address(db, sample_user.id, line="Far Office 9", lat=FAR_LAT, lng=FAR_LNG)
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)

    _place(client, admin_claim_headers, sample_user.id, office.id, returnable_product)

    assert BottleTrackingService.get_place_balance(office.id) == Decimal("0")
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
    assert _fresh(db, tryout_id).outcome == TryoutOutcome.CONVERTED


def test_cancelled_first_order_keeps_conversion(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    tryout_id, order_id = _converted_first_order(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
    )

    cancelled = client.put(
        ORDER_STATUS.format(order_id),
        json={"status": "cancelled", "notes": "", "reason": "Customer changed their mind"},
        headers=admin_claim_headers,
    )

    assert cancelled.status_code == 200, cancelled.get_json()
    assert db.session.get(Order, order_id).status.value == "cancelled"
    tryout = _fresh(db, tryout_id)
    assert (tryout.outcome, tryout.first_order_id) == (TryoutOutcome.CONVERTED, order_id)
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")


def test_hook_failure_keeps_order(
    client, db, caplog, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)

    with patch.object(
        TryoutService, "transfer_trial_bottles_to_customer", side_effect=RuntimeError("boom")
    ) as transfer, captured_logs(caplog, tryout_service.logger, logging.WARNING):
        order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    assert transfer.call_count == 1
    assert db.session.get(Order, order_id) is not None
    (record,) = [r for r in caplog.records if r.name == tryout_service.logger.name]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == f"[TRYOUT] first-order hook failed tryout={tryout_id} order={order_id}"
    assert record.exc_info is not None
    _assert_untouched(db, tryout_id)
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("0")


def test_phone_order_triggers_hook(
    client, db, operator_auth_headers, operator_user, admin_user, sample_user, home, returnable_product
):
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)

    response = client.post(
        PHONE_ORDER,
        json={
            "client_id": sample_user.id,
            "items": [{"product_id": returnable_product.id, "quantity": 2}],
            "delivery_address_id": home.id,
            "payment_method": "cash",
            "delivery_notes": None,
        },
        headers=operator_auth_headers,
    )

    assert response.status_code in (200, 201), response.get_json()
    order = Order.query.filter_by(user_id=sample_user.id).one()
    assert order.created_by_staff_id == operator_user.id
    tryout = _fresh(db, tryout_id)
    assert (tryout.outcome, tryout.first_order_id, tryout.converted_user_id) == (
        TryoutOutcome.CONVERTED,
        order.id,
        sample_user.id,
    )
    (row,) = _transfer_rows()
    assert (row.address_id, row.quantity) == (home.id, Decimal("2"))
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")


def test_delivered_first_order_return_opens_no_case(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    _, order_id = _converted_first_order(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
    )
    delivery_id = _to_driver(client, admin_claim_headers, order_id, second_delivery_driver)
    # SETUP: the driver's trip (the staff bot's Load bottles).
    BottleTrackingService().open_bottle_session(
        second_delivery_driver.id, bottles_loaded=10, actor_user_id=admin_user.id
    )
    db.session.commit()
    session = DriverBottleSession.query.filter_by(driver_user_id=second_delivery_driver.id).one()
    collected_before = session.bottles_collected_from_customers or 0
    total = float(db.session.get(Order, order_id).total_amount)

    for step in ("picked_up", "in_transit", "arrived"):
        moved = client.put(
            STATUS.format(delivery_id), json=StaffAPIClient.delivery_status_body(step), headers=_bearer(second_delivery_driver)
        )
        assert moved.status_code == 200, (step, moved.get_json())
    delivered = client.put(
        STATUS.format(delivery_id),
        json=StaffAPIClient.delivery_status_body("delivered", {"bottles_returned": 2, "cash_collected": total}),
        headers=_bearer(second_delivery_driver),
    )

    assert delivered.status_code == 200, delivered.get_json()
    db.session.expire_all()
    # The two trial bottles came back; the two full bottles this order delivered stay with the customer.
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
    session = db.session.get(DriverBottleSession, session.id)
    assert session.bottles_collected_from_customers == collected_before + 2
    assert SharedPlaceCase.query.count() == 0


def test_admin_tryout_detail_shows_the_first_order_and_awaiting_approval(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    """The admin page's GET: an outlet try-out with its first order placed is 'ready to approve'."""
    outlet = Outlet(name="Oasis market", outlet_type="grocery_store", stage="trial", onboarded_by_user_id=admin_user.id)
    db.session.add(outlet)
    db.session.commit()
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone, outlet_id=outlet.id)

    before = client.get(f"/api/v1/admin/tryouts/{tryout_id}", headers=admin_claim_headers).get_json()["data"]["tryout"]
    assert before["awaiting_approval"] is False
    assert before["first_order"] is None

    order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    response = client.get(f"/api/v1/admin/tryouts/{tryout_id}", headers=admin_claim_headers)
    assert response.status_code == 200
    body = response.get_json()["data"]["tryout"]
    order = db.session.get(Order, order_id)
    assert body["awaiting_approval"] is True
    assert body["first_order"]["id"] == order_id
    assert body["first_order"]["order_number"] == order.order_number
    assert body["first_order"]["created_at"]


def test_converted_tryout_is_not_awaiting_approval(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)
    order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    body = client.get(f"/api/v1/admin/tryouts/{tryout_id}", headers=admin_claim_headers).get_json()["data"]["tryout"]
    assert body["awaiting_approval"] is False
    assert body["first_order"]["id"] == order_id


# --------------------------------------------------------------------------------------------------------------------
# The customer's own order: the bot and website path (spec 2026-12-08 Tests, the headline case)
# --------------------------------------------------------------------------------------------------------------------


def test_customer_first_order_converts_and_moves_bottles(
    app, client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    """`POST /api/v1/orders/` with the customer's own token, the body the bot and the website send. No staff placed
    it, so the conversion and both ledgers carry no actor."""
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)
    verify_phone(db, sample_user)

    response = post_order(
        app, _bearer(sample_user), product_id=returnable_product.id, address_id=home.id, payment_method="cash"
    )

    assert response.status_code == 201, response.get_json()
    order_id = response.get_json()["data"]["order"]["id"]
    order = db.session.get(Order, order_id)
    assert order.created_by_staff_id is None
    tryout = _fresh(db, tryout_id)
    assert tryout.outlet_id is None
    assert (tryout.outcome, tryout.status, tryout.first_order_id, tryout.converted_user_id) == (
        TryoutOutcome.CONVERTED,
        TryoutStatus.CLOSED,
        order_id,
        sample_user.id,
    )
    assert tryout.converted_at is not None
    assert [task.status for task in _pickups(tryout_id)] == [TryoutTaskStatus.CANCELLED]
    (moved,) = TryoutBottleLedger.query.filter_by(
        tryout_id=tryout_id, event_type=TryoutBottleLedgerEventType.TRANSFER
    ).all()
    assert (moved.product_id, moved.units, moved.actor_user_id) == (returnable_product.id, Decimal("2"), None)
    (row,) = _transfer_rows()
    assert (row.user_id, row.address_id, row.quantity, row.actor_user_id) == (
        sample_user.id,
        home.id,
        Decimal("2"),
        None,
    )
    assert row.idempotency_key == f"tryout_transfer:{tryout_id}"
    assert moved.entry_metadata == {"bottle_ledger_id": row.id}
    assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")

    delivery_id = _to_driver(client, admin_claim_headers, order_id, second_delivery_driver)
    card = _door_card(client, second_delivery_driver, delivery_id)
    assert (card["customer_bottle_balance"], card["tryout_bottles_in_balance"]) == (2, 2)


# --------------------------------------------------------------------------------------------------------------------
# A pickup task the transfer cancelled stays cancelled (the staff bot's and the admin page's task writes)
# --------------------------------------------------------------------------------------------------------------------

ACCEPT_TASK = "/api/v1/staff/tryout-tasks/{}/accept"
RECORD_PICKUP = "/api/v1/staff/tryout-tasks/{}/record-pickup"
ASSIGN_TASK = "/api/v1/admin/tryout-tasks/{}/assign"
COMPLETE_TASK = "/api/v1/admin/tryout-tasks/{}/complete"


def _cancelled_pickup(client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, driver):
    """The likely real case: a driver already holds the pickup when the customer's first order moves the bottles.
    Returns `(tryout_id, task)` with the task cancelled by the real transfer."""
    tryout_id = _tryout(db, returnable_product, admin_user.id, sample_user.phone)
    (task,) = _pickups(tryout_id)
    accepted = client.post(ACCEPT_TASK.format(task.id), headers=_bearer(driver))
    assert accepted.status_code == 200, accepted.get_json()
    _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)
    db.session.expire_all()
    task = db.session.get(TryoutTask, task.id)
    assert (task.status, task.assigned_driver_user_id) == (TryoutTaskStatus.CANCELLED, driver.id)
    return tryout_id, task


def _still_cancelled(db, tryout_id, task_id, driver):
    db.session.expire_all()
    task = db.session.get(TryoutTask, task_id)
    assert (task.status, task.assigned_driver_user_id) == (TryoutTaskStatus.CANCELLED, driver.id)
    assert task.completed_at is None
    pickups = TryoutBottleLedger.query.filter_by(tryout_id=tryout_id, event_type=TryoutBottleLedgerEventType.PICKUP)
    assert pickups.count() == 0
    assert _fresh(db, tryout_id).status == TryoutStatus.CLOSED


def _refused_cancelled(response):
    assert response.status_code == 409, response.get_json()
    assert response.get_json()["error_code"] == "TRYOUT_TASK_CANCELLED"


def test_driver_accept_on_a_cancelled_pickup_is_refused(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    tryout_id, task = _cancelled_pickup(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
    )

    _refused_cancelled(client.post(ACCEPT_TASK.format(task.id), headers=_bearer(second_delivery_driver)))

    _still_cancelled(db, tryout_id, task.id, second_delivery_driver)


def test_driver_pickup_on_a_cancelled_pickup_is_refused(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    """The staff bot's pickup screen, drawn before the order: the body `TryoutHandler` sends."""
    tryout_id, task = _cancelled_pickup(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
    )
    response = client.post(
        RECORD_PICKUP.format(task.id),
        json={"pickups": [{"product_id": returnable_product.id, "units": 2}]},
        headers=_bearer(second_delivery_driver),
    )

    _refused_cancelled(response)
    _still_cancelled(db, tryout_id, task.id, second_delivery_driver)


def test_admin_assign_and_complete_on_a_cancelled_pickup_are_refused(
    client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
):
    """The Tryouts page's Assign and Complete on a task the first order cancelled."""
    tryout_id, task = _cancelled_pickup(
        client, db, admin_claim_headers, admin_user, sample_user, home, returnable_product, second_delivery_driver
    )

    _refused_cancelled(
        client.put(
            ASSIGN_TASK.format(task.id),
            json={"assigned_driver_user_id": second_delivery_driver.id},
            headers=admin_claim_headers,
        )
    )
    _refused_cancelled(
        client.post(
            COMPLETE_TASK.format(task.id),
            json={"pickups": [{"product_id": returnable_product.id, "units": 2}]},
            headers=admin_claim_headers,
        )
    )

    _still_cancelled(db, tryout_id, task.id, second_delivery_driver)


# --------------------------------------------------------------------------------------------------------------------
# A skipped hook says so
# --------------------------------------------------------------------------------------------------------------------


def test_not_first_order_with_open_tryouts_logs_the_skip(
    client, db, caplog, admin_claim_headers, admin_user, sample_user, home, returnable_product
):
    """Once skipped, a try-out is never auto-handled: the INFO line (ids only) is how an admin learns to Convert."""
    earlier = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)
    first = _tryout(db, returnable_product, admin_user.id, sample_user.phone)
    second = _tryout(db, returnable_product, admin_user.id, sample_user.phone, quantity=1)

    with captured_logs(caplog, tryout_service.logger, logging.INFO):
        order_id = _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    records = [r for r in caplog.records if r.name == tryout_service.logger.name]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (
            logging.INFO,
            f"[TRYOUT] first-order hook skipped: not the account's first order order={order_id} "
            f"user={sample_user.id} earlier_order={earlier} tryouts=[{first}, {second}]",
        )
    ]
    for tryout_id in (first, second):
        assert _fresh(db, tryout_id).first_order_id is None


def test_not_first_order_without_tryouts_logs_nothing(
    client, db, caplog, admin_claim_headers, sample_user, home, returnable_product
):
    _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    with captured_logs(caplog, tryout_service.logger, logging.INFO):
        _place(client, admin_claim_headers, sample_user.id, home.id, returnable_product)

    assert [r for r in caplog.records if r.name == tryout_service.logger.name] == []
