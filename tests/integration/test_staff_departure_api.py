"""Remove from staff (spec 2026-12-16 §5.5, §6.3, §7), through the route the dialog posts to,
`POST /admin/staff/users/<id>/departure`: one transaction that settles what is left over, makes the account a customer
and ends its logins, or changes nothing.

The row locks and two removals at once need Postgres: test_staff_departure_busy_pg_e2e.py.
"""

import inspect
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import inspect as sa_inspect

from business_app.models.bottle import DriverSessionMembership
from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.loyalty import LoyaltyPoints, LoyaltyProgram
from business_app.models.order import Order
from business_app.models.payment import DriverCashSession
from business_app.models.reorder_reminder import ReorderReminderSetting
from business_app.models.sales import Outlet, SalesAgentProfile
from business_app.models.sales_visits import Visit
from business_app.models.staff import StaffActivityLog
from business_app.models.staff_departure import StaffDeparture
from business_app.models.subscription import Subscription
from business_app.models.tryout import TryoutTask
from business_app.models.user import User, UserAddress
from business_app.services import session_revocation_service
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.services.reorder_reminders.settings import ReorderReminderSettingsService
from business_app.services.sales.outlet_service import OutletService
from business_app.services.sales.pay_terms_service import SalesPayTermsService
from business_app.services.sales.visit_service import VisitService
from business_app.services.session_revocation_service import SessionRevocationService
from business_app.services.staff_departure import locks, service
from business_app.services.staff_service import StaffService
from business_app.services.tryout_service import TryoutService
from business_app.tasks.delivery_tasks import evaluate_pool_insertion_suggestions_task
from shared.enums import (
    DeliveryStatus,
    DriverCashSessionStatus,
    EntitySubtype,
    PaymentMethod,
    SubscriptionFrequency,
    SubscriptionStatus,
    TryoutTaskStatus,
    UserRole,
    UserStatus,
    UserType,
)
from tests.integration.driver_counter_builders import set_counters
from tests.integration.redis_fakes import DownRedis
from tests.integration.sales_pay_builders import (
    close_and_approve,
    local_at,
    move_clock,
    pay_agent,
    pay_world,
)
from tests.integration.staff_departure_builders import (
    DEPARTURE_URL,
    NEXT_WEEK,
    add,
    ask_to_remove,
    every_row,
    remove_from_staff,
    shop_of,
    somebody_with_everything,
    stop_of,
)
from tests.integration.test_admin_order_reschedule import audit_events  # noqa: F401  (fixture)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.test_staff_departure_rules import (
    a_manager,
    a_manager_in_staff_roles_only,
    a_second_admin,
    agent_with_a_start_date,
    agent_with_terms,
)
from tests.integration.trip_unit_builders import trip_driver
from tests.unit.test_staff_member_parity import make_user

pytestmark = pytest.mark.integration

PROFILE = "/api/v1/auth/profile"
REMOVED = "Removed from staff"


def login_of(user) -> dict:
    """A login the person has from before the removal."""
    return {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}"}


def offered(enqueued) -> list:  # noqa: F811
    """The deliveries put in front of the drivers."""
    return [args for name, args, _kwargs in enqueued if name == evaluate_pool_insertion_suggestions_task.name]


@pytest.fixture
def pauses(monkeypatch):
    """The waits between two attempts, not waited."""
    waited = []
    monkeypatch.setattr(service, "_pause", waited.append)
    return waited


# --------------------------------------------------------------------------- what the person becomes


