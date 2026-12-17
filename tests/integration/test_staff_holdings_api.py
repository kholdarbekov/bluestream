"""What a person still holds (`StaffHoldings`, spec 2026-12-16 §5.2, §5.3), through the route the Staff page reads,
`GET /admin/staff/users/<id>/holdings`: the blocks and the notes. What a removal would settle by itself is not on that
route yet, so those rows are read from the report."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.bottle import DriverBottleTransfer
from business_app.models.delivery import DeliveryPerson
from business_app.models.payment import DriverCashSession
from business_app.models.sales import SalesAgentProfile
from business_app.models.sales_visits import AgentOrderApproval
from business_app.models.tryout import ProductTryout, TrialContact, TryoutTask
from business_app.models.van_stock import StockCount, StockLoad
from shared.enums import (
    DeliveryStatus,
    DriverBottleSessionStatus,
    DriverBottleTransferStatus,
    DriverCashSessionStatus,
    EntitySubtype,
    OrderStatus,
    StockCountAnswer,
    StockCountKind,
    StockLoadKind,
    TryoutTaskStatus,
    TryoutTaskType,
    UserStatus,
    UserType,
)
from tests.integration import shared_place_builders as places
from tests.integration._driver_expense_helpers import door_cash_on_trip, insert_expense
from tests.integration._van_stock_helpers import (
    COUNTS,
    make_accessory,
    make_van,
    open_case,
    pending_transfer,
    put_on_van,
    trip_on_van,
)
from tests.integration.sales_pay_builders import (
    PROPOSALS_URL,
    add_penalty_type,
    carry_case,
    claim_headers,
    close_and_approve,
    freeze_local_now,
    incident_body,
    local_at,
    make_outlet,
    make_visit,
    pay_call,
    pay_route,
    pay_world,
    staff_agent,
)
from tests.integration.trip_unit_builders import (
    delivery_for,
    member,
    nineteen,
    order_with_lines,
    trip,
    trip_category,
    trip_customer,
    trip_driver,
)

pytestmark = pytest.mark.integration

URL = "/api/v1/admin/staff/users/{}/holdings"


def row(code, ids, *, count=None, amount=None) -> dict:
    """One published row; `count` is the number of ids unless the row counts something else."""
    return {"code": code, "count": len(ids) if count is None else count, "amount": amount, "ids": ids}


def holdings(client, headers, user) -> dict:
    response = client.get(URL.format(user.id), headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def settles(user) -> list:
    from business_app.services.staff_departure.holdings import StaffHoldings

    return [holding.to_dict() for holding in StaffHoldings.report(user.id).settles]


def add(db, entry):
    db.session.add(entry)
    db.session.commit()
    return entry


def a_driver(db, name="Aziz", telegram_id="930000001"):
    return trip_driver(db, name, telegram_id=telegram_id)


def a_colleague(db):
    return a_driver(db, "Bobur", "930000002")


def stop(db, driver, status, *, order_status=OrderStatus.CONFIRMED):
    order = order_with_lines(db, trip_customer(db), [(nineteen(db, trip_category(db)), 2)], status=order_status)
    return delivery_for(db, order, driver, status)


def cash_session(db, driver, status, *, declared=None, started_at=None) -> DriverCashSession:
    n = DriverCashSession.query.count() + 1
    return add(
        db,
        DriverCashSession(
            session_id=f"HOLDINGS-{n:04d}",
            driver_user_id=driver.id,
            status=status,
            declared_cash=None if declared is None else Decimal(declared),
            session_started_at=started_at or datetime.now(UTC),
        ),
    )


def collect(db, driver, amount) -> DriverCashSession:
    """`amount` collected at a door: the driver's cash session as the collection engine leaves it."""
    customer = trip_customer(db)
    order = order_with_lines(db, customer, [(nineteen(db, trip_category(db)), 10)])
    door_cash_on_trip(db, order, customer, driver, total=amount, cash=amount)
    return DriverCashSession.query.filter_by(driver_user_id=driver.id).one()


def office_count(db, van, driver, counter, **answer) -> StockCount:
    return add(
        db,
        StockCount(
            vehicle_id=van.id,
            kind=StockCountKind.OFFICE.value,
            counter_user_id=counter.id,
            answering_driver_id=driver.id,
            **answer,
        ),
    )


def old_staff_type(db, subtype=EntitySubtype.WORKPLACE, *, stored=UserType.STAFF, grouped=True):
    """An account with a business subtype and the given stored type, its address in a shared place unless told."""
    user = places.customer(db, "Karim", user_type=stored)
    user.entity_subtype = subtype
    address = places.pinned_address(db, user, places.BASE_LAT, places.BASE_LNG)
    if grouped:
        places.group_of(db, address)
    db.session.commit()
    return user


