"""
Analytics-related Celery tasks for the Water Business Platform
This file should be placed in business_app/tasks/analytics_tasks.py
"""

from celery import shared_task
from celery.utils.log import get_task_logger
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Dict, Any, List

from business_app.models.analytics import AnalyticsReport, UserBehavior, SalesMetric
from business_app.models.user import User
from business_app.models.order import Order
from business_app.models.delivery import Delivery
from business_app.services.analytics_service import AnalyticsService
from business_app.services.notification_service import NotificationService

# This import adds no boot-path weight: create_app() already pulls both sales services
# (via the admin_sales blueprint) before analytics_tasks is imported at all. What it does
# depend on is a LIVE cycle -- agent_account_service.py imports AgentMetricsService at
# module scope, and agent_metrics_service.py::_agents_for_period holds the other half open
# by importing SalesAgentAccountService INSIDE the function. Hoist that one to module level
# and create_app() itself fails (web app AND worker), naming agent_account_service rather
# than this file; the Celery wiring test goes red along with most of the suite.
from business_app.services.sales.agent_metrics_service import AgentMetricsService
from business_app.utils.local_windows import local_date, local_day_bounds, previous_local_week, window_bounds
from shared.enums import DeliveryStatus, OrderStatus, UserRole, UserStatus
from shared.settings import get_setting
from business_app import db

logger = get_task_logger(__name__)


@shared_task(time_limit=3600, soft_time_limit=3300)
def generate_daily_analytics_report():
    """Generate daily analytics report"""
    try:
        logger.info("Generating daily analytics report")

        analytics_service = AnalyticsService()

        # Generate comprehensive daily report
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=1)

        report_data = analytics_service.generate_business_report("daily", start_date, end_date)

        # Store report in database
        report = AnalyticsReport(
            report_type="daily",
            title=f"Daily Analytics Report {start_date.date().isoformat()}",
            start_date=start_date,
            end_date=end_date,
            report_data=report_data,
        )

        db.session.add(report)
        db.session.commit()

        # Send report to management
        admin_users = User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
        ).all()

        notification_service = NotificationService()

        for admin in admin_users:
            notification_service.send_notification(
                admin.id,
                "daily_report",
                template_data={
                    "report_date": start_date.date().isoformat(),
                    "total_revenue": report_data["overview"]["revenue"]["total_revenue"],
                    "total_orders": report_data["overview"]["orders"]["total_orders"],
                    "new_customers": report_data["overview"]["customers"]["new_customers"],
                },
            )

        logger.info(f"Daily analytics report generated for {start_date.date()}")
        return {"success": True, "report_id": report.id, "period": start_date.date().isoformat()}

    except Exception as e:
        logger.error(f"Failed to generate daily analytics report: {e}")
        return {"error": str(e)}


@shared_task(time_limit=3600, soft_time_limit=3300)
def generate_weekly_business_report():
    """Generate weekly business report"""
    try:
        logger.info("Generating weekly business report")

        analytics_service = AnalyticsService()

        # Generate weekly report (last 7 days)
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=7)

        report_data = analytics_service.generate_business_report("weekly", start_date, end_date)

        # Store report
        report = AnalyticsReport(
            report_type="weekly",
            title=f"Weekly Business Report — week ending {end_date.date().isoformat()}",
            start_date=start_date,
            end_date=end_date,
            report_data=report_data,
        )

        db.session.add(report)
        db.session.commit()

        # Generate insights and recommendations
        insights = generate_business_insights(report_data)

        # Send comprehensive report to management
        admin_users = User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
        ).all()

        notification_service = NotificationService()

        for admin in admin_users:
            notification_service.send_notification(
                admin.id,
                "weekly_business_report",
                template_data={
                    "week_ending": end_date.date().isoformat(),
                    "total_revenue": report_data["overview"]["revenue"]["total_revenue"],
                    "revenue_growth": report_data["overview"]["revenue"]["growth_rate"],
                    "total_orders": report_data["overview"]["orders"]["total_orders"],
                    "customer_acquisition": report_data["overview"]["customers"]["new_customers"],
                    "key_insights": insights[:3],  # Top 3 insights
                },
            )

        logger.info(f"Weekly business report generated for week ending {end_date.date()}")
        return {"success": True, "report_id": report.id, "insights_count": len(insights)}

    except Exception as e:
        logger.error(f"Failed to generate weekly business report: {e}")
        return {"error": str(e)}


