"""Before he goes (spec 2026-11-18 §6.14): `van_shortfall` and `can_carry`.

* Auto-assign and the pool-insertion suggestion ask one question, `delivery_tasks.can_carry(driver, order)`: the trip
  side (the crew carries every trip line) and an empty `VanStockService.van_shortfall(driver, order)` (his van's free
  units cover every accessory line). It runs for every order, accessory-only ones included.
* The bot's accept is never refused for it; the driver's card (`GET /staff/delivery/active`) and the dispatch row
  (`GET /admin/dispatch/snapshot`) publish `van_shortfall` = `[{product_id, product_name, needed, free}]`.
* A stop whose next forward step is Delivered publishes `progress_block_code = STOCK_NOT_ON_BOARD` with
  `progress_block_details = {reason, lines}` when the Delivered would be refused (`VanStockBooking.book_block`).
* The edit preview warns `van_short` when the order has a driver whose van lacks the free units.

A stop's own units never count against it: `van_shortfall` leaves its delivery out of the van's promised units.

Driven through the routes the apps call and the Celery tasks run as a worker runs them; Celery publishes are read from
the `enqueued` recorder and the two outward pushes of the suggestion are recorded; nothing else is faked.
"""

import pytest
from sqlalchemy import event

from business_app.models.delivery import Delivery
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.tasks import delivery_tasks
from business_app.tasks.delivery_tasks import auto_assign_delivery_task, evaluate_pool_insertion_suggestions_task
from shared.enums import DeliveryStatus, OrderStatus
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration._van_stock_helpers import (  # noqa: F401  (fixtures: `aziz`, `bobur`, `pump`, `van`)
    aziz,
    bobur,
    make_van,
    pump,
    put_on_van,
    receipt,
    trip_on_van,
    van,
)
from tests.integration.test_redispatch_reschedules_to_today import enqueued  # noqa: F401  (fixture)
from tests.integration.trip_unit_builders import (
    delivery_for,
    nineteen,
    order_with_lines,
    trip_category,
    trip_customer,
)

pytestmark = pytest.mark.integration

ACCEPT = "/api/v1/staff/delivery/accept/{}"
ACTIVE = "/api/v1/staff/delivery/active"
SNAPSHOT = "/api/v1/admin/dispatch/snapshot"
PREVIEW = "/api/v1/admin/orders/{}/edit-preview"
APPLY = "/api/v1/admin/orders/{}/edit"
NO_ONE_CAN_CARRY = "no_driver_with_enough_bottles"


# --------------------------------------------------------------------------- #
# Builders and the apps' calls
# --------------------------------------------------------------------------- #


@pytest.fixture
def water(db):
    return nineteen(db, trip_category(db))


@pytest.fixture
def labo(db):
    return make_van(db, "Labo", "01B456CD")


def on_van(db, driver, vehicle, *, bottles=0):
    """The driver's open trip on `vehicle`, `bottles` full 18.9 L loaded."""
    session = trip_on_van(db, driver, vehicle)
    session.bottles_loaded = bottles
    db.session.commit()
    return session


def pool_stop(db, lines):
    """A confirmed cash order of `(product, quantity)` lines, its delivery in the pool (no driver)."""
    order = order_with_lines(db, trip_customer(db), lines)
    return delivery_for(db, order, None, DeliveryStatus.SCHEDULED)


def held_stop(db, driver, lines, status=DeliveryStatus.ASSIGNED):
    """A cash order of `lines` whose delivery `driver` holds at `status`."""
    order_status = OrderStatus.CONFIRMED if status == DeliveryStatus.ASSIGNED else OrderStatus.OUT_FOR_DELIVERY
    order = order_with_lines(db, trip_customer(db), lines, status=order_status)
    return delivery_for(db, order, driver, status)


def short(product, needed, free):
    return {"product_id": product.id, "product_name": product.name, "needed": needed, "free": free}


def card(client, app, driver, delivery):
    """The driver's stop card: his `GET /staff/delivery/active` row for `delivery`, with his own token."""
    response = client.get(ACTIVE, headers=driver_headers(app, driver))
    assert response.status_code == 200, response.get_json()
    return next(i for i in response.get_json()["data"]["items"] if i["delivery_id"] == delivery.id)


def snapshot(client, headers):
    """`GET /admin/dispatch/snapshot` (today): what the dispatch board reads."""
    response = client.get(SNAPSHOT, headers=headers)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]


