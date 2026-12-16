"""Staff are left out of every reminder audience by ROLE (spec 2026-12-15 §6.7 row 6, D13 "reminders no").

Onboarding reminders ask the one audience clause (`OnboardingService.outside_audience_clause`, staff inside it as
`StaffService.staff_member_clause`). Reorder reminders and price notices ask the one recipient rule
(`CustomerLinkService.notification_recipient`), which reads `member_facts(...).is_staff` = `StaffService.is_staff`.
Staff-ness is `role` / `staff_roles`, never the stored user type (O1, O2)."""

import pytest

from business_app.models.user import User
from business_app.services.onboarding_reminders.eligibility import Allow, Never
from business_app.services.onboarding_reminders.eligibility import evaluate as onboarding_evaluate
from business_app.services.onboarding_reminders.recipients import recipient_for
from business_app.services.onboarding_service import OnboardingService
from business_app.services.reorder_reminders.eligibility import evaluate as reorder_evaluate
from business_app.services.reorder_reminders.facts import load_customer_for_user
from business_app.services.staff_service import StaffService
from shared.enums import UserRole, UserType
from tests.integration.nudge_builders import NOW
from tests.integration.reorder_reminder_builders import (  # noqa: F401 - `sends_fixture`, `store_fixture` are fixtures
    WEEKLY,
    customer_with_deliveries,
    daily_engine,
    day,
    lapses,
    link,
    make_customer,
    only_lapse,
    run_engine,
    sends_fixture,
    store_fixture,
)
from tests.integration.test_onboarding_audience import _sql_ids
from tests.integration.test_onboarding_eligibility import _person, _save
from tests.integration.test_role_change_ends_sessions import BULK_ACTIONS, assign_role
from tests.unit.test_staff_member_parity import sql_null_staff_roles

pytestmark = pytest.mark.integration

EPISODES = "/api/v1/admin/reorder-reminders/episodes"
DRIVER_AT_HOME = dict(staff_roles=["delivery_driver"])  # dev 66/67: individual, customer role, never promoted (D13)


def _audience_candidates(db, *users):
    """The ids the hourly candidate queries keep: `~outside_audience_clause(User)` (`onboarding_reminders/engine.py`)."""
    rows = db.session.query(User.id).filter(
        User.id.in_([user.id for user in users]), ~OnboardingService.outside_audience_clause(User)
    )
    return {user_id for (user_id,) in rows}


# --- onboarding (unfinished sign-up, address, checkout)


@pytest.mark.parametrize("who", ["own", "sibling"])
@pytest.mark.parametrize("kind", ["registration_closed", "address", "cart"])
def test_a_staff_roles_customer_is_never_sent_an_onboarding_reminder(db, kind, who):
    user, sibling, row = _person(db, kind)
    assert onboarding_evaluate(user, kind, NOW, nudge=row) == Allow()
    _save(db, user if who == "own" else sibling, **DRIVER_AT_HOME)

    assert onboarding_evaluate(user, kind, NOW, nudge=row) == Never("excluded")
    assert _audience_candidates(db, user, sibling) == set()


def test_a_role_only_admin_linked_account_excludes_the_person(app, db, admin_claim_headers):
    """Review Focus 4 (O1): the bulk door writes `users.role` only. The type stays individual, and `staff_roles`
    stays as it was (here SQL NULL). The person is out of every reminder audience, and their customer account is
    the one addressed."""
    me, worker = make_customer(db, telegram=True), make_customer(db, telegram=True)
    sql_null_staff_roles(db, worker)
    link(db, me, worker)
    assert OnboardingService.outside_reminder_audience(me.id) is False

    response = app.test_client().post(BULK_ACTIONS, headers=admin_claim_headers, json=assign_role(worker.id, "admin"))

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["data"]["results"]["success_count"] == 1
    db.session.expire_all()
    assert (worker.role, worker.user_type) == (UserRole.ADMIN, UserType.INDIVIDUAL)
    assert StaffService.is_staff(worker) is True
    assert OnboardingService.outside_reminder_audience(me.id) is True
    assert _sql_ids(db, OnboardingService.outside_audience_clause, me, worker) == {me.id, worker.id}
    assert recipient_for(me).user_id == recipient_for(worker).user_id == me.id