# --------------------------------------------------------------------------- blocks
# One builder per code; each returns the person and the row expected.


def _stops_in_progress(db, _office):
    driver = a_driver(db)
    held = [
        stop(db, driver, status).id
        for status in (DeliveryStatus.PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED)
    ]
    stop(db, driver, DeliveryStatus.DELIVERED, order_status=OrderStatus.DELIVERED)
    stop(db, a_colleague(db), DeliveryStatus.ARRIVED)
    return driver, row("stops_in_progress", held)


def _claims_pending(db, _office):
    driver = a_driver(db)
    session = cash_session(db, driver, DriverCashSessionStatus.OPEN)
    waiting = [insert_expense(db, session.id, driver.id, amount) for amount in (30000, 12500)]
    insert_expense(db, session.id, driver.id, 9000, status="rejected")
    return driver, row("claims_pending", waiting, amount=42500.0)


def _cash_in_hand(db, _office):
    driver = a_driver(db)
    return driver, row("cash_in_hand", [collect(db, driver, 150000).id], amount=150000.0)


def _cash_unchecked(db, _office):
    driver, long_ago = a_driver(db), datetime.now(UTC) - timedelta(days=400)
    unchecked = [
        cash_session(db, driver, DriverCashSessionStatus.SUBMITTED, declared=100000, started_at=long_ago),
        cash_session(db, driver, DriverCashSessionStatus.MISMATCH, declared=25000),
    ]
    cash_session(db, driver, DriverCashSessionStatus.VERIFIED, declared=70000)
    return driver, row("cash_unchecked", [session.id for session in unchecked], amount=125000.0)


def _bottle_transfer_open(db, _office):
    driver, colleague = a_driver(db), a_colleague(db)
    his, theirs = (trip(db, d, bottles=20, status=DriverBottleSessionStatus.CLOSED) for d in (driver, colleague))

    def transfer(session, receiver, status):
        return add(
            db,
            DriverBottleTransfer(
                sender_session_id=session.id,
                sender_driver_id=session.driver_user_id,
                receiver_driver_id=receiver.id,
                declared_quantity=3,
                status=status,
            ),
        )

    sent = transfer(his, colleague, DriverBottleTransferStatus.PENDING)
    received = transfer(theirs, driver, DriverBottleTransferStatus.DISPUTED)
    transfer(his, colleague, DriverBottleTransferStatus.CONFIRMED)
    return driver, row("bottle_transfer_open", [sent.id, received.id])


def _trip_open(db, _office):
    driver = a_driver(db)
    trip(db, driver, status=DriverBottleSessionStatus.CLOSED)
    return driver, row("trip_open", [trip(db, driver).id])


def _stock_transfer_pending(db, _office):
    driver = a_driver(db)
    return driver, row("stock_transfer_pending", [pending_transfer(db, make_van(db), driver, a_colleague(db)).id])


def _van_stock_held(db, _office):
    driver, van = a_driver(db), make_van(db)
    trip_on_van(db, driver, van, status="closed")
    put_on_van(db, van, make_accessory(db), 3)
    return driver, row("van_stock_held", [van.id], count=3)


def _recount_pending(db, office):
    driver = a_driver(db)
    disagreed = office_count(
        db,
        make_van(db),
        driver,
        office,
        answer=StockCountAnswer.DISAGREED.value,
        answered_at=datetime.now(UTC),
        recount_pending=True,
    )
    return driver, row("recount_pending", [disagreed.id])


def _stock_case_open(db, _office):
    driver = a_driver(db)
    case = open_case(db, make_van(db), make_accessory(db))
    case.driver_id = driver.id
    db.session.commit()
    return driver, row("stock_case_open", [case.id])


def _customer_type_linked(db, _office):
    user = old_staff_type(db)
    return user, row("customer_type_linked", [user.id])


BLOCKS = {
    "stops_in_progress": _stops_in_progress,
    "claims_pending": _claims_pending,
    "cash_in_hand": _cash_in_hand,
    "cash_unchecked": _cash_unchecked,
    "bottle_transfer_open": _bottle_transfer_open,
    "trip_open": _trip_open,
    "stock_transfer_pending": _stock_transfer_pending,
    "van_stock_held": _van_stock_held,
    "recount_pending": _recount_pending,
    "stock_case_open": _stock_case_open,
    "customer_type_linked": _customer_type_linked,
}