def dispatch_row(client, headers, delivery):
    """The order's row on the dispatch board, as DispatchMap reads it."""
    return next(o for o in snapshot(client, headers)["orders"] if o["delivery_id"] == delivery.id)


def preview_warnings(client, headers, order, lines):
    """The Edit items modal's preview of `lines`, the body Orders.js posts; its `warnings` and `blocking_reasons`."""
    body = {"items": [{"product_id": p.id, "quantity": q} for p, q in lines], "reason": "Customer asked"}
    response = client.post(PREVIEW.format(order.id), json=body, headers=headers)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()["data"]
    return data["warnings"], data["blocking_reasons"]


def suggestion_pushes(monkeypatch):
    """Both candidates would gain from the diversion; the targeted offers are recorded (Telegram is outward I/O)."""
    offers = []

    def gain(self, driver_id, delivery_id):
        return {"gain_minutes": 20.0, "committed_order_number": "ORD-X"}

    def offer(driver_id, delivery_id, order_no, detour_km, detour_minutes, gain_minutes, committed_order_number):
        offers.append(driver_id)
        return True

    monkeypatch.setattr(RouteOptimizationService, "compute_diversion_gain", gain)
    monkeypatch.setattr("business_app.utils.bot_webhook.notify_pool_insertion_suggestion", offer)
    return offers


# --------------------------------------------------------------------------- #
# Auto-assign and pool suggestions: `can_carry`
# --------------------------------------------------------------------------- #


def test_auto_assign_skips_a_driver_whose_van_cannot_cover(db, enqueued, aziz, bobur, pump, van, labo, water):
    """Both crews carry the water; only Bobur's van has a free pump."""
    on_van(db, aziz, van, bottles=10)
    on_van(db, bobur, labo, bottles=10)
    put_on_van(db, labo, pump, 1)
    delivery = pool_stop(db, [(water, 2), (pump, 1)])

    result = auto_assign_delivery_task.run(delivery.id)

    assert result["success"] is True and result["driver_id"] == bobur.id
    assert db.session.get(Delivery, delivery.id).delivery_person_id == bobur.id


def test_a_pump_promised_to_a_stop_under_way_is_not_free(db, enqueued, aziz, pump, van, water):
    """Aziz's van holds one pump, already promised to his stop On the way: nobody can take a second pump order."""
    on_van(db, aziz, van, bottles=10)
    put_on_van(db, van, pump, 1)
    held_stop(db, aziz, [(pump, 1)], DeliveryStatus.IN_TRANSIT)
    delivery = pool_stop(db, [(water, 2), (pump, 1)])

    result = auto_assign_delivery_task.run(delivery.id)

    assert result == {"success": False, "delivery_id": delivery.id, "error": NO_ONE_CAN_CARRY}
    assert db.session.get(Delivery, delivery.id).delivery_person_id is None


def test_an_accessory_only_order_is_never_auto_assigned_to_a_driver_whose_van_has_no_pump(
    db, enqueued, aziz, bobur, pump, van
):
    """It puts nothing on the trip, so the trip side says yes; the van side still says no: Aziz's van has no pump and
    Bobur is on no van at all."""
    on_van(db, aziz, van)
    delivery = pool_stop(db, [(pump, 1)])

    result = auto_assign_delivery_task.run(delivery.id)

    assert result == {"success": False, "delivery_id": delivery.id, "error": NO_ONE_CAN_CARRY}
    assert db.session.get(Delivery, delivery.id).delivery_person_id is None


def test_an_accessory_only_order_goes_to_the_driver_whose_van_has_it(db, enqueued, aziz, bobur, pump, van, labo):
    """No trip lines, so no trip is required (`require_session` stays off); Bobur's van holds the pump."""
    on_van(db, aziz, van)
    on_van(db, bobur, labo)
    put_on_van(db, labo, pump, 1)
    delivery = pool_stop(db, [(pump, 1)])

    result = auto_assign_delivery_task.run(delivery.id)

    assert result["success"] is True and result["driver_id"] == bobur.id


def test_pool_suggestions_skip_him(db, enqueued, monkeypatch, aziz, bobur, pump, van, labo, water):
    on_van(db, aziz, van, bottles=10)
    on_van(db, bobur, labo, bottles=10)
    put_on_van(db, labo, pump, 1)
    delivery = pool_stop(db, [(water, 2), (pump, 1)])
    offers = suggestion_pushes(monkeypatch)

    result = evaluate_pool_insertion_suggestions_task.run(delivery.id)

    assert offers == [bobur.id]
    assert result["suggested"] is True and result["driver_id"] == bobur.id


