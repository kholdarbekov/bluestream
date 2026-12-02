"""A scheduled price change takes water only (spec 2026-11-18): an accessory is refused, 10 L stays eligible, and the
admin product picker's `price_change_eligible=true` filter is applied in SQL before pagination."""

from datetime import timedelta

from flask_jwt_extended import create_access_token

from business_app.models.price_change import PriceChange
from business_app.utils.local_windows import local_date
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.price_change_builders import bottles, make_admin

BASE = "/api/v1/admin/price-changes"
PRODUCTS = "/api/v1/admin/products"


def _admin_headers(db):
    admin = make_admin(db)
    token = create_access_token(identity=str(admin.id), additional_claims={"role": "admin"})
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _body(product, new_price=20000, cap=2):
    today = local_date()
    return {
        "announce_on": (today + timedelta(days=1)).isoformat(),
        "change_on": (today + timedelta(days=29)).isoformat(),
        "reminder_lead_days": 7,
        "courtesy_days": 14,
        "items": [{"product_id": product.id, "new_price": new_price, "courtesy_cap": cap}],
    }


def test_an_accessory_in_a_price_change_is_refused(client, db):
    headers = _admin_headers(db)
    pump = make_accessory(db, price=60000)

    response = client.post(BASE, json=_body(pump, new_price=70000), headers=headers)

    assert response.status_code == 400, response.get_data(as_text=True)
    payload = response.get_json()
    assert (
        payload.get("error_code", (payload.get("data") or {}).get("error_code")) == "PRICE_CHANGE_PRODUCT_NOT_ELIGIBLE"
    )
    assert PriceChange.query.count() == 0


def test_an_accessory_among_water_refuses_the_whole_edit(client, db):
    headers = _admin_headers(db)
    world = bottles(db)
    pump = make_accessory(db, price=60000)
    created = client.post(BASE, json=_body(world.p19), headers=headers)
    assert created.status_code == 201, created.get_data(as_text=True)
    change_id = created.get_json()["data"]["price_change"]["id"]
    body = _body(world.p19)
    body["items"].append({"product_id": pump.id, "new_price": 70000, "courtesy_cap": 1})

    response = client.put(f"{BASE}/{change_id}", json=body, headers=headers)

    assert response.status_code == 400, response.get_data(as_text=True)
    assert "PRICE_CHANGE_PRODUCT_NOT_ELIGIBLE" in response.get_data(as_text=True)


def test_ten_litre_stays_eligible(client, db):
    headers = _admin_headers(db)
    world = bottles(db)

    response = client.post(BASE, json=_body(world.p10, new_price=14000, cap=3), headers=headers)

    assert response.status_code == 201, response.get_data(as_text=True)


def test_the_eligible_filter_counts_right(client, db):
    headers = _admin_headers(db)
    world = bottles(db)
    pump = make_accessory(db, name="Pump")
    make_accessory(db, name="Handle")

    eligible = client.get(f"{PRODUCTS}?price_change_eligible=true&per_page=1", headers=headers)
    everything = client.get(f"{PRODUCTS}?per_page=100", headers=headers)
    explicit_false = client.get(f"{PRODUCTS}?price_change_eligible=false&per_page=100", headers=headers)

    assert eligible.status_code == 200, eligible.get_data(as_text=True)
    body = eligible.get_json()
    data = body["data"]
    assert body["meta"]["total"] == 3
    assert len(data["items"]) == 1
    names = {
        p["name"]
        for p in client.get(f"{PRODUCTS}?price_change_eligible=true&per_page=100", headers=headers).get_json()["data"][
            "items"
        ]
    }
    assert names == {world.p19.name, world.p10.name, world.other.name}
    assert pump.name not in names
    # any other value leaves the list unfiltered, as today
    assert pump.name in {p["name"] for p in everything.get_json()["data"]["items"]}
    assert pump.name in {p["name"] for p in explicit_false.get_json()["data"]["items"]}
