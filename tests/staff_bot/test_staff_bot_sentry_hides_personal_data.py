"""The staff bot's Sentry events carry no customer's personal data (spec 2026-11-23 §4.5, Q9), by the one rule the
backend and the customer bot apply (`shared.secret_scrub.scrub_event`): a handler's address, pin and phone are hidden,
and its Telegram ids stay readable (owner answer Q9-a).

Driven, as the staff bot's secret test is, with the function bot.py hands `sentry_sdk.init(before_send=...)` and an
event the real SDK builds from a failing handler. Nothing is sent (tests/sentry_event_capture.py).
"""

import json

from tests.sentry_event_capture import vars_of
from tests.staff_bot.test_staff_bot_sentry_one_secret_rule import REDACTED, _report

ADDRESS = "Chilonzor 9-kvartal, 12-uy"
PHONE = "+998901112233"


def _a_stop_card_that_fails(full_address, latitude, customer_phone, telegram_id):
    order_number = "TG_000095_26"  # noqa: F841 - Sentry reports the frame's locals
    raise RuntimeError(f"The backend answered 500 for order {order_number}")


def test_a_handlers_address_pin_and_phone_are_hidden_and_its_telegram_id_stays():
    event = _report(
        _a_stop_card_that_fails, full_address=ADDRESS, latitude=41.3271, customer_phone=PHONE, telegram_id=700100200
    )

    shown = vars_of(event, "_a_stop_card_that_fails")
    assert shown["full_address"] == shown["latitude"] == shown["customer_phone"] == REDACTED
    assert shown["telegram_id"] == "700100200"
    assert shown["order_number"] == "'TG_000095_26'"
    reported = json.dumps(event)
    assert ADDRESS not in reported and PHONE not in reported and "41.3271" not in reported