def test_driver_becomes_a_customer(
    client, db, admin_user, admin_claim_headers, second_delivery_driver, enqueued  # noqa: F811
):
    driver = second_delivery_driver
    driver.registration_source, driver.telegram_id = "admin", "930000201"
    driver.staff_roles = ["delivery_driver"]
    delivery_id = stop_of(db, driver).id
    set_counters(db, driver.id, current_active_deliveries=1)
    driver_id, admin_id, old_login = driver.id, admin_user.id, login_of(driver)
    assert client.get(PROFILE, headers=old_login).status_code == 200

    answer = remove_from_staff(client, admin_claim_headers, driver_id, reason="  Left the company ")

    db.session.expire_all()
    assert (driver.role, driver.staff_roles, driver.user_type, driver.status) == (
        UserRole.CUSTOMER,
        [],
        UserType.INDIVIDUAL,
        UserStatus.ACTIVE,
    )
    assert (driver.registration_source, driver.telegram_id) == ("admin_created", "930000201")
    profile = DeliveryPerson.query.filter_by(user_id=driver_id).one()
    assert (profile.is_active, profile.current_active_deliveries) == (False, 0)
    delivery = db.session.get(Delivery, delivery_id)
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)

    departure = StaffDeparture.query.one()
    assert answer == {"departure": departure.to_dict()}
    assert (departure.user_id, departure.left_by_user_id, departure.reason) == (driver_id, admin_id, "Left the company")
    assert (departure.role_before, departure.staff_roles_before) == ("delivery_driver", ["delivery_driver"])
    assert (departure.status_before, departure.user_type_before) == ("active", "staff")
    assert (departure.legal_data_before, departure.last_working_day, departure.returned_at) == (None, None, None)
    assert departure.settled == {
        "items": [
            {"code": "stops_assigned", "count": 1, "amount": None, "ids": [delivery_id]},
            {"code": "profiles", "count": 1, "amount": None, "ids": []},
        ],
        "outlets_to": None,
        "released_outlet_ids": [],
        "employment_start_cleared": None,
        "reminders_stopped": True,
    }
    (line,) = StaffActivityLog.query.filter_by(action="staff_removed").all()
    assert (line.user_id, line.entity_type, line.entity_id, line.metadata_) == (
        admin_id,
        "user",
        driver_id,
        {"departure_id": departure.id, "roles": ["delivery_driver"]},
    )
    assert offered(enqueued) == [(delivery_id,)]
    assert client.get(PROFILE, headers=old_login).status_code == 401


def an_agent_starting_next_week(db, admin):
    return agent_with_a_start_date(db, admin), {"cleared": NEXT_WEEK.isoformat(), "roles": ["sales_agent"]}


