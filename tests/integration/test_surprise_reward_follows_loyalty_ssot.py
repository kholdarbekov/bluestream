"""Bug 0d / owner ruling D5: the nightly surprise roll follows the loyalty SSOT, on personal orders only.

"Surprise reward follows the loyalty SSOT, personal orders only, staff included." A personal order is one
with ``orders.contract_id IS NULL`` (the status-free placement snapshot), so an ended contract's orders stay
out. Orders are placed through the real create endpoint, the nightly task runs for real, and only the
notification senders are spied.
"""

import random
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from business_app.models.corporate import CorporateContractStatus
from business_app.models.delivery import Delivery
from business_app.models.loyalty import LoyaltyTransaction
from business_app.models.order import Order
from business_app.models.user import UserAddress
from business_app.services.loyalty_service import LoyaltyService
from business_app.tasks import loyalty_tasks
from business_app.utils.constants import LoyaltyActionType, LoyaltyTransactionType
from shared.constants import DISPLAY_TIMEZONE
from shared.enums import DeliveryStatus, OrderStatus, PaymentMethod, UserRole, UserType
from tests.integration.contract_pricing_factory import make_contract, make_workplace
from tests.integration.reorder_reminder_builders import customer_headers, home_address, make_customer
from tests.integration.tier_discount_factory import post_order, seed_program


@pytest.fixture
def program(db):
    return seed_program(db)


@pytest.fixture(autouse=True)
def _spy(loyalty_notification_spy):
    return loyalty_notification_spy


def _yesterday(hour):
    tz = ZoneInfo(DISPLAY_TIMEZONE)
    day = (datetime.now(tz) - timedelta(days=1)).date()
    return datetime(day.year, day.month, day.day, hour, tzinfo=tz).astimezone(UTC)


def _place(app, user, address, product):
    response = post_order(
        app,
        customer_headers(app, user),
        product_id=product.id,
        address_id=address.id,
        payment_method=PaymentMethod.CASH.value,
    )
    assert response.status_code == 201, response.get_json()
    return Order.query.get(response.get_json()["data"]["order"]["id"])


def _delivered_and_paid_yesterday(db, order, hour=12):
    when = _yesterday(hour)
    delivery = Delivery.query.filter_by(order_id=order.id).first()
    if delivery is None:
        delivery = Delivery(order_id=order.id, scheduled_date=when, scheduled_time_slot="09:00-12:00")
        db.session.add(delivery)
    delivery.status = DeliveryStatus.DELIVERED
    delivery.delivered_at = when
    order.status = OrderStatus.DELIVERED
    order.is_paid = True
    order.paid_at = when
    db.session.commit()


def _force_win(monkeypatch, amount=100):
    monkeypatch.setattr(random, "random", lambda: 0.0)
    monkeypatch.setattr(random, "choice", lambda _seq: amount)


def _surprise_points(user_id):
    rows = LoyaltyTransaction.query.filter_by(user_id=user_id, transaction_type=LoyaltyTransactionType.BONUS).all()
    return [
        r.points for r in rows if (r.extra_data or {}).get("action_type") == LoyaltyActionType.SURPRICE_REWARD.value
    ]


def _run_nightly(app):
    with app.app_context():
        return loyalty_tasks.process_daily_surprise_rewards.run()


def _entity_with_office_and_home(db, product, *, loyalty_eligible):
    user, office = make_workplace(db)
    contract, _ = make_contract(db, user, product, bind=True)
    contract.is_loyalty_points_eligible = loyalty_eligible
    db.session.commit()
    home = UserAddress(
        user_id=user.id,
        title="Home",
        full_address="Home 1",
        street_address="Home 1",
        city="Tashkent",
        latitude=41.32,
        longitude=69.25,
    )
    db.session.add(home)
    db.session.commit()
    return user, office, home, contract


def test_individual_home_order_rolls(app, db, sample_product, program, monkeypatch, loyalty_notification_spy):
    user = make_customer(db)
    order = _place(app, user, home_address(db, user), sample_product)
    assert order.contract_id is None
    _delivered_and_paid_yesterday(db, order)
    _force_win(monkeypatch, amount=100)
    result = _run_nightly(app)
    assert (result["success"], result["candidates"], result["awarded"]) == (True, 1, 1)
    assert _surprise_points(user.id) == [100]
    assert [c for c in loyalty_notification_spy.earned.calls if c[1].get("reason") == "surprise_reward"] == [
        ((user.id, 100, "earned"), {"reason": "surprise_reward", "balance": 100})
    ]


