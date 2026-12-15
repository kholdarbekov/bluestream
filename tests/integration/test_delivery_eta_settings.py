"""The delivery-time settings on the admin Settings page reach the code that uses them (spec 2026-12-13, group
`delivery`, ETA tunables).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the Google Routes call behind the "driver is on the way" estimate, the engine run and the staff card that
shows its per-stop times, and the cars the engine plans a later day with. A deploy with no saved rows keeps today's
values (the GET row's default is the config's own).

Faked, as external I/O only: Redis (the call counter and the kept plan), the Google HTTP request, Celery publishing.
"""

from datetime import timedelta

import pytest

from business_app.models.app_setting import AppSetting
from business_app.services.eta_plan.engine import EtaEngine
from business_app.services.eta_plan.supply import cars_for_day
from business_app.utils import google_routes as gr
from business_app.utils.local_windows import local_instant_at_minutes, work_day_of
from shared import business_config
from shared.enums import DeliveryStatus
from shared.redis_keyspace import RedisKeyspace
from shared.settings import REGISTRY, get_setting
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.eta_plan_builders import (  # noqa: F401 -- the fixtures
    eleven_yesterday,
    eta_redis_fixture,
    make_driver,
    open_session,
    order_at_km,
    rebase_clock_fixture,
    recompute_requests_fixture,
    tap,
)
from tests.unit.test_google_routes_daily_cap import (
    A_LEG,
    DESTINATION,
    NOON_UTC,
    ORIGIN,
    TODAY_KEY,
    FakeCallCounterRedis,
    FakeGoogle,
    freeze_clock,
)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"
CARD = "/api/v1/staff/delivery/active"

# This chunk's keys and the business_config value each one ships with today.
CHUNK = (
    "GOOGLE_ROUTES_DAILY_CAP", "ETA_OFF_ROAD_MINUTES", "ETA_HEADROOM_SEED", "ETA_HEADROOM_MIN_LEGS",
    "ETA_HEADROOM_PRIOR_LEGS", "ETA_STALE_DOOR_ALLOWANCE_MINUTES", "ETA_STALE_DEPOT_ALLOWANCE_MINUTES",
    "ETA_PLAN_SNAPSHOT_TTL_SECONDS", "ETA_SESSION_ACTIVITY_HOURS", "ETA_HISTORY_WORK_DAYS",
    "ETA_HISTORY_LOOKBACK_DAYS", "ETA_MIN_DRIVER_DAYS", "ETA_FLEET_START_SEED_MINUTES", "ETA_FLEET_END_SEED_MINUTES",
    "ETA_START_GRACE_MINUTES", "ETA_START_ROLL_MINUTES", "ETA_LOADING_ALLOWANCE_MINUTES", "ETA_FULL_LOAD_SESSIONS",
    "ETA_RELOAD_FULL_BOTTLES_DEFAULT", "ETA_UNKNOWN_LEG_KM", "ETA_UNCONFIRMED_HORIZON_DAYS",
    "ETA_NOT_STARTED_EXTRA_HI_MINUTES", "ETA_RECORD_MOVE_MINUTES",
)


def _client(app):
    return app.test_client(use_cookies=False)


def _patch(app, headers, changes):
    return _client(app).patch(SETTINGS, json={"changes": changes}, headers=headers)


