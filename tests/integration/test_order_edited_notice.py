"""The customer is told what an admin edit changed (owner rule 4; plan 2026-12-03-b4-rework Task 18).

Before this task the edit enqueued `send_order_notification_task(order_id, "order_edited")`, which found no template
and sent nothing. Now the admin's Edit items apply publishes `send_order_edited_notification_task(order_id,
history_id)`; the task reads that edit's history row and tells the customer, Telegram when the bot is connected, else
email, else nothing: what was added, the extra, how much of it the balance covered, the balance left and what is left
to pay ("on delivery" before the order is delivered, "still to pay" after). Never "cash", never a phone, only live
numbers.

The world is Task 17's (tests/integration/test_cash_only_door_addition_api.py, "Rule 3"): a Click order of 2 waters
at 15 000, paid 30 000, its receipt filed, Aziz at the door; the office books the customer's balance through the
admin "Record collection" route and adds a third water through the admin Edit items apply (`admin_claim_headers`).
Mocked: the Celery publish (recorded, `enqueued`) and the outbound HTTP POST of the real send path
(`tests/notification_send_fakes.live_send_path`). The expected texts are literal strings, never read from the seed.
"""

import inspect
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from business_app.models.notification import Notification
from business_app.models.order import OrderEditHistory
from business_app.services.notification_service import NotificationService
from business_app.tasks.notification_tasks import send_order_edited_notification_task
from business_app.utils.constants import NotificationChannel, NotificationType
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from tests.integration._prepayment_payout_helpers import credit
from tests.integration._van_stock_helpers import aziz, pump, van  # noqa: F401  (fixtures)
from tests.integration.reorder_reminder_builders import seed_translations
from tests.integration.test_cash_only_door_addition_api import (  # noqa: F401  (fixtures: water, water15, ...)
    _apply,
    _body,
    _grown_world,
    _non_cash_order,
    at_the_door,
    enqueued,
    water,
    water15,
)
from tests.integration.trip_unit_builders import delivery_for
from tests.notification_send_fakes import BREVO_URL, live_send_path

pytestmark = pytest.mark.integration

TELEGRAM_URL = "https://api.telegram.org/bottest-token/sendMessage"
CHAT_ID = "820000018"
TASK = "business_app.tasks.notification_tasks.send_order_edited_notification_task"
OLD_TASK = "business_app.tasks.notification_tasks.send_order_notification_task"

NEW_KEYS = (
    "api.orders.edited.added_line",
    "api.orders.edited.added",
    "api.orders.edited.extra_on_delivery",
    "api.orders.edited.extra_due",
    "api.orders.edited.covered_all",
    "api.orders.edited.covered_amount",
    "api.orders.edited.covered_part_on_delivery",
    "api.orders.edited.covered_part_due",
    "api.orders.edited.total_left_on_delivery",
    "api.orders.edited.total_left_due",
)
# Every row the message reads: the new ones, the no-extra body and the email subject.
COPY_KEYS = NEW_KEYS + ("api.orders.edited.body", "api.orders.edited.subject")

# The water's name per language (Product.get_translated): uz is the column, en/ru are its translations.
WATER_NAME = {"uz": "10 Litr suv", "en": "10 L water", "ru": "Вода 10 л"}


@pytest.fixture
def copy(db):
    """The message's rows, as the seed script ships them (the DB is the copy's only home)."""
    seed_translations(db, COPY_KEYS)


@pytest.fixture
def named_water(db, water15):
    water15.set_translated("name", WATER_NAME["en"], "en")
    water15.set_translated("name", WATER_NAME["ru"], "ru")
    db.session.commit()
    assert water15.name == WATER_NAME["uz"]
    return water15


@pytest.fixture
def live_send(app, monkeypatch):
    """The production send path with only `requests.post` faked."""
    with live_send_path(
        app, monkeypatch, bot_url="https://t.me/aqua_edit_test_bot", extra_config={"TELEGRAM_BOT_TOKEN": "test-token"}
    ) as post_mock:
        yield post_mock


