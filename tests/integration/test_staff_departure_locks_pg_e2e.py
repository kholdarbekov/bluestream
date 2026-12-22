"""REAL POSTGRES: the locks of a removal from staff (spec 2026-12-16 §6.3, `staff_departure/locks.py`).

The removal takes every row it will write without waiting: a row somebody else holds makes it give way at once
(`DepartureBusy`), so it can never be part of a deadlock (`no_new_deadlocks`). Each row of `HELD` is held from a second
connection in the weakest strength that conflicts with the removal's own, so a lock taken in a weaker mode than the one
decided fails here too.
"""

import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from business_app.models.bottle import DriverBottleTransfer
from business_app.models.delivery import DeliveryPerson
from business_app.models.payment import DriverCashSession
from business_app.models.reorder_reminder import ReorderReminderSetting
from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_pay import SalesPayPeriod
from business_app.models.tryout import ProductTryout, TrialContact, TryoutTask
from business_app.models.user import User, UserSession
from business_app.services.cash_collection_service import CashCollectionService
from business_app.services.staff_departure import locks
from business_app.services.staff_departure.holdings import StaffHoldings
from business_app.services.staff_departure.locks import DepartureBusy, is_busy, lock_for_departure
from business_app.utils.exceptions import ConflictError, NotFoundError
from shared.enums import (
    DriverBottleTransferStatus,
    DriverCashSessionStatus,
    TryoutStatus,
    TryoutTaskStatus,
    TryoutTaskType,
    UserRole,
    UserType,
)
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.eta_plan_builders import store_route
from tests.integration.pg_race_harness import make_user
from tests.integration.reorder_reminder_builders import at, delivered_order, link, make_customer, make_episode
from tests.integration.sales_pay_builders import make_outlet, make_visit, staff_agent, utc_at
from tests.integration.trip_unit_builders import (
    bind,
    delivery_for,
    member,
    nineteen,
    order_with_lines,
    trip,
    trip_category,
    trip_customer,
    trip_driver,
)

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.usefixtures("no_new_deadlocks")]

SIGNED_UP_AT = utc_at(2026, 9, 1, 9)

# Every phone typed in this file is +99899...: the builders number their people +99893, 94, 95 and 97 from counters that
# run on for a whole worker, so a number typed in one of those ranges is sooner or later already taken.

# What the removal takes FOR UPDATE conflicts with KEY SHARE already; what it takes FOR NO KEY UPDATE does not, and the
# weakest that conflicts is SHARE.
WHERE_IT_TAKES_UPDATE = "FOR KEY SHARE"
WHERE_IT_TAKES_NO_KEY_UPDATE = "FOR SHARE"

# A row of `everything_at_once`: how the second connection holds it.
HELD = {
    "visit": WHERE_IT_TAKES_UPDATE,
    "visit_outlet": WHERE_IT_TAKES_UPDATE,
    "outlet": WHERE_IT_TAKES_UPDATE,
    "visit_order": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "tryout": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "delivery": WHERE_IT_TAKES_UPDATE,
    "order": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "trip_binding": WHERE_IT_TAKES_UPDATE,
    "product": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "delivery_person": WHERE_IT_TAKES_UPDATE,
    "user": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "agent_profile": WHERE_IT_TAKES_UPDATE,
    "pay_period": WHERE_IT_TAKES_UPDATE,
    "bottle_transfer": WHERE_IT_TAKES_UPDATE,
    "own_trip": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "colleagues_trip": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "membership": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "route": WHERE_IT_TAKES_UPDATE,
    "cash_session": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "reminder_setting": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "reminder_episode": WHERE_IT_TAKES_NO_KEY_UPDATE,
    "login": WHERE_IT_TAKES_NO_KEY_UPDATE,
}


def add(db, entry):
    db.session.add(entry)
    db.session.commit()
    return entry


