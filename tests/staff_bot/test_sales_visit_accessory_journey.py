"""A sales agent puts an accessory in the visit's order (spec 2026-11-18 §6.20, §6.24, §6.26).

Driven through the real staff ``Application`` from the outlet card: every button tapped is one the bot drew, and the
assertions are on the exact requests that left the bot (the ``items`` query included) and the screens the agent
reads. The last test is the contract half: the real routes publish the keys the bot reads (``is_accessory`` and
``is_in_stock`` on the stock-check rows, the visit's re-read) and parse the ``items`` query the bot's helper builds.

What is pinned:

* the basket's lines show ``shared.constants.ACCESSORIES_ICON`` on the pump only, read off the row's
  ``is_accessory``;
* ``GET /sales/outlets/<id>/payment-methods`` is asked with the basket's ``items``; one rail left is no choice;
* a menu the basket emptied (``basket_restricted``) shows ``staff.order.no_rails_basket`` over the basket, with the
  marks re-read from the visit, and the pump can be taken out; an empty menu the basket did not cause keeps today's
  ``no_rails`` alert;
* a line the row publishes ``is_in_stock: false`` is marked, water and accessories alike (``create_order``'s own
  stock gate decides, not the bot); the backend's refusal (``ORDER_STOCK_UNAVAILABLE``) shows
  ``staff.error.api.stock_unavailable`` and lands on the basket, re-read from ``GET /visits/current``;
* a long name is shortened, never the mark after it.
"""

import pytest

from shared.constants import ACCESSORIES_ICON
from staff_bot.api_client import StaffAPIClient
from staff_bot.handlers.sales.visit import V_CONFIRM, V_DAY, V_NOTES, V_ORDER, V_ORDER_EDIT
from staff_bot.keyboards.sales import ORDER_LINE_NAME_MAX

from tests.integration._van_stock_helpers import make_van, pump, put_on_van  # noqa: F401  (`pump` is a fixture)
from tests.integration.sales_route_builders import WORKPLACE_PAYLOAD, approved_outlet, fund_business_account, start_visit
from tests.integration.test_staff_sales_visits_api import VISITS
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.sales_visit_payloads import WATER_ID
from tests.staff_bot.sales_visit_payloads import stock_row as _stock_row
from tests.staff_bot.sales_visit_payloads import visit_payload as _visit
from tests.staff_bot.test_sales_hub_journey import OUTLETS, _agent, _alerts, _calls, _curated
from tests.staff_bot.test_sales_visit_journey import CONV, CURRENT
from tests.staff_bot.test_sales_visit_orders_journey import (
    BUSINESS,
    CASH,
    ESTIMATE,
    ORDER,
    PAYMENTS,
    _to_order,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PUMP_ID = 21
EXTRA_KEYS = ("staff.order.no_rails_basket", "staff.order.out_of_stock", "staff.error.api.stock_unavailable")
REFUSED = dict(status_code=400, error_code="ORDER_STOCK_UNAVAILABLE")


def _water(**over):
    return _stock_row(**over)


def _pump(**over):
    return _stock_row(
        **{
            "product_id": PUMP_ID,
            "product_name": "Qo'l nasosi",
            "is_accessory": True,
            "on_hand_qty": 0,
            "suggested_qty": 1,
            "rate_per_day": None,
            "rate_source": "none",
            "last_order_qty": 1,
            **over,
        }
    )


def _route_visit_reread(harness, rows):
    """`GET /visits/current` answering the visit's `stock_checks` (`serialize_stock_check`, no `last_order_qty`)."""
    checks = [{k: v for k, v in row.items() if k != "last_order_qty"} for row in rows]
    harness.backend.route(
        "GET",
        CURRENT,
        lambda _c: {
            "visit": _visit(current_step="order", checkin_skipped=True, stock_checks=checks),
            "outlet": {"id": 7, "name": "Bahor market"},
        },
    )


async def _to_basket(monkeypatch, suggestions):
    harness, ops, _labels = await _agent(monkeypatch, extra_keys=EXTRA_KEYS)
    await _to_order(harness, ops, suggestions=suggestions)
    await harness.send(ops.tap("staff_sales_v_orderedit"))
    assert harness.conversation_state(CONV) == V_ORDER_EDIT
    harness.backend.calls.clear()
    return harness, ops


def _menu(harness, methods, basket_restricted):
    harness.backend.route("GET", PAYMENTS, lambda _c: {"methods": methods, "basket_restricted": basket_restricted})


def _said(harness):
    """The popups and the messages: a refusal known after the tap was answered arrives as a message."""
    return _alerts(harness) + [call.text for call in harness.telegram.shown]


def _mark():
    return f" · ❌ {_curated('staff.order.out_of_stock')}"


async def test_the_pump_line_carries_the_icon_and_the_water_line_does_not(monkeypatch):
    harness, _ops = await _to_basket(monkeypatch, [_water(), _pump()])

    assert harness.telegram.last_shown().button_labels()[:2] == [
        "Pure Water 19L × 20",
        f"{ACCESSORIES_ICON} Qo'l nasosi × 1",
    ]
    # The basket draws what the stock-check reply published: no second read to open it.
    assert harness.backend.calls == []


async def test_a_basket_with_a_pump_asks_the_menu_with_its_items_and_cash_alone_is_no_choice(monkeypatch):
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump()])
    _menu(harness, [CASH], basket_restricted=True)

    await harness.send(ops.tap("staff_sales_v_orderdone"))

    assert [c.params for c in _calls(harness, "GET", PAYMENTS)] == [{"items": f"{WATER_ID}:20,{PUMP_ID}:1"}]
    assert harness.conversation_state(CONV) == V_DAY
    assert _curated("staff.sales.visit.day_prompt") in harness.telegram.last_shown().text


