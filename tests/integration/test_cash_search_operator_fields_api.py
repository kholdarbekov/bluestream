"""B-24, B-28, B-36: the fields the staff bot's collect and phone-order buttons read.

Every test drives the route the bot calls, with the query the bot sends.
"""

from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.bottle import BottleBalance
from business_app.models.user import User
from business_app.utils.password_security import hash_password
from shared import business_config
from shared.enums import OrderStatus, UserRole, UserType
from tests.unit._scope_money_helpers import (
    delivered_cod_order,
    make_address,
    make_place_group,
    make_user,
)

CUSTOMERS_SEARCH = "/api/v1/staff/customers/search"
OPERATOR_SEARCH = "/api/v1/staff/operator/users/search"


def _headers(app, user) -> dict:
    with app.app_context():
        token = create_access_token(identity=str(user.id))
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def place_gate(app, monkeypatch):
    original = app.config.get("PLACE_COD_COLLECTION_ENABLED")
    app.config["PLACE_COD_COLLECTION_ENABLED"] = True
    monkeypatch.setattr(business_config, "PLACE_COD_COLLECTION_ENABLED", True)
    yield
    app.config["PLACE_COD_COLLECTION_ENABLED"] = original


def _search_row(client, headers, user, **params):
    query = {"q": user.phone, "type": "phone", **params}
    response = client.get(CUSTOMERS_SEARCH, query_string=query, headers=headers)
    assert response.status_code == 200
    rows = [row for row in response.get_json()["data"]["items"] if row["id"] == user.id]
    assert len(rows) == 1
    return rows[0]


def test_search_rows_carry_the_bottles_out(app, client, db, delivery_driver):
    holder = make_user(db)
    empty_handed = make_user(db)
    db.session.add(BottleBalance(address_id=make_address(db, holder).id, balance=Decimal("3.00")))
    db.session.commit()
    headers = _headers(app, delivery_driver)

    assert _search_row(client, headers, holder, only_with_open_cod="false")["bottle_place_balance"] == 3
    assert _search_row(client, headers, empty_handed, only_with_open_cod="false")["bottle_place_balance"] == 0


def test_collectible_now_is_zero_for_pending_only_debts(app, client, db, delivery_driver):
    debtor = make_user(db)
    delivered_cod_order(db, debtor, address=make_address(db, debtor), total=Decimal("40000.00"),
                        status=OrderStatus.PENDING)

    response = client.get(f"/api/v1/staff/customers/{debtor.id}/cod-statement", headers=_headers(app, delivery_driver))

    data = response.get_json()["data"]
    assert response.status_code == 200
    assert data["total_outstanding_amount"] == 40000.0  # the statement still lists the pending debt
    assert data["collectible_now"] == 0.0
    assert data["collect_scope_address_id"] is None


def test_collectible_now_for_a_place_ceiling(app, client, db, delivery_driver, place_gate):
    alice, bob, admin = make_user(db), make_user(db), make_user(db)
    alice_home = make_address(db, alice)
    alice_desk, bob_desk = make_address(db, alice), make_address(db, bob)
    make_place_group(db, alice_desk, bob_desk)
    delivered_cod_order(db, alice, address=alice_home, total=Decimal("10000.00"))
    delivered_cod_order(db, alice, address=alice_desk, total=Decimal("15000.00"))
    delivered_cod_order(db, bob, address=bob_desk, total=Decimal("20000.00"))

    # Alice has two addresses, one grouped: exactly one place -> the place ceiling (10k + 15k + Bob's 20k).
    response = client.get(f"/api/v1/staff/customers/{alice.id}/cod-statement", headers=_headers(app, delivery_driver))

    data = response.get_json()["data"]
    assert data["collectible_now"] == 45000.0
    assert data["collect_scope_address_id"] == alice_desk.id


def test_an_entity_without_subtype_cannot_take_a_phone_order(app, client, db, operator_user):
    entity = User(
        email="entity-nosubtype@example.com",
        phone="+998901112233",
        password_hash=hash_password("TestPassword123!"),
        first_name="Firm",
        last_name="NoSubtype",
        user_type=UserType.ENTITY,
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    plain = make_user(db)
    db.session.add(entity)
    db.session.commit()
    headers = _headers(app, operator_user)

    rows = {}
    for user in (entity, plain):
        response = client.get(OPERATOR_SEARCH, query_string={"q": user.phone, "type": "phone"}, headers=headers)
        assert response.status_code == 200
        rows[user.id] = next(row for row in response.get_json()["data"]["items"] if row["id"] == user.id)

    assert rows[entity.id]["can_place_phone_order"] is False
    assert rows[entity.id]["phone_order_blocked_reason"] == "entity_subtype_unassigned"
    assert rows[plain.id]["can_place_phone_order"] is True
    assert rows[plain.id]["phone_order_blocked_reason"] is None

    methods = client.get(f"/api/v1/staff/operator/users/{entity.id}/payment-methods", headers=headers)
    assert methods.status_code == 200
    restrictions = methods.get_json()["data"]["payment_restrictions"]
    assert restrictions["requires_subtype_assignment"] is True
    assert restrictions["cod_restriction_reason"] == "entity_subtype_unassigned"
