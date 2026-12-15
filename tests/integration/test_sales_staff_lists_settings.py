"""Settings group `sales_staff`, the screens' lists and windows (spec 2026-12-13): the staff bot's quick-pick grids
(SALES_STOCK_QTY_CHOICES, SALES_EMPTIES_QTY_CHOICES, SALES_TRYOUT_QTY_CHOICES), SALES_APPROVALS_SHOWN,
SALES_PAY_LIST_SHOWN, SALES_PAY_ADJUSTMENTS_SHOWN, SALES_REPORT_DEFAULT_DAYS, SALES_OUTLET_VISITS_WINDOW_DAYS and
PRODUCT_DEFAULT_MAX_STOCK_LEVEL; plus the payment menus' basket cap, BASKET_ITEMS_MAX.

Each was a code literal (staff bot tuples and module constants, backend module constants, admin UI constants, a
column default). Each is saved here through the real `PATCH /api/v1/admin/settings` with an admin token and read back
where its consumer reads it: the bot's settings snapshot (`shared/settings/bot_sync.py`, the path the staff bot loads
the rows through), the admin client settings, the sales report route, the agent's earnings route, the admin product
create and the customer payment menu. With no override row each is exactly the literal it replaced.
"""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text

from business_app import db as database
from business_app.models.product import Product
from business_app.utils import local_windows
from shared.enums import OrderStatus
from shared.settings import REGISTRY, get_setting
from shared.settings.bot_sync import SELECT_OVERRIDES, load_settings_snapshot
from tests.integration.sales_pay_builders import local_at, make_agent_order, move_clock, pay_world
from tests.integration.test_admin_settings_api import CLIENT, _client, _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_sales_pay_agent_earnings_api import my_earnings, set_status

pytestmark = pytest.mark.integration

# Each key and the literal its readers used before it became a setting.
TODAY = {
    "SALES_STOCK_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50],
    "SALES_EMPTIES_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20],
    "SALES_TRYOUT_QTY_CHOICES": [0, 1, 2, 3, 4, 5, 6],
    "SALES_APPROVALS_SHOWN": 20,
    "SALES_PAY_LIST_SHOWN": 20,
    "SALES_PAY_ADJUSTMENTS_SHOWN": 3,
    "SALES_REPORT_DEFAULT_DAYS": 7,
    "SALES_OUTLET_VISITS_WINDOW_DAYS": 90,
    "PRODUCT_DEFAULT_MAX_STOCK_LEVEL": 1000,
    "BASKET_ITEMS_MAX": 50,
}
PLAN_VS_FACT = "/api/v1/admin/sales/plan-vs-fact"
ADMIN_PRODUCTS = "/api/v1/admin/products"
CUSTOMER_MENU = "/api/v1/payments/methods"


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def _refused(response, key):
    assert response.status_code == 400, response.get_data(as_text=True)
    return response.get_json()["data"]["errors"][key]


class _RowsAsTheBotReadsThem:
    """The staff bot's `DatabaseManager.fetchall`, over the test database: the `app_settings` rows, JSON as text."""

    async def fetchall(self, query):
        assert query == SELECT_OVERRIDES
        rows = database.session.execute(text("SELECT key, CAST(value AS TEXT) AS value FROM app_settings"))
        return [dict(row._mapping) for row in rows]


def _bot_snapshot_after_save():
    """Load the saved rows the way the staff bot does on start and every refresh."""
    assert asyncio.run(load_settings_snapshot(_RowsAsTheBotReadsThem())) is True


# ── zero rows: nothing changes ────────────────────────────────────────────


@pytest.mark.parametrize("key", sorted(TODAY))
def test_with_no_override_each_setting_is_the_literal_its_readers_used(app, key):
    definition = REGISTRY[key]
    assert definition.group == "sales_staff"
    with app.app_context():
        assert definition.default() == TODAY[key] == get_setting(key)
    value = definition.coerce(definition.to_json(definition.default()))
    definition.check(value)  # today's value is in bounds
    if definition.validate is not None:  # and passes its own rule against today's other values
        effective = {other: REGISTRY[other].default() for other in definition.depends_on}
        assert definition.validate(value, effective) is None


