"""Shapes for post-approval changes and the non-material correction, blocker 21."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel


class ChangedParagraph(BaseModel):
    kind: str
    position: int
    where: str | None = None
    before: str | None = None
    after: str | None = None
    trivial: bool


class InvalidatedApproval(ApiModel):
    id: UUID
    step_name: str
    approver_name: str | None = None
    decision_before_invalidation: str | None
    invalidated_by_event: str | None
    invalidated_at: datetime | None


class DocumentChangeOut(ApiModel):
    id: UUID
    matter_id: UUID
    from_document_id: UUID
    to_document_id: UUID
    from_version: int
    to_version: int
    from_hash: str
    to_hash: str
    trigger: str
    paragraphs: list[ChangedParagraph]
    material_count: int
    trivial_count: int
    only_trivial: bool
    approvals_invalidated: int
    created_by_name: str | None
    created_at: datetime
    carry_reason: str | None
    carried_by_name: str | None
    carried_at: datetime | None
    summary_status: str
    summary: str | None
    summary_points: list[str]
    summary_error: str | None
    summary_model: str | None
    summary_prompt_version: str | None
    summary_latency_ms: int
    invalidated: list[InvalidatedApproval] = Field(default_factory=list)
    carry_offered: bool = False
    carry_refusal: str | None = None
    may_carry: bool = False
    is_current: bool = False


class CarryOverIn(BaseModel):
    reason: str = Field(max_length=4000)
