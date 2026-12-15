"""A change the requester asks for while Legal is working on the matter."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, StringConstraints

from app.schemas.common import ApiModel


def _printable(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Remove the unsupported characters.")
    return value


Explanation = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=10, max_length=2000),
    AfterValidator(_printable),
]


class RequestedChangeCreate(BaseModel):
    proposed_change: Explanation
    reason: Explanation


class RequestedChangeDecision(BaseModel):
    decision: Literal["applied", "declined"]
    response: Explanation


class RequestedChangeOut(ApiModel):
    """The same shape for the requester and for Legal: every word in it was
    written by one of them to the other."""

    id: UUID
    reference: str
    proposed_change: str
    reason: str
    status: Literal["pending", "applied", "declined", "withdrawn"]
    response: str | None = None
    created_at: datetime
    decided_at: datetime | None = None
    requested_by_name: str | None = None
    decided_by_name: str | None = None
    hold: Literal["out_for_signature", "finished"] | None = None
    """Why an open change cannot be applied: the agreement is with its signers,
    or is already signed or finished."""
