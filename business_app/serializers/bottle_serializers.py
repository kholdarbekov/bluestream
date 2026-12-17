"""Serializers for returnable bottle tracking models."""

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError

from shared.enums import DriverBottleTransferStatus
from shared.staff_constants import BOTTLE_RETURN_COLUMN_CEILING, MAX_BOTTLES_PER_SESSION

if TYPE_CHECKING:
    from business_app.services.bottle_tracking_service import ReturnableLineHead, TripLine, TripLines, TripMenu


# ------------------------------------------------------------------
# Pydantic request models
# ------------------------------------------------------------------


# The config EVERY bottle body that carries a `float` reads — one name, so the
# refusal cannot be half-applied.
#
# `allow_inf_nan: False` is NOT boilerplate. Python's own `json` parser accepts
# the BARE `NaN` / `Infinity` / `-Infinity` literals, and pydantic's default
# `float` happily carries them through — so without this a non-finite bottle
# quantity/amount reaches the DATABASE, where Postgres `numeric` ACCEPTS 'NaN'
# and the place's stored balance is poisoned permanently (`reconcile_balance`
# re-writes the same poison, because the ledger sum is non-finite too). This is
# the request boundary; `BottleTrackingService._as_decimal` carries the same
# refusal as the SSOT backstop for every non-HTTP caller.
#
# It was ONE `model_config` short of covering the shape it was written for: the
# three admin place-writes had it and `BottleCollectionRequest` — the same
# `quantity: float`, the driver's doorstep pickup — did not. Named for the
# FIELD rather than for the admin route so the next float body reaches for it,
# and swept by tests/unit/test_bottle_request_bodies_refuse_non_finite.py so a
# body that forgets is a failure rather than a reading exercise.
_FINITE_QUANTITY_CONFIG = {
    "alias_generator": to_camel,
    "populate_by_name": True,
    "allow_inf_nan": False,
}


# `user_id` is OPTIONAL on all three admin place-write bodies below: an admin
# adjusts a PLACE, not a member (there is no coworker selection anywhere), so
# the service derives the audit attribution from the place's representative
# address. It stays accepted — not forbidden — for callers that still name one.
class BottleAdjustmentRequest(BaseModel):
    user_id: Optional[int] = None
    address_id: int
    adjustment: float
    notes: str
    # Optional: the driver whose open trip counts it (+N delivered, -N empties collected); absent, the place only.
    driver_user_id: Optional[int] = None
    # Optional: one per dialog opening, so a double-click records once. The route validates and namespaces it
    # (`BottleTrackingService.compose_client_idempotency_key("adjust", ...)`: 8-64 of A-Z a-z 0-9 _ -).
    idempotency_key: Optional[str] = Field(None, max_length=255)

    model_config = _FINITE_QUANTITY_CONFIG


class BottleInitialBalanceRequest(BaseModel):
    user_id: Optional[int] = None
    address_id: int
    quantity: float
    notes: Optional[str] = None

    model_config = _FINITE_QUANTITY_CONFIG


class BottleFineCreateRequest(BaseModel):
    user_id: Optional[int] = None
    address_id: int
    quantity: float
    fine_amount: float
    notes: Optional[str] = None

    model_config = _FINITE_QUANTITY_CONFIG


class BottleFineUpdateRequest(BaseModel):
    action: str = Field(..., pattern=r"^(waive|mark_paid)$")
    notes: Optional[str] = None

    model_config = {"alias_generator": to_camel, "populate_by_name": True}


class BottleCollectionRequest(BaseModel):
    # A float quantity, so it reads the shared config for the same reason the
    # place-writes above do — a bare `NaN` / `Infinity` off the wire must not
    # reach `BottleTrackingService.record_standalone_collection`.
    customer_id: int
    address_id: int
    quantity: float
    notes: Optional[str] = None

    model_config = _FINITE_QUANTITY_CONFIG


class TripUnitLoad(BaseModel):
    """One counted one-way product (e.g. 10 L water) and how many of it: a line of a trip body's `units`."""

    product_id: int
    quantity: int = Field(..., ge=0, le=MAX_BOTTLES_PER_SESSION)

    model_config = {"alias_generator": to_camel, "populate_by_name": True}


class HandoverLine(BaseModel):
    """One box of the handover count at a trip's open on a van (spec 2026-11-18 §6.18): an accessory and the units
    the opener counted on the van. Blind: each box may be 0."""

    product_id: int
    counted: int = Field(..., ge=0, le=MAX_BOTTLES_PER_SESSION)

    model_config = {"alias_generator": to_camel, "populate_by_name": True}


class TripUnitCount(BaseModel):
    """`TripUnitLoad` with the storage bound (`BOTTLE_RETURN_COLUMN_CEILING`) of the 18.9 L count it goes beside: a line
    of a body that counts what came back, such as the close's `units_returned`."""

    product_id: int
    quantity: int = Field(..., ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)

    model_config = {"alias_generator": to_camel, "populate_by_name": True}


def _distinct_products(
    lines: List[Union[TripUnitLoad, TripUnitCount, HandoverLine]],
) -> List[Union[TripUnitLoad, TripUnitCount, HandoverLine]]:
    """A body's `units` name each product once (`field_validator` on every body that carries them)."""
    seen = set()
    for line in lines:
        if line.product_id in seen:
            # A custom error carries no exception object, so the 400 body stays JSON.
            raise PydanticCustomError(
                "trip_units_duplicate",
                "Product {product_id} is listed twice; give each product once.",
                {"product_id": line.product_id},
            )
        seen.add(line.product_id)
    return lines


