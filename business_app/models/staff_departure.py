"""Staff departures: one row per removal of a person from staff (spec 2026-12-16 remove-from-staff §6.1).

A row with no `returned_at` is **open**: the person is former staff now. Returning to staff closes it, and leaving again
writes a new one, so a person has at most one open row (`uq_staff_departures_open`) and the closed ones are history.
The rule that reads it is `services/staff_departure/former.py`.

Every CHECK, foreign key and index is named and mirrors migration 8c2f4e6a1d90 one for one. The foreign keys are plain:
no account that left, removed or brought back a person can be deleted from under the record.
"""

from sqlalchemy import JSON, CheckConstraint, Column, Date, DateTime, ForeignKey, Index, Integer, String, text

from business_app import db

_OPEN = "returned_at IS NULL"


class StaffDeparture(db.Model):
    """One removal from staff: who, when, by whom and why, what the person was, and what the removal settled."""

    __tablename__ = "staff_departures"
    __table_args__ = (
        CheckConstraint("length(reason) BETWEEN 3 AND 500", name="ck_staff_departures_reason_length"),
        CheckConstraint(
            "(returned_at IS NULL) = (returned_by_user_id IS NULL)", name="ck_staff_departures_return_pair"
        ),
        Index(
            "uq_staff_departures_open",
            "user_id",
            unique=True,
            postgresql_where=text(_OPEN),
            sqlite_where=text(_OPEN),
        ),
        Index("ix_staff_departures_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", name="fk_staff_departures_user_id"), nullable=False)
    left_at = Column(DateTime(timezone=True), nullable=False)
    left_by_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_staff_departures_left_by_user_id"), nullable=False
    )
    reason = Column(String(500), nullable=False)
    # The day the pay ends. NULL when there was no pay.
    last_working_day = Column(Date, nullable=True)
    role_before = Column(String(20), nullable=False)
    staff_roles_before = Column(JSON, nullable=False)
    status_before = Column(String(30), nullable=False)
    user_type_before = Column(String(20), nullable=False)
    # {"company_name", "tax_id"}, or SQL NULL: the next save of an individual clears both on the account.
    legal_data_before = Column(JSON(none_as_null=True), nullable=True)
    # What the removal cleared by itself (§5.3).
    settled = Column(JSON, nullable=False)
    returned_at = Column(DateTime(timezone=True), nullable=True)
    returned_by_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_staff_departures_returned_by_user_id"), nullable=True
    )

    user = db.relationship("User", foreign_keys=[user_id])
    left_by = db.relationship("User", foreign_keys=[left_by_user_id])
    returned_by = db.relationship("User", foreign_keys=[returned_by_user_id])

    def __repr__(self):
        return f"<StaffDeparture {self.id} user={self.user_id} {'returned' if self.returned_at else 'open'}>"

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "left_at": self.left_at.isoformat() if self.left_at else None,
            "left_by_user_id": self.left_by_user_id,
            "reason": self.reason,
            "last_working_day": self.last_working_day.isoformat() if self.last_working_day else None,
            "role_before": self.role_before,
            "staff_roles_before": self.staff_roles_before,
            "status_before": self.status_before,
            "user_type_before": self.user_type_before,
            "legal_data_before": self.legal_data_before,
            "settled": self.settled,
            "returned_at": self.returned_at.isoformat() if self.returned_at else None,
            "returned_by_user_id": self.returned_by_user_id,
        }
