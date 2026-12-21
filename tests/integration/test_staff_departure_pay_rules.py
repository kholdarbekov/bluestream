"""Pay when a sales agent leaves staff (spec 2026-12-16 §5.6, §5.9, §6.5): the last working day, as a core that leaves the
commit to the removal, and what the Pay tab still accepts for a former agent.

The removal's own route comes with a later task, so the core is called directly, under `forbid_commit`. Everything a
person does on the Pay tab goes through its routes. Pay starts in October 2026 with a base of 3,000,000; every day is a
working day, so October has 31. Six bottles earn 6 x 1,500 = 9,000.
"""

from datetime import date, datetime, timezone

import pytest

from business_app.models.sales import SalesAgentProfile
from business_app.services.sales.pay_terms_service import EmploymentChange, EmploymentEnd, SalesPayTermsService
from business_app.utils.exceptions import ConflictError, ValidationError
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import UserRole
from tests.integration.sales_pay_builders import (
    PAY_API,
    close_and_approve,
    local_at,
    move_clock,
    pay_agent,
    pay_audit,
    pay_route,
    pay_store,
    pay_world,
    refusal,
    water_order,
)
from tests.integration.staff_departure_builders import forbid_commit, make_departure
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401 -- a fixture

pytestmark = pytest.mark.integration

START = date(2026, 10, 1)
LAST_DAY = date(2026, 10, 20)
LEFT_AT = local_at(2026, 10, 20, 18)


@pytest.fixture
def make_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    def make(**options):
        return pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, **options)

    return make


@pytest.fixture
def world(make_world):
    return make_world()


def profile_of(agent) -> SalesAgentProfile:
    return SalesAgentProfile.query.filter_by(user_id=agent.id).populate_existing().one()


def dates_of(agent):
    profile = profile_of(agent)
    return profile.employment_start_date, profile.employment_end_date


def end_employment(world, day, now, agent=None) -> EmploymentEnd:
    """The core as the removal calls it: inside somebody else's transaction, not yet committed."""
    person = agent or world.agent
    with forbid_commit(world.db):
        return SalesPayTermsService.end_employment(person.id, last_working_day=day, actor=world.admin, now=now)


def end_refused(world, day, now, error=ValidationError):
    with pytest.raises(error) as refused:
        end_employment(world, day, now)
    world.db.session.rollback()
    return refused.value.error_code, refused.value.details


def leave(world, agent, *, last_working_day=None, returned_at=None, role=UserRole.CUSTOMER, staff_roles=()):
    """What a removal leaves behind: the departure, the new role and a switched-off profile."""
    make_departure(
        world.db, agent, actor=world.admin, left_at=LEFT_AT, last_working_day=last_working_day, returned_at=returned_at
    )
    agent.role, agent.staff_roles = role, list(staff_roles)
    profile_of(agent).is_active = False
    world.db.session.commit()


def leave_on_the_last_day(world, **options):
    """The paid agent leaves on 20 October, with that day as the end of the pay."""
    end_employment(world, LAST_DAY, move_clock(world, LEFT_AT))
    leave(world, world.agent, last_working_day=LAST_DAY, **options)


def agent_without_pay(world):
    """A second agent with neither an employment start nor pay terms, and their own shop."""
    agent = pay_agent(world.db, phone="+998901230077", first_name="Aziz")
    return agent, pay_store(world.db, agent, name="Chorsu market", onboarded=local_at(2026, 10, 1, 9))


def statement(world, agent, month="2026-10") -> dict:
    return pay_route(world, "GET", f"/periods/{month}/agents/{agent.id}")


def base_and_commission(world, agent, month="2026-10"):
    summary = statement(world, agent, month)["summary"]
    return summary["base_amount"], summary["commission"]["gross"]


def pay_tab(world, agent) -> dict:
    return pay_route(world, "GET", f"/agents/{agent.id}/terms")


def former_keys(world, agent):
    tab = pay_tab(world, agent)
    return tab["former_until"], tab["terms_latest_month"]


def put_employment(world, agent, start, end) -> dict:
    return pay_route(world, "PUT", f"/agents/{agent.id}/employment", {"start": start, "end": end})


def employment_refused(world, agent, start, end) -> dict:
    return refusal(
        world.client,
        "PUT",
        f"{PAY_API}/agents/{agent.id}/employment",
        world.headers,
        {"start": start, "end": end},
        status=400,
        code="SALES_PAY_DATE_INVALID",
    )


