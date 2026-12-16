"""Diversion (spec §7): when a new pool order arrives and a driver HAS a
committed stop, offer 'go here first' ONLY when new-first beats
committed-first by >= ROUTE_DIVERSION_MIN_GAIN_MINUTES on ONE matrix
snapshot. No committed stop -> no offer. The evaluator is also the single
fan-out point: broadcast excludes the diverted driver (fixes the §10
double-Accept bug). Accepting never reverts any status."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest

from business_app.models.delivery import Delivery, DeliveryPerson, DeliveryStatusHistory
from business_app.models.order import Order
from business_app.models.user import User, UserAddress
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.tasks.delivery_tasks import evaluate_pool_insertion_suggestions_task
from shared.enums import DeliveryStatus, OrderStatus, UserRole, UserType


def _make_driver(db, email, phone, telegram_id, lat=41.3000, lng=69.2500):
    user = User(
        email=email,
        phone=phone,
        password_hash="x",
        first_name="Div",
        last_name="Driver",
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        is_verified=True,
        telegram_id=telegram_id,
    )
    db.session.add(user)
    db.session.commit()
    person = DeliveryPerson(
        user_id=user.id,
        full_name="Div Driver",
        phone=phone,
        current_location_lat=lat,
        current_location_lng=lng,
        last_location_update=datetime.now(UTC),
        is_active=True,
        is_available=True,
        # 24h coverage so DeliveryPerson.is_working_now is True — the
        # evaluator filters candidates on it (same pattern as
        # tests/unit/test_route_optimization_tasks.py:75-87).
        working_hours_start="00:00",
        working_hours_end="23:59",
    )
    db.session.add(person)
    db.session.commit()
    return user


@pytest.fixture
def driver(db):
    return _make_driver(db, "div-driver@example.com", "+998900000131", "777000131")


@pytest.fixture
def customer(db):
    user = User(
        email="div-cust@example.com",
        phone="+998900000132",
        password_hash="x",
        first_name="C",
        last_name="",
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
    )
    db.session.add(user)
    db.session.commit()
    return user


def _make_delivery(db, customer_id, driver_id, order_no, lat, lng, status):
    addr = UserAddress(
        user_id=customer_id,
        title="Stop",
        full_address=f"Stop {order_no}",
        street_address=f"Stop {order_no}",
        latitude=lat,
        longitude=lng,
    )
    db.session.add(addr)
    db.session.flush()
    order = Order(
        user_id=customer_id,
        order_number=order_no,
        status=OrderStatus.CONFIRMED,
        subtotal=Decimal("10000"),
        total_amount=Decimal("10000"),
        delivery_address_id=addr.id,
        delivery_date=datetime.now(UTC) + timedelta(hours=2),
    )
    db.session.add(order)
    db.session.flush()
    delivery = Delivery(
        order_id=order.id,
        delivery_person_id=driver_id,
        status=status,
        scheduled_date=datetime.now(UTC),
        scheduled_time_slot="09:00-12:00",
    )
    db.session.add(delivery)
    db.session.commit()
    return delivery


def _commit_to(db, delivery):
    db.session.add(
        DeliveryStatusHistory(
            delivery_id=delivery.id,
            old_status=DeliveryStatus.PICKED_UP,
            new_status=DeliveryStatus.IN_TRANSIT,
            changed_by=delivery.delivery_person_id,
            changed_at=datetime.now(UTC),
        )
    )
    db.session.commit()


def _haversine_matrix(self, points, traffic=True, use_cache=True):
    from business_app.utils.helpers import calculate_distance

    matrix = {}
    for i, pi in enumerate(points):
        for j, pj in enumerate(points):
            km = 0.0 if i == j else calculate_distance(pi[0], pi[1], pj[0], pj[1])
            matrix[(i, j)] = {"distance_km": km, "duration_minutes": km * 2.4}
    return matrix, "haversine"


@pytest.fixture(autouse=True)
def _matrix(monkeypatch):
    monkeypatch.setattr(
        "business_app.services.maps_service.MapsService.get_distance_matrix",
        _haversine_matrix,
    )


@pytest.mark.unit
@pytest.mark.delivery
class TestComputeDiversionGain:
    def test_none_without_committed_stop(self, app, db, driver, customer):
        _make_delivery(db, customer.id, driver.id, "ORD-DV-1", 41.30, 69.33, DeliveryStatus.ASSIGNED)
        pool = _make_delivery(db, customer.id, None, "POOL-DV-1", 41.3005, 69.2505, DeliveryStatus.SCHEDULED)
        with app.app_context():
            assert RouteOptimizationService().compute_diversion_gain(driver.id, pool.id) is None

    def test_gain_when_new_stop_is_next_door_and_committed_is_far(
        self, app, db, driver, customer
    ):
        """Committed stop ~6.7 km east; new order ~50 m from the driver.
        committed-first ≈ 2*6.7km worth of minutes; new-first ≈ one leg.
        Gain is large and positive."""
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-2", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-2", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        assert gain is not None
        assert gain["gain_minutes"] > 8.0
        assert gain["committed_delivery_id"] == committed.id
        assert gain["committed_order_number"] == "ORD-DV-2"

    def test_no_gain_when_new_stop_is_on_the_way_past_committed(
        self, app, db, driver, customer
    ):
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-3", 41.300, 69.290, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-3", 41.300, 69.330, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        assert gain is not None
        assert gain["gain_minutes"] <= 0.0

    def test_gain_unaffected_by_route_service_time(self, app, db, driver, customer, monkeypatch):
        """`compute_diversion_gain` compares committed-first vs new-first on
        the SAME set of nodes (§7 threshold is measured in minutes) — it must
        stay on `_sum_path_minutes` (travel-only), never `_sum_route_metrics`
        (route-UX plan 2026-08-11 Task 5 SSOT). Even if it did fold service
        time in, a flat per-stop constant would apply to both candidate
        orders equally (same stop count) and cancel out of the subtraction —
        this test pins that outcome directly against two different
        ROUTE_SERVICE_TIME_MINUTES values rather than trusting the algebra."""
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-5", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-5", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            monkeypatch.setitem(app.config, "ROUTE_SERVICE_TIME_MINUTES", 4.0)
            gain_a = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
            monkeypatch.setitem(app.config, "ROUTE_SERVICE_TIME_MINUTES", 50.0)
            gain_b = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        assert gain_a is not None and gain_b is not None
        assert gain_a["gain_minutes"] == pytest.approx(gain_b["gain_minutes"])


@pytest.mark.unit
@pytest.mark.delivery
class TestDiversionTask:
    def test_offer_sent_and_broadcast_excludes_diverted_driver(
        self, app, db, driver, customer
    ):
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-4", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-4", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True
            ) as hook, patch(
                "business_app.tasks.staff_tasks.notify_staff_new_order.delay"
            ) as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        assert result["suggested"] is True
        offers = [c.args[1] for c in hook.call_args_list
                  if c.args[0] == "/internal/pool-insertion-suggestion"]
        assert len(offers) == 1
        p = offers[0]
        assert p["driver_id"] == driver.id
        assert p["gain_minutes"] > 8.0
        assert p["committed_order_number"] == "ORD-DV-4"
        assert p["delivery_id"] == pool.id
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=driver.id)

    def test_below_threshold_no_offer_full_broadcast(self, app, db, driver, customer):
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-5", 41.300, 69.290, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-5", 41.300, 69.330, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True
            ) as hook, patch(
                "business_app.tasks.staff_tasks.notify_staff_new_order.delay"
            ) as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        assert result["suggested"] is False
        assert [c for c in hook.call_args_list
                if c.args[0] == "/internal/pool-insertion-suggestion"] == []
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=None)

    def test_driver_without_committed_stop_gets_no_offer(self, app, db, driver, customer):
        _make_delivery(db, customer.id, driver.id, "ORD-DV-6", 41.300, 69.330, DeliveryStatus.ASSIGNED)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-6", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True
            ), patch(
                "business_app.tasks.staff_tasks.notify_staff_new_order.delay"
            ) as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        assert result["suggested"] is False
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=None)

    @pytest.mark.parametrize("taken_off_driving", ["deactivated", "role removed"])
    def test_a_person_taken_off_driving_gets_no_offer(self, app, db, driver, customer, taken_off_driving):
        """The same best-fit driver as in the first test, so only who may drive (the rule the broadcast reads,
        `BottleTrackingService.active_drivers_query`) can stop the offer."""
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-9", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-9", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        if taken_off_driving == "deactivated":
            DeliveryPerson.query.filter_by(user_id=driver.id).one().is_active = False
        else:
            driver.role = UserRole.CUSTOMER
            driver.staff_roles = []
        db.session.commit()
        with app.app_context():
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True
            ) as hook, patch(
                "business_app.tasks.staff_tasks.notify_staff_new_order.delay"
            ) as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        assert result["suggested"] is False
        assert hook.call_args_list == []
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=None)

    def test_accepting_the_diversion_never_reverts_the_committed_status(
        self, app, db, driver, customer
    ):
        """Accept = the normal accept flow; the committed delivery keeps its
        IN_TRANSIT status (there is no IN_TRANSIT->ASSIGNED edge, and none is
        needed — starting the new stop later re-commits by recency)."""
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-7", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-7", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        from business_app.services.staff_service import StaffService

        with app.app_context():
            with patch(
                "business_app.tasks.delivery_tasks.optimize_driver_route_task.delay"
            ), patch("business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True):
                StaffService.accept_order(pool.id, driver.id)
            # Flask-SQLAlchemy 3.1.1 scopes db.session to the app context: a
            # fresh `with app.app_context()` gets a fresh session, so `committed`/
            # `pool` (loaded under the outer `db` fixture's context) are not
            # persistent in THIS session and `.refresh()` on them would raise.
            # Re-fetch by id instead of mutating the pre-context objects.
            committed_after = Delivery.query.get(committed.id)
            assert committed_after.status == DeliveryStatus.IN_TRANSIT
            pool_after = Delivery.query.get(pool.id)
            assert pool_after.delivery_person_id == driver.id

    def test_failed_targeted_push_does_not_exclude_driver_from_broadcast(
        self, app, db, driver, customer
    ):
        """Review fix 1: `_send_staff_bot_webhook` never raises -- it returns
        False on a non-2xx status, a connection error, or a missing
        WEBHOOK_SECRET (e.g. the staff bot rate-limits or 500s the
        /internal/pool-insertion-suggestion endpoint). If the targeted offer
        fails to actually reach the driver, they must NOT be excluded from
        the broadcast -- otherwise the single best-fit driver silently gets
        nothing at all, which contradicts 'diversion failures degrade to a
        full broadcast, never to silence.'"""
        committed = _make_delivery(
            db, customer.id, driver.id, "ORD-DV-8", 41.300, 69.330, DeliveryStatus.IN_TRANSIT
        )
        _commit_to(db, committed)
        pool = _make_delivery(
            db, customer.id, None, "POOL-DV-8", 41.3004, 69.2504, DeliveryStatus.SCHEDULED
        )
        with app.app_context():
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=False
            ) as hook, patch(
                "business_app.tasks.staff_tasks.notify_staff_new_order.delay"
            ) as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        # A gain was found -- the best-fit driver was identified...
        assert result["suggested"] is True
        offers = [c.args[1] for c in hook.call_args_list
                  if c.args[0] == "/internal/pool-insertion-suggestion"]
        assert len(offers) == 1
        # ...but the push failed (bot returned non-2xx), so the driver must
        # NOT be excluded -- they still need the full broadcast.
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=None)