def _customer(db, order, *, language="en", telegram=True, email=None):
    user = order.user
    user.preferred_language = language
    user.telegram_id = CHAT_ID if telegram else None
    user.is_bot_active = telegram
    if email is not None:
        user.email = email
    db.session.commit()
    return user


def _edit_up(client, db, headers, order, water, balance, *, to=3):
    """The office books `balance` for the customer (none when 0), then raises the water to `to` (a third water by
    default). Returns the history row."""
    if balance:
        credit(client, headers, order.user_id, balance)
    response = _apply(client, headers, order, _body((water, to)))
    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    return OrderEditHistory.query.filter_by(order_id=order.id).order_by(OrderEditHistory.id.desc()).first()


def _published(enqueued, name):
    return [call for call in enqueued if call[0] == name]


def _send(enqueued, order, history):
    """Run what the apply published, as the worker would."""
    [(_name, args, kwargs)] = _published(enqueued, TASK)
    assert args == (order.id, history.id)
    return send_order_edited_notification_task.run(*args, **kwargs)


def _telegram_texts(live_send):
    return [call.kwargs["json"]["text"] for call in live_send.call_args_list if call.args == (TELEGRAM_URL,)]


# --------------------------------------------------------------------------- the publish


def test_the_edit_publishes_one_order_edited_notice_naming_its_history_row(
    client, db, admin_claim_headers, water15, at_the_door, enqueued
):
    order, _delivery = _grown_world(db, water15, at_the_door)
    credit(client, admin_claim_headers, order.user_id, 10000)
    enqueued.clear()

    response = _apply(client, admin_claim_headers, order, _body((water15, 3)))

    assert response.status_code == 200, response.get_json()
    history = OrderEditHistory.query.filter_by(order_id=order.id).one()
    assert [c for c in enqueued if c[0].endswith("send_order_edited_notification_task")] == [
        (TASK, (order.id, history.id), {})
    ]
    assert _published(enqueued, OLD_TASK) == []


# --------------------------------------------------------------------------- what the customer reads


@pytest.mark.parametrize(
    "language, expected",
    [
        (
            "en",
            "We added 1 × 10 L water to order #{n}. The extra 15,000 so'm is paid on delivery. We covered 10,000 so'm "
            "from your balance; your balance is now 0 so'm, and 5,000 so'm is left to pay on delivery.",
        ),
        (
            "uz",
            "#{n} buyurtmangizga 1 × 10 Litr suv qo'shdik. Qo'shimcha 15,000 so'm yetkazib berishda to'lanadi. "
            "Balansingizdan 10,000 so'm qopladik; balansingizda endi 0 so'm, yetkazib berishda 5,000 so'm to'lanadi.",
        ),
        (
            "ru",
            "Мы добавили 1 × Вода 10 л в заказ #{n}. Доплата 15,000 сум оплачивается при доставке. Мы оплатили "
            "10,000 сум с вашего баланса; на балансе теперь 0 сум, а 5,000 сум оплачивается при доставке.",
        ),
    ],
    ids=["en", "uz", "ru"],
)
def test_the_customer_reads_extra_covered_balance_and_to_pay(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send, language, expected
):
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order, language=language)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 10000)

    result = _send(enqueued, order, history)

    assert result == {"telegram": {"success": True, "message_id": 501}}
    assert _telegram_texts(live_send) == [expected.format(n=order.order_number)]
    assert live_send.call_count == 1
    assert live_send.call_args.kwargs["json"]["chat_id"] == CHAT_ID


def test_fully_covered_reads_covered_it(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 25000)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"We added 1 × 10 L water to order #{order.order_number}. The extra 15,000 so'm is paid on delivery. "
        "We covered it from your balance; your balance is now 10,000 so'm."
    ]


