"""Fields the staff bot reads instead of re-deriving a rule (button audit B-17, B-20, B-32).

* B-17: each pool row says whether "Mark preparing" would be accepted (`can_mark_preparing`); the refusal
  on `PUT /staff/orders/<id>/preparing` comes from the same function.
* B-20: `/delivery/active` `route_summary.route_locked` says dispatch has locked the route.
* B-32: `/delivery/stats` says which period it measured.

Each is driven through the route the staff bot calls, with the token and parameters it sends.
"""

from datetime import datetime, timezone

import pytest

from business_app.models.delivery import DeliveryRoute
from shared.enums import DeliveryStatus
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    big,
    delivery_for,
    driver,
    order_with_lines,
    owner,
    staff_headers,
)

pytestmark = pytest.mark.integration

POOL = "/api/v1/staff/delivery/pool"
PREPARING = "/api/v1/staff/orders/{}/preparing"
ACTIVE = "/api/v1/staff/delivery/active"
STATS = "/api/v1/staff/delivery/stats"


def _pool_row(client, driver, delivery):
    response = client.get(
        POOL, query_string={"delivery_id": delivery.id, "include_assigned": "true"}, headers=staff_headers(driver)
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    (row,) = response.get_json()["data"]["items"]
    return row


def test_pool_rows_say_whether_preparing_is_possible(client, db, driver, big, sample_user):
    open_order = order_with_lines(db, sample_user, [(big, 1)])
    open_delivery = delivery_for(db, open_order, None, DeliveryStatus.SCHEDULED)
    failed_order = order_with_lines(db, sample_user, [(big, 1)])
    failed_delivery = delivery_for(db, failed_order, driver, DeliveryStatus.FAILED)

    assert _pool_row(client, driver, open_delivery)["can_mark_preparing"] is True
    assert _pool_row(client, driver, failed_delivery)["can_mark_preparing"] is False

    refused = client.put(PREPARING.format(failed_order.id), headers=staff_headers(driver))
    assert refused.status_code == 400
    body = refused.get_json()
    assert body["error_code"] == "ORDER_AWAITING_NEW_DATE"
    assert body["message"] == (
        f"Order {failed_order.order_number}'s delivery failed and is waiting for a new date; "
        "reschedule it before moving the order forward"
    )


@pytest.mark.parametrize("moved", ["rescheduled", "taken-by-another-driver"])
def test_a_driver_may_mark_preparing_only_an_order_they_can_claim(
    client, db, driver, owner, big, sample_user, operator_auth_headers, moved
):
    """A pool card opened after dispatch moved the order to a later day, or after another driver took it: the order is
    still `confirmed`, but the driver can no longer claim it. Their detail read publishes `can_mark_preparing: false`,
    and the write refuses them from the same function, so a stale 🛠️ prepares nothing. The operator's pool keeps
    today's rule (any confirmed order)."""
    order = order_with_lines(db, sample_user, [(big, 1)])
    if moved == "rescheduled":
        delivery = delivery_for(db, order, None, DeliveryStatus.RESCHEDULED)
    else:
        delivery = delivery_for(db, order, owner, DeliveryStatus.ASSIGNED)

    row = _pool_row(client, driver, delivery)
    assert (row["is_claimable"], row["can_mark_preparing"]) == (False, False)

    refused = client.put(PREPARING.format(order.id), headers=staff_headers(driver))
    assert refused.status_code == 400, refused.get_data(as_text=True)
    body = refused.get_json()
    assert (body["error_code"], body["message"]) == (
        "STAFF_PREPARING_NOT_CLAIMABLE",
        "A driver can only mark an order preparing while they can still accept it",
    )
    db.session.expire_all()
    assert db.session.get(type(order), order.id).status.value == "confirmed"

    operator_row = client.get(
        POOL, query_string={"delivery_id": delivery.id, "include_assigned": "true"}, headers=operator_auth_headers
    ).get_json()["data"]["items"][0]
    assert operator_row["can_mark_preparing"] is True
    accepted = client.put(PREPARING.format(order.id), headers=operator_auth_headers)
    assert accepted.status_code == 200, accepted.get_data(as_text=True)
    assert accepted.get_json()["data"]["status"] == "preparing"


def test_a_driver_marks_preparing_on_an_order_still_in_the_pool(client, db, driver, big, sample_user):
    """The pool card the driver can still claim: published True, and the write takes it, as today."""
    order = order_with_lines(db, sample_user, [(big, 1)])
    delivery = delivery_for(db, order, None, DeliveryStatus.SCHEDULED)

    assert _pool_row(client, driver, delivery)["can_mark_preparing"] is True
    accepted = client.put(PREPARING.format(order.id), headers=staff_headers(driver))
    assert accepted.status_code == 200, accepted.get_data(as_text=True)
    assert accepted.get_json()["data"]["status"] == "preparing"


def test_route_summary_says_locked(client, db, driver):
    unlocked = client.get(ACTIVE, headers=staff_headers(driver))
    assert unlocked.get_json()["data"]["route_summary"]["route_locked"] is False

    db.session.add(
        DeliveryRoute(
            name="r",
            delivery_person_id=driver.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[],
            manual_override=True,
        )
    )
    db.session.commit()

    locked = client.get(ACTIVE, headers=staff_headers(driver))
    assert locked.get_json()["data"]["route_summary"]["route_locked"] is True


def test_stats_echo_their_period(client, db, driver):
    week = client.get(STATS, query_string={"period": "week"}, headers=staff_headers(driver))
    assert week.get_json()["data"]["period"] == "week"

    default = client.get(STATS, headers=staff_headers(driver))
    assert default.get_json()["data"]["period"] == "month"
