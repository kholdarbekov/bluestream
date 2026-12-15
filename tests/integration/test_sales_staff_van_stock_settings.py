"""Settings group `sales_staff`, the van stock knobs (spec 2026-12-13): STOCK_TRANSFER_ALERT_HOURS,
STOCK_UNANSWERED_DIGEST_HOURS, VAN_COUNT_STALE_DAYS, WAREHOUSE_COUNT_STALE_DAYS and STOCK_CHARGE_DEADLINE_MONTHS.

Each is saved through the real `PATCH /api/v1/admin/settings` with an admin token and read back by its real consumer:
the 15-minute transfer alert (`van_stock.transfer_alerts`), the daily digest (`van_stock.daily_digest`), the Cases
tab's published `case_rules` (`GET /admin/van-stock/cases`, which asks `StockCount.cases_decidable`) and the case a
short office count opens (`POST /admin/van-stock/counts`, which stamps `charge_deadline`). These were imported by name
from `shared.business_config` and so frozen at import; they are now read with `get_setting` at the point of use. With
no override row each one behaves exactly as before.
"""

import pytest

from business_app.tasks.van_stock_tasks import daily_digest, transfer_alerts
from shared import business_config
from shared.settings import REGISTRY, get_setting
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `slack`, `van_stock_clock`, ...)
    aziz,
    bobur,
    case_json,
    make_van,
    office_count,
    pump,
    put_on_van,
    receipt,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_admin_settings_api import _client, _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.test_van_stock_cases_api import DECISIONS, rules, short_on_van
from tests.integration.test_van_stock_digest_and_alerts import _answer_count, _created
from tests.integration.test_van_stock_transfers_api import _on_two_vans, sent

pytestmark = pytest.mark.integration

CHUNK_KEYS = (
    "STOCK_TRANSFER_ALERT_HOURS",
    "STOCK_UNANSWERED_DIGEST_HOURS",
    "VAN_COUNT_STALE_DAYS",
    "WAREHOUSE_COUNT_STALE_DAYS",
    "STOCK_CHARGE_DEADLINE_MONTHS",
)


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def other(db):
    return make_van(db, "Labo", "01B456CD")


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def _digest_lines(slack):  # noqa: F811
    """The item lines of the last digest Slack post (its header and Time/Action footer cut off); none if no post."""
    if not slack:
        return []
    ((posted,), _kwargs) = slack[-1]
    return posted.split("\n")[1:-2]


# ── zero rows: nothing changes ────────────────────────────────────────────


@pytest.mark.parametrize("key", CHUNK_KEYS)
def test_with_no_override_each_setting_is_the_value_its_readers_used_at_import(app, key):
    definition = REGISTRY[key]
    assert (definition.group, definition.section) == ("sales_staff", "van_stock")
    assert definition.default() == getattr(business_config, key) == get_setting(key)
    definition.check(definition.coerce(definition.to_json(definition.default())))  # today's value is in bounds


def test_the_page_lists_the_van_stock_settings(app, db, admin):  # noqa: F811
    response = _ok(_client(app).get("/api/v1/admin/settings", headers=admin))
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}
    for key in CHUNK_KEYS:
        assert rows[key]["group"] == "sales_staff" and rows[key]["override_value"] is None, key
        assert rows[key]["apply"] == "live", key


def test_a_charge_deadline_past_two_years_is_refused(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"STOCK_CHARGE_DEADLINE_MONTHS": 25})
    assert response.status_code == 400
    assert "STOCK_CHARGE_DEADLINE_MONTHS" in response.get_json()["data"]["errors"]
    assert get_setting("STOCK_CHARGE_DEADLINE_MONTHS") == business_config.STOCK_CHARGE_DEADLINE_MONTHS


# ── the unanswered-transfer alert (every 15 minutes) ──────────────────────


