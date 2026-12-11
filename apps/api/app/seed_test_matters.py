"""Create one [TEST] matter per status per entity, for local development.

Idempotent on the (entity, status, title prefix) triple: a pair that already
exists is skipped, so a second run creates nothing. Development only.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.db.models.contract import Approval, Contract, Obligation
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document, ReviewFinding
from app.db.models.intake import Request, RequestType
from app.db.models.matter import Matter, MatterTransition
from app.db.models.organisation import User, UserEntity
from app.db.session import owner_session
from app.domain.enums import (
    DataClass,
    DocumentType,
    MatterState,
    ObligationStatus,
    RiskTier,
    Severity,
)
from app.services import sequences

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
AGREEMENTS = (
    "Service agreement",
    "Mutual NDA",
    "Data-sharing agreement",
    "Partnership agreement",
    "Consultant engagement",
    "Master services agreement",
)
REQUEST_TYPE_CODES = (
    "provide_services",
    "share_confidential",
    "personal_data",
    "work_with_partner",
    "engage_consultant",
    "buy_goods_services",
)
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


def _counterparty(session, index: int) -> Counterparty:
    reference = COUNTERPARTY_REFS[index % len(COUNTERPARTY_REFS)]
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


def _request_type(session, index: int) -> RequestType:
    code = REQUEST_TYPE_CODES[index % len(REQUEST_TYPE_CODES)]
    record = session.execute(
        select(RequestType).where(RequestType.code == code, RequestType.active.is_(True))
    ).scalar_one_or_none()
    if record is None:
        record = session.execute(
            select(RequestType).where(RequestType.code == code)
        ).scalar_one_or_none()
    if record is None:
        record = session.execute(
            select(RequestType).where(RequestType.active.is_(True)).limit(1)
        ).scalar_one_or_none()
    if record is None:
        raise SystemExit("No request type exists. Run the main seed first.")
    return record


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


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


def _document(session, matter, lawyer, kind: str, created: datetime) -> Document:
    executed = kind == "executed"
    document = Document(
        record_class="demo",
        matter_id=matter.id,
        entity=matter.entity,
        name=f"{matter.title} ({kind})"[:255],
        document_type=DocumentType.EXECUTED.value if executed else DocumentType.DRAFT.value,
        version=1,
        blocks=[
            {
                "key": "parties",
                "number": "1",
                "heading": "Parties",
                "text": (
                    "This is a test document for local development. "
                    f"It belongs to matter {matter.number}."
                ),
                "provenance": "template_text",
                "source_reference": None,
                "novel": False,
            }
        ],
        content_hash=_hash(f"{matter.number}:{kind}"),
        classification=DataClass.CONFIDENTIAL.value,
        generated_by_id=lawyer.id,
        generated_at=created + timedelta(days=1),
        immutable=executed,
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


def _contract(session, matter, state, counterparty, request_type, lawyer, doc, value, today):
    reference, sequence = sequences.new_contract_reference(session, matter.entity)
    end = _end_date(state, today)
    start = today - timedelta(days=180)
    if state is MatterState.EXPIRED:
        start = today - timedelta(days=395)
    if state is MatterState.ARCHIVED:
        start = today - timedelta(days=425)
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
        renewal_type="none",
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
    )
    session.add(contract)
    session.flush()
    return contract, sequence


def run() -> None:
    now = datetime.now(UTC)
    today = now.date()
    with owner_session() as session:
        existing = {
            (entity, status)
            for entity, status in session.execute(
                select(Matter.entity, Matter.status).where(Matter.title.like(f"{PREFIX}%"))
            ).all()
        }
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
        summary: dict[tuple[str, str], str] = {}

        for entity in ENTITIES:
            requester = _user(session, REQUESTER_EMAIL[entity])
            for index, state in enumerate(MatterState):
                key = (entity, state.value)
                if key in existing:
                    summary[key] = "skipped (exists)"
                    continue

                lawyer = _lawyer(session, entity, index)
                counterparty = _counterparty(session, index)
                request_type = _request_type(session, index)
                agreement = AGREEMENTS[index % len(AGREEMENTS)]
                label = state.value.replace("_", " ").capitalize()
                title = f"{PREFIX}{label} - {agreement} with {counterparty.legal_name}"
                created = now - timedelta(days=3 + index)
                tier = RiskTier.TIER_1 if index % 2 == 0 else RiskTier.TIER_2
                value = 5_000_000 * (1 + index % 3) if state in VALUE_STATES else None
                privacy = agreement == "Data-sharing agreement"
                end = _end_date(state, today)
                if state in (MatterState.EXPIRED, MatterState.TERMINATED):
                    due = end
                elif state in EXECUTED_DOC_STATES:
                    due = end
                elif state in (MatterState.ARCHIVED, MatterState.CLOSED_WITHOUT_MATTER):
                    due = None
                else:
                    due = today + timedelta(days=14)

                matter = Matter(
                    record_class="demo",
                    number=sequences.new_matter_number(session, entity, PRACTICE),
                    entity=entity,
                    practice_code=PRACTICE,
                    title=title[:255],
                    counterparty_id=counterparty.id,
                    request_type_id=request_type.id,
                    agreement_type=request_type.agreement_type,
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
                    privacy_flag=privacy,
                    privacy_reasons=["Personal data in scope (test)."] if privacy else [],
                    value_amount=value,
                    value_currency="NGN",
                    restricted=False,
                    related_contract_id=active_contract[entity].id
                    if state is MatterState.AMENDED and active_contract[entity] is not None
                    else None,
                    created_at=created,
                    updated_at=created + timedelta(hours=3),
                )
                session.add(matter)
                session.flush()

                answers = {
                    "counterparty": counterparty.legal_name,
                    "purpose": f"Test request for {title}.",
                    "required_date": (created.date() + timedelta(days=14)).isoformat(),
                }
                if value is not None:
                    answers["value_amount"] = value
                triage_notes = {
                    MatterState.RETURNED_FOR_INFORMATION: "Returned for information (test).",
                    MatterState.CLOSED_WITHOUT_MATTER: "Closed without a matter (test).",
                }.get(state)
                if triage_notes is None and state not in OPEN_REQUEST_STATES:
                    triage_notes = "Accepted at triage and opened as a matter."
                origin = Request(
                    record_class="demo",
                    reference=sequences.new_request_reference(session),
                    entity=entity,
                    request_type_id=request_type.id,
                    requester_id=requester.id,
                    subject=title,
                    purpose=answers["purpose"],
                    proposed_counterparty=counterparty.legal_name,
                    counterparty_id=counterparty.id,
                    required_date=created.date() + timedelta(days=14),
                    value_amount=value,
                    value_currency="NGN",
                    personal_data=privacy,
                    privacy_flag=privacy,
                    privacy_reasons=["Personal data in scope (test)."] if privacy else [],
                    answers=answers,
                    status=state.value if state in OPEN_REQUEST_STATES else "accepted",
                    triage_notes=triage_notes,
                    suggested_tier=tier.value,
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

                for step, stop in enumerate(_PATHS[state]):
                    session.add(
                        MatterTransition(
                            matter_id=matter.id,
                            from_state=_PATHS[state][step - 1].value if step else None,
                            to_state=stop.value,
                            actor_id=lawyer.id,
                            occurred_at=created + timedelta(hours=step * 6),
                            clock_running=stop not in CLOCK_STOPPED,
                        )
                    )
                session.flush()

                document = None
                if state in DRAFT_DOC_STATES:
                    document = _document(session, matter, lawyer, "draft", created)
                elif state in EXECUTED_DOC_STATES:
                    document = _document(session, matter, lawyer, "executed", created)

                if state is MatterState.IN_REVIEW and document is not None:
                    session.add(
                        ReviewFinding(
                            matter_id=matter.id,
                            document_id=document.id,
                            sequence=1,
                            title="Liability cap above house position (test)",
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
                        )
                    )
                    session.flush()

                if state is MatterState.IN_APPROVAL and document is not None:
                    _approval(session, matter, document, approver, "pending", created)
                elif (
                    state is MatterState.AWAITING_SIGNATURE or state in EXECUTED_DOC_STATES
                ) and document is not None:
                    _approval(session, matter, document, approver, "approved", created)

                if state in CONTRACT_STATUS and document is not None:
                    contract, seq = _contract(
                        session, matter, state, counterparty, request_type, lawyer,
                        document, value, today,
                    )
                    if state is MatterState.AMENDED and active_contract[entity] is not None:
                        contract.amends_contract_id = active_contract[entity].id
                        session.flush()
                    if state in (MatterState.ACTIVE, MatterState.AMENDED):
                        session.add(
                            Obligation(
                                reference=sequences.new_obligation_reference(session, seq),
                                contract_id=contract.id,
                                matter_id=matter.id,
                                entity=entity,
                                name=f"[TEST] Renewal notice, {counterparty.legal_name}"[:255],
                                obligation_type="renewal",
                                source_clause="cl. 14.1",
                                source_quote="Either party may terminate on thirty days notice.",
                                owner_id=lawyer.id,
                                due_date=today + timedelta(days=90),
                                recurrence="none",
                                lead_time_days=60,
                                evidence_required=False,
                                status=ObligationStatus.OPEN.value,
                                escalation_rule={
                                    "levels": [
                                        {"after_days": 0, "notify": "owner"},
                                        {"after_days": 7, "notify": "head_of_legal"},
                                    ]
                                },
                                decision_options=[
                                    "renew", "renegotiate", "terminate", "allow_to_lapse",
                                ],
                            )
                        )
                        session.flush()

                summary[key] = "created"

        created_count = sum(1 for outcome in summary.values() if outcome == "created")
        for entity in ENTITIES:
            for state in MatterState:
                print(f"{entity} {state.value}: {summary[(entity, state.value)]}")
        print(f"Created {created_count} test matters.")


if __name__ == "__main__":
    run()
