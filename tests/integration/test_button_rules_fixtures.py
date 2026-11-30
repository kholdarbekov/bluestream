"""The payloads the staff bot's button rules read (plan 2026-11-25 Task 9; button audit B-14..B-46, spec §16.5).

This module is the ONE emitter of `tests/fixtures/button_rules/<case>.json`, recorded the way
`test_trip_lines_fixtures.py` records the trip lines (same `Call`, same `Stable` renaming, same
`UPDATE_TRIP_LINES_FIXTURES=1` flag). Each file holds

    {"case", "request": {"method", "path", "body"}, "status", "response": <the answer's `data`, or the whole
     refusal body, or, where a case says so, `{"data", "meta"}`>}

taken through the real route with the token and query the staff bot sends. Two cases are not a route: the new-order
push is a Celery task whose webhook body is the answer, so its `request` is `{"method": "TASK", "path":
"notify_staff_new_order", "body": {"order_id": ...}}` and its `response` the body `_send_staff_webhook` was handed.

Determinism: the same rules as the trip-line emitter (wall-clock stamps, request ids, refs, ids and phones are
renamed in order of first appearance); the people the sales and cash cases build are named here, because the shared
builders number them from a process-wide counter; a date the clock decides is written as `<today>` / `<today+N>`.

Readers (Tasks 10-19 of the revision-2 plan): the staff bot's pool, push, stop, cash, operator and sales screens
(`tests/staff_bot/*`, through `button_fixture(name)` in `tests/staff_bot/conftest.py`). A bot test draws its screen
from the recorded answer; it never re-derives the rule the field publishes.
"""

import json
import os
import re
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Dict

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.bottle import BottleBalance
from business_app.models.corporate import CorporateContract, CorporateContractStatus, CorporateContractTrackingMode
from business_app.models.delivery import DeliveryRoute
from business_app.models.payment import DriverCashSession
from business_app.models.sales import Outlet
from business_app.models.user import User
from business_app.tasks import staff_tasks
from business_app.tasks.staff_tasks import notify_staff_new_order
from business_app.utils.password_security import hash_password
from shared.enums import (
    DeliveryStatus,
    DriverCashSessionStatus,
    EntitySubtype,
    OrderStatus,
    UserRole,
    UserType,
)
from tests.call_spy import spy
from tests.integration.test_redispatch_reschedules_to_today import TZ, enqueued  # noqa: F401 -- a fixture
from tests.integration.sales_route_builders import outlet_row, register_prospect, start_visit
from tests.integration.test_staff_sales_outlets_api import OUTLETS
from tests.integration.test_staff_sales_visits_api import VISITS
from tests.integration.test_trip_lines_fixtures import (
    API,
    ONE_WAY_STABLE_ID,
    RETURNABLE_STABLE_ID,
    Call,
    Stable,
    World,
)
from tests.integration.trip_unit_builders import (  # noqa: F401  (fixtures)
    delivery_for,
    order_with_lines,
    slack,
    strict,
    trip,
)
from tests.unit._scope_money_helpers import delivered_cod_order, make_address, make_user

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "button_rules"
UPDATE = os.environ.get("UPDATE_TRIP_LINES_FIXTURES") == "1"
STAFF = f"{API}/staff"


