"""Accessory (pump, handle) stock on vans and in the warehouse (spec 2026-11-18 §6.12-§6.17, §6.25).

Balances (`StockHolding`) sit beside an append-only log (`StockMovement`); loads, counts, cases and transfers
are the records people answer and decide on. Every CHECK is named and mirrors the frozen copy in migration
20261119_1300_accessories_van_stock; the vocabulary ones are built over the enums in `shared/enums.py`, and the
decision-per-kind one over `STOCK_CASE_DECISIONS`. Every timestamp default is the one clock (`vehicle.py`).
"""

from datetime import timedelta

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    and_,
)
from sqlalchemy.sql import text as sa_text

from business_app import db
from business_app.models.sales import _quoted
from business_app.models.vehicle import OneClockTimestamps
from business_app.utils import timezone_utils
from shared.enums import (
    STOCK_CASE_DECISIONS,
    StockCaseKind,
    StockCaseStatus,
    StockCountAnswer,
    StockCountKind,
    StockLoadAnswer,
    StockLoadKind,
    StockMovementType,
    StockPlace,
    StockTransferStatus,
)
from shared.settings import get_setting


def _values(enum_cls):
    return tuple(member.value for member in enum_cls)


# The places a balance can be held (the other places are only the far end of a movement).
HOLDING_PLACES = (StockPlace.WAREHOUSE.value, StockPlace.VEHICLE.value)


def case_decision_check_text(rules=STOCK_CASE_DECISIONS) -> str:
    """`decision IS NULL OR` one `(kind = k AND decision IN (...))` per kind: the one place the text is built."""
    arms = " OR ".join(f"(kind = '{kind}' AND decision IN ({_quoted(decisions)}))" for kind, decisions in rules.items())
    return f"decision IS NULL OR {arms}"


def _now():
    return timezone_utils.get_utc_now()


class StockHolding(db.Model, OneClockTimestamps):
    """What the warehouse, or one van, holds of one accessory product. Never below zero."""

    __tablename__ = "stock_holdings"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_stock_holdings_quantity_nonneg"),
        CheckConstraint(f"place IN ({_quoted(HOLDING_PLACES)})", name="ck_stock_holdings_place"),
        CheckConstraint("(place = 'vehicle') = (vehicle_id IS NOT NULL)", name="ck_stock_holdings_vehicle_place"),
        Index(
            "uq_stock_holdings_warehouse_product",
            "product_id",
            unique=True,
            postgresql_where=sa_text("place = 'warehouse'"),
            sqlite_where=sa_text("place = 'warehouse'"),
        ),
        Index(
            "uq_stock_holdings_vehicle_product",
            "vehicle_id",
            "product_id",
            unique=True,
            postgresql_where=sa_text("place = 'vehicle'"),
            sqlite_where=sa_text("place = 'vehicle'"),
        ),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", name="fk_stock_holdings_product_id"), nullable=False)
    place = Column(String(16), nullable=False)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_holdings_vehicle_id"), nullable=True)
    quantity = Column(Integer, nullable=False, default=0, server_default=sa_text("0"))


class StockLoad(db.Model, OneClockTimestamps):
    """What the office loaded onto a van, took off it, or a manager's decision pushed to it. The accountable driver
    answers it (`POST /staff/stock/loads/<id>/answer`); the movements it made, and the cases a "not correct" opened,
    carry its id."""

    __tablename__ = "stock_loads"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_quoted(_values(StockLoadKind))})", name="ck_stock_loads_kind"),
        CheckConstraint(f"answer IN ({_quoted(_values(StockLoadAnswer))})", name="ck_stock_loads_answer"),
        CheckConstraint("(answer IS NULL) = (answered_at IS NULL)", name="ck_stock_loads_answered"),
        Index("ix_stock_loads_vehicle_created", "vehicle_id", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_loads_vehicle_id"), nullable=False)
    kind = Column(String(16), nullable=False)
    # The office person, or the deciding manager for a correction.
    actor_user_id = Column(Integer, ForeignKey("users.id", name="fk_stock_loads_actor_user_id"), nullable=False)
    accountable_driver_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_loads_accountable_driver_id"), nullable=True
    )
    # The step-1 count a load follows; the case a correction comes from.
    count_id = Column(Integer, ForeignKey("stock_counts.id", name="fk_stock_loads_count_id"), nullable=True)
    case_id = Column(Integer, ForeignKey("stock_cases.id", name="fk_stock_loads_case_id"), nullable=True)
    answer = Column(String(16), nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)
    # The `load_disputed` cases a "not correct" answer opened point here (`StockCase.load_id`), one per line.
    flagged = Column(Boolean, nullable=False, default=False, server_default=sa_text("false"))


