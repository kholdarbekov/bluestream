"""The route, driver-location, depot and dispatch settings on the admin Settings page reach the code that uses them
(spec 2026-12-13, group `delivery`).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the driver's location share (`POST /staff/delivery/me/location`), the staff bot's nudge check
(`GET /staff/delivery/me/location-nudge`), the route card's position status (`GET /staff/delivery/active`), the admin
Deliveries list (`GET /admin/deliveries`) and the overdue-delivery Celery task. A deploy with no saved rows keeps
today's values.

Faked, as external I/O only: the notification send of the overdue alert, the wall clock of the nudge check.
"""

from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from business_app.models.app_setting import AppSetting
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.services.notification_service import NotificationService
from business_app.tasks import delivery_tasks
from business_app.utils.helpers import get_warehouse_coordinates
from shared.enums import DeliveryStatus
from shared.settings import REGISTRY, get_setting
from tests.unit.test_driver_location_nudge_api import ON_SHIFT, _roster
from tests.unit.test_driver_location_nudge_api import URL as NUDGE
from tests.unit.test_staff_route_optimization_api import (  # noqa: F401 -- fixtures + helpers
    _auth_headers,
    _make_assigned_delivery,
    customer,
    driver,
    driver_person,
)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
SHARE = "/api/v1/staff/delivery/me/location"
ACTIVE = "/api/v1/staff/delivery/active"
DELIVERIES = "/api/v1/admin/deliveries"
CLOCK = "business_app.utils.timezone_utils.get_utc_now"

