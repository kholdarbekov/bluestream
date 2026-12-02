"""Where the visit's stock availability is read, and how often (spec 2026-11-18 §6.20; Task 33 fix round 2).

`is_in_stock` on a stock-check row is `create_order`'s own stock gate (`OrderService.stock_availability`), and that
gate is not free: a tracked water product scans Redis for its reservations, an accessory runs its sellable sums. So it
is read ONCE per agent reply that the visit's basket reads (the stock-check reply and `GET /visits/current`), however
many rows the visit counted, and NEVER by a surface that does not draw the basket: the admin Visits list renders up
to a hundred visits through `serialize_visit_admin_row` and must make no stock read at all.

Driven through the real routes with the payloads the staff bot and the admin page send; the gate is spied on, not
replaced, so every answer is still the real one.
"""

import pytest

from business_app.services.order_service import OrderService
from business_app.utils.local_windows import local_date
from tests.integration._van_stock_helpers import pump  # noqa: F401  (`pump` is a fixture)
from tests.integration.sales_route_builders import approved_outlet, start_visit
from tests.integration.test_staff_sales_visits_api import VISITS

pytestmark = pytest.mark.integration

ADMIN_VISITS = "/api/v1/admin/sales/visits"


@pytest.fixture
def gate_calls(monkeypatch):
    """Every call `OrderService.stock_availability` gets, recorded with its arguments and answered for real."""
    calls = []
    real = OrderService.stock_availability

    def spy(self, items_data, *, is_cash, exclude_order_id=None):
        calls.append({"items": [dict(item) for item in items_data], "is_cash": is_cash})
        return real(self, items_data, is_cash=is_cash, exclude_order_id=exclude_order_id)

    monkeypatch.setattr(OrderService, "stock_availability", spy)
    return calls


@pytest.fixture
def counted_visit(db, client, sales_agent_auth_headers, operator_auth_headers, sample_product, pump):  # noqa: F811
    """An agent's visit at the order step with TWO counted products: the water and a pump."""
    sample_product.in_sales_stock_check = True
    pump.in_sales_stock_check = True
    db.session.commit()
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers)
    visit_id = start_visit(client, sales_agent_auth_headers, outlet["id"])["id"]
    checked_in = client.post(f"{VISITS}/{visit_id}/checkin", json={"skipped": True}, headers=sales_agent_auth_headers)
    assert checked_in.status_code == 200, checked_in.get_data(as_text=True)
    return visit_id


def _count(client, headers, visit_id, product_ids):
    return client.post(
        f"{VISITS}/{visit_id}/stock-check",
        json={"items": [{"product_id": pid, "on_hand_qty": 1} for pid in product_ids]},
        headers=headers,
    )


def test_the_stock_check_reply_reads_availability_once_for_every_row(
    client,
    sales_agent_auth_headers,
    counted_visit,
    sample_product,
    pump,
    gate_calls,  # noqa: F811
):
    response = _count(client, sales_agent_auth_headers, counted_visit, [sample_product.id, pump.id])

    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["product_id"]: row["is_in_stock"] for row in response.get_json()["data"]["items"]}
    assert rows == {sample_product.id: True, pump.id: False}
    assert gate_calls == [
        {
            "items": [{"product_id": sample_product.id, "quantity": 1}, {"product_id": pump.id, "quantity": 1}],
            "is_cash": True,
        }
    ]


def test_the_visit_read_again_reads_availability_once(
    client,
    sales_agent_auth_headers,
    counted_visit,
    sample_product,
    pump,
    gate_calls,  # noqa: F811
):
    assert _count(client, sales_agent_auth_headers, counted_visit, [sample_product.id, pump.id]).status_code == 200
    gate_calls.clear()

    current = client.get(f"{VISITS}/current", headers=sales_agent_auth_headers)

    assert current.status_code == 200, current.get_data(as_text=True)
    visit = current.get_json()["data"]["visit"]
    assert {row["product_id"]: row["is_in_stock"] for row in visit["stock_checks"]} == {
        sample_product.id: True,
        pump.id: False,
    }
    assert len(gate_calls) == 1
    # The last visit's rows are a shelf pre-fill, not a basket: no availability on them.
    assert all("is_in_stock" not in row for row in visit["previous_stock"])


def test_the_admin_visits_list_makes_no_stock_read(
    client,
    sales_agent_auth_headers,
    admin_claim_headers,
    counted_visit,
    sample_product,
    pump,
    gate_calls,  # noqa: F811
):
    assert _count(client, sales_agent_auth_headers, counted_visit, [sample_product.id, pump.id]).status_code == 200
    gate_calls.clear()
    today = local_date().isoformat()

    listed = client.get(
        ADMIN_VISITS, headers=admin_claim_headers, query_string={"start_date": today, "end_date": today}
    )

    assert listed.status_code == 200, listed.get_data(as_text=True)
    [row] = [visit for visit in listed.get_json()["data"]["visits"] if visit["id"] == counted_visit]
    assert len(row["stock_checks"]) == 2
    assert all("is_in_stock" not in check for check in row["stock_checks"])
    assert gate_calls == []
