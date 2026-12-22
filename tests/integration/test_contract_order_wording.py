"""A Bank Transfer order the customer cannot remove is "covered by your company's contract", never "paid" (owner,
2026-12-22: its payment row completes when it is placed, before any money arrives).

The rule itself is unchanged: the order still refuses the customer's cancel with reason_code PAID, and still stays when
its subscription is skipped, paused or cancelled. Only the words differ, and a Click or card order keeps "paid".
"""

import pytest

from business_app.models.order import Order
from business_app.models.subscription import SubscriptionLog
from business_app.services import subscription_notices
from business_app.tasks.subscription_tasks import process_daily_subscription_billing, send_subscription_notice_task
from shared.enums import EntitySubtype, UserType
from tests.integration.contract_pricing_factory import make_contract
from tests.integration.customer_notice_builders import (  # noqa: F401  (fixtures by their *_fixture name)
    BOT_URL,
    CONTRACT_KEYS,
    bot_fixture,
    on_email_fixture,
    on_telegram_fixture,
)
from tests.integration.test_subscription_page_data import (  # noqa: F401  (fixtures)
    BASE,
    WEEK,
    _create,
    _detail,
    _external_io,
    _orders,
    build,
    clock,
    cups,
    every_day_slot,
    monday,
    seeded,
    timedelta,
    web,
)
from tests.integration.test_web_retry_payment_guard import click  # noqa: F401  (fixture)
from tests.notification_send_fakes import live_send_path

pytestmark = pytest.mark.integration

PAID_WORDS = ("paid", "to'langan", "оплачен")


@pytest.fixture
def contract_sub(db, web, clock, monday, sample_user, user_address, sample_product, every_day_slot):
    """A workplace's weekly Bank Transfer subscription whose Thursday order the billing run has placed."""
    sample_user.user_type = UserType.ENTITY
    sample_user.entity_subtype = EntitySubtype.WORKPLACE
    sample_user.company_name = "Office LLC"
    db.session.commit()
    make_contract(db, sample_user, sample_product)
    sub_id = _create(
        web,
        user_address.id,
        [{"product_id": sample_product.id, "quantity": 2}],
        delivery_time_slot_id=every_day_slot.id,
        payment_method="business_account",
    )
    clock.at(monday + timedelta(days=2))
    process_daily_subscription_billing()
    [order] = _orders(db, sub_id)
    assert order.is_paid is True
    return sub_id, order


def _says_no_paid(text):
    assert text
    assert not any(word in text.lower() for word in PAID_WORDS), text


def _act(web, sub_id, trigger, monday):
    if trigger == "skip":
        thursday = monday + timedelta(days=3)
        return web.post(f"{BASE}/{sub_id}/skip-next-delivery", {"expected_date": (thursday + WEEK).isoformat()})
    state = _detail(web, sub_id)["allowed_actions"]["expected_state"]
    return web.post(f"{BASE}/{sub_id}/{trigger}", {"expected_state": state, "reason": "Moving"})


# --------------------------------------------------------------------------- the cancel refusal


def test_the_cancel_refusal_names_the_contract(db, web, contract_sub):
    _sub_id, order = contract_sub

    published = web.get(f"/api/v1/orders/{order.id}").get_json()["data"]["order"]["customer_actions"]["cancel"]
    response = web.post(f"/api/v1/orders/{order.id}/cancel", {"expected_via": "skip"})

    assert (published["allowed"], published["refusal"], published["refusal_copy"]) == (
        False, "PAID", "cancel_refused.on_contract",
    )
    assert response.status_code == 400
    assert response.get_json()["data"]["reason_code"] == "PAID"
    assert response.get_json()["data"]["refusal_copy"] == "cancel_refused.on_contract"


def test_a_click_order_still_says_paid(db, web, build):
    [order] = _orders(db, build(order="paid"))

    response = web.post(f"/api/v1/orders/{order.id}/cancel", {"expected_via": "skip"})

    assert response.get_json()["data"]["refusal_copy"] == "cancel_refused.paid"


# --------------------------------------------------------------------------- the bot's order details screen


