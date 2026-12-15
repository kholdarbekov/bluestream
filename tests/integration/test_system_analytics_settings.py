"""Analytics settings on the Settings page (group `system`, section `analytics`, spec 2026-12-13 §8): the nightly KPI
alert levels, the weekly report's insight thresholds, the forecast lengths, history and history floor, the
inactive-customer period, the order-count bands and the period the admin analytics cover when no dates are sent.

Each test saves the way the admin UI does (`PATCH /api/v1/admin/settings` with an admin token), then drives the real
consumer: the KPI task, the weekly report's insight builder, the demand-forecast task, the Analytics page's
`/api/v1/analytics/predictions` and `/api/v1/analytics/customers`, and the Inactive customers list. With no override
rows every consumer does what it did before the page existed.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import Date, type_coerce
from sqlalchemy import func as sa_func

from business_app.models.analytics import AnalyticsReport
from business_app.models.loyalty import LoyaltyTransaction
from business_app.models.order import Order
from business_app.models.user import User
from business_app.services import analytics_service as analytics_service_module
from business_app.services.analytics_service import AnalyticsService
from business_app.tasks import analytics_tasks
from business_app.utils.constants import LoyaltyTransactionType
from business_app.utils.local_windows import local_date, local_day_bounds
from shared.enums import OrderStatus, UserRole, UserStatus, UserType
from shared.settings import get_setting
from tests.integration.test_admin_settings_api import CLIENT, _client, _patch, admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

PREDICTIONS = "/api/v1/analytics/predictions"
CUSTOMERS = "/api/v1/analytics/customers"
INACTIVE = "/api/v1/admin/analytics/inactive-customers"

TODAYS_VALUES = {
    "KPI_DROP_ALERT_PERCENT": 50,
    "KPI_DELIVERY_FAILURE_ALERT_PERCENT": 10,
    "REPORT_REVENUE_GROWTH_STRONG_PERCENT": 10,
    "REPORT_REVENUE_DECLINE_PERCENT": 5,
    "REPORT_COMPLETION_TARGET_PERCENT": 85,
    "REPORT_REPEAT_HIGH_PERCENT": 40,
    "REPORT_REPEAT_LOW_PERCENT": 20,
    "REPORT_DELIVERY_SUCCESS_TARGET_PERCENT": 95,
    "REPORT_AVG_DELIVERY_HOURS_LIMIT": 4.0,
    "DEMAND_FORECAST_DAYS": 30,
    "REVENUE_FORECAST_DAYS": 90,
    "FORECAST_HISTORY_DAYS": 90,
    "FORECAST_MIN_HISTORY_DAYS": 30,
    "ADMIN_DASHBOARD_DEFAULT_DAYS": 30,
    "ANALYTICS_INACTIVE_CUSTOMER_DAYS": 30,
    "ANALYTICS_OCCASIONAL_MAX_ORDERS": 5,
    "ANALYTICS_REGULAR_MAX_ORDERS": 15,
}


def test_zero_rows_keep_todays_values(app):
    assert {key: get_setting(key) for key in TODAYS_VALUES} == TODAYS_VALUES


def _customer(db, phone, *, created_days_ago=0):
    user = User(
        email=f"{phone[-7:]}@example.com",
        phone=phone,
        first_name="Aziz",
        last_name="Customer",
        password_hash="unused",
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        status=UserStatus.ACTIVE,
        is_verified=True,
        created_at=datetime.now(timezone.utc) - timedelta(days=created_days_ago),
    )
    db.session.add(user)
    db.session.commit()
    return user


def _order(db, user, number, created_at, total="100000.00"):
    order = Order(
        user_id=user.id,
        order_number=number,
        status=OrderStatus.DELIVERED,
        subtotal=Decimal(total),
        delivery_fee=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        loyalty_discount=Decimal("0.00"),
        total_amount=Decimal(total),
        created_at=created_at,
    )
    db.session.add(order)
    db.session.commit()
    return order


# ── Nightly KPI check ─────────────────────────────────────────────────


def _three_quarters_of_yesterday(db, user):
    """Yesterday 4 orders, today 3 (75%), the same total each."""
    today_start, _ = local_day_bounds(local_date())
    yesterday_start, _ = local_day_bounds(local_date() - timedelta(days=1))
    for i in range(4):
        _order(db, user, f"KPI-Y-{i}", yesterday_start + timedelta(hours=10, minutes=i))
    for i in range(3):
        _order(db, user, f"KPI-T-{i}", today_start + timedelta(minutes=1 + i))


def test_the_kpi_check_alerts_below_the_saved_share_of_yesterday(app, db, admin, admin_user):  # noqa: F811
    _three_quarters_of_yesterday(db, admin_user)

    assert analytics_tasks.monitor_business_kpis.run()["alerts_count"] == 0, "75% is above today's 50% level"

    assert _patch(app, admin, {"KPI_DROP_ALERT_PERCENT": 80}).status_code == 200
    result = analytics_tasks.monitor_business_kpis.run()

    assert result["alerts"] == [
        "Order volume dropped significantly: 3 today vs 4 yesterday",
        "Revenue dropped significantly: 300000.00 today vs 400000.00 yesterday",
    ]


def test_the_kpi_check_keeps_exactly_half_quiet_with_no_rows(app, db, admin_user):
    """Today's rule is `today * 2 < yesterday`: exactly half is not a drop."""
    today_start, _ = local_day_bounds(local_date())
    yesterday_start, _ = local_day_bounds(local_date() - timedelta(days=1))
    for i in range(4):
        _order(db, admin_user, f"KPI-Y-{i}", yesterday_start + timedelta(hours=10, minutes=i))
    for i in range(2):
        _order(db, admin_user, f"KPI-T-{i}", today_start + timedelta(minutes=1 + i))

    assert analytics_tasks.monitor_business_kpis.run()["alerts_count"] == 0


