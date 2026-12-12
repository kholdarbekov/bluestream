"""Balance-anchored bottle-return prompt: keyboard + handler wiring."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from staff_bot.keyboards.delivery import DeliveryKeyboards
from staff_bot.handlers.delivery.status_update import StatusUpdateHandler
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (
    FakeDeliveryDesk,  # noqa: F401  (build_driver attaches it)
    _isolated_route_card_state,  # noqa: F401  (autouse fixture: fresh route-card locks per test)
    active_row,
    build_driver,
    capture_errors,
    copy_for,
    literal_fragments,
    sign_in,
    status_writes,
    walk_to_the_door,
)


def _callbacks(markup):
    return [btn.callback_data for row in markup.inline_keyboard for btn in row]


def _new_handler():
    return StatusUpdateHandler.__new__(StatusUpdateHandler)


@pytest.mark.unit
class TestBottleReturnOptionsKeyboard:
    def test_positive_balance_shows_all_custom_none(self):
        markup = DeliveryKeyboards.bottle_return_options("en", 42, 7)
        assert _callbacks(markup) == [
            "staff_door_back_42",
            "staff_bottles_full_42",
            "staff_bottles_custom_42",
            "staff_bottles_none_42",
        ]

    def test_zero_balance_shows_zero_and_custom_only(self):
        markup = DeliveryKeyboards.bottle_return_options("en", 42, 0)
        cbs = _callbacks(markup)
        assert cbs == [
            "staff_door_back_42",
            "staff_bottles_full_42",
            "staff_bottles_custom_42",
        ]
        assert "staff_bottles_none_42" not in cbs


@pytest.mark.unit
class TestSuggestedReturnCount:
    def test_reads_customer_bottle_balance(self):
        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {"current_delivery": {"customer_bottle_balance": 7,
                                              "expected_returnable_bottles": 3}}
        assert h._get_suggested_return_count(ctx) == 7

    def test_defaults_to_zero_when_absent(self):
        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {"current_delivery": {}}
        assert h._get_suggested_return_count(ctx) == 0

    def test_expected_bottles_still_reads_order_returnable_qty(self):
        """The gate must stay on this order's returnable quantity, not the balance."""
        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {"current_delivery": {"customer_bottle_balance": 7,
                                              "expected_returnable_bottles": 3}}
        assert h._get_expected_bottles(ctx) == 3


@pytest.mark.unit
class TestBuildBottlePrompt:
    def _ctx(self, balance):
        ctx = MagicMock()
        ctx.user_data = {"current_delivery": {"customer_bottle_balance": balance}}
        return ctx

    def test_positive_balance_keyboard_has_none_button(self):
        h = _new_handler()
        keyboard, message = h._build_bottle_prompt("en", 55, self._ctx(7))
        cbs = [b.callback_data for row in keyboard.inline_keyboard for b in row]
        assert "staff_bottles_none_55" in cbs
        assert "staff_bottles_full_55" in cbs
        assert isinstance(message, str) and message

    def test_zero_balance_keyboard_omits_none_button(self):
        h = _new_handler()
        keyboard, message = h._build_bottle_prompt("en", 55, self._ctx(0))
        cbs = [b.callback_data for row in keyboard.inline_keyboard for b in row]
        assert "staff_bottles_none_55" not in cbs
        assert "staff_bottles_full_55" in cbs
        assert isinstance(message, str) and message

    def test_tryout_share_uses_tryout_key(self):
        from staff_bot.i18n import i18n

        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {
            "current_delivery": {"customer_bottle_balance": 2, "tryout_bottles_in_balance": 2}
        }
        keyboard, message = h._build_bottle_prompt("en", 55, ctx)
        assert message == i18n.get(
            "staff.delivery.bottles_return_prompt_tryout", "en", balance=2, tryout=2
        )
        _, plain_keyboard = None, h._build_bottle_prompt("en", 55, self._ctx(2))[0]
        assert keyboard.to_dict() == plain_keyboard.to_dict()

    def test_fractional_tryout_share_renders_as_a_fraction(self):
        from staff_bot.i18n import i18n

        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {
            "current_delivery": {"customer_bottle_balance": 3, "tryout_bottles_in_balance": 1.5}
        }
        _, message = h._build_bottle_prompt("en", 55, ctx)
        assert message == i18n.get(
            "staff.delivery.bottles_return_prompt_tryout", "en", balance=3, tryout=1.5
        )

    def test_missing_tryout_field_reads_as_today(self):
        from staff_bot.i18n import i18n

        h = _new_handler()
        _, message = h._build_bottle_prompt("en", 55, self._ctx(7))
        assert message == i18n.get("staff.delivery.bottles_return_prompt", "en", balance=7)

    def test_zero_balance_ignores_tryout_share(self):
        from staff_bot.i18n import i18n

        h = _new_handler()
        ctx = MagicMock()
        ctx.user_data = {
            "current_delivery": {"customer_bottle_balance": 0, "tryout_bottles_in_balance": 2}
        }
        _, message = h._build_bottle_prompt("en", 55, ctx)
        assert message == i18n.get("staff.delivery.bottles_return_prompt_no_balance", "en")

    def test_message_differs_between_positive_and_zero_balance(self):
        h = _new_handler()
        _, msg_pos = h._build_bottle_prompt("en", 55, self._ctx(7))
        _, msg_zero = h._build_bottle_prompt("en", 55, self._ctx(0))
        # Positive balance uses bottles_return_prompt; zero uses
        # bottles_return_prompt_no_balance — distinct copy, never the same key.
        assert msg_pos != msg_zero