@pytest.mark.parametrize("code", BLOCKS)
def test_each_block_alone(client, db, manager_user, manager_claim_headers, code):
    person, expected = BLOCKS[code](db, manager_user)

    assert holdings(client, manager_claim_headers, person) == {"blocks": [expected], "notes": []}


def test_the_published_codes_are_the_ones_tested_here():
    from business_app.services.staff_departure import holdings as module

    assert module.BLOCK_CODES == tuple(BLOCKS)
    assert module.SETTLE_CODES == (
        "stops_assigned",
        "tryout_tasks",
        "co_trip",
        "cash_session_empty",
        "open_visit",
        "outlets",
        "employment",
        "profiles",
    )
    assert module.NOTE_CODES == ("pay_owed", "penalties_undecided", "agent_orders_waiting", "stock_answers_waiting")


def test_blocks_come_in_the_order_that_works(client, db, manager_claim_headers):
    driver = a_driver(db)
    trip(db, driver)
    insert_expense(db, collect(db, driver, 150000).id, driver.id, 30000)

    blocks = holdings(client, manager_claim_headers, driver)["blocks"]

    assert [block["code"] for block in blocks] == ["claims_pending", "cash_in_hand", "trip_open"]


def test_cash_is_net_of_waiting_claims(client, db, manager_claim_headers):
    driver = a_driver(db)
    session = collect(db, driver, 150000)
    claim_id = insert_expense(db, session.id, driver.id, 30000)

    assert holdings(client, manager_claim_headers, driver)["blocks"] == [
        row("claims_pending", [claim_id], amount=30000.0),
        row("cash_in_hand", [session.id], amount=120000.0),
    ]


def test_handed_in_too_much_still_blocks(client, db, manager_claim_headers):
    driver = a_driver(db)
    session = collect(db, driver, 150000)
    session.declared_cash = Decimal("200000")
    db.session.commit()

    assert holdings(client, manager_claim_headers, driver)["blocks"] == [
        row("cash_in_hand", [session.id], amount=-50000.0)
    ]


def test_an_empty_cash_session_settles_and_reading_creates_none(client, db, manager_claim_headers):
    driver, newcomer = a_driver(db), a_colleague(db)
    session = cash_session(db, driver, DriverCashSessionStatus.OPEN)

    assert holdings(client, manager_claim_headers, driver) == {"blocks": [], "notes": []}
    assert settles(driver) == [row("cash_session_empty", [session.id]), row("profiles", [], count=1)]

    assert holdings(client, manager_claim_headers, newcomer) == {"blocks": [], "notes": []}
    assert [found.id for found in DriverCashSession.query] == [session.id]


def test_a_stop_of_a_closed_order_is_in_neither_list(client, db, manager_claim_headers):
    driver = a_driver(db)
    for status in (DeliveryStatus.IN_TRANSIT, DeliveryStatus.ASSIGNED):
        stop(db, driver, status, order_status=OrderStatus.CANCELLED)

    assert holdings(client, manager_claim_headers, driver)["blocks"] == []
    assert settles(driver) == [row("profiles", [], count=1)]


def test_people_the_profile_rules_miss(client, db, manager_claim_headers, delivery_driver):
    switched_off = a_driver(db)
    switched_off.status = UserStatus.INACTIVE
    db.session.commit()
    assert DeliveryPerson.query.filter_by(user_id=delivery_driver.id).count() == 0

    for person in (switched_off, delivery_driver):
        open_trip = trip(db, person)
        assert holdings(client, manager_claim_headers, person)["blocks"] == [row("trip_open", [open_trip.id])]


@pytest.mark.parametrize(
    ("account", "blocks"),
    [
        ({}, True),
        ({"subtype": EntitySubtype.GROCERY_STORE}, True),
        ({"grouped": False}, False),
        ({"subtype": None}, False),
        ({"stored": UserType.ENTITY}, False),
    ],
    ids=["grouped workplace", "grouped store", "not grouped", "no subtype", "already an entity"],
)
def test_customer_type_linked(client, db, manager_claim_headers, account, blocks):
    user = old_staff_type(db, **account)

    assert holdings(client, manager_claim_headers, user)["blocks"] == (
        [row("customer_type_linked", [user.id])] if blocks else []
    )


# --------------------------------------------------------------------------- what a removal settles by itself


def tryout_task(db, driver, status, kind=TryoutTaskType.HANDOFF) -> TryoutTask:
    contact = add(db, TrialContact(first_name="Olim", phone="+998901112277"))
    tryout = add(db, ProductTryout(trial_contact_id=contact.id))
    return add(db, TryoutTask(tryout_id=tryout.id, task_type=kind, status=status, assigned_driver_user_id=driver.id))


