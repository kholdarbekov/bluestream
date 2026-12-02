"""An admin marks an accessory order delivered anyway (spec 2026-11-18 §6.14, §6.16 `delivered_unrecorded`).

Driven through the two routes the Orders page and the Delivery page call, with the bodies those pages send plus
`override_missing_units: true` (the "Mark delivered anyway" confirmation):

* `PUT /admin/orders/<id>/status` `{status, notes, override_missing_units}`;
* `PUT /admin/deliveries/<id>` `{status, notes, override_missing_units}`.

For each unit the van does not hold the backend books `found` onto the delivery's driver's van (or `unplaced` when he
is on no van), then the delivery, and opens one `delivered_unrecorded` case naming the driver. The case's Slack post
and the driver's explanation request come from `van_stock.alert_case_opened`, queued after the commit and run here by
hand. Celery publishes are read from the `enqueued` recorder, Slack posts from the `slack` recorder; the clock is the
one clock, pinned. The ledger invariant function is Task 34's, so the balances are asserted by hand
(`_balances_hold`).
"""

import pytest

from business_app.models.order import Order
from business_app.models.van_stock import StockCase, StockMovement
from business_app.services.van_stock.ledger import StockBalances
from business_app.tasks.van_stock_tasks import alert_case_opened
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: aziz, bobur, pump, van, slack, ...)
    A_TG,
    ALERT,
    PUSH,
    as_driver,
    aziz,
    bobur,
    decide,
    pump,
    put_on_van,
    receipt,
    ride_along,
    slack,
    trip_on_van,
    van,
    van_stock_clock,
)
from tests.integration.test_accessory_delivered_paths_api import (  # noqa: F401  (`on_van`: fixture)
    _claim_headers,
    _movements,
    _on_van,
    _request_ended,
    _short,
    _stop,
    _unchanged,
    bot_delivered,
    bulk,
    delivery_page,
    on_van,
    orders_page,
    refusal,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import ADMIN_SITE

pytestmark = pytest.mark.integration

FOUND_REASON = "delivered_unrecorded"
FLAG = {"override_missing_units": True}


def _page(page, client, stop, headers, **extra):
    """The page's own call: the Orders page's dropdown or the Delivery page's form."""
    if page == "orders_page":
        return orders_page(client, stop.order_id, headers, **extra)
    return delivery_page(client, stop.id, headers, **extra)


def _rows(order_id):
    """Every movement of the order as `(type, qty, from, from van, to, to van, reason, actor, driver)`, oldest first."""
    return [
        (
            m.movement_type,
            m.quantity,
            m.from_place,
            m.from_vehicle_id,
            m.to_place,
            m.to_vehicle_id,
            m.reason,
            m.actor_user_id,
            m.delivering_driver_id,
        )
        for m in StockMovement.query.filter_by(order_id=order_id).order_by(StockMovement.id)
    ]


def _balances_hold(product):
    """The ledger invariant, by hand (Task 34 builds the function): receipts + found - delivered = warehouse + vans +
    transit + open cases' units. The movements here are only those types."""
    totals = {}
    for movement in StockMovement.query.filter_by(product_id=product.id):
        totals[movement.movement_type] = totals.get(movement.movement_type, 0) + movement.quantity
    expected = totals.get("receipt", 0) + totals.get("found", 0) - totals.get("delivery", 0)
    where = StockBalances.on_hand([product.id])[product.id] + StockBalances.in_cases([product.id])[product.id]
    assert expected == where
    db_product = type(product).query.get(product.id)
    assert db_product.stock_quantity == StockBalances.on_hand([product.id])[product.id]


def _admin(app, db, admin_user, page):
    """The admin's headers. The Delivery page books the cash at the door with the acting user as collector, which
    only a user holding the driver role may be (`CashCollectionService.post_collection`, unchanged by this task), so
    on that page the admin also holds it; he is neither the delivery's driver nor in the van."""
    if page == "delivery_page":
        as_driver(db, admin_user)
    return _claim_headers(app, admin_user, "admin")


def _alerts(enqueued):
    return [call for call in enqueued if call[0] == ALERT]


@pytest.mark.parametrize("page", ["orders_page", "delivery_page"])
def test_an_admin_overrides_one_order(
    page, client, app, db, van_stock_clock, aziz, van, pump, on_van, admin_user, enqueued, slack, monkeypatch
):
    """Two pumps ordered, one on the van: one `found` for the missing unit, then the delivery of both."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 2)])
    enqueued.clear()

    response = _page(page, client, stop, _admin(app, db, admin_user, page), **FLAG)

    assert response.status_code == 200, response.get_json()
    _request_ended(db)
    assert db.session.get(Order, stop.order_id).status == OrderStatus.DELIVERED
    assert _rows(stop.order_id) == [
        ("found", 1, "outside", None, "vehicle", van.id, FOUND_REASON, admin_user.id, None),
        ("delivery", 2, "vehicle", van.id, "order", None, None, admin_user.id, aziz.id),
    ]
    assert _on_van(van, pump) == 0
    _balances_hold(pump)

    case = StockCase.query.one()
    assert (
        case.kind,
        case.order_id,
        case.product_id,
        case.vehicle_id,
        case.driver_id,
        case.second_driver_id,
        case.opened_by_user_id,
        case.quantity,
        case.status,
    ) == ("delivered_unrecorded", stop.order_id, pump.id, van.id, aziz.id, None, admin_user.id, 1, "open")
    assert _alerts(enqueued) == [(ALERT, (case.id,), {})]

    enqueued.clear()
    assert alert_case_opened.run(case.id) is True
    assert slack == [
        (
            (
                f"🚨 *Van stock case* — #{case.id} Delivered without a recorded unit\n"
                "Van: Damas 01A123BC | Driver: Aziz\n"
                "Qo'l nasosi: 1 | Discovered: 2026-11-19 12:00\n"
                "Time: 2026-11-19 12:00:00 +0500 | Env: testing\n"
                f"Action: {ADMIN_SITE}/delivery/van-stock?case={case.id}",
            ),
            {},
        )
    ]
    assert enqueued == [
        (
            PUSH,
            (
                A_TG,
                "case_opened",
                {
                    "case_id": case.id,
                    "kind": "delivered_unrecorded",
                    "vehicle_names": ["Damas"],
                    "product_name": "Qo'l nasosi",
                    "quantity": 1,
                    "discovered_at": "2026-11-19T07:00:00+00:00",
                },
            ),
            {},
        )
    ]


def test_an_override_with_nothing_missing_books_a_plain_delivery(
    client, app, db, van_stock_clock, aziz, van, pump, on_van, admin_user, enqueued
):
    """The van holds the unit: the flag changes nothing, no `found`, no case, no alert."""
    put_on_van(db, van, pump, 1)
    stop = _stop(db, aziz, [(pump, 1)])
    enqueued.clear()

    response = orders_page(client, stop.order_id, _claim_headers(app, admin_user, "admin"), **FLAG)

    assert response.status_code == 200, response.get_json()
    assert [row[0] for row in _rows(stop.order_id)] == ["delivery"]
    assert StockCase.query.count() == 0
    assert _alerts(enqueued) == []
    _balances_hold(pump)


def test_the_flag_from_a_manager_is_403(
    client, app, db, aziz, van, pump, on_van, manager_user, operator_user, enqueued
):
    """On the Orders page (the Delivery page is admin-only by its permission gate, so a manager never reaches the
    override there)."""
    stop = _stop(db, aziz, [(pump, 1)])

    for office, role in ((manager_user, "manager"), (operator_user, "operator")):
        response = orders_page(client, stop.order_id, _claim_headers(app, office, role), **FLAG)

        status, code, _details = refusal(response)
        assert (status, code) == (403, "STOCK_OVERRIDE_FORBIDDEN")
        _unchanged(db, stop)
    assert StockCase.query.count() == 0
    assert _alerts(enqueued) == []


def test_the_delivery_page_is_closed_to_a_manager_before_the_override(
    client, app, db, aziz, van, pump, on_van, manager_user, enqueued
):
    stop = _stop(db, aziz, [(pump, 1)])

    response = delivery_page(client, stop.id, _claim_headers(app, manager_user, "manager"), **FLAG)

    assert response.status_code == 403
    _unchanged(db, stop)


@pytest.mark.parametrize("page", ["orders_page", "delivery_page"])
def test_override_with_the_driver_on_no_van(
    page, client, app, db, van_stock_clock, aziz, pump, admin_user, enqueued, slack, monkeypatch
):
    """Aziz has opened no trip: the found and the delivery are booked on no van, the case names him."""
    monkeypatch.setenv("FLASK_ENV", "testing")
    stop = _stop(db, aziz, [(pump, 1)])
    enqueued.clear()

    response = _page(page, client, stop, _admin(app, db, admin_user, page), **FLAG)

    assert response.status_code == 200, response.get_json()
    _request_ended(db)
    assert _rows(stop.order_id) == [
        ("found", 1, "outside", None, "unplaced", None, FOUND_REASON, admin_user.id, None),
        ("delivery", 1, "unplaced", None, "order", None, None, admin_user.id, aziz.id),
    ]
    _balances_hold(pump)
    case = StockCase.query.one()
    assert (case.kind, case.order_id, case.vehicle_id, case.driver_id, case.quantity) == (
        "delivered_unrecorded",
        stop.order_id,
        None,
        aziz.id,
        1,
    )
    assert _alerts(enqueued) == [(ALERT, (case.id,), {})]
    enqueued.clear()
    assert alert_case_opened.run(case.id) is True
    [((text,), kwargs)] = slack
    assert kwargs == {}
    assert text.splitlines()[:3] == [
        f"🚨 *Van stock case* — #{case.id} Delivered without a recorded unit",
        "Van: warehouse | Driver: Aziz",
        "Qo'l nasosi: 1 | Discovered: 2026-11-19 12:00",
    ]
    assert [(name, args[:2]) for name, args, _kwargs in enqueued] == [(PUSH, (A_TG, "case_opened"))]


@pytest.mark.parametrize("who", ["is_the_driver", "rides_as_co_driver", "answers_for_the_van"])
@pytest.mark.parametrize("page", ["orders_page", "delivery_page"])
def test_an_admin_who_is_the_driver_or_rides_in_the_van_is_refused(
    who, page, client, app, db, aziz, bobur, van, pump, admin_user, enqueued
):
    if who == "is_the_driver":
        driver = as_driver(db, admin_user)
        trip_on_van(db, driver, van)
    elif who == "rides_as_co_driver":
        driver = aziz
        ride_along(db, trip_on_van(db, aziz, van), as_driver(db, admin_user))
    else:
        # He opened the van's trip (he answers for it); Bobur rides along and carries the order.
        driver = bobur
        ride_along(db, trip_on_van(db, as_driver(db, admin_user), van), bobur)
    stop = _stop(db, driver, [(pump, 1)])

    response = _page(page, client, stop, _claim_headers(app, admin_user, "admin"), **FLAG)

    status, code, details = refusal(response)
    assert (status, code, details) == (409, "STOCK_ACTION_BLOCKED", {"block_code": "self_record"})
    _unchanged(db, stop)
    assert StockCase.query.count() == 0
    assert _alerts(enqueued) == []


def test_an_order_with_no_driver_cannot_be_overridden(client, app, db, van, pump, admin_user, enqueued):
    """An override books units onto a driver's van: with no driver it is the plain refusal, `can_override` false."""
    put_on_van(db, van, pump, 2)
    stop = _stop(db, None, [(pump, 1)], status=DeliveryStatus.SCHEDULED)

    response = orders_page(client, stop.order_id, _claim_headers(app, admin_user, "admin"), **FLAG)

    assert refusal(response) == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": "no_driver", "lines": [_short(pump, 1, 0)], "can_override": False},
    )
    _request_ended(db)
    assert db.session.get(Order, stop.order_id).status != OrderStatus.DELIVERED
    assert _movements(stop.order_id) == []
    assert StockCase.query.count() == 0


