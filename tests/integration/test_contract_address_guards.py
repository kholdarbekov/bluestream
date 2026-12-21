"""An address on a contract keeps its place (spec 2026-12-07 §9 Q2, owner-accepted).

A customer cannot change the written line or the pin of an address a contract covers (the contract prices deliveries
to that place); its title and door details stay theirs. Staff (the admin's user-address edit) can. Nobody deletes a
bound address: the admin unbinds it first. A customer merge that would carry a bound address to another account is
refused before anything moves.

Driven through the doors the clients use: PUT /api/v1/addresses/<id> (legacy web), PUT /api/v1/auth/addresses/<id>
(website, bot), POST /api/v1/auth/addresses/<id>/move (bot's Edit location, website Move), PUT/DELETE
/api/v1/admin/users/<uid>/addresses/<aid> (admin UI), DELETE on both customer doors, and the bot's phone-link
POST /api/v1/auth/link-phone-account/send-otp.
"""

from datetime import UTC, datetime

import pytest

from business_app import db as _db
from business_app.models.user import User, UserAddress
from business_app.services.cross_platform_sync_service import CrossPlatformSyncService
from business_app.utils.password_security import hash_password
from shared.enums import UserRole, UserStatus, UserType
from tests.integration.contract_pricing_factory import admin_headers, customer_headers, make_contract, make_workplace

pytestmark = pytest.mark.integration

CODE = "ADDRESS_ON_CONTRACT"
NEW_PIN = {"latitude": 41.3125, "longitude": 69.2415}


@pytest.fixture
def world(db, sample_product):
    """A workplace whose office is on its contract, and a personal home."""
    user, office = make_workplace(db)
    make_contract(db, user, sample_product)
    home = UserAddress(user_id=user.id, title="Home", full_address="Home 1", street_address="Home 1",
                       city="Tashkent", latitude=41.32, longitude=69.25)
    _db.session.add(home)
    _db.session.commit()
    return user, office, home


def _line(address_id):
    _db.session.expire_all()
    address = UserAddress.query.get(address_id)
    return address.full_address, address.latitude, address.longitude


@pytest.mark.parametrize("path", ["/api/v1/addresses/{}", "/api/v1/auth/addresses/{}"])
def test_customer_cannot_rewrite_a_bound_address(app, world, path):
    user, office, home = world
    client, headers = app.test_client(), customer_headers(app, user)
    before = _line(office.id)

    text = client.put(path.format(office.id), json={"full_address": "Somewhere else 9"}, headers=headers)
    pin = client.put(path.format(office.id), json=NEW_PIN, headers=headers)
    title = client.put(path.format(office.id), json={"title": "HQ", "floor_number": "3"}, headers=headers)
    personal = client.put(path.format(home.id), json={"full_address": "Home 2"}, headers=headers)

    assert text.status_code == 400 and CODE in text.get_data(as_text=True), text.get_data(as_text=True)
    assert pin.status_code == 400 and CODE in pin.get_data(as_text=True), pin.get_data(as_text=True)
    assert _line(office.id) == before
    assert title.status_code == 200, title.get_data(as_text=True)
    assert UserAddress.query.get(office.id).title == "HQ"
    assert personal.status_code == 200, personal.get_data(as_text=True)


def test_customer_cannot_move_a_bound_address_pin(app, world):
    user, office, home = world
    client, headers = app.test_client(), customer_headers(app, user)
    before = _line(office.id)
    body = {**NEW_PIN, "point_source": "map_pin"}

    refused = client.post(f"/api/v1/auth/addresses/{office.id}/move", json=body, headers=headers)
    moved = client.post(f"/api/v1/auth/addresses/{home.id}/move", json=body, headers=headers)

    assert refused.status_code == 400 and CODE in refused.get_data(as_text=True), refused.get_data(as_text=True)
    assert _line(office.id) == before
    assert moved.status_code == 200, moved.get_data(as_text=True)


def test_admin_can_rewrite_a_bound_address(app, world, admin_user):
    user, office, _home = world

    resp = app.test_client().put(
        f"/api/v1/admin/users/{user.id}/addresses/{office.id}",
        json={"full_address": "Office, new entrance", **NEW_PIN},
        headers=admin_headers(app, admin_user),
    )

    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _line(office.id) == ("Office, new entrance", NEW_PIN["latitude"], NEW_PIN["longitude"])


def test_nobody_deletes_a_bound_address(app, world, admin_user):
    user, office, _home = world
    client = app.test_client()

    responses = [
        client.delete(f"/api/v1/addresses/{office.id}", headers=customer_headers(app, user)),
        client.delete(f"/api/v1/auth/addresses/{office.id}", headers=customer_headers(app, user)),
        client.delete(f"/api/v1/admin/users/{user.id}/addresses/{office.id}", headers=admin_headers(app, admin_user)),
    ]

    for resp in responses:
        assert resp.status_code == 400 and CODE in resp.get_data(as_text=True), resp.get_data(as_text=True)
    _db.session.expire_all()
    assert UserAddress.query.get(office.id) is not None


def _web_customer(db, phone):
    user = User(email=f"w{phone[-4:]}@example.com", phone=phone, password_hash=hash_password("TestPassword123!"),
                first_name="Kamola", last_name="Y", user_type=UserType.INDIVIDUAL, role=UserRole.CUSTOMER,
                status=UserStatus.ACTIVE, registration_source="web", is_verified=True, created_at=datetime.now(UTC))
    db.session.add(user)
    db.session.commit()
    return user


def test_merge_refused_while_absorbed_account_holds_contract_address(db, world, signed_bot_post):
    """The bot account (absorbed by the phone-link merge) holds the contract's office: no code is sent, and the merge
    itself refuses and moves nothing."""
    bot_user, office, _home = world
    bot_user.telegram_id = "777000111"
    bot_user.registration_source = "telegram"
    _db.session.commit()
    web_user = _web_customer(db, "+998901117788")

    resp = signed_bot_post(
        "/api/v1/auth/link-phone-account/send-otp", {"telegram_id": 777000111, "phone": web_user.phone}
    )
    merged = CrossPlatformSyncService().auto_link_accounts(web_user, User.query.get(bot_user.id), link_type="merge")

    assert resp.status_code == 409, resp.get_data(as_text=True)
    assert resp.get_json()["error_code"] == "ACCOUNT_MERGE_CONTRACT"
    assert merged["success"] is False
    assert merged["error_code"] == "ACCOUNT_MERGE_CONTRACT"
    _db.session.expire_all()
    assert UserAddress.query.get(office.id).user_id == bot_user.id
    assert User.query.get(bot_user.id) is not None