def everything_at_once(db):
    """Aziz, a driver and a sales agent, holding one row of every kind the removal locks. The own trip beside the ride
    on a colleague's is not a state the app leaves; it puts both rows under one test. Returns his id, and
    `(table, column, value)` of each row."""
    aziz = trip_driver(db, "Aziz", telegram_id="930000101")
    aziz.staff_roles = ["delivery_driver", "sales_agent"]
    profile = add(
        db,
        SalesAgentProfile(
            user_id=aziz.id,
            districts=["chilanzar"],
            employment_start_date=date(2026, 10, 12),
            employment_set_by_user_id=aziz.id,
            employment_set_at=datetime.now(UTC),
        ),
    )
    before_him, his_first = (
        add(db, SalesPayPeriod(month_start=month, status="open", is_shadow=False, holidays=[]))
        for month in (date(2026, 9, 1), date(2026, 10, 1))
    )

    bobur = trip_driver(db, "Bobur", telegram_id="930000102")
    colleagues_trip, own_trip = trip(db, bobur, bottles=20), trip(db, aziz)
    water = nineteen(db, trip_category(db))
    order = order_with_lines(db, trip_customer(db), [(water, 2)])
    stop = delivery_for(db, order, aziz)
    transfer = DriverBottleTransfer(
        sender_session_id=colleagues_trip.id,
        sender_driver_id=bobur.id,
        receiver_driver_id=aziz.id,
        declared_quantity=3,
        status=DriverBottleTransferStatus.PENDING,
    )
    cash = DriverCashSession(session_id="LOCKS-0001", driver_user_id=aziz.id, status=DriverCashSessionStatus.OPEN)

    contact = add(db, TrialContact(first_name="Olim", phone="+998901112288"))
    tryout = add(db, ProductTryout(trial_contact_id=contact.id, status=TryoutStatus.SCHEDULED))
    task = TryoutTask(
        tryout_id=tryout.id,
        task_type=TryoutTaskType.HANDOFF,
        status=TryoutTaskStatus.ASSIGNED,
        assigned_driver_user_id=aziz.id,
    )

    other_agent = staff_agent(db, phone="+998990000103", first_name="Davron")
    # The visit is at a colleague's shop, so its outlet is held for the visit alone.
    visited = make_outlet(db, onboarded_by=other_agent, created_at=SIGNED_UP_AT, assigned_agent=other_agent)
    shop = make_outlet(db, onboarded_by=aziz, created_at=SIGNED_UP_AT)
    visit = make_visit(
        db,
        outlet_id=visited.id,
        agent_user_id=aziz.id,
        started_at=datetime.now(UTC),
        status="in_progress",
        outcome=None,
        no_order_reason=None,
    )
    visit_order = order_with_lines(db, trip_customer(db), [(water, 1)])
    visit_order.visit_id = visit.id

    # His own customer life: his setting, and an open lapse of the account linked to his.
    second_phone = make_customer(db)
    link(db, aziz, second_phone)
    setting = ReorderReminderSetting(
        user_id=aziz.id, enabled=True, changed_by_kind="customer", changed_via="web_settings", changed_at=at(1)
    )
    episode = make_episode(db, second_phone, anchor=delivered_order(db, second_phone, at(0)))

    # An open login of his, which ending his logins writes (E20).
    login = UserSession(
        user_id=aziz.id, session_token="locks-login-1", expires_at=datetime.now(UTC) + timedelta(hours=1)
    )

    for entry in (transfer, cash, task, setting, login):
        add(db, entry)
    rows = {
        "visit": ("visits", "id", visit.id),
        "visit_outlet": ("outlets", "id", visited.id),
        "outlet": ("outlets", "id", shop.id),
        "visit_order": ("orders", "id", visit_order.id),
        "tryout": ("product_tryouts", "id", tryout.id),
        "delivery": ("deliveries", "id", stop.id),
        "order": ("orders", "id", order.id),
        "trip_binding": ("driver_bottle_session_orders", "id", bind(db, colleagues_trip, order, aziz).id),
        "product": ("products", "id", make_accessory(db).id),
        "delivery_person": ("delivery_persons", "user_id", aziz.id),
        "user": ("users", "id", aziz.id),
        "agent_profile": ("sales_agent_profiles", "id", profile.id),
        "pay_period": ("sales_pay_periods", "id", his_first.id),
        "bottle_transfer": ("driver_bottle_transfers", "id", transfer.id),
        "own_trip": ("driver_bottle_sessions", "id", own_trip.id),
        "colleagues_trip": ("driver_bottle_sessions", "id", colleagues_trip.id),
        "membership": ("driver_session_memberships", "id", member(db, colleagues_trip, aziz).id),
        "route": ("delivery_routes", "id", store_route(db, aziz, [stop.id], datetime.now(UTC)).id),
        "cash_session": ("driver_cash_sessions", "id", cash.id),
        "reminder_setting": ("reorder_reminder_settings", "user_id", aziz.id),
        "reminder_episode": ("reorder_reminder_episodes", "id", episode.id),
        "login": ("user_sessions", "id", login.id),
    }
    found = SimpleNamespace(
        user_id=aziz.id,
        rows=rows,
        task_id=task.id,
        other_agent_id=other_agent.id,
        month_before=("sales_pay_periods", "id", before_him.id),
    )
    db.session.remove()
    return found