@pytest.mark.parametrize("page,can_override", [("delivery_page", False), ("orders_page", True)])
def test_a_plain_admin_on_a_cash_order_is_offered_the_override_only_where_he_can_be_the_collector(
    page, can_override, client, app, db, aziz, van, pump, on_van, admin_user, enqueued
):
    """The Delivery page books the cash at the door with the acting user as collector, which only a user the
    collector rule accepts may be (`CashCollectionService.may_collect_cash`). A plain admin (no driver role) is not:
    there the override could never be recorded, so the refusal says `can_override` false and the flagged retry is
    the same plain refusal, nothing written. The Orders page records no collector, so it keeps offering it."""
    stop = _stop(db, aziz, [(pump, 1)])
    headers = _claim_headers(app, admin_user, "admin")

    first = refusal(_page(page, client, stop, headers))

    assert first == (
        409,
        "STOCK_NOT_ON_BOARD",
        {"reason": "short", "lines": [_short(pump, 1, 0)], "can_override": can_override},
    )
    _request_ended(db)
    retry = _page(page, client, stop, headers, **FLAG)
    if can_override:
        assert retry.status_code == 200, retry.get_json()
        _request_ended(db)
        assert db.session.get(Order, stop.order_id).status == OrderStatus.DELIVERED
    else:
        assert refusal(retry) == first
        _unchanged(db, stop)
        assert StockCase.query.count() == 0
        assert _alerts(enqueued) == []


