"""A cart's last activity is `carts.updated_at`, and every writer a customer can reach moves it only when a line
really changed (spec 2026-12-10 §6, plan Task 7). Driven through the routes the bot and the website call, with the
customer's JWT; the clock is pinned through the module's one reader (`cart_service.get_utc_now`)."""

from datetime import UTC, datetime

import pytest

from business_app.models.cart import Cart, CartItem
from business_app.services.cross_platform_sync_service import cross_platform_sync_service
from tests.integration.eta_plan_builders import orders_water, returning_customer
from tests.integration.reorder_reminder_builders import (
    add_order_lines,
    at,
    customer_headers,
    delivered_order,
    make_customer,
    make_product,
)

pytestmark = pytest.mark.integration

OLD = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
TOUCHED = datetime(2026, 12, 10, 7, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr("business_app.services.cart_service.get_utc_now", lambda: TOUCHED)


def _stamp(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _activity(db, user):
    db.session.expire_all()
    return _stamp(Cart.query.filter_by(user_id=user.id).one().updated_at)


def _cart_with(db, user, *lines):
    """A cart holding `lines` ((product, quantity) pairs), its activity stamp at OLD."""
    cart = Cart(user_id=user.id)
    db.session.add(cart)
    db.session.flush()
    for product, quantity in lines:
        db.session.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
    db.session.commit()
    db.session.query(Cart).filter(Cart.id == cart.id).update({"updated_at": OLD})
    db.session.commit()
    return cart


def _post(client, app, user, path, body=None):
    return client.post(f"/api/v1/cart{path}", json=body or {}, headers=customer_headers(app, user))


def test_adding_a_line_stamps_activity(app, db, client, sample_user, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = _post(client, app, sample_user, "/items", {"product_id": sample_product.id, "quantity": 2})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


def test_adding_to_a_new_cart_stamps_activity(app, db, client, sample_user, sample_product):
    resp = _post(client, app, sample_user, "/items", {"product_id": sample_product.id, "quantity": 1})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


@pytest.mark.parametrize("quantity", [5, 0], ids=["new-quantity", "zero-removes"])
def test_changing_a_quantity_stamps_activity(app, db, client, sample_user, sample_product, quantity):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = client.put(
        f"/api/v1/cart/items/{sample_product.id}",
        json={"quantity": quantity},
        headers=customer_headers(app, sample_user),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


def test_putting_the_same_quantity_changes_no_line(app, db, client, sample_user, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = client.put(
        f"/api/v1/cart/items/{sample_product.id}",
        json={"quantity": 2},
        headers=customer_headers(app, sample_user),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == OLD


def test_removing_a_line_stamps_activity(app, db, client, sample_user, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = client.delete(f"/api/v1/cart/items/{sample_product.id}", headers=customer_headers(app, sample_user))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


def test_clearing_a_cart_with_lines_stamps_activity(app, db, client, sample_user, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = _post(client, app, sample_user, "/clear")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


def test_clearing_an_empty_cart_changes_nothing(app, db, client, sample_user):
    _cart_with(db, sample_user)
    resp = _post(client, app, sample_user, "/clear")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == OLD


def test_reorder_fills_the_cart_and_stamps_activity(app, db, client, sample_category):
    alice = make_customer(db)
    water = make_product(db, sample_category, "Water 19L")
    order = add_order_lines(db, delivered_order(db, alice, at(-1)), [(water, 5)])
    _cart_with(db, alice)
    resp = _post(client, app, alice, f"/fill-from-order/{order.id}")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, alice) == TOUCHED


def test_a_sync_that_adds_or_raises_a_line_stamps_activity(app, db, client, sample_user, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    resp = _post(client, app, sample_user, "/sync", {"cart_items": [{"product_id": sample_product.id, "quantity": 3}]})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


def test_a_sync_that_adds_a_new_line_stamps_activity(app, db, client, sample_user, sample_product, sample_category):
    other = make_product(db, sample_category, "Water 5L")
    _cart_with(db, sample_user, (sample_product, 2))
    resp = _post(client, app, sample_user, "/sync", {"cart_items": [{"product_id": other.id, "quantity": 1}]})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == TOUCHED


@pytest.mark.parametrize(
    "cart_items",
    [
        [],
        [{"product_id": "<p>", "quantity": 2}],
        [{"product_id": "<p>", "quantity": 1}],
        [{"product_id": "<inactive>", "quantity": 4}],
    ],
    ids=["empty", "same-quantity", "lower-quantity", "inactive-only"],
)
def test_a_sync_that_changes_no_line_leaves_the_activity_alone(
    app, db, client, sample_user, sample_product, sample_category, cart_items
):
    inactive = make_product(db, sample_category, "Retired")
    inactive.is_active = False
    db.session.commit()
    ids = {"<p>": sample_product.id, "<inactive>": inactive.id}
    body = [{**line, "product_id": ids[line["product_id"]]} for line in cart_items]
    _cart_with(db, sample_user, (sample_product, 2))
    resp = _post(client, app, sample_user, "/sync", {"cart_items": body})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _activity(db, sample_user) == OLD


def test_placing_an_order_clears_the_cart_and_stamps_activity(app, db, sample_user, user_address, sample_product):
    _cart_with(db, sample_user, (sample_product, 2))
    returning_customer(db, sample_user, user_address)
    orders_water(app, db, sample_user, user_address, sample_product)
    db.session.expire_all()
    assert CartItem.query.join(Cart).filter(Cart.user_id == sample_user.id).count() == 0
    assert _activity(db, sample_user) == TOUCHED


def _accounts(db):
    primary = make_customer(db, first_name="Web", registration_source="web", email="web@example.com", created_at=at(-30))
    secondary = make_customer(db, first_name="Tg", registration_source="telegram", telegram=True, created_at=at(-20))
    return primary, secondary


def _merge(primary, secondary):
    result = cross_platform_sync_service.auto_link_accounts(
        primary_user=primary, secondary_user=secondary, link_type="merge"
    )
    assert result["success"], result
    return result


def _lines(db, user):
    db.session.expire_all()
    cart = Cart.query.filter_by(user_id=user.id).one()
    return sorted((line.product_id, line.quantity) for line in cart.cart_items)


def test_a_merge_moves_the_secondary_cart_and_stamps_activity(app, db, sample_category):
    a, b = make_product(db, sample_category, "A"), make_product(db, sample_category, "B")
    primary, secondary = _accounts(db)
    primary_id, secondary_id = primary.id, secondary.id
    _cart_with(db, primary, (a, 1))
    _cart_with(db, secondary, (b, 2))
    _merge(primary, secondary)
    primary = db.session.get(type(primary), primary_id)
    assert _lines(db, primary) == sorted([(a.id, 1), (b.id, 2)])
    assert Cart.query.filter_by(user_id=secondary_id).count() == 0
    assert _activity(db, primary) == TOUCHED


def test_a_merge_reassigns_a_cart_when_the_primary_has_none(app, db, sample_category):
    b = make_product(db, sample_category, "B")
    primary, secondary = _accounts(db)
    primary_id = primary.id
    _cart_with(db, secondary, (b, 2))
    _merge(primary, secondary)
    primary = db.session.get(type(primary), primary_id)
    assert _lines(db, primary) == [(b.id, 2)]
    assert _activity(db, primary) == TOUCHED


def test_a_merge_without_a_secondary_cart_leaves_the_primary_alone(app, db, sample_category):
    a = make_product(db, sample_category, "A")
    primary, secondary = _accounts(db)
    primary_id = primary.id
    _cart_with(db, primary, (a, 1))
    _merge(primary, secondary)
    primary = db.session.get(type(primary), primary_id)
    assert _activity(db, primary) == OLD


def test_a_merge_of_an_empty_secondary_cart_leaves_the_primary_alone(app, db, sample_category):
    """No line moved, so the primary cart's activity stays (a stamp here would re-open R-CART after its
    episode closed: spec §6, a no-op never moves `carts.updated_at`)."""
    a = make_product(db, sample_category, "A")
    primary, secondary = _accounts(db)
    primary_id, secondary_id = primary.id, secondary.id
    _cart_with(db, primary, (a, 1))
    _cart_with(db, secondary)
    _merge(primary, secondary)
    primary = db.session.get(type(primary), primary_id)
    assert _lines(db, primary) == [(a.id, 1)]
    assert Cart.query.filter_by(user_id=secondary_id).count() == 0
    assert _activity(db, primary) == OLD


def test_a_merge_of_an_empty_secondary_cart_into_no_cart_moves_nothing(app, db):
    primary, secondary = _accounts(db)
    primary_id, secondary_id = primary.id, secondary.id
    _cart_with(db, secondary)
    _merge(primary, secondary)
    db.session.expire_all()
    assert Cart.query.filter(Cart.user_id.in_([primary_id, secondary_id])).count() == 0
