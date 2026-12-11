"""The per-person reminder rule of the unfinished sign-up / address / checkout kinds (spec 2026-12-10 §6, §7.3;
contract C-6): `between_kinds`, `address_form_open` and `evaluate`."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import OperationalError

from business_app.models.cart import Cart, CartItem
from business_app.models.customer_nudge import NUDGE_CLOSE_REASONS
from business_app.services.onboarding_reminders import eligibility
from business_app.services.onboarding_reminders.eligibility import (
    Allow,
    Defer,
    Never,
    address_form_open,
    between_kinds,
    evaluate,
)
from business_app.services.reorder_reminders.settings import (
    ACTOR_ADMIN,
    ACTOR_CUSTOMER,
    ReorderReminderSettingsService,
)
from shared.business_config import ladder_open_bound_hours
from shared.enums import OrderStatus, SubscriptionStatus, UserRole, UserStatus, UserType
from shared.validators import PLACEHOLDER_EMAIL_DOMAIN_LOCAL
from tests.integration.nudge_builders import NOW, cart_lines, make_nudge, sent_event, support_waiting
from tests.integration.reorder_reminder_builders import (
    NO_ADDRESS,
    TASHKENT,
    _utc,
    at,
    delivered_order,
    home_address,
    link,
    live_order,
    make_customer,
    make_episode,
    subscription,
)

pytestmark = pytest.mark.integration


def T(d, h, m=0):
    """A local instant in December 2026."""
    return datetime(2026, 12, d, h, m, tzinfo=TASHKENT)


def _pair(db):
    """Two linked accounts of one person."""
    a, b = make_customer(db, telegram=True), make_customer(db, telegram=True)
    link(db, a, b)
    return a, b, sorted([a.id, b.id])


# --- between_kinds -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kind, sibling_row, expected",
    [
        ("registration_closed", dict(kind="registration", touches_sent=1, status="closed"), Never("reminded_in_bot")),
        (
            "registration_closed",
            dict(kind="registration", touches_sent=0, status="closed", close_reason="cancelled"),
            Allow(),
        ),
        ("registration_closed", dict(kind="registration_closed", status="closed"), Never("already_reminded")),
        ("registration_closed", dict(kind="registration_closed", status="closed", is_dry_run=True), Allow()),
        ("address", dict(kind="address_form", touches_sent=2, status="open"), Never("reminded_in_bot")),
        ("address", dict(kind="address", status="closed"), Never("already_reminded")),
        ("address", dict(kind="address", status="closed", is_dry_run=True), Allow()),
        ("address", dict(kind="cart", touches_sent=1, status="closed"), Never("already_reminded")),  # D14
        ("address", dict(kind="cart", touches_sent=0, status="closed", close_reason="completed"), Allow()),
        ("address", dict(kind="cart", touches_sent=1, status="closed", is_dry_run=True), Allow()),
        ("cart", dict(kind="address", touches_sent=1, status="closed"), Allow()),  # D27
        ("cart", dict(kind="address_form", touches_sent=3, status="closed"), Allow()),  # D23 does not block cart
        ("cart", dict(kind="cart", touches_sent=2, status="closed"), Allow()),  # the anchor rule lives in T16
    ],
)
def test_between_kinds_precedence_reads_the_live_rows_of_the_whole_cluster(db, kind, sibling_row, expected):
    a, b, cluster = _pair(db)
    make_nudge(db, b, **sibling_row)  # the row sits on the OTHER account
    assert between_kinds(cluster, kind, NOW) == expected


def test_reminded_in_bot_wins_over_already_reminded(db):
    a, b, cluster = _pair(db)
    make_nudge(db, b, "address", status="closed", anchor_at=NOW - timedelta(days=10))
    make_nudge(db, b, "address_form", touches_sent=1, status="closed")
    assert between_kinds(cluster, "address", NOW) == Never("reminded_in_bot")


def test_exclude_nudge_id_ignores_the_row_being_checked(db):
    a, b, cluster = _pair(db)
    own = make_nudge(db, a, "address", touches_sent=1)
    assert between_kinds(cluster, "address", NOW, exclude_nudge_id=own.id) == Allow()
    assert between_kinds(cluster, "address", NOW) == Never("already_reminded")


def test_an_unknown_kind_is_refused(db):
    a, b, cluster = _pair(db)
    with pytest.raises(ValueError):
        between_kinds(cluster, "address_form", NOW)


@pytest.mark.parametrize(
    "sent_at, sent_kind, expected",
    [
        (T(10, 13), "reorder", Defer(T(11, 13))),  # a reorder reminder 22 h ago
        (T(10, 20, 30), "ladder", Defer(T(12, 9))),  # a bot-reported ladder send: +24 h is 20:30 -> next 09:00
        (T(10, 11), "reorder", Allow()),  # exactly 24 h ago: no longer "within"
    ],
)
def test_spacing_lands_inside_the_outbound_window(db, sent_at, sent_kind, expected):
    a, b, cluster = _pair(db)
    if sent_kind == "reorder":
        anchor = delivered_order(db, b, at(-1))  # reorder episodes need a delivered anchor
        sent_event(db, b, sent_at, episode=make_episode(db, b, anchor=anchor))
    else:
        sent_event(db, b, sent_at, nudge=make_nudge(db, b, "registration", touches_sent=1))
    assert between_kinds(cluster, "cart", NOW) == expected  # cart has no precedence entry: spacing alone
    if sent_kind == "reorder":  # (a registration row with touches would also hit D23)
        assert between_kinds(cluster, "address", NOW) == expected


def test_simulated_and_dry_run_events_never_space(db):
    a, b, cluster = _pair(db)
    rehearsal = make_nudge(db, b, "cart", is_dry_run=True)
    sent_event(db, b, NOW - timedelta(hours=1), nudge=rehearsal, kind="reminder_simulated")
    sent_event(db, b, NOW - timedelta(hours=1), nudge=rehearsal)  # a dry-run row's reminder_sent is dry-run too
    assert between_kinds(cluster, "cart", NOW) == Allow()


@pytest.mark.parametrize("age_hours, expected", [(-1, True), (+1, False)])
def test_address_form_open_uses_the_ladder_bound(db, age_hours, expected):
    a, b, cluster = _pair(db)
    bound = timedelta(hours=ladder_open_bound_hours())  # 96 h with today's knobs
    make_nudge(db, b, "address_form", last_activity_at=NOW - bound - timedelta(hours=age_hours))
    assert address_form_open(cluster, NOW) is expected  # -1 -> 95 h old, open; +1 -> 97 h old, not open


def test_a_closed_address_form_is_never_open(db):
    a, b, cluster = _pair(db)
    make_nudge(db, b, "address_form", status="closed", last_activity_at=NOW)
    assert address_form_open(cluster, NOW) is False


# --- evaluate ----------------------------------------------------------------------------------------------------


def _person(db, kind):
    """`(user, sibling, row)`: the user and a linked sibling, the row an open live nudge of `kind` on the user."""
    if kind == "registration_closed":
        user = make_customer(db, phone=None, telegram=True, last_bot_interaction=NOW - timedelta(hours=80))
    else:
        user = make_customer(db, telegram=True)  # a phone, no address
    sibling = make_customer(db, telegram=True)
    link(db, user, sibling)
    if kind == "cart":
        cart_lines(db, user, at=NOW - timedelta(hours=30))
    return user, sibling, make_nudge(db, user, kind)


def _save(db, user, **columns):
    """Write columns on an account; instants in UTC, as the real writers store them."""
    for name, value in columns.items():
        setattr(user, name, _utc(value) if isinstance(value, datetime) else value)
    db.session.commit()


def _block(db, *users):
    """The state `TelegramReachabilityService.mark_blocked` leaves: bot inactive, block stamped."""
    for user in users:
        _save(db, user, is_bot_active=False, telegram_blocked_at=NOW - timedelta(hours=1))


def own_phone(db, user, sibling):
    """The bot's sign-up contact step saves the number verified (`set_user_phone_verified`)."""
    _save(db, user, phone="+998901234567", phone_verified_at=NOW - timedelta(minutes=5))


