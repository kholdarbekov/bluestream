"""Sending one touch of a backend reminder kind (plan 2026-12-10 Task 13; spec §7.3, §8, §10.5; contract C-10).

`send_touch` is the send task's whole body: the pinned refusals, the row lock, `evaluate`'s answer, then one
channel through `customer_notices.send_nudge`. Only the bot webhook transport and Brevo's HTTP POST are faked.
"""

import json
import os
from datetime import timedelta, timezone
from pathlib import Path

import pytest
import requests
from flask import current_app

from business_app.services import customer_notices
from business_app.services.onboarding_reminders import messaging
from business_app.services.customer_notices import send_nudge
from business_app.services.email_template_service import get_email_template_service
from business_app.services.onboarding_reminders.messaging import send_touch
from business_app.services.reorder_reminders.tokens import unsubscribe_headers, unsubscribe_url
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import OrderStatus
from shared.redis_keyspace import KEYSPACE_TIERS, REORDER_REMINDER_CLAIM_TTL_SECONDS, RedisKeyspace, RedisUsageTier
from shared.send_windows import OUTBOUND, into_window
from tests.integration.customer_notice_builders import BOT_URL, CONTRACT_KEYS
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    BOT_BLOCKED,
    address_customer,
    at,
    bot_fixture,
    event_rows,
    make_customer,
    make_nudge,
    nudge_email_claims_fixture,
    nudge_modes_fixture,
)
from tests.integration.reorder_reminder_builders import NO_ADDRESS, live_order, store_fixture  # noqa: F401
from tests.notification_send_fakes import BREVO_URL, live_send_path

NOW = at(11, 10, 40)

# The three nudge payloads as the backend sends them, which the bot's webhook test replays
# (tests/telegram_bot/test_webhook_nudge_notice.py). Written by `test_the_nudge_payloads_fixture_is_what_the_backend_sends`;
# regenerate with UPDATE_CUSTOMER_NOTICE_FIXTURES=1.
NUDGE_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "customer_notices" / "nudges.json"
UPDATE_NUDGE_FIXTURE = os.environ.get("UPDATE_CUSTOMER_NOTICE_FIXTURES") == "1"
# The run's own ids are pinned to stand-ins in the fixture (the database hands out new ones each run).
_FIXTURE_IDS = {"nudge_registration_closed": 11, "nudge_address": 12, "nudge_cart": 13}
_FIXTURE_TELEGRAM_ID = "810000001"

# The last-touch lines (master Global Constraints, verbatim in English; uz/ru NATIVE-READ in the Task 13 brief).
LAST_LINE = {
    "nudge_address": {
        "en": "We'll stop reminding you about this now.",
        "ru": "Больше не будем напоминать об этом.",
        "uz": "Bu haqda endi eslatmaymiz.",
    },
    "nudge_cart": {
        "en": "We won't remind you about this cart again; it stays saved.",
        "ru": "Больше не будем напоминать об этой корзине — она сохранена.",
        "uz": "Bu savat haqida boshqa eslatmaymiz — u saqlanib qoladi.",
    },
}


@pytest.fixture(autouse=True)
def _all_kinds_on(nudge_modes):
    nudge_modes(address="on", cart="on", registration_closed="on")


@pytest.fixture(autouse=True)
def _claims_never_reach_shared_redis(nudge_email_claims):
    """Every test here may reach a reminder email; its (nudge, touch) claim goes to a `FakeRedis`."""


@pytest.fixture(name="ali")
def ali_fixture(db):
    return address_customer(db)


@pytest.fixture(name="row")
def row_fixture(db, ali):
    return make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))


def _due_utc(row):
    return ensure_utc(row.next_due_at) if row.next_due_at is not None else None


