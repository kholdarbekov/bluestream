"""The duplicate-address guard: the rules, and nothing that writes (spec 2026-11-18-duplicate-address-guard §6.1,
§6.3, §6.5).

- A new address, or an address whose pin moves, is a possible duplicate of a saved one of the same customer when
  `is_possible_duplicate_pair` holds. The save path asks the customer (409 `ADDRESS_POSSIBLE_DUPLICATE`) unless they
  confirmed; the admin suggestions use the same predicate.
- A saved address's pin may move only under the customer pin rules (`pin_move_refusal`): not while an order to it is
  with the driver, not when the place is shared with another customer (another canonical customer: linked phone
  accounts of one person count as one customer, `CustomerLinkService.customer_keys_by_user`), not when an outlet
  holds it, and not further than `ADDRESS_MOVE_MAX_M` from the move origin once it has history. `pin_move_refusals`
  is the same answer for every address of a customer, for `GET /auth/addresses`.
- Staff have one pin rule (spec 2026-11-23 §4.3): an address an outlet holds (`outlets_holding`) keeps its pin with
  the outlet's, so the admin Users page may not move it (`_refusal(staff=True)`, "OUTLET"). It moves only through
  `AddressPinService` with `outlet=`, which writes both pins together. `admin_pin_fields` publishes that same answer
  on the admin address rows.
- The move origin (`move_origin`, spec 2026-11-23 §4.2) is the newer of the pin the address's last delivery was
  stamped with and the address's move anchor; else its current pin; else nothing, and nothing caps the move. Every
  delivery counts, an accessory-only one too (`delivered_order_instants_select`): the driver reached the pin.
- The move anchor (`move_anchor_after`) is what a pin change leaves behind: a staff correction anchors its own pin,
  and a customer's first capped move from the current pin anchors the pin it left, so a walk of short moves is
  closed either way.

`AddressPinService` writes and locks; it asks these rules again under its locks and writes the anchor.

Write paths that never call the guard, by design (spec §6.4). A new write path is checked against this list:
- creating or adopting an outlet's address (`OutletService._adopt_or_create_address`, `OutletService._create_address`):
  R39/R42 already answer "same place" at 150 m, and "which address is this shop" keeps one answer. Moving an
  outlet-held pin is not exempt: it goes through `AddressPinService` with `outlet=`;
- account merge (`CrossPlatformSyncService._transfer_user_references`): it moves existing rows to the surviving
  account and creates no place;
- the route-optimisation geocode fill (`RouteOptimizationService._geocode_missing_addresses`): it fills a missing pin
  from the address's own text, an outlet-held one's too (a legacy pinless outlet address keeps its guessed pin off
  the outlet: a geocoder guess must not become a sales geofence);
- try-out conversion (`TryoutService._upsert_converted_user_address`): it adopts the customer's nearest own address
  instead of asking, never moves an existing pin, and creates with `confirm_duplicate=True`. A pinless address's
  first pin is a staff `change_pin`, with `outlet=` when an outlet holds the address.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from flask import current_app
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from business_app import db
from business_app.models.bottle import BottleBalance
from business_app.models.order import Order
from business_app.models.sales import Outlet
from business_app.models.user import UserAddress
from business_app.services.order_service import OrderService
from business_app.utils.address_helpers import apartments_differ
from business_app.utils.exceptions import ConflictError, ValidationError
from business_app.utils.geo_validation import is_fallback_point
from business_app.utils.helpers import calculate_distance
from business_app.utils.order_timing import delivered_order_instants_select
from business_app.utils.state_validators import ACTIVE_ORDER_STATUSES
from business_app.utils.timezone_utils import ensure_utc_or_none
from business_app.utils.translations import get_translation

logger = logging.getLogger(__name__)

# The written line a move replaces when the body carries it, and the door details it only fills where the saved
# address has none (spec §6.3). Used only by the move operation.
ADDRESS_LOCATION_FIELDS = ("full_address", "street_address", "district")
ADDRESS_DETAIL_FIELDS = ("apartment_number", "floor_number", "delivery_instructions", "landmark")
# The `point_source` values that mean the customer placed the point; `search`, `typed`, a missing or an unknown
# value do not.
PIN_POINT_SOURCES = frozenset({"map_pin", "gps"})
# A pin is unchanged within this many metres: the website and the admin form resend the stored point on every edit.
PIN_CHANGED_TOLERANCE_M = 1.0
MAX_CANDIDATES = 3


@dataclass(frozen=True)
class GuardPoint:
    latitude: float
    longitude: float
    apartment_number: Optional[str] = None


@dataclass(frozen=True)
class _PinFacts:
    """What the pin rules read about one saved address."""

    with_driver_order_number: Optional[str]  # an open order to it that the driver has, else None
    shared_with_another_customer: bool  # its place group holds another customer's address (linked accounts are one)
    holding_outlet: Optional[Tuple[int, str]]  # (id, name) of the outlet that holds it, else None
    has_history: bool  # any order to it, or a bottle balance for it or its place
    # The pin its last delivery was stamped with (raw: None or a fallback point anchors nothing) and when that
    # delivery was, UTC-aware. Loaded only with `with_origin`; else both None.
    last_delivered_pin: Optional[GuardPoint] = None
    last_delivered_at: Optional[datetime] = None


@dataclass(frozen=True)
class AnchorWrite:
    """The move anchor a pin change writes onto the address; all three None clears it."""

    latitude: Optional[float]
    longitude: Optional[float]
    at: Optional[datetime]


def as_point(latitude, longitude, apartment_number=None) -> Optional[GuardPoint]:
    """The pair as a point, or None when either value is missing, not a number (numeric strings count) or not a place
    on Earth: a latitude outside [-90, 90] or a longitude outside [-180, 180], which no distance can be measured to."""
    try:
        point = GuardPoint(float(latitude), float(longitude), apartment_number)
    except (TypeError, ValueError):
        return None
    on_earth = -90.0 <= point.latitude <= 90.0 and -180.0 <= point.longitude <= 180.0  # False for NaN, too
    return point if on_earth else None


def distance_m(a: GuardPoint, b: GuardPoint) -> float:
    return calculate_distance(a.latitude, a.longitude, b.latitude, b.longitude) * 1000


def _is_real_pin(point: Optional[GuardPoint]) -> bool:
    return point is not None and not is_fallback_point(point.latitude, point.longitude)


def is_possible_duplicate_pair(a: GuardPoint, b: GuardPoint) -> bool:
    """The §6.1 rule, pairwise and never chained: neither point is a fallback point, they are within
    `ADDRESS_DUPLICATE_RADIUS_M`, and their apartments are not both known and different. The title decides nothing."""
    return (
        _is_real_pin(a)
        and _is_real_pin(b)
        and distance_m(a, b) <= current_app.config["ADDRESS_DUPLICATE_RADIUS_M"]
        and not apartments_differ(a.apartment_number, b.apartment_number)
    )


# One degree of latitude, and of longitude up to 44 deg N (Tashkent is at ~41.3 N), is at least this many metres.
_MIN_METRES_PER_DEGREE = 80_000.0


def within_duplicate_reach(a: GuardPoint, b: GuardPoint) -> bool:
    """A pre-filter for `is_possible_duplicate_pair` that needs no geodesic: False when the points are further apart
    on either axis than `ADDRESS_DUPLICATE_RADIUS_M` can reach, so the rule refuses them too. It can pass a pair the
    rule then refuses, never drop one the rule accepts. For callers that test many pairs (the suggestions read)."""
    reach_deg = current_app.config["ADDRESS_DUPLICATE_RADIUS_M"] / _MIN_METRES_PER_DEGREE
    return abs(a.latitude - b.latitude) <= reach_deg and abs(a.longitude - b.longitude) <= reach_deg


def possible_duplicates(
    user_id: int, latitude, longitude, *, apartment_number=None, exclude_address_id=None
) -> List[Tuple[UserAddress, int]]:
    """The customer's own saved addresses the point may duplicate, nearest first (ties by id), at most
    `MAX_CANDIDATES`, each with its distance in whole metres. A pinless point, or a pinless saved row, never pairs."""
    point = as_point(latitude, longitude, apartment_number)
    if point is None:
        return []
    query = UserAddress.query.filter(
        UserAddress.user_id == user_id,
        UserAddress.latitude.isnot(None),
        UserAddress.longitude.isnot(None),
    )
    if exclude_address_id is not None:
        query = query.filter(UserAddress.id != exclude_address_id)
    found = []
    for address in query.all():
        saved = as_point(address.latitude, address.longitude, address.apartment_number)
        if saved is not None and is_possible_duplicate_pair(point, saved):
            found.append((distance_m(point, saved), address))
    found.sort(key=lambda pair: (pair[0], pair[1].id))
    return [(address, round(distance)) for distance, address in found[:MAX_CANDIDATES]]


def pin_changed(address: UserAddress, data: Mapping[str, Any]) -> bool:
    """Whether `data` moves the address's pin: a payload point more than `PIN_CHANGED_TOLERANCE_M` from the stored
    one, or any point when none is stored. A half pair is read against the stored other half; a payload without a
    valid point changes nothing."""
    if "latitude" not in data and "longitude" not in data:
        return False
    new = as_point(data.get("latitude", address.latitude), data.get("longitude", address.longitude))
    if new is None:
        return False
    stored = as_point(address.latitude, address.longitude)
    if stored is None:
        return True
    return distance_m(stored, new) > PIN_CHANGED_TOLERANCE_M


def is_placed_pin(point_source: Optional[str], latitude, longitude) -> bool:
    """The customer placed this point (a map pin or their GPS), and it is a real point, not a fallback."""
    return (
        isinstance(point_source, str)
        and point_source in PIN_POINT_SOURCES
        and _is_real_pin(as_point(latitude, longitude))
    )


def _last_deliveries(ids: Sequence[int]) -> Dict[int, Tuple[Optional[GuardPoint], Optional[datetime]]]:
    """`{address_id: (stamped pin, delivered instant)}` of each address's last delivery, in one query: the newest
    row of `delivered_order_instants_select` per address (ties to the higher order id). Only the newest counts: an
    unstamped newest delivery never hands the origin back to an older one."""
    delivered = (
        delivered_order_instants_select()
        .add_columns(
            Order.delivered_pin_latitude.label("pin_latitude"), Order.delivered_pin_longitude.label("pin_longitude")
        )
        .where(Order.delivery_address_id.in_(ids))
        .subquery("delivered")
    )
    rank = (
        func.row_number()
        .over(
            partition_by=delivered.c.delivery_address_id,
            order_by=(delivered.c.delivered_at.desc(), delivered.c.order_id.desc()),
        )
        .label("rank")
    )
    ranked = select(delivered, rank).subquery("ranked")
    rows = db.session.execute(
        select(
            ranked.c.delivery_address_id, ranked.c.pin_latitude, ranked.c.pin_longitude, ranked.c.delivered_at
        ).where(ranked.c.rank == 1)
    )
    return {
        address_id: (as_point(latitude, longitude), ensure_utc_or_none(delivered_at))
        for address_id, latitude, longitude, delivered_at in rows
    }


def outlets_holding(address_ids: Iterable[int]) -> Dict[int, Outlet]:
    """`{address_id: the outlet holding it}` for each of the addresses an outlet holds (`Outlet.address_id`, one
    outlet per address), in one query."""
    ids = list(address_ids)
    if not ids:
        return {}
    return {outlet.address_id: outlet for outlet in Outlet.query.filter(Outlet.address_id.in_(ids))}


def _pin_facts(addresses: Sequence[UserAddress], *, with_origin: bool = False) -> Dict[int, _PinFacts]:
    """The pin rules' facts for every address, one query per fact whatever the number of addresses. `with_origin`
    adds the last delivery (one more query), which only a rule asked with a point needs."""
    if not addresses:
        return {}
    ids = [address.id for address in addresses]
    group_ids = {address.address_group_id for address in addresses if address.address_group_id is not None}

    # With the driver: OrderService's own predicate over the open orders, never a SQL copy of it.
    with_driver: Dict[int, str] = {}
    open_orders = (
        Order.query.options(selectinload(Order.delivery))
        .filter(Order.delivery_address_id.in_(ids), Order.status.in_(ACTIVE_ORDER_STATUSES))
        .order_by(Order.id)
        .all()
    )
    for order in open_orders:
        if OrderService.order_is_with_driver(order):
            with_driver.setdefault(order.delivery_address_id, order.order_number)

    ordered_to = {
        address_id
        for (address_id,) in db.session.query(Order.delivery_address_id)
        .filter(Order.delivery_address_id.in_(ids))
        .distinct()
    }

    # Who is in each place, as customer keys: linked phone accounts of one person are one customer.
    customer_keys: Dict[int, Tuple[str, int]] = {}
    customers_by_group: Dict[int, set] = {}
    if group_ids:
        from business_app.services.customer_link_service import CustomerLinkService  # it imports this module

        members = (
            db.session.query(UserAddress.address_group_id, UserAddress.user_id)
            .filter(UserAddress.address_group_id.in_(group_ids))
            .distinct()
            .all()
        )
        owners = {address.user_id for address in addresses if address.address_group_id is not None}
        customer_keys = CustomerLinkService().customer_keys_by_user(
            owners | {member_user_id for _, member_user_id in members}
        )
        for group_id, member_user_id in members:
            customers_by_group.setdefault(group_id, set()).add(customer_keys[member_user_id])

    holders = outlets_holding(ids)

    balance_scope = BottleBalance.address_id.in_(ids)
    if group_ids:
        balance_scope = or_(balance_scope, BottleBalance.address_group_id.in_(group_ids))
    balance_addresses, balance_groups = set(), set()
    for address_id, group_id in db.session.query(BottleBalance.address_id, BottleBalance.address_group_id).filter(
        balance_scope
    ):
        if address_id is not None:
            balance_addresses.add(address_id)
        if group_id is not None:
            balance_groups.add(group_id)

    last_deliveries = _last_deliveries(ids) if with_origin else {}

    facts: Dict[int, _PinFacts] = {}
    for address in addresses:
        last_delivered_pin, last_delivered_at = last_deliveries.get(address.id, (None, None))
        facts[address.id] = _PinFacts(
            with_driver_order_number=with_driver.get(address.id),
            shared_with_another_customer=address.address_group_id is not None
            and bool(customers_by_group.get(address.address_group_id, set()) - {customer_keys[address.user_id]}),
            holding_outlet=(holders[address.id].id, holders[address.id].name) if address.id in holders else None,
            has_history=(
                address.id in ordered_to
                or address.id in balance_addresses
                or (address.address_group_id is not None and address.address_group_id in balance_groups)
            ),
            last_delivered_pin=last_delivered_pin,
            last_delivered_at=last_delivered_at,
        )
    return facts


def move_origin(address: UserAddress, facts: _PinFacts) -> Tuple[Optional[GuardPoint], str]:
    """Where the customer's move cap is measured from, and why (spec 2026-11-23 §4.2): the newer, by time, of the
    last delivery's stamped pin ("delivered") and the move anchor ("anchor"), each only when a real pin, a tie going
    to the delivery; else the current pin when real ("current"); else `(None, "none")`, and nothing caps the move.
    `facts` must be loaded `with_origin`."""
    delivered = facts.last_delivered_pin if _is_real_pin(facts.last_delivered_pin) else None
    anchor = as_point(address.move_anchor_latitude, address.move_anchor_longitude)
    anchor = anchor if _is_real_pin(anchor) else None
    if delivered is not None and anchor is not None:
        delivered_at = ensure_utc_or_none(facts.last_delivered_at)
        anchor_at = ensure_utc_or_none(address.move_anchor_at)
        if anchor_at is not None and (delivered_at is None or anchor_at > delivered_at):
            return anchor, "anchor"
        return delivered, "delivered"
    if delivered is not None:
        return delivered, "delivered"
    if anchor is not None:
        return anchor, "anchor"
    current = as_point(address.latitude, address.longitude)
    if _is_real_pin(current):
        return current, "current"
    return None, "none"


def move_anchor_after(
    address: UserAddress, facts: Optional[_PinFacts], new: GuardPoint, *, by_staff: bool, now: datetime
) -> Optional[AnchorWrite]:
    """The anchor a pin change to `new` leaves on `address` (read before the move), or None to leave it as it is
    (spec 2026-11-23 §4.2): a staff correction anchors its own pin; a customer's move of an address without history
    clears it; with history, an origin from a delivery or the anchor needs nothing, a move measured from the current
    pin anchors that pin (the lazy anchor), and with no origin at all the first real pin becomes the anchor. Customer
    `facts` must be loaded `with_origin`; staff pass None."""
    if by_staff:
        return AnchorWrite(new.latitude, new.longitude, now)
    if not facts.has_history:
        return AnchorWrite(None, None, None)
    origin, source = move_origin(address, facts)
    if source in ("delivered", "anchor"):
        return None
    if source == "current":
        return AnchorWrite(origin.latitude, origin.longitude, now)
    return AnchorWrite(new.latitude, new.longitude, now)


def _staff_refusal(facts: _PinFacts) -> Optional[str]:
    """The one staff pin rule (spec 2026-11-23 §4.3): "OUTLET" when an outlet holds the address, a pin or not, else
    None. Staff are exempt from WITH_DRIVER, SHARED_PLACE and TOO_FAR."""
    return "OUTLET" if facts.holding_outlet is not None else None


def _refusal(address: UserAddress, facts: _PinFacts, latitude, longitude, *, staff: bool = False) -> Optional[str]:
    """The pin rule that refuses moving the address's pin to the point, else None. With `staff`, the staff rule
    (`_staff_refusal`). Else the §6.3 customer pin rules, in order; the first that matches refuses. TOO_FAR needs the
    new point, history, an origin (`move_origin`, so `facts` loaded `with_origin`), and the point past
    `ADDRESS_MOVE_MAX_M` from it."""
    if staff:
        return _staff_refusal(facts)
    stored = as_point(address.latitude, address.longitude)
    if stored is not None and facts.with_driver_order_number is not None:
        return "WITH_DRIVER"
    if address.address_group_id is not None and facts.shared_with_another_customer:
        return "SHARED_PLACE"
    if facts.holding_outlet is not None:
        return "OUTLET"
    new = as_point(latitude, longitude)
    if new is None or not facts.has_history:
        return None
    origin, _ = move_origin(address, facts)
    if origin is not None and distance_m(origin, new) > current_app.config["ADDRESS_MOVE_MAX_M"]:
        return "TOO_FAR"
    return None


def pin_move_refusal(address: UserAddress, latitude=None, longitude=None) -> Optional[str]:
    """Why the customer may not move this address's pin to the point: "WITH_DRIVER", "SHARED_PLACE", "OUTLET" or
    "TOO_FAR"; None when they may. Without a point, TOO_FAR is never the answer and the origin is never read."""
    with_origin = as_point(latitude, longitude) is not None
    return _refusal(address, _pin_facts([address], with_origin=with_origin)[address.id], latitude, longitude)


def pin_move_refusals(user_id: int) -> Dict[int, Optional[str]]:
    """`pin_move_refusal` without a point for every address of the customer, batched: published on
    `GET /auth/addresses` before the customer acts, so it is never "TOO_FAR"."""
    addresses = UserAddress.query.filter(UserAddress.user_id == user_id).all()
    facts = _pin_facts(addresses)
    return {address.id: _refusal(address, facts[address.id], None, None) for address in addresses}


def admin_pin_fields(addresses: Sequence[UserAddress]) -> Dict[int, Dict[str, Any]]:
    """What the admin address rows publish about moving each pin, before staff act: `pin_move_refusal` ("OUTLET" or
    None: the staff rule, the very answer `assert_pin_movable(staff=True)` raises on) and `pin_outlet` (`{"id",
    "name"}` of the outlet holding it, or None). Batched like `_pin_facts`."""
    facts = _pin_facts(addresses)
    fields: Dict[int, Dict[str, Any]] = {}
    for address in addresses:
        holder = facts[address.id].holding_outlet
        fields[address.id] = {
            "pin_move_refusal": _refusal(address, facts[address.id], None, None, staff=True),
            "pin_outlet": {"id": holder[0], "name": holder[1]} if holder is not None else None,
        }
    return fields


def translated_message(key: str, english: str) -> str:
    """The seeded copy for `key`, or `english` (the seeded `en`) while the key is not seeded: every address-guard
    refusal's message, here and in `address_pin_service`."""
    message = get_translation(key)
    return english if message == key else message


