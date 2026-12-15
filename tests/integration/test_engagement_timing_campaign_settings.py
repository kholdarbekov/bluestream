"""The engagement knobs that were code constants (spec 2026-12-13, group `engagement`), driven for real.

Each test saves through `PATCH /api/v1/admin/settings` with an admin role-claim token, the way the Settings page does,
then runs the consumer's own entry point: the hourly onboarding sweep and its send task (the reminder times, the
closed sign-up idle time), the daily reason purge task, the reorder run (the usual-gap rule), the admin campaign
endpoints (the "New customers" audience), the bulk-send task (batch size and pause), the daily "AquaCoins expire
soon" task and the public loyalty guide. With no rows saved each knob reads the value its constant had. The
customer bot's address-form switch (ADDRESS_REMINDER_MODE) is driven through the bot's own sweep in
tests/telegram_bot/test_address_form_ladder_reports.py.
"""

import time
from datetime import datetime, timedelta, timezone

import pytest

from business_app.frontend.routes import get_loyalty_handbook_context
from business_app.models.app_setting import AppSetting
from business_app.models.customer_nudge import CustomerNudge
from business_app.models.loyalty import LoyaltyTransaction
from business_app.models.notification import NotificationCampaign, NotificationTemplate
from business_app.models.reorder_reminder import ReorderReminderEvent
from business_app.services.loyalty_service import LoyaltyService
from business_app.services.notification_service import NotificationService
from business_app.services.onboarding_reminders.engine import run_hourly
from business_app.services.reorder_reminders.events import record_event_at
from business_app.tasks.loyalty_tasks import send_points_expiring_soon_reminders
from business_app.tasks.notification_tasks import send_bulk_notification_task
from business_app.tasks.onboarding_reminder_tasks import purge_onboarding_reasons
from business_app.utils.constants import LoyaltyTransactionType
from business_app.utils.timezone_utils import ensure_utc
from shared.send_windows import OUTBOUND, into_window
from shared.settings import get_setting
from tests.integration.nudge_builders import make_nudge
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    only_nudge,
    published_fixture,
)
from tests.integration.reorder_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    customer_with_deliveries,
    make_customer,
    only_lapse,
    run_engine,
    sends_fixture,
)
from tests.integration.test_admin_picked_datetimes_are_instants import _campaign_body, apply_async  # noqa: F401
from tests.integration.test_admin_settings_api import _patch, _rows, admin  # noqa: F401  (fixture)
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

# Each new key and the value its code constant had: what the page shows and every reader gets with no rows saved.
TODAY = {
    "NUDGE_TOUCH_OFFSETS_HOURS": [24, 72],
    "NUDGE_REGISTRATION_CLOSED_IDLE_HOURS": 72,
    "NUDGE_SPACING_HOURS": 24,
    "NUDGE_ACTIVE_NOW_MINUTES": 10,
    "NUDGE_REASON_RETENTION_DAYS": 365,
    "ADDRESS_REMINDER_MODE": "on",
    "CADENCE_SAMPLE_GAPS": 5,
    "CADENCE_MIN_GAP_DAYS": 7,
    "LOYALTY_POINTS_EXPIRING_SOON_DAYS": 7,
    "LOYALTY_GUIDE_EXAMPLE_SPEND_UZS": 50000,
    "NOTIFICATION_CAMPAIGN_NEW_CUSTOMER_DAYS": 30,
    "NOTIFICATION_BULK_BATCH_SIZE": 50,
    "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 1.0,
}

CAMPAIGNS = "/api/v1/admin/notification-campaigns"


