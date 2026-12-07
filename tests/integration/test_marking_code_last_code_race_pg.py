"""REAL POSTGRES: two customers racing for the last marking code (spec 2026-12-04 §4.2, O2; owner Q3).

A marking-code line takes no Redis hold (`InventoryService._takes_a_hold`), so the stock gate, which takes no lock for
water, lets both buyers of the last code through, and both orders commit. The order route then draws each order's
codes (`pre_utilise_marking_codes_for_payment` -> `_plan_marking_code_reservation`, FOR UPDATE on the code rows). The
first draw wins; the second waits on the code row, re-reads it RESERVED, and is refused. The refused order must not
stay PENDING with no codes while its customer is told no order was made: the route cancels it exactly as its Tax
Committee branch cancels an order it cannot pay for, and answers the refusal (400).

The interleaving is forced with `double_tap` (pg_race_harness.py): the first order is held right after its draw has
locked the code, the second must be seen waiting on `product_marking_codes`, and the database's deadlock counter must
not move (`no_new_deadlocks`). Both orderings run (each customer once first). Every order goes through the bot's
`POST /api/v1/orders/` body; the codes are pre-utilised (the proactive pool), so no Tax Committee call is made. Only
the Celery publishes (`enqueued`) are faked.
"""

import os

import pytest
from flask import current_app

from business_app.models.order import Order, OrderItemMarkingCodeAllocation, OrderStatusHistory
from business_app.models.payment import Payment, PaymentFiscalization
from business_app.models.product import ProductCategory, ProductMarkingCode
from business_app.services.payment_fiscalization_service import PaymentFiscalizationService
from shared.enums import FiscalizationStatus, MarkingCodeLedgerEventType, MarkingCodeStatus, OrderStatus, PaymentStatus
from shared.redis_keyspace import RedisKeyspace
from tests.integration.pg_race_harness import double_tap, tables_waited_on
from tests.integration.price_courtesy_builders import person
from tests.integration.test_marking_code_hold_one_rule import _water
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401 -- a fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_new_deadlocks")]

ORDERS = "/api/v1/orders/"


def _bot_body(customer, product):
    """The body the customer bot posts: one unit, by Click."""
    return {
        "items": [{"product_id": product.id, "quantity": 1}],
        "delivery_address_id": customer.address.id,
        "payment_method": "click",
        "source": "telegram",
    }


def _waits_on_the_code_row(pg_db):
    assert tables_waited_on(pg_db) == ["product_marking_codes"]


@pytest.mark.parametrize("first_buyer", ["aziza", "bobur"])
def test_two_buyers_of_the_last_code_one_order_is_paid_for_and_the_other_is_cancelled(
    pg_app, pg_db, monkeypatch, enqueued, first_buyer  # noqa: F811 -- the imported fixture
):
    # `pg_app` is built without the suite's REDIS_URL; an order's holds and its cancel's release live in Redis.
    current_app.config["REDIS_URL"] = os.environ["REDIS_URL"]
    category = ProductCategory(name="Marked water", is_active=True)
    pg_db.session.add(category)
    pg_db.session.commit()
    water = _water(pg_db, category, "Marked 19L", stock=50, marking_codes=1)
    customers = {
        "aziza": person(pg_app, pg_db, "+998901541001"),
        "bobur": person(pg_app, pg_db, "+998901541002"),
    }
    winner = customers[first_buyer]
    loser = customers["bobur" if first_buyer == "aziza" else "aziza"]
    (code,) = ProductMarkingCode.query.filter_by(product_id=water.id).all()
    code_id, water_id = code.id, water.id
    winner_id, loser_id = winner.user.id, loser.user.id
    winner_body, winner_headers = _bot_body(winner, water), winner.headers
    loser_body, loser_headers = _bot_body(loser, water), loser.headers

    first, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        held_method="_plan_marking_code_reservation",
        owner=PaymentFiscalizationService,
        first_tap=lambda client: client.post(ORDERS, json=winner_body, headers=winner_headers),
        second_tap=lambda client: client.post(ORDERS, json=loser_body, headers=loser_headers),
        on_waiter_seen=_waits_on_the_code_row,
    )

    # The winner is placed; the loser is refused with the draw's sentence.
    assert first[0] == 201, first
    assert second == (
        400,
        {"success": False, "message": "Not enough marking codes for product Marked 19L. Required: 1, available: 0"},
    )

    pg_db.session.expire_all()
    (won,) = Order.query.filter_by(user_id=winner_id).all()
    (lost,) = Order.query.filter_by(user_id=loser_id).all()
    assert won.id == first[1]["data"]["order"]["id"]

    # The winner: PENDING, awaiting its Click payment, holding the one code.
    assert (won.status, Payment.query.filter_by(order_id=won.id).one().status) == (
        OrderStatus.PENDING,
        PaymentStatus.PENDING,
    )
    # The loser: cancelled the way the Tax Committee branch cancels, its payment closed with it.
    assert lost.status == OrderStatus.CANCELLED
    assert [
        (row.old_status, row.new_status, row.notes)
        for row in OrderStatusHistory.query.filter_by(order_id=lost.id).order_by(OrderStatusHistory.id)
    ] == [(OrderStatus.PENDING, OrderStatus.CANCELLED, "marking_codes_unavailable")]
    assert Payment.query.filter_by(order_id=lost.id).one().status == PaymentStatus.CANCELLED
    # The cancel cascade's brake (`queue_click_fiscalization` on a dead order) leaves its record NOT_REQUIRED.
    lost_payment_id = Payment.query.filter_by(order_id=lost.id).one().id
    assert [row.status for row in PaymentFiscalization.query.filter_by(payment_id=lost_payment_id)] == [
        FiscalizationStatus.NOT_REQUIRED
    ]

    # Codes conserved: the one code is RESERVED for the winner, with one ledger row; nothing for the loser.
    code = pg_db.session.get(ProductMarkingCode, code_id)
    assert (code.status, code.order_id) == (MarkingCodeStatus.RESERVED, won.id)
    assert [
        (row.order_id, row.product_marking_code_id, row.action)
        for row in OrderItemMarkingCodeAllocation.query.order_by(OrderItemMarkingCodeAllocation.id)
    ] == [(won.id, code_id, MarkingCodeLedgerEventType.RESERVED)]
    assert ProductMarkingCode.query.filter_by(product_id=water_id).count() == 1

    # No Redis hold is left for either order: a marking-code line takes none.
    from business_app.services.inventory_service import InventoryService

    redis_client = InventoryService()._get_redis_client()
    assert redis_client.keys(RedisKeyspace.inventory_reservation_pattern(won.id)) == []
    assert redis_client.keys(RedisKeyspace.inventory_reservation_pattern(lost.id)) == []
