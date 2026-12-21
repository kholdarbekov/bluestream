"""RF1: the shadow can never change a money path. With its new rule broken (`for_delivery` and `for_order` raise),
four money paths answer and write exactly what they do with the shadow off, and each logs customer_kind_shadow_error.
The twin is a copy of the same migrated template, so the same world gets the same ids and whole answers and whole
tables compare.

Both runs are made deterministic. uuid.uuid4 comes from one seeded generator, reset at the start of each run, so
payments.payment_id, driver_cash_sessions.session_id, cash_collection_events.event_id,
driver_bottle_sessions.session_ref, driver_bottle_transfers.transfer_ref, the builders' uuid-made emails and
addresses, and the random suffixes of subscriptions.subscription_number and deliveries.tracking_number match. One
bcrypt salt per cost serves both runs, so users.password_hash (make_user hashes a password) matches. The
clock is frozen to one instant for both runs in the two models that print it into a stored number (SUB%Y%m%d%H%M%S…,
TRK%Y%m%d%H%M…). What `comparable()` still masks, and only that: every datetime/date value (each DateTime and Date
column, e.g. created_at, updated_at, start_date, next_delivery_date, delivered_at) and every clock string inside a
body or a JSON column, as "<time>"; and, as a safety net, every random token inside a string (a hyphenated uuid or
an 8+ hex run holding a letter), whatever its source (e.g. van_stock/ledger.py's auto:{uuid4().hex}, which imports
uuid4 by name and so escapes the patch). An all-digit run is never masked: money written as text stays exact."""

import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import bcrypt
import pytest
import redis

from business_app import create_app, db
from business_app.models import delivery as delivery_model
from business_app.models import subscription as subscription_model
from business_app.models.subscription import Subscription, SubscriptionItem
from business_app.models.user import UserAddress
from business_app.services.customer_kind_shadow import SETTING_KEY
from business_app.services.purchase_context_service import PurchaseContextService
from business_app.utils.local_windows import local_date
from business_app.utils.timezone_utils import get_utc_now
from shared.enums import PaymentMethod, SubscriptionFrequency, SubscriptionStatus, UserRole, UserType
from tests.app_configs import postgres_app_config
from tests.integration.conftest import transient_pg_database
from tests.integration.customer_kind_shadow_builders import (
    SHADOW_LOGGER,
    comparable,
    served,
    shadow_errors,
    shadow_lines,
)
from tests.integration.pg_race_harness import admin_bearer, bearer, make_user
from tests.integration.staff_departure_builders import every_row
from tests.integration.test_bottle_lock_order_pg_e2e import (
    _collects_a_debt,
    _customer,
    _drivers_trip,
    _open_cod_debt,
    _water,
)
from tests.log_capture import captured_records

pytestmark = [pytest.mark.integration, pytest.mark.e2e]
SURFACES = {"admin_order": 201, "billing_run": 200, "cash_award": 201, "customer_order": 201}
ORDER_DECISIONS = {"may_order", "contract_for_delivery", "tier_allowed"}
UUID_SEED = 20261221


@pytest.fixture
def frozen_clock(monkeypatch):
    """One instant for both runs, in the two models that print the clock into a stored number. The suite's freeze
    (precedent tests/unit/test_replenishment_service.py:53-60); the repo has no freezegun. get_utc_now is left
    running: what it stamps is a datetime, which comparable() masks."""
    frozen = datetime.now(UTC).replace(microsecond=0)

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz else frozen.replace(tzinfo=None)

    for module in (subscription_model, delivery_model):
        monkeypatch.setattr(module, "datetime", _FrozenDatetime)
    return frozen


@pytest.fixture
def fixed_salt(monkeypatch):
    """One bcrypt salt per (cost, prefix) for both runs: a fresh random salt would make the two password hashes
    differ."""
    real, salts = bcrypt.gensalt, {}

    def gensalt(rounds=12, prefix=b"2b"):
        return salts.setdefault((rounds, prefix), real(rounds, prefix))

    monkeypatch.setattr(bcrypt, "gensalt", gensalt)


def _seed_uuid4(monkeypatch):
    """uuid.uuid4 from a seeded generator, reset per run: the same sequence in both runs, still unique within one.
    Every model and builder here calls `uuid.uuid4()` through the module, so one patch reaches them all."""
    generator = random.Random(UUID_SEED)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=generator.getrandbits(128), version=4))


@pytest.fixture
def twin(migrated_pg_template):
    with transient_pg_database("shadow_twin", template=migrated_pg_template) as url:
        twin_app = create_app(postgres_app_config(url))  # TestingConfig: the shadow is off
        yield twin_app
        with twin_app.app_context():
            db.session.remove()
            db.engine.dispose()