def _saved(app, headers, changes):
    response = _patch(app, headers, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


# ------------------------------------------------------------------------------------------ zero rows


def test_with_nothing_saved_every_key_reads_its_former_constant(app, db, admin):  # noqa: F811
    rows = _rows(app, admin)

    for key, today in TODAY.items():
        assert rows[key]["group"] == "engagement", key
        assert (rows[key]["default_value"], rows[key]["effective_value"]) == (today, today), key
        assert get_setting(key) == today, key
    assert rows["ADDRESS_REMINDER_MODE"]["choices"] == ["on", "off"]


# ------------------------------------------------------------------------- refused on save


@pytest.mark.parametrize(
    "changes, key, message",
    [
        (
            {"NUDGE_TOUCH_OFFSETS_HOURS": [72, 24]},
            "NUDGE_TOUCH_OFFSETS_HOURS",
            "The reminder hours must rise, for example 24, 72",
        ),
        ({"NUDGE_TOUCH_OFFSETS_HOURS": [24, 48, 96]}, "NUDGE_TOUCH_OFFSETS_HOURS", "Give 1 to 2 reminder times"),
        ({"NUDGE_TOUCH_OFFSETS_HOURS": []}, "NUDGE_TOUCH_OFFSETS_HOURS", "Give 1 to 2 reminder times"),
        ({"NUDGE_TOUCH_OFFSETS_HOURS": [0, 24]}, "NUDGE_TOUCH_OFFSETS_HOURS", "Must be at least 1"),
        ({"ADDRESS_REMINDER_MODE": "dry_run"}, "ADDRESS_REMINDER_MODE", "Must be one of ['on', 'off']"),
        ({"NUDGE_REASON_RETENTION_DAYS": 10}, "NUDGE_REASON_RETENTION_DAYS", "Must be at least 30"),
        ({"CADENCE_SAMPLE_GAPS": 0}, "CADENCE_SAMPLE_GAPS", "Must be at least 1"),
        ({"NOTIFICATION_BULK_BATCH_SIZE": 5}, "NOTIFICATION_BULK_BATCH_SIZE", "Must be at least 10"),
        ({"NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 6}, "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS", "Must be at most 5"),
    ],
)
def test_a_value_out_of_its_rule_is_refused_and_nothing_is_written(app, db, admin, changes, key, message):  # noqa: F811
    response = _patch(app, admin, changes)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["data"]["errors"][key] == message
    assert AppSetting.query.count() == 0


# ------------------------------------------------------------------------- the onboarding sweep, for real


def _address_reminders_on(app, admin, **more):  # noqa: F811
    _saved(app, admin, {"NUDGE_ADDRESS_MODE": "on", "NUDGE_HOLDOUT_PERCENT": 0, **more})


def test_the_saved_reminder_times_schedule_the_second_address_reminder(app, db, admin, bot, drive):  # noqa: F811
    ali = address_customer(db)
    _address_reminders_on(app, admin, NUDGE_TOUCH_OFFSETS_HOURS=[24, 48])

    drive(at(10, 11, 35))  # opens the row
    drive(at(11, 11, 35))  # touch 1

    row = only_nudge(ali, "address", is_dry_run=False)
    assert [call["payload"]["touch"] for call in bot.calls] == [1]
    assert bot.calls[0]["payload"]["last_touch"] is False
    expected = into_window(OUTBOUND, ensure_utc(row.anchor_at) + timedelta(hours=48))  # 72 h with nothing saved
    assert (row.status, row.touches_sent, ensure_utc(row.next_due_at)) == ("open", 1, ensure_utc(expected))


def test_one_saved_reminder_time_sends_a_single_last_reminder(app, db, admin, bot, drive):  # noqa: F811
    ali = address_customer(db)
    _address_reminders_on(app, admin, NUDGE_TOUCH_OFFSETS_HOURS=[24])

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(ali, "address", is_dry_run=False)
    assert [(call["payload"]["touch"], call["payload"]["last_touch"]) for call in bot.calls] == [(1, True)]
    assert (row.status, row.close_reason, row.touches_sent) == ("closed", "expired", 1)


def _quiet_since_day_8(db):
    """A self-registered Telegram customer with no phone, quiet in the bot since day 8, 09:00: 49.5 hours before
    the day-10 10:35 run."""
    return make_customer(
        db, phone=None, telegram=True, language="en", registration_source="telegram", last_bot_interaction=at(8, 9)
    )


def test_the_saved_idle_time_decides_who_gets_the_closed_sign_up_reminder(app, db, admin, published):  # noqa: F811
    sam = _quiet_since_day_8(db)
    _saved(app, admin, {"NUDGE_REGISTRATION_CLOSED_MODE": "dry_run"})

    run_hourly(now=at(10, 10, 35))
    assert CustomerNudge.query.filter_by(user_id=sam.id).count() == 0  # 49.5 h quiet is under today's 72 h

    _saved(app, admin, {"NUDGE_REGISTRATION_CLOSED_IDLE_HOURS": 48})
    run_hourly(now=at(10, 11, 35))

    row = only_nudge(sam, "registration_closed", is_dry_run=True)  # its one touch simulated at once
    assert ensure_utc(row.anchor_at) == ensure_utc(at(10, 11, 35))


def test_the_daily_purge_keeps_reasons_for_the_saved_period(app, db, admin):  # noqa: F811
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "cart", touches_sent=1)
    now = datetime.now(timezone.utc)
    old = record_event_at(now - timedelta(days=40), user_id=user.id, kind="reason_given", nudge=row, detail="price")
    young = record_event_at(
        now - timedelta(days=20), user_id=user.id, kind="reason_given", nudge=row, detail="delivery_time"
    )
    db.session.commit()
    old_id, young_id = old.id, young.id

    assert purge_onboarding_reasons.run() == 0  # 365 days with nothing saved: both are kept

    _saved(app, admin, {"NUDGE_REASON_RETENTION_DAYS": 30})
    assert purge_onboarding_reasons.run() == 1

    assert {event.id for event in ReorderReminderEvent.query.filter_by(kind="reason_given")} == {young_id}
    assert db.session.get(ReorderReminderEvent, old_id) is None


# ------------------------------------------------------------------------- the reorder run's usual gap


def test_the_saved_usual_gap_rule_is_what_the_reorder_run_records(app, db, admin, sends):  # noqa: F811
    # Delivery-day gaps, newest first: 8, 8, 14, 30. The last five gaps' median is 11; the newest two give 8.
    _ali, orders = customer_with_deliveries(db, (-60, -30, -16, -8, 0))
    _saved(app, admin, {"CADENCE_SAMPLE_GAPS": 2})

    run_engine(17, mode="dry_run")  # 8 x 1.5 = 12 days: lapsed on day 13; 11 x 1.5 would wait until day 17

    assert only_lapse(orders[-1], is_dry_run=True).usual_gap_days == 8


def test_the_saved_floor_lifts_the_usual_gap(app, db, admin, sends):  # noqa: F811
    _ali, orders = customer_with_deliveries(db, (-60, -30, -16, -8, 0))
    _saved(app, admin, {"CADENCE_SAMPLE_GAPS": 2, "CADENCE_MIN_GAP_DAYS": 10})

    run_engine(17, mode="dry_run")  # 10 x 1.5 = 15 days: lapsed on day 16

    assert only_lapse(orders[-1], is_dry_run=True).usual_gap_days == 10


# ------------------------------------------------------------------------- campaigns and bulk sends


def test_the_saved_new_customer_window_is_the_campaign_audience(app, client, db, admin, apply_async):  # noqa: F811
    now = datetime.now(timezone.utc)
    recent = make_customer(db, created_at=now - timedelta(days=5))
    older = make_customer(db, created_at=now - timedelta(days=20))
    make_customer(db, created_at=now - timedelta(days=45))

    def queued_recipients():
        body = _campaign_body(recent.id, target_audience="new_customers", specific_user_ids=[], scheduled_at=None)
        created = client.post(CAMPAIGNS, json=body, headers=admin)
        assert created.status_code == 201, created.get_json()
        campaign_id = created.get_json()["data"]["campaign"]["id"]
        sent = client.post(f"{CAMPAIGNS}/{campaign_id}/send", json={"send_now": True}, headers=admin)
        assert sent.status_code == 200, sent.get_json()
        db.session.expire_all()
        return set(db.session.get(NotificationCampaign, campaign_id).recipient_ids_snapshot)

    assert queued_recipients() == {recent.id, older.id}  # 30 days with nothing saved

    _saved(app, admin, {"NOTIFICATION_CAMPAIGN_NEW_CUSTOMER_DAYS": 10})
    assert queued_recipients() == {recent.id}


class _Sends:
    """`NotificationService.send_notification` with its signature, recording each recipient; reports success."""

    def __init__(self):
        self.recipients = []

    def __call__(self, service, user_id, notification_type, channels=None, template_data=None, priority="normal",
                 template_override=None, campaign_id=None, email_headers=None, language=None):
        self.recipients.append((user_id, notification_type, template_data))
        return {channel.value: {"success": True} for channel in channels or []}


@pytest.fixture
def sends_recorded(monkeypatch):
    recorder = _Sends()
    monkeypatch.setattr(NotificationService, "send_notification", lambda self, *a, **k: recorder(self, *a, **k))
    return recorder


@pytest.fixture
def pauses(monkeypatch):
    slept = []
    monkeypatch.setattr(time, "sleep", slept.append)
    return slept


def test_the_saved_batch_size_and_pause_pace_a_bulk_send(app, db, admin, sends_recorded, pauses):  # noqa: F811
    recipients = list(range(1, 26))

    result = send_bulk_notification_task.run(notification_type="promotional", recipient_ids=recipients,
                                             channels=["in_app"])
    assert (result["successful_sends"], pauses) == (25, [])  # one batch of 50 with nothing saved

    _saved(app, admin, {"NOTIFICATION_BULK_BATCH_SIZE": 10, "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 2.5})
    send_bulk_notification_task.run(notification_type="promotional", recipient_ids=recipients, channels=["in_app"])

    assert pauses == [2.5, 2.5]  # batches of 10, 10, 5
    assert [user_id for user_id, _type, _data in sends_recorded.recipients] == recipients * 2


_PACE_TOO_SLOW = (
    "A bulk send to 10000 customers would pause 999 times for 5 s (4995 s in all); the pauses must stay within "
    "850 s, half the time one send may run. Use bigger batches, a shorter pause or fewer recipients per send"
)


def test_a_pace_whose_pauses_outrun_the_send_time_limit_is_refused(app, db, admin):  # noqa: F811
    """Past its soft time limit the bulk task retries from the first recipient (everyone reached so far is messaged
    twice), so the pauses for the largest list a send may hold must fit in half of it. Each save is checked against
    the others' post-save values, the recipient cap (Security group) included."""
    # Small batches with the longest pause fit the default cap of 1000: 99 pauses x 5 s.
    _saved(app, admin, {"NOTIFICATION_BULK_BATCH_SIZE": 10, "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 5})

    # Raising the cap alone, on the Security section, re-runs the pacing rule: 999 pauses x 5 s.
    response = _patch(app, admin, {"BULK_NOTIFICATION_MAX_RECIPIENTS": 10000})
    assert response.status_code == 400, response.get_data(as_text=True)
    errors = response.get_json()["data"]["errors"]
    both = ("NOTIFICATION_BULK_BATCH_SIZE", "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS")
    assert errors == dict.fromkeys(both, _PACE_TOO_SLOW)
    assert get_setting("BULK_NOTIFICATION_MAX_RECIPIENTS") == 1000

    # Bigger batches in the same save make the larger cap fit: 199 pauses x 4 s.
    _saved(app, admin, {"BULK_NOTIFICATION_MAX_RECIPIENTS": 10000, "NOTIFICATION_BULK_BATCH_SIZE": 50,
                        "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 4})
    assert get_setting("BULK_NOTIFICATION_MAX_RECIPIENTS") == 10000

    # ...and a pause alone that would no longer fit is refused on its own row.
    response = _patch(app, admin, {"NOTIFICATION_BULK_BATCH_PAUSE_SECONDS": 5})
    assert response.status_code == 400, response.get_data(as_text=True)
    assert "NOTIFICATION_BULK_BATCH_PAUSE_SECONDS" in response.get_json()["data"]["errors"]
    assert get_setting("NOTIFICATION_BULK_BATCH_PAUSE_SECONDS") == 4


# ------------------------------------------------------------------------- loyalty


def _lot_expiring_in(db, user, days, points=120):
    lot = LoyaltyTransaction(
        user_id=user.id,
        transaction_type=LoyaltyTransactionType.EARNED,
        points=points,
        remaining_points=points,
        description="lot",
        expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        is_expired=False,
    )
    db.session.add(lot)
    db.session.commit()
    return lot


class _Delivered(_Sends):
    """The send, recorded, reporting the channel `delivered` (a template exists and the provider took it) or not."""

    def __init__(self):
        super().__init__()
        self.delivered = True

    def __call__(self, service, user_id, notification_type, *args, **kwargs):
        super().__call__(service, user_id, notification_type, *args, **kwargs)
        return {"email": {"success": self.delivered}}


@pytest.fixture
def expiry_notices(monkeypatch):
    recorder = _Delivered()
    monkeypatch.setattr(NotificationService, "send_notification", lambda self, *a, **k: recorder(self, *a, **k))
    return recorder


def _told(recorder):
    return [(user_id, data["expiring_points"], data["days_remaining"]) for user_id, _type, data in recorder.recipients]


def test_the_saved_window_decides_who_hears_their_coins_expire_soon(
    app, db, admin, sample_user, expiry_notices  # noqa: F811
):
    _lot_expiring_in(db, sample_user, 10)

    assert send_points_expiring_soon_reminders.run()["total_users"] == 0  # 10 days out: outside today's 7

    _saved(app, admin, {"LOYALTY_POINTS_EXPIRING_SOON_DAYS": 14})
    result = send_points_expiring_soon_reminders.run()

    assert (result["total_users"], result["sent_count"]) == (1, 1)
    ((user_id, notification_type, data),) = expiry_notices.recipients
    # The real days left (10), not the window (14).
    assert (user_id, notification_type, data["expiring_points"], data["days_remaining"]) == (
        sample_user.id,
        "points_expiring_soon",
        120,
        10,
    )


def test_each_expiring_batch_is_told_once_with_its_real_days_left(
    app, db, sample_user, expiry_notices  # noqa: F811
):
    """Owner decision 14: one notice per batch (the coins expiring on one day), not one every day until they go."""
    _lot_expiring_in(db, sample_user, 3, points=50)
    _lot_expiring_in(db, sample_user, 3, points=70)  # the same day: the same batch

    for _daily_run in range(3):
        send_points_expiring_soon_reminders.run()

    assert _told(expiry_notices) == [(sample_user.id, 120, 3)]

    # A batch expiring on another day is its own notice; the one already told stays quiet.
    _lot_expiring_in(db, sample_user, 6, points=30)
    result = send_points_expiring_soon_reminders.run()

    assert (result["sent_count"], result["already_sent"]) == (1, 1)
    assert _told(expiry_notices) == [(sample_user.id, 120, 3), (sample_user.id, 30, 6)]


def test_a_notice_no_channel_delivered_is_tried_again_next_run(
    app, db, sample_user, expiry_notices  # noqa: F811
):
    """Template-gated as before: with no `points_expiring_soon` template nothing reaches the customer, and the batch
    is not marked told, so it is announced once a send does go out."""
    _lot_expiring_in(db, sample_user, 2)
    expiry_notices.delivered = False

    assert send_points_expiring_soon_reminders.run()["sent_count"] == 0

    expiry_notices.delivered = True
    assert send_points_expiring_soon_reminders.run()["sent_count"] == 1
    assert send_points_expiring_soon_reminders.run()["sent_count"] == 0
    assert _told(expiry_notices) == [(sample_user.id, 120, 2)] * 2


def test_only_the_coins_still_unspent_are_announced_and_a_spent_batch_never_is(
    app, db, sample_user, expiry_notices  # noqa: F811
):
    """2b follow-up 4: the notice quotes what is left of each batch after spending, and a batch spent in full is
    never announced. The spend goes through the real redemption (`deduct_points`), which draws the oldest lots
    first."""
    _lot_expiring_in(db, sample_user, 3, points=50)  # oldest: spent in full below
    _lot_expiring_in(db, sample_user, 5, points=70)  # spent 30 of it below
    legacy = _lot_expiring_in(db, sample_user, 5, points=25)  # a pre-ledger lot: no remainder stored, read as 25
    legacy.remaining_points = None
    db.session.commit()

    LoyaltyService().deduct_points(sample_user.id, 80, "Spend", skip_notification=True)

    result = send_points_expiring_soon_reminders.run()

    assert (result["total_users"], result["sent_count"], result["already_sent"]) == (1, 1, 0)
    assert _told(expiry_notices) == [(sample_user.id, 40 + 25, 5)]  # nothing for the day-3 batch

    # Still one notice per batch: later runs neither repeat the day-5 batch nor announce the spent day-3 one.
    for _daily_run in range(2):
        assert send_points_expiring_soon_reminders.run()["sent_count"] == 0
    assert _told(expiry_notices) == [(sample_user.id, 65, 5)]


@pytest.fixture
def brevo(app, monkeypatch):
    """The real `send_notification` (channel choice, template lookup, render, Brevo call), only the POST faked."""
    with live_send_path(app, monkeypatch, bot_url="https://t.me/test_bot") as post:
        yield post


def _brevo_bodies(post):
    return [call.kwargs["json"] for call in post.call_args_list if call.args and call.args[0] == BREVO_URL]


def test_through_the_real_send_a_batch_is_held_until_a_template_exists_then_emailed_once(
    app, db, sample_user, brevo  # noqa: F811
):
    """The task's "delivered" test read against what the real send returns: with no `points_expiring_soon` template
    (none is shipped, in a file or the built-in defaults) nothing goes out and the batch stays untold; once a template
    row exists the batch is emailed exactly once, quoting the real days left."""
    _lot_expiring_in(db, sample_user, 4)

    assert send_points_expiring_soon_reminders.run()["sent_count"] == 0
    assert _brevo_bodies(brevo) == []

    db.session.add(
        NotificationTemplate(
            name="points_expiring_soon_email",
            notification_type="points_expiring_soon",
            channel="email",
            subject="Your AquaCoins expire soon",
            content="<p>{expiring_points} AquaCoins expire in {days_remaining} days.</p>",
            is_active=True,
        )
    )
    db.session.commit()

    assert [send_points_expiring_soon_reminders.run()["sent_count"] for _daily_run in range(2)] == [1, 0]
    (body,) = _brevo_bodies(brevo)
    assert body["to"][0]["email"] == sample_user.email
    assert "<p>120 AquaCoins expire in 4 days.</p>" in body["htmlContent"]


def test_the_saved_example_purchase_is_the_guides_worked_example(app, db, admin):  # noqa: F811
    with app.test_request_context("/loyalty-guide"):
        assert get_loyalty_handbook_context()["example"]["spend"] == 50000

    _saved(app, admin, {"LOYALTY_GUIDE_EXAMPLE_SPEND_UZS": 80000})

    assert app.test_client(use_cookies=False).get("/loyalty-guide").status_code == 200
    with app.test_request_context("/loyalty-guide"):
        example = get_loyalty_handbook_context()["example"]
    assert (example["spend"], example["spend_display"]) == (80000, "80 000")