async def test_the_suggested_order_asks_the_menu_with_its_items_too(monkeypatch):
    harness, ops, _labels = await _agent(monkeypatch, extra_keys=EXTRA_KEYS)
    await _to_order(harness, ops, suggestions=[_water(), _pump()])
    _menu(harness, [CASH], basket_restricted=True)

    await harness.send(ops.tap("staff_sales_v_ordersugg"))

    assert [c.params for c in _calls(harness, "GET", PAYMENTS)] == [{"items": f"{WATER_ID}:20,{PUMP_ID}:1"}]
    assert harness.conversation_state(CONV) == V_DAY


async def test_a_menu_the_basket_emptied_says_so_on_the_basket_with_current_marks(monkeypatch):
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump()])
    # A workplace on its business account: the pump takes the only rail off. The visit, read again, says the pump
    # has since sold out: the basket drawn under the notice shows that.
    _menu(harness, [], basket_restricted=True)
    _route_visit_reread(harness, [_water(), _pump(is_in_stock=False)])

    await harness.send(ops.tap("staff_sales_v_orderdone"))

    assert harness.conversation_state(CONV) == V_ORDER_EDIT
    screen = harness.telegram.last_shown()
    assert f"⚠️ {_curated('staff.order.no_rails_basket')}" in screen.text
    assert _curated("staff.sales.visit.no_rails") not in _said(harness)
    assert screen.button_labels()[:2] == ["Pure Water 19L × 20", f"{ACCESSORIES_ICON} Qo'l nasosi × 1{_mark()}"]
    assert len(_calls(harness, "GET", CURRENT)) == 1

    _menu(harness, [BUSINESS], basket_restricted=False)
    await harness.send(ops.tap(f"staff_sales_v_oqty_{PUMP_ID}"))
    await harness.send(ops.tap(f"staff_sales_v_oqtyset_{PUMP_ID}_0"))
    await harness.send(ops.tap("staff_sales_v_orderdone"))

    assert [c.params for c in _calls(harness, "GET", PAYMENTS)] == [
        {"items": f"{WATER_ID}:20,{PUMP_ID}:1"},
        {"items": f"{WATER_ID}:20"},
    ]
    assert harness.conversation_state(CONV) == V_DAY


async def test_an_empty_menu_the_basket_did_not_cause_keeps_todays_alert(monkeypatch):
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump()])
    _menu(harness, [], basket_restricted=False)

    await harness.send(ops.tap("staff_sales_v_orderdone"))

    assert _curated("staff.sales.visit.no_rails") in _alerts(harness)
    assert _curated("staff.order.no_rails_basket") not in " ".join(_said(harness))
    assert harness.conversation_state(CONV) == V_ORDER


