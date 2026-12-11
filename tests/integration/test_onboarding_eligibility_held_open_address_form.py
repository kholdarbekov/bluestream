"""The bot's address form after a `may_send` "no", and the backend kinds (R-ADDR, R-CART).

`stopped` (owner decision 4, 2026-12-11): the bot keeps its form open until its normal close (72 h after the last
answer), so the `address_form` row stays open. `evaluate` defers R-ADDR and R-CART while that row is open, but the
Stop switch closes them `stopped` first: the open form never turns that into a wait.

`blocked` (owner decision 6, 2026-12-11): a customer who blocked the bot cannot use the form, so the bot closes it at
once and reports `closed` / `blocked`. The form then holds nothing back: a blocked customer with a real email gets
their address or checkout email at its own due time, not after the form's 72 h close. Pinned end to end: the bot's
reports through the signed endpoint it calls, then the real hourly run and the send task's body, with only the bot
transport, the Celery publish and Brevo's HTTP POST faked.
"""

from datetime import timedelta, timezone

import pytest

from business_app.services import cart_service
from business_app.services.cart_service import CartService
from business_app.services.onboarding_reminders.eligibility import Defer, Never, evaluate
from business_app.services.reorder_reminders.settings import ACTOR_CUSTOMER, ReorderReminderSettingsService
from business_app.services.reorder_reminders.tokens import unsubscribe_headers, unsubscribe_url
from tests.integration.customer_notice_builders import BOT_URL
from tests.integration.nudge_builders import (  # noqa: F401  (fixture)
    NOW,
    cart_lines,
    nudge_clock_fixture,
    ok_data,
    signed_post,
)
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    event_rows,
    link,
    make_customer,
    make_nudge,
    nudge_email_claims_fixture,
    nudge_modes_fixture,
    only_nudge,
    published_fixture,
)
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

EMAIL = "ali@example.com"
# When the sweep first sees the person and when the first touch is due (spec §7: R-ADDR 24 h after sight; R-CART
# 24 h after the cart's last activity, day 10 11:00).
OPEN_AT = {"address": at(10, 10, 35), "cart": at(10, 11, 35)}
SEND_AT = {"address": at(11, 10, 35), "cart": at(11, 11, 35)}
# The customer's last answer in the bot's address form, and the first ladder reminder 3 h later, when the bot asks
# `may_send`: both before the backend touch is due.
FORM_ANSWER_AT = at(11, 7, 0)
FORM_REMINDER_AT = at(11, 10, 0)
SUBJECT = {"address": "One step left: your delivery address", "cart": "Your order is almost ready"}
CONTINUE_PATH = {"address": "/addresses", "cart": "/checkout"}


def _held_open_form(db, user):
    """The `address_form` row of a form the bot keeps open after a `may_send` "stopped": open, no touch sent."""
    return make_nudge(db, user, "address_form", touches_sent=0, last_activity_at=NOW - timedelta(hours=3))


@pytest.mark.parametrize("kind", ["address", "cart"])
def test_stop_closes_the_backend_kinds_stopped_even_while_the_form_is_held_open(db, kind):
    user = make_customer(db, telegram=True)
    sibling = make_customer(db, telegram=True)
    link(db, user, sibling)
    if kind == "cart":
        cart_lines(db, user, at=NOW - timedelta(hours=30))
    row = make_nudge(db, user, kind)
    _held_open_form(db, sibling)
    ReorderReminderSettingsService.set(sibling.id, False, actor_kind=ACTOR_CUSTOMER, via="telegram_button")

    assert evaluate(user, kind, NOW, nudge=row) == Never("stopped")


def _bot_report(app, client, user, action, **fields):
    return ok_data(signed_post(app, client, {"telegram_id": user.telegram_id, "action": action,
                                             "ladder": "address_form", **fields}))


@pytest.mark.parametrize("kind", ["address", "cart"])
def test_a_blocked_bot_with_a_real_email_gets_the_email_at_its_due_time_once_the_bot_closed_its_form(
    app, client, db, kind, sample_product, monkeypatch, nudge_modes, nudge_clock, nudge_email_claims, bot, published,
    drive,
):
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 0)
    nudge_modes(**{"address": "on" if kind == "address" else "off", "cart": "on" if kind == "cart" else "off",
                   "registration_closed": "off"})
    ali = address_customer(db, email=EMAIL, blocked_at=at(10, 9))
    if kind == "cart":
        # Two bottles of the 19 L water clear the order floor; the cart's last activity is the real mutator's stamp.
        monkeypatch.setattr(cart_service, "get_utc_now", lambda: at(10, 11, 0).astimezone(timezone.utc))
        CartService().add_item_to_cart(ali.id, sample_product.id, 2)

    drive(OPEN_AT[kind])
    row = only_nudge(ali, kind)

    # The bot's address form: opened (the customer answered it before blocking the bot), then its first reminder
    # is due 3 h later and the backend answers "blocked": the bot closes the form at once (owner decision 6).
    last_answer = FORM_ANSWER_AT.isoformat()
    nudge_clock(FORM_ANSWER_AT)
    form_id = _bot_report(app, client, ali, "opened", last_answer_at=last_answer)["nudge_id"]
    nudge_clock(FORM_REMINDER_AT)
    assert _bot_report(app, client, ali, "may_send") == {"send": False, "reason": "blocked", "welcome_coins": None}
    # Held open instead (decision 4 alone), the form would hold the email back an hour at a time.
    assert isinstance(evaluate(ali, kind, SEND_AT[kind], nudge=row), Defer)
    assert _bot_report(app, client, ali, "closed", last_answer_at=last_answer, reason="blocked") == {
        "nudge_id": form_id
    }
    form = only_nudge(ali, "address_form")
    assert (form.id, form.status, form.close_reason) == (form_id, "closed", "blocked")

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        drive(SEND_AT[kind])

    assert bot.calls == []  # the bot is blocked: the one channel is the email
    [call] = brevo.call_args_list
    assert call.args[0] == BREVO_URL
    email = call.kwargs["json"]
    url = unsubscribe_url(ali.id, "en")
    assert {key: email[key] for key in ("to", "subject", "headers")} == {
        "to": [{"email": EMAIL, "name": ali.full_name.strip()}],
        "subject": f"{SUBJECT[kind]} - {app.config['COMPANY_NAME']}",
        "headers": unsubscribe_headers(url),
    }
    assert email["sender"]["email"] == "noreply@aqua-element.uz"
    site = app.config["COMPANY_WEBSITE"].rstrip("/")
    assert f'href="{site}{CONTINUE_PATH[kind]}"' in email["htmlContent"] and f'href="{url}"' in email["htmlContent"]
    row = only_nudge(ali, kind)
    assert (row.status, row.touches_sent) == ("open", 1)
    assert event_rows(row) == [("opened", None, None, None), ("reminder_sent", 1, "email", None)]
