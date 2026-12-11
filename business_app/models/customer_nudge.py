"""Customer nudges: one row per unfinished sign-up / address / checkout episode.

Spec: docs/superpowers/specs/2026-12-10-unfinished-signup-checkout-reminders-design.md §10.1.
Every constraint is named and mirrors migration c5e2a7d10b93 one for one; the vocabulary CHECKs are
built with `_quoted` over the tuples below, so the model and the services offer the same values (the
migration carries frozen copies, pinned equal by tests/integration/test_customer_nudge_pg_constraints.py).

- The bot kinds (`registration`, `address_form`) are written only from the bot's ladder reports and are
  always live. The backend kinds are the ones this app reminds about.
- `step` is the onboarding step the episode is stuck at, never a touch number.
- `user_id` is ON DELETE RESTRICT: users are hard-deleted only by merges, which re-point these rows
  first, so a missed re-point fails loudly.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
    text,
)

from business_app import db
from business_app.models.base import TimestampMixin
from business_app.models.sales import _quoted

NUDGE_KINDS = ("registration", "address_form", "registration_closed", "address", "cart")
BOT_LADDER_KINDS = ("registration", "address_form")
BACKEND_NUDGE_KINDS = ("registration_closed", "address", "cart")
# Reminded at most once per customer, ever (live rows only).
ONCE_EVER_NUDGE_KINDS = ("address", "registration_closed")
ONBOARDING_STEPS = ("phone", "address", "checkout")
NUDGE_STATUSES = ("open", "closed")
NUDGE_CLOSE_REASONS = (
    "completed",
    "ordered",
    "subscribed",
    "stopped",
    "blocked",
    "expired",
    "support",
    "declined",
    "excluded",
    "cart_kept",
    "cart_elsewhere",
    "reminded_in_bot",
    "already_reminded",
    "superseded",
    "cancelled",
)

_OPEN_WHERE = text("status = 'open'")
_ONCE_EVER_WHERE = text(f"kind IN ({_quoted(ONCE_EVER_NUDGE_KINDS)}) AND NOT is_dry_run")


class CustomerNudge(db.Model, TimestampMixin):
    """One unfinished sign-up, address or checkout episode of one customer."""

    __tablename__ = "customer_nudges"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "anchor_at", "is_dry_run", name="uq_customer_nudges_user_kind_anchor_mode"),
        Index(
            "uq_customer_nudges_one_open",
            "user_id",
            "kind",
            "is_dry_run",
            unique=True,
            postgresql_where=_OPEN_WHERE,
            sqlite_where=_OPEN_WHERE,
        ),
        Index(
            "uq_customer_nudges_once_ever",
            "user_id",
            "kind",
            unique=True,
            postgresql_where=_ONCE_EVER_WHERE,
            sqlite_where=_ONCE_EVER_WHERE,
        ),
        CheckConstraint(f"kind IN ({_quoted(NUDGE_KINDS)})", name="ck_customer_nudges_kind"),
        CheckConstraint(f"status IN ({_quoted(NUDGE_STATUSES)})", name="ck_customer_nudges_status"),
        CheckConstraint(f"step IN ({_quoted(ONBOARDING_STEPS)})", name="ck_customer_nudges_step"),
        CheckConstraint(
            f"close_reason IS NULL OR close_reason IN ({_quoted(NUDGE_CLOSE_REASONS)})",
            name="ck_customer_nudges_close_reason",
        ),
        CheckConstraint(
            "(status = 'closed') = (closed_at IS NOT NULL AND close_reason IS NOT NULL)",
            name="ck_customer_nudges_closed",
        ),
        CheckConstraint(
            f"kind NOT IN ({_quoted(BOT_LADDER_KINDS)}) OR NOT is_dry_run", name="ck_customer_nudges_bot_kinds_live"
        ),
        CheckConstraint("touches_sent >= 0", name="ck_customer_nudges_touches"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", name="fk_customer_nudges_user_id", ondelete="RESTRICT"), nullable=False
    )
    kind = Column(String(24), nullable=False)
    anchor_at = Column(DateTime(timezone=True), nullable=False)
    step = Column(String(16), nullable=False)
    touches_sent = Column(SmallInteger, nullable=False, default=0, server_default=text("0"))
    next_due_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(8), nullable=False)
    close_reason = Column(String(24), nullable=True)
    is_dry_run = Column(Boolean, nullable=False, default=False, server_default=false())
    holdout = Column(Boolean, nullable=False, default=False, server_default=false())
    last_activity_at = Column(DateTime(timezone=True), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