def assert_pin_movable(address: UserAddress, latitude, longitude, *, actor_id: int, staff: bool = False) -> _PinFacts:
    """Raise the pin rule that refuses moving the address's pin to the point (400), else return the facts it read,
    from which the pin write decides its anchor. The customer rules (facts loaded with the origin), or with `staff`
    the staff rule, whose refusal names the outlet holding the address so the admin can open it; it reads no origin,
    since a staff change anchors its own pin (`move_anchor_after`)."""
    facts = _pin_facts([address], with_origin=not staff)[address.id]
    reason = _refusal(address, facts, latitude, longitude, staff=staff)
    if reason is None:
        return facts
    logger.info("[ADDRESS_PIN] refused user=%s address_id=%s reason=%s", actor_id, address.id, reason)
    if staff:
        outlet_id, outlet_name = facts.holding_outlet
        raise ValidationError(
            translated_message(
                "api.admin.addresses.error.pin_outlet",
                "This address belongs to a business outlet, so its pin moves with the outlet. "
                "Open the outlet in Sales → Outlets and move the pin there.",
            ),
            error_code="ADDRESS_PIN_OUTLET",
            details={"reason": reason, "outlet_id": outlet_id, "outlet_name": outlet_name},
        )
    if reason == "WITH_DRIVER":
        raise ValidationError(
            translated_message(
                "api.addresses.error.pin_with_driver",
                "Your order is already on its way to this address. You can move its pin as soon as it's delivered.",
            ),
            error_code="ADDRESS_PIN_WITH_DRIVER",
            details={"reason": reason, "order_number": facts.with_driver_order_number},
        )
    if reason == "SHARED_PLACE":
        raise ValidationError(
            translated_message(
                "api.addresses.error.pin_shared_place",
                "This address is shared with other customers, so our team looks after its pin. "
                "Write to us in Support and we'll move it for you.",
            ),
            error_code="ADDRESS_PIN_SHARED_PLACE",
            details={"reason": reason},
        )
    if reason == "OUTLET":
        raise ValidationError(
            translated_message(
                "api.addresses.error.pin_outlet",
                "This address belongs to a business branch, so our team looks after its pin. "
                "Write to us in Support and we'll move it for you.",
            ),
            error_code="ADDRESS_PIN_OUTLET",
            details={"reason": reason},
        )
    raise ValidationError(
        translated_message(
            "api.addresses.error.move_too_far",
            "That's a new place! Add it as a new address, so each place keeps its own bottle count.",
        ),
        error_code="ADDRESS_MOVE_TOO_FAR",
        details={"reason": reason},
    )


