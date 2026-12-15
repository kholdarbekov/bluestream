"""Settings group `sales_staff`, the SALES_* knobs (spec 2026-12-13): saved through the real
`PATCH /api/v1/admin/settings` and read back by the real consumers — the staff bot's nearby list, the admin outlet
edit (the dynamic `SALES_CADENCE_DAYS_{class}` read), the agent's picked visit date, the sales report range ceiling
and the agents' morning digest in Celery beat. With no override row every one of them behaves exactly as before.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from celery.schedules import crontab

from business_app.models.sales import Outlet, SalesAgentProfile
from shared import business_config
from shared.settings import REGISTRY, get_setting
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_beat_settings_reload import BeatExited, celery_module, scheduler  # noqa: F401  (fixtures)
from tests.unit.test_outlet_dedupe import PIN
from tests.unit.test_sales_agent_role import make_sales_agent_user

pytestmark = pytest.mark.integration

CHUNK_KEYS = (
    "SALES_DEDUPE_RADIUS_M",
    "SALES_GEOFENCE_RADIUS_M",
    "SALES_SUGGEST_SAFETY_FACTOR",
    "SALES_DELIVERY_LEAD_DAYS",
    "SALES_CADENCE_DAYS_A",
    "SALES_CADENCE_DAYS_B",
    "SALES_CADENCE_DAYS_C",
    "SALES_VISIT_AUTO_ABANDON_HOURS",
    "SALES_CONFIRMATION_TTL_HOURS",
    "SALES_STOCK_QTY_MAX",
    "SALES_RATE_HISTORY_DAYS",
    "SALES_AT_RISK_RATIO",
    "SALES_DORMANT_DAYS",
    "SALES_UNVISITED_ALERT_DAYS",
    "SALES_DIGEST_LOCAL_TIME",
    "SALES_NEARBY_LIMIT",
    "SALES_SHORT_VISIT_SECONDS",
    "SALES_METRICS_MAX_RANGE_DAYS",
    "SALES_PAY_SYNC_LOOKBACK_DAYS",
    "SALES_PAY_SYNC_TOUCH_DAYS",
    "SALES_PAY_ONDEMAND_SYNC_SECONDS",
    "SALES_STAFF_APPROVAL_HOLD_HOURS",
)

OUTLETS = "/api/v1/staff/sales/outlets"
ADMIN_OUTLETS = "/api/v1/admin/sales/outlets"
METRICS = "/api/v1/admin/sales/agents/metrics"
DIGEST_ENTRY = "send-agent-morning-digest"
LAST_VISIT = datetime(2026, 9, 1, 6, 0, tzinfo=UTC)


@pytest.fixture
def agent(db):
    user = make_sales_agent_user(db, staff_roles=["sales_agent"])
    db.session.add(SalesAgentProfile(user_id=user.id, districts=["chilanzar"]))
    db.session.commit()
    return user


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


# ── zero rows: nothing changes ────────────────────────────────────────────


@pytest.mark.parametrize("key", CHUNK_KEYS)
def test_with_no_override_each_setting_is_the_value_its_readers_use_today(app, key):
    definition = REGISTRY[key]
    assert definition.group == "sales_staff"
    assert definition.default() == getattr(business_config, key) == app.config[key]
    assert get_setting(key) == app.config[key]
    definition.check(definition.coerce(definition.to_json(definition.default())))  # today's value is in bounds


def test_the_agent_visit_hour_defaults_to_the_old_nine_oclock(app):
    assert get_setting("SALES_AGENT_VISIT_LOCAL_HOUR") == 9


def test_the_page_lists_the_sales_settings(app, db, admin):  # noqa: F811
    rows = {
        row["key"]: row
        for row in _ok(_client(app).get("/api/v1/admin/settings", headers=admin)).get_json()["data"]["settings"]
    }
    for key in CHUNK_KEYS + ("SALES_AGENT_VISIT_LOCAL_HOUR",):
        assert rows[key]["group"] == "sales_staff" and rows[key]["override_value"] is None, key
    assert rows["SALES_DIGEST_LOCAL_TIME"]["apply"] == "live" and rows["SALES_DIGEST_LOCAL_TIME"]["restart_services"] == []


# ── the staff bot's nearby list ───────────────────────────────────────────


def test_the_nearby_list_is_capped_by_the_saved_limit(app, db, admin, sales_agent_auth_headers, sales_agent_user):  # noqa: F811
    for index in range(4):
        db.session.add(
            Outlet(
                name=f"Do'kon {index}", outlet_type="grocery_store", stage="active",
                latitude=PIN[0] + index * 0.0005, longitude=PIN[1], assigned_agent_user_id=sales_agent_user.id,
            )
        )
    db.session.commit()
    query = {"scope": "nearby", "lat": PIN[0], "lng": PIN[1]}

    before = _ok(_client(app).get(OUTLETS, headers=sales_agent_auth_headers, query_string=query))
    assert len(before.get_json()["data"]["items"]) == 4

    _ok(_patch(app, admin, {"SALES_NEARBY_LIMIT": 2}))

    after = _ok(_client(app).get(OUTLETS, headers=sales_agent_auth_headers, query_string=query)).get_json()
    assert [row["name"] for row in after["data"]["items"]] == ["Do'kon 0", "Do'kon 1"]
    assert after["meta"]["per_page"] == 2


def test_a_nearby_limit_past_one_telegram_message_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"SALES_NEARBY_LIMIT": 51})
    assert response.status_code == 400
    assert "SALES_NEARBY_LIMIT" in response.get_json()["data"]["errors"]
    assert get_setting("SALES_NEARBY_LIMIT") == business_config.SALES_NEARBY_LIMIT


# ── due dates: the class cadence (dynamic key) and the agent's picked day ─


def _visited(db, agent, *, outlet_class, **columns):
    outlet = Outlet(
        name="Bahor market", outlet_type="grocery_store", stage="active", outlet_class=outlet_class,
        district="chilanzar", assigned_agent_user_id=agent.id, last_visit_at=LAST_VISIT, **columns,
    )
    db.session.add(outlet)
    db.session.commit()
    return outlet


def _due(response):
    return datetime.fromisoformat(response.get_json()["data"]["outlet"]["next_visit_due_at"])


def test_a_saved_class_a_cadence_moves_the_due_date_the_admin_edit_publishes(
    app, db, admin, admin_claim_headers, agent  # noqa: F811
):
    outlet = _visited(db, agent, outlet_class="C")
    _ok(_patch(app, admin, {"SALES_CADENCE_DAYS_A": 3}))

    moved = _ok(_client(app).put(f"{ADMIN_OUTLETS}/{outlet.id}", json={"class": "A"}, headers=admin_claim_headers))

    assert _due(moved) == LAST_VISIT + timedelta(days=3)


def test_with_no_override_class_a_keeps_its_weekly_cadence(app, db, admin_claim_headers, agent):
    outlet = _visited(db, agent, outlet_class="C")

    moved = _ok(_client(app).put(f"{ADMIN_OUTLETS}/{outlet.id}", json={"class": "A"}, headers=admin_claim_headers))

    assert _due(moved) == LAST_VISIT + timedelta(days=7)


@pytest.mark.parametrize("hour, due_utc_hour", [(None, 4), (14, 9)])
def test_the_agents_picked_day_falls_due_at_the_saved_local_hour(
    app, db, admin, admin_claim_headers, agent, hour, due_utc_hour  # noqa: F811
):
    """The agent picked 3 Sep at visit close: due at that day's start hour, Tashkent (UTC+5)."""
    outlet = _visited(db, agent, outlet_class="C", agent_next_visit_at=date(2026, 9, 3))
    if hour is not None:
        _ok(_patch(app, admin, {"SALES_AGENT_VISIT_LOCAL_HOUR": hour}))

    edited = _ok(_client(app).put(f"{ADMIN_OUTLETS}/{outlet.id}", json={"class": "A"}, headers=admin_claim_headers))

    assert _due(edited) == datetime(2026, 9, 3, due_utc_hour, 0, tzinfo=UTC)