def own_address(db, user, sibling):
    home_address(db, user)


def sibling_address(db, user, sibling):
    home_address(db, sibling)


def own_cart(db, user, sibling):
    cart_lines(db, user, at=NOW - timedelta(hours=2))


def cart_emptied(db, user, sibling):
    cart = Cart.query.filter_by(user_id=user.id).one()
    CartItem.query.filter(CartItem.cart_id == cart.id).delete()
    db.session.commit()


def sibling_order(db, user, sibling):
    live_order(db, sibling, NOW - timedelta(hours=3), status=OrderStatus.PENDING, address=NO_ADDRESS)


def sibling_subscription(db, user, sibling):
    subscription(db, sibling, status=SubscriptionStatus.ACTIVE)


def sibling_support_waiting(db, user, sibling):
    support_waiting(db, sibling, at=NOW - timedelta(hours=1))


def own_blocked(db, user, sibling):
    _block(db, user)


def all_blocked_no_email(db, user, sibling):
    _block(db, user, sibling)
    for member in (user, sibling):
        _save(db, member, email=f"telegram_{member.telegram_id}@{PLACEHOLDER_EMAIL_DOMAIN_LOCAL}")


def sibling_customer_off(db, user, sibling):
    ReorderReminderSettingsService.set(sibling.id, False, actor_kind=ACTOR_CUSTOMER, via="telegram_button")


