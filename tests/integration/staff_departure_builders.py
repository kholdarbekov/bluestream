"""What the "Remove from staff" tests share (spec 2026-12-16 remove-from-staff)."""

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import event, inspect, select

from business_app.models.delivery import Delivery
from business_app.models.payment import DriverCashSession
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.staff_departure import StaffDeparture
from business_app.models.tryout import ProductTryout, TrialContact, TryoutTask
from business_app.services.staff_service import StaffService
from shared.enums import DeliveryStatus, DriverCashSessionStatus, TryoutStatus, TryoutTaskStatus, TryoutTaskType
from tests.integration.driver_counter_builders import cash_stop
from tests.integration.sales_pay_builders import make_outlet, make_visit, utc_at
from tests.integration.trip_unit_builders import member, nineteen, trip, trip_category, trip_customer, trip_driver

DEPARTURE_URL = "/api/v1/admin/staff/users/{}/departure"
RETURN_URL = "/api/v1/admin/staff/users/{}/return"
SIGNED_UP_AT = utc_at(2026, 9, 1, 9)
NEXT_WEEK = date.today() + timedelta(days=7)


def ask_to_remove(client, headers, user_id, **body):
    """The POST the Remove dialog sends, with its reason and its ticked reminders box unless `body` says otherwise."""
    sent = {"reason": "Left the company", "stop_reminders": True, **body}
    return client.post(DEPARTURE_URL.format(user_id), json=sent, headers=headers)


def remove_from_staff(client, headers, user_id, **body) -> dict:
    """The removal through its route. Returns the answer's `data`."""
    response = ask_to_remove(client, headers, user_id, **body)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def return_to_staff(client, headers, user_id, roles, *, status=200) -> dict:
    """The POST the Return to staff dialog sends, answered with `status`. Returns the whole body."""
    response = client.post(RETURN_URL.format(user_id), json={"roles": roles}, headers=headers)
    assert response.status_code == status, response.get_json()
    return response.get_json()


def error_code(response):
    """The refusal's code, wherever the route puts it: the two error envelopes of the admin API."""
    body = response.get_json()
    return body.get("error_code") or (body.get("data") or {}).get("error_code")


def every_row(db) -> dict:
    """Every row of every table as committed, `{table name: rows}`: equal before and after means nothing was written.
    Only the tables the database has: a test may register a model of its own on the shared metadata and never create
    its table (tests/unit/test_soft_delete_filter.py)."""
    db.session.rollback()
    existing = set(inspect(db.engine).get_table_names())
    return {
        table.name: [tuple(row) for row in db.session.execute(select(table).order_by(*table.primary_key))]
        for table in db.metadata.sorted_tables
        if table.name in existing
    }


@contextmanager
def forbid_commit(db):
    """Any commit inside the block fails the test: a settling core leaves the commit to its caller (spec §6.2)."""

    def _refuse(session):
        if not session.in_nested_transaction():  # a SAVEPOINT release is not a commit
            raise AssertionError("a core committed")

    event.listen(db.session, "before_commit", _refuse)
    try:
        yield
    finally:
        event.remove(db.session, "before_commit", _refuse)


def make_departure(db, user, *, actor, left_at, last_working_day=None, returned_at=None) -> StaffDeparture:
    """The row the removal of `user` by `actor` writes, closed by `actor` when `returned_at` is given. It keeps what the
    account is now, so call it before the test makes the person a customer."""
    row = StaffDeparture(
        user_id=user.id,
        left_at=left_at,
        left_by_user_id=actor.id,
        reason="Found another job",
        last_working_day=last_working_day,
        role_before=StaffService._normalize_role_value(user.role),
        staff_roles_before=list(user.staff_roles or []),
        status_before=getattr(user.status, "value", user.status),
        user_type_before=getattr(user.user_type, "value", user.user_type),
        settled={},
        returned_at=returned_at,
        returned_by_user_id=actor.id if returned_at is not None else None,
    )
    db.session.add(row)
    db.session.commit()
    return row


def add(db, entry):
    db.session.add(entry)
    db.session.commit()
    return entry


def stop_of(db, driver, status=DeliveryStatus.ASSIGNED, *, customer=None) -> Delivery:
    water = nineteen(db, trip_category(db))
    return cash_stop(db, water, customer or trip_customer(db), driver, bottles=2, status=status)


def shop_of(db, agent, *, signed_up_by=None) -> Outlet:
    return make_outlet(db, onboarded_by=signed_up_by or agent, created_at=SIGNED_UP_AT, assigned_agent=agent)


def somebody_with_everything(db) -> SimpleNamespace:
    """Aziz, a driver and an agent, with one leftover of every kind the removal settles."""
    aziz = trip_driver(db, "Aziz", telegram_id="930000203")
    aziz.staff_roles, aziz.registration_source = ["delivery_driver", "sales_agent"], "admin"
    agent_profile = SalesAgentProfile(
        user_id=aziz.id,
        districts=["chilanzar"],
        employment_start_date=NEXT_WEEK,
        employment_set_by_user_id=aziz.id,
        employment_set_at=datetime.now(UTC),
    )
    add(db, agent_profile)
    stop = stop_of(db, aziz)
    shop = shop_of(db, aziz)
    visit = make_visit(
        db,
        outlet_id=shop.id,
        agent_user_id=aziz.id,
        started_at=datetime.now(UTC),
        status="in_progress",
        outcome=None,
        no_order_reason=None,
    )
    contact = add(db, TrialContact(first_name="Olim", phone="+998901112299"))
    tryout = add(db, ProductTryout(trial_contact_id=contact.id, status=TryoutStatus.SCHEDULED))
    task = add(
        db,
        TryoutTask(
            tryout_id=tryout.id,
            task_type=TryoutTaskType.HANDOFF,
            status=TryoutTaskStatus.ASSIGNED,
            assigned_driver_user_id=aziz.id,
        ),
    )
    ride = member(db, trip(db, trip_driver(db, "Bobur", telegram_id="930000204"), bottles=20), aziz)
    cash = add(
        db, DriverCashSession(session_id="EVERYTHING", driver_user_id=aziz.id, status=DriverCashSessionStatus.OPEN)
    )
    return SimpleNamespace(
        user_id=aziz.id,
        delivery_id=stop.id,
        outlet_id=shop.id,
        visit_id=visit.id,
        task_id=task.id,
        ride_id=ride.id,
        cash_id=cash.id,
    )