def test_a_delivered_order_says_still_to_pay(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order = _non_cash_order(db, [(named_water, 2)], status=OrderStatus.DELIVERED)
    delivery_for(db, order, at_the_door, DeliveryStatus.DELIVERED)
    _customer(db, order)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 0)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"We added 1 × 10 L water to order #{order.order_number}. The extra 15,000 so'm is still to pay."
    ]


def test_a_delivered_order_part_covered_says_the_rest_is_still_to_pay(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order = _non_cash_order(db, [(named_water, 2)], status=OrderStatus.DELIVERED)
    delivery_for(db, order, at_the_door, DeliveryStatus.DELIVERED)
    _customer(db, order)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 4000)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"We added 1 × 10 L water to order #{order.order_number}. The extra 15,000 so'm is still to pay. "
        "We covered 4,000 so'm from your balance; your balance is now 0 so'm, and 11,000 so'm is still to pay."
    ]


def test_an_edit_with_no_extra_says_the_new_total(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    """A Click order still waiting for its gateway owes no extra of its own: the gateway is charged the new total.
    The message is the plain "updated" line with the new total, and no balance is spent or named."""
    order, _delivery = _grown_world(db, named_water, at_the_door, paid=False, receipt=None)
    _customer(db, order)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 10000)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"Order {order.order_number} was updated by our team. New total: 45,000 so'm."
    ]


@pytest.mark.parametrize(
    "language, expected",
    [
        ("en", "We added 1 × 10 L water to order #{n}."),
        ("uz", "#{n} buyurtmangizga 1 × 10 Litr suv qo'shdik."),
        ("ru", "Мы добавили 1 × Вода 10 л в заказ #{n}."),
    ],
    ids=["en", "uz", "ru"],
)
def test_a_business_account_order_is_told_what_changed_and_nothing_about_paying(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send, language, expected
):
    """Owner Q1: a business-account extra is settled against the company's contract, neither on delivery nor from
    the balance, so the message says what changed and carries no payment line at all."""
    order, _delivery = _grown_world(db, named_water, at_the_door, method=PaymentMethod.BUSINESS_ACCOUNT, receipt=None)
    _customer(db, order, language=language)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 10000)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [expected.format(n=order.order_number)]


@pytest.mark.parametrize(
    "language, expected",
    [
        (
            "en",
            "We added 1 × 10 L water to order #{n}. The extra 15,000 so'm is paid on delivery. We covered 3,000 so'm "
            "from your balance; your balance is now 0 so'm, and 17,000 so'm is left to pay on delivery.",
        ),
        (
            "uz",
            "#{n} buyurtmangizga 1 × 10 Litr suv qo'shdik. Qo'shimcha 15,000 so'm yetkazib berishda to'lanadi. "
            "Balansingizdan 3,000 so'm qopladik; balansingizda endi 0 so'm, yetkazib berishda 17,000 so'm to'lanadi.",
        ),
        (
            "ru",
            "Мы добавили 1 × Вода 10 л в заказ #{n}. Доплата 15,000 сум оплачивается при доставке. Мы оплатили "
            "3,000 сум с вашего баланса; на балансе теперь 0 сум, а 17,000 сум оплачивается при доставке.",
        ),
    ],
    ids=["en", "uz", "ru"],
)
def test_a_second_edit_up_names_its_own_extra_and_everything_left_to_pay(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send, language, expected
):
    """Review minor 1: the order already owes 5 000 from the first edit-up (10 000 of its 15 000 paid from the
    balance); the second adds one more water (15 000) and the customer has paid 3 000 more at the office. The extra
    named is this edit's 15 000, never the 20 000 the order owes over its card part; the balance paid 3 000 and 17 000
    (5 000 + 12 000) is left to pay on delivery."""
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order, language=language)
    _edit_up(client, db, admin_claim_headers, order, named_water, 10000)
    enqueued.clear()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 3000, to=4)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [expected.format(n=order.order_number)]


