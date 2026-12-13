"""The one path a saved address's pin moves by (spec 2026-11-18-duplicate-address-guard §6.3).

The customer's move route (`move`), the customer's, the legacy and the admin address update (`edit`) decide "does
the pin change?" here and nowhere else: when it does they go through `change_pin`, else through the plain write,
which never carries a point. `change_pin` asks the zone, then the pin rules (the customer rules, or for staff the
OUTLET rule, spec 2026-11-23 §4.3), then the duplicate question, and hands over to `apply_pin_change`, which locks
every open order to the address and then the address itself, asks the pin rules again under those locks, writes the
address with its move anchor (`move_anchor_after`), and runs the admin address change's own destination-changed
steps on each order: the driver holding the stop is told the pin moved, and the order's history records it.

An outlet-held address's pin moves only with its outlet: the caller passes `outlet=` (the try-out conversion's first
pin; the outlet's Move pin with `OUTLET_REASON`). The outlet row is then locked first, its pin is written with the
address's in the same transaction, and an outlet that no longer holds the address is a 409 `OUTLET_ADDRESS_CHANGED`.

A pin that moves on a place member's address also adds a `move_place_member_pin` event to the place's trail, in the
same transaction (a failing write rolls the move back); the staff and the customer paths record it alike.
"""

from typing import Any, Dict, List, Mapping, Optional, Sequence

from sqlalchemy.exc import InvalidRequestError

from business_app import db
from business_app.models.order import Order
from business_app.models.sales import Outlet
from business_app.models.user import User, UserAddress
from business_app.services.address_guard_service import (
    ADDRESS_DETAIL_FIELDS,
    ADDRESS_LOCATION_FIELDS,
    as_point,
    assert_not_duplicate,
    assert_pin_movable,
    distance_m,
    move_anchor_after,
    pin_changed,
    translated_message,
)
from business_app.services.order_address_change_service import (
    POST_COMMIT_FAILED_EVENT,
    OrderAddressChangeService,
)
from business_app.services.order_schedule_service import OrderScheduleService
from business_app.utils.address_helpers import get_address_line
from business_app.utils.exceptions import ConflictError, NotFoundError
from business_app.utils.geo_validation import ensure_within_delivery_zone
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from business_app.utils.timezone_utils import get_utc_now
from business_app.utils.translations import get_translation


# What each door's address edit may write; the pin in it travels only through `change_pin`. The admin edit and the
# legacy PUT (`PUT /api/v1/addresses/<id>`):
UPDATABLE_FIELDS = (
    "title",
    "full_address",
    "street_address",
    "city",
    "district",
    "postal_code",
    "country",
    "latitude",
    "longitude",
    "is_business",
    "delivery_instructions",
    "landmark",
    "floor_number",
    "apartment_number",
)
# The customer's own edit (`PUT /api/v1/auth/addresses/<id>`, the website and the bot) never wrote the country.
CUSTOMER_UPDATABLE_FIELDS = tuple(field for field in UPDATABLE_FIELDS if field != "country")
_PIN_FIELDS = ("latitude", "longitude")


def _carried(value: Any) -> bool:
    """A body or stored value that says something: not missing, and not blank once stripped."""
    return value is not None and bool(str(value).strip())


