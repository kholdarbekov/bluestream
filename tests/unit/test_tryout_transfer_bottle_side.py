"""Bottle side of the try-out first-order transfer: write the ledger row,
read how much of a place's balance is still try-out bottles."""

from datetime import datetime, UTC
from decimal import Decimal

import pytest

from business_app.models.bottle import BottleLedger
from business_app.models.customer_link import AddressGroup, CanonicalCustomer
from business_app.models.user import User, UserAddress
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.utils.password_security import hash_password
from shared.enums import BottleLedgerEventType, UserRole, UserType


def _user(db, email, phone):
    u = User(email=email, phone=phone, password_hash=hash_password("TestPassword123!"),
             first_name="T", last_name="U", user_type=UserType.INDIVIDUAL,
             role=UserRole.CUSTOMER, is_verified=True, created_at=datetime.now(UTC))
    db.session.add(u)
    db.session.commit()
    return u


def _addr(db, user_id, group_id=None):
    a = UserAddress(user_id=user_id, full_address="x, Tashkent", city="Tashkent",
                    latitude=41.31, longitude=69.28, address_group_id=group_id)
    db.session.add(a)
    db.session.commit()
    return a


def _transfer(svc, user, address, qty="2", tryout_id=7):
    return svc.record_tryout_transfer(
        user.id, address.id, Decimal(qty),
        tryout_id=tryout_id, tryout_number="TRY-7",
        by_product={1: Decimal(qty)}, actor_user_id=user.id,
    )


@pytest.fixture
def place(db):
    u = _user(db, "t@example.com", "+998900000001")
    return u, _addr(db, u.id)


@pytest.mark.unit
class TestTryoutTransferBottleSide:
    def test_transfer_writes_one_row_and_moves_balance(self, db, place):
        u, a = place
        row = _transfer(BottleTrackingService(), u, a)
        db.session.commit()
        assert BottleTrackingService.get_place_balance(a.id) == Decimal("2.00")
        assert row.event_type == BottleLedgerEventType.TRYOUT_TRANSFER
        assert row.quantity == Decimal("2")
        assert row.idempotency_key == "tryout_transfer:7"
        meta = row.entry_metadata
        assert meta["tryout_id"] == 7
        assert meta["source"] == "tryout_transfer"
        assert meta["by_product"] == {"1": 2.0}

    def test_transfer_replay_is_one_row(self, db, place):
        u, a = place
        svc = BottleTrackingService()
        first = _transfer(svc, u, a)
        second = _transfer(svc, u, a)
        db.session.commit()
        assert first.id == second.id
        assert BottleLedger.query.filter_by(
            event_type=BottleLedgerEventType.TRYOUT_TRANSFER).count() == 1
        assert BottleTrackingService.get_place_balance(a.id) == Decimal("2.00")

    def test_tag_zero_without_transfer(self, db, place):
        _, a = place
        assert BottleTrackingService.tryout_bottles_in_place(a.id) == Decimal("0")

    def test_tag_equals_transfer(self, db, place):
        u, a = place
        _transfer(BottleTrackingService(), u, a)
        db.session.commit()
        assert BottleTrackingService.tryout_bottles_in_place(a.id) == Decimal("2")

    def test_tag_after_partial_return(self, db, place):
        u, a = place
        svc = BottleTrackingService()
        _transfer(svc, u, a)
        svc.record_bottles_returned(u.id, a.id, Decimal("1"))
        db.session.commit()
        assert BottleTrackingService.tryout_bottles_in_place(a.id) == Decimal("1")

    def test_tag_capped_by_balance(self, db, place):
        u, a = place
        svc = BottleTrackingService()
        _transfer(svc, u, a)
        svc.admin_adjust_balance(u.id, a.id, Decimal("-2"), u.id, "fix")
        db.session.commit()
        assert BottleTrackingService.get_place_balance(a.id) == Decimal("0.00")
        assert BottleTrackingService.tryout_bottles_in_place(a.id) == Decimal("0")

    def test_tag_reads_the_place(self, db):
        u = _user(db, "g@example.com", "+998900000002")
        canonical = CanonicalCustomer(primary_user_id=u.id)
        db.session.add(canonical)
        db.session.commit()
        u.canonical_customer_id = canonical.id
        db.session.commit()
        group = AddressGroup(canonical_customer_id=canonical.id, label="home")
        db.session.add(group)
        db.session.commit()
        a = _addr(db, u.id, group_id=group.id)
        b = _addr(db, u.id, group_id=group.id)
        _transfer(BottleTrackingService(), u, a)
        db.session.commit()
        assert BottleTrackingService.tryout_bottles_in_place(b.id) == Decimal("2")
