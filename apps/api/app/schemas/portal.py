"""Response shapes for requesters and external parties.

Each is an explicit allow-list. A field added to the matching Legal schema is
not sent to the portal until somebody adds it here on purpose.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import Field

from app.schemas.common import ApiModel


class PortalAttachment(ApiModel):
    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    purpose: str | None = None
    created_at: datetime


class PortalRequest(ApiModel):
    """The requester's own request, as they wrote it, for reading or editing."""

    id: UUID
    reference: str
    entity: str
    subject: str
    purpose: str | None
    proposed_counterparty: str | None
    required_date: date | None
    value_amount: float | None
    value_currency: str
    created_at: datetime
    answers: dict[str, Any] = Field(default_factory=dict)
    requester_department: str | None = None
    urgent: bool = False
    urgency_reason: str | None = None
    counterparty_deadline: date | None = None
    guided: bool = False
    attachments: list[PortalAttachment] = Field(default_factory=list)
    status: str
    revision: int = 1
    editable: bool = False
    returned: bool = False


class PortalLegacyRequest(PortalRequest):
    """A request from before the guided intake, whose form still edits the
    declaration the requester ticked. A guided request's flags are worked out
    by the platform from the answers and are never sent back."""

    personal_data: bool
    special_category_data: bool
    third_party_confidential: bool
    leaves_nigeria: bool


class PortalCounterparty(ApiModel):
    legal_name: str


class PortalContract(ApiModel):
    id: UUID
    reference: str
    entity: str
    agreement_type: str
    status: str
    counterparty: PortalCounterparty | None = None
    matter_number: str | None = None
    effective_date: date | None
    end_date: date | None
    renewal_type: str
    notice_period_days: int | None
    termination_deadline: date | None = None
    value_amount: float | None
    value_currency: str
    governing_law: str
    executed_at: datetime | None
    payment_terms: str | None = None
    key_deliverables: str | None = None
    user_department: str | None = None
    contract_owner_name: str | None = None
    amends_reference: str | None = None
    open_issue_count: int = 0
    open_change_count: int = 0


class PortalIssue(ApiModel):
    id: UUID
    reference: str
    issue_type: str
    severity: str
    title: str
    description: str
    occurred_on: date | None
    evidence_note: str | None
    raised_by_name: str | None = None
    status: str
    resolution: str | None
    resolved_at: datetime | None
    settled: bool = False
    created_at: datetime


class PortalChangeRequest(ApiModel):
    id: UUID
    reference: str
    change_type: str
    rationale: str
    proposed_changes: str
    financial_effect: str | None
    value_delta: float | None
    value_currency: str | None
    financial_note: str | None
    timeline_effect: str | None
    proposed_end_date: date | None
    timeline_note: str | None
    requested_by_name: str | None = None
    decision: str
    decision_reason: str | None
    decided_at: datetime | None
    created_at: datetime
    resulting_matter_number: str | None = None


class PortalAwaitingDecision(ApiModel):
    """A draft waiting on the person reading it, without the approval chain."""

    approval_id: UUID
    step_name: str
    due_at: datetime | None
    changes_requested: str | None
    matter_number: str
    matter_title: str
    counterparty: str | None
    value_amount: float | None
    value_currency: str | None
    document_id: UUID
    document_name: str


class PortalDecision(ApiModel):
    """The caller's own step after they decide it."""

    id: UUID
    step_name: str
    decision: str
    comments: str | None
    decided_at: datetime | None


class PortalSectionReview(ApiModel):
    adequate: bool | None = None
    reasons: str | None = None
    recommendations: str | None = None
    responsibility: str | None = None
    due_date: date | None = None
    assessed_by: str | None = None


class PortalAssessment(ApiModel):
    """A DPIA as the person who raised it reads it: their answers and Legal's
    findings addressed to them, not the risk register behind the decision."""

    id: UUID
    reference: str
    assessment_type: str
    title: str
    entity: str
    captured: dict[str, Any] = Field(default_factory=dict)
    submitted_at: datetime | None = None
    review_date: date | None = None
    dpo_review: dict[str, PortalSectionReview] = Field(default_factory=dict)
    imported_fields: list[str] = Field(default_factory=list)
    final_decision: str | None = None
    final_decision_reason: str | None = None


class PortalConsultantReview(ApiModel):
    """External counsel see their brief and what they sent back, nothing else."""

    id: UUID
    brief: str
    due_date: date | None
    status: str
    comments: str | None
    returned_at: datetime | None
    created_at: datetime
    matter_number: str | None = None
    matter_title: str | None = None
    document_name: str | None = None
