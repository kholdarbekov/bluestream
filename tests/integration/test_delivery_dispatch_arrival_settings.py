"""The dispatch, automatic-arrival, driver-note and customer-link settings on the admin Settings page reach the code
that uses them (spec 2026-12-13, group `delivery`), and the delivery zone (TASHKENT_POLYGON) is the only coverage rule
an order meets when its delivery is created: there is no delivery-range setting (owner decision 2026-12-14).

Each case saves through `PATCH /api/v1/admin/settings` with an admin token, the way the page does, then drives the real
consumer: the driver's location share (`POST /api/v1/staff/delivery/me/location`), the public delivery-zones list, the
delivery an admin's Confirm gives an order (`PUT /api/v1/admin/orders/<id>/status`), the driver's shared-place answer
route, the admin's link suggestions, the stale-pool
sweep, the auto-assign task, the scheduled-order release time, and the staff bot's location-reminder cool-down (the bot
reads the rows through `shared.settings.bot_sync`, as it does in production). A deploy with no saved rows keeps today's
values.

Mocked, as external I/O only: the Celery publishes (auto-assign, the route re-plan, the customer message) and
`Task.retry`.
"""

from datetime import datetime, time, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import current_app

from business_app.models.delivery import Delivery, DeliveryPerson
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.tasks.delivery_monitoring_tasks import reenqueue_stale_pool_deliveries
from business_app.tasks.delivery_tasks import auto_assign_delivery_task
from business_app.utils.geo_validation import ORDER_ADDRESS_OUTSIDE_ZONE_CODE, order_address_outside_zone_message
from shared import business_config
from shared.constants import is_within_tashkent
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod
from shared.settings import REGISTRY, get_setting
from staff_bot.utils import location_nudge
from tests.integration.test_auto_arrival_from_driver_location import _share, _status, _stop, publishes  # noqa: F401
from tests.integration.test_delivery_zone_and_place_settings import _bot_reads_the_rows, _refused, _reset, _saved
from tests.integration.test_shared_place_alerts import published, slack  # noqa: F401 - fixtures
from tests.integration.test_scheduled_order_release_e2e import TZ as TASHKENT
from tests.integration.test_scheduled_order_release_e2e import (  # noqa: F401  (fixture)
    _admin_headers,
    _confirm_scheduled_order,
    _hold,
    _local_today,
    driver_on_shift,
)
from tests.integration.test_shared_place_staff_api import ANSWER, _case, _put, _reload
from tests.unit.test_auto_assign_delivery_task import _pool_order, _Retry, _RetrySpy
from tests.unit.test_place_group_suggestions import LAT, LNG, _address, _customer
from tests.unit.test_reenqueue_stale_pool_deliveries import AUTO_ASSIGN, _pool_delivery

pytestmark = pytest.mark.integration

ZONES = "/api/v1/delivery/zones"
LINK_SUGGESTIONS = "/api/v1/admin/users/{}/link-suggestions"

# Today's value of each new key with no saved row: the config class's, business_config's, or the old code literal.
TODAY = {
    "DEFAULT_DISPATCH_OPEN_TIME": lambda app: business_config.DEFAULT_DISPATCH_OPEN_TIME,
    "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": lambda app: 300,  # was apply_async(countdown=300)
    "AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES": lambda app: 15,  # was self.retry(countdown=900)
    "STALE_POOL_REENQUEUE_MINUTES": lambda app: 10,  # was STALE_POOL_REENQUEUE_MINUTES_DEFAULT
    "DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS": lambda app: 2,  # was location_nudge.MAX_BACKOFF_EXPONENT
    "AUTO_ARRIVAL_RADIUS_METERS": lambda app: business_config.AUTO_ARRIVAL_RADIUS_METERS,
    "AUTO_ARRIVAL_MAX_ACCURACY_METERS": lambda app: business_config.AUTO_ARRIVAL_MAX_ACCURACY_METERS,
    "SHARED_PLACE_DRIVER_NOTE_MAX_CHARS": lambda app: 500,
    "CUSTOMER_LINK_SUGGESTION_RADIUS_KM": lambda app: business_config.CUSTOMER_LINK_SUGGESTION_RADIUS_KM,
    "CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF": lambda app: business_config.CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF,
}


def _client(app):
    return app.test_client(use_cookies=False)


# --------------------------------------------------------------------------- #
# No saved rows
# --------------------------------------------------------------------------- #