def test_pool_suggestions_skip_every_driver_for_an_accessory_only_order_no_van_covers(
    db, enqueued, monkeypatch, aziz, bobur, pump, van
):
    on_van(db, aziz, van)
    delivery = pool_stop(db, [(pump, 1)])
    offers = suggestion_pushes(monkeypatch)

    result = evaluate_pool_insertion_suggestions_task.run(delivery.id)

    assert offers == []
    assert result["suggested"] is False


def test_a_water_order_is_assigned_as_today(client, app, db, enqueued, admin_claim_headers, aziz, van, water):
    """No accessory: the van holds no pump and it does not matter; the card and the row say nothing is short."""
    on_van(db, aziz, van, bottles=10)
    delivery = pool_stop(db, [(water, 2)])

    result = auto_assign_delivery_task.run(delivery.id)

    assert result["success"] is True and result["driver_id"] == aziz.id
    row = card(client, app, aziz, delivery)
    assert (row["van_shortfall"], row["progress_block_code"], row["progress_block_details"]) == ([], None, None)
    assert dispatch_row(client, admin_claim_headers, delivery)["van_shortfall"] == []


# --------------------------------------------------------------------------- #
# The driver's card
# --------------------------------------------------------------------------- #


def test_the_bot_accept_is_not_refused_and_the_card_shows_the_shortfall(client, app, db, enqueued, aziz, pump, van):
    on_van(db, aziz, van)
    delivery = pool_stop(db, [(pump, 1)])

    accepted = client.post(ACCEPT.format(delivery.id), headers=driver_headers(app, aziz))

    assert accepted.status_code == 200, accepted.get_json()
    row = card(client, app, aziz, delivery)
    assert row["van_shortfall"] == [{"product_id": pump.id, "product_name": "Qo'l nasosi", "needed": 1, "free": 0}]
    # Its next step is Picked up, not Delivered: nothing blocks it yet.
    assert (row["progress_block_code"], row["progress_block_details"]) == (None, None)


def test_a_driver_on_no_van_sees_nothing_free(client, app, db, enqueued, aziz, pump):
    """No trip, no van he answers for: every accessory line reads free 0."""
    delivery = held_stop(db, aziz, [(pump, 2)])

    assert card(client, app, aziz, delivery)["van_shortfall"] == [short(pump, 2, 0)]


@pytest.mark.parametrize("status", [DeliveryStatus.IN_TRANSIT, DeliveryStatus.ARRIVED])
def test_a_stop_under_way_with_exactly_its_own_unit_on_board_shows_no_shortfall(
    client, app, admin_claim_headers, db, enqueued, aziz, pump, van, status
):
    """The van holds one pump and this stop, under way, is the one it is promised to: its own unit is left out."""
    on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    delivery = held_stop(db, aziz, [(pump, 1)], status)

    row = card(client, app, aziz, delivery)

    assert (row["van_shortfall"], row["progress_block_code"], row["progress_block_details"]) == ([], None, None)
    assert dispatch_row(client, admin_claim_headers, delivery)["van_shortfall"] == []


def test_the_last_step_publishes_stock_not_on_board_when_the_van_lacks_the_pump(
    client, app, db, enqueued, aziz, pump, van
):
    on_van(db, aziz, van)
    delivery = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.ARRIVED)

    row = card(client, app, aziz, delivery)

    assert row["progress_block_code"] == "STOCK_NOT_ON_BOARD"
    assert row["progress_block_details"] == {
        "reason": "short",
        "lines": [{"product_id": pump.id, "product_name": "Qo'l nasosi", "needed": 1, "on_board": 0}],
    }
    assert row["van_shortfall"] == [short(pump, 1, 0)]


def test_the_last_step_of_a_driver_on_no_van_names_the_reason(client, app, db, enqueued, aziz, pump):
    delivery = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.ARRIVED)

    row = card(client, app, aziz, delivery)

    assert row["progress_block_code"] == "STOCK_NOT_ON_BOARD"
    assert row["progress_block_details"] == {
        "reason": "no_trip",
        "lines": [{"product_id": pump.id, "product_name": pump.name, "needed": 1, "on_board": 0}],
    }
    assert row["van_shortfall"] == [short(pump, 1, 0)]


