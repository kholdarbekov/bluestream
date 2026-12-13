"""The engine's per-stop times and finish reach staff, labelled by the one rule (owner decisions D13, 2026-12-13).

Driven end to end: the engine runs for real (`EtaEngine().recompute`, the kill switch on) over a scene built from the
same builders the engine's own tests use, then the two reads that show it: the driver's card in the staff bot
(`GET /api/v1/staff/delivery/active`) and the admin dispatch board (`GET /api/v1/admin/dispatch/snapshot`). The world
is moved to 11:00 yesterday (`rebase_clock`), so no test depends on the time of day; no route row is stored for the
board's day, so both surfaces list a driver's stops by delivery id, as they do before the optimiser has run.

Faked, as external I/O only: Redis (`eta_redis`: the suite's lanes share the real DBs; the engine writes the plan
there and the two reads find it there), Celery publishing, and the clock the reads compare the plan's day with
(`read_clock`: a minute after the run, in the moved world).
"""

import json
from datetime import timedelta

import pytest

from business_app.services.eta_plan import published
from business_app.services.eta_plan.engine import EtaEngine
from business_app.utils.local_windows import work_day_of
from shared.enums import DeliveryStatus
from shared.redis_keyspace import RedisKeyspace
from tests.integration._prepayment_payout_helpers import driver_headers
from tests.integration.eta_plan_builders import (  # noqa: F401 -- the fixtures
    eleven_yesterday,
    engine_on_fixture,
    eta_redis_fixture,
    join_session,
    make_driver,
    open_session,
    order_at_km,
    rebase_clock_fixture,
    recompute_requests_fixture,
    store_route,
    tap,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("engine_on", "recompute_requests")]

CARD = "/api/v1/staff/delivery/active"
SNAPSHOT = "/api/v1/admin/dispatch/snapshot"


