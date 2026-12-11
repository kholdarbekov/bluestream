"""R-CART through the hourly sweep (plan 2026-12-10 Task 16; spec §6, §7.3, D14, D15, D18, D23, D25, D27; contract C-10).

`drive(now)` is one run plus the send task's body for each touch it published. Only the bot transport, the Celery
publish and Brevo's HTTP POST are faked. Cart lines are written through `CartService`, its wall clock frozen
(`cart_clock`), so `carts.updated_at` is the stamp the real mutators leave.
"""

from datetime import timedelta, timezone

import pytest

from business_app.models.customer_nudge import CustomerNudge
from business_app.services.cart_service import CartService
from business_app.services.notification_service import NotificationService
from business_app.services.reorder_reminders.tokens import unsubscribe_headers, unsubscribe_url
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import OrderStatus
from tests.integration.customer_notice_builders import BOT_URL, CONTRACT_KEYS
from tests.integration.onboarding_reminder_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    address_customer,
    at,
    bot_fixture,
    drive_fixture,
    event_rows,
    link,
    make_nudge,
    nudge_email_claims_fixture,
    nudge_events,
    nudge_modes_fixture,
    only_nudge,
    only_nudges,
    published_fixture,
)
from tests.integration.reorder_reminder_builders import NO_ADDRESS, live_order
from tests.notification_send_fakes import live_send_path


@pytest.fixture(autouse=True)
def _cart_on(app, nudge_modes, nudge_email_claims, monkeypatch):
    monkeypatch.setitem(app.config, "NUDGE_HOLDOUT_PERCENT", 0)
    nudge_modes(cart="on")


@pytest.fixture(name="water")
def water_fixture(sample_product):
    """The active 19 L water product ("Pure Water 19L", 15,000 a bottle): two bottles clear the order floor."""
    return sample_product


@pytest.fixture(name="cart_clock")
def cart_clock_fixture(monkeypatch):
    """`cart_clock(when)` freezes the wall clock `CartService` stamps a cart's last activity with."""
    from business_app.services import cart_service

    def freeze(when):
        frozen = when.astimezone(timezone.utc)
        monkeypatch.setattr(cart_service, "get_utc_now", lambda: frozen)
        return frozen

    return freeze


@pytest.fixture(name="add_line")
def add_line_fixture(cart_clock):
    """`add_line(user, product, quantity, when)`: the customer adds a line at `when` (`CartService.add_item_to_cart`)."""

    def add(user, product, quantity, when):
        cart_clock(when)
        return CartService().add_item_to_cart(user.id, product.id, quantity)

    return add


@pytest.fixture(name="cara")
def cara_fixture(db, water, add_line):
    """A Telegram customer in English with a phone, no address, no order, two bottles in her cart since day 10
    11:00."""
    cara = address_customer(db)
    add_line(cara, water, 2, at(10, 11, 0))
    return cara


def _sent_at(user, kind, touch):
    row = only_nudge(user, kind)
    [event] = [e for e in nudge_events(row) if e.kind == "reminder_sent" and e.step == touch]
    return ensure_utc(event.created_at)


def _drive_days(drive, days, hours=range(9, 18)):
    for day in days:
        for hour in hours:
            drive(at(day, hour, 35))


def test_cart_touches_at_24_and_72_hours_after_last_activity(db, cara, bot, drive):
    drive(at(10, 11, 35))
    row = only_nudge(cara, "cart")
    assert (ensure_utc(row.anchor_at), row.step, ensure_utc(row.next_due_at)) == (
        at(10, 11, 0),
        "checkout",
        at(11, 11, 0),
    )

    drive(at(11, 11, 35))
    drive(at(13, 11, 35))

    assert [(c["payload"]["touch"], c["payload"]["last_touch"]) for c in bot.calls] == [(1, False), (2, True)]
    row = only_nudge(cara, "cart")
    assert (row.status, row.close_reason) == ("closed", "expired")


def test_cart_payload_carries_items_and_the_live_estimate(db, cara, water, bot, drive):
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(cara, "cart")
    estimate = CartService().calculate_cart_estimate(cara.id, [{"product_id": water.id, "quantity": 2}])
    assert estimate["pricing"]["final_total"] > 0
    assert bot.calls[0]["payload"] == {
        "notice_id": f"nudge-{row.id}-1",
        "kind": "nudge_cart",
        "telegram_id": cara.telegram_id,
        "language": "en",
        "nudge_id": row.id,
        "touch": 1,
        "last_touch": False,
        "step": "checkout",
        "remaining": ["address", "payment", "confirm"],
        "items": [{"name": "Pure Water 19L", "quantity": 2}],
        "estimate_total": estimate["pricing"]["final_total"],
    }
    assert set(bot.calls[0]["payload"]) == CONTRACT_KEYS["nudge_cart"]


