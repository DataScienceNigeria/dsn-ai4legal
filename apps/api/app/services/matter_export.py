"""Matter export: one zip of manifest, files, approvals, contracts and audit."""

from __future__ import annotations

import re
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime

from sqlalchemy import select

from app.core import access
from app.core.errors import NotFound, Refused
from app.db.models.contract import Approval, Contract, Obligation
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.intake import Attachment
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import Matter, MatterChangeRequest
from app.db.models.organisation import User
from app.db.models.platform import AuditEvent, ExportRequest
from app.services import party_details, request_edits, storage

SPOOL_LIMIT = 16 * 1024 * 1024


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _extension(storage_key: str | None, filename: str | None) -> str:
    for source in (storage_key, filename):
        match = re.search(r"\.([A-Za-z0-9]{1,10})$", (source or "").rsplit("/", 1)[-1].strip())
        if match and not match.group(1).isdigit():
            return match.group(1).lower()
    return "bin"


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-.")
    return cleaned or "file"


def _stored(key: str | None) -> bool:
    if not key:
        return False
    try:
        storage.store.get(key)
    except Exception:
        return False
    return True


def _write_files(archive: zipfile.ZipFile, files: dict[str, str], folder: str = "") -> None:
    for name in sorted(files):
        archive.writestr(f"{folder}{name}", storage.store.get(files[name]))


def _user_names(session, ids) -> dict:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return {
        user.id: user.name
        for user in session.execute(select(User).where(User.id.in_(wanted))).scalars()
    }


def _matter_files(session, matter: Matter) -> tuple[dict, dict[str, str]]:
    manifest_files: dict[str, str] = {}
    documents = list(
        session.execute(
            select(Document)
            .where(Document.matter_id == matter.id)
            .order_by(Document.version, Document.created_at, Document.id)
        ).scalars()
    )
    contracts = list(
        session.execute(select(Contract).where(Contract.matter_id == matter.id)).scalars()
    )
    for document in session.execute(
        select(Document).where(Document.contract_id.in_([c.id for c in contracts]))
    ).scalars() if contracts else []:
        if document not in documents:
            documents.append(document)
    document_entries = []
    created_by = _user_names(session, [d.generated_by_id for d in documents])
    for document in documents:
        ref = f"{matter.number}-{str(document.id)[:8]}"
        ext = _extension(document.storage_key, document.name)
        filename = f"files/{_safe_name(ref)}-v{document.version}.{ext}"
        entry = {
            "id": str(document.id),
            "kind": document.document_type,
            "version": document.version,
            "content_hash": document.content_hash,
            "created_at": _iso(document.created_at),
            "created_by": str(document.generated_by_id) if document.generated_by_id else None,
            "created_by_name": created_by.get(document.generated_by_id),
            "file": filename,
        }
        if document.storage_key and _stored(document.storage_key):
            manifest_files[filename] = document.storage_key
        elif document.storage_key:
            entry["file_missing"] = True
        else:
            entry["file_missing"] = True
            entry["drive_file_id"] = document.drive_file_id
        document_entries.append(entry)

    attachment_entries = []
    attachment_rows: list[Attachment] = []
    if matter.request_id:
        attachment_rows.extend(
            session.execute(
                select(Attachment).where(Attachment.request_id == matter.request_id)
            ).scalars()
        )
    from app.db.models.governance import Communication

    communications = list(
        session.execute(
            select(Communication).where(Communication.matter_id == matter.id)
        ).scalars()
    )
    if communications:
        comm_ids = [c.id for c in communications]
        attachment_rows.extend(
            session.execute(
                select(Attachment).where(Attachment.communication_id.in_(comm_ids))
            ).scalars()
        )
    seen_attachments = set()
    for attachment in attachment_rows:
        if attachment.id in seen_attachments:
            continue
        seen_attachments.add(attachment.id)
        filename = (
            f"files/{_safe_name(str(attachment.id)[:8])}-attachment."
            f"{_extension(attachment.storage_key, attachment.filename)}"
        )
        entry = {
            "id": str(attachment.id),
            "filename": attachment.filename,
            "content_type": attachment.content_type,
            "content_hash": attachment.content_hash,
            "created_at": _iso(attachment.created_at),
            "replaced_at": _iso(attachment.replaced_at),
            "file": filename,
        }
        if _stored(attachment.storage_key):
            manifest_files[filename] = attachment.storage_key
        else:
            entry["file_missing"] = True
        attachment_entries.append(entry)
    return {
        "documents": document_entries,
        "attachments": attachment_entries,
        "_documents_raw": documents,
        "_contracts_raw": contracts,
    }, manifest_files