class ButtonWorld(World):
    """The trip world (two products, Aziz and Ahmad) plus the extra fixtures a case asks for by name."""

    def __init__(self, request, *args):
        super().__init__(*args)
        self.request = request

    def fixture(self, name: str):
        return self.request.getfixturevalue(name)

    def named(self, user, first_name: str, last_name: str, email: str):
        """The shared builders number their people from a process-wide counter: name this one."""
        user.first_name, user.last_name, user.email = first_name, last_name, email
        self.db.session.commit()
        return user

    def token(self, user) -> dict:
        return {"Authorization": f"Bearer {create_access_token(identity=str(user.id))}", "Content-Type": "application/json"}

    def stable(self) -> Stable:
        return Stable(
            {self.big.id: RETURNABLE_STABLE_ID, self.small.id: ONE_WAY_STABLE_ID},
            [(self.aziz.id, self.aziz.phone), (self.ahmad.id, self.ahmad.phone)],
        )

    def record_task(self, name: str, body: dict, data, *, root: str) -> dict:
        """A Celery task's outbound body as the answer: no route, so `request.method` says `TASK`."""
        stable = self.stable()
        return {
            "request": {"method": "TASK", "path": name, "body": stable.walk(body, root)},
            "status": 200,
            "response": stable.walk(data, root),
        }


def _today() -> datetime:
    return datetime.now(TZ)


def _data_and_meta(answer, _pushed):
    return {"data": answer["data"], "meta": answer["meta"]}


# --------------------------------------------------------------------------- #
# The new-order push and the pool (B-14, B-16, B-17, B-18)
# --------------------------------------------------------------------------- #


def _pool_delivery(w, quantity: int = 2):
    """A cash order of `quantity` of the 18.9 L, its delivery in the pool (no driver)."""
    order = order_with_lines(w.db, w.customer, [(w.big, quantity)])
    return delivery_for(w.db, order, None, DeliveryStatus.SCHEDULED)


def new_order_push_body(w):
    """Aziz has no trip and Ahmad's has room: the webhook body says Aziz is refused for a trip (and may join one)."""
    trip(w.db, w.ahmad, bottles=10)
    delivery = _pool_delivery(w)
    sent = spy(w.monkeypatch, staff_tasks, "_send_staff_webhook", result=True)
    notify_staff_new_order.run(order_id=delivery.order_id)
    [((endpoint, body), kwargs)] = sent
    assert (endpoint, kwargs) == ("/internal/new-order", {})
    return w.record_task("notify_staff_new_order", {"order_id": delivery.order_id}, body, root="delivery")


def pool_page_driver_required(w):
    """No trip and nothing to join: the row says why Accept would be refused."""
    _pool_delivery(w)
    return Call("GET", f"{STAFF}/delivery/pool", w.staff(w.aziz), root="delivery")


def pool_page_driver_cod_blocked(w):
    trip(w.db, w.aziz, bottles=10)
    w.db.session.add(
        DriverCashSession(
            session_id="CASH-BLOCKED-0001",
            driver_user_id=w.aziz.id,
            status=DriverCashSessionStatus.MISMATCH,
            blocked_from_cod=True,
        )
    )
    w.db.session.commit()
    _pool_delivery(w)
    return Call("GET", f"{STAFF}/delivery/pool", w.staff(w.aziz), root="delivery")


def pool_page_operator(w):
    _pool_delivery(w)
    return Call("GET", f"{STAFF}/delivery/pool", w.fixture("operator_auth_headers"), root="delivery")


def pool_detail_driver_rescheduled(w):
    """Aziz opens a pool card's details after dispatch moved the order to a later day: the order is still confirmed,
    but neither Accept nor Mark preparing is his to take (`is_claimable` and `can_mark_preparing` false, B-17). The
    query is the one the bot's 👀 View sends."""
    trip(w.db, w.aziz, bottles=10)
    order = order_with_lines(w.db, w.customer, [(w.big, 2)])
    delivery = delivery_for(w.db, order, None, DeliveryStatus.RESCHEDULED)
    return Call(
        "GET",
        f"{STAFF}/delivery/pool?delivery_id={{delivery}}&include_assigned=true&page=1&per_page=1",
        w.staff(w.aziz),
        ids={"delivery": delivery.id},
        root="delivery",
    )


# --------------------------------------------------------------------------- #
# The driver's stops (B-20, B-21), statistics (B-32), failed re-date (B-39), try-out pool (B-30)
# --------------------------------------------------------------------------- #


