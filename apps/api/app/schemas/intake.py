"""Request and intake shapes, M01."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel
from app.schemas.requested_changes import RequestedChangeOut


class FieldDefinition(BaseModel):
    name: str
    label: str
    type: str = "string"
    help_text: str | None = None
    #: What the number is counted in. Rendered beside the box, because a bare
    #: number field asks the person filling it in to guess the unit.
    unit: str | None = None
    options: list[str] = Field(default_factory=list)
    mandatory: bool = False
    #: Shown only when this expression is true against the answers so far.
    condition: str | None = None
    progressive: bool = False
    pattern: str | None = None


class RequestTypeOut(ApiModel):
    id: UUID
    code: str
    business_label: str
    description: str | None
    agreement_type: str
    practice_code: str
    fields: list[FieldDefinition]
    mandatory_fields: list[str]
    sla_hours: int
    sort_order: int


class RequestCreate(BaseModel):
    revision: int = Field(default=1, ge=1)
    request_type_code: str
    entity: str
    subject: str
    purpose: str | None = None
    proposed_counterparty: str | None = None
    counterparty_id: UUID | None = None
    required_date: date | None = None
    value_amount: float | None = None
    value_currency: str = "NGN"
    personal_data: bool = False
    special_category_data: bool = False
    third_party_confidential: bool = False
    leaves_nigeria: bool = False
    answers: dict[str, Any] = Field(default_factory=dict)


class AttachmentOut(ApiModel):
    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    scan_status: str
    purpose: str | None = None
    created_at: datetime
    replaced_at: datetime | None = None


class RequestOut(ApiModel):
    id: UUID
    reference: str
    entity: str
    subject: str
    purpose: str | None
    status: str
    proposed_counterparty: str | None
    required_date: date | None
    value_amount: float | None
    value_currency: str
    privacy_flag: bool
    personal_data: bool
    special_category_data: bool
    third_party_confidential: bool
    leaves_nigeria: bool
    suggested_tier: str | None
    tier_rationale: list[str]
    suggested_owner_id: UUID | None
    owner_rationale: str | None
    acknowledged_at: datetime | None
    created_at: datetime
    answers: dict[str, Any]
    requester_department: str | None = None
    urgent: bool = False
    urgency_reason: str | None = None
    counterparty_deadline: date | None = None
    guided: bool = False
    record_class: str = "live"
    attachments: list[AttachmentOut] = Field(default_factory=list)
    revision: int = 1
    editable: bool = False
    returned: bool = False


class TimelineEntry(BaseModel):
    stage: str
    label: str
    occurred_at: datetime | None
    current: bool = False
    done: bool = False
    owner_first_name: str | None = None


class AwaitingConfirmation(BaseModel):
    """A draft waiting on the person who asked for it.

    Legal drafts, and the business is the only party that knows whether the
    draft is the deal they agreed. Nothing asked them before this: the platform
    produced a document and routed it internally, and the requester found out
    what was in their agreement when it was already signed.
    """

    approval_id: UUID
    document_id: UUID
    document_name: str
    step_name: str
    due_at: datetime | None
    #: Set where they have already asked for a change and are waiting on a new
    #: draft, so the portal shows what they said rather than asking again.
    changes_requested: str | None = None


class PendingConfirmation(BaseModel):
    """The requester's own confirmation step, without the document behind it."""

    approval_id: UUID
    document_name: str
    due_at: datetime | None
    changes_requested: str | None = None


class RequestStatusOut(BaseModel):
    """What a requester sees. No other requester's data is visible.

    ``status`` is one of the controlled requester statuses and
    ``next_action_by`` says whose turn it is, both worked out on read.
    """

    #: The portal reads a draft by request, and had only the reference, which
    #: is the name of the thing rather than a way to reach it.
    id: UUID
    reference: str
    subject: str
    status: str
    next_action_by: str | None
    owner_first_name: str | None
    requested_date: date | None = None
    agreed_date: date | None = None
    date_state: str = "not_confirmed"
    overdue_since: date | None = None
    revised: bool = False
    revised_at: datetime | None = None
    last_update: datetime
    matter_number: str | None
    timeline: list[TimelineEntry]
    awaiting_confirmation: PendingConfirmation | None = None
    request_type_code: str | None = None
    legal_note: str | None = None
    editable: bool = False
    returned: bool = False
    can_request_change: bool = False
    out_for_signature: bool = False
    can_raise_again: bool = False
    changes: list[RequestedChangeOut] = Field(default_factory=list)


class DraftBlock(BaseModel):
    number: str
    heading: str
    text: str


class DraftForConfirmation(BaseModel):
    """The draft as the requester reads it.

    Deliberately the assembled text rather than the file. They are confirming
    that the terms are the ones they asked for, and a download is a copy of a
    confidential agreement leaving the platform for a reason nobody needs.
    """

    reference: str
    subject: str
    document_name: str
    generated_at: datetime | None
    blocks: list[DraftBlock] = Field(default_factory=list)
    approval_id: UUID
    step_name: str
    changes_requested: str | None = None


