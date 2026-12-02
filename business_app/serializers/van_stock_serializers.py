"""Van stock request bodies and the movement row (spec 2026-11-18 §6.12, §6.19). `VehicleService` and
`VanStockService` build every other published field."""

from datetime import datetime
from typing import List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from business_app.models.vehicle import Vehicle
from business_app.serializers.sales_serializers import PageQuery
from business_app.serializers.types import MoneyFloat
from business_app.utils.local_windows import parse_date_range, window_bounds
from shared.enums import (
    StockCaseDecision,
    StockCaseKind,
    StockCaseStatus,
    StockMovementType,
    StockTransferStatus,
    StockWriteOffReason,
)

# Why units came into the warehouse: from a supplier, or already on the shelf when tracking started (spec §6.19).
RECEIPT_REASONS: Tuple[str, ...] = ("supplier", "already_in_stock")
# The write-off reasons a person picks; "charged" is set only by a charge decision (spec §6.16).
WRITE_OFF_REASONS: Tuple[str, ...] = tuple(r.value for r in StockWriteOffReason if r is not StockWriteOffReason.CHARGED)
NOTE_MAX_LENGTH = 1000
# A driver's written explanation of a case: one Telegram message.
EXPLANATION_MAX_LENGTH = 4000
# The page's own retry key for one Receive / Write off; the service prefixes it per door.
PAGE_KEY_MAX_LENGTH = 64


def _clean(value: Optional[str], max_length: int, *, required: bool) -> Optional[str]:
    """Text stripped; a blank plate is no plate (None), a blank name is refused."""
    if value is None:
        if required:
            raise ValueError("must not be empty")
        return None
    value = value.strip()
    if not value:
        if required:
            raise ValueError("must not be empty")
        return None
    if len(value) > max_length:
        raise ValueError(f"must be at most {max_length} characters")
    return value


class _VehicleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VehicleCreate(_VehicleBody):
    name: str
    plate_number: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _clean(value, Vehicle.NAME_MAX_LENGTH, required=True)

    @field_validator("plate_number")
    @classmethod
    def _plate(cls, value: Optional[str]) -> Optional[str]:
        return _clean(value, Vehicle.PLATE_MAX_LENGTH, required=False)


class VehicleUpdate(_VehicleBody):
    name: Optional[str] = None
    plate_number: Optional[str] = None
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: Optional[str]) -> str:
        # A van always has a name: an explicit null is refused, not ignored.
        return _clean(value, Vehicle.NAME_MAX_LENGTH, required=True)

    @field_validator("plate_number")
    @classmethod
    def _plate(cls, value: Optional[str]) -> Optional[str]:
        return _clean(value, Vehicle.PLATE_MAX_LENGTH, required=False)

    @field_validator("is_active")
    @classmethod
    def _active(cls, value: Optional[bool]) -> bool:
        if value is None:
            raise ValueError("must be true or false")
        return value


def _note(value: Optional[str]) -> Optional[str]:
    """A blank note is no note."""
    if value is None:
        return None
    value = value.strip()
    if len(value) > NOTE_MAX_LENGTH:
        raise ValueError(f"must be at most {NOTE_MAX_LENGTH} characters")
    return value or None


class _StockBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int
    quantity: int = Field(gt=0)
    note: Optional[str] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=PAGE_KEY_MAX_LENGTH)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: Optional[str]) -> Optional[str]:
        return _note(value)

    @field_validator("idempotency_key")
    @classmethod
    def _clean_key(cls, value: Optional[str]) -> Optional[str]:
        """A blank key is no key."""
        return (value or "").strip() or None


class StockReceiptCreate(_StockBody):
    """`POST /admin/van-stock/receipts`: units into the warehouse."""

    reason: Literal[RECEIPT_REASONS]


class StockWriteOffCreate(_StockBody):
    """`POST /admin/van-stock/write-offs`: warehouse units written off (admins only)."""

    reason: Literal[WRITE_OFF_REASONS]


class StockCountLineIn(BaseModel):
    """One box of the Count screen: what the office person found of one product."""

    model_config = ConfigDict(extra="forbid")

    product_id: int
    counted: int = Field(ge=0)


class StockCountCreate(BaseModel):
    """`POST /admin/van-stock/counts`: a blind count of a van, or of the warehouse (`vehicle_id` null, sent
    explicitly). One line per product; the products must be the active accessories (`count_lines_changed`)."""

    model_config = ConfigDict(extra="forbid")

    vehicle_id: Optional[int]
    lines: List[StockCountLineIn]
    # The disputed count this one recounts (spec §6.15); absent for an ordinary office count.
    recount_of_id: Optional[int] = None

    @field_validator("lines")
    @classmethod
    def _each_product_once(cls, value: List[StockCountLineIn]) -> List[StockCountLineIn]:
        ids = [line.product_id for line in value]
        if len(ids) != len(set(ids)):
            raise ValueError("each product is counted once")
        return value