# Keys whose today's value is the config class's (env, else the shipped number).
CONFIG_KEYS = (
    "ETA_POSITION_MAX_AGE_SECONDS", "DRIVER_LOCATION_FRESH_SECONDS", "DRIVER_LOCATION_NUDGE_SECONDS",
    "COMMITTED_STOP_MAX_AGE_HOURS", "ROUTE_RESEQUENCE_MIN_GAIN_MINUTES", "ROUTE_RESEQUENCE_MIN_GAIN_RATIO",
    "ROUTE_OPTIMIZE_DEBOUNCE_SECONDS", "ROUTE_OPTIMIZE_MIN_MOVE_METERS", "ROUTE_DIVERSION_MIN_GAIN_MINUTES",
    "ROUTE_SERVICE_TIME_MINUTES", "WAREHOUSE_LATITUDE", "WAREHOUSE_LONGITUDE",
)
# Keys that were code literals: the literal moved into the def.
LITERAL_KEYS = {
    "DRIVER_LOCATION_MAX_ACCURACY_METERS": 500,
    "DELIVERY_PRIORITY_SOON_HOURS": 2,
    "DELIVERY_DELAY_ALERT_HOURS": 12,
}


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _saved(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def _refused(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def test_with_no_saved_rows_every_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key in CONFIG_KEYS:
        today = dict.__getitem__(app.config, key)
        row = rows[key]
        assert row["group"] == "delivery" and REGISTRY[key].apply == "live", key
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (today, today, None), key
        assert app.config[key] == today, key
    for key, literal in LITERAL_KEYS.items():
        row = rows[key]
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (literal, literal, None), key
        assert get_setting(key) == literal, key
    # The shipped base values (no env in the test run sets them).
    assert (app.config["DRIVER_LOCATION_FRESH_SECONDS"], app.config["DRIVER_LOCATION_NUDGE_SECONDS"]) == (1800, 1200)
    assert app.config["COMMITTED_STOP_MAX_AGE_HOURS"] == 48


def test_the_saved_accuracy_limit_is_the_one_the_location_share_obeys(
    app, db, admin_claim_headers, driver, driver_person
):
    headers = _auth_headers(app, driver.id)
    share = {"latitude": 41.31, "longitude": 69.28, "horizontal_accuracy": 400.0}

    assert _client(app).post(SHARE, json=share, headers=headers).status_code == 200      # under today's 500 m

    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_MAX_ACCURACY_METERS": 300})
    refused = _client(app).post(SHARE, json={**share, "latitude": 41.40}, headers=headers)
    assert refused.status_code == 400
    assert refused.get_json()["error_code"] == "LOCATION_TOO_COARSE"
    db.session.expire_all()
    person = DeliveryPerson.query.filter_by(user_id=driver.id).first()
    assert (person.current_location_lat, person.location_accuracy_m) == (pytest.approx(41.31), 400.0)

    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_MAX_ACCURACY_METERS": 1000})
    coarse = {**share, "latitude": 41.35, "horizontal_accuracy": 900.0}
    assert _client(app).post(SHARE, json=coarse, headers=headers).status_code == 200
    db.session.expire_all()
    assert DeliveryPerson.query.filter_by(user_id=driver.id).first().location_accuracy_m == 900.0


def test_the_saved_nudge_interval_is_what_the_staff_bot_is_told(app, db, admin_claim_headers, driver, driver_person):
    _roster(db, driver_person, ON_SHIFT - timedelta(minutes=15))
    headers = _auth_headers(app, driver.id)

    def nudge():
        with patch(CLOCK, return_value=ON_SHIFT):
            response = _client(app).get(NUDGE, headers=headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["data"]

    assert nudge() == {"due": False, "reason": "fresh", "interval_seconds": 1200}
    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_NUDGE_SECONDS": 600})
    assert nudge() == {"due": True, "reason": "due", "interval_seconds": 600}


def test_the_saved_freshness_decides_the_route_card_s_position_status(
    app, db, admin_claim_headers, driver, driver_person
):
    driver_person.last_location_update = datetime.now(UTC) - timedelta(minutes=20)
    db.session.commit()

    def status():
        response = _client(app).get(ACTIVE, headers=_auth_headers(app, driver.id))
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["data"]["location_status"]

    assert status() == "fresh"                                               # 20 min < today's 30
    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_FRESH_SECONDS": 900})
    assert status() == "stale"                                               # 20 min > the saved 15
    reset = _client(app).post(RESET, json={"keys": ["DRIVER_LOCATION_FRESH_SECONDS"]}, headers=admin_claim_headers)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert status() == "fresh"


def test_google_s_position_age_may_not_pass_the_current_position_age(app, db, admin_claim_headers):
    rule = "Must not be more than the age a shared position is current for"
    assert _refused(app, admin_claim_headers, {"ETA_POSITION_MAX_AGE_SECONDS": 2000}) == {
        "ETA_POSITION_MAX_AGE_SECONDS": rule
    }
    # Lowering the current-position age under today's 600 s breaks the same rule, from the other side.
    assert _refused(app, admin_claim_headers, {"DRIVER_LOCATION_FRESH_SECONDS": 500}) == {
        "ETA_POSITION_MAX_AGE_SECONDS": rule
    }
    assert AppSetting.query.count() == 0

    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_FRESH_SECONDS": 500, "ETA_POSITION_MAX_AGE_SECONDS": 300})
    assert (app.config["DRIVER_LOCATION_FRESH_SECONDS"], app.config["ETA_POSITION_MAX_AGE_SECONDS"]) == (500, 300)


def test_the_saved_depot_is_where_routes_and_the_plan_start(app, db, admin_claim_headers):
    today = get_warehouse_coordinates()
    _saved(app, admin_claim_headers, {"WAREHOUSE_LATITUDE": 41.2111, "WAREHOUSE_LONGITUDE": 69.1222})
    assert get_warehouse_coordinates() == (41.2111, 69.1222) != today
    assert _refused(app, admin_claim_headers, {"WAREHOUSE_LATITUDE": 91}) == {"WAREHOUSE_LATITUDE": "Must be at most 90"}


def test_the_saved_due_soon_hours_set_the_delivery_list_s_priority(
    app, db, admin_claim_headers, driver, driver_person, customer
):
    delivery = _make_assigned_delivery(db, customer.id, driver.id, 41.30, 69.26, "ORD-PRIO-1")
    delivery.scheduled_date = datetime.now(UTC) + timedelta(hours=5)
    db.session.commit()

    def priority():
        response = _client(app).get(DELIVERIES, query_string={"per_page": 100}, headers=admin_claim_headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        return {row["id"]: row["priority"] for row in response.get_json()["data"]["items"]}[delivery.id]

    assert priority() == "low"                                                # 5 h away, today's window is 2 h
    _saved(app, admin_claim_headers, {"DELIVERY_PRIORITY_SOON_HOURS": 6})
    assert priority() == "medium"


def _overdue_by(db, sample_order, delivery_driver, hours):
    eta = datetime.now(timezone.utc) - timedelta(hours=hours)
    delivery = Delivery(
        order_id=sample_order.id,
        delivery_person_id=delivery_driver.id,
        status=DeliveryStatus.IN_TRANSIT,
        scheduled_date=eta - timedelta(hours=1),
        scheduled_time_slot="09:00-11:00",
        estimated_delivery_time=eta,
    )
    db.session.add(delivery)
    # flush, not commit: SQLite drops tzinfo on a round trip (see test_monitoring_tasks_wiring), so the row is added
    # after any save and the task runs before anything commits.
    db.session.flush()
    return delivery


@pytest.fixture
def alerts(monkeypatch):
    sent = []
    monkeypatch.setattr(
        NotificationService, "send_notification",
        lambda self, user_id, notification_type, **kwargs: sent.append((user_id, notification_type, kwargs)),
    )
    return sent


def test_a_delivery_five_hours_late_alerts_no_one_by_default(
    app, db, admin_claim_headers, admin_user, sample_order, delivery_driver, alerts
):
    _overdue_by(db, sample_order, delivery_driver, 5)
    assert delivery_tasks.monitor_delivery_delays.run() == {"alerts_sent": 0, "overdue_deliveries": 1}
    assert alerts == []


def test_the_saved_alert_hours_decide_which_overdue_delivery_alerts_admins(
    app, db, admin_claim_headers, admin_user, sample_order, delivery_driver, alerts
):
    _saved(app, admin_claim_headers, {"DELIVERY_DELAY_ALERT_HOURS": 4})
    delivery = _overdue_by(db, sample_order, delivery_driver, 5)

    assert delivery_tasks.monitor_delivery_delays.run() == {"alerts_sent": 1, "overdue_deliveries": 1}
    assert [(user_id, kind) for user_id, kind, _ in alerts] == [(admin_user.id, "delivery_delay_alert")]
    assert alerts[0][2]["template_data"]["delivery_id"] == delivery.id
    assert alerts[0][2]["template_data"]["delay_minutes"] in (299, 300)