def test_address_touch_sends_the_exact_telegram_payload(db, bot, ali, row):
    assert send_touch(row.id, 1, now=NOW) == "sent"

    assert bot.calls == [
        {
            "endpoint": "/internal/customer-notice",
            "request_id": f"nudge-{row.id}-1",
            "payload": {
                "notice_id": f"nudge-{row.id}-1",
                "kind": "nudge_address",
                "telegram_id": ali.telegram_id,
                "language": "en",
                "nudge_id": row.id,
                "touch": 1,
                "last_touch": False,
                "step": "address",
                "remaining": ["address", "order"],
            },
        }
    ]
    assert set(bot.calls[0]["payload"]) == CONTRACT_KEYS["nudge_address"]
    assert event_rows(row)[-1] == ("reminder_sent", 1, "telegram", None)
    assert (row.touches_sent, row.status) == (1, "open")
    assert _due_utc(row) == into_window(OUTBOUND, ensure_utc(row.anchor_at) + timedelta(hours=72))


def test_touch_two_has_its_own_notice_id_and_closes_the_episode(db, bot, ali):
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), touches_sent=1, next_due_at=at(13, 10, 35))

    assert send_touch(row.id, 2, now=at(13, 10, 40)) == "sent"

    assert bot.calls[0]["request_id"] == f"nudge-{row.id}-2"
    assert bot.calls[0]["payload"]["notice_id"] == f"nudge-{row.id}-2"
    assert bot.calls[0]["payload"]["last_touch"] is True
    assert event_rows(row)[-2:] == [("reminder_sent", 2, "telegram", None), ("closed", None, None, "expired")]
    assert (row.touches_sent, row.status, row.close_reason) == (2, "closed", "expired")


def test_redelivered_touch_sends_nothing(db, bot, row):
    assert send_touch(row.id, 1, now=NOW) == "sent"

    assert send_touch(row.id, 1, now=at(11, 10, 41)) == "already_sent"
    assert len(bot.calls) == 1


