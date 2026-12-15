"""A try-out is allowed only inside the delivery zone (owner decision 2026-12-14).

A try-out address pin outside TASHKENT_POLYGON is refused BEFORE anything is written, with the save-time refusal
customers see (`outside_delivery_zone_message`) under the code the admin UI and the staff bot read
(`TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE`). Every door the clients call is driven over HTTP with the body that client sends:
the admin page (create, edit, convert), the driver bot (create) and the sales agent bot (the field door, re-coded
`SALES_TRYOUT_OUTSIDE_ZONE`). A pinless try-out stays allowed; a geocoded pin is held to the same rule as a placed one.
`register_delivery_zone_listeners(TrialContactAddress)` is the backstop for any other write path. Only the geocoder
(external HTTP) is faked.
"""

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import text

from business_app.models.sales import Outlet, OutletContact
from business_app.models.tryout import ProductTryout, TrialContact, TrialContactAddress, TryoutTask
from business_app.models.user import User, UserAddress
from business_app.services.maps_service import MapsService
from business_app.utils.exceptions import ValidationError
from business_app.utils.geo_validation import TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE, outside_delivery_zone_message
from tests.integration.test_staff_sales_outlets_api import OUTLETS
from tests.zone_address_builders import IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE

pytestmark = pytest.mark.integration

ADMIN_TRYOUTS = "/api/v1/admin/tryouts"
STAFF_TRYOUTS = "/api/v1/staff/tryouts"
OUT_OF_ZONE = (39.6548, 66.9597)  # Registon, Samarkand
CONTACT_PHONE = "+998901112244"


def _admin_headers(app, user_id):
    with app.app_context():
        token = create_access_token(identity=str(user_id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _admin_form_payload(product_id, *, latitude=None, longitude=None, full_address="Chilonzor 12-kv, Tashkent"):
    """`normalizeTryoutFormValues` (admin_ui/src/pages/Tryouts.js): what the admin page's Save sends."""
    return {
        "trial_contact": {
            "first_name": "Trial",
            "last_name": "Zone",
            "phone": CONTACT_PHONE,
            "company_name": None,
            "preferred_language": "uz",
            "notes": None,
        },
        "address": {
            "label": "Try-out",
            "full_address": full_address,
            "district": "Chilonzor",
            "city": "Tashkent",
            "latitude": latitude,
            "longitude": longitude,
            "delivery_notes": None,
            "is_default": True,
        },
        "items": [{"product_id": product_id, "quantity": 1}],
        "notes": None,
        "internal_notes": None,
        "complete_handoff": False,
    }


def _driver_bot_payload(product_id, *, latitude=None, longitude=None, full_address="Chilonzor 12-kv, Tashkent"):
    """`TryoutHandler.confirm_create_tryout` (staff_bot/handlers/tryouts.py): what the driver's Confirm sends."""
    return {
        "trial_contact": {"first_name": "Trial", "phone": CONTACT_PHONE, "preferred_language": "en"},
        "address": {
            "label": "Try-out",
            "full_address": full_address,
            "district": None,
            "city": "Tashkent",
            "latitude": latitude,
            "longitude": longitude,
            "is_default": True,
        },
        "items": [{"product_id": product_id, "quantity": 1}],
        "complete_handoff": True,
    }


def _geocoder_answers(monkeypatch, pin):
    """The geocoder (external HTTP) places every line at `pin`; None = it cannot place it."""

    def geocode(self, address, city="Tashkent"):
        if pin is None:
            raise RuntimeError("geocoder unreachable")
        return {"latitude": pin[0], "longitude": pin[1], "formatted_address": address}

    monkeypatch.setattr(MapsService, "geocode_address", geocode)


def _nothing_written():
    assert TrialContact.query.count() == 0
    assert TrialContactAddress.query.count() == 0
    assert ProductTryout.query.count() == 0
    assert TryoutTask.query.count() == 0


def _assert_zone_refusal(response, code=TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE):
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert body["error_code"] == code
    assert body["message"] == outside_delivery_zone_message()


def _legacy_out_of_zone_tryout(client, app, admin_user, product_id):
    """A try-out saved before the guard: created in the zone, then its pin moved out by SQL (the backstop refuses
    any ORM write of it), snapshot included -- the shape a pre-2026-12-14 row has on prod."""
    created = client.post(
        ADMIN_TRYOUTS,
        json=_admin_form_payload(product_id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE),
        headers=_admin_headers(app, admin_user.id),
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    tryout = created.get_json()["data"]["tryout"]
    from business_app import db

    db.session.execute(
        text("UPDATE trial_contact_addresses SET latitude = :lat, longitude = :lng"),
        {"lat": OUT_OF_ZONE[0], "lng": OUT_OF_ZONE[1]},
    )
    row = db.session.get(ProductTryout, tryout["id"])
    row.address_snapshot = {**row.address_snapshot, "latitude": OUT_OF_ZONE[0], "longitude": OUT_OF_ZONE[1]}
    db.session.commit()
    db.session.expire_all()
    return tryout


# ---- the admin page ------------------------------------------------------------------------------------------------


def test_admin_create_with_a_pin_outside_the_zone_is_refused_before_anything_is_written(
    client, app, db, admin_user, sample_product
):
    response = client.post(
        ADMIN_TRYOUTS,
        json=_admin_form_payload(sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1]),
        headers=_admin_headers(app, admin_user.id),
    )

    _assert_zone_refusal(response)
    _nothing_written()


def test_admin_create_inside_the_zone_saves_the_pin(client, app, db, admin_user, sample_product):
    response = client.post(
        ADMIN_TRYOUTS,
        json=_admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE),
        headers=_admin_headers(app, admin_user.id),
    )

    assert response.status_code == 201, response.get_data(as_text=True)
    snapshot = response.get_json()["data"]["tryout"]["address_snapshot"]
    assert (snapshot["latitude"], snapshot["longitude"]) == pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))