def active_deliveries_blocked(w):
    """Strict enforcement, no trip, an assigned stop of 5 bottles: the next step is refused for want of a trip."""
    strict(w.app, w.monkeypatch, True)
    order = order_with_lines(w.db, w.customer, [(w.big, 5)])
    delivery_for(w.db, order, w.aziz, DeliveryStatus.ASSIGNED)
    return Call("GET", f"{STAFF}/delivery/active", w.staff(w.aziz), root="delivery")


def active_deliveries_single_locked(w):
    """One stop that nothing blocks, on a route dispatch has locked."""
    strict(w.app, w.monkeypatch, True)
    trip(w.db, w.aziz, bottles=10)
    order = order_with_lines(w.db, w.customer, [(w.big, 2)])
    delivery_for(w.db, order, w.aziz, DeliveryStatus.ASSIGNED)
    w.db.session.add(
        DeliveryRoute(
            name="Dispatch route",
            delivery_person_id=w.aziz.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=datetime.now(timezone.utc),
            optimized_order=[],
            manual_override=True,
        )
    )
    w.db.session.commit()
    return Call("GET", f"{STAFF}/delivery/active", w.staff(w.aziz), root="delivery")


def delivery_stats_week(w):
    return Call("GET", f"{STAFF}/delivery/stats?period=week", w.staff(w.aziz), root="delivery")