def test_the_transfer_alert_fires_after_the_saved_hours_and_says_them(
    client, app, db, monkeypatch, admin, van_stock_clock, slack, enqueued, aziz, bobur, van, other, pump  # noqa: F811
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    _on_two_vans(db, aziz, bobur, van, other, pump)
    transfer_id = sent(client, app, aziz, bobur, [(pump, 1)])

    _ok(_patch(app, admin, {"STOCK_TRANSFER_ALERT_HOURS": 2}))

    van_stock_clock.advance(hours=1, minutes=59)
    assert transfer_alerts.run() == 0 and slack == []
    van_stock_clock.advance(minutes=2)  # 2 h 01 after sending: the default 4 h would still be quiet
    assert transfer_alerts.run() == 1
    [((posted,), _kwargs)] = slack
    assert f"— #{transfer_id}\n" in posted
    assert "No answer for 2 h: the units stay in transit until Bobur answers" in posted


def test_with_no_override_the_transfer_alert_waits_the_old_four_hours(
    client, app, db, monkeypatch, van_stock_clock, slack, enqueued, aziz, bobur, van, other, pump  # noqa: F811
):
    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    _on_two_vans(db, aziz, bobur, van, other, pump)
    sent(client, app, aziz, bobur, [(pump, 1)])

    van_stock_clock.advance(hours=3, minutes=59)
    assert transfer_alerts.run() == 0
    van_stock_clock.advance(minutes=2)
    assert transfer_alerts.run() == 1
    assert "No answer for 4 h:" in slack[0][0][0]


# ── the daily digest: unanswered counts, stale vans ───────────────────────


def test_the_digest_follows_the_saved_answer_time_and_van_staleness(
    client, app, db, monkeypatch, admin, admin_claim_headers,  # noqa: F811
    van_stock_clock, slack, enqueued, aziz, van, pump,  # noqa: F811
):
    """A count Aziz never answered, made 25.5 h before the 09:00 digest: listed under the default 24 h, not under a
    saved 48 h. The van was counted then, so it is stale only once the saved staleness is shorter than that."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_local(2026, 11, 18, 7, 0)
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)
    van_stock_clock.set_local(2026, 11, 19, 7, 30)
    count = _created(office_count(client, admin_claim_headers, van, [(pump, 3)]))
    van_stock_clock.set_local(2026, 11, 20, 9, 0)

    daily_digest.run()
    unanswered = f"⏳ Unanswered 24 h: count #{count['id']} of Damas 01A123BC — Aziz, counted 2026-11-19 07:30"
    assert unanswered in _digest_lines(slack)
    assert not any(line.startswith("🕐 No count") for line in _digest_lines(slack))

    _ok(_patch(app, admin, {"STOCK_UNANSWERED_DIGEST_HOURS": 48, "VAN_COUNT_STALE_DAYS": 1}))
    slack.clear()

    daily_digest.run()
    lines = _digest_lines(slack)
    assert not any(line.startswith("⏳ Unanswered") for line in lines)
    assert "🕐 No count for 1 days: Damas 01A123BC holds 3 units — last counted 2026-11-19" in lines


def test_the_digest_flags_the_warehouse_after_the_saved_days(
    client, app, db, monkeypatch, admin, admin_claim_headers, van_stock_clock, slack, pump  # noqa: F811
):

    monkeypatch.setenv("FLASK_ENV", "testing")
    van_stock_clock.set_local(2026, 11, 10, 10, 0)
    _created(receipt(client, admin_claim_headers, pump.id, 5))
    _created(office_count(client, admin_claim_headers, None, [(pump, 5)]))
    van_stock_clock.set_local(2026, 11, 20, 9, 0)

    assert daily_digest.run() == 0  # counted 10 days ago: inside the default 30
    assert slack == []

    _ok(_patch(app, admin, {"WAREHOUSE_COUNT_STALE_DAYS": 7}))

    assert daily_digest.run() == 1
    assert _digest_lines(slack) == ["🏬 Warehouse not counted for 7 days: holds 5 units — last counted 2026-11-10"]


# ── the Cases tab: when a count's cases become decidable, the charge deadline ─


def test_a_count_case_becomes_decidable_after_the_saved_answer_time(
    client, app, db, admin, van_stock_clock,  # noqa: F811
    enqueued, aziz, pump, van, manager_claim_headers, admin_claim_headers,  # noqa: F811
):
    _ok(_patch(app, admin, {"STOCK_UNANSWERED_DIGEST_HOURS": 2}))
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    case_id = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump, agree_now=False)
    waiting = rules(DECISIONS["van_short"], "waiting_for_answer")

    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == waiting
    van_stock_clock.set_local(2026, 11, 19, 11, 59)
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == waiting
    van_stock_clock.set_local(2026, 11, 19, 12, 1)  # the default 24 h would still wait
    assert case_json(client, manager_claim_headers, case_id)["case_rules"] == rules(DECISIONS["van_short"])


def test_a_new_short_case_takes_the_saved_charge_deadline_and_an_open_one_keeps_its_own(
    client, app, db, admin, van_stock_clock, enqueued,  # noqa: F811
    aziz, bobur, pump, van, other, manager_claim_headers,  # noqa: F811
    admin_claim_headers,  # noqa: F811
):
    van_stock_clock.set_local(2026, 11, 19, 10, 0)
    before = short_on_van(client, app, db, admin_claim_headers, aziz, van, pump)
    assert case_json(client, manager_claim_headers, before)["charge_deadline"] == "2027-02-19"  # 3 months, today

    _ok(_patch(app, admin, {"STOCK_CHARGE_DEADLINE_MONTHS": 1}))

    after = short_on_van(client, app, db, admin_claim_headers, bobur, other, pump)
    assert case_json(client, manager_claim_headers, after)["charge_deadline"] == "2026-12-19"
    assert case_json(client, manager_claim_headers, before)["charge_deadline"] == "2027-02-19"


def test_an_answered_count_is_never_unanswered_whatever_the_saved_time(
    client, app, db, monkeypatch, admin, admin_claim_headers,  # noqa: F811
    van_stock_clock, slack, enqueued, aziz, van, pump,  # noqa: F811
):
    """A guard for the rule's other half: the saved hours only time an answer that never came."""

    monkeypatch.setenv("FLASK_ENV", "testing")
    _ok(_patch(app, admin, {"STOCK_UNANSWERED_DIGEST_HOURS": 1}))
    van_stock_clock.set_local(2026, 11, 18, 7, 0)
    trip_on_van(db, aziz, van, status="closed")
    put_on_van(db, van, pump, 3)
    van_stock_clock.set_local(2026, 11, 19, 7, 30)
    count = _created(office_count(client, admin_claim_headers, van, [(pump, 3)]))
    assert _answer_count(client, app, aziz, count["id"], "agree").status_code == 200
    van_stock_clock.set_local(2026, 11, 20, 9, 0)

    daily_digest.run()
    assert not any(line.startswith("⏳ Unanswered") for line in _digest_lines(slack))