class StockCount(db.Model, OneClockTimestamps):
    """A blind count of one van (or, with no van, the warehouse). Expected vs counted show only after submit."""

    __tablename__ = "stock_counts"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_quoted(_values(StockCountKind))})", name="ck_stock_counts_kind"),
        CheckConstraint(f"answer IN ({_quoted(_values(StockCountAnswer))})", name="ck_stock_counts_answer"),
        CheckConstraint("(answer IS NULL) = (answered_at IS NULL)", name="ck_stock_counts_answered"),
        Index("ix_stock_counts_vehicle_counted", "vehicle_id", "counted_at"),
    )

    id = Column(Integer, primary_key=True)
    # NULL = the warehouse.
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_counts_vehicle_id"), nullable=True)
    kind = Column(String(16), nullable=False)
    counter_user_id = Column(Integer, ForeignKey("users.id", name="fk_stock_counts_counter_user_id"), nullable=False)
    # The period's driver, who answers the count.
    answering_driver_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_counts_answering_driver_id"), nullable=True
    )
    # A handover count: the receiving driver and the trip he is opening.
    incoming_driver_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_counts_incoming_driver_id"), nullable=True
    )
    incoming_session_id = Column(
        Integer, ForeignKey("driver_bottle_sessions.id", name="fk_stock_counts_incoming_session_id"), nullable=True
    )
    counted_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    answer = Column(String(16), nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)
    recount_of_id = Column(Integer, ForeignKey("stock_counts.id", name="fk_stock_counts_recount_of_id"), nullable=True)
    recount_pending = Column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    flagged_self = Column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    # The load this count opened. `use_alter`: a load also points back at its count.
    load_id = Column(
        Integer, ForeignKey("stock_loads.id", name="fk_stock_counts_load_id", use_alter=True), nullable=True
    )
    # The office closed it without the driver's answer (spec 2026-12-16 §5.4): never an "agreed", so `answer` stays
    # NULL.
    answer_closed_at = Column(DateTime(timezone=True), nullable=True)
    answer_closed_by_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_counts_answer_closed_by_user_id"), nullable=True
    )
    answer_closed_reason = Column(String(500), nullable=True)

    @property
    def awaits_answer(self) -> bool:
        """Whether the count still waits for its driver: a driver answers it, he has not, and the office has not
        closed it. `awaiting_answer_clause` is the same rule in SQL."""
        return self.answering_driver_id is not None and self.answer is None and self.answer_closed_at is None

    @staticmethod
    def awaiting_answer_clause():
        """`awaits_answer` as a filter."""
        return and_(
            StockCount.answering_driver_id.isnot(None),
            StockCount.answer.is_(None),
            StockCount.answer_closed_at.is_(None),
        )

    @property
    def cases_decidable(self) -> bool:
        """Whether a manager may decide this count's cases (spec §6.15). True for a recount (blind and final), for a
        count nobody answers (a warehouse count, or a van with no accountable driver), once the driver agreed or the
        office closed the count without his answer, and `STOCK_UNANSWERED_DIGEST_HOURS` after the count with no answer
        (the one clock). A disagreed office or handover count is never decidable: its recount replaces it."""
        if self.kind == StockCountKind.RECOUNT.value or self.answering_driver_id is None:
            return True
        if self.answer_closed_at is not None:
            return True
        if self.answer is not None:
            return self.answer == StockCountAnswer.AGREED.value
        waited = timezone_utils.get_utc_now() - timezone_utils.ensure_utc(self.counted_at)
        return waited >= timedelta(hours=get_setting("STOCK_UNANSWERED_DIGEST_HOURS"))