def _matter_parts(session, matter: Matter, principal):
    access.ensure_matter(session, principal, matter, "That matter was not found.")
    info, files = _matter_files(session, matter)
    documents = info.pop("_documents_raw")
    contracts = info.pop("_contracts_raw")
    documents_by_id = {d.id: d for d in documents}

    request_entry = None
    if matter.request_id:
        request_row = session.get(RequestRecord, matter.request_id)
        if request_row is not None:
            request_entry = {
                "id": str(request_row.id),
                "reference": request_row.reference,
                "entity": request_row.entity,
                "status": request_row.status,
                "subject": request_row.subject,
                "purpose": request_row.purpose,
                "proposed_counterparty": request_row.proposed_counterparty,
                "answers": request_row.answers,
                "original_answers": request_row.original_answers,
                "revision": request_row.revision,
                "earlier_versions": [
                    {
                        "number": version.number,
                        "answers": version.answers,
                        "files": version.files,
                        "replaced_at": _iso(version.created_at),
                    }
                    for version in request_edits.versions(session, request_row)
                ],
                "raised_from_id": (
                    str(request_row.raised_from_id) if request_row.raised_from_id else None
                ),
                "created_at": _iso(request_row.created_at),
            }

    counterparty_entry = None
    if matter.counterparty_id:
        counterparty = session.get(Counterparty, matter.counterparty_id)
        if counterparty is not None:
            counterparty_entry = party_details.snapshot_dict(counterparty)
            counterparty_entry["id"] = str(counterparty.id)
            counterparty_entry["reference"] = counterparty.reference

    approvals = list(
        session.execute(select(Approval).where(Approval.matter_id == matter.id)).scalars()
    )
    approver_names = _user_names(session, [a.approver_id for a in approvals])
    approval_entries = []
    for approval in approvals:
        version = None
        if approval.document_id and approval.document_id in documents_by_id:
            version = documents_by_id[approval.document_id].version
        approval_entries.append(
            {
                "id": str(approval.id),
                "decision": approval.decision,
                "by": str(approval.approver_id) if approval.approver_id else None,
                "by_name": approver_names.get(approval.approver_id),
                "at": _iso(approval.decided_at),
                "document_id": str(approval.document_id) if approval.document_id else None,
                "document_version": version,
                "document_hash": approval.document_hash,
                "step_name": approval.step_name,
            }
        )

    changes = list(
        session.execute(
            select(MatterChangeRequest)
            .where(MatterChangeRequest.matter_id == matter.id)
            .order_by(MatterChangeRequest.created_at)
        ).scalars()
    )
    change_names = _user_names(
        session, [c.requested_by_id for c in changes] + [c.decided_by_id for c in changes]
    )
    change_entries = [
        {
            "id": str(change.id),
            "reference": change.reference,
            "proposed_change": change.proposed_change,
            "reason": change.reason,
            "status": change.status,
            "response": change.response,
            "requested_by_name": change_names.get(change.requested_by_id),
            "requested_at": _iso(change.created_at),
            "decided_by_name": change_names.get(change.decided_by_id),
            "decided_at": _iso(change.decided_at),
        }
        for change in changes
    ]

    contract_entries = [
        {
            "id": str(contract.id),
            "reference": contract.reference,
            "agreement_type": contract.agreement_type,
            "status": contract.status,
            "entity": contract.entity,
            "value_amount": float(contract.value_amount) if contract.value_amount else None,
            "value_currency": contract.value_currency,
            "effective_date": _iso(contract.effective_date),
            "end_date": _iso(contract.end_date),
            "executed_at": _iso(contract.executed_at),
            "party_snapshot": contract.party_snapshot,
            "record_class": contract.record_class,
        }
        for contract in contracts
    ]

    contract_ids = [c.id for c in contracts]
    obligation_stmt = select(Obligation).where(Obligation.matter_id == matter.id)
    if contract_ids:
        obligation_stmt = obligation_stmt.union_all(
            select(Obligation).where(Obligation.contract_id.in_(contract_ids))
        ).order_by(Obligation.reference)
        obligations = list(session.execute(obligation_stmt).scalars())
        seen_obl = set()
        unique_obligations = []
        for row in obligations:
            if row.id not in seen_obl:
                seen_obl.add(row.id)
                unique_obligations.append(row)
        obligations = unique_obligations
    else:
        obligations = list(session.execute(obligation_stmt).scalars())
    obligation_entries = [
        {
            "id": str(row.id),
            "reference": row.reference,
            "name": row.name,
            "status": row.status,
            "due_date": _iso(row.due_date),
            "contract_id": str(row.contract_id) if row.contract_id else None,
            "matter_id": str(row.matter_id) if row.matter_id else None,
        }
        for row in obligations
    ]

    object_ids = {str(matter.id), matter.number}
    object_ids.update(change.reference for change in changes)
    for document in documents:
        object_ids.add(str(document.id))
    for contract in contracts:
        object_ids.add(str(contract.id))
        object_ids.add(contract.reference)
    audit_rows = list(
        session.execute(
            select(AuditEvent)
            .where(
                AuditEvent.entity == matter.entity,
                AuditEvent.object_id.in_(object_ids),
            )
            .order_by(AuditEvent.occurred_at)
        ).scalars()
    )
    audit_entries = [
        {
            "action": row.action,
            "actor_label": row.actor_label,
            "occurred_at": _iso(row.occurred_at),
            "result": row.result,
            "object_type": row.object_type,
            "object_id": row.object_id,
            "before_state": row.before_state,
            "after_state": row.after_state,
            "detail": row.detail,
        }
        for row in audit_rows
    ]

    manifest = {
        "exported_at": datetime.now(UTC).isoformat(),
        "matter": {
            "id": str(matter.id),
            "number": matter.number,
            "title": matter.title,
            "entity": matter.entity,
            "status": matter.status,
            "record_class": matter.record_class,
            "agreement_type": matter.agreement_type,
            "agreement_subtype": matter.agreement_subtype,
            "counterparty_id": str(matter.counterparty_id) if matter.counterparty_id else None,
            "request_id": str(matter.request_id) if matter.request_id else None,
            "created_at": _iso(matter.created_at),
            "updated_at": _iso(matter.updated_at),
            "value_amount": float(matter.value_amount) if matter.value_amount else None,
            "value_currency": matter.value_currency,
        },
        "request": request_entry,
        "parties": {
            "counterparty": counterparty_entry,
            "our_party": party_details.our_party(session, matter.entity),
        },
        "documents": info["documents"],
        "attachments": info["attachments"],
        "approvals": approval_entries,
        "requested_changes": change_entries,
        "contracts": contract_entries,
        "obligations": obligation_entries,
        "audit_events": audit_entries,
    }
    return manifest, files