async def test_an_out_of_stock_pump_is_marked_and_the_refusal_lands_on_the_basket(monkeypatch):
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump(is_in_stock=False)])

    assert harness.telegram.last_shown().button_labels()[:2] == [
        "Pure Water 19L × 20",
        f"{ACCESSORIES_ICON} Qo'l nasosi × 1{_mark()}",
    ]

    # Sent anyway: the backend is the one that refuses it.
    _menu(harness, [CASH], basket_restricted=True)
    harness.backend.route(
        "POST",
        ESTIMATE,
        lambda _c: staff_backend_failure(
            "Inventory check failed",
            details={"products": [{"product_id": PUMP_ID, "requested": 1, "available": 0}]},
            **REFUSED,
        ),
    )
    _route_visit_reread(harness, [_water(), _pump(is_in_stock=False)])
    await harness.send(ops.tap("staff_sales_v_orderdone"))
    await harness.send(ops.tap("staff_sales_v_day_tomorrow"))
    assert harness.conversation_state(CONV) == V_NOTES
    await harness.send(ops.tap("staff_sales_v_skip_notes"))

    assert [c.data["items"] for c in _calls(harness, "POST", ESTIMATE)] == [
        [{"product_id": WATER_ID, "quantity": 20}, {"product_id": PUMP_ID, "quantity": 1}],
    ]
    assert f"❌ {_curated('staff.error.api.stock_unavailable')}" in _said(harness)
    # The basket is the screen a refused basket lands on, its marks re-read from the visit.
    assert harness.conversation_state(CONV) == V_ORDER_EDIT
    assert f"{ACCESSORIES_ICON} Qo'l nasosi × 1{_mark()}" in harness.telegram.last_shown().button_labels()
    assert len(_calls(harness, "GET", CURRENT)) == 1


async def test_typing_more_than_the_row_publishes_marks_the_line_and_fewer_unmarks_it(monkeypatch):
    """The row publishes how many an order can take (`orderable_up_to`): the line is marked from the quantity in the
    basket, not from `is_in_stock` alone."""
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump(orderable_up_to=2)])
    assert harness.telegram.last_shown().button_labels()[1] == f"{ACCESSORIES_ICON} Qo'l nasosi × 1"

    await harness.send(ops.tap(f"staff_sales_v_oqty_{PUMP_ID}"))
    await harness.send(ops.tap(f"staff_sales_v_oqtyset_{PUMP_ID}_5"))
    assert harness.telegram.last_shown().button_labels()[1] == f"{ACCESSORIES_ICON} Qo'l nasosi × 5{_mark()}"

    await harness.send(ops.tap(f"staff_sales_v_oqty_{PUMP_ID}"))
    await harness.send(ops.tap(f"staff_sales_v_oqtyset_{PUMP_ID}_2"))
    assert harness.telegram.last_shown().button_labels()[1] == f"{ACCESSORIES_ICON} Qo'l nasosi × 2"


async def test_a_refusal_re_read_takes_the_new_ceiling_onto_the_basket(monkeypatch):
    harness, ops = await _to_basket(monkeypatch, [_water(), _pump(orderable_up_to=9)])
    _menu(harness, [], basket_restricted=True)
    _route_visit_reread(harness, [_water(), _pump(orderable_up_to=0, is_in_stock=False)])

    await harness.send(ops.tap("staff_sales_v_orderdone"))

    assert harness.telegram.last_shown().button_labels()[1] == f"{ACCESSORIES_ICON} Qo'l nasosi × 1{_mark()}"


