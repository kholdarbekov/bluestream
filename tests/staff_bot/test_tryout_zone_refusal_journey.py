"""A try-out is allowed only inside the delivery zone (owner decision 2026-12-14), as staff meet the refusal.

The backend refuses a try-out address outside TASHKENT_POLYGON before writing anything
(tests/integration/test_tryout_delivery_zone.py drives those routes). Here the staff bot meets that 400:

* the DRIVER's Confirm (`POST /staff/tryouts`, `TRYOUT_ADDRESS_OUTSIDE_ZONE`) turns the summary into the refusal with
  a way back to the address step. The phone, name and products survive, only the refused address is dropped, and
  the next Confirm sends the new pin;
* the SALES AGENT's Confirm (`POST /staff/sales/outlets/<id>/tryouts`, `SALES_TRYOUT_OUTSIDE_ZONE`) is told why
  and ends on the outlet link, not on a Confirm that can only be refused again.

Every test starts at `/start` and drives the real staff dispatcher; only the backend and Telegram are faked.
"""

from __future__ import annotations

import pytest

from business_app.utils.geo_validation import TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE
from staff_bot.handlers.tryouts import ENTER_TRYOUT_ADDRESS
from staff_bot.handlers.sales.tryout import T_CONFIRM
from tests.staff_bot.ptb_harness import DEFAULT_DRIVER_TELEGRAM_ID, build_staff_harness, staff_backend_failure
from tests.staff_bot.test_sales_hub_journey import _agent, _alerts, _calls
from tests.staff_bot.test_sales_tryout_journey import TRYOUTS as SALES_TRYOUTS, CONV as SALES_CONV, _open_tryout
from tests.staff_bot.test_staff_flow_state_and_escapes import (
    LOGIN_ENDPOINT,
    FakeStaffDatabase,
    _curated,
    _login_payload,
    _staff_row,
    _translation_table,
    capture_errors,
)
from tests.zone_address_builders import IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CREATE_CONV = "staff_create_tryout"
DRIVER_TRYOUTS = "/api/v1/staff/tryouts"
PRODUCTS = "/api/v1/products/"
REVERSE_GEOCODE = "/api/v1/addresses/reverse-geocode"
REFUSAL = "The selected location is outside our delivery area (Tashkent)."

DRIVER_KEYS = (
    "staff.tryout.enter_phone",
    "staff.tryout.enter_name",
    "staff.tryout.enter_address_or_location",
    "staff.tryout.send_location",
    "staff.tryout.address_received",
    "staff.tryout.location_received",
    "staff.tryout.select_products",
    "staff.tryout.confirm_create_title",
    "staff.tryout.selected_products",
    "staff.tryout.add_more_products",
    "staff.tryout.created_success",
    "staff.tryout.outside_delivery_area",
    "staff.tryout.reenter_address",
    "staff.confirm",
    "staff.cancel",
)
LANGUAGES = ("en", "uz", "ru")

PRODUCT = {
    "id": 11,
    "name": "Pure Water 19L",
    "flags": {"is_active": True, "is_featured": False},
    "inventory": {"is_tryout_eligible": True, "is_returnable_bottle": True, "min_order_quantity": 1},
}


async def _driver(monkeypatch, language="en"):
    roles = ["delivery_driver"]
    table = {**_translation_table(), **{(lang, key): _curated(key, lang) for key in DRIVER_KEYS for lang in LANGUAGES}}
    harness = await build_staff_harness(
        monkeypatch, translations=table, database=FakeStaffDatabase(staff_user=_staff_row(roles, language))
    )
    harness.backend.route("POST", LOGIN_ENDPOINT, lambda _call: _login_payload(roles, language))
    harness.backend.route("GET", PRODUCTS, lambda _call: {"items": [PRODUCT]})
    harness.errors = capture_errors(harness)
    ops = harness.updates()
    await harness.send(ops.command("start"))
    harness.telegram.reset()
    harness.backend.calls.clear()
    return harness, ops


async def _reach_confirm_with_a_typed_line(harness, ops, line="Chilonzor 12-kv, Tashkent"):
    await harness.send(ops.tap("staff_tryout_create"))
    await harness.send(ops.text("+998901112244"))
    await harness.send(ops.text("Trial"))
    assert harness.conversation_state(CREATE_CONV) == ENTER_TRYOUT_ADDRESS
    await harness.send(ops.text(line))
    await harness.send(ops.tap("staff_tryout_product_11"))
    await harness.send(ops.tap("staff_tryout_qty_11_2"))
    assert "staff_tryout_confirm_create" in harness.telegram.last_shown().callback_data()


def _flow(harness) -> dict:
    return harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]["new_tryout"]