def test_a_copy_racing_the_send_leaves_one_reminder_sent(store, nudge_modes, monkeypatch):
    """A re-published copy passes the `already_sent` check while the original is still sending; here,
    single-threaded, the copy runs inside the original's bot call and commits first. The original then finds the
    copy's `reminder_sent` under the row lock and records nothing. On Postgres the lock is a real
    `SELECT ... FOR UPDATE`; SQLite pins the re-check under the lock (the reorder technique,
    tests/integration/test_reorder_reminder_tasks.py)."""
    nudge_modes(address="on")  # again, inside the test: on `pg_db` the running app is the Postgres one
    ali = address_customer(store)
    row = make_nudge(store, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    calls, copy_results = [], []

    def trigger(endpoint, payload=None, *, request_id=None):
        calls.append(request_id)
        if len(calls) == 1:  # the original is mid-send: the racing copy runs and commits now
            copy_results.append(send_touch(row.id, 1, now=NOW))
        return {"success": True, "message": "Notification sent"}

    monkeypatch.setattr(customer_notices, "trigger_bot_webhook", trigger)

    assert send_touch(row.id, 1, now=NOW) == "already_sent"

    assert copy_results == ["sent"]
    assert calls == [f"nudge-{row.id}-1"] * 2  # the bot's request-id dedup keeps it one message
    assert [e for e in event_rows(row) if e[0] == "reminder_sent"] == [("reminder_sent", 1, "telegram", None)]
    assert row.touches_sent == 1


def _a_first_copy_runs_after_the_checks(monkeypatch, nudge_id, touch):
    """The late copy passes the pre-lock checks on the row as it was; the first copy then runs to its commit before
    the late copy takes the lock (on Postgres it would block at `FOR UPDATE` meanwhile). Returns the first copy's
    result once it ran. Wraps the real `_refusal`; the rule itself is not copied here."""
    real, results = messaging._refusal, []

    def checks_then_first_copy(nudge, this_touch, at_):
        answer = real(nudge, this_touch, at_)
        if not results:
            results.append(None)  # the first copy's own checks pass straight through
            results[0] = send_touch(nudge_id, touch, now=NOW)
        return answer

    monkeypatch.setattr(messaging, "_refusal", checks_then_first_copy)
    return results


def _bot_recorder(monkeypatch):
    calls = []

    def trigger(endpoint, payload=None, *, request_id=None):
        calls.append({"endpoint": endpoint, "request_id": request_id, "payload": payload})
        return {"success": True, "message": "Notification sent"}

    monkeypatch.setattr(customer_notices, "trigger_bot_webhook", trigger)
    return calls


def test_a_late_copy_after_the_first_closed_the_row_sends_nothing_and_closes_nothing(store, nudge_modes, monkeypatch):
    nudge_modes(address="on")  # inside the test: on `pg_db` the running app is the Postgres one
    ali = address_customer(store)
    row = make_nudge(store, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    live_order(store, ali, at(11, 9), status=OrderStatus.PENDING, address=NO_ADDRESS)
    first = _a_first_copy_runs_after_the_checks(monkeypatch, row.id, 1)
    calls = _bot_recorder(monkeypatch)

    assert send_touch(row.id, 1, now=NOW) == "failed:not_active"

    assert first == ["closed:ordered"]
    assert calls == []
    assert event_rows(row) == [("closed", None, None, "ordered")]  # one `closed`, not two
    assert (row.status, row.close_reason) == ("closed", "ordered")


def test_a_late_copy_after_the_first_email_failed_never_emails_again(store, nudge_modes, monkeypatch):
    nudge_modes(address="on")
    ali = address_customer(store, telegram=False, email="ali@example.com")
    row = make_nudge(store, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    first = _a_first_copy_runs_after_the_checks(monkeypatch, row.id, 1)

    with live_send_path(current_app._get_current_object(), monkeypatch, bot_url=BOT_URL) as brevo:
        brevo.return_value = _brevo_refusal()
        assert send_touch(row.id, 1, now=NOW) == "failed:not_active"

    assert first == ["failed:email_failed"]
    assert brevo.call_count == 1  # an email is never retried
    assert event_rows(row) == [("reminder_failed", 1, None, "email_failed")]
    assert (row.touches_sent, row.status) == (1, "open")


def test_a_copy_racing_a_blocked_bots_email_finds_the_claim_and_mails_nothing(
    store, nudge_modes, monkeypatch, nudge_email_claims
):
    """Case 3: the bot answers 410 and the send falls through to email. The 410 path commits the blocked mark (and
    the email path commits too), so the row lock is gone while the first copy is still inside Brevo's call. A copy
    that runs then passes every check (the row is open, nothing recorded yet) and reaches the email too; the
    (nudge, touch) claim taken before Brevo makes it send nothing and record nothing. Single-threaded: the copy
    runs inside the first copy's Brevo call."""
    nudge_modes(address="on")
    ali = address_customer(store, email="ali@example.com")
    row = make_nudge(store, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    bot_calls, copy_results = [], []

    def blocked_bot(endpoint, payload=None, *, request_id=None):
        bot_calls.append((endpoint, request_id))
        return BOT_BLOCKED

    monkeypatch.setattr(customer_notices, "trigger_bot_webhook", blocked_bot)

    with live_send_path(current_app._get_current_object(), monkeypatch, bot_url=BOT_URL) as brevo:
        delivered = brevo.return_value

        def brevo_post(*args, **kwargs):
            if not copy_results:  # the first copy is mid-call: the racing copy runs now (once)
                copy_results.append(None)
                copy_results[0] = send_touch(row.id, 1, now=NOW)
            return delivered

        brevo.side_effect = brevo_post
        assert send_touch(row.id, 1, now=NOW) == "sent"

    assert copy_results == ["failed:already_claimed"]
    assert bot_calls == [("/internal/customer-notice", f"nudge-{row.id}-1")]  # the copy saw the block, not the bot
    assert brevo.call_count == 1
    assert event_rows(row) == [("reminder_sent", 1, "email", None)]  # no second sent, no closed
    assert (row.touches_sent, row.status) == (1, "open")
    key = RedisKeyspace.onboarding_reminders_email_claim(row.id, 1)
    assert (nudge_email_claims.store, nudge_email_claims.expiries) == (
        {key: b"1"},
        {key: REORDER_REMINDER_CLAIM_TTL_SECONDS},
    )


def test_a_held_email_claim_sends_nothing_and_records_nothing(app, monkeypatch, db, bot, nudge_email_claims):
    """A copy after a worker died past Brevo's 2xx (before its commit) finds the claim: no second email, nothing
    recorded, the touch not spent."""
    ali = address_customer(db, telegram=False, email="ali@example.com")
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    nudge_email_claims.set(RedisKeyspace.onboarding_reminders_email_claim(row.id, 1), "1", nx=True, ex=60)

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        assert send_touch(row.id, 1, now=NOW) == "failed:already_claimed"

    assert brevo.call_count == 0
    assert bot.calls == []
    assert event_rows(row) == []
    assert (row.touches_sent, row.status) == (0, "open")


def test_a_fault_building_the_email_leaves_the_touch_free_for_the_next_send(
    app, monkeypatch, db, bot, nudge_email_claims
):
    """The claim is taken after the copy is built, as the reorder engine takes its claim: a copy that cannot be
    built raises with no claim held and nothing recorded, so the run's re-publish mails the touch once."""
    ali = address_customer(db, telegram=False, email="ali@example.com")
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))
    real, faults = customer_notices.email_template_data, []

    def build_fails_once(*args, **kwargs):
        if not faults:
            faults.append("raised")
            raise LookupError("a weekday label is missing")
        return real(*args, **kwargs)

    monkeypatch.setattr(customer_notices, "email_template_data", build_fails_once)

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        with pytest.raises(LookupError):
            send_touch(row.id, 1, now=NOW)
        db.session.rollback()  # the task ends its transaction on the error
        assert (nudge_email_claims.store, event_rows(row)) == ({}, [])

        assert send_touch(row.id, 1, now=NOW) == "sent"

    assert faults == ["raised"]
    brevo.assert_called_once()
    assert event_rows(row) == [("reminder_sent", 1, "email", None)]
    assert (row.touches_sent, row.status) == (1, "open")


def test_a_claim_on_one_touch_never_blocks_another(app, monkeypatch, db, bot, nudge_email_claims):
    ali = address_customer(db, telegram=False, email="ali@example.com")
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        assert send_touch(row.id, 1, now=NOW) == "sent"
        assert send_touch(row.id, 2, now=at(13, 10, 40)) == "sent"

    assert brevo.call_count == 2
    assert set(nudge_email_claims.store) == {
        RedisKeyspace.onboarding_reminders_email_claim(row.id, touch) for touch in (1, 2)
    }


def test_a_telegram_send_takes_no_email_claim(db, bot, row, nudge_email_claims):
    """The claim is taken just before Brevo only: a bot that was unreachable must leave the task's retry free."""
    assert send_touch(row.id, 1, now=NOW) == "sent"

    assert nudge_email_claims.store == {}


def test_without_redis_the_reminder_email_still_goes_out(app, monkeypatch, db, bot, nudge_email_claims):
    """Fail OPEN, as the reorder email claim: the row lock and the once-per-touch event guard still hold."""
    ali = address_customer(db, telegram=False, email="ali@example.com")
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))

    def redis_down(*args, **kwargs):
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(nudge_email_claims, "set", redis_down)

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        assert send_touch(row.id, 1, now=NOW) == "sent"

    brevo.assert_called_once()
    assert event_rows(row)[-1] == ("reminder_sent", 1, "email", None)


