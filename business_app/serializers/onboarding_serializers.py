"""Request shapes of the unfinished sign-up / address / checkout reminder endpoints (contract C-8, C-9)."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from business_app.models.customer_nudge import BOT_LADDER_KINDS
from shared.constants import NUDGE_REASON_CODES

LADDER_ACTIONS = ("may_send", "opened", "sent", "closed")
LADDER_CLOSE_REASONS = ("completed", "cancelled", "expired", "stopped", "blocked", "declined")

_NEEDS_ANSWER_TIME = ("opened", "sent", "closed")


class ReminderLadderReport(BaseModel):
    """`POST /api/v1/bot/reminder-ladder` (contract C-8).

    `last_answer_at` is the customer's last answer the bot saw; it is required for every action that writes.
    `opened` exists for the address form only (the registration ladder opens its row with its first `sent`).
    """

    telegram_id: str = Field(..., min_length=1, max_length=50)
    action: Literal[LADDER_ACTIONS]
    ladder: Literal[BOT_LADDER_KINDS]
    last_answer_at: Optional[datetime] = None
    reason: Optional[Literal[LADDER_CLOSE_REASONS]] = None

    @field_validator("last_answer_at")
    @classmethod
    def _at_carries_an_offset(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is not None and value.tzinfo is None:
            raise ValueError("last_answer_at must carry a UTC offset")
        return value

    @model_validator(mode="after")
    def _required_fields_per_action(self) -> "ReminderLadderReport":
        if self.action in _NEEDS_ANSWER_TIME and self.last_answer_at is None:
            raise ValueError(f"last_answer_at is required for {self.action}")
        if self.action == "closed" and self.reason is None:
            raise ValueError("reason is required for closed")
        if self.action == "opened" and self.ladder != "address_form":
            raise ValueError("opened is for the address_form ladder only")
        return self


TAP_ACTIONS = ("continued", "help_requested", "reason_given", "later", "declined")


class NudgeTapPayload(BaseModel):
    """`POST /api/v1/onboarding/nudge-taps` (contract C-9): one button the customer pressed on a nudge.

    The tap names its nudge by `nudge_id` (a backend nudge) or by `ladder` (a bot ladder), exactly one of them.
    `reason` goes with `reason_given` and with nothing else. Strict on the id, as the Stop payload is.
    """

    model_config = ConfigDict(extra="ignore")

    action: Literal[TAP_ACTIONS]
    nudge_id: Optional[StrictInt] = None
    ladder: Optional[Literal[BOT_LADDER_KINDS]] = None
    reason: Optional[Literal[NUDGE_REASON_CODES]] = None

    @model_validator(mode="after")
    def _one_link_and_reason_iff_reason_given(self) -> "NudgeTapPayload":
        if (self.nudge_id is None) == (self.ladder is None):
            raise ValueError("name exactly one of nudge_id, ladder")
        if (self.action == "reason_given") != (self.reason is not None):
            raise ValueError("reason goes with reason_given, and only with it")
        return self