class StockCountLine(db.Model):
    __tablename__ = "stock_count_lines"
    __table_args__ = (
        UniqueConstraint("count_id", "product_id", name="uq_stock_count_lines_count_product"),
        CheckConstraint("expected >= 0", name="ck_stock_count_lines_expected_nonneg"),
        CheckConstraint("counted >= 0", name="ck_stock_count_lines_counted_nonneg"),
    )

    id = Column(Integer, primary_key=True)
    count_id = Column(Integer, ForeignKey("stock_counts.id", name="fk_stock_count_lines_count_id"), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", name="fk_stock_count_lines_product_id"), nullable=False)
    expected = Column(Integer, nullable=False)
    counted = Column(Integer, nullable=False)


class StockCase(db.Model, OneClockTimestamps):
    """One unexplained difference of one product, until a manager decides it (spec §6.16)."""

    __tablename__ = "stock_cases"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_quoted(_values(StockCaseKind))})", name="ck_stock_cases_kind"),
        CheckConstraint(f"status IN ({_quoted(_values(StockCaseStatus))})", name="ck_stock_cases_status"),
        CheckConstraint("quantity > 0", name="ck_stock_cases_quantity_positive"),
        CheckConstraint(case_decision_check_text(), name="ck_stock_cases_decision_kind"),
        Index("ix_stock_cases_status_vehicle", "status", "vehicle_id"),
        Index("ix_stock_cases_transfer", "transfer_id"),
        Index("ix_stock_cases_load", "load_id"),
    )

    id = Column(Integer, primary_key=True)
    kind = Column(String(24), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", name="fk_stock_cases_product_id"), nullable=False)
    # NULL = a warehouse case.
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_cases_vehicle_id"), nullable=True)
    # The driver of the period the difference falls in; a transfer case also names the other driver.
    driver_id = Column(Integer, ForeignKey("users.id", name="fk_stock_cases_driver_id"), nullable=True)
    second_driver_id = Column(Integer, ForeignKey("users.id", name="fk_stock_cases_second_driver_id"), nullable=True)
    opened_by_user_id = Column(Integer, ForeignKey("users.id", name="fk_stock_cases_opened_by_user_id"), nullable=True)
    count_id = Column(Integer, ForeignKey("stock_counts.id", name="fk_stock_cases_count_id"), nullable=True)
    # A transfer case: the transfer it came from, which names both vans (from_vehicle_id, to_vehicle_id).
    transfer_id = Column(Integer, ForeignKey("stock_transfers.id", name="fk_stock_cases_transfer_id"), nullable=True)
    order_id = Column(Integer, ForeignKey("orders.id", name="fk_stock_cases_order_id"), nullable=True)
    # A `load_disputed` case: the load (or return, or correction) whose line it disputes. `use_alter`: the load table
    # comes after the cases table.
    load_id = Column(
        Integer, ForeignKey("stock_loads.id", name="fk_stock_cases_load_id", use_alter=True), nullable=True
    )
    quantity = Column(Integer, nullable=False)
    discovered_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    # That day's cash catalogue price.
    unit_price = Column(Numeric(12, 2), nullable=True)
    # A van shortage's charge deadline: the Tashkent date of discovery + 3 calendar months.
    charge_deadline = Column(Date, nullable=True)
    status = Column(String(16), nullable=False, default=StockCaseStatus.OPEN.value)
    explanation = Column(Text, nullable=True)
    explained_at = Column(DateTime(timezone=True), nullable=True)
    # A transfer case asks both named drivers: `explanation` is `driver_id`'s, this pair is `second_driver_id`'s.
    second_explanation = Column(Text, nullable=True)
    second_explained_at = Column(DateTime(timezone=True), nullable=True)
    witness_note = Column(Text, nullable=True)
    decision = Column(String(24), nullable=True)
    charge_amount = Column(Numeric(12, 2), nullable=True)
    decision_reason = Column(String(32), nullable=True)
    decided_by_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_cases_decided_by_user_id"), nullable=True
    )
    decided_at = Column(DateTime(timezone=True), nullable=True)
    flagged_self = Column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    notes = Column(Text, nullable=True)


class StockTransfer(db.Model, OneClockTimestamps):
    """Units a driver gives to a driver on another van, in transit until the receiver answers (spec §6.17)."""

    __tablename__ = "stock_transfers"
    __table_args__ = (
        CheckConstraint(f"status IN ({_quoted(_values(StockTransferStatus))})", name="ck_stock_transfers_status"),
        Index("ix_stock_transfers_status_sent", "status", "sent_at"),
    )

    id = Column(Integer, primary_key=True)
    from_vehicle_id = Column(
        Integer, ForeignKey("vehicles.id", name="fk_stock_transfers_from_vehicle_id"), nullable=False
    )
    sender_user_id = Column(Integer, ForeignKey("users.id", name="fk_stock_transfers_sender_user_id"), nullable=False)
    receiver_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_transfers_receiver_user_id"), nullable=False
    )
    # Written at the receiver's answer, never ahead.
    to_vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_transfers_to_vehicle_id"), nullable=True)
    status = Column(String(16), nullable=False, default=StockTransferStatus.PENDING.value)
    sent_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    answered_at = Column(DateTime(timezone=True), nullable=True)
    alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    # Set only when the office cancelled it (spec 2026-12-16 §5.4); the sender's own cancel leaves both NULL.
    cancelled_by_user_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_transfers_cancelled_by_user_id"), nullable=True
    )
    cancel_reason = Column(String(500), nullable=True)