def unit_counts(lines: List[Union[TripUnitLoad, TripUnitCount]]) -> Dict[int, int]:
    """A body's `units` as the service takes them: `{product_id: quantity}`."""
    return {line.product_id: line.quantity for line in lines}


# The old bodies' list fields. Each defaults to `[]`, so one counts as sent only when it is not empty.
_OLD_LIST_FIELDS = frozenset({"units", "units_returned", "resolved_units"})


def _one_trip_shape(
    model: BaseModel,
    new_fields: Tuple[str, ...],
    old_fields: Tuple[str, ...],
    *,
    neither: Optional[str] = None,
) -> str:
    """THE shape of a trip body (spec 2026-11-25 §6.4): `"lines"` when it sends a new field, `"legacy"` when it sends an
    old one, refused when it sends both (`trip_lines_mixed`).

    A field is sent when it is in `model_fields_set` with a value other than `null`; an old list field
    (`_OLD_LIST_FIELDS`) also needs a line, while a new `lines` counts even when `[]`. A body that sends neither is
    refused (`trip_lines_missing`) unless the caller names the shape it takes for one (`neither`). Every trip request
    model calls this from its `model_validator(mode="after")` and keeps the answer in `_shape`.
    """

    def sent(name: str) -> bool:
        value = getattr(model, name)
        if name not in model.model_fields_set or value is None:
            return False
        return bool(value) if name in _OLD_LIST_FIELDS else True

    new = any(sent(name) for name in new_fields)
    old = any(sent(name) for name in old_fields)
    if new and old:
        raise PydanticCustomError("trip_lines_mixed", "Send lines, or the old fields, never both")
    if new:
        return "lines"
    if old:
        return "legacy"
    if neither is None:
        raise PydanticCustomError("trip_lines_missing", "Send lines, or the old fields")
    return neither


class DriverBottleSessionOpenRequest(BaseModel):
    """A trip's load: `lines` (one `{product_id, quantity}` per line of the Load screen's `lines`), or the old body,
    `bottles_loaded` plus `units` (the running staff bot's, kept for the restart window). Never both
    (`_one_trip_shape`). Either shape may add `vehicle_id` (the van it opens on, one of the Load screen's `vehicles`)
    and `handover_lines` (`[{product_id, counted}]`, the van row's `handover_count_products`, each product once).
    The route hands `lines` to the service as sent, which sorts them by today's returnability under the trips-table
    lock (`BottleTrackingService._split_lines`)."""

    # `le=` is the SAME rule the staff bot enforces at the keypad, read from the
    # same name — the bot's refusal is only advice until the boundary carries
    # it too. Without it a direct API call, a replayed request or any future
    # client puts an unbounded count on `DriverBottleSession.bottles_loaded`, a
    # 4-byte PostgreSQL integer, and the write dies as a DataError 500. Each
    # `lines` quantity carries the same bound (`TripUnitLoad`).
    # Each number may be 0: a load of nothing at all is refused by the service's one empty-load rule
    # (`BottleTrackingService._assert_load_not_empty`), never here.
    bottles_loaded: Optional[int] = Field(None, ge=0, le=MAX_BOTTLES_PER_SESSION)
    units: List[TripUnitLoad] = []
    lines: Optional[List[TripUnitLoad]] = None
    notes: Optional[str] = None
    vehicle_id: Optional[int] = None
    handover_lines: Optional[List[HandoverLine]] = None

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("units", "lines", "handover_lines")
    @classmethod
    def _one_line_per_product(cls, lines):
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _one_shape(self):
        self._shape = _one_trip_shape(self, ("lines",), ("bottles_loaded", "units"))
        if self._shape == "legacy" and self.bottles_loaded is None:
            raise PydanticCustomError("trip_bottles_loaded_missing", "bottlesLoaded goes with units")
        return self


