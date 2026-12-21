"""The bodies of "Remove from staff" and "Return to staff" (spec 2026-12-16 §6.6)."""

from datetime import date
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from business_app.serializers.office_action_serializers import OfficeReasonBody
from shared.enums import UserRole
from shared.staff_constants import STAFF_ROLES


class StaffDepartureCreate(OfficeReasonBody):
    """`{reason, last_working_day?, outlets_to?, stop_reminders?}`, unknown keys refused. `outlets_to` is an agent's
    user id, or null for no agent. A key that was not sent stays out of the payload: the route reads `outlets_to` left
    out as "not chosen", and `stop_reminders` left out as true."""

    last_working_day: Optional[date] = None
    outlets_to: Optional[int] = None
    stop_reminders: StrictBool = True


class ReturnToStaffPayload(BaseModel):
    """`{roles}`: at least one staff role, a repeated one kept once. `users.role` holds one value, so admin and manager
    together are refused. Which of them the caller may give is `StaffDepartureService.assignable_roles`."""

    model_config = ConfigDict(extra="forbid")

    roles: Annotated[List[Literal[STAFF_ROLES]], Field(min_length=1)]

    @field_validator("roles")
    @classmethod
    def _one_account_role(cls, roles: List[str]) -> List[str]:
        if UserRole.ADMIN.value in roles and UserRole.MANAGER.value in roles:
            raise ValueError("Choose admin or manager, not both")
        return list(dict.fromkeys(roles))
