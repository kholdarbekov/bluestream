"""The person-level predicates of the unfinished sign-up/address/checkout reminders (spec 2026-12-10 §1.1-§2;
contract C-3): `has_ordered`, `has_address` and `outside_reminder_audience`, each read over every linked account
of the person, and the SQL clauses the candidate queries embed. The per-person checks run the same clause."""

import pytest
from sqlalchemy.orm import aliased

from business_app.models.customer_link import CanonicalCustomer
from business_app.models.tryout import ProductTryout
from business_app.models.user import User
from business_app.services.auth_service import SELF_REGISTERED_SOURCES
from business_app.services.onboarding_service import OnboardingService, same_person_sql
from business_app.services.reorder_reminders.facts import customer_key_sql
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from shared.enums import OrderStatus, TryoutOutcome, TryoutStatus, UserRole, UserType
from tests.integration.reorder_reminder_builders import (
    at,
    home_address,
    link,
    live_order,
    make_customer,
    outlet,
    set_status,
)
from tests.integration.reorder_reminder_builders import store_fixture  # noqa: F401  (the `store` fixture)
from tests.integration.test_tryout_first_order_hook import _tryout, returnable_product  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture
def tryout_on(db, returnable_product):  # noqa: F811
    """A try-out created through the real `TryoutService.create_tryout` for the contact `phone`, then moved to the
    state under test (status, outcome, hand-off, the order that picked it up, the account it converted to)."""
    actor = make_customer(db, first_name="Admin", role=UserRole.ADMIN, user_type=UserType.STAFF)

    def build(phone, *, status, outcome=TryoutOutcome.PENDING, handed_off=False, first_order=None, converted_user=None):
        tryout = db.session.get(ProductTryout, _tryout(db, returnable_product, actor.id, phone))
        tryout.status = status
        tryout.outcome = outcome
        tryout.handoff_completed_at = at(0) if handed_off else None
        tryout.first_order_id = first_order.id if first_order is not None else None
        tryout.converted_user_id = converted_user.id if converted_user is not None else None
        db.session.commit()
        return tryout

    return build


def _sql_ids(db, clause_for, *users):
    """The candidate-SQL shape: the clause embedded over an alias of `users`, as the hourly queries embed it."""
    member = aliased(User)
    rows = db.session.query(member.id).filter(member.id.in_([user.id for user in users]), clause_for(member))
    return {user_id for (user_id,) in rows}


# --- the "any linked account" correlation (owner Q6: index-friendly, pinned to customer_key_sql)


def test_same_person_sql_pairs_exactly_as_customer_key_sql(store):
    """Pinned on SQLite and on Postgres: unlinked, linked and mixed accounts, including the collision the
    key's prefix exists for (a canonical id equal to an unlinked account's user id)."""
    solo_a = make_customer(store, first_name="SoloA")
    solo_b = make_customer(store, first_name="SoloB")
    linked_a = make_customer(store, first_name="LinkA")
    linked_b = make_customer(store, first_name="LinkB")
    clash_a = make_customer(store, first_name="ClashA")
    clash_b = make_customer(store, first_name="ClashB")
    first = link(store, linked_a, linked_b)
    solo = solo_a if solo_a.id != first.id else solo_b
    store.session.add(CanonicalCustomer(id=solo.id, primary_user_id=clash_a.id))
    store.session.flush()
    for account in (clash_a, clash_b):
        account.canonical_customer_id = solo.id
    store.session.commit()
    users = [solo_a, solo_b, linked_a, linked_b, clash_a, clash_b]
    ids = [user.id for user in users]

    def pairs(match):
        member, other = aliased(User), aliased(User)
        rows = store.session.query(member.id, other.id).filter(
            member.id.in_(ids), other.id.in_(ids), match(member, other)
        )
        return set(rows)

    by_key = pairs(lambda member, other: customer_key_sql(other) == customer_key_sql(member))
    assert pairs(lambda member, other: same_person_sql(other, member)) == by_key
    clusters = ({solo_a.id}, {solo_b.id}, {linked_a.id, linked_b.id}, {clash_a.id, clash_b.id})
    assert by_key == {(m, o) for cluster in clusters for m in cluster for o in cluster}


# --- has_ordered (D15, D18, D24)