def take(connection, row, strength):
    table, column, value = row
    taken = connection.execute(text(f"SELECT 1 FROM {table} WHERE {column} = :value {strength}"), {"value": value})
    assert taken.all() == [(1,)], row


@contextmanager
def held_by_another(db, *rows_and_strengths):
    """A second connection holding these rows for the length of the block."""
    with db.engine.connect() as connection:
        for row, strength in rows_and_strengths:
            take(connection, row, strength)
        try:
            yield
        finally:
            connection.rollback()


def is_free(db, row, strength) -> bool:
    """Whether another connection gets the row in this strength at once."""
    with db.engine.connect() as connection:
        try:
            take(connection, row, f"{strength} NOWAIT")
        except OperationalError as exc:
            assert exc.orig.pgcode == "55P03", exc
            return False
        finally:
            connection.rollback()
    return True


def user_row(user_id):
    return ("users", "id", user_id)


# --------------------------------------------------------------------------- it gives way


@pytest.mark.parametrize("name", list(HELD))
def test_a_held_row_is_busy_at_once(pg_db, monkeypatch, name):
    world = everything_at_once(pg_db)
    # Far above the second allowed below: a lock asked without NOWAIT would hang on this, and show.
    monkeypatch.setattr(locks, "LOCK_TIMEOUT_MS", 5000)
    lock_for_departure(world.user_id)  # nobody holds anything yet
    pg_db.session.rollback()

    with held_by_another(pg_db, (world.rows[name], HELD[name])):
        asked = time.monotonic()
        with pytest.raises(DepartureBusy) as refused:
            lock_for_departure(world.user_id)
        waited = time.monotonic() - asked
        pg_db.session.rollback()

    assert waited < 1
    assert is_busy(refused.value.__cause__)
    # The app maps an exception by its exact type, so a subclass of ConflictError would answer 500.
    assert not isinstance(refused.value, ConflictError)


def test_rows_that_only_point_at_theirs_are_not_in_the_way(pg_db):
    """A row written meanwhile that names the person, their order or their trip holds it FOR KEY SHARE."""
    world = everything_at_once(pg_db)
    pointed_at = [
        (world.rows[name], "FOR KEY SHARE")
        for name, strength in HELD.items()
        if strength == WHERE_IT_TAKES_NO_KEY_UPDATE
    ]

    with held_by_another(pg_db, *pointed_at, (world.month_before, "FOR UPDATE")):
        locked = lock_for_departure(world.user_id)

    assert locked.user.id == world.user_id
    pg_db.session.rollback()


def _unique_violation(constraint_name):
    return SimpleNamespace(pgcode="23505", diag=SimpleNamespace(constraint_name=constraint_name))