def test_the_basket_cap_is_its_own_value_not_the_order_cap(app):
    """BASKET_ITEMS_MAX stays the env-backed constant it was (business_config), separate from MAX_ORDER_ITEMS: the
    basket counts raw pairs, the order distinct products, and editing one never moves the other. It only may never be
    below the order cap (owner decision 17), so its rule reads that key."""
    from shared import business_config

    with app.app_context():
        assert get_setting("BASKET_ITEMS_MAX") == business_config.BASKET_ITEMS_MAX
        assert REGISTRY["BASKET_ITEMS_MAX"].depends_on == ("MAX_ORDER_ITEMS",)


# ── the staff bot's quick-pick grids ──────────────────────────────────────


def test_a_saved_grid_reaches_the_staff_bot_snapshot(app, db, admin):  # noqa: F811
    _ok(_patch(app, admin, {"SALES_STOCK_QTY_CHOICES": [0, 6, 12, 24], "SALES_TRYOUT_QTY_CHOICES": [0, 2, 4]}))

    with app.app_context():
        _bot_snapshot_after_save()
        assert get_setting("SALES_STOCK_QTY_CHOICES") == [0, 6, 12, 24]
        assert get_setting("SALES_TRYOUT_QTY_CHOICES") == [0, 2, 4]
        assert get_setting("SALES_EMPTIES_QTY_CHOICES") == TODAY["SALES_EMPTIES_QTY_CHOICES"]


@pytest.mark.parametrize(
    "grid, message",
    [
        ([1, 2, 3], "The list must start with 0"),
        ([0, 5, 3], "Each number must be larger than the one before it"),
        ([0, 5, 5], "Each number must be larger than the one before it"),
        (list(range(31)), "At most 30 numbers"),
        # The order screen draws this grid too: it is held to the order line's ceiling, min(500, 100).
        ([0, 10, 200], "The largest number cannot be above the maximum quantity of one product (100), the most an "
                       "order line may carry"),
    ],
)
def test_a_grid_the_bot_could_not_use_is_refused(app, db, admin, grid, message):  # noqa: F811
    assert _refused(_patch(app, admin, {"SALES_STOCK_QTY_CHOICES": grid}), "SALES_STOCK_QTY_CHOICES") == message
    with app.app_context():
        assert get_setting("SALES_STOCK_QTY_CHOICES") == TODAY["SALES_STOCK_QTY_CHOICES"]


def test_the_empties_grid_is_held_only_to_the_largest_stock_count(app, db, admin):  # noqa: F811
    """Empties are a count, never an order line: up to SALES_STOCK_QTY_MAX (500), above the per-item order cap."""
    _ok(_patch(app, admin, {"SALES_EMPTIES_QTY_CHOICES": [0, 10, 200]}))
    response = _patch(app, admin, {"SALES_EMPTIES_QTY_CHOICES": [0, 10, 600]})
    assert _refused(response, "SALES_EMPTIES_QTY_CHOICES") == (
        "The largest number cannot be above the largest stock count (500)"
    )


def test_a_try_out_grid_above_the_order_line_ceiling_is_refused(app, db, admin):  # noqa: F811
    """TryoutService refuses a line above `effective_line_qty_max()`, so the grid may not offer one."""
    response = _patch(app, admin, {"SALES_TRYOUT_QTY_CHOICES": [0, 50, 101]})
    assert _refused(response, "SALES_TRYOUT_QTY_CHOICES") == (
        "The largest number cannot be above the maximum quantity of one product (100), the most an order line may "
        "carry"
    )
    _ok(_patch(app, admin, {"SALES_TRYOUT_QTY_CHOICES": [0, 50, 100]}))


def test_lowering_the_per_item_order_cap_below_the_order_grid_is_refused(app, db, admin):  # noqa: F811
    """MAX_QUANTITY_PER_ITEM (group orders) is the order line's other ceiling: lowering it below the order screen's
    grid (today's top button is 50) would make that button a 400 on every tap, so the save is refused."""
    from business_app.services.sales.replenishment_service import effective_line_qty_max

    response = _patch(app, admin, {"MAX_QUANTITY_PER_ITEM": 40})
    assert _refused(response, "SALES_STOCK_QTY_CHOICES") == (
        "The largest number cannot be above the maximum quantity of one product (40), the most an order line may "
        "carry"
    )
    with app.app_context():
        assert get_setting("MAX_QUANTITY_PER_ITEM") == 100

    # Saved together with an order grid that fits, it goes through, and the grid's top is what the backend accepts.
    _ok(_patch(app, admin, {"MAX_QUANTITY_PER_ITEM": 40, "SALES_STOCK_QTY_CHOICES": [0, 5, 10, 20, 40]}))
    with app.app_context():
        assert get_setting("SALES_STOCK_QTY_CHOICES")[-1] == effective_line_qty_max() == 40