@shared_task(time_limit=3600, soft_time_limit=3300)
def generate_weekly_agent_performance_report():
    """Email admins/managers one KPI row per sales agent of the PREVIOUS local week: the active
    ones, and anyone with an agent profile who worked in it (`AgentMetricsService.rows_for_period`).

    The window is the previous LOCAL Monday..Sunday, not "now minus 7 days":
    beat fires in DISPLAY_TIMEZONE, so the owner reads a week that starts where
    their own calendar starts.

    The spec puts this report "in AdminReportService"; it ships here instead
    (ruling R14) because AdminReportService.generate is never emailed and has
    no admin-UI consumer, while this module is where the weekly emails live.
    """
    try:
        logger.info("Generating weekly agent performance report")

        week_start, week_end = previous_local_week()
        agents = AgentMetricsService.rows_for_period(week_start, week_end)

        # SILENT when there is nobody to report on (R25). Not an error and not an empty
        # email: a weekly report exists to be read, and the one an admin has learned to
        # delete unread is worse than no report at all. The log line is the evidence the
        # beat entry fired. The managers' daily exception summary is silent at zero for
        # the same reason (R9); the two zero-states agree on purpose.
        if not agents:
            logger.info(
                "No sales agents for %s..%s - agent performance report skipped",
                week_start.isoformat(),
                week_end.isoformat(),
            )
            return {
                "success": True,
                "report_id": None,
                "agent_count": 0,
                "week_start": week_start.isoformat(),
                "week_end": week_end.isoformat(),
            }

        # end is the EXCLUSIVE UTC bound of the last local day -- metadata only.
        start_dt, end_dt = window_bounds(week_start, week_end)

        # Ranked BEFORE the report row is written: nothing that can raise on a row may
        # run after the commit. rows_for_period sorts by agent_name and max() keeps the
        # FIRST maximal row, so a revenue tie resolves to the alphabetically first agent
        # -- deterministic, never insertion order. `agents` is non-empty past the guard
        # above, but the day `revenue_delivered_paid` goes nullable this raises, and a
        # commit placed first would leave an AnalyticsReport nobody was emailed.
        top_agent = max(agents, key=lambda row: row["revenue_delivered_paid"])

        report = AnalyticsReport(
            report_type="agent_performance",
            title=f"Agent Performance Report — week {week_start.isoformat()} to {week_end.isoformat()}",
            start_date=start_dt,
            end_date=end_dt,
            report_data={
                "week_start": week_start.isoformat(),
                "week_end": week_end.isoformat(),
                "agents": agents,
            },
        )

        db.session.add(report)
        db.session.commit()

        template_data = {
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "agents": agents,
            "agent_count": len(agents),
            "top_agent_name": top_agent["agent_name"],
        }

        admin_users = User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
        ).all()

        notification_service = NotificationService()

        for admin in admin_users:
            notification_service.send_notification(
                admin.id,
                "agent_performance",
                template_data=template_data,
            )

        logger.info(
            "Agent performance report generated for %s..%s (%d agents)",
            week_start.isoformat(),
            week_end.isoformat(),
            len(agents),
        )
        return {
            "success": True,
            "report_id": report.id,
            "agent_count": len(agents),
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to generate weekly agent performance report: {e}")
        return {"error": str(e)}


@shared_task(bind=True, max_retries=2, time_limit=3600, soft_time_limit=3300)
def track_user_activity_task(
    self, user_id: int, activity_type: str, endpoint: str, method: str, ip_address: str, user_agent: str
):
    """Track user activity for analytics"""
    try:
        logger.info(f"Tracking user activity: {activity_type} for user {user_id}")

        # Store user behavior data
        behavior = UserBehavior(
            user_id=user_id,
            action=activity_type,
            endpoint=endpoint,
            method=method,
            ip_address=ip_address,
            user_agent=user_agent,
            timestamp=datetime.now(timezone.utc),
            metadata={"endpoint": endpoint, "method": method},
        )

        db.session.add(behavior)
        db.session.commit()

        # Trigger real-time analytics updates if needed
        if activity_type in ["order_placed", "payment_completed", "user_registered"]:
            update_real_time_metrics.delay(activity_type, user_id)

        logger.info(f"User activity tracked: {activity_type}")
        return {"success": True, "activity_type": activity_type}

    except Exception as exc:
        logger.error(f"Failed to track user activity: {exc}")
        raise self.retry(exc=exc)


@shared_task(time_limit=3600, soft_time_limit=3300)
def update_real_time_metrics(activity_type: str, user_id: int = None):
    """Update real-time business metrics"""
    try:
        logger.info(f"Updating real-time metrics for activity: {activity_type}")

        today = datetime.now(timezone.utc).date()

        # Get or create today's metrics
        sales_metric = SalesMetric.query.filter_by(date=today).first()

        if not sales_metric:
            sales_metric = SalesMetric(date=today, total_orders=0, total_revenue=0, new_customers=0, active_customers=0)
            db.session.add(sales_metric)

        # Update metrics based on activity type
        if activity_type == "order_placed":
            sales_metric.total_orders += 1

            # Update revenue if order has amount
            if user_id:
                latest_order = Order.query.filter_by(user_id=user_id).order_by(Order.created_at.desc()).first()
                if latest_order:
                    sales_metric.total_revenue += latest_order.total_amount

        elif activity_type == "user_registered":
            sales_metric.new_customers += 1

        elif activity_type == "payment_completed":
            # Revenue already updated in order_placed, but we can update other metrics
            pass

        # Update active customers count
        active_customers_today = (
            db.session.query(Order.user_id).filter(db.func.date(Order.created_at) == today).distinct().count()
        )

        sales_metric.active_customers = active_customers_today
        sales_metric.updated_at = datetime.now(timezone.utc)

        db.session.commit()

        logger.info(f"Real-time metrics updated for {activity_type}")
        return {"success": True, "metric_date": today.isoformat()}

    except Exception as e:
        logger.error(f"Failed to update real-time metrics: {e}")
        return {"error": str(e)}


@shared_task(time_limit=3600, soft_time_limit=3300)
def generate_demand_forecast():
    """Generate demand forecast for inventory planning"""
    try:
        logger.info("Generating demand forecast")

        analytics_service = AnalyticsService()

        # Forecast DEMAND_FORECAST_DAYS ahead (Settings > System)
        forecast = analytics_service.predict_demand()

        if "error" in forecast:
            logger.error(f"Demand forecast failed: {forecast['error']}")
            return forecast

        # Store forecast results
        forecast_days = forecast["forecast_period_days"]
        report_data = {
            "forecast_period_days": forecast_days,
            "model_accuracy": forecast.get("model_accuracy"),
            "historical_avg": forecast.get("historical_avg"),
            "predictions": forecast["predictions"],
        }

        report = AnalyticsReport(
            report_type="demand_forecast",
            title=f"Demand Forecast {datetime.now(timezone.utc).date().isoformat()}",
            start_date=datetime.now(timezone.utc),
            end_date=datetime.now(timezone.utc) + timedelta(days=forecast_days),
            report_data=report_data,
        )

        db.session.add(report)
        db.session.commit()

        # Calculate total predicted demand
        total_predicted_orders = sum(p["predicted_orders"] for p in forecast["predictions"])

        # Send forecast to operations team
        admin_users = User.query.filter(
            User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
        ).all()

        notification_service = NotificationService()

        for admin in admin_users:
            notification_service.send_notification(
                admin.id,
                "demand_forecast",
                template_data={
                    "forecast_period": f"{forecast_days} days",
                    "total_predicted_orders": total_predicted_orders,
                    "daily_average": round(total_predicted_orders / forecast_days, 1),
                    "model_accuracy": forecast.get("model_accuracy", "N/A"),
                },
            )

        logger.info(
            f"Demand forecast generated: {total_predicted_orders} orders predicted for next {forecast_days} days"
        )
        return {"success": True, "report_id": report.id, "total_predicted_orders": total_predicted_orders}

    except Exception as e:
        logger.error(f"Failed to generate demand forecast: {e}")
        return {"error": str(e)}


def generate_business_insights(report_data: Dict[str, Any]) -> List[str]:
    """Generate business insights from report data (thresholds: the REPORT_* settings, Settings > System)"""
    insights = []

    try:
        # Revenue insights
        revenue_growth = report_data["overview"]["revenue"].get("growth_rate", 0)
        if revenue_growth > get_setting("REPORT_REVENUE_GROWTH_STRONG_PERCENT"):
            insights.append(f"Strong revenue growth of {revenue_growth:.1f}% indicates healthy business expansion")
        elif revenue_growth < -get_setting("REPORT_REVENUE_DECLINE_PERCENT"):
            insights.append(
                f"Revenue declined by {abs(revenue_growth):.1f}% - investigate market factors and customer satisfaction"
            )

        # Order insights
        completion_rate = report_data["overview"]["orders"].get("completion_rate", 0)
        if completion_rate < get_setting("REPORT_COMPLETION_TARGET_PERCENT"):
            insights.append(
                f"Order completion rate of {completion_rate:.1f}% is below target - review fulfillment processes"
            )

        # Customer insights
        repeat_rate = report_data["overview"]["customers"].get("repeat_rate", 0)
        if repeat_rate > get_setting("REPORT_REPEAT_HIGH_PERCENT"):
            insights.append(f"High customer retention rate of {repeat_rate:.1f}% shows strong customer loyalty")
        elif repeat_rate < get_setting("REPORT_REPEAT_LOW_PERCENT"):
            insights.append(f"Low repeat rate of {repeat_rate:.1f}% suggests need for customer retention programs")

        # Delivery insights
        delivery_success_rate = report_data["overview"]["delivery"].get("success_rate", 0)
        if delivery_success_rate < get_setting("REPORT_DELIVERY_SUCCESS_TARGET_PERCENT"):
            insights.append(
                f"Delivery success rate of {delivery_success_rate:.1f}% needs improvement - review delivery operations"
            )

        avg_delivery_time = report_data["overview"]["delivery"].get("average_delivery_time_hours", 0)
        if avg_delivery_time > get_setting("REPORT_AVG_DELIVERY_HOURS_LIMIT"):
            insights.append(
                f"Average delivery time of {avg_delivery_time:.1f} hours exceeds target - optimize routes and scheduling"  # noqa: E501
            )

    except Exception as e:
        logger.error(f"Failed to generate insights: {e}")
        insights.append("Unable to generate detailed insights due to data processing error")

    return insights


def _orders_and_revenue(day) -> tuple:
    """Orders placed on the local calendar `day`, and the total of those not cancelled (Decimal)."""
    start, end = local_day_bounds(day)
    placed = Order.query.filter(Order.created_at >= start, Order.created_at < end)
    revenue = (
        db.session.query(db.func.coalesce(db.func.sum(Order.total_amount), 0))
        .filter(Order.created_at >= start, Order.created_at < end, Order.status != OrderStatus.CANCELLED)
        .scalar()
    )
    return placed.count(), Decimal(str(revenue)).quantize(Decimal("0.01"))


@shared_task(time_limit=3600, soft_time_limit=3300)
def monitor_business_kpis():
    """Monitor key performance indicators and send alerts"""
    try:
        logger.info("Monitoring business KPIs")

        # Tashkent calendar days (`local_day_bounds`), not UTC dates: a UTC date starts at 05:00 local time.
        today = local_date()
        yesterday = today - timedelta(days=1)
        today_orders, today_revenue = _orders_and_revenue(today)
        yesterday_orders, yesterday_revenue = _orders_and_revenue(yesterday)

        alerts = []

        # Check for significant drops: today below KPI_DROP_ALERT_PERCENT of yesterday. Integer cross-multiplication
        # keeps Decimal throughout (the summed totals are Decimal).
        drop_percent = get_setting("KPI_DROP_ALERT_PERCENT")
        if yesterday_orders > 0 and today_orders * 100 < yesterday_orders * drop_percent:
            alerts.append(f"Order volume dropped significantly: {today_orders} today vs {yesterday_orders} yesterday")

        if yesterday_revenue > 0 and today_revenue * 100 < yesterday_revenue * drop_percent:
            alerts.append(f"Revenue dropped significantly: {today_revenue} today vs {yesterday_revenue} yesterday")

        # Check delivery performance
        today_start, today_end = local_day_bounds(today)
        today_deliveries = Delivery.query.filter(Delivery.created_at >= today_start, Delivery.created_at < today_end)
        failed_deliveries_today = today_deliveries.filter(Delivery.status == DeliveryStatus.FAILED).count()
        total_deliveries_today = today_deliveries.count()

        if total_deliveries_today > 0:
            failure_rate = (failed_deliveries_today / total_deliveries_today) * 100
            if failure_rate > get_setting("KPI_DELIVERY_FAILURE_ALERT_PERCENT"):
                alerts.append(
                    f"High delivery failure rate: {failure_rate:.1f}% ({failed_deliveries_today}/{total_deliveries_today})"  # noqa: E501
                )

        # Send alerts if any issues found
        if alerts:
            admin_users = User.query.filter(
                User.role.in_([UserRole.ADMIN, UserRole.MANAGER]), User.status == UserStatus.ACTIVE
            ).all()

            notification_service = NotificationService()

            for admin in admin_users:
                notification_service.send_notification(
                    admin.id,
                    "kpi_alert",
                    template_data={
                        "date": today.isoformat(),
                        "alerts": alerts,
                        "today_orders": today_orders,
                        "today_revenue": float(today_revenue),
                    },
                )

        logger.info(f"KPI monitoring completed: {len(alerts)} alerts generated")
        return {
            "alerts_count": len(alerts),
            "alerts": alerts,
            "today_orders": today_orders,
            "today_revenue": float(today_revenue),
        }

    except Exception as e:
        logger.error(f"Failed to monitor business KPIs: {e}")
        return {"error": str(e)}
