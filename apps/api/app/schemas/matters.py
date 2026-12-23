"""Matter, library, document and contract shapes."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_serializer

from app.core import context
from app.schemas.common import ApiModel, CounterpartyBrief


class SlaOut(BaseModel):
    target_hours: int | None
    elapsed_hours: float
    running: bool
    breached: bool
    near_breach: bool
    remaining_hours: float | None


class MatterListItem(ApiModel):
    id: UUID
    number: str
    entity: str
    title: str
    practice_code: str
    risk_tier: str
    status: str
    next_action: str | None
    due_date: date | None
    blocker: str | None
    privacy_flag: bool
    privacy_reasons: list[str] = Field(default_factory=list)
    restricted: bool
    responsible_lawyer_id: UUID | None
    record_class: str = "live"
    counterparty: CounterpartyBrief | None = None
    days_open: int = 0
    sla: SlaOut | None = None


class MatterOut(MatterListItem):
    request_id: UUID | None
    requester_id: UUID | None
    business_owner_id: UUID | None
    classification: str
    tier_rationale: list[str]
    tier_overridden: bool
    tier_override_reason: str | None
    value_amount: float | None
    value_currency: str
    state_before_hold: str | None
    agreement_type: str | None = None
    agreement_subtype: str | None = None
    template_id: UUID | None = None
    proposed_classification: dict | None = None
    classification_change_reason: str | None = None
    related_contract_id: UUID | None = None
    contract_unlisted_reason: str | None = None
    permitted_transitions: list[str] = Field(default_factory=list)
    agreed_completion_date: date | None = None
    agreed_by_id: UUID | None = None
    agreed_at: datetime | None = None
    created_at: datetime


class MatterUpdate(BaseModel):
    #: The title is the working name, not the identity. The matter number is
    #: the identity and it never changes, which is what makes renaming safe.
    title: str | None = Field(default=None, min_length=3, max_length=255)
    priority: str | None = None
    next_action: str | None = None
    due_date: date | None = None
    blocker: str | None = None
    business_owner_id: UUID | None = None


class RequestRename(BaseModel):
    revision: int = Field(default=1, ge=1)
    subject: str = Field(min_length=3, max_length=255)
    #: Optional. The requester wrote the original wording, so a note saying why
    #: it was changed is worth having when they ask.
    reason: str | None = None


class CounterpartyLink(BaseModel):
    counterparty_id: UUID
    #: Required only when a counterparty is already linked. Replacing one is a
    #: change of fact about the matter, not a correction to a blank field.
    reason: str | None = None


class ReassignRequest(BaseModel):
    owner_id: UUID
    reason: str


class TierOverride(BaseModel):
    tier: str
    reason: str


class RestrictRequest(BaseModel):
    restricted: bool
    reason: str
    named_users: list[UUID] = Field(default_factory=list)


class LinkRequest(BaseModel):
    linked_matter_id: UUID
    link_type: str = "related"


class FallbackPosition(BaseModel):
    rank: int
    text: str
    required_authority: str
    conditions: str | None = None


class ClauseVersionOut(ApiModel):
    id: UUID
    reference: str
    major: int
    minor: int
    status: str
    house_position: str
    standard_position: str | None = None
    fallbacks: list[FallbackPosition]
    unacceptable_position: str | None
    usage_conditions: str | None
    risk_notes: str | None
    approval_date: date | None
    effective_date: date | None
    review_date: date | None
    provenance: str | None = None
    change_summary: str | None = None
    proposed_by_id: UUID | None = None
    closed_reason: str | None = None
    submitted_by_id: UUID | None = None
    submitted_at: datetime | None = None
    reviewed_by_id: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    published_by_id: UUID | None = None
    published_at: datetime | None = None
    suspended_by_id: UUID | None = None
    suspended_at: datetime | None = None
    suspension_reason: str | None = None


class ClauseVariantOut(ApiModel):
    id: UUID
    code: str
    title: str
    entity_scope: str
    agreement_type: str
    subtype: str
    transaction_role: str
    source_url: str | None
    current: ClauseVersionOut | None = None
    versions: list[ClauseVersionOut] = Field(default_factory=list)


class ClauseOut(ApiModel):
    id: UUID
    category: str
    name: str
    family: str | None = None
    owner_id: UUID | None
    entity_applicability: list[str]
    jurisdiction: str
    required_for_types: list[str]
    current: ClauseVersionOut | None = None
    versions: list[ClauseVersionOut] = Field(default_factory=list)
    variants: list[ClauseVariantOut] = Field(default_factory=list)


class TemplateVariable(BaseModel):
    name: str
    label: str
    type: str = "string"
    mandatory: bool = True
    source_field: str | None = None
    pattern: str | None = None
    format: str | None = None
    default: Any = None
    #: Where the value is filled from, named in the field dictionary.
    source: str | None = None
    #: The omission rule of an optional field: not_applicable or remove.
    omit: str | None = None


class TemplatePlaceholder(BaseModel):
    #: As written in the document, so the person recognises it.
    label: str
    #: What it is asked for and supplied under.
    name: str
    #: The fact it fills from, where the record already holds one.
    fact: str | None = None
    #: True where the matter answers it and nobody needs to be asked.
    supplied: bool = False


class TemplateVersionOut(ApiModel):
    id: UUID
    reference: str
    major: int
    minor: int
    status: str
    body: list[dict]
    variables: list[TemplateVariable]
    clause_references: list[str]
    approval_date: date | None
    effective_date: date | None
    review_date: date | None
    change_summary: str | None
    proposed_by_id: UUID | None = None
    closed_reason: str | None = None
    submitted_by_id: UUID | None = None
    submitted_at: datetime | None = None
    reviewed_by_id: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    published_by_id: UUID | None = None
    published_at: datetime | None = None
    suspended_by_id: UUID | None = None
    suspended_at: datetime | None = None
    suspension_reason: str | None = None
    #: Set where this version came from a Word document. It is what makes the
    #: clause candidates extracted at import reachable from the template.
    import_id: UUID | None = None
    source_url: str | None = None
    source_filename: str | None = None
    #: Blanks written the way a Word template writes them, [Company Name]
    #: rather than {{company_name}}, derived from the body rather than stored.
    #: An imported template declares no variables, so without this the
    #: interface has nothing to ask for and generation refuses on blanks the
    #: person was never given a chance to fill.
    placeholders: list[TemplatePlaceholder] = Field(default_factory=list)


class TemplateOut(ApiModel):
    id: UUID
    code: str
    name: str
    agreement_type: str
    subtype: str = ""
    owner_id: UUID | None
    entity_applicability: list[str]
    jurisdiction: str
    record_class: str = "live"
    current: TemplateVersionOut | None = None
    versions: list[TemplateVersionOut] = Field(default_factory=list)


class VersionProposal(BaseModel):
    change_summary: str
    house_position: str | None = None
    standard_position: str | None = None
    fallbacks: list[FallbackPosition] | None = None
    unacceptable_position: str | None = None
    body: list[dict] | None = None
    variables: list[TemplateVariable] | None = None
    effective_date: date | None = None
    review_date: date | None = None
    #: Set only to replace the open proposal: its reference, and why.
    replaces: str | None = None
    replace_reason: str | None = None


class DraftAddition(BaseModel):
    """A change added to a proposal that is already open."""

    change_summary: str
    house_position: str | None = None
    standard_position: str | None = None
    fallbacks: list[FallbackPosition] | None = None
    unacceptable_position: str | None = None


class WithdrawProposal(BaseModel):
    reason: str | None = None


class OpenDraftOut(BaseModel):
    """The proposal already open on a clause or template, and what the caller may do."""

    kind: str
    code: str
    reference: str
    status: str
    proposed_by_id: UUID | None
    proposed_by: str | None
    created_at: datetime
    change_summary: str | None
    base_reference: str | None
    href: str
    yours: bool
    can_add: bool
    can_withdraw: bool
    withdraw_needs_reason: bool
    can_replace: bool
    wording: dict[str, Any] | None = None


class ClauseCreate(BaseModel):
    """A new clause category, with the first draft of its house position."""

    category: str = Field(min_length=2, max_length=16)
    name: str = Field(min_length=2, max_length=255)
    house_position: str = Field(min_length=1)
    fallbacks: list[FallbackPosition] = Field(default_factory=list)
    unacceptable_position: str | None = None
    entity_applicability: list[str] = Field(default_factory=lambda: ["DSN", "EAI"])
    jurisdiction: str = "Nigeria"
    required_for_types: list[str] = Field(default_factory=list)
    effective_date: date | None = None
    review_date: date | None = None
    change_summary: str | None = None


class VersionDiffLine(BaseModel):
    kind: str
    text: str


class VersionDiff(BaseModel):
    from_reference: str
    to_reference: str
    lines: list[VersionDiffLine]


class GenerateRequest(BaseModel):
    template_reference: str
    matter_id: UUID
    facts: dict[str, Any] = Field(default_factory=dict)
    name: str | None = None


class BlockOut(BaseModel):
    key: str
    number: str
    heading: str
    text: str
    provenance: str
    source_reference: str | None
    novel: bool
    role: str = ""


class CheckOut(BaseModel):
    name: str
    passed: bool
    detail: str
    items: list[str] = Field(default_factory=list)
    blocking: bool = False


class LatestVersionOut(BaseModel):
    id: UUID
    name: str
    version: int
    signed: bool
    ai_proposed: bool
    drive_url: str | None


class DocumentOut(ApiModel):
    id: UUID
    matter_id: UUID | None
    name: str
    document_type: str
    version: int
    template_version_ref: str | None
    clause_versions: list[str]
    content_hash: str | None
    classification: str
    immutable: bool
    novel_clause_count: int
    open_items: list[str]
    blocks: list[BlockOut]
    consistency_checks: list[CheckOut]
    generated_at: datetime | None
    #: True where the signed file is held here rather than merely referenced
    #: at the service that stamped it. The blocks are the wording, which is
    #: what it was before anybody signed; the signatures are on the file.
    signed_copy_held: bool = False
    drive_url: str | None = None
    drive_version: str | None = None
    drive_modified_at: datetime | None = None
    drive_modified_by_name: str | None = None
    drive_modified_by_email: str | None = None
    drive_closed: str | None = None
    latest: LatestVersionOut | None = None
    party_details_changed: dict | None = None
    party_details_cleared: dict | None = None
    side: str = "dsn"
    revises_document_id: UUID | None = None
    sent_at: datetime | None = None
    sent_how: str | None = None
    record_class: str = "live"
    ai_proposed: bool = False
    accepted_by_id: UUID | None = None
    accepted_at: datetime | None = None

    @field_serializer("content_hash")
    def _hash_for_caller(self, value: str | None) -> str | None:
        return value if context.sees_hashes() else None


class IntegrityOut(BaseModel):
    status: str
    basis: str
    detail: str
    checked_at: datetime


class DriveStatusOut(BaseModel):
    drive_version: str | None
    frozen_version: str | None
    modified_at: datetime | None
    modified_by_name: str | None
    modified_by_email: str | None
    trashed: bool
    newer_in_drive: bool


class DriveLinkIn(BaseModel):
    url: str = Field(max_length=8192)


class ApprovalOut(ApiModel):
    id: UUID
    step_index: int
    step_name: str
    step_mode: str
    approver_id: UUID | None
    approver_role: str | None
    decision: str
    comments: str | None
    document_hash: str
    due_at: datetime | None
    decided_at: datetime | None
    invalidated_by_event: str | None
    decision_before_invalidation: str | None = None
    invalidated_at: datetime | None = None
    invalidated_by_name: str | None = None
    invalidated_by_change_id: UUID | None = None
    carried_from_id: UUID | None = None
    carry_reason: str | None = None
    carried_by_name: str | None = None
    carried_at: datetime | None = None
    document_id: UUID | None = None
    actionable: bool = False
    #: Who is being asked, by name. The screen showed a role and a step name,
    #: which does not tell the reader whose desk it is sitting on.
    approver_name: str | None = None
    #: Why this chain looks the way it does, carried from the snapshot. A
    #: step left out, or a step that is a sign-off rather than a review. Not
    #: answerable later from the steps alone.
    notes: list[str] = Field(default_factory=list)


class AwaitingDecision(ApiModel):
    """One approval step waiting on the caller, with what they need to decide it."""

    approval_id: UUID
    step_name: str
    due_at: datetime | None
    changes_requested: str | None
    matter_id: UUID
    matter_number: str
    matter_title: str
    entity: str
    counterparty: str | None
    value_amount: float | None
    value_currency: str | None
    document_id: UUID
    document_name: str
    document_hash: str


class ApprovalDecisionRequest(BaseModel):
    decision: str
    comments: str | None = None


class SignatureRequestCreate(BaseModel):
    document_id: UUID
    signers: list[dict] = Field(default_factory=list)


class SignatureOut(ApiModel):
    id: UUID
    document_id: UUID
    document_hash: str
    provider: str
    external_reference: str | None
    signers: list[dict]
    status: str
    completed_at: datetime | None


class PartyDetailsConfirm(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class WetInkExecution(BaseModel):
    document_id: UUID
    signature_date: date
    signatories: list[str]
    reason: str


class ContractOut(ApiModel):
    id: UUID
    reference: str
    matter_id: UUID | None
    origin: str = "platform"
    entity: str
    agreement_type: str
    effective_date: date | None
    end_date: date | None
    renewal_type: str
    notice_period_days: int | None
    value_amount: float | None
    value_currency: str
    governing_law: str
    signature_status: str
    executed_at: datetime | None
    content_hash: str | None
    authoritative: bool
    executed_outside_platform: bool
    counterparty: CounterpartyBrief | None = None
    matter_number: str | None = None
    """The matter this agreement came out of, named rather than linked from the
    list, so the archive does not read as a way back to where you started."""

    # The register, section 14 of the guide.
    status: str = "executed"
    user_department: str | None = None
    contract_owner_name: str | None = None
    payment_terms: str | None = None
    key_deliverables: str | None = None
    termination_deadline: date | None = None
    remarks: str | None = None
    amends_contract_id: UUID | None = None
    amends_reference: str | None = None
    open_issue_count: int = 0
    open_change_count: int = 0
    party_snapshot: dict | None = None
    agreement_subtype: str | None = None
    signing_date: date | None = None
    start_date: date | None = None
    renewal_date: date | None = None
    recorded_by_id: UUID | None = None
    verified_by_id: UUID | None = None
    verified_at: datetime | None = None
    verification: dict = {}
    approved_document_id: UUID | None = None
    template_version_ref: str | None = None
    clause_versions: list | None = None
    playbook_version_ref: str | None = None
    record_class: str = "live"


class VerificationFields(BaseModel):
    agreement_type: str | None = None
    agreement_subtype: str | None = None
    signing_date: date | None = None
    effective_date: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    renewal_date: date | None = None
    termination_deadline: date | None = None
    notice_period_days: int | None = None


class VerifyExecution(VerificationFields):
    confirm: bool = False


class VerificationCheck(BaseModel):
    key: str
    label: str
    ok: bool
    detail: str


class PersonRef(BaseModel):
    id: UUID
    name: str


class VerificationOut(BaseModel):
    status: str
    recorded_by: PersonRef | None = None
    verified_by: PersonRef | None = None
    verified_at: datetime | None = None
    can_verify: bool = False
    cannot_verify_reason: str | None = None
    checks: list[VerificationCheck] = []
    fields: VerificationFields = VerificationFields()


class ObligationOut(ApiModel):
    id: UUID
    reference: str
    name: str
    description: str | None
    obligation_type: str
    source_clause: str | None
    source_quote: str | None
    owner_id: UUID | None
    due_date: date | None
    recurrence: str
    lead_time_days: int
    evidence_required: bool
    evidence_reference: str | None
    status: str
    completed_at: datetime | None
    decision_options: list[str]
    decision_taken: str | None
    contract_id: UUID | None
    matter_id: UUID | None = None
    days_until_due: int | None = None
    overdue: bool = False

    contract_reference: str | None = None
    counterparty_name: str | None = None
    matter_number: str | None = None
    """Which agreement this duty came out of.

    A list of duties with no agreement beside them is a list of orphans: the
    reader cannot tell whose contract they belong to, and has no route back to
    the clause they were drawn from.
    """


class ObligationDecision(BaseModel):
    decision: str
    edited_name: str | None = None
    edited_due_date: date | None = None
    owner_id: UUID | None = None
    reason: str | None = None


class ObligationCompletion(BaseModel):
    evidence_reference: str | None = None
    evidence_note: str | None = None
    decision_taken: str | None = None


class FindingOut(ApiModel):
    id: UUID
    sequence: int
    title: str
    their_reference: str | None
    clause_absent: bool
    severity: str
    clause_category: str | None
    clause_version_ref: str | None
    their_text: str | None
    house_position: str | None
    suggested_redline: str | None
    required_authority: str
    matches_preapproved_fallback: bool
    decision: str
    decided_at: datetime | None
    clearance_rule: str | None
    edited_text: str | None = None
    document_id: UUID | None = None
    block_key: str | None = None
    """Which clause of their paper this is about, so the editor can be taken
    to it. Null on an absent clause, and null where the block could not be told
    from its neighbours."""

    round: int = 1
    carried_from_id: UUID | None = None
    settled_in_round: int | None = None


class RoundSummary(ApiModel):
    """What changed between one pass over their paper and the next.

    The third number is the one that pays for this: a point raised for the
    first time in a later round is something the counterparty altered while the
    argument was about something else, and no checklist catches it.
    """

    round: int
    document_id: UUID | None
    document_name: str | None
    total: int
    settled: int
    still_open: int
    newly_raised: int


class FindingDecision(BaseModel):
    decision: str
    edited_text: str | None = None
    reason: str | None = None


class ImportCandidateAcceptance(BaseModel):
    index: int
    category: str | None = None
    text: str | None = None


class ImportAcceptance(BaseModel):
    accepted: list[ImportCandidateAcceptance] = Field(default_factory=list)
    rejected: list[int] = Field(default_factory=list)


class AutoIssueRequest(BaseModel):
    template_reference: str
    facts: dict = Field(default_factory=dict)
    signers: list[dict] = Field(default_factory=list)
    name: str | None = None
