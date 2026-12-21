"""What a removed driver collected stays correctable in their name, and they are told nothing (spec 2026-12-16 §7).

The collection is booked and checked while they still work here, then they leave through the real removal. The doors are
the ones the admin pages call: the Orders page's collected-cash correction and Edit items, the reconciliation page's
event adjust, and its Record collection.
"""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from business_app.models.bottle import DriverBottleSession
from business_app.models.delivery import DeliveryPerson
from business_app.models.payment import CashCollectionEvent, DriverCashSession
from business_app.models.user import User
from business_app.services.driver_reconciliation_service import DriverReconciliationService
from business_app.services.notification_service import NotificationService
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import DriverBottleSessionStatus, DriverCashSessionStatus
from tests.call_spy import spy
from tests.integration._prepayment_payout_helpers import (
    BASE,
    COLLECTIONS,
    collect_on_trip,
    hand_in,
    session_detail,
    stored,
)
from tests.integration.staff_departure_builders import every_row, remove_from_staff, return_to_staff
from tests.integration.test_admin_collected_cash_edit import seeded_cod  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import big, delivered_order, edit_body, trip  # noqa: F401  (`big`: fixture)

pytestmark = pytest.mark.integration

CORRECT = "/api/v1/admin/orders/{}/collected-cash"
EDIT = "/api/v1/admin/orders/{}/edit"
ADJUST = BASE + "/events/{}/adjust"
VERIFY = BASE + "/sessions/{}/verify"
PAST_THE_WARNING = timedelta(days=30)
DRIVER = "/api/v1/admin/staff/delivery-persons/{}"  # the Delivery Persons page's switch


@pytest.fixture
def checked(app, client, db, admin_claim_headers, seeded_cod, delivery_driver):  # noqa: F811
    """The driver who collected 54 000 for a delivered order, handed it in, and was checked by the office."""
    delivery_driver.telegram_id = "930000301"
    db.session.commit()
    event = CashCollectionEvent.query.one()
    person = SimpleNamespace(
        id=delivery_driver.id,
        order_id=seeded_cod.id,
        customer_id=seeded_cod.user_id,
        event_id=event.id,
        session_id=event.driver_cash_session_id,
    )
    hand_in(client, app, delivery_driver, 54000)
    verified = client.post(
        VERIFY.format(person.session_id),
        json={"verified_cash": 54000, "reason_code": "cash_count_matched", "notes": ""},
        headers=admin_claim_headers,
    )
    assert verified.status_code == 200, verified.get_json()
    assert stored(db, person.session_id).status == DriverCashSessionStatus.VERIFIED
    return person


@pytest.fixture
def former(client, admin_claim_headers, checked):
    """`checked`, then they left through the real removal."""
    remove_from_staff(client, admin_claim_headers, checked.id)
    return checked


@pytest.fixture
def told(monkeypatch):
    """`told()`: the user id of every staff Telegram message and every in-app notification, in order."""
    telegram = spy(monkeypatch, NotificationService, "send_staff_telegram_message", result={"success": True})
    in_app = spy(monkeypatch, NotificationService, "send_notification", result={"success": True})
    return lambda: {
        "telegram": [args[1].id for args, _kwargs in telegram],
        "in_app": [kwargs["user_id"] for _args, kwargs in in_app],
    }