def test_settles(db, monkeypatch):
    """One person who is a driver and a sales agent, with every leftover at once, next to rows that are not his or are
    already done."""
    now = freeze_local_now(monkeypatch, local_at(2026, 11, 19, 12))
    driver, colleague = a_driver(db), a_colleague(db)
    agent = staff_agent(db, phone="+998901238401", first_name="Olim")
    assigned = stop(db, driver, DeliveryStatus.ASSIGNED)
    handoff = tryout_task(db, driver, TryoutTaskStatus.ASSIGNED)
    pickup = tryout_task(db, driver, TryoutTaskStatus.OPEN, TryoutTaskType.PICKUP)
    tryout_task(db, driver, TryoutTaskStatus.COMPLETED)
    ride = member(db, trip(db, colleague), driver)
    owned = make_outlet(db, onboarded_by=agent, created_at=now, assigned_agent=driver)
    lost = make_outlet(db, onboarded_by=driver, created_at=now, stage="lost")
    handed_over = make_outlet(db, onboarded_by=driver, created_at=now, assigned_agent=agent)
    visit = make_visit(
        db, outlet_id=owned.id, agent_user_id=driver.id, started_at=now, status="in_progress", outcome=None
    )
    make_visit(db, outlet_id=handed_over.id, agent_user_id=driver.id, started_at=now)
    profile = add(
        db, SalesAgentProfile(user_id=driver.id, districts=[], employment_start_date=now.date() - timedelta(days=90))
    )
    everything = [
        row("stops_assigned", [assigned.id]),
        row("tryout_tasks", [handoff.id, pickup.id]),
        row("co_trip", [ride.session_id]),
        row("open_visit", [visit.id]),
        row("outlets", [owned.id, lost.id]),
        row("employment", [], count=1),
        row("profiles", [], count=2),
    ]
    assert settles(driver) == everything

    profile.employment_end_date = now.date() + timedelta(days=1)
    db.session.commit()
    assert settles(driver) == everything

    profile.employment_end_date, profile.is_active = now.date(), False
    db.session.commit()
    assert settles(driver) == [*everything[:5], row("profiles", [], count=1)]


# --------------------------------------------------------------------------- notes


def test_orders_and_stock_answers_waiting_are_noted(client, db, manager_user, manager_claim_headers):
    """The order row lists the ORDERS held, not the holds; the stock row counts the loads too but lists counts only."""
    person, van = a_driver(db), make_van(db)
    agent_orders = [
        order_with_lines(db, trip_customer(db), [(nineteen(db, trip_category(db)), 1)], status=OrderStatus.PENDING)
        for _ in range(3)
    ]
    outlet = make_outlet(db, onboarded_by=manager_user, created_at=datetime.now(UTC))
    decided = {"status": "approved", "decided_at": datetime.now(UTC), "decided_by_user_id": manager_user.id}
    # Newest order first, so the ids prove their own order and are not the holds' ids.
    for order, state in zip(reversed(agent_orders), ({"status": "pending"}, {"status": "pending"}, decided)):
        db.session.add(
            AgentOrderApproval(
                order_id=order.id,
                outlet_id=outlet.id,
                agent_user_id=person.id,
                earlier_order_ids=[],
                requested_at=datetime.now(UTC),
                **state,
            )
        )
    waiting = office_count(db, van, person, manager_user)
    add(
        db,
        StockLoad(
            vehicle_id=van.id,
            kind=StockLoadKind.LOAD.value,
            actor_user_id=manager_user.id,
            accountable_driver_id=person.id,
        ),
    )

    assert holdings(client, manager_claim_headers, person) == {
        "blocks": [],
        "notes": [
            row("agent_orders_waiting", [agent_orders[1].id, agent_orders[2].id]),
            row("stock_answers_waiting", [waiting.id], count=2),
        ],
    }


def test_a_count_closed_without_an_answer_waits_for_nobody(client, db, manager_user, manager_claim_headers):
    person = a_driver(db)
    count = office_count(db, make_van(db), person, manager_user)
    waiting = [row("stock_answers_waiting", [count.id])]
    assert holdings(client, manager_claim_headers, person) == {"blocks": [], "notes": waiting}

    closed = client.post(
        f"{COUNTS}/{count.id}/close-answer", json={"reason": "Aziz left the company"}, headers=manager_claim_headers
    )

    assert closed.status_code == 200, closed.get_json()
    assert holdings(client, manager_claim_headers, person) == {"blocks": [], "notes": []}


def statements_of(agent) -> dict:
    from business_app.models.sales_pay import SalesPayPeriod, SalesPayStatement

    found = SalesPayStatement.query.filter_by(agent_user_id=agent.id).join(SalesPayStatement.period)
    return {
        month.strftime("%Y-%m"): statement_id
        for month, statement_id in found.with_entities(SalesPayPeriod.month_start, SalesPayStatement.id)
    }