def terms_body(world, month, base="3000000") -> dict:
    return {"effective_month": month, "base_salary": base, "plan_id": world.plan["id"]}


def post_terms(world, agent, month, **options) -> dict:
    return pay_route(world, "POST", f"/agents/{agent.id}/terms", terms_body(world, month, **options), status=201)


def terms_refused(world, agent, month) -> dict:
    return refusal(
        world.client,
        "POST",
        f"{PAY_API}/agents/{agent.id}/terms",
        world.headers,
        terms_body(world, month),
        status=400,
        code="SALES_PAY_TERMS_INVALID",
    )


def close_blocked(world, month) -> dict:
    return refusal(
        world.client,
        "POST",
        f"{PAY_API}/periods/{month}/close",
        world.headers,
        status=409,
        code="SALES_PAY_TERMS_MISSING",
    )


def unconfigured(world, month) -> list:
    """The agents without pay terms the month page lists, the same answer the close gives."""
    return [row["agent_user_id"] for row in pay_route(world, "GET", f"/periods/{month}")["unconfigured_agents"]]


def former_end(latest) -> dict:
    return {"field": "end", "reason": "former_staff", "latest": latest, "validation_errors": []}


def former_month(latest) -> dict:
    return {"field": "effective_month", "reason": "former_staff", "latest_month": latest, "validation_errors": []}


# ---- the last working day -----------------------------------------------------------------------------------------


def test_the_month_of_leaving_is_pro_rated_and_the_next_has_no_statement(world, audit_events):  # noqa: F811
    """20 worked days of 31: 3,000,000 x 20 / 31 = 1,935,483.87, so 1,935,484."""
    now = move_clock(world, LEFT_AT)
    ended = end_employment(world, LAST_DAY, now)
    world.db.session.commit()
    expected = EmploymentChange(
        agent_user_id=world.agent.id,
        old_start=START,
        old_end=None,
        start=START,
        end=LAST_DAY,
        months=[START],
        self_decided=False,
    )
    assert ended == EmploymentEnd(last_working_day=LAST_DAY, cleared_start=None, change=expected)
    profile = profile_of(world.agent)
    assert (profile.employment_set_by_user_id, ensure_utc(profile.employment_set_at)) == (world.admin.id, now)

    audit_events.clear()
    SalesPayTermsService.audit_employment_change(ended.change)
    assert pay_audit(audit_events, "employment_set") == [
        (
            "sales_agent",
            str(world.agent.id),
            {"start": "2026-10-01", "end": None},
            {"start": "2026-10-01", "end": "2026-10-20", "months": ["2026-10"]},
        )
    ]

    leave(world, world.agent, last_working_day=LAST_DAY)
    move_clock(world, local_at(2026, 11, 2))
    pay_route(world, "POST", "/periods/2026-10/close")
    october = statement(world, world.agent)
    assert (october["summary"]["base_amount"], october["inputs"]["worked_days"]) == (1935484.0, 20)
    november = pay_route(world, "GET", "/periods/2026-11")
    assert (november["agents"], november["unconfigured_agents"]) == ([], [])


def test_the_earliest_day_is_the_first_one_accepted(world):
    """October is approved. Its last day is refused: an end there turns October's carry into a debt."""
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    now = move_clock(world, local_at(2026, 11, 15))

    exit_ = SalesPayTermsService.employment_exit(world.agent.id, now=now)
    assert (exit_.needed, exit_.default, exit_.earliest, exit_.kept, exit_.clears_start) == (
        True,
        date(2026, 11, 15),
        date(2026, 11, 1),
        None,
        None,
    )
    assert end_refused(world, date(2026, 10, 31), now, ConflictError) == (
        "SALES_PAY_MONTH_LOCKED",
        {"months": ["2026-10"], "earliest": "2026-11-01"},
    )
    assert dates_of(world.agent) == (START, None)

    assert end_employment(world, date(2026, 11, 1), now).last_working_day == date(2026, 11, 1)
    world.db.session.commit()
    assert dates_of(world.agent) == (START, date(2026, 11, 1))