# ---------------------------------------------------------------------------
# The gain against brute force (route audit B10, owner decision D12)
# ---------------------------------------------------------------------------


def _leg(p, q):
    """Minutes from p to q: haversine at 2.4 min/km, with a direction factor so p->q and q->p differ."""
    from business_app.utils.helpers import calculate_distance

    if p == q:
        return 0.0
    factor = 1.0 + ((int(round(p[0] * 1e4)) * 31 + int(round(q[1] * 1e4)) * 17) % 7) / 10
    return calculate_distance(p[0], p[1], q[0], q[1]) * 2.4 * factor


def _asymmetric_matrix(self, points, traffic=True, use_cache=True):
    matrix = {(i, j): {"distance_km": _leg(a, b) / 2.4, "duration_minutes": _leg(a, b)}
              for i, a in enumerate(points) for j, b in enumerate(points)}
    return matrix, "haversine"


def _drive(points):
    return sum(_leg(points[k], points[k + 1]) for k in range(len(points) - 1))


def _cheapest_route(origin, head, rest, fixed=None):
    """Brute force: the cheapest sequence head, then every point of `rest`, driven from `origin`, with `fixed`
    {point: slot} (slots count from the head's, 0). Returns (minutes, sequence)."""
    import itertools

    fixed = fixed or {}
    best = None
    for perm in itertools.permutations(rest):
        sequence = (head,) + perm
        if any(sequence[slot] != point for point, slot in fixed.items()):
            continue
        cost = _drive((origin,) + sequence)
        if best is None or cost < best[0]:
            best = (cost, sequence)
    return best


