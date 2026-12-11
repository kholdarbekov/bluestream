"""Task 18: the admin summary of the unfinished sign-up / address / checkout reminders (contract C-9).

Every case drives the real endpoint the admin page calls, `GET /api/v1/admin/onboarding-reminders/summary`, with a
role-claim token. `SUMMARY_FIXTURE` (what the admin UI's Vitest renders) is the response of the seeded scenario.
"""

import json
import os
from datetime import timedelta

import pytest

from business_app.models.customer_nudge import NUDGE_KINDS, ONBOARDING_STEPS
from business_app.services.onboarding_reminders import summary
from shared.constants import NUDGE_REASON_CODES
from tests.integration.nudge_builders import NOW, SUMMARY_FIXTURE, blocked_event, make_nudge, sent_event, summary_scenario
from tests.integration.reorder_reminder_builders import claim_headers, delivered_order, make_customer

pytestmark = pytest.mark.integration

URL = "/api/v1/admin/onboarding-reminders/summary"


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    monkeypatch.setattr(summary, "get_utc_now", lambda: NOW)


def fetch(client, headers):
    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def test_summary_over_http_with_a_role_claim_token(client, db, admin_claim_headers):
    summary_scenario(db)
    data = fetch(client, admin_claim_headers)

    assert data["live"]["open"]["address"] == {"phone": 0, "address": 1, "checkout": 0}
    assert data["dry_run"]["open"]["address"] == {"phone": 0, "address": 1, "checkout": 0}
    assert data["live"]["sent"]["cart"] == 1 and data["dry_run"]["sent"]["address"] == 1
    assert data["live"]["sent"]["address"] == 0 and data["dry_run"]["sent"]["cart"] == 0
    assert data["live"]["recovered_7d"]["cart"] == {
        "treated": 1,
        "treated_episodes": 1,
        "holdout": 0,
        "holdout_episodes": 1,
    }
    assert data["dry_run"]["recovered_7d"]["address"] == {
        "treated": 0,
        "treated_episodes": 1,
        "holdout": 0,
        "holdout_episodes": 0,
    }
    assert data["live"]["blocks_72h"] == 1 and data["dry_run"]["blocks_72h"] == 0
    assert data["live"]["stop_taps"] == 1 and data["live"]["help_requests"] == 1
    assert data["live"]["reasons"] == {code: (1 if code == "price" else 0) for code in NUDGE_REASON_CODES}
    assert data["dry_run"]["stop_taps"] == 0 and data["dry_run"]["help_requests"] == 0
    assert set(data["live"]["open"]) == set(NUDGE_KINDS)
    assert all(set(steps) == set(ONBOARDING_STEPS) for steps in data["live"]["open"].values())


def test_the_fixture_the_admin_page_renders_is_this_response(client, db, admin_claim_headers):
    summary_scenario(db)
    data = fetch(client, admin_claim_headers)
    # Differing figures per set, so a page that swaps the sections fails its own test.
    data["dry_run"]["sent"]["address"] = 5
    data["dry_run"]["open"]["address"]["address"] = 4
    rendered = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_ONBOARDING_REMINDERS_FIXTURES") == "1":
        SUMMARY_FIXTURE.write_text(rendered, encoding="utf-8")
    assert data["live"]["sent"] != data["dry_run"]["sent"]
    assert SUMMARY_FIXTURE.read_text(encoding="utf-8") == rendered, (
        f"{SUMMARY_FIXTURE} is stale; regenerate it with UPDATE_ONBOARDING_REMINDERS_FIXTURES=1 and re-run this test"
    )


def test_a_customer_token_is_refused(app, client, db):
    customer = make_customer(db, telegram=True)
    assert client.get(URL, headers=claim_headers(app, customer, "customer")).status_code == 403


def test_an_order_after_seven_days_does_not_count_as_recovered(client, db, admin_claim_headers):
    user = make_customer(db, telegram=True)
    old = NOW - timedelta(days=10)
    make_nudge(db, user, "cart", status="closed", touches_sent=1, anchor_at=old)
    delivered_order(db, user, old + timedelta(days=7, hours=1))
    cart = fetch(client, admin_claim_headers)["live"]["recovered_7d"]["cart"]
    assert cart == {"treated": 0, "treated_episodes": 1, "holdout": 0, "holdout_episodes": 0}


def test_an_order_by_a_linked_account_counts(client, db, admin_claim_headers):
    from tests.integration.reorder_reminder_builders import link

    user, other = make_customer(db, telegram=True), make_customer(db)
    link(db, user, other)
    old = NOW - timedelta(days=9)
    make_nudge(db, user, "address", status="closed", touches_sent=1, anchor_at=old)
    delivered_order(db, other, old + timedelta(days=2))
    address = fetch(client, admin_claim_headers)["live"]["recovered_7d"]["address"]
    assert address["treated"] == 1 and address["treated_episodes"] == 1


def test_a_fresh_episode_is_not_counted_yet(client, db, admin_claim_headers):
    user = make_customer(db, telegram=True)
    make_nudge(db, user, "cart", anchor_at=NOW - timedelta(days=2))
    delivered_order(db, user, NOW - timedelta(days=1))
    cart = fetch(client, admin_claim_headers)["live"]["recovered_7d"]["cart"]
    assert cart == {"treated": 0, "treated_episodes": 0, "holdout": 0, "holdout_episodes": 0}


def test_a_block_after_72_hours_is_not_counted(client, db, admin_claim_headers):
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "cart", touches_sent=1)
    send = sent_event(db, user, NOW - timedelta(hours=100), nudge=row)
    blocked_event(db, user, send.created_at + timedelta(hours=73))
    assert fetch(client, admin_claim_headers)["live"]["blocks_72h"] == 0


def test_a_block_is_timed_by_its_instant_not_its_late_report(client, db, admin_claim_headers):
    """The lapsed summary's rule (`block_metric`): a block 10 h after the send, reported 5 days later, counts."""
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "cart", touches_sent=1)
    send = sent_event(db, user, NOW - timedelta(days=6), nudge=row)
    report = blocked_event(db, user, send.created_at + timedelta(hours=10))
    report.created_at = send.created_at + timedelta(days=5)
    db.session.commit()
    assert fetch(client, admin_claim_headers)["live"]["blocks_72h"] == 1


def test_a_block_after_a_simulated_send_counts_for_the_dry_run(client, db, admin_claim_headers):
    user = make_customer(db, telegram=True)
    row = make_nudge(db, user, "address", is_dry_run=True, touches_sent=1)
    send = sent_event(db, user, NOW - timedelta(hours=30), nudge=row, kind="reminder_simulated")
    blocked_event(db, user, send.created_at + timedelta(hours=2))
    data = fetch(client, admin_claim_headers)
    assert (data["live"]["blocks_72h"], data["dry_run"]["blocks_72h"]) == (0, 1)
