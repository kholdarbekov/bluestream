"""A tap whose answer Telegram refuses, or that is already answered, still does its work and still says so (Q10).

Telegram refuses a late ``answerCallbackQuery`` ("query is too old") — routine after every redeploy, when the taps
that piled up while the bot was down arrive at once — and shows only the FIRST answer to a tap. The staff bot
answered most taps with a raw ``query.answer()``: a refusal escaped into the handler, so a status the driver tapped
was never written and the driver read "an error occurred" instead. And text sent as a second answer reached nobody.

Every journey here runs through the real dispatcher (``tests/staff_bot/ptb_harness.py``) and asserts the seeded copy
(``tests/staff_bot/staff_copy.curated``).
"""

from __future__ import annotations

import inspect

import pytest
from telegram.ext import CallbackContext

from staff_bot.handlers.menu import main_menu_handler
from staff_bot.i18n import i18n
from tests.bot_dispatcher_harness import reject
from tests.staff_bot import test_staff_bottle_flows_dispatcher as bottles
from tests.staff_bot.ptb_harness import build_staff_harness
from tests.staff_bot.staff_copy import curated, translation_table
from tests.staff_bot.test_staff_bottle_flows_dispatcher import driver  # noqa: F401  (fixture)
from tests.staff_bot.test_staff_delivery_journey_dispatcher import (  # noqa: F401  (fixtures)
    _isolated_route_card_state,
    capture_errors,
    open_the_stop,
    status_endpoint,
    status_writes,
    stop_bot,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

QUERY_TOO_OLD = "Bad Request: query is too old and response timeout expired or query id is invalid"


async def answer_early(harness, update):
    """Answer the tap through the harness bot before the bot sees it, as an earlier handler (or a retried update) would.

    The bot's own answered-tap record (`AnsweredCallbacksBot`) then knows the popup slot is spent.
    """
    await harness.application.bot.answer_callback_query(update.callback_query.id)


async def test_an_expired_picked_up_tap_still_picks_up(stop_bot):
    """After a redeploy every answer is refused, and the driver's "Picked up" must still be written (R-13b).

    The card posts the status on the first tap (B-23): one PUT, the next rung on the same message, no error copy.
    """
    driver_updates, _detail = await open_the_stop(stop_bot)
    reject(stop_bot, "answerCallbackQuery", QUERY_TOO_OLD)
    errors = capture_errors(stop_bot)
    stop_bot.telegram.reset()

    await stop_bot.send(driver_updates.tap("staff_status_501_picked_up"))

    assert not errors, f"a refused answer escaped the handler: {errors}"
    assert status_writes(stop_bot) == [(status_endpoint(501), {"status": "picked_up"})]
    assert "staff_status_501_in_transit" in stop_bot.telegram.last_shown().callback_data(), (
        "the next rung is not on the message, so the driver has to navigate back to the card"
    )
    assert curated("staff.error_occurred") not in stop_bot.telegram.attempted_texts, (
        f"the driver was told the pick-up failed although it was recorded: {stop_bot.telegram.attempted_texts}"
    )


async def test_a_gone_flow_whose_edit_is_refused_says_the_flow_timed_out(monkeypatch):
    """The overpayment "No" lands after its cash flow is gone, and Telegram refuses the edit that would say so.

    The driver still reads that the step timed out — as a chat message, since the tap is already answered — and not
    the generic error the escaped refusal used to produce.
    """
    harness = await bottles.build_driver(
        monkeypatch, translations=bottles._translation_table(translation_table(["staff.flow_timed_out"]))
    )
    errors = capture_errors(harness)
    driver_updates, _labels = await bottles.sign_in(harness)
    bottles.user_data(harness).pop("pending_cod_collection_flow", None)
    reject(harness, "editMessageText", "Bad Request: message can't be edited")
    harness.telegram.reset()

    await harness.send(driver_updates.tap("staff_cod_confirm_overpay_no"))

    assert not errors, f"the refused edit escaped the handler: {errors}"
    delivered = [call.text for call in harness.telegram.delivered]
    assert delivered == [curated("staff.flow_timed_out")], (
        f"the driver did not read that the step timed out; they read {delivered}"
    )
    assert curated("staff.error_occurred") not in harness.telegram.attempted_texts


async def test_the_menu_text_answer_reaches_staff_after_an_early_ack(monkeypatch):
    """`main_menu_handler`'s own session check, on a tap that is already answered: the text arrives as a message.

    `@require_auth` refuses an unauthenticated tap before the body runs, so the dispatcher never reaches this
    branch; it is driven here through the undecorated body, with a real Update bound to the harness bot and a real
    context, exactly as the decorators would hand them over.
    """
    harness = await build_staff_harness(monkeypatch, translations=translation_table(["staff.session_expired"]))
    tap = harness.updates().tap("staff_back_to_main")
    await answer_early(harness, tap)
    context = CallbackContext.from_update(tap, harness.application)
    assert not context.user_data.get("authenticated"), "fixture: the session check needs a signed-out user"

    await inspect.unwrap(main_menu_handler)(tap, context)

    expected = curated("staff.session_expired", i18n.normalize_language(None))
    assert [call.text for call in harness.telegram.delivered] == [expected]
    assert harness.telegram.late_text_answers == []


async def test_a_stale_tap_after_an_early_ack_edits_without_a_late_toast(driver):  # noqa: F811
    """A quantity button left behind by a menu tap, on a tap already answered: the picker still turns into
    "Cancelled", and no toast is spent on a tap nobody will see it for."""
    await bottles.collection_backend(driver)
    driver_updates, labels = await bottles.sign_in(driver)
    await bottles.open_cash_hub(driver, driver_updates, labels)
    await driver.send(driver_updates.tap("staff_bottle_collect_menu"))
    await driver.send(driver_updates.text("Kamola"))
    await driver.send(driver_updates.tap(f"staff_bottle_customer_{bottles.CUSTOMER_ID}"))
    await driver.send(driver_updates.tap(f"staff_bottle_collect_{bottles.CUSTOMER_ID}_{bottles.ADDRESS_ID}"))
    stale = f"staff_bottle_qty_{bottles.CUSTOMER_ID}_{bottles.ADDRESS_ID}_2"
    assert stale in driver.telegram.last_shown().callback_data()
    await driver.send(driver_updates.text(bottles.menu_label(labels, "staff.menu.cash")))
    assert "pending_bottle_collection_flow" not in bottles.user_data(driver), "fixture: the menu tap clears the flow"

    driver.telegram.reset()
    tap = driver_updates.tap(stale)
    await answer_early(driver, tap)
    await driver.send(tap)

    edited = driver.telegram.last_shown()
    assert edited.method == "editMessageText" and edited.text == curated("staff.cancelled")
    assert edited.callback_data() == ["staff_cash_hub"]
    assert driver.telegram.late_text_answers == [], (
        f"a toast was sent to a tap already answered: {[call.params for call in driver.telegram.late_text_answers]}"
    )
    assert not bottles.backend_calls(driver, "POST", bottles.COLLECTION)