def test_cart_reminder_without_estimate_omits_the_line(db, cara, water, bot, drive):
    """Master Review Focus 3 (backend): a cart the estimate refuses still gets its reminder, with no total."""
    water.is_active = False
    db.session.commit()

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    payload = bot.calls[0]["payload"]
    assert payload["estimate_total"] is None
    assert payload["items"] == [{"name": "Pure Water 19L", "quantity": 2}]


@pytest.mark.parametrize("age_hours, opens", [(95, True), (97, False)])
def test_only_carts_active_within_96_hours_open(db, water, add_line, bot, drive, age_hours, opens):
    run = at(10, 11, 35)
    cara = address_customer(db)
    add_line(cara, water, 2, run - timedelta(hours=age_hours))

    drive(run)

    assert len(only_nudges(cara, "cart")) == (1 if opens else 0)


@pytest.mark.parametrize("where", ["own", "linked"])
@pytest.mark.parametrize(
    "status, opens",
    [(OrderStatus.CANCELLED, True), (OrderStatus.PENDING, False), (OrderStatus.DELIVERED, False)],
)
def test_first_time_buyers_only(db, cara, bot, drive, status, opens, where):
    """D15/D18: any order but a cancelled one, on any linked account, ends the checkout reminders."""
    holder = cara
    if where == "linked":
        holder = address_customer(db)
        link(db, cara, holder)
    live_order(db, holder, at(5, 12), status=status, address=NO_ADDRESS)

    drive(at(10, 11, 35))

    assert len(only_nudges(cara, "cart")) == (1 if opens else 0)


def test_edit_during_episode_opens_nothing_after_close(db, cara, water, cart_clock, bot, drive):
    """D25, Review Focus 5: an edit while the episode is open never starts another after it closes."""
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))
    cart_clock(at(12, 10, 0))
    CartService().update_item_quantity(cara.id, water.id, 3)  # between touch 1 and touch 2

    drive(at(13, 11, 35))  # touch 2: the episode closes "expired"
    for hour in range(12, 18):
        drive(at(13, hour, 35))

    assert CustomerNudge.query.filter_by(user_id=cara.id, kind="cart", is_dry_run=False).count() == 1
    assert [c["payload"]["touch"] for c in bot.calls] == [1, 2]


def test_activity_after_close_opens_a_new_episode(db, cara, water, add_line, bot, drive):
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))
    drive(at(13, 11, 35))
    assert only_nudge(cara, "cart").status == "closed"

    add_line(cara, water, 1, at(14, 10, 0))
    drive(at(14, 10, 35))

    rows = only_nudges(cara, "cart")
    assert [r.status for r in rows] == ["closed", "open"]
    assert ensure_utc(rows[1].anchor_at) == at(14, 10, 0)


def test_a_cancelled_order_after_the_last_activity_closes_cart_kept(db, cara, bot, drive):
    drive(at(10, 11, 35))
    live_order(db, cara, at(10, 12, 0), status=OrderStatus.CANCELLED, address=NO_ADDRESS)

    drive(at(11, 11, 35))

    assert bot.calls == []
    assert only_nudge(cara, "cart").close_reason == "cart_kept"


def test_a_recipient_who_does_not_hold_the_cart_closes_cart_elsewhere(db, water, add_line, bot, drive):
    """§6 builder's call: skip the episode, close `cart_elsewhere`, record `reminder_skipped` for the touch."""
    cara = address_customer(db, telegram=False, email="cara@example.com")
    tom = address_customer(db)
    link(db, cara, tom)
    add_line(cara, water, 2, at(10, 11, 0))

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(cara, "cart")
    assert bot.calls == [] and row.close_reason == "cart_elsewhere"
    assert ("reminder_skipped", 1, None, "cart_elsewhere") in event_rows(row)


def test_a_dry_run_recipient_who_does_not_hold_the_cart_records_the_skip_too(
    db, water, add_line, bot, nudge_modes, drive
):
    """The engine's inline path (dry run) records the same skip as the send."""
    nudge_modes(cart="dry_run")
    cara = address_customer(db, telegram=False, email="cara@example.com")
    tom = address_customer(db)
    link(db, cara, tom)
    add_line(cara, water, 2, at(10, 11, 0))

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(cara, "cart", is_dry_run=True)
    assert bot.calls == [] and row.close_reason == "cart_elsewhere"
    assert ("reminder_skipped", 1, None, "cart_elsewhere") in event_rows(row)


