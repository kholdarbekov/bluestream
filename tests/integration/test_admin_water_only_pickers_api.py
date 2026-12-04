"""The admin pickers ask the backend which products their write guard accepts (spec 2026-11-18 §6.8, §6.23).

`GET /admin/products` gains three named filters on the pattern of `price_change_eligible=true` (Task 29), each applied
in SQL before pagination so the page counts stay right, and each matching one write guard:

* `subscribable=true` -> `Product.is_subscribable` (the Subscriptions picker; `_ensure_subscribable`);
* `accessory=false` -> not `Product.is_accessory` (the free-product reward picker; `validate_reward_product`);
* `cash_only=false` -> not `Product.cash_only` (the contract bank-transfer price; CONTRACT_BANK_PRICE_CASH_ONLY).

Any other value leaves the list unfiltered. The refusals reach the admin page with their code and `details`: the
contract prices route forwards `details.product_id` (the page points at the row) and the admin subscription routes
pass `error_code` and `details` for SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE. Driven through the real admin routes with
an admin role-claim token and the bodies the admin pages send.
"""

from decimal import Decimal
from unittest.mock import patch

import pytest

from business_app.models.product import Product
from business_app.models.subscription import SubscriptionItem
from tests.integration._van_stock_helpers import make_accessory
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.price_change_builders import bottles

pytestmark = pytest.mark.integration

PRODUCTS = "/api/v1/admin/products"
CONTRACT_PRICES = "/api/v1/admin/corporate/contracts/{}/prices"
SUBSCRIPTIONS = "/api/v1/admin/subscriptions"


@pytest.fixture
def client(app):
    """A fresh client per test: the session-scoped one carries JWT cookies from test to test."""
    return app.test_client()


@pytest.fixture
def catalogue(db):
    """Three water products (one of them sold for cash only), a cash-only pump and a pump not marked cash only."""
    world = bottles(db)
    world.other.cash_only = True
    db.session.commit()
    world.pump = make_accessory(db, name="Pump")
    world.handle = make_accessory(db, name="Handle", cash_only=False)
    return world