# ── Weekly report insights ────────────────────────────────────────────


def _report(growth=8, completion=90, repeat=30, success=97, hours=3.5):
    return {
        "overview": {
            "revenue": {"growth_rate": growth},
            "orders": {"completion_rate": completion},
            "customers": {"repeat_rate": repeat},
            "delivery": {"success_rate": success, "average_delivery_time_hours": hours},
        }
    }


def test_the_weekly_insights_follow_the_saved_thresholds(app, db, admin):  # noqa: F811
    assert analytics_tasks.generate_business_insights(_report()) == [], "every figure inside today's thresholds"

    saved = _patch(
        app,
        admin,
        {
            "REPORT_REVENUE_GROWTH_STRONG_PERCENT": 5,
            "REPORT_COMPLETION_TARGET_PERCENT": 95,
            "REPORT_REPEAT_HIGH_PERCENT": 25,
            "REPORT_DELIVERY_SUCCESS_TARGET_PERCENT": 99,
            "REPORT_AVG_DELIVERY_HOURS_LIMIT": 3,
        },
    )
    assert saved.status_code == 200, saved.get_data(as_text=True)

    assert analytics_tasks.generate_business_insights(_report()) == [
        "Strong revenue growth of 8.0% indicates healthy business expansion",
        "Order completion rate of 90.0% is below target - review fulfillment processes",
        "High customer retention rate of 30.0% shows strong customer loyalty",
        "Delivery success rate of 97.0% needs improvement - review delivery operations",
        "Average delivery time of 3.5 hours exceeds target - optimize routes and scheduling",
    ]


def test_the_revenue_decline_and_low_repeat_lines_follow_the_saved_thresholds(app, db, admin):  # noqa: F811
    report = _report(growth=-3, repeat=22)
    assert analytics_tasks.generate_business_insights(report) == []

    assert _patch(app, admin, {"REPORT_REVENUE_DECLINE_PERCENT": 2, "REPORT_REPEAT_LOW_PERCENT": 25}).status_code == 200

    assert analytics_tasks.generate_business_insights(report) == [
        "Revenue declined by 3.0% - investigate market factors and customer satisfaction",
        "Low repeat rate of 22.0% suggests need for customer retention programs",
    ]


def test_a_high_repeat_level_at_or_below_the_low_one_is_refused(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"REPORT_REPEAT_HIGH_PERCENT": 20})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"REPORT_REPEAT_HIGH_PERCENT"}

    # Raising the low level past the high one is caught too (depends_on).
    refused = _patch(app, admin, {"REPORT_REPEAT_LOW_PERCENT": 45})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"REPORT_REPEAT_HIGH_PERCENT"}


# ── Forecasts ─────────────────────────────────────────────────────────


@pytest.fixture
def history(monkeypatch):
    """45 days of daily orders and revenue, the forecasts' only input."""
    start = datetime.now(timezone.utc).date() - timedelta(days=45)
    days = [
        {"date": (start + timedelta(days=day)).isoformat(), "order_count": 20 + day % 7, "revenue": 15000.0 + day}
        for day in range(45)
    ]
    monkeypatch.setattr(AnalyticsService, "_get_historical_demand_data", lambda self: days)
    return days


