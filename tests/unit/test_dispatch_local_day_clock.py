"""The dispatch board's "today" is the operator-local day, whatever the wall clock says.

`DispatchService.today()` reads `datetime.now(<DISPLAY_TIMEZONE>)`. Tests that build "today" with the host's
`date.today()` (UTC in the container) disagree with it between 00:00 and 05:00 Tashkent, when the UTC date is
still yesterday. This pins the very clock the service reads to a daytime instant and to a 00:30-local instant
and asserts an order placed "now" lands on `DispatchService.today()`'s board in both.
"""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from business_app.models.user import UserAddress
from business_app.services import dispatch_service
from business_app.services.dispatch_service import DispatchService
from shared.enums import OrderStatus

# 08:00Z = 13:00 Tashkent (same UTC and local date); 19:30Z = 00:30 NEXT local day (UTC date is behind).
PINNED_INSTANTS = [
    pytest.param(datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc), id="daytime-13:00-local"),
    pytest.param(datetime(2026, 12, 1, 19, 30, tzinfo=timezone.utc), id="00:30-local-utc-date-behind"),
]


def _pin(frozen_utc):
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen_utc.astimezone(tz) if tz else frozen_utc.replace(tzinfo=None)

    return patch.object(dispatch_service, "datetime", _Frozen)


@pytest.mark.parametrize("frozen", PINNED_INSTANTS)
def test_an_order_placed_now_is_on_the_local_todays_board(db, sample_user, sample_order, frozen):
    with _pin(frozen):
        address = UserAddress(
            user_id=sample_user.id, full_address="Chilonzor 12", city="Tashkent", latitude=41.31, longitude=69.25
        )
        db.session.add(address)
        db.session.flush()
        order = sample_order.__class__(
            user_id=sample_user.id,
            order_number="ORD-CLOCK-PIN",
            total_amount=sample_order.total_amount,
            status=OrderStatus.CONFIRMED,
            payment_method=sample_order.payment_method,
            delivery_address_id=address.id,
            delivery_date=DispatchService.today(),
        )
        db.session.add(order)
        db.session.flush()

        today = DispatchService.today()
        orders = DispatchService.get_snapshot(today)["orders"]

        assert today.isoformat() == ("2026-12-01" if frozen.hour == 8 else "2026-12-02")
        assert order.id in [o["order_id"] for o in orders]