class StockTransferLine(db.Model):
    __tablename__ = "stock_transfer_lines"
    __table_args__ = (
        UniqueConstraint("transfer_id", "product_id", name="uq_stock_transfer_lines_transfer_product"),
        CheckConstraint("sent > 0", name="ck_stock_transfer_lines_sent_positive"),
        CheckConstraint("counted IS NULL OR counted >= 0", name="ck_stock_transfer_lines_counted_nonneg"),
    )

    id = Column(Integer, primary_key=True)
    transfer_id = Column(
        Integer, ForeignKey("stock_transfers.id", name="fk_stock_transfer_lines_transfer_id"), nullable=False
    )
    product_id = Column(Integer, ForeignKey("products.id", name="fk_stock_transfer_lines_product_id"), nullable=False)
    sent = Column(Integer, nullable=False)
    counted = Column(Integer, nullable=True)


class StockMovement(db.Model):
    """One row of the append-only log: units going from one place to another. A correction is a new row."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_stock_movements_quantity_positive"),
        CheckConstraint(f"movement_type IN ({_quoted(_values(StockMovementType))})", name="ck_stock_movements_type"),
        CheckConstraint(f"from_place IN ({_quoted(_values(StockPlace))})", name="ck_stock_movements_from_place"),
        CheckConstraint(f"to_place IN ({_quoted(_values(StockPlace))})", name="ck_stock_movements_to_place"),
        UniqueConstraint("idempotency_key", name="uq_stock_movements_idempotency_key"),
        Index("ix_stock_movements_product_occurred", "product_id", "occurred_at"),
        Index("ix_stock_movements_order", "order_id"),
        Index("ix_stock_movements_case", "case_id"),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", name="fk_stock_movements_product_id"), nullable=False)
    quantity = Column(Integer, nullable=False)
    movement_type = Column(String(24), nullable=False)
    from_place = Column(String(16), nullable=False)
    from_vehicle_id = Column(
        Integer, ForeignKey("vehicles.id", name="fk_stock_movements_from_vehicle_id"), nullable=True
    )
    to_place = Column(String(16), nullable=False)
    to_vehicle_id = Column(Integer, ForeignKey("vehicles.id", name="fk_stock_movements_to_vehicle_id"), nullable=True)
    # A fact of the moment, not a forecast.
    accountable_driver_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_movements_accountable_driver_id"), nullable=True
    )
    delivering_driver_id = Column(
        Integer, ForeignKey("users.id", name="fk_stock_movements_delivering_driver_id"), nullable=True
    )
    order_id = Column(Integer, ForeignKey("orders.id", name="fk_stock_movements_order_id"), nullable=True)
    delivery_id = Column(Integer, ForeignKey("deliveries.id", name="fk_stock_movements_delivery_id"), nullable=True)
    count_id = Column(Integer, ForeignKey("stock_counts.id", name="fk_stock_movements_count_id"), nullable=True)
    case_id = Column(Integer, ForeignKey("stock_cases.id", name="fk_stock_movements_case_id"), nullable=True)
    transfer_id = Column(
        Integer, ForeignKey("stock_transfers.id", name="fk_stock_movements_transfer_id"), nullable=True
    )
    load_id = Column(Integer, ForeignKey("stock_loads.id", name="fk_stock_movements_load_id"), nullable=True)
    # A correction cancelling a `found` or an earlier correction.
    reverses_movement_id = Column(
        Integer, ForeignKey("stock_movements.id", name="fk_stock_movements_reverses_movement_id"), nullable=True
    )
    actor_user_id = Column(Integer, ForeignKey("users.id", name="fk_stock_movements_actor_user_id"), nullable=True)
    flagged_self = Column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    reason = Column(String(255), nullable=True)
    unit_price = Column(Numeric(12, 2), nullable=True)
    notes = Column(Text, nullable=True)
    idempotency_key = Column(String(128), nullable=False)
    occurred_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