def test_today_is_the_tashkent_day(world):
    """20:30 UTC on the 20th is 01:30 on the 21st in Tashkent."""
    now = datetime(2026, 10, 20, 20, 30, tzinfo=timezone.utc)
    move_clock(world, now)

    assert SalesPayTermsService.employment_exit(world.agent.id, now=now).default == date(2026, 10, 21)
    assert SalesPayTermsService.employment_exit(world.agent.id).default == date(2026, 10, 21)
    assert end_refused(world, date(2026, 10, 22), now) == (
        "SALES_PAY_DATE_INVALID",
        {"field": "last_working_day", "date": "2026-10-22", "reason": "in_future"},
    )
    assert end_employment(world, date(2026, 10, 21), now).last_working_day == date(2026, 10, 21)


def test_a_needed_day_must_be_sent_and_be_on_or_after_the_start(world):
    now = move_clock(world, LEFT_AT)
    assert end_refused(world, None, now) == (
        "SALES_PAY_DATE_INVALID",
        {"field": "last_working_day", "date": None, "reason": "required"},
    )
    assert end_refused(world, date(2026, 9, 30), now) == (
        "SALES_PAY_DATE_INVALID",
        {"field": "last_working_day", "date": "2026-09-30", "reason": "before_start"},
    )
    assert end_employment(world, START, now).last_working_day == START


def test_a_closed_month_is_refrozen_in_the_callers_transaction(world):
    water_order(world, 6, date(2026, 10, 5))
    now = move_clock(world, local_at(2026, 11, 2))
    pay_route(world, "POST", "/periods/2026-10/close")

    end_employment(world, date(2026, 10, 31), now)
    assert statement(world, world.agent)["revision"] == 2
    world.db.session.rollback()
    assert statement(world, world.agent)["revision"] == 1
    assert dates_of(world.agent) == (START, None)


def test_a_future_start_is_cleared_and_pays_nothing(make_world):
    """They never worked a day, so no base; the order they brought in still earns its commission."""
    world = make_world(employment_start="2026-10-25")
    water_order(world, 6, date(2026, 10, 5))
    now = move_clock(world, local_at(2026, 10, 10))

    exit_ = SalesPayTermsService.employment_exit(world.agent.id, now=now)
    assert (exit_.needed, exit_.default, exit_.earliest, exit_.kept, exit_.clears_start) == (
        False,
        None,
        None,
        None,
        date(2026, 10, 25),
    )
    assert end_refused(world, date(2026, 10, 10), now)[1]["reason"] == "not_needed"

    ended = end_employment(world, None, now)
    world.db.session.commit()
    assert (ended.last_working_day, ended.cleared_start) == (None, date(2026, 10, 25))
    assert (ended.change.old_start, ended.change.start, ended.change.end, ended.change.months) == (
        date(2026, 10, 25),
        None,
        None,
        [],
    )
    profile = profile_of(world.agent)
    assert (profile.employment_start_date, profile.employment_end_date) == (None, None)
    assert (profile.employment_set_by_user_id, ensure_utc(profile.employment_set_at)) == (world.admin.id, now)

    move_clock(world, local_at(2026, 11, 2))
    pay_route(world, "POST", "/periods/2026-10/close")
    assert base_and_commission(world, world.agent) == (0.0, 9000.0)
    assert statement(world, world.agent)["inputs"]["worked_days"] == 0


def test_an_employment_that_has_ended_is_kept(make_world):
    world = make_world(employment_end="2026-10-12")
    set_at = profile_of(world.agent).employment_set_at
    kept = EmploymentEnd(last_working_day=date(2026, 10, 12), cleared_start=None, change=None)
    now = move_clock(world, LEFT_AT)

    exit_ = SalesPayTermsService.employment_exit(world.agent.id, now=now)
    assert (exit_.needed, exit_.default, exit_.earliest, exit_.kept, exit_.clears_start) == (
        False,
        None,
        None,
        date(2026, 10, 12),
        None,
    )
    assert end_employment(world, None, now) == kept
    assert end_employment(world, date(2026, 10, 12), now) == kept
    assert end_refused(world, date(2026, 10, 13), now) == (
        "SALES_PAY_DATE_INVALID",
        {"field": "last_working_day", "date": "2026-10-13", "reason": "not_needed"},
    )
    assert dates_of(world.agent) == (START, date(2026, 10, 12))
    assert profile_of(world.agent).employment_set_at == set_at