def test_with_no_saved_rows_every_setting_keeps_today_s_value(app, db, admin_claim_headers):
    response = _client(app).get("/api/v1/admin/settings", headers=admin_claim_headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    rows = {row["key"]: row for row in response.get_json()["data"]["settings"]}

    for key, today in TODAY.items():
        assert REGISTRY[key].group == "delivery", key
        assert REGISTRY[key].apply == "live", key
        assert get_setting(key) == today(app), key
        row, value = rows[key], today(app)
        assert (row["default_value"], row["effective_value"], row["override_value"]) == (value, value, None), key
    # The backend readers of the config-served keys see the same value.
    for key in ("DEFAULT_DISPATCH_OPEN_TIME", "CUSTOMER_LINK_SUGGESTION_RADIUS_KM"):
        assert current_app.config[key] == TODAY[key](app), key
    # The removed delivery range is neither a setting nor a config value any more.
    assert "DELIVERY_RADIUS_KM" not in REGISTRY and "DELIVERY_RADIUS_KM" not in rows
    assert "DELIVERY_RADIUS_KM" not in current_app.config


def test_out_of_range_values_are_refused(app, db, admin_claim_headers):
    errors = _refused(
        app,
        admin_claim_headers,
        {
            "DEFAULT_DISPATCH_OPEN_TIME": "25:00",
            "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": 10,
            "AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES": 0,
            "DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS": 9,
            "SHARED_PLACE_DRIVER_NOTE_MAX_CHARS": 5,
        },
    )
    assert set(errors) == {
        "DEFAULT_DISPATCH_OPEN_TIME",
        "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS",
        "AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES",
        "DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS",
        "SHARED_PLACE_DRIVER_NOTE_MAX_CHARS",
    }


# --------------------------------------------------------------------------- #
# Automatic arrival: the driver's location share
# --------------------------------------------------------------------------- #


def test_the_saved_arrival_radius_decides_which_share_arrives_a_stop(
    app, client, db, admin_claim_headers, driver_auth_headers, driver_with_location, publishes  # noqa: F811
):
    delivery_id = _stop(db, driver_with_location, 150)  # outside today's 100 m

    _saved(app, admin_claim_headers, {"AUTO_ARRIVAL_RADIUS_METERS": 200})
    assert _share(client, driver_auth_headers).status_code == 200

    assert _status(db, delivery_id) == DeliveryStatus.ARRIVED
    publishes.assert_called_once()


def test_the_saved_accuracy_limit_refuses_a_rough_share(
    app, client, db, admin_claim_headers, driver_auth_headers, driver_with_location, publishes  # noqa: F811
):
    delivery_id = _stop(db, driver_with_location, 50)  # in range; 60 m accuracy passes today's 100 m

    _saved(app, admin_claim_headers, {"AUTO_ARRIVAL_MAX_ACCURACY_METERS": 30})
    assert _share(client, driver_auth_headers, accuracy=60.0).status_code == 200
    assert _status(db, delivery_id) == DeliveryStatus.IN_TRANSIT

    _reset(app, admin_claim_headers, ["AUTO_ARRIVAL_MAX_ACCURACY_METERS"])
    assert _share(client, driver_auth_headers, accuracy=60.0).status_code == 200
    assert _status(db, delivery_id) == DeliveryStatus.ARRIVED


# --------------------------------------------------------------------------- #
# The delivery zone alone decides coverage: the public zones list and the delivery an admin's Confirm gives an order
# --------------------------------------------------------------------------- #

# Inside the shipped zone, near its southern edge (about 1 km from it on every side), and about 27 km from the fixed
# city-centre point: beyond the 20 km the removed DELIVERY_RADIUS_KM template carried.
FAR_INSIDE_THE_ZONE = (41.0645, 69.1601)
# Samarkand: far outside the zone.
OUTSIDE_THE_ZONE = (39.65, 66.96)


def _pending_cash_order(db, user_id, address_id):
    order = Order(
        user_id=user_id,
        status=OrderStatus.PENDING,
        payment_method=PaymentMethod.CASH,
        total_amount=50000,
        order_source="admin",
        delivery_address_id=address_id,
    )
    db.session.add(order)
    db.session.commit()
    return order.id


def _admin_confirms(app, admin_user, order_id):
    """The admin's Confirm on the Orders page: the request and body Orders.js sends."""
    return _client(app).put(
        f"/api/v1/admin/orders/{order_id}/status",
        headers=_admin_headers(app, admin_user),
        json={"status": "confirmed", "notes": "Confirmed by admin"},
    )


@pytest.fixture
def driver_offers(monkeypatch):
    """The Celery publishes a new pool row makes (external I/O), recorded against each task's signature."""
    from business_app.tasks import delivery_tasks
    from tests.unit.test_delivery_service_business_rules import _task_spy

    return (
        _task_spy(monkeypatch, delivery_tasks.auto_assign_delivery_task, "apply_async"),
        _task_spy(monkeypatch, delivery_tasks.evaluate_pool_insertion_suggestions_task, "delay"),
    )


def test_the_zones_list_carries_the_flat_fee_and_no_delivery_range(app, db):
    response = _client(app).get(ZONES)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.get_json() == {"coverage_info": {"base_delivery_fee": current_app.config["DEFAULT_DELIVERY_FEE"]}}


def test_an_order_far_out_inside_the_zone_reaches_the_drivers(app, db, admin_user, sample_user, driver_offers):
    assert is_within_tashkent(*FAR_INSIDE_THE_ZONE)
    address = UserAddress(
        user_id=sample_user.id,
        title="Home",
        full_address="Sergeli, Tashkent",
        street_address="Sergeli street 1",
        latitude=FAR_INSIDE_THE_ZONE[0],
        longitude=FAR_INSIDE_THE_ZONE[1],
        is_default=True,
    )
    db.session.add(address)
    db.session.commit()
    order_id = _pending_cash_order(db, sample_user.id, address.id)

    response = _admin_confirms(app, admin_user, order_id)

    assert response.status_code == 200, response.get_data(as_text=True)
    delivery = Delivery.query.filter_by(order_id=order_id).one()
    assert delivery.status == DeliveryStatus.SCHEDULED
    # The distance is still stored (a pool row's ETA reads it); it no longer decides anything.
    assert 25 < delivery.distance_km < 29
    auto_assign, _evaluate = driver_offers
    assert [call[0] for call in auto_assign] == [(delivery.id,)]


def test_an_address_saved_outside_the_zone_gets_no_delivery(app, db, admin_user, sample_user, driver_offers):
    # A row saved before the zone guard existed (or outside a zone made smaller since): a core insert, which the ORM's
    # zone listener never sees.
    assert not is_within_tashkent(*OUTSIDE_THE_ZONE)
    address_id = db.session.execute(
        UserAddress.__table__.insert().values(
            user_id=sample_user.id,
            full_address="Samarkand",
            latitude=OUTSIDE_THE_ZONE[0],
            longitude=OUTSIDE_THE_ZONE[1],
        )
    ).inserted_primary_key[0]
    db.session.commit()
    order_id = _pending_cash_order(db, sample_user.id, address_id)

    response = _admin_confirms(app, admin_user, order_id)

    # The admin route answers a refused confirm with its 400 envelope: the order zone refusal's own words in `errors`
    # and its code. The confirm itself refuses (`OrderZoneService.assert_confirmable`), before create_delivery.
    assert response.status_code == 400, response.get_data(as_text=True)
    body = response.get_json()
    assert body["errors"] == [order_address_outside_zone_message()]
    assert body["data"]["error_code"] == ORDER_ADDRESS_OUTSIDE_ZONE_CODE
    assert db.session.get(Order, order_id).status == OrderStatus.PENDING
    assert Delivery.query.filter_by(order_id=order_id).count() == 0
    auto_assign, evaluate = driver_offers
    assert (auto_assign, evaluate) == ([], [])


# --------------------------------------------------------------------------- #
# The driver's note on a shared-place case: the route and the staff bot
# --------------------------------------------------------------------------- #


def test_the_saved_note_cap_is_what_the_route_and_the_bot_allow(
    app, db, admin_claim_headers, published, monkeypatch  # noqa: F811
):
    case, drv, _ = _case(db)
    _saved(app, admin_claim_headers, {"SHARED_PLACE_DRIVER_NOTE_MAX_CHARS": 40})

    too_long = _put(ANSWER.format(case.id), drv, {"answer": "none", "note": "x" * 41})
    assert too_long.status_code == 400
    assert too_long.get_json()["error_code"] == "SHARED_PLACE_ANSWER_INVALID"
    assert _reload(db, case).driver_answer is None

    fits = _put(ANSWER.format(case.id), drv, {"answer": "none", "note": "x" * 40})
    assert fits.status_code == 200, fits.get_json()

    # The staff bot refuses before sending from the same row.
    _bot_reads_the_rows(monkeypatch)
    assert get_setting("SHARED_PLACE_DRIVER_NOTE_MAX_CHARS") == 40


def test_with_no_saved_row_a_600_character_note_is_still_refused(app, db, published):  # noqa: F811
    case, drv, _ = _case(db)

    response = _put(ANSWER.format(case.id), drv, {"answer": "none", "note": "x" * 501})

    assert response.status_code == 400
    assert "1-500 characters" in response.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# Customer-link suggestions (admin customer page)
# --------------------------------------------------------------------------- #


def test_the_saved_link_radius_decides_who_is_suggested(app, db, admin_claim_headers):
    target = _customer(db, "link-a@example.com", "+998900000101")
    near = _customer(db, "link-b@example.com", "+998900000102")
    _address(db, target, LAT, LNG)
    _address(db, near, LAT + 0.0003, LNG)  # ~33 m: inside today's 50 m

    def suggested():
        response = _client(app).get(LINK_SUGGESTIONS.format(target.id), headers=admin_claim_headers)
        assert response.status_code == 200, response.get_data(as_text=True)
        return {row["user_id"] for row in response.get_json()["data"]["suggestions"]}

    assert near.id in suggested()
    _saved(app, admin_claim_headers, {"CUSTOMER_LINK_SUGGESTION_RADIUS_KM": 0.02})
    assert near.id not in suggested()


def test_the_saved_building_cutoff_dampens_a_shared_point(app, db, admin_claim_headers):
    target = _customer(db, "bld-t@example.com", "+998900000201")
    _address(db, target, LAT, LNG)
    others = []
    for i in range(4):
        other = _customer(db, f"bld-{i}@example.com", f"+99890000021{i}")
        _address(db, other, LAT, LNG)
        others.append(other)

    def scores():
        response = _client(app).get(LINK_SUGGESTIONS.format(target.id), headers=admin_claim_headers)
        return {row["user_id"]: row["score"] for row in response.get_json()["data"]["suggestions"]}

    # 5 customers at the point: more than today's cutoff (4) dampens it; a cutoff of 5 does not.
    assert all(score < 1.0 for score in scores().values())
    _saved(app, admin_claim_headers, {"CUSTOMER_LINK_SHARED_GEO_DAMPEN_CUTOFF": 5})
    assert all(scores()[other.id] == 1.0 for other in others)


# --------------------------------------------------------------------------- #
# The pool: the stale sweep and the auto-assign retry
# --------------------------------------------------------------------------- #


def test_the_saved_stale_age_decides_what_the_sweep_re_offers(app, db, admin_claim_headers):
    delivery_id = _pool_delivery(db, age_minutes=30)

    _saved(app, admin_claim_headers, {"STALE_POOL_REENQUEUE_MINUTES": 60})
    with patch(AUTO_ASSIGN) as auto:
        assert delivery_id not in reenqueue_stale_pool_deliveries.run()["delivery_ids"]
    auto.delay.assert_not_called()

    _reset(app, admin_claim_headers, ["STALE_POOL_REENQUEUE_MINUTES"])
    with patch(AUTO_ASSIGN) as auto:
        assert delivery_id in reenqueue_stale_pool_deliveries.run()["delivery_ids"]
    auto.delay.assert_any_call(delivery_id)


def _first_try_and_sweep():
    return get_setting("AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS"), get_setting("STALE_POOL_REENQUEUE_MINUTES")


def test_a_first_try_at_or_after_the_pool_sweep_is_refused_on_either_key(app, db, admin_claim_headers):
    """The sweep re-offers a driverless pool row older than STALE_POOL_REENQUEUE_MINUTES, so a first automatic
    assignment at or after that age would never get its head start: refused whichever of the two is saved."""
    longer = _refused(app, admin_claim_headers, {"AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": 600})  # today's sweep: 10 min
    assert "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS" in longer

    shorter = _refused(app, admin_claim_headers, {"STALE_POOL_REENQUEUE_MINUTES": 5})  # today's first try: 300 s
    assert "AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS" in shorter
    assert _first_try_and_sweep() == (300, 10)

    # Saved together in one change, a pair in the right order is accepted.
    _saved(app, admin_claim_headers, {"AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": 1200, "STALE_POOL_REENQUEUE_MINUTES": 30})
    assert _first_try_and_sweep() == (1200, 30)
    _reset(app, admin_claim_headers, ["AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS", "STALE_POOL_REENQUEUE_MINUTES"])


def test_the_saved_retry_delay_is_the_no_driver_countdown(
    app, db, admin_claim_headers, monkeypatch, sample_user, sample_product
):
    spy = _RetrySpy()
    monkeypatch.setattr(auto_assign_delivery_task, "retry", spy)
    # Nobody on the roster: no active driver at all.
    DeliveryPerson.query.update({"is_active": False})
    db.session.commit()
    delivery = _pool_order(db, sample_user, sample_product, quantity=2)

    with pytest.raises(_Retry):
        auto_assign_delivery_task.run(delivery.id)
    _saved(app, admin_claim_headers, {"AUTO_ASSIGN_NO_DRIVER_RETRY_MINUTES": 5})
    with pytest.raises(_Retry):
        auto_assign_delivery_task.run(delivery.id)

    assert spy.calls == [{"exc": None, "countdown": 900}, {"exc": None, "countdown": 300}]


def test_the_saved_first_try_delay_is_the_auto_assign_countdown(
    app, client, db, admin_user, admin_claim_headers, driver_on_shift, monkeypatch  # noqa: F811
):
    """A pool row reaches automatic assignment after the saved head start, on both roads in: the admin's Confirm of a
    held order (PUT /admin/orders/<id>/status, the body Orders.js sends) and the morning release sweep."""
    from business_app.tasks import delivery_tasks
    from business_app.tasks.order_tasks import release_due_scheduled_orders
    from tests.unit.test_delivery_service_business_rules import _task_spy

    auto_assign = _task_spy(monkeypatch, delivery_tasks.auto_assign_delivery_task, "apply_async")
    _task_spy(monkeypatch, delivery_tasks.evaluate_pool_insertion_suggestions_task, "delay")
    today = _local_today()
    after_open = datetime.combine(today, time(8, 30), tzinfo=TASHKENT).astimezone(timezone.utc)

    # The admin confirms a held order: its row joins the pool.
    _saved(app, admin_claim_headers, {"AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS": 90})
    held_order = _confirm_scheduled_order(app, driver_on_shift, today)
    with app.app_context():
        Order.query.get(held_order).status = OrderStatus.PENDING
        db.session.commit()
    held = _hold(app, held_order)
    with patch("business_app.services.order_schedule_service.get_utc_now", return_value=after_open):
        response = client.put(
            f"/api/v1/admin/orders/{held_order}/status",
            headers=_admin_headers(app, admin_user),
            json={"status": "confirmed", "notes": "Confirmed by admin"},
        )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert auto_assign == [((held,), {}, {"countdown": 90})]

    # Reset: the release sweep's row waits today's 5 minutes again.
    _reset(app, admin_claim_headers, ["AUTO_ASSIGN_FIRST_TRY_DELAY_SECONDS"])
    auto_assign.clear()
    booked = _confirm_scheduled_order(app, driver_on_shift, today, time(12, 0), time(18, 0))
    with app.app_context(), patch(
        "business_app.services.order_schedule_service.get_utc_now", return_value=after_open
    ):
        assert release_due_scheduled_orders()["released"] == 1
        released = Delivery.query.filter_by(order_id=booked).one().id
    assert auto_assign == [((released,), {}, {"countdown": 300})]


# --------------------------------------------------------------------------- #
# Scheduled orders with no driver rostered
# --------------------------------------------------------------------------- #


def test_the_saved_open_time_is_the_release_time_with_no_roster(app, db, admin_claim_headers):
    DeliveryPerson.query.update({"is_active": False})
    db.session.commit()

    with app.app_context():  # a fresh context: the earliest start is cached on `g`
        assert OrderScheduleService.earliest_shift_start().strftime("%H:%M") == "09:00"
    _saved(app, admin_claim_headers, {"DEFAULT_DISPATCH_OPEN_TIME": "07:30"})
    with app.app_context():
        assert OrderScheduleService.earliest_shift_start().strftime("%H:%M") == "07:30"


# --------------------------------------------------------------------------- #
# The staff bot's location-reminder cool-down
# --------------------------------------------------------------------------- #


def test_the_saved_doubling_cap_reaches_the_staff_bot_cool_down(app, db, admin_claim_headers, monkeypatch):
    now = datetime.now(timezone.utc)
    # Three reminders ignored in a row, the last 30 min ago, at a 20-minute interval.
    state = {"last_nudge_at": (now - timedelta(minutes=30)).isoformat(), "interval": 1200, "ignored": 3}

    _bot_reads_the_rows(monkeypatch)
    assert location_nudge._cooling_down(state, now) is True  # 2 doublings: 80 min

    _saved(app, admin_claim_headers, {"DRIVER_LOCATION_NUDGE_MAX_DOUBLINGS": 0})
    _bot_reads_the_rows(monkeypatch)
    assert location_nudge._cooling_down(state, now) is False  # no doubling: 20 min
