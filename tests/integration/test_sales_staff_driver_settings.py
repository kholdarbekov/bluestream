"""Settings group `sales_staff`, the driver, driver-expense and bottle knobs (spec 2026-12-13):
DRIVER_CASH_MISMATCH_WINDOW_DAYS / _MIN_SESSIONS, DRIVER_EXPENSE_DIGEST_AFTER_HOURS, DRIVER_EXPENSE_DECIDED_SHOWN,
DRIVER_EXPENSE_RECENT_CLOSED_TRIPS, BOTTLE_SESSION_ENFORCEMENT_STRICT, TRYOUT_RETURN_DUE_DAYS and
TRYOUT_DUE_SOON_DAYS. A driver has no delivery limit any more (owner decision 16, 2026-12-14): the admin reassign lost
its cap, and the "default delivery limit for a new driver" setting went with it.

Each was a code literal (`timedelta(days=7)` and `>= 2` in the risk flags, `shared/business_config.py` constants, a
module constant, TryoutService class attributes) or a Flask config value read with a per-site fallback. Each is saved
here through the real `PATCH /api/v1/admin/settings` with an admin token and read back through the route its consumer
calls: the admin driver create and reassign routes, the cash session detail,
the daily Slack digest task, the staff bot's My expenses read, the admin claim dialog, the staff bot's status tap and
the try-out hand-off plus the admin try-out read. With no override row each behaves exactly as before.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.tryout import TryoutTask
from business_app.tasks.staff_tasks import driver_expense_digest
from shared.enums import DeliveryStatus
from shared.settings import REGISTRY, get_setting
from tests.integration._driver_expense_helpers import admin_detail, claim, insert_expense, my_expenses
from tests.integration._prepayment_payout_helpers import collect_on_trip, session_detail
from tests.integration.test_admin_delivery_page_actions import REASSIGN, ROUTE_PUSH, _row
from tests.integration.test_admin_settings_api import CLIENT, _client, _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_driver_expense_admin_read_api import _closed_trip
from tests.integration.test_driver_expense_slack_alerts import labels, posts  # noqa: F401  (fixtures)
from tests.integration.test_tryout_handoff_trip_units import HANDOFF, _handoff_task_id
from tests.integration.trip_unit_builders import big, driver, staff_headers, trip  # noqa: F401  (fixtures)
from tests.unit.test_staff_error_endpoints import _assigned_delivery, _driver, _headers, _order_with_bottles

pytestmark = pytest.mark.integration

# Each key and the literal its readers used before it became a setting.
TODAY = {
    "DRIVER_CASH_MISMATCH_WINDOW_DAYS": 7,
    "DRIVER_CASH_MISMATCH_MIN_SESSIONS": 2,
    "DRIVER_EXPENSE_DIGEST_AFTER_HOURS": 24,
    "DRIVER_EXPENSE_DECIDED_SHOWN": 10,
    "DRIVER_EXPENSE_RECENT_CLOSED_TRIPS": 2,
    "TRYOUT_RETURN_DUE_DAYS": 14,
    "TRYOUT_DUE_SOON_DAYS": 2,
}
DELIVERY_PERSONS = "/api/v1/admin/staff/delivery-persons"
TRYOUT = "/api/v1/admin/tryouts/{}"


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


# ── zero rows: nothing changes ────────────────────────────────────────────


@pytest.mark.parametrize("key", sorted(TODAY))
def test_with_no_override_each_setting_is_the_literal_its_readers_used(app, key):
    definition = REGISTRY[key]
    assert definition.group == "sales_staff"
    assert definition.default() == TODAY[key] == get_setting(key)
    definition.check(definition.coerce(definition.to_json(definition.default())))  # today's value is in bounds


def test_strict_bottle_trips_default_to_the_environments_flask_config(app):
    with app.app_context():
        assert get_setting("BOTTLE_SESSION_ENFORCEMENT_STRICT") is dict.__getitem__(
            app.config, "BOTTLE_SESSION_ENFORCEMENT_STRICT"
        )




# ── no driver delivery limit (owner decision 16) ──────────────────────


def _create_driver(app, admin, phone):  # noqa: F811
    """The admin Delivery persons page's create (the body DeliveryPersons.js sends: it has no limit field)."""
    response = _client(app).post(
        DELIVERY_PERSONS,
        json={"full_name": "New Driver", "phone": phone, "email": None, "vehicle_type": None, "vehicle_number": None},
        headers=admin,
    )
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()["data"]["delivery_person"]