def test_lowering_the_largest_stock_count_below_a_grid_is_refused(app, db, admin):  # noqa: F811
    """The grids depend on SALES_STOCK_QTY_MAX: a save of the ceiling alone re-runs their rule, so the bot never
    offers a count the backend refuses (SALES_STOCK_QTY_INVALID)."""
    response = _patch(app, admin, {"SALES_STOCK_QTY_MAX": 40})
    assert _refused(response, "SALES_STOCK_QTY_CHOICES") == (
        "The largest number cannot be above the largest stock count (40)"
    )
    # Saved together with grids that fit, it goes through.
    _ok(_patch(app, admin, {
        "SALES_STOCK_QTY_MAX": 40, "SALES_STOCK_QTY_CHOICES": [0, 10, 20, 40], "SALES_EMPTIES_QTY_CHOICES": [0, 5, 10],
    }))
    with app.app_context():
        assert get_setting("SALES_STOCK_QTY_MAX") == 40


def test_the_try_out_grid_must_start_at_zero(app, db, admin):  # noqa: F811
    response = _patch(app, admin, {"SALES_TRYOUT_QTY_CHOICES": [1, 2]})
    assert _refused(response, "SALES_TRYOUT_QTY_CHOICES") == "The list must start with 0"


# ── the admin UI's sales windows ──────────────────────────────────────────


def test_the_admin_ui_reads_both_sales_windows_from_the_client_settings(app, db, admin):  # noqa: F811
    published = _ok(_client(app).get(CLIENT, headers=admin)).get_json()["data"]
    assert (published["SALES_REPORT_DEFAULT_DAYS"], published["SALES_OUTLET_VISITS_WINDOW_DAYS"]) == (7, 90)

    _ok(_patch(app, admin, {"SALES_REPORT_DEFAULT_DAYS": 14, "SALES_OUTLET_VISITS_WINDOW_DAYS": 30}))

    published = _ok(_client(app).get(CLIENT, headers=admin)).get_json()["data"]
    assert (published["SALES_REPORT_DEFAULT_DAYS"], published["SALES_OUTLET_VISITS_WINDOW_DAYS"]) == (14, 30)


def test_the_outlet_visits_window_stays_inside_the_report_range_cap(app, db, admin):  # noqa: F811
    """At most 90 days: the lowest SALES_METRICS_MAX_RANGE_DAYS allows, so the outlet tab is never refused."""
    assert REGISTRY["SALES_OUTLET_VISITS_WINDOW_DAYS"].max <= REGISTRY["SALES_METRICS_MAX_RANGE_DAYS"].min
    assert _patch(app, admin, {"SALES_OUTLET_VISITS_WINDOW_DAYS": 91}).status_code == 400


def test_a_sales_report_asked_for_without_dates_covers_the_saved_days(app, db, admin):  # noqa: F811
    with app.app_context():
        today = local_windows.local_date()
    first = _ok(_client(app).get(PLAN_VS_FACT, headers=admin)).get_json()["data"]
    assert (first["start_date"], first["end_date"]) == ((today - timedelta(days=6)).isoformat(), today.isoformat())

    _ok(_patch(app, admin, {"SALES_REPORT_DEFAULT_DAYS": 14}))

    second = _ok(_client(app).get(PLAN_VS_FACT, headers=admin)).get_json()["data"]
    assert (second["start_date"], second["end_date"]) == ((today - timedelta(days=13)).isoformat(), today.isoformat())


# ── the agent's earnings: SALES_PAY_LIST_SHOWN ────────────────────────────


@pytest.fixture
def world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    return pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)


def test_the_earnings_pipeline_lists_the_saved_number_and_counts_every_waiting_order(
    app, client, db, world, admin, sales_agent_user, sales_agent_auth_headers  # noqa: F811
):
    move_clock(world, local_at(2026, 10, 12, 9))
    for _ in range(5):
        order = make_agent_order(world.db, world.agent, world.store, [(world.products.water, 1)],
                                 delivered_at=None, paid_at=None)
        if order.status == OrderStatus.PENDING:
            set_status(world.client, world.headers, order, "confirmed")

    pipeline = my_earnings(client, sales_agent_auth_headers, sales_agent_user)["pipeline"]
    assert (pipeline["count"], len(pipeline["items"])) == (5, 5)

    _ok(_patch(app, admin, {"SALES_PAY_LIST_SHOWN": 3}))

    pipeline = my_earnings(client, sales_agent_auth_headers, sales_agent_user)["pipeline"]
    assert (pipeline["count"], len(pipeline["items"])) == (5, 3)
    database.session.commit()


