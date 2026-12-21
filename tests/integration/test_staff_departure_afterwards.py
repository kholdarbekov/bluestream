"""What a person removed from staff is afterwards (spec 2026-12-16 §5.5, §7.8, §7.9, §7.10): a customer who orders in
the customer bot and is found by the office, who gets no staff message, whose history keeps their name, and who can
come back in another role and leave again.

Every step goes through the route its client calls: the admin pages' routes with an admin's token, the customer bot's
and the staff bot's signed sign-ins and the routes they call next. The background jobs run as the worker runs them.
Only the outbound sends are recorded: Celery publishes, the staff bot's webhook and the staff Telegram notices.
"""

from datetime import timedelta

import pytest

from business_app.models.delivery import DeliveryRoute
from business_app.models.order import Order
from business_app.models.sales import SalesAgentProfile
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User, UserAddress
from business_app.services.dispatch_service import DispatchService
from business_app.services.sales.digest_service import AgentDigestService
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.tasks import staff_tasks
from business_app.tasks.sales_agent_tasks import push_sales_event, send_agent_morning_digest
from business_app.tasks.staff_tasks import notify_delivery_failed, notify_staff_new_order, push_delivery_failed
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import DeliveryStatus, OrderStatus, UserRole
from shared.staff_constants import SALES_EVENT_MORNING_DIGEST
from tests.integration._prepayment_payout_helpers import collect_on_trip
from tests.integration.reorder_reminder_builders import WEEKLY, at, delivered_order, lapses, run_engine
from tests.integration.reorder_reminder_builders import sends_fixture  # noqa: F401  (fixture `sends`)
from tests.integration.sales_pay_builders import make_visit
from tests.integration.staff_departure_builders import add, remove_from_staff, return_to_staff, shop_of
from tests.integration.test_former_collector_cash_corrections import CORRECT, PAST_THE_WARNING, told  # noqa: F401
from tests.integration.test_promotion_disconnects_telegram import staff_bot_sign_in
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.test_staff_departure_office_clears_every_block import Office, collected, verify_cash
from tests.integration.trip_unit_builders import (
    delivery_for,
    nineteen,
    order_with_lines,
    trip_category,
    trip_customer,
    trip_driver,
)
from tests.unit.test_sales_agent_tasks import _due_outlet

pytestmark = pytest.mark.integration

ADMIN = "/api/v1/admin"
ALL_THREE = ["delivery_driver", "operator", "sales_agent"]


def ok(response, status=200) -> dict:
    assert response.status_code == status, response.get_json()
    return response.get_json()["data"]


def worker(db, name, telegram_id, roles=("delivery_driver",)):
    """A driver on shift, who also holds `roles`; an agent profile when he sells."""
    person = trip_driver(db, name, telegram_id=telegram_id)
    person.staff_roles = list(roles)
    if "sales_agent" in roles:
        db.session.add(SalesAgentProfile(user_id=person.id, districts=[]))
    db.session.commit()
    return person


def found_by_phone_order_search(client, headers, person) -> bool:
    """The Orders page's customer picker: the typed phone, customers only, as many pages as it reads."""
    query = {"search": person.phone, "role": "customer", "page": 1, "per_page": 100}
    rows = ok(client.get(f"{ADMIN}/users", query_string=query, headers=headers))["items"]
    return person.id in [row["id"] for row in rows]


# --------------------------------------------------------------------------- a customer