def test_the_nudge_email_claim_is_a_registered_reliability_key():
    assert RedisKeyspace.onboarding_reminders_email_claim(41, 2) == "bs:onboarding_reminders:email_claim:41:2"
    assert KEYSPACE_TIERS["onboarding_reminders_email_claim"] is RedisUsageTier.TIER_RELIABILITY


def _brevo_refusal():
    refused = requests.Response()
    refused.status_code = 500
    refused._content = json.dumps({"code": "failure", "message": "Brevo refused with 500"}).encode()
    return refused


def test_touch_picked_up_after_window_end_is_deferred_not_sent(db, bot, ali):
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 17, 50))

    assert send_touch(row.id, 1, now=at(11, 18, 2)) == "deferred"

    assert bot.calls == [] and event_rows(row) == []
    assert (row.touches_sent, row.status, _due_utc(row)) == (0, "open", at(11, 17, 50))


def test_later_tap_after_publish_holds_the_touch(db, bot, ali):
    # The run published touch 1; a Later tap then moved the row's next touch to the next morning.
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(12, 10, 35))

    assert send_touch(row.id, 1, now=NOW) == "deferred"

    assert bot.calls == [] and event_rows(row) == []
    assert _due_utc(row) == at(12, 10, 35)


def test_mode_not_on_sends_nothing(db, bot, nudge_modes, row):
    nudge_modes(address="dry_run")

    assert send_touch(row.id, 1, now=NOW) == "failed:mode_off"

    assert bot.calls == [] and event_rows(row) == []