# ── the sales report range ceiling ────────────────────────────────────────

NINETY_THREE_DAYS = {"start_date": "2026-06-01", "end_date": "2026-09-01"}


def test_the_report_range_ceiling_follows_the_saved_value(app, db, admin, admin_claim_headers):  # noqa: F811
    refused = _client(app).get(METRICS, headers=admin_claim_headers, query_string=NINETY_THREE_DAYS)
    assert refused.status_code == 400 and refused.get_json()["error_code"] == "SALES_DATE_RANGE_INVALID"

    _ok(_patch(app, admin, {"SALES_METRICS_MAX_RANGE_DAYS": 120}))

    _ok(_client(app).get(METRICS, headers=admin_claim_headers, query_string=NINETY_THREE_DAYS))


def test_a_ceiling_below_the_outlet_pages_ninety_days_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"SALES_METRICS_MAX_RANGE_DAYS": 89})
    assert response.status_code == 400
    assert "SALES_METRICS_MAX_RANGE_DAYS" in response.get_json()["data"]["errors"]


# ── the agents' morning digest in Celery beat ─────────────────────────────


def test_saving_the_digest_time_restarts_beat_which_schedules_the_digest_then(
    app, db, admin, celery_module, scheduler  # noqa: F811
):
    hour, minute = (int(part) for part in business_config.SALES_DIGEST_LOCAL_TIME.split(":"))
    assert celery_module.make_celery(app).conf.beat_schedule[DIGEST_ENTRY]["schedule"] == crontab(
        hour=hour, minute=minute
    )
    scheduler.sync()
    assert scheduler.exits == []

    saved = _ok(_patch(app, admin, {"SALES_DIGEST_LOCAL_TIME": "7:05"}))
    assert saved.get_json()["data"]["restart_required"] == []
    assert get_setting("SALES_DIGEST_LOCAL_TIME") == "07:05"

    with pytest.raises(BeatExited):
        scheduler.sync()
    assert scheduler.exits == [0]
    rebuilt = celery_module.make_celery(app)
    assert rebuilt.conf.beat_schedule[DIGEST_ENTRY]["schedule"] == crontab(hour=7, minute=5)


def test_a_malformed_digest_time_never_reaches_beat(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"SALES_DIGEST_LOCAL_TIME": "25:00"})
    assert response.status_code == 400
    assert "SALES_DIGEST_LOCAL_TIME" in response.get_json()["data"]["errors"]
    assert get_setting("SALES_DIGEST_LOCAL_TIME") == business_config.SALES_DIGEST_LOCAL_TIME