@pytest.mark.parametrize(
    "geocoded, refused",
    [
        pytest.param(OUT_OF_ZONE, True, id="geocoded-outside-refused"),
        pytest.param((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE), False, id="geocoded-inside-saved"),
        pytest.param(None, False, id="geocoder-down-pinless-allowed"),
    ],
)
def test_admin_create_without_a_pin_is_held_to_the_geocoders_reading(
    client, app, db, admin_user, sample_product, monkeypatch, geocoded, refused
):
    """No pin on the form: the backend asks the geocoder. A pin it places outside is refused like a placed one (the
    operator bot refuses a typed line the geocoder places outside); a line it cannot place stays pinless, which is
    allowed (owner default 2026-12-14, awaiting confirmation)."""
    _geocoder_answers(monkeypatch, geocoded)

    response = client.post(ADMIN_TRYOUTS, json=_admin_form_payload(sample_product.id), headers=_admin_headers(app, admin_user.id))

    if refused:
        _assert_zone_refusal(response)
        _nothing_written()
        return
    assert response.status_code == 201, response.get_data(as_text=True)
    snapshot = response.get_json()["data"]["tryout"]["address_snapshot"]
    if geocoded is None:
        assert (snapshot["latitude"], snapshot["longitude"]) == (None, None)
    else:
        assert (snapshot["latitude"], snapshot["longitude"]) == pytest.approx(geocoded)


def test_admin_edit_moving_the_pin_outside_is_refused_and_changes_nothing(
    client, app, db, admin_user, sample_product
):
    headers = _admin_headers(app, admin_user.id)
    created = client.post(
        ADMIN_TRYOUTS,
        json=_admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE),
        headers=headers,
    )
    tryout_id = created.get_json()["data"]["tryout"]["id"]

    edit = _admin_form_payload(sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1])
    edit["trial_contact"]["first_name"] = "Renamed"
    edit["notes"] = "moved"
    response = client.put(f"{ADMIN_TRYOUTS}/{tryout_id}", json=edit, headers=headers)

    _assert_zone_refusal(response)
    db.session.expire_all()
    row = db.session.get(ProductTryout, tryout_id)
    assert (row.address_snapshot["latitude"], row.address_snapshot["longitude"]) == pytest.approx(
        (IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE)
    )
    assert row.notes is None
    assert row.trial_contact.first_name == "Trial"
    assert [(float(a.latitude), float(a.longitude)) for a in TrialContactAddress.query.all()] == [
        pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))
    ]