def test_has_ordered_reads_any_non_cancelled_order_on_any_linked_account(db):
    ali, sibling, stranger = make_customer(db), make_customer(db), make_customer(db)
    link(db, ali, sibling)
    assert OnboardingService.has_ordered(ali.id) is False
    set_status(db, live_order(db, sibling, at(0)), OrderStatus.CANCELLED)
    assert OnboardingService.has_ordered(ali.id) is False
    live_order(db, sibling, at(1))
    assert (OnboardingService.has_ordered(ali.id), OnboardingService.has_ordered(stranger.id)) == (True, False)
    assert _sql_ids(db, OnboardingService.has_ordered_clause, ali, sibling, stranger) == {ali.id, sibling.id}


@pytest.mark.parametrize(
    "status", [OrderStatus.PENDING, OrderStatus.CONFIRMED, OrderStatus.DELIVERED, OrderStatus.RETURNED]
)
def test_every_status_but_cancelled_counts_as_ordered(db, status):
    ali = make_customer(db)
    live_order(db, ali, at(0), status=status)
    assert OnboardingService.has_ordered(ali.id) is True


# --- has_address (D24)


def test_has_address_reads_any_linked_account(db):
    ali, sibling, stranger = make_customer(db), make_customer(db), make_customer(db)
    link(db, ali, sibling)
    assert OnboardingService.has_address(ali.id) is False
    home_address(db, sibling)
    assert (OnboardingService.has_address(ali.id), OnboardingService.has_address(stranger.id)) == (True, False)
    assert _sql_ids(db, OnboardingService.has_address_clause, ali, sibling, stranger) == {ali.id, sibling.id}


# --- outside_reminder_audience (D16 + C1)


def test_self_registered_sources_are_the_d16_allowlist():
    assert SELF_REGISTERED_SOURCES == ("telegram", "web", "email", "phone")


@pytest.mark.parametrize("source", ["telegram", "web", "email", "phone"])
def test_self_registered_people_are_inside(db, source):
    assert OnboardingService.outside_reminder_audience(make_customer(db, registration_source=source).id) is False


@pytest.mark.parametrize("source", ["sales_agent", "admin_created", "admin", "staff_bot", "a_future_source", None])
def test_every_other_source_is_outside(db, source):
    """An allowlist: NULL is not on it."""
    user = make_customer(db, registration_source=source)
    if source is None:  # the column default fills an INSERT's None; an UPDATE leaves the NULL old rows carry
        user.registration_source = None
        db.session.commit()
        assert db.session.query(User.registration_source).filter(User.id == user.id).scalar() is None
    assert OnboardingService.outside_reminder_audience(user.id) is True


def test_a_non_self_linked_account_excludes_the_person(db):
    me = make_customer(db, registration_source="telegram")
    made = make_customer(db, registration_source="sales_agent")
    assert OnboardingService.outside_reminder_audience(me.id) is False
    link(db, me, made)
    assert OnboardingService.outside_reminder_audience(me.id) is True


def test_the_converted_customer_of_a_tryout_is_outside(db, tryout_on):
    ali = make_customer(db)
    tryout_on("+998901110000", status=TryoutStatus.CLOSED, outcome=TryoutOutcome.CONVERTED, converted_user=ali)
    assert OnboardingService.outside_reminder_audience(ali.id) is True


@pytest.mark.parametrize(
    "status, handed_off",
    [
        (TryoutStatus.DRAFT, False),
        (TryoutStatus.SCHEDULED, False),
        (TryoutStatus.ACTIVE, True),
        (TryoutStatus.CLOSED, True),
    ],
)
def test_a_tryout_in_progress_on_the_phone_excludes(db, tryout_on, status, handed_off):
    ali = make_customer(db)
    tryout_on(ali.phone, status=status, handed_off=handed_off)
    assert OnboardingService.outside_reminder_audience(ali.id) is True


@pytest.mark.parametrize("case", ["cancelled", "declined", "picked_up_by_an_order", "another_phone"])
def test_a_finished_or_foreign_tryout_does_not_exclude(db, tryout_on, case):
    ali = make_customer(db)
    if case == "cancelled":
        tryout_on(ali.phone, status=TryoutStatus.CANCELLED)
    elif case == "declined":
        tryout_on(ali.phone, status=TryoutStatus.CLOSED, outcome=TryoutOutcome.DECLINED, handed_off=True)
    elif case == "picked_up_by_an_order":
        order = live_order(db, make_customer(db), at(0))
        tryout_on(ali.phone, status=TryoutStatus.ACTIVE, handed_off=True, first_order=order)
    else:
        tryout_on("+998901119999", status=TryoutStatus.ACTIVE, handed_off=True)
    assert OnboardingService.outside_reminder_audience(ali.id) is False