# ── PRODUCT_DEFAULT_MAX_STOCK_LEVEL ───────────────────────────────────────


def _create_product(app, admin, sku, category_id):  # noqa: F811
    """The admin product create modal's body: no max stock level (the form has no such field)."""
    response = _client(app).post(
        ADMIN_PRODUCTS,
        json={
            "name": f"Water {sku}", "description": "Settings test", "category_id": category_id, "sku": sku,
            "price": 16000, "stock_quantity": 40, "min_order_quantity": 1, "volume": 19.0, "status": "active",
            "is_featured": False, "is_tryout_eligible": False, "images": [],
        },
        headers=admin,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]["product"]["id"]


def test_a_new_product_takes_the_saved_full_stock_level(app, db, admin, sample_category):  # noqa: F811
    first = _create_product(app, admin, "SET-MAX-1", sample_category.id)
    _ok(_patch(app, admin, {"PRODUCT_DEFAULT_MAX_STOCK_LEVEL": 300}))
    second = _create_product(app, admin, "SET-MAX-2", sample_category.id)

    with app.app_context():
        assert database.session.get(Product, first).max_stock_level == 1000  # already added: keeps its own level
        assert database.session.get(Product, second).max_stock_level == 300


def test_a_product_saved_without_the_field_takes_the_setting_as_column_default(app, db, admin, sample_category):  # noqa: F811,E501
    _ok(_patch(app, admin, {"PRODUCT_DEFAULT_MAX_STOCK_LEVEL": 250}))
    with app.app_context():
        product = Product(name="Column default", base_price=1000, category_id=sample_category.id, sku="SET-MAX-3")
        database.session.add(product)
        database.session.commit()
        assert product.max_stock_level == 250


# ── the payment menus' basket cap: BASKET_ITEMS_MAX ───────────────────────


def test_the_payment_menu_refuses_a_basket_longer_than_the_saved_basket_cap(
    app, client, db, admin, auth_headers, sample_product  # noqa: F811
):
    three = ",".join(f"{sample_product.id}:1" for _ in range(3))
    assert client.get(CUSTOMER_MENU, query_string={"items": three}, headers=auth_headers).status_code == 200

    # The order cap does not move the basket cap.
    _ok(_patch(app, admin, {"MAX_ORDER_ITEMS": 2, "MAX_CART_ITEMS": 2, "MAX_SUBSCRIPTION_ITEMS": 2}))
    assert client.get(CUSTOMER_MENU, query_string={"items": three}, headers=auth_headers).status_code == 200

    _ok(_patch(app, admin, {"BASKET_ITEMS_MAX": 2}))

    refused = client.get(CUSTOMER_MENU, query_string={"items": three}, headers=auth_headers)
    assert refused.status_code == 400
    assert refused.get_json()["data"]["error_code"] == "BASKET_ITEMS_INVALID"
    two = ",".join(f"{sample_product.id}:1" for _ in range(2))
    assert client.get(CUSTOMER_MENU, query_string={"items": two}, headers=auth_headers).status_code == 200


def test_the_basket_cap_is_never_below_the_order_cap_whichever_is_saved(app, db, admin):  # noqa: F811
    """Owner decision 17: a basket the order would accept is never refused by the payment menus. The refusal sits on
    the basket cap, whether the admin lowers it or raises the order cap above it."""
    order_cap = get_setting("MAX_ORDER_ITEMS")

    lowered = _refused(_patch(app, admin, {"BASKET_ITEMS_MAX": order_cap - 1}), "BASKET_ITEMS_MAX")
    assert lowered == f"Must not be below the maximum products in one order ({order_cap})"

    above = get_setting("BASKET_ITEMS_MAX") + 1
    raised = _patch(app, admin, {"MAX_ORDER_ITEMS": above})
    assert _refused(raised, "BASKET_ITEMS_MAX") == f"Must not be below the maximum products in one order ({above})"
    assert get_setting("MAX_ORDER_ITEMS") == order_cap

    # Equal is fine, and raising both together goes through.
    _ok(_patch(app, admin, {"BASKET_ITEMS_MAX": order_cap}))
    _ok(_patch(app, admin, {"MAX_ORDER_ITEMS": above, "BASKET_ITEMS_MAX": above}))
