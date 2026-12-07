"""
Unit tests for CartService aligned with current implementation.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from business_app.services.cart_service import CartService
from business_app.utils.exceptions import ValidationError, NotFoundError


@pytest.fixture
def cart_service(app):
    with app.app_context():
        return CartService()


@pytest.mark.unit
@pytest.mark.cart
class TestCartService:
    def test_calculate_cart_estimate_empty_raises(self, cart_service, sample_user):
        with pytest.raises(ValidationError, match="Cart cannot be empty"):
            cart_service.calculate_cart_estimate(sample_user.id, [])

    def test_calculate_cart_estimate_valid_line(self, cart_service, sample_user, sample_product):
        estimate = cart_service.calculate_cart_estimate(
            sample_user.id, [{"product_id": sample_product.id, "quantity": 2}]
        )

        assert len(estimate["items"]) == 1
        assert estimate["items"][0]["product_id"] == sample_product.id
        assert estimate["items"][0]["quantity"] == 2

    def test_calculate_cart_estimate_duplicate_product_raises(self, cart_service, sample_user, sample_product):
        with pytest.raises(ValidationError) as excinfo:
            cart_service.calculate_cart_estimate(
                sample_user.id,
                [
                    {"product_id": sample_product.id, "quantity": 1},
                    {"product_id": sample_product.id, "quantity": 2},
                ],
            )

        assert "Duplicate item" in excinfo.value.message

    def test_calculate_cart_estimate_user_not_found(self, cart_service, sample_product):
        with pytest.raises(NotFoundError):
            cart_service.calculate_cart_estimate(
                user_id=999999,
                items=[{"product_id": sample_product.id, "quantity": 1}],
            )

    def test_calculate_cart_estimate_returns_pricing(self, cart_service, sample_user, sample_product):
        estimate = cart_service.calculate_cart_estimate(
            user_id=sample_user.id,
            items=[{"product_id": sample_product.id, "quantity": 2}],
        )

        assert "pricing" in estimate
        assert estimate["pricing"]["items_subtotal"] > 0
        assert "delivery" in estimate
        assert "validation" in estimate

    def test_calculate_cart_estimate_uses_contract_price_only_at_the_contract_address(
        self,
        cart_service,
        sample_product,
        db,
    ):
        """The contract cash price at the bound office; the catalogue at the same customer's home (spec 2026-12-07)."""
        from business_app.models.user import UserAddress
        from tests.integration.contract_pricing_factory import CASH, CATALOGUE, make_contract, make_workplace

        user, office = make_workplace(db)
        make_contract(db, user, sample_product)
        home = UserAddress(user_id=user.id, title="Home", full_address="Home 1", city="Tashkent",
                           latitude=41.35, longitude=69.25)
        db.session.add(home)
        db.session.commit()

        def unit_price(address):
            # D5 (spec 2026-10-09): a contract price applies only on a NAMED method.
            estimate = cart_service.calculate_cart_estimate(
                user.id,
                [{"product_id": sample_product.id, "quantity": 2}],
                delivery_address_id=address.id,
                payment_method="cash",
            )
            return Decimal(str(estimate["items"][0]["unit_price"]))

        assert unit_price(office) == CASH
        assert unit_price(home) == CATALOGUE

    def test_calculate_cart_estimate_uses_reservation_aware_inventory(self, cart_service, sample_user, sample_product):
        cart_service._inventory_service = MagicMock()
        cart_service._inventory_service.check_product_availability.return_value = SimpleNamespace(
            is_available=False,
            reason="Insufficient stock",
            available_quantity=4,
            reserved_quantity=3,
        )

        with pytest.raises(ValidationError) as excinfo:
            cart_service.calculate_cart_estimate(sample_user.id, [{"product_id": sample_product.id, "quantity": 5}])

        assert "Only 4 available (reserved: 3), requested 5" in excinfo.value.message
        assert excinfo.value.error_code == "ORDER_STOCK_UNAVAILABLE"

    def test_add_item_to_cart_rejects_insufficient_available_quantity(
        self,
        cart_service,
        sample_user,
        sample_product,
    ):
        cart_service._inventory_service = MagicMock()
        cart_service._inventory_service.check_product_availability.return_value = SimpleNamespace(
            is_available=False,
            reason="Insufficient stock",
            available_quantity=2,
            reserved_quantity=5,
        )

        with pytest.raises(ValidationError, match="Only 2 available"):
            cart_service.add_item_to_cart(
                user_id=sample_user.id,
                product_id=sample_product.id,
                quantity=3,
            )

    def test_calculate_cart_estimate_rejects_quantity_below_min_order_quantity(
        self, cart_service, sample_user, sample_product, db
    ):
        sample_product.min_order_quantity = 3
        db.session.add(sample_product)
        db.session.commit()

        with pytest.raises(ValidationError) as excinfo:
            cart_service.calculate_cart_estimate(sample_user.id, [{"product_id": sample_product.id, "quantity": 2}])

        assert "minimum order quantity is 3" in excinfo.value.message
        assert "you ordered 2" in excinfo.value.message

    def test_calculate_cart_estimate_passes_at_min_order_quantity(
        self, cart_service, sample_user, sample_product, db
    ):
        sample_product.min_order_quantity = 3
        db.session.add(sample_product)
        db.session.commit()

        estimate = cart_service.calculate_cart_estimate(
            sample_user.id, [{"product_id": sample_product.id, "quantity": 3}]
        )

        assert len(estimate["items"]) == 1
        assert estimate["items"][0]["quantity"] == 3
