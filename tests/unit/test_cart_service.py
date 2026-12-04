"""
Unit tests for CartService aligned with current implementation.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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

    def test_calculate_cart_estimate_uses_contract_price_for_entity_user(
        self,
        cart_service,
        sample_user,
        sample_product,
        db,
    ):
        sample_user.user_type = "entity"
        db.session.add(sample_user)
        db.session.commit()

        corporate_service = MagicMock()
        corporate_service.resolve_contract_pricing_for_user_product.return_value = {
            "unit_price": Decimal("12500.00"),
            "contract": None,
            "contract_price_row": None,
            "pricing_source": "contract_cash",
            "contract_price_at_checkout": True,
        }

        with patch(
            "business_app.utils.service_factory.get_corporate_contract_service",
            return_value=corporate_service,
        ):
            # D5 (spec 2026-10-09): a contract price applies only on a NAMED method.
            estimate = cart_service.calculate_cart_estimate(
                sample_user.id,
                [{"product_id": sample_product.id, "quantity": 2}],
                payment_method="cash",
            )

        assert estimate["items"][0]["unit_price"] == 12500.0
        assert estimate["items"][0]["subtotal"] == 25000.0
        corporate_service.resolve_contract_pricing_for_user_product.assert_called_once_with(
            user_id=sample_user.id,
            product_id=sample_product.id,
            fallback_price=Decimal("15000.0"),
            payment_method="cash",
        )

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
