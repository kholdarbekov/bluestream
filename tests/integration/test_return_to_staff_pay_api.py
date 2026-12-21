"""A paid sales agent comes back (spec 2026-12-16 remove-from-staff §5.9), through the route the Former staff tab posts
to: the pay goes on from the day of the return, the days away are unpaid, and a month that is already approved refuses
the sales agent role.

Everybody here left through the real removal. Pay starts in October 2026 with a base of 3,000,000; every day is a
working day. What a return does besides the pay is test_return_to_staff_api.py.
"""

from datetime import date, timedelta

import pytest

from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_pay import SalesAgentUnpaidDay
from business_app.models.staff_departure import StaffDeparture
from business_app.utils.timezone_utils import ensure_utc
from tests.integration.sales_pay_builders import (
    PAY_API,
    claim_headers,
    close_and_approve,
    frozen_statements,
    local_at,
    move_clock,
    pay_agent,
    pay_audit,
    pay_call,
    pay_route,
    pay_world,
)
from tests.integration.staff_departure_builders import every_row, remove_from_staff, return_to_staff
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  (fixture)
from tests.integration.test_staff_departure_rules import a_second_admin

pytestmark = pytest.mark.integration

START = date(2026, 10, 1)
OCTOBER, NOVEMBER = date(2026, 10, 1), date(2026, 11, 1)


@pytest.fixture
def make_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    def make(**options):
        return pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user, **options)

    return make


@pytest.fixture
def world(make_world):
    return make_world()


def leave(world, agent_id, last_working_day=None):
    """Removed by the office now, the shops to nobody."""
    day = {} if last_working_day is None else {"last_working_day": last_working_day}
    return remove_from_staff(world.client, world.headers, agent_id, outlets_to=None, **day)["departure"]


def come_back(world, agent_id, roles=("sales_agent",), **options):
    return return_to_staff(world.client, world.headers, agent_id, list(roles), **options)


def profile_of(world, agent_id) -> SalesAgentProfile:
    world.db.session.expire_all()
    return SalesAgentProfile.query.filter_by(user_id=agent_id).one()


def dates_of(world, agent_id):
    profile = profile_of(world, agent_id)
    return profile.employment_start_date, profile.employment_end_date


def unpaid_rows(world, agent_id):
    world.db.session.expire_all()
    return SalesAgentUnpaidDay.query.filter_by(agent_user_id=agent_id).order_by(SalesAgentUnpaidDay.unpaid_date).all()


def unpaid_dates(world, agent_id):
    return [row.unpaid_date for row in unpaid_rows(world, agent_id)]


def days(first, last):
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def revisions(agent_id):
    return {month: row.revision for month, row in frozen_statements(agent_id).items()}


def test_days_away_are_unpaid_and_recorded_days_and_holidays_are_kept(
    app, world, db, admin_user, audit_events  # noqa: F811
):
    agent_id, admin_id = world.agent.id, admin_user.id
    colleague = a_second_admin(db, None)
    colleague_id, colleague_headers = colleague.id, claim_headers(app, colleague, "admin")
    move_clock(world, local_at(2026, 10, 10))
    pay_call(
        world.client,
        "PUT",
        f"{PAY_API}/periods/2026-10/agents/{agent_id}/unpaid-days",
        colleague_headers,
        {"days": [{"date": "2026-10-16", "note": "Sick"}]},
    )
    pay_route(world, "PUT", "/periods/2026-10/holidays", {"days": [{"date": "2026-10-17", "note": "City day"}]})
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id, "2026-10-14")
    assert dates_of(world, agent_id) == (START, date(2026, 10, 14))
    audit_events.clear()
    returned_at = move_clock(world, local_at(2026, 10, 20, 9))

    come_back(world, agent_id)

    profile = profile_of(world, agent_id)
    assert (profile.employment_start_date, profile.employment_end_date, profile.is_active) == (START, None, True)
    assert (profile.employment_set_by_user_id, ensure_utc(profile.employment_set_at)) == (admin_id, returned_at)
    assert [(row.unpaid_date, row.note, row.created_by_user_id) for row in unpaid_rows(world, agent_id)] == [
        (date(2026, 10, 15), None, admin_id),
        (date(2026, 10, 16), "Sick", colleague_id),
        (date(2026, 10, 18), None, admin_id),
        (date(2026, 10, 19), None, admin_id),
    ]
    assert pay_audit(audit_events, "employment_set") == [
        (
            "sales_agent",
            str(agent_id),
            {"start": "2026-10-01", "end": "2026-10-14"},
            {
                "start": "2026-10-01",
                "end": None,
                "months": ["2026-10"],
                "unpaid_dates": ["2026-10-15", "2026-10-18", "2026-10-19"],
            },
        )
    ]


