"""GET /api/v1/staff/delivery/me/location-nudge: is the driver due a "please share your location" reminder?

The backend owns the whole decision and the interval (the bot keeps no copy of either). Clock: 05:10 UTC is 10:10
Tashkent, inside the 09:00-18:00 roster; 14:10 UTC is 19:10 local, after it.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.user import User
from shared.enums import DeliveryStatus, UserRole, UserType
from tests.unit.test_staff_route_optimization_api import (  # noqa: F401 — fixtures + helpers
    _auth_headers,
    _make_assigned_delivery,
    customer,
    driver,
    driver_person,
)

URL = "/api/v1/staff/delivery/me/location-nudge"
ON_SHIFT = datetime(2026, 12, 11, 5, 10, tzinfo=UTC)
OFF_SHIFT = datetime(2026, 12, 11, 14, 10, tzinfo=UTC)
CLOCK = "business_app.utils.timezone_utils.get_utc_now"


def _roster(db, person, last_fix):
    person.working_hours_start = "09:00"
    person.working_hours_end = "18:00"
    person.last_location_update = last_fix
    db.session.commit()


def _get(app, client, user, now):
    with patch(CLOCK, return_value=now):
        return client.get(URL, headers=_auth_headers(app, user.id))


def _data(response):
    assert response.status_code == 200
    body = response.get_json()
    assert body["success"] is True
    return body["data"]


@pytest.mark.unit
class TestLocationNudge:
    def test_stale_idle_driver_on_shift_is_due(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, ON_SHIFT - timedelta(minutes=21))
        assert _data(_get(app, client, driver, ON_SHIFT)) == {"due": True, "reason": "due", "interval_seconds": 1200}

    def test_assigned_only_driver_is_still_due(self, app, client, db, driver, driver_person, customer):
        _roster(db, driver_person, ON_SHIFT - timedelta(minutes=21))
        _make_assigned_delivery(db, customer.id, driver.id, 41.3, 69.26, "ORD-n1")
        assert _data(_get(app, client, driver, ON_SHIFT)) == {"due": True, "reason": "due", "interval_seconds": 1200}

    def test_never_shared_driver_is_due(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, None)
        assert _data(_get(app, client, driver, ON_SHIFT))["due"] is True

    def test_fresh_fix_is_not_due(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, ON_SHIFT - timedelta(minutes=19))
        assert _data(_get(app, client, driver, ON_SHIFT)) == {
            "due": False,
            "reason": "fresh",
            "interval_seconds": 1200,
        }

    @pytest.mark.parametrize(
        "status", [DeliveryStatus.PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED]
    )
    def test_driver_in_transit_is_never_due(self, app, client, db, driver, driver_person, customer, status):
        _roster(db, driver_person, ON_SHIFT - timedelta(hours=3))
        delivery = _make_assigned_delivery(db, customer.id, driver.id, 41.3, 69.26, "ORD-n2")
        delivery.status = status
        db.session.commit()
        assert _data(_get(app, client, driver, ON_SHIFT)) == {
            "due": False,
            "reason": "in_progress",
            "interval_seconds": 1200,
        }

    def test_off_shift_is_not_due(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, OFF_SHIFT - timedelta(hours=3))
        data = _data(_get(app, client, driver, OFF_SHIFT))
        assert (data["due"], data["reason"]) == (False, "off_shift")

    def test_unavailable_driver_is_not_due(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, ON_SHIFT - timedelta(hours=3))
        driver_person.is_available = False
        db.session.commit()
        data = _data(_get(app, client, driver, ON_SHIFT))
        assert (data["due"], data["reason"]) == (False, "off_shift")

    def test_driver_without_profile_is_not_due(self, app, client, db, driver):
        assert _data(_get(app, client, driver, ON_SHIFT)) == {
            "due": False,
            "reason": "no_driver_profile",
            "interval_seconds": 1200,
        }

    def test_non_driver_gets_403(self, app, client, db):
        user = User(
            email="nudge-cust@example.com",
            phone="+998900000555",
            password_hash="x",
            first_name="C",
            last_name="C",
            user_type=UserType.INDIVIDUAL,
            role=UserRole.CUSTOMER,
            is_verified=True,
        )
        db.session.add(user)
        db.session.commit()
        assert _get(app, client, user, ON_SHIFT).status_code == 403

    def test_unauthenticated_gets_401(self, client):
        assert client.get(URL).status_code == 401

    def test_interval_follows_config(self, app, client, db, driver, driver_person):
        _roster(db, driver_person, ON_SHIFT - timedelta(minutes=11))
        app.config["DRIVER_LOCATION_NUDGE_SECONDS"] = 600
        try:
            assert _data(_get(app, client, driver, ON_SHIFT)) == {
                "due": True,
                "reason": "due",
                "interval_seconds": 600,
            }
        finally:
            app.config.pop("DRIVER_LOCATION_NUDGE_SECONDS", None)