def test_an_address_form_ladder_reminder_does_not_block_r_cart(db, cara, bot, drive):
    """D23 scope: the address-form ladder rules out R-ADDR only."""
    make_nudge(db, cara, "address_form", anchor_at=at(8, 12), touches_sent=1, status="closed")

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    assert [c["payload"]["kind"] for c in bot.calls] == ["nudge_cart"]


def test_cart_beats_address_at_the_same_moment(db, cara, bot, nudge_modes, drive):
    """D14: no address and cart lines at once → only the checkout reminder."""
    nudge_modes(address="on", cart="on")

    drive(at(10, 11, 35))

    assert len(only_nudges(cara, "cart")) == 1
    assert only_nudges(cara, "address") == []


def test_cart_email_links_checkout(app, monkeypatch, db, water, add_line, bot, drive):
    cara = address_customer(db, telegram=False, email="cara@example.com")
    add_line(cara, water, 2, at(10, 11, 0))

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as brevo:
        drive(at(10, 11, 35))
        drive(at(11, 11, 35))

    estimate = CartService().calculate_cart_estimate(cara.id, [{"product_id": water.id, "quantity": 2}])
    [call] = brevo.call_args_list
    body = call.kwargs["json"]
    html = body["htmlContent"]
    site = app.config["COMPANY_WEBSITE"].rstrip("/")
    assert body["headers"] == unsubscribe_headers(unsubscribe_url(cara.id, "en"))
    assert f'href="{site}/checkout"' in html
    assert "Pure Water 19L × 2" in html
    assert f"about {NotificationService._format_money(estimate['pricing']['final_total'])} so'm" in html
    assert bot.calls == []
    assert event_rows(only_nudge(cara, "cart"))[-1] == ("reminder_sent", 1, "email", None)


def test_holdout_first_decision_wins_across_kinds(db, cara, bot, drive):
    """D9: the person's earliest address/cart row decided the holdout; percent 0 now does not re-deal them."""
    make_nudge(db, cara, "address", anchor_at=at(5, 10, 35), holdout=True, status="closed", close_reason="completed")

    drive(at(10, 11, 35))
    drive(at(11, 11, 35))

    row = only_nudge(cara, "cart")
    assert row.holdout is True and bot.calls == []
    assert ("reminder_skipped", 1, None, "holdout") in event_rows(row)


# D27 / D14 over time: the cross-kind sequences.


@pytest.mark.parametrize("linked", [False, True])
def test_address_touch_then_cart_add_gets_r_cart_spaced_24_hours(db, water, add_line, bot, nudge_modes, drive, linked):
    """D27: reminded about the address, then a cart: R-CART follows, D19's 24 h after. With `linked`, the cart is on
    a linked sibling (the person's recipient: the Telegram account used last, so the cart is not elsewhere): the
    spacing is the person's, across accounts. R-ADDR closes `completed` (Ali's own step moved to checkout), or with
    `linked` `already_reminded` (Ali's step is still the address, but the person had R-CART: D14 never both)."""
    nudge_modes(address="on", cart="on")
    ali = address_customer(db)
    holder = ali
    if linked:
        holder = address_customer(db, last_bot_interaction=at(1, 9))
        link(db, ali, holder)
    drive(at(10, 10, 35))
    drive(at(11, 10, 35))  # R-ADDR touch 1
    if linked:
        assert only_nudges(holder, "address") == []  # one R-ADDR for the person

    add_line(holder, water, 2, at(11, 11, 0))
    for hour in range(12, 18):
        drive(at(11, hour, 35))
    _drive_days(drive, (12, 13))

    sent = [(c["payload"]["kind"], c["payload"]["touch"]) for c in bot.calls]
    assert sent[:2] == [("nudge_address", 1), ("nudge_cart", 1)]
    assert _sent_at(holder, "cart", 1) - _sent_at(ali, "address", 1) >= timedelta(hours=24)
    assert only_nudge(ali, "address").close_reason == ("already_reminded" if linked else "completed")


