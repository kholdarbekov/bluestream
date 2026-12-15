"""
Unit tests for DeliveryService aligned with current implementation.
"""

import pytest

from business_app.services.delivery_service import DeliveryService
from business_app.utils.exceptions import NotFoundError
from shared.constants import TASHKENT_COORDINATES


@pytest.fixture
def delivery_service(app):
    with app.app_context():
        return DeliveryService()


@pytest.mark.unit
@pytest.mark.delivery
class TestDeliveryService:
    def test_calculate_delivery_fee_free_over_threshold(self, delivery_service):
        fee = delivery_service.calculate_delivery_fee(41.2995, 69.2401, 60000)
        assert fee == 0

    def test_create_delivery_raises_when_order_missing(self, delivery_service, db):
        with pytest.raises(NotFoundError, match="Order not found"):
            delivery_service.create_delivery(order_id=999999)

    def test_store_coordinates_do_not_track_warehouse_config(self, app, monkeypatch):
        """The origin `Delivery.distance_km` is measured from stays the
        geographic centre, independent of the warehouse config (route
        optimization's last-resort start anchor, WAREHOUSE_LATITUDE/LONGITUDE),
        even though the two happen to share a default value today. The
        distance is stored only: coverage is TASHKENT_POLYGON alone."""
        with app.app_context():
            monkeypatch.setitem(app.config, "WAREHOUSE_LATITUDE", 41.0111)
            monkeypatch.setitem(app.config, "WAREHOUSE_LONGITUDE", 69.5222)

            service = DeliveryService()

            assert service.store_latitude == TASHKENT_COORDINATES["latitude"]
            assert service.store_longitude == TASHKENT_COORDINATES["longitude"]
