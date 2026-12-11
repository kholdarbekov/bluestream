"""An unanswered Support Inbox conversation never holds a backend reminder back (owner decision 2026-12-11:
"'Support waiting' exclusion - Reminders should work as normal in this case as well.").

The person wrote to Support last (the conversation the inbox leaves after a customer message: OPEN, INBOUND) on
their own account or on a linked one, before the sweep first sees them. Each backend kind still opens, and its
first touch still goes (live) or is simulated (dry run), through the real hourly run and the send task's body.
Only the bot transport and the Celery publish are faked. Only the question filed through a series' own Need help
closes it `support` (`taps.NudgeTapService.on_help_question`; `test_nudge_stop_and_support.py`).
"""

from datetime import timezone

import pytest

from business_app.services import cart_service
from business_app.services.cart_service import CartService
from business_app.services.onboarding_reminders.engine import run_hourly
from shared.send_windows import OUTBOUND, window_end
from tests.integration.nudge_builders import support_waiting
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    event_rows,
    link,
    make_customer,
    nudge_modes_fixture,
    only_nudge,
    only_nudges,
    published_fixture,
)

KINDS = ["registration_closed", "address", "cart"]
# When the sweep first sees the person, and when the first touch is due (spec §7: R-REG-closed's one touch at
# sight; R-ADDR 24 h after sight; R-CART 24 h after the cart's last activity, day 10 11:00).
OPEN_AT = {"registration_closed": at(10, 10, 35), "address": at(10, 10, 35), "cart": at(10, 11, 35)}
SEND_AT = {"registration_closed": at(10, 10, 35), "address": at(11, 10, 35), "cart": at(11, 11, 35)}
STEP = {"registration_closed": "phone", "address": "address", "cart": "checkout"}
# After touch 1: R-REG-closed has one touch, so it closes `expired`; the other two wait for touch 2.
AFTER_TOUCH_1 = {"registration_closed": ("closed", "expired"), "address": ("open", None), "cart": ("open", None)}


@pytest.fixture(autouse=True)
def _no_holdout(app, monkeypatch):
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 0)


def _stuck_at(db, kind, sample_product, monkeypatch):
    """A self-registered English Telegram customer stuck at the step `kind` reminds about."""
    if kind == "registration_closed":
        return make_customer(
            db,
            phone=None,
            telegram=True,
            language="en",
            registration_source="telegram",
            last_bot_interaction=at(6, 9),
        )
    person = address_customer(db)
    if kind == "cart":
        # Two bottles of the 19 L water clear the order floor; the cart's last activity is the real mutator's stamp.
        monkeypatch.setattr(cart_service, "get_utc_now", lambda: at(10, 11, 0).astimezone(timezone.utc))
        CartService().add_item_to_cart(person.id, sample_product.id, 2)
    return person


def _writer(db, person, where):
    """The account the person wrote to Support from: their own, or a linked one (the rule read the cluster)."""
    if where == "own":
        return person
    sibling = make_customer(db, telegram=True)
    link(db, person, sibling)
    return sibling


@pytest.mark.parametrize("where", ["own", "linked"])
@pytest.mark.parametrize("kind", KINDS)
def test_an_unanswered_support_conversation_still_gets_the_live_reminder(
    db, kind, where, sample_product, monkeypatch, nudge_modes, bot, published, drive
):
    nudge_modes(**{k: ("on" if k == kind else "off") for k in KINDS})
    person = _stuck_at(db, kind, sample_product, monkeypatch)
    writer = _writer(db, person, where)
    support_waiting(db, writer, at=at(9, 15))

    drive(OPEN_AT[kind])
    if SEND_AT[kind] != OPEN_AT[kind]:
        drive(SEND_AT[kind])

    row = only_nudge(person, kind)
    assert (row.is_dry_run, row.step, row.touches_sent, row.status, row.close_reason) == (
        False,
        STEP[kind],
        1,
        *AFTER_TOUCH_1[kind],
    )
    assert published == [(row.id, 1, window_end(OUTBOUND, SEND_AT[kind]))]
    assert len(bot.calls) == 1
    call = bot.calls[0]
    assert (call["endpoint"], call["request_id"]) == ("/internal/customer-notice", f"nudge-{row.id}-1")
    assert {key: call["payload"][key] for key in ("notice_id", "kind", "telegram_id", "nudge_id", "touch", "step")} == {
        "notice_id": f"nudge-{row.id}-1",
        "kind": f"nudge_{kind}",
        "telegram_id": person.telegram_id,
        "nudge_id": row.id,
        "touch": 1,
        "step": STEP[kind],
    }
    assert event_rows(row)[:2] == [("opened", None, None, None), ("reminder_sent", 1, "telegram", None)]
    if writer is not person:
        assert only_nudges(writer, kind) == []  # one person, one row: the sibling's is ruled out, not opened


@pytest.mark.parametrize("where", ["own", "linked"])
@pytest.mark.parametrize("kind", KINDS)
def test_an_unanswered_support_conversation_is_simulated_in_the_dry_run(
    db, kind, where, sample_product, monkeypatch, nudge_modes, bot, published
):
    nudge_modes(**{k: ("dry_run" if k == kind else "off") for k in KINDS})
    person = _stuck_at(db, kind, sample_product, monkeypatch)
    writer = _writer(db, person, where)
    support_waiting(db, writer, at=at(9, 15))

    opened = run_hourly(now=OPEN_AT[kind])
    if SEND_AT[kind] != OPEN_AT[kind]:
        run_hourly(now=SEND_AT[kind])

    assert opened["kinds"][kind]["opened"] == 1
    row = only_nudge(person, kind)
    assert (row.is_dry_run, row.step, row.touches_sent, row.status, row.close_reason) == (
        True,
        STEP[kind],
        1,
        *AFTER_TOUCH_1[kind],
    )
    assert event_rows(row)[:2] == [("opened", None, None, None), ("reminder_simulated", 1, "telegram", None)]
    assert bot.calls == [] and published == []
