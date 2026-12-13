"""Where a driver's route starts is where the customer ETA's car stands (route-engine audit 2026-12-12, D2).

Before, the optimiser had its own start rule: a fresh position, else today's last delivered door from ANY actor's row,
else the start of the driver's newest route row of ANY day (labelled 'depot'), else the warehouse. That third tier
carried one GPS fix forward for weeks (dev driver 32 started 61 daily routes from a 2026-10-05 fix), and the ETA plan
(`eta_plan/supply.py`, R4) never agreed with any of it. Now both read one rule, `supply.leg_start_for_driver`, and the
route row stores its `source`.

The parity cases are the ETA supply suite's own origin cases (`test_eta_plan_supply.TestOrigins`), on its builders and
its clock: whatever the plan says a car's origin is, the route starts there too.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest

from business_app.models.delivery import DeliveryRoute
from business_app.services.eta_plan.supply import (
    START_DEPOT_DEPARTURE,
    START_DOOR_UNKNOWN,
    START_FRESH_POSITION,
    START_LAST_DOOR,
    START_LAST_KNOWN_POSITION,
    START_WAREHOUSE,
    leg_start_for_driver,
)
from business_app.services.route_optimization_service import RouteOptimizationService
from business_app.utils.helpers import get_warehouse_coordinates
from business_app.utils.timezone_utils import ensure_utc
from shared.enums import DeliveryStatus
from tests.integration.eta_plan_builders import (
    close_session,
    join_session,
    locate,
    make_driver,
    open_session,
    order_at_km,
    point_at_km,
    tap,
)
from tests.unit.test_eta_plan_supply import NOW, TODAY, local, supply

pytestmark = pytest.mark.unit


def _delivered(db, driver, km, picked_up, delivered, *, by=None, point="door"):
    order = order_at_km(db, km, created_at=local("08:00"), driver=driver)
    tap(db, order.delivery, DeliveryStatus.PICKED_UP, local(picked_up))
    kwargs = {}
    if by is not None:
        kwargs["by"] = by
    if point is None:
        kwargs["point"] = None
    tap(db, order.delivery, DeliveryStatus.DELIVERED, local(delivered), **kwargs)
    return order.delivery


# --------------------------------------------------------------------------- #
# Parity: the route starts where the plan's car stands
# --------------------------------------------------------------------------- #


def _fresh_ping_after_a_stop(db):
    driver = make_driver(db)
    open_session(db, driver, local("09:00"))
    _delivered(db, driver, 2.0, "09:30", "10:00")
    locate(db, driver, point_at_km(3.0), local("10:45"))
    return driver, NOW, START_FRESH_POSITION


def _a_ping_too_old_leaves_the_door(db):
    driver = make_driver(db)
    open_session(db, driver, local("09:00"))
    _delivered(db, driver, 2.0, "09:30", "10:00")
    locate(db, driver, point_at_km(3.0), local("10:20"))  # 40 minutes old at 11:00
    return driver, NOW, START_LAST_DOOR


def _a_reload_starts_at_the_depot(db):
    driver = make_driver(db)
    morning = open_session(db, driver, local("09:00"))
    _delivered(db, driver, 2.0, "09:30", "11:00")
    _delivered(db, driver, 2.0, "13:30", "14:30")
    close_session(db, morning, local("14:55"))
    open_session(db, driver, local("15:00"))
    return driver, local("15:05"), START_DEPOT_DEPARTURE


def _a_load_hours_before_the_first_pickup(db):
    driver = make_driver(db)
    open_session(db, driver, local("08:00"))
    order = order_at_km(db, 2.0, created_at=local("07:30"), driver=driver)
    tap(db, order.delivery, DeliveryStatus.PICKED_UP, local("11:00"))
    return driver, local("11:05"), START_DEPOT_DEPARTURE


def _not_loaded_today_ignores_a_shared_location(db):
    driver = make_driver(db)
    open_session(db, driver, local("15:00", TODAY - timedelta(days=1)))
    locate(db, driver, point_at_km(6.0), local("10:50"))
    return driver, NOW, START_WAREHOUSE


def _loaded_then_drove_off(db):
    driver = make_driver(db)
    open_session(db, driver, local("10:00"))
    locate(db, driver, point_at_km(6.0), local("10:05"))
    return driver, local("10:20"), START_FRESH_POSITION


def _the_loads_own_depot_stamp(db):
    driver = make_driver(db)
    open_session(db, driver, local("10:00"))
    locate(db, driver, get_warehouse_coordinates(), local("10:00") + timedelta(milliseconds=3))
    return driver, NOW, START_WAREHOUSE


def _an_admins_delivered_row_is_not_the_drivers_door(db, admin_user):
    """An admin marking a stop delivered (the driver forgot to tap) says nothing about where the car is."""
    driver = make_driver(db)
    open_session(db, driver, local("09:00"))
    _delivered(db, driver, 2.0, "09:30", "10:00")
    _delivered(db, driver, 5.0, "09:35", "10:30", by=admin_user)
    return driver, NOW, START_LAST_DOOR


def _a_co_drivers_fresh_ping_moves_the_whole_car(db):
    owner = make_driver(db)
    session = open_session(db, owner, local("09:00"))
    rider = make_driver(db)
    join_session(db, rider, session, local("09:05"))
    _delivered(db, owner, 2.0, "09:30", "10:00")
    locate(db, rider, point_at_km(4.0), local("10:50"))
    return owner, NOW, START_FRESH_POSITION


PARITY_CASES = [
    _fresh_ping_after_a_stop,
    _a_ping_too_old_leaves_the_door,
    _a_reload_starts_at_the_depot,
    _a_load_hours_before_the_first_pickup,
    _not_loaded_today_ignores_a_shared_location,
    _loaded_then_drove_off,
    _the_loads_own_depot_stamp,
    _a_co_drivers_fresh_ping_moves_the_whole_car,
]


@pytest.mark.parametrize("case", PARITY_CASES, ids=lambda case: case.__name__.strip("_"))
def test_the_route_starts_where_the_plans_car_stands(db, case):
    driver, now, source = case(db)

    leg = leg_start_for_driver(driver.id, now)
    car = supply(now=now)[driver.id]

    assert car.origin is not None
    assert (leg.point, leg.source) == (car.origin, source)


def test_an_admins_delivered_row_is_not_the_drivers_door(db, admin_user):
    driver, now, source = _an_admins_delivered_row_is_not_the_drivers_door(db, admin_user)

    leg = leg_start_for_driver(driver.id, now)

    assert (leg.point, leg.source) == (point_at_km(2.0), source)
    assert leg.point == supply(now=now)[driver.id].origin


def test_a_ride_along_drivers_route_starts_where_the_car_is(db):
    """A co-driver's own stops ride in the owner's car: their route starts from the same point."""
    owner = make_driver(db)
    session = open_session(db, owner, local("09:00"))
    rider = make_driver(db)
    join_session(db, rider, session, local("09:05"))
    _delivered(db, owner, 2.0, "09:30", "10:00")
    locate(db, owner, point_at_km(4.0), local("10:50"))

    assert leg_start_for_driver(rider.id, NOW).point == supply()[owner.id].origin == point_at_km(4.0)


# --------------------------------------------------------------------------- #
# What only a route needs
# --------------------------------------------------------------------------- #


def test_after_a_doorless_stop_the_route_starts_at_the_newest_known_position(db):
    """The plan prices a leg from an unknown door as an unknown leg (origin None). A route needs a point: the car's
    newest position on record today, here the door of the stop before."""
    driver = make_driver(db)
    open_session(db, driver, local("09:00"))
    _delivered(db, driver, 2.0, "09:20", "10:00")
    locate(db, driver, point_at_km(2.0), local("10:00"))  # the door tap stamps the driver there
    _delivered(db, driver, 3.0, "09:25", "10:40", point=None)

    now = local("10:41")
    leg = leg_start_for_driver(driver.id, now)

    assert supply(now=now)[driver.id].origin is None
    assert (leg.point, leg.source) == (point_at_km(2.0), START_LAST_KNOWN_POSITION)


def test_after_a_doorless_stop_with_no_position_today_the_depot_stands_in(db):
    """The car is on the road, so the label says the door is unknown, not "not on the road yet" (START_WAREHOUSE)."""
    driver = make_driver(db)
    open_session(db, driver, local("09:00"))
    _delivered(db, driver, 3.0, "09:25", "10:40", point=None)
    locate(db, driver, point_at_km(9.0), local("18:00", TODAY - timedelta(days=1)))  # yesterday's: never today's

    leg = leg_start_for_driver(driver.id, local("10:41"))

    assert (leg.point, leg.source) == (get_warehouse_coordinates(), START_DOOR_UNKNOWN)


def test_an_old_route_rows_start_is_never_a_start(db):
    """The deleted 'depot' tier: the start of the driver's newest route row of any day, today's own included."""
    driver = make_driver(db)
    stale = point_at_km(9.0)
    for day_back in (1, 0):
        db.session.add(
            DeliveryRoute(
                name="old",
                delivery_person_id=driver.id,
                start_location_lat=stale[0],
                start_location_lng=stale[1],
                route_date=ensure_utc(local("09:00", TODAY - timedelta(days=day_back))),
                optimized_order=[],
            )
        )
    db.session.commit()

    leg = leg_start_for_driver(driver.id, NOW)

    assert (leg.point, leg.source) == (get_warehouse_coordinates(), START_WAREHOUSE)


# --------------------------------------------------------------------------- #
# The optimiser reads it, and the bot's next-stop ETA keeps the live position
# --------------------------------------------------------------------------- #


def test_the_optimiser_starts_from_the_shared_rule(db):
    driver = make_driver(db)
    with patch(
        "business_app.services.eta_plan.supply.leg_start_for_driver",
        wraps=leg_start_for_driver,
    ) as shared:
        point, source = RouteOptimizationService()._resolve_start_point(driver.id)

    shared.assert_called_once()
    assert shared.call_args.args[0] == driver.id
    assert (point, source) == (get_warehouse_coordinates(), START_WAREHOUSE)