def _cheapest(origin, head, rest, fixed=None):
    return _cheapest_route(origin, head, rest, fixed)[0]


DRIVER_AT = (41.3000, 69.2500)  # `_make_driver`'s position
COMMITTED_AT = (41.312, 69.300)
TAIL_AT = [(41.290, 69.260), (41.325, 69.275), (41.305, 69.320), (41.285, 69.295), (41.318, 69.240)]
NEW_AT = (41.296, 69.282)


def _committed_route(db, customer, driver):
    committed = _make_delivery(db, customer.id, driver.id, "ORD-BF-C", *COMMITTED_AT, DeliveryStatus.IN_TRANSIT)
    _commit_to(db, committed)
    tail = [
        _make_delivery(db, customer.id, driver.id, f"ORD-BF-{k}", lat, lng, DeliveryStatus.ASSIGNED)
        for k, (lat, lng) in enumerate(TAIL_AT)
    ]
    pool = _make_delivery(db, customer.id, None, "POOL-BF", *NEW_AT, DeliveryStatus.SCHEDULED)
    return committed, tail, pool


def _lock(db, driver, order, pins, *, manual_override=True):
    from business_app.models.delivery import DeliveryRoute

    db.session.add(
        DeliveryRoute(
            name="r",
            delivery_person_id=driver.id,
            start_location_lat=DRIVER_AT[0],
            start_location_lng=DRIVER_AT[1],
            route_date=datetime.now(UTC),
            optimized_order=[d.id for d in order],
            manual_override=manual_override,
            pinned_stops={str(d.id): slot for d, slot in pins.items()},
        )
    )
    db.session.commit()


