"""The data migration 20261210_1220 (spec 2026-12-10 §6): a cart's stamp moves to its newest line's when that is
newer, and only then. Runs the migration's own `backfill` against the test database."""

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from business_app.models.cart import Cart, CartItem
from tests.integration.reorder_reminder_builders import make_customer, make_product

pytestmark = pytest.mark.integration

MIGRATION = (
    Path(__file__).resolve().parents[2] / "business_app/migrations/versions/20261210_1220_carts_updated_at_backfill.py"
)
CART_AT = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)


def _backfill(db):
    spec = importlib.util.spec_from_file_location("carts_updated_at_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.backfill(db.session.connection())
    db.session.commit()
    db.session.expire_all()
    return result


def _cart(db, product, cart_at, line_days):
    """A cart stamped `cart_at` with one line per entry of `line_days` (days past CART_AT). The stamps are set by
    SQL after the insert, so `onupdate` does not overwrite them."""
    user = make_customer(db)
    cart = Cart(user_id=user.id)
    db.session.add(cart)
    db.session.flush()
    for days in line_days:
        other = make_product(db, product.category, f"Line {days} of cart {cart.id}")
        db.session.add(CartItem(cart_id=cart.id, product_id=other.id, quantity=1))
    db.session.commit()
    items = CartItem.query.filter_by(cart_id=cart.id).order_by(CartItem.id).all()
    for item, days in zip(items, line_days):
        db.session.execute(
            text("UPDATE cart_items SET updated_at = :at WHERE id = :id"),
            {"at": CART_AT + timedelta(days=days), "id": item.id},
        )
    db.session.execute(text("UPDATE carts SET updated_at = :at WHERE id = :id"), {"at": cart_at, "id": cart.id})
    db.session.commit()
    return cart.id


def _at(db, cart_id):
    value = db.session.get(Cart, cart_id).updated_at
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@pytest.fixture
def carts(db, sample_category, sample_product):
    a = _cart(db, sample_product, CART_AT, [1, 3])
    b = _cart(db, sample_product, CART_AT + timedelta(days=5), [1])
    c = _cart(db, sample_product, CART_AT, [])
    return a, b, c


def test_backfill_moves_only_carts_whose_newest_line_is_newer(db, carts):
    a, b, c = carts
    assert _backfill(db) == 1
    assert (_at(db, a), _at(db, b), _at(db, c)) == (
        CART_AT + timedelta(days=3),
        CART_AT + timedelta(days=5),
        CART_AT,
    )


def test_backfill_twice_changes_nothing_the_second_time(db, carts):
    _backfill(db)
    assert _backfill(db) == 0