@pytest.mark.unit
class TestConfirmFullBottleReturnSubmitsBalance:
    def test_submits_suggested_balance_not_order_quantity(self):
        h = _new_handler()
        h._get_language = AsyncMock(return_value="en")
        h._submit_delivery_completion = AsyncMock()
        ctx = MagicMock()
        ctx.user_data = {
            "authenticated": True,
            "staff_roles": ["delivery_driver"],
            # `delivery_id` is not decoration: a real snapshot always carries the
            # one `view_active_delivery` stamped on it, and `_anchor_current_
            # delivery` now RE-READS a snapshot that lacks it rather than
            # passing the bare dict through (an empty snapshot answers "no cash
            # due" and "no bottles expected", which is how a 150 000 door closed
            # at 0.00 — tests/staff_bot/test_at_door_money_after_state_loss.py).
            # Matching the flow's id keeps this test on the anchored path it is
            # actually about: which bottle count gets submitted.
            "current_delivery": {"delivery_id": 99,
                                 "customer_bottle_balance": 7,
                                 "expected_returnable_bottles": 3},
            "pending_delivery_cash_flow": {"delivery_id": 99, "cash_amount": 0},
        }
        update = MagicMock()
        update.callback_query = MagicMock()
        update.callback_query.answer = AsyncMock()

        asyncio.run(h.confirm_full_bottle_return(update, ctx))

        # Submits the balance (7), NOT the order returnable quantity (3).
        assert ctx.user_data["pending_delivery_cash_flow"]["bottles_returned"] == 7
        h._submit_delivery_completion.assert_awaited_once()


# ---------------------------------------------------------------------------
# Through the real dispatcher: the try-out share on the door's bottle prompt
# (spec 2026-12-08 §1.6). Only the Telegram transport and the backend's HTTP
# answers are faked; the active row carries the fields `GET
# /staff/delivery/active` publishes.
# ---------------------------------------------------------------------------

PROMPT_COPY = (
    "staff.delivery.bottles_return_prompt",
    "staff.delivery.bottles_return_prompt_tryout",
    "staff.delivery.bottles_enter_count",
    "staff.delivery.bottles_all_returned",
    "staff.delivery.bottles_none_returned",
    "staff.delivery.view_bottle_balance",
)


async def _at_the_bottle_prompt(monkeypatch, **row):
    """Sign in, open stop 501 from Active deliveries, walk to the door, tap Delivered and take the full cash: the
    screen that follows is the bottle prompt. Returns `(harness, driver)`."""
    harness = await build_driver(monkeypatch, extra_keys=PROMPT_COPY)
    harness.desk.active = [active_row(501, "BS-1001", expected_returnable_bottles=2, **row)]
    harness.desk.serve(501)
    driver, labels = await sign_in(harness)
    await harness.send(driver.text(
        next(label for label in labels if label.strip().endswith(copy_for("staff.menu.active_deliveries")))
    ))
    await harness.send(driver.tap("staff_view_active_501"))
    await walk_to_the_door(harness, driver)
    await harness.send(driver.tap("staff_status_501_delivered"))
    harness.telegram.reset()
    await harness.send(driver.tap("staff_cash_full_501"))
    return harness, driver


@pytest.mark.integration
@pytest.mark.anyio
async def test_door_prompt_names_the_tryout_bottles_and_one_tap_returns_them(monkeypatch):
    harness, driver = await _at_the_bottle_prompt(
        monkeypatch, customer_bottle_balance=2, tryout_bottles_in_balance=2.0
    )
    errors = capture_errors(harness)

    shown = harness.telegram.last_shown()
    assert copy_for("staff.delivery.bottles_return_prompt_tryout").format(balance=2, tryout=2) in shown.text
    assert shown.callback_data() == [
        "staff_door_back_501", "staff_bottles_full_501", "staff_bottles_custom_501", "staff_bottles_none_501",
    ]

    await harness.send(driver.tap("staff_bottles_full_501"))

    assert not errors
    ((endpoint, body),) = [write for write in status_writes(harness) if write[1].get("status") == "delivered"]
    assert endpoint == "/api/v1/staff/delivery/501/status"
    assert body["metadata"]["bottles_returned"] == 2


@pytest.mark.integration
@pytest.mark.anyio
async def test_door_prompt_without_tryout_bottles_reads_as_before(monkeypatch):
    """A snapshot without the field (or with 0) is today's prompt."""
    harness, _ = await _at_the_bottle_prompt(monkeypatch, customer_bottle_balance=2)

    shown = harness.telegram.last_shown()
    assert copy_for("staff.delivery.bottles_return_prompt").format(balance=2) in shown.text
    for fragment in literal_fragments("staff.delivery.bottles_return_prompt_tryout"):
        if fragment not in copy_for("staff.delivery.bottles_return_prompt"):
            assert fragment not in shown.text
