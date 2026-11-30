"""A refusal about the returnable line names its product, and the driver API returns the refusal's `details`
(spec 2026-11-25 §7.1, Task 5).

Driven through the routes the bot and the driver app call, with their bodies: the staff accept, the staff transfer
send, and the driver API's start and complete. Only the Celery publishes are recorded (`enqueued`).
"""

import pytest

from business_app.services.bottle_tracking_service import BottleTrackingService
from shared.enums import DeliveryStatus
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    bind,
    co_driver,
    delivery_for,
    driver,
    nineteen,
    order_with_lines,
    owner,
    receiver,
    sender,
    small,
    staff_headers,
    strict,
    trip,
)

pytestmark = pytest.mark.integration

ACCEPT = "/api/v1/staff/delivery/accept/{}"
TRANSFERS = "/api/v1/staff/bottles/transfers"
START = "/api/v1/delivery/driver/start-delivery/{}"
COMPLETE = "/api/v1/delivery/driver/complete/{}"


def test_an_accept_short_on_nineteen_names_the_product(app, client, db, monkeypatch, driver, big, sample_user):
    strict(app, monkeypatch, True)
    trip(db, driver, bottles=2)
    d = delivery_for(db, order_with_lines(db, sample_user, [(big, 3)]), None, DeliveryStatus.SCHEDULED)

    r = client.post(ACCEPT.format(d.id), headers=staff_headers(driver))

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "BOTTLE_SESSION_CAPACITY_EXCEEDED"
    assert body["details"] == {
        "product_id": big.id,
        "product_name": "19 Litr suv",
        "available": 2,
        "required": 3,
        "shortfall": 1,
        "validation_errors": [],
    }


def test_an_over_cap_full_send_names_the_product(client, db, sender, receiver, big):
    trip(db, sender, bottles=10)

    r = client.post(
        TRANSFERS,
        json={"receiver_driver_id": receiver.id, "full_quantity": 11, "empty_quantity": 0},
        headers=staff_headers(sender),
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "BOTTLE_TRANSFER_EXCEEDS_INVENTORY"
    assert body["details"] == {
        "kind": "full",
        "product_id": big.id,
        "product_name": "19 Litr suv",
        "requested": 11,
        "available": 10,
        "validation_errors": [],
    }


def test_an_over_cap_empty_send_names_no_product(client, db, sender, receiver, big):
    trip(db, sender, bottles=10, collected=2)

    r = client.post(
        TRANSFERS,
        json={"receiver_driver_id": receiver.id, "full_quantity": 0, "empty_quantity": 3},
        headers=staff_headers(sender),
    )

    assert r.status_code == 400, r.get_data(as_text=True)
    assert r.get_json()["details"] == {"kind": "empty", "requested": 3, "available": 2, "validation_errors": []}


def test_a_nineteen_short_with_no_returnable_product_uses_the_generic_name(
    app, client, db, monkeypatch, driver, big, sample_user
):
    """Two returnable products share the trip's bottle columns: the line takes the lowest id and the generic name."""
    from business_app.models.product import Product

    strict(app, monkeypatch, True)
    other = Product(
        name="20 Litr suv",
        category_id=big.category_id,
        size="19L",
        base_price=big.base_price,
        stock_quantity=10,
        tracks_returnable_bottles=True,
        returnable_bottles_per_unit=1,
        is_active=True,
    )
    db.session.add(other)
    db.session.commit()
    head = BottleTrackingService.returnable_line_head()
    trip(db, driver, bottles=1)
    d = delivery_for(db, order_with_lines(db, sample_user, [(big, 2)]), None, DeliveryStatus.SCHEDULED)

    r = client.post(ACCEPT.format(d.id), headers=staff_headers(driver))

    details = r.get_json()["details"]
    assert (details["product_id"], details["product_name"]) == (big.id, head.product_name)
    assert head.product_id == big.id and head.product_name != "19 Litr suv"


def _unit_short_start(db, driver, small, sample_user):
    """A trip of 6 x 10 L with a stop on the way that holds 4, and an assigned stop that wants 4 more."""
    trip(db, driver, units={small.id: 6})
    on_the_way = order_with_lines(db, sample_user, [(small, 4)])
    delivery_for(db, on_the_way, driver, DeliveryStatus.IN_TRANSIT)
    return order_with_lines(db, sample_user, [(small, 4)])


def test_start_returns_the_refusal_details(app, client, db, monkeypatch, driver, small, sample_user):
    strict(app, monkeypatch, True)
    order = _unit_short_start(db, driver, small, sample_user)
    d = delivery_for(db, order, driver, DeliveryStatus.ASSIGNED)

    r = client.post(START.format(d.id), headers=staff_headers(driver))

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "BOTTLE_SESSION_CAPACITY_EXCEEDED"
    assert body["details"] == {
        "product_id": small.id,
        "product_name": "10 Litr suv",
        "available": 2,
        "required": 4,
        "shortfall": 2,
    }


def test_complete_returns_the_refusal_details(app, client, db, monkeypatch, driver, small, sample_user):
    """An Arrived stop is already promised, so the real guard never counts it again; the guard's refusal is raised
    from the real capacity check (the same unit shortfall) to drive the route's answer."""
    strict(app, monkeypatch, True)
    order = _unit_short_start(db, driver, small, sample_user)
    d = delivery_for(db, order, driver, DeliveryStatus.ARRIVED)
    service = BottleTrackingService()

    def refuse(delivery, *, to_status, enforce_capacity=True):
        session = service.get_effective_session(driver.id)
        service.assert_order_within_session_capacity(
            session, service.trip_units_for_order(delivery.order), exclude_delivery_id=delivery.id
        )

    monkeypatch.setattr(BottleTrackingService, "assert_driver_can_progress_delivery", lambda self, *a, **k: refuse(*a, **k))

    r = client.post(COMPLETE.format(d.id), json={"notes": "done"}, headers=staff_headers(driver))

    assert r.status_code == 400, r.get_data(as_text=True)
    body = r.get_json()
    assert body["error_code"] == "BOTTLE_SESSION_CAPACITY_EXCEEDED"
    assert body["details"] == {
        "product_id": small.id,
        "product_name": "10 Litr suv",
        "available": 2,
        "required": 4,
        "shortfall": 2,
    }
