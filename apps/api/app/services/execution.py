"""Creating the executed agreement record from a signature or wet ink."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.errors import Conflict
from app.core.security import Principal
from app.db.models.contract import Approval, Contract, SignatureRequest
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.domain.enums import ApprovalDecision, DocumentType, MatterState, Role
from app.services import memory, notifications, party_details, sequences, storage


def _extension(filename: str, mime: str) -> str:
    suffix = Path(filename or "").suffix.lower().lstrip(".")
    if suffix in {"pdf", "docx"}:
        return suffix
    if "pdf" in (mime or ""):
        return "pdf"
    if "wordprocessingml" in (mime or "") or "msword" in (mime or ""):
        return "docx"
    return "pdf"


def _signer_dicts(signatories) -> list[dict] | None:
    if not signatories:
        return None
    out: list[dict] = []
    for item in signatories:
        if isinstance(item, dict):
            out.append(item)
        else:
            out.append({"name": str(item)})
    return out or None


def heads_in_entity(db: Session, entity: str) -> list[uuid.UUID]:
    from app.db.models.organisation import UserEntity

    rows = db.execute(
        select(User.id)
        .join(UserEntity, UserEntity.user_id == User.id)
        .where(
            User.roles.any(Role.HEAD_OF_LEGAL.value),
            UserEntity.entity_code == entity,
            User.active.is_(True),
        )
        .distinct()
    ).scalars()
    return list(rows)


def _notify(db: Session, contract: Contract, matter: Matter) -> None:
    recipients: set[uuid.UUID] = set()
    if matter.responsible_lawyer_id:
        recipients.add(matter.responsible_lawyer_id)
    for user in heads_in_entity(db, matter.entity):
        recipients.add(user)
    target = notifications.Target("contract", contract.id, tab="verification")
    for recipient in recipients:
        notifications.raise_in_app(
            db,
            recipient_id=recipient,
            entity=matter.entity,
            kind="execution_verification_required",
            title=f"Execution verification required for {contract.reference}",
            body=(
                f"{contract.reference} needs execution verification by a Legal "
                "Associate or the Head of Legal."
            ),
            target=target,
            reference=contract.reference,
            matter_id=matter.id,
        )


def create_executed_record(
    db: Session,
    *,
    matter: Matter,
    approved_document: Document,
    executed_file: bytes | None,
    executed_filename: str,
    executed_mime: str,
    signing_date: date | None,
    signatories: list[str],
    recorded_by: Principal | None,
    source: str,
    certificate: dict | None,
) -> Contract:
    existing = db.execute(
        select(Contract).where(
            Contract.matter_id == matter.id,
            Contract.authoritative.is_(True),
            Contract.status != "superseded",
        )
    ).scalars().first()
    if existing is not None:
        raise Conflict(f"This matter already has an executed agreement: {existing.reference}.")

    executed_document: Document | None = None
    content_hash: str | None = None
    cert = dict(certificate or {})
    if signatories and source == "wet_ink" and "signatories" not in cert:
        cert["signatories"] = list(signatories)

    if executed_file:
        content_hash = hashlib.sha256(executed_file).hexdigest()

    reference, _sequence = sequences.new_contract_reference(db, matter.entity)
    terms_start = getattr(matter, "start_date", None)
    contract = Contract(
        reference=reference,
        matter_id=matter.id,
        entity=matter.entity,
        counterparty_id=matter.counterparty_id,
        agreement_type=matter.agreement_type or "",
        agreement_subtype=matter.agreement_subtype,
        signing_date=signing_date,
        effective_date=terms_start or signing_date,
        start_date=terms_start or signing_date,
        end_date=getattr(matter, "end_date", None),
        value_amount=matter.value_amount,
        value_currency=matter.value_currency or "NGN",
        signature_status="executed",
        approved_document_id=approved_document.id,
        recorded_by_id=uuid.UUID(recorded_by.user_id) if recorded_by else None,
        executed_at=datetime.now(UTC),
        content_hash=content_hash,
        signature_certificate=cert,
        template_version_ref=approved_document.template_version_ref,
        clause_versions=list(approved_document.clause_versions or []),
        playbook_version_ref=getattr(approved_document, "playbook_version_ref", None),
        amends_contract_id=getattr(matter, "related_contract_id", None),
        authoritative=True,
        status="verification_required",
    )
    if hasattr(contract, "record_class") and hasattr(matter, "record_class"):
        contract.record_class = matter.record_class
    db.add(contract)
    db.flush()

    if executed_file:
        ext = _extension(executed_filename, executed_mime)
        key = storage.entity_key(
            matter.entity, f"executed/{matter.number}/{content_hash[:16]}.{ext}"
        )
        storage.store.put_immutable(key, executed_file, executed_mime or "application/pdf")
        executed_document = Document(
            entity=matter.entity,
            matter_id=matter.id,
            contract_id=contract.id,
            name=f"Executed: {approved_document.name}",
            document_type=DocumentType.EXECUTED.value,
            version=approved_document.version or 1,
            template_version_ref=approved_document.template_version_ref,
            clause_versions=list(approved_document.clause_versions or []),
            input_values=dict(approved_document.input_values or {}),
            blocks=list(approved_document.blocks or []),
            content_hash=content_hash,
            storage_key=key,
            classification=approved_document.classification,
            generated_by_id=uuid.UUID(recorded_by.user_id) if recorded_by else None,
            generated_at=datetime.now(UTC),
            immutable=True,
            supersedes_id=approved_document.id,
            side=approved_document.side,
        )
        if hasattr(approved_document, "playbook_version_ref"):
            executed_document.playbook_version_ref = approved_document.playbook_version_ref
        if hasattr(executed_document, "record_class") and hasattr(matter, "record_class"):
            executed_document.record_class = matter.record_class
        db.add(executed_document)
        db.flush()
        contract.executed_document_id = executed_document.id

    for approval in db.execute(
        select(Approval).where(
            Approval.matter_id == matter.id,
            Approval.document_hash == approved_document.content_hash,
            Approval.decision == ApprovalDecision.APPROVED.value,
        )
    ).scalars():
        approval.contract_id = contract.id

    if source == "signature_service":
        produced = db.execute(
            select(SignatureRequest)
            .where(
                SignatureRequest.matter_id == matter.id,
                SignatureRequest.document_hash == approved_document.content_hash,
            )
            .order_by(SignatureRequest.created_at.desc())
        ).scalars().first()
        if produced is not None:
            produced.contract_id = contract.id

    party_details.take_snapshot(db, contract, approved_document, _signer_dicts(signatories))

    memory.index_contract(
        db,
        contract,
        matter=matter,
        counterparty=db.get(Counterparty, matter.counterparty_id)
        if matter.counterparty_id
        else None,
    )
    memory.index_contract_clauses(db, contract, approved_document, matter=matter)

    matter.status = MatterState.EXECUTED.value
    matter.next_action = "Verify the executed agreement"

    audit.record(
        db,
        action="agreement_recorded",
        object_type="contract",
        object_id=reference,
        actor_id=recorded_by.user_id if recorded_by else None,
        actor_label=recorded_by.name if recorded_by else "signature service",
        entity=matter.entity,
        matter_id=matter.id,
        principal=recorded_by,
        related_type="contract",
        related_id=str(contract.id) if contract.id else reference,
        after_state={
            "source": source,
            "matter": matter.number,
            "reference": reference,
            "hash": content_hash or "no signed file",
        },
    )
    _notify(db, contract, matter)
    return contract


def expire_due(db: Session, today: date) -> list[str]:
    rows = list(
        db.execute(
            select(Contract).where(
                Contract.status.in_(["active", "executed"]),
                Contract.end_date.is_not(None),
                Contract.end_date < today,
            )
        ).scalars()
    )
    expired: list[str] = []
    for contract in rows:
        if (contract.renewal_type or "none") not in {"none", ""}:
            continue
        before = contract.status
        contract.status = "expired"
        expired.append(contract.reference)
        audit.record(
            db,
            action="agreement_expired",
            object_type="contract",
            object_id=contract.reference,
            actor_label="system",
            entity=contract.entity,
            matter_id=contract.matter_id,
            related_type="contract",
            related_id=str(contract.id),
            before_state={"status": before},
            after_state={"status": "expired", "end_date": str(contract.end_date)},
        )
    db.flush()
    return expired
