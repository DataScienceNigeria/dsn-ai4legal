"""Request draft shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel


class DraftPut(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)
    section: str | None = Field(default=None, max_length=64)


class DraftOut(ApiModel):
    answers: dict[str, Any] = Field(default_factory=dict)
    section: str | None = None
    updated_at: datetime


class DraftSavedOut(ApiModel):
    updated_at: datetime
