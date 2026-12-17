"""What van-stock business a driver still has (`VanStockService.driver_stock_business`, spec 2026-12-16 §5.2), read
also for a person who is no longer an active driver, with the deactivation guard (`holds_stock`) standing on the same
reader; and two small rules the holdings report needs (`CashFigures.is_empty`, `customer_type_without_staff`)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from business_app.models.van_stock import StockCount, StockLoad
from business_app.services.driver_reconciliation_service import CashFigures
from business_app.services.van_stock_service import VanStockService
from business_app.utils import user_types
from shared.enums import (
    EntitySubtype,
    StockCaseStatus,
    StockCountAnswer,
    StockCountKind,
    StockLoadAnswer,
    StockLoadKind,
    UserType,
)
from tests.integration._van_stock_helpers import (
    make_accessory,
    make_van,
    open_case,
    pending_transfer,
    put_on_van,
    trip_on_van,
)
from tests.integration.trip_unit_builders import trip_driver

pytestmark = pytest.mark.integration

NOTHING = {
    "held_vehicle_ids": [],
    "held_units": 0,
    "transfer_ids": [],
    "case_ids": [],
    "recount_ids": [],
    "waiting_count_ids": [],
    "waiting_load_ids": [],
}


def business(driver) -> dict:
    """Every field of the driver's van-stock business, so a test also proves what is NOT listed."""
    return VanStockService.driver_stock_business(driver.id)._asdict()


def add(db, row):
    db.session.add(row)
    db.session.commit()
    return row


def a_driver(db, name="Aziz", telegram_id="920000001"):
    return trip_driver(db, name, telegram_id=telegram_id)


def profile(driver) -> DeliveryPerson:
    return DeliveryPerson.query.filter_by(user_id=driver.id).one()


def test_an_inactive_driver_still_answers_for_his_loaded_van(db):
    driver, van = a_driver(db), make_van(db)
    trip_on_van(db, driver, van, status="closed")
    put_on_van(db, van, make_accessory(db), 3)
    profile(driver).is_active = False
    db.session.commit()

    assert business(driver) == {**NOTHING, "held_vehicle_ids": [van.id], "held_units": 3}
    assert VanStockService.accountable_driver(van.id) is None


def test_he_answers_for_every_van_whose_latest_trip_is_his(db):
    driver, pump = a_driver(db), make_accessory(db)
    vans = [make_van(db), make_van(db, name="Labo", plate="01C456CD")]
    for van, units in zip(vans, (3, 2)):
        trip_on_van(db, driver, van, status="closed")
        trip_on_van(db, driver, van, status="closed")  # a van of several of his trips is still one van
        put_on_van(db, van, pump, units)

    assert business(driver) == {**NOTHING, "held_vehicle_ids": sorted(van.id for van in vans), "held_units": 5}


def test_a_later_trip_of_a_colleague_releases_the_van(db):
    driver, colleague, van = a_driver(db), a_driver(db, "Bobur", "920000002"), make_van(db)
    trip_on_van(db, driver, van, status="closed")
    put_on_van(db, van, make_accessory(db), 3)
    trip_on_van(db, colleague, van, status="closed")

    assert business(driver) == NOTHING
    assert business(colleague)["held_vehicle_ids"] == [van.id]


def test_a_transfer_is_listed_once(db):
    """He sends from the van he answers for: the transfer is his own and the van's."""
    driver, receiver, van = a_driver(db), a_driver(db, "Bobur", "920000002"), make_van(db)
    trip_on_van(db, driver, van, status="closed")
    transfer = pending_transfer(db, van, driver, receiver)

    assert business(driver) == {**NOTHING, "transfer_ids": [transfer.id]}
    assert business(receiver) == {**NOTHING, "transfer_ids": [transfer.id]}


def test_a_colleagues_transfer_from_the_van_he_answers_for_is_listed(db):
    driver, sender, receiver = (
        a_driver(db),
        a_driver(db, "Bobur", "920000002"),
        a_driver(db, "Dilshod", "920000003"),
    )
    van = make_van(db)
    trip_on_van(db, driver, van, status="closed")
    transfer = pending_transfer(db, van, sender, receiver)

    assert business(driver) == {**NOTHING, "transfer_ids": [transfer.id]}


