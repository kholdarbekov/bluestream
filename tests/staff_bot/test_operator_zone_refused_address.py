"""The operator's phone order never offers an address the delivery zone refuses (zone-refusal plan 2026-12-14 §3, §4.5).

The backend publishes the answer on every address row (`UserAddress.to_dict()`'s `in_delivery_zone`, built here by
the real serializer through `address_row`) and refuses a phone order to such an address with a 400 whose top-level
`error_code` is ORDER_ADDRESS_OUTSIDE_DELIVERY_ZONE. The bot reads the field, never the coordinates:

* the order's address picker draws such a row as `🚫 {name} — {outside delivery area}` sending `staff_op_addr_out`,
  whose tap is an alert and nothing else, and the order stays at its address step;
* the add-address duplicate screen's "Use" is the same button (one builder, `OperatorKeyboards.address_button`);
* a refused create (a screen drawn before the address moved out) reads the staff copy, not "check the data".

Every test starts at `/start` and drives the real staff dispatcher; only the backend and Telegram are faked.
"""

from __future__ import annotations

import pytest

from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE
from staff_bot.handlers.operator.create_order import CONFIRM_ORDER, SELECT_ADDRESS, SELECT_PRODUCTS
from staff_bot.handlers.operator.manage_address import ADDRESS_DUPLICATE
from staff_bot.keyboards.operator import ADDRESS_OUTSIDE_ZONE_CALLBACK