def a_staff_form_account(db, _admin):
    person = make_user(db, user_type=UserType.STAFF, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.registration_source, person.entity_subtype = "admin", EntitySubtype.GROCERY_STORE
    return person, {"type": UserType.ENTITY, "source": "admin_created"}


def a_promoted_customer(db, _admin):
    person = make_user(db, user_type=UserType.ENTITY, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.registration_source, person.entity_subtype = "telegram", EntitySubtype.WORKPLACE
    return person, {"type": UserType.ENTITY, "source": "telegram"}


def an_inactive_operator(db, _admin):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.status = UserStatus.INACTIVE
    return person, {}


def a_banned_operator(db, _admin):
    person = make_user(db, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.status = UserStatus.BANNED
    return person, {"status": UserStatus.BANNED}


def a_driver_without_a_profile(db, _admin):
    return make_user(db, role=UserRole.DELIVERY_DRIVER, staff_roles=["delivery_driver"]), {"roles": ["delivery_driver"]}


def a_person_with_three_roles(db, _admin):
    person = pay_agent(db, phone="+998901230077", first_name="Aziz")
    person.role, person.staff_roles = UserRole.DELIVERY_DRIVER, ["delivery_driver", "operator", "sales_agent"]
    db.session.add(DeliveryPerson(user_id=person.id, full_name="Aziz", phone=person.phone, is_active=True))
    return person, {"roles": ["operator", "delivery_driver", "sales_agent"], "type": UserType.INDIVIDUAL}


def a_manager_only_in_staff_roles(db, _admin):
    return make_user(db, staff_roles=["manager"]), {"roles": ["manager"]}


@pytest.mark.parametrize(
    "build",
    [
        an_agent_starting_next_week,
        a_staff_form_account,
        a_promoted_customer,
        an_inactive_operator,
        a_banned_operator,
        a_driver_without_a_profile,
        a_person_with_three_roles,
        a_manager_only_in_staff_roles,
    ],
    ids=lambda build: build.__name__,
)
def test_removed_whoever_they_are(client, db, admin_user, admin_claim_headers, build):
    person, expected = build(db, admin_user)
    db.session.commit()
    before = (person.role.value, person.staff_roles, person.status.value, person.user_type.value)
    source, old_login = person.registration_source, login_of(person)

    departure = remove_from_staff(client, admin_claim_headers, person.id)["departure"]

    db.session.expire_all()
    assert (person.role, person.staff_roles) == (UserRole.CUSTOMER, [])
    assert person.status == expected.get("status", UserStatus.ACTIVE)
    assert person.user_type == expected.get("type", UserType.INDIVIDUAL)
    assert person.registration_source == expected.get("source", source)
    for model in (DeliveryPerson, SalesAgentProfile):
        assert model.query.filter_by(user_id=person.id, is_active=True).count() == 0
    columns = ("role_before", "staff_roles_before", "status_before", "user_type_before")
    assert tuple(departure[column] for column in columns) == before
    assert departure["settled"]["employment_start_cleared"] == expected.get("cleared")
    (line,) = StaffActivityLog.query.filter_by(action="staff_removed").all()
    assert sorted(line.metadata_["roles"]) == sorted(expected.get("roles", ["operator"]))
    assert client.get(PROFILE, headers=old_login).status_code == 401


def test_their_own_customer_life_is_untouched(client, db, admin_claim_headers, second_delivery_driver):
    """Review Focus 2: the person also buys water from us, and a colleague is on the way with it."""
    driver, colleague = second_delivery_driver, trip_driver(db, "Bobur", telegram_id="930000202")
    stop_of(db, driver)  # somebody else's, so the removal has a stop to pool
    own_stop = stop_of(db, colleague, customer=driver)
    own_order = db.session.get(Order, own_stop.order_id)
    second_address = UserAddress(user_id=driver.id, title="Office", full_address="12 Sample Street", city="Tashkent")
    program = add(db, LoyaltyProgram(name="AquaCoins", is_active=True))
    subscription = Subscription(
        subscription_number="SUB-OWN-1",
        user_id=driver.id,
        name="Water",
        status=SubscriptionStatus.ACTIVE,
        frequency=SubscriptionFrequency.WEEKLY,
        delivery_day_of_week=3,
        delivery_address_id=own_order.delivery_address_id,
        payment_method=PaymentMethod.CASH,
        billing_amount=Decimal("30000.00"),
        start_date=datetime.now(UTC),
        next_delivery_date=NEXT_WEEK,
    )
    coins = LoyaltyPoints(user_id=driver.id, program_id=program.id, total_earned=700, current_balance=700)
    for entry in (second_address, subscription, coins):
        add(db, entry)

    def customer_life():
        db.session.expire_all()
        rows = [own_order, own_stop, *own_order.order_items, own_order.payment, subscription, coins]
        rows += UserAddress.query.filter_by(user_id=driver.id).order_by(UserAddress.id).all()
        return [
            {column.key: getattr(row, column.key) for column in sa_inspect(row).mapper.column_attrs} for row in rows
        ]

    before = customer_life()
    assert [row["title"] for row in before if "full_address" in row][1:] == ["Office"]

    remove_from_staff(client, admin_claim_headers, driver.id)

    assert customer_life() == before
    assert (own_stop.status, own_stop.delivery_person_id) == (DeliveryStatus.ASSIGNED, colleague.id)


@pytest.mark.parametrize(
    ("subtype", "kept"),
    [(None, {"company_name": "Suv MChJ", "tax_id": "301234567"}), (EntitySubtype.WORKPLACE, None)],
    ids=["becomes an individual", "becomes an entity"],
)
def test_legal_data_is_kept(client, db, admin_claim_headers, subtype, kept):
    """The next save of an individual clears both, so the departure keeps them."""
    person = make_user(db, user_type=UserType.STAFF, role=UserRole.OPERATOR, staff_roles=["operator"])
    person.company_name, person.tax_id, person.entity_subtype = "Suv MChJ", "301234567", subtype
    db.session.commit()

    departure = remove_from_staff(client, admin_claim_headers, person.id)["departure"]

    assert departure["legal_data_before"] == kept
    db.session.expire_all()
    assert (person.company_name, person.tax_id) == ("Suv MChJ", "301234567")


@pytest.mark.parametrize(
    ("already_off_by", "stop_reminders", "row_after", "stopped"),
    [
        (None, True, (False, "admin", "Former staff"), True),
        (None, False, None, False),
        ("customer", True, (False, "customer", None), False),
        ("admin", True, (False, "admin", "Paused"), False),
    ],
    ids=["ticked", "unticked", "the customer's own Stop", "already off by the office"],
)
def test_reminders(
    client, db, admin_user, admin_claim_headers, operator_user, already_off_by, stop_reminders, row_after, stopped
):
    if already_off_by is not None:
        ReorderReminderSettingsService.set(
            operator_user.id,
            False,
            actor_kind=already_off_by,
            via="admin_ui" if already_off_by == "admin" else "telegram_button",
            reason="Paused" if already_off_by == "admin" else None,
            actor_user_id=admin_user.id if already_off_by == "admin" else operator_user.id,
        )

    answer = remove_from_staff(client, admin_claim_headers, operator_user.id, stop_reminders=stop_reminders)

    db.session.expire_all()
    row = db.session.get(ReorderReminderSetting, operator_user.id)
    assert (row and (row.enabled, row.changed_by_kind, row.reason)) == row_after
    assert answer["departure"]["settled"]["reminders_stopped"] is stopped


# --------------------------------------------------------------------------- refused, with nothing changed


def test_blocked_changes_nothing(client, db, admin_claim_headers, second_delivery_driver):
    driver = second_delivery_driver
    for status in (DeliveryStatus.ASSIGNED, DeliveryStatus.IN_TRANSIT):
        stop_of(db, driver, status)
    driver_id, before = driver.id, every_row(db)

    response = ask_to_remove(client, admin_claim_headers, driver_id)

    assert response.status_code == 409, response.get_json()
    body = response.get_json()
    assert body["error_code"] == "STAFF_DEPARTURE_BLOCKED"
    assert body["details"]["departure"]["blocks"][0]["code"] == "stops_in_progress"
    assert every_row(db) == before
    preview = client.get(DEPARTURE_URL.format(driver_id), headers=admin_claim_headers).get_json()["data"]
    assert body["details"]["departure"] == preview


def a_customer(db, _by):
    return make_user(db)


def themselves(_db, by):
    return by


@pytest.mark.parametrize(
    ("build", "for_admin", "for_manager"),
    [
        (a_customer, "not_staff", "not_staff"),
        (themselves, "self", "self"),
        (a_second_admin, None, "admin_only"),
        (a_manager, None, "admin_only"),
        (a_manager_in_staff_roles_only, None, "admin_only"),
        (agent_with_terms, None, "admin_only"),
        (agent_with_a_start_date, None, "admin_only"),
    ],
    ids=lambda value: getattr(value, "__name__", None),
)
@pytest.mark.parametrize("by", ["admin", "manager"])
def test_refused(client, db, request, by, build, for_admin, for_manager):
    headers = request.getfixturevalue(f"{by}_claim_headers")
    person_id = build(db, request.getfixturevalue(f"{by}_user")).id
    refusal, before = {"admin": for_admin, "manager": for_manager}[by], every_row(db)

    response = ask_to_remove(client, headers, person_id)

    if refusal is None:
        assert response.status_code == 200, response.get_json()
        return
    body = response.get_json()
    assert (response.status_code, body["error_code"]) == (403, "STAFF_DEPARTURE_REFUSED")
    assert body["details"] == {"reason": refusal}
    assert every_row(db) == before


def test_refused_for_the_last_admin_and_for_nobody(client, db, admin_user, manager_claim_headers):
    admin_user.status = UserStatus.ACTIVE
    db.session.commit()

    last = ask_to_remove(client, manager_claim_headers, admin_user.id)
    assert (last.status_code, last.get_json()["details"]) == (403, {"reason": "last_admin"})

    nobody = ask_to_remove(client, manager_claim_headers, 999999)
    assert (nobody.status_code, nobody.get_json()["error_code"]) == (404, "STAFF_USER_NOT_FOUND")


def test_the_last_admin_is_asked_again_under_the_locks(client, db, monkeypatch, admin_user, admin_claim_headers):
    """The other admin made this one a manager between the first question and the locks: still an active manager, so
    the office may act (E19), but the other admin is now the last one."""
    other_id, admin_id, original = make_user(db, role=UserRole.ADMIN).id, admin_user.id, locks.lock_for_departure

    def lock_after_the_other_removal(user_id, **kwargs):
        db.session.get(User, admin_id).role = UserRole.MANAGER
        db.session.commit()
        return original(user_id, **kwargs)

    monkeypatch.setattr(locks, "lock_for_departure", lock_after_the_other_removal)

    response = ask_to_remove(client, admin_claim_headers, other_id)

    assert (response.status_code, response.get_json()["details"]) == (403, {"reason": "last_admin"})
    db.session.expire_all()
    assert db.session.get(User, other_id).role == UserRole.ADMIN
    assert StaffDeparture.query.count() == 0


@pytest.mark.parametrize(
    "change",
    [{"role": UserRole.CUSTOMER}, {"role": UserRole.OPERATOR}, {"status": UserStatus.INACTIVE}],
    ids=["removed", "demoted", "switched off"],
)
def test_the_actor_is_asked_again_under_the_locks(
    client, db, monkeypatch, manager_user, manager_claim_headers, operator_user, change
):
    """E19: the route read the manager's login before the locks, and he lost office access meanwhile. The removal
    refuses him as the return does, and writes nothing."""
    operator_id, manager_id, original, after_the_change = (
        operator_user.id,
        manager_user.id,
        locks.lock_for_departure,
        {},
    )

    def lock_after_the_change(user_id, **kwargs):
        db.session.query(User).filter_by(id=manager_id).update(change, synchronize_session=False)
        db.session.commit()
        after_the_change.update(every_row(db))
        return original(user_id, **kwargs)

    monkeypatch.setattr(locks, "lock_for_departure", lock_after_the_change)

    response = ask_to_remove(client, manager_claim_headers, operator_id)

    body = response.get_json()
    assert (response.status_code, body["error_code"], body["details"]) == (
        403,
        "STAFF_DEPARTURE_REFUSED",
        {"reason": "admin_only"},
    )
    assert every_row(db) == after_the_change
    assert StaffDeparture.query.count() == 0


def test_the_removal_is_for_managers_and_admins(client, operator_user, auth_headers, operator_auth_headers):
    for headers in (auth_headers, operator_auth_headers):
        assert ask_to_remove(client, headers, operator_user.id).status_code == 403


def test_a_second_removal_changes_nothing(client, db, admin_claim_headers, second_delivery_driver):
    """Review Focus 1: a colleague has removed the person while the dialog was open."""
    stop_of(db, second_delivery_driver)
    person_id = second_delivery_driver.id
    remove_from_staff(client, admin_claim_headers, person_id)
    before = every_row(db)
    assert len(before["staff_departures"]) == 1

    again = ask_to_remove(client, admin_claim_headers, person_id)

    body = again.get_json()
    assert (again.status_code, body["error_code"]) == (403, "STAFF_DEPARTURE_REFUSED")
    assert body["details"] == {"reason": "not_staff"}
    assert every_row(db) == before


@pytest.mark.parametrize(
    "body",
    [
        {"reason": "ab"},
        {"reason": "  ab  "},
        {"reason": "x" * 501},
        {"reason": None},
        {},
        {"reason": "Left the company", "surprise": 1},
        {"reason": "Left the company", "stop_reminders": "yes"},
        {"reason": "Left the company", "last_working_day": "soon"},
    ],
    ids=["short", "short once trimmed", "long", "null reason", "no reason", "unknown key", "reminders", "day"],
)
def test_body_is_checked(client, db, admin_claim_headers, operator_user, body):
    person_id, before = operator_user.id, every_row(db)

    response = client.post(DEPARTURE_URL.format(person_id), json=body, headers=admin_claim_headers)

    assert response.status_code == 400, response.get_json()
    assert every_row(db) == before


# --------------------------------------------------------------------------- an agent's shops and last day


def test_outlets(client, db, admin_claim_headers):
    leaver, colleague, successor, second_leaver = (
        pay_agent(db, phone=f"+99890123850{n}", first_name=name)
        for n, name in enumerate(("Aziz", "Bobur", "Davron", "Eldor"))
    )
    own, colleagues = shop_of(db, leaver), shop_of(db, leaver, signed_up_by=colleague)
    others = shop_of(db, second_leaver)
    ids, others_id, before = [own.id, colleagues.id], others.id, every_row(db)

    missing = ask_to_remove(client, admin_claim_headers, leaver.id)
    body = missing.get_json()
    assert (missing.status_code, body["error_code"]) == (400, "STAFF_DEPARTURE_OUTLETS_REQUIRED")
    assert body["details"]["count"] == 2
    assert every_row(db) == before

    # The colleague who signed his up gets it back; nobody is left for the leaver's own.
    released = remove_from_staff(client, admin_claim_headers, leaver.id, outlets_to=None)["departure"]["settled"]
    assert (released["outlets_to"], released["released_outlet_ids"]) == (None, [ids[0]])
    db.session.expire_all()
    shops = [db.session.get(Outlet, outlet_id) for outlet_id in ids]
    assert [(shop.assigned_agent_user_id, shop.onboarded_by_user_id) for shop in shops] == [
        (None, leaver.id),
        (None, colleague.id),
    ]

    answer = remove_from_staff(client, admin_claim_headers, second_leaver.id, outlets_to=successor.id)
    given = answer["departure"]["settled"]
    assert (given["outlets_to"], given["released_outlet_ids"]) == (successor.id, [])
    db.session.expire_all()
    moved = db.session.get(Outlet, others_id)
    assert (moved.assigned_agent_user_id, moved.onboarded_by_user_id) == (successor.id, second_leaver.id)


def test_a_manager_cannot_take_back_his_own_shops_through_a_removal(client, db):
    """C20: Malika, a manager who is also an agent, signed a shop up that Aziz now holds. Removed with No agent, the
    shop falls back onto Malika's own plan, so she may not decide that (`SALES_PAY_SELF_DECISION`); giving the shops
    to another agent she may."""
    malika = pay_agent(db, phone="+998901238511", first_name="Malika", role=UserRole.MANAGER)
    leaver, successor = (
        pay_agent(db, phone=f"+99890123851{n}", first_name=name) for n, name in ((2, "Aziz"), (3, "Davron"))
    )
    shop = shop_of(db, leaver, signed_up_by=malika)
    headers = {
        "Authorization": f"Bearer {create_access_token(identity=str(malika.id), additional_claims={'role': 'manager'})}"
    }
    leaver_id, successor_id, shop_id, before = leaver.id, successor.id, shop.id, every_row(db)

    refused = ask_to_remove(client, headers, leaver_id, outlets_to=None)

    assert (refused.status_code, refused.get_json()["error_code"]) == (403, "SALES_PAY_SELF_DECISION")
    assert every_row(db) == before

    settled = remove_from_staff(client, headers, leaver_id, outlets_to=successor_id)["departure"]["settled"]
    assert settled["outlets_to"] == successor_id
    db.session.expire_all()
    assert db.session.get(Outlet, shop_id).assigned_agent_user_id == successor_id


def test_the_shops_cannot_go_to_somebody_who_is_not_an_agent(client, db, admin_claim_headers, operator_user):
    leaver = pay_agent(db, phone="+998901238501", first_name="Aziz")
    shop_of(db, leaver)
    leaver_id, operator_id, before = leaver.id, operator_user.id, every_row(db)

    response = ask_to_remove(client, admin_claim_headers, leaver_id, outlets_to=operator_id)

    assert (response.status_code, response.get_json()["error_code"]) == (400, "SALES_AGENT_PROFILE_REQUIRED")
    assert every_row(db) == before


def test_an_agent_chosen_for_shops_that_are_gone(client, db, admin_claim_headers):
    """A colleague moved them while the dialog was open: nothing moves, and nothing is said to have moved."""
    leaver, successor = (
        pay_agent(db, phone=f"+99890123850{n}", first_name=name) for n, name in enumerate(("Aziz", "Davron"))
    )

    answer = remove_from_staff(client, admin_claim_headers, leaver.id, outlets_to=successor.id)

    settled = answer["departure"]["settled"]
    assert (settled["outlets_to"], settled["released_outlet_ids"]) == (None, [])


def test_agent_last_day(client, db, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    agent = sales_agent_user
    world = pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, agent)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 3, 12))
    move_clock(world, local_at(2026, 12, 16, 1, 30))
    agent_id, before = agent.id, every_row(db)

    missing = ask_to_remove(client, admin_claim_headers, agent_id, outlets_to=None)
    body = missing.get_json()
    assert (missing.status_code, body["error_code"]) == (400, "SALES_PAY_DATE_INVALID")
    assert body["details"]["reason"] == "required"
    assert every_row(db) == before

    approved = ask_to_remove(client, admin_claim_headers, agent_id, outlets_to=None, last_working_day="2026-10-20")
    assert (approved.status_code, approved.get_json()["error_code"]) == (409, "SALES_PAY_MONTH_LOCKED")
    assert every_row(db) == before

    departure = remove_from_staff(
        client, admin_claim_headers, agent_id, outlets_to=None, last_working_day="2026-12-10"
    )["departure"]
    assert departure["last_working_day"] == "2026-12-10"
    db.session.expire_all()
    profile = SalesAgentProfile.query.filter_by(user_id=agent_id).one()
    assert (profile.employment_start_date, profile.employment_end_date, profile.is_active) == (
        date(2026, 10, 1),
        date(2026, 12, 10),
        False,
    )
    # 01:30 in Tashkent on the 16th is still the 15th in UTC.
    left_at = StaffDeparture.query.one().left_at
    assert left_at.replace(tzinfo=UTC) == datetime(2026, 12, 15, 20, 30, tzinfo=UTC)


# --------------------------------------------------------------------------- all or nothing


def test_everything_is_settled_at_once(
    client, db, admin_user, admin_claim_headers, audit_events, enqueued, pauses  # noqa: F811
):
    world, admin_id = somebody_with_everything(db), admin_user.id

    departure = remove_from_staff(client, admin_claim_headers, world.user_id, outlets_to=None)["departure"]

    assert pauses == []
    assert [(item["code"], item["ids"]) for item in departure["settled"]["items"]] == [
        ("stops_assigned", [world.delivery_id]),
        ("tryout_tasks", [world.task_id]),
        ("co_trip", [db.session.get(DriverSessionMembership, world.ride_id).session_id]),
        ("cash_session_empty", [world.cash_id]),
        ("open_visit", [world.visit_id]),
        ("outlets", [world.outlet_id]),
        ("employment", []),
        ("profiles", []),
    ]
    db.session.expire_all()
    assert db.session.get(Delivery, world.delivery_id).status == DeliveryStatus.SCHEDULED
    task = db.session.get(TryoutTask, world.task_id)
    assert (task.status, task.assigned_driver_user_id) == (TryoutTaskStatus.OPEN, None)
    assert db.session.get(DriverSessionMembership, world.ride_id).status.value == "revoked"
    cash = db.session.get(DriverCashSession, world.cash_id)
    assert (cash.status, cash.force_close_reason) == (DriverCashSessionStatus.FORCE_CLOSED, REMOVED)
    assert db.session.get(Visit, world.visit_id).status == "abandoned"
    assert db.session.get(Outlet, world.outlet_id).assigned_agent_user_id is None
    agent_profile = SalesAgentProfile.query.filter_by(user_id=world.user_id).one()
    assert (agent_profile.employment_start_date, agent_profile.is_active) == (None, False)

    lines = StaffActivityLog.query.order_by(StaffActivityLog.id).all()
    assert [(line.user_id, line.action, line.entity_id) for line in lines] == [
        (admin_id, "staff_removed", world.user_id),
        (admin_id, "visit_abandoned", world.visit_id),
    ]
    audits = [
        (event["action"], event["resource_id"]) for event in audit_events if event["action"] != "all_sessions_revoked"
    ]
    assert [(action, str(resource_id)) for action, resource_id in audits] == [
        ("driver_cash_session_force_closed", str(world.cash_id)),
        ("sales_pay_employment_set", str(world.user_id)),
        ("reorder_reminders_setting_changed", str(world.user_id)),
    ]
    (revoked,) = [event for event in audit_events if event["action"] == "all_sessions_revoked"]
    assert (revoked["resource_id"], revoked["additional_data"]) == (str(world.user_id), {"reason": "role_changed"})
    assert offered(enqueued) == [(world.delivery_id,)]


STEPS = [
    (VisitService, "end_open_visit"),
    (OutletService, "hand_over_outlets"),
    (TryoutService, "open_driver_tasks"),
    (StaffService, "pool_held_delivery"),
    (BottleTrackingService, "leave_trip_if_riding"),
    (DriverReconciliationService, "close_empty_session"),
    (SalesPayTermsService, "end_employment"),
    (ReorderReminderSettingsService, "switch_off_for_departure"),
    (SessionRevocationService, "revoke_all"),
]


def fail_after(monkeypatch, owner, name) -> list:
    """`owner.<name>` does its work and then raises, so what it wrote has to be undone too. Returns its calls."""
    original, calls = getattr(owner, name), []

    def failing(*args, **kwargs):
        calls.append(name)
        original(*args, **kwargs)
        raise RuntimeError(f"{name} failed")

    is_static = isinstance(inspect.getattr_static(owner, name), staticmethod)
    monkeypatch.setattr(owner, name, staticmethod(failing) if is_static else failing)
    return calls


@pytest.mark.parametrize(("owner", "name"), STEPS, ids=[name for _owner, name in STEPS])
def test_a_failure_at_any_step_changes_nothing(
    client, db, monkeypatch, admin_claim_headers, audit_events, enqueued, pauses, owner, name  # noqa: F811
):
    world = somebody_with_everything(db)
    before = every_row(db)
    calls = fail_after(monkeypatch, owner, name)

    response = ask_to_remove(client, admin_claim_headers, world.user_id, outlets_to=None)

    assert response.status_code == 500, response.get_json()
    assert (calls, pauses) == ([name], [])  # it ran, and an ordinary failure is not tried again
    assert every_row(db) == before
    assert enqueued == []
    # An audit row is written on a connection of its own, so one written too early would outlive the rollback.
    assert [event["action"] for event in audit_events if event["action"] != "all_sessions_revoked"] == []


def test_redis_down(client, db, monkeypatch, admin_claim_headers, pauses):
    """Their logins could not be ended, so nothing is saved."""
    world = somebody_with_everything(db)
    before = every_row(db)
    monkeypatch.setattr(session_revocation_service, "redis_client", DownRedis())

    response = ask_to_remove(client, admin_claim_headers, world.user_id, outlets_to=None)

    body = response.get_json()
    assert (response.status_code, body["error_code"]) == (409, "STAFF_DEPARTURE_BUSY")
    assert (body["details"], pauses) == ({"reason": "sessions"}, [])
    assert every_row(db) == before


def test_a_failure_after_the_commit_undoes_nothing(
    client, db, monkeypatch, admin_claim_headers, enqueued  # noqa: F811
):
    world = somebody_with_everything(db)
    calls = fail_after(monkeypatch, VisitService, "log_visit_end")

    departure = remove_from_staff(client, admin_claim_headers, world.user_id, outlets_to=None)["departure"]

    assert (calls, departure["user_id"]) == (["log_visit_end"], world.user_id)
    db.session.expire_all()
    assert db.session.get(User, world.user_id).role == UserRole.CUSTOMER
    assert offered(enqueued) == [(world.delivery_id,)]  # the steps behind it still ran


def miss_once(monkeypatch, reader, nothing):
    """The lock reader finds nothing the first time: the row appeared right after it looked."""
    original, seen = getattr(locks, reader), []

    def read(user_id):
        seen.append(user_id)
        return nothing if len(seen) == 1 else original(user_id)

    monkeypatch.setattr(locks, reader, read)


@pytest.mark.parametrize(
    ("reader", "nothing"), [("_held_deliveries", {}), ("_open_visit", None)], ids=["a stop", "an open visit"]
)
def test_a_stop_that_appeared_restarts(client, db, monkeypatch, admin_claim_headers, pauses, reader, nothing):
    world = somebody_with_everything(db)
    miss_once(monkeypatch, reader, nothing)

    remove_from_staff(client, admin_claim_headers, world.user_id, outlets_to=None)

    assert pauses == [0]
    db.session.expire_all()
    delivery = db.session.get(Delivery, world.delivery_id)
    assert (delivery.status, delivery.delivery_person_id) == (DeliveryStatus.SCHEDULED, None)
    assert db.session.get(Visit, world.visit_id).status == "abandoned"
    assert StaffDeparture.query.count() == 1
