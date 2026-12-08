"""Try-out side of the first-order transfer (spec 2026-12-08 §1.2 step 2, §1.3–§1.5).

One function moves a try-out's trial bottles onto the customer's normal bottle balance; one helper picks the
address they go to; a manual Convert and a hand-off after conversion both use them.
"""

from decimal import Decimal

import pytest

from business_app.models.bottle import BottleLedger
from business_app.models.customer_link import AddressGroup
from business_app.models.tryout import TryoutBottleLedger, TryoutTask
from business_app.models.user import UserAddress
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.tryout_service import TryoutService
from shared.enums import BottleLedgerEventType, TryoutBottleLedgerEventType, TryoutTaskStatus, TryoutTaskType
from tests.unit.test_tryout_service import _build_payload

# The try-out's pin, a point ~22 m north of it (inside the duplicate radius), and a point kilometres away.
SNAP_LAT, SNAP_LNG = 41.320000, 69.280000
NEAR_LAT, NEAR_LNG = 41.320200, 69.280000
FAR_LAT, FAR_LNG = 41.340000, 69.250000
SNAP_LINE = "12 Sample Street"


@pytest.fixture
def returnable_product(db, sample_product):
    sample_product.is_tryout_eligible = True
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = Decimal("1.00")
    sample_product.stock_quantity = 50
    db.session.commit()
    return sample_product


def _create_tryout(product, actor_id, *, quantity=2, complete_handoff=True, phone=None):
    payload = _build_payload(product.id, quantity=quantity, complete_handoff=complete_handoff)
    payload["address"]["latitude"] = SNAP_LAT
    payload["address"]["longitude"] = SNAP_LNG
    if phone:
        payload["trial_contact"]["phone"] = phone
    return TryoutService.create_tryout(payload, actor_id, source="admin")


def _address(db, user_id, *, line, lat, lng, is_default=False, group_id=None):
    address = UserAddress(
        user_id=user_id,
        title="Saved",
        full_address=line,
        city="Tashkent",
        latitude=lat,
        longitude=lng,
        is_default=is_default,
        address_group_id=group_id,
    )
    db.session.add(address)
    db.session.commit()
    return address


def _pickup_tasks(tryout_id):
    return TryoutTask.query.filter_by(tryout_id=tryout_id, task_type=TryoutTaskType.PICKUP).all()


def _transfer_rows():
    return BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).all()


@pytest.mark.unit
class TestTransferTrialBottles:
    def test_transfer_moves_outstanding_and_closes(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id, quantity=2)
        home = _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)

        moved = TryoutService.transfer_trial_bottles_to_customer(tryout, sample_user.id, home.id, admin_user.id)
        db.session.commit()

        assert moved == Decimal("2")
        assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
        tryout = TryoutService._load_tryout(tryout.id)
        assert TryoutService.get_outstanding_bottles_by_product(tryout) == {}
        pickups = _pickup_tasks(tryout.id)
        assert len(pickups) == 1
        assert pickups[0].status == TryoutTaskStatus.CANCELLED
        assert pickups[0].notes == "Bottles moved to customer balance"
        assert tryout.status.value == "closed"

        (row,) = _transfer_rows()
        (transfer_entry,) = [
            entry
            for entry in tryout.bottle_ledger_entries
            if entry.event_type == TryoutBottleLedgerEventType.TRANSFER
        ]
        assert transfer_entry.units == Decimal("2.00")
        assert transfer_entry.product_id == returnable_product.id
        assert transfer_entry.idempotency_key == f"transfer:tryout:{tryout.id}:product:{returnable_product.id}"
        assert transfer_entry.entry_metadata == {"bottle_ledger_id": row.id}

    def test_transfer_moves_only_outstanding(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id, quantity=3)
        pickup = next(task for task in tryout.tasks if task.task_type == TryoutTaskType.PICKUP)
        tryout = TryoutService.record_pickup(
            pickup.id, [{"product_id": returnable_product.id, "units": Decimal("2")}], admin_user.id
        )
        home = _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)

        moved = TryoutService.transfer_trial_bottles_to_customer(tryout, sample_user.id, home.id, admin_user.id)
        db.session.commit()

        assert moved == Decimal("1")
        assert BottleTrackingService.get_place_balance(home.id) == Decimal("1")

    def test_transfer_twice_moves_once(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id, quantity=2)
        home = _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)

        first = TryoutService.transfer_trial_bottles_to_customer(tryout, sample_user.id, home.id, admin_user.id)
        db.session.commit()
        tryout = TryoutService._load_tryout(tryout.id)
        second = TryoutService.transfer_trial_bottles_to_customer(tryout, sample_user.id, home.id, admin_user.id)
        db.session.commit()

        assert (first, second) == (Decimal("2"), Decimal("0"))
        assert len(_transfer_rows()) == 1
        assert BottleTrackingService.get_place_balance(home.id) == Decimal("2")
        assert (
            TryoutBottleLedger.query.filter_by(
                tryout_id=tryout.id, event_type=TryoutBottleLedgerEventType.TRANSFER
            ).count()
            == 1
        )

    def test_transfer_touches_no_trip(self, db, returnable_product, admin_user, sample_user, delivery_driver):
        session = BottleTrackingService().open_bottle_session(
            delivery_driver.id, bottles_loaded=10, actor_user_id=admin_user.id
        )
        db.session.commit()
        tryout = _create_tryout(returnable_product, admin_user.id, quantity=2, complete_handoff=False)
        handoff = next(task for task in tryout.tasks if task.task_type == TryoutTaskType.HANDOFF)
        tryout = TryoutService.complete_handoff_task(handoff.id, actor_user_id=delivery_driver.id)
        db.session.refresh(session)
        before = (session.bottles_delivered, session.bottles_collected_from_customers)
        home = _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)

        moved = TryoutService.transfer_trial_bottles_to_customer(tryout, sample_user.id, home.id, delivery_driver.id)
        db.session.commit()

        db.session.refresh(session)
        assert moved == Decimal("2")
        assert (session.bottles_delivered, session.bottles_collected_from_customers) == before