from tests.integration.address_row_builders import address_row
from tests.staff_bot.ptb_harness import staff_backend_failure
from tests.staff_bot.test_operator_address_duplicate_dispatcher import (
    UY,
    UY_ID,
    possible_duplicate,
    reach_confirm_inside_an_order,
)
from tests.staff_bot.test_staff_operator_journey_dispatcher import (
    CLIENT_ID,
    CLIENT_PHONE,
    CREATE_ORDER_ENDPOINT,
    EXISTING_ADDRESS_ID,
    HOME_ADDRESS,
    OUT_OF_ZONE_PIN,
    PRODUCTS_ENDPOINT,
    SMALL_BOTTLE_ID,
    OperatorWorld,
    _curated,
    _translation_table,
    alerts,
    backend_calls,
    build_staff,
    capture_errors,
    last_screen,
    menu_label,
    sign_in,
    texts,
    user_data,
    wire_backend,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CREATE_ORDER = "staff_create_order"
ADD_ADDRESS = "staff_add_address"

ZONE_COPY = (
    "staff.error.api.order_address_outside_zone",
    "staff.operator.address_outside_zone_tag",
    "staff.operator.address_duplicate_prompt",
    "staff.operator.address_duplicate_use",
    "staff.operator.address_duplicate_create_anyway",
)

# A saved address in Samarkand, as the operator's address list serves it.
FAR_ID = 9077
FAR = address_row(
    FAR_ID,
    title="Dacha",
    full_address="Samarqand, Registon ko'chasi 5",
    latitude=OUT_OF_ZONE_PIN[0],
    longitude=OUT_OF_ZONE_PIN[1],
)


def _refused_label(name: str) -> str:
    return f"🚫 {name} — {_curated('staff.operator.address_outside_zone_tag', 'en')}"


@pytest.fixture
async def operator(monkeypatch):
    table = _translation_table(
        {(language, key): _curated(key, language) for key in ZONE_COPY for language in ("en", "uz", "ru")}
    )
    harness = await build_staff(monkeypatch, roles=["operator"], language="en", translations=table)
    harness.world = wire_backend(harness, OperatorWorld())
    harness.world.addresses = [dict(HOME_ADDRESS), dict(FAR)]
    harness.errors = capture_errors(harness)
    return harness


def test_the_rows_carry_the_backends_own_answer():
    """The fixture rows are the serializer's: the field is the backend's rule, never this file's."""
    assert HOME_ADDRESS["in_delivery_zone"] is True
    assert FAR["in_delivery_zone"] is False
    assert UY["in_delivery_zone"] is True


async def test_the_picker_tags_an_out_of_zone_address_and_its_tap_only_explains(operator):
    ops, labels = await sign_in(operator)
    await operator.send(ops.text(menu_label(labels, "staff.menu.create_order")))
    await operator.send(ops.text(CLIENT_PHONE))
    await operator.send(ops.tap(f"staff_op_order_{CLIENT_ID}"))
    assert operator.conversation_state(CREATE_ORDER) == SELECT_ADDRESS

    picker = last_screen(operator)
    assert picker.callback_data() == [
        f"staff_op_addr_{EXISTING_ADDRESS_ID}",
        ADDRESS_OUTSIDE_ZONE_CALLBACK,
        f"staff_op_add_addr_{CLIENT_ID}",
        "staff_back_to_main",
    ]
    assert picker.button_labels()[:2] == ["📍 Uy", _refused_label("Dacha")]

    operator.telegram.reset()
    operator.backend.calls.clear()
    await operator.send(ops.tap(ADDRESS_OUTSIDE_ZONE_CALLBACK))

    assert alerts(operator) == [_curated("staff.error.api.order_address_outside_zone", "en")]
    (answer,) = operator.telegram.of("answerCallbackQuery")
    assert answer.params.get("show_alert") is True
    assert operator.telegram.shown == [], "the picker must stay exactly as it was"
    assert backend_calls(operator, "GET", PRODUCTS_ENDPOINT) == [], "the refused tap must not move the order on"
    assert operator.conversation_state(CREATE_ORDER) == SELECT_ADDRESS
    assert "delivery_address_id" not in user_data(operator)["new_order"]

    # The same picker still works for the address the zone accepts.
    await operator.send(ops.tap(f"staff_op_addr_{EXISTING_ADDRESS_ID}"))
    assert operator.conversation_state(CREATE_ORDER) == SELECT_PRODUCTS
    assert operator.errors == []


async def test_the_refused_button_is_claimed_only_at_the_address_step(operator):
    """`staff_op_addr_out` must never match the picker's `^staff_op_addr_\\d+$`, which would post an id-less address."""
    ops, labels = await sign_in(operator)
    await operator.send(ops.text(menu_label(labels, "staff.menu.create_order")))
    await operator.send(ops.text(CLIENT_PHONE))
    await operator.send(ops.tap(f"staff_op_order_{CLIENT_ID}"))

    claimed = [
        handler.callback.__name__
        for _group, handler in operator.handlers_matching(ops.tap(ADDRESS_OUTSIDE_ZONE_CALLBACK))
        if hasattr(handler, "callback")
    ]
    assert "select_address" not in claimed
    assert operator.handlers_matching(ops.tap(ADDRESS_OUTSIDE_ZONE_CALLBACK)), "the tagged button lands nowhere"


async def test_the_duplicate_screens_use_is_the_same_refused_button(operator):
    """Inside an order, "Use" hands a saved row to the order: an out-of-zone candidate is never offered for it."""
    operator.world.addresses = [dict(UY)]
    ops, _summary = await reach_confirm_inside_an_order(operator)
    far_candidate = FAR | {"distance_m": 40}
    near_candidate = UY | {"distance_m": 14}
    operator.world.address_write = possible_duplicate(near_candidate, far_candidate)
    operator.telegram.reset()

    await operator.send(ops.tap("staff_op_confirm_address"))

    assert operator.conversation_state(ADD_ADDRESS) == ADDRESS_DUPLICATE
    screen = last_screen(operator)
    assert screen.callback_data() == [
        f"staff_op_addr_{UY_ID}",
        ADDRESS_OUTSIDE_ZONE_CALLBACK,
        "staff_op_dup_create",
        "staff_op_dup_back",
    ]
    use = _curated("staff.operator.address_duplicate_use", "en")
    assert screen.button_labels()[:2] == [f"📍 {use}: Uy", _refused_label("Dacha")]

    operator.telegram.reset()
    await operator.send(ops.tap(ADDRESS_OUTSIDE_ZONE_CALLBACK))

    assert alerts(operator) == [_curated("staff.error.api.order_address_outside_zone", "en")]
    assert operator.telegram.shown == []
    assert operator.conversation_state(CREATE_ORDER) == SELECT_ADDRESS
    assert operator.conversation_state(ADD_ADDRESS) == ADDRESS_DUPLICATE, "the duplicate screen stays open"
    assert operator.errors == []


async def test_a_create_refused_for_the_zone_reads_the_staff_copy_and_keeps_the_basket(operator):
    """A stale screen: the address moved out after it was picked. The phone order route answers 400 with the
    top-level code (`@handle_api_exception`), and the operator reads why, on the confirm screen."""
    ops, labels = await sign_in(operator)
    operator.world.order_write = staff_backend_failure(
        "We don't deliver to this address: it is outside our delivery area (Tashkent).",
        status_code=400,
        error_code=ORDER_ADDRESS_OUTSIDE_ZONE_CODE,
        error_type="VALIDATION_ERROR",
    )
    await operator.send(ops.text(menu_label(labels, "staff.menu.create_order")))
    await operator.send(ops.text(CLIENT_PHONE))
    await operator.send(ops.tap(f"staff_op_order_{CLIENT_ID}"))
    await operator.send(ops.tap(f"staff_op_addr_{EXISTING_ADDRESS_ID}"))
    await operator.send(ops.tap(f"staff_op_product_{SMALL_BOTTLE_ID}"))
    await operator.send(ops.tap(f"staff_op_qty_{SMALL_BOTTLE_ID}_2"))
    await operator.send(ops.tap("staff_op_products_done"))
    await operator.send(ops.tap("staff_op_pay_cash"))
    await operator.send(ops.tap("staff_op_skip_notes"))
    assert operator.conversation_state(CREATE_ORDER) == CONFIRM_ORDER
    operator.telegram.reset()

    await operator.send(ops.tap("staff_op_confirm_order"))

    (write,) = backend_calls(operator, "POST", CREATE_ORDER_ENDPOINT)
    assert write.data["delivery_address_id"] == EXISTING_ADDRESS_ID
    assert f"❌ {_curated('staff.error.api.order_address_outside_zone', 'en')}" in texts(operator)
    assert _curated("staff.error.api.validation", "en") not in " ".join(texts(operator))
    assert operator.conversation_state(CREATE_ORDER) == CONFIRM_ORDER
