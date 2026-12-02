"""The staff product list asks for the route's whole page (100), not its default 20.

`GET /api/v1/products/` answers 20 rows unless `per_page` says otherwise (capped at 100,
business_app/api/products.py). `StaffAPIClient.get_products` feeds the operator's product list
(handlers/operator/create_order.py) and the driver's try-out picker (handlers/tryouts.py): with the
default, a catalogue of more than 20 products lost its tail there once accessories were added. The
sales try-out (`sales_tryout_products`) already sends the cap.
"""
import pytest

from staff_bot import api_client as module

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_the_staff_product_list_asks_for_the_routes_cap(monkeypatch):
    calls = []

    async def fake(method, endpoint, token=None, data=None, params=None, **_):
        calls.append((method, endpoint, token, params))
        return module.APIResponse(success=True, data={"items": []})

    monkeypatch.setattr(module.api_client, "_make_request", fake)

    await module.api_client.get_products("t")
    await module.api_client.sales_tryout_products("t")

    assert calls == [
        ("GET", "/api/v1/products/", "t", {"page": 1, "per_page": 100}),
        ("GET", "/api/v1/products/", "t", {"page": 1, "per_page": 100}),
    ]