def _predict(app, headers, query):
    response = _client(app).get(f"{PREDICTIONS}?{query}", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def test_the_analytics_page_forecasts_follow_the_saved_lengths(app, db, admin, history):  # noqa: F811
    # The admin UI asks for the revenue forecast with no length (adminService.getRevenueForecast).
    revenue = _predict(app, admin, "type=revenue")
    demand = _predict(app, admin, "type=demand")
    assert (revenue["horizon_days"], len(revenue["predictions"]["predictions"])) == (90, 90)
    assert (demand["horizon_days"], len(demand["predictions"]["predictions"])) == (30, 30)
    # As before the page: an explicit revenue length is answered as asked, the forecast still covers 90 days.
    short = _predict(app, admin, "type=revenue&horizon=45")
    assert (short["horizon_days"], len(short["predictions"]["predictions"])) == (45, 90)

    # A longer demand forecast leaves the revenue forecast alone.
    assert _patch(app, admin, {"DEMAND_FORECAST_DAYS": 120}).status_code == 200
    revenue = _predict(app, admin, "type=revenue")
    assert (revenue["horizon_days"], len(revenue["predictions"]["predictions"])) == (90, 90)

    assert _patch(app, admin, {"REVENUE_FORECAST_DAYS": 120, "DEMAND_FORECAST_DAYS": 14}).status_code == 200

    revenue = _predict(app, admin, "type=revenue")
    demand = _predict(app, admin, "type=demand")
    assert (revenue["horizon_days"], len(revenue["predictions"]["predictions"])) == (120, 120)
    assert (demand["horizon_days"], len(demand["predictions"]["predictions"])) == (14, 14)
    # An explicit length still wins for demand; revenue never goes below its setting.
    assert len(_predict(app, admin, "type=demand&horizon=10")["predictions"]["predictions"]) == 10
    assert len(_predict(app, admin, "type=revenue&horizon=100")["predictions"]["predictions"]) == 120


def test_a_revenue_forecast_shorter_than_a_quarter_is_refused(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"REVENUE_FORECAST_DAYS": 60})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"REVENUE_FORECAST_DAYS"}


def test_a_history_minimum_the_forecasts_could_never_meet_is_refused(app, db, admin):  # noqa: F811
    # The forecasts read the last FORECAST_HISTORY_DAYS (90 today): a minimum of 91 would switch them all off.
    refused = _patch(app, admin, {"FORECAST_MIN_HISTORY_DAYS": 91})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"FORECAST_MIN_HISTORY_DAYS"}
    assert _patch(app, admin, {"FORECAST_MIN_HISTORY_DAYS": 90}).status_code == 200


def test_a_history_shorter_than_the_saved_minimum_is_refused(app, db, admin):  # noqa: F811
    # Shortening the history below the minimum is caught by the same rule (depends_on), on the minimum.
    refused = _patch(app, admin, {"FORECAST_HISTORY_DAYS": 20})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"FORECAST_MIN_HISTORY_DAYS"}
    # Both together, in step: accepted.
    assert _patch(app, admin, {"FORECAST_HISTORY_DAYS": 20, "FORECAST_MIN_HISTORY_DAYS": 20}).status_code == 200
    # A longer history lets the minimum rise past today's 90.
    assert _patch(app, admin, {"FORECAST_HISTORY_DAYS": 180, "FORECAST_MIN_HISTORY_DAYS": 120}).status_code == 200


class _DateTypedFunc:
    """`sqlalchemy.func` whose `date()` is typed Date. The test database is SQLite, whose DATE() returns text where
    PostgreSQL returns a date (tests/unit/test_admin_report_tasks_wiring.py); typed, SQLAlchemy reads it back as one."""

    def __getattr__(self, name):
        return getattr(sa_func, name)

    @staticmethod
    def date(column):
        return type_coerce(sa_func.date(column), Date)


def test_the_forecasts_read_the_saved_history_length(app, db, admin, admin_user, monkeypatch):  # noqa: F811
    """The real history query (no `history` fixture): orders 1-10 and 41-50 days ago, one a day."""
    monkeypatch.setattr(analytics_service_module, "func", _DateTypedFunc())
    for days_ago in (*range(1, 11), *range(41, 51)):
        _order(db, admin_user, f"HIST-{days_ago}", datetime.now(timezone.utc) - timedelta(days=days_ago))
    insufficient = {"error": "Insufficient historical data for prediction", "min_days_required": 30}

    assert _predict(app, admin, "type=demand")["predictions"] == {**insufficient, "available_days": 20}

    assert _patch(app, admin, {"FORECAST_HISTORY_DAYS": 30}).status_code == 200

    assert _predict(app, admin, "type=demand")["predictions"] == {**insufficient, "available_days": 10}