def test_the_driver_limit_setting_is_gone_and_a_new_driver_gets_no_limit(app, db, admin):  # noqa: F811
    assert "STAFF_MAX_ACTIVE_DELIVERIES" not in REGISTRY
    assert "STAFF_MAX_ACTIVE_DELIVERIES" not in _ok(_client(app).get(CLIENT, headers=admin)).get_json()["data"]
    refused = _patch(app, admin, {"STAFF_MAX_ACTIVE_DELIVERIES": 5})
    assert refused.status_code == 400
    assert refused.get_json()["data"]["errors"] == {"STAFF_MAX_ACTIVE_DELIVERIES": "Unknown setting"}

    created = _create_driver(app, admin, "+998901777001")
    assert DeliveryPerson.query.filter_by(user_id=created["user_id"]).one().max_concurrent_deliveries is None


def test_an_admin_reassign_has_no_cap_like_a_self_claim(
    app, client, db, admin, sample_user, delivery_driver, second_delivery_driver  # noqa: F811
):
    """The receiving driver already holds more deliveries than any limit he ever had (his own 1, the old default 3):
    the admin's reassign still goes through, as his own claim would."""
    profile = DeliveryPerson.query.filter_by(user_id=second_delivery_driver.id).one()
    profile.max_concurrent_deliveries = 1  # SETUP ONLY: an old row's limit, which nothing reads any more
    db.session.commit()
    for number in range(4):
        _row(db, sample_user, f"ORD-NOCAP-HELD-{number}", DeliveryStatus.ASSIGNED, driver_id=second_delivery_driver.id)
    moving = _row(db, sample_user, "ORD-NOCAP-MOVE", DeliveryStatus.ASSIGNED, driver_id=delivery_driver.id)

    with patch(ROUTE_PUSH):
        _ok(client.put(f"{REASSIGN}/{moving.id}", json={"new_delivery_person_id": second_delivery_driver.id},
                       headers=admin))
    db.session.expire_all()
    assert db.session.get(Delivery, moving.id).delivery_person_id == second_delivery_driver.id


# ── the repeated cash mismatch rule ───────────────────────────────────────


def test_the_repeated_mismatch_flag_follows_the_saved_count_and_window(
    app, client, db, admin, admin_claim_headers, sample_user, second_delivery_driver  # noqa: F811
):
    driver = second_delivery_driver
    three_days_ago = datetime.now(UTC) - timedelta(days=3)
    _closed_trip(db, driver, "mismatch", "-20000.00", three_days_ago)
    _closed_trip(db, driver, "mismatch", "-10000.00", three_days_ago + timedelta(hours=10))
    sid = collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 100000)

    def flagged():
        return "repeated_mismatch_pattern" in session_detail(client, admin_claim_headers, sid)["risk_flags"]

    assert flagged()  # two mismatches in seven days, as before

    _ok(_patch(app, admin, {"DRIVER_CASH_MISMATCH_MIN_SESSIONS": 3}))
    assert not flagged()

    _ok(_patch(app, admin, {"DRIVER_CASH_MISMATCH_MIN_SESSIONS": 2, "DRIVER_CASH_MISMATCH_WINDOW_DAYS": 2}))
    assert not flagged()  # both mismatches started three days ago

    _ok(_patch(app, admin, {"DRIVER_CASH_MISMATCH_WINDOW_DAYS": 4}))
    assert flagged()


# ── driver expenses ───────────────────────────────────────────────────────


def test_the_daily_digest_lists_claims_after_the_saved_wait_and_says_it(
    app, client, db, admin, labels, posts, admin_claim_headers, sample_user, second_delivery_driver  # noqa: F811
):
    driver = second_delivery_driver
    sid = collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)
    now = datetime.now(UTC)
    three_hours = insert_expense(db, sid, driver.id, 50000, submitted_at=now - timedelta(hours=3))
    assert driver_expense_digest.run() == 0 and posts == []  # the old 24 h wait

    _ok(_patch(app, admin, {"DRIVER_EXPENSE_DIGEST_AFTER_HOURS": 2}))

    assert driver_expense_digest.run() == 1
    lines = posts[0].split("\n")
    assert lines[0] == "⏳ *Driver expenses waiting over 2 h* — 1"
    assert lines[1].startswith(f"#{three_hours} ") and lines[1].endswith("waiting 3 h")


