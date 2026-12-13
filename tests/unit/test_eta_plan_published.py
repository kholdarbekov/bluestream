"""The plan the engine keeps for staff, and the one rule that says what each driver's stop shows (owner decisions D13).

Each case writes a plan through the real writer (`published.save`, into a fake Redis) and reads it back through the
real reader (`load`, then `driver_times`), the way the dispatch snapshot and the staff bot's card do. The endpoints'
own tests (tests/integration/test_staff_planned_arrival_times.py) drive the engine; these pin the corners a built
scene reaches only with difficulty.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from business_app.services.eta_plan import published
from business_app.services.eta_plan.demand import Stop
from business_app.services.eta_plan.planner import PlannedStop
from business_app.services.eta_plan.supply import Car
from shared.enums import DeliveryStatus
from shared.redis_keyspace import RedisKeyspace, KEYSPACE_TIERS, RedisUsageTier
from tests.integration.eta_plan_builders import FakeRedis

NOW = datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc)  # 11:00 in Tashkent
TODAY = date(2026, 12, 13)
OWNER, MEMBER, OTHER = 7, 8, 9


@pytest.fixture(name="redis")
def redis_fixture(app, monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(published, "redis_client", fake)
    monkeypatch.setitem(app.config, "ETA_SHADOW_ENGINE_ENABLED", True)
    with app.app_context():
        yield fake


def _stop(delivery_id, holder):
    return Stop(
        delivery_id=delivery_id,
        order_id=delivery_id or 999,
        status=DeliveryStatus.ASSIGNED,
        driver_id=holder,
        point=(41.3, 69.2),
        plan_day=TODAY,
        customer_date=None,
        created_at=NOW,
        window_start=None,
        window_end=None,
        not_before=None,
        bottles=1,
        pool_rank=None,
        committed=False,
        route_index=None,
    )


def _planned(delivery_id, *, holder=OWNER, car=OWNER, day=TODAY, minutes=None, ahead=None, orphan=False):
    return PlannedStop(
        stop=_stop(delivery_id, holder),
        driver_id=car,
        plan_day=day,
        expected_at=NOW + timedelta(minutes=minutes) if minutes is not None else None,
        stops_ahead=ahead,
        day_started=True,
        reload_before=False,
        orphan=orphan,
    )


def _car(owner, members=()):
    return Car(
        driver_id=owner,
        member_ids=tuple(members),
        available=True,
        working=True,
        started=True,
        start_at=NOW,
        end_at=NOW + timedelta(hours=8),
        roster_end_at=None,
        start_is_load=False,
        origin=None,
        origin_at=NOW,
        leg_from_depot=True,
        bottles_on_board=30,
        full_load=30,
        reloaded_today=False,
    )


def _at(minutes):
    return (NOW + timedelta(minutes=minutes)).isoformat()


def _times(planned, driver, shown, cars=(_car(OWNER),), read_at=NOW + timedelta(minutes=1)):
    published.save(planned, cars, NOW, TODAY)
    return published.driver_times(published.load(), driver, shown, read_at)


def test_the_plan_is_kept_under_its_cache_key_for_the_configured_ttl(app, redis):
    published.save([_planned(1, minutes=10, ahead=0)], [_car(OWNER)], NOW, TODAY)
    assert redis.expiries[RedisKeyspace.eta_plan_snapshot()] == app.config["ETA_PLAN_SNAPSHOT_TTL_SECONDS"]
    assert KEYSPACE_TIERS["eta_plan_snapshot"] is RedisUsageTier.TIER_CACHE


def test_a_stop_without_a_delivery_row_is_left_out_and_a_failed_write_is_dropped(redis, monkeypatch):
    published.save([_planned(None, minutes=10, ahead=0), _planned(1, minutes=20, ahead=1)], [_car(OWNER)], NOW, TODAY)
    assert list(published.load()["stops"]) == ["1"]

    def broken(*_args, **_kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(redis, "set", broken)
    published.save([_planned(2, minutes=5, ahead=0)], [_car(OWNER)], NOW, TODAY)  # logged, not raised
    assert list(published.load()["stops"]) == ["1"]


def test_today_s_stops_in_the_engine_s_order_get_their_times_and_the_last_is_the_finish(redis):
    times = _times([_planned(1, minutes=10, ahead=0), _planned(2, minutes=25, ahead=1)], OWNER, [1, 2])
    assert times.arrivals == {1: (_at(10), "today"), 2: (_at(25), "today")}
    assert times.finish_at == _at(25)
    assert times.planned_at == NOW.isoformat()


def test_a_pool_stop_the_engine_puts_between_them_breaks_nothing(redis):
    # The engine expects the car to take an unassigned order between the driver's two stops: E counts it.
    pool = _planned(3, holder=None, minutes=18, ahead=1)
    times = _times([_planned(1, minutes=10, ahead=0), pool, _planned(2, minutes=30, ahead=2)], OWNER, [1, 2])
    assert times.arrivals == {1: (_at(10), "today"), 2: (_at(30), "today")}
    assert times.finish_at == _at(30)


def test_from_the_first_stop_out_of_the_engine_s_order_no_time_and_no_finish(redis):
    planned = [_planned(1, minutes=10, ahead=0), _planned(2, minutes=20, ahead=1), _planned(3, minutes=30, ahead=2)]
    times = _times(planned, OWNER, [1, 3, 2])  # an admin saved 3 before 2; the engine has not planned it yet
    assert times.arrivals == {1: (_at(10), "today")}
    assert times.finish_at is None


def test_rolled_stops_say_tomorrow_or_later_and_keep_the_today_finish(redis):
    planned = [
        _planned(1, minutes=10, ahead=0),
        _planned(2, day=TODAY + timedelta(days=1), minutes=600, ahead=0),
        _planned(3, day=TODAY + timedelta(days=2), minutes=1800, ahead=0),
    ]
    times = _times(planned, OWNER, [1, 2, 3])
    assert times.arrivals == {1: (_at(10), "today"), 2: (None, "tomorrow"), 3: (None, "later")}
    assert times.finish_at == _at(10)


def test_a_rolled_stop_on_another_car_s_later_day_still_says_tomorrow(redis):
    times = _times([_planned(1, car=OTHER, day=TODAY + timedelta(days=1), minutes=600, ahead=0)], OWNER, [1])
    assert times.arrivals == {1: (None, "tomorrow")}
    assert times.finish_at is None


def test_a_ride_along_member_shows_nothing_even_for_a_stop_rolled_onto_their_own_car(redis):
    planned = [
        _planned(1, holder=MEMBER, car=OWNER, minutes=10, ahead=0),
        _planned(2, holder=MEMBER, car=MEMBER, day=TODAY + timedelta(days=1), minutes=600, ahead=0),
    ]
    times = _times(planned, MEMBER, [1, 2], cars=(_car(OWNER, [MEMBER]),))
    assert times == published.NOTHING


def test_an_orphan_an_unconfirmed_stop_and_someone_else_s_stop_show_nothing(redis):
    planned = [
        _planned(1, car=None, day=None, orphan=True),
        _planned(2, car=None, day=None),
        _planned(3, holder=OTHER, car=OTHER, minutes=10, ahead=0),
    ]
    times = _times(planned, OWNER, [1, 2, 3])
    assert times.arrivals == {}
    assert (times.finish_at, times.planned_at) == (None, None)


def test_a_stop_that_left_the_list_since_the_run_bars_nothing(redis):
    planned = [_planned(1, minutes=10, ahead=0), _planned(2, minutes=20, ahead=1), _planned(3, minutes=30, ahead=2)]
    # The driver delivered stop 1 a moment ago; the engine has not run since.
    times = _times(planned, OWNER, [2, 3])
    assert times.arrivals == {2: (_at(20), "today"), 3: (_at(30), "today")}
    assert times.finish_at == _at(30)
    # Stop 3 was reassigned away: the finish is the arrival at the last stop still listed.
    times = _times(planned, OWNER, [1, 2])
    assert times.arrivals == {1: (_at(10), "today"), 2: (_at(20), "today")}
    assert times.finish_at == _at(20)


def test_from_a_stop_the_plan_does_not_have_for_the_driver_no_time_and_no_finish(redis):
    planned = [
        _planned(1, minutes=10, ahead=0),
        _planned(2, minutes=20, ahead=1),
        _planned(5, holder=OTHER, car=OTHER, minutes=15, ahead=0),
    ]
    # Stop 4 was just assigned (not in the plan yet), stop 5 just moved over from another driver.
    for newcomer in (4, 5):
        times = _times(planned, OWNER, [1, newcomer, 2])
        assert times.arrivals == {1: (_at(10), "today")}
        assert times.finish_at is None
        times = _times(planned, OWNER, [1, 2, newcomer])
        assert times.arrivals == {1: (_at(10), "today"), 2: (_at(20), "today")}
        assert times.finish_at is None  # the driver has one stop more than the plan's last


def test_an_unplaced_stop_of_the_driver_moves_no_time_of_today_s(redis):
    planned = [_planned(1, minutes=10, ahead=0), _planned(2, car=None, day=None), _planned(3, minutes=25, ahead=1)]
    times = _times(planned, OWNER, [1, 2, 3])
    assert times.arrivals == {1: (_at(10), "today"), 3: (_at(25), "today")}
    assert times.finish_at == _at(25)


def test_between_midnight_and_five_the_next_plan_day_is_today_on_the_calendar(redis):
    # 01:00 local on the 14th is still the 13th's plan day; the stops the engine moved on are due later today.
    small_hours = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)
    planned = [
        _planned(1, day=TODAY + timedelta(days=1), minutes=900, ahead=0),
        _planned(2, day=TODAY + timedelta(days=2), minutes=2300, ahead=0),
        _planned(3, day=TODAY + timedelta(days=3), minutes=3700, ahead=0),
    ]
    times = _times(planned, OWNER, [1, 2, 3], read_at=small_hours)
    assert times.arrivals == {2: (None, "tomorrow"), 3: (None, "later")}
    assert times.finish_at is None


def test_a_plan_made_before_five_is_not_read_once_the_new_plan_day_opens(redis):
    planned = [_planned(1, minutes=10, ahead=0)]
    at_five_past_five = datetime(2026, 12, 14, 0, 5, tzinfo=timezone.utc)  # 05:05 local on the 14th
    assert _times(planned, OWNER, [1], read_at=at_five_past_five) == published.NOTHING


def test_stop_fields_publish_both_keys_always(redis):
    times = _times([_planned(1, minutes=10, ahead=0)], OWNER, [1])
    assert times.stop_fields(1) == {"planned_arrival_at": _at(10), "planned_arrival_day": "today"}
    assert times.stop_fields(2) == {"planned_arrival_at": None, "planned_arrival_day": None}
    assert times.stop_fields(None) == {"planned_arrival_at": None, "planned_arrival_day": None}


def test_no_plan_unreadable_plan_or_the_kill_switch_off_reads_as_none(app, redis):
    assert published.load() is None
    redis.set(RedisKeyspace.eta_plan_snapshot(), "not json")
    assert published.load() is None
    published.save([_planned(1, minutes=10, ahead=0)], [_car(OWNER)], NOW, TODAY)
    app.config["ETA_SHADOW_ENGINE_ENABLED"] = False
    assert published.load() is None
    assert published.driver_times(None, OWNER, [1], NOW) == published.NOTHING