def sibling_admin_off(db, user, sibling):
    ReorderReminderSettingsService.set(
        sibling.id, False, actor_kind=ACTOR_ADMIN, via="admin_ui", reason="Asked not to be contacted"
    )


def sibling_admin_source(db, user, sibling):
    _save(db, sibling, registration_source="admin")


def sibling_staff(db, user, sibling):
    _save(db, sibling, user_type=UserType.STAFF, role=UserRole.OPERATOR)


def own_suspended(db, user, sibling):
    _save(db, user, status=UserStatus.INACTIVE)


def sibling_address_form_touched(db, user, sibling):
    make_nudge(db, sibling, "address_form", touches_sent=1)


def sibling_earlier_address_row(db, user, sibling):
    make_nudge(db, sibling, "address", status="closed", anchor_at=NOW - timedelta(days=10))


def sibling_earlier_registration_closed(db, user, sibling):
    make_nudge(db, sibling, "registration_closed", status="closed", anchor_at=NOW - timedelta(days=10))


def cancelled_order_after_cart_activity(db, user, sibling):
    live_order(db, sibling, NOW - timedelta(hours=2), status=OrderStatus.CANCELLED)  # cart activity: NOW - 30 h


def sibling_is_the_recipient(db, user, sibling):
    _save(db, sibling, last_bot_interaction=NOW - timedelta(hours=2))  # newer than the user's (none)


CHANGES = {
    change.__name__: change
    for change in (
        own_phone,
        own_address,
        sibling_address,
        own_cart,
        cart_emptied,
        sibling_order,
        sibling_subscription,
        own_blocked,
        all_blocked_no_email,
        sibling_customer_off,
        sibling_admin_off,
        sibling_admin_source,
        sibling_staff,
        own_suspended,
        sibling_address_form_touched,
        sibling_earlier_registration_closed,
        sibling_earlier_address_row,
        cancelled_order_after_cart_activity,
        sibling_is_the_recipient,
    )
}


@pytest.mark.parametrize("kind", ["registration_closed", "address", "cart"])
def test_a_clean_person_is_allowed(db, kind):
    user, sibling, row = _person(db, kind)
    assert evaluate(user, kind, NOW, nudge=row) == Allow()


def test_evaluate_refuses_a_bot_kind(db):
    user, sibling, row = _person(db, "address")
    with pytest.raises(ValueError):
        evaluate(user, "address_form", NOW)


@pytest.mark.parametrize(
    "kind, change, reason",
    [
        ("registration_closed", "own_phone", "completed"),
        ("address", "own_address", "completed"),
        ("address", "sibling_address", "completed"),  # has_address on the cluster (D24)
        ("address", "own_cart", "completed"),  # cart beats address: the step moved to checkout
        ("cart", "cart_emptied", "completed"),
        ("registration_closed", "sibling_order", "ordered"),
        ("address", "sibling_order", "ordered"),
        ("cart", "sibling_order", "ordered"),
        ("cart", "sibling_subscription", "subscribed"),
        ("registration_closed", "own_blocked", "blocked"),  # Telegram only: blocked whatever the email
        ("cart", "all_blocked_no_email", "blocked"),  # every member blocked, placeholder email
        ("address", "all_blocked_no_email", "blocked"),
        ("address", "sibling_earlier_address_row", "already_reminded"),
        ("address", "sibling_customer_off", "stopped"),
        ("cart", "sibling_admin_off", "stopped"),
        ("address", "sibling_admin_source", "excluded"),  # registration_source="admin" on the sibling
        ("cart", "sibling_staff", "excluded"),  # user_type=STAFF, role=OPERATOR on the sibling
        ("registration_closed", "own_suspended", "excluded"),  # not ACTIVE (plan call)
        ("address", "sibling_address_form_touched", "reminded_in_bot"),
        ("registration_closed", "sibling_earlier_registration_closed", "already_reminded"),
        ("cart", "cancelled_order_after_cart_activity", "cart_kept"),  # created NOW - 2 h, cart at NOW - 30 h
        ("cart", "sibling_is_the_recipient", "cart_elsewhere"),  # sibling on Telegram, newer last_bot_interaction
    ],
)
def test_each_stop_rule_closes_with_its_reason(db, kind, change, reason):
    user, sibling, row = _person(db, kind)
    CHANGES[change](db, user, sibling)
    assert evaluate(user, kind, NOW, nudge=row) == Never(reason)
    assert reason in NUDGE_CLOSE_REASONS


