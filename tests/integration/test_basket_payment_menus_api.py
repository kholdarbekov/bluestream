"""Every payment-method menu sees the basket (spec 2026-11-18 §6.1, §6.4, §6.6): a basket holding a cash-only
product (a pump, a handle) is offered only cash rails. The customer menu never says why and gains no key; the
operator, admin and sales-agent menus publish `basket_restricted`. Driven through the real routes with the `items`
query each client sends (`product_id:quantity,...`)."""

import json

import pytest

from business_app.serializers.basket_serializers import parse_basket_items_query
from business_app.services.payment_service import PaymentService
from business_app.utils.exceptions import ValidationError
from shared.business_config import BASKET_ITEMS_MAX
from shared.payment_methods import is_cod_rail
from tests.integration._van_stock_helpers import make_accessory, pump  # noqa: F401  (`pump` is a fixture)
from tests.integration.sales_route_builders import approved_outlet
from tests.integration.test_staff_sales_visits_api import WORKPLACE_PAYLOAD, _fund_business_account

pytestmark = pytest.mark.integration

CUSTOMER_MENU = "/api/v1/payments/methods"
OPERATOR_MENU = "/api/v1/staff/operator/users/{}/payment-methods"
ADMIN_MENU = "/api/v1/admin/users/{}/payment-methods"
SALES_MENU = "/api/v1/staff/sales/outlets/{}/payment-methods"


@pytest.fixture
def click_configured(app, monkeypatch):
    """Click credentials present, so the customer menu really carries a non-cash rail for the basket to remove."""
    monkeypatch.setitem(app.config, "CLICK_MERCHANT_ID", "merchant")
    monkeypatch.setitem(app.config, "CLICK_SERVICE_ID", "service")


def _codes(methods):
    return [m["method"] for m in methods]