def test_the_forecasts_wait_for_the_saved_history_length(app, db, admin, history):  # noqa: F811
    assert "error" not in _predict(app, admin, "type=demand")["predictions"], "45 days is above today's 30"

    assert _patch(app, admin, {"FORECAST_MIN_HISTORY_DAYS": 60}).status_code == 200

    for kind in ("demand", "revenue"):
        assert _predict(app, admin, f"type={kind}")["predictions"] == {
            "error": "Insufficient historical data for prediction",
            "min_days_required": 60,
            "available_days": 45,
        }


@pytest.fixture
def forecast_notices(monkeypatch):
    """The admins' demand-forecast notices as the job hands them to the notification service (its sends are I/O)."""
    sent = []
    monkeypatch.setattr(
        analytics_tasks.NotificationService,
        "send_notification",
        lambda self, user_id, kind, template_data=None, **kwargs: sent.append((user_id, kind, template_data)),
    )
    return sent


def test_the_weekly_demand_forecast_job_covers_the_saved_length(
    app, db, admin, admin_user, history, forecast_notices  # noqa: F811
):
    assert _patch(app, admin, {"DEMAND_FORECAST_DAYS": 14}).status_code == 200

    result = analytics_tasks.generate_demand_forecast.run()

    assert "error" not in result, result
    report = db.session.get(AnalyticsReport, result["report_id"])
    assert report.report_data["forecast_period_days"] == 14
    assert len(report.report_data["predictions"]) == 14
    assert (report.end_date - report.start_date).days == 14
    # The admins' notice names the saved length and averages over it, not over 30.
    total = result["total_predicted_orders"]
    assert forecast_notices == [
        (
            admin_user.id,
            "demand_forecast",
            {
                "forecast_period": "14 days",
                "total_predicted_orders": total,
                "daily_average": round(total / 14, 1),
                "model_accuracy": report.report_data["model_accuracy"],
            },
        )
    ]


def test_with_no_rows_the_forecast_notice_says_30_days(app, db, admin_user, history, forecast_notices):
    admin_user.status = UserStatus.ACTIVE.value
    db.session.commit()

    result = analytics_tasks.generate_demand_forecast.run()

    (notice,) = forecast_notices
    assert notice[2]["forecast_period"] == "30 days"
    assert notice[2]["daily_average"] == round(result["total_predicted_orders"] / 30, 1)


# ── Customer analytics ────────────────────────────────────────────────


