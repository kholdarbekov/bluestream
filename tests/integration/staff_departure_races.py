"""The removal from staff in the Postgres races (spec 2026-12-16 remove-from-staff §6.3, §6.4).

`removes` is the real removal: the POST the Remove dialog sends. `behind_a_removal` holds it with every lock taken (its
holdings report runs only under them) and proves the other request waits on one of its rows; `ahead_of_a_removal`
holds the other request after its own lock and proves the removal never waits: it gives way with 409
STAFF_DEPARTURE_BUSY and changes nothing. `everything_to_settle` is one person holding every leftover the removal
settles by itself.

`StandInRemoval` stays for the races whose world the real removal refuses (an open trip, a stop at the door): it takes
the removal's locks on the person's rows and makes the account a customer, so the guard of the other request can still
be raced. `make_kamol` makes the driver.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from business_app import db
from business_app.models.delivery import DeliveryPerson
from business_app.models.payment import DriverCashSession
from business_app.models.reorder_reminder import ReorderReminderSetting
from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_pay import SalesAgentPayTerms, SalesPayPlan
from business_app.models.staff_departure import StaffDeparture
from business_app.models.tryout import ProductTryout, TrialContact, TryoutTask
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.staff_departure import service
from business_app.services.staff_departure.holdings import StaffHoldings
from business_app.services.van_stock.trip_open import VanStockTripOpen
from shared.enums import (
    DeliveryStatus,
    DriverCashSessionStatus,
    TryoutStatus,
    TryoutTaskStatus,
    TryoutTaskType,
    UserRole,
    UserType,
)
from tests.integration.driver_counter_builders import use_suite_redis
from tests.integration.pg_race_harness import admin_bearer, double_tap, make_user, tables_waited_on
from tests.integration.reorder_reminder_builders import at, delivered_order, make_episode
from tests.integration.sales_pay_builders import make_outlet, make_visit, utc_at
from tests.integration.staff_departure_builders import add, ask_to_remove, stop_of
from tests.integration.trip_unit_builders import member, trip, trip_driver

REMOVED = (200, {})
OFFICE_PHONE = "+998901259900"


def office(pg_db) -> User:
    """The admin who presses Remove."""
    return make_user(pg_db, OFFICE_PHONE, role=UserRole.ADMIN, user_type=UserType.STAFF)


def removes(admin, user_id, **body):
    """`call(client)`: the POST the Remove dialog sends, `{"reason": "Left the company", "stop_reminders": true}` unless
    `body` says otherwise."""
    headers = admin_bearer(admin)
    return lambda client: ask_to_remove(client, headers, user_id, **body)


def ready_to_remove(monkeypatch) -> None:
    """The removal's Redis (it ends the logins), and no pause between two attempts."""
    use_suite_redis()
    monkeypatch.setattr(service, "_pause", lambda attempt: None)


def blocks_of(answer):
    """The block codes of a 409 STAFF_DEPARTURE_BLOCKED, read from the fresh preview it carries."""
    status, body = answer
    assert (status, body.get("error_code")) == (409, "STAFF_DEPARTURE_BLOCKED"), body
    return [block["code"] for block in body["details"]["departure"]["blocks"]]


def account_of(pg_db, user_id):
    """`(role, staff_roles, delivery profile on, agent profile on)` as committed."""
    pg_db.session.expire_all()
    user = pg_db.session.get(User, user_id)
    profiles = [model.query.filter_by(user_id=user_id).one_or_none() for model in (DeliveryPerson, SalesAgentProfile)]
    return (user.role, list(user.staff_roles or []), *(None if p is None else p.is_active for p in profiles))


def departures_of(pg_db, user_id) -> int:
    pg_db.session.expire_all()
    return StaffDeparture.query.filter_by(user_id=user_id).count()


def behind_a_removal(pg_app, pg_db, monkeypatch, admin, user_id, second_tap, **body):
    """The removal of `user_id` (`removes(admin, user_id, **body)`), held with every lock taken, against `second_tap`,
    which must be seen waiting and then finish. Returns the second's `(status, body)` and the tables it was seen waiting
    on."""
    ready_to_remove(monkeypatch)
    waited_on = []
    removed, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StaffHoldings,
        held_method="report",
        first_tap=removes(admin, user_id, **body),
        second_tap=second_tap,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )
    assert removed[0] == 200, removed
    pg_db.session.expire_all()
    return second, waited_on[0]


def ahead_of_a_removal(pg_app, pg_db, monkeypatch, admin, user_id, first_tap, *, owner, held_method, **body):
    """`first_tap`, held right after its first `owner.<held_method>`, against the removal of `user_id`
    (`removes(admin, user_id, **body)`). The removal never waits: it answers 409 STAFF_DEPARTURE_BUSY, writes no
    departure, and the roles and profiles are as they were when it gave way. Returns the first's `(status, body)`, which
    then finished as if alone."""
    ready_to_remove(monkeypatch)
    before = account_of(pg_db, user_id)
    pg_db.session.rollback()
    waited_on, at_the_refusal = [], []

    def removes_and_reads(client):
        answer = removes(admin, user_id, **body)(client)
        at_the_refusal.append(account_of(db, user_id))
        return answer

    first, removed = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=owner,
        held_method=held_method,
        first_tap=first_tap,
        second_tap=removes_and_reads,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )
    assert waited_on == [], f"the removal waited on {waited_on}"
    assert (removed[0], removed[1].get("error_code"), removed[1].get("details")) == (
        409,
        "STAFF_DEPARTURE_BUSY",
        {"reason": "rows"},
    ), removed
    assert at_the_refusal == [before]
    assert departures_of(pg_db, user_id) == 0
    return first