def test_a_tryout_on_a_linked_accounts_phone_excludes_the_person(db, tryout_on):
    me, sibling = make_customer(db), make_customer(db)
    link(db, me, sibling)
    tryout_on(sibling.phone, status=TryoutStatus.ACTIVE, handed_off=True)
    assert OnboardingService.outside_reminder_audience(me.id) is True


def test_open_tryouts_for_customer_keeps_its_hand_off_rule(db, tryout_on):
    ali = make_customer(db)
    draft = tryout_on(ali.phone, status=TryoutStatus.SCHEDULED, handed_off=False)
    assert TryoutService.open_tryouts_for_customer(ali) == []  # unchanged answer: no hand-off yet
    assert OnboardingService.outside_reminder_audience(ali.id) is True  # but the person is already out (C1)
    draft.handoff_completed_at = at(0)
    db.session.commit()
    assert [t.id for t in TryoutService.open_tryouts_for_customer(ali)] == [draft.id]


@pytest.mark.parametrize("stage", ["prospect", "active", "lost"])
def test_an_outlet_customer_is_outside_also_via_a_linked_account(db, sales_agent_user, stage):
    me, shop = make_customer(db), make_customer(db)
    link(db, me, shop)
    outlet(db, shop, stage=stage, agent=sales_agent_user)
    assert OnboardingService.outside_reminder_audience(me.id) is True


@pytest.mark.parametrize(
    "staff, expected",
    [
        (dict(user_type=UserType.STAFF), False),  # a legacy stored type with no role is a customer (O2)
        (dict(user_type=UserType.STAFF, role=UserRole.ADMIN), True),
        (dict(user_type=UserType.STAFF, role=UserRole.OPERATOR), True),
        (dict(user_type=UserType.STAFF, role=UserRole.CUSTOMER, staff_roles=["delivery_driver"]), True),
        (dict(user_type=UserType.INDIVIDUAL, role=UserRole.ADMIN), True),  # the role alone (O1)
        (dict(user_type=UserType.INDIVIDUAL, role=UserRole.OPERATOR), True),
        (dict(user_type=UserType.INDIVIDUAL, role=UserRole.CUSTOMER, staff_roles=["delivery_driver"]), True),  # 66/67
    ],
    ids=[
        "staff_type", "staff_type_admin", "staff_type_operator", "staff_type_driver",
        "role_admin_alone", "role_operator_alone", "staff_roles_alone",
    ],
)
def test_a_staff_linked_account_excludes_the_person(db, staff, expected):
    """Each signal on its own. The person is excluded exactly when the linked account holds a staff role
    (`StaffService.is_staff`: `role` / `staff_roles`, never the stored type; D13). The one SQL clause the hourly
    candidate queries embed says so too. There is no Python half."""
    me = make_customer(db)
    worker = make_customer(db, **staff)
    assert StaffService.is_staff(worker) is expected
    assert OnboardingService.outside_reminder_audience(me.id) is False
    assert OnboardingService.outside_reminder_audience(worker.id) is expected
    link(db, me, worker)
    assert OnboardingService.outside_reminder_audience(me.id) is expected
    assert _sql_ids(db, OnboardingService.outside_audience_clause, me, worker) == (
        {me.id, worker.id} if expected else set()
    )


def test_the_audience_clause_selects_exactly_the_excluded_people(db, tryout_on, sales_agent_user):
    inside = make_customer(db)
    agent_made = make_customer(db, registration_source="sales_agent")
    on_trial = make_customer(db)
    shop = make_customer(db)
    driver = make_customer(db, staff_roles=["delivery_driver"])
    tryout_on(on_trial.phone, status=TryoutStatus.DRAFT)
    outlet(db, shop, stage="active", agent=sales_agent_user)
    assert _sql_ids(db, OnboardingService.outside_audience_clause, inside, agent_made, on_trial, shop, driver) == {
        agent_made.id,
        on_trial.id,
        shop.id,
        driver.id,
    }


def test_facts_helpers_are_public():
    from business_app.services.reorder_reminders import facts

    assert callable(facts.member_facts) and callable(facts.users_with_live_subscription)
    assert not hasattr(facts, "_member") and not hasattr(facts, "_users_with_live_subscription")