def test_my_expenses_shows_the_saved_number_of_finished_claims(
    app, client, db, admin, admin_claim_headers, sample_user, second_delivery_driver  # noqa: F811
):
    driver = second_delivery_driver
    sid = collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)
    start = datetime.now(UTC) - timedelta(days=1)
    ids = [
        insert_expense(db, sid, driver.id, 1000, status="rejected", decided_at=start + timedelta(minutes=n))
        for n in range(4)
    ]

    status, body = my_expenses(client, app, driver)
    assert status == 200 and [r["id"] for r in body["data"]["decided"]] == ids[::-1]  # 4 < the old 10

    _ok(_patch(app, admin, {"DRIVER_EXPENSE_DECIDED_SHOWN": 2}))

    status, body = my_expenses(client, app, driver)
    assert status == 200 and [r["id"] for r in body["data"]["decided"]] == [ids[3], ids[2]]


def test_the_claim_dialog_lists_the_saved_number_of_closed_trips(
    app, client, db, admin, admin_claim_headers, sample_user, second_delivery_driver  # noqa: F811
):
    driver = second_delivery_driver
    trips = [
        _closed_trip(db, driver, "verified", "0.00", datetime(2026, 11, day, 4, tzinfo=UTC)) for day in (10, 12, 14)
    ]
    collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)
    status, answer = claim(client, app, driver, 150000)
    assert status == 201, answer
    expense_id = answer["data"]["expense"]["id"]

    def listed():
        warnings = admin_detail(client, admin_claim_headers, expense_id)["warnings"]
        return [row["session_id"] for row in warnings["recent_closed_trips"]]

    assert listed() == [trips[2], trips[1]]  # the old two

    _ok(_patch(app, admin, {"DRIVER_EXPENSE_RECENT_CLOSED_TRIPS": 3}))
    assert listed() == [trips[2], trips[1], trips[0]]


# ── strict bottle trips ───────────────────────────────────────────────────


def test_a_saved_strict_mode_refuses_a_pick_up_without_a_bottle_trip(
    app, client, db, admin, sample_user, sample_product  # noqa: F811
):
    """No bottle trip at all: lenient (the test config's value) lets Picked up through, strict refuses it."""
    assert dict.__getitem__(app.config, "BOTTLE_SESSION_ENFORCEMENT_STRICT") is False
    driver_user = _driver(db, "+998901777010")
    first = _assigned_delivery(db, _order_with_bottles(db, sample_user, sample_product, quantity=1), driver_user)
    second = _assigned_delivery(db, _order_with_bottles(db, sample_user, sample_product, quantity=1), driver_user)

    def tap(delivery):
        return client.put(
            f"/api/v1/staff/delivery/{delivery.id}/status",
            headers=_headers(app, driver_user.id),
            json={"status": "picked_up"},
        )

    assert tap(first).status_code == 200

    _ok(_patch(app, admin, {"BOTTLE_SESSION_ENFORCEMENT_STRICT": True}))

    refused = tap(second)
    assert refused.status_code == 400, refused.get_data(as_text=True)
    assert refused.get_json()["error_code"] == "BOTTLE_SESSION_REQUIRED"


# ── try-outs ──────────────────────────────────────────────────────────────


def test_a_handoff_sets_the_saved_return_due_and_due_soon_follows_its_setting(
    app, client, db, admin, driver, big  # noqa: F811
):
    trip(db, driver, bottles=5)
    task_id = _handoff_task_id(db, driver, [(big, 1)])
    tryout_id = db.session.get(TryoutTask, task_id).tryout_id

    _ok(_patch(app, admin, {"TRYOUT_RETURN_DUE_DAYS": 5}))
    with app.app_context():
        headers = staff_headers(driver)
    _ok(client.post(HANDOFF.format(task_id), json={}, headers=headers))

    def read():
        return _ok(client.get(TRYOUT.format(tryout_id), headers=admin)).get_json()["data"]["tryout"]

    tryout = read()
    due = datetime.fromisoformat(tryout["return_due_at"])
    due = due if due.tzinfo else due.replace(tzinfo=UTC)
    handed = datetime.fromisoformat(tryout["handoff_completed_at"])
    handed = handed if handed.tzinfo else handed.replace(tzinfo=UTC)
    assert due - handed == timedelta(days=5)
    assert tryout["pickup_state"] == "not_due"  # 5 days away, the old 2-day "due soon"

    _ok(_patch(app, admin, {"TRYOUT_DUE_SOON_DAYS": 6}))
    assert read()["pickup_state"] == "due_soon"
