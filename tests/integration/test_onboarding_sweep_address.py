"""R-ADDR through the hourly sweep (plan 2026-12-10 Task 15; spec §7.2, D9, D23, D24, D25; contract C-10).

`drive(now)` is one run plus the send task's body for each touch it published. Only the bot transport and the
Celery publish are faked.
"""

import pytest

from business_app.models.customer_nudge import CustomerNudge
from business_app.services.onboarding_reminders.engine import run_hourly
from business_app.services.onboarding_reminders.messaging import send_touch
from business_app.utils.timezone_utils import ensure_utc
from shared.send_windows import OUTBOUND, into_window
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    event_rows,
    link,
    make_nudge,
    nudge_modes_fixture,
    only_nudge,
    only_nudges,
    published_fixture,
)
from tests.integration.reorder_reminder_builders import NO_ADDRESS, home_address, live_order


@pytest.fixture(name="ali")
def ali_fixture(db, app, nudge_modes, monkeypatch):
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 0)
    nudge_modes(address="on")
    return address_customer(db)


def _when(row):
    return ensure_utc(row.next_due_at)


def test_touches_at_24_and_72_hours_after_first_sighting(db, ali, bot, drive):
    drive(at(10, 10, 35))
    row = only_nudge(ali, "address")
    assert (ensure_utc(row.anchor_at), row.step, _when(row)) == (at(10, 10, 35), "address", at(11, 10, 35))

    drive(at(11, 10, 35))
    drive(at(13, 10, 35))

    assert [c["payload"]["touch"] for c in bot.calls] == [1, 2]
    assert [c["payload"]["last_touch"] for c in bot.calls] == [False, True]
    row = only_nudge(ali, "address")
    assert (row.status, row.close_reason) == ("closed", "expired")


def test_a_touch_due_at_night_goes_at_nine(db, ali, bot, drive):
    drive(at(10, 19, 35))
    assert _when(only_nudge(ali, "address")) == into_window(OUTBOUND, at(11, 19, 35))
    assert into_window(OUTBOUND, at(11, 19, 35)) == at(12, 9)

    drive(at(11, 19, 35))
    assert bot.calls == []

    drive(at(12, 9, 35))
    assert len(bot.calls) == 1


def test_once_per_person_ever(db, ali, bot, drive):
    """D25."""
    drive(at(10, 10, 35))
    drive(at(11, 10, 35))
    drive(at(13, 10, 35))
    drive(at(20, 10, 35))

    assert CustomerNudge.query.filter_by(kind="address", is_dry_run=False).count() == 1
    assert len(bot.calls) == 2


def test_dry_run_rows_do_not_count_toward_once_ever(db, ali, bot, drive, nudge_modes):
    nudge_modes(address="dry_run")
    run_hourly(now=at(10, 10, 35))
    run_hourly(now=at(11, 10, 35))
    run_hourly(now=at(13, 10, 35))
    assert only_nudge(ali, "address", is_dry_run=True).status == "closed"

    nudge_modes(address="on")
    drive(at(13, 10, 35))
    drive(at(14, 10, 35))

    assert only_nudge(ali, "address", is_dry_run=False).touches_sent == 1
    assert len(bot.calls) == 1


def test_holdout_sends_nothing_and_logs_each_touch(db, app, ali, bot, published, drive, monkeypatch):
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 100)

    drive(at(10, 10, 35))
    drive(at(11, 10, 35))
    drive(at(13, 10, 35))

    row = only_nudge(ali, "address")
    assert row.holdout is True and bot.calls == [] and published == []
    assert [e for e in event_rows(row) if e[0] == "reminder_skipped"] == [
        ("reminder_skipped", 1, None, "holdout"),
        ("reminder_skipped", 2, None, "holdout"),
    ]


@pytest.mark.parametrize("where", ["own", "linked"])
def test_an_order_on_any_linked_account_never_opens(db, ali, bot, drive, where):
    other = ali if where == "own" else address_customer(db)
    if where == "linked":
        link(db, ali, other)
    live_order(db, other, at(5, 12), address=NO_ADDRESS)

    drive(at(10, 10, 35))

    assert only_nudges(ali, "address") == [] and bot.calls == []