@pytest.mark.parametrize("language", LANGUAGES)
async def test_a_driver_tryout_refused_for_the_zone_goes_back_to_the_address_with_the_products_kept(
    monkeypatch, language
):
    harness, ops = await _driver(monkeypatch, language)
    posted = []

    def create(call):
        posted.append(call.data)
        if len(posted) == 1:
            # The typed line's geocoder reading is outside: the 400 `@handle_api_exception` answers.
            return staff_backend_failure(
                REFUSAL, status_code=400, error_code=TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE, error_type="VALIDATION_ERROR"
            )
        return {"tryout": {"id": 9, "tryout_number": "TRY_000009_26"}}

    harness.backend.route("POST", DRIVER_TRYOUTS, create)
    await _reach_confirm_with_a_typed_line(harness, ops)
    harness.telegram.reset()

    await harness.send(ops.tap("staff_tryout_confirm_create"))

    assert posted[0]["address"]["full_address"] == "Chilonzor 12-kv, Tashkent"
    assert (posted[0]["address"]["latitude"], posted[0]["address"]["longitude"]) == (None, None)
    refusal = harness.telegram.last_shown()
    assert refusal.text == _curated("staff.tryout.outside_delivery_area", language)
    assert refusal.callback_data() == ["staff_tryout_readdress", "staff_back_to_main"]
    assert refusal.button_labels()[0] == f"📍 {_curated('staff.tryout.reenter_address', language)}"
    assert _alerts(harness) == [], "the screen says it once; no second, generic alert"

    harness.telegram.reset()
    await harness.send(ops.tap("staff_tryout_readdress"))

    assert harness.conversation_state(CREATE_CONV) == ENTER_TRYOUT_ADDRESS
    prompt = harness.telegram.last_shown()
    assert prompt.text == _curated("staff.tryout.enter_address_or_location", language)
    assert prompt.reply_markup["keyboard"][0][0]["request_location"] is True
    flow = _flow(harness)
    assert "full_address" not in flow and "latitude" not in flow
    assert flow["phone"] and flow["first_name"] == "Trial"
    assert [(item["product_id"], item["quantity"]) for item in flow["items"]] == [(11, 2)]

    # The driver shares a pin inside the zone, and the next Confirm sends it with the products they chose.
    harness.backend.route("POST", REVERSE_GEOCODE, lambda _call: {
        "formatted_address": "Amir Temur 1, Tashkent", "district": "Yunusobod", "city": "Tashkent",
    })
    await harness.send(ops.location(IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE))
    await harness.send(ops.tap("staff_tryout_products_done"))
    await harness.send(ops.tap("staff_tryout_confirm_create"))

    assert len(posted) == 2
    assert posted[1]["address"]["full_address"] == "Amir Temur 1, Tashkent"
    assert (posted[1]["address"]["latitude"], posted[1]["address"]["longitude"]) == (IN_ZONE_LATITUDE, IN_ZONE_LONGITUDE)
    assert posted[1]["items"] == [{"product_id": 11, "quantity": 2}]
    assert posted[1]["trial_contact"]["first_name"] == "Trial"
    assert "TRY_000009_26" in harness.telegram.last_shown().text
    assert harness.errors == []


async def test_the_refusals_cancel_drops_the_flow(monkeypatch):
    harness, ops = await _driver(monkeypatch)
    harness.backend.route("POST", DRIVER_TRYOUTS, lambda _call: staff_backend_failure(
        REFUSAL, status_code=400, error_code=TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE, error_type="VALIDATION_ERROR"
    ))
    await _reach_confirm_with_a_typed_line(harness, ops)
    await harness.send(ops.tap("staff_tryout_confirm_create"))

    await harness.send(ops.tap("staff_back_to_main"))

    assert "new_tryout" not in harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]
    assert len(_calls(harness, "POST", DRIVER_TRYOUTS)) == 1
    assert harness.errors == []


async def test_a_field_tryout_refused_for_the_zone_ends_on_the_outlet_link(monkeypatch):
    harness, ops, _labels = await _agent(monkeypatch, extra_keys=("staff.sales.error.tryout_outside_zone",))
    harness.backend.route("POST", SALES_TRYOUTS, lambda _call: staff_backend_failure(
        REFUSAL, status_code=400, error_code="SALES_TRYOUT_OUTSIDE_ZONE", details={"outlet_id": 5},
        error_type="VALIDATION_ERROR",
    ))
    await _open_tryout(harness, ops)
    await harness.send(ops.tap("staff_sales_t_p_11"))
    await harness.send(ops.tap("staff_sales_t_qty_11_2"))
    await harness.send(ops.tap("staff_sales_t_done"))
    await harness.send(ops.tap("staff_sales_t_skip"))
    assert harness.conversation_state(SALES_CONV) == T_CONFIRM

    await harness.send(ops.tap("staff_sales_t_confirm"))

    copy = _curated("staff.sales.error.tryout_outside_zone", "en")
    assert any(copy in alert for alert in _alerts(harness)), _alerts(harness)
    screen = harness.telegram.last_shown()
    assert copy in screen.text
    assert screen.callback_data() == ["staff_sales_outlet_5"]
    assert harness.conversation_state(SALES_CONV) is None
    assert "sales_tryout" not in harness.application.user_data[DEFAULT_DRIVER_TELEGRAM_ID]

    # The old Confirm is dead: nothing is posted a second time.
    await harness.send(ops.tap("staff_sales_t_confirm"))
    assert len(_calls(harness, "POST", SALES_TRYOUTS)) == 1