def _zip_bytes(manifest: dict, files: dict[str, str]) -> bytes:
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_LIMIT) as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json_dumps(manifest))
            _write_files(archive, files)
        buffer.seek(0)
        return buffer.read()


def json_dumps(value) -> bytes:
    import json

    return json.dumps(value, indent=2, default=str).encode()


def build_matter_export(session, matter: Matter, principal) -> bytes:
    manifest, files = _matter_parts(session, matter, principal)
    return _zip_bytes(manifest, files)


def _scoped_matters(session, export_request: ExportRequest) -> list[Matter]:
    scope = export_request.scope or {}
    ids: list[str] = []
    if isinstance(scope.get("matter_ids"), list):
        ids.extend(str(v) for v in scope["matter_ids"])
    if scope.get("matter_id"):
        ids.append(str(scope["matter_id"]))
    if isinstance(scope.get("ids"), list):
        ids.extend(str(v) for v in scope["ids"])
    if ids:
        matters = []
        for raw in ids:
            try:
                matter_id = uuid.UUID(raw)
            except ValueError:
                row = session.execute(
                    select(Matter).where(Matter.number == raw)
                ).scalar_one_or_none()
            else:
                row = session.get(Matter, matter_id)
            if row is None or row.entity != export_request.entity:
                raise NotFound("That matter was not found.")
            matters.append(row)
        return matters
    return list(
        session.execute(
            select(Matter)
            .where(
                Matter.entity == export_request.entity,
                Matter.record_class == "live",
            )
            .order_by(Matter.number)
        ).scalars()
    )


def build_bulk_export(session, export_request: ExportRequest, principal) -> tuple[bytes, int]:
    matters = _scoped_matters(session, export_request)
    for matter in matters:
        if matter.restricted:
            raise Refused("Restricted matters cannot be exported in bulk.")
    with tempfile.SpooledTemporaryFile(max_size=SPOOL_LIMIT) as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for matter in matters:
                manifest, files = _matter_parts(session, matter, principal)
                folder = _safe_name(matter.number)
                archive.writestr(f"{folder}/manifest.json", json_dumps(manifest))
                _write_files(archive, files, f"{folder}/")
        buffer.seek(0)
        return buffer.read(), len(matters)