def _saved(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _refused(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"]


def test_with_no_saved_rows_every_eta_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get(SETTINGS, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key in CHUNK:
        shipped = getattr(business_config, key)
        row = rows[key]
        assert row["group"] == "delivery" and REGISTRY[key].apply == "live", key
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (shipped, shipped, None), key
        assert app.config[key] == shipped, key
    # The kill switch keeps each environment's config-class value: on in production, off in the tests' config.
    assert business_config.ETA_SHADOW_ENGINE_ENABLED is True
    assert rows["ETA_SHADOW_ENGINE_ENABLED"]["default_value"] is False is app.config["ETA_SHADOW_ENGINE_ENABLED"]


def test_the_saved_daily_cap_is_the_one_the_google_call_obeys(app, db, admin_claim_headers, monkeypatch):
    counter, google = FakeCallCounterRedis({TODAY_KEY: 3}), FakeGoogle()
    monkeypatch.setattr(gr, "redis_client", counter)
    monkeypatch.setattr(gr, "request_with_retry", google)
    monkeypatch.setitem(app.config, "GOOGLE_ROUTES_API_KEY", "g-key")
    freeze_clock(monkeypatch, NOON_UTC)

    assert gr.get_traffic_aware_leg(ORIGIN, DESTINATION) == A_LEG       # the 4th call of the day, under 150

    _saved(app, admin_claim_headers, {"GOOGLE_ROUTES_DAILY_CAP": 4})
    assert gr.get_traffic_aware_leg(ORIGIN, DESTINATION) is None        # the 5th, over the saved 4
    _saved(app, admin_claim_headers, {"GOOGLE_ROUTES_DAILY_CAP": 0})
    assert gr.get_traffic_aware_leg(ORIGIN, DESTINATION) is None        # 0 switches Google off
    assert len(google.requests) == 1

    reset = _client(app).post(RESET, json={"keys": ["GOOGLE_ROUTES_DAILY_CAP"]}, headers=admin_claim_headers)
    assert reset.status_code == 200, reset.get_data(as_text=True)
    assert gr.get_traffic_aware_leg(ORIGIN, DESTINATION) == A_LEG       # back to 150
    assert len(google.requests) == 2


def test_the_cap_is_bounded(app, db, admin_claim_headers):
    assert _refused(app, admin_claim_headers, {"GOOGLE_ROUTES_DAILY_CAP": -1}) == {
        "GOOGLE_ROUTES_DAILY_CAP": "Must be at least 0"
    }
    assert AppSetting.query.count() == 0


def test_the_kill_switch_and_the_kept_plan_s_lifetime_reach_the_engine_and_the_staff_card(
    app, db, eta_redis, recompute_requests, rebase_clock, admin_claim_headers, monkeypatch
):
    from business_app.services.eta_plan import published

    now = eleven_yesterday()
    monkeypatch.setattr(published, "get_utc_now", lambda: now + timedelta(minutes=1))
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    order = order_at_km(db, 1.5, created_at=now - timedelta(minutes=20), driver=driver)
    tap(db, order.delivery, DeliveryStatus.ASSIGNED, now - timedelta(minutes=19))
    rebase_clock(now)

    def card():
        response = _client(app).get(CARD, headers=driver_headers(app, driver))
        assert response.status_code == 200, response.get_data(as_text=True)
        [item] = response.get_json()["data"]["items"]
        return item["planned_arrival_at"], item["planned_arrival_day"]

    # The tests' config has the engine off: a run does nothing and the card shows no time.
    assert EtaEngine().recompute(now) == {"skipped": "disabled"}
    assert card() == (None, None)

    _saved(app, admin_claim_headers, {"ETA_SHADOW_ENGINE_ENABLED": True, "ETA_PLAN_SNAPSHOT_TTL_SECONDS": 3600})
    EtaEngine().recompute(now)
    assert eta_redis.expiries[RedisKeyspace.eta_plan_snapshot()] == 3600
    at, day = card()
    assert at is not None and day == "today"

    _saved(app, admin_claim_headers, {"ETA_SHADOW_ENGINE_ENABLED": False})
    assert card() == (None, None)                                   # hidden at once, the kept plan still in Redis
    assert EtaEngine().recompute(now) == {"skipped": "disabled"}


def test_the_saved_fleet_start_is_where_a_later_day_s_car_starts(app, db, rebase_clock, admin_claim_headers):
    now = eleven_yesterday()
    driver = make_driver(db)                       # rostered 09:00-18:00, no work history anywhere
    open_session(db, driver, now - timedelta(minutes=30))
    rebase_clock(now)
    tomorrow = work_day_of(now) + timedelta(days=1)

    [car] = cars_for_day(tomorrow, now)
    assert car.start_at == local_instant_at_minutes(tomorrow, business_config.ETA_FLEET_START_SEED_MINUTES)

    _saved(app, admin_claim_headers, {"ETA_FLEET_START_SEED_MINUTES": 13 * 60})
    [car] = cars_for_day(tomorrow, now)
    assert car.start_at == local_instant_at_minutes(tomorrow, 13 * 60)


def test_the_cross_field_rules_name_the_setting_they_guard(app, db, admin_claim_headers):
    # The start must stay before the end, whichever of the two is saved.
    assert _refused(app, admin_claim_headers, {"ETA_FLEET_START_SEED_MINUTES": 1200}) == {
        "ETA_FLEET_START_SEED_MINUTES": "Must be before the fleet end with no history"
    }
    assert _refused(app, admin_claim_headers, {"ETA_FLEET_END_SEED_MINUTES": 600}) == {
        "ETA_FLEET_START_SEED_MINUTES": "Must be before the fleet end with no history"
    }
    # Work days within the days searched; the per-driver minimum within the work days.
    assert _refused(app, admin_claim_headers, {"ETA_HISTORY_LOOKBACK_DAYS": 10}) == {
        "ETA_HISTORY_WORK_DAYS": "Must not be more than the days searched for them"
    }
    assert _refused(app, admin_claim_headers, {"ETA_HISTORY_WORK_DAYS": 4}) == {
        "ETA_MIN_DRIVER_DAYS": "Must not be more than the work days a driver's hours come from"
    }
    assert AppSetting.query.count() == 0

    # Consistent together: saved, and the store serves them.
    _saved(app, admin_claim_headers, {"ETA_HISTORY_LOOKBACK_DAYS": 10, "ETA_HISTORY_WORK_DAYS": 7,
                                      "ETA_MIN_DRIVER_DAYS": 3})
    assert (get_setting("ETA_HISTORY_LOOKBACK_DAYS"), app.config["ETA_HISTORY_WORK_DAYS"]) == (10, 7)
    assert app.config["ETA_MIN_DRIVER_DAYS"] == 3