def test_the_last_step_is_not_blocked_when_the_van_holds_the_pump(client, app, db, enqueued, aziz, pump, van):
    """The van holds one pump; another stop of the same crew, also under way, wants one too. The Delivered judges the
    van's holding (`book_block`), so it is not blocked, though the van's free units are short for it."""
    on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    held_stop(db, aziz, [(pump, 1)], DeliveryStatus.IN_TRANSIT)
    delivery = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.ARRIVED)

    row = card(client, app, aziz, delivery)

    assert (row["progress_block_code"], row["progress_block_details"]) == (None, None)
    assert row["van_shortfall"] == [short(pump, 1, 0)]


# --------------------------------------------------------------------------- #
# The dispatch row
# --------------------------------------------------------------------------- #


def test_the_dispatch_row_shows_the_same(client, app, db, enqueued, admin_claim_headers, aziz, pump, van, water):
    on_van(db, aziz, van, bottles=10)
    assigned = held_stop(db, aziz, [(water, 2), (pump, 1)])
    in_the_pool = pool_stop(db, [(pump, 1)])

    board = snapshot(client, admin_claim_headers)

    row = next(o for o in board["orders"] if o["delivery_id"] == assigned.id)
    (route,) = [r for r in board["routes"] if r["driver_id"] == aziz.id]
    (stop,) = [s for s in route["stops"] if s["delivery_id"] == assigned.id]
    assert row["van_shortfall"] == stop["van_shortfall"] == card(client, app, aziz, assigned)["van_shortfall"]
    assert row["van_shortfall"] == [short(pump, 1, 0)]
    # Nobody holds the pool stop yet: there is no van to be short.
    (pooled,) = [o for o in board["pool"] if o["delivery_id"] == in_the_pool.id]
    assert pooled["van_shortfall"] == []


# --------------------------------------------------------------------------- #
# The edit preview
# --------------------------------------------------------------------------- #


def test_the_edit_preview_warns_when_the_assigned_van_is_short(
    client, db, enqueued, admin_claim_headers, aziz, pump, van, water
):
    """One pump in the warehouse, so the addition is sellable; Aziz's van holds none: a warning, not a block."""
    assert receipt(client, admin_claim_headers, pump.id, 1).status_code == 201
    on_van(db, aziz, van, bottles=10)
    delivery = held_stop(db, aziz, [(water, 2)])

    warnings, blocking = preview_warnings(client, admin_claim_headers, delivery.order, [(water, 2), (pump, 1)])

    assert blocking == []
    # The warning names the product only (`<code>: <names>`, like every other reason); the figures are published
    # structured, below, so the admin's language words them.
    assert "van_short: Qo'l nasosi" in warnings


def test_the_edit_preview_and_apply_publish_the_shortfall_as_the_dispatch_row_does(
    client, db, enqueued, admin_claim_headers, aziz, pump, van, water
):
    """`van_shortfall` on the preview and on the apply is `VanStockService.van_shortfall` over the edited lines: the
    dispatch row's `[{product_id, product_name, needed, free}]`, which the Orders page words with the dispatch row's
    copy."""
    assert receipt(client, admin_claim_headers, pump.id, 1).status_code == 201
    on_van(db, aziz, van, bottles=10)
    delivery = held_stop(db, aziz, [(water, 2)])
    body = {
        "items": [{"product_id": p.id, "quantity": q} for p, q in [(water, 2), (pump, 1)]],
        "reason": "Customer asked",
    }

    preview = client.post(PREVIEW.format(delivery.order.id), json=body, headers=admin_claim_headers)
    assert preview.status_code == 200, preview.get_json()
    assert preview.get_json()["data"]["van_shortfall"] == [short(pump, 1, 0)]

    applied = client.post(APPLY.format(delivery.order.id), json=body, headers=admin_claim_headers)
    assert applied.status_code == 200, applied.get_json()
    data = applied.get_json()["data"]
    assert data["van_shortfall"] == [short(pump, 1, 0)]
    assert "van_short: Qo'l nasosi" in data["warnings"]
    # The same figures the dispatch board shows for the order now that the pump is on it.
    assert dispatch_row(client, admin_claim_headers, delivery)["van_shortfall"] == [short(pump, 1, 0)]


