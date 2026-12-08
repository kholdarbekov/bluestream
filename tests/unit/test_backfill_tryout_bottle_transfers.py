"""Backfill of try-outs converted before the first-order transfer existed (spec 2026-12-08 §1.8).

Drives the script's real `plan_backfill` / `run` against real try-outs; nothing is re-implemented here.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from business_app.models.bottle import BottleLedger
from business_app.models.order import Order
from business_app.models.shared_place_case import SharedPlaceCase
from business_app.models.tryout import ProductTryout
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.tryout_service import TryoutService
from scripts.backfill_tryout_bottle_transfers import plan_backfill, run
from shared.enums import BottleLedgerEventType, OrderStatus, TryoutOutcome, UserRole, UserType
from tests.unit.test_tryout_transfer_service import (
    SNAP_LAT,
    SNAP_LNG,
    _address,
    _create_tryout,
    returnable_product,  # noqa: F401  (fixture)
)

SNAP_LINE = "12 Sample Street"


def _customer(db, phone):
    user = User(
        phone=phone,
        password_hash="x",
        first_name="Back",
        last_name="Fill",
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
    )
    db.session.add(user)
    db.session.commit()
    return user


def _order(db, user, number):
    order = Order(
        user_id=user.id,
        order_number=number,
        status=OrderStatus.DELIVERED,
        subtotal=Decimal("1000"),
        delivery_fee=Decimal("0"),
        discount_amount=Decimal("0"),
        loyalty_discount=Decimal("0"),
        total_amount=Decimal("1000"),
    )
    db.session.add(order)
    db.session.commit()
    return order


def _converted_before_feature(db, product, admin_id, user):
    """A try-out converted the old way: linked to the account, bottles left on the try-out's own book."""
    tryout = _create_tryout(product, admin_id, quantity=2, phone=user.phone)
    tryout.converted_user_id = user.id
    tryout.converted_at = datetime.now(UTC) - timedelta(days=3)
    tryout.outcome = TryoutOutcome.CONVERTED
    db.session.commit()
    return tryout


def _ids(rows):
    return [row["tryout_id"] for row in rows]


@pytest.mark.unit
class TestTryoutTransferBackfill:
    def test_plan_sorts_each_tryout_into_its_bucket(self, db, returnable_product, admin_user):  # noqa: F811
        clean_user = _customer(db, "+998901110001")
        settled_user = _customer(db, "+998901110002")
        ordered_user = _customer(db, "+998901110003")
        clean = _converted_before_feature(db, returnable_product, admin_user.id, clean_user)
        settled = _converted_before_feature(db, returnable_product, admin_user.id, settled_user)
        home = _address(db, settled_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)
        db.session.add(
            BottleLedger(
                user_id=settled_user.id,
                address_id=home.id,
                event_type=BottleLedgerEventType.RETURN_ON_DELIVERY,
                quantity=Decimal("-1"),
                balance_after=Decimal("-1"),
                occurred_at=datetime.now(UTC),
                idempotency_key="test:return:settled",
            )
        )
        unconverted = _create_tryout(returnable_product, admin_user.id, quantity=2, phone=ordered_user.phone)
        _order(db, ordered_user, "ORD-BF-1")
        db.session.commit()

        plan = plan_backfill()

        assert set(plan) == {"transfer", "skipped_maybe_settled", "report_unconverted_with_orders"}
        assert _ids(plan["transfer"]) == [clean.id]
        assert plan["transfer"][0]["units"] == 2.0
        assert plan["transfer"][0]["user_id"] == clean_user.id
        assert _ids(plan["skipped_maybe_settled"]) == [settled.id]
        assert plan["skipped_maybe_settled"][0]["reasons"] == ["bottle_return_since_conversion"]
        assert _ids(plan["report_unconverted_with_orders"]) == [unconverted.id]

    def test_shared_place_case_on_an_order_skips(self, db, returnable_product, admin_user):  # noqa: F811
        user = _customer(db, "+998901110004")
        tryout = _converted_before_feature(db, returnable_product, admin_user.id, user)
        home = _address(db, user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)
        order = _order(db, user, "ORD-BF-2")
        db.session.add(
            SharedPlaceCase(
                order_id=order.id,
                address_id=home.id,
                returned_qty=1,
                place_balance_before=Decimal("0"),
                candidates=[],
            )
        )
        db.session.commit()

        plan = plan_backfill()

        assert plan["transfer"] == []
        assert _ids(plan["skipped_maybe_settled"]) == [tryout.id]
        assert plan["skipped_maybe_settled"][0]["reasons"] == ["shared_place_case"]

    def test_dry_run_writes_nothing(self, db, returnable_product, admin_user):  # noqa: F811
        user = _customer(db, "+998901110005")
        _converted_before_feature(db, returnable_product, admin_user.id, user)

        result = run(apply=False)

        assert result["applied"] is False
        assert len(result["transfer"]) == 1
        assert BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).count() == 0

    def test_apply_moves_only_clean_ones_and_is_idempotent(self, db, returnable_product, admin_user):  # noqa: F811
        clean_user = _customer(db, "+998901110006")
        settled_user = _customer(db, "+998901110007")
        clean = _converted_before_feature(db, returnable_product, admin_user.id, clean_user)
        settled = _converted_before_feature(db, returnable_product, admin_user.id, settled_user)
        home = _address(db, settled_user.id, line=SNAP_LINE, lat=SNAP_LAT, lng=SNAP_LNG, is_default=True)
        db.session.add(
            BottleLedger(
                user_id=settled_user.id,
                address_id=home.id,
                event_type=BottleLedgerEventType.STANDALONE_COLLECTION,
                quantity=Decimal("-1"),
                balance_after=Decimal("-1"),
                occurred_at=datetime.now(UTC),
                idempotency_key="test:collect:settled",
            )
        )
        db.session.commit()

        first = run(apply=True)

        assert first["applied"] is True
        assert [row["tryout_id"] for row in first["moved"]] == [clean.id]
        assert first["failed"] == []
        rows = BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).all()
        assert [(row.user_id, row.quantity) for row in rows] == [(clean_user.id, Decimal("2.00"))]
        assert BottleTrackingService.get_place_balance(rows[0].address_id) == Decimal("2")
        settled = db.session.get(ProductTryout, settled.id)
        assert TryoutService.get_outstanding_bottles_by_product(settled) != {}

        second = run(apply=True)

        assert second["moved"] == []
        assert second["transfer"] == []
        assert BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).count() == 1