class DriverBottleSessionCloseRequest(BaseModel):
    """A trip's close: `lines` (one `{product_id, quantity}` per line of the session payload's `lines`; the
    returnable line's quantity is the one combined count of full bottles and empties), or the old body,
    `bottles_returned_to_warehouse` (that combined count) plus `units_returned` (the running staff bot's). Never both
    (`_one_trip_shape`). Both write the same columns. The route hands `lines` to the service as sent, which sorts them
    by the trip's own lines under its lock (`BottleTrackingService._split_lines`) and refuses a close that leaves a
    line out (BOTTLE_SESSION_RETURN_INCOMPLETE)."""

    # `le=` is a STORAGE bound, not a business one — see
    # `BOTTLE_RETURN_COLUMN_CEILING`. Over-returning is legitimate here (the
    # load plus every empty collected at a door comes back through this field),
    # so nothing plausible is refused; what is refused is a count
    # `DriverBottleSession.bottles_returned_to_warehouse` — a 4-byte PostgreSQL
    # integer — cannot hold, which the bot answers at the keypad and which
    # otherwise reaches a direct API caller as a DataError 500. Every number of
    # either body carries it (`TripUnitCount` for each line).
    bottles_returned_to_warehouse: Optional[int] = Field(None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    units_returned: List[TripUnitCount] = []
    lines: Optional[List[TripUnitCount]] = None
    notes: Optional[str] = None

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("units_returned", "lines")
    @classmethod
    def _one_line_per_product(cls, lines: Optional[List[TripUnitCount]]) -> Optional[List[TripUnitCount]]:
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _one_shape(self):
        self._shape = _one_trip_shape(self, ("lines",), ("bottles_returned_to_warehouse", "units_returned"))
        if self._shape == "legacy" and self.bottles_returned_to_warehouse is None:
            raise PydanticCustomError(
                "trip_bottles_returned_missing", "bottlesReturnedToWarehouse goes with unitsReturned"
            )
        return self


class AdminForceCloseSessionRequest(BaseModel):
    """The office's force-close: the driver's close bodies, either shape (`_one_trip_shape`), where a line left out
    is 0 returned. A body with neither is the new shape with zeros. The old body's `bottles_returned_to_warehouse`
    is 0 when only `units_returned` is sent (as before)."""

    # Same column, same width, same bound: an admin force-closing an abandoned
    # session writes `bottles_returned_to_warehouse` too, and leaving this one
    # unbounded would keep the 500 alive for the admin UI after the driver's
    # path was fixed.
    bottles_returned_to_warehouse: Optional[int] = Field(None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    units_returned: Optional[List[TripUnitCount]] = None
    lines: Optional[List[TripUnitCount]] = None
    reason: str

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("units_returned", "lines")
    @classmethod
    def _one_line_per_product(cls, lines: Optional[List[TripUnitCount]]) -> Optional[List[TripUnitCount]]:
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _one_shape(self):
        self._shape = _one_trip_shape(
            self, ("lines",), ("bottles_returned_to_warehouse", "units_returned"), neither="lines"
        )
        return self


# Every transfer count below lands in a 4-byte PostgreSQL integer (the transfer row and the sessions' transfer
# counters), so each count field carries the same STORAGE bound as the return count, `BOTTLE_RETURN_COLUMN_CEILING`:
# it refuses no count a truck could carry, only a typo (a phone number in a quantity box) that would otherwise reach
# the write as a DataError 500. The bound belongs to the field, so every body that carries one of these counts names it.


class DriverBottleTransferCreateRequest(BaseModel):
    """A hand-off of full bottles, empties and one-way units (spec 2026-11-09 T1, 2026-11-18 §6.7, 2026-11-25 §6.4):
    the numbers, or `send_all`.

    The numbers come in one of two shapes, never both (`_one_trip_shape`): `lines` (one `{product_id, quantity}` per
    water line of the sender's trip they send some of; the returnable product's line is the full bottles) plus
    `empty_quantity`, or the old body, `full_quantity` plus `units` (one-way lines only) plus `empty_quantity`. A line
    left out sends none; a body with neither is the old shape. The route hands `lines` to the service as sent, which
    sorts them by the sender's trip's own lines under its lock (`BottleTrackingService._split_lines`). `quantity` is
    an older staff_bot's body (full bottles only), kept for the restart window (spec "Old data in flight"): it is read
    as `full_quantity`. The backend decides "nothing to send" and each line's cap.
    """

    receiver_driver_id: int
    full_quantity: int = Field(default=0, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    empty_quantity: int = Field(default=0, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    units: List[TripUnitCount] = []
    lines: Optional[List[TripUnitCount]] = None
    send_all: bool = False
    quantity: Optional[int] = Field(default=None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    notes: Optional[str] = None

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("units", "lines")
    @classmethod
    def _one_line_per_product(cls, lines: Optional[List[TripUnitCount]]) -> Optional[List[TripUnitCount]]:
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _one_way_to_send(self):
        self._shape = _one_trip_shape(self, ("lines",), ("full_quantity", "quantity", "units"), neither="legacy")
        if self.send_all and self.lines:
            raise PydanticCustomError("transfer_send_all_mixed", "sendAll sends everything; give no amounts with it")
        if self.quantity is not None:
            if self.full_quantity or self.empty_quantity or self.send_all:
                # A custom error carries no exception object, so the 400 body stays JSON.
                raise PydanticCustomError("transfer_legacy_mixed", "quantity is the old name for fullQuantity")
            self.full_quantity = self.quantity
        if self.send_all and (self.full_quantity or self.empty_quantity or self.units):
            raise PydanticCustomError("transfer_send_all_mixed", "sendAll sends everything; give no amounts with it")
        return self


class DriverBottleTransferConfirmRequest(BaseModel):
    """The receiver's count (spec 2026-11-18 §6.7 "Counting", 2026-11-25 §6.4): `confirm_as_declared`, or other
    numbers.

    Other numbers come in one of two shapes, never both (`_one_trip_shape`):
      - `lines` (one `{product_id, quantity}` per `asked` line of the transfer's `lines`; the returnable product's line
        is the full bottles) plus `confirmed_empty`. A line that is not asked may be left out (0); the service refuses
        an asked one left out (BOTTLE_TRANSFER_COUNT_INCOMPLETE) and a non-asked one above 0 (TRANSFER_LINE_NOT_ASKED).
        `lines: []` is a count too. The route hands `lines` to the service as sent, which sorts them by the transfer's
        own lines under its lock (`BottleTrackingService._split_lines`).
      - The old body: both 18.9 L counts plus `units`, one `{product_id, quantity}` for every one-way unit line the
        transfer carries (its `lines` of kind `product`, declared 0 included). The service refuses a count that leaves
        a line out or names one the transfer does not carry (BOTTLE_TRANSFER_COUNT_INCOMPLETE).
    A body with no count, such as the old single full count `confirmed_quantity`, is refused here.
    """

    confirmed_full: Optional[int] = Field(default=None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    confirmed_empty: Optional[int] = Field(default=None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    units: List[TripUnitCount] = []
    lines: Optional[List[TripUnitCount]] = None
    confirm_as_declared: bool = False
    notes: Optional[str] = None

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("units", "lines")
    @classmethod
    def _one_line_per_product(cls, lines: Optional[List[TripUnitCount]]) -> Optional[List[TripUnitCount]]:
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _exactly_one_count(self):
        # `confirmed_empty` belongs to both shapes, so it decides neither; a body with neither shape is the old one.
        self._shape = _one_trip_shape(self, ("lines",), ("confirmed_full", "units"), neither="legacy")
        if self._shape == "lines":
            if self.confirm_as_declared:
                raise PydanticCustomError("transfer_count_ambiguous", "send confirmAsDeclared, or lines, never both")
            return self
        numbers = (self.confirmed_full, self.confirmed_empty)
        other_numbers = numbers != (None, None) or bool(self.units)
        if self.confirm_as_declared == other_numbers:
            raise PydanticCustomError(
                "transfer_count_ambiguous", "send confirmAsDeclared, or confirmedFull and confirmedEmpty"
            )
        if other_numbers and None in numbers:
            raise PydanticCustomError("transfer_count_incomplete", "confirmedFull and confirmedEmpty go together")
        return self


class AdminResolveTransferRequest(BaseModel):
    """The office's resolve of a disputed transfer (spec 2026-11-25 §6.4): what really moved, in one of two shapes,
    never both (`_one_trip_shape`):
      - `resolved_lines` (one `{product_id, quantity}` per `asked` line of the transfer's `lines`; the returnable
        product's line is the full bottles) plus `resolved_empty` (may be left out when the empties are not asked). A
        line that is not asked may be left out (0); the service refuses an asked one left out
        (BOTTLE_TRANSFER_COUNT_INCOMPLETE) and a non-asked one above 0 (TRANSFER_LINE_NOT_ASKED). The route hands
        `resolved_lines` to the service as sent, which sorts them by the transfer's own lines under its lock
        (`BottleTrackingService._split_lines`).
      - The old body: `resolved_full` and `resolved_empty` (both required) plus `resolved_units`, one count per line
        the transfer carries (its `lines` of kind `product`); the service refuses a resolve that leaves one out or names
        one the transfer does not carry (BOTTLE_TRANSFER_COUNT_INCOMPLETE).
    """

    resolved_full: Optional[int] = Field(None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    resolved_empty: Optional[int] = Field(None, ge=0, le=BOTTLE_RETURN_COLUMN_CEILING)
    resolved_units: List[TripUnitCount] = []
    resolved_lines: Optional[List[TripUnitCount]] = None
    resolution_notes: str

    _shape: str = PrivateAttr()

    model_config = {"alias_generator": to_camel, "populate_by_name": True}

    @field_validator("resolved_units", "resolved_lines")
    @classmethod
    def _one_line_per_product(cls, lines: Optional[List[TripUnitCount]]) -> Optional[List[TripUnitCount]]:
        return _distinct_products(lines) if lines is not None else None

    @model_validator(mode="after")
    def _one_shape(self):
        # `resolved_empty` belongs to both shapes, so it decides neither; a body with neither shape is the old one.
        self._shape = _one_trip_shape(self, ("resolved_lines",), ("resolved_full", "resolved_units"), neither="legacy")
        if self._shape == "legacy" and None in (self.resolved_full, self.resolved_empty):
            raise PydanticCustomError("resolve_count_incomplete", "resolvedFull and resolvedEmpty go together")
        return self


# ------------------------------------------------------------------
# Serializer functions
# ------------------------------------------------------------------


def serialize_bottle_balance(balance, include_user: bool = False) -> Dict[str, Any]:
    """Serialize a place's BottleBalance.

    A place row has no single owner, so identity is `place_label` plus
    `member_names` rather than a user. `include_user` is retained for call-site
    compatibility and ignored.
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService

    data = balance.to_dict()
    data["place_label"] = BottleTrackingService._scope_label(balance)
    data["member_names"] = BottleTrackingService._scope_member_names(balance)
    data["is_shared_place"] = balance.address_group_id is not None
    if balance.address:
        data["address_title"] = balance.address.title
        data["full_address"] = balance.address.full_address

    member_ids = BottleTrackingService._scope_member_address_ids(balance)
    data["member_address_ids"] = member_ids
    data["representative_address_id"] = member_ids[0] if member_ids else None
    return data


def serialize_bottle_balance_list(balances: List, include_user: bool = True) -> List[Dict[str, Any]]:
    """Serialize a list of BottleBalance records."""
    return [serialize_bottle_balance(b, include_user=include_user) for b in balances]


def serialize_bottle_fine_row(fine) -> Dict[str, Any]:
    """Admin-facing fine row: names instead of raw ids.

    `place_label` resolves the fine's FROZEN scope (`address_group_id` /
    `address_id` as recorded at issue time — never re-resolved, see
    `BottleTrackingService._fine_scope`) to its balance row and labels it the
    same way a balance row is labeled elsewhere. If that place has no balance
    row (yet), falls back to the fine's own address title.
    """
    from business_app.models.bottle import BottleBalance
    from business_app.services.bottle_tracking_service import BottleTrackingService

    data = fine.to_dict()
    data["user_name"] = f"{fine.user.first_name or ''} {fine.user.last_name or ''}".strip() if fine.user else None
    data["address_title"] = fine.address.title if fine.address else None

    scope = BottleTrackingService._fine_scope(fine)
    place_row = BottleBalance.query.filter(*scope.balance_filter()).first()
    data["place_label"] = (
        BottleTrackingService._scope_label(place_row) if place_row is not None else data["address_title"]
    )
    return data


def serialize_bottle_ledger_entry(entry) -> Dict[str, Any]:
    """Serialize a BottleLedger entry with actor details."""
    data = entry.to_dict()

    if entry.actor_user:
        data["actor_name"] = f"{entry.actor_user.first_name or ''} {entry.actor_user.last_name or ''}".strip()

    if entry.user:
        data["user_name"] = f"{entry.user.first_name or ''} {entry.user.last_name or ''}".strip()
        data["user_phone"] = entry.user.phone

    if entry.address:
        data["address_title"] = entry.address.title
        data["full_address"] = entry.address.full_address

    return data


def serialize_customer_place_ledger_entry(entry, viewer_user_id: int) -> Dict[str, Any]:
    """Customer-facing place-ledger row (spec §7): member names only — no
    phones, no internal actor ids, no idempotency/metadata/notes/balance
    internals. `is_own` lets the bot mark the viewer's own entries.

    PLACE-LEVEL CORRECTIONS ARE NOT ATTRIBUTED TO A MEMBER (spec §7.4). A
    `merge_correction` / `merge_backfill` entry carries a member's
    `(user_id, address_id)` only because `bottle_ledger` requires both NOT
    NULL; it describes the PLACE. This view deliberately suppresses `notes`,
    so leaving the attribution in place would show one coworker an unexplained
    +/-N flagged `is_own` — a number they did not cause and cannot account for.
    `member_name` is dropped and `is_own` is forced False for those.

    `merge_exclude` reversals are attributed correctly (to the very entry they
    neutralise) and are deliberately left alone.

    NO new key is emitted for this. The row shape is pinned as a WHITELIST by
    `tests/unit/test_customer_place_ledger_gate.py` — a redaction fence from an
    earlier task — and widening it to advertise "this is a place-level row"
    would weaken that fence for a label the renderer does not need: with
    `member_name` None and `is_own` False, `telegram_bot/handlers/bottles.py`
    already prints the line with no attribution at all.
    """
    from business_app.services.bottle_tracking_service import PLACE_LEVEL_LEDGER_SOURCES

    is_place_level = (entry.entry_metadata or {}).get("source") in PLACE_LEVEL_LEDGER_SOURCES
    member_name = None
    if entry.user and not is_place_level:
        member_name = f"{entry.user.first_name or ''} {entry.user.last_name or ''}".strip() or None
    return {
        "id": entry.id,
        "address_id": entry.address_id,
        "event_type": entry.event_type.value if hasattr(entry.event_type, "value") else entry.event_type,
        "quantity": float(entry.quantity or 0),
        "occurred_at": entry.occurred_at.isoformat() if entry.occurred_at else None,
        "order_id": entry.order_id,
        "order_number": entry.order.order_number if entry.order else None,
        "member_name": member_name,
        "is_own": (not is_place_level) and entry.user_id == viewer_user_id,
    }


def _trip_line(line: "TripLine") -> Dict[str, Any]:
    """One trip line as payloads publish it: its fields in order, its `empties` a dict on the returnable line and null
    on every other line (spec 2026-11-25 §16.2)."""
    return {**line._asdict(), "empties": line.empties._asdict() if line.empties is not None else None}


def trip_lines_payload(trip_lines: "TripLines") -> Dict[str, Any]:
    """THE payload of a trip's lines (`BottleTrackingService.trip_lines`): `lines`, the trip's empties nested in its
    returnable line (spec 2026-11-25 §6.3, §16.1 R2, §16.2)."""
    return {"lines": [_trip_line(line) for line in trip_lines.lines]}


# Keys the old `units` key never had: it keeps its HEAD shape for the old bot (spec §8).
_NEW_LINE_KEYS = frozenset({"returnable", "asked_at_close", "empties"})


def _unit_lines(trip_lines: "TripLines") -> List[Dict[str, Any]]:
    """The old `units` key: every one-way unit row of the trip (`legacy_units`, a row at 0 the trip never carried
    included), without the keys the lines added (`returnable`, `asked_at_close`, `empties`). Kept for the old bot
    (spec §8), whose close answers each row."""
    return [
        {key: value for key, value in line._asdict().items() if key not in _NEW_LINE_KEYS}
        for line in trip_lines.legacy_units
    ]


def _capacity_fields(session, *, head: Optional["ReturnableLineHead"] = None) -> Dict[str, Any]:
    """The capacity and line keys every session payload shares. The free numbers need a query, so they are read here
    (once, through `free_on_trip`) and not in `to_dict`. A list passes the returnable line's `head`, read once per
    request (`BottleTrackingService.returnable_line_head`)."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    service = BottleTrackingService()
    free = service.free_on_trip(session)
    lines = service.trip_lines(session, free=free, head=head)
    return {
        "free_full_bottles": free.bottles,
        "full_bottles_on_board": session.full_bottles_on_board,
        "empties_on_board": session.empties_on_board,
        "transferable_full": session.transferable_full,
        "transferable_empties": session.transferable_empties,
        "transferable_any": session.transferable_any,
        "units": _unit_lines(lines),
        **trip_lines_payload(lines),
    }


def serialize_bottle_session(
    session,
    *,
    include_orders: bool = False,
    include_transfers: bool = False,
    include_members: bool = False,
    head: Optional["ReturnableLineHead"] = None,
) -> Optional[Dict[str, Any]]:
    """Serialize a DriverBottleSession with driver info and optional relations.

    Carries the trip's `lines`, its empties nested in the returnable line (`trip_lines_payload`), beside the old
    keys. A list route reads the returnable line's `head` once (`BottleTrackingService.returnable_line_head`) and
    passes it.
    """
    if session is None:
        return None

    from business_app.services.van_stock_service import vehicle_ref

    data = session.to_dict()
    data.update(_capacity_fields(session, head=head))
    data["has_discrepancy"] = session.has_discrepancy
    # The trip's van, `{id, name, plate_number}`, or null (spec 2026-11-18 §6.18); list reads load it joined.
    data["vehicle"] = vehicle_ref(session.vehicle)

    if session.driver:
        data["driver_name"] = f"{session.driver.first_name or ''} {session.driver.last_name or ''}".strip()
        data["driver_phone"] = session.driver.phone

    if include_orders:
        orders_out = []
        for so in session.session_orders or []:
            o = so.order
            if o:
                accepted_by = so.accepted_by_driver
                entry = {
                    "order_id": so.order_id,
                    "order_number": o.order_number,
                    "customer_name": o.user.full_name if o.user else None,
                    "status": o.status.value if o.status else None,
                    "total_amount": float(o.total_amount) if o.total_amount else None,
                    "accepted_by_driver_id": so.accepted_by_driver_id,
                    "accepted_by_driver_name": (
                        f"{accepted_by.first_name or ''} {accepted_by.last_name or ''}".strip() if accepted_by else None
                    ),
                    "items": [
                        {
                            "product_name": item.product.name if item.product else None,
                            "quantity": item.quantity,
                        }
                        for item in (o.order_items or [])
                    ],
                    "added_at": so.added_at.isoformat() if so.added_at else None,
                }
                orders_out.append(entry)
            else:
                orders_out.append(
                    {
                        "order_id": so.order_id,
                        "accepted_by_driver_id": so.accepted_by_driver_id,
                        "added_at": so.added_at.isoformat() if so.added_at else None,
                    }
                )
        data["orders"] = orders_out

    if include_transfers:
        data["transfers_out"] = [serialize_bottle_transfer(t, head=head) for t in (session.transfers_out or [])]
        data["transfers_in"] = [serialize_bottle_transfer(t, head=head) for t in (session.transfers_in or [])]

    if include_members:
        members_out = []
        for m in session.memberships or []:
            member_driver = m.member_driver
            member_name = (
                f"{member_driver.first_name or ''} {member_driver.last_name or ''}".strip() if member_driver else None
            )
            members_out.append(
                {
                    "membership_id": m.id,
                    "member_driver_id": m.member_driver_id,
                    "member_name": member_name,
                    "member_phone": member_driver.phone if member_driver else None,
                    "status": m.status.value if hasattr(m.status, "value") else m.status,
                    "joined_at": m.joined_at.isoformat() if m.joined_at else None,
                    "left_at": m.left_at.isoformat() if m.left_at else None,
                    "notes": m.notes,
                }
            )
        data["members"] = members_out

    return data


def serialize_load_screen(screen) -> Dict[str, Any]:
    """THE payload of `GET /staff/bottles/session/load-screen` (a `BottleTrackingService.LoadScreen`).

    `lines` are what the bot asks a load number for: the returnable line first (`screen.returnable_line`, left out
    when no product is returnable), then each product the trip counts. `products` is the counted products alone, kept
    for the old bot. `refusal` is null when the driver may open a trip; otherwise the open's refusal, with the trip it
    names: its owner, its lines (the session payload's `lines`) and, for the old bot, its full bottles on board and its
    unit lines (`units`). `open_session` is the driver's own trip, only when that is the refusal. The van keys
    (`VanStockService.open_preview`, spec 2026-11-18 §6.18): `vehicles` (each row with its `accountable_driver_name`),
    `preselected_vehicle_id`, `van_free_to_open` (`VanStockService.van_free_to_open`, the hub's too) and `van_line`;
    `[]`, null, false and null when the load screen refuses. The route returns this unchanged.
    """
    from business_app.services.bottle_tracking_service import BottleTrackingService

    refusal = None
    if screen.refusal_code is not None:
        session = screen.refusal_session
        lines = BottleTrackingService().trip_lines(session, head=screen.returnable_line)
        refusal = {
            "error_code": screen.refusal_code,
            "owner_name": screen.refusal_details["owner_name"],
            "session_id": screen.refusal_details["session_id"],
            "bottles_on_board": session.full_bottles_on_board,
            "units": _unit_lines(lines),
            "lines": trip_lines_payload(lines)["lines"],
        }
    head = screen.returnable_line
    load_lines = [] if head is None or head.product_id is None else [{**head._asdict(), "returnable": True}]
    load_lines += [
        {"product_id": product.id, "product_name": product.name, "returnable": False} for product in screen.products
    ]
    return {
        "lines": load_lines,
        "products": [{"product_id": product.id, "product_name": product.name} for product in screen.products],
        "refusal": refusal,
        "open_session": serialize_bottle_session(screen.open_session),
        "vehicles": list(screen.vehicles),
        "preselected_vehicle_id": screen.preselected_vehicle_id,
        "van_free_to_open": screen.van_free_to_open,
        "van_line": screen.van_line,
    }


def serialize_driver_hub(menu: "TripMenu", *, add_expense: bool, stock: Dict[str, Any]) -> Dict[str, Any]:
    """THE payload of `GET /staff/driver/hub` (a `BottleTrackingService.TripMenu`): `{trip: {role, session,
    owner_name, actions: {load, close, hand_over, invite, join, leave}, incoming_pending, close_block_code,
    close_block_details}, add_expense, stock}`, `session` being the session payload of the trip or null.
    `close_block_code` is the refusal the owner's close would raise now (`BottleTrackingService.crew_stock_block`,
    e.g. BOTTLE_SESSION_CREW_STOCK_UNDER_WAY) and `close_block_details` its details (`{stops: [{order_id,
    driver_name}]}`), both null when it would not refuse or he is not the owner. `stock` is the van-stock buttons,
    `{screen, give, incoming_pending, outgoing_pending, van_free_to_open}` (`VanStockService.hub_stock`), published as
    given."""
    block = menu.close_block
    return {
        "trip": {
            "role": menu.role,
            "session": serialize_bottle_session(menu.session),
            "owner_name": menu.owner_name,
            "actions": menu.actions._asdict(),
            "incoming_pending": menu.incoming_pending,
            "close_block_code": block["code"] if block is not None else None,
            "close_block_details": block["details"] if block is not None else None,
        },
        "add_expense": add_expense,
        "stock": stock,
    }


def _confirmed_empty(transfer) -> Optional[int]:
    """THE legacy-empties rule: a transfer confirmed before the empties split has no empties count (NULL) and moved
    full bottles only, so it reads 0 empties. Not yet counted reads None."""
    if transfer.confirmed_empty_quantity is None and transfer.confirmed_quantity is not None:
        return 0
    return transfer.confirmed_empty_quantity


def _transfer_line(
    kind: str,
    product_id: Optional[int],
    product_name: Optional[str],
    *,
    returnable: bool,
    declared: int,
    confirmed: Optional[int],
    resolved: Optional[int],
) -> Dict[str, Any]:
    """One line of `transfer_lines`, with its `asked` (`BottleTrackingService.transfer_line_asked`)."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    return {
        "kind": kind,
        "product_id": product_id,
        "product_name": product_name,
        "returnable": returnable,
        "declared": declared,
        "confirmed": confirmed,
        "resolved": resolved,
        "asked": BottleTrackingService.transfer_line_asked(declared, confirmed),
    }


def _transfer_empties(line: Dict[str, Any]) -> Dict[str, Any]:
    """The full line's `empties` (spec 2026-11-25 §16.1 R2, §16.2): the `kind: "empty"` entry's own figures and its
    `asked`, so the two can never disagree."""
    return {key: line[key] for key in ("declared", "confirmed", "resolved", "asked")}


def transfer_lines(transfer, *, head: Optional["ReturnableLineHead"] = None) -> List[Dict[str, Any]]:
    """THE line-by-line shape of a transfer, read by the bot's inbox, its push and the admin page: the full bottles and
    the empties (both always present, even at 0), then one line per one-way unit, by product id. The full line is named
    by the trip's returnable line (`BottleTrackingService.returnable_line_head`), old transfers too, and carries its
    empties as `empties: {declared, confirmed, resolved, asked}` (spec 2026-11-25 §16.1 R2); each unit line carries
    `empties: null`. The `kind: "empty"` entry stays beside them, with the same figures and no `empties` key: the old
    bot reads it (the skew alias, spec §16.2), and it names no product. `returnable` is True on the full and empties
    lines. `asked` says whether the receiver counts the line (`BottleTrackingService.transfer_line_asked`, over the
    line's `confirmed`). `confirmed` is None until the receiver counts. `resolved` is the office's figure once it
    resolved the dispute, else None: what the receiver's trip was finally credited with. A unit line keeps the
    receiver's count in `confirmed` beside it; the full and empties lines have no count of their own after a resolve
    (the resolve overwrote it), so both read the resolved figure. A caller that already read the `head` (a list, or an
    answer that must read nothing more) passes it."""
    from business_app.services.bottle_tracking_service import BottleTrackingService

    resolved = transfer.status == DriverBottleTransferStatus.RESOLVED
    head = head if head is not None else BottleTrackingService.returnable_line_head()
    confirmed_empty = _confirmed_empty(transfer)
    empty = _transfer_line(
        "empty",
        None,
        None,
        returnable=True,
        declared=transfer.declared_empty_quantity or 0,
        confirmed=confirmed_empty,
        resolved=confirmed_empty if resolved else None,
    )
    full = _transfer_line(
        "full",
        head.product_id,
        head.product_name,
        returnable=True,
        declared=transfer.declared_quantity,
        confirmed=transfer.confirmed_quantity,
        resolved=transfer.confirmed_quantity if resolved else None,
    )
    return [
        {**full, "empties": _transfer_empties(empty)},
        empty,
        *(
            {
                **_transfer_line(
                    "product",
                    line.product_id,
                    line.product.name if line.product else None,
                    returnable=False,
                    declared=line.declared,
                    confirmed=line.confirmed,
                    resolved=line.resolved,
                ),
                "empties": None,
            }
            for line in transfer.unit_lines
        ),
    ]


def cancelled_by_office(transfer) -> bool:
    """THE reading of an office cancel (`BottleTrackingService.office_cancel_transfer`): a rejected transfer somebody in
    the office settled. The receiver's own reject names nobody in `resolved_by_user_id`."""
    return transfer.status == DriverBottleTransferStatus.REJECTED and transfer.resolved_by_user_id is not None


def serialize_bottle_transfer(transfer, *, head: Optional["ReturnableLineHead"] = None) -> Dict[str, Any]:
    """Serialize a DriverBottleTransfer with driver names and its full / empty split (spec 2026-11-09 §4.3).

    The `*_full` / `*_empty` / `*_total` keys are what the bot and the admin page read. A row confirmed before the
    split has no empties count (NULL), and it moved full bottles only, so it reads 0 empties. Not yet counted reads
    None for the three confirmed keys. `units` are its one-way unit lines (declared, confirmed, resolved), `lines`
    every line in one shape (`transfer_lines`, which takes the `head` a caller already read). `resolved_by_name` is who
    in the office resolved it or, with `cancelled_by_office`, cancelled it (why is in `resolution_notes`), else None.
    """
    data = transfer.to_dict()
    # Read only when there is one: a detached copy (`_kept_as_read`) cannot look an absent person up.
    resolved_by = transfer.resolved_by if transfer.resolved_by_user_id else None
    data["cancelled_by_office"] = cancelled_by_office(transfer)
    data["resolved_by_name"] = resolved_by.person_label if resolved_by else None
    data["units"] = [
        {
            "product_id": line.product_id,
            "product_name": line.product.name if line.product else None,
            "declared": line.declared,
            "confirmed": line.confirmed,
            "resolved": line.resolved,
        }
        for line in transfer.unit_lines
    ]
    data["lines"] = transfer_lines(transfer, head=head)
    declared_empty = transfer.declared_empty_quantity or 0
    confirmed_full = transfer.confirmed_quantity
    confirmed_empty = _confirmed_empty(transfer)
    data["declared_full"] = transfer.declared_quantity
    data["declared_empty"] = declared_empty
    data["declared_total"] = transfer.declared_quantity + declared_empty
    data["confirmed_full"] = confirmed_full
    data["confirmed_empty"] = confirmed_empty
    data["confirmed_total"] = None if confirmed_full is None else confirmed_full + confirmed_empty

    if transfer.sender_driver:
        data["sender_name"] = (
            f"{transfer.sender_driver.first_name or ''} {transfer.sender_driver.last_name or ''}".strip()
        )
        data["sender_phone"] = transfer.sender_driver.phone

    if transfer.receiver_driver:
        data["receiver_name"] = (
            f"{transfer.receiver_driver.first_name or ''} {transfer.receiver_driver.last_name or ''}".strip()
        )
        data["receiver_phone"] = transfer.receiver_driver.phone

    return data


# ------------------------------------------------------------------
# Co-driver session membership serializers & request models
# ------------------------------------------------------------------


class JoinSessionRequest(BaseModel):
    """Request body for POST /staff/bottles/session/join-request."""

    session_id: int = Field(..., description="ID of the DriverBottleSession to join")


class JoinRequestDecisionRequest(BaseModel):
    """Request body for POST /staff/bottles/session/join-request/{approve,decline}."""

    session_id: int = Field(..., description="The session the request named")
    requester_id: int = Field(..., description="The driver who asked to join")


def serialize_session_membership(membership) -> Dict[str, Any]:
    """Serialize a DriverSessionMembership with owner/member names."""
    data = membership.to_dict()

    if membership.session_owner:
        data["owner_name"] = (
            f"{membership.session_owner.first_name or ''} {membership.session_owner.last_name or ''}".strip()
        )
        data["owner_phone"] = membership.session_owner.phone

    if membership.member_driver:
        data["member_name"] = (
            f"{membership.member_driver.first_name or ''} {membership.member_driver.last_name or ''}".strip()
        )
        data["member_phone"] = membership.member_driver.phone

    return data


def serialize_joinable_session(session, *, head: Optional["ReturnableLineHead"] = None) -> Dict[str, Any]:
    """Compact session view for the join-session list; the list passes the returnable line's `head`, read once.
    `vehicle` is the trip's van (`vehicle_ref`, spec 2026-11-18 §6.18: a joiner delivers from it), or null."""
    from business_app.services.van_stock_service import vehicle_ref

    owner = session.driver
    owner_name = f"{owner.first_name or ''} {owner.last_name or ''}".strip() if owner else None
    return {
        "session_id": session.id,
        "session_ref": session.session_ref,
        "owner_user_id": session.driver_user_id,
        "owner_name": owner_name,
        "owner_phone": owner.phone if owner else None,
        "bottles_loaded": session.bottles_loaded,
        "current_inventory": session.current_inventory,
        **_capacity_fields(session, head=head),
        "bottles_delivered": session.bottles_delivered,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "active_members_count": sum(1 for m in (session.memberships or []) if m.status.value == "active"),
        "vehicle": vehicle_ref(session.vehicle),
    }


def serialize_membership_session_info(membership, session) -> Dict[str, Any]:
    """Current membership info for GET /staff/bottles/session/membership. `vehicle` is the trip's van, the one the
    co-driver delivers from (`vehicle_ref`), or null."""
    from business_app.services.van_stock_service import vehicle_ref

    owner = session.driver
    owner_name = f"{owner.first_name or ''} {owner.last_name or ''}".strip() if owner else None
    return {
        "membership_id": membership.id,
        "session_id": session.id,
        "session_ref": session.session_ref,
        "owner_user_id": session.driver_user_id,
        "owner_name": owner_name,
        "owner_phone": owner.phone if owner else None,
        "current_inventory": session.current_inventory,
        **_capacity_fields(session),
        "bottles_loaded": session.bottles_loaded,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "joined_at": membership.joined_at.isoformat() if membership.joined_at else None,
        "status": membership.status.value if hasattr(membership.status, "value") else membership.status,
        "vehicle": vehicle_ref(session.vehicle),
    }
