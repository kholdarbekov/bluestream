"""Linked phone accounts of one person are one customer for the shared-place pin rule (spec 2026-11-23 §4.1, Q2),
end to end: an admin groups and links through the admin routes, and the customer reads and moves through every
customer pin door, with the bodies the clients really send.

`CUSTOMER_DOORS` and `move_through` are every customer door that can move a saved address's pin; later tasks import
them so each customer pin rule is driven through all of them.
"""

from types import SimpleNamespace

import pytest

from business_app import db
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.reorder_reminder_builders import make_customer
from tests.integration.test_address_duplicate_guard_e2e import (
    CREATE,
    LEGACY,
    MOVE,
    WEB_EDIT,
    _saved,
    _stored_pin,
    bot_pin_body,
)

pytestmark = pytest.mark.integration

# The customer doors that move a saved address's pin: the bot's and the website's Move, the website's edit (the
# wizard's full body) and the legacy edit.
CUSTOMER_DOORS = ("move", "auth_put", "legacy_put")

PLACE_GROUPS = "/api/v1/admin/place-groups"
LINK = "/api/v1/admin/users/{}/link"
UNLINK = "/api/v1/admin/users/{}/unlink"


def move_through(client, door: str, address_id: int, point, headers):
    """Move the address's pin to `point` ((lat, lng)) through one of `CUSTOMER_DOORS`, with the body its client sends:
    the Move's placed pin, the website wizard's full edit body, or the legacy edit's bare pin."""
    latitude, longitude = point
    if door == "move":
        return client.post(
            MOVE.format(address_id),
            json={"latitude": latitude, "longitude": longitude, "point_source": "map_pin"},
            headers=headers,
        )
    if door == "auth_put":
        return client.put(
            f"{CREATE}/{address_id}", json={**WEB_EDIT, "latitude": latitude, "longitude": longitude}, headers=headers
        )
    if door == "legacy_put":
        return client.put(f"{LEGACY}{address_id}", json={"latitude": latitude, "longitude": longitude}, headers=headers)
    raise ValueError(f"unknown customer door: {door!r}")


@pytest.fixture
def place(client, admin_claim_headers, auth_headers, sample_user, second_sample_user):
    """`ua`'s `a1` at the base pin and `ub`'s `a2` 3 m away, grouped by an admin; the accounts are not linked yet.
    `ua` is the signed-in customer (`auth_headers`)."""
    a1 = _saved(sample_user, BASE)
    a2 = _saved(second_sample_user, at(3))
    grouped = client.post(
        PLACE_GROUPS, json={"addressIds": [a1.id, a2.id], "reason": "same flat"}, headers=admin_claim_headers
    )
    assert grouped.status_code == 201, grouped.get_data(as_text=True)
    return SimpleNamespace(
        ua=sample_user.id,
        ub=second_sample_user.id,
        a1=a1.id,
        a2=a2.id,
        gid=grouped.get_json()["data"]["place_group_id"],
        admin=admin_claim_headers,
        ua_headers=auth_headers,
    )


def _link(client, w):
    linked = client.post(
        LINK.format(w.ua), json={"secondaryUserId": w.ub, "reason": "one person, two SIMs"}, headers=w.admin
    )
    assert linked.status_code == 201, linked.get_data(as_text=True)


def _unlink(client, w):
    unlinked = client.post(UNLINK.format(w.ub), json={"reason": "different people"}, headers=w.admin)
    assert unlinked.status_code == 200, unlinked.get_data(as_text=True)


@pytest.fixture
def linked(client, place):
    """`place`, with `ua` and `ub` linked by an admin as one person."""
    _link(client, place)
    return place


def _published_refusal(client, w, address_id):
    """The `pin_move_refusal` `GET /auth/addresses` publishes to `ua` for the address."""
    listed = client.get(CREATE, headers=w.ua_headers)
    assert listed.status_code == 200, listed.get_data(as_text=True)
    return {row["id"]: row["pin_move_refusal"] for row in listed.get_json()["data"]["addresses"]}[address_id]


def _assert_refused_as_shared(response, address_id):
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert (body["error_code"], body["details"]["reason"]) == ("ADDRESS_PIN_SHARED_PLACE", "SHARED_PLACE")
    assert _stored_pin(address_id) == pytest.approx(BASE)


def test_a_place_of_one_persons_linked_accounts_is_not_shared(client, place):
    before = _published_refusal(client, place, place.a1)
    _link(client, place)

    assert before == "SHARED_PLACE"
    assert _published_refusal(client, place, place.a1) is None


@pytest.mark.parametrize("door", CUSTOMER_DOORS)
def test_each_customer_door_moves_a_linked_only_place_member(client, linked, door):
    target = at(20)

    response = move_through(client, door, linked.a1, target, linked.ua_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _stored_pin(linked.a1) == pytest.approx(target)


@pytest.mark.parametrize("door", CUSTOMER_DOORS)
def test_a_stranger_in_the_place_still_refuses(client, linked, door):
    """My account, my linked account and a stranger in one place: still shared (spec §5, Q2)."""
    a3 = _saved(make_customer(db), at(6))
    added = client.post(
        f"{PLACE_GROUPS}/{linked.gid}/addresses",
        json={"addressIds": [a3.id], "reason": "a neighbour's flat"},
        headers=linked.admin,
    )
    assert added.status_code == 200, added.get_data(as_text=True)

    assert _published_refusal(client, linked, linked.a1) == "SHARED_PLACE"
    _assert_refused_as_shared(move_through(client, door, linked.a1, at(20), linked.ua_headers), linked.a1)


@pytest.mark.parametrize("door", CUSTOMER_DOORS)
def test_unlinking_brings_the_refusal_back(client, linked, door):
    _unlink(client, linked)

    assert _published_refusal(client, linked, linked.a1) == "SHARED_PLACE"
    _assert_refused_as_shared(move_through(client, door, linked.a1, at(20), linked.ua_headers), linked.a1)


def test_the_duplicate_offer_agrees_with_the_link(client, linked):
    """The 409's Move offer is the pin rule's own answer, so it follows the link both ways."""

    def offered_move():
        asked = client.post(CREATE, json=bot_pin_body(at(14)), headers=linked.ua_headers)
        assert asked.status_code == 409, asked.get_data(as_text=True)
        return asked.get_json()["details"]["move_address_id"]

    while_linked = offered_move()
    _unlink(client, linked)

    assert while_linked == linked.a1
    assert offered_move() is None
