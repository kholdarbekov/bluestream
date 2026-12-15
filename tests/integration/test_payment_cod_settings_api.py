"""Settings > Payments (chunk 3: cash on delivery and driver cash), driven the way the admin UI drives it —
`PATCH /api/v1/admin/settings` with an admin token — and then through each value's real consumer:

* the COD debt cap: the customer's payment menu (`GET /api/v1/payments/methods`) and the order write guard
  (`POST /api/v1/orders/`) follow COD_ACTIVE_DEBT_LIMIT / COD_DEBT_AMOUNT_THRESHOLD together, and the refusal names
  the admin's amount;
* the driver's cash-on-hand flags (admin collection route -> session detail) follow the two cash thresholds, and the
  escalation may never be set below the warning;
* a new cash session's due date follows COD_RECONCILIATION_WARNING_DAYS;
* the reminder sweep (the Celery task as Celery runs it) spaces reminders by COD_REMINDER_INTERVAL_MINUTES, and beat
  rebuilds the reminder schedule from it (DBBackedScheduler restarts itself);
* the admin's collected-cash correction (`/collected-cash/preview`) closes after CASH_EDIT_WINDOW_HOURS.

With no override row every value is what the code used before. Only external I/O is replaced: the outbound
notifications, beat's `os._exit` and its schedule-file flush.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from celery.schedules import crontab

from business_app.models.delivery import Delivery
from business_app.models.payment import DriverCashSession
from business_app.tasks import payment_tasks
from shared.settings import get_setting
from tests.integration._prepayment_payout_helpers import collect_on_trip, session_detail, stored
from tests.integration.test_admin_collected_cash_edit import seeded_cod  # noqa: F401  (fixture)
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_beat_settings_reload import BeatExited, celery_module, scheduler  # noqa: F401
from tests.integration.test_driver_expense_reminders import driver, notified, shipped_copy  # noqa: F401
from tests.unit._scope_money_helpers import delivered_cod_order

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"
REMINDER_ENTRY = "send-cod-reconciliation-reminders"

# Today's values (shared/business_config.py, business_app/config/base.py): zero rows must keep exactly these.
ZERO_ROWS = {
    "COD_ACTIVE_DEBT_LIMIT": 2,
    "COD_DEBT_AMOUNT_THRESHOLD": 10000,
    "COD_CASH_WARNING_THRESHOLD_UZS": 200000,
    "COD_CASH_ESCALATION_THRESHOLD_UZS": 400000,
    "COD_RECONCILIATION_WARNING_DAYS": 7,
    "COD_REMINDER_INTERVAL_MINUTES": 60,
    "CASH_EDIT_WINDOW_HOURS": 72,
}


def _save(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _reset(app, admin, keys):  # noqa: F811
    response = app.test_client(use_cookies=False).post(RESET, json={"keys": keys}, headers=admin)
    assert response.status_code == 200, response.get_data(as_text=True)


def test_zero_rows_keep_todays_values(app, db):
    with app.app_context():
        assert {key: get_setting(key) for key in ZERO_ROWS} == ZERO_ROWS
        # The backend readers go through app.config; with no row it is the config class's value.
        for key in ("COD_CASH_WARNING_THRESHOLD_UZS", "COD_RECONCILIATION_WARNING_DAYS", "CASH_EDIT_WINDOW_HOURS"):
            assert app.config[key] == ZERO_ROWS[key]


# --------------------------------------------------------------------------- the COD debt cap


def _cash_is_offered(client, headers):
    response = client.get("/api/v1/payments/methods", headers=headers)
    assert response.status_code == 200, response.get_json()
    body = response.get_json()["data"]
    return any(m["method"] == "cash" for m in body["available_methods"]), body["payment_restrictions"]


def _post_cash_order(app, headers, product_id, address_id):
    return app.test_client().post(
        "/api/v1/orders/",
        json={
            "items": [{"product_id": product_id, "quantity": 2}],
            "delivery_address_id": address_id,
            "payment_method": "cash",
        },
        headers=headers,
    )


def test_the_offer_and_the_write_guard_follow_the_admins_debt_cap(
    app, db, client, admin, sample_user, sample_product, user_address, auth_headers  # noqa: F811
):
    sample_user.phone_verified_at = datetime.now(UTC)
    db.session.commit()
    for _ in range(2):
        delivered_cod_order(db, sample_user, total=Decimal("6000.00"))  # 12 000 owed on 2 orders

    # Zero rows: 2 orders and 12 000 > 10 000, so cash is off on both surfaces.
    offered, restrictions = _cash_is_offered(client, auth_headers)
    assert (offered, restrictions["cod_restricted"]) == (False, True)
    refused = _post_cash_order(app, auth_headers, sample_product.id, user_address.id)
    assert refused.status_code == 400, refused.get_json()
    assert "(limit: 10,000 so'm)" in refused.get_json()["message"]

    # A higher amount: 12 000 is no longer above it, so cash is offered AND accepted.
    _save(app, admin, {"COD_DEBT_AMOUNT_THRESHOLD": 15000})
    offered, restrictions = _cash_is_offered(client, auth_headers)
    assert (offered, restrictions["cod_restricted"]) == (True, False)
    accepted = _post_cash_order(app, auth_headers, sample_product.id, user_address.id)
    assert accepted.status_code == 201, accepted.get_json()

    # A lower amount but three orders needed: the count arm is not met.
    _save(app, admin, {"COD_DEBT_AMOUNT_THRESHOLD": 5000, "COD_ACTIVE_DEBT_LIMIT": 3})
    offered, restrictions = _cash_is_offered(client, auth_headers)
    assert (offered, restrictions["cod_restricted"]) == (True, False)

    # Back to two orders: both arms fire, and the refusal names the admin's amount, not the shipped one.
    _save(app, admin, {"COD_ACTIVE_DEBT_LIMIT": 2})
    offered, restrictions = _cash_is_offered(client, auth_headers)
    assert (offered, restrictions["cod_restricted"]) == (False, True)
    refused = _post_cash_order(app, auth_headers, sample_product.id, user_address.id)
    assert refused.status_code == 400, refused.get_json()
    assert "(limit: 5,000 so'm)" in refused.get_json()["message"]


# --------------------------------------------------------------------------- driver cash on hand


def test_the_cash_on_hand_flags_follow_the_admins_thresholds(
    app, db, client, admin, admin_claim_headers, sample_user, delivery_driver  # noqa: F811
):
    trip = collect_on_trip(client, admin_claim_headers, sample_user.id, delivery_driver.id, 250000)
    assert session_detail(client, admin_claim_headers, trip)["risk_flags"] == ["cash_on_hand_warning"]

    _save(app, admin, {"COD_CASH_WARNING_THRESHOLD_UZS": 300000, "COD_CASH_ESCALATION_THRESHOLD_UZS": 600000})
    collect_on_trip(client, admin_claim_headers, sample_user.id, delivery_driver.id, 10000)  # 260 000 held
    assert session_detail(client, admin_claim_headers, trip)["risk_flags"] == []

    _save(app, admin, {"COD_CASH_WARNING_THRESHOLD_UZS": 100000, "COD_CASH_ESCALATION_THRESHOLD_UZS": 270000})
    collect_on_trip(client, admin_claim_headers, sample_user.id, delivery_driver.id, 10000)  # 270 000 held
    assert session_detail(client, admin_claim_headers, trip)["risk_flags"] == ["cash_on_hand_escalation"]


def test_the_escalation_can_never_sit_below_the_warning(app, db, admin):  # noqa: F811
    below = _patch(app, admin, {"COD_CASH_ESCALATION_THRESHOLD_UZS": 150000})
    assert below.status_code == 400, below.get_data(as_text=True)
    assert below.get_json()["data"]["errors"] == {
        "COD_CASH_ESCALATION_THRESHOLD_UZS": "Must not be lower than the cash-on-hand warning amount"
    }

    # Raising the warning past the saved escalation re-checks the escalation (depends_on) and writes nothing.
    past = _patch(app, admin, {"COD_CASH_WARNING_THRESHOLD_UZS": 500000})
    assert past.status_code == 400, past.get_data(as_text=True)
    assert set(past.get_json()["data"]["errors"]) == {"COD_CASH_ESCALATION_THRESHOLD_UZS"}
    with app.app_context():
        assert get_setting("COD_CASH_WARNING_THRESHOLD_UZS") == 200000

    _save(app, admin, {"COD_CASH_WARNING_THRESHOLD_UZS": 500000, "COD_CASH_ESCALATION_THRESHOLD_UZS": 500000})


# --------------------------------------------------------------------------- the session's due date and reminders


def test_a_new_cash_session_is_due_after_the_admins_days(
    app, db, client, admin, admin_claim_headers, sample_user, delivery_driver  # noqa: F811
):
    _save(app, admin, {"COD_RECONCILIATION_WARNING_DAYS": 3})

    trip = collect_on_trip(client, admin_claim_headers, sample_user.id, delivery_driver.id, 50000)

    session = stored(db, trip)
    assert session.warning_due_at - session.session_started_at == timedelta(days=3)


def _overdue_and_reminded(db, session_id, minutes_ago):
    """Past its due date, last reminded `minutes_ago`: the reminder sweep decides by the interval alone."""
    session = db.session.get(DriverCashSession, session_id)
    session.session_started_at = datetime.now(UTC) - timedelta(days=8)
    session.warning_due_at = datetime.now(UTC) - timedelta(days=1)
    session.submission_due_at = session.warning_due_at
    session.last_cash_activity_at = datetime.now(UTC) - timedelta(days=8)
    session.last_reminder_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    db.session.commit()


def test_the_reminder_sweep_spaces_reminders_by_the_admins_interval(
    app, db, client, admin, admin_claim_headers, sample_user, driver, notified, shipped_copy  # noqa: F811
):
    trip = collect_on_trip(client, admin_claim_headers, sample_user.id, driver.id, 420000)
    _overdue_and_reminded(db, trip, minutes_ago=90)

    _save(app, admin, {"COD_REMINDER_INTERVAL_MINUTES": 120})
    reminded = payment_tasks.send_cod_reconciliation_reminders.run()
    assert (reminded["sent"], reminded["failed"]) == (0, 0)
    assert notified.telegram == []

    # Zero rows again (60 min): 90 minutes since the last reminder is enough.
    _reset(app, admin, ["COD_REMINDER_INTERVAL_MINUTES"])
    reminded = payment_tasks.send_cod_reconciliation_reminders.run()
    assert (reminded["sent"], reminded["failed"]) == (1, 0)
    assert [message["user_id"] for message in notified.telegram] == [driver.id]
    # The copy names no day count: the due date is an admin setting, not "7+ days".
    assert "open too long" in notified.telegram[0]["body"] and "7+" not in notified.telegram[0]["body"]


def test_beat_rebuilds_the_reminder_schedule_from_the_admins_interval(
    app, db, admin, celery_module, scheduler  # noqa: F811
):
    assert celery_module.make_celery(app).conf.beat_schedule[REMINDER_ENTRY]["schedule"] == crontab(minute=0)

    data = _save(app, admin, {"COD_REMINDER_INTERVAL_MINUTES": 15})
    assert data["restart_required"] == [], "beat restarts itself; the admin restarts nothing"
    with pytest.raises(BeatExited):
        scheduler.sync()
    assert scheduler.exits == [0]
    assert celery_module.make_celery(app).conf.beat_schedule[REMINDER_ENTRY]["schedule"] == crontab(minute="*/15")

    # 60 and above: hourly at :00, the per-session check keeps the longer spacing (test above).
    _save(app, admin, {"COD_REMINDER_INTERVAL_MINUTES": 180})
    assert celery_module.make_celery(app).conf.beat_schedule[REMINDER_ENTRY]["schedule"] == crontab(minute=0)


# --------------------------------------------------------------------------- the collected-cash correction window


def test_the_collected_cash_correction_closes_after_the_admins_window(
    app, db, client, admin, seeded_cod  # noqa: F811
):
    delivery = Delivery.query.filter_by(order_id=seeded_cod.id).one()
    delivery.actual_delivery_time = datetime.now(UTC) - timedelta(hours=10)
    db.session.commit()
    preview_url = f"/api/v1/admin/orders/{seeded_cod.id}/collected-cash/preview"

    # Zero rows: 72 h, so 10 h after delivery the correction is open.
    opened = client.post(preview_url, json={"new_amount": 60000}, headers=admin)
    assert opened.status_code == 200, opened.get_json()
    assert opened.get_json()["data"]["is_editable"] is True

    _save(app, admin, {"CASH_EDIT_WINDOW_HOURS": 6})
    closed = client.post(preview_url, json={"new_amount": 60000}, headers=admin)
    assert closed.status_code == 200, closed.get_json()
    data = closed.get_json()["data"]
    assert data["is_editable"] is False
    assert any(reason.startswith("cash_edit_window_expired") and "window is 6h" in reason
               for reason in data["blocking_reasons"])