class StockCountDialogQuery(BaseModel):
    """`GET /admin/van-stock/counts/new`'s query string: the van, or none for the warehouse."""

    model_config = ConfigDict(extra="ignore")

    vehicle_id: Optional[int] = None
    # Set when the screen is a recount of that disputed count: its refusal is `recount_block`'s.
    recount_of_id: Optional[int] = None


class StockCountAnswerBody(BaseModel):
    """`POST /staff/stock/counts/<id>/answer`: the driver's Agree or Disagree."""

    model_config = ConfigDict(extra="forbid")

    answer: Literal["agree", "disagree"]


class StockLoadLineIn(BaseModel):
    """One box of the Load or Return form: units of one accessory, at least one."""

    model_config = ConfigDict(extra="forbid")

    product_id: int
    quantity: int = Field(gt=0)


class StockReturnCreate(BaseModel):
    """`POST /admin/van-stock/vehicles/<id>/returns`: what the office took off the van (no count, spec §6.13)."""

    model_config = ConfigDict(extra="forbid")

    lines: List[StockLoadLineIn] = Field(min_length=1)

    @field_validator("lines")
    @classmethod
    def _each_product_once(cls, value: List[StockLoadLineIn]) -> List[StockLoadLineIn]:
        ids = [line.product_id for line in value]
        if len(ids) != len(set(ids)):
            raise ValueError("each product is listed once")
        return value


class StockLoadCreate(StockReturnCreate):
    """`POST /admin/van-stock/vehicles/<id>/loads`: warehouse -> van after the step-1 count `count_id` (spec §6.13).
    A missing or stale count is refused by `load_block` (`count_required`), not here."""

    count_id: Optional[int]


class StockTransferCreate(StockReturnCreate):
    """`POST /staff/stock/transfers`: the 🚚 Give's Send, units of each accessory to a driver on another van (spec
    §6.17). Which products may be sent, and how many, is the service's rule (`transfer_block`), not this model's."""

    receiver_id: int


class StockTransferCountIn(BaseModel):
    """One box of the receiver's blind count: what he received of one product."""

    model_config = ConfigDict(extra="forbid")

    product_id: int
    counted: int = Field(ge=0)


class StockTransferAnswerBody(BaseModel):
    """`POST /staff/stock/transfers/<id>/answer`: the receiver's count, one line per product he was told of, or
    `{reject: true}` (❌ Olmadim). Exactly one of the two."""

    model_config = ConfigDict(extra="forbid")

    lines: Optional[List[StockTransferCountIn]] = None
    reject: bool = False

    @model_validator(mode="after")
    def _count_or_reject(self) -> "StockTransferAnswerBody":
        if self.reject == bool(self.lines):
            raise ValueError("send the count (lines) or reject, not both and not neither")
        ids = [line.product_id for line in self.lines or []]
        if len(ids) != len(set(ids)):
            raise ValueError("each product is counted once")
        return self


class _ListByIdQuery(PageQuery):
    """A list a Slack deep link opens on one item (`?count=`, `?case=`, `?transfer=`): `id` answers the list's own
    page with that item, or none, narrowed by every other filter the query names. One shape for the three lists, not
    a detail route each."""

    id: Optional[int] = None


class StockTransferListQuery(_ListByIdQuery):
    """`GET /admin/van-stock/transfers`'s query string: one status, or every transfer."""

    status: Optional[Literal[tuple(s.value for s in StockTransferStatus)]] = None


class StockLoadFormQuery(BaseModel):
    """`GET /admin/van-stock/vehicles/<id>/load-form`'s query string: the step-1 count the form follows."""

    model_config = ConfigDict(extra="ignore")

    count_id: Optional[int] = None


class StockLoadAnswerBody(BaseModel):
    """`POST /staff/stock/loads/<id>/answer`: the driver's ✅ To'g'ri or ❌ Noto'g'ri."""

    model_config = ConfigDict(extra="forbid")

    answer: Literal["correct", "not_correct"]


def _required_text(value: str, max_length: int) -> str:
    """Text stripped; blank is refused."""
    value = (value or "").strip()
    if not value:
        raise ValueError("must not be empty")
    if len(value) > max_length:
        raise ValueError(f"must be at most {max_length} characters")
    return value


