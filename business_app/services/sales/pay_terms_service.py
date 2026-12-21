"""Sales-agent pay terms: what each agent is paid on and from when, their employment dates, and the
days they were not paid for (spec §4.10, §3.3, C2).

- **Terms** are insert-only and effective-dated. A raise is a new row, so no month's history is
  rewritten. `terms_for` takes the latest `effective_month <= month`, then the latest row, so a
  same-month correction wins.
- **Employment dates** live on the agent's profile. They are the one pay decision with its own
  actor columns, because the self-decision tag reads them (§4.13).
- **Unpaid days** are dates, so the gate can leave them out.
- **A former agent** (`_former_agent_limit`) keeps a Pay tab: late commission still posts and needs terms. Their
  employment cannot end later than the day they left, and their terms stop at `_terms_latest_month`. One who gets the
  role back goes on being paid (`reopen_employment`), the days away unpaid.

Every write here is about ONE agent's pay, so each calls `check_self_decision` (D-Q11). A manager
deciding about their own pay is refused. An admin may decide about their own, and the audit row
says so.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Mapping, NoReturn, Optional, Sequence, Set, Tuple

from sqlalchemy import select, union

from business_app import db
from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_pay import SalesAgentPayTerms, SalesAgentUnpaidDay, SalesPayPeriod, SalesPayPlan
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from business_app.serializers.sales_serializers import person_ref
from business_app.services.sales.pay_calculator import employed_next_month
from business_app.services.sales.pay_period_service import (
    UNAPPROVED_STATUSES,
    SalesPayPeriodService,
    audit_pay_write,
    month_days,
    month_range,
    refreeze_if_closed,
    refuse_day,
)
from business_app.services.sales.pay_rules import check_amount_bound, check_self_decision, round_uzs
from business_app.services.sales.work_calendar import WorkCalendarService
from business_app.services.staff_service import StaffService
from business_app.utils import local_windows
from business_app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from business_app.utils.timezone_utils import ensure_utc
from business_app.utils.transactions import atomic_transaction
from shared.enums import UserRole


@dataclass(frozen=True)
class EmploymentChange:
    """What one write of an agent's employment dates did: what `audit_employment_change` records after the commit.
    `months` are the months it changed; `start` and `end` are None when a start that had not come yet was cleared."""

    agent_user_id: int
    old_start: Optional[date]
    old_end: Optional[date]
    start: Optional[date]
    end: Optional[date]
    months: List[date]
    self_decided: bool


@dataclass(frozen=True)
class EmploymentExit:
    """What leaving staff now does to a person's employment dates. `needed`: a last working day must be given, from
    `earliest` to today, `default` being today. Otherwise the pay has already ended (`kept`), or has not begun and its
    start is cleared (`clears_start`), or there are no dates at all."""

    needed: bool
    default: Optional[date] = None
    earliest: Optional[date] = None
    kept: Optional[date] = None
    clears_start: Optional[date] = None


@dataclass(frozen=True)
class EmploymentEnd:
    """What `end_employment` left: the day the pay ends (None when there was no pay), the start it cleared, and the
    change to audit (None when nothing was written)."""

    last_working_day: Optional[date]
    cleared_start: Optional[date]
    change: Optional[EmploymentChange]


@dataclass(frozen=True)
class ReopenedEmployment:
    """What `reopen_employment` did: what `audit_reopened` records after the commit. `unpaid_dates` are the days it
    marked unpaid, in date order; `months` the pay months it changed, none for an agent without pay terms."""

    agent_user_id: int
    start: Optional[date]
    old_end: date
    unpaid_dates: List[date]
    months: List[date]
    self_decided: bool


def _agent_profile(agent_user_id: int, *, for_update: bool = False) -> SalesAgentProfile:
    query = SalesAgentProfile.query.filter_by(user_id=agent_user_id)
    if for_update:
        query = query.with_for_update().populate_existing()
    profile = query.one_or_none()
    if profile is None:
        raise NotFoundError(
            "This user has no sales-agent profile",
            error_code="SALES_PAY_NOT_FOUND",
            details={"resource": "agent", "id": int(agent_user_id)},
        )
    return profile


def _employed_span(start: Optional[date], end: Optional[date], first: date, last: date) -> Optional[Tuple[date, date]]:
    """The employed days of `[first, last]` as (from, to), or None when there are none. A NULL date
    leaves that side unbounded (spec §4.2)."""
    low = max(start, first) if start is not None else first
    high = min(end, last) if end is not None else last
    return (low, high) if low <= high else None


def _lock_affected_periods(months: Sequence[date], *, earliest: Optional[date] = None) -> List[SalesPayPeriod]:
    """Lock every affected month's period row, in month order, and refuse the whole change when any
    of them is approved or paid (spec §4.10): its carry or owed amount is already final. A month
    with no row yet has nothing to protect. `earliest` goes into the refusal: the first day that
    would be accepted."""
    if not months:
        return []
    periods = (
        SalesPayPeriod.query.filter(SalesPayPeriod.month_start.in_(list(months)))
        .order_by(SalesPayPeriod.month_start)
        .with_for_update()
        .populate_existing()
        .all()
    )
    final = [period for period in periods if period.status not in UNAPPROVED_STATUSES]
    if final:
        details: Dict[str, Any] = {"months": [local_windows.format_month(period.month_start) for period in final]}
        if earliest is not None:
            details["earliest"] = earliest.isoformat()
        raise ConflictError(
            "The employment change would alter a month that is already approved",
            error_code="SALES_PAY_MONTH_LOCKED",
            details=details,
        )
    return periods


def _stamp_employment(
    profile: SalesAgentProfile, start: Optional[date], end: Optional[date], *, actor: User, now: datetime
) -> None:
    """Write both dates and who set them when: a CHECK pairs the two actor columns."""
    profile.employment_start_date = start
    profile.employment_end_date = end
    profile.employment_set_by_user_id = actor.id
    profile.employment_set_at = ensure_utc(now)
    db.session.flush()


def _refreeze_closed(periods: Sequence[SalesPayPeriod], agent_user_id: int, *, actor: User, now: datetime) -> None:
    """Re-freeze the agent in the earliest closed month of `periods`, which are in month order. Its cascade covers every
    later closed month of theirs, so each one is re-frozen once."""
    closed = [period for period in periods if period.status == "closed"]
    if closed:
        refreeze_if_closed(closed[0], [agent_user_id], actor_id=actor.id, now=ensure_utc(now))


def _refuse_last_day(day: Optional[date], reason: str) -> NoReturn:
    raise ValidationError(
        f"The last working day is not valid: {reason}",
        error_code="SALES_PAY_DATE_INVALID",
        details={"field": "last_working_day", "date": day.isoformat() if day else None, "reason": reason},
    )


def _former_agent_limit(user: User) -> Optional[date]:
    """The last day a former agent can be paid for, or None for anyone else.

    A former agent does not hold the sales agent role now and has left staff at least once, the departure still open or
    closed by a return in another role: pay reads only terms and dates, so a cleared end would pay either of them a
    full base every month. Their latest departure answers; with no last working day there, it is the day they left."""
    if UserRole.SALES_AGENT.value in StaffService._extract_staff_roles(user):
        return None
    departure = (
        StaffDeparture.query.filter_by(user_id=user.id)
        .order_by(StaffDeparture.left_at.desc(), StaffDeparture.id.desc())
        .first()
    )
    if departure is None:
        return None
    return departure.last_working_day or local_windows.local_date(departure.left_at)


def _terms_latest_month(agent_user_id: int, limit: date, *, now: datetime) -> date:
    """The last month a former agent's terms may start in, for the guard and the Pay tab alike: the month of `limit`.

    Once that month is final, an agent with no plan version in force for the first month that can still change gets that
    month instead: a late order posted there could not be credited without terms. Terms that start in that very month
    count like none, so a wrong entry can be corrected while the month is open."""
    # Imported here: the plan service imports this module.
    from business_app.services.sales.pay_plan_service import SalesPayPlanService

    month = local_windows.month_start(limit)
    editable = SalesPayPeriodService.editable_from_month(now)
    if month >= editable:
        return month
    if SalesPayPlanService.version_for(agent_user_id, editable) is None:
        return editable
    starts_there = SalesPayTermsService.terms_for(agent_user_id, editable).effective_month == editable
    return editable if starts_there else month


def _may_have_terms(profile: SalesAgentProfile, limit: Optional[date]) -> bool:
    """Terms need an employment start, except for a former agent (`limit` set): only terms let a late commission of
    theirs be credited."""
    return profile.employment_start_date is not None or limit is not None


class SalesPayTermsService:
    @staticmethod
    def add_terms(
        agent_user_id: int,
        *,
        effective_month: date,
        base_salary: Decimal,
        plan_id: int,
        note: Optional[str],
        actor_id: int,
        now: Optional[datetime] = None,
    ) -> SalesAgentPayTerms:
        """The agent's base and plan from `effective_month` onward (C2). Every paid agent has an
        employment start, because terms need one. A former agent without one is the exception: their base is 0, and
        only the terms let their late commission be credited. Their terms start no later than `_terms_latest_month`."""
        now = now or local_windows.local_now()
        actor = db.session.get(User, actor_id)
        with atomic_transaction():
            profile = _agent_profile(agent_user_id)
            self_decided = check_self_decision(agent_user_id, actor)
            limit = _former_agent_limit(db.session.get(User, agent_user_id))
            if not _may_have_terms(profile, limit):
                raise ValidationError(
                    "Set the employment start date before adding pay terms",
                    error_code="SALES_PAY_TERMS_INVALID",
                    details={"field": "employment_start_date", "reason": "required"},
                )
            base = base_salary if isinstance(base_salary, Decimal) else Decimal(str(base_salary))
            check_amount_bound(base, field="base_salary")
            if base < 0 or round_uzs(base) != base:
                raise ValidationError(
                    "The base salary is a whole, non-negative UZS amount",
                    error_code="SALES_PAY_AMOUNT_INVALID",
                    details={"field": "base_salary"},
                )
            if db.session.get(SalesPayPlan, plan_id) is None:
                raise NotFoundError(
                    "No such pay plan", error_code="SALES_PAY_NOT_FOUND", details={"resource": "plan", "id": plan_id}
                )
            if limit is not None:
                latest_month = _terms_latest_month(agent_user_id, limit, now=now)
                if effective_month > latest_month:
                    raise ValidationError(
                        "A former agent's pay terms cannot start after the month they left",
                        error_code="SALES_PAY_TERMS_INVALID",
                        details={
                            "field": "effective_month",
                            "reason": "former_staff",
                            "latest_month": local_windows.format_month(latest_month),
                        },
                    )
            SalesPayPeriodService.assert_month_editable(effective_month, now=now)
            terms = SalesAgentPayTerms(
                agent_user_id=agent_user_id,
                effective_month=effective_month,
                base_salary=round_uzs(base),
                plan_id=plan_id,
                note=(note or "").strip() or None,
                created_by_user_id=actor_id,
            )
            db.session.add(terms)
            db.session.flush()
        audit_pay_write(
            "terms_added",
            resource_type="sales_agent",
            resource_id=agent_user_id,
            new_values={
                "terms_id": terms.id,
                "effective_month": local_windows.format_month(effective_month),
                "base_salary": int(round_uzs(base)),
                "plan_id": plan_id,
            },
            self_decided=self_decided,
        )
        # §4.10: terms for an open month decide which plan rates the agent's credits of that
        # month, and whether their earned orders can be credited at all (`skipped_no_terms`
        # until now). Sync them after the commit; ensure_fresh never raises. Imported here:
        # the ledger service imports this module.
        from business_app.services.sales.pay_ledger_service import SalesPayLedgerService

        SalesPayLedgerService.ensure_fresh([agent_user_id], now=now, force=True)
        return terms

    @staticmethod
    def terms_for(agent_user_id: int, month: date) -> Optional[SalesAgentPayTerms]:
        """The terms in force for `month`: the latest effective month on or before it, then the
        latest row (spec §3.2)."""
        return (
            SalesAgentPayTerms.query.filter(
                SalesAgentPayTerms.agent_user_id == agent_user_id, SalesAgentPayTerms.effective_month <= month
            )
            .order_by(SalesAgentPayTerms.effective_month.desc(), SalesAgentPayTerms.id.desc())
            .first()
        )

    @staticmethod
    def agent_ids_with_terms() -> List[int]:
        return [
            agent_id
            for (agent_id,) in db.session.query(SalesAgentPayTerms.agent_user_id)
            .distinct()
            .order_by(SalesAgentPayTerms.agent_user_id)
        ]

    @staticmethod
    def agent_ids_who_left() -> List[int]:
        """Agents who have left staff at least once, back in any role or not."""
        return [
            agent_id
            for (agent_id,) in db.session.query(SalesAgentProfile.user_id)
            .filter(SalesAgentProfile.user_id.in_(select(StaffDeparture.user_id)))
            .order_by(SalesAgentProfile.user_id)
        ]

    @staticmethod
    def _has_terms(agent_user_id: int) -> bool:
        return db.session.query(SalesAgentPayTerms.id).filter_by(agent_user_id=agent_user_id).first() is not None

    @staticmethod
    def has_sales_pay_setup(agent_user_id: int) -> bool:
        """Whether the person has a pay set-up (`agents_with_pay_setup`)."""
        return agent_user_id in SalesPayTermsService.agents_with_pay_setup([agent_user_id])

    @staticmethod
    def agents_with_pay_setup(user_ids: Sequence[int]) -> Set[int]:
        """Those of `user_ids` who have pay terms, or an employment start date, a future one included, in one query.
        The role is not read: pay ignores it too."""
        with_terms = select(SalesAgentPayTerms.agent_user_id).where(SalesAgentPayTerms.agent_user_id.in_(user_ids))
        with_a_start = select(SalesAgentProfile.user_id).where(
            SalesAgentProfile.user_id.in_(user_ids), SalesAgentProfile.employment_start_date.isnot(None)
        )
        return set(db.session.scalars(union(with_terms, with_a_start)))

    @staticmethod
    def affected_months(
        old_start: Optional[date],
        old_end: Optional[date],
        new_start: date,
        new_end: Optional[date],
        *,
        now: datetime,
    ) -> List[date]:
        """The months an employment change touches, from the epoch to `local_month(now)` (spec §4.10),
        the union of two sets:
        - every month whose employed days differ between the old and the new span;
        - every month whose `employed_next_month` answer flips (I-26), which moves its shortfall
          between carry and owed without changing one of its days: NULL -> 31 October flips October.
        The calculator's own function answers, so carry versus owed has one expression.
        Returns [] before pay starts."""
        epoch = SalesPayPeriodService.epoch()
        if epoch is None:
            return []
        affected = []
        for month in month_range(epoch, local_windows.local_month(now)):
            last = local_windows.month_end(month)
            days_change = _employed_span(old_start, old_end, month, last) != _employed_span(
                new_start, new_end, month, last
            )
            flips = employed_next_month(old_end, month) != employed_next_month(new_end, month)
            if days_change or flips:
                affected.append(month)
        return affected

    @staticmethod
    def set_employment(
        agent_user_id: int, *, start: date, end: Optional[date], actor_id: int, now: Optional[datetime] = None
    ) -> SalesAgentProfile:
        """The agent's one employment span (spec §3.3), stamped with who set it and when.

        It is refused whole when any month it would change is approved or paid. A former agent's employment must end, on
        or before the day `_former_agent_limit` gives.
        """
        now = now or local_windows.local_now()
        actor = db.session.get(User, actor_id)
        if start is None:
            raise ValidationError(
                "An employment start date is required",
                error_code="SALES_PAY_DATE_INVALID",
                details={"field": "start", "date": None, "reason": "required"},
            )
        if end is not None and end < start:
            raise ValidationError(
                "The employment end date is before its start",
                error_code="SALES_PAY_DATE_INVALID",
                details={"field": "end", "date": end.isoformat(), "reason": "before_start"},
            )
        with atomic_transaction():
            profile = _agent_profile(agent_user_id, for_update=True)
            limit = _former_agent_limit(db.session.get(User, agent_user_id))
            if limit is not None and (end is None or end > limit):
                raise ValidationError(
                    "A former agent's employment must end on or before the day they left",
                    error_code="SALES_PAY_DATE_INVALID",
                    details={"field": "end", "reason": "former_staff", "latest": limit.isoformat()},
                )
            change = SalesPayTermsService.write_employment(profile, start=start, end=end, actor=actor, now=now)
        SalesPayTermsService.audit_employment_change(change)
        return profile

    @staticmethod
    def write_employment(
        profile: SalesAgentProfile, *, start: date, end: Optional[date], actor: User, now: datetime
    ) -> EmploymentChange:
        """The non-committing core of `set_employment` and `end_employment`: the self-decision rule, the locks on the
        months the change affects, the dates, and the re-freeze of the closed ones.

        Flushes, never commits; audit with `audit_employment_change` after the commit. The caller must hold the
        agent's SalesAgentProfile row. The period rows are locked here, in month order: a caller that must not wait
        holds them already.
        """
        agent_user_id = profile.user_id
        self_decided = check_self_decision(agent_user_id, actor)
        old_start, old_end = profile.employment_start_date, profile.employment_end_date
        if old_start is not None:
            months = SalesPayTermsService.affected_months(old_start, old_end, start, end, now=now)
        else:
            months = SalesPayTermsService._months_of_a_first_span(agent_user_id, start, end, now=now)
        periods = _lock_affected_periods(months)
        _stamp_employment(profile, start, end, actor=actor, now=now)
        _refreeze_closed(periods, agent_user_id, actor=actor, now=now)
        return EmploymentChange(
            agent_user_id=agent_user_id,
            old_start=old_start,
            old_end=old_end,
            start=start,
            end=end,
            months=months,
            self_decided=self_decided,
        )

    @staticmethod
    def _months_of_a_first_span(agent_user_id: int, start: date, end: Optional[date], *, now: datetime) -> List[date]:
        """The months a start date changes when there was none. Without pay terms there is no statement to change. With
        them no day was employed until now (`WorkCalendarService.day_statuses_many`), so only a month where the new
        span has a day changes. `affected_months` reads a NULL start as unbounded, so any approved month would refuse
        the start."""
        epoch = SalesPayPeriodService.epoch()
        if epoch is None or not SalesPayTermsService._has_terms(agent_user_id):
            return []
        return [
            month
            for month in month_range(epoch, local_windows.local_month(now))
            if _employed_span(start, end, month, local_windows.month_end(month)) is not None
        ]

    @staticmethod
    def audit_employment_change(change: EmploymentChange) -> None:
        """The audit row of one employment write. Call it after the commit."""
        audit_pay_write(
            "employment_set",
            resource_type="sales_agent",
            resource_id=change.agent_user_id,
            old_values={
                "start": change.old_start.isoformat() if change.old_start else None,
                "end": change.old_end.isoformat() if change.old_end else None,
            },
            new_values={
                "start": change.start.isoformat() if change.start else None,
                "end": change.end.isoformat() if change.end else None,
                "months": [local_windows.format_month(month) for month in change.months],
            },
            self_decided=change.self_decided,
        )

    @staticmethod
    def reopen_employment(
        agent_user_id: int, *, actor_id: int, now: Optional[datetime] = None
    ) -> Optional[ReopenedEmployment]:
        """The pay of an agent who gets the sales agent role back goes on from today: the employment end is cleared and
        the days away, up to yesterday, are marked unpaid. Unpaid days already recorded stay as they are. Returns None,
        with nothing changed, when no end is set.

        Flushes, never commits; `audit_reopened` after the commit. It locks the agent's SalesAgentProfile row and then
        the period rows of the months it changes, in month order: a caller that locks the driver profile or the users
        row too takes them first.

        Raises:
            ConflictError: SALES_PAY_MONTH_LOCKED (`details.months`), one of those months is approved or paid. Never
                for an agent without pay terms: no statement of theirs can change.
            ForbiddenError: SALES_PAY_SELF_DECISION, a manager reopening their own pay.
        """
        now = now or local_windows.local_now()
        actor = db.session.get(User, actor_id)
        profile = _agent_profile(agent_user_id, for_update=True)
        start, old_end = profile.employment_start_date, profile.employment_end_date
        if old_end is None:
            return None
        self_decided = check_self_decision(agent_user_id, actor)
        months: List[date] = []
        if SalesPayTermsService._has_terms(agent_user_id):
            months = SalesPayTermsService.affected_months(start, old_end, start, None, now=now)
        periods = _lock_affected_periods(months)
        _stamp_employment(profile, start, None, actor=actor, now=now)
        unpaid_dates = SalesPayTermsService._mark_away_unpaid(agent_user_id, old_end, actor=actor, now=now)
        _refreeze_closed(periods, agent_user_id, actor=actor, now=now)
        return ReopenedEmployment(
            agent_user_id=agent_user_id,
            start=start,
            old_end=old_end,
            unpaid_dates=unpaid_dates,
            months=months,
            self_decided=self_decided,
        )

    @staticmethod
    def _mark_away_unpaid(agent_user_id: int, old_end: date, *, actor: User, now: datetime) -> List[date]:
        """Mark each working day between `old_end` and today unpaid, and return those dates. Call it once the end is
        cleared: `worked_dates` then leaves out only the holidays and the days already unpaid. Not `set_unpaid_days`,
        which replaces a month's whole list. Nothing before pay started."""
        epoch = SalesPayPeriodService.epoch()
        if epoch is None:
            return []
        one_day = timedelta(days=1)
        away = WorkCalendarService.worked_dates(
            agent_user_id, max(old_end + one_day, epoch), local_windows.local_date(now) - one_day
        )
        db.session.add_all(
            [
                SalesAgentUnpaidDay(agent_user_id=agent_user_id, unpaid_date=day, created_by_user_id=actor.id)
                for day in sorted(away)
            ]
        )
        db.session.flush()
        return sorted(away)

    @staticmethod
    def audit_reopened(reopened: ReopenedEmployment) -> None:
        """The audit row of `reopen_employment`. Call it after the commit."""
        start = reopened.start.isoformat() if reopened.start else None
        audit_pay_write(
            "employment_set",
            resource_type="sales_agent",
            resource_id=reopened.agent_user_id,
            old_values={"start": start, "end": reopened.old_end.isoformat()},
            new_values={
                "start": start,
                "end": None,
                "months": [local_windows.format_month(month) for month in reopened.months],
                "unpaid_dates": [day.isoformat() for day in reopened.unpaid_dates],
            },
            self_decided=reopened.self_decided,
        )

    @staticmethod
    def employment_exit(agent_user_id: int, *, now: Optional[datetime] = None) -> EmploymentExit:
        """What leaving staff now asks about a person's pay, for anyone: a person with no agent profile has none.
        Reads only. `end_employment` judges the day it is sent by this same answer.

        `earliest` is the first of the month after the last approved or paid one, not that month's last day: an end
        there would turn its final carry into a debt (`employed_next_month`)."""
        now = now or local_windows.local_now()
        today = local_windows.local_date(now)
        start, end = WorkCalendarService.employment(agent_user_id)
        if start is None:
            return EmploymentExit(needed=False)
        if start > today:
            return EmploymentExit(needed=False, clears_start=start)
        if end is not None and end <= today:
            return EmploymentExit(needed=False, kept=end)
        last_final = SalesPayPeriodService.last_final_month()
        earliest = start if last_final is None else max(start, local_windows.next_month(last_final))
        return EmploymentExit(needed=True, default=today, earliest=earliest)

    @staticmethod
    def end_employment(
        agent_user_id: int, *, last_working_day: Optional[date], actor: User, now: datetime
    ) -> EmploymentEnd:
        """End a person's pay as they leave staff, as `employment_exit` says: at `last_working_day`, or by clearing a
        start that has not come yet, or not at all.

        Flushes, never commits; `audit_employment_change(change)` after the commit. The caller must hold the person's
        SalesAgentProfile row, if there is one, and the pay period rows from the employment start month on.

        Raises:
            ValidationError: SALES_PAY_DATE_INVALID, the day is missing, not needed, before the start or in the future.
            ConflictError: SALES_PAY_MONTH_LOCKED, the day is before `earliest`.
            ForbiddenError: SALES_PAY_SELF_DECISION, a manager ending their own pay.
        """
        leaving = SalesPayTermsService.employment_exit(agent_user_id, now=now)
        if not leaving.needed:
            if last_working_day is not None and last_working_day != leaving.kept:
                _refuse_last_day(last_working_day, "not_needed")
            change = None
            if leaving.clears_start is not None:
                change = SalesPayTermsService._clear_future_start(_agent_profile(agent_user_id), actor=actor, now=now)
            return EmploymentEnd(last_working_day=leaving.kept, cleared_start=leaving.clears_start, change=change)

        profile = _agent_profile(agent_user_id)
        start, end = profile.employment_start_date, profile.employment_end_date
        if last_working_day is None:
            _refuse_last_day(None, "required")
        if last_working_day < start:
            _refuse_last_day(last_working_day, "before_start")
        if last_working_day > leaving.default:
            _refuse_last_day(last_working_day, "in_future")
        if last_working_day < leaving.earliest:
            # Refuses with the first day that would be accepted, which `write_employment` cannot name.
            months = SalesPayTermsService.affected_months(start, end, start, last_working_day, now=now)
            _lock_affected_periods(months, earliest=leaving.earliest)
        change = SalesPayTermsService.write_employment(profile, start=start, end=last_working_day, actor=actor, now=now)
        return EmploymentEnd(last_working_day=last_working_day, cleared_start=None, change=change)

    @staticmethod
    def _clear_future_start(profile: SalesAgentProfile, *, actor: User, now: datetime) -> EmploymentChange:
        """Both dates to NULL for somebody who leaves before their first day. No month is locked or re-frozen: the
        start is after today, so at most the current month changes, and that month is always open."""
        self_decided = check_self_decision(profile.user_id, actor)
        old_start, old_end = profile.employment_start_date, profile.employment_end_date
        _stamp_employment(profile, None, None, actor=actor, now=now)
        return EmploymentChange(
            agent_user_id=profile.user_id,
            old_start=old_start,
            old_end=old_end,
            start=None,
            end=None,
            months=[],
            self_decided=self_decided,
        )

    @staticmethod
    def set_unpaid_days(
        agent_user_id: int,
        month: date,
        days: Sequence[Mapping[str, Any]],
        *,
        actor_id: int,
        now: Optional[datetime] = None,
    ) -> List[SalesAgentUnpaidDay]:
        """Replace the agent's unpaid days for `month` (spec §4.10). A date can be unpaid only if it
        would otherwise be worked: any day of the week, Sunday included, but not a holiday (C2,
        I-38). `WorkCalendarService.day_statuses` says whether it would be, so the calendar's own
        precedence names the refusal."""
        actor = db.session.get(User, actor_id)
        with atomic_transaction():
            _agent_profile(agent_user_id)
            self_decided = check_self_decision(agent_user_id, actor)
            period = SalesPayPeriodService.assert_inputs_writable(month)
            entries = month_days(month, days)
            statuses = WorkCalendarService.day_statuses(agent_user_id, month, local_windows.month_end(month))
            for day, _note in entries:
                if statuses[day] == "not_employed":
                    refuse_day(day, "not_employed")
                if statuses[day] in ("non_working", "holiday"):
                    refuse_day(day, "not_working_day")
            # PR10/C8: `WorkCalendarService.unpaid_day_rows` (built on `_unpaid_rows`) is the ONE
            # query on `sales_agent_unpaid_days`; nothing else queries the table directly.
            existing = WorkCalendarService.unpaid_day_rows(agent_user_id, month, local_windows.month_end(month))
            previous = sorted(row.unpaid_date for row in existing)
            for row in existing:
                db.session.delete(row)
            db.session.flush()
            rows = [
                SalesAgentUnpaidDay(
                    agent_user_id=agent_user_id, unpaid_date=day, note=note, created_by_user_id=actor_id
                )
                for day, note in entries
            ]
            db.session.add_all(rows)
            db.session.flush()
            refreeze_if_closed(
                period, [agent_user_id], actor_id=actor_id, now=ensure_utc(now or local_windows.local_now())
            )
        audit_pay_write(
            "unpaid_days_set",
            resource_type="sales_agent",
            resource_id=agent_user_id,
            old_values={
                "month": local_windows.format_month(month),
                "dates": [day.isoformat() for day in previous],
            },
            new_values={
                "month": local_windows.format_month(month),
                "dates": [day.isoformat() for day, _note in entries],
            },
            self_decided=self_decided,
        )
        return rows

    @staticmethod
    def agent_terms(agent_user_id: int, *, now: Optional[datetime] = None) -> Dict[str, Any]:
        """A16, and the answer of A17 and A18: the agent's Pay tab (§5.2).

        `owed_to_date` is the statement service's one outstanding balance, never a sum (I-28);
        `editable_from_month` is the guard's own function, so the month picker and the refusal agree. So are
        `former_until` (the latest employment end) and `terms_latest_month`, both None unless the agent is a former one,
        and `can_add_terms`: whether `add_terms` accepts any month at all (a start date or a former agent, and a month
        from `editable_from_month` up to `terms_latest_month`), so the page works out no rule (rulings 23, 24).
        `start_required` is the first half alone: the page asks for the start date instead of listing terms.
        """
        # Imported here: the statement service imports this module.
        from business_app.services.sales.pay_statement_service import SalesPayStatementService

        now = now or local_windows.local_now()
        profile = _agent_profile(agent_user_id)
        user = db.session.get(User, agent_user_id)
        rows = (
            SalesAgentPayTerms.query.filter_by(agent_user_id=agent_user_id)
            .order_by(SalesAgentPayTerms.effective_month.desc(), SalesAgentPayTerms.id.desc())
            .all()
        )
        in_force = SalesPayTermsService.terms_for(agent_user_id, local_windows.local_month(now))
        limit = _former_agent_limit(user)
        latest_month = _terms_latest_month(agent_user_id, limit, now=now) if limit is not None else None
        editable = SalesPayPeriodService.editable_from_month(now)
        start_required = not _may_have_terms(profile, limit)
        can_add_terms = not start_required and (latest_month is None or latest_month >= editable)

        def term_row(terms: SalesAgentPayTerms) -> Dict[str, Any]:
            return {
                "id": terms.id,
                "effective_month": local_windows.format_month(terms.effective_month),
                "base_salary": terms.base_salary,
                "plan": {"id": terms.plan.id, "name": terms.plan.name},
                "note": terms.note,
                "created_at": terms.created_at,
                "created_by": person_ref(terms.created_by),
            }

        return {
            "agent": {"user_id": user.id, "name": user.full_name, "phone": user.phone, "is_active": profile.is_active},
            "employment": {"start": profile.employment_start_date, "end": profile.employment_end_date},
            "owed_to_date": SalesPayStatementService.owed_to_date(agent_user_id),
            "terms": [term_row(row) for row in rows],
            "term_in_force": term_row(in_force) if in_force is not None else None,
            "plans": [{"id": plan.id, "name": plan.name} for plan in SalesPayPlan.query.order_by(SalesPayPlan.name)],
            "editable_from_month": local_windows.format_month(editable),
            "former_until": limit,
            "terms_latest_month": local_windows.format_month(latest_month) if latest_month is not None else None,
            "can_add_terms": can_add_terms,
            "start_required": start_required,
        }