class RequestAnswer(BaseModel):
    """One question as it was put and the answer as it was given.

    The label travels with the value because a triage screen showing
    `term_months: 24` asks the reader to know the form. Showing the question
    the requester actually saw does not.
    """

    name: str
    label: str
    value: str
    number: str | None = None


class AttachmentBrief(BaseModel):
    id: UUID
    filename: str
    content_type: str
    size_bytes: int
    scan_status: str
    purpose: str | None = None
    replaced_at: datetime | None = None


class AnswerChange(BaseModel):
    label: str
    before: str
    after: str


class RequestEdit(BaseModel):
    number: int
    saved_at: datetime
    changes: list[AnswerChange] = Field(default_factory=list)
    files_added: list[str] = Field(default_factory=list)
    files_replaced: list[str] = Field(default_factory=list)


class EditConflict(BaseModel):
    """A value Legal corrected that the requester has since answered differently."""

    field: str
    label: str
    legal_value: str
    requester_value: str


class SettleConflict(BaseModel):
    use: Literal["legal", "requester"]
    revision: int = Field(default=1, ge=1)


class AnswerSection(BaseModel):
    key: str
    number: str | None = None
    title: str
    answers: list[RequestAnswer] = Field(default_factory=list)


class RouteSuggestion(BaseModel):
    agreement_type: str
    label: str


class ProposedRoute(BaseModel):
    template: str | None = None
    template_candidates: list[str] = Field(default_factory=list)
    agreement_type: str
    agreement_label: str
    also_consider: list[RouteSuggestion] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class RequestDetail(BaseModel):
    """What the requester sent, for the person deciding what to do with it."""

    id: UUID
    reference: str
    entity: str
    request_type: str
    subject: str
    purpose: str | None = None
    requester_name: str | None = None
    requester_email: str | None = None
    requester_department: str | None = None
    urgent: bool = False
    urgency_reason: str | None = None
    counterparty_deadline: date | None = None
    proposed_counterparty: str | None = None
    required_date: date | None = None
    value_amount: float | None = None
    value_currency: str = "NGN"
    personal_data: bool = False
    special_category_data: bool = False
    third_party_confidential: bool = False
    leaves_nigeria: bool = False
    privacy_reasons: list[str] = Field(default_factory=list)
    status: str
    submitted_at: datetime
    answers: list[RequestAnswer] = Field(default_factory=list)
    sections: list[AnswerSection] = Field(default_factory=list)
    original_sections: list[AnswerSection] = Field(default_factory=list)
    proposed_route: ProposedRoute | None = None
    attachments: list[AttachmentBrief] = Field(default_factory=list)
    revision: int = 1
    raised_from_id: UUID | None = None
    raised_from_reference: str | None = None
    edits: list[RequestEdit] = Field(default_factory=list)
    edit_conflicts: list[EditConflict] = Field(default_factory=list)


class TriageProposal(BaseModel):
    tier: str
    tier_rationale: list[str]
    tier_1_eligible: bool
    triggers_privacy_assessment: bool
    proposed_owner: UUID | None
    owner_rationale: str | None
    request: RequestDetail | None = None
    classification: TriageClassification | None = None


class ClassificationOption(BaseModel):
    code: str
    label: str
    subtypes: list[str]


class TemplateChoice(BaseModel):
    id: UUID
    name: str
    agreement_type: str
    subtype: str


class ExecutedAgreement(BaseModel):
    id: UUID
    name: str
    reference: str
    effective_date: date | None


class PlaybookChoice(BaseModel):
    id: UUID
    name: str
    agreement_type: str
    subtype: str
    version: int


class ProposedClassification(BaseModel):
    agreement_type: str
    agreement_subtype: str | None = None
    template_id: UUID | None = None
    template_name: str | None = None


class TriageClassification(BaseModel):
    proposed: ProposedClassification
    agreement_types: list[ClassificationOption]
    templates: list[TemplateChoice]
    needs_contract: bool
    existing_contract: ExecutedAgreement | None = None
    reason_limit: int
    paper_review: bool = False
    playbooks: list[PlaybookChoice] = Field(default_factory=list)
    proposed_playbook_id: UUID | None = None


class AcceptRequest(BaseModel):
    revision: int = Field(default=1, ge=1)
    tier: str | None = None
    tier_change_reason: str | None = None
    owner_id: UUID | None = None
    practice_code: str | None = None
    priority: str = "normal"
    restricted: bool = False
    agreement_type: str | None = None
    agreement_subtype: str | None = None
    template_id: UUID | None = None
    classification_change_reason: str | None = None
    related_contract_id: UUID | None = None
    contract_unlisted_reason: str | None = None
    playbook_id: UUID | None = None
    playbook_change_reason: str | None = Field(default=None, max_length=2000)


class ReturnRequest(BaseModel):
    revision: int = Field(default=1, ge=1)
    reason: str
    missing_information: list[str] = Field(default_factory=list)


class CloseRequest(BaseModel):
    revision: int = Field(default=1, ge=1)
    reason: str
    answer: str | None = None