def _customer_methods(client, headers, query=""):
    response = client.get(f"{CUSTOMER_MENU}{query}", headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


# --- the customer menu ---------------------------------------------------------------------------------------


def test_a_pump_in_the_basket_leaves_only_cash_rails(client, auth_headers, pump, sample_product, click_configured):
    everything = _customer_methods(client, auth_headers).get_json()["data"]["available_methods"]
    assert any(not is_cod_rail(m["method"]) for m in everything)  # the basket has something to remove

    r = _customer_methods(client, auth_headers, f"?items={sample_product.id}:2,{pump.id}:1")

    methods = r.get_json()["data"]["available_methods"]
    assert _codes(methods) == ["cash"]
    assert all(is_cod_rail(m["method"]) for m in methods)
    # Never a reason: no flag, no extra key, nothing that says "cash only".
    assert "basket_restricted" not in json.dumps(r.get_json())
    assert set(r.get_json()["data"]) == {"available_methods", "payment_restrictions", "saved_cards"}


def test_a_water_basket_menu_is_byte_identical(client, auth_headers, sample_product, click_configured):
    plain = _customer_methods(client, auth_headers)
    water = _customer_methods(client, auth_headers, f"?items={sample_product.id}:2")

    assert water.get_data() == plain.get_data()


def test_an_empty_items_query_is_todays_menu(client, auth_headers, click_configured):
    empty = _customer_methods(client, auth_headers, "?items=")
    assert empty.get_data() == _customer_methods(client, auth_headers).get_data()


def test_the_items_query_parses_merges_and_refuses(app, client, auth_headers, sample_product, pump):
    with app.app_context():
        assert parse_basket_items_query(f"{sample_product.id}:1,{sample_product.id}:2") == [
            {"product_id": sample_product.id, "quantity": 3}
        ]
        assert parse_basket_items_query(f" {pump.id}:1 , {sample_product.id}:4") == [
            {"product_id": pump.id, "quantity": 1},
            {"product_id": sample_product.id, "quantity": 4},
        ]
        assert parse_basket_items_query(None) is None
        assert parse_basket_items_query("") is None
        assert parse_basket_items_query("   ") is None

    too_many = ",".join(f"{sample_product.id}:1" for _ in range(BASKET_ITEMS_MAX + 1))
    exactly_max = ",".join(f"{sample_product.id}:1" for _ in range(BASKET_ITEMS_MAX))
    for bad in (
        f"{sample_product.id}:x",
        f"{sample_product.id}:0",
        f"{sample_product.id}:-1",
        f"{sample_product.id}",
        f"{sample_product.id}:1,",
        "x:1",
        too_many,
        "99999:1",
    ):
        r = client.get(CUSTOMER_MENU, query_string={"items": bad}, headers=auth_headers)
        assert r.status_code == 400, bad
        assert r.get_json()["data"]["error_code"] == "BASKET_ITEMS_INVALID", bad
        with app.app_context(), pytest.raises(ValidationError) as refused:
            parse_basket_items_query(bad)
        assert refused.value.error_code == "BASKET_ITEMS_INVALID"

    assert client.get(CUSTOMER_MENU, query_string={"items": exactly_max}, headers=auth_headers).status_code == 200


def test_a_free_reward_line_of_a_cash_only_product_keeps_every_method(
    app, client, auth_headers, sample_user, sample_product, pump, click_configured
):
    """No menu query carries a reward line today; the order write path does (`is_reward_item`). The menu builder
    takes the raw basket with the flag, and a free pump leaves the water basket's menu untouched."""
    everything = _customer_methods(client, auth_headers).get_json()["data"]["available_methods"]

    with app.test_request_context():
        methods = PaymentService().get_available_payment_methods(
            sample_user,
            items=[
                {"product_id": sample_product.id, "quantity": 2},
                {"product_id": pump.id, "quantity": 1, "is_reward_item": True},
            ],
        )
        paid_pump = PaymentService().get_available_payment_methods(
            sample_user, items=[{"product_id": pump.id, "quantity": 1}]
        )

    assert methods == everything
    assert _codes(paid_pump) == ["cash"]


# --- the staff menus -----------------------------------------------------------------------------------------


@pytest.fixture
def operator_menu(sample_user, operator_auth_headers):
    return OPERATOR_MENU.format(sample_user.id), operator_auth_headers


@pytest.fixture
def admin_menu(sample_user, admin_claim_headers):
    return ADMIN_MENU.format(sample_user.id), admin_claim_headers


@pytest.fixture
def sales_agent_menu(db, client, sales_agent_auth_headers, operator_auth_headers, sample_product):
    """A workplace outlet with a funded business account: the agent's menu is cash + business account."""
    outlet = approved_outlet(client, sales_agent_auth_headers, operator_auth_headers, WORKPLACE_PAYLOAD)
    _fund_business_account(db, outlet["user_id"], sample_product)
    return SALES_MENU.format(outlet["id"]), sales_agent_auth_headers


def _staff_menu(client, url, headers, items=None):
    response = client.get(url, query_string={"items": items} if items is not None else None, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()["data"]
    methods = data["methods"] if "methods" in data else data["available_methods"]
    return data, _codes(methods)


@pytest.mark.parametrize("route", ["operator", "admin", "sales_agent"])
def test_staff_menus_take_items_and_publish_basket_restricted(route, request, client, sample_product, pump):
    url, headers = request.getfixturevalue(f"{route}_menu")

    data, everything = _staff_menu(client, url, headers)
    assert data["basket_restricted"] is False
    assert len(everything) > 1 and "cash" in everything

    data, water = _staff_menu(client, url, headers, f"{sample_product.id}:3")
    assert water == everything
    assert data["basket_restricted"] is False

    data, with_pump = _staff_menu(client, url, headers, f"{sample_product.id}:3,{pump.id}:1")
    assert with_pump == ["cash"]
    assert data["basket_restricted"] is True

    data, pump_only = _staff_menu(client, url, headers, f"{pump.id}:1")
    assert pump_only == ["cash"]
    assert data["basket_restricted"] is True


def test_the_sales_agent_menu_answers_methods_and_basket_restricted_only(client, sales_agent_menu, pump):
    url, headers = sales_agent_menu
    data, _ = _staff_menu(client, url, headers, f"{pump.id}:1")

    assert set(data) == {"methods", "basket_restricted"}


@pytest.mark.parametrize("route", ["operator", "admin", "sales_agent"])
def test_a_malformed_staff_items_query_is_a_400(route, request, client):
    url, headers = request.getfixturevalue(f"{route}_menu")

    for bad in ("1:x", "99999:1"):
        response = client.get(url, query_string={"items": bad}, headers=headers)
        assert response.status_code == 400, (bad, response.get_data(as_text=True))
        body = response.get_json()
        # The staff routes answer through `handle_api_exception` (top-level `error_code`, what the staff bot reads);
        # the admin route through `validation_error_response` (`data.error_code`, what the admin UI reads).
        code = body["data"]["error_code"] if route == "admin" else body["error_code"]
        assert code == "BASKET_ITEMS_INVALID"


# --- subscriptions ignore the basket -------------------------------------------------------------------------


def test_the_subscription_context_ignores_items(client, auth_headers, admin_claim_headers, sample_user, pump):
    customer_plain = client.get(CUSTOMER_MENU, query_string={"context": "subscription"}, headers=auth_headers)
    customer_pump = client.get(
        CUSTOMER_MENU, query_string={"context": "subscription", "items": f"{pump.id}:1"}, headers=auth_headers
    )
    assert customer_plain.status_code == customer_pump.status_code == 200
    assert customer_pump.get_data() == customer_plain.get_data()

    admin_url = ADMIN_MENU.format(sample_user.id)
    admin_plain = client.get(admin_url, query_string={"context": "subscription"}, headers=admin_claim_headers)
    admin_pump = client.get(
        admin_url, query_string={"context": "subscription", "items": f"{pump.id}:1"}, headers=admin_claim_headers
    )
    assert admin_plain.status_code == admin_pump.status_code == 200
    assert admin_pump.get_data() == admin_plain.get_data()