def test_notes_and_pay_privacy(client, db, monkeypatch, admin_user, admin_claim_headers, manager_claim_headers):
    """The whole of October worked and nothing sold: the base of 3,000,000 is approved and not paid yet."""
    agent = staff_agent(db, phone="+998901238402", first_name="Olim")
    world = pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, agent)
    penalty_type = add_penalty_type(world, default_amount=150000)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 2))
    proposal = pay_call(
        client,
        "POST",
        PROPOSALS_URL,
        manager_claim_headers,
        incident_body(agent, penalty_type, "2026-11-02"),
        status=201,
    )["proposal"]
    owed = row("pay_owed", [statements_of(agent)["2026-10"]], amount=3000000.0)
    undecided = row("penalties_undecided", [proposal["id"]])

    assert holdings(client, admin_claim_headers, agent) == {"blocks": [], "notes": [owed, undecided]}
    assert holdings(client, manager_claim_headers, agent) == {"blocks": [], "notes": [undecided]}

    pay_route(world, "POST", "/periods/2026-10/mark-paid", {"paid_on": "2026-11-02"})
    assert holdings(client, admin_claim_headers, agent) == {"blocks": [], "notes": [undecided]}

    # Once an admin has decided the proposal, nothing is left to decide.
    pay_route(world, "POST", f"/penalties/{proposal['id']}/reject", {"note": "Not his fault"})

    assert holdings(client, manager_claim_headers, agent) == {"blocks": [], "notes": []}


def test_what_the_agent_owes_is_never_netted_against_his_pay(
    client, db, monkeypatch, admin_user, admin_claim_headers, manager_claim_headers
):
    """The leaver's September (3,000,000 base + 300,000 commission) is approved and unpaid, and his October ends at
    -100,000, which he owes."""
    world = carry_case(client, admin_claim_headers, leaver=True, monkeypatch=monkeypatch, admin=admin_user)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 2))
    statements = statements_of(world.agent)

    assert holdings(client, admin_claim_headers, world.agent) == {
        "blocks": [],
        "notes": [
            row("pay_owed", [statements["2026-09"]], amount=3300000.0),
            row("pay_owed", [statements["2026-10"]], amount=-100000.0),
        ],
    }
    assert holdings(client, manager_claim_headers, world.agent) == {"blocks": [], "notes": []}


def test_a_trial_month_owes_nothing(client, db, monkeypatch, admin_user, admin_claim_headers):
    agent = staff_agent(db, phone="+998901238403", first_name="Olim")
    world = pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, agent, is_shadow=True)
    close_and_approve(world, "2026-10", at=local_at(2026, 11, 2))

    assert list(statements_of(agent)) == ["2026-10"]
    assert holdings(client, admin_claim_headers, agent) == {"blocks": [], "notes": []}


# --------------------------------------------------------------------------- cost, access and shape


def test_the_report_costs_the_same_for_a_long_history(db, count_queries):
    from business_app.services.staff_departure.holdings import StaffHoldings

    def with_history(driver, plate, length):
        van = make_van(db, name=plate, plate=plate)
        for _ in range(length):
            trip_on_van(db, driver, van, status="closed")
            cash_session(db, driver, DriverCashSessionStatus.VERIFIED, declared=1000)
            stop(db, driver, DeliveryStatus.DELIVERED, order_status=OrderStatus.DELIVERED)
        return driver.id

    def cost(user_id):
        db.session.expunge_all()
        with count_queries() as counter:
            report = StaffHoldings.report(user_id)
        assert [holding.code for holding in (*report.blocks, *report.settles, *report.notes)] == ["profiles"]
        return counter.count

    newcomer = with_history(a_driver(db), "01A111AA", 1)
    veteran = with_history(a_colleague(db), "01A222AA", 30)

    cost(newcomer)  # anything read once per process is read here
    assert cost(veteran) == cost(newcomer) > 0


def test_access_and_shape(app, client, db, sample_user, operator_user, manager_claim_headers):
    driver = a_driver(db)

    assert holdings(client, manager_claim_headers, driver) == {"blocks": [], "notes": []}
    for person, role in ((sample_user, "customer"), (operator_user, "operator")):
        refused = client.get(URL.format(driver.id), headers=claim_headers(app, person, role))
        assert refused.status_code == 403, refused.get_json()
    unknown = client.get(URL.format(999999), headers=manager_claim_headers)
    assert (unknown.status_code, unknown.get_json()["message"]) == (404, "User not found")
