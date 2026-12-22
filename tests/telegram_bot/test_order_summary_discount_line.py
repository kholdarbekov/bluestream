"""A total below the sum of the item lines must always say why."""

import pytest

from telegram_bot.utils import MessageBuilder


def _order(**overrides):
    order = {
        "order_number": "TG_000401_26",
        "created_at": "2026-09-03T09:00:00+00:00",
        "subtotal": 54000,
        "discount_amount": 0,
        "loyalty_discount": 0,
        "tier_discount": 0,
        "delivery_fee": 0,
        "total_amount": 54000,
        "status": "pending",
    }
    order.update(overrides)
    return order


@pytest.fixture
def mock_i18n(monkeypatch):
    """Mock i18n translations for order summary."""
    from i18n import Translation

    tr = Translation()
    tr.translations = {
        "en": {
            "telegram.order.number": "Number",
            "telegram.order.total": "Total: {0} so'm",
            "telegram.orders.estimate_discount_line": "Discount: {amount}",
            "telegram.orders.estimate_reward_line": "Loyalty rewards: {amount}",
            "telegram.orders.order_tier_discount_line": "Tier discount (bot & website perk): {amount}",
            "telegram.orders.delivery_fee": "Delivery fee: {amount}",
            "telegram.orders.detail_paid_line": "Paid: {amount}",
            "telegram.orders.detail_to_pay_line": "To pay: {amount}",
            "telegram.orders.detail_contract_line": "Covered by the contract",
        }
    }

    monkeypatch.setattr("telegram_bot.utils.i18n", tr)
    return tr


def test_tier_discount_is_stated(app, mock_i18n):
    summary = MessageBuilder.build_order_summary(_order(tier_discount=810, total_amount=53190), "en")

    assert "810" in summary


def test_discount_line_comes_before_the_total(app, mock_i18n):
    """Line order is the one thing this change moves: the total must render
    AFTER the discount breakdown, not above it, so the customer sees why the
    total is lower than the item lines before they see the total itself."""
    summary = MessageBuilder.build_order_summary(_order(tier_discount=810, total_amount=53190), "en")

    lines = summary.split("\n")
    discount_index = next(i for i, line in enumerate(lines) if "Tier discount (bot & website perk)" in line)
    total_index = next(i for i, line in enumerate(lines) if line.startswith("💰"))

    assert discount_index < total_index


def test_no_breakdown_when_nothing_is_discounted(app, mock_i18n):
    summary = MessageBuilder.build_order_summary(_order(), "en")

    assert "810" not in summary
    # Total amount should appear in the output (54,000 so'm)
    assert "54,000" in summary
    # None of the discount/reward/tier line labels should render either —
    # a regression that unconditionally emits a zero-valued line would pass
    # the amount-only assertion above but still be a defect.
    assert "Discount" not in summary
    assert "Loyalty rewards" not in summary
    assert "Tier discount (bot & website perk)" not in summary


def test_details_state_paid_and_left_to_pay(app, mock_i18n):
    """TG_000620_26 after the card transfer: fully paid, nothing left."""
    order = _order(
        total_amount=35460,
        status="confirmed",
        payment_info={"amount_paid": 35460, "net_outstanding_amount": 0, "outstanding_amount": 0},
    )

    summary = MessageBuilder.build_order_summary(order, "en", include_payment=True)

    assert "Paid: 35,460" in summary
    assert "To pay: 0" in summary


def test_payment_lines_sit_between_total_and_status(app, mock_i18n):
    order = _order(payment_info={"amount_paid": 540, "net_outstanding_amount": 53460})

    lines = MessageBuilder.build_order_summary(order, "en", include_payment=True).split("\n")

    total_index = next(i for i, line in enumerate(lines) if line.startswith("💰"))
    assert lines[total_index + 1] == "Paid: 540"
    assert lines[total_index + 2] == "To pay: 53,460"


def test_payment_lines_only_when_asked_and_never_for_dead_orders(app, mock_i18n):
    order = _order(payment_info={"amount_paid": 0, "net_outstanding_amount": 54000})
    assert "To pay" not in MessageBuilder.build_order_summary(order, "en")

    dead = _order(status="cancelled", payment_info={"amount_paid": 54000, "net_outstanding_amount": 0})
    assert "Paid" not in MessageBuilder.build_order_summary(dead, "en", include_payment=True)


@pytest.mark.parametrize("payment_info", [{"amount_paid": 54000, "net_outstanding_amount": 0}, None])
def test_a_bank_transfer_order_names_the_contract_and_no_payment(app, mock_i18n, payment_info):
    """Its payment row completes when the order is placed, before any money arrives (owner, 2026-12-22); an old one
    has no payment row at all."""
    order = _order(payment_method="business_account", payment_info=payment_info)

    lines = MessageBuilder.build_order_summary(order, "en", include_payment=True).split("\n")

    total_index = next(i for i, line in enumerate(lines) if line.startswith("💰"))
    assert lines[total_index + 1] == "Covered by the contract"
    assert not any(line.startswith(("Paid", "To pay")) for line in lines)


def test_a_cancelled_bank_transfer_order_has_no_contract_line(app, mock_i18n):
    order = _order(status="cancelled", payment_method="business_account")

    assert "contract" not in MessageBuilder.build_order_summary(order, "en", include_payment=True)