async def test_tracked_water_at_zero_is_marked_refused_by_the_order_and_lands_on_a_marked_basket(monkeypatch):
    """An agent's order goes through `create_order`, which stock-checks tracked water: the row publishes it, the
    basket marks it (no accessory gate), and the order's refusal lands back on the basket, re-read."""
    harness, ops = await _to_basket(monkeypatch, [_water(is_in_stock=False)])
    assert harness.telegram.last_shown().button_labels()[0] == f"Pure Water 19L × 20{_mark()}"

    _menu(harness, [CASH], basket_restricted=False)
    harness.backend.route("POST", ORDER, lambda _c: staff_backend_failure("Inventory check failed", **REFUSED))
    _route_visit_reread(harness, [_water(is_in_stock=False)])
    await harness.send(ops.tap("staff_sales_v_orderdone"))
    await harness.send(ops.tap("staff_sales_v_day_tomorrow"))
    await harness.send(ops.tap("staff_sales_v_skip_notes"))
    assert harness.conversation_state(CONV) == V_CONFIRM
    await harness.send(ops.tap("staff_sales_v_orderconfirm"))

    [order] = _calls(harness, "POST", ORDER)
    assert order.data["items"] == [{"product_id": WATER_ID, "quantity": 20}]
    assert order.data["payment_method"] == "cash"
    assert f"❌ {_curated('staff.error.api.stock_unavailable')}" in _said(harness)
    assert harness.conversation_state(CONV) == V_ORDER_EDIT
    assert harness.telegram.last_shown().button_labels()[0] == f"Pure Water 19L × 20{_mark()}"
    assert len(_calls(harness, "GET", CURRENT)) == 1


async def test_a_long_name_is_shortened_and_the_mark_still_shows(monkeypatch):
    long_name = "Qo'l nasosi " + "x" * 60
    harness, _ops = await _to_basket(monkeypatch, [_pump(product_name=long_name, is_in_stock=False)])

    assert harness.telegram.last_shown().button_labels()[0] == (
        f"{ACCESSORIES_ICON} {long_name[:ORDER_LINE_NAME_MAX]} × 1{_mark()}"
    )


# --- the contract: the real routes publish what the visit reads ------------------------------------------------


def test_the_real_routes_publish_what_the_visit_reads(
    db,
    client,
    sales_agent_auth_headers,
    operator_auth_headers,
    sample_product,
    pump,
):
    sample_product.in_sales_stock_check = True
    pump.in_sales_stock_check = True
    db.session.commit()
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers, WORKPLACE_PAYLOAD)
    fund_business_account(db, outlet["user_id"], sample_product)
    visit_id = start_visit(client, sales_agent_auth_headers, outlet["id"])["id"]
    assert (
        client.post(
            f"{VISITS}/{visit_id}/checkin", json={"skipped": True}, headers=sales_agent_auth_headers
        ).status_code
        == 200
    )

    stock = client.post(
        f"{VISITS}/{visit_id}/stock-check",
        json={
            "items": [
                {"product_id": sample_product.id, "on_hand_qty": 3},
                {"product_id": pump.id, "on_hand_qty": 0},
            ]
        },
        headers=sales_agent_auth_headers,
    )
    assert stock.status_code == 200, stock.get_data(as_text=True)
    rows = {row["product_id"]: row for row in stock.get_json()["data"]["items"]}
    # Water in stock (100 on hand); the pump with nothing received has nothing left to sell.
    assert {pid: (row["is_accessory"], row["is_in_stock"]) for pid, row in rows.items()} == {
        sample_product.id: (False, True),
        pump.id: (True, False),
    }

    # The menu, asked with the query the bot's own helper builds.
    query = StaffAPIClient.basket_items_query(
        [
            {"product_id": sample_product.id, "quantity": 20},
            {"product_id": pump.id, "quantity": 1},
        ]
    )
    assert query == f"{sample_product.id}:20,{pump.id}:1"
    menu = client.get(
        f"{OUTLETS}/{outlet['id']}/payment-methods", query_string={"items": query}, headers=sales_agent_auth_headers
    )
    assert menu.status_code == 200, menu.get_data(as_text=True)
    data = menu.get_json()["data"]
    assert ([m["method"] for m in data["methods"]], data["basket_restricted"]) == (["cash"], True)

    # The re-read the basket makes after a refusal: the pump received since, the water sold down to 0.
    def reread():
        response = client.get(f"{VISITS}/current", headers=sales_agent_auth_headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        return {row["product_id"]: row["is_in_stock"] for row in response.get_json()["data"]["visit"]["stock_checks"]}

    put_on_van(db, make_van(db), pump, 2)
    sample_product.stock_quantity = 0
    db.session.commit()
    assert reread() == {sample_product.id: False, pump.id: True}
