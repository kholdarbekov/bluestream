"""The `orders` group's subscription settings on the admin Settings page (spec 2026-12-13).

Each value is saved through `PATCH /api/v1/admin/settings` the way the admin UI saves it (an admin role CLAIM), then
the consumer's real path answers by it, driven with the bodies the website sends (`_Web`: cookie JWT + CSRF):

- MAX_SUBSCRIPTION_ITEMS: the items save (`PUT /subscriptions/<id>/items`) and the create (`POST /subscriptions/`);
- SUBSCRIPTION_UPCOMING_DATES_SHOWN: the waterline `upcoming_dates` of the detail and the list (the website's
  My subscriptions page and the customer bot render it as is);
- SUBSCRIPTION_ORDER_LEAD_DAYS: the published "We'll place this order on ..." date and the daily billing run
  (`process_daily_subscription_billing`), which creates the order that many days before its delivery.

With no row each answers exactly as before the Settings page existed (10 products, 4 dates, 1 day).
"""

from datetime import timedelta

import pytest

from business_app.tasks.subscription_tasks import process_daily_subscription_billing
from shared import business_config
from shared.settings import get_setting
from tests.integration.test_subscription_action_guards import (  # noqa: F401  (fixtures)
    BASE,
    THURSDAY,
    WEEK,
    _create,
    _external_io,
    _orders,
    _state,
    build,
    clock,
    cups,
    every_day_slot,
    jug,
    monday,
    web,
)
from tests.integration.test_subscription_page_data import bottle, long_en, seeded  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration

SETTINGS = "/api/v1/admin/settings"
RESET = "/api/v1/admin/settings/reset"


@pytest.fixture
def admin(app, admin_claim_headers):
    """The admin UI's own client: no cookies, so the storefront customer's JWT cookie never rides along."""
    client = app.test_client(use_cookies=False)

    def call(method, path, body):
        return getattr(client, method)(path, json=body, headers=admin_claim_headers)

    return call


def saved(admin, changes):
    response = admin("patch", SETTINGS, {"changes": changes})
    assert response.status_code == 200, response.get_data(as_text=True)


def reset(admin, keys):
    response = admin("post", RESET, {"keys": keys})
    assert response.status_code == 200, response.get_data(as_text=True)


def _detail(web, sub_id):
    response = web.get(f"{BASE}/{sub_id}?lang=en")
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["subscription"]


def _listed(web, sub_id):
    response = web.get(f"{BASE}/?lang=en")
    assert response.status_code == 200, response.get_json()
    [row] = [row for row in response.get_json()["data"]["items"] if row["id"] == sub_id]
    return row


def test_with_no_row_every_value_is_the_one_the_code_used_before(app):
    with app.app_context():
        assert get_setting("MAX_SUBSCRIPTION_ITEMS") == app.config["MAX_SUBSCRIPTION_ITEMS"] == 10
        assert get_setting("SUBSCRIPTION_ORDER_LEAD_DAYS") == business_config.SUBSCRIPTION_ORDER_LEAD_DAYS == 1
        assert get_setting("SUBSCRIPTION_UPCOMING_DATES_SHOWN") == 4


def test_the_saved_product_cap_refuses_a_bigger_subscription_on_create_and_on_the_items_save(
    db, web, admin, build, user_address, sample_product, cups, jug, every_day_slot
):
    sub_id = build()  # two products
    three = [
        {"product_id": sample_product.id, "quantity": 1},
        {"product_id": cups.id, "quantity": 1},
        {"product_id": jug.id, "quantity": 1},
    ]

    saved(admin, {"MAX_SUBSCRIPTION_ITEMS": 2})
    refused = web.put(f"{BASE}/{sub_id}/items?lang=en", {"items": three, "expected_state": _state(web, sub_id)})
    assert refused.status_code == 400
    assert refused.get_json()["message"] == "A subscription can hold up to 2 products."
    create = {
        "name": "Office water",
        "frequency": "weekly",
        "delivery_day_of_week": THURSDAY,
        "delivery_address_id": user_address.id,
        "payment_method": "click",
        "items": three,
        "auto_renew": True,
        "delivery_time_slot_id": every_day_slot.id,
    }
    refused = web.post(f"{BASE}/?lang=en", create)
    assert refused.status_code == 400
    assert refused.get_json()["message"] == "A subscription can hold up to 2 products."

    reset(admin, ["MAX_SUBSCRIPTION_ITEMS"])  # back to 10
    accepted = web.put(f"{BASE}/{sub_id}/items?lang=en", {"items": three, "expected_state": _state(web, sub_id)})
    assert accepted.status_code == 200, accepted.get_json()