def test_a_person_without_pay_dates_needs_no_day(world):
    """The removal asks for everyone: a driver with no agent profile, and an agent whose start was never set."""
    agent, _store = agent_without_pay(world)
    now = move_clock(world, LEFT_AT)

    for person in (world.admin, agent):
        exit_ = SalesPayTermsService.employment_exit(person.id, now=now)
        assert (exit_.needed, exit_.default, exit_.earliest, exit_.kept, exit_.clears_start) == (
            False,
            None,
            None,
            None,
            None,
        )
        assert end_employment(world, None, now, person) == EmploymentEnd(
            last_working_day=None, cleared_start=None, change=None
        )


# ---- the first start date, and one after a cleared one ------------------------------------------------------------


def test_a_first_start_date_is_accepted_after_an_approved_month(world):
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    agent, _store = agent_without_pay(world)

    answer = put_employment(world, agent, "2026-11-10", None)
    assert answer["employment"] == {"start": "2026-11-10", "end": None}


def test_a_cleared_start_can_be_set_again_but_not_inside_an_approved_month(make_world):
    """With pay terms, a month with no employed day is not affected; one with a day still is."""
    world = make_world(employment_start="2026-10-25")
    end_employment(world, None, move_clock(world, local_at(2026, 10, 10)))
    world.db.session.commit()
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))

    details = refusal(
        world.client,
        "PUT",
        f"{PAY_API}/agents/{world.agent.id}/employment",
        world.headers,
        {"start": "2026-10-31", "end": None},
        status=409,
        code="SALES_PAY_MONTH_LOCKED",
    )
    assert details == {"months": ["2026-10"]}
    assert put_employment(world, world.agent, "2026-11-10", None)["employment"]["start"] == "2026-11-10"


# ---- the Pay tab of a former agent --------------------------------------------------------------------------------


def test_a_former_agents_end_date_can_only_move_earlier_than_the_last_day(world):
    leave_on_the_last_day(world)
    agent = world.agent

    assert employment_refused(world, agent, "2026-10-01", None) == former_end("2026-10-20")
    assert employment_refused(world, agent, "2026-10-01", "2026-10-21") == former_end("2026-10-20")
    assert dates_of(agent) == (START, LAST_DAY)
    assert put_employment(world, agent, "2026-10-01", "2026-10-18")["employment"]["end"] == "2026-10-18"
    assert put_employment(world, agent, "2026-10-01", "2026-10-20")["employment"]["end"] == "2026-10-20"


def test_someone_back_as_an_operator_is_still_a_former_agent(world):
    agent = world.agent
    assert former_keys(world, agent) == (None, None)
    leave_on_the_last_day(world, returned_at=local_at(2026, 10, 22), role=UserRole.OPERATOR, staff_roles=["operator"])
    move_clock(world, local_at(2026, 10, 23))

    assert employment_refused(world, agent, "2026-10-01", None) == former_end("2026-10-20")
    assert terms_refused(world, agent, "2026-11") == former_month("2026-10")
    assert former_keys(world, agent) == ("2026-10-20", "2026-10")

    agent.staff_roles = ["operator", "sales_agent"]
    world.db.session.commit()
    assert former_keys(world, agent) == (None, None)
    assert put_employment(world, agent, "2026-10-01", None)["employment"]["end"] is None


def test_the_latest_departure_gives_the_limit(world):
    """Left twice: the first departure's later day does not count."""
    agent = world.agent
    make_departure(
        world.db,
        agent,
        actor=world.admin,
        left_at=local_at(2026, 10, 2),
        last_working_day=date(2026, 10, 25),
        returned_at=local_at(2026, 10, 3),
    )
    leave_on_the_last_day(world)
    assert former_keys(world, agent) == ("2026-10-20", "2026-10")


def test_a_former_agents_terms_stop_at_the_month_of_leaving(world):
    leave_on_the_last_day(world)

    assert terms_refused(world, world.agent, "2026-11") == former_month("2026-10")
    added = post_terms(world, world.agent, "2026-10")
    assert (added["terms_latest_month"], pay_tab(world, world.agent)["terms_latest_month"]) == ("2026-10", "2026-10")


def test_a_month_with_a_former_agent_without_terms_can_still_be_closed(world):
    """No start date and no terms, ever, but an order in October: the close names them instead of dropping their
    commission, and goes through once their October terms are entered."""
    agent, store = agent_without_pay(world)
    water_order(world, 6, date(2026, 10, 5), agent=agent, store=store)
    leave(world, agent)
    move_clock(world, local_at(2026, 11, 2))

    assert close_blocked(world, "2026-10") == {"agents": [agent.id]}
    assert unconfigured(world, "2026-10") == [agent.id]
    assert former_keys(world, agent) == ("2026-10-20", "2026-10")
    post_terms(world, agent, "2026-10")
    pay_route(world, "POST", "/periods/2026-10/close")
    assert base_and_commission(world, agent) == (0.0, 9000.0)


