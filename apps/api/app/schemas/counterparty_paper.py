from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel

SendChannel = Literal["email", "drive_share", "courier", "other"]
Outcome = Literal["accepted", "rejected", "reworded"]


class VersionOut(BaseModel):
    id: UUID
    label: str
    side: str
    version: int
    document_type: str
    name: str
    created_at: datetime | None
    revises_document_id: UUID | None = None
    sent_at: datetime | None = None
    sent_how: str | None = None
    drive_url: str | None = None


class Resolution(BaseModel):
    base_document_id: str | None
    base_label: str | None
    reviewed: bool
    total: int
    resolved: int
    unresolved: list[str]


class RevisionOut(BaseModel):
    document_id: UUID
    label: str
    base_label: str | None
    resolution: Resolution
    blocks: list[str]
    copy_ready: bool
    copy_problems: list[str]
    sent_at: datetime | None = None
    sent_how: str | None = None
    approval_open: bool = False


class OutcomeOut(ApiModel):
    id: UUID
    position: int
    kind: str
    location: str | None
    before_text: str | None
    dsn_text: str | None
    their_text: str | None
    proposed: str
    rationale: str | None
    confirmed: str | None
    confirmed_by_name: str | None
    confirmed_at: datetime | None


class ResponseRunOut(ApiModel):
    id: UUID
    revision_document_id: UUID
    response_document_id: UUID
    status: str
    error: str | None
    model: str | None
    prompt_version: str
    latency_ms: int
    created_at: datetime | None
    outcomes: list[OutcomeOut] = Field(default_factory=list)


class PendingResponse(BaseModel):
    revision_id: UUID
    revision_label: str
    answer_id: UUID
    answer_label: str


class PlaybookState(BaseModel):
    proposed_id: UUID | None
    proposed_name: str | None
    confirmed_id: UUID | None
    confirmed_name: str | None
    change_reason: str | None
    options: list[dict]
    reason_min: int
    reason_limit: int


class PaperRouteOut(BaseModel):
    paper_matter: bool
    draft_needed: bool
    request_drafts: int
    versions: list[VersionOut]
    revisions: list[RevisionOut]
    pending_response: PendingResponse | None
    response: ResponseRunOut | None
    playbook: PlaybookState


class AdoptOut(BaseModel):
    adopted: list[UUID]
    failed: list[dict]


class ChangeEntry(BaseModel):
    kind: str
    position: int
    where: str | None
    before: str | None
    after: str | None


class CompareOut(BaseModel):
    from_label: str
    to_label: str
    changes: list[ChangeEntry]


class PlaybookChange(BaseModel):
    playbook_id: UUID
    reason: str = Field(default="", max_length=2000)


class MarkSent(BaseModel):
    how: SendChannel


class OutcomeConfirm(BaseModel):
    outcome: Outcome
    reason: str | None = Field(default=None, max_length=2000)