@pytest.mark.unit
class TestTryoutPlaceAddress:
    def test_same_place_within_radius_uses_candidate(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id)
        _address(db, sample_user.id, line="Matched line", lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)
        nearby = _address(db, sample_user.id, line="Other line", lat=NEAR_LAT, lng=NEAR_LNG)

        chosen = TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=nearby.id)

        assert chosen == nearby.id

    def test_same_place_via_address_group(self, db, returnable_product, admin_user, sample_user):
        group = AddressGroup(label="office")
        db.session.add(group)
        db.session.commit()
        tryout = _create_tryout(returnable_product, admin_user.id)
        _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True, group_id=group.id)
        other_door = _address(db, sample_user.id, line="Back gate", lat=FAR_LAT, lng=FAR_LNG, group_id=group.id)

        chosen = TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=other_door.id)

        assert chosen == other_door.id

    def test_candidate_elsewhere_uses_matched_address(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id)
        matched = _address(db, sample_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG)
        elsewhere = _address(db, sample_user.id, line="Far away", lat=FAR_LAT, lng=FAR_LNG, is_default=True)

        chosen = TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=elsewhere.id)

        assert chosen == matched.id

    def test_same_written_line_ignores_surrounding_spaces(self, db, returnable_product, admin_user, sample_user):
        """One "same written line" rule for the account match and the candidate check: a line saved with stray
        spaces is the try-out's line, so no second address is added for it."""
        tryout = _create_tryout(returnable_product, admin_user.id)
        padded = _address(db, sample_user.id, line=f"  {SNAP_LINE} ", lat=FAR_LAT, lng=FAR_LNG)
        elsewhere = _address(db, sample_user.id, line="Far away", lat=FAR_LAT + 0.02, lng=FAR_LNG, is_default=True)

        assert TryoutService._matching_account_address(sample_user.id, tryout.address_snapshot, outlet_linked=False) == (
            padded,
            False,
        )
        assert TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=elsewhere.id) == (
            padded.id
        )
        assert TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=padded.id) == (
            padded.id
        )
        assert UserAddress.query.filter_by(user_id=sample_user.id).count() == 2

    def test_other_place_uses_tryout_address_non_default(self, db, returnable_product, admin_user, sample_user):
        tryout = _create_tryout(returnable_product, admin_user.id)
        default = _address(db, sample_user.id, line="Far away", lat=FAR_LAT, lng=FAR_LNG, is_default=True)

        chosen = TryoutService.tryout_place_address_id(tryout, sample_user.id, candidate_address_id=default.id)

        added = db.session.get(UserAddress, chosen)
        assert chosen != default.id
        assert added.user_id == sample_user.id
        assert added.full_address == SNAP_LINE
        assert float(added.latitude) == pytest.approx(SNAP_LAT)
        assert added.is_default is False
        db.session.refresh(default)
        assert default.is_default is True
        assert UserAddress.query.filter_by(user_id=sample_user.id, is_default=True).count() == 1