def test_customer_analytics_churn_follows_the_saved_inactive_period(app, db, admin):  # noqa: F811
    customer = _customer(db, "+998901110001")
    _order(db, customer, "CHURN-1", datetime.now(timezone.utc) - timedelta(days=20))

    def churn():
        response = _client(app).get(f"{CUSTOMERS}?timeframe=90d", headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["customer_analytics"]["churn"]

    assert churn()["active_customers"] == 1, "ordered 20 days ago: inside today's 30"

    assert _patch(app, admin, {"ANALYTICS_INACTIVE_CUSTOMER_DAYS": 10}).status_code == 200

    assert churn()["active_customers"] == 0


def test_customer_analytics_bands_follow_the_saved_order_counts(app, db, admin):  # noqa: F811
    customer = _customer(db, "+998901110002")
    for i in range(6):
        _order(db, customer, f"BAND-{i}", datetime.now(timezone.utc) - timedelta(days=2, hours=i))

    def bands():
        response = _client(app).get(f"{CUSTOMERS}?timeframe=30d", headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["customer_analytics"]["behavior_patterns"]["frequency_distribution"]

    assert bands() == {"single_order": 0, "occasional": 0, "regular": 1, "frequent": 0}, "6 orders: regular today"

    assert _patch(app, admin, {"ANALYTICS_OCCASIONAL_MAX_ORDERS": 6}).status_code == 200
    assert bands() == {"single_order": 0, "occasional": 1, "regular": 0, "frequent": 0}

    narrowed = _patch(app, admin, {"ANALYTICS_OCCASIONAL_MAX_ORDERS": 2, "ANALYTICS_REGULAR_MAX_ORDERS": 5})
    assert narrowed.status_code == 200, narrowed.get_data(as_text=True)
    assert bands() == {"single_order": 0, "occasional": 0, "regular": 0, "frequent": 1}


def test_an_occasional_band_reaching_the_regular_one_is_refused(app, db, admin):  # noqa: F811
    refused = _patch(app, admin, {"ANALYTICS_OCCASIONAL_MAX_ORDERS": 15})
    assert refused.status_code == 400 and set(refused.get_json()["data"]["errors"]) == {"ANALYTICS_REGULAR_MAX_ORDERS"}


def test_the_inactive_customers_list_starts_at_the_saved_period(app, db, admin):  # noqa: F811
    """The Analytics page reads the period from GET /admin/settings/client and sends it; with no days_since the
    endpoint applies the same setting."""
    customer = _customer(db, "+998901110003", created_days_ago=20)  # never delivered: measured from sign-up

    def listed(query=""):
        response = _client(app).get(f"{INACTIVE}?per_page=100{query}", headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        return customer.id in {row["user_id"] for row in response.get_json()["data"]["items"]}

    assert not listed(), "20 days is inside today's 30"
    assert listed("&days_since=15"), "the operator's own threshold still wins"

    assert _patch(app, admin, {"ANALYTICS_INACTIVE_CUSTOMER_DAYS": 15}).status_code == 200

    assert listed()
    published = _client(app).get(CLIENT, headers=admin).get_json()["data"]
    assert published["ANALYTICS_INACTIVE_CUSTOMER_DAYS"] == 15


# ── Default period of the admin analytics (no dates sent) ─────────────


def _period_days(app, headers):
    """How many days each admin analytics endpoint covers when the request carries no dates."""
    client = _client(app)

    def span(start, end):
        return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 86400)

    spans = {}
    for name, url in (
        ("payments", "/api/v1/admin/payments/analytics"),
        ("reviews", "/api/v1/admin/reviews/analytics"),
    ):
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        period = response.get_json()["data"]["analytics"]["period"]
        spans[name] = span(period["start_date"], period["end_date"])

    response = client.get("/api/v1/admin/delivery-routes/analytics", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    window = response.get_json()["data"]["date_range"]
    spans["routes"] = span(window["start"], window["end"])

    response = client.post("/api/v1/admin/reports/generate", json={"report_type": "sales_summary"}, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    window = response.get_json()["data"]["report"]["metadata"]["date_range"]
    spans["report"] = span(window["start"], window["end"])
    return spans


def test_the_admin_analytics_cover_the_saved_dashboard_period_when_no_dates_are_sent(app, db, admin):  # noqa: F811
    assert _period_days(app, admin) == {"payments": 30, "reviews": 30, "routes": 30, "report": 30}, "today's 30 days"

    assert _patch(app, admin, {"ADMIN_DASHBOARD_DEFAULT_DAYS": 10}).status_code == 200

    assert _period_days(app, admin) == {"payments": 10, "reviews": 10, "routes": 10, "report": 10}
    # The dashboard itself opens on the same saved period (GET /admin/settings/client).
    assert _client(app).get(CLIENT, headers=admin).get_json()["data"]["ADMIN_DASHBOARD_DEFAULT_DAYS"] == 10


def test_the_loyalty_analytics_cover_the_saved_dashboard_period_when_no_dates_are_sent(app, db, admin):  # noqa: F811
    # The Analytics page's loyalty tab sends no dates when its range is cleared. The payload carries no period, so
    # earned points dated either side of each boundary (9/11 and 29/31 days ago) show which days it covered.
    customer = _customer(db, "+998901234571")
    now = datetime.now(timezone.utc)
    for days_ago, points in ((9, 1), (11, 10), (29, 100), (31, 1000)):
        db.session.add(
            LoyaltyTransaction(
                user_id=customer.id,
                points=points,
                transaction_type=LoyaltyTransactionType.EARNED,
                description=f"earned {days_ago} days ago",
                created_at=now - timedelta(days=days_ago),
            )
        )
    db.session.commit()

    def points_earned():
        response = _client(app).get("/api/v1/admin/loyalty/analytics", headers=admin)
        assert response.status_code == 200, response.get_data(as_text=True)
        return response.get_json()["data"]["summary"]["points_earned"]

    assert points_earned() == 1 + 10 + 100, "today's 30 days: 9, 11 and 29 days ago, not 31"

    assert _patch(app, admin, {"ADMIN_DASHBOARD_DEFAULT_DAYS": 10}).status_code == 200

    assert points_earned() == 1, "10 days: only 9 days ago"
