"""Delegated signing authority.

A temporary permission, never a role. The Head of Legal gives it to another
Head of Legal or a member of Management, for one approved version of one
document, with a reason and an end date. The holder can read and sign that
version and nothing else on the matter. Once the document changes, its hash
no longer matches and the delegation covers nothing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import access, audit
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.contract import Approval
from app.db.models.document import Document
from app.db.models.matter import Matter, SigningDelegation
from app.db.models.organisation import User
from app.db.preload import preload
from app.domain.enums import Role
from app.services import approvals as approval_service

router = APIRouter(tags=["signing-delegations"])

MAX_DAYS = 30
SIGNING_ROLES = frozenset({Role.HEAD_OF_LEGAL.value, Role.MANAGEMENT.value})
NOT_FOUND = "That signing delegation was not found."


class SigningDelegationIn(BaseModel):
    document_id: uuid.UUID
    delegate_id: uuid.UUID
    expires_at: datetime
    reason: str = Field(min_length=10, max_length=500)


class SigningRevokeIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


class SigningDelegationOut(BaseModel):
    id: uuid.UUID
    matter_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    document_hash: str
    delegate_id: uuid.UUID
    delegate_name: str
    granted_by_name: str
    reason: str
    expires_at: datetime
    revoked_at: datetime | None
    live: bool
    covers_current_version: bool


def _name(db, user_id) -> str:
    user = db.get(User, user_id) if user_id else None
    return user.name if user else "Unknown"


def _out(db, row: SigningDelegation) -> SigningDelegationOut:
    document = db.get(Document, row.document_id)
    now = datetime.now(UTC)
    return SigningDelegationOut(
        id=row.id,
        matter_id=row.matter_id,
        document_id=row.document_id,
        document_name=document.name if document else "Removed document",
        document_hash=row.document_hash,
        delegate_id=row.delegate_id,
        delegate_name=_name(db, row.delegate_id),
        granted_by_name=_name(db, row.granted_by_id),
        reason=row.reason,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        live=row.revoked_at is None and row.expires_at > now,
        covers_current_version=bool(document and document.content_hash == row.document_hash),
    )


def _out_all(db, rows: list[SigningDelegation]) -> list[SigningDelegationOut]:
    _documents = preload(db, Document, [r.document_id for r in rows])
    _users = preload(db, User, [r.delegate_id for r in rows] + [r.granted_by_id for r in rows])
    return [_out(db, row) for row in rows]


def live_delegates(db, document: Document) -> set[uuid.UUID]:
    """Who holds a live delegation to sign this exact version."""
    return set(
        db.execute(
            select(SigningDelegation.delegate_id).where(
                SigningDelegation.document_id == document.id,
                SigningDelegation.document_hash == document.content_hash,
                SigningDelegation.live(),
            )
        ).scalars()
    )


@router.post("/matters/{matter_id}/signing-delegations", status_code=201)
def grant(
    matter_id: uuid.UUID, payload: SigningDelegationIn, db: Db, principal: CurrentUser
) -> SigningDelegationOut:
    principal.require_role(Role.HEAD_OF_LEGAL)
    principal.require_step_up("delegate signing authority")
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")

    errors: dict[str, str] = {}
    document = db.get(Document, payload.document_id)
    if document is None or document.matter_id != matter.id:
        errors["document_id"] = "Choose a document on this matter."
    delegate = db.get(User, payload.delegate_id)
    if delegate is None or not delegate.active:
        errors["delegate_id"] = "Choose an active person."
    elif str(delegate.id) == principal.user_id:
        errors["delegate_id"] = "You cannot delegate signing authority to yourself."
    elif not SIGNING_ROLES & set(delegate.roles or []):
        errors["delegate_id"] = "Only the Head of Legal or a member of Management can sign."
    elif matter.entity not in delegate.entity_codes:
        errors["delegate_id"] = f"{delegate.name} does not belong to {matter.entity}."
    now = datetime.now(UTC)
    if payload.expires_at.tzinfo is None:
        errors["expires_at"] = "Give the end date with a time zone."
    elif payload.expires_at <= now:
        errors["expires_at"] = "The end date must be in the future."
    elif payload.expires_at > now + timedelta(days=MAX_DAYS):
        errors["expires_at"] = f"A signing delegation lasts at most {MAX_DAYS} days."
    if errors:
        raise ValidationFailed("The signing delegation cannot be saved.", errors)

    approvals = list(
        db.execute(select(Approval).where(Approval.matter_id == matter.id)).scalars()
    )
    approval_service.assert_signable(approvals, document.content_hash)

    row = SigningDelegation(
        entity=matter.entity,
        matter_id=matter.id,
        document_id=document.id,
        document_hash=document.content_hash,
        delegate_id=delegate.id,
        granted_by_id=uuid.UUID(principal.user_id),
        reason=payload.reason.strip(),
        expires_at=payload.expires_at,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="signing_delegation_granted",
        object_type="signing_delegation",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        after_state={
            "delegate_id": str(delegate.id),
            "document_id": str(document.id),
            "document_hash": document.content_hash,
            "expires_at": payload.expires_at.isoformat(),
            "reason": row.reason,
        },
    )
    return _out(db, row)


@router.get("/matters/{matter_id}/signing-delegations")
def list_for_matter(
    matter_id: uuid.UUID, db: Db, principal: CurrentUser
) -> list[SigningDelegationOut]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    rows = db.execute(
        select(SigningDelegation)
        .where(SigningDelegation.matter_id == matter.id)
        .order_by(SigningDelegation.created_at.desc())
    ).scalars()
    return _out_all(db, list(rows))


@router.get("/signing-delegations/mine")
def mine(db: Db, principal: CurrentUser) -> list[SigningDelegationOut]:
    rows = db.execute(
        select(SigningDelegation)
        .where(
            SigningDelegation.delegate_id == uuid.UUID(principal.user_id),
            SigningDelegation.live(),
        )
        .order_by(SigningDelegation.expires_at)
    ).scalars()
    return _out_all(db, list(rows))


@router.post("/signing-delegations/{delegation_id}/revoke")
def revoke(
    delegation_id: uuid.UUID, payload: SigningRevokeIn, db: Db, principal: CurrentUser
) -> SigningDelegationOut:
    principal.require_role(Role.HEAD_OF_LEGAL)
    row = db.get(SigningDelegation, delegation_id)
    if row is None or not principal.in_entity(row.entity):
        raise NotFound(NOT_FOUND)
    if row.revoked_at is not None:
        raise Conflict("That signing delegation is already revoked.")
    row.revoked_at = datetime.now(UTC)
    row.revoked_by_id = uuid.UUID(principal.user_id)
    row.revoke_reason = payload.reason.strip()
    audit.record(
        db,
        action="signing_delegation_revoked",
        object_type="signing_delegation",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        matter_id=row.matter_id,
        after_state={"reason": row.revoke_reason},
    )
    return _out(db, row)
