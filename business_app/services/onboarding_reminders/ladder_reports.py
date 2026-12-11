"""The customer bot's reminder-ladder reports (contract C-8; spec 2026-12-10 §10.6).

The bot runs the sign-up and address-form ladders itself and reports to the backend, which keeps the state:
`may_send` asks whether a reminder may go out (Stop switch and blocked flag only), `opened` / `sent` / `closed`
write the ladder's `CustomerNudge` row and its events. Each write commits.
"""

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.exc import IntegrityError

from business_app import db
from business_app.models.customer_nudge import BOT_LADDER_KINDS, CustomerNudge
from business_app.models.user import User
from business_app.serializers.onboarding_serializers import ReminderLadderReport
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.onboarding_reminders.episodes import close_nudge
from business_app.services.reorder_reminders.events import record_event_at
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.utils.timezone_utils import ensure_utc, ensure_utc_or_none, get_utc_now
from shared.business_config import ladder_open_bound_hours

logger = logging.getLogger(__name__)

REMINDER_LADDER_REPORT_INVALID = "REMINDER_LADDER_REPORT_INVALID"

_OPENING_STEP = {"registration": "phone", "address_form": "address"}


def _open_row(user_id: int, ladder: str) -> Optional[CustomerNudge]:
    return CustomerNudge.query.filter_by(user_id=user_id, kind=ladder, status="open", is_dry_run=False).first()


def _new_row(user_id: int, ladder: str, now: datetime) -> CustomerNudge:
    row = CustomerNudge(
        user_id=user_id,
        kind=ladder,
        anchor_at=now,
        step=_OPENING_STEP[ladder],
        touches_sent=0,
        status="open",
        is_dry_run=False,
        holdout=False,
    )
    db.session.add(row)
    return row


class LadderReportService:
    @staticmethod
    def handle(report: ReminderLadderReport, now: Optional[datetime] = None) -> dict:
        """Apply one bot report and answer it: `may_send` -> `{send, reason, welcome_coins}`, the others ->
        `{nudge_id}`. An unknown telegram id is a neutral answer, never an error the bot would retry."""
        now = ensure_utc_or_none(now) or get_utc_now()
        user = User.query.filter(User.telegram_id == report.telegram_id).first()
        if user is None:
            if report.action == "may_send":
                return {"send": True, "reason": None, "welcome_coins": None}
            return {"nudge_id": None}
        if report.action == "may_send":
            return LadderReportService._may_send(user)
        try:
            return LadderReportService._write(user, report, now)
        except IntegrityError:
            # A racing report opened the ladder's row first (uq_customer_nudges_one_open): apply once more
            # to the row that won.
            db.session.rollback()
            return LadderReportService._write(user, report, now)

    @staticmethod
    def _may_send(user: User) -> dict:
        member_ids = CustomerLinkService().get_cluster_user_ids(user.id)
        reason = None
        if not ReorderReminderSettingsService.effective_for(member_ids).enabled:
            reason = "stopped"
        elif user.telegram_blocked_at is not None:
            reason = "blocked"
        return {
            "send": reason is None,
            "reason": reason,
            "welcome_coins": LoyaltyService.welcome_bonus_remaining(user.id),
        }

    @staticmethod
    def _write(user: User, report: ReminderLadderReport, now: datetime) -> dict:
        ladder = report.ladder
        row = _open_row(user.id, ladder)
        if report.action == "closed":
            if row is None:
                return {"nudge_id": None}
            row.last_activity_at = ensure_utc(report.last_answer_at)
            close_nudge(row, report.reason, now)
        else:
            if row is None:
                row = _new_row(user.id, ladder, now)
                db.session.flush()
                if report.action == "opened":
                    record_event_at(now, user_id=user.id, kind="opened", nudge=row)
            row.last_activity_at = ensure_utc(report.last_answer_at)
            if report.action == "sent":
                row.touches_sent = (row.touches_sent or 0) + 1
                record_event_at(
                    now,
                    user_id=user.id,
                    kind="reminder_sent",
                    nudge=row,
                    step=row.touches_sent,
                    channel="telegram",
                )
        db.session.commit()
        return {"nudge_id": row.id}

    @staticmethod
    def close_stale_ladder_rows(now: datetime) -> int:
        """Close the open bot-ladder rows nobody answered within `ladder_open_bound_hours()` as `expired`."""
        now = ensure_utc(now)
        cutoff = now - timedelta(hours=ladder_open_bound_hours())
        rows = CustomerNudge.query.filter(
            CustomerNudge.kind.in_(BOT_LADDER_KINDS),
            CustomerNudge.status == "open",
            CustomerNudge.last_activity_at < cutoff,
        ).all()
        for row in rows:
            close_nudge(row, "expired", now)
        db.session.commit()
        return len(rows)