@pytest.mark.parametrize("where", ["own", "linked"])
def test_an_address_on_any_linked_account_never_opens(db, ali, bot, drive, where):
    other = ali if where == "own" else address_customer(db)
    if where == "linked":
        link(db, ali, other)
    home_address(db, other)

    drive(at(10, 10, 35))

    assert only_nudges(ali, "address") == [] and bot.calls == []


def test_an_order_between_open_and_send_closes_ordered(db, ali, bot, published):
    run_hourly(now=at(10, 10, 35))
    run_hourly(now=at(11, 10, 35))
    row = only_nudge(ali, "address")
    assert published and published[-1][:2] == (row.id, 1)

    live_order(db, ali, at(11, 10, 40), address=NO_ADDRESS)

    assert send_touch(row.id, 1, now=at(11, 10, 45)) == "closed:ordered"
    assert bot.calls == []


def test_an_address_on_a_linked_account_between_open_and_send_closes_completed(db, ali, bot, published):
    run_hourly(now=at(10, 10, 35))
    run_hourly(now=at(11, 10, 35))
    row = only_nudge(ali, "address")
    assert published and published[-1][:2] == (row.id, 1)

    sibling = address_customer(db)
    link(db, ali, sibling)
    home_address(db, sibling)

    assert send_touch(row.id, 1, now=at(11, 10, 45)) == "closed:completed"
    assert bot.calls == []


def test_an_address_form_ladder_reminder_blocks_r_addr(db, ali, bot, drive):
    """D23."""
    make_nudge(db, ali, "address_form", anchor_at=at(8, 12), touches_sent=1, status="closed")

    drive(at(10, 10, 35))
    drive(at(11, 10, 35))

    assert bot.calls == []
    assert [r.status for r in only_nudges(ali, "address")] in ([], ["closed"])


def test_an_open_address_form_holds_the_touch(db, ali, bot, drive):
    """§7.2: touch 1 waits while the bot's address form is open and fresh; it goes once the row closes."""
    drive(at(10, 10, 35))
    form = make_nudge(
        db, ali, "address_form", anchor_at=at(11, 9), touches_sent=0, last_activity_at=at(11, 10, 20)
    )

    drive(at(11, 10, 35))
    assert bot.calls == []

    form.status, form.close_reason, form.closed_at = "closed", "completed", at(11, 11)
    db.session.commit()
    drive(at(11, 12, 35))

    assert len(bot.calls) == 1


@pytest.mark.parametrize("mode", ["on", "dry_run"])
def test_an_unreachable_customer_closes_excluded_at_touch_one_alike_live_and_dry(db, bot, drive, nudge_modes, app,
                                                                                monkeypatch, mode):
    """Preview = apply: a website customer with a phone, no connected bot and no email (a phone sign-up) can be sent
    nothing. Live and dry run both open the row and close it `excluded` at touch 1, with no send and no simulated
    send, so the dry run's `sent` never counts a reminder `on` would not send."""
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 0)
    nudge_modes(address=mode)
    web = address_customer(db, telegram=False, email=None, registration_source="web")

    drive(at(10, 10, 35))
    drive(at(11, 10, 35))
    drive(at(13, 10, 35))

    row = only_nudge(web, "address")
    assert (row.is_dry_run, row.status, row.close_reason, row.touches_sent) == (mode == "dry_run", "closed",
                                                                                "excluded", 0)
    assert [kind for kind, *_ in event_rows(row)] == ["opened", "closed"]
    assert bot.calls == []


def test_a_held_out_unreachable_customer_closes_excluded_too(db, app, bot, drive, nudge_modes, monkeypatch):
    """A held-out row ends where a treated one would: no `reminder_skipped` for a touch nobody could receive."""
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 100)
    nudge_modes(address="on")
    web = address_customer(db, telegram=False, email="not-an-address@bot.internal", registration_source="web")

    drive(at(10, 10, 35))
    drive(at(11, 10, 35))

    row = only_nudge(web, "address")
    assert (row.holdout, row.status, row.close_reason) == (True, "closed", "excluded")
    assert [kind for kind, *_ in event_rows(row)] == ["opened", "closed"]