@pytest.mark.unit
class TestConvertAndLateHandoff:
    def test_manual_convert_moves_bottles_to_converted_address(
        self, db, client, returnable_product, admin_user, sample_user, admin_claim_headers
    ):
        tryout = _create_tryout(returnable_product, admin_user.id, quantity=2, phone=sample_user.phone)
        outstanding = sum(TryoutService.get_outstanding_bottles_by_product(tryout).values(), Decimal("0"))

        response = client.post(f"/api/v1/admin/tryouts/{tryout.id}/convert", headers=admin_claim_headers)

        assert response.status_code == 200, response.get_json()
        body = response.get_json()["data"]
        assert body["conversion"]["user"]["id"] == sample_user.id
        (address,) = UserAddress.query.filter_by(user_id=sample_user.id).all()
        assert outstanding == Decimal("2")
        assert BottleTrackingService.get_place_balance(address.id) == outstanding
        assert body["tryout"]["status"] == "closed"
        assert all(task.status == TryoutTaskStatus.CANCELLED for task in _pickup_tasks(tryout.id))

    def test_handoff_after_convert_moves_bottles_and_no_pickup_task(
        self, db, client, returnable_product, admin_user, sample_user, admin_claim_headers
    ):
        tryout = _create_tryout(
            returnable_product, admin_user.id, quantity=2, complete_handoff=False, phone=sample_user.phone
        )
        response = client.post(f"/api/v1/admin/tryouts/{tryout.id}/convert", headers=admin_claim_headers)
        assert response.status_code == 200, response.get_json()
        (address,) = UserAddress.query.filter_by(user_id=sample_user.id).all()
        assert BottleTrackingService.get_place_balance(address.id) == Decimal("0")

        handoff = TryoutTask.query.filter_by(tryout_id=tryout.id, task_type=TryoutTaskType.HANDOFF).one()
        tryout = TryoutService.complete_handoff_task(handoff.id, actor_user_id=admin_user.id)

        assert BottleTrackingService.get_place_balance(address.id) == Decimal("2")
        assert _pickup_tasks(tryout.id) == []
        assert TryoutService.get_outstanding_bottles_by_product(tryout) == {}
        assert tryout.status.value == "closed"


@pytest.mark.unit
class TestLateHandoffAtomicAndOneTally:
    def _converted_unhanded_tryout(self, client, product, admin_user, sample_user, headers):
        tryout = _create_tryout(product, admin_user.id, quantity=2, complete_handoff=False, phone=sample_user.phone)
        response = client.post(f"/api/v1/admin/tryouts/{tryout.id}/convert", headers=headers)
        assert response.status_code == 200, response.get_json()
        return tryout

    def test_late_handoff_adding_the_address_is_one_transaction(
        self, db, client, returnable_product, admin_user, sample_user, admin_claim_headers, monkeypatch
    ):
        tryout = self._converted_unhanded_tryout(
            client, returnable_product, admin_user, sample_user, admin_claim_headers
        )
        # The account's address no longer matches the try-out: the hand-off must add the try-out's address.
        (converted_address,) = UserAddress.query.filter_by(user_id=sample_user.id).all()
        converted_address.full_address, converted_address.latitude, converted_address.longitude = (
            "Moved elsewhere",
            FAR_LAT,
            FAR_LNG,
        )
        db.session.commit()
        stock_before = returnable_product.stock_quantity
        handoff = TryoutTask.query.filter_by(tryout_id=tryout.id, task_type=TryoutTaskType.HANDOFF).one()
        handoff_id = handoff.id

        def refuse(*_args):
            raise RuntimeError("transfer failed")

        monkeypatch.setattr(TryoutService, "transfer_trial_bottles_to_customer", staticmethod(refuse))
        with pytest.raises(RuntimeError):
            TryoutService.complete_handoff_task(handoff_id, actor_user_id=admin_user.id)
        db.session.rollback()

        assert [a.id for a in UserAddress.query.filter_by(user_id=sample_user.id).all()] == [converted_address.id]
        assert db.session.get(TryoutTask, handoff_id).status != TryoutTaskStatus.COMPLETED
        db.session.refresh(returnable_product)
        assert returnable_product.stock_quantity == stock_before
        assert TryoutBottleLedger.query.filter_by(tryout_id=tryout.id).count() == 0

    def test_late_handoff_by_driver_tallies_the_trip_once(
        self, db, client, returnable_product, admin_user, sample_user, admin_claim_headers, delivery_driver
    ):
        session = BottleTrackingService().open_bottle_session(
            delivery_driver.id, bottles_loaded=10, actor_user_id=admin_user.id
        )
        db.session.commit()
        tryout = self._converted_unhanded_tryout(
            client, returnable_product, admin_user, sample_user, admin_claim_headers
        )
        handoff = TryoutTask.query.filter_by(tryout_id=tryout.id, task_type=TryoutTaskType.HANDOFF).one()

        TryoutService.complete_handoff_task(handoff.id, actor_user_id=delivery_driver.id)

        db.session.refresh(session)
        (address,) = UserAddress.query.filter_by(user_id=sample_user.id).all()
        assert BottleTrackingService.get_place_balance(address.id) == Decimal("2")
        assert (session.bottles_delivered, session.bottles_collected_from_customers) == (2, 0)