def _ok(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["data"]


def _card(app, driver):
    data = _ok(app.test_client().get(CARD, headers=driver_headers(app, driver)))
    return data["items"], data["route_summary"]


def _board_route(app, headers, driver):
    [route] = [r for r in _ok(app.test_client().get(SNAPSHOT, headers=headers))["routes"] if r["driver_id"] == driver.id]
    return route


def _kept_plan(eta_redis):
    return json.loads(eta_redis.get(RedisKeyspace.eta_plan_snapshot()))


def _shown(rows):
    return [(row["delivery_id"], row["planned_arrival_at"], row["planned_arrival_day"]) for row in rows]


def _held(db, driver, km, now, minutes_ago):
    """A stop `km` north of the depot, placed and accepted by `driver` `minutes_ago` before `now`."""
    order = order_at_km(db, km, created_at=now - timedelta(minutes=minutes_ago), driver=driver)
    tap(db, order.delivery, DeliveryStatus.ASSIGNED, now - timedelta(minutes=minutes_ago - 1))
    return order.delivery


@pytest.fixture(name="read_clock")
def read_clock_fixture(monkeypatch):
    """`read_clock(at)`: the two reads run at `at`, the world's clock, not the real one."""

    def read_clock(at):
        monkeypatch.setattr(published, "get_utc_now", lambda: at)

    return read_clock


@pytest.fixture(name="now")
def now_fixture(rebase_clock, read_clock):
    now = eleven_yesterday()
    read_clock(now + timedelta(minutes=1))
    return now


def test_the_card_and_the_board_show_each_stop_s_expected_arrival_and_the_finish(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now
):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    near, far = _held(db, driver, 1.5, now, 20), _held(db, driver, 3.0, now, 15)
    rebase_clock(now)

    EtaEngine().recompute(now)

    plan = _kept_plan(eta_redis)
    assert plan["plan_today"] == work_day_of(now).isoformat()
    near_at, far_at = plan["stops"][str(near.id)]["at"], plan["stops"][str(far.id)]["at"]
    assert near_at < far_at
    expected = [(near.id, near_at, "today"), (far.id, far_at, "today")]

    items, summary = _card(app, driver)
    assert _shown(items) == expected
    # The finish is the engine's arrival at the last stop, not the road measurement's duration.
    assert summary["finish_eta"] == far_at

    board = _board_route(app, admin_claim_headers, driver)
    assert _shown(board["stops"]) == expected
    assert board["planned_finish_at"] == far_at
    assert board["planned_at"] == plan["computed_at"]


def test_a_ride_along_member_s_stops_show_nothing_and_the_owner_s_finish_is_their_own(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now
):
    owner, member = make_driver(db), make_driver(db)
    session = open_session(db, owner, now - timedelta(minutes=40))
    join_session(db, member, session, now - timedelta(minutes=35))
    owned = _held(db, owner, 1.5, now, 20)
    carried = _held(db, member, 2.5, now, 15)
    rebase_clock(now)

    EtaEngine().recompute(now)

    plan = _kept_plan(eta_redis)
    # The engine does plan the member's stop, on the owner's car: the car's times are the owner's to show.
    assert plan["stops"][str(carried.id)]["car"] == owner.id
    assert plan["members"] == [member.id]

    items, summary = _card(app, member)
    assert _shown(items) == [(carried.id, None, None)]
    assert summary["finish_eta"] is None
    board = _board_route(app, admin_claim_headers, member)
    assert _shown(board["stops"]) == [(carried.id, None, None)]
    assert (board["planned_finish_at"], board["planned_at"]) == (None, None)

    items, summary = _card(app, owner)
    owned_at = plan["stops"][str(owned.id)]["at"]
    assert _shown(items) == [(owned.id, owned_at, "today")]
    assert summary["finish_eta"] == owned_at


def test_stops_the_plan_moves_to_tomorrow_say_so_without_a_time(
    app, db, eta_redis, admin_claim_headers, rebase_clock, read_clock
):
    # 19:30: the driver's day ends at 20:00 (the fleet's typical end; no roster), so only the near stop fits today.
    now = eleven_yesterday() + timedelta(hours=8, minutes=30)
    read_clock(now + timedelta(minutes=1))
    driver = make_driver(db, roster=(None, None))
    open_session(db, driver, now - timedelta(minutes=30))
    near, mid, far = (_held(db, driver, km, now, 20) for km in (1.5, 6.0, 12.0))
    rebase_clock(now)

    EtaEngine().recompute(now)

    plan = _kept_plan(eta_redis)
    today = work_day_of(now)
    assert plan["stops"][str(near.id)]["day"] == today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    assert {plan["stops"][str(d.id)]["day"] for d in (mid, far)} == {tomorrow}
    near_at = plan["stops"][str(near.id)]["at"]
    expected = [(near.id, near_at, "today"), (mid.id, None, "tomorrow"), (far.id, None, "tomorrow")]

    items, summary = _card(app, driver)
    assert _shown(items) == expected
    # The finish is today's: the last stop the engine plans for the driver today.
    assert summary["finish_eta"] == near_at
    board = _board_route(app, admin_claim_headers, driver)
    assert _shown(board["stops"]) == expected
    assert board["planned_finish_at"] == near_at
    assert board["planned_at"] == plan["computed_at"]


def test_a_delivered_stop_leaves_the_times_of_the_rest_and_the_finish_until_the_next_run(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now
):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    near, far = _held(db, driver, 1.5, now, 20), _held(db, driver, 3.0, now, 15)
    rebase_clock(now)
    EtaEngine().recompute(now)
    far_at = _kept_plan(eta_redis)["stops"][str(far.id)]["at"]

    tap(db, near, DeliveryStatus.DELIVERED, now + timedelta(seconds=30))  # no engine run since

    items, summary = _card(app, driver)
    assert _shown(items) == [(far.id, far_at, "today")]
    assert summary["finish_eta"] == far_at
    board = _board_route(app, admin_claim_headers, driver)
    assert _shown(board["stops"]) == [(far.id, far_at, "today")]
    assert board["planned_finish_at"] == far_at


def test_a_plan_from_before_five_shows_nothing_once_the_new_plan_day_opens(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now, read_clock
):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    stop = _held(db, driver, 1.5, now, 20)
    rebase_clock(now)
    EtaEngine().recompute(now)

    read_clock(now + timedelta(hours=18, minutes=5))  # 05:05 the next morning, before the next run
    items, summary = _card(app, driver)
    assert _shown(items) == [(stop.id, None, None)]
    assert summary["finish_eta"] is None


def test_no_time_is_shown_beside_stops_listed_in_another_order_than_the_engine_s(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now
):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    near, far = _held(db, driver, 1.5, now, 20), _held(db, driver, 3.0, now, 15)
    # The driver's stored route for the plan day goes to the far stop first; the card and the board list the stops by
    # id (no route row for the board's day), so the near one first.
    store_route(db, driver, [far.id, near.id], now - timedelta(minutes=5))
    rebase_clock(now)

    EtaEngine().recompute(now)

    plan = _kept_plan(eta_redis)
    assert plan["stops"][str(far.id)]["ahead"] < plan["stops"][str(near.id)]["ahead"]
    items, summary = _card(app, driver)
    assert _shown(items) == [(near.id, None, None), (far.id, None, None)]
    assert summary["finish_eta"] is None
    board = _board_route(app, admin_claim_headers, driver)
    assert _shown(board["stops"]) == [(near.id, None, None), (far.id, None, None)]
    assert (board["planned_finish_at"], board["planned_at"]) == (None, None)


def test_nothing_is_shown_without_a_kept_plan_or_with_the_engine_switched_off(
    app, db, eta_redis, admin_claim_headers, rebase_clock, now, monkeypatch
):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    stop = _held(db, driver, 1.5, now, 20)
    rebase_clock(now)

    items, summary = _card(app, driver)  # no run yet: nothing kept
    assert _shown(items) == [(stop.id, None, None)]
    assert summary["finish_eta"] is None

    EtaEngine().recompute(now)
    assert _shown(_card(app, driver)[0])[0][2] == "today"

    monkeypatch.setitem(app.config, "ETA_SHADOW_ENGINE_ENABLED", False)
    items, summary = _card(app, driver)
    assert _shown(items) == [(stop.id, None, None)]
    assert summary["finish_eta"] is None
    board = _board_route(app, admin_claim_headers, driver)
    assert _shown(board["stops"]) == [(stop.id, None, None)]
    assert board["planned_finish_at"] is None


def test_another_day_s_board_shows_no_planned_time(app, db, eta_redis, admin_claim_headers, rebase_clock, now):
    driver = make_driver(db)
    open_session(db, driver, now - timedelta(minutes=30))
    stop = _held(db, driver, 1.5, now, 20)
    store_route(db, driver, [stop.id], now - timedelta(minutes=5))
    rebase_clock(now)
    EtaEngine().recompute(now)

    day = (now + timedelta(hours=5)).date().isoformat()  # the local date of `now`: yesterday, not the board's today
    routes = _ok(app.test_client().get(SNAPSHOT, query_string={"date": day}, headers=admin_claim_headers))["routes"]
    [route] = [r for r in routes if r["driver_id"] == driver.id]
    assert _shown(route["stops"]) == [(stop.id, None, None)]
    assert (route["planned_finish_at"], route["planned_at"]) == (None, None)
