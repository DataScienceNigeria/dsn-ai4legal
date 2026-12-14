"""Executed archive and search, M08."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel as _BaseModel
from pydantic import ConfigDict as _ConfigDict
from pydantic import Field as _Field
from pydantic import ValidationError as _ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.api.v1.counterparties import find_duplicates
from app.core import access, audit
from app.core.assignment import Assigned
from app.core.config import settings
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, Forbidden, NotFound, Refused, ValidationFailed
from app.core.portal import is_legal, shaped
from app.db import search as like
from app.db.models.contract import Approval, Contract, Obligation
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.models.platform import MemoryChunk
from app.db.preload import by_id
from app.domain.agreements import AGREEMENT_TYPES
from app.domain.enums import DocumentType, Role
from app.schemas.common import CounterpartyBrief
from app.schemas.governance import CounterpartyCreate
from app.schemas.matters import (
    ContractOut,
    PersonRef,
    VerificationCheck,
    VerificationFields,
    VerificationOut,
    VerifyExecution,
)
from app.schemas.portal import PortalContract
from app.services import approvals as approvals_service
from app.services import historical, notifications, storage

router = APIRouter(tags=["contracts"])


WITH_COUNTS = (selectinload(Contract.issues), selectinload(Contract.change_requests))


def _decorate_many(db, contracts: list[Contract]) -> list[ContractOut]:
    counterparties = by_id(db, Counterparty, {c.counterparty_id for c in contracts})
    matters = by_id(db, Matter, {c.matter_id for c in contracts})
    originals = by_id(db, Contract, {c.amends_contract_id for c in contracts})
    decorated = []
    for contract in contracts:
        model = ContractOut.model_validate(contract)
        counterparty = counterparties.get(contract.counterparty_id)
        if counterparty:
            model.counterparty = CounterpartyBrief.model_validate(counterparty)
        matter = matters.get(contract.matter_id)
        if matter:
            model.matter_number = matter.number

        # A varied agreement is two documents and the register has to show both.
        if contract.amends_contract_id:
            original = originals.get(contract.amends_contract_id)
            model.amends_reference = original.reference if original else None
        decorated.append(model)
    return decorated


def _decorate(db, contract: Contract) -> ContractOut:
    return _decorate_many(db, [contract])[0]


@router.get("/contracts/mine")
def my_contracts(
    db: Db, principal: CurrentUser, entity: WorkingEntity
) -> list[ContractOut]:
    """The agreements this person's matters produced.

    Section 15 of the guide puts day-to-day performance with the department that
    asked for the work, and a person cannot be accountable for a record they
    cannot open. Theirs and nobody else's: a department lead is not legal staff
    and the portfolio is not theirs to read.
    """
    stmt = (
        select(Contract)
        .join(Matter, Matter.id == Contract.matter_id)
        .where(
            Contract.entity == entity,
            Matter.requester_id == uuid.UUID(principal.user_id),
        )
        .order_by(Contract.effective_date.desc().nulls_last())
    )
    rows = _decorate_many(db, list(db.execute(stmt.options(*WITH_COUNTS)).scalars()))
    if is_legal(principal):
        return rows
    return shaped(PortalContract, rows)


@router.get("/contracts")
def search_contracts(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    q: str | None = Query(default=None),
    agreement_type: str | None = None,
    counterparty_id: uuid.UUID | None = None,
    matter_id: uuid.UUID | None = None,
    value_min: float | None = None,
    value_max: float | None = None,
    effective_from: date | None = None,
    effective_to: date | None = None,
    obligation_status: str | None = None,
    record_class: str | None = None,
    limit: int = Query(default=100, le=500),
) -> list[ContractOut]:
    """Search across counterparty, type, entity, value, dates and obligations.

    Row-level security applies the restricted-matter rules, so a restricted
    agreement is absent rather than redacted.
    """
    stmt = access.scope_contracts(select(Contract).where(Contract.entity == entity), principal)

    if record_class:
        stmt = stmt.where(
            Contract.record_class.in_([c.strip() for c in record_class.split(",") if c.strip()])
        )
    if agreement_type:
        stmt = stmt.where(Contract.agreement_type == agreement_type)
    if counterparty_id:
        stmt = stmt.where(Contract.counterparty_id == counterparty_id)
    if matter_id:
        stmt = stmt.where(Contract.matter_id == matter_id)
    if value_min is not None:
        stmt = stmt.where(Contract.value_amount >= value_min)
    if value_max is not None:
        stmt = stmt.where(Contract.value_amount <= value_max)
    if effective_from:
        stmt = stmt.where(Contract.effective_date >= effective_from)
    if effective_to:
        stmt = stmt.where(Contract.effective_date <= effective_to)
    if obligation_status:
        stmt = stmt.where(
            Contract.id.in_(
                select(Obligation.contract_id).where(Obligation.status == obligation_status)
            )
        )
    if q:
        pattern = like.contains(q)
        matching_counterparties = select(Counterparty.id).where(
            Counterparty.legal_name.ilike(pattern, escape=like.ESCAPE)
        )
        matching_documents = select(Document.contract_id).where(
            Document.blocks.cast(__import__("sqlalchemy").Text).ilike(pattern, escape=like.ESCAPE)
        )
        # An agreement filed from before the platform has no blocks to search,
        # only the passages its text was read into, so those are searched too.
        matching_passages = (
            select(MemoryChunk.id)
            .where(
                MemoryChunk.source_type == "contract",
                MemoryChunk.body.ilike(pattern, escape=like.ESCAPE),
                MemoryChunk.source_reference.like(Contract.reference + " %"),
            )
            .exists()
        )
        stmt = stmt.where(
            or_(
                Contract.reference.ilike(pattern, escape=like.ESCAPE),
                Contract.counterparty_id.in_(matching_counterparties),
                Contract.id.in_(matching_documents),
                matching_passages,
            )
        )

    stmt = stmt.order_by(Contract.executed_at.desc().nulls_last()).limit(limit)
    return _decorate_many(db, list(db.execute(stmt.options(*WITH_COUNTS)).scalars()))


@router.get("/contracts/{contract_id}")
def get_contract(
    contract_id: uuid.UUID, db: Db, principal: CurrentUser
) -> ContractOut:
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise NotFound("That contract was not found.")
    access.ensure_contract(db, principal, contract, "That contract was not found.")
    return _decorate(db, contract)


def _lagos_today() -> date:
    return datetime.now(ZoneInfo("Africa/Lagos")).date()


def _person(db, user_id) -> PersonRef | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    return PersonRef(id=user.id, name=user.name) if user else None


def _fields_of(contract: Contract) -> VerificationFields:
    return VerificationFields(
        agreement_type=contract.agreement_type or None,
        agreement_subtype=contract.agreement_subtype,
        signing_date=contract.signing_date,
        effective_date=contract.effective_date,
        start_date=contract.start_date,
        end_date=contract.end_date,
        renewal_date=contract.renewal_date,
        termination_deadline=contract.termination_deadline,
        notice_period_days=contract.notice_period_days,
    )


def _date_problems(values: dict) -> list[str]:
    problems: list[str] = []
    signing, effective = values.get("signing_date"), values.get("effective_date")
    start, end = values.get("start_date"), values.get("end_date")
    renewal, deadline = values.get("renewal_date"), values.get("termination_deadline")
    if signing and signing > _lagos_today():
        problems.append("Signing date")
    if end and start and end < start:
        problems.append("End date is before the start date")
    if end and effective and end < effective:
        problems.append("End date is before the effective date")
    if renewal and start and renewal < start:
        problems.append("Renewal date")
    if renewal and end and renewal > end:
        problems.append("Renewal date")
    if deadline and end and deadline > end:
        problems.append("Notice deadline")
    return problems


def _checklist(db, contract: Contract) -> list[VerificationCheck]:
    checks: list[VerificationCheck] = []

    executed = (
        db.get(Document, contract.executed_document_id) if contract.executed_document_id else None
    )
    signed_ok = bool(
        executed
        and executed.immutable
        and contract.content_hash
        and executed.content_hash == contract.content_hash
    )
    checks.append(VerificationCheck(
        key="signed_file",
        label="Signed file attached",
        ok=signed_ok,
        detail=(
            "The signed file is attached and unchanged."
            if signed_ok
            else "No signed file is attached, or it does not match the recorded copy."
        ),
    ))

    matter = db.get(Matter, contract.matter_id) if contract.matter_id else None
    matter_ok = bool(matter and matter.entity == contract.entity)
    checks.append(VerificationCheck(
        key="matter_link",
        label="Linked to its matter in the same organisation",
        ok=matter_ok,
        detail=(
            "The agreement is linked to its matter."
            if matter_ok
            else "This agreement has no matter in the same organisation."
        ),
    ))

    approved = (
        db.get(Document, contract.approved_document_id) if contract.approved_document_id else None
    )
    approvals_ok = False
    if approved is not None and matter is not None:
        approvals = list(
            db.execute(select(Approval).where(Approval.matter_id == matter.id)).scalars()
        )
        approvals_ok = approvals_service.fully_approved(approvals, approved.content_hash)
    checks.append(VerificationCheck(
        key="approvals",
        label="Approvals cleared for the approved draft",
        ok=approvals_ok,
        detail=(
            "Every approval step passed for the approved draft."
            if approvals_ok
            else "Approvals have not cleared for the approved draft."
        ),
    ))

    counterparty = (
        db.get(Counterparty, contract.counterparty_id) if contract.counterparty_id else None
    )
    snapshot = contract.party_snapshot or {}
    parties_ok = False
    parties_detail = "The counterparty is not linked."
    if counterparty is None:
        pass
    elif not snapshot:
        parties_detail = "No party snapshot was taken at execution."
    elif snapshot.get("legal_name") != counterparty.legal_name:
        parties_detail = (
            "The legal name in the snapshot differs from the register. "
            f"Snapshot: {snapshot.get('legal_name')}. Register: {counterparty.legal_name}."
        )
    elif snapshot.get("registration_number") != counterparty.registration_number:
        parties_detail = (
            "The registration number in the snapshot differs from the register. "
            f"Snapshot: {snapshot.get('registration_number')}. "
            f"Register: {counterparty.registration_number}."
        )
    else:
        parties_ok = True
        parties_detail = "The parties match the register."
    checks.append(
        VerificationCheck(
            key="parties", label="Parties match the register", ok=parties_ok, detail=parties_detail
        )
    )

    class_ok = contract.agreement_type in AGREEMENT_TYPES and (
        contract.agreement_subtype or not (matter and matter.agreement_subtype)
    )
    checks.append(VerificationCheck(
        key="classification",
        label="Agreement classified",
        ok=bool(class_ok),
        detail=(
            "The agreement type is recorded."
            if class_ok
            else "Record a valid agreement type, and the sub-type the matter carries."
        ),
    ))

    values = {
        "signing_date": contract.signing_date,
        "effective_date": contract.effective_date,
        "start_date": contract.start_date,
        "end_date": contract.end_date,
        "renewal_date": contract.renewal_date,
        "termination_deadline": contract.termination_deadline,
    }
    problems = _date_problems(values)
    dates_ok = bool(contract.signing_date and contract.effective_date) and not problems
    checks.append(VerificationCheck(
        key="dates",
        label="Dates recorded and consistent",
        ok=dates_ok,
        detail=(
            "The dates are recorded and consistent."
            if dates_ok
            else "Record the signing and effective dates, and check the dates agree: "
            + ("; ".join(problems) if problems else "signing and effective dates are missing.")
        ),
    ))
    return checks


def _verification_out(db, contract: Contract, principal) -> VerificationOut:
    can = False
    reason: str | None = None
    if contract.status != "verification_required":
        reason = "This agreement has already been verified."
    elif not principal.has_role(Role.COUNSEL, Role.HEAD_OF_LEGAL):
        reason = "Only a Legal Associate or the Head of Legal can verify an execution."
    else:
        can = True
    return VerificationOut(
        status=contract.status,
        recorded_by=_person(db, contract.recorded_by_id),
        verified_by=_person(db, contract.verified_by_id),
        verified_at=contract.verified_at,
        can_verify=can,
        cannot_verify_reason=None if can else reason,
        checks=_checklist(db, contract),
        fields=_fields_of(contract),
    )


VERIFY_DATES = (
    "signing_date",
    "effective_date",
    "start_date",
    "end_date",
    "renewal_date",
    "termination_deadline",
)


def _contract_for_verification(db, contract_id, principal) -> Contract:
    contract = db.get(Contract, contract_id)
    if contract is None or not principal.in_entity(contract.entity):
        raise NotFound("That contract was not found.")
    return contract


@router.get("/contracts/{contract_id}/verification", response_model=VerificationOut)
def get_verification(contract_id: uuid.UUID, db: Db, principal: CurrentUser) -> VerificationOut:
    contract = _contract_for_verification(db, contract_id, principal)
    if not principal.has_role(Role.COUNSEL, Role.HEAD_OF_LEGAL):
        raise NotFound("That contract was not found.")
    return _verification_out(db, contract, principal)


@router.post(
    "/contracts/{contract_id}/verify",
    response_model=VerificationOut,
    dependencies=[Assigned],
)
def verify_execution(
    contract_id: uuid.UUID, payload: VerifyExecution, db: Db, principal: CurrentUser
) -> VerificationOut:
    contract = _contract_for_verification(db, contract_id, principal)
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    if contract.status != "verification_required":
        raise Conflict("This agreement has already been verified.")
    if contract.recorded_by_id is not None and str(contract.recorded_by_id) == principal.user_id:
        raise Forbidden(
            "You recorded this execution, so another Legal team member has to verify it. "
            "Nobody approves their own work."
        )

    errors: dict[str, str] = {}
    if not payload.confirm:
        errors["confirm"] = "Confirm that you checked this execution against the signed file."
    if not payload.agreement_type:
        errors["agreement_type"] = "Record the agreement type."
    elif payload.agreement_type not in AGREEMENT_TYPES:
        errors["agreement_type"] = "Choose a valid agreement type."
    if payload.signing_date is None:
        errors["signing_date"] = "Record the signing date."
    if payload.effective_date is None:
        errors["effective_date"] = "Record the effective date."
    subtype = (
        (payload.agreement_subtype or "").strip()
        if payload.agreement_subtype is not None
        else None
    )
    if subtype is not None and not (1 <= len(subtype) <= 128):
        errors["agreement_subtype"] = "The sub-type must be between 1 and 128 characters."
    if payload.notice_period_days is not None and not (0 <= payload.notice_period_days <= 3650):
        errors["notice_period_days"] = "The notice period must be between 0 and 3650 days."

    sent = payload.model_fields_set
    merged = {
        field: getattr(payload if field in sent else contract, field) for field in VERIFY_DATES
    }
    if merged["signing_date"] and merged["signing_date"] > _lagos_today():
        errors["signing_date"] = "The signing date cannot be in the future."
    if merged["end_date"] and merged["start_date"] and merged["end_date"] < merged["start_date"]:
        errors["end_date"] = "The end date cannot be before the start date."
    if (
        merged["end_date"]
        and merged["effective_date"]
        and merged["end_date"] < merged["effective_date"]
    ):
        errors["end_date"] = "The end date cannot be before the effective date."
    if (
        merged["renewal_date"]
        and merged["start_date"]
        and merged["renewal_date"] < merged["start_date"]
    ):
        errors["renewal_date"] = "The renewal date cannot be before the start date."
    if (
        merged["renewal_date"]
        and merged["end_date"]
        and merged["renewal_date"] > merged["end_date"]
    ):
        errors["renewal_date"] = "The renewal date cannot be after the end date."
    if (
        merged["termination_deadline"]
        and merged["end_date"]
        and merged["termination_deadline"] > merged["end_date"]
    ):
        errors["termination_deadline"] = "The notice deadline cannot be after the end date."
    if errors:
        raise ValidationFailed("This execution cannot be verified yet.", errors)

    before = {
        "agreement_type": contract.agreement_type,
        "agreement_subtype": contract.agreement_subtype,
        "signing_date": str(contract.signing_date) if contract.signing_date else None,
        "effective_date": str(contract.effective_date) if contract.effective_date else None,
        "start_date": str(contract.start_date) if contract.start_date else None,
        "end_date": str(contract.end_date) if contract.end_date else None,
        "renewal_date": str(contract.renewal_date) if contract.renewal_date else None,
        "termination_deadline": (
            str(contract.termination_deadline) if contract.termination_deadline else None
        ),
        "notice_period_days": contract.notice_period_days,
        "status": contract.status,
    }
    if payload.agreement_type:
        contract.agreement_type = payload.agreement_type
    if subtype:
        contract.agreement_subtype = subtype
    for field in (*VERIFY_DATES, "notice_period_days"):
        if field in sent:
            setattr(contract, field, getattr(payload, field))

    checks = _checklist(db, contract)
    failing = [check.label for check in checks if not check.ok]
    if failing:
        raise Refused("This execution cannot be verified yet.", failing)

    now = datetime.now(UTC)
    contract.status = "active"
    contract.verified_by_id = uuid.UUID(principal.user_id)
    contract.verified_at = now
    contract.verification = {
        "checks": [check.model_dump(mode="json") for check in checks],
        "at": now.isoformat(),
        "by": str(principal.user_id),
    }
    matter = db.get(Matter, contract.matter_id) if contract.matter_id else None
    if matter is not None:
        matter.next_action = "Extract the obligations from the executed contract"

    after = {
        "agreement_type": contract.agreement_type,
        "agreement_subtype": contract.agreement_subtype,
        "signing_date": str(contract.signing_date) if contract.signing_date else None,
        "effective_date": str(contract.effective_date) if contract.effective_date else None,
        "start_date": str(contract.start_date) if contract.start_date else None,
        "end_date": str(contract.end_date) if contract.end_date else None,
        "renewal_date": str(contract.renewal_date) if contract.renewal_date else None,
        "termination_deadline": (
            str(contract.termination_deadline) if contract.termination_deadline else None
        ),
        "notice_period_days": contract.notice_period_days,
        "status": contract.status,
    }
    audit.record(
        db,
        action="agreement_verified",
        object_type="contract",
        object_id=contract.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=contract.entity,
        matter_id=contract.matter_id,
        principal=principal,
        related_type="contract",
        related_id=str(contract.id),
        before_state=before,
        after_state=after,
    )
    notifications.resolve(
        db, kinds=["execution_verification_required"], target_id=contract.id
    )

    if contract.amends_contract_id and matter is not None:
        action = _change_action(db, matter)
        if action in {"renew", "replace"}:
            old = db.get(Contract, contract.amends_contract_id)
            if old is not None and old.status != "superseded":
                old_before = old.status
                old.status = "superseded"
                audit.record(
                    db,
                    action="agreement_superseded",
                    object_type="contract",
                    object_id=old.reference,
                    actor_id=principal.user_id,
                    actor_label=principal.name,
                    entity=old.entity,
                    matter_id=old.matter_id,
                    principal=principal,
                    related_type="contract",
                    related_id=str(contract.id),
                    before_state={"status": old_before},
                    after_state={"status": "superseded", "superseded_by": contract.reference},
                )
    db.flush()
    return _verification_out(db, contract, principal)


def _change_action(db, matter: Matter) -> str | None:
    confirmed = matter.confirmed_values or {}
    if confirmed.get("change_action"):
        return str(confirmed["change_action"])
    if matter.request_id:
        request = db.get(RequestRecord, matter.request_id)
        if request is not None:
            answers = request.answers or {}
            if answers.get("change_action"):
                return str(answers["change_action"])
    return None


@router.post("/contracts/{contract_id}/signed-file", dependencies=[Assigned])
def attach_signed_file(
    contract_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    file: Annotated[UploadFile, File()],
) -> ContractOut:
    contract = _contract_for_verification(db, contract_id, principal)
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    if contract.executed_document_id:
        raise Refused(
            "A signed file is already attached to this agreement.",
            ["This agreement already has a signed file."],
        )
    data = file.file.read()
    errors: dict[str, str] = {}
    sniffed = storage.sniff(data) if data else None
    allowed = {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if not data:
        errors["file"] = "Upload the signed file."
    elif sniffed not in allowed:
        errors["file"] = "The signed file must be a PDF or Word document."
    elif len(data) > settings.dsnlai_max_upload_mb * 1024 * 1024:
        errors["file"] = f"The file is larger than the {settings.dsnlai_max_upload_mb} MB limit."
    else:
        clean, scan_detail = storage.scan_upload(data)
        if not clean:
            errors["file"] = scan_detail
    if errors:
        raise ValidationFailed("This file cannot be accepted.", errors)

    matter = db.get(Matter, contract.matter_id) if contract.matter_id else None
    approved = (
        db.get(Document, contract.approved_document_id) if contract.approved_document_id else None
    )
    digest = hashlib.sha256(data).hexdigest()
    ext = "pdf" if sniffed == "application/pdf" else "docx"
    scope = matter.number if matter else contract.reference
    key = storage.entity_key(contract.entity, f"executed/{scope}/{digest[:16]}.{ext}")
    storage.store.put_immutable(key, data, sniffed)
    executed = Document(
        entity=contract.entity,
        matter_id=contract.matter_id,
        contract_id=contract.id,
        name=f"Executed: {approved.name if approved else contract.reference}",
        document_type=DocumentType.EXECUTED.value,
        version=approved.version if approved else 1,
        template_version_ref=(
            approved.template_version_ref if approved else contract.template_version_ref
        ),
        clause_versions=(
            list(approved.clause_versions or [])
            if approved
            else list(contract.clause_versions or [])
        ),
        input_values=dict(approved.input_values or {}) if approved else {},
        blocks=list(approved.blocks or []) if approved else [],
        content_hash=digest,
        storage_key=key,
        classification=approved.classification if approved else "confidential",
        generated_by_id=uuid.UUID(principal.user_id),
        generated_at=datetime.now(UTC),
        immutable=True,
        supersedes_id=approved.id if approved else None,
        side=approved.side if approved else "dsn",
    )
    if hasattr(executed, "playbook_version_ref"):
        executed.playbook_version_ref = (
            approved.playbook_version_ref
            if approved and hasattr(approved, "playbook_version_ref")
            else contract.playbook_version_ref
        )
    if hasattr(executed, "record_class") and hasattr(contract, "record_class"):
        executed.record_class = contract.record_class
    db.add(executed)
    db.flush()
    contract.executed_document_id = executed.id
    contract.content_hash = digest
    audit.record(
        db,
        action="executed_file_attached",
        object_type="contract",
        object_id=contract.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=contract.entity,
        after_state={"hash": digest, "document_id": str(executed.id)},
    )
    db.flush()
    return _decorate(db, contract)


class ProposedDateValue(_BaseModel):
    model_config = _ConfigDict(extra="forbid", strict=True)

    value: str | None = None
    quote: str | None = None


class ProposedParty(_BaseModel):
    model_config = _ConfigDict(extra="forbid", strict=True)

    name: str
    registration_number: str | None = None
    quote: str | None = None


class ExecutionDetailsOutput(_BaseModel):
    model_config = _ConfigDict(extra="forbid", strict=True)

    signing_date: ProposedDateValue | None = None
    effective_date: ProposedDateValue | None = None
    start_date: ProposedDateValue | None = None
    end_date: ProposedDateValue | None = None
    renewal_date: ProposedDateValue | None = None
    termination_deadline: ProposedDateValue | None = None
    notice_period_days: int | None = None
    parties: list[ProposedParty] = _Field(default_factory=list)
    notes: str = ""


_EXECUTION_DETAILS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        name: {
            "type": ["object", "null"],
            "properties": {
                "value": {"type": ["string", "null"]},
                "quote": {"type": ["string", "null"]},
            },
        }
        for name in (
            "signing_date",
            "effective_date",
            "start_date",
            "end_date",
            "renewal_date",
            "termination_deadline",
        )
    }
    | {
        "notice_period_days": {"type": ["integer", "null"]},
        "parties": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "registration_number": {"type": ["string", "null"]},
                    "quote": {"type": ["string", "null"]},
                },
            },
        },
        "notes": {"type": "string"},
    },
}

_EXECUTION_DETAILS_SYSTEM = """You read an executed agreement and propose its signing and term dates, its notice period and its parties, for a Legal person to confirm.
Quote the exact wording that supports each date. Use ISO dates (YYYY-MM-DD) or null where the agreement does not state one. Never guess a date.
You have no tools and nothing you propose is saved."""  # noqa: E501


def _proposal_failed(detail: str, model: str | None = None, latency_ms: int = 0) -> dict:
    return {
        "status": "failed",
        "detail": detail,
        "signing_date": None,
        "effective_date": None,
        "start_date": None,
        "end_date": None,
        "renewal_date": None,
        "termination_deadline": None,
        "notice_period_days": None,
        "parties": [],
        "notes": detail,
        "model": model,
        "prompt_version": "prompts/execution_details_agent@v1",
        "latency_ms": latency_ms,
    }


@router.post("/contracts/{contract_id}/verification/propose", dependencies=[Assigned])
def propose_execution_details(contract_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    contract = _contract_for_verification(db, contract_id, principal)
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    document = (
        db.get(Document, contract.executed_document_id) if contract.executed_document_id else None
    )
    text = ""
    if document is not None and document.storage_key:
        try:
            data = storage.store.get(document.storage_key)
            reading = historical.read(document.name, storage.sniff(data) or "", data)
            text = "\n\n".join(passage.text for passage in reading.passages)
        except Exception:
            text = ""
    if not text and document is not None:
        text = "\n\n".join(
            f"{b.get('number', '')} {b.get('heading', '')}\n{b.get('text', '')}"
            for b in (document.blocks or [])
        )
    if not text.strip():
        return _proposal_failed("No signed file could be read for this agreement.")

    from app.ai.envelope import Source
    from app.ai.gateway import CapabilityCall, invoke
    from app.core.errors import CapabilityDisabled
    from app.domain.enums import DataClass

    try:
        envelope = invoke(
            db,
            CapabilityCall(
                capability_code="execution_details_agent",
                entity=contract.entity,
                data_class=DataClass.CONFIDENTIAL,
                system=_EXECUTION_DETAILS_SYSTEM,
                user_content=(
                    f"Executed agreement {contract.reference}. "
                    "Propose its signing and term dates, notice period and parties."
                ),
                output_schema=_EXECUTION_DETAILS_SCHEMA,
                schema_name="execution_details",
                untrusted=[("executed agreement", text[:60000])],
                subject=Source(
                    reference=contract.reference,
                    kind="executed_contract",
                    detail="Executed copy",
                    quote=document.content_hash if document else contract.content_hash,
                ),
                matter_id=contract.matter_id,
                user_id=uuid.UUID(principal.user_id),
                input_summary=contract.reference,
            ),
        )
    except CapabilityDisabled as exc:
        return _proposal_failed(str(exc.detail))
    except Exception as exc:
        return _proposal_failed(str(exc))

    model = envelope.route.model if envelope.route else None
    latency = envelope.cost.latency_ms if envelope.cost else 0
    if envelope.refused:
        return _proposal_failed(
            envelope.refusal_reason or "The agent did not answer.", model, latency
        )
    try:
        parsed = ExecutionDetailsOutput.model_validate(envelope.output)
    except _ValidationError:
        return _proposal_failed(
            "The agent returned output that does not match its contract.", model, latency
        )

    def as_dict(value: ProposedDateValue | None) -> dict | None:
        return value.model_dump() if value is not None else None

    return {
        "status": "ok",
        "signing_date": as_dict(parsed.signing_date),
        "effective_date": as_dict(parsed.effective_date),
        "start_date": as_dict(parsed.start_date),
        "end_date": as_dict(parsed.end_date),
        "renewal_date": as_dict(parsed.renewal_date),
        "termination_deadline": as_dict(parsed.termination_deadline),
        "notice_period_days": parsed.notice_period_days,
        "parties": [party.model_dump() for party in parsed.parties],
        "notes": parsed.notes,
        "model": model,
        "prompt_version": "prompts/execution_details_agent@v1",
        "latency_ms": latency,
        "interaction_id": envelope.interaction_id,
    }


@router.get("/contracts/{contract_id}/provenance")
def provenance(contract_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    """What was signed, from which template and clauses, and by whom."""
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise NotFound("That contract was not found.")
    access.ensure_contract(db, principal, contract, "That contract was not found.")

    document = (
        db.get(Document, contract.executed_document_id)
        if contract.executed_document_id
        else None
    )
    matter = db.get(Matter, contract.matter_id) if contract.matter_id else None

    audit.record(
        db,
        action="contract_provenance_read",
        object_type="contract",
        object_id=contract.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=contract.entity,
    )
    return {
        "reference": contract.reference,
        "origin": contract.origin,
        "matter_number": matter.number if matter else None,
        "content_hash": contract.content_hash,
        "authoritative": contract.authoritative,
        "executed_at": contract.executed_at,
        "executed_outside_platform": contract.executed_outside_platform,
        "template_version": contract.template_version_ref
        or (document.template_version_ref if document else None),
        "template_version_ref": contract.template_version_ref
        or (document.template_version_ref if document else None),
        "clause_versions": contract.clause_versions
        or (document.clause_versions if document else []),
        "playbook_version_ref": contract.playbook_version_ref
        or (document.playbook_version_ref if document else None),
        "novel_clause_count": document.novel_clause_count if document else 0,
        "signature_certificate": contract.signature_certificate,
        "immutable": document.immutable if document else False,
    }


# ------------------------------------------------ signed before the platform
#
# The legal team files agreements executed before the platform existed, one or
# many at a time. Each file is read first and stored second: reading suggests
# what it is, a person confirms, and only then is anything written. The file is
# archived as it arrived and never converted into the platform's own document
# structure.

LEGAL_TEAM = (Role.COUNSEL, Role.HEAD_OF_LEGAL)


def _suggestion(value: historical.Suggestion | None) -> dict | None:
    return {"value": value.value, "source": value.source} if value else None


@router.post("/contracts/historical/read")
def read_historical(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    file: Annotated[UploadFile, File()],
) -> dict:
    """What a file appears to be, before anything is stored."""
    principal.require_role(*LEGAL_TEAM)

    data = file.file.read()
    name = file.filename or "agreement"
    content_type = file.content_type or "application/octet-stream"
    storage.validate_upload(name, content_type, data)

    digest = historical.file_hash(data)
    existing = historical.already_archived(db, entity, digest)
    reading = historical.read(name, content_type, data)

    guessed = historical.suggest_counterparty(name)
    matches = (
        find_duplicates(db, CounterpartyCreate(legal_name=guessed.value)) if guessed else []
    )
    return {
        "filename": name,
        "size_bytes": len(data),
        "hash": digest,
        "already_archived": existing.reference if existing else None,
        "readable": reading.readable,
        "kind": reading.kind,
        "unreadable_reason": reading.reason,
        "passages": len(reading.passages),
        "suggested": {
            "counterparty": _suggestion(guessed),
            "agreement_type": _suggestion(historical.suggest_type(name)),
            "effective_date": _suggestion(historical.suggest_date(reading)),
            "year": _suggestion(historical.suggest_year(name)),
        },
        "counterparty_matches": [
            {"id": str(m.id), "reference": m.reference, "legal_name": m.legal_name}
            for m in matches[:5]
        ],
    }


@router.post("/contracts/historical", status_code=201)
def archive_historical(
    db: Db,
    principal: CurrentUser,
    file: Annotated[UploadFile, File()],
    entity: Annotated[str, Form()],
    counterparty_id: Annotated[uuid.UUID, Form()],
    agreement_type: Annotated[str | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
    end_date: Annotated[date | None, Form()] = None,
    value_amount: Annotated[float | None, Form()] = None,
    value_currency: Annotated[str, Form()] = "NGN",
    user_department: Annotated[str | None, Form()] = None,
    remarks: Annotated[str | None, Form()] = None,
) -> dict:
    """File one agreement signed before the platform, and read it into memory."""
    principal.require_role(*LEGAL_TEAM)
    if not principal.in_entity(entity):
        raise Forbidden("You cannot file agreements for that organisation.")

    contract, reading = historical.archive(
        db,
        principal,
        historical.ArchiveRequest(
            entity=entity,
            filename=file.filename or "agreement",
            content_type=file.content_type or "application/octet-stream",
            data=file.file.read(),
            counterparty_id=counterparty_id,
            agreement_type=agreement_type or None,
            effective_date=effective_date,
            end_date=end_date,
            value_amount=value_amount,
            value_currency=value_currency,
            user_department=(user_department or "").strip() or None,
            remarks=(remarks or "").strip() or None,
        ),
    )
    return {
        "id": str(contract.id),
        "reference": contract.reference,
        "status": contract.status,
        "searchable": reading.readable,
        "passages": len(reading.passages),
        "unreadable_reason": reading.reason,
    }


class ImportDecision(_BaseModel):
    approve: bool
    reason: str = _Field(min_length=10, max_length=500)


@router.post("/contracts/{contract_id}/import-decision")
def decide_import(
    contract_id: uuid.UUID, payload: ImportDecision, db: Db, principal: CurrentUser
) -> dict:
    """The Head of Legal accepts an imported agreement into the register, or refuses it.

    Never the person who imported it: nobody approves their own work.
    """
    principal.require_role(Role.HEAD_OF_LEGAL)
    contract = db.get(Contract, contract_id)
    if contract is None or not principal.in_entity(contract.entity):
        raise NotFound("That contract was not found.")
    if contract.status != "import_pending":
        raise Conflict("This agreement is not waiting for an import decision.")
    if contract.recorded_by_id is not None and str(contract.recorded_by_id) == principal.user_id:
        raise Forbidden(
            "You imported this agreement, so another Head of Legal has to approve it. "
            "Nobody approves their own work."
        )
    contract.status = "executed" if payload.approve else "import_refused"
    contract.verified_by_id = uuid.UUID(principal.user_id)
    contract.verified_at = datetime.now(UTC)
    audit.record(
        db,
        action="historical_import_decided",
        object_type="contract",
        object_id=contract.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=contract.entity,
        before_state={"status": "import_pending"},
        after_state={"status": contract.status, "reason": payload.reason.strip()},
    )
    return {"id": str(contract.id), "reference": contract.reference, "status": contract.status}


@router.get("/contracts/{contract_id}/original")
def original(contract_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    """The executed file exactly as it was archived."""
    contract = db.get(Contract, contract_id)
    if contract is None or not contract.executed_document_id:
        raise NotFound("No executed file is held for that agreement.")
    access.ensure_contract(
        db, principal, contract, "No executed file is held for that agreement."
    )
    document = db.get(Document, contract.executed_document_id)
    if document is None or not document.storage_key:
        raise NotFound("No executed file is held for that agreement.")

    try:
        data = storage.store.get(document.storage_key)
    except Exception as exc:
        raise NotFound("The executed file could not be read from the archive.") from exc

    audit.record(
        db,
        action="executed_original_read",
        object_type="contract",
        object_id=contract.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=contract.entity,
    )
    media = storage.sniff(data) or (
        historical.DOCX if document.name.lower().endswith(".docx") else "application/octet-stream"
    )
    safe = document.name.replace('"', "")
    return Response(
        content=data,
        media_type=media,
        headers={
            "Content-Disposition": f'inline; filename="{safe}"',
            "X-Content-Hash": document.content_hash,
        },
    )