@pytest.mark.parametrize("language", ("en", "uz", "ru"))
def test_the_bots_order_details_name_the_contract(web, contract_sub, monkeypatch, language):
    """The payload the API really sends, in the bot's own screen, with the copy that is seeded."""
    from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
    from telegram_bot import utils as bot_utils

    class Seeded:
        def get(self, key, lang, *args, **values):
            return BACKEND_TRANSLATIONS[key][lang].format(*args, **values)

    monkeypatch.setattr(bot_utils, "i18n", Seeded())
    _sub_id, order = contract_sub
    payload = web.get(f"/api/v1/orders/{order.id}").get_json()["data"]["order"]
    assert payload["payment_info"]["amount_paid"] == float(order.total_amount)  # what "Paid" used to print

    text = bot_utils.MessageBuilder.build_order_summary(payload, language, include_payment=True)

    assert BACKEND_TRANSLATIONS["telegram.orders.detail_contract_line"][language] in text.split("\n")
    _says_no_paid(text)


# --------------------------------------------------------------------------- the subscription screens


@pytest.mark.parametrize(
    "language, skip, kept",
    [
        ("en", "covered by your company's contract", "Your order for"),
        ("uz", "shartnomasi", "Buyurtmangiz"),
        ("ru", "по договору", "Ваш заказ"),
    ],
)
def test_the_confirms_name_the_contract(web, contract_sub, language, skip, kept):
    sub_id, _order = contract_sub

    actions = _detail(web, sub_id, language)["allowed_actions"]

    _says_no_paid(actions["skip"]["confirm_text"])
    assert skip in actions["skip"]["confirm_text"]
    for action in ("pause", "cancel"):
        [line] = actions[action]["kept_lines"]
        _says_no_paid(line)
        assert kept in line


@pytest.mark.parametrize("trigger", ["pause", "cancel"])
def test_the_card_of_an_ended_subscription_names_no_payment(web, monday, contract_sub, trigger):
    sub_id, order = contract_sub
    assert _act(web, sub_id, trigger, monday).status_code == 200

    upcoming = _detail(web, sub_id)["upcoming_delivery"]

    assert upcoming["order_id"] == order.id
    _says_no_paid(upcoming["kept_line"])


# --------------------------------------------------------------------------- the notice


@pytest.mark.parametrize("trigger", ["skip", "pause", "cancel"])
def test_the_notice_is_the_contract_one(db, web, monday, on_telegram, bot, contract_sub, trigger):
    sub_id, order = contract_sub

    response = _act(web, sub_id, trigger, monday)

    assert response.status_code == 200, response.get_json()
    [log] = SubscriptionLog.query.filter_by(
        subscription_id=sub_id, action=subscription_notices.PAID_ORDER_KEPT
    ).all()
    _says_no_paid(log.details)
    assert send_subscription_notice_task(log.id) == "telegram"
    payload = bot.calls[-1]["payload"]
    assert (payload["kind"], payload["trigger"], payload["order_id"]) == (
        "subscription_contract_order_kept", trigger, order.id,
    )
    assert set(payload) == CONTRACT_KEYS["subscription_contract_order_kept"]
    assert db.session.get(Order, order.id).status.value == "confirmed"


@pytest.mark.parametrize("trigger", ["skip", "pause", "cancel"])
def test_the_email_says_it_too(app, db, web, monday, on_email, bot, contract_sub, monkeypatch, trigger):
    sub_id, order = contract_sub
    assert _act(web, sub_id, trigger, monday).status_code == 200
    [log] = SubscriptionLog.query.filter_by(
        subscription_id=sub_id, action=subscription_notices.PAID_ORDER_KEPT
    ).all()

    with live_send_path(app, monkeypatch, bot_url=BOT_URL) as post:
        assert send_subscription_notice_task(log.id) == "email"

    body = post.call_args_list[-1].kwargs["json"]
    assert body["subject"] == f"Your order #{order.order_number} will be delivered - Aqua Element"
    _says_no_paid(body["subject"])
    assert "covered by your company&#39;s contract" in body["htmlContent"].replace("company's", "company&#39;s")
    for claim in ("already paid", "paid order"):
        assert claim not in body["htmlContent"]