def test_the_one_audience_clause_reads_roles_and_a_sql_null_alike_on_both_databases(store):
    """SQLite and Postgres: the JSON-text match and a SQL NULL `staff_roles` inside the `EXISTS`."""
    plain = make_customer(store)
    null_roles = make_customer(store)
    sql_null_staff_roles(store, null_roles)
    legacy_no_role = make_customer(store, user_type=UserType.STAFF)  # O2: a customer now
    driver_at_home = make_customer(store, **DRIVER_AT_HOME)
    role_only_admin = make_customer(store, role=UserRole.ADMIN)
    sql_null_staff_roles(store, role_only_admin)
    people = (plain, null_roles, legacy_no_role, driver_at_home, role_only_admin)

    assert _sql_ids(store, OnboardingService.outside_audience_clause, *people) == {driver_at_home.id, role_only_admin.id}
    assert {p.id for p in people if OnboardingService.outside_reminder_audience(p.id)} == {
        driver_at_home.id,
        role_only_admin.id,
    }


# --- reorder reminders


def test_a_staff_roles_customer_lapse_never_opens_and_is_out_of_scope_as_staff(db, sends):
    ali, orders = customer_with_deliveries(db, WEEKLY, telegram=True, **DRIVER_AT_HOME)
    engine = daily_engine(11)
    customer = load_customer_for_user(ali.id, today=day(11))
    assert [member.is_staff for member in customer.members] == [True]

    evaluation = reorder_evaluate(customer, today=day(11), cfg=engine.cfg)

    assert (evaluation.in_scope, evaluation.recipient, evaluation.out_of_scope_reason) == (False, None, "staff")
    assert engine.run().opened == 0
    assert (lapses(orders[-1]), sends) == ([], [])


def test_a_staff_roles_customer_lapse_is_parked_as_no_recipient(app, db, sends, admin_claim_headers):
    """A lapse opened while the person was a customer. The person then holds a driver role the way dev 66/67 do:
    the `staff_roles` list only, with type and role untouched. The next run parks the lapse. The out-of-scope reason
    is `staff`, which the engine stores as the suspend reason `no_recipient` (§10 CK). The Lapsed-customers page lists
    it under Paused, and no further reminder is sent."""
    ali, orders = customer_with_deliveries(db, WEEKLY, telegram=True)
    run_engine(11)
    row = only_lapse(orders[-1])
    assert (row.status, sends) == ("open", [(row.id, 1)])
    ali.staff_roles = ["delivery_driver"]
    db.session.commit()

    summary = run_engine(12)

    row = only_lapse(orders[-1])
    assert (row.status, row.suspended_reason, row.user_id, summary.suspended) == (
        "suspended", "no_recipient", ali.id, 1,
    )
    assert sends == [(row.id, 1)]
    response = app.test_client().get(EPISODES, query_string={"tab": "paused"}, headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    items = response.get_json()["data"]["items"]
    assert [(item["episode_id"], item["suspended_reason"]) for item in items] == [(row.id, "no_recipient")]


# --- a SQL NULL is a customer everywhere


def test_a_customer_with_null_staff_roles_is_still_reminded(db, sends):
    user, sibling, row = _person(db, "address")
    for account in (user, sibling):
        sql_null_staff_roles(db, account)
    assert StaffService.is_staff(user) is False
    assert onboarding_evaluate(user, "address", NOW, nudge=row) == Allow()
    assert _audience_candidates(db, user, sibling) == {user.id, sibling.id}

    ali, orders = customer_with_deliveries(db, WEEKLY, telegram=True)
    sql_null_staff_roles(db, ali)
    assert run_engine(11).opened == 1
    assert only_lapse(orders[-1]).user_id == ali.id