def test_a_legacy_out_of_zone_tryout_stays_editable_for_its_other_fields(client, app, db, admin_user, sample_product):
    """The admin form re-sends the snapshot's own pin on every Save: the same pin on the same line is not a new pin."""
    legacy = _legacy_out_of_zone_tryout(client, app, admin_user, sample_product.id)
    headers = _admin_headers(app, admin_user.id)

    same_place = _admin_form_payload(sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1])
    same_place["notes"] = "edited notes"
    response = client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=same_place, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["tryout"]["notes"] == "edited notes"

    # A new written line at that pin is a new address row: refused, coded.
    moved_line = _admin_form_payload(
        sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1], full_address="Registon 5, Samarqand"
    )
    _assert_zone_refusal(client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=moved_line, headers=headers))

    # And the remedy: the pin moved into the zone is saved.
    fixed = _admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE)
    response = client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=fixed, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    snapshot = response.get_json()["data"]["tryout"]["address_snapshot"]
    assert (snapshot["latitude"], snapshot["longitude"]) == pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))


def test_a_legacy_tryout_whose_shared_address_row_has_since_moved_into_the_zone_is_a_coded_refusal(
    client, app, db, admin_user, sample_product
):
    """The kept-pin exemption is judged against the row the write touches, not only the snapshot.

    A try-out's address is the contact's shared `TrialContactAddress` row for its written line. A newer try-out for
    the same phone on the same line moves that row into the zone; legacy try-out A's snapshot still holds the old
    out-of-zone pin, which the admin form re-sends on Save. Writing it back would move the row out of the zone, so it
    is a new pin: refused under `TRYOUT_ADDRESS_OUTSIDE_ZONE` before anything is written (never the backstop's
    uncoded 400), and A saves once its pin is moved into the zone."""
    legacy = _legacy_out_of_zone_tryout(client, app, admin_user, sample_product.id)
    headers = _admin_headers(app, admin_user.id)
    newer = client.post(
        ADMIN_TRYOUTS,
        json=_admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE),
        headers=headers,
    )
    assert newer.status_code == 201, newer.get_data(as_text=True)
    db.session.expire_all()
    assert [(float(a.latitude), float(a.longitude)) for a in TrialContactAddress.query.all()] == [
        pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))
    ]

    notes_only = _admin_form_payload(sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1])
    notes_only["notes"] = "edited notes"
    _assert_zone_refusal(client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=notes_only, headers=headers))

    db.session.expire_all()
    row = db.session.get(ProductTryout, legacy["id"])
    assert row.notes is None
    assert (row.address_snapshot["latitude"], row.address_snapshot["longitude"]) == pytest.approx(OUT_OF_ZONE)
    assert [(float(a.latitude), float(a.longitude)) for a in TrialContactAddress.query.all()] == [
        pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))
    ]

    fixed = _admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE)
    fixed["notes"] = "edited notes"
    response = client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=fixed, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json()["data"]["tryout"]["notes"] == "edited notes"


def test_converting_a_legacy_out_of_zone_tryout_is_a_coded_400_that_creates_no_account(
    client, app, db, admin_user, sample_product
):
    """Without the guard, the account was created and committed, then its address was refused (the UserAddress
    backstop) -- a half conversion. Now nothing is created until the pin is moved into the zone."""
    legacy = _legacy_out_of_zone_tryout(client, app, admin_user, sample_product.id)
    headers = _admin_headers(app, admin_user.id)
    users_before = User.query.count()

    response = client.post(f"{ADMIN_TRYOUTS}/{legacy['id']}/convert", json={}, headers=headers)

    _assert_zone_refusal(response)
    assert User.query.count() == users_before
    assert User.query.filter_by(phone=CONTACT_PHONE).first() is None
    assert UserAddress.query.count() == 0
    assert db.session.get(ProductTryout, legacy["id"]).converted_user_id is None

    fixed = _admin_form_payload(sample_product.id, latitude=IN_ZONE_LATITUDE, longitude=IN_ZONE_LONGITUDE)
    assert client.put(f"{ADMIN_TRYOUTS}/{legacy['id']}", json=fixed, headers=headers).status_code == 200
    converted = client.post(f"{ADMIN_TRYOUTS}/{legacy['id']}/convert", json={}, headers=headers)
    assert converted.status_code == 200, converted.get_data(as_text=True)
    user_id = converted.get_json()["data"]["conversion"]["user"]["id"]
    (address,) = UserAddress.query.filter_by(user_id=user_id).all()
    assert (float(address.latitude), float(address.longitude)) == pytest.approx((IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))


