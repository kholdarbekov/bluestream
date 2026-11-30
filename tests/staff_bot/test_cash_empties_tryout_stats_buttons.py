"""Collect empties, COD, try-outs and stats draw only the buttons that do something (spec 2026-11-25 §16.5, button
audit B-24, B-25, B-28, B-30, B-31, B-32), driven through the real dispatcher.

The backend answers are the recorded fixtures (`tests/fixtures/button_rules/`), changed only in the field a case is
about. The bot reads `bottle_place_balance`, `collectible_now`, `collect_scope_address_id`,
`outstanding_bottle_products`, `outstanding_bottles_total` and `period`; it derives none of them.
"""

from __future__ import annotations

import json

import pytest

from tests.staff_bot.conftest import button_fixture
from tests.staff_bot.test_staff_delivery_journey_dispatcher import build_driver, capture_errors, sign_in

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SEARCH = "/api/v1/staff/customers/search"
STATEMENT = "/api/v1/staff/customers/1/cod-statement"
BOTTLE_SUMMARY = "/api/v1/staff/bottles/customer/1/summary"
BOTTLE_ADDRESSES = "/api/v1/staff/bottles/customer/1/addresses"
TASK_POOL = "/api/v1/staff/tryout-tasks/pool"
STATS = "/api/v1/staff/delivery/stats"


COPY = {
    "staff.stats.period.day": "Day",
    "staff.stats.period.week": "Week",
    "staff.stats.period.month": "Month",
}


async def driver_bot(monkeypatch):
    harness = await build_driver(monkeypatch, language="en", translations=COPY)
    driver, _labels = await sign_in(harness)
    harness.backend.calls.clear()
    return harness, driver


def callbacks_of(harness) -> list[str]:
    return harness.telegram.last_shown().callback_data()


def labels_of(harness) -> list[str]:
    return harness.telegram.last_shown().button_labels()


def place(address_id: int, balance, *, group=None) -> dict:
    row = {"address_id": address_id, "address_title": f"Place {address_id}", "place_balance": balance}
    if group is not None:
        row.update(is_grouped=True, place_group_id=group)
    return row


# ---------------------------------------------------------------------------
# B-24 and B-25: Collect empties
# ---------------------------------------------------------------------------


async def test_search_rows_show_the_bottles_out(monkeypatch):
    harness, driver = await driver_bot(monkeypatch)
    harness.backend.route("GET", SEARCH, lambda _call: button_fixture("customers_search_bottles")["response"])

    await harness.send(driver.tap("staff_bottle_collect_menu"))
    await harness.send(driver.text("Mijoz"))

    shown = harness.telegram.last_shown()
    assert [label for label in shown.button_labels() if label.startswith("👤")] == [
        "👤 Botir Mijoz — 📞 +998900000103 (3)",
        "👤 Anvar Mijoz — 📞 +998900000104 (0)",
    ]
    assert shown.callback_data() == ["staff_bottle_customer_1", "staff_bottle_customer_2", "staff_cash_hub"]


async def test_every_collect_empties_back_returns_to_cash(monkeypatch):
    """Every screen of the flow that ends in a Back: the search, an empty search, the place list, the actions."""
    harness, driver = await driver_bot(monkeypatch)
    errors = capture_errors(harness)
    backs = {}

    harness.backend.route("GET", SEARCH, lambda _call: {"items": [], "total": 0})
    await harness.send(driver.tap("staff_bottle_collect_menu"))
    await harness.send(driver.text("Nobody"))
    backs["empty search"] = callbacks_of(harness)

    harness.backend.route("GET", SEARCH, lambda _call: button_fixture("customers_search_bottles")["response"])
    await harness.send(driver.tap("staff_bottle_collect_menu"))
    await harness.send(driver.text("Mijoz"))
    backs["search results"] = callbacks_of(harness)

    harness.backend.route("GET", BOTTLE_SUMMARY, lambda _call: {"cluster_scopes": [], "addresses": []})
    harness.backend.route("GET", BOTTLE_ADDRESSES, lambda _call: [place(1, 2), place(2, 3)])
    await harness.send(driver.tap("staff_bottle_customer_1"))
    backs["place list"] = callbacks_of(harness)

    harness.backend.route("GET", BOTTLE_ADDRESSES, lambda _call: [place(1, 2)])
    await harness.send(driver.tap("staff_bottle_customer_1"))
    backs["actions"] = callbacks_of(harness)

    harness.backend.route("GET", BOTTLE_ADDRESSES, lambda _call: [])
    await harness.send(driver.tap("staff_bottle_customer_1"))
    backs["nothing to act on"] = callbacks_of(harness)

    nav = {name: [c for c in calls if c in ("staff_cash_hub", "staff_back_to_main")] for name, calls in backs.items()}
    assert nav == {
        "empty search": ["staff_cash_hub"],
        "search results": ["staff_cash_hub"],
        "place list": ["staff_cash_hub"],
        "actions": ["staff_cash_hub"],
        "nothing to act on": ["staff_cash_hub"],
    }
    assert errors == []


# ---------------------------------------------------------------------------
# B-28: Collect full
# ---------------------------------------------------------------------------


async def test_collect_full_hides_when_nothing_is_collectible_now(monkeypatch):
    """A PENDING-only debt is listed (40 000 outstanding) and collects nothing: ✏️ Custom stays, 💸 Full goes."""
    harness, driver = await driver_bot(monkeypatch)
    statement = button_fixture("cod_statement_pending_only")["response"]
    statement["active_cod_debt_count"] = 1
    harness.backend.route("GET", STATEMENT, lambda _call: statement)

    await harness.send(driver.tap("staff_cod_customer_1"))

    assert statement["collectible_now"] == 0.0
    assert callbacks_of(harness) == ["staff_cod_collect_custom_1", "staff_cod_list_page_1"]