class StockCaseDecide(BaseModel):
    """`POST /admin/van-stock/cases/<id>/decide`: the decision dialog's Save (spec §6.16). Every decision needs a note.
    Any decision name is read here; which ones the case takes, and what each one needs (`reason` for a write-off,
    `quantity` = N for Correct to N), is the case's own rule (`VanStockService.case_rules`, `StockCases.decide`)."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal[tuple(d.value for d in StockCaseDecision)]
    note: str
    # A write-off's reason; "charged" is set only by a charge.
    reason: Optional[Literal[WRITE_OFF_REASONS]] = None
    # Correct to N: the right number.
    quantity: Optional[int] = Field(default=None, ge=0)
    # A charge with no explanation: who witnessed that the driver refused to give one.
    witness_note: Optional[str] = None

    @field_validator("note")
    @classmethod
    def _note_required(cls, value: str) -> str:
        return _required_text(value, NOTE_MAX_LENGTH)

    @field_validator("witness_note")
    @classmethod
    def _clean_witness(cls, value: Optional[str]) -> Optional[str]:
        return _note(value)


class StockCaseExplanationBody(BaseModel):
    """`POST /staff/stock/cases/<id>/explanation`: the named driver's written explanation (✍️)."""

    model_config = ConfigDict(extra="forbid")

    text: str

    @field_validator("text")
    @classmethod
    def _text_required(cls, value: str) -> str:
        return _required_text(value, EXPLANATION_MAX_LENGTH)


class StockCaseListQuery(_ListByIdQuery):
    """`GET /admin/van-stock/cases`'s query string. `vehicle_id` is a van the case concerns (a transfer case concerns
    both vans); `driver_id` a driver it names; `month` (`YYYY-MM`) the Tashkent month of the DECISION, the payroll
    month (spec §6.16): cases decided in it."""

    vehicle_id: Optional[int] = None
    driver_id: Optional[int] = None
    month: Optional[str] = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    kind: Optional[Literal[tuple(k.value for k in StockCaseKind)]] = None
    decision: Optional[Literal[tuple(d.value for d in StockCaseDecision)]] = None
    status: Optional[Literal[tuple(s.value for s in StockCaseStatus)]] = None


class StockCountListQuery(_ListByIdQuery):
    """`GET /admin/van-stock/counts`'s query string: one van's counts (`vehicle_id`), the warehouse's
    (`place=warehouse`), or every count when neither is named. Both at once name two places and are refused."""

    vehicle_id: Optional[int] = None
    place: Optional[Literal["warehouse"]] = None

    @model_validator(mode="after")
    def _one_place(self) -> "StockCountListQuery":
        if self.place is not None and self.vehicle_id is not None:
            raise ValueError("name a van or the warehouse, not both")
        return self


class StockHandoverListQuery(PageQuery):
    """`GET /admin/van-stock/handovers`'s query string: one van's handovers (`vehicle_id`), or every van's."""

    vehicle_id: Optional[int] = None


class StockMovementListQuery(PageQuery):
    """`GET /admin/van-stock/movements`'s query string. No dates means the whole history; the dates are Tashkent days
    (`parse_date_range`, uncapped; a half-given range fills the other end its way)."""

    product_id: Optional[int] = None
    vehicle_id: Optional[int] = None
    driver_id: Optional[int] = None
    type: Optional[Literal[tuple(t.value for t in StockMovementType)]] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None

    def occurred_window(self, now: datetime) -> Optional[Tuple[datetime, datetime]]:
        """`[start, end)` in UTC, or None when no date was given. `now` is the one clock's instant."""
        if not (self.start_date or "").strip() and not (self.end_date or "").strip():
            return None
        return window_bounds(*parse_date_range(self.start_date, self.end_date, now=now, capped=False))


class StockMovementRow(BaseModel):
    """One row of the Movements tab."""

    id: int
    occurred_at: Optional[str]
    type: str
    product_id: int
    product_name: Optional[str]
    quantity: int
    from_place: str
    from_vehicle_id: Optional[int]
    from_vehicle_name: Optional[str]
    to_place: str
    to_vehicle_id: Optional[int]
    to_vehicle_name: Optional[str]
    accountable_driver_id: Optional[int]
    accountable_driver_name: Optional[str]
    delivering_driver_id: Optional[int]
    delivering_driver_name: Optional[str]
    actor_user_id: Optional[int]
    actor_name: Optional[str]
    order_id: Optional[int]
    count_id: Optional[int]
    case_id: Optional[int]
    transfer_id: Optional[int]
    load_id: Optional[int]
    reverses_movement_id: Optional[int]
    reason: Optional[str]
    unit_price: Optional[MoneyFloat]
    notes: Optional[str]
    flagged_self: bool