@pytest.mark.parametrize("stop_reminders", [True, False], ids=["reminders stopped", "reminders kept"])
def test_afterwards_they_are_a_customer(client, db, admin_claim_headers, signed_bot_post, sends, stop_reminders):
    """A driver who has bought water from us in the customer bot every week since March: the bot is on and his phone
    is verified, as the bot's sign-up leaves them."""
    aziz = worker(db, "Aziz", "930000601")
    aziz.is_bot_active, aziz.phone_verified_at = True, at(-400)
    home = add(
        db,
        UserAddress(
            user_id=aziz.id, full_address="7 Navoi St, Tashkent", city="Tashkent", latitude=41.3111, longitude=69.2797
        ),
    )
    weekly = [delivered_order(db, aziz, at(n), address=home) for n in WEEKLY]
    water = nineteen(db, trip_category(db))
    assert not found_by_phone_order_search(client, admin_claim_headers, aziz)

    remove_from_staff(client, admin_claim_headers, aziz.id, stop_reminders=stop_reminders)

    run_engine(11)  # the first day the weekly customer counts as lapsed
    assert [episode.status for episode in lapses(weekly[-1])] == ([] if stop_reminders else ["open"])

    login = ok(signed_bot_post("/api/v1/auth/telegram-login", {"telegram_id": int(aziz.telegram_id)}))
    assert login["user"]["id"] == aziz.id
    bearer = {"Authorization": f"Bearer {login['access_token']}"}
    placed = client.post(
        "/api/v1/orders/",
        json={
            "items": [{"product_id": water.id, "quantity": 2}],
            "delivery_address_id": home.id,
            "payment_method": "cash",
        },
        headers=bearer,
    )
    order = db.session.get(Order, ok(placed, 201)["order"]["id"])
    # A returning customer's cash order is confirmed at once, as anyone's with his history.
    assert (order.user_id, order.payment_method.value, order.status) == (aziz.id, "cash", OrderStatus.CONFIRMED)

    assert found_by_phone_order_search(client, admin_claim_headers, aziz)


# --------------------------------------------------------------------------- no staff message


def test_they_get_no_staff_message(app, client, db, monkeypatch, admin_claim_headers, enqueued, told):  # noqa: F811
    """Aziz and Bobur both drive, take phone orders and sell. Aziz leaves with a checked cash session; then a new
    order is offered, a delivery fails, the morning digest goes out, and a correction to cash Aziz collected reopens his
    session past its due date. Bobur hears of each; Aziz of none. (The van-stock digest goes to Slack: B8b's test.)"""
    aziz, bobur = (worker(db, name, tg, ALL_THREE) for name, tg in (("Aziz", "930000611"), ("Bobur", "930000612")))
    office = Office(client, admin_claim_headers, aziz.id, bobur.id)
    water = nineteen(db, trip_category(db))
    at_the_door = collected(db, aziz, water, 150000)
    verify_cash(office, at_the_door.driver_cash_session_id, 150000)
    _due_outlet(db, bobur, "Bahor market", days_overdue=2)
    his_shop = _due_outlet(db, aziz, "Chorsu stall", days_overdue=3)

    def digest_chats():
        """The chats one morning-digest run sends to: `(chat, event, payload)` per publish."""
        before = len(enqueued)
        send_agent_morning_digest.run()
        return sorted(args[0] for name, args, _kwargs in enqueued[before:] if name == push_sales_event.name)

    # The control: while he is on staff, the morning digest reaches him as it reaches Bobur.
    assert digest_chats() == sorted([int(aziz.telegram_id), int(bobur.telegram_id)])

    remove_from_staff(client, admin_claim_headers, aziz.id, outlets_to=None)
    # The removal hands his shop to nobody, so his digest would be empty anyway. Put the shop back on him, as a row
    # the removal had missed would be: the digest then has something to tell him, and only who he now is keeps it
    # from his chat.
    his_shop.assigned_agent_user_id = aziz.id
    db.session.commit()
    assert AgentDigestService.build(aziz.id, now=get_utc_now()) is not None
    webhooks = []
    monkeypatch.setattr(staff_tasks, "_send_staff_webhook", lambda path, data: webhooks.append((path, data)) or True)

    def published(task):
        return [args for name, args, _kwargs in enqueued if name == task.name]

    offered = delivery_for(db, order_with_lines(db, trip_customer(db), [(water, 2)]), None, DeliveryStatus.SCHEDULED)
    notify_staff_new_order.run(offered.order_id)
    [(path, data)] = webhooks
    assert (path, data["delivery_person_telegram_ids"]) == ("/internal/new-order", [bobur.telegram_id])

    failed = delivery_for(db, order_with_lines(db, trip_customer(db), [(water, 2)]), bobur, DeliveryStatus.FAILED)
    notify_delivery_failed(failed.id, None)
    # `(delivery id, attempts, chat, payload)`
    assert [args[2] for args in published(push_delivery_failed)] == [int(bobur.telegram_id)]

    before = len(published(push_sales_event))
    send_agent_morning_digest.run()
    # `(chat, event, payload)`
    assert [args[:2] for args in published(push_sales_event)[before:]] == [
        (int(bobur.telegram_id), SALES_EVENT_MORNING_DIGEST)
    ]

    ok(
        client.post(
            CORRECT.format(at_the_door.order_id),
            json={"new_amount": 160000, "reason": "Counted again"},
            headers=admin_claim_headers,
        )
    )
    collect_on_trip(client, admin_claim_headers, trip_customer(db).id, bobur.id, 70000)
    sent = DriverReconciliationService().send_due_reconciliation_reminders(
        reference_time=get_utc_now() + PAST_THE_WARNING
    )
    assert sent == {"sent": 1, "failed": 0}
    assert told() == {"telegram": [bobur.id], "in_app": [bobur.id]}