@pytest.mark.parametrize(
    ("user_type", "role", "staff_roles"),
    [
        (UserType.STAFF, UserRole.DELIVERY_DRIVER, []),  # typed staff
        (UserType.INDIVIDUAL, UserRole.DELIVERY_DRIVER, ["delivery_driver"]),  # dev 66/67 shape
    ],
)
def test_staff_personal_order_rolls(app, db, sample_product, program, monkeypatch, user_type, role, staff_roles):
    user = make_customer(db, user_type=user_type, role=role, staff_roles=staff_roles)
    assert LoyaltyService.is_user_loyalty_eligible(user) is True  # D5: staff included, via the real SSOT
    _delivered_and_paid_yesterday(db, _place(app, user, home_address(db, user), sample_product))
    _force_win(monkeypatch, amount=100)
    assert _run_nightly(app)["awarded"] == 1
    assert _surprise_points(user.id) == [100]


def test_order_under_a_contract_does_not_roll(app, db, sample_product, program, monkeypatch):
    user, office, _home, contract = _entity_with_office_and_home(db, sample_product, loyalty_eligible=True)
    assert LoyaltyService.is_user_loyalty_eligible(user) is True  # only the order kind may refuse
    order = _place(app, user, office, sample_product)
    assert order.contract_id == contract.id
    _delivered_and_paid_yesterday(db, order)
    _force_win(monkeypatch)
    result = _run_nightly(app)
    assert (result["candidates"], result["awarded"]) == (0, 0)
    assert _surprise_points(user.id) == []


def test_loyalty_eligible_entity_home_order_rolls(app, db, sample_product, program, monkeypatch):
    user, _office, home, _contract = _entity_with_office_and_home(db, sample_product, loyalty_eligible=True)
    order = _place(app, user, home, sample_product)
    assert order.contract_id is None
    _delivered_and_paid_yesterday(db, order)
    _force_win(monkeypatch, amount=50)
    assert _run_nightly(app)["awarded"] == 1
    assert _surprise_points(user.id) == [50]


def test_contract_order_first_does_not_use_up_the_daily_roll(app, db, sample_product, program, monkeypatch):
    user, office, home, _contract = _entity_with_office_and_home(db, sample_product, loyalty_eligible=True)
    _delivered_and_paid_yesterday(db, _place(app, user, office, sample_product), hour=10)
    _delivered_and_paid_yesterday(db, _place(app, user, home, sample_product), hour=15)
    _force_win(monkeypatch, amount=100)
    result = _run_nightly(app)
    assert (result["candidates"], result["awarded"]) == (1, 1)
    assert _surprise_points(user.id) == [100]


def test_order_under_an_ended_contract_still_does_not_roll(app, db, sample_product, program, monkeypatch):
    user, office, _home, contract = _entity_with_office_and_home(db, sample_product, loyalty_eligible=False)
    keeper, _ = make_contract(db, user, sample_product, bind=False)  # keeps the SSOT at yes
    keeper.is_loyalty_points_eligible = True
    db.session.commit()
    order = _place(app, user, office, sample_product)
    assert order.contract_id == contract.id
    _delivered_and_paid_yesterday(db, order)
    contract.status, contract.is_active = CorporateContractStatus.TERMINATED, False
    db.session.commit()
    assert LoyaltyService.is_user_loyalty_eligible(user) is True
    _force_win(monkeypatch)
    assert _run_nightly(app)["awarded"] == 0
    assert _surprise_points(user.id) == []


def test_loyalty_ineligible_entity_home_order_does_not_roll(app, db, sample_product, program, monkeypatch):
    user, _office, home, _contract = _entity_with_office_and_home(db, sample_product, loyalty_eligible=False)
    assert LoyaltyService.is_user_loyalty_eligible(user) is False
    order = _place(app, user, home, sample_product)
    assert order.contract_id is None  # personal, so only the SSOT refuses
    _delivered_and_paid_yesterday(db, order)
    _force_win(monkeypatch)
    result = _run_nightly(app)
    assert (result["candidates"], result["awarded"]) == (1, 0)
    assert _surprise_points(user.id) == []
