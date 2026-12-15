"""Every address list publishes the backend's zone answer, `in_delivery_zone` (zone refusal, owner 2026-12-14; plan
docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §1.4, §3, Batch A).

The bots and the JS grey an out-of-zone address out from this field and never re-derive it from the coordinates, so
each route a client reads its addresses from is driven here with the client's own call:

- `GET /api/v1/auth/addresses`: the customer bot's checkout / subscription pickers and the web pages;
- `GET /api/v1/addresses/`: the website's address blueprint;
- `GET /api/v1/admin/users/<id>/addresses`: the admin create-order and subscription pickers (role-claim admin token);
- `GET /api/v1/staff/operator/users/<id>/addresses`: the staff bot's phone-order picker;
- the 409 `ADDRESS_POSSIBLE_DUPLICATE` `details.candidates` (customer and operator creates): the "Use" buttons;
- `GET /api/v1/admin/orders/<id>/address-options`: still `OUTSIDE_ZONE` / `NO_PIN`, now through the one predicate.

Legacy out-of-zone pins are written with a core UPDATE: the ORM zone listener refuses such a write.
"""

import pytest
from sqlalchemy import update

from business_app.models.user import UserAddress
from business_app.utils.geo_validation import address_in_delivery_zone
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture

pytestmark = [pytest.mark.integration, pytest.mark.api]

CUSTOMER_ADDRESSES = "/api/v1/auth/addresses"
WEB_ADDRESSES = "/api/v1/addresses/"
ADMIN_ADDRESSES = "/api/v1/admin/users/{}/addresses"
OPERATOR_ADDRESSES = "/api/v1/staff/operator/users/{}/addresses"
ADDRESS_OPTIONS = "/api/v1/admin/orders/{}/address-options"

IN_ZONE = (41.2995, 69.2401)
SAMARKAND = (39.6542, 66.9597)


def _saved(db, user, title, pin):
    """A saved address; `pin` outside the zone (or None) is written as a legacy row with a core UPDATE."""
    written = pin if pin in (IN_ZONE, BASE) else IN_ZONE
    address = UserAddress(
        user_id=user.id,
        title=title,
        full_address=f"{title} ko'chasi 1",
        city="Toshkent",
        latitude=written[0],
        longitude=written[1],
    )
    db.session.add(address)
    db.session.commit()
    if pin != written:
        latitude, longitude = pin if pin is not None else (None, None)
        db.session.execute(
            update(UserAddress).where(UserAddress.id == address.id).values(latitude=latitude, longitude=longitude)
        )
        db.session.commit()
        db.session.expire(address)
    return address


@pytest.fixture
def three(db, sample_user):
    """One address in zone, one legacy pin in Samarkand, one saved with no pin."""
    return (
        _saved(db, sample_user, "Uy", IN_ZONE),
        _saved(db, sample_user, "Dacha", SAMARKAND),
        _saved(db, sample_user, "Ofis", None),
    )


def _zone_by_id(rows):
    return {row["id"]: row["in_delivery_zone"] for row in rows}


def _expected(three):
    inside, samarkand, unpinned = three
    return {inside.id: True, samarkand.id: False, unpinned.id: False}


def test_the_customer_list_publishes_the_zone_answer_per_row(client, auth_headers, three):
    response = client.get(CUSTOMER_ADDRESSES, headers=auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    rows = response.get_json()["data"]["addresses"]
    assert _zone_by_id(rows) == _expected(three)
    # The field is the backend's rule itself, not a second copy of it.
    for row in rows:
        published = UserAddress(latitude=row["latitude"], longitude=row["longitude"])
        assert row["in_delivery_zone"] is address_in_delivery_zone(published)


def test_the_web_address_list_publishes_the_zone_answer_per_row(client, auth_headers, three):
    response = client.get(WEB_ADDRESSES, headers=auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _zone_by_id(response.get_json()["data"]["addresses"]) == _expected(three)


def test_the_admin_user_addresses_publish_the_zone_answer_per_row(client, admin_claim_headers, sample_user, three):
    response = client.get(ADMIN_ADDRESSES.format(sample_user.id), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _zone_by_id(response.get_json()["data"]["addresses"]) == _expected(three)


def test_the_operator_addresses_publish_the_zone_answer_per_row(client, operator_auth_headers, sample_user, three):
    response = client.get(OPERATOR_ADDRESSES.format(sample_user.id), headers=operator_auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert _zone_by_id(response.get_json()["data"]["items"]) == _expected(three)


def _bot_pin_body(point):
    """The customer bot's create body (`telegram_bot/handlers/profile.py::_build_address_payload`)."""
    return {
        "title": "Uy 2",
        "full_address": "15, Chilonzor dahasi",
        "city": "Toshkent",
        "latitude": point[0],
        "longitude": point[1],
        "point_source": "map_pin",
    }


def test_a_duplicate_candidate_carries_the_zone_answer(client, db, auth_headers, sample_user):
    # BASE, not IN_ZONE: the city centre is a geocoder fallback point, which the duplicate guard ignores.
    uy = _saved(db, sample_user, "Uy", BASE)

    response = client.post(CUSTOMER_ADDRESSES, json=_bot_pin_body(at(14)), headers=auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    [candidate] = response.get_json()["details"]["candidates"]
    assert (candidate["id"], candidate["in_delivery_zone"]) == (uy.id, True)


def test_an_operator_duplicate_candidate_carries_the_zone_answer(client, db, operator_auth_headers, sample_user):
    uy = _saved(db, sample_user, "Uy", BASE)
    # The staff bot's add-address body (manage_address.confirm_address).
    body = {
        "title": "Ofis",
        "full_address": "Amir Temur ko'chasi 108",
        "district": None,
        "delivery_notes": None,
        "latitude": at(14)[0],
        "longitude": at(14)[1],
    }

    response = client.post(OPERATOR_ADDRESSES.format(sample_user.id), json=body, headers=operator_auth_headers)

    assert response.status_code == 409, response.get_data(as_text=True)
    [candidate] = response.get_json()["details"]["candidates"]
    assert (candidate["id"], candidate["in_delivery_zone"]) == (uy.id, True)


def test_the_address_change_options_still_name_outside_zone_and_no_pin(
    client, db, admin_claim_headers, sample_user, user_address, rostered_driver, local_noon, three  # noqa: F811
):
    inside, samarkand, unpinned = three
    order_id = _seed(user_address, rostered_driver, None, local_noon.date()).order_id

    response = client.get(ADDRESS_OPTIONS.format(order_id), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    reasons = {o["id"]: (o["selectable"], o["disabled_reason"]) for o in response.get_json()["data"]["options"]}
    assert reasons == {
        user_address.id: (False, "CURRENT"),
        inside.id: (True, None),
        samarkand.id: (False, "OUTSIDE_ZONE"),
        unpinned.id: (False, "NO_PIN"),
    }