@pytest.mark.unit
class TestBackfillFailureIsolation:
    @pytest.fixture
    def two_clean(self, db, returnable_product, admin_user):  # noqa: F811
        first = _converted_before_feature(db, returnable_product, admin_user.id, _customer(db, "+998901110008"))
        second = _converted_before_feature(db, returnable_product, admin_user.id, _customer(db, "+998901110009"))
        return first.id, second.id

    @pytest.fixture
    def first_fails(self, monkeypatch, two_clean):
        real = TryoutService.tryout_place_address_id

        def flaky(tryout, user_id, *args, **kwargs):
            if tryout.id == two_clean[0]:
                raise RuntimeError("boom")
            return real(tryout, user_id, *args, **kwargs)

        monkeypatch.setattr(TryoutService, "tryout_place_address_id", staticmethod(flaky))

    def test_one_failure_does_not_block_the_rest(self, db, two_clean, first_fails):
        first_id, second_id = two_clean

        result = run(apply=True)

        assert [row["tryout_id"] for row in result["failed"]] == [first_id]
        assert "boom" in result["failed"][0]["error"]
        assert [row["tryout_id"] for row in result["moved"]] == [second_id]
        rows = BottleLedger.query.filter_by(event_type=BottleLedgerEventType.TRYOUT_TRANSFER).all()
        assert [row.user_id for row in rows] == [db.session.get(ProductTryout, second_id).converted_user_id]
        failed = db.session.get(ProductTryout, first_id)
        assert sum(TryoutService.get_outstanding_bottles_by_product(failed).values(), Decimal("0")) == Decimal("2")
        assert not [e for e in failed.bottle_ledger_entries if e.event_type.value == "transfer"]

    def test_cli_exits_one_and_names_failures_on_stderr(self, db, two_clean, first_fails, capsys):
        from scripts.backfill_tryout_bottle_transfers import main

        status = main(["--apply"])

        captured = capsys.readouterr()
        assert status == 1
        assert f"{two_clean[0]}" in captured.err and "FAILED" in captured.err
        assert '"failed"' in captured.out

    def test_cli_exits_zero_on_clean_dry_run(self, db, two_clean, capsys):
        from scripts.backfill_tryout_bottle_transfers import main

        assert main([]) == 0
        assert capsys.readouterr().err == ""