def test_a_second_edit_up_the_balance_did_not_pay_names_the_total_left(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    """O16: a card order paid for 2 waters, no balance. The first edit up leaves 15 000 to pay at the door; the
    second adds 15 000 more: the customer reads this edit's extra AND the 30 000 now left in total."""
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order, language="uz")
    _edit_up(client, db, admin_claim_headers, order, named_water, 0)
    enqueued.clear()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 0, to=4)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"#{order.order_number} buyurtmangizga 1 × 10 Litr suv qo'shdik. "
        f"Qo'shimcha {NotificationService._format_money(15000)} so'm yetkazib berishda to'lanadi. "
        f"Jami {NotificationService._format_money(30000)} so'm yetkazib berishda to'lanadi."
    ]


def test_a_second_edit_up_on_a_delivered_order_names_the_total_still_to_pay(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order = _non_cash_order(db, [(named_water, 2)], status=OrderStatus.DELIVERED)
    delivery_for(db, order, at_the_door, DeliveryStatus.DELIVERED)
    _customer(db, order, language="ru")
    _edit_up(client, db, admin_claim_headers, order, named_water, 0)
    enqueued.clear()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 0, to=4)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"Мы добавили 1 × Вода 10 л в заказ #{order.order_number}. "
        f"Доплата {NotificationService._format_money(15000)} сум ещё к оплате. "
        f"Всего к оплате осталось {NotificationService._format_money(30000)} сум."
    ]


def test_a_first_edit_up_has_no_total_left_line(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order, language="uz")
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 0)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"#{order.order_number} buyurtmangizga 1 × 10 Litr suv qo'shdik. "
        f"Qo'shimcha {NotificationService._format_money(15000)} so'm yetkazib berishda to'lanadi."
    ]


def test_a_second_edit_up_whose_balance_also_paid_the_earlier_extra_names_the_amount(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    """The balance (25 000) pays this edit's 15 000 and the 5 000 left from the first edit: "covered it" would hide
    the 5 000, so the message names the 20 000 the balance paid."""
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order)
    _edit_up(client, db, admin_claim_headers, order, named_water, 10000)
    enqueued.clear()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 25000, to=4)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [
        f"We added 1 × 10 L water to order #{order.order_number}. The extra 15,000 so'm is paid on delivery. "
        "We covered 20,000 so'm from your balance; your balance is now 5,000 so'm."
    ]


@pytest.mark.parametrize(
    "grown_with, then_paid, expected",
    [
        # 30 000 handed back, 15 000 re-covered: the balance went UP by 15 000, nothing is left to pay.
        (30000, 0, "Order {n} was updated by our team. New total: 45,000 so'm."),
        # 10 000 handed back and re-covered, 5 000 of the smaller extra is still open.
        (
            10000,
            0,
            "Order {n} was updated by our team. New total: 45,000 so'm. The extra 5,000 so'm is paid on delivery.",
        ),
        # 10 000 handed back, 13 000 re-covered: the edit took 3 000 from the balance, net.
        (
            10000,
            3000,
            "Order {n} was updated by our team. New total: 45,000 so'm. We covered 3,000 so'm from your balance; "
            "your balance is now 0 so'm, and 2,000 so'm is left to pay on delivery.",
        ),
    ],
    ids=["balance_rose", "balance_unchanged_rest_on_delivery", "balance_paid_net"],
)
def test_an_edit_down_names_only_what_it_took_from_the_balance(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send, grown_with, then_paid,
    expected,
):
    """Final review M3: an edit down of a grown order hands the balance on its extra back, then re-covers the smaller
    extra. "We covered X from your balance" may only name what the edit took from the balance net of what it handed
    back, and never appears when the balance went up. The order grew to 4 waters (60 000, card 30 000) with
    `grown_with` from the balance; the office then took `then_paid` more and cut it to 3 waters (45 000)."""
    order, _delivery = _grown_world(db, named_water, at_the_door)
    _customer(db, order)
    _edit_up(client, db, admin_claim_headers, order, named_water, grown_with, to=4)
    enqueued.clear()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, then_paid, to=3)

    _send(enqueued, order, history)

    assert _telegram_texts(live_send) == [expected.format(n=order.order_number)]