@pytest.mark.parametrize("linked", [False, True])
def test_cart_touch_then_cart_emptied_never_opens_r_addr(db, water, add_line, cart_clock, bot, nudge_modes, drive, linked):
    """D14 over time: R-CART touched, then the cart emptied: the cart row closes completed at its next check and
    R-ADDR never opens for the person (with `linked`, the cart row is on a linked sibling)."""
    nudge_modes(address="on", cart="on")
    holder = address_customer(db)
    add_line(holder, water, 2, at(10, 11, 0))
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))
    assert [(c["payload"]["kind"], c["payload"]["touch"]) for c in bot.calls] == [("nudge_cart", 1)]

    people = [holder]
    if linked:
        sibling = address_customer(db)
        link(db, holder, sibling)
        people.append(sibling)
    cart_clock(at(11, 12, 0))
    CartService().remove_item_from_cart(holder.id, water.id)

    for hour in range(12, 18):
        drive(at(11, hour, 35))
    _drive_days(drive, (12, 13, 14))

    assert only_nudge(holder, "cart").close_reason == "completed"
    for person in people:
        assert only_nudges(person, "address", is_dry_run=False) == []
    assert [c["payload"]["kind"] for c in bot.calls] == ["nudge_cart"]


@pytest.mark.parametrize("left_for", ["off", "dry_run"])
def test_leaving_on_ends_the_open_episode_so_switching_back_sends_nothing_stale(
    db, cara, bot, drive, published, nudge_modes, left_for
):
    """The runbook's instant rollback (mode `off`), or a return to `dry_run`, closes the open live row at the next
    run (`expired`, detail `live_ended`) instead of freezing it: switched back on weeks later, the run publishes no
    touch about the old cart, and the closed row does not hold a new episode back."""
    drive(at(10, 11, 35))
    live = only_nudge(cara, "cart", is_dry_run=False)
    assert (live.status, live.touches_sent) == ("open", 0)

    nudge_modes(cart=left_for)
    result = drive(at(10, 12, 35))
    live = only_nudge(cara, "cart", is_dry_run=False)
    assert (live.status, live.close_reason, live.next_due_at) == ("closed", "expired", None)
    assert event_rows(live)[-1] == ("closed", None, None, "live_ended")
    assert result["kinds"]["cart"]["closed"] == 1

    nudge_modes(cart="on")
    drive(at(40, 11, 35))
    drive(at(41, 11, 35))
    assert bot.calls == [] and published == []
    assert only_nudge(cara, "cart", is_dry_run=False).status == "closed"


def test_an_unverified_phone_is_never_sent_to_a_checkout_it_would_be_refused_at(db, water, add_line, bot, drive):
    """POST /orders refuses a customer's own order without a verified phone, so their next step is the phone, not
    checkout: no R-CART row opens and nothing is sent (the reminder never leads to a refused Place order)."""
    typed = address_customer(db, phone_verified=False)
    add_line(typed, water, 2, at(10, 11, 0))
    drive(at(10, 11, 35))
    drive(at(11, 11, 35))
    assert only_nudges(typed, "cart") == [] and bot.calls == []


@pytest.mark.parametrize("mode", ["on", "dry_run"])
def test_two_kinds_due_for_one_linked_person_in_one_run_touch_once(
    db, water, add_line, bot, published, nudge_modes, drive, mode
):
    """D14/D19: a person's cart row (on one account) and address row (on a linked account) fall due in the same
    run. `on`: the run queues the cart touch only (cart first, `_KIND_ORDER`); the address row stays due, and its
    send-time check then closes it `already_reminded` (D14 never both). `dry_run` sizes the same outcome: the
    address row is judged against the dry cart row and simulated touch, so the person is counted once."""
    nudge_modes(address=mode, cart=mode)
    dry = mode == "dry_run"
    holder = address_customer(db)
    sibling = address_customer(db)
    link(db, holder, sibling)
    add_line(holder, water, 2, at(9, 11, 0))
    cart = make_nudge(db, holder, "cart", anchor_at=at(9, 11, 0), next_due_at=at(10, 11, 0), is_dry_run=dry)
    address = make_nudge(db, sibling, "address", anchor_at=at(9, 11, 0), next_due_at=at(10, 11, 0), is_dry_run=dry)
    cart_id, address_id = cart.id, address.id

    drive(at(10, 11, 35))
    if not dry:
        assert [(nudge_id, touch) for nudge_id, touch, _ in published] == [(cart_id, 1)]
    drive(at(10, 12, 35))

    if dry:
        assert bot.calls == []
        assert [e.kind for e in nudge_events(only_nudge(holder, "cart")) if e.step == 1] == ["reminder_simulated"]
    else:
        assert [(c["payload"]["kind"], c["payload"]["touch"]) for c in bot.calls] == [("nudge_cart", 1)]
        assert [(nudge_id, touch) for nudge_id, touch, _ in published] == [(cart_id, 1), (address_id, 1)]
    row = only_nudge(sibling, "address")
    assert (row.status, row.close_reason, row.touches_sent) == ("closed", "already_reminded", 0)