def test_the_open_cases_naming_him_are_listed(db):
    driver, colleague = a_driver(db), a_driver(db, "Bobur", "920000002")
    van, pump = make_van(db), make_accessory(db)
    first, second, decided, not_his = (open_case(db, van, pump) for _ in range(4))
    first.driver_id = driver.id
    second.driver_id, second.second_driver_id = colleague.id, driver.id
    decided.driver_id, decided.status = driver.id, StockCaseStatus.DECIDED.value
    not_his.driver_id = colleague.id
    db.session.commit()

    assert business(driver) == {**NOTHING, "case_ids": [first.id, second.id]}


def test_a_pending_recount_is_listed_but_does_not_refuse_deactivation(client, db, admin_claim_headers, admin_user):
    driver, van = a_driver(db), make_van(db)
    trip_on_van(db, driver, van, status="closed")
    count = add(
        db,
        StockCount(
            vehicle_id=van.id,
            kind=StockCountKind.OFFICE.value,
            counter_user_id=admin_user.id,
            answering_driver_id=driver.id,
            answer=StockCountAnswer.DISAGREED.value,
            answered_at=datetime.now(UTC),
            recount_pending=True,
        ),
    )
    assert business(driver) == {**NOTHING, "recount_ids": [count.id]}

    response = client.put(
        f"/api/v1/admin/staff/delivery-persons/{profile(driver).id}",
        json={"is_active": False},
        headers=admin_claim_headers,
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert profile(driver).is_active is False


def test_the_counts_and_loads_waiting_for_his_answer_are_listed_and_hold_nothing(db, admin_user):
    driver, colleague, van = a_driver(db), a_driver(db, "Bobur", "920000002"), make_van(db)

    def count(answering, **answer):
        return add(
            db,
            StockCount(
                vehicle_id=van.id,
                kind=StockCountKind.OFFICE.value,
                counter_user_id=admin_user.id,
                answering_driver_id=answering.id,
                **answer,
            ),
        )

    def load(accountable, **answer):
        return add(
            db,
            StockLoad(
                vehicle_id=van.id,
                kind=StockLoadKind.LOAD.value,
                actor_user_id=admin_user.id,
                accountable_driver_id=accountable.id,
                **answer,
            ),
        )

    now = datetime.now(UTC)
    waiting_count, waiting_load = count(driver), load(driver)
    count(driver, answer=StockCountAnswer.AGREED.value, answered_at=now)
    load(driver, answer=StockLoadAnswer.CORRECT.value, answered_at=now)
    count(colleague)
    load(colleague)

    assert business(driver) == {
        **NOTHING,
        "waiting_count_ids": [waiting_count.id],
        "waiting_load_ids": [waiting_load.id],
    }
    assert VanStockService.holds_stock(driver.id) is False


@pytest.mark.parametrize(
    ("gross", "on_hand", "handed_in", "empty"),
    [
        ("0", "0", "0", True),
        ("0.00", "0.00", "0.00", True),
        ("100", "0", "0", False),
        ("0", "100", "0", False),
        ("0", "0", "100", False),
        ("100", "100", "100", False),  # nothing left to hand in, yet not empty: the office still has to verify it
    ],
)
def test_a_cash_session_is_empty_only_when_all_three_figures_are_zero(gross, on_hand, handed_in, empty):
    figures = CashFigures(gross=Decimal(gross), on_hand=Decimal(on_hand), handed_in=Decimal(handed_in))
    assert figures.is_empty is empty


@pytest.mark.parametrize(
    ("stored", "subtype", "expected"),
    [
        (UserType.STAFF, None, "individual"),
        (UserType.STAFF, EntitySubtype.WORKPLACE, "entity"),
        (UserType.STAFF, EntitySubtype.GROCERY_STORE, "entity"),
        (UserType.INDIVIDUAL, None, "individual"),
        (UserType.ENTITY, None, "entity"),
        (UserType.ENTITY, EntitySubtype.WORKPLACE, "entity"),
    ],
)
def test_the_customer_type_a_person_has_without_the_retired_staff_value(stored, subtype, expected):
    assert user_types.customer_type_without_staff(User(user_type=stored, entity_subtype=subtype)) == expected