def _with_cheapest(order, point):
    """`order` (head first) with `point` at its cheapest slot after the head."""
    return min(
        (order[:slot] + [point] + order[slot:] for slot in range(1, len(order) + 1)),
        key=lambda sequence: _drive(sequence),
    )


@pytest.mark.unit
@pytest.mark.delivery
class TestDiversionGainIsExact:
    @pytest.fixture(autouse=True)
    def _asymmetric(self, monkeypatch):
        monkeypatch.setattr(
            "business_app.services.maps_service.MapsService.get_distance_matrix", _asymmetric_matrix
        )

    def test_unlocked_route_each_option_is_the_cheapest_drive_through_its_head(self, app, db, driver, customer):
        """B10: the stops after the head used to be sequenced from the driver's position, not from the head."""
        committed, tail, pool = _committed_route(db, customer, driver)
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        rest = tuple(TAIL_AT)
        committed_first = _cheapest(DRIVER_AT, COMMITTED_AT, rest + (NEW_AT,))
        new_first = _cheapest(DRIVER_AT, NEW_AT, rest + (COMMITTED_AT,))
        assert gain["gain_minutes"] == pytest.approx(committed_first - new_first, abs=1e-6)
        assert gain["committed_delivery_id"] == committed.id

    def test_unlocked_route_committed_first_is_the_order_the_accept_replan_keeps(self, app, db, driver, customer):
        """D7. The route he has, with the new stop at its cheapest slot, is only 1.3 min longer than a fresh solve,
        so the Accept's re-plan keeps it: that, not the fresh solve, is "committed first". The re-plan itself is
        run afterwards to prove the offer modelled what the driver is really given."""
        committed, tail, pool = _committed_route(db, customer, driver)
        published = [committed] + [tail[k] for k in (2, 3, 0, 1, 4)]
        _lock(db, driver, published, {}, manual_override=False)
        point = {committed.id: COMMITTED_AT, pool.id: NEW_AT, **{d.id: TAIL_AT[k] for k, d in enumerate(tail)}}
        kept = _with_cheapest([point[d.id] for d in published], NEW_AT)
        fresh_cost, fresh = _cheapest_route(COMMITTED_AT, COMMITTED_AT, tuple(TAIL_AT) + (NEW_AT,))
        assert list(fresh) != kept and 0 < _drive(kept) - fresh_cost < 4  # the case D7 decides
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        new_first = _cheapest(DRIVER_AT, NEW_AT, tuple(TAIL_AT) + (COMMITTED_AT,))
        assert gain["gain_minutes"] == pytest.approx(_drive([DRIVER_AT] + kept) - new_first, abs=1e-6)

        joined = Delivery.query.get(pool.id)
        joined.delivery_person_id = driver.id
        joined.status = DeliveryStatus.ASSIGNED
        db.session.commit()
        with app.app_context():
            route = RouteOptimizationService().optimize_for_driver(driver.id, trigger="accept")
            published_after = list(route.optimized_order)
        assert [point[did] for did in published_after] == kept

    def test_locked_route_with_pins_costs_the_route_the_driver_will_be_given(self, app, db, driver, customer):
        """D12. After the Accept the locked route is re-solved around the admin's pin with the committed stop first;
        when the driver then sets off to the new stop it moves to the front of THAT route (D3), nothing re-solved
        (review of batch 5: re-solving 'new first' afresh promised savings the driver never got)."""
        committed, tail, pool = _committed_route(db, customer, driver)
        _lock(db, driver, [committed, tail[0], tail[3], tail[1], tail[2], tail[4]], {tail[3]: 2})
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        cost, sequence = _cheapest_route(DRIVER_AT, COMMITTED_AT, tuple(TAIL_AT) + (NEW_AT,), {TAIL_AT[3]: 2})
        hoisted = _drive([DRIVER_AT, NEW_AT] + [point for point in sequence if point != NEW_AT])
        assert gain["gain_minutes"] == pytest.approx(cost - hoisted, abs=1e-6)

    def test_an_admin_slot_zero_pin_on_the_committed_stop_means_no_saving(self, app, db, driver, customer):
        """The admin pinned the committed stop first: the new stop can never lead that route (D3), so the offer
        has nothing to gain."""
        committed, tail, pool = _committed_route(db, customer, driver)
        _lock(db, driver, [committed] + tail, {committed: 0})
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        assert gain["gain_minutes"] == pytest.approx(0.0)

    def test_a_departed_stops_pin_is_not_read(self, app, db, driver, customer):
        """The admin pinned a stop that has since been delivered to slot 0: its pin went with it (`admin_pins`), so
        the route is still anchored on the stop the driver is driving to and the offer is made."""
        committed, tail, pool = _committed_route(db, customer, driver)
        gone = _make_delivery(db, customer.id, driver.id, "ORD-BF-GONE", 41.33, 69.31, DeliveryStatus.DELIVERED)
        _lock(db, driver, [gone, committed] + tail, {gone: 0})
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        assert gain is not None
        point = {committed.id: COMMITTED_AT, **{d.id: TAIL_AT[k] for k, d in enumerate(tail)}}
        order = [COMMITTED_AT] + [point[d.id] for d in tail]
        committed_first = min(
            _drive([DRIVER_AT] + order[:slot] + [NEW_AT] + order[slot:]) for slot in range(1, len(order) + 1)
        )
        assert gain["gain_minutes"] == pytest.approx(committed_first - _drive([DRIVER_AT, NEW_AT] + order), abs=1e-6)

    def test_locked_route_without_pins_keeps_the_admin_order(self, app, db, driver, customer):
        """D12 with D5: the admin's order stands; the new stop goes in at its cheapest slot after the committed
        stop, or in front of the whole order."""
        committed, tail, pool = _committed_route(db, customer, driver)
        admin_order = [tail[2], committed, tail[0], tail[4], tail[1], tail[3]]
        _lock(db, driver, admin_order, {})
        with app.app_context():
            gain = RouteOptimizationService().compute_diversion_gain(driver.id, pool.id)
        point = {committed.id: COMMITTED_AT, **{d.id: TAIL_AT[k] for k, d in enumerate(tail)}}
        hoisted = [COMMITTED_AT] + [point[d.id] for d in admin_order if d.id != committed.id]
        committed_first = min(
            _drive([DRIVER_AT] + hoisted[:slot] + [NEW_AT] + hoisted[slot:]) for slot in range(1, len(hoisted) + 1)
        )
        new_first = _drive([DRIVER_AT, NEW_AT] + hoisted)
        assert gain["gain_minutes"] == pytest.approx(committed_first - new_first, abs=1e-6)

    def test_admin_pin_on_another_stop_first_means_no_offer(self, app, db, driver, customer):
        """The committed stop does not lead a route whose admin pinned another stop first (B9), so there is no
        'go here before your current stop' to offer, and the task falls back to the broadcast."""
        committed, tail, pool = _committed_route(db, customer, driver)
        _lock(db, driver, [tail[0], committed] + tail[1:], {tail[0]: 0})
        with app.app_context():
            assert RouteOptimizationService().compute_diversion_gain(driver.id, pool.id) is None
            with patch(
                "business_app.utils.bot_webhook._send_staff_bot_webhook", return_value=True
            ) as hook, patch("business_app.tasks.staff_tasks.notify_staff_new_order.delay") as broadcast:
                result = evaluate_pool_insertion_suggestions_task.run(pool.id)
        assert result["suggested"] is False
        assert not [c for c in hook.call_args_list if c.args[0] == "/internal/pool-insertion-suggestion"]
        broadcast.assert_called_once_with(pool.order_id, exclude_driver_user_id=None)
