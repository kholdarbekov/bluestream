"""The stand-in for "Remove from staff" in the Postgres races (spec 2026-12-16 remove-from-staff; groundwork plan A5).

The action itself does not exist yet. What a race needs of it are its locks and the facts it commits, so
`StandInRemoval` takes the production locks, in the order the action will take them, and writes the departed account.
A race that names a row the stand-in does not take proves nothing about the action: when the action ships, its own
route replaces this class.

`behind_a_removal` and `ahead_of_a_removal` run a request against it in either order; `make_kamol` makes the driver.
"""

from types import SimpleNamespace

from business_app import db
from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from business_app.services.bottle_tracking_service import BottleTrackingService
from business_app.services.van_stock.trip_open import VanStockTripOpen
from shared.enums import UserRole, UserType
from tests.integration.pg_race_harness import double_tap, make_user, tables_waited_on
from tests.integration.trip_unit_builders import trip_driver

REMOVED = (200, {})


class StandInRemoval:
    """Used as `double_tap(owner=StandInRemoval, held_method="take_out")`: held with its locks taken and its writes
    flushed, not committed."""

    @staticmethod
    def take_out(user_id: int) -> None:
        """Every accessory's product row, then his DeliveryPerson row FOR UPDATE (his users row when he has none):
        only FOR UPDATE conflicts with the FOR KEY SHARE a bottle send and an order edit take. Then his users row FOR
        NO KEY UPDATE, read again under it (spec §6.3): a staff-bot login may just have written `staff_roles`. Then he
        holds no role and his delivery profile, if he has one, is off. Flushes, never commits."""
        VanStockTripOpen.lock_accessories()
        BottleTrackingService._lock_delivery_persons([user_id])
        user = db.session.get(User, user_id, with_for_update={"key_share": True}, populate_existing=True)
        profile = DeliveryPerson.query.filter_by(user_id=user_id).one_or_none()
        if profile is not None:
            profile.is_active = False
        user.role = UserRole.CUSTOMER
        user.staff_roles = []
        db.session.flush()

    @staticmethod
    def tap(user_id: int):
        """`call(client)` for `double_tap`: the removal, committed, answered as a route would answer it."""

        def call(_client):
            StandInRemoval.take_out(user_id)
            db.session.commit()
            return SimpleNamespace(status_code=200, get_json=lambda: {})

        return call


def behind_a_removal(pg_app, pg_db, monkeypatch, user_id, second_tap):
    """The removal of `user_id`, held with its locks taken and its writes flushed, against `second_tap`. Returns the
    second's `(status, body)` and the tables it was seen waiting on (None: it never waited)."""
    waited_on = []
    removed, second = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=StandInRemoval,
        held_method="take_out",
        first_tap=StandInRemoval.tap(user_id),
        second_tap=second_tap,
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
        must_wait=False,
    )
    assert removed == REMOVED
    pg_db.session.expire_all()
    return second, (waited_on[0] if waited_on else None)


def ahead_of_a_removal(pg_app, pg_db, monkeypatch, user_id, first_tap, *, held_method, owner=BottleTrackingService):
    """`first_tap`, held right after its first `owner.<held_method>`, against the removal of `user_id`. Returns the
    first's `(status, body)` and the tables the removal was seen waiting on."""
    waited_on = []
    first, removed = double_tap(
        pg_app,
        pg_db,
        monkeypatch,
        owner=owner,
        held_method=held_method,
        first_tap=first_tap,
        second_tap=StandInRemoval.tap(user_id),
        on_waiter_seen=lambda db: waited_on.append(tables_waited_on(db)),
    )
    assert removed == REMOVED
    pg_db.session.expire_all()
    return first, waited_on[0]


def make_kamol(pg_db, profile):
    """A driver with a delivery profile, or one the Operators page made a driver without one; and the table his lock
    is on."""
    if profile == "profile":
        return trip_driver(pg_db, "Kamol", telegram_id="900005101"), "delivery_persons"
    kamol = make_user(pg_db, "+998901255101", role=UserRole.DELIVERY_DRIVER, user_type=UserType.STAFF)
    assert DeliveryPerson.query.filter_by(user_id=kamol.id).count() == 0
    return kamol, "users"