async def test_collect_full_is_offered_for_the_published_amount_and_scope(monkeypatch):
    harness, driver = await driver_bot(monkeypatch)
    statement = button_fixture("cod_statement_pending_only")["response"]
    statement.update(active_cod_debt_count=1, collectible_now=45000.0, collect_scope_address_id=7)
    harness.backend.route("GET", STATEMENT, lambda _call: statement)

    await harness.send(driver.tap("staff_cod_customer_1"))
    assert callbacks_of(harness) == [
        "staff_cod_collect_full_1", "staff_cod_collect_custom_1", "staff_cod_list_page_1",
    ]

    await harness.send(driver.tap("staff_cod_collect_full_1"))

    harness.backend.route("POST", "/api/v1/staff/cash-collections", lambda _call: {"id": 9})
    await harness.send(driver.text("note"))
    posted = [c for c in harness.backend.calls if c.method == "POST" and c.endpoint.endswith("/cash-collections")]
    assert [(c.data["amount"], c.data["delivery_address_id"]) for c in posted] == [(45000.0, 7)]


# ---------------------------------------------------------------------------
# B-30 and B-31: try-out pickups
# ---------------------------------------------------------------------------


def pickup_pool(*, outstanding: list) -> dict:
    pool = button_fixture("tryout_pool_nothing_outstanding")["response"]
    task = pool["items"][0]
    task.update(task_type="pickup", outstanding_bottle_products=outstanding,
                outstanding_bottles_total=sum(row["units"] for row in outstanding))
    return pool


async def test_record_pickup_hides_with_nothing_outstanding(monkeypatch):
    harness, driver = await driver_bot(monkeypatch)
    harness.backend.route("GET", TASK_POOL, lambda _call: pickup_pool(outstanding=[]))

    await harness.send(driver.tap("staff_tryout_tasks"))

    cards = [c for c in harness.telegram.shown if c.callback_data()]
    assert [c.callback_data() for c in cards] == [["staff_tryout_accept_1", "staff_tryout_view_1"]]

    harness.backend.route(
        "GET", TASK_POOL,
        lambda _call: pickup_pool(outstanding=[{"product_id": 2, "product_name": "19 Litr suv", "units": 3}]),
    )
    harness.telegram.reset()
    await harness.send(driver.tap("staff_tryout_tasks"))
    cards = [c for c in harness.telegram.shown if c.callback_data()]
    assert [c.callback_data() for c in cards] == [
        ["staff_tryout_accept_1", "staff_tryout_pickup_1", "staff_tryout_view_1"],
    ]


async def test_fill_all_hides_when_all_filled(monkeypatch):
    harness, driver = await driver_bot(monkeypatch)
    pool = pickup_pool(outstanding=[
        {"product_id": 2, "product_name": "19 Litr suv", "units": 3},
        {"product_id": 3, "product_name": "10 Litr suv", "units": 2},
    ])
    harness.backend.route("GET", TASK_POOL, lambda _call: pool)

    await harness.send(driver.tap("staff_tryout_pickup_1"))
    assert "staff_tryout_pickup_all_1" in callbacks_of(harness)

    await harness.send(driver.tap("staff_tryout_pickup_all_1"))
    after = callbacks_of(harness)
    assert "staff_tryout_pickup_all_1" not in after
    assert "staff_tryout_pickup_submit_1" in after

    await harness.send(driver.tap("staff_tryout_pickup_clear_1_3"))
    assert "staff_tryout_pickup_all_1" in callbacks_of(harness)


# ---------------------------------------------------------------------------
# B-32: the driver's stats card
# ---------------------------------------------------------------------------


def stats_answer(period: str) -> dict:
    return dict(button_fixture("delivery_stats_week")["response"], period=period)


async def test_stats_card_ticks_the_period_it_shows(monkeypatch):
    harness, driver = await driver_bot(monkeypatch)
    harness.backend.route("GET", STATS, lambda call: stats_answer((call.params or {}).get("period", "month")))

    await harness.send(driver.tap("staff_my_stats"))
    labels = labels_of(harness)
    assert [label for label in labels if "✅" in label] == ["✅ Month"]
    assert callbacks_of(harness) == [
        "staff_stats_period_day", "staff_stats_period_week", "staff_stats_period_month", "staff_back_to_main",
    ]

    await harness.send(driver.tap("staff_stats_period_week"))
    assert [label for label in labels_of(harness) if "✅" in label] == ["✅ Week"]
    assert callbacks_of(harness)[:3] == [
        "staff_stats_period_day", "staff_stats_period_week", "staff_stats_period_month",
    ]


async def test_tapping_the_current_period_is_quiet(monkeypatch):
    """Telegram answers a byte-identical edit with 400 "message is not modified": a success, not an error."""
    harness, driver = await driver_bot(monkeypatch)
    errors = capture_errors(harness)
    harness.backend.route("GET", STATS, lambda call: stats_answer((call.params or {}).get("period", "month")))

    await harness.send(driver.tap("staff_my_stats"))
    harness.telegram.reset()
    harness.telegram.fail("editMessageText", "Message is not modified", 400)

    await harness.send(driver.tap("staff_stats_period_month"))

    assert len(harness.telegram.of("editMessageText")) == 1
    alerts = [c.params.get("text") for c in harness.telegram.of("answerCallbackQuery") if c.params.get("text")]
    assert alerts == []
    # `_handle_error` would say `staff.error_occurred` in a new message: nothing else is sent after the edit.
    assert [c.method for c in harness.telegram.calls if c.method in ("sendMessage", "editMessageText")] == [
        "editMessageText"
    ]
    assert json.dumps(errors) == "[]"