# ---- the driver bot ------------------------------------------------------------------------------------------------


def test_driver_create_with_a_pin_outside_the_zone_is_refused_before_anything_is_written(
    client, db, driver_auth_headers, sample_product
):
    stock_before = sample_product.stock_quantity

    response = client.post(
        STAFF_TRYOUTS,
        json=_driver_bot_payload(sample_product.id, latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1]),
        headers=driver_auth_headers,
    )

    _assert_zone_refusal(response)
    _nothing_written()
    db.session.refresh(sample_product)
    assert sample_product.stock_quantity == stock_before


def test_driver_create_with_a_typed_line_the_geocoder_places_outside_is_refused(
    client, db, driver_auth_headers, sample_product, monkeypatch
):
    """The driver typed the address (no pin): the backend's geocoder reading is held to the zone."""
    _geocoder_answers(monkeypatch, OUT_OF_ZONE)

    response = client.post(STAFF_TRYOUTS, json=_driver_bot_payload(sample_product.id), headers=driver_auth_headers)

    _assert_zone_refusal(response)
    _nothing_written()


# ---- the sales agent bot ------------------------------------------------------------------------------------------


def test_a_field_tryout_at_a_shop_the_geocoder_places_outside_is_refused_under_the_sales_code(
    client, db, sales_agent_auth_headers, sales_agent_user, sample_product, monkeypatch
):
    """A pinless prospect's try-out address is the geocoder's reading of the shop's address line. Outside the zone it
    is refused with the sales try-out code the bot branches on, and the outlet stays where it was."""
    outlet = Outlet(
        name="Samarqand market",
        outlet_type="grocery_store",
        stage="prospect",
        address_text="Registon 5, Samarqand",
        assigned_agent_user_id=sales_agent_user.id,
        onboarded_by_user_id=sales_agent_user.id,
        contacts=[OutletContact(name="Olim aka", phone=CONTACT_PHONE, role="owner", is_primary=True)],
    )
    db.session.add(outlet)
    db.session.commit()
    _geocoder_answers(monkeypatch, OUT_OF_ZONE)

    response = client.post(
        f"{OUTLETS}/{outlet.id}/tryouts",
        json={"items": [{"product_id": sample_product.id, "quantity": 1}], "notes": None},
        headers=sales_agent_auth_headers,
    )

    _assert_zone_refusal(response, code="SALES_TRYOUT_OUTSIDE_ZONE")
    assert response.get_json()["details"]["outlet_id"] == outlet.id
    _nothing_written()
    db.session.expire_all()
    assert db.session.get(Outlet, outlet.id).stage == "prospect"


# ---- the model backstop -------------------------------------------------------------------------------------------


def test_no_write_path_can_persist_a_tryout_pin_outside_the_zone(db):
    contact = TrialContact(first_name="Trial", phone=CONTACT_PHONE)
    db.session.add(contact)
    db.session.flush()

    db.session.add(
        TrialContactAddress(
            trial_contact_id=contact.id, full_address="Registon 5", latitude=OUT_OF_ZONE[0], longitude=OUT_OF_ZONE[1]
        )
    )
    with pytest.raises(ValidationError):
        db.session.flush()
    db.session.rollback()

    # Pinless is allowed, and a legacy row (pin moved out by SQL) stays editable until its pin changes.
    contact = TrialContact(first_name="Trial", phone=CONTACT_PHONE)
    db.session.add(contact)
    db.session.flush()
    address = TrialContactAddress(trial_contact_id=contact.id, full_address="No pin yet")
    db.session.add(address)
    db.session.flush()
    db.session.execute(
        text("UPDATE trial_contact_addresses SET latitude = :lat, longitude = :lng WHERE id = :id"),
        {"lat": OUT_OF_ZONE[0], "lng": OUT_OF_ZONE[1], "id": address.id},
    )
    db.session.expire(address)
    address.delivery_notes = "Gate code 12"
    db.session.flush()

    address.latitude = OUT_OF_ZONE[0] + 0.001
    with pytest.raises(ValidationError):
        db.session.flush()
    db.session.rollback()