def test_the_edit_preview_does_not_warn_without_a_driver_or_with_the_unit_on_his_van(
    client, db, enqueued, admin_claim_headers, aziz, bobur, pump, van, labo, water
):
    put_on_van(db, labo, pump, 1)
    on_van(db, bobur, labo, bottles=10)
    unassigned = pool_stop(db, [(water, 2)])
    covered = held_stop(db, bobur, [(water, 2)])

    for delivery in (unassigned, covered):
        warnings, blocking = preview_warnings(client, admin_claim_headers, delivery.order, [(water, 2), (pump, 1)])
        assert blocking == []
        assert not [w for w in warnings if w.startswith("van_short")], warnings
        response = client.post(
            PREVIEW.format(delivery.order.id),
            json={
                "items": [{"product_id": p.id, "quantity": q} for p, q in [(water, 2), (pump, 1)]],
                "reason": "Customer asked",
            },
            headers=admin_claim_headers,
        )
        assert response.get_json()["data"]["van_shortfall"] == []


def test_the_auto_assign_log_names_the_van_shortfall(db, enqueued, monkeypatch, aziz, pump, van):
    """An accessory-only order nobody can carry: the warning says what the van lacks, never "None on the trip"."""
    on_van(db, aziz, van)
    delivery = pool_stop(db, [(pump, 1)])
    warnings = []
    monkeypatch.setattr(delivery_tasks.logger, "warning", lambda message, *args: warnings.append(message % args))

    auto_assign_delivery_task.run(delivery.id)

    assert warnings == [
        f"No driver can carry every line of delivery {delivery.id}: "
        f"{{{aziz.id}: {{'van_shortfall': [{short(pump, 1, 0)!r}]}}}}"
    ]


# --------------------------------------------------------------------------- #
# One read of the van per request, however many stops
# --------------------------------------------------------------------------- #

# The van's reads: its trip and crew (`vehicle_for`, `drivers_on`), its holding, and its crew's stops under way.
_VAN_READ_MARKERS = (
    "driver_bottle_session",
    "driver_session_memberships",
    "stock_holdings",
    "deliveries.delivery_person_id IN",
)


def _van_reads(db, call):
    """`call()`'s answer and how many van reads it ran."""
    reads = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        if any(marker in statement for marker in _VAN_READ_MARKERS):
            reads.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        answer = call()
    finally:
        event.remove(db.engine, "before_cursor_execute", record)
    return answer, len(reads)


def test_the_active_list_reads_the_van_once_however_many_accessory_stops(client, app, db, enqueued, aziz, pump, van):
    """Every row's `van_shortfall` and the Delivered step's `STOCK_NOT_ON_BOARD` come from one read of the driver's
    van per request. One pump on the van, promised to the stop On the way."""
    on_van(db, aziz, van)
    put_on_van(db, van, pump, 1)
    first = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.IN_TRANSIT)

    def items():
        response = client.get(ACTIVE, headers=driver_headers(app, aziz))
        assert response.status_code == 200, response.get_json()
        return {row["delivery_id"]: row for row in response.get_json()["data"]["items"]}

    one, one_stop_reads = _van_reads(db, items)

    second = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.ARRIVED)
    third = held_stop(db, aziz, [(pump, 2)])
    fourth = held_stop(db, aziz, [(pump, 1)], DeliveryStatus.ARRIVED)
    four, four_stop_reads = _van_reads(db, items)

    assert one[first.id]["van_shortfall"] == []
    assert [
        (four[d.id]["van_shortfall"], four[d.id]["progress_block_code"]) for d in (first, second, third, fourth)
    ] == [
        # Its own unit is left out; the other two Arrived stops promise 2 more than the van's 1.
        ([short(pump, 1, 0)], None),
        ([short(pump, 1, 0)], None),  # the van holds the 1 it needs: Delivered is not blocked
        ([short(pump, 2, 0)], None),
        ([short(pump, 1, 0)], None),
    ]
    assert four_stop_reads == one_stop_reads


def test_the_dispatch_snapshot_reads_each_van_once_however_many_accessory_stops(
    client, db, enqueued, admin_claim_headers, aziz, pump, van
):
    on_van(db, aziz, van)
    held_stop(db, aziz, [(pump, 1)])

    one, one_stop_reads = _van_reads(db, lambda: snapshot(client, admin_claim_headers))

    for _ in range(3):
        held_stop(db, aziz, [(pump, 1)])
    four, four_stop_reads = _van_reads(db, lambda: snapshot(client, admin_claim_headers))

    shortfalls = [o["van_shortfall"] for o in four["orders"]]
    stops = [s["van_shortfall"] for r in four["routes"] for s in r["stops"]]
    assert shortfalls == stops == [[short(pump, 1, 0)]] * 4
    assert len(one["orders"]) == 1
    assert four_stop_reads == one_stop_reads