def test_coming_back_the_day_they_left_leaves_no_unpaid_day(world):
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 12))
    leave(world, agent_id, "2026-10-14")

    come_back(world, agent_id)

    assert dates_of(world, agent_id) == (START, None)
    assert unpaid_dates(world, agent_id) == []


def test_a_closed_month_is_refrozen_once(world):
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id, "2026-10-14")
    move_clock(world, local_at(2026, 11, 3, 12))
    pay_route(world, "POST", "/periods/2026-10/close")
    assert revisions(agent_id) == {OCTOBER: 1}

    come_back(world, agent_id)

    assert revisions(agent_id) == {OCTOBER: 2}
    assert dates_of(world, agent_id) == (START, None)
    assert unpaid_dates(world, agent_id) == days(date(2026, 10, 15), date(2026, 11, 2))
    october = pay_route(world, "GET", f"/periods/2026-10/agents/{agent_id}")
    assert (october["inputs"]["worked_days"], len(october["inputs"]["unpaid_days"])) == (14, 17)


def test_two_closed_months_are_frozen_once_each(world):
    """November had no statement: they were away all month."""
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id, "2026-10-14")
    move_clock(world, local_at(2026, 12, 3, 12))
    pay_route(world, "POST", "/periods/2026-10/close")
    pay_route(world, "POST", "/periods/2026-11/close")
    assert revisions(agent_id) == {OCTOBER: 1}

    come_back(world, agent_id)

    assert revisions(agent_id) == {OCTOBER: 2, NOVEMBER: 1}


@pytest.mark.parametrize("last_working_day", ["2026-10-14", "2026-10-31"])
def test_an_approved_month_refuses_the_agent_role(world, db, last_working_day):
    """Leaving on the 31st is a change of October too: its shortfall was settled as a leaver's."""
    agent_id, last_day = world.agent.id, date.fromisoformat(last_working_day)
    move_clock(world, local_at(2026, 10, last_day.day, 18))
    leave(world, agent_id, last_working_day)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    before = every_row(db)

    body = come_back(world, agent_id, status=409)

    assert body["error_code"] == "STAFF_RETURN_REFUSED"
    assert {key: body["details"].get(key) for key in ("reason", "months")} == {
        "reason": "pay_month_approved",
        "months": ["2026-10"],
    }
    assert every_row(db) == before
    assert dates_of(world, agent_id) == (START, last_day)
    assert StaffDeparture.query.one().returned_at is None

    user = come_back(world, agent_id, ["operator"])["data"]["user"]

    assert user["staff_roles"] == ["operator"]
    assert dates_of(world, agent_id) == (START, last_day)
    assert profile_of(world, agent_id).is_active is False
    assert unpaid_dates(world, agent_id) == []


def test_an_agent_without_terms_returns_after_an_approved_month(world, db, audit_events):  # noqa: F811
    """No statement of theirs exists, so there is nothing an approved month protects."""
    other_id = world.agent.id
    aziz_id = pay_agent(db, phone="+998901230077", first_name="Aziz").id
    pay_route(world, "PUT", f"/agents/{aziz_id}/employment", {"start": "2026-10-01", "end": None})
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, aziz_id, "2026-10-14")
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    move_clock(world, local_at(2026, 12, 3, 12))
    pay_route(world, "POST", "/periods/2026-11/close")
    assert revisions(other_id) == {OCTOBER: 1, NOVEMBER: 1}
    audit_events.clear()

    come_back(world, aziz_id)

    assert dates_of(world, aziz_id) == (START, None)
    assert unpaid_dates(world, aziz_id) == days(date(2026, 10, 15), date(2026, 12, 2))
    assert pay_route(world, "GET", "/periods/2026-10")["status"] == "approved"
    assert revisions(other_id) == {OCTOBER: 1, NOVEMBER: 1}
    assert revisions(aziz_id) == {}
    ((_type, _id, _old, new),) = pay_audit(audit_events, "employment_set")
    assert (new["end"], new["months"]) == (None, [])


def test_an_agent_whose_start_date_was_cleared_returns_without_pay_dates(make_world, audit_events):  # noqa: F811
    """They left before their first day. The office sets a new start on the Pay tab."""
    world = make_world(employment_start="2026-10-20")
    agent_id = world.agent.id
    move_clock(world, local_at(2026, 10, 14, 18))
    leave(world, agent_id)
    assert dates_of(world, agent_id) == (None, None)
    audit_events.clear()
    move_clock(world, local_at(2026, 10, 25))

    come_back(world, agent_id)

    assert dates_of(world, agent_id) == (None, None)
    assert profile_of(world, agent_id).is_active is True
    assert unpaid_dates(world, agent_id) == []
    assert pay_audit(audit_events, "employment_set") == []
