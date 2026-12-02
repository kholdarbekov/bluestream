"""A van the company owns (spec 2026-11-18 §6.12): the thing accessory stock is loaded onto.

Which driver answers for a van is never stored here: it is read from the van's latest bottle trip
(`DriverBottleSession.vehicle_id`). The driver's own `vehicle_*` profile text stays on `DeliveryPerson`.

Every timestamp default reads the one clock, `timezone_utils.get_utc_now()`, looked up at call time (never
bound at import, never the database clock), so a test that moves the clock moves every van-stock row with it.
"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.sql import text as sa_text

from business_app import db
from business_app.utils import timezone_utils


class OneClockTimestamps:
    """created_at / updated_at for the van-stock tables, on the one clock."""

    created_at = Column(DateTime(timezone=True), default=lambda: timezone_utils.get_utc_now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: timezone_utils.get_utc_now(),
        onupdate=lambda: timezone_utils.get_utc_now(),
        nullable=False,
    )


class Vehicle(db.Model, OneClockTimestamps):
    NAME_MAX_LENGTH = 80
    PLATE_MAX_LENGTH = 20

    __tablename__ = "vehicles"
    __table_args__ = (
        UniqueConstraint("name", name="uq_vehicles_name"),
        # A plate is unique only when one is set: two vans may both have none.
        Index(
            "uq_vehicles_plate_number",
            "plate_number",
            unique=True,
            postgresql_where=sa_text("plate_number IS NOT NULL"),
            sqlite_where=sa_text("plate_number IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(NAME_MAX_LENGTH), nullable=False)
    plate_number = Column(String(PLATE_MAX_LENGTH), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default=sa_text("true"))
    created_by_user_id = Column(Integer, ForeignKey("users.id", name="fk_vehicles_created_by_user_id"), nullable=True)