@pytest.mark.parametrize("dry", [False, True])
@pytest.mark.parametrize("kind", ["registration_closed", "address", "cart"])
def test_an_unanswered_support_conversation_never_stops_a_reminder(db, kind, dry):
    """Owner decision 2026-12-11: the person waiting for a Support answer (on their own account and a linked one) is
    reminded as normal at send time, live and dry run; open time is driven through `run_hourly` in
    `test_onboarding_sweep_support_conversation.py`. Only the question filed through a series' own Need help closes
    it (`taps.NudgeTapService.on_help_question`)."""
    user, sibling, row = _person(db, kind)
    row.is_dry_run = dry
    db.session.commit()
    sibling_support_waiting(db, user, sibling)
    support_waiting(db, user, at=NOW - timedelta(minutes=90))
    assert evaluate(user, kind, NOW, nudge=row) == Allow()


def test_the_first_rule_in_table_order_wins(db):
    user, sibling, row = _person(db, "cart")
    sibling_order(db, user, sibling)
    sibling_customer_off(db, user, sibling)
    assert evaluate(user, "cart", NOW, nudge=row) == Never("ordered")


def test_a_blocked_recipient_with_a_real_email_is_still_reached(db):
    user = make_customer(db, telegram=True, email="ali@example.com")  # the only member
    _block(db, user)
    cart_lines(db, user, at=NOW - timedelta(hours=30))
    row = make_nudge(db, user, "cart")
    assert evaluate(user, "cart", NOW, nudge=row) == Allow()  # the 410 falls through to email


def test_a_cancelled_order_before_the_cart_activity_keeps_the_reminder(db):
    user, sibling, row = _person(db, "cart")
    live_order(db, sibling, NOW - timedelta(hours=40), status=OrderStatus.CANCELLED)
    assert evaluate(user, "cart", NOW, nudge=row) == Allow()


@pytest.mark.parametrize("change", ["cancelled_order_after_cart_activity", "sibling_is_the_recipient"])
def test_cart_kept_and_cart_elsewhere_are_send_time_rules(db, change):
    user, sibling, row = _person(db, "cart")
    CHANGES[change](db, user, sibling)
    assert evaluate(user, "cart", NOW) == Allow()  # open time: no nudge, the row may open
    assert evaluate(user, "cart", NOW, nudge=row) != Allow()  # send time: closes (reasons pinned above)


@pytest.mark.parametrize("kind", ["registration_closed", "address", "cart"])
def test_active_right_now_defers_ten_minutes(db, kind):
    user, sibling, row = _person(db, kind)
    _save(db, user, last_bot_interaction=T(11, 10, 55))  # on the row itself: a newer sibling would become
    assert evaluate(user, kind, NOW, nudge=row) == Defer(T(11, 11, 5))  # the cart recipient
    _save(db, user, last_bot_interaction=T(11, 10, 49))
    assert evaluate(user, kind, NOW, nudge=row) == Allow()


def test_active_right_now_wins_over_a_pending_spacing_wait(db):
    user, sibling, row = _person(db, "cart")
    sent_event(db, sibling, T(10, 13))  # spacing alone would defer to 11 13:00
    _save(db, user, last_bot_interaction=T(11, 10, 55))
    assert evaluate(user, "cart", NOW, nudge=row) == Defer(T(11, 11, 5))


def test_active_right_now_reads_every_linked_account(db):
    user, sibling, row = _person(db, "address")
    _save(db, sibling, last_bot_interaction=T(11, 10, 55))
    assert evaluate(user, "address", NOW, nudge=row) == Defer(T(11, 11, 5))


@pytest.mark.parametrize("kind", ["address", "cart"])
def test_an_open_address_form_defers_an_hour(db, kind):
    user, sibling, row = _person(db, kind)
    make_nudge(db, sibling, "address_form", last_activity_at=NOW - timedelta(hours=2))
    assert evaluate(user, kind, NOW, nudge=row) == Defer(T(11, 12))


def test_spacing_defers_through_evaluate(db):
    user, sibling, row = _person(db, "cart")
    sent_event(db, sibling, T(10, 13))
    assert evaluate(user, "cart", NOW, nudge=row) == Defer(T(11, 13))


def test_evaluate_fails_closed_when_the_log_is_unreadable(db, monkeypatch):
    user, sibling, row = _person(db, "cart")

    def unreadable(cluster_ids, dry):
        raise OperationalError("SELECT max(created_at)", {}, Exception("log unreadable"))

    monkeypatch.setattr(eligibility, "_newest_sent_at", unreadable)
    with pytest.raises(OperationalError):
        evaluate(user, "cart", NOW, nudge=row)
