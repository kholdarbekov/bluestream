"""Settings > Payments (chunk 4), driven the way the admin UI drives it — `PATCH /api/v1/admin/settings` with an
admin token — and then through each value's real consumer:

* CLICK_PAYMENT_WINDOW_HOURS: the Pay the customer's clients load (`GET /api/v1/orders/<id>`, its
  `customer_actions.pay`) and the `cancel_abandoned_orders` sweep both follow the admin's window, so Pay closes and
  the order is cancelled at the same new deadline;
* MAX_PAY_AMOUNT: the admin pay page's adjustment write (`POST .../adjustments`) refuses a sum past the admin's
  bound and names it in the refusal, and accepts one at it.

With no override row both are what the code used before (24 h, 10,000,000,000 UZS). Only external I/O is replaced:
the Celery publish of the deadline notice and the sweep's clock.
"""

from datetime import time

import pytest

from business_app.services.order_service import OrderService
from shared import business_config
from shared.enums import OrderStatus
from shared.settings import get_setting
from tests.integration.customer_notice_builders import timeline_fixture  # noqa: F401  (fixture "timeline")
from tests.integration.sales_pay_builders import PAY_API, pay_call, pay_world, refusal
from tests.integration.test_admin_settings_api import _patch, admin  # noqa: F401  (fixture)
from tests.integration.test_click_payment_deadline import (  # noqa: F401  (fixtures: sweep, published)
    MONDAY,
    TUESDAY,
    _click_order,
    _published_pay,
    _status,
    local,
    published,
    sweep,
)

pytestmark = pytest.mark.integration

RESET = "/api/v1/admin/settings/reset"


def _save(app, admin, changes):  # noqa: F811
    response = _patch(app, admin, changes)
    assert response.status_code == 200, response.get_data(as_text=True)


def test_zero_rows_keep_todays_values(app, db):
    with app.app_context():
        assert get_setting("CLICK_PAYMENT_WINDOW_HOURS") == business_config.CLICK_PAYMENT_WINDOW_HOURS == 24
        assert get_setting("MAX_PAY_AMOUNT") == business_config.MAX_PAY_AMOUNT == 10_000_000_000


# --------------------------------------------------------------------------- the payment window


def test_a_shorter_window_closes_pay_and_cancels_at_the_new_deadline(
    app, db, admin, sample_user, sweep, published  # noqa: F811
):
    order = _click_order(db, sample_user, created=local(MONDAY, 9), delivery_date=TUESDAY, window=(time(10), time(12)))
    assert OrderService.payment_deadline(order) == local(TUESDAY, 9)  # zero rows: 24 h

    _save(app, admin, {"CLICK_PAYMENT_WINDOW_HOURS": 6})

    assert OrderService.payment_deadline(order) == local(MONDAY, 15)
    assert _published_pay(app, sample_user, order.id, at=local(MONDAY, 14, 59))["allowed"] is True
    assert _published_pay(app, sample_user, order.id, at=local(MONDAY, 15))["refusal"] == "deadline_passed"

    sweep(local(MONDAY, 14, 59))
    assert _status(db, order.id) is OrderStatus.PENDING
    sweep(local(MONDAY, 15, 1))
    assert _status(db, order.id) is OrderStatus.CANCELLED
    assert published == [order.id]


def test_a_longer_window_keeps_pay_open_and_spares_the_order_past_24_hours(
    app, db, admin, sample_user, sweep, published  # noqa: F811
):
    order = _click_order(db, sample_user, created=local(MONDAY, 9))
    _save(app, admin, {"CLICK_PAYMENT_WINDOW_HOURS": 48})

    assert _published_pay(app, sample_user, order.id, at=local(TUESDAY, 9, 1))["allowed"] is True
    sweep(local(TUESDAY, 9, 1))
    assert _status(db, order.id) is OrderStatus.PENDING
    assert published == []

    # Reset to the shipped 24 h: the same order is past its deadline again and the sweep cancels it.
    response = app.test_client(use_cookies=False).post(
        RESET, json={"keys": ["CLICK_PAYMENT_WINDOW_HOURS"]}, headers=admin
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    sweep(local(TUESDAY, 9, 1))
    assert _status(db, order.id) is OrderStatus.CANCELLED
    assert published == [order.id]


@pytest.mark.parametrize("hours", [0, 169])
def test_the_window_is_bounded(app, db, admin, hours):  # noqa: F811
    response = _patch(app, admin, {"CLICK_PAYMENT_WINDOW_HOURS": hours})
    assert response.status_code == 400, response.get_data(as_text=True)


# --------------------------------------------------------------------------- the largest pay amount


@pytest.fixture
def world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user):
    return pay_world(db, client, monkeypatch, admin_user, admin_claim_headers, sales_agent_user)


def _adjust(world, amount, *, status):
    return pay_call(
        world.client,
        "POST",
        f"{PAY_API}/periods/2026-10/agents/{world.agent.id}/adjustments",
        world.headers,
        {"amount": amount, "reason": "Settings-page bound"},
        status=status,
    )


def test_the_adjustment_write_follows_the_admins_pay_bound(app, world, admin):  # noqa: F811
    # Zero rows: two million is far below ten billion.
    _adjust(world, 2_000_000, status=201)

    _save(app, admin, {"MAX_PAY_AMOUNT": 1_000_000})

    details = refusal(
        world.client,
        "POST",
        f"{PAY_API}/periods/2026-10/agents/{world.agent.id}/adjustments",
        world.headers,
        {"amount": -1_000_001, "reason": "One past the admin's bound"},
        status=400,
        code="SALES_PAY_AMOUNT_INVALID",
    )
    assert (details["field"], details["max"]) == ("amount", 1_000_000), details
    _adjust(world, 1_000_000, status=201)


@pytest.mark.parametrize("amount", [0, 1_000_000_000_000])
def test_the_pay_bound_stays_within_what_a_pay_column_holds(app, db, admin, amount):  # noqa: F811
    response = _patch(app, admin, {"MAX_PAY_AMOUNT": amount})
    assert response.status_code == 400, response.get_data(as_text=True)