@pytest.mark.parametrize(
    "fields",
    [{"status": "closed"}, {"is_dry_run": True}, {"holdout": True}, {"touches_sent": 1}],
    ids=["closed", "dry_run", "holdout", "other_touch"],
)
def test_a_row_not_live_at_this_touch_sends_nothing(db, bot, ali, fields):
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35), **fields)
    before = event_rows(row)

    assert send_touch(row.id, 1, now=NOW) == "failed:not_active"

    assert bot.calls == [] and event_rows(row) == before


def test_a_missing_row_sends_nothing(db, bot):
    assert send_touch(987654, 1, now=NOW) == "failed:nudge_missing"
    assert bot.calls == []


def test_a_never_decision_closes_with_its_reason(db, bot, ali, row):
    live_order(db, ali, at(11, 9), status=OrderStatus.PENDING, address=NO_ADDRESS)

    assert send_touch(row.id, 1, now=NOW) == "closed:ordered"

    assert bot.calls == [] and event_rows(row) == [("closed", None, None, "ordered")]
    assert (row.status, row.close_reason) == ("closed", "ordered")


def test_a_defer_decision_sends_nothing_and_keeps_the_row_open(db, bot, ali, row):
    ali.last_bot_interaction = (NOW - timedelta(minutes=5)).astimezone(timezone.utc)
    db.session.commit()

    assert send_touch(row.id, 1, now=NOW) == "deferred"

    assert bot.calls == [] and event_rows(row) == []
    assert row.status == "open" and _due_utc(row) > NOW


def test_blocked_bot_falls_through_to_email_for_address(app, monkeypatch, db, bot, ali, row):
    ali.email = "ali@example.com"
    db.session.commit()
    bot.answer = BOT_BLOCKED

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        assert send_touch(row.id, 1, now=NOW) == "sent"

    [call] = brevo.call_args_list
    assert call.args[0] == BREVO_URL
    body = call.kwargs["json"]
    url = unsubscribe_url(ali.id, "en")
    assert body["headers"] == unsubscribe_headers(url)
    assert body["subject"] == f"One step left: your delivery address - {app.config['COMPANY_NAME']}"
    site = app.config["COMPANY_WEBSITE"].rstrip("/")
    assert f'href="{site}/addresses"' in body["htmlContent"] and f'href="{url}"' in body["htmlContent"]
    assert "t.me" not in body["htmlContent"] and "tel:" not in body["htmlContent"]
    assert event_rows(row)[-1] == ("reminder_sent", 1, "email", None)
    assert ali.telegram_blocked_at is not None