class AddressPinService:
    # The history row's fixed internal note, as the subscription move writes "subscription address change".
    CUSTOMER_REASON = "customer moved the address pin"
    ADMIN_REASON = "admin edited the address pin"
    OUTLET_REASON = "admin moved the outlet pin"  # passed only by the outlet's Move pin

    @staticmethod
    def move_fields(address: UserAddress, body: Mapping[str, Any]) -> Dict[str, Any]:
        """What a move writes (the §6.3 table): the pin, as numbers; each part of the written line the body carries;
        and each door detail the saved address lacks. Nothing else: never the title, the default flag, the city or
        the id. The caller has checked that the body carries a placed pin."""
        fields: Dict[str, Any] = {"latitude": float(body["latitude"]), "longitude": float(body["longitude"])}
        for field in ADDRESS_LOCATION_FIELDS:
            if _carried(body.get(field)):
                fields[field] = body[field]
        for field in ADDRESS_DETAIL_FIELDS:
            if not _carried(getattr(address, field)) and _carried(body.get(field)):
                fields[field] = body[field]
        return fields

    @classmethod
    def edit(
        cls,
        address: UserAddress,
        data: Mapping[str, Any],
        *,
        actor: User,
        customer_rules: bool,
        confirm_duplicate: bool,
        fields: Sequence[str] = UPDATABLE_FIELDS,
    ) -> UserAddress:
        """Write an edit body; `fields` is what the caller's door may write (`UPDATABLE_FIELDS`, or
        `CUSTOMER_UPDATABLE_FIELDS` for the customer's own edit). The caller commits."""
        return cls._write(
            address,
            {k: data[k] for k in fields if k in data},
            actor=actor,
            customer_rules=customer_rules,
            confirm_duplicate=confirm_duplicate,
        )

    @classmethod
    def move(
        cls, address: UserAddress, body: Mapping[str, Any], *, actor: User, confirm_duplicate: bool
    ) -> UserAddress:
        """Write a customer's move body (`move_fields`) under the customer pin rules. The caller has checked that the
        body carries a placed pin, and commits."""
        return cls._write(
            address,
            cls.move_fields(address, body),
            actor=actor,
            customer_rules=True,
            confirm_duplicate=confirm_duplicate,
        )

    @classmethod
    def _write(
        cls, address: UserAddress, fields: Dict[str, Any], *, actor: User, customer_rules: bool, confirm_duplicate: bool
    ) -> UserAddress:
        """The one branch every edit and move takes: a pin that changes goes through `change_pin`; anything else is
        the plain write, which never carries a point. A null, invalid or sub-metre point clears or moves nothing:
        written plainly, it would skip every rule, and repeated small steps could walk a pin under a carried order.

        A customer's write (`customer_rules`) that changes the pin or the written line of an address a company
        contract covers is refused (ADDRESS_ON_CONTRACT, spec 2026-12-07 §9 Q2): the contract prices deliveries to
        that place. Its title and door details stay the customer's; staff may change everything."""
        if customer_rules and cls._moves_the_place(address, fields):
            from business_app.services.corporate_contract_service import CorporateContractService

            CorporateContractService.assert_address_not_on_contract(address.id)
        if pin_changed(address, fields):
            return cls.change_pin(
                address, fields, actor=actor, customer_rules=customer_rules, confirm_duplicate=confirm_duplicate
            )
        cls._write_plain(address, fields)
        return address

    @staticmethod
    def _moves_the_place(address: UserAddress, fields: Mapping[str, Any]) -> bool:
        """Does this write change where the address is: its pin, or a part of its written line?"""
        return pin_changed(address, fields) or any(
            field in fields and (fields[field] or None) != (getattr(address, field) or None)
            for field in ADDRESS_LOCATION_FIELDS
        )

    @staticmethod
    def _write_plain(address: UserAddress, fields: Mapping[str, Any]) -> None:
        for field, value in fields.items():
            if field not in _PIN_FIELDS:
                setattr(address, field, value)

    @staticmethod
    def _lock_address(address: UserAddress) -> None:
        """Lock the address row and read it again (the last lock a pin change takes: [outlet,] delivery, order,
        address). A move that committed while this one queued is the pin this one starts from. A row deleted since the
        checks is a 404, as a missing one is at the door."""
        try:
            db.session.refresh(address, with_for_update=True)
        except InvalidRequestError as gone:
            raise NotFoundError(get_translation("api.auth.address_not_found")) from gone

    @staticmethod
    def outlet_address_changed() -> ConflictError:
        """The 409 for an outlet that no longer holds the address whose pin was being moved with it."""
        return ConflictError(
            translated_message(
                "api.admin.outlets.error.address_changed",
                "The outlet's address changed while its pin was being moved. Open the outlet again and retry.",
            ),
            error_code="OUTLET_ADDRESS_CHANGED",
        )

    @classmethod
    def change_pin(
        cls,
        address: UserAddress,
        fields: Dict[str, Any],
        *,
        actor: User,
        customer_rules: bool,
        confirm_duplicate: bool,
        outlet: Optional[Outlet] = None,
        history_reason: Optional[str] = None,
    ) -> UserAddress:
        """Move the address's pin and write `fields`, after the checks in their fixed order: the delivery zone (400),
        the pin rules (400: the customer rules when `customer_rules`; else, unless the outlet holding the address is
        passed as `outlet`, the staff OUTLET rule), the duplicate question (409; `confirm_duplicate` answers only
        that). Callers call it only when `pin_changed(address, fields)`. A half pair is read against the stored other
        half. `outlet` and `history_reason` go to `apply_pin_change`."""
        latitude = fields.get("latitude", address.latitude)
        longitude = fields.get("longitude", address.longitude)
        ensure_within_delivery_zone(latitude, longitude)
        if customer_rules:
            assert_pin_movable(address, latitude, longitude, actor_id=actor.id)
        elif outlet is None:
            assert_pin_movable(address, latitude, longitude, actor_id=actor.id, staff=True)
        assert_not_duplicate(
            address.user_id,
            latitude,
            longitude,
            apartment_number=fields.get("apartment_number", address.apartment_number),
            exclude_address_id=address.id,
            confirmed=confirm_duplicate,
        )
        return cls.apply_pin_change(
            address, fields, actor=actor, customer_rules=customer_rules, outlet=outlet, history_reason=history_reason
        )

    @classmethod
    def apply_pin_change(
        cls,
        address: UserAddress,
        fields: Dict[str, Any],
        *,
        actor: User,
        customer_rules: bool,
        outlet: Optional[Outlet] = None,
        history_reason: Optional[str] = None,
    ) -> UserAddress:
        """Write `fields` and redirect every open order to the moved pin, in one transaction (§6.3 steps 1-7).

        With `outlet` (the outlet holding the address), its row is locked first (spec 2026-11-23 §4.3, ruling R-5a):
        an agent's order at the outlet locks the outlet before its insert takes FOR KEY SHARE on the address
        (`VisitService.place_order`), so locking the address first would deadlock against it. The open orders are
        read after that lock, so an agent order that committed first is redirected too.
        Each open order (status in `ACTIVE_ORDER_STATUSES`, scheduled future orders included) is locked delivery
        first, then order, in ascending id: the lock order of the driver's taps and of the admin move, so they queue
        instead of deadlocking. An order that closed or moved to another address meanwhile is left alone. The address
        row is locked last and read again, so two moves of one address queue even without orders, and the second
        starts from the pin the first wrote: its history, audit, `pin_moved_m` and pin rules read that pin, and a
        second move to the same pin is a no-op. An outlet that no longer holds the address is then a 409
        `OUTLET_ADDRESS_CHANGED`, before the no-op, so a stale outlet is never written. With `customer_rules` the
        customer pin rules are asked again under the locks, so a pickup that committed first refuses the move (400
        `ADDRESS_PIN_WITH_DRIVER`) and nothing is written, and a delivery that committed first is the origin the cap
        is measured from; staff without an outlet are asked the staff OUTLET rule again. The move anchor is decided
        from the row as it was before the move (`move_anchor_after`; a staff change anchors its own pin) and written
        with the pin; a refused move or a no-op writes none. With `outlet`, its pin is written with the address's.
        A move of a place member's address adds the place event in the same transaction.
        The history rows carry `history_reason`, by default `CUSTOMER_REASON` with `customer_rules`, else
        `ADMIN_REASON`.
        After the commit each order's outcome goes through `OrderAddressChangeService.run_post_commit`, and one audit
        event records the address's own move (with the outlet's id when an outlet moved too): the trace of the past
        orders that now show the moved place.
        """
        from business_app.utils.transactions import atomic_transaction, best_effort_step

        if history_reason is None:
            history_reason = cls.CUSTOMER_REASON if customer_rules else cls.ADMIN_REASON
        with_outlet = outlet is not None
        with atomic_transaction():
            if with_outlet:
                outlet = db.session.get(Outlet, outlet.id, with_for_update=True, populate_existing=True)
            open_order_ids = [
                order_id
                for (order_id,) in db.session.query(Order.id)
                .filter(Order.delivery_address_id == address.id, Order.status.in_(ACTIVE_ORDER_STATUSES))
                .order_by(Order.id)
            ]
            locked = []
            for order_id in open_order_ids:
                delivery, order = OrderScheduleService.lock_delivery_then_order(order_id)
                if order.status in ACTIVE_ORDER_STATUSES and order.delivery_address_id == address.id:
                    locked.append((order, delivery))
            cls._lock_address(address)
            if with_outlet and (outlet is None or outlet.address_id != address.id):
                raise cls.outlet_address_changed()
            if not pin_changed(address, fields):
                # A move to this same pin committed while this one waited: nothing moves now, so nothing is
                # recorded, sent or audited, and the rest of `fields` is the plain write. An outlet still holds the
                # address (checked above), so it takes the address's pin.
                cls._write_plain(address, fields)
                if with_outlet:
                    outlet.latitude, outlet.longitude = address.latitude, address.longitude
                return address
            new = as_point(fields.get("latitude", address.latitude), fields.get("longitude", address.longitude))
            facts = None
            if customer_rules:
                facts = assert_pin_movable(address, new.latitude, new.longitude, actor_id=actor.id)
            elif not with_outlet:
                assert_pin_movable(address, new.latitude, new.longitude, actor_id=actor.id, staff=True)
            now = get_utc_now()
            anchor = move_anchor_after(address, facts, new, by_staff=not customer_rules, now=now)
            before = OrderAddressChangeService.snapshot(address)
            old_line = get_address_line(address)
            old = as_point(address.latitude, address.longitude)
            pin_moved_m = round(distance_m(old, new)) if old is not None else None

            for field, value in fields.items():
                setattr(address, field, value)
            # The pin is stored as the point the rules read: a numeric string is written as the number.
            address.latitude, address.longitude = new.latitude, new.longitude
            if anchor is not None:
                address.move_anchor_latitude, address.move_anchor_longitude = anchor.latitude, anchor.longitude
                address.move_anchor_at = anchor.at
            if with_outlet:
                outlet.latitude, outlet.longitude = new.latitude, new.longitude
            if address.address_group_id is not None:
                from business_app.services.customer_link_service import CustomerLinkService

                CustomerLinkService().record_place_member_pin_move(
                    address, actor=actor, pin_moved_m=pin_moved_m, by_staff=not customer_rules
                )

            # Every route row a stop of this address is on, in driver-id order, before the first is written
            # (`RouteOptimizationService.lock_routes`): `destination_changed` locks them one order at a time, in
            # order-id order, which an assignment between two of these drivers takes the other way round.
            from business_app.services.route_optimization_service import RouteOptimizationService

            RouteOptimizationService.lock_routes(
                OrderScheduleService.driver_holding_stop(delivery) for _order, delivery in locked
            )
            outcomes = [
                OrderAddressChangeService.destination_changed(
                    order,
                    delivery,
                    before=before,
                    after=address,
                    old_line=old_line,
                    actor=actor,
                    reason=history_reason,
                    now=now,
                    extra_diff={"pin_moved_m": pin_moved_m},
                )
                for order, delivery in locked
            ]

        for outcome in outcomes:
            OrderAddressChangeService.run_post_commit(outcome)
        best_effort_step(
            POST_COMMIT_FAILED_EVENT,
            None,
            "address_audit",
            cls._log_address_audit,
            address,
            before,
            actor,
            pin_moved_m,
            [outcome.order_id for outcome in outcomes],
            outlet.id if with_outlet else None,
        )
        return address

    @staticmethod
    def _log_address_audit(
        address: UserAddress,
        before: Dict[str, Any],
        actor: User,
        pin_moved_m: Optional[int],
        order_ids: List[int],
        outlet_id: Optional[int],
    ) -> None:
        """After the commit, so only a move that happened is ever recorded (the logger commits). `outlet_id` names
        the outlet whose pin moved with the address."""
        from business_app.utils.audit_logger import AuditEventType, audit_logger

        additional_data = {
            "user_id": address.user_id,
            "actor_id": actor.id,
            "pin_moved_m": pin_moved_m,
            "order_ids": order_ids,
        }
        if outlet_id is not None:
            additional_data["outlet_id"] = outlet_id
        audit_logger.log_event(
            event_type=AuditEventType.USER_UPDATED,
            action="address_pin_moved",
            resource_type="address",
            resource_id=str(address.id),
            old_values=before,
            new_values=OrderAddressChangeService.snapshot(address),
            additional_data=additional_data,
        )