def _broken(*_args, **_kwargs):
    raise RuntimeError("the new rule is broken")


def _world():
    """Aziza (individual, verified phone, one home), an admin, Dilshod's trip with her 2-bottle cash debt (30 000),
    and her weekly cash subscription of 2 bottles."""
    product = _water(db)
    customer = _customer(db, "+998901240001")
    customer.phone_verified_at = get_utc_now()
    address = UserAddress(
        user_id=customer.id,
        title="Home",
        full_address="1 Shadow Street, Tashkent",
        street_address="1 Shadow Street",
        city="Tashkent",
        latitude=41.3111,
        longitude=69.2797,
    )
    db.session.add(address)
    admin = make_user(db, "+998901240002", role=UserRole.ADMIN, user_type=UserType.INDIVIDUAL)
    driver, trip = _drivers_trip(db, "+998901240003", delivered=2)
    _open_cod_debt(db, driver, trip, product, customer, bottles=2, delivered_at=get_utc_now() - timedelta(hours=2))
    day = local_date() + timedelta(days=3)
    subscription = Subscription(
        user_id=customer.id,
        name="Water",
        status=SubscriptionStatus.ACTIVE,
        frequency=SubscriptionFrequency.WEEKLY,
        delivery_day_of_week=day.weekday(),
        delivery_address_id=address.id,
        payment_method=PaymentMethod.CASH,
        billing_amount=Decimal("30000.00"),
        start_date=get_utc_now(),
        next_delivery_date=day,
    )
    db.session.add(subscription)
    db.session.flush()
    db.session.add(
        SubscriptionItem(
            subscription_id=subscription.id,
            product_id=product.id,
            quantity=2,
            unit_price=product.base_price,
            total_price=product.base_price * 2,
        )
    )
    db.session.commit()
    return SimpleNamespace(
        product_id=product.id,
        customer=customer,
        address_id=address.id,
        admin=admin,
        driver=driver,
        subscription_id=subscription.id,
    )


def _request(surface, w):
    """What each client sends."""
    items = [{"product_id": w.product_id, "quantity": 2}]
    if surface == "cash_award":  # the staff bot: Aziza pays her whole debt, the order becomes paid, AquaCoins due
        return _collects_a_debt(w.driver, w.customer.id, 30000)
    path, body, headers = {
        "customer_order": (
            "/api/v1/orders/",
            {"items": items, "delivery_address_id": w.address_id, "payment_method": "cash", "source": "telegram"},
            bearer(w.customer),
        ),
        "admin_order": (
            "/api/v1/admin/orders",
            {
                "user_id": w.customer.id,
                "delivery_address_id": w.address_id,
                "payment_method": "cash",
                "delivery_notes": "",
                "consume_marking_codes": False,
                "items": items,
            },
            admin_bearer(w.admin),
        ),
        "billing_run": (f"/api/v1/admin/subscriptions/{w.subscription_id}/billing/process", {}, admin_bearer(w.admin)),
    }[surface]
    return lambda client: client.post(path, json=body, headers=headers)


def _run(app, surface, monkeypatch):
    _seed_uuid4(monkeypatch)  # before the world: its builders draw from it too
    with app.app_context():
        call = _request(surface, _world())
    redis.from_url(app.config["REDIS_URL"]).flushdb()  # stock reservations are keyed by product id: same in both
    with captured_records(SHADOW_LOGGER) as records:
        response = served(app, call)
    with app.app_context():
        rows = every_row(db)
    return comparable([response.status_code, response.get_json(), rows]), records


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_a_broken_new_rule_changes_no_money_path(pg_app, twin, frozen_clock, fixed_salt, monkeypatch, surface):
    monkeypatch.setitem(pg_app.config, SETTING_KEY, True)
    monkeypatch.setattr(PurchaseContextService, "for_delivery", staticmethod(_broken))
    monkeypatch.setattr(PurchaseContextService, "for_order", staticmethod(_broken))
    off, off_records = _run(twin, surface, monkeypatch)
    on, on_records = _run(pg_app, surface, monkeypatch)
    assert off[0] == SURFACES[surface], off[1]
    assert on == off
    assert shadow_lines(off_records) == shadow_errors(off_records) == shadow_lines(on_records) == []
    expected = {"loyalty_earns"} if surface == "cash_award" else ORDER_DECISIONS
    assert expected <= {error.decision for error in shadow_errors(on_records)}