@pytest.mark.parametrize(
    "exc, busy",
    [
        (SimpleNamespace(pgcode="55P03"), True),
        (SimpleNamespace(pgcode="40P01"), True),
        (SimpleNamespace(pgcode="23505"), False),
        (_unique_violation("pk_reorder_reminder_settings"), True),
        (_unique_violation("users_telegram_id_key"), False),
        (_unique_violation(None), False),
        (None, False),
    ],
    ids=[
        "lock_not_available",
        "deadlock_detected",
        "unique_violation",
        "reminder_setting_inserted_meanwhile",
        "unrelated_unique_violation",
        "unique_violation_of_no_constraint",
        "no_database_error",
    ],
)
def test_what_counts_as_busy(exc, busy):
    """Also an owner's own error that carries the database's one, as `BottleTrackingService._raise_scope_busy` does. A
    row the removal inserts first, inserted by somebody else meanwhile, is busy too (C11); any other duplicate is not.
    """
    conflict = ConflictError("This address is temporarily locked")
    conflict.orig = exc

    assert is_busy(conflict) is busy
    assert is_busy(ConflictError("No database error at all")) is False


# --------------------------------------------------------------------------- what it holds


def test_key_share_waits_for_the_removal(pg_db):
    """What a bottle send, a try-out task and a collection ask of the driver's row waits; a row that only points at the
    person (the audit row of ending their logins, written by another connection) does not."""
    world = everything_at_once(pg_db)

    lock_for_departure(world.user_id)

    assert not is_free(pg_db, world.rows["delivery_person"], "FOR KEY SHARE")
    assert is_free(pg_db, world.rows["user"], "FOR KEY SHARE")
    pg_db.session.rollback()


def test_it_returns_the_rows_it_holds(pg_db):
    world = everything_at_once(pg_db)
    ids = {name: value for name, (_table, _column, value) in world.rows.items()}

    locked = lock_for_departure(world.user_id)

    assert (locked.user.id, locked.profile.user_id) == (world.user_id, world.user_id)
    assert (locked.agent_profile.id, locked.visit.id) == (ids["agent_profile"], ids["visit"])
    assert {key: delivery.id for key, delivery in locked.deliveries.items()} == {ids["delivery"]: ids["delivery"]}
    assert locked.tryout_task_ids == {world.task_id}
    assert locked.outlet_ids == {ids["outlet"], ids["visit_outlet"]}

    report = StaffHoldings.report(world.user_id)
    assert {"stops_assigned", "tryout_tasks", "outlets", "open_visit"} <= {row.code for row in report.settles}
    assert locked.covers(report)
    for missing in ({"deliveries": {}}, {"tryout_task_ids": set()}, {"outlet_ids": set()}, {"visit": None}):
        assert not replace(locked, **missing).covers(report), missing
    pg_db.session.rollback()


def test_a_person_with_nothing(pg_db):
    operator = make_user(pg_db, "+998990000201", role=UserRole.OPERATOR, user_type=UserType.STAFF)

    locked = lock_for_departure(operator.id)

    assert (locked.profile, locked.agent_profile, locked.visit) == (None, None, None)
    assert (locked.deliveries, locked.tryout_task_ids, locked.outlet_ids) == ({}, set(), set())
    assert locked.covers(StaffHoldings.report(operator.id))
    pg_db.session.rollback()
    with pytest.raises(NotFoundError) as refused:
        lock_for_departure(operator.id + 1000)
    assert refused.value.error_code == "STAFF_USER_NOT_FOUND"


def test_an_admin_removal_holds_every_admin(pg_db):
    admins = [
        user_row(make_user(pg_db, f"+99899000030{n}", role=UserRole.ADMIN, user_type=UserType.STAFF).id)
        for n in range(3)
    ]
    operator = user_row(make_user(pg_db, "+998990000309", role=UserRole.OPERATOR, user_type=UserType.STAFF).id)

    def held():
        return [row for row in [*admins, operator] if not is_free(pg_db, row, "FOR NO KEY UPDATE")]

    lock_for_departure(admins[1][2])
    assert held() == admins
    pg_db.session.rollback()

    lock_for_departure(operator[2])
    assert held() == [operator]
    pg_db.session.rollback()


