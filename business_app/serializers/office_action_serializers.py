"""The body of the office's actions that settle something without the person (spec 2026-12-16 §5.4)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class OfficeReasonBody(BaseModel):
    """`{reason}`: why the office did it, required, stored and shown on the row."""

    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
