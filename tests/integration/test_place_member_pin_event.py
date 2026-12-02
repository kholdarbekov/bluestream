"""A place member's pin move lands on the place's trail (address-guard follow-ups, Task 8, owner answer Q5-a = yes).

Every path that moves a saved address's pin goes through `AddressPinService.apply_pin_change`, which adds one
`move_place_member_pin` event in the move's own transaction when the address is a place member: the admin Users page
edit, the customer's Move, the try-out conversion's first pin and the outlet's Move pin. The place detail publishes
`pin_move` on that event and `None` on every other.

Driven through the HTTP routes the clients call, with the bodies they send; the post-commit seams are recorded.
"""

import pytest

from business_app import db
from business_app.models.customer_link import CustomerLinkEvent
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.address_guard_service import as_point, distance_m
from business_app.services.customer_link_service import CustomerLinkService
from shared.enums import DeliveryStatus as S
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.sales_pay_builders import make_outlet
from tests.integration.test_address_duplicate_guard_e2e import (  # noqa: F401  fixture `uy`
    ADMIN_ADDRESSES,
    MOVE,
    _converted,
    _saved,
    _stored_pin,
    uy,
    web_move_body,
)
from tests.integration.test_admin_order_address_change import address_fanout  # noqa: F401  fixture
from tests.integration.test_admin_order_reschedule import (  # noqa: F401  fixtures
    _seed,
    audit_events,
    rostered_driver,
)
from tests.integration.test_outlet_held_address_pin import outlet_held
from tests.unit._scope_money_helpers import make_place_group

pytestmark = pytest.mark.integration

EVENT = "move_place_member_pin"
PLACE = "/api/v1/admin/place-groups/{}"
MOVE_PIN = "/api/v1/admin/sales/outlets/{}/pin"


def _events():
    return CustomerLinkEvent.query.filter_by(event_type=EVENT).order_by(CustomerLinkEvent.id).all()


def _edit(client, headers, address, **body):
    return client.put(f"{ADMIN_ADDRESSES.format(address.user_id)}/{address.id}", json=body, headers=headers)


@pytest.fixture
def place(uy, sample_user, second_sample_user):  # noqa: F811
    """`uy` and a coworker's address in one place."""
    other = _saved(second_sample_user, at(2000), full_address="Ofis 9")
    group = make_place_group(db, uy, other)
    return group


def test_the_place_detail_publishes_the_pin_move(client, admin_claim_headers, admin_user, uy, place):  # noqa: F811
    target = at(30)
    moved = _edit(client, admin_claim_headers, uy, latitude=target[0], longitude=target[1])
    assert moved.status_code == 200, moved.get_data(as_text=True)
    expected_m = round(distance_m(as_point(*BASE), as_point(*target)))

    response = client.get(PLACE.format(place.id), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    events = response.get_json()["data"]["events"]
    assert events[0]["event_type"] == EVENT
    assert events[0]["pin_move"] == {"address_id": uy.id, "pin_moved_m": expected_m}
    assert all(event["pin_move"] is None for event in events[1:])
    [event] = _events()
    assert event.reason == f"[group {place.id}]"
    assert event.acting_admin_id == admin_user.id
    assert event.member_user_ids == [uy.user_id]
    assert event.event_metadata == {
        "address_id": uy.id,
        "pin_moved_m": expected_m,
        "actor_user_id": admin_user.id,
        "by": "staff",
    }


@pytest.mark.parametrize("case", ["detail_only", "same_pin", "ungrouped"])
def test_no_event_when_nothing_moves_or_the_address_is_not_a_member(
    client, admin_claim_headers, uy, place, sample_user, case  # noqa: F811
):
    if case == "ungrouped":
        loose = _saved(sample_user, at(500), full_address="Yolg'iz 1")
        body, address, new_pin = {"latitude": at(530)[0], "longitude": at(530)[1]}, loose, at(530)
    elif case == "same_pin":
        body, address, new_pin = {"latitude": BASE[0], "longitude": BASE[1]}, uy, BASE
    else:
        body, address, new_pin = {"landmark": "blue gate"}, uy, BASE

    response = _edit(client, admin_claim_headers, address, **body)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stored_pin(address.id) == pytest.approx(new_pin)
    assert _events() == []


def test_a_tryout_first_pin_of_a_pinless_member_records_one_event(
    client, admin_claim_headers, admin_user, sample_user, second_sample_user, sample_product  # noqa: F811
):
    pinless = _saved(sample_user, None, full_address="Guruh uyi 5")
    group = make_place_group(db, pinless, _saved(second_sample_user, at(2000)))
    point = at(300)

    response = _converted(client, admin_claim_headers, sample_user, sample_product, point=point, line="Guruh uyi 5")

    assert response.status_code == 200, response.get_data(as_text=True)
    [event] = _events()
    assert event.reason == f"[group {group.id}]"
    assert event.event_metadata == {
        "address_id": pinless.id,
        "pin_moved_m": None,
        "actor_user_id": admin_user.id,
        "by": "staff",
    }


def test_a_failing_event_write_rolls_the_move_back(
    client, admin_claim_headers, uy, place, monkeypatch, rostered_driver, local_noon  # noqa: F811
):
    seeded = _seed(uy, rostered_driver, S.PICKED_UP, local_noon.date())

    def _boom(self, address, *, actor, pin_moved_m, by_staff):
        raise RuntimeError("event write failed")

    monkeypatch.setattr(CustomerLinkService, "record_place_member_pin_move", _boom)

    response = _edit(client, admin_claim_headers, uy, latitude=at(30)[0], longitude=at(30)[1])

    assert response.status_code == 500, response.get_data(as_text=True)
    assert _stored_pin(uy.id) == pytest.approx(BASE)
    db.session.expire_all()
    assert db.session.get(Order, seeded.order_id).delivery_address_id == uy.id
    assert _events() == []


def test_a_customer_move_of_an_own_place_member_is_recorded(client, auth_headers, uy, sample_user):  # noqa: F811
    sibling = _saved(sample_user, at(3000), full_address="Ikkinchi 2")
    group = make_place_group(db, uy, sibling)
    target = at(30)

    response = client.post(MOVE.format(uy.id), json=web_move_body(target), headers=auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    [event] = _events()
    assert event.acting_admin_id is None
    assert event.reason == f"[group {group.id}]"
    assert event.member_user_ids == [sample_user.id]
    assert event.event_metadata == {
        "address_id": uy.id,
        "pin_moved_m": round(distance_m(as_point(*BASE), as_point(*target))),
        "actor_user_id": sample_user.id,
        "by": "customer",
    }


def test_an_outlet_move_pin_of_a_member_is_recorded(
    client, admin_claim_headers, admin_user, uy, place, sample_user  # noqa: F811
):
    outlet = outlet_held(uy, sample_user)
    target = at(100)

    response = client.put(
        MOVE_PIN.format(outlet.id), json={"latitude": target[0], "longitude": target[1]}, headers=admin_claim_headers
    )

    assert response.status_code == 200, response.get_data(as_text=True)
    [event] = _events()
    assert event.reason == f"[group {place.id}]"
    assert event.event_metadata == {
        "address_id": uy.id,
        "pin_moved_m": round(distance_m(as_point(*BASE), as_point(*target))),
        "actor_user_id": admin_user.id,
        "by": "staff",
    }