def test_an_operator_locks_no_products(pg_db):
    product = ("products", "id", make_accessory(pg_db).id)
    operator = make_user(pg_db, "+998990000401", role=UserRole.OPERATOR, user_type=UserType.STAFF)
    # A driver the Operators page made, without a delivery profile; and a profile left behind by a role since taken.
    driver = make_user(pg_db, "+998990000402", role=UserRole.DELIVERY_DRIVER, user_type=UserType.STAFF)
    assert DeliveryPerson.query.filter_by(user_id=driver.id).count() == 0
    former_driver = trip_driver(pg_db, "Kamol", telegram_id="930000403")
    former_driver.role, former_driver.staff_roles = UserRole.OPERATOR, []
    pg_db.session.commit()
    people = [operator.id, driver.id, former_driver.id]

    free = []
    for user_id in people:
        lock_for_departure(user_id)
        free.append(is_free(pg_db, product, "FOR NO KEY UPDATE"))
        pg_db.session.rollback()

    assert free == [True, False, False]


def test_the_agent_who_gets_the_shops_is_held_too(pg_db):
    """Their own removal holds that row FOR UPDATE, so two removals at once cannot give shops to someone leaving. Two
    hand-overs to one agent do not stop each other."""
    world = everything_at_once(pg_db)
    receiver = ("sales_agent_profiles", "user_id", world.other_agent_id)

    with held_by_another(pg_db, (receiver, "FOR UPDATE")):
        lock_for_departure(world.user_id)  # the shops go to nobody: not asked
        pg_db.session.rollback()
        with pytest.raises(DepartureBusy):
            lock_for_departure(world.user_id, outlets_to=world.other_agent_id)
        pg_db.session.rollback()
    with held_by_another(pg_db, (receiver, "FOR KEY SHARE")):
        lock_for_departure(world.user_id, outlets_to=world.other_agent_id)

    assert not is_free(pg_db, receiver, "FOR UPDATE")
    pg_db.session.rollback()


# --------------------------------------------------------------------------- what changed while it locked


@pytest.mark.parametrize(
    "given", [{"role": UserRole.ADMIN}, {"staff_roles": ["delivery_driver"]}], ids=["admin", "driver"]
)
def test_a_role_given_meanwhile_starts_over(pg_db, monkeypatch, given):
    """The rows to lock were chosen for an operator: not the other admins, not the products."""
    operator_id = make_user(pg_db, "+998990000501", role=UserRole.OPERATOR, user_type=UserType.STAFF).id
    pg_db.session.remove()
    lock_order_rows = CashCollectionService.lock_order_rows

    def given_meanwhile(*args, **kwargs):
        with Session(pg_db.engine) as another:
            user = another.get(User, operator_id)
            for column, value in given.items():
                setattr(user, column, value)
            another.commit()
        return lock_order_rows(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(CashCollectionService, "lock_order_rows", staticmethod(given_meanwhile))
        with pytest.raises(DepartureBusy):
            lock_for_departure(operator_id)
    pg_db.session.rollback()

    locked = lock_for_departure(operator_id)  # the next attempt chooses again
    assert {column: getattr(locked.user, column) for column in given} == given
    pg_db.session.rollback()


def test_the_timeout_is_local(pg_db):
    operator = make_user(pg_db, "+998990000601", role=UserRole.OPERATOR, user_type=UserType.STAFF)

    def lock_timeout():
        return pg_db.session.execute(text("SHOW lock_timeout")).scalar_one()

    lock_for_departure(operator.id)
    assert lock_timeout() == "200ms"

    pg_db.session.rollback()
    assert lock_timeout() == "0"
