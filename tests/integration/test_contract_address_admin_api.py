"""The admin's "choose addresses" window for a contract (spec 2026-12-07 §6), through its routes:

GET/PUT /api/v1/admin/corporate/contracts/<id>/addresses, GET /api/v1/admin/corporate/contracts/unbound, and the
create route POST /api/v1/admin/corporate/contracts, which must name the addresses of a customer who has any.
"""

from datetime import UTC, datetime
from decimal import Decimal
import uuid

import pytest

from business_app import db as _db
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.models.user import UserAddress
from business_app.services.corporate_contract_service import CorporateContractService
from shared.enums import PaymentMethod, SubscriptionFrequency, SubscriptionStatus, UserType
from tests.integration.contract_pricing_factory import admin_headers, make_contract, make_workplace

pytestmark = pytest.mark.integration

BASE = "/api/v1/admin/corporate/contracts"


def _address(user, title, latitude):
    address = UserAddress(user_id=user.id, title=title, full_address=f"{title} 1", street_address=f"{title} 1",
                          city="Tashkent", latitude=latitude, longitude=69.25)
    _db.session.add(address)
    _db.session.commit()
    return address


def _bank_transfer_subscription(user, product, address):
    subscription = Subscription(
        user_id=user.id, name="Weekly Water", status=SubscriptionStatus.ACTIVE,
        subscription_number=f"SUB-T-{uuid.uuid4().hex[:12]}",  # two made in one second must not collide
        frequency=SubscriptionFrequency.WEEKLY, delivery_address_id=address.id,
        payment_method=PaymentMethod.BUSINESS_ACCOUNT, auto_renew=True, billing_amount=Decimal("0.00"),
        start_date=datetime.now(UTC),
    )
    _db.session.add(subscription)
    _db.session.flush()
    _db.session.add(SubscriptionItem(subscription_id=subscription.id, product_id=product.id, quantity=2,
                                     unit_price=product.base_price, total_price=product.base_price * 2))
    _db.session.commit()
    return subscription


@pytest.fixture
def world(db, sample_product):
    """A workplace with an office and a home, its contract bound to nothing yet."""
    user, office = make_workplace(db)
    home = _address(user, "Home", 41.32)
    contract, _ = make_contract(db, user, sample_product, bind=False)
    return user, office, home, contract


def test_get_then_put_addresses_round_trip(app, world, admin_user, sample_product):
    user, office, home, contract = world
    off_contract = _bank_transfer_subscription(user, sample_product, home)
    client, headers = app.test_client(), admin_headers(app, admin_user)

    before = client.get(f"{BASE}/{contract.id}/addresses", headers=headers)
    saved = client.put(f"{BASE}/{contract.id}/addresses", json={"address_ids": [office.id]}, headers=headers)

    assert before.status_code == 200, before.get_data(as_text=True)
    assert [(a["id"], a["bound"]) for a in before.get_json()["data"]["addresses"]] == [
        (office.id, False), (home.id, False)
    ]
    assert saved.status_code == 200, saved.get_data(as_text=True)
    data = saved.get_json()["data"]
    assert data["contract_id"] == contract.id
    assert [(a["id"], a["bound"], a["open_orders_count"]) for a in data["addresses"]] == [
        (office.id, True, 0), (home.id, False, 0)
    ]
    assert [s["id"] for s in data["bank_transfer_subscriptions_off_contract"]] == [off_contract.id]
    assert CorporateContractService.contract_address_ids(contract.id) == [office.id]


def test_put_refuses_an_address_of_another_customer(app, world, admin_user, db):
    _user, _office, _home, contract = world
    _stranger, theirs = make_workplace(db)

    resp = app.test_client().put(
        f"{BASE}/{contract.id}/addresses", json={"address_ids": [theirs.id]}, headers=admin_headers(app, admin_user)
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["error_code"] == "CONTRACT_ADDRESS_FOREIGN"
    assert CorporateContractService.contract_address_ids(contract.id) == []


def test_put_refuses_an_address_another_live_contract_covers(app, world, admin_user, sample_product, db):
    user, office, _home, contract = world
    other, _ = make_contract(db, user, sample_product, bind=False)
    CorporateContractService().set_contract_addresses(other.id, [office.id])
    _db.session.commit()

    resp = app.test_client().put(
        f"{BASE}/{contract.id}/addresses", json={"address_ids": [office.id]}, headers=admin_headers(app, admin_user)
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert resp.get_json()["data"]["error_code"] == "CONTRACT_ADDRESS_OVERLAP"


def test_operator_cannot_read_or_bind(app, world, operator_auth_headers):
    _user, office, _home, contract = world
    client = app.test_client()

    assert client.get(f"{BASE}/{contract.id}/addresses", headers=operator_auth_headers).status_code == 403
    assert client.put(
        f"{BASE}/{contract.id}/addresses", json={"address_ids": [office.id]}, headers=operator_auth_headers
    ).status_code == 403
    assert client.get(f"{BASE}/unbound", headers=operator_auth_headers).status_code == 403


def test_create_for_a_customer_with_addresses_must_name_them(app, world, admin_user):
    user, office, _home, _contract = world
    client, headers = app.test_client(), admin_headers(app, admin_user)
    body = {"user_id": user.id, "contract_number": "NEW-1", "name": "New contract"}

    refused = client.post(BASE, json=body, headers=headers)
    created = client.post(BASE, json={**body, "address_ids": [office.id]}, headers=headers)

    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["data"]["error_code"] == "CONTRACT_ADDRESSES_REQUIRED"
    assert created.status_code == 201, created.get_data(as_text=True)
    contract = created.get_json()["data"]["contract"]
    assert contract["address_ids"] == [office.id]


def test_unbound_list_names_contracts_that_cover_no_address(app, world, admin_user, sample_product, db):
    user, office, _home, unbound = world
    bound_user, _ = make_workplace(db)
    bound, _ = make_contract(db, bound_user, sample_product)

    resp = app.test_client().get(f"{BASE}/unbound", headers=admin_headers(app, admin_user))

    assert resp.status_code == 200, resp.get_data(as_text=True)
    rows = {row["id"]: row for row in resp.get_json()["data"]["contracts"]}
    assert unbound.id in rows and bound.id not in rows
    assert (rows[unbound.id]["user_id"], rows[unbound.id]["address_count"]) == (user.id, 2)


def test_the_unbound_banner_leaves_out_ended_and_staff_contracts(app, db, admin_user, sample_product):   # O8
    from datetime import timedelta

    lapsed_owner, _ = make_workplace(db)
    lapsed, _ = make_contract(db, lapsed_owner, sample_product, bind=False)
    lapsed.end_date = datetime.now(UTC) - timedelta(days=1)
    staff_owner, _ = make_workplace(db)
    staff_owner.staff_roles = ["delivery_driver"]
    staffs, _ = make_contract(db, staff_owner, sample_product, bind=False)
    legacy_owner, _ = make_workplace(db)
    legacy, _ = make_contract(db, legacy_owner, sample_product, bind=False)
    legacy_owner.user_type = UserType.STAFF  # the retired stored type, no role (R12's second arm)
    kept_owner, _ = make_workplace(db)
    kept, _ = make_contract(db, kept_owner, sample_product, bind=False)
    _db.session.commit()

    resp = app.test_client().get(f"{BASE}/unbound", headers=admin_headers(app, admin_user))

    assert resp.status_code == 200, resp.get_json()
    ids = [row["id"] for row in resp.get_json()["data"]["contracts"]]
    assert kept.id in ids and lapsed.id not in ids and staffs.id not in ids and legacy.id not in ids