def _listed(client, headers, query):
    response = client.get(f"{PRODUCTS}?{query}", headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _names(client, headers, query):
    return {item["name"] for item in _listed(client, headers, f"{query}&per_page=100")["data"]["items"]}


@pytest.mark.parametrize(
    "query, expected",
    [
        ("subscribable=true", {"Water 18.9 L", "Water 10 L"}),
        ("accessory=false", {"Water 18.9 L", "Water 10 L", "Water 5 L"}),
        ("cash_only=false", {"Water 18.9 L", "Water 10 L", "Handle"}),
    ],
)
def test_each_picker_filter_counts_right_in_sql(client, admin_claim_headers, catalogue, query, expected):
    first_page = _listed(client, admin_claim_headers, f"{query}&per_page=1")

    assert first_page["meta"]["total"] == len(expected)
    assert len(first_page["data"]["items"]) == 1
    assert _names(client, admin_claim_headers, query) == expected


@pytest.mark.parametrize(
    "query",
    ["", "subscribable=false", "subscribable=maybe", "accessory=true", "accessory=no", "cash_only=true", "cash_only="],
)
def test_any_other_value_leaves_the_list_unfiltered(client, admin_claim_headers, catalogue, query):
    assert _names(client, admin_claim_headers, query) == {
        "Water 18.9 L",
        "Water 10 L",
        "Water 5 L",
        "Pump",
        "Handle",
    }


def test_the_subscribable_filter_is_the_property_the_guard_reads(client, admin_claim_headers, catalogue):
    """One rule, two forms: what the SQL filter lists is exactly what `Product.is_subscribable` says."""
    listed = _names(client, admin_claim_headers, "subscribable=true")

    assert listed == {product.name for product in Product.query.all() if product.is_subscribable}


def test_the_contract_refusal_names_the_row(app, db, client, admin_claim_headers, sample_product, catalogue):
    user, _address = make_workplace(db)
    contract, _row = make_contract(db, user, sample_product)
    body = {
        "prices": [
            {
                "product_id": sample_product.id,
                "business_account_unit_price": 14000,
                "cash_unit_price": 15000,
                "is_prepayment_eligible": True,
                "is_active": True,
                "notes": "",
            },
            {
                "product_id": catalogue.pump.id,
                "business_account_unit_price": 50000,
                "cash_unit_price": 55000,
                "is_prepayment_eligible": True,
                "is_active": True,
                "notes": "",
            },
        ]
    }

    refused = client.put(CONTRACT_PRICES.format(contract.id), json=body, headers=admin_claim_headers)

    assert refused.status_code == 400, refused.get_json()
    assert refused.get_json()["data"] == {
        "error_code": "CONTRACT_BANK_PRICE_CASH_ONLY",
        "details": {"product_id": catalogue.pump.id},
    }


@pytest.fixture
def _no_external_io():
    """Celery publish and customer notifications are external I/O."""
    with patch("business_app.tasks.subscription_tasks.create_subscription_delivery_task.delay"), patch(
        "business_app.api.subscriptions.get_notification_service"
    ):
        yield


def _admin_create_body(user, address, lines):
    """The admin Subscriptions page's create (admin_ui/src/pages/Subscriptions.js)."""
    return {
        "user_id": user.id,
        "name": "Weekly Water",
        "frequency": "monthly",
        "delivery_address_id": address.id,
        "payment_method": "cash",
        "items": [{"product_id": product.id, "quantity": quantity} for product, quantity in lines],
    }


def test_the_admin_subscription_routes_carry_the_not_subscribable_code(
    db, client, _no_external_io, sample_user, user_address, auth_headers, admin_claim_headers, sample_product
):
    pump = make_accessory(db, name="Pump")
    created = client.post(
        "/api/v1/subscriptions/",
        json={
            "name": "Subscription - Weekly",
            "frequency": "weekly",
            "delivery_address_id": user_address.id,
            "payment_method": "cash",
            "items": [{"product_id": sample_product.id, "quantity": 2}],
            "auto_renew": True,
            "delivery_time_slot_id": None,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.get_json()
    sub_id = created.get_json()["data"]["subscription"]["id"]

    paths = {
        "admin_create": client.post(
            SUBSCRIPTIONS,
            json=_admin_create_body(sample_user, user_address, [(pump, 1)]),
            headers=admin_claim_headers,
        ),
        "admin_add_item": client.post(
            f"{SUBSCRIPTIONS}/{sub_id}/items", json={"product_id": pump.id, "quantity": 1}, headers=admin_claim_headers
        ),
    }
    # SETUP ONLY: a pump line a legacy plan still holds, saved as a row before subscriptions were water only.
    legacy = SubscriptionItem(
        subscription_id=sub_id,
        product_id=pump.id,
        quantity=1,
        unit_price=Decimal("60000"),
        total_price=Decimal("60000"),
    )
    db.session.add(legacy)
    db.session.commit()
    paths["admin_update_item"] = client.put(
        f"{SUBSCRIPTIONS}/{sub_id}/items/{legacy.id}", json={"quantity": 2}, headers=admin_claim_headers
    )

    for name, response in paths.items():
        assert response.status_code == 400, (name, response.get_json())
        assert response.get_json()["data"] == {
            "error_code": "SUBSCRIPTION_PRODUCT_NOT_SUBSCRIBABLE",
            "details": {"product_id": pump.id},
        }, name


def test_an_uncoded_admin_subscription_refusal_keeps_its_envelope(
    client, _no_external_io, sample_user, user_address, admin_claim_headers
):
    """A refusal without a code or details answers exactly as before: no `data` at all."""
    response = client.post(
        SUBSCRIPTIONS,
        json=_admin_create_body(sample_user, user_address, []),
        headers=admin_claim_headers,
    )

    assert response.status_code == 400, response.get_json()
    assert "data" not in response.get_json()


# --- Fix round 1: the category's kind lock and the admin row's stock number, each published once --------------------


CATEGORIES = "/api/v1/admin/categories"


def _category_row(client, headers, category_id):
    response = client.get(f"{CATEGORIES}?per_page=100", headers=headers)
    assert response.status_code == 200, response.get_json()
    return next(item for item in response.get_json()["data"]["items"] if item["id"] == category_id)


def test_a_category_holding_only_an_inactive_product_publishes_its_kind_as_locked(client, db, admin_claim_headers):
    """The list's `product_count` counts active products only; the lock counts any product. The page reads
    `kind_locked`, the same answer `apply_category_kind` refuses on."""
    from business_app.models.product import ProductCategory

    held = ProductCategory(name="Old water", is_active=True)
    empty = ProductCategory(name="New shelf", is_active=True)
    db.session.add_all([held, empty])
    db.session.commit()
    db.session.add(
        Product(name="Retired 5L", category_id=held.id, size="5L", base_price=Decimal("9000"), is_active=False)
    )
    db.session.commit()

    held_row = _category_row(client, admin_claim_headers, held.id)
    assert (held_row["product_count"], held_row["kind_locked"]) == (0, True)
    assert _category_row(client, admin_claim_headers, empty.id)["kind_locked"] is False

    refused = client.put(f"{CATEGORIES}/{held.id}", json={"kind": "accessory"}, headers=admin_claim_headers)
    assert refused.status_code == 409, refused.get_json()
    assert refused.get_json()["error_code"] == "PRODUCT_CATEGORY_KIND_LOCKED"


def _product_row(client, headers, product_id):
    response = client.get(f"{PRODUCTS}?per_page=100", headers=headers)
    assert response.status_code == 200, response.get_json()
    return next(item for item in response.get_json()["data"]["items"] if item["id"] == product_id)


def _row_stock(row):
    return {key: row[key] for key in ("stock_owner", "stock_quantity", "available_quantity", "stock_status")}


def test_the_admin_row_shows_the_number_its_stock_status_judges(
    client, db, admin_claim_headers, sample_user, sample_category
):
    from tests.integration._van_stock_helpers import receipt
    from tests.integration.stock_rule_builders import order_for, water_product

    pump = make_accessory(db, name="Pump")
    pump.min_stock_level = 2
    db.session.commit()
    assert receipt(client, admin_claim_headers, pump.id, 5).status_code == 201
    order_for(db, sample_user, pump, 3)  # SETUP ONLY: an open order promising 3 of the 5
    tracked = water_product(db, sample_category, "Tracked 19L", stock=7, alert=0)
    untracked = water_product(db, sample_category, "Untracked 19L", stock=4, alert=0, tracked=False)

    # On hand 5 (the ledger's projection), 3 promised: 2 left to sell, at its "Alert at" of 2.
    assert _row_stock(_product_row(client, admin_claim_headers, pump.id)) == {
        "stock_owner": "van_stock",
        "stock_quantity": 5,
        "available_quantity": 2,
        "stock_status": "low_stock",
    }
    assert _row_stock(_product_row(client, admin_claim_headers, tracked.id)) == {
        "stock_owner": "manual",
        "stock_quantity": 7,
        "available_quantity": 7,
        "stock_status": "in_stock",
    }
    assert _row_stock(_product_row(client, admin_claim_headers, untracked.id)) == {
        "stock_owner": "manual",
        "stock_quantity": None,
        "available_quantity": None,
        "stock_status": "not_tracked",
    }


# --- Fix round 2: a marking-code product's Stock tag is its live code pool, as before this task ----------------------


@pytest.mark.parametrize("tracked", [True, False])
def test_a_marking_code_product_shows_its_pool_not_the_stale_column(
    app, db, client, admin_claim_headers, sample_product, tracked
):
    """The column goes stale between marking-code events (prod: 486 beside a pool of 2). The row's Stock number is the
    pool, as `stock_quantity` already publishes it, tracked or not; and `stock_status` judges that same pool (B17, spec
    2026-12-02 §11): 2 codes at an "Alert at" of 10 is low, never the column's "in stock". Untracked stays not
    tracked."""
    from business_app.services.stock_ownership import stock_status
    from tests.integration.test_cash_order_derived_stock import make_derived

    make_derived(app, sample_product.id, available_codes=2)
    sample_product.stock_quantity = 486  # stale, like prod
    sample_product.track_inventory = tracked
    db.session.commit()

    row = _product_row(client, admin_claim_headers, sample_product.id)

    assert (row["stock_owner"], row["stock_quantity"], row["available_quantity"]) == ("marking_codes", 2, 2)
    db.session.expire_all()
    assert sample_product.min_stock_level == 10
    assert row["stock_status"] == ("low_stock" if tracked else "not_tracked")
    assert row["stock_status"] == stock_status(db.session.get(Product, sample_product.id))