def test_registration_closed_blocked_bot_never_emails(app, monkeypatch, db, bot):
    reg = make_customer(
        db, phone=None, email="reg@example.com", telegram=True, language="en", last_bot_interaction=at(0, 9)
    )
    row = make_nudge(db, reg, "registration_closed", anchor_at=at(11, 10, 35), next_due_at=at(11, 10, 35))
    bot.answer = BOT_BLOCKED

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        assert send_touch(row.id, 1, now=NOW) == "no_channel"

    assert brevo.call_count == 0
    assert (row.status, row.close_reason) == ("closed", "blocked")
    assert event_rows(row) == [("closed", None, None, "blocked")]


def test_registration_closed_payload_carries_the_welcome_coins_and_is_its_one_touch(db, bot):
    reg = make_customer(db, phone=None, telegram=True, language="ru", last_bot_interaction=at(0, 9))
    row = make_nudge(db, reg, "registration_closed", anchor_at=at(11, 10, 35), next_due_at=at(11, 10, 35))
    _welcome_bonus(db, reg, 200)

    assert send_touch(row.id, 1, now=NOW) == "sent"

    assert bot.calls[0]["payload"] == {
        "notice_id": f"nudge-{row.id}-1",
        "kind": "nudge_registration_closed",
        "telegram_id": reg.telegram_id,
        "language": "ru",
        "nudge_id": row.id,
        "touch": 1,
        "last_touch": True,
        "step": "phone",
        "remaining": ["phone", "address", "order"],
        "welcome_coins": 200,
    }
    assert set(bot.calls[0]["payload"]) == CONTRACT_KEYS["nudge_registration_closed"]
    assert event_rows(row)[-2:] == [("reminder_sent", 1, "telegram", None), ("closed", None, None, "expired")]


def _welcome_bonus(db, user, points):
    """The signup welcome-bonus row `LoyaltyService` grants (the lot `welcome_bonus_remaining` sums)."""
    from business_app.models.loyalty import LoyaltyTransaction
    from business_app.services.loyalty_service import WELCOME_BONUS_DESCRIPTION
    from business_app.utils.constants import LoyaltyActionType, LoyaltyTransactionType

    db.session.add(
        LoyaltyTransaction(
            user_id=user.id,
            points=points,
            transaction_type=LoyaltyTransactionType.BONUS,
            description=WELCOME_BONUS_DESCRIPTION,
            extra_data={"action_type": LoyaltyActionType.WELCOME_BONUS.value},
        )
    )
    db.session.commit()


def test_email_failure_spends_the_touch(app, monkeypatch, db, bot):
    ali = address_customer(db, telegram=False, email="ali@example.com")
    row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), next_due_at=at(11, 10, 35))

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        brevo.return_value = _brevo_refusal()
        assert send_touch(row.id, 1, now=NOW) == "failed:email_failed"

    assert bot.calls == []
    assert event_rows(row)[-1] == ("reminder_failed", 1, None, "email_failed")
    assert (row.touches_sent, row.status) == (1, "open")


def test_send_nudge_refuses_bot_ladder_kinds(db, ali):
    registration_row = make_nudge(db, ali, "registration", anchor_at=at(10, 10, 35))

    with pytest.raises(ValueError):
        send_nudge(registration_row, ali, 1, {}, notice_id="x")