def correct(client, headers, person):
    """The Orders page's collected-cash correction to 60 000. Returns the replacement event's id."""
    response = client.post(
        CORRECT.format(person.order_id),
        json={"new_amount": 60000, "reason": "driver collected 60k"},
        headers=headers,
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["replacement_event_id"]


def collection(db, event_id):
    """`(collector, amount, voided, cash session)` of a collection, as committed."""
    db.session.expire_all()
    event = db.session.get(CashCollectionEvent, event_id)
    return event.collector_user_id, event.amount, event.voided_at is not None, event.driver_cash_session_id


def test_an_order_cash_correction_keeps_the_former_collector(client, db, admin_claim_headers, former):
    replacement_id = correct(client, admin_claim_headers, former)

    assert collection(db, replacement_id) == (former.id, Decimal("60000.00"), False, former.session_id)
    assert collection(db, former.event_id) == (former.id, Decimal("54000.00"), True, former.session_id)


def test_the_event_adjust_route_does_too(client, db, admin_claim_headers, former):
    """On the session the first correction reopened. The page offers Adjust once that session is overdue."""
    corrected_id = correct(client, admin_claim_headers, former)
    assert stored(db, former.session_id).status == DriverCashSessionStatus.OPEN
    DriverReconciliationService().mark_overdue_sessions(reference_time=get_utc_now() + PAST_THE_WARNING)
    assert stored(db, former.session_id).status == DriverCashSessionStatus.OVERDUE

    response = client.post(
        ADJUST.format(corrected_id),
        json={"new_amount": 50000, "reason": "Counted again"},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    adjusted_id = response.get_json()["data"]["cash_collection_event"]["id"]
    assert collection(db, adjusted_id) == (former.id, Decimal("50000.00"), False, former.session_id)
    assert collection(db, corrected_id) == (former.id, Decimal("60000.00"), True, former.session_id)


def test_a_new_collection_in_their_name_is_refused(client, db, admin_claim_headers, former):
    before = every_row(db)

    response = client.post(
        COLLECTIONS,
        json={
            "customer_id": former.customer_id,
            "amount": 10000,
            "source": "standalone_meeting",
            "collector_user_id": former.id,
            "notes": "Paid to the driver",
        },
        headers=admin_claim_headers,
    )

    assert response.status_code == 400
    assert response.get_json()["errors"] == ["Collector must be an authorized delivery driver"]
    assert every_row(db) == before  # no collection, no new cash session


def test_a_reopened_session_sends_them_nothing(
    client, db, admin_claim_headers, former, second_delivery_driver, sample_user, told
):
    """The cash notice (`StaffService.staff_push_chat_id`) and the cash reminder (`is_former_staff`, its in-app copy
    included) skip former staff: the driver's own reopened session tells them nothing."""
    current_id = second_delivery_driver.id
    second_delivery_driver.telegram_id = "930000302"
    db.session.commit()

    correct(client, admin_claim_headers, former)
    assert told() == {"telegram": [], "in_app": []}

    collect_on_trip(client, admin_claim_headers, sample_user.id, current_id, 70000)
    sent = DriverReconciliationService().send_due_reconciliation_reminders(
        reference_time=get_utc_now() + PAST_THE_WARNING
    )

    assert sent == {"sent": 1, "failed": 0}
    assert told() == {"telegram": [current_id], "in_app": [current_id]}
    detail = session_detail(client, admin_claim_headers, former.session_id)
    assert detail["status"] == "overdue"  # managers still see it


@pytest.mark.parametrize("now", ["profile switched off", "back as an operator only"])
def test_a_driver_who_is_not_former_staff_is_still_told(client, db, admin_claim_headers, checked, told, now):
    """Only former staff are skipped (ruling 18, C17 narrowed). A driver whose profile an admin switched off, or one
    removed and back in another role only, still holds the cash of a reopened session: the notice and the reminder
    (Telegram and in-app) still reach them."""
    if now == "profile switched off":
        # His next trip is still empty and open (the removal closes it for the others); closed, the reopen has
        # nothing to collide with.
        [next_sid] = [
            row.id
            for row in DriverCashSession.query.filter_by(driver_user_id=checked.id)
            if row.id != checked.session_id
        ]
        closed = client.post(
            BASE + f"/sessions/{next_sid}/force-close", json={"reason": "Off this week"}, headers=admin_claim_headers
        )
        assert closed.status_code == 200, closed.get_json()
        person = DeliveryPerson.query.filter_by(user_id=checked.id).one()
        switched = client.put(DRIVER.format(person.id), json={"is_active": False}, headers=admin_claim_headers)
        assert switched.status_code == 200, switched.get_json()
    else:
        remove_from_staff(client, admin_claim_headers, checked.id)
        return_to_staff(client, admin_claim_headers, checked.id, ["operator"])

    correct(client, admin_claim_headers, checked)
    assert told() == {"telegram": [checked.id], "in_app": []}

    sent = DriverReconciliationService().send_due_reconciliation_reminders(
        reference_time=get_utc_now() + PAST_THE_WARNING
    )

    assert sent == {"sent": 1, "failed": 0}
    assert told() == {"telegram": [checked.id, checked.id], "in_app": [checked.id]}


def test_an_order_edit_that_reopens_their_bottle_trip_sends_them_nothing(
    client, db, admin_claim_headers, former, sample_user, big, told  # noqa: F811
):
    """The other reopened notice: one more bottle on an order they delivered reopens the closed trip."""
    driver = db.session.get(User, former.id)
    closed = trip(db, driver, bottles=10, status=DriverBottleSessionStatus.CLOSED)  # SETUP: a trip from before
    order = delivered_order(db, sample_user, [(big, 2)], driver, closed)

    response = client.post(EDIT.format(order.id), json=edit_body(order, {big.id: 3}), headers=admin_claim_headers)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert db.session.get(DriverBottleSession, closed.id).status == DriverBottleSessionStatus.OPEN
    assert told()["telegram"] == []
