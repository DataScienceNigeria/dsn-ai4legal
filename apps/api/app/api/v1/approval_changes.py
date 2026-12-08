"""Post-approval changes: what changed, which approvals fell, and the narrow carry-over.

Legal only. Requesters and the portal never reach these routes: the portal
allow-list does not name them.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.core import access
from app.core.deps import CurrentUser, Db
from app.core.errors import NotFound, ValidationFailed
from app.db.models.contract import Approval
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.models.review_check import DocumentChange
from app.domain.enums import Role
from app.schemas.approval_changes import CarryOverIn, DocumentChangeOut, InvalidatedApproval
from app.schemas.matters import ApprovalOut
from app.services import approval_invalidation as service
from app.services.document_review import MAX_REASON, MIN_REASON

router = APIRouter(tags=["approvals"])

LEGAL = (Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
CARRIERS = (Role.HEAD_OF_LEGAL, Role.ADMIN)
CHANGE_NOT_FOUND = "That change was not found."
MATTER_NOT_FOUND = "That matter was not found."
DOCUMENT_NOT_FOUND = "That document was not found."


def _out(db, change: DocumentChange, principal) -> DocumentChangeOut:
    model = DocumentChangeOut.model_validate(change)
    rows = list(
        db.execute(
            select(Approval)
            .where(Approval.invalidated_by_change_id == change.id)
            .order_by(Approval.step_index)
        ).scalars()
    )
    ids = {a.approver_id for a in rows if a.approver_id}
    names = (
        dict(db.execute(select(User.id, User.name).where(User.id.in_(ids))).all()) if ids else {}
    )
    model.invalidated = [
        InvalidatedApproval.model_validate(a).model_copy(
            update={"approver_name": names.get(a.approver_id)}
        )
        for a in rows
    ]
    current = service.latest_document(db, change.matter_id)
    model.is_current = current is not None and current.id == change.to_document_id
    model.carry_refusal = service.carry_refusal(db, change)
    model.carry_offered = model.carry_refusal is None
    model.may_carry = principal.has_role(*CARRIERS)
    return model


def _change(db, principal, change_id: uuid.UUID) -> DocumentChange:
    principal.require_role(*LEGAL)
    change = db.get(DocumentChange, change_id)
    if change is None or not principal.in_entity(change.entity):
        raise NotFound(CHANGE_NOT_FOUND)
    matter = db.get(Matter, change.matter_id)
    if matter is None:
        raise NotFound(CHANGE_NOT_FOUND)
    access.ensure_matter(db, principal, matter, CHANGE_NOT_FOUND)
    return change


@router.get("/matters/{matter_id}/document-changes", response_model=list[DocumentChangeOut])
def matter_changes(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list:
    principal.require_role(*LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    changes = db.execute(
        select(DocumentChange)
        .where(DocumentChange.matter_id == matter.id)
        .order_by(DocumentChange.created_at.desc())
        .limit(20)
    ).scalars()
    return [_out(db, change, principal) for change in changes]


@router.get("/documents/{document_id}/document-changes", response_model=list[DocumentChangeOut])
def document_changes(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> list:
    principal.require_role(*LEGAL)
    document = db.get(Document, document_id)
    if document is None or document.matter_id is None:
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    changes = db.execute(
        select(DocumentChange)
        .where(DocumentChange.to_document_id == document.id)
        .order_by(DocumentChange.created_at.desc())
    ).scalars()
    return [_out(db, change, principal) for change in changes]


@router.post("/document-changes/{change_id}/summary", response_model=DocumentChangeOut)
def summarise_change(change_id: uuid.UUID, db: Db, principal: CurrentUser) -> DocumentChangeOut:
    change = _change(db, principal, change_id)
    service.summarise(db, change, principal)
    db.flush()
    return _out(db, change, principal)


def _reason(raw: str) -> str:
    reason = (raw or "").strip()
    if len(reason) < MIN_REASON:
        raise ValidationFailed(
            "Give a reason for keeping the approvals.",
            {"reason": f"Write at least {MIN_REASON} characters."},
        )
    if len(reason) > MAX_REASON:
        raise ValidationFailed(
            "The reason is too long.",
            {"reason": f"Keep the reason under {MAX_REASON} characters."},
        )
    return reason


@router.post("/document-changes/{change_id}/carry-over", response_model=list[ApprovalOut])
def carry_over(
    change_id: uuid.UUID, payload: CarryOverIn, db: Db, principal: CurrentUser
) -> list[ApprovalOut]:
    change = _change(db, principal, change_id)
    principal.require_role(*CARRIERS)
    reason = _reason(payload.reason)
    principal.require_step_up("Keeping approvals as a non-material correction")
    copies = service.carry_over(db, change, principal, reason)
    return [ApprovalOut.model_validate(a) for a in copies]