def assert_not_duplicate(
    user_id: int,
    latitude,
    longitude,
    *,
    apartment_number=None,
    exclude_address_id=None,
    confirmed: bool,
    offer_move: bool = False,
) -> None:
    """Ask the duplicate question: 409 `ADDRESS_POSSIBLE_DUPLICATE` naming the candidates, unless there are none or
    the customer confirmed (`confirmed is True`; any other value asks). `move_address_id` is the nearest candidate,
    offered only with `offer_move` and only when its pin may move to the point."""
    candidates = possible_duplicates(
        user_id, latitude, longitude, apartment_number=apartment_number, exclude_address_id=exclude_address_id
    )
    if not candidates:
        return
    if confirmed is True:
        near = ",".join(str(address.id) for address, _ in candidates)
        logger.info("[ADDRESS_DUP] confirmed user=%s near=[%s]", user_id, near)
        return
    from business_app.serializers.address_kind import address_payloads

    nearest = candidates[0][0]
    movable = offer_move and pin_move_refusal(nearest, latitude, longitude) is None
    rows = address_payloads(user_id, [address for address, _ in candidates])
    raise ConflictError(
        translated_message("api.addresses.error.possible_duplicate", "You already have an address saved at this spot."),
        error_code="ADDRESS_POSSIBLE_DUPLICATE",
        details={
            "move_address_id": nearest.id if movable else None,
            "candidates": [{**row, "distance_m": distance} for row, (_, distance) in zip(rows, candidates)],
        },
    )


def take_confirm_flag(body: dict) -> bool:
    """Pop `confirm_duplicate`: only a JSON `true` confirms. It is never stored and never reaches a model."""
    return body.pop("confirm_duplicate", None) is True


def take_point_source(body: dict) -> Optional[str]:
    """Pop `point_source` (`map_pin`, `gps`, `search` or `typed`; never stored). A non-string value is no source."""
    point_source = body.pop("point_source", None)
    return point_source if isinstance(point_source, str) else None
