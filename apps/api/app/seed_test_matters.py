"""Create a realistic [TEST] matter set for local development.

Covers every matter state for DSN and EAI, plus input variants: every seeded
request type, individual and organisation counterparties, blank optional
intake fields, "I do not know" answers, counterparty paper, AI proposed
drafts (accepted, not accepted and rejected), resubmission after a return
for information, and lifecycle work (amend, renew, terminate, expiry).

Idempotent on (entity, exact title): a second run without --reset creates
nothing. With --reset, only rows belonging to matters whose title starts
with "[TEST] " are deleted first, then the set is seeded again. Rows in
audit_event are left in place on reset: the audit store is append-only
(the audit_event_append_only trigger refuses UPDATE and DELETE).
Development only.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select, text

from app.db.models.ai import AIInteraction
from app.db.models.contract import (
    Approval,
    Contract,
    ContractChangeRequest,
    ContractClosureItem,
    ContractIssue,
    Obligation,
    SignatureRequest,
)
from app.db.models.conversation import Conversation
from app.db.models.counterparty import Counterparty
from app.db.models.counterparty_round import MarkupOutcome, MarkupResponse
from app.db.models.document import Document, ReviewFinding
from app.db.models.governance import Assessment, Communication, ExtractedValue
from app.db.models.intake import Attachment, Request, RequestType
from app.db.models.library import Template, TemplateVersion
from app.db.models.matter import (
    AuditEngagement,
    CompletionDateChange,
    ConsultantReview,
    DecisionRecord,
    EmergencyAccess,
    Matter,
    MatterAccess,
    MatterLink,
    MatterTransition,
    SigningDelegation,
)
from app.db.models.organisation import User, UserEntity
from app.db.models.platform import MemoryChunk, Notification
from app.db.models.review_check import DocumentChange, GenerationFinding, GenerationReview
from app.db.session import owner_session
from app.domain import intake_form
from app.domain.enums import (
    DataClass,
    DocumentSide,
    DocumentType,
    MatterState,
    ObligationStatus,
    RiskTier,
    Severity,
    VersionStatus,
)
from app.services import sequences
from app.services.hashing import content_hash

ENTITIES = ("DSN", "EAI")
PREFIX = "[TEST] "
PRACTICE = "COM"
APPROVER_EMAIL = "adaeze.okafor@dsn.example"
REQUESTER_EMAIL = {
    "DSN": "tunde.bakare@dsn.example",
    "EAI": "ngozi.adeyemi@dsn.example",
}
LAWYER_EMAILS = {
    "DSN": ("chidi.nwosu@dsn.example", "ifeoma.chukwu@dsn.example"),
    "EAI": ("ifeoma.chukwu@dsn.example", "amaka.eze@dsn.example"),
}
COUNTERPARTY_REFS = (
    "CPT-0019",
    "CPT-0031",
    "CPT-0047",
    "CPT-0052",
    "CPT-0064",
    "CPT-0071",
    "CPT-0080",
)
STATE_TITLES = {
    MatterState.SUBMITTED: "Request submitted, awaiting triage",
    MatterState.RETURNED_FOR_INFORMATION: "Returned to requester for information",
    MatterState.IN_TRIAGE: "In triage, assessing the request",
    MatterState.ACCEPTED: "Accepted at triage, drafting to start",
    MatterState.DRAFTING: "Drafting in progress",
    MatterState.IN_REVIEW: "Counterparty paper under review",
    MatterState.ESCALATED: "Escalated, outside playbook position",
    MatterState.IN_APPROVAL: "In approval, legal lead to decide",
    MatterState.AWAITING_SIGNATURE: "Approved, awaiting signature",
    MatterState.EXECUTED: "Executed agreement filed",
    MatterState.ACTIVE: "Active agreement, renewal tracked",
    MatterState.AMENDED: "Agreement amended by variation",
    MatterState.EXPIRED: "Agreement expired, close out",
    MatterState.TERMINATED: "Agreement terminated early",
    MatterState.ARCHIVED: "Archived agreement file",
    MatterState.ON_HOLD: "On hold awaiting counterparty",
    MatterState.CLOSED_WITHOUT_MATTER: "Closed without opening a matter",
}
NEXT_ACTION = {
    MatterState.SUBMITTED: "Awaiting triage",
    MatterState.RETURNED_FOR_INFORMATION: "Awaiting requester information",
    MatterState.IN_TRIAGE: "Triage in progress",
    MatterState.ACCEPTED: "Start drafting",
    MatterState.DRAFTING: "Draft in preparation",
    MatterState.IN_REVIEW: "Clear review findings",
    MatterState.ESCALATED: "Awaiting legal lead decision",
    MatterState.IN_APPROVAL: "Approval pending",
    MatterState.AWAITING_SIGNATURE: "Counterparty to sign",
    MatterState.EXECUTED: "Verify execution and file agreement",
    MatterState.ACTIVE: "Monitor obligations and renewal",
    MatterState.AMENDED: "Variation drafted, original agreement unchanged",
    MatterState.EXPIRED: "Close out expired agreement",
    MatterState.TERMINATED: "Close out terminated agreement",
    MatterState.ARCHIVED: "Archive file",
    MatterState.ON_HOLD: "On hold, awaiting counterparty",
    MatterState.CLOSED_WITHOUT_MATTER: "Closed, no matter opened",
}
_S = MatterState
_PATHS: dict[MatterState, list[MatterState]] = {
    _S.SUBMITTED: [_S.SUBMITTED],
    _S.RETURNED_FOR_INFORMATION: [_S.SUBMITTED, _S.IN_TRIAGE, _S.RETURNED_FOR_INFORMATION],
    _S.IN_TRIAGE: [_S.SUBMITTED, _S.IN_TRIAGE],
    _S.ACCEPTED: [_S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED],
    _S.DRAFTING: [_S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING],
    _S.IN_REVIEW: [_S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW],
    _S.ESCALATED: [_S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.ESCALATED],
    _S.IN_APPROVAL: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
    ],
    _S.AWAITING_SIGNATURE: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE,
    ],
    _S.EXECUTED: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED,
    ],
    _S.ACTIVE: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED, _S.ACTIVE,
    ],
    _S.AMENDED: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED, _S.ACTIVE, _S.AMENDED,
    ],
    _S.EXPIRED: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED, _S.ACTIVE, _S.EXPIRED,
    ],
    _S.TERMINATED: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED, _S.ACTIVE, _S.TERMINATED,
    ],
    _S.ARCHIVED: [
        _S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.IN_REVIEW, _S.IN_APPROVAL,
        _S.AWAITING_SIGNATURE, _S.EXECUTED, _S.ACTIVE, _S.ARCHIVED,
    ],
    _S.ON_HOLD: [_S.SUBMITTED, _S.IN_TRIAGE, _S.ACCEPTED, _S.DRAFTING, _S.ON_HOLD],
    _S.CLOSED_WITHOUT_MATTER: [_S.SUBMITTED, _S.IN_TRIAGE, _S.CLOSED_WITHOUT_MATTER],
}
RESUBMITTED_PATH = [_S.SUBMITTED, _S.IN_TRIAGE, _S.RETURNED_FOR_INFORMATION, _S.IN_TRIAGE]
DRAFT_DOC_STATES = {
    MatterState.DRAFTING,
    MatterState.IN_REVIEW,
    MatterState.ESCALATED,
    MatterState.IN_APPROVAL,
    MatterState.AWAITING_SIGNATURE,
    MatterState.ON_HOLD,
}
EXECUTED_DOC_STATES = {
    MatterState.EXECUTED,
    MatterState.ACTIVE,
    MatterState.AMENDED,
    MatterState.EXPIRED,
    MatterState.TERMINATED,
    MatterState.ARCHIVED,
}
CONTRACT_STATUS = {
    MatterState.EXECUTED: "executed",
    MatterState.ACTIVE: "active",
    MatterState.AMENDED: "active",
    MatterState.EXPIRED: "expired",
    MatterState.TERMINATED: "terminated",
    MatterState.ARCHIVED: "closed",
}
VALUE_STATES = {
    MatterState.ACCEPTED,
    MatterState.DRAFTING,
    MatterState.IN_REVIEW,
    MatterState.ESCALATED,
    MatterState.IN_APPROVAL,
    MatterState.AWAITING_SIGNATURE,
    MatterState.EXECUTED,
    MatterState.ACTIVE,
    MatterState.AMENDED,
}
HIGH_PRIORITY_STATES = {
    MatterState.SUBMITTED,
    MatterState.ESCALATED,
    MatterState.IN_APPROVAL,
    MatterState.AWAITING_SIGNATURE,
}
CLOCK_STOPPED = {
    MatterState.RETURNED_FOR_INFORMATION,
    MatterState.ON_HOLD,
    MatterState.CLOSED_WITHOUT_MATTER,
    MatterState.ARCHIVED,
    MatterState.EXPIRED,
    MatterState.TERMINATED,
}
OPEN_REQUEST_STATES = {
    MatterState.SUBMITTED,
    MatterState.IN_TRIAGE,
    MatterState.RETURNED_FOR_INFORMATION,
    MatterState.CLOSED_WITHOUT_MATTER,
}
AI_VARIANTS = {"ai_pending", "ai_accepted", "ai_rejected"}


def _user(session, email: str) -> User:
    user = session.execute(
        select(User).where(User.work_email == email)
    ).scalar_one_or_none()
    if user is None:
        raise SystemExit(f"No user with email {email}. Run the main seed first.")
    return user


def _lawyer(session, entity: str, index: int) -> User:
    email = LAWYER_EMAILS[entity][index % len(LAWYER_EMAILS[entity])]
    user = _user(session, email)
    access = session.execute(
        select(UserEntity).where(UserEntity.user_id == user.id, UserEntity.entity_code == entity)
    ).scalar_one_or_none()
    if access is None:
        raise SystemExit(f"User {email} has no access to entity {entity}.")
    return user


def _counterparty_by_ref(session, reference: str) -> Counterparty:
    record = session.execute(
        select(Counterparty).where(Counterparty.reference == reference)
    ).scalar_one_or_none()
    if record is None:
        record = session.execute(
            select(Counterparty).order_by(Counterparty.reference).limit(1)
        ).scalar_one_or_none()
    if record is None:
        raise SystemExit("No counterparty exists. Run the main seed first.")
    return record


def _individual_counterparty(session, fallback: Counterparty) -> Counterparty:
    record = session.execute(
        select(Counterparty)
        .where(Counterparty.counterparty_type == "individual")
        .order_by(Counterparty.reference)
        .limit(1)
    ).scalar_one_or_none()
    return record or fallback


def _contact_email(counterparty: Counterparty) -> str:
    domain = (counterparty.domain or "").strip().lower()
    if domain and "@" not in domain and "." in domain:
        return f"contracts@{domain}"
    return "contact@example.com"


def _end_date(state: MatterState, today: date) -> date | None:
    if state is MatterState.EXPIRED:
        return today - timedelta(days=30)
    if state is MatterState.TERMINATED:
        return today - timedelta(days=10)
    if state is MatterState.ARCHIVED:
        return today - timedelta(days=60)
    if state in EXECUTED_DOC_STATES:
        return today + timedelta(days=365)
    return None


def _templates(session) -> dict[str, tuple] :
    rows = session.execute(
        select(TemplateVersion, Template.id, Template.agreement_type)
        .join(Template, Template.id == TemplateVersion.template_id)
        .where(TemplateVersion.status == VersionStatus.APPROVED.value)
        .order_by(TemplateVersion.reference)
    ).all()
    out: dict[str, tuple] = {}
    for version, template_id, agreement_type in rows:
        out.setdefault(
            agreement_type,
            (template_id, version.reference, list(version.clause_references or [])),
        )
    return out


def _blocks(label: str, counterparty: Counterparty, entity: str, kind: str, variant: str | None,
            template_ref: str | None) -> list[dict]:
    org = "Data Science Nigeria" if entity == "DSN" else "EqualyzAI Limited"
    counterparty_paper = variant == "counterparty_paper" or kind == "counterparty"
    clause_provenance = "counterparty" if counterparty_paper else "approved_clause"
    clause_ref = None if counterparty_paper else "CLS-CONF-v3.1"
    executed_text = "executed copy of the" if kind == "executed" else "test"
    blocks = [
        {
            "key": "parties",
            "number": "1",
            "heading": "Parties",
            "text": (
                f"This {executed_text} agreement is between {org} ({entity}) and "
                f"{counterparty.legal_name}, for {label}."
            ),
            "provenance": "counterparty" if counterparty_paper else "template_text",
            "source_reference": None if counterparty_paper else template_ref,
            "novel": False,
            "role": "parties",
        },
        {
            "key": "confidentiality",
            "number": "2",
            "heading": "Confidentiality",
            "text": (
                "Each party shall keep confidential all Confidential Information disclosed "
                "by the other party, shall use it only for the purpose of this agreement, "
                "and shall not disclose it to any third party except to personnel and "
                "professional advisers who need to know it and are bound by equivalent "
                "obligations (test wording)."
            ),
            "provenance": clause_provenance,
            "source_reference": clause_ref,
            "novel": False,
            "role": "clause",
        },
    ]
    if counterparty_paper:
        blocks.append(
            {
                "key": "liability",
                "number": "3",
                "heading": "Limitation of liability",
                "text": (
                    "Neither party limits its liability under this agreement, and each party "
                    "is liable for all direct and indirect losses without cap (test copy of "
                    "counterparty paper)."
                ),
                "provenance": "counterparty",
                "source_reference": None,
                "novel": False,
                "role": "clause",
            }
        )
    elif variant in AI_VARIANTS:
        blocks.append(
            {
                "key": "service_charges",
                "number": "3",
                "heading": "Service charges",
                "text": (
                    "The charges for the services are set out in each statement of work "
                    "agreed under this test agreement, payable thirty days from invoice "
                    "(AI proposed wording, test)."
                ),
                "provenance": "novel",
                "source_reference": None,
                "novel": True,
                "role": "clause",
            }
        )
    else:
        blocks.append(
            {
                "key": "fees",
                "number": "3",
                "heading": "Fees and payment",
                "text": (
                    "Fees are payable in accordance with each statement of work agreed "
                    "under this test agreement. Either party may terminate for convenience "
                    "on thirty days written notice, with a pro-rata refund of prepaid fees."
                ),
                "provenance": "template_text",
                "source_reference": template_ref,
                "novel": False,
                "role": "clause",
            }
        )
    return blocks


def _document(session, matter, lawyer, kind: str, variant: str | None, created: datetime,
             template_info: tuple | None) -> Document:
    counterparty_paper = variant == "counterparty_paper" or kind == "counterparty"
    template_ref = None if counterparty_paper else (template_info[1] if template_info else None)
    clause_versions = (
        [] if counterparty_paper else (list(template_info[2]) if template_info else [])
    )
    label = matter.title[ len(PREFIX):]
    blocks = _blocks(label, matter.counterparty, matter.entity, kind, variant, template_ref)
    if not counterparty_paper:
        clause_versions = sorted(
            {
                *clause_versions,
                *[
                    b["source_reference"]
                    for b in blocks
                    if b["source_reference"] and b["source_reference"].startswith("CLS-")
                ],
            }
        )
    digest = content_hash(
        template_ref,
        list(clause_versions),
        [{"n": b["number"], "h": b["heading"], "t": b["text"]} for b in blocks],
    )
    if counterparty_paper:
        document_type = DocumentType.COUNTERPARTY.value
        side = DocumentSide.COUNTERPARTY.value
    elif kind == "executed":
        document_type = DocumentType.EXECUTED.value
        side = DocumentSide.DSN.value
    else:
        document_type = DocumentType.DRAFT.value
        side = DocumentSide.DSN.value

    input_values: dict = {
        "test_title": matter.title,
        "test_variant": variant or kind,
    }
    ai_proposed = variant in AI_VARIANTS
    accepted_by_id = None
    accepted_at = None
    generated_at = created + timedelta(days=1)
    if variant == "ai_pending":
        input_values["ai_interaction_id"] = f"test-ai-{matter.number}-pending"
    elif variant == "ai_accepted":
        input_values["ai_interaction_id"] = f"test-ai-{matter.number}-accepted"
        accepted_by_id = lawyer.id
        accepted_at = generated_at + timedelta(days=1)
    elif variant == "ai_rejected":
        input_values["ai_interaction_id"] = f"test-ai-{matter.number}-rejected"
        input_values["ai_rejected"] = True
        input_values["ai_rejected_by_id"] = str(lawyer.id)
        input_values["ai_rejected_at"] = (generated_at + timedelta(days=1)).isoformat()
        input_values["ai_rejection_reason"] = "Test reason: charges basis not agreed."
    document = Document(
        record_class="demo",
        matter_id=matter.id,
        entity=matter.entity,
        name=f"{matter.title} ({document_type})"[:255],
        document_type=document_type,
        version=1,
        template_version_ref=template_ref,
        clause_versions=list(clause_versions),
        input_values=input_values,
        blocks=blocks,
        content_hash=digest,
        classification=DataClass.CONFIDENTIAL.value,
        generated_by_id=lawyer.id,
        generated_at=generated_at,
        immutable=kind == "executed",
        side=side,
        novel_clause_count=sum(1 for b in blocks if b["novel"]),
        open_items=(
            [f"AI proposal rejected by {lawyer.name}: Test reason: charges basis not agreed."]
            if variant == "ai_rejected"
            else []
        ),
        ai_proposed=ai_proposed,
        accepted_by_id=accepted_by_id,
        accepted_at=accepted_at,
    )
    session.add(document)
    session.flush()
    return document


def _approval(session, matter, document, approver, decision: str, created: datetime) -> None:
    session.add(
        Approval(
            matter_id=matter.id,
            document_id=document.id,
            document_hash=document.content_hash,
            step_index=1,
            step_name="Legal lead",
            approver_id=approver.id,
            approver_role="head_of_legal",
            decision=decision,
            decided_at=created + timedelta(days=2) if decision == "approved" else None,
            due_at=created + timedelta(days=7) if decision == "pending" else None,
        )
    )
    session.flush()


def _signature(session, matter, document, approver, counterparty, status: str,
               created: datetime, contract_id=None) -> None:
    session.add(
        SignatureRequest(
            matter_id=matter.id,
            contract_id=contract_id,
            document_id=document.id,
            document_hash=document.content_hash,
            provider="internal",
            external_reference=f"TEST-{matter.number}-SIG",
            signers=[
                {"name": approver.name, "email": approver.work_email, "party": "us"},
                {
                    "name": counterparty.legal_name,
                    "email": _contact_email(counterparty),
                    "party": "counterparty",
                },
            ],
            status=status,
            completed_at=created + timedelta(days=3) if status == "completed" else None,
            requested_by_id=approver.id,
        )
    )
    session.flush()


def _contract(session, matter, state, counterparty, request_type, lawyer, doc, value, today):
    reference, sequence = sequences.new_contract_reference(session, matter.entity)
    end = _end_date(state, today)
    start = today - timedelta(days=180)
    if state is MatterState.EXPIRED:
        start = today - timedelta(days=395)
    if state is MatterState.ARCHIVED:
        start = today - timedelta(days=425)
    renewal = state in (MatterState.ACTIVE, MatterState.AMENDED)
    contract = Contract(
        record_class="demo",
        reference=reference,
        matter_id=matter.id,
        entity=matter.entity,
        counterparty_id=counterparty.id,
        agreement_type=request_type.agreement_type,
        effective_date=start,
        term_months=24,
        end_date=end,
        start_date=start,
        renewal_type="automatic" if renewal else "none",
        renewal_date=today + timedelta(days=90) if renewal else None,
        notice_period_days=30,
        value_amount=value,
        governing_law="Nigeria",
        signature_status="executed",
        executed_document_id=doc.id,
        executed_at=doc.generated_at,
        content_hash=doc.content_hash,
        authoritative=True,
        status=CONTRACT_STATUS[state],
        contract_owner_id=lawyer.id,
        termination_deadline=end - timedelta(days=30) if end and renewal else None,
    )
    session.add(contract)
    session.flush()
    return contract, sequence


def _obligation(session, contract, sequence_value, matter, counterparty, lawyer, state, today, end):
    if state in (MatterState.ACTIVE, MatterState.AMENDED):
        name = f"[TEST] Renewal notice, {counterparty.legal_name}"[:255]
        status = ObligationStatus.OPEN.value
        due = today + timedelta(days=90)
        completed_at = None
    else:
        name = f"[TEST] Close out, {counterparty.legal_name}"[:255]
        status = ObligationStatus.COMPLETED.value
        due = end or today
        completed_at = datetime.combine(due, datetime.min.time(), tzinfo=UTC)
    session.add(
        Obligation(
            reference=sequences.new_obligation_reference(session, sequence_value),
            contract_id=contract.id,
            matter_id=matter.id,
            entity=matter.entity,
            name=name,
            obligation_type="renewal" if status == ObligationStatus.OPEN.value else "close_out",
            source_clause="cl. 14.1",
            source_quote="Either party may terminate on thirty days notice.",
            owner_id=lawyer.id,
            due_date=due,
            recurrence="none",
            lead_time_days=60,
            evidence_required=False,
            status=status,
            completed_at=completed_at,
            escalation_rule={
                "levels": [
                    {"after_days": 0, "notify": "owner"},
                    {"after_days": 7, "notify": "head_of_legal"},
                ]
            },
            decision_options=["renew", "renegotiate", "terminate", "allow_to_lapse"],
        )
    )
    session.flush()


def _findings(session, matter, document) -> None:
    session.add_all(
        [
            ReviewFinding(
                matter_id=matter.id,
                document_id=document.id,
                sequence=1,
                title="Liability uncapped in counterparty paper (test)",
                their_reference="their clause 11.2",
                severity=Severity.MATERIAL.value,
                clause_category="LIAB",
                clause_version_ref="CLS-LIAB-v2.0",
                their_text="Aggregate liability is uncapped (test wording).",
                house_position=(
                    "Aggregate liability capped at the greater of fees paid in the "
                    "preceding twelve months or twenty-five million Naira."
                ),
                suggested_redline="Replace with the house liability wording.",
                required_authority="fallback_1",
                block_key="liability",
            ),
            ReviewFinding(
                matter_id=matter.id,
                document_id=document.id,
                sequence=2,
                title="Termination notice above house position (test)",
                their_reference="their clause 14.1",
                severity=Severity.MINOR.value,
                clause_category="TERM",
                clause_version_ref="CLS-TERM-v2.2",
                their_text="Ninety days notice of termination (test wording).",
                house_position="Thirty days notice of termination for convenience.",
                suggested_redline="Replace with the house termination wording.",
                required_authority="fallback_1",
                block_key="liability",
            ),
        ]
    )
    session.flush()


def _guided(code: str, counterparty: Counterparty, title: str, created: datetime,
            value, sparse: bool, unknown: bool, urgent: bool, change_action: str | None,
            active_contract_id, variant: str | None) -> tuple[dict, dict | None]:
    is_individual = counterparty.counterparty_type == "individual"
    answers: dict = {
        "department": "Programmes (test)",
        "legal_completion_date": (created.date() + timedelta(days=14)).isoformat(),
        "urgent": intake_form.YES if urgent else intake_form.NO,
        "counterparty_deadline_given": intake_form.NO,
        "existing_counterparty": str(counterparty.id),
        "counterparty_kind": "individual" if is_individual else "organisation",
        "counterparty_contact_name": f"{counterparty.legal_name} Contracts Team"[:255],
        "counterparty_contact_email": _contact_email(counterparty),
        "project_name": title[:255],
        "agreement_purpose": f"Test purpose for {title[ len(PREFIX):]}."[:4000],
        "work_description": "Test description of the work, services and deliverables.",
        "our_responsibilities": "Test statement of our responsibilities.",
        "counterparty_responsibilities": "Test statement of counterparty responsibilities.",
        "work_location": "Lagos, Nigeria (test)",
        "subcontractors": intake_form.UNKNOWN if unknown else intake_form.NO,
        "already_agreed": intake_form.NO,
        "exclusive": intake_form.UNKNOWN if unknown else intake_form.NO,
        "brand_use": intake_form.UNKNOWN if unknown else intake_form.NO,
        "start_date": (created.date() + timedelta(days=7)).isoformat(),
        "renewal_discussed": intake_form.NO,
        "completion_confirmer": "Programme lead (test)",
        "confidential_info": intake_form.YES
        if code in ("share_confidential", "personal_data")
        else intake_form.UNKNOWN
        if unknown
        else intake_form.NO,
        "personal_data_access": intake_form.YES
        if code == "personal_data"
        else intake_form.UNKNOWN
        if unknown
        else intake_form.NO,
        "creates_work": intake_form.UNKNOWN if unknown else intake_form.YES,
        "existing_materials": intake_form.NO,
        "publicity": intake_form.UNKNOWN if unknown else intake_form.NO,
        "likeness": intake_form.UNKNOWN if unknown else intake_form.NO,
        "internal_owner": "Programme lead (test)",
        "clarification_contact": "Requester (test)",
        "counterparty_main_contact": f"{counterparty.legal_name} Contracts Team"[:255],
    }
    if urgent:
        answers["urgency_reason"] = "Test urgency reason."
    if is_individual:
        answers["contact_address"] = "4 Allen Avenue, Ikeja, Lagos (test)"
    else:
        answers["counterparty_registration"] = counterparty.registration_number or "not_available"
        answers["registered_address"] = "12 Marina Road, Lagos (test)"
    draft_provided = variant == "counterparty_paper" or code == intake_form.COUNTERPARTY_REVIEW
    if code != intake_form.COUNTERPARTY_REVIEW:
        answers["draft_provided"] = intake_form.YES if draft_provided else intake_form.NO
    if code == "engage_consultant":
        answers["consultancy_kind"] = intake_form.UNKNOWN if unknown else "technical"
    elif code == "share_confidential":
        answers["nda_direction"] = intake_form.UNKNOWN if unknown else "both"
    elif code == "work_with_partner":
        answers["partnership_kind"] = intake_form.UNKNOWN if unknown else "product"
    elif code == "funding":
        answers["funding_kind"] = intake_form.UNKNOWN if unknown else "sub_grant"
    elif code == "change_existing":
        answers["change_action"] = change_action or "amend"
        if active_contract_id:
            answers["existing_contract"] = str(active_contract_id)
        else:
            answers["existing_contract"] = intake_form.CANNOT_FIND_AGREEMENT["value"]
            answers["existing_agreement"] = (
                f"Existing agreement with {counterparty.legal_name} (test)"
            )[:255]
    if answers["creates_work"] == intake_form.YES:
        answers["created_work"] = "Test reports and training materials."
        answers["ownership_discussed"] = intake_form.NO
    if code in intake_form.SERVICE_TYPES:
        answers["service_levels"] = intake_form.UNKNOWN if unknown else intake_form.NO
    if not sparse:
        answers["end_date"] = (created.date() + timedelta(days=180)).isoformat()
        answers["milestones"] = "Test milestone at month six."
        answers["proposed_our_signatory"] = "Adaeze Okafor (test)"
        answers["proposed_counterparty_signatory"] = counterparty.legal_name[:255]
        answers["payment_schedule"] = "Test schedule: monthly in arrears."
    if unknown and not sparse:
        payment_method = intake_form.UNKNOWN
    elif code in ("share_confidential", "memorandum_of_understanding") and not sparse:
        payment_method = "no_payment"
    else:
        payment_method = "one_payment"
    answers["payment_method"] = payment_method
    if payment_method in intake_form.PAID:
        answers["contract_value"] = str(int(value)) if value else intake_form.NOT_YET_KNOWN["value"]
        answers["contract_currency"] = "NGN"
        answers["tax_treatment"] = intake_form.UNKNOWN if unknown else "exclusive"
        answers["payment_on_acceptance"] = intake_form.UNKNOWN if unknown else intake_form.NO
        answers["finance_budget"] = "not_yet"
    if code in intake_form.PROCUREMENT_TYPES:
        answers["purchase_order"] = intake_form.UNKNOWN if unknown else intake_form.NO
    if answers["confidential_info"] == intake_form.YES and code != "share_confidential":
        answers["confidential_direction"] = "both"
    if answers["personal_data_access"] == intake_form.YES:
        answers["data_types"] = [intake_form.UNKNOWN] if unknown else ["contact", "participants"]
        answers["data_subjects"] = "Test participants."
        answers["data_need"] = "Test need for the information."
        answers["outside_nigeria"] = intake_form.UNKNOWN if unknown else intake_form.NO
        answers["data_third_parties"] = intake_form.UNKNOWN if unknown else intake_form.NO
        answers["ai_processing"] = intake_form.UNKNOWN if unknown else intake_form.NO
        if not sparse:
            answers["data_hosting"] = "Nigeria (test)"
    counts = {"supporting_documents": 1}
    if draft_provided:
        counts["counterparty_draft"] = 1
    clean, errors = intake_form.validate(code, answers, counts, created.date())
    if errors:
        raise SystemExit(f"Seed answers invalid for {title}: {errors}")
    clean["counterparty_legal_name"] = counterparty.legal_name
    original = dict(clean)
    if variant == "resubmitted":
        original["legal_completion_date"] = (created.date() + timedelta(days=7)).isoformat()
        original["agreement_purpose"] = "First version, incomplete (test)."
        original["payment_method"] = intake_form.UNKNOWN
        if "tax_treatment" in original:
            original["tax_treatment"] = intake_form.UNKNOWN
    return clean, original


def _legacy_value(name: str, field: dict, counterparty: Counterparty, title: str,
                  created: datetime, value) -> object:
    known = {
        "counterparty": counterparty.legal_name,
        "purpose": f"Test purpose for {title[ len(PREFIX):]}.",
        "scope": "Test scope of work.",
        "data_categories": "Test categories: contact and participant information.",
        "required_date": (created.date() + timedelta(days=14)).isoformat(),
        "term_months": 24,
        "value_amount": value,
        "exclusivity": False,
        "their_paper": True,
    }
    if name in known:
        return known[name]
    kind = field.get("type", "string")
    if kind == "date":
        return (created.date() + timedelta(days=14)).isoformat()
    if kind in ("number", "currency"):
        return value or 1_000_000
    if kind == "boolean":
        return False
    return f"Test answer for {name}."


def _build_answers(spec: dict, request_type: RequestType, counterparty: Counterparty,
                   title: str, created: datetime, value, index: int, active_contract_id):
    sparse = index % 3 == 1
    unknown = index % 4 == 2
    urgent = index % 5 == 0
    code = request_type.code
    if code in intake_form.TYPE_CODES:
        clean, original = _guided(
            code, counterparty, title, created, value, sparse, unknown, urgent,
            spec.get("change_action"), active_contract_id, spec.get("variant"),
        )

        def as_date(name: str):
            return date.fromisoformat(clean[name]) if clean.get(name) else None

        contract_value = clean.get("contract_value")
        amount = None
        if contract_value and contract_value != intake_form.NOT_YET_KNOWN["value"]:
            amount = int(float(contract_value))
        personal = clean.get("personal_data_access") == intake_form.YES
        reasons = intake_form.privacy_reasons(clean, code)
        third_party = clean.get("confidential_info") == intake_form.YES
        leaves = clean.get("outside_nigeria") == intake_form.YES
        return {
            "answers": clean,
            "original_answers": original,
            "purpose": clean.get("agreement_purpose"),
            "required_date": (
                as_date("legal_completion_date") or created.date() + timedelta(days=14)
            ),
            "value_amount": amount,
            "value_currency": clean.get("contract_currency") or "NGN",
            "personal_data": personal,
            "special_category_data": bool(
                set(clean.get("data_types") or []) & intake_form.SPECIAL_CATEGORY_DATA
            ),
            "third_party_confidential": third_party,
            "leaves_nigeria": leaves,
            "privacy_reasons": reasons,
            "privacy_flag": bool(reasons) or personal or third_party or leaves,
            "proposed_route": intake_form.propose_route(
                code, request_type.agreement_type, clean, spec["entity"],
            ),
            "requester_department": clean.get("department"),
            "urgent": clean.get("urgent") == intake_form.YES,
            "urgency_reason": clean.get("urgency_reason"),
            "counterparty_deadline": as_date("counterparty_deadline"),
            "existing_contract_id": active_contract_id
            if code == "change_existing"
            and str(active_contract_id or "") == clean.get("existing_contract")
            else None,
        }

    answers: dict = {}
    for field in request_type.fields or []:
        if sparse and not field.get("mandatory"):
            continue
        answers[field["name"]] = _legacy_value(
            field["name"], field, counterparty, title, created, value
        )
    personal = (
        code in ("data_sharing", "personal_data")
        or request_type.agreement_type == "data_sharing_agreement"
    )
    required = answers.get("required_date")
    required_date = (
        date.fromisoformat(str(required)) if isinstance(required, str) and required
        else created.date() + timedelta(days=14)
    )
    raw_value = answers.get("value_amount")
    amount = int(float(raw_value)) if isinstance(raw_value, (int, float)) and raw_value else None
    if isinstance(raw_value, str) and raw_value.replace(".", "", 1).isdigit():
        amount = int(float(raw_value))
    return {
        "answers": answers,
        "original_answers": None,
        "purpose": answers.get("purpose") or answers.get("scope") or title,
        "required_date": required_date,
        "value_amount": amount,
        "value_currency": "NGN",
        "personal_data": personal,
        "special_category_data": code == "data_sharing",
        "third_party_confidential": False,
        "leaves_nigeria": False,
        "privacy_reasons": ["Personal data in scope (test)."] if personal else [],
        "privacy_flag": personal,
        "proposed_route": None,
        "requester_department": None,
        "urgent": False,
        "urgency_reason": None,
        "counterparty_deadline": None,
        "existing_contract_id": None,
    }


def _specs(entity: str) -> list[dict]:
    specs: list[dict] = []
    for state in MatterState:
        spec: dict = {"state": state, "label": STATE_TITLES[state], "entity": entity}
        if state is _S.DRAFTING:
            spec["variant"] = "ai_accepted" if entity == "DSN" else "ai_pending"
        elif state is _S.IN_REVIEW:
            spec["variant"] = "counterparty_paper"
            spec["type_code"] = intake_form.COUNTERPARTY_REVIEW
        elif state is _S.AMENDED:
            spec["type_code"] = "change_existing"
            spec["change_action"] = "amend"
            spec["variant"] = "lifecycle"
        elif state is _S.TERMINATED:
            spec["type_code"] = "change_existing"
            spec["change_action"] = "terminate"
            spec["variant"] = "lifecycle"
        specs.append(spec)
    specs.append(
        {
            "state": _S.IN_TRIAGE,
            "label": "Resubmitted after request for information",
            "variant": "resubmitted",
            "path": RESUBMITTED_PATH,
            "type_code": "personal_data",
            "entity": entity,
        }
    )
    specs.append(
        {
            "state": _S.DRAFTING,
            "label": "AI proposed draft awaiting decision"
            if entity == "DSN"
            else "AI proposed draft accepted by lawyer",
            "variant": "ai_pending" if entity == "DSN" else "ai_accepted",
            "entity": entity,
        }
    )
    specs.append(
        {
            "state": _S.DRAFTING,
            "label": "AI proposed draft rejected by lawyer",
            "variant": "ai_rejected",
            "entity": entity,
        }
    )
    specs.append(
        {
            "state": _S.ACCEPTED,
            "label": "Renewal of existing agreement requested",
            "variant": "lifecycle",
            "change_action": "renew",
            "type_code": "change_existing",
            "entity": entity,
        }
    )
    return specs


def _delete(session, model, column, ids: list) -> None:
    if ids:
        session.execute(delete(model).where(column.in_(ids)))


def _reset(session) -> int:
    matter_ids = list(
        session.execute(
            select(Matter.id).where(Matter.title.like(f"{PREFIX}%"))
        ).scalars().all()
    )
    if not matter_ids:
        return 0
    request_ids = [
        row for row in session.execute(
            select(Matter.request_id).where(
                Matter.id.in_(matter_ids), Matter.request_id.isnot(None)
            )
        ).scalars().all()
    ]
    document_ids = list(
        session.execute(select(Document.id).where(Document.matter_id.in_(matter_ids))).scalars().all()
    )
    contract_ids = list(
        session.execute(select(Contract.id).where(Contract.matter_id.in_(matter_ids))).scalars().all()
    )
    communication_ids = list(
        session.execute(
            select(Communication.id).where(Communication.matter_id.in_(matter_ids))
        ).scalars().all()
    )
    response_ids = list(
        session.execute(
            select(MarkupResponse.id).where(MarkupResponse.matter_id.in_(matter_ids))
        ).scalars().all()
    )
    review_ids = list(
        session.execute(
            select(GenerationReview.id).where(GenerationReview.matter_id.in_(matter_ids))
        ).scalars().all()
    )

    # Executed [TEST] copies are immutable by design. The trigger is disabled
    # for this transaction only, so those copies can be removed with the rest
    # of the [TEST] set. It is re-enabled before commit.
    session.execute(text("ALTER TABLE document DISABLE TRIGGER document_immutable"))
    try:
        _delete(session, MarkupOutcome, MarkupOutcome.matter_id, matter_ids)
        _delete(session, MarkupOutcome, MarkupOutcome.response_id, response_ids)
        _delete(session, MarkupResponse, MarkupResponse.matter_id, matter_ids)
        _delete(session, MarkupResponse, MarkupResponse.revision_document_id, document_ids)
        _delete(session, MarkupResponse, MarkupResponse.response_document_id, document_ids)
        _delete(session, GenerationFinding, GenerationFinding.matter_id, matter_ids)
        _delete(session, GenerationFinding, GenerationFinding.document_id, document_ids)
        _delete(session, GenerationFinding, GenerationFinding.review_id, review_ids)
        _delete(session, DocumentChange, DocumentChange.matter_id, matter_ids)
        _delete(session, DocumentChange, DocumentChange.from_document_id, document_ids)
        _delete(session, DocumentChange, DocumentChange.to_document_id, document_ids)
        _delete(session, ExtractedValue, ExtractedValue.document_id, document_ids)
        _delete(session, ExtractedValue, ExtractedValue.communication_id, communication_ids)
        _delete(session, ReviewFinding, ReviewFinding.matter_id, matter_ids)
        _delete(session, ReviewFinding, ReviewFinding.document_id, document_ids)
        _delete(session, GenerationReview, GenerationReview.matter_id, matter_ids)
        _delete(session, GenerationReview, GenerationReview.document_id, document_ids)
        _delete(session, SignatureRequest, SignatureRequest.matter_id, matter_ids)
        _delete(session, SignatureRequest, SignatureRequest.document_id, document_ids)
        _delete(session, SignatureRequest, SignatureRequest.contract_id, contract_ids)
        _delete(session, Approval, Approval.matter_id, matter_ids)
        _delete(session, Approval, Approval.document_id, document_ids)
        _delete(session, Approval, Approval.contract_id, contract_ids)
        _delete(session, ConsultantReview, ConsultantReview.matter_id, matter_ids)
        _delete(session, ConsultantReview, ConsultantReview.document_id, document_ids)
        _delete(session, SigningDelegation, SigningDelegation.matter_id, matter_ids)
        _delete(session, SigningDelegation, SigningDelegation.document_id, document_ids)
        _delete(session, ContractIssue, ContractIssue.contract_id, contract_ids)
        _delete(session, ContractIssue, ContractIssue.outcome_matter_id, matter_ids)
        _delete(session, ContractIssue, ContractIssue.evidence_document_id, document_ids)
        _delete(
            session, ContractChangeRequest, ContractChangeRequest.contract_id, contract_ids
        )
        _delete(
            session,
            ContractChangeRequest,
            ContractChangeRequest.resulting_matter_id,
            matter_ids,
        )
        _delete(session, ContractClosureItem, ContractClosureItem.contract_id, contract_ids)
        _delete(
            session,
            ContractClosureItem,
            ContractClosureItem.evidence_document_id,
            document_ids,
        )
        _delete(session, Obligation, Obligation.matter_id, matter_ids)
        _delete(session, Obligation, Obligation.contract_id, contract_ids)
        _delete(session, Assessment, Assessment.matter_id, matter_ids)
        _delete(session, Assessment, Assessment.contract_id, contract_ids)
        _delete(session, Attachment, Attachment.request_id, request_ids)
        _delete(session, Attachment, Attachment.communication_id, communication_ids)
        _delete(session, Communication, Communication.matter_id, matter_ids)
        _delete(session, Conversation, Conversation.matter_id, matter_ids)
        _delete(session, AIInteraction, AIInteraction.matter_id, matter_ids)
        _delete(session, MemoryChunk, MemoryChunk.matter_id, matter_ids)
        _delete(session, Notification, Notification.matter_id, matter_ids)
        _delete(session, EmergencyAccess, EmergencyAccess.matter_id, matter_ids)
        _delete(session, MatterAccess, MatterAccess.matter_id, matter_ids)
        _delete(session, CompletionDateChange, CompletionDateChange.matter_id, matter_ids)
        _delete(session, DecisionRecord, DecisionRecord.matter_id, matter_ids)
        _delete(session, MatterLink, MatterLink.matter_id, matter_ids)
        _delete(session, MatterLink, MatterLink.linked_matter_id, matter_ids)
        session.execute(
            delete(AuditEngagement).where(AuditEngagement.matter_ids.overlap(matter_ids))
        )
        _delete(session, Contract, Contract.matter_id, matter_ids)
        _delete(session, Document, Document.matter_id, matter_ids)
        _delete(session, Document, Document.id, document_ids)
        _delete(session, MatterTransition, MatterTransition.matter_id, matter_ids)
        _delete(session, Request, Request.id, request_ids)
        _delete(session, Matter, Matter.id, matter_ids)
    finally:
        session.execute(text("ALTER TABLE document ENABLE TRIGGER document_immutable"))
    session.flush()
    return len(matter_ids)


def run(reset: bool = False) -> None:
    now = datetime.now(UTC)
    today = now.date()
    with owner_session() as session:
        removed = _reset(session) if reset else 0
        if reset:
            print(f"Reset removed {removed} [TEST] matters.")
            print("audit_event: left unchanged (append-only trigger).")

        request_types = list(
            session.execute(
                select(RequestType).order_by(RequestType.sort_order, RequestType.code)
            ).scalars().all()
        )
        if not request_types:
            raise SystemExit("No request type exists. Run the main seed first.")
        types_by_code = {record.code: record for record in request_types}
        templates = _templates(session)
        counterparties = [_counterparty_by_ref(session, ref) for ref in COUNTERPARTY_REFS]
        individual = _individual_counterparty(session, counterparties[-1])
        approver = _user(session, APPROVER_EMAIL)
        active_contract = {
            entity: session.execute(
                select(Contract)
                .where(Contract.entity == entity, Contract.status == "active")
                .order_by(Contract.reference)
                .limit(1)
            ).scalar_one_or_none()
            for entity in ENTITIES
        }
        existing = {
            (entity, title)
            for entity, title in session.execute(
                select(Matter.entity, Matter.title).where(Matter.title.like(f"{PREFIX}%"))
            ).all()
        }

        totals = {entity: {"created": 0, "skipped": 0} for entity in ENTITIES}

        for entity in ENTITIES:
            requester = _user(session, REQUESTER_EMAIL[entity])
            specs = _specs(entity)
            used_codes = {
                spec["type_code"] for spec in specs
                if spec.get("type_code") and spec["type_code"] in types_by_code
            }
            pool = [record for record in request_types if record.code not in used_codes]
            for index, spec in enumerate(specs):
                explicit = spec.get("type_code")
                if explicit and explicit in types_by_code:
                    spec["request_type"] = types_by_code[explicit]
                elif pool:
                    spec["request_type"] = pool.pop(0)
                else:
                    spec["request_type"] = request_types[index % len(request_types)]
                spec["counterparty"] = counterparties[index % len(counterparties)]
            for spec in specs:
                if spec["request_type"].code in ("engage_consultant", "consultant_engagement"):
                    spec["counterparty"] = individual
                    break

            for index, spec in enumerate(specs):
                state: MatterState = spec["state"]
                request_type: RequestType = spec["request_type"]
                counterparty: Counterparty = spec["counterparty"]
                agreement_label = request_type.agreement_type.replace("_", " ").title()
                title = (
                    f"{PREFIX}{spec['label']} - {agreement_label} with {counterparty.legal_name}"
                )[:255]
                if (entity, title) in existing:
                    totals[entity]["skipped"] += 1
                    continue

                lawyer = _lawyer(session, entity, index)
                created = now - timedelta(days=30 + index)
                default_value = 5_000_000 * (1 + index % 3)
                built = _build_answers(
                    spec, request_type, counterparty, title, created, default_value,
                    index, active_contract[entity].id if active_contract[entity] else None,
                )
                value = (
                    (built["value_amount"] if built["value_amount"] is not None else default_value)
                    if state in VALUE_STATES
                    else None
                )
                tier = RiskTier.TIER_1 if index % 2 == 0 else RiskTier.TIER_2
                end = _end_date(state, today)
                if state in (MatterState.EXPIRED, MatterState.TERMINATED):
                    due = end
                elif state in EXECUTED_DOC_STATES:
                    due = end
                elif state in (MatterState.ARCHIVED, MatterState.CLOSED_WITHOUT_MATTER):
                    due = None
                else:
                    due = today + timedelta(days=14)
                practice = (request_type.practice_code or PRACTICE)[:3]
                template_info = templates.get(request_type.agreement_type)

                matter = Matter(
                    record_class="demo",
                    number=sequences.new_matter_number(session, entity, practice),
                    entity=entity,
                    practice_code=practice,
                    title=title,
                    counterparty_id=counterparty.id,
                    request_type_id=request_type.id,
                    agreement_type=request_type.agreement_type,
                    template_id=template_info[0] if template_info else None,
                    requester_id=requester.id,
                    responsible_lawyer_id=lawyer.id,
                    priority="high" if state in HIGH_PRIORITY_STATES else "normal",
                    risk_tier=tier.value,
                    tier_rationale=[]
                    if state is MatterState.SUBMITTED
                    else [f"Derived at triage on {created:%d %B %Y}."],
                    classification=DataClass.CONFIDENTIAL.value,
                    status=state.value,
                    state_before_hold=MatterState.DRAFTING.value
                    if state is MatterState.ON_HOLD
                    else None,
                    next_action=NEXT_ACTION[state],
                    due_date=due,
                    start_date=today - timedelta(days=180)
                    if state in EXECUTED_DOC_STATES
                    else None,
                    end_date=end,
                    sla_target_hours=request_type.sla_hours or 48,
                    sla_started_at=created,
                    blocker="Awaiting the legal lead on the liability position (test)"
                    if state is MatterState.ESCALATED
                    else "Waiting on counterparty documents (test)"
                    if state is MatterState.ON_HOLD
                    else None,
                    privacy_flag=bool(built["privacy_flag"]),
                    privacy_reasons=list(built["privacy_reasons"] or []),
                    value_amount=value,
                    value_currency=built["value_currency"] or "NGN",
                    restricted=False,
                    related_contract_id=active_contract[entity].id
                    if state is MatterState.AMENDED and active_contract[entity] is not None
                    else None,
                    created_at=created,
                    updated_at=created + timedelta(hours=3),
                )
                session.add(matter)
                session.flush()

                triage_notes = {
                    MatterState.RETURNED_FOR_INFORMATION: "Returned for information (test).",
                    MatterState.CLOSED_WITHOUT_MATTER: "Closed without a matter (test).",
                }.get(state)
                if spec.get("variant") == "resubmitted":
                    triage_notes = (
                        "Resubmitted by the requester after a return for information (test)."
                    )
                elif triage_notes is None and state not in OPEN_REQUEST_STATES:
                    triage_notes = "Accepted at triage and opened as a matter."
                origin = Request(
                    record_class="demo",
                    reference=sequences.new_request_reference(session),
                    entity=entity,
                    request_type_id=request_type.id,
                    requester_id=requester.id,
                    subject=title,
                    purpose=built["purpose"],
                    proposed_counterparty=counterparty.legal_name,
                    counterparty_id=counterparty.id,
                    required_date=built["required_date"],
                    value_amount=built["value_amount"],
                    value_currency=built["value_currency"] or "NGN",
                    personal_data=bool(built["personal_data"]),
                    special_category_data=bool(built["special_category_data"]),
                    third_party_confidential=bool(built["third_party_confidential"]),
                    leaves_nigeria=bool(built["leaves_nigeria"]),
                    privacy_flag=bool(built["privacy_flag"]),
                    privacy_reasons=list(built["privacy_reasons"] or []),
                    answers=built["answers"],
                    original_answers=built["original_answers"],
                    proposed_route=built["proposed_route"],
                    requester_department=built["requester_department"],
                    urgent=bool(built["urgent"]),
                    urgency_reason=built["urgency_reason"],
                    counterparty_deadline=built["counterparty_deadline"],
                    existing_contract_id=built["existing_contract_id"],
                    status=state.value if state in OPEN_REQUEST_STATES else "accepted",
                    triage_notes=triage_notes,
                    suggested_tier=tier.value if state is not MatterState.SUBMITTED else None,
                    tier_rationale=matter.tier_rationale,
                    suggested_owner_id=lawyer.id
                    if state is not MatterState.SUBMITTED
                    else None,
                    acknowledged_at=created + timedelta(minutes=1),
                    created_at=created,
                )
                session.add(origin)
                session.flush()
                matter.request_id = origin.id
                session.flush()

                path = spec.get("path") or _PATHS[state]
                for step, stop in enumerate(path):
                    previous = path[step - 1] if step else None
                    reason = None
                    if stop is MatterState.RETURNED_FOR_INFORMATION:
                        reason = "Returned for information (test)."
                    elif previous is MatterState.RETURNED_FOR_INFORMATION:
                        reason = "Resubmitted by the requester (test)."
                    session.add(
                        MatterTransition(
                            matter_id=matter.id,
                            from_state=previous.value if previous else None,
                            to_state=stop.value,
                            reason=reason,
                            actor_id=lawyer.id,
                            occurred_at=created + timedelta(hours=step * 6),
                            clock_running=stop not in CLOCK_STOPPED,
                        )
                    )
                session.flush()

                variant = spec.get("variant")
                document = None
                if variant == "counterparty_paper":
                    document = _document(
                        session, matter, lawyer, "counterparty", variant, created, template_info
                    )
                elif state in DRAFT_DOC_STATES:
                    document = _document(
                        session, matter, lawyer, "draft", variant, created, template_info
                    )
                elif state in EXECUTED_DOC_STATES:
                    document = _document(
                        session, matter, lawyer, "executed", variant, created, template_info
                    )

                if (
                    document is not None
                    and document.document_type == DocumentType.COUNTERPARTY.value
                ):
                    _findings(session, matter, document)

                if state is MatterState.IN_APPROVAL and document is not None:
                    _approval(session, matter, document, approver, "pending", created)
                elif (
                    state is MatterState.AWAITING_SIGNATURE or state in EXECUTED_DOC_STATES
                ) and document is not None:
                    _approval(session, matter, document, approver, "approved", created)

                contract = None
                sequence_value = 0
                if state in CONTRACT_STATUS and document is not None:
                    contract, sequence_value = _contract(
                        session, matter, state, counterparty, request_type, lawyer,
                        document, value, today,
                    )
                    if state is MatterState.AMENDED and active_contract[entity] is not None:
                        contract.amends_contract_id = active_contract[entity].id
                        session.flush()
                    if contract.status == "active":
                        active_contract[entity] = contract

                if state is MatterState.AWAITING_SIGNATURE and document is not None:
                    _signature(session, matter, document, approver, counterparty, "sent", created)
                elif state in EXECUTED_DOC_STATES and document is not None:
                    _signature(
                        session, matter, document, approver, counterparty, "completed",
                        created, contract_id=contract.id if contract else None,
                    )

                if contract is not None and state in (
                    MatterState.ACTIVE,
                    MatterState.AMENDED,
                    MatterState.EXPIRED,
                    MatterState.TERMINATED,
                ):
                    _obligation(
                        session, contract, sequence_value, matter, counterparty, lawyer,
                        state, today, end,
                    )

                totals[entity]["created"] += 1
                existing.add((entity, title))

        for entity in ENTITIES:
            print(
                f"{entity}: created {totals[entity]['created']}, "
                f"skipped {totals[entity]['skipped']}"
            )
        print(
            f"Created {totals['DSN']['created'] + totals['EAI']['created']} test matters."
        )


if __name__ == "__main__":
    from app.core.config import settings

    if not settings.is_development:
        raise SystemExit("Test data is for local development only. DSNLAI_ENV is not development.")
    args = sys.argv[1:]
    unknown_args = [arg for arg in args if arg != "--reset"]
    if unknown_args:
        raise SystemExit(f"Unknown arguments: {' '.join(unknown_args)}. Use --reset only.")
    run(reset="--reset" in args)
