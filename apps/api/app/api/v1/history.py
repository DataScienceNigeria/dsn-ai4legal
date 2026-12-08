"""Matter history: the audit trail for one matter in plain language."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import or_, select

from app.core import access
from app.core.deps import CurrentUser, Db
from app.core.errors import NotFound, ValidationFailed
from app.db.models.contract import Approval, Contract
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.platform import AuditEvent
from app.domain.enums import Role
from app.services import audit_text

router = APIRouter(tags=["history"])

KINDS = ("all", "approvals", "documents", "access", "status")


def classify(action: str) -> set[str]:
    text = (action or "").lower()
    kinds: set[str] = set()
    if "approval" in text or "signature" in text or "placement_session" in text:
        kinds.add("approvals")
    if (
        "document" in text
        or "finding" in text
        or "generation" in text
        or "markup" in text
        or text
        in {
            "counterparty_paper_added",
            "dsn_revision_created",
            "external_copy_downloaded",
            "findings_exported",
        }
    ):
        kinds.add("documents")
    if (
        "access" in text
        or "auth" in text
        or "step_up" in text
        or "mfa" in text
        or "restricted" in text
        or text.endswith("_read")
        or text.endswith("_downloaded")
        or "draft_read" in text
    ):
        kinds.add("access")
    if "transition" in text or text.startswith("matter_") or "legal_hold" in text:
        kinds.add("status")
    return kinds


@router.get("/matters/{matter_id}/history")
def matter_history(
    matter_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    kind: str = "all",
    limit: int = 100,
    before: int | None = None,
) -> dict:
    if not 1 <= limit <= 100:
        raise ValidationFailed(
            "That page size is not recognised.",
            {"limit": "Use between 1 and 100."},
        )
    if kind not in KINDS:
        raise ValidationFailed(
            "That history filter is not recognised.",
            {"kind": "Use all, approvals, documents, access or status."},
        )
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")

    document_ids = [
        str(row)
        for row in db.execute(
            select(Document.id).where(Document.matter_id == matter.id)
        ).scalars()
    ]
    approval_ids = [
        str(row)
        for row in db.execute(
            select(Approval.id).where(Approval.matter_id == matter.id)
        ).scalars()
    ]
    contract_ids = [
        str(row)
        for row in db.execute(
            select(Contract.id).where(Contract.matter_id == matter.id)
        ).scalars()
    ]
    object_refs = [str(matter.id), matter.number, *document_ids, *approval_ids, *contract_ids]

    stmt = select(AuditEvent).where(
        or_(
            AuditEvent.matter_id == matter.id,
            AuditEvent.object_id.in_(object_refs),
            AuditEvent.related_id.in_([*document_ids, *contract_ids]),
        )
    )
    if before is not None:
        stmt = stmt.where(AuditEvent.sequence < before)
    rows: list[AuditEvent] = []
    offset = 0
    while len(rows) <= limit:
        batch = list(
            db.execute(
                stmt.order_by(AuditEvent.sequence.desc()).offset(offset).limit(400)
            ).scalars()
        )
        if not batch:
            break
        if kind == "all":
            rows.extend(batch)
        else:
            rows.extend(row for row in batch if kind in classify(row.action))
        if len(batch) < 400:
            break
        offset += 400
    page = rows[:limit]
    has_more = len(rows) > limit

    refs = audit_text.resolve_references(db, page)
    descriptions = audit_text.describe_many(db, page)
    show_technical = principal.has_role(Role.HEAD_OF_LEGAL, Role.AUDITOR)

    items = []
    for row in page:
        version = None
        related_version = None
        rid = row.related_id
        oid = row.object_id
        doc_id = rid if row.related_type == "document" else oid
        if doc_id and doc_id in refs.get("document_version", {}):
            version = int(refs["document_version"][doc_id])
            related_version = f"version {version}"
        elif rid and row.related_type == "document":
            related_version = rid
        items.append(
            {
                "id": str(row.id),
                "sequence": row.sequence,
                "description": descriptions.get(row.id, ""),
                "actor_label": row.actor_label,
                "actor_role": row.actor_role,
                "occurred_at": row.occurred_at.isoformat() if row.occurred_at else None,
                "result": row.result,
                "reason": row.reason,
                "detail": row.detail,
                "related_type": row.related_type,
                "related_id": row.related_id,
                "related_version": related_version,
                "version": version,
                "matter_id": str(row.matter_id) if row.matter_id else None,
                "kind": sorted(classify(row.action)),
                "technical": (
                    {
                        "action": row.action,
                        "object_type": row.object_type,
                        "object_id": row.object_id,
                        "digest": row.digest,
                        "sequence": row.sequence,
                        "previous_digest": row.previous_digest,
                    }
                    if show_technical
                    else None
                ),
            }
        )

    return {
        "matter_id": str(matter.id),
        "matter_number": matter.number,
        "kind": kind,
        "items": items,
        "next_before": page[-1].sequence if has_more and page else None,
    }
