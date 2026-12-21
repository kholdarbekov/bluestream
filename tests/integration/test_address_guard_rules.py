"""The duplicate-address guard's rules (spec 2026-11-18 §6.1, §6.3, §6.5): the pair predicate, the candidates, the
pin-changed test, the four pin rules, their batched answer, and the 409.

Addresses are inserted through the ORM and orders seeded the way production leaves them (`_seed`). Every point is
a real offset around one base pin (`address_guard_geometry`), and every radius is read from `app.config`, so these
tests never restate a rule: they ask the real predicate and the real pin rules.
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from business_app import db
from business_app.models.bottle import BottleBalance
from business_app.models.order import Order, OrderStatusHistory
from business_app.models.user import UserAddress
from business_app.services import address_guard_service as guard
from business_app.services.address_guard_service import (
    as_point,
    assert_not_duplicate,
    assert_pin_movable,
    is_placed_pin,
    is_possible_duplicate_pair,
    pin_changed,
    pin_move_refusal,
    pin_move_refusals,
    possible_duplicates,
    take_confirm_flag,
    take_point_source,
    within_duplicate_reach,
)
from business_app.services.address_pin_service import AddressPinService
from business_app.services.customer_link_service import CustomerLinkService
from business_app.services.order_service import OrderService
from business_app.utils.exceptions import ConflictError, ValidationError
from business_app.utils.logging_config import SecuritySensitiveFilter
from scripts.seed_backend_translations import BACKEND_TRANSLATIONS
from shared.constants import TASHKENT_COORDINATES, TASHKENT_DISTRICTS
from shared.enums import DeliveryStatus as S
from shared.enums import OrderStatus
from tests.integration.address_guard_geometry import BASE, at
from tests.integration.reorder_reminder_builders import captured_logs, make_customer
from tests.integration.sales_pay_builders import make_outlet
from tests.integration.test_admin_order_reschedule import _seed, rostered_driver  # noqa: F401  fixture
from tests.unit._scope_money_helpers import make_place_group

pytestmark = pytest.mark.integration

GUARD_LOGGER = logging.getLogger(assert_not_duplicate.__module__)
CITY_CENTRE = (TASHKENT_COORDINATES["latitude"], TASHKENT_COORDINATES["longitude"])
CHILANZAR = TASHKENT_DISTRICTS["chilanzar"]["center"]
YUNUSABAD = TASHKENT_DISTRICTS["yunusabad"]["center"]
NO_POINT = (None, None)
UNBOUND_KIND = {"commercial_kind": "personal", "business_name": None}


def _saved(user, point, **columns) -> UserAddress:
    """One saved address of `user` at `point` ((lat, lng), or None for no pin), inserted as the write paths do."""
    latitude, longitude = point if point is not None else NO_POINT
    address = UserAddress(
        user_id=user.id,
        full_address="Chilonzor 12-kv, 5-uy",
        city="Tashkent",
        latitude=latitude,
        longitude=longitude,
        **columns,
    )
    db.session.add(address)
    db.session.commit()
    return address


def _held_by_an_outlet(address, user):
    outlet = make_outlet(db, onboarded_by=None, created_at=datetime.now(UTC), user=user)
    outlet.address_id = address.id
    db.session.commit()


@pytest.fixture
def world(app, db, sample_user, second_sample_user, admin_user, rostered_driver, local_noon):  # noqa: F811
    """The customer, a coworker, an admin, the rostered driver, local today and the move cap, for the pin-rule
    set-ups."""
    return SimpleNamespace(
        me=sample_user,
        other=second_sample_user,
        admin=admin_user,
        driver=rostered_driver,
        today=local_noon.date(),
        cap=app.config["ADDRESS_MOVE_MAX_M"],
    )


# ---------------------------------------------------------------------------
# The pair predicate and the candidates
# ---------------------------------------------------------------------------


def test_a_pair_inside_the_configured_radius_is_a_duplicate_and_one_outside_is_not(app):
    radius = app.config["ADDRESS_DUPLICATE_RADIUS_M"]
    base = as_point(*BASE)

    assert is_possible_duplicate_pair(base, as_point(*at(radius - 2))) is True
    assert is_possible_duplicate_pair(base, as_point(*at(east_m=radius - 2))) is True
    assert is_possible_duplicate_pair(base, as_point(*at(radius + 2))) is False


@pytest.mark.parametrize(
    "north_m,east_m",
    [(1, 0), (0, 1), (-1, 0), (0, -1), (0.7, 0.7), (-0.7, -0.7)],
    ids=["north", "east", "south", "west", "north-east", "south-west"],
)
def test_the_reach_pre_filter_never_drops_a_pair_the_rule_accepts(app, north_m, east_m):
    """`within_duplicate_reach` is the cheap box the suggestions read asks before the rule: every pair the rule
    accepts, out to the configured radius in any direction, is inside it; a pair far beyond the radius is not."""
    radius = app.config["ADDRESS_DUPLICATE_RADIUS_M"]
    base = as_point(*BASE)
    edge = as_point(*at(north_m * (radius - 2), east_m * (radius - 2)))

    assert is_possible_duplicate_pair(base, edge) is True
    assert within_duplicate_reach(base, edge) is True
    assert within_duplicate_reach(base, as_point(*at(north_m * radius * 3, east_m * radius * 3))) is False


def test_known_different_apartments_and_fallback_points_are_never_pairs(app):
    near = at(5)

    assert is_possible_duplicate_pair(as_point(*BASE, "5"), as_point(*near, "7")) is False
    assert is_possible_duplicate_pair(as_point(*BASE, " 5a "), as_point(*near, "5A")) is True
    assert is_possible_duplicate_pair(as_point(*BASE, "5"), as_point(*near)) is True  # one unknown apartment asks
    assert is_possible_duplicate_pair(as_point(*CHILANZAR), as_point(*CHILANZAR)) is False
    assert is_possible_duplicate_pair(as_point(*CITY_CENTRE), as_point(*at(5, origin=CITY_CENTRE))) is False


def test_candidates_are_the_customers_own_nearest_three(db, sample_user, second_sample_user):
    thirty, five, ten, twenty = (
        _saved(sample_user, point) for point in (at(30), at(east_m=5), at(-10), at(east_m=-20))
    )
    _saved(second_sample_user, at(1))

    found = possible_duplicates(sample_user.id, *BASE)

    assert [d for _, d in found] == [5, 10, 20]
    assert [a.id for a, _ in found] == [five.id, ten.id, twenty.id]
    assert possible_duplicates(sample_user.id, *map(str, BASE)) == found
    assert [a.id for a, _ in possible_duplicates(sample_user.id, *BASE, exclude_address_id=five.id)] == [
        ten.id,
        twenty.id,
        thirty.id,
    ]


def test_the_new_points_apartment_is_compared_with_each_saved_one(db, sample_user):
    flat_5 = _saved(sample_user, at(5), apartment_number="5")

    assert possible_duplicates(sample_user.id, *BASE, apartment_number="7") == []
    assert [a.id for a, _ in possible_duplicates(sample_user.id, *BASE, apartment_number=" 5 ")] == [flat_5.id]


def test_pinless_rows_are_never_candidates(db, sample_user):
    _saved(sample_user, None)
    _saved(sample_user, (BASE[0], None))

    assert possible_duplicates(sample_user.id, *BASE) == []

    _saved(sample_user, BASE)
    assert possible_duplicates(sample_user.id, *NO_POINT) == []


# ---------------------------------------------------------------------------
# Has the pin changed? Is it a pin the customer placed?
# ---------------------------------------------------------------------------


def test_pin_changed_reads_numeric_strings_and_half_pairs(db, user_address):
    assert pin_changed(user_address, {"latitude": "41.3111", "longitude": "69.2797"}) is False
    assert pin_changed(user_address, {"latitude": "41.3121", "longitude": "69.2797"}) is True
    assert pin_changed(user_address, {"latitude": 41.3111 + 0.0002}) is True  # half pair read against stored lng
    assert pin_changed(user_address, {"latitude": None, "longitude": None}) is False
    assert pin_changed(user_address, {"latitude": "north", "longitude": "69.2797"}) is False
    assert pin_changed(user_address, {"latitude": "nan", "longitude": "69.2797"}) is False
    assert pin_changed(user_address, {"title": "x"}) is False


@pytest.mark.parametrize(
    "latitude,longitude",
    [(200, BASE[1]), (-90.5, BASE[1]), (BASE[0], 180.5), (BASE[0], -400), ("1e3", BASE[1])],
    ids=["latitude-200", "latitude-below-south-pole", "longitude-past-180", "longitude-minus-400", "string-1e3"],
)
def test_an_out_of_range_coordinate_is_no_point(db, user_address, latitude, longitude):
    """A latitude outside [-90, 90] or a longitude outside [-180, 180] is not a place on Earth: like a missing or
    non-numeric value it changes no pin, pairs with nothing and is no placed pin (geopy would raise on it)."""
    assert as_point(latitude, longitude) is None
    assert pin_changed(user_address, {"latitude": latitude, "longitude": longitude}) is False
    assert possible_duplicates(user_address.user_id, latitude, longitude) == []
    assert is_placed_pin("map_pin", latitude, longitude) is False


def test_the_poles_and_the_antimeridian_are_points():
    assert as_point(90, 180) == as_point(90.0, 180.0) is not None
    assert as_point(-90, -180) is not None


def test_one_metre_is_the_pin_changed_tolerance(db, user_address):
    assert pin_changed(user_address, dict(zip(("latitude", "longitude"), at(0.9)))) is False
    assert pin_changed(user_address, dict(zip(("latitude", "longitude"), at(1.2)))) is True


def test_any_point_is_a_change_for_an_address_without_one(db, sample_user):
    pinless = _saved(sample_user, None)

    assert pin_changed(pinless, {"latitude": BASE[0], "longitude": BASE[1]}) is True
    assert pin_changed(pinless, {"latitude": BASE[0]}) is False  # half a pair over no stored half is no point


@pytest.mark.parametrize(
    "source,point,placed",
    [
        ("map_pin", at(5), True),
        ("gps", at(5), True),
        ("search", at(5), False),
        ("typed", at(5), False),
        (None, at(5), False),
        ("bogus", at(5), False),
        (["map_pin"], at(5), False),
        ("map_pin", CHILANZAR, False),
        ("gps", CITY_CENTRE, False),
        ("map_pin", NO_POINT, False),
    ],
)
def test_only_a_real_point_the_customer_placed_is_a_placed_pin(source, point, placed):
    assert is_placed_pin(source, *point) is placed


# ---------------------------------------------------------------------------
# The pin rules
# ---------------------------------------------------------------------------


def _picked_up(w):
    address = _saved(w.me, BASE)
    _seed(address, w.driver, S.PICKED_UP, w.today)
    return address, NO_POINT


def _accepted(w):
    address = _saved(w.me, BASE)
    _seed(address, w.driver, S.ASSIGNED, w.today)
    return address, NO_POINT


def _sent_out_by_hand(w):
    """An admin set the order out for delivery without a pickup: the driver has it (OrderService's predicate)."""
    address = _saved(w.me, BASE)
    _seed(address, w.driver, S.SCHEDULED, w.today, order_status=OrderStatus.OUT_FOR_DELIVERY)
    return address, NO_POINT


def _pinless_picked_up(w):
    """No stored pin under the driver: its first pin moves nothing, and is never too far."""
    address = _saved(w.me, None)
    _seed(address, w.driver, S.PICKED_UP, w.today)
    return address, at(2000)


def _shared_with_a_coworker(w):
    address = _saved(w.me, BASE)
    make_place_group(db, address, _saved(w.other, at(3)))
    return address, NO_POINT


def _grouped_with_an_own_address(w):
    address = _saved(w.me, BASE)
    make_place_group(db, address, _saved(w.me, at(3)))
    return address, NO_POINT


def _link(w, user):
    """An admin links `user`'s account to the customer's: one person, two phone accounts."""
    CustomerLinkService().link_accounts(w.me.id, user.id, actor_admin_id=w.admin.id, reason="one person, two SIMs")


def _grouped_with_a_linked_account(w):
    address = _saved(w.me, BASE)
    make_place_group(db, address, _saved(w.other, at(3)))
    _link(w, w.other)
    return address, NO_POINT


def _linked_and_a_stranger(w):
    address = _saved(w.me, BASE)
    make_place_group(db, address, _saved(w.other, at(3)), _saved(make_customer(db), at(6)))
    _link(w, w.other)
    return address, NO_POINT


def _branch(w):
    address = _saved(w.me, BASE)
    _held_by_an_outlet(address, w.me)
    return address, NO_POINT


def _delivered_to(w, origin=BASE):
    address = _saved(w.me, origin)
    _seed(address, w.driver, S.DELIVERED, w.today, order_status=OrderStatus.DELIVERED)
    return address


def _past_the_cap(w):
    return _delivered_to(w), at(w.cap + 2)


def _inside_the_cap(w):
    return _delivered_to(w), at(w.cap - 2)


def _fallback_pin_far(w):
    return _delivered_to(w, YUNUSABAD), at(3000, origin=YUNUSABAD)


def _no_history_far(w):
    return _saved(w.me, BASE), at(2000)


def _bottles_here_past_the_cap(w):
    address = _saved(w.me, BASE)
    db.session.add(BottleBalance(address_id=address.id, balance=Decimal("2")))
    db.session.commit()
    return address, at(w.cap + 2)


def _bottles_at_its_place_past_the_cap(w):
    address = _saved(w.me, BASE)
    group = make_place_group(db, address, _saved(w.me, at(3)))
    db.session.add(BottleBalance(address_group_id=group.id, balance=Decimal("2")))
    db.session.commit()
    return address, at(w.cap + 2)


def _every_rule(w):
    address = _saved(w.me, BASE)
    _seed(address, w.driver, S.PICKED_UP, w.today)
    make_place_group(db, address, _saved(w.other, at(3)))
    _held_by_an_outlet(address, w.me)
    return address, at(w.cap + 2)


def _shared_branch_past_the_cap(w):
    address = _delivered_to(w)
    make_place_group(db, address, _saved(w.other, at(3)))
    _held_by_an_outlet(address, w.me)
    return address, at(w.cap + 2)


def _branch_past_the_cap(w):
    address = _delivered_to(w)
    _held_by_an_outlet(address, w.me)
    return address, at(w.cap + 2)


def _delivered_by_service(w, address):
    """A confirmed order to the address, marked Delivered through `OrderService` (every Delivered door's one path):
    it is stamped with the address's pin of this moment. No driver holds it, so one driver can deliver many."""
    seed = _seed(address, w.driver, None, w.today)
    OrderService().update_order_status(
        order_id=seed.order_id, new_status=OrderStatus.DELIVERED, updated_by=w.admin.id, actor_role="admin"
    )
    return seed.order_id


def _pin_write(w, address, point, *, by_staff):
    """A pin change through the one pin path: the customer's (under the customer rules) or a staff correction."""
    AddressPinService.edit(
        address,
        {"latitude": point[0], "longitude": point[1]},
        actor=w.admin if by_staff else w.me,
        customer_rules=not by_staff,
        confirm_duplicate=True,
    )
    db.session.commit()


def _unstamped_delivery(w, address):
    """A delivery from before the stamp existed (its DELIVERED history row, no stamp), newer than any other."""
    seed = _seed(address, w.driver, S.DELIVERED, w.today, order_status=OrderStatus.DELIVERED)
    db.session.add(
        OrderStatusHistory(
            order_id=seed.order_id,
            old_status=OrderStatus.OUT_FOR_DELIVERY,
            new_status=OrderStatus.DELIVERED,
            changed_at=datetime.now(UTC),
        )
    )
    db.session.commit()


def _walked_from_the_delivered_pin(w):
    """Delivered at the base pin, then moved 140 m by the customer: the walk's next step is measured from the base."""
    address = _saved(w.me, BASE)
    _delivered_by_service(w, address)
    _pin_write(w, address, at(140), by_staff=False)
    return address, at(280)


def _corrected_by_staff(w):
    """Delivered at the base pin, corrected by staff to 400 m north, then nudged 120 m on by the customer."""
    address = _saved(w.me, BASE)
    _delivered_by_service(w, address)
    _pin_write(w, address, at(400), by_staff=True)
    _pin_write(w, address, at(520), by_staff=False)
    return address


def _staff_anchor_near(w):
    return _corrected_by_staff(w), at(300)  # 100 m from the anchor; 300 m from the delivery, 220 m from the pin


def _staff_anchor_far(w):
    return _corrected_by_staff(w), at(660)  # 260 m from the anchor; 140 m from the current pin


def _newest_delivery_unstamped(w):
    """The newest delivery has no stamp: the current pin decides, never the older stamped delivery."""
    address, _ = _walked_from_the_delivered_pin(w)
    _unstamped_delivery(w, address)
    return address, at(280)  # 140 m from the current pin; 280 m from the older delivery


def _newest_delivery_unstamped_after_a_staff_correction(w):
    """The newest delivery has no stamp: the staff anchor decides, not the current pin nor the older delivery."""
    address = _corrected_by_staff(w)
    _unstamped_delivery(w, address)
    return address, at(660)  # 260 m from the anchor; 140 m from the current pin, 660 m from the older delivery


def _delivered_after_a_staff_correction(w):
    """A newer real delivered pin beats an older staff anchor."""
    address = _corrected_by_staff(w)
    _delivered_by_service(w, address)  # stamped at the current pin, 520 m north
    return address, at(660)  # 140 m from the newer delivery; 260 m from the older anchor


@pytest.mark.parametrize(
    "build,expected",
    [
        pytest.param(_picked_up, "WITH_DRIVER", id="picked-up order"),
        pytest.param(_sent_out_by_hand, "WITH_DRIVER", id="order set out for delivery by hand"),
        pytest.param(_accepted, None, id="stop only accepted"),
        pytest.param(_pinless_picked_up, None, id="first pin under a picked-up order"),
        pytest.param(_shared_with_a_coworker, "SHARED_PLACE", id="place shared with another customer"),
        pytest.param(_grouped_with_an_own_address, None, id="place of own addresses only"),
        pytest.param(_grouped_with_a_linked_account, None, id="place shared only with a linked account"),
        pytest.param(_linked_and_a_stranger, "SHARED_PLACE", id="place with a linked account and a stranger"),
        pytest.param(_branch, "OUTLET", id="outlet-held"),
        pytest.param(_past_the_cap, "TOO_FAR", id="order history, real pin, past the cap"),
        pytest.param(_inside_the_cap, None, id="order history, real pin, inside the cap"),
        pytest.param(_bottles_here_past_the_cap, "TOO_FAR", id="bottles at the address, past the cap"),
        pytest.param(_bottles_at_its_place_past_the_cap, "TOO_FAR", id="bottles at its place, past the cap"),
        pytest.param(_fallback_pin_far, None, id="district-centre pin with history, 3 km"),
        pytest.param(_no_history_far, None, id="no history, 2 km"),
        pytest.param(_every_rule, "WITH_DRIVER", id="with the driver comes first"),
        pytest.param(_shared_branch_past_the_cap, "SHARED_PLACE", id="shared place before outlet and cap"),
        pytest.param(_branch_past_the_cap, "OUTLET", id="outlet before the cap"),
        pytest.param(_walked_from_the_delivered_pin, "TOO_FAR", id="delivered at base, pin at 140, point at 280"),
        pytest.param(_staff_anchor_near, None, id="staff anchor newer than the delivery, near it"),
        pytest.param(_staff_anchor_far, "TOO_FAR", id="staff anchor newer than the delivery, far from it"),
        pytest.param(_newest_delivery_unstamped, None, id="newest delivery unstamped: the current pin decides"),
        pytest.param(
            _newest_delivery_unstamped_after_a_staff_correction,
            "TOO_FAR",
            id="newest delivery unstamped: the staff anchor decides",
        ),
        pytest.param(_delivered_after_a_staff_correction, None, id="newer delivered pin beats an older anchor"),
    ],
)
def test_each_pin_rule_answers_its_reason(world, build, expected):
    address, point = build(world)

    assert pin_move_refusal(address, *point) == expected


# reason -> (a set-up refused for it, its error code, its message key)
REFUSALS = {
    "WITH_DRIVER": (_picked_up, "ADDRESS_PIN_WITH_DRIVER", "api.addresses.error.pin_with_driver"),
    "SHARED_PLACE": (_shared_with_a_coworker, "ADDRESS_PIN_SHARED_PLACE", "api.addresses.error.pin_shared_place"),
    "OUTLET": (_branch, "ADDRESS_PIN_OUTLET", "api.addresses.error.pin_outlet"),
    "TOO_FAR": (_past_the_cap, "ADDRESS_MOVE_TOO_FAR", "api.addresses.error.move_too_far"),
}


@pytest.mark.parametrize("reason", list(REFUSALS))
def test_a_refused_pin_change_raises_its_code_and_logs_it(world, caplog, reason):
    build, code, key = REFUSALS[reason]
    address, point = build(world)

    with captured_logs(caplog, GUARD_LOGGER, logging.INFO), pytest.raises(ValidationError) as refused:
        assert_pin_movable(address, *point, actor_id=world.me.id)

    order_number = (
        {"order_number": Order.query.filter_by(delivery_address_id=address.id).one().order_number}
        if reason == "WITH_DRIVER"
        else {}
    )
    assert type(refused.value) is ValidationError  # ExceptionMapper maps by exact type: a subclass is a 500
    assert (refused.value.error_code, refused.value.details, refused.value.message) == (
        code,
        {"reason": reason, **order_number},
        BACKEND_TRANSLATIONS[key]["en"],
    )
    line = f"[ADDRESS_PIN] refused user={world.me.id} address_id={address.id} reason={reason}"
    assert line in caplog.messages
    # Through production's log filter the line keeps the id: `address=` names personal data and would be hidden.
    [record] = [r for r in caplog.records if r.getMessage().startswith("[ADDRESS_PIN] refused")]
    written = logging.makeLogRecord(vars(record))
    SecuritySensitiveFilter().filter(written)
    assert written.getMessage() == line


@pytest.mark.parametrize("build", [_accepted, _inside_the_cap, _grouped_with_an_own_address])
def test_a_movable_pin_change_raises_nothing_and_returns_its_facts(world, build):
    """The facts come back so the pin write decides its anchor from the very answer that let it through."""
    address, point = build(world)

    facts = assert_pin_movable(address, *point, actor_id=world.me.id)

    assert facts == guard._pin_facts([address], with_origin=True)[address.id]
    assert isinstance(facts, guard._PinFacts)


def test_the_batched_answer_is_the_single_answer_for_every_address(world):
    w = world
    free = _saved(w.me, BASE)
    delivered = _delivered_to(w, at(200))
    with_driver = _saved(w.me, at(400))
    _seed(with_driver, w.driver, S.PICKED_UP, w.today)
    pinless_with_driver = _saved(w.me, None)
    _seed(pinless_with_driver, w.driver, S.SCHEDULED, w.today, order_status=OrderStatus.OUT_FOR_DELIVERY)
    open_order = _saved(w.me, at(600))
    _seed(open_order, w.driver, S.SCHEDULED, w.today)
    shared = _saved(w.me, at(800))
    make_place_group(db, shared, _saved(w.other, at(803)))
    own_place = [_saved(w.me, at(1000)), _saved(w.me, at(1003))]
    make_place_group(db, *own_place)
    branch = _saved(w.me, at(1200))
    _held_by_an_outlet(branch, w.me)
    my_other_phone = make_customer(db)
    _link(w, my_other_phone)
    linked_place = _saved(w.me, at(1400))
    make_place_group(db, linked_place, _saved(my_other_phone, at(1403)))
    addresses = UserAddress.query.filter_by(user_id=w.me.id).all()

    batched = pin_move_refusals(w.me.id)

    assert batched == {a.id: pin_move_refusal(a) for a in addresses}
    assert batched == {
        free.id: None,
        delivered.id: None,
        with_driver.id: "WITH_DRIVER",
        pinless_with_driver.id: None,
        open_order.id: None,
        shared.id: "SHARED_PLACE",
        own_place[0].id: None,
        own_place[1].id: None,
        branch.id: "OUTLET",
        linked_place.id: None,
    }


def test_the_batched_answer_reads_each_fact_once_for_any_number_of_addresses(world, count_queries):
    """World A: one place of the customer's own addresses, nothing linked. World B adds three places shared with
    the coworker, links the coworker to the customer, and adds a place with a third, unlinked customer: the
    same-person resolver is one query whatever the number of places or links."""
    w = world

    def queries():
        with count_queries() as counter:
            pin_move_refusals(w.me.id)
        return counter.count

    first = _saved(w.me, BASE)
    _seed(first, w.driver, S.SCHEDULED, w.today)
    make_place_group(db, first, _saved(w.me, at(3)))
    _held_by_an_outlet(first, w.me)
    few = queries()
    for metres in (300, 600, 900):
        more = _saved(w.me, at(metres))
        _seed(more, w.driver, S.SCHEDULED, w.today)
        make_place_group(db, more, _saved(w.other, at(metres + 3)))
    _link(w, w.other)
    stranger_place = _saved(w.me, at(1200))
    make_place_group(db, stranger_place, _saved(make_customer(db), at(1203)))

    assert queries() == few


def test_the_origin_is_one_query_for_any_number_of_addresses_and_the_list_never_runs_it(world, count_queries):
    """The delivered-pin read is one batched query, asked only when a point is: `GET /auth/addresses` (the list,
    `pin_move_refusals`) keeps today's queries."""
    w = world
    for metres in (0, 300, 600, 900, 1200):
        _delivered_by_service(w, _saved(w.me, at(metres)))
    addresses = UserAddress.query.filter_by(user_id=w.me.id).order_by(UserAddress.id).all()

    def statements(call):
        with count_queries() as counter:
            call()
        return counter.statements

    one_with_origin = statements(lambda: guard._pin_facts(addresses[:1], with_origin=True))
    five_with_origin = statements(lambda: guard._pin_facts(addresses, with_origin=True))
    five_without = statements(lambda: guard._pin_facts(addresses))
    listed = statements(lambda: pin_move_refusals(w.me.id))

    assert len(one_with_origin) == len(five_with_origin) == len(five_without) + 1
    assert len(listed) == len(five_without) + 1  # the customer's address rows, then the same facts
    assert [s for s in listed if "order_status_history" in s] == []  # the delivered instants are never read


def test_the_staff_check_never_reads_the_delivery_origin(world, count_queries):
    """The staff rule needs only the holding outlet and a staff pin change anchors its own pin, so
    `assert_pin_movable(staff=True)` skips the delivered-pin read; the customer check still runs it."""
    w = world
    address = _saved(w.me, BASE)
    _delivered_by_service(w, address)

    def statements(**staff):
        with count_queries() as counter:
            facts = assert_pin_movable(address, *at(140), actor_id=w.me.id, **staff)
        return facts, counter.statements

    staff_facts, staff_statements = statements(staff=True)
    customer_facts, customer_statements = statements()

    def origin_reads(statements):
        return [s for s in statements if "order_status_history" in s]

    assert origin_reads(staff_statements) == []
    assert len(origin_reads(customer_statements)) == 1
    assert (staff_facts.last_delivered_pin, staff_facts.last_delivered_at) == (None, None)
    assert customer_facts.last_delivered_pin is not None


def test_the_address_list_never_says_too_far(world, client, auth_headers):
    w = world
    address = _saved(w.me, BASE)
    _delivered_by_service(w, address)
    _pin_write(w, address, at(140), by_staff=False)

    response = client.get("/api/v1/auth/addresses", headers=auth_headers)

    assert response.status_code == 200, response.get_data(as_text=True)
    assert {row["id"]: row["pin_move_refusal"] for row in response.get_json()["data"]["addresses"]} == {
        address.id: None
    }
    assert pin_move_refusal(address, *at(280)) == "TOO_FAR"  # the same address refuses that point when asked


# ---------------------------------------------------------------------------
# The 409 and the confirm flag
# ---------------------------------------------------------------------------


def test_the_409_names_the_candidates_and_offers_move_only_for_a_movable_nearest(db, sample_user):
    uy = _saved(sample_user, BASE, title="Uy")
    near = at(14)

    with pytest.raises(ConflictError) as refused:
        assert_not_duplicate(sample_user.id, *near, confirmed=False, offer_move=True)

    assert type(refused.value) is ConflictError
    assert refused.value.error_code == "ADDRESS_POSSIBLE_DUPLICATE"
    assert refused.value.message == BACKEND_TRANSLATIONS["api.addresses.error.possible_duplicate"]["en"]
    assert refused.value.details == {
        "move_address_id": uy.id,
        "candidates": [{**uy.to_dict(), **UNBOUND_KIND, "distance_m": 14}],
    }

    with pytest.raises(ConflictError) as without_move:
        assert_not_duplicate(sample_user.id, *near, confirmed=False)
    assert without_move.value.details["move_address_id"] is None

    ish = _saved(sample_user, at(40), title="Ish")
    _held_by_an_outlet(uy, sample_user)
    with pytest.raises(ConflictError) as nearest_held:
        assert_not_duplicate(sample_user.id, *near, confirmed=False, offer_move=True)
    assert nearest_held.value.details == {
        "move_address_id": None,
        "candidates": [
            {**uy.to_dict(), **UNBOUND_KIND, "distance_m": 14},
            {**ish.to_dict(), **UNBOUND_KIND, "distance_m": 26},
        ],
    }


def test_only_true_confirms_and_logs_the_ids(caplog, db, sample_user):
    uy = _saved(sample_user, BASE, title="Uy")
    ish = _saved(sample_user, at(20), title="Ish")
    for not_true in ("true", 1, False, None):
        with pytest.raises(ConflictError):
            assert_not_duplicate(sample_user.id, *at(14), confirmed=not_true)

    with captured_logs(caplog, GUARD_LOGGER, logging.INFO):
        assert assert_not_duplicate(sample_user.id, *at(14), confirmed=True) is None
        assert assert_not_duplicate(sample_user.id, *at(500), confirmed=False) is None  # nobody near: no question

    assert [m for m in caplog.messages if m.startswith("[ADDRESS_DUP]")] == [
        f"[ADDRESS_DUP] confirmed user={sample_user.id} near=[{ish.id},{uy.id}]"
    ]


def test_take_confirm_flag_accepts_only_json_true():
    assert [take_confirm_flag({"confirm_duplicate": v}) for v in (True, "true", "false", 1, None)] == [
        True,
        False,
        False,
        False,
        False,
    ]
    body = {"title": "Uy", "confirm_duplicate": True}
    assert take_confirm_flag(body) is True and body == {"title": "Uy"}
    assert take_confirm_flag({}) is False


def test_take_point_source_pops_it_and_keeps_only_a_string():
    body = {"title": "Uy", "point_source": "map_pin"}
    assert take_point_source(body) == "map_pin" and body == {"title": "Uy"}
    assert take_point_source({"point_source": ["gps"]}) is None
    assert take_point_source({}) is None
