"""The agreed audit.

An auditor reads the audit trail and the reports at any time. Matters,
agreements and their documents they read only inside an engagement the Head of
Legal opened: one entity, a period, optionally named matters, a reason and an
end date. A restricted matter is in scope only when it is named and the
engagement says restricted matters are included.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import audit
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.matter import AuditEngagement, Matter
from app.db.models.organisation import User
from app.db.preload import preload
from app.domain.enums import Role

router = APIRouter(tags=["audit-engagements"])

MAX_DAYS = 90
MAX_MATTERS = 200
NOT_FOUND = "That audit engagement was not found."


class EngagementIn(BaseModel):
    auditor_id: uuid.UUID
    entity: str
    period_from: date
    period_to: date
    matter_ids: list[uuid.UUID] = Field(default_factory=list)
    includes_restricted: bool = False
    expires_at: datetime
    reason: str = Field(min_length=10, max_length=500)


class EngagementRevokeIn(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


class EngagementOut(BaseModel):
    id: uuid.UUID
    entity: str
    auditor_id: uuid.UUID
    auditor_name: str
    granted_by_name: str
    reason: str
    period_from: date
    period_to: date
    matter_ids: list[uuid.UUID]
    includes_restricted: bool
    expires_at: datetime
    revoked_at: datetime | None
    live: bool


def _name(db, user_id) -> str:
    user = db.get(User, user_id) if user_id else None
    return user.name if user else "Unknown"


def _out(db, row: AuditEngagement) -> EngagementOut:
    return EngagementOut(
        id=row.id,
        entity=row.entity,
        auditor_id=row.auditor_id,
        auditor_name=_name(db, row.auditor_id),
        granted_by_name=_name(db, row.granted_by_id),
        reason=row.reason,
        period_from=row.period_from,
        period_to=row.period_to,
        matter_ids=list(row.matter_ids or []),
        includes_restricted=row.includes_restricted,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        live=row.revoked_at is None and row.expires_at > datetime.now(UTC),
    )


def engagement_errors(db, payload: EngagementIn, now: datetime) -> dict[str, str]:
    errors: dict[str, str] = {}
    auditor = db.get(User, payload.auditor_id)
    if auditor is None or not auditor.active:
        errors["auditor_id"] = "Choose an active person."
    elif Role.AUDITOR.value not in (auditor.roles or []):
        errors["auditor_id"] = "Choose somebody who holds the auditor role."
    elif payload.entity not in auditor.entity_codes:
        errors["auditor_id"] = f"{auditor.name} does not belong to {payload.entity}."
    if payload.period_from > payload.period_to:
        errors["period_to"] = "The period cannot end before it starts."
    if len(payload.matter_ids) > MAX_MATTERS:
        errors["matter_ids"] = f"Name at most {MAX_MATTERS} matters."
    elif payload.matter_ids:
        found = set(
            db.execute(
                select(Matter.id).where(
                    Matter.id.in_(payload.matter_ids), Matter.entity == payload.entity
                )
            ).scalars()
        )
        if found != set(payload.matter_ids):
            errors["matter_ids"] = "Every matter must exist and belong to this entity."
    if payload.includes_restricted and not payload.matter_ids:
        errors["includes_restricted"] = (
            "Name the restricted matters the audit needs. A whole period cannot include them."
        )
    if payload.expires_at.tzinfo is None:
        errors["expires_at"] = "Give the end date with a time zone."
    elif payload.expires_at <= now:
        errors["expires_at"] = "The end date must be in the future."
    elif payload.expires_at > now + timedelta(days=MAX_DAYS):
        errors["expires_at"] = f"An audit engagement lasts at most {MAX_DAYS} days."
    return errors


@router.post("/audit-engagements", status_code=201)
def open_engagement(payload: EngagementIn, db: Db, principal: CurrentUser) -> EngagementOut:
    principal.require_role(Role.HEAD_OF_LEGAL)
    principal.require_step_up("open an audit engagement")
    if not principal.in_entity(payload.entity):
        raise NotFound("That entity was not found.")
    errors = engagement_errors(db, payload, datetime.now(UTC))
    if errors:
        raise ValidationFailed("The audit engagement cannot be opened.", errors)
    row = AuditEngagement(
        entity=payload.entity,
        auditor_id=payload.auditor_id,
        granted_by_id=uuid.UUID(principal.user_id),
        reason=payload.reason.strip(),
        period_from=payload.period_from,
        period_to=payload.period_to,
        matter_ids=list(dict.fromkeys(payload.matter_ids)),
        includes_restricted=payload.includes_restricted,
        expires_at=payload.expires_at,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="audit_engagement_opened",
        object_type="audit_engagement",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        after_state={
            "auditor_id": str(row.auditor_id),
            "period": [row.period_from.isoformat(), row.period_to.isoformat()],
            "matters": len(row.matter_ids),
            "includes_restricted": row.includes_restricted,
            "expires_at": row.expires_at.isoformat(),
            "reason": row.reason,
        },
    )
    return _out(db, row)


@router.get("/audit-engagements")
def list_engagements(db: Db, principal: CurrentUser) -> list[EngagementOut]:
    principal.require_role(Role.HEAD_OF_LEGAL, Role.AUDITOR)
    stmt = select(AuditEngagement).order_by(AuditEngagement.created_at.desc())
    if not principal.is_head_of_legal:
        stmt = stmt.where(AuditEngagement.auditor_id == uuid.UUID(principal.user_id))
    rows = list(db.execute(stmt).scalars())
    _users = preload(db, User, [r.auditor_id for r in rows] + [r.granted_by_id for r in rows])
    return [_out(db, row) for row in rows]


@router.post("/audit-engagements/{engagement_id}/revoke")
def revoke_engagement(
    engagement_id: uuid.UUID, payload: EngagementRevokeIn, db: Db, principal: CurrentUser
) -> EngagementOut:
    principal.require_role(Role.HEAD_OF_LEGAL)
    row = db.get(AuditEngagement, engagement_id)
    if row is None or not principal.in_entity(row.entity):
        raise NotFound(NOT_FOUND)
    if row.revoked_at is not None:
        raise Conflict("That audit engagement is already closed.")
    row.revoked_at = datetime.now(UTC)
    row.revoked_by_id = uuid.UUID(principal.user_id)
    audit.record(
        db,
        action="audit_engagement_closed",
        object_type="audit_engagement",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        after_state={"reason": payload.reason.strip()},
    )
    return _out(db, row)