# --------------------------------------------------------------------------- #
# The people
# --------------------------------------------------------------------------- #


def make_kamol(pg_db, profile):
    """A driver with a delivery profile, or one the Operators page made a driver without one; and the table his lock
    is on."""
    if profile == "profile":
        return trip_driver(pg_db, "Kamol", telegram_id="900005101"), "delivery_persons"
    kamol = make_user(pg_db, "+998901255101", role=UserRole.DELIVERY_DRIVER, user_type=UserType.STAFF)
    assert DeliveryPerson.query.filter_by(user_id=kamol.id).count() == 0
    return kamol, "users"


def everything_to_settle(pg_db) -> SimpleNamespace:
    """Aziz, a driver and a sales agent, holding every leftover the removal settles by itself that can coexist: a stop
    assigned, a try-out hand-off and a pickup, a ride on a colleague's trip, an all-zero ACTIVE cash session, an open
    visit, two shops, employment with pay terms, both profiles, his reminder setting and an open reminder episode.
    Returns his id and the admin who removes him."""
    aziz = trip_driver(pg_db, "Aziz", telegram_id="930000501")
    aziz.staff_roles = ["delivery_driver", "sales_agent"]
    by = office(pg_db)
    started = date.today() - timedelta(days=40)
    add(
        pg_db,
        SalesAgentProfile(
            user_id=aziz.id,
            districts=["chilanzar"],
            employment_start_date=started,
            employment_set_by_user_id=by.id,
            employment_set_at=datetime.now(UTC),
        ),
    )
    plan = add(pg_db, SalesPayPlan(name="Standard", created_by_user_id=by.id))
    add(
        pg_db,
        SalesAgentPayTerms(
            agent_user_id=aziz.id,
            effective_month=started.replace(day=1),
            base_salary=Decimal("3000000"),
            plan_id=plan.id,
            created_by_user_id=by.id,
        ),
    )
    stop_of(pg_db, aziz, DeliveryStatus.ASSIGNED)
    contact = add(pg_db, TrialContact(first_name="Olim", phone="+998901112277"))
    tryout = add(pg_db, ProductTryout(trial_contact_id=contact.id, status=TryoutStatus.SCHEDULED))
    for task_type in (TryoutTaskType.HANDOFF, TryoutTaskType.PICKUP):
        add(
            pg_db,
            TryoutTask(
                tryout_id=tryout.id,
                task_type=task_type,
                status=TryoutTaskStatus.ASSIGNED,
                assigned_driver_user_id=aziz.id,
            ),
        )
    member(pg_db, trip(pg_db, trip_driver(pg_db, "Bobur", telegram_id="930000502"), bottles=20), aziz)
    add(pg_db, DriverCashSession(session_id="SETTLE-0001", driver_user_id=aziz.id, status=DriverCashSessionStatus.OPEN))
    signed_up = utc_at(2026, 9, 1, 9)
    shops = [make_outlet(pg_db, onboarded_by=aziz, created_at=signed_up, assigned_agent=aziz) for _ in range(2)]
    make_visit(
        pg_db,
        outlet_id=shops[0].id,
        agent_user_id=aziz.id,
        started_at=datetime.now(UTC),
        status="in_progress",
        outcome=None,
        no_order_reason=None,
    )
    add(
        pg_db,
        ReorderReminderSetting(
            user_id=aziz.id, enabled=True, changed_by_kind="customer", changed_via="web_settings", changed_at=at(1)
        ),
    )
    make_episode(pg_db, aziz, anchor=delivered_order(pg_db, aziz, at(0)))
    return SimpleNamespace(user_id=aziz.id, admin=by)


# --------------------------------------------------------------------------- #
# The stand-in, for a world the removal refuses
# --------------------------------------------------------------------------- #


class StandInRemoval:
    """The removal's locks on the person's rows and its account change, for a race whose world the real removal
    refuses (an open trip, a stop at the door): the guard of the other request is still raced. Used as
    `double_tap(owner=StandInRemoval, held_method="take_out")`: held with its locks taken and its writes flushed."""

    @staticmethod
    def take_out(user_id: int) -> None:
        """Every accessory's product row, then his DeliveryPerson row FOR UPDATE (his users row when he has none), then
        his users row FOR NO KEY UPDATE, read again under it: the order `staff_departure.locks` takes them in. Then he
        holds no role and his delivery profile, if he has one, is off. Flushes, never commits."""
        VanStockTripOpen.lock_accessories()
        BottleTrackingService._lock_delivery_persons([user_id])
        user = db.session.get(User, user_id, with_for_update={"key_share": True}, populate_existing=True)
        profile = DeliveryPerson.query.filter_by(user_id=user_id).one_or_none()
        if profile is not None:
            profile.is_active = False
        user.role = UserRole.CUSTOMER
        user.staff_roles = []
        db.session.flush()

    @staticmethod
    def tap(user_id: int):
        """`call(client)` for `double_tap`: the stand-in, committed."""

        def call(_client):
            StandInRemoval.take_out(user_id)
            db.session.commit()
            return SimpleNamespace(status_code=200, get_json=lambda: {})

        return call


def behind_the_stand_in(pg_app, pg_db, monkeypatch, user_id, second_tap):
    """`behind_a_removal` for a world the real removal refuses. Returns the second's `(status, body)` and the tables it
    was seen waiting on."""
    waited_on = []
    removed, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StandInRemoval,
        held_method="take_out",
        first_tap=StandInRemoval.tap(user_id),
        second_tap=second_tap,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )
    assert removed == REMOVED
    pg_db.session.expire_all()
    return second, waited_on[0]