def test_a_former_agent_without_terms_and_without_an_order_does_not_block_the_close(world):
    agent, _store = agent_without_pay(world)
    leave(world, agent)
    move_clock(world, local_at(2026, 11, 2))

    assert unconfigured(world, "2026-10") == []
    assert pay_route(world, "POST", "/periods/2026-10/close")["status"] == "closed"


def test_an_order_earned_in_another_month_does_not_block_this_one(world):
    """Delivered on 5 October and paid on 3 November: it is earned in November, so only November waits for terms."""
    agent, store = agent_without_pay(world)
    order = water_order(world, 6, date(2026, 10, 5), paid=False, agent=agent, store=store)
    leave(world, agent)
    move_clock(world, local_at(2026, 11, 2))
    assert unconfigured(world, "2026-10") == []

    order.is_paid, order.paid_at = True, local_at(2026, 11, 3, 10)
    world.db.session.commit()
    move_clock(world, local_at(2026, 11, 4))
    assert (unconfigured(world, "2026-10"), unconfigured(world, "2026-11")) == ([], [agent.id])
    close_and_approve(world, "2026-10")
    move_clock(world, local_at(2026, 12, 2))
    assert close_blocked(world, "2026-11") == {"agents": [agent.id]}


def test_a_late_order_after_the_month_was_approved_blocks_the_next_close_until_its_terms_are_entered(world):
    """October is final, so the terms the November order needs start in November, the first month that can change."""
    agent, store = agent_without_pay(world)
    leave(world, agent)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    water_order(world, 6, date(2026, 11, 10), agent=agent, store=store)
    move_clock(world, local_at(2026, 12, 2))

    assert close_blocked(world, "2026-11") == {"agents": [agent.id]}
    assert former_keys(world, agent) == ("2026-10-20", "2026-11")
    assert terms_refused(world, agent, "2026-12") == former_month("2026-11")
    post_terms(world, agent, "2026-11")
    pay_route(world, "POST", "/periods/2026-11/close")
    assert base_and_commission(world, agent, "2026-11") == (0.0, 9000.0)


def test_the_pay_tab_publishes_whether_new_terms_can_be_added(world):
    """C18: `can_add_terms` is the write path's own answer (rulings 23 and 24), so the page works out none."""
    agent, _store = agent_without_pay(world)
    assert (pay_tab(world, agent)["can_add_terms"], pay_tab(world, agent)["start_required"]) == (False, True)
    leave_on_the_last_day(world)
    leave(world, agent)
    assert (pay_tab(world, world.agent)["can_add_terms"], pay_tab(world, agent)["can_add_terms"]) == (True, True)
    assert pay_tab(world, agent)["start_required"] is False  # a former agent gets terms without a start date

    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    # Terms that started earlier and are still in force keep the limit at October, which is final now.
    assert pay_tab(world, world.agent)["can_add_terms"] is False
    assert terms_refused(world, world.agent, "2026-11") == former_month("2026-10")
    # Nothing in force for November: their late terms start there, and an entry there can still be corrected.
    assert pay_tab(world, agent)["can_add_terms"] is True
    post_terms(world, agent, "2026-11", base="5000000")
    assert pay_tab(world, agent)["can_add_terms"] is True


def test_a_late_entry_can_be_corrected_while_its_month_is_open(world):
    """A wrong base in the November entry is replaced by a second one. Terms that started earlier and are still in
    force keep the limit at the month of leaving."""
    agent, _store = agent_without_pay(world)
    leave_on_the_last_day(world)
    leave(world, agent)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    assert former_keys(world, world.agent) == ("2026-10-20", "2026-10")
    assert terms_refused(world, world.agent, "2026-11") == former_month("2026-10")

    wrong = post_terms(world, agent, "2026-11", base="5000000")
    assert wrong["terms_latest_month"] == "2026-11"
    assert terms_refused(world, agent, "2026-12") == former_month("2026-11")
    corrected = post_terms(world, agent, "2026-11")
    assert corrected["term_in_force"]["base_salary"] == 3000000.0
    assert (corrected["terms_latest_month"], former_keys(world, agent)) == ("2026-11", ("2026-10-20", "2026-11"))