def failed_delivery_short_window(w):
    """A grocery store whose contract ends tomorrow: the failed row's re-date window is today and tomorrow only."""
    store = User(
        email="bahor-savdo@example.com",
        phone="+998901230055",
        password_hash=hash_password("StorePassword123!"),
        first_name="Bahor",
        last_name="Savdo",
        company_name="Bahor Savdo",
        user_type=UserType.ENTITY,
        entity_subtype=EntitySubtype.GROCERY_STORE,
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    w.db.session.add(store)
    w.db.session.flush()
    contract = CorporateContract(
        user_id=store.id,
        contract_number="CTR-BAHOR-0001",
        name="Bahor savdo",
        status=CorporateContractStatus.ACTIVE,
        start_date=datetime.now(timezone.utc) - timedelta(days=30),
        end_date=datetime.combine(_today().date() + timedelta(days=1), time(12, 0), tzinfo=TZ).astimezone(timezone.utc),
        currency="UZS",
        is_active=True,
    )
    contract.tracking_mode = CorporateContractTrackingMode.AMOUNT
    w.db.session.add(contract)
    w.db.session.commit()
    order = order_with_lines(w.db, store, [(w.big, 2)], status=OrderStatus.OUT_FOR_DELIVERY)
    delivery = delivery_for(w.db, order, w.aziz, DeliveryStatus.FAILED)
    delivery.failed_delivery_reason = "customer_unavailable"
    delivery.delivery_attempts = 1
    w.db.session.commit()
    operator = w.fixture("operator_user")

    def today_relative(answer, _pushed):
        row = answer["data"]["delivery"]
        today = _today().date()
        for key, offset in (("reschedule_min_date", 0), ("reschedule_max_date", 1)):
            assert row[key] == (today + timedelta(days=offset)).isoformat(), row[key]
            row[key] = "<today>" if offset == 0 else f"<today+{offset}>"
        return answer["data"]

    return Call(
        "GET", f"{STAFF}/delivery/failed/{{delivery}}", w.token(operator), ids={"delivery": delivery.id},
        root="delivery", after=today_relative,
    )


def tryout_pool_nothing_outstanding(w):
    """A try-out an agent left at the counter: its hand-off task is in the pool, and nothing waits to be picked up."""
    agent = w.fixture("sales_agent_user")
    product = w.fixture("sample_product")
    headers = w.fixture("sales_agent_auth_headers")
    outlet = register_prospect(w.client, headers)
    created = w.client.post(
        f"{OUTLETS}/{outlet['id']}/tryouts", json={"items": [{"product_id": product.id, "quantity": 2}]}, headers=headers
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    assert agent.id

    def without_the_year(answer, _pushed):
        """`TRY_000001_26` ends in the year the row was made: written as `YY`."""
        return json.loads(re.sub(r"(TRY_\d+)_\d{2}", r"\1_YY", json.dumps(answer["data"])))

    return Call(
        "GET", f"{STAFF}/tryout-tasks/pool", w.token(w.fixture("delivery_driver")), root="task", after=without_the_year
    )


# --------------------------------------------------------------------------- #
# Cash and the operator's client search (B-24, B-28, B-36)
# --------------------------------------------------------------------------- #


def cod_statement_pending_only(w):
    """A customer whose only debt is a PENDING order: the statement lists it, and nothing can be collected."""
    debtor = w.named(make_user(w.db), "Qarzdor", "Mijoz", "debtor@example.com")
    order, payment = delivered_cod_order(
        w.db, debtor, address=make_address(w.db, debtor), total=Decimal("40000.00"), status=OrderStatus.PENDING
    )
    order.order_number, payment.payment_id = "ORD-DEBT-0001", "pay-debt-0001"
    w.db.session.commit()
    return Call(
        "GET", f"{STAFF}/customers/{{customer}}/cod-statement", w.token(w.fixture("delivery_driver")),
        ids={"customer": debtor.id}, root="customer",
    )


def customers_search_bottles(w):
    """The cash search for 'Mijoz': one holder of 3 empties, one with none (the `bottle_place_balance` the bot reads)."""
    holder = w.named(make_user(w.db), "Botir", "Mijoz", "holder@example.com")
    w.named(make_user(w.db), "Anvar", "Mijoz", "empty-handed@example.com")
    w.db.session.add(BottleBalance(address_id=make_address(w.db, holder).id, balance=Decimal("3.00")))
    w.db.session.commit()
    return Call(
        "GET", f"{STAFF}/customers/search?q=Mijoz&type=name&only_with_open_cod=false",
        w.token(w.fixture("delivery_driver")), root="customer",
    )


def operator_users_search_entity(w):
    """An entity customer with no subtype (no phone order can be placed for him) beside a plain customer."""
    entity = User(
        email="entity-nosubtype@example.com",
        phone="+998901112233",
        password_hash=hash_password("TestPassword123!"),
        first_name="Firma",
        last_name="Mijoz",
        user_type=UserType.ENTITY,
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    w.db.session.add(entity)
    w.db.session.commit()
    w.named(make_user(w.db), "Oddiy", "Mijoz", "plain@example.com")
    return Call(
        "GET", f"{STAFF}/operator/users/search?q=Mijoz&type=name", w.fixture("operator_auth_headers"), root="user"
    )


# --------------------------------------------------------------------------- #
# The sales agent (B-40..B-46)
# --------------------------------------------------------------------------- #


def sales_outlets_page_exact_multiple(w):
    """Forty outlets, the second page: twenty rows and `has_next` false (the total is an exact multiple of the page)."""
    agent = w.fixture("sales_agent_user")
    for index in range(40):
        w.db.session.add(
            Outlet(
                name=f"Dokon {index:02d}",
                outlet_type="grocery_store",
                stage="prospect",
                assigned_agent_user_id=agent.id,
                onboarded_by_user_id=agent.id,
            )
        )
    w.db.session.commit()
    return Call(
        "GET", f"{OUTLETS}?page=2", w.fixture("sales_agent_auth_headers"), root="outlet", after=_data_and_meta
    )


def sales_outlet_card_no_phone(w):
    outlet = outlet_row(w.db, w.fixture("sales_agent_user"), name="Telefonsiz", phone=None)
    return Call(
        "GET", f"{OUTLETS}/{{outlet}}", w.fixture("sales_agent_auth_headers"), ids={"outlet": outlet.id}, root="outlet"
    )


def sales_outlet_card_visit_elsewhere(w):
    """The card of one shop while the agent's open visit is at another."""
    agent, headers = w.fixture("sales_agent_user"), w.fixture("sales_agent_auth_headers")
    here = outlet_row(w.db, agent, name="A dokon")
    there = outlet_row(w.db, agent, name="B dokon")
    start_visit(w.client, headers, here.id)
    return Call("GET", f"{OUTLETS}/{{outlet}}", headers, ids={"outlet": there.id}, root="outlet")


def sales_visit_current_trial(w):
    """A visit at a trial outlet (no customer account yet): the order step is blocked and says why."""
    agent, headers = w.fixture("sales_agent_user"), w.fixture("sales_agent_auth_headers")
    outlet = outlet_row(w.db, agent, name="Sinov dokon", stage="trial")
    start_visit(w.client, headers, outlet.id)
    return Call("GET", f"{VISITS}/current", headers, root="outlet")


def sales_stock_check_min_qty(w):
    """A product with a minimum order of 6: the stock-check list publishes it for the quantity grid."""
    product = w.fixture("sample_product")
    product.name = "Suv 19 litr"
    product.in_sales_stock_check = True
    product.min_order_quantity = 6
    w.db.session.commit()
    return Call(
        "GET", f"{STAFF}/sales/stock-check-products", w.fixture("sales_agent_auth_headers"), root="product"
    )


def sales_earnings_empty(w):
    return Call("GET", f"{STAFF}/sales/me/earnings", w.fixture("sales_agent_auth_headers"), root="agent")


CASES: Dict[str, Callable] = {
    fn.__name__: fn
    for fn in (
        new_order_push_body,
        pool_page_driver_required,
        pool_page_driver_cod_blocked,
        pool_page_operator,
        pool_detail_driver_rescheduled,
        active_deliveries_blocked,
        active_deliveries_single_locked,
        cod_statement_pending_only,
        customers_search_bottles,
        operator_users_search_entity,
        failed_delivery_short_window,
        delivery_stats_week,
        tryout_pool_nothing_outstanding,
        sales_outlets_page_exact_multiple,
        sales_outlet_card_no_phone,
        sales_outlet_card_visit_elsewhere,
        sales_visit_current_trial,
        sales_stock_check_min_qty,
        sales_earnings_empty,
    )
}

# Cases whose request is a Celery task, not a route: the case builds the whole record itself.
TASK_CASES = {"new_order_push_body"}


@pytest.fixture
def world(request, client, db, app, monkeypatch, enqueued, slack, admin_claim_headers, sample_category, sample_user):  # noqa: F811
    return ButtonWorld(request, client, db, app, monkeypatch, enqueued, admin_claim_headers, sample_category, sample_user)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_fixture_is_what_the_endpoint_answers(world, case):
    built = CASES[case](world)
    recorded = {"case": case, **(built if case in TASK_CASES else world.record(built))}
    path = FIXTURES / f"{case}.json"

    assert recorded["status"] == 200, json.dumps(recorded["response"], indent=1)
    if UPDATE:
        FIXTURES.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(recorded, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert path.exists(), f"{path} is missing: run with UPDATE_TRIP_LINES_FIXTURES=1"
    saved = json.loads(path.read_text("utf-8"))
    assert saved["status"] == recorded["status"]
    assert saved["request"] == json.loads(json.dumps(recorded["request"])), f"{path.name} is stale (request)"
    assert saved["response"] == json.loads(json.dumps(recorded["response"])), (
        f"{path.name} is stale: regenerate it with UPDATE_TRIP_LINES_FIXTURES=1 and re-run the suites"
    )
    assert saved["case"] == case


def test_every_case_has_a_fixture_and_nothing_else_is_there():
    assert {p.stem for p in FIXTURES.glob("*.json")} == set(CASES) if FIXTURES.exists() else not UPDATE