@pytest.mark.parametrize("kind", ["order", "delivery"])
def test_bulk_bot_and_legacy_never_override(kind, client, app, db, aziz, van, pump, on_van, admin_user, enqueued):
    """The flag in a bulk body is ignored (the order stays in `errors`); the bot's Delivered carries no role."""
    stop = _stop(db, aziz, [(pump, 1)])
    target = stop.order_id if kind == "order" else stop.id

    response = client.post(
        "/api/v1/admin/bulk-actions",
        json={
            "action": "mark_delivered",
            "target_type": kind,
            "target_ids": [target],
            "parameters": FLAG,
            **FLAG,
        },
        headers=_claim_headers(app, admin_user, "admin"),
    )

    assert response.status_code == 200, response.get_json()
    results = response.get_json()["data"]["results"]
    assert (results["success_count"], results["failed_count"]) == (0, 1)
    assert results["errors"] == [{f"{kind}_id": target, "error": "The van does not hold the units this order needs"}]
    _unchanged(db, stop)

    # The staff bot: even an admin's token with the flag in the body is a driver's Delivered, refused as before.
    bot = bot_delivered(client, app, stop, aziz)
    assert refusal(bot)[:2] == (409, "STOCK_NOT_ON_BOARD")
    assert refusal(bot)[2]["can_override"] is False
    _unchanged(db, stop)
    assert StockCase.query.count() == 0