# --------------------------------------------------------------------------- history


def test_their_history_keeps_their_name(client, db, admin_claim_headers):
    """Aziz delivered an order and was paid cash for it, visited a shop, and drove a route yesterday."""
    aziz = worker(db, "Aziz", "930000621", ["delivery_driver", "sales_agent"])
    aziz.last_name = "Karimov"
    db.session.commit()
    office = Office(client, admin_claim_headers, aziz.id, None)
    at_the_door = collected(db, aziz, nineteen(db, trip_category(db)), 54000)
    verify_cash(office, at_the_door.driver_cash_session_id, 54000)
    visit = make_visit(db, outlet_id=shop_of(db, aziz).id, agent_user_id=aziz.id, started_at=get_utc_now())
    yesterday = DispatchService.today() - timedelta(days=1)
    add(
        db,
        DeliveryRoute(
            name="yesterday",
            delivery_person_id=aziz.id,
            start_location_lat=41.30,
            start_location_lng=69.24,
            route_date=get_utc_now() - timedelta(days=1),
            optimized_order=[],
        ),
    )
    remove_from_staff(client, admin_claim_headers, aziz.id, outlets_to=None)

    (delivered,) = [
        row for row in office.get("/deliveries", per_page=100)["items"] if row["id"] == at_the_door.delivery_id
    ]
    assert delivered["driver_name"] == "Aziz"  # his driver profile's name
    session = office.get(f"/staff/cash-reconciliation/sessions/{at_the_door.driver_cash_session_id}")
    assert session["driver_name"] == "Aziz Karimov"
    (listed,) = office.get("/sales/visits", agent_id=aziz.id)["visits"]
    assert (listed["id"], listed["agent_name"]) == (visit.id, "Aziz Karimov")
    (result,) = [row for row in office.get("/sales/agents/metrics")["agents"] if row["agent_user_id"] == aziz.id]
    assert result["agent_name"] == "Aziz Karimov"
    (route,) = office.get("/dispatch/snapshot", date=yesterday.isoformat())["routes"]
    assert (route["driver_id"], route["driver_name"]) == (aziz.id, "Aziz Karimov")


# --------------------------------------------------------------------------- back, and gone again


def test_back_as_an_operator_and_removed_again(app, client, db, admin_claim_headers):
    aziz = worker(db, "Aziz", "930000631")
    remove_from_staff(client, admin_claim_headers, aziz.id, reason="Moved away")

    return_to_staff(client, admin_claim_headers, aziz.id, ["operator"])
    signed_in = ok(staff_bot_sign_in(app, aziz.telegram_id))
    operator = {"Authorization": f"Bearer {signed_in['access_token']}"}
    search = client.get(
        "/api/v1/staff/operator/users/search", query_string={"q": "Customer", "type": "name"}, headers=operator
    )
    assert search.status_code == 200, search.get_json()

    remove_from_staff(client, admin_claim_headers, aziz.id, reason="Moved away again")

    db.session.expire_all()
    rows = StaffDeparture.query.order_by(StaffDeparture.id).all()
    assert [(row.user_id, row.reason, row.returned_at is None, row.staff_roles_before) for row in rows] == [
        (aziz.id, "Moved away", False, ["delivery_driver"]),
        (aziz.id, "Moved away again", True, ["operator"]),
    ]
    again = client.get(
        "/api/v1/staff/operator/users/search", query_string={"q": "Customer", "type": "name"}, headers=operator
    )
    assert again.status_code == 401, again.get_json()
    assert db.session.get(User, aziz.id).role == UserRole.CUSTOMER
