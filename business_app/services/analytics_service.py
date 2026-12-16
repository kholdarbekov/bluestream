"""
Analytics service for the Water Business Platform
Provides business intelligence, reporting, and predictive analytics
"""

from datetime import datetime, timedelta, UTC
from typing import Dict, Any, List, Optional
from flask import current_app
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased
import pandas as pd
import numpy as np
from sklearn.linear_model import LinearRegression
from sklearn.preprocessing import StandardScaler

from business_app.models.user import User
from business_app.models.user import UserAddress
from business_app.models.order import Order
from business_app.models.delivery import Delivery
from business_app.models.product import Product
from business_app.models.analytics import UserBehavior
from business_app.models.order import OrderItem
from business_app.utils.local_windows import local_date, local_day_bounds
from business_app.utils.order_timing import delivered_order_instants_select
from business_app.utils.state_validators import DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES
from business_app.utils.timezone_utils import ensure_utc
from business_app.utils.user_types import infer_non_staff_user_type
from shared.enums import OrderStatus, DeliveryStatus, UserStatus, UserType, EntitySubtype
from shared.settings import get_setting
from business_app import db


class AnalyticsService:
    """Service for analytics and business intelligence"""

    @staticmethod
    def default_period_start(end_date: datetime) -> datetime:
        """Where a range with no start date begins: ADMIN_DASHBOARD_DEFAULT_DAYS (Settings > System) before
        `end_date`, the period the dashboard opens on. The admin analytics endpoints and this service's own defaults
        read it; the named periods (week, month, quarter, year) keep their fixed lengths."""
        return end_date - timedelta(days=get_setting("ADMIN_DASHBOARD_DEFAULT_DAYS"))

    def get_dashboard_overview(self, start_date: datetime = None, end_date: datetime = None) -> Dict[str, Any]:
        """Get high-level dashboard overview metrics"""
        if not start_date:
            start_date = self.default_period_start(datetime.now(UTC))
        if not end_date:
            end_date = datetime.now(UTC)

        # Revenue metrics
        revenue_data = self._get_revenue_metrics(start_date, end_date)

        # Order metrics
        order_data = self._get_order_metrics(start_date, end_date)

        # Customer metrics
        customer_data = self._get_customer_metrics(start_date, end_date)

        # Delivery metrics
        delivery_data = self._get_delivery_metrics(start_date, end_date)

        # Growth trends
        growth_data = self._get_growth_trends(start_date, end_date)

        return {
            "period": {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
            "revenue": revenue_data,
            "orders": order_data,
            "customers": customer_data,
            "delivery": delivery_data,
            "growth": growth_data,
            "generated_at": datetime.now(UTC).isoformat(),
        }

    def get_sales_analytics(self, start_date: datetime = None, end_date: datetime = None) -> Dict[str, Any]:
        """Get detailed sales analytics"""
        if not start_date:
            start_date = datetime.now(UTC) - timedelta(days=90)
        if not end_date:
            end_date = datetime.now(UTC)

        # Daily sales trends
        daily_sales = self._get_daily_sales_trend(start_date, end_date)

        # Product performance
        product_performance = self._get_product_performance(start_date, end_date)

        # Sales by time periods
        hourly_sales = self._get_hourly_sales_distribution(start_date, end_date)
        weekly_sales = self._get_weekly_sales_distribution(start_date, end_date)

        # Geographic distribution
        geographic_sales = self._get_geographic_sales_distribution(start_date, end_date)

        # Customer segments
        customer_segments = self._get_customer_segment_analysis(start_date, end_date)

        return {
            "daily_trends": daily_sales,
            "product_performance": product_performance,
            "hourly_distribution": hourly_sales,
            "weekly_distribution": weekly_sales,
            "geographic_distribution": geographic_sales,
            "customer_segments": customer_segments,
        }

    def get_customer_analytics(self, start_date: datetime = None, end_date: datetime = None) -> Dict[str, Any]:
        """Get customer behavior analytics"""
        if not start_date:
            start_date = datetime.now(UTC) - timedelta(days=90)
        if not end_date:
            end_date = datetime.now(UTC)

        # Customer acquisition
        acquisition_data = self._get_customer_acquisition_metrics(start_date, end_date)

        # Customer retention
        retention_data = self._get_customer_retention_metrics(start_date, end_date)

        # Customer lifetime value
        clv_data = self._get_customer_lifetime_value_analysis()

        # Churn analysis
        churn_data = self._get_customer_churn_analysis(start_date, end_date)

        # Behavioral patterns
        behavior_data = self._get_customer_behavior_patterns(start_date, end_date)

        return {
            "acquisition": acquisition_data,
            "retention": retention_data,
            "lifetime_value": clv_data,
            "churn": churn_data,
            "behavior_patterns": behavior_data,
        }

    def get_inactive_customers(
        self,
        *,
        days_since: Optional[int] = None,
        customer_type: str = "all",
        include_never_ordered: bool = True,
        page: int = 1,
        per_page: int = 50,
    ) -> Dict[str, Any]:
        """List customers whose linked-account cluster has had no delivery for `days_since` local days.

        Rows stay per user, with that user's own delivered-order totals, but "last delivery" is the
        latest delivered instant across the user's cluster (reorder-reminders spec §9.3, D9), from
        the one SQL building block (`order_timing.delivered_order_instants_select`): the DELIVERED
        history row, never `Order.created_at`. A customer with no delivery anywhere in the cluster
        is measured from `User.created_at` and included by default. Days are local Tashkent days.
        Filtering, sorting and pagination stay in SQL; most inactive first.

        The delivery history is aggregated ONCE per statement, grouped by the customer key, and
        joined to the users: never a subquery per user row. With no `days_since`, the threshold is
        ANALYTICS_INACTIVE_CUSTOMER_DAYS (Settings > System).

        Who is listed: every account that is not staff, and a staff member only once their cluster has a
        delivery (`StaffService.customer_or_ordering_staff_clause`; D13, plan O3), whatever the stored type or
        the role column. A staff member who never ordered is not listed as never ordered. `customer_type` is
        published through `infer_non_staff_user_type`, so the retired stored `staff` reads `individual` (O4).
        The segment filters still read the stored type until Phase 4, so such a row shows only under `all`.
        """
        if days_since is None:
            days_since = get_setting("ANALYTICS_INACTIVE_CUSTOMER_DAYS")
        # Imported here to keep analytics imports light. `days_since_rule` is the one "days since"
        # rule (eligibility.days_since, master amendment 8), aliased because this method's own
        # parameter is called `days_since`; `customer_key_sql` is the SQL spelling of the one
        # customer key (facts.customer_key).
        from business_app.services.reorder_reminders.eligibility import days_since as days_since_rule
        from business_app.services.reorder_reminders.facts import customer_key_sql
        from business_app.services.staff_service import StaffService  # staff_service imports a wide graph

        today = local_date()
        # Inactive when the last activity's LOCAL day is `days_since` or more days back, i.e. it
        # falls before the start of the local day after that cutoff day.
        cutoff = local_day_bounds(today - timedelta(days=days_since))[1]

        instants = delivered_order_instants_select().subquery()
        owner = aliased(User)
        cluster_key = customer_key_sql(owner).label("cluster_key")
        cluster_deliveries = (
            select(cluster_key, func.max(instants.c.delivered_at).label("last_delivered_at"))
            .select_from(instants.join(owner, owner.id == instants.c.user_id))
            .group_by(cluster_key)
            .subquery()
        )
        cluster_last_delivery = cluster_deliveries.c.last_delivered_at
        delivered_stats = (
            db.session.query(
                Order.user_id.label("user_id"),
                func.count(Order.id).label("total_orders"),
                func.coalesce(func.sum(Order.total_amount), 0).label("total_spent"),
            )
            .filter(Order.status == OrderStatus.DELIVERED)
            .group_by(Order.user_id)
            .subquery()
        )

        effective_activity = func.coalesce(cluster_last_delivery, User.created_at)

        query = (
            db.session.query(
                User,
                cluster_last_delivery.label("last_order_date"),
                delivered_stats.c.total_orders,
                delivered_stats.c.total_spent,
                effective_activity.label("effective_activity"),
            )
            .select_from(User)
            .outerjoin(cluster_deliveries, cluster_deliveries.c.cluster_key == customer_key_sql(User))
            .outerjoin(delivered_stats, delivered_stats.c.user_id == User.id)
            .filter(User.status == UserStatus.ACTIVE.value)
            .filter(StaffService.customer_or_ordering_staff_clause(cluster_last_delivery.isnot(None)))
            .filter(effective_activity < cutoff)
        )

        if customer_type == "individual":
            query = query.filter(User.user_type == UserType.INDIVIDUAL)
        elif customer_type == "workplace":
            query = query.filter(
                User.user_type == UserType.ENTITY,
                User.entity_subtype == EntitySubtype.WORKPLACE,
            )
        elif customer_type == "grocery":
            query = query.filter(
                User.user_type == UserType.ENTITY,
                User.entity_subtype == EntitySubtype.GROCERY_STORE,
            )

        if not include_never_ordered:
            query = query.filter(cluster_last_delivery.isnot(None))

        query = query.order_by(effective_activity.asc(), User.id.asc())

        total = query.count()
        rows = query.offset((page - 1) * per_page).limit(per_page).all()

        items = []
        for user, last_order_date, total_orders, total_spent, effective in rows:
            items.append(
                {
                    "user_id": user.id,
                    "full_name": user.full_name,
                    "phone": user.phone,
                    "customer_type": infer_non_staff_user_type(user.user_type),
                    "entity_subtype": user.entity_subtype.value if user.entity_subtype else None,
                    "total_orders": int(total_orders or 0),
                    "total_spent": float(total_spent or 0),
                    "last_order_date": ensure_utc(last_order_date).isoformat() if last_order_date else None,
                    "days_since_last_order": days_since_rule(effective, today) if effective else None,
                    "never_ordered": last_order_date is None,
                }
            )

        return {"items": items, "total": total, "threshold_days": days_since}

    def get_delivery_analytics(self, start_date: datetime = None, end_date: datetime = None) -> Dict[str, Any]:
        """Get delivery performance analytics"""
        if not start_date:
            start_date = self.default_period_start(datetime.now(UTC))
        if not end_date:
            end_date = datetime.now(UTC)

        # Delivery performance metrics
        performance_data = self._get_delivery_performance_metrics(start_date, end_date)

        # Route efficiency
        route_data = self._get_route_efficiency_metrics(start_date, end_date)

        # Driver performance
        driver_data = self._get_driver_performance_metrics(start_date, end_date)

        # Geographic delivery patterns
        geographic_data = self._get_delivery_geographic_patterns(start_date, end_date)

        return {
            "performance": performance_data,
            "route_efficiency": route_data,
            "driver_performance": driver_data,
            "geographic_patterns": geographic_data,
        }

    @staticmethod
    def _insufficient_history(historical_data) -> Optional[Dict[str, Any]]:
        """The error a forecast returns while it has under FORECAST_MIN_HISTORY_DAYS of history, else None."""
        min_days = get_setting("FORECAST_MIN_HISTORY_DAYS")
        if len(historical_data) >= min_days:
            return None
        return {
            "error": "Insufficient historical data for prediction",
            "min_days_required": min_days,
            "available_days": len(historical_data),
        }

    def predict_demand(self, forecast_days: Optional[int] = None) -> Dict[str, Any]:
        """Predict demand `forecast_days` ahead (default DEMAND_FORECAST_DAYS, Settings > System)"""
        if forecast_days is None:
            forecast_days = get_setting("DEMAND_FORECAST_DAYS")
        try:
            # Get historical data
            historical_data = self._get_historical_demand_data()

            insufficient = self._insufficient_history(historical_data)
            if insufficient:
                return insufficient

            # Prepare data for ML model
            df = pd.DataFrame(historical_data)

            # Feature engineering
            df["day_of_week"] = pd.to_datetime(df["date"]).dt.dayofweek
            df["day_of_month"] = pd.to_datetime(df["date"]).dt.day
            df["month"] = pd.to_datetime(df["date"]).dt.month
            df["is_weekend"] = df["day_of_week"].isin([5, 6]).astype(int)

            # Prepare features
            features = ["day_of_week", "day_of_month", "month", "is_weekend"]
            X = df[features].values
            y = df["order_count"].values

            # Train model
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            model = LinearRegression()
            model.fit(X_scaled, y)

            # Generate predictions
            predictions = []
            current_date = datetime.now(UTC).date()

            for i in range(forecast_days):
                future_date = current_date + timedelta(days=i + 1)

                # Create features for future date
                future_features = [
                    future_date.weekday(),
                    future_date.day,
                    future_date.month,
                    1 if future_date.weekday() in [5, 6] else 0,
                ]

                # Scale features and predict
                future_features_scaled = scaler.transform([future_features])
                predicted_orders = model.predict(future_features_scaled)[0]

                predictions.append(
                    {
                        "date": future_date.isoformat(),
                        "predicted_orders": max(0, int(round(predicted_orders))),
                        "day_of_week": future_date.strftime("%A"),
                        "is_weekend": future_date.weekday() in [5, 6],
                    }
                )

            # Calculate model accuracy
            y_pred = model.predict(X_scaled)
            accuracy = 1 - np.mean(np.abs(y - y_pred) / y) if np.mean(y) > 0 else 0

            return {
                "predictions": predictions,
                "model_accuracy": round(accuracy * 100, 2),
                "historical_avg": round(np.mean(y), 2),
                "forecast_period_days": forecast_days,
            }

        except Exception as e:
            current_app.logger.exception("Demand prediction failed")
            return {"error": f"Prediction failed: {str(e)}"}

    def predict_customer_churn(self, user_id: int = None) -> Dict[str, Any]:
        """Predict customer churn probability with optimized queries"""
        try:
            if user_id:
                # Predict for specific user
                churn_probability = self._calculate_user_churn_probability_optimized(user_id)
                return {
                    "user_id": user_id,
                    "churn_probability": churn_probability,
                    "risk_level": self._get_churn_risk_level(churn_probability),
                }
            else:
                # Predict for all active customers using batch processing
                return self._batch_calculate_churn_predictions()

        except Exception as e:
            current_app.logger.exception("Churn prediction failed")
            return {"error": f"Churn prediction failed: {str(e)}"}

    def predict_revenue(self, forecast_days: Optional[int] = None) -> Dict[str, Any]:
        """Predict revenue `forecast_days` ahead (default REVENUE_FORECAST_DAYS) from recent daily revenue trends."""
        if forecast_days is None:
            forecast_days = get_setting("REVENUE_FORECAST_DAYS")
        try:
            historical_data = self._get_historical_demand_data()

            insufficient = self._insufficient_history(historical_data)
            if insufficient:
                return insufficient

            df = pd.DataFrame(historical_data)
            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date").reset_index(drop=True)
            df["sequence"] = np.arange(len(df))
            df["day_of_week"] = df["date"].dt.dayofweek
            df["month"] = df["date"].dt.month
            df["is_weekend"] = df["day_of_week"].isin([5, 6]).astype(int)

            features = ["sequence", "day_of_week", "month", "is_weekend"]
            X = df[features].values
            y = df["revenue"].fillna(0).astype(float).values

            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)

            model = LinearRegression()
            model.fit(X_scaled, y)

            last_date = df["date"].iloc[-1]
            predictions = []
            historical_points = [
                {
                    "date": row["date"].date().isoformat(),
                    "revenue": round(float(row["revenue"]), 2),
                }
                for _, row in df.tail(30).iterrows()
            ]

            for offset in range(1, forecast_days + 1):
                future_date = last_date + timedelta(days=offset)
                future_features = [
                    len(df) + offset - 1,
                    future_date.dayofweek,
                    future_date.month,
                    1 if future_date.dayofweek in [5, 6] else 0,
                ]
                predicted_revenue = model.predict(scaler.transform([future_features]))[0]
                predictions.append(
                    {
                        "date": future_date.date().isoformat(),
                        "predicted_revenue": round(max(0, float(predicted_revenue)), 2),
                    }
                )

            y_pred = model.predict(X_scaled)
            baseline = np.mean(np.abs(y)) or 1
            mean_abs_error = float(np.mean(np.abs(y - y_pred)))
            confidence_level = max(0.0, min(100.0, 100.0 - ((mean_abs_error / baseline) * 100.0)))

            next_month_total = round(sum(item["predicted_revenue"] for item in predictions[:30]), 2)
            next_quarter_total = round(sum(item["predicted_revenue"] for item in predictions[:90]), 2)

            return {
                "historical": historical_points,
                "predictions": predictions,
                "next_month_revenue": next_month_total,
                "next_quarter_revenue": next_quarter_total,
                "confidence_level": round(confidence_level, 2),
                "drivers": [
                    {
                        "factor": "Historical trend",
                        "impact": "Revenue trajectory over recent periods",
                        "trend": "positive",
                        "weight": 45,
                    },
                    {
                        "factor": "Weekly seasonality",
                        "impact": "Day-of-week purchasing behavior",
                        "trend": "neutral",
                        "weight": 30,
                    },
                    {"factor": "Calendar mix", "impact": "Month and weekend effects", "trend": "neutral", "weight": 25},
                ],
            }

        except Exception as e:
            current_app.logger.exception("Revenue prediction failed")
            return {"error": f"Revenue prediction failed: {str(e)}"}

    def generate_business_report(
        self, report_type: str, start_date: datetime = None, end_date: datetime = None
    ) -> Dict[str, Any]:
        """Generate comprehensive business report"""
        if not start_date:
            start_date = self.default_period_start(datetime.now(UTC))
        if not end_date:
            end_date = datetime.now(UTC)

        report_generators = {
            "daily": self._generate_daily_report,
            "weekly": self._generate_weekly_report,
            "monthly": self._generate_monthly_report,
            "quarterly": self._generate_quarterly_report,
            "annual": self._generate_annual_report,
        }

        if report_type not in report_generators:
            raise ValueError(f"Unsupported report type: {report_type}")

        return report_generators[report_type](start_date, end_date)

    def track_user_behavior(self, user_id: int, action: str, metadata: Dict[str, Any] = None):
        """Track user behavior for analytics"""
        try:
            behavior = UserBehavior(
                user_id=user_id,
                action=action,
                metadata=metadata or {},
                timestamp=datetime.now(UTC),
                ip_address=metadata.get("ip_address") if metadata else None,
                user_agent=metadata.get("user_agent") if metadata else None,
            )

            db.session.add(behavior)
            db.session.commit()

        except Exception:
            current_app.logger.exception("Failed to track user behavior")

    # Private helper methods
    def _get_revenue_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get revenue metrics for the period"""
        # Total revenue
        total_revenue = (
            db.session.query(func.sum(Order.total_amount))
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .scalar()
            or 0
        )

        # Average order value
        avg_order_value = (
            db.session.query(func.avg(Order.total_amount))
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .scalar()
            or 0
        )

        # Revenue growth (compared to previous period)
        previous_start = start_date - (end_date - start_date)
        previous_revenue = (
            db.session.query(func.sum(Order.total_amount))
            .filter(Order.created_at.between(previous_start, start_date), Order.status != OrderStatus.CANCELLED)
            .scalar()
            or 0
        )

        growth_rate = ((total_revenue - previous_revenue) / previous_revenue * 100) if previous_revenue > 0 else 0

        # Coerce Decimal money/aggregate values to float so report_data (a JSON
        # column) is serializable — consistent with every sibling metric method.
        return {
            "total_revenue": float(total_revenue),
            "average_order_value": round(float(avg_order_value), 2),
            "growth_rate": round(float(growth_rate), 2),
            "previous_period_revenue": float(previous_revenue),
        }

    def _get_order_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get order metrics for the period"""
        # Total orders
        total_orders = Order.query.filter(Order.created_at.between(start_date, end_date)).count()

        # Orders by status
        status_breakdown = (
            db.session.query(Order.status, func.count(Order.id))
            .filter(Order.created_at.between(start_date, end_date))
            .group_by(Order.status)
            .all()
        )

        # Completion rate
        completed_orders = Order.query.filter(
            Order.created_at.between(start_date, end_date), Order.status == OrderStatus.DELIVERED
        ).count()

        completion_rate = (completed_orders / total_orders * 100) if total_orders > 0 else 0

        return {
            "total_orders": total_orders,
            "completed_orders": completed_orders,
            "completion_rate": round(completion_rate, 2),
            "status_breakdown": {status.value: count for status, count in status_breakdown},
        }

    def _get_customer_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get customer metrics for the period"""
        # New customers
        new_customers = User.query.filter(User.created_at.between(start_date, end_date)).count()

        # Active customers (placed at least one order)
        active_customers = (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at.between(start_date, end_date))
            .scalar()
        )

        # Repeat customers
        repeat_customers = (
            db.session.query(Order.user_id)
            .filter(Order.created_at.between(start_date, end_date))
            .group_by(Order.user_id)
            .having(func.count(Order.id) > 1)
            .count()
        )

        return {
            "new_customers": new_customers,
            "active_customers": active_customers,
            "repeat_customers": repeat_customers,
            "repeat_rate": round((repeat_customers / active_customers * 100) if active_customers > 0 else 0, 2),
        }

    def _get_delivery_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get delivery metrics for the period"""
        # Total deliveries
        total_deliveries = Delivery.query.filter(Delivery.created_at.between(start_date, end_date)).count()

        # Successful deliveries
        successful_deliveries = Delivery.query.filter(
            Delivery.created_at.between(start_date, end_date), Delivery.status == DeliveryStatus.DELIVERED
        ).count()

        # Average delivery time
        avg_delivery_time = (
            db.session.query(func.avg(func.extract("epoch", Delivery.delivered_at - Delivery.created_at)))
            .filter(Delivery.created_at.between(start_date, end_date), Delivery.status == DeliveryStatus.DELIVERED)
            .scalar()
        )

        avg_delivery_hours = (avg_delivery_time / 3600) if avg_delivery_time else 0

        return {
            "total_deliveries": total_deliveries,
            "successful_deliveries": successful_deliveries,
            "success_rate": round((successful_deliveries / total_deliveries * 100) if total_deliveries > 0 else 0, 2),
            "average_delivery_time_hours": round(avg_delivery_hours, 2),
        }

    def _get_growth_trends(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get growth trend data"""
        # Daily order trends
        daily_orders = (
            db.session.query(func.date(Order.created_at).label("date"), func.count(Order.id).label("count"))
            .filter(Order.created_at.between(start_date, end_date))
            .group_by(func.date(Order.created_at))
            .all()
        )

        # Daily revenue trends
        daily_revenue = (
            db.session.query(func.date(Order.created_at).label("date"), func.sum(Order.total_amount).label("revenue"))
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(func.date(Order.created_at))
            .all()
        )

        return {
            "daily_orders": [{"date": date.isoformat(), "count": count} for date, count in daily_orders],
            "daily_revenue": [
                {"date": date.isoformat(), "revenue": float(revenue or 0)} for date, revenue in daily_revenue
            ],
        }

    def _get_historical_demand_data(self) -> List[Dict[str, Any]]:
        """Daily order counts and revenue over the last FORECAST_HISTORY_DAYS days (Settings > System; the saved
        FORECAST_MIN_HISTORY_DAYS never exceeds it)."""
        end_date = datetime.now(UTC).date()
        start_date = end_date - timedelta(days=get_setting("FORECAST_HISTORY_DAYS"))

        daily_orders = (
            db.session.query(
                func.date(Order.created_at).label("date"),
                func.count(Order.id).label("order_count"),
                func.sum(Order.total_amount).label("revenue"),
            )
            .filter(Order.created_at >= start_date, Order.created_at <= end_date)
            .group_by(func.date(Order.created_at))
            .all()
        )

        return [
            {"date": date.isoformat(), "order_count": count, "revenue": float(revenue or 0)}
            for date, count, revenue in daily_orders
        ]

    def _batch_calculate_churn_predictions(self) -> Dict[str, Any]:
        """Calculate churn predictions for all users in batch to avoid N+1 queries"""
        # Get all active users
        active_users = (
            db.session.query(User.id, User.first_name, User.last_name, User.email, User.created_at)
            .filter(User.status == UserStatus.ACTIVE)
            .all()
        )

        if not active_users:
            return {"predictions": [], "high_risk_customers": 0, "medium_risk_customers": 0}

        user_ids = [user.id for user in active_users]

        # Batch fetch all user statistics in single queries
        user_stats = self._get_batch_user_statistics(user_ids)

        # Calculate overall averages once
        overall_avg_order_value = db.session.query(func.avg(Order.total_amount)).scalar() or 1

        churn_predictions = []

        for user in active_users:
            stats = user_stats.get(user.id, {})
            probability = self._calculate_churn_from_stats(stats, user.created_at, overall_avg_order_value)

            if probability > 0.3:  # Only include medium and high risk
                churn_predictions.append(
                    {
                        "user_id": user.id,
                        "user_name": f"{user.first_name} {user.last_name}",
                        "email": user.email,
                        "churn_probability": probability,
                        "risk_level": self._get_churn_risk_level(probability),
                    }
                )

        # Sort by risk level
        churn_predictions.sort(key=lambda x: x["churn_probability"], reverse=True)

        return {
            "high_risk_customers": len([p for p in churn_predictions if p["risk_level"] == "high"]),
            "medium_risk_customers": len([p for p in churn_predictions if p["risk_level"] == "medium"]),
            "predictions": churn_predictions[:50],  # Top 50 at-risk customers
        }

    def _get_batch_user_statistics(self, user_ids: List[int]) -> Dict[int, Dict[str, Any]]:
        """Get user statistics in batch to avoid N+1 queries"""
        # Get last order date for each user
        last_orders_subquery = (
            db.session.query(Order.user_id, func.max(Order.created_at).label("last_order_date"))
            .filter(Order.user_id.in_(user_ids))
            .group_by(Order.user_id)
            .subquery()
        )

        # Get order statistics for each user
        order_stats = (
            db.session.query(
                Order.user_id,
                func.count(Order.id).label("order_count"),
                func.avg(Order.total_amount).label("avg_order_value"),
            )
            .filter(Order.user_id.in_(user_ids))
            .group_by(Order.user_id)
            .all()
        )

        # Get delivery failure statistics
        delivery_stats = (
            db.session.query(
                Order.user_id,
                func.count(Delivery.id).label("total_deliveries"),
                func.sum(case((Delivery.status == DeliveryStatus.FAILED, 1), else_=0)).label("failed_deliveries"),
            )
            .outerjoin(
                Delivery,
                Delivery.order_id == Order.id,
            )
            .filter(Order.user_id.in_(user_ids))
            .group_by(Order.user_id)
            .all()
        )

        # Combine all statistics
        user_stats = {}

        # Initialize with last order dates
        last_order_data = db.session.query(
            last_orders_subquery.c.user_id,
            last_orders_subquery.c.last_order_date,
        ).all()
        for user_id, last_order_date in last_order_data:
            user_stats[user_id] = {
                "last_order_date": last_order_date,
                "order_count": 0,
                "avg_order_value": 0,
                "total_deliveries": 0,
                "failed_deliveries": 0,
            }

        # Add order statistics
        for user_id, order_count, avg_order_value in order_stats:
            if user_id in user_stats:
                user_stats[user_id].update({"order_count": order_count, "avg_order_value": avg_order_value or 0})
            else:
                user_stats[user_id] = {
                    "last_order_date": None,
                    "order_count": order_count,
                    "avg_order_value": avg_order_value or 0,
                    "total_deliveries": 0,
                    "failed_deliveries": 0,
                }

        # Add delivery statistics
        for user_id, total_deliveries, failed_deliveries in delivery_stats:
            if user_id in user_stats:
                user_stats[user_id].update(
                    {"total_deliveries": total_deliveries or 0, "failed_deliveries": failed_deliveries or 0}
                )

        return user_stats

    def _calculate_churn_from_stats(
        self, stats: Dict[str, Any], user_created_at: datetime, overall_avg_order_value: float
    ) -> float:
        """Calculate churn probability from pre-fetched statistics"""
        factors = {"days_since_last_order": 0, "order_frequency": 0, "avg_order_value": 0, "delivery_issues": 0}

        # Days since last order
        # ensure_utc() normalizes both operands before subtracting -- Postgres
        # always returns timezone-aware datetimes for these DateTime(timezone=True)
        # columns, but SQLite (used by the test suite) silently drops tzinfo on
        # read, which would otherwise raise "can't subtract offset-naive and
        # offset-aware datetimes" here.
        if stats.get("last_order_date"):
            days_since_last = (datetime.now(UTC) - ensure_utc(stats["last_order_date"])).days
            factors["days_since_last_order"] = min(days_since_last / 30, 1.0)
        else:
            factors["days_since_last_order"] = 1.0

        # Order frequency
        user_age_months = max(1, (datetime.now(UTC) - ensure_utc(user_created_at)).days / 30)
        order_frequency = stats.get("order_count", 0) / user_age_months
        factors["order_frequency"] = max(0, 1 - (order_frequency / 4))

        # Average order value
        avg_order_value = stats.get("avg_order_value", 0)
        factors["avg_order_value"] = max(0, 1 - (avg_order_value / overall_avg_order_value))

        # Delivery issues
        total_deliveries = stats.get("total_deliveries", 0)
        failed_deliveries = stats.get("failed_deliveries", 0)
        if total_deliveries > 0:
            failure_rate = failed_deliveries / total_deliveries
            factors["delivery_issues"] = min(failure_rate * 2, 1.0)

        # Weighted average of factors
        weights = {"days_since_last_order": 0.4, "order_frequency": 0.3, "avg_order_value": 0.2, "delivery_issues": 0.1}

        # factors[factor] can be a plain float/int (days_since_last_order,
        # order_frequency, delivery_issues) or a Decimal (avg_order_value,
        # derived from a Numeric column average on Postgres) depending on
        # which branch above set it. Coerce to float before combining with
        # the float weight -- Decimal doesn't support mixed-type arithmetic
        # with float in either operand position, so a bare
        # `factors[factor] * weights[factor]` still TypeErrors whenever
        # avg_order_value resolves to a Decimal.
        probability = sum(float(factors[factor]) * weights[factor] for factor in factors)
        return min(max(probability, 0.0), 1.0)

    def _calculate_user_churn_probability_optimized(self, user_id: int) -> float:
        """Calculate churn probability for a specific user with optimized queries"""
        # Get user and statistics in a single optimized query set
        user_stats = self._get_batch_user_statistics([user_id])
        user = User.query.get(user_id)

        if not user or user_id not in user_stats:
            return 0.0

        overall_avg_order_value = db.session.query(func.avg(Order.total_amount)).scalar() or 1
        return self._calculate_churn_from_stats(user_stats[user_id], user.created_at, overall_avg_order_value)

    def _calculate_user_churn_probability(self, user_id: int) -> float:
        """DEPRECATED: Calculate churn probability for a specific user (legacy method)"""
        # Keep for backward compatibility, but use optimized version
        return self._calculate_user_churn_probability_optimized(user_id)

    def _get_churn_risk_level(self, probability: float) -> str:
        """Get risk level based on churn probability"""
        if probability >= 0.7:
            return "high"
        elif probability >= 0.4:
            return "medium"
        else:
            return "low"

    def _get_daily_sales_trend(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get daily sales trend data"""
        daily_sales = (
            db.session.query(
                func.date(Order.created_at).label("date"),
                func.count(Order.id).label("orders"),
                func.sum(Order.total_amount).label("revenue"),
            )
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(func.date(Order.created_at))
            .order_by("date")
            .all()
        )

        return [
            {"date": date.isoformat(), "orders": orders, "revenue": float(revenue or 0)}
            for date, orders, revenue in daily_sales
        ]

    def _get_product_performance(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get product performance metrics"""
        product_sales = (
            db.session.query(
                Product.id,
                Product.name,
                func.sum(OrderItem.quantity).label("total_quantity"),
                func.sum(OrderItem.total_price).label("total_revenue"),
                func.count(func.distinct(Order.id)).label("order_count"),
            )
            .join(
                OrderItem,
                OrderItem.product_id == Product.id,
            )
            .join(
                Order,
                OrderItem.order_id == Order.id,
            )
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(Product.id, Product.name)
            .order_by(func.sum(OrderItem.total_price).desc())
            .all()
        )

        return [
            {
                "product_id": product_id,
                "product_name": name,
                "quantity_sold": int(quantity or 0),
                "revenue": float(revenue or 0),
                "order_count": orders,
            }
            for product_id, name, quantity, revenue, orders in product_sales
        ]

    def _get_hourly_sales_distribution(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get sales distribution by hour of day"""
        hourly_sales = (
            db.session.query(
                func.extract("hour", Order.created_at).label("hour"),
                func.count(Order.id).label("orders"),
                func.sum(Order.total_amount).label("revenue"),
            )
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(func.extract("hour", Order.created_at))
            .order_by("hour")
            .all()
        )

        return [
            {"hour": int(hour), "orders": orders, "revenue": float(revenue or 0)}
            for hour, orders, revenue in hourly_sales
        ]

    def _get_weekly_sales_distribution(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get sales distribution by day of week"""
        weekly_sales = (
            db.session.query(
                func.extract("dow", Order.created_at).label("day_of_week"),
                func.count(Order.id).label("orders"),
                func.sum(Order.total_amount).label("revenue"),
            )
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(func.extract("dow", Order.created_at))
            .order_by("day_of_week")
            .all()
        )

        day_names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]

        return [
            {"day_of_week": int(dow), "day_name": day_names[int(dow)], "orders": orders, "revenue": float(revenue or 0)}
            for dow, orders, revenue in weekly_sales
        ]

    def _get_geographic_sales_distribution(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get sales distribution by geographic area"""
        if hasattr(Order, "delivery_address_city"):
            city_column = Order.delivery_address_city
            query = db.session.query(
                city_column.label("city"),
                func.count(Order.id).label("orders"),
                func.sum(Order.total_amount).label("revenue"),
            ).filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
        else:
            city_column = func.coalesce(UserAddress.city, "Unknown")
            query = (
                db.session.query(
                    city_column.label("city"),
                    func.count(Order.id).label("orders"),
                    func.sum(Order.total_amount).label("revenue"),
                )
                .outerjoin(
                    UserAddress,
                    Order.delivery_address_id == UserAddress.id,
                )
                .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            )

        geographic_sales = query.group_by(city_column).order_by(func.sum(Order.total_amount).desc()).all()

        return [
            {"city": city, "orders": orders, "revenue": float(revenue or 0)}
            for city, orders, revenue in geographic_sales
        ]

    def _get_customer_segment_analysis(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Analyze customer segments"""
        # Customer value segments based on total spending
        customer_values = (
            db.session.query(
                Order.user_id,
                func.sum(Order.total_amount).label("total_spent"),
                func.count(Order.id).label("order_count"),
            )
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .group_by(Order.user_id)
            .subquery()
        )

        # Segments by spend within the range; the thresholds are Settings > Engagement, read per report.
        high_value = get_setting("CUSTOMER_SEGMENT_HIGH_VALUE_UZS")
        medium_value = get_setting("CUSTOMER_SEGMENT_MEDIUM_VALUE_UZS")
        segments = {
            "high_value": 0,  # spent at least high_value
            "medium_value": 0,  # at least medium_value, below high_value
            "low_value": 0,  # below medium_value
        }

        customer_data = db.session.query(customer_values).all()

        for customer in customer_data:
            total_spent = customer.total_spent
            if total_spent >= high_value:
                segments["high_value"] += 1
            elif total_spent >= medium_value:
                segments["medium_value"] += 1
            else:
                segments["low_value"] += 1

        return segments

    def _get_customer_acquisition_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get customer acquisition metrics"""
        new_customers = User.query.filter(User.created_at.between(start_date, end_date)).count()

        referred_by_column = getattr(User, "referred_by", None)
        referred_customers = 0
        if referred_by_column is not None:
            referred_customers = User.query.filter(
                User.created_at.between(start_date, end_date), referred_by_column.isnot(None)
            ).count()

        organic_customers = new_customers - referred_customers

        return {
            "total_new_customers": new_customers,
            "organic_customers": organic_customers,
            "referred_customers": referred_customers,
            "referral_rate": round((referred_customers / new_customers * 100) if new_customers > 0 else 0, 2),
        }

    def _get_customer_retention_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get customer retention metrics"""
        # Customers who placed orders in both current and previous period
        previous_start = start_date - (end_date - start_date)

        current_customers = set(
            db.session.query(Order.user_id).filter(Order.created_at.between(start_date, end_date)).distinct().all()
        )

        previous_customers = set(
            db.session.query(Order.user_id)
            .filter(Order.created_at.between(previous_start, start_date))
            .distinct()
            .all()
        )

        retained_customers = len(current_customers.intersection(previous_customers))

        retention_rate = (retained_customers / len(previous_customers) * 100) if previous_customers else 0

        return {
            "current_period_customers": len(current_customers),
            "previous_period_customers": len(previous_customers),
            "retained_customers": retained_customers,
            "retention_rate": round(retention_rate, 2),
        }

    def _get_customer_lifetime_value_analysis(self) -> Dict[str, Any]:
        """Calculate customer lifetime value metrics"""
        # Average customer lifetime value
        customer_values = (
            db.session.query(
                Order.user_id,
                func.sum(Order.total_amount).label("total_value"),
                func.count(Order.id).label("order_count"),
                func.min(Order.created_at).label("first_order"),
                func.max(Order.created_at).label("last_order"),
            )
            .filter(Order.status != OrderStatus.CANCELLED)
            .group_by(Order.user_id)
            .all()
        )

        total_clv = float(sum(customer.total_value for customer in customer_values))
        avg_clv = total_clv / len(customer_values) if customer_values else 0

        # Calculate average customer lifespan
        active_customers = [c for c in customer_values if c.order_count > 1]
        avg_lifespan_days = 0

        if active_customers:
            lifespans = [(c.last_order - c.first_order).days for c in active_customers]
            avg_lifespan_days = sum(lifespans) / len(lifespans)

        return {
            "average_clv": round(avg_clv, 2),
            "total_customers": len(customer_values),
            "average_lifespan_days": round(avg_lifespan_days, 2),
            "average_orders_per_customer": (
                round(sum(c.order_count for c in customer_values) / len(customer_values), 2) if customer_values else 0
            ),
        }

    def _get_customer_churn_analysis(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Analyze customer churn patterns"""
        # Customers who haven't ordered in the last ANALYTICS_INACTIVE_CUSTOMER_DAYS days (Settings > System)
        inactive_threshold = datetime.now(UTC) - timedelta(days=get_setting("ANALYTICS_INACTIVE_CUSTOMER_DAYS"))

        total_customers = User.query.filter(User.status == UserStatus.ACTIVE).count()

        # Customers with recent orders
        active_customers = (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at >= inactive_threshold)
            .scalar()
        )

        # Estimated churned customers
        churned_customers = total_customers - active_customers
        churn_rate = (churned_customers / total_customers * 100) if total_customers > 0 else 0

        return {
            "total_customers": total_customers,
            "active_customers": active_customers,
            "churned_customers": churned_customers,
            "churn_rate": round(churn_rate, 2),
        }

    def _get_customer_behavior_patterns(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Analyze customer behavior patterns"""
        # Order frequency patterns
        customer_frequencies = (
            db.session.query(Order.user_id, func.count(Order.id).label("order_count"))
            .filter(Order.created_at.between(start_date, end_date))
            .group_by(Order.user_id)
            .all()
        )

        # Bands by order count; the upper bounds are Settings > System, read per report.
        occasional_max = get_setting("ANALYTICS_OCCASIONAL_MAX_ORDERS")
        regular_max = get_setting("ANALYTICS_REGULAR_MAX_ORDERS")
        frequency_distribution = {
            "single_order": 0,
            "occasional": 0,  # 2 to occasional_max orders
            "regular": 0,  # up to regular_max orders
            "frequent": 0,  # more than regular_max orders
        }

        for customer in customer_frequencies:
            count = customer.order_count
            if count == 1:
                frequency_distribution["single_order"] += 1
            elif count <= occasional_max:
                frequency_distribution["occasional"] += 1
            elif count <= regular_max:
                frequency_distribution["regular"] += 1
            else:
                frequency_distribution["frequent"] += 1

        return {"frequency_distribution": frequency_distribution, "total_analyzed_customers": len(customer_frequencies)}

    def _generate_daily_report(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate daily business report"""
        return {
            "report_type": "daily",
            "overview": self.get_dashboard_overview(start_date, end_date),
            "sales": self.get_sales_analytics(start_date, end_date),
            "delivery": self.get_delivery_analytics(start_date, end_date),
        }

    def _generate_weekly_report(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate weekly business report"""
        return {
            "report_type": "weekly",
            "overview": self.get_dashboard_overview(start_date, end_date),
            "sales": self.get_sales_analytics(start_date, end_date),
            "customers": self.get_customer_analytics(start_date, end_date),
            "delivery": self.get_delivery_analytics(start_date, end_date),
        }

    def _generate_monthly_report(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate monthly business report"""
        return {
            "report_type": "monthly",
            "overview": self.get_dashboard_overview(start_date, end_date),
            "sales": self.get_sales_analytics(start_date, end_date),
            "customers": self.get_customer_analytics(start_date, end_date),
            "delivery": self.get_delivery_analytics(start_date, end_date),
            "predictions": self.predict_demand(),
            "churn_analysis": self.predict_customer_churn(),
        }

    def _generate_quarterly_report(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate quarterly business report"""
        return self._generate_monthly_report(start_date, end_date)

    def _generate_annual_report(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate annual business report"""
        return self._generate_monthly_report(start_date, end_date)

    # Public methods for API endpoints
    def get_rating_distribution(self, product_id: int) -> Dict[int, int]:
        """Get rating distribution for a product (1-5 stars)"""
        from business_app.models.review import Review

        ratings = (
            db.session.query(Review.rating, func.count(Review.id).label("count"))
            .filter(Review.product_id == product_id, Review.is_approved == True)  # noqa: E712
            .group_by(Review.rating)
            .all()
        )

        # Initialize all ratings to 0
        distribution = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}

        for rating, count in ratings:
            distribution[rating] = count

        return distribution

    def get_dashboard_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Alias for get_dashboard_overview for backward compatibility"""
        return self.get_dashboard_overview(start_date, end_date)

    def get_revenue_analytics(
        self, start_date: datetime, end_date: datetime, granularity: str = "daily"
    ) -> Dict[str, Any]:
        """Get revenue analytics with specified granularity"""
        revenue_metrics = self._get_revenue_metrics(start_date, end_date)

        if granularity == "daily":
            trend_data = self._get_daily_sales_trend(start_date, end_date)
        elif granularity == "hourly":
            trend_data = self._get_hourly_sales_distribution(start_date, end_date)
        else:
            trend_data = self._get_weekly_sales_distribution(start_date, end_date)

        return {**revenue_metrics, "trend": trend_data, "granularity": granularity}

    def get_total_revenue(self, start_date: datetime, end_date: datetime) -> float:
        """Get total revenue for period"""
        return self._calculate_revenue(start_date, end_date)

    def get_product_analytics(self, start_date: datetime, end_date: datetime, limit: int = 20) -> List[Dict[str, Any]]:
        """Get product performance analytics"""
        products = self._get_product_performance(start_date, end_date)
        return products[:limit]

    def get_order_analytics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get order analytics"""
        return self._get_order_metrics(start_date, end_date)

    def get_user_behavior_analytics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get user behavior analytics"""
        return self._get_customer_behavior_patterns(start_date, end_date)

    def get_conversion_funnel(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get conversion funnel data"""
        # Calculate funnel stages
        total_visitors = (
            db.session.query(func.count(func.distinct(UserBehavior.user_id)))
            .filter(UserBehavior.timestamp.between(start_date, end_date))
            .scalar()
            or 0
        )

        product_viewers = (
            db.session.query(func.count(func.distinct(UserBehavior.user_id)))
            .filter(UserBehavior.timestamp.between(start_date, end_date), UserBehavior.action == "product_view")
            .scalar()
            or 0
        )

        cart_users = (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at.between(start_date, end_date))
            .scalar()
            or 0
        )

        purchasers = (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at.between(start_date, end_date), Order.status == OrderStatus.DELIVERED)
            .scalar()
            or 0
        )

        return {
            "stages": {
                "visitors": total_visitors,
                "product_viewers": product_viewers,
                "cart_users": cart_users,
                "purchasers": purchasers,
            },
            "conversion_rates": {
                "visitor_to_viewer": round((product_viewers / total_visitors * 100) if total_visitors > 0 else 0, 2),
                "viewer_to_cart": round((cart_users / product_viewers * 100) if product_viewers > 0 else 0, 2),
                "cart_to_purchase": round((purchasers / cart_users * 100) if cart_users > 0 else 0, 2),
                "overall": round((purchasers / total_visitors * 100) if total_visitors > 0 else 0, 2),
            },
        }

    def get_cohort_analysis(self, cohort_type: str = "monthly", periods: int = 6) -> Dict[str, Any]:
        """Get cohort analysis data"""
        # Simplified cohort analysis - group users by signup period
        cohorts = []

        for i in range(periods):
            if cohort_type == "monthly":
                period_start = datetime.now(UTC) - timedelta(days=30 * (i + 1))
                period_end = datetime.now(UTC) - timedelta(days=30 * i)
            else:  # weekly
                period_start = datetime.now(UTC) - timedelta(days=7 * (i + 1))
                period_end = datetime.now(UTC) - timedelta(days=7 * i)

            # Users who signed up in this period
            cohort_users = User.query.filter(User.created_at.between(period_start, period_end)).count()

            # How many are still active
            active_users = (
                db.session.query(func.count(func.distinct(Order.user_id)))
                # `orders` has two FKs to `users` (user_id + created_by_staff_id) -> pin the customer onclause
                .join(User, Order.user_id == User.id)
                .filter(User.created_at.between(period_start, period_end), Order.created_at >= period_end)
                .scalar()
                or 0
            )

            retention_rate = (active_users / cohort_users * 100) if cohort_users > 0 else 0

            cohorts.append(
                {
                    "period_start": period_start.isoformat(),
                    "period_end": period_end.isoformat(),
                    "cohort_size": cohort_users,
                    "active_users": active_users,
                    "retention_rate": round(retention_rate, 2),
                }
            )

        return {"cohort_type": cohort_type, "cohorts": cohorts}

    def get_segment_metrics(self, segment_id: int) -> Dict[str, Any]:
        """Get metrics for a specific customer segment"""
        # Placeholder - would need CustomerSegment model
        return {"segment_id": segment_id, "total_customers": 0, "total_revenue": 0, "average_order_value": 0}

    def track_user_event(self, user_id: int, event_type: str, metadata: Dict[str, Any] = None) -> UserBehavior:
        """Track user event (alias for track_user_behavior)"""
        self.track_user_behavior(user_id, event_type, metadata)
        return UserBehavior.query.filter_by(user_id=user_id).order_by(UserBehavior.timestamp.desc()).first()

    def get_search_analytics(self, start_date: datetime, end_date: datetime, limit: int = 20) -> Dict[str, Any]:
        """Get search analytics"""
        # Top search terms
        top_searches = (
            db.session.query(
                UserBehavior.metadata["search_term"].astext.label("search_term"),
                func.count(UserBehavior.id).label("count"),
            )
            .filter(UserBehavior.timestamp.between(start_date, end_date), UserBehavior.action == "search")
            .group_by(UserBehavior.metadata["search_term"].astext)
            .order_by(func.count(UserBehavior.id).desc())
            .limit(limit)
            .all()
        )

        return {
            "top_searches": [{"term": term, "count": count} for term, count in top_searches],
            "total_searches": sum(count for _, count in top_searches),
        }

    def get_geographic_analytics(self, start_date: datetime, end_date: datetime) -> List[Dict[str, Any]]:
        """Get geographic analytics"""
        return self._get_geographic_sales_distribution(start_date, end_date)

    def get_active_users_count(self, start_date: datetime, end_date: datetime) -> int:
        """Get count of active users in period"""
        return (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at.between(start_date, end_date))
            .scalar()
            or 0
        )

    def get_current_orders_count(self) -> int:
        """Get count of current/active orders"""
        return Order.query.filter(
            Order.status.in_([OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.PROCESSING])
        ).count()

    def get_revenue_today(self) -> float:
        """Get revenue for today"""
        today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return self._calculate_revenue(today_start, datetime.now(UTC))

    def get_current_conversion_rate(self) -> float:
        """Get current conversion rate (last 24 hours)"""
        one_day_ago = datetime.now(UTC) - timedelta(days=1)
        now = datetime.now(UTC)

        visitors = (
            db.session.query(func.count(func.distinct(UserBehavior.user_id)))
            .filter(UserBehavior.timestamp.between(one_day_ago, now))
            .scalar()
            or 1
        )

        purchasers = (
            db.session.query(func.count(func.distinct(Order.user_id)))
            .filter(Order.created_at.between(one_day_ago, now), Order.status != OrderStatus.CANCELLED)
            .scalar()
            or 0
        )

        return round((purchasers / visitors * 100), 2)

    def get_top_products_today(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Get top products for today"""
        today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        return self._get_product_performance(today_start, datetime.now(UTC))[:limit]

    def get_recent_events(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent user behavior events"""
        events = UserBehavior.query.order_by(UserBehavior.timestamp.desc()).limit(limit).all()

        return [
            {
                "user_id": event.user_id,
                "action": event.action,
                "timestamp": event.timestamp.isoformat(),
                "metadata": event.metadata,
            }
            for event in events
        ]

    def track_search(self, search_term: str, result_count: int):
        """Track search action"""
        # Track as user behavior event
        # Note: This requires user context which might not be available
        # For now, we'll skip tracking if no user context

    def track_product_view(self, product_id: int, user_id: int = None):
        """Track product view"""
        if user_id:
            self.track_user_behavior(user_id=user_id, action="product_view", metadata={"product_id": product_id})

    def track_order_feedback(self, order_id: int, rating: int, comment: str = None):
        """Track order feedback"""
        # Could expand to store in dedicated feedback table

    def track_review_created(self, review_id: int, product_id: int, user_id: int, rating: int, verified_purchase: bool):
        """Track review creation"""
        self.track_user_behavior(
            user_id=user_id,
            action="review_created",
            metadata={
                "review_id": review_id,
                "product_id": product_id,
                "rating": rating,
                "verified_purchase": verified_purchase,
            },
        )

    # Helper methods for query consolidation
    def _calculate_revenue(self, start_date: datetime, end_date: datetime) -> float:
        """Calculate total revenue for period"""
        return (
            db.session.query(func.sum(Order.total_amount))
            .filter(Order.created_at.between(start_date, end_date), Order.status != OrderStatus.CANCELLED)
            .scalar()
            or 0
        )

    def _count_orders(self, start_date: datetime, end_date: datetime, status: OrderStatus = None) -> int:
        """Count orders for period"""
        query = Order.query.filter(Order.created_at.between(start_date, end_date))
        if status:
            query = query.filter(Order.status == status)
        return query.count()

    def _build_delivery_performance_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get delivery performance metrics - placeholder for future implementation"""
        return self._get_delivery_metrics(start_date, end_date)

    def _get_delivery_performance_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Backward-compatible alias used by delivery analytics aggregation."""
        return self._build_delivery_performance_metrics(start_date, end_date)

    def _get_route_efficiency_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get route efficiency metrics - placeholder"""
        return {"total_routes": 0, "average_stops_per_route": 0, "average_delivery_time": 0}

    def _get_driver_performance_metrics(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get driver performance metrics, aggregated per driver for the period.

        Reuses `DeliveryService.compute_driver_metrics` (shared with the
        `generate_driver_performance_report` Celery task) so per-driver
        metrics are computed the same way in both places.
        """
        from business_app.services.delivery_service import DeliveryService

        deliveries = Delivery.query.filter(
            Delivery.created_at.between(start_date, end_date),
            Delivery.delivery_person_id.isnot(None),
            Delivery.status.notin_(DELIVERY_EXCLUDED_FROM_DRIVER_STATS_STATES),
        ).all()

        deliveries_by_driver: Dict[int, List[Delivery]] = {}
        for delivery in deliveries:
            deliveries_by_driver.setdefault(delivery.delivery_person_id, []).append(delivery)

        total_drivers = len(deliveries_by_driver)
        if total_drivers == 0:
            return {"total_drivers": 0, "average_deliveries_per_driver": 0, "top_performers": []}

        drivers_by_id = {user.id: user for user in User.query.filter(User.id.in_(deliveries_by_driver.keys())).all()}

        performers = []
        for driver_id, driver_deliveries in deliveries_by_driver.items():
            metrics = DeliveryService.compute_driver_metrics(driver_deliveries)
            driver = drivers_by_id.get(driver_id)
            performers.append(
                {
                    "driver_id": driver_id,
                    "driver_name": driver.full_name if driver else None,
                    **metrics,
                }
            )

        performers.sort(key=lambda p: p["successful_deliveries"], reverse=True)

        return {
            "total_drivers": total_drivers,
            "average_deliveries_per_driver": round(len(deliveries) / total_drivers, 2),
            "top_performers": performers[:5],
        }

    def _get_delivery_geographic_patterns(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Get delivery geographic patterns"""
        return {"by_city": self._get_geographic_sales_distribution(start_date, end_date)}