def test_the_product_cap_may_not_exceed_the_order_cap(db, admin):
    too_big = admin("patch", SETTINGS, {"changes": {"MAX_SUBSCRIPTION_ITEMS": business_config.MAX_ORDER_ITEMS + 1}})
    assert too_big.status_code == 400, too_big.get_data(as_text=True)
    assert "MAX_SUBSCRIPTION_ITEMS" in too_big.get_data(as_text=True)

    # The other side of the rule: lowering the order cap below today's 10 subscription products is refused too.
    lowered = admin("patch", SETTINGS, {"changes": {"MAX_ORDER_ITEMS": 5}})
    assert lowered.status_code == 400, lowered.get_data(as_text=True)
    assert "MAX_SUBSCRIPTION_ITEMS" in lowered.get_data(as_text=True)

    saved(admin, {"MAX_ORDER_ITEMS": 5, "MAX_CART_ITEMS": 5, "MAX_SUBSCRIPTION_ITEMS": 5})  # lowered together


def test_the_saved_number_of_upcoming_dates_is_what_the_subscription_card_lists(
    db, web, admin, user_address, sample_product, every_day_slot, monday
):
    sub_id = _create(web, user_address.id, [{"product_id": sample_product.id, "quantity": 2}],
                     delivery_time_slot_id=every_day_slot.id)
    thursday = monday + timedelta(days=3)
    four = [bottle(thursday + WEEK * n, "planned") for n in range(4)]
    assert _detail(web, sub_id)["upcoming_dates"] == four

    saved(admin, {"SUBSCRIPTION_UPCOMING_DATES_SHOWN": 2})
    assert _detail(web, sub_id)["upcoming_dates"] == four[:2]
    assert _listed(web, sub_id)["upcoming_dates"] == four[:2]

    saved(admin, {"SUBSCRIPTION_UPCOMING_DATES_SHOWN": 6})
    assert _detail(web, sub_id)["upcoming_dates"] == [bottle(thursday + WEEK * n, "planned") for n in range(6)]

    reset(admin, ["SUBSCRIPTION_UPCOMING_DATES_SHOWN"])
    assert _detail(web, sub_id)["upcoming_dates"] == four


def test_the_saved_lead_moves_the_order_day_on_the_page_and_in_the_billing_run(
    db, web, admin, clock, user_address, sample_product, every_day_slot, monday
):
    sub_id = _create(web, user_address.id, [{"product_id": sample_product.id, "quantity": 2}],
                     delivery_time_slot_id=every_day_slot.id)
    thursday = monday + timedelta(days=3)

    # No row: the order is created one day ahead, on Wednesday; Tuesday's run creates nothing.
    assert _detail(web, sub_id)["upcoming_delivery"]["will_place_on_label"] == long_en(thursday - timedelta(days=1))
    clock.at(monday + timedelta(days=1))
    process_daily_subscription_billing()
    assert _orders(db, sub_id) == []

    # Two days ahead: the page says Tuesday, and Tuesday's run creates Thursday's order.
    saved(admin, {"SUBSCRIPTION_ORDER_LEAD_DAYS": 2})
    assert _detail(web, sub_id)["upcoming_delivery"]["will_place_on_label"] == long_en(thursday - timedelta(days=2))
    process_daily_subscription_billing()
    [created] = _orders(db, sub_id)
    assert created.delivery_date == thursday


def test_the_lead_is_bounded(db, admin):
    for refused in (0, 8):
        response = admin("patch", SETTINGS, {"changes": {"SUBSCRIPTION_ORDER_LEAD_DAYS": refused}})
        assert response.status_code == 400, response.get_data(as_text=True)