# --------------------------------------------------------------------------- the channel


def test_no_bot_sends_email_and_no_channel_skips(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order, _delivery = _grown_world(db, named_water, at_the_door)
    user = _customer(db, order, telegram=False)
    user.telegram_id = "820000019"  # a customer who blocked the bot keeps the id; only is_bot_active goes False
    db.session.commit()
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 10000)

    result = _send(enqueued, order, history)

    assert result == {"email": {"success": True, "message_id": "<brevo-501>", "status_code": 200}}
    assert [call.args for call in live_send.call_args_list] == [(BREVO_URL,)]
    email = live_send.call_args.kwargs["json"]
    assert email["to"] == [{"email": user.email, "name": user.full_name}]
    assert email["subject"] == "Your order was updated"
    assert email["htmlContent"] == (
        f"<p>We added 1 × 10 L water to order #{order.order_number}. The extra 15,000 so'm is paid on delivery. "
        "We covered 10,000 so'm from your balance; your balance is now 0 so'm, and 5,000 so'm is left to pay on "
        "delivery.</p>"
    )

    live_send.reset_mock()
    user.email = f"telegram_{CHAT_ID}@bluestream.local"
    db.session.commit()

    with patch("business_app.tasks.notification_tasks.logger") as task_log:
        assert send_order_edited_notification_task.run(order.id, history.id) == {
            "success": False,
            "skipped": "no_channel",
        }
    live_send.assert_not_called()
    task_log.info.assert_called_with("Order-edited notice for order %s not sent: %s", order.id, "no_channel")


def test_the_sent_notice_is_recorded_against_the_order(
    client, db, admin_claim_headers, named_water, at_the_door, enqueued, copy, live_send
):
    order, _delivery = _grown_world(db, named_water, at_the_door)
    user = _customer(db, order)
    history = _edit_up(client, db, admin_claim_headers, order, named_water, 10000)

    _send(enqueued, order, history)

    rows = Notification.query.filter_by(notification_type=NotificationType.ORDER_EDITED.value).all()
    assert [(row.user_id, row.order_id, row.channel, row.is_sent) for row in rows] == [
        (user.id, order.id, NotificationChannel.TELEGRAM, True)
    ]


# --------------------------------------------------------------------------- the copy


_FORBIDDEN = re.compile(r"(?i)naqd|наличн|cash|\bCOD\b|\d")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
SEED = Path(__file__).resolve().parents[2] / "scripts" / "seed_backend_translations.py"


def test_the_copy_is_seeded_once_and_never_names_cash():
    source = SEED.read_text(encoding="utf-8")
    lines = source.splitlines()
    for key in NEW_KEYS:
        row = BACKEND_TRANSLATIONS[key]
        assert set(row) == {"en", "uz", "ru"}, key
        for language, value in row.items():
            assert not _FORBIDDEN.search(value), (key, language, value)
        assert {lang: set(_PLACEHOLDER.findall(value)) for lang, value in row.items()} == {
            lang: set(_PLACEHOLDER.findall(row["en"])) for lang in row
        }, key
        assert source.count(f"'{key}'") == 1, key
        start = next(i for i, line in enumerate(lines) if f"'{key}'" in line)
        end = next(i for i in range(start, len(lines)) if lines[i].strip() == "},")
        block = lines[start + 1 : end]
        for language in ("uz", "ru"):
            [line] = [line for line in block if line.strip().startswith(f"'{language}':")]
            assert line.rstrip().endswith("# NATIVE-READ"), (key, language)


def test_the_message_is_built_in_one_place():
    """`send_order_notification` no longer maps an edit: the edited message has one builder."""
    assert '"order_edited"' not in inspect.getsource(NotificationService.send_order_notification)