@pytest.mark.parametrize(
    "actor,page",
    [
        ("admin", "orders_page"),
        ("admin", "delivery_page"),
        ("manager", "orders_page"),
        ("admin_who_is_the_driver", "orders_page"),
        ("admin_who_is_the_driver", "delivery_page"),
        ("admin_riding_as_co_driver", "orders_page"),
        ("admin_riding_as_co_driver", "delivery_page"),
    ],
)
def test_the_published_flag_and_the_override_path_agree(
    actor, page, client, app, db, aziz, van, pump, on_van, admin_user, manager_user, enqueued
):
    """The refusal's `can_override` and the flagged retry say the same: the retry succeeds exactly when it was true;
    otherwise it is the manager's 403 or the self-record 409. (The Delivery page is admin-only by its gate.)"""
    driver = aziz
    if actor == "admin_who_is_the_driver":
        driver = as_driver(db, admin_user)
    elif actor == "admin_riding_as_co_driver":
        ride_along(db, on_van, as_driver(db, admin_user))
    stop = _stop(db, driver, [(pump, 1)])
    if actor == "manager":
        headers = _claim_headers(app, manager_user, "manager")
    else:
        headers = _admin(app, db, admin_user, page)

    first = refusal(_page(page, client, stop, headers))
    assert first[:2] == (409, "STOCK_NOT_ON_BOARD")
    can_override = first[2]["can_override"]
    assert can_override == (actor == "admin")
    _request_ended(db)  # the request's teardown

    status, code, details = refusal(_page(page, client, stop, headers, **FLAG))

    if can_override:
        assert status == 200
        _request_ended(db)
        assert db.session.get(Order, stop.order_id).status == OrderStatus.DELIVERED
    elif actor == "manager":
        assert (status, code) == (403, "STOCK_OVERRIDE_FORBIDDEN")
    else:
        assert (status, code, details) == (409, "STOCK_ACTION_BLOCKED", {"block_code": "self_record"})


def test_load_was_not_recorded_reverses_the_found_of_that_order(
    client,
    app,
    db,
    van_stock_clock,
    aziz,
    van,
    pump,
    on_van,
    admin_user,
    manager_user,
    manager_claim_headers,
    admin_claim_headers,
    enqueued,
):
    """Two overridden orders, two founds: deciding the second order's case cancels the second order's found."""
    receipt(client, admin_claim_headers, pump.id, 5)
    first = _stop(db, aziz, [(pump, 1)])
    second = _stop(db, aziz, [(pump, 1)])
    headers = _claim_headers(app, admin_user, "admin")
    assert orders_page(client, first.order_id, headers, **FLAG).status_code == 200
    assert orders_page(client, second.order_id, headers, **FLAG).status_code == 200
    _request_ended(db)
    first_found, second_found = (
        StockMovement.query.filter_by(order_id=o, movement_type="found").one()
        for o in (first.order_id, second.order_id)
    )
    case = StockCase.query.filter_by(order_id=second.order_id).one()

    response = decide(client, manager_claim_headers, case.id, "load_not_recorded")

    assert response.status_code == 200, response.get_json()
    [correction] = StockMovement.query.filter_by(movement_type="correction")
    assert (correction.reverses_movement_id, correction.case_id, correction.quantity) == (
        second_found.id,
        case.id,
        1,
    )
    assert correction.reverses_movement_id != first_found.id
