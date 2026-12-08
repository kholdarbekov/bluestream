"""Schema for moving a try-out's trial bottles onto the customer's normal balance.

New ledger values (`tryout_transfer`, `transfer`) and `ProductTryout.first_order_id`.
"""

from decimal import Decimal

import pytest

from business_app.models.bottle import BottleBalance
from business_app.models.tryout import ProductTryout, TrialContact
from business_app.services.bottle_tracking_service import BottleTrackingService
from shared.enums import BottleLedgerEventType, TryoutBottleLedgerEventType


@pytest.mark.unit
def test_enum_values():
    assert BottleLedgerEventType("tryout_transfer") is BottleLedgerEventType.TRYOUT_TRANSFER
    assert TryoutBottleLedgerEventType("transfer") is TryoutBottleLedgerEventType.TRANSFER


@pytest.mark.unit
def test_first_order_id_round_trip(db, sample_order):
    contact = TrialContact(first_name="Try", phone="+998901112233")
    db.session.add(contact)
    db.session.flush()
    tryout = ProductTryout(trial_contact_id=contact.id, first_order_id=sample_order.id)
    db.session.add(tryout)
    db.session.commit()

    db.session.expire_all()
    reloaded = db.session.get(ProductTryout, tryout.id)
    assert reloaded.first_order.id == sample_order.id
    assert reloaded.to_dict()["first_order_id"] == sample_order.id


@pytest.mark.unit
def test_tryout_transfer_sets_last_delivery_at(db, sample_user, user_address):
    db.session.add(BottleBalance(address_id=user_address.id, balance=Decimal("0.00")))
    db.session.commit()

    BottleTrackingService()._create_ledger_entry_with_status(
        user_id=sample_user.id,
        address_id=user_address.id,
        event_type=BottleLedgerEventType.TRYOUT_TRANSFER,
        quantity=Decimal("2"),
        idempotency_key="tryout_transfer:1",
    )
    db.session.commit()

    balance = BottleBalance.query.filter_by(address_id=user_address.id).one()
    assert balance.last_delivery_at is not None
    assert balance.last_return_at is None