@pytest.mark.parametrize("language", ["en", "uz", "ru"])
@pytest.mark.parametrize("kind, path", [("nudge_address", "/addresses"), ("nudge_cart", "/checkout")])
@pytest.mark.parametrize("last_touch", [False, True])
def test_nudge_emails_render_in_every_language(app, db, kind, path, language, last_touch):
    user = make_customer(db, email="ali@example.com", language=language)
    cart = kind == "nudge_cart"
    facts = {
        "nudge_id": 3,
        "touch": 2 if last_touch else 1,
        "last_touch": last_touch,
        "step": "checkout" if cart else "address",
        "remaining": ["address", "payment", "confirm"] if cart else ["address", "order"],
        **({"items": [{"name": "Pure Water 19L", "quantity": 2}], "estimate_total": 36000.0} if cart else {}),
    }
    data = {
        **customer_notices.email_template_data(kind, facts, language),
        **customer_notices._nudge_email_links(user, kind, language),
    }

    rendered = get_email_template_service().render_notification_email(kind, language, data)

    site = app.config["COMPANY_WEBSITE"].rstrip("/")
    assert "{" not in rendered["subject"] and "{{" not in rendered["content"]
    assert f'href="{site}{path}"' in rendered["content"] and data["unsubscribe_url"] in rendered["content"]
    assert (LAST_LINE[kind][language] in rendered["content"]) is last_touch
    assert "tel:" not in rendered["content"] and "t.me" not in rendered["content"]
    if cart:
        assert "Pure Water 19L" in rendered["content"] and "36,000" in rendered["content"]


def _as_fixture(payload: dict) -> dict:
    """The payload with the run's ids replaced by the fixture's stand-ins; everything else as sent."""
    nudge_id = _FIXTURE_IDS[payload["kind"]]
    return {
        **payload,
        "nudge_id": nudge_id,
        "notice_id": f"nudge-{nudge_id}-{payload['touch']}",
        "telegram_id": _FIXTURE_TELEGRAM_ID,
    }


def test_the_nudge_payloads_fixture_is_what_the_backend_sends(db, bot, sample_product):
    """One payload per backend kind, each through `send_touch`: R-REG-closed with its welcome coins, R-ADDR's last
    touch, and R-CART's first touch with two lines (one whose name needs HTML escaping) and the live estimate."""
    from business_app.services.cart_service import CartService
    from tests.integration.reorder_reminder_builders import make_product

    reg = make_customer(db, phone=None, telegram=True, language="en", last_bot_interaction=at(0, 9))
    _welcome_bonus(db, reg, 5000)
    reg_row = make_nudge(db, reg, "registration_closed", anchor_at=at(11, 10, 35), next_due_at=at(11, 10, 35))
    assert send_touch(reg_row.id, 1, now=NOW) == "sent"

    ali = address_customer(db)
    address_row = make_nudge(db, ali, "address", anchor_at=at(10, 10, 35), touches_sent=1, next_due_at=at(13, 10, 35))
    assert send_touch(address_row.id, 2, now=at(13, 10, 40)) == "sent"

    cara = address_customer(db)
    CartService().add_item_to_cart(cara.id, sample_product.id, 2)
    CartService().add_item_to_cart(cara.id, make_product(db, sample_product.category, "Cups <10>").id, 1)
    cart_row = make_nudge(db, cara, "cart", anchor_at=at(14, 10, 0), next_due_at=at(15, 10, 0))
    assert send_touch(cart_row.id, 1, now=at(15, 10, 40)) == "sent"

    payloads = {call["payload"]["kind"]: _as_fixture(call["payload"]) for call in bot.calls}
    assert set(payloads) == set(_FIXTURE_IDS)
    for kind, payload in payloads.items():
        assert set(payload) == CONTRACT_KEYS[kind]
    assert payloads["nudge_cart"]["items"][1]["name"] == "Cups <10>"

    rendered = json.dumps(payloads, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if UPDATE_NUDGE_FIXTURE:
        NUDGE_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        NUDGE_FIXTURE.write_text(rendered, encoding="utf-8")
    assert NUDGE_FIXTURE.exists(), f"{NUDGE_FIXTURE} is missing: run with UPDATE_CUSTOMER_NOTICE_FIXTURES=1"
    assert json.loads(NUDGE_FIXTURE.read_text("utf-8")) == json.loads(rendered), (
        f"{NUDGE_FIXTURE.name} is stale: regenerate it with UPDATE_CUSTOMER_NOTICE_FIXTURES=1 and re-run the suites"
    )
