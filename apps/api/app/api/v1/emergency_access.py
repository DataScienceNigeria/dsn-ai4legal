"""Break-glass access to a restricted matter.

The Head of Legal can open a restricted matter they are not named on, for
themselves or for one named Legal colleague, for at most 24 hours. Every grant
carries a reason, needs a fresh authentication, is audited, and tells the
Head of Legal and the matter's lawyer. The database enforces the expiry: once
the end time passes, or the grant is revoked, row-level security hides the
matter again without anything here having to run.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.core import audit
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.matter import EmergencyAccess, Matter
from app.db.models.organisation import User
from app.db.session import owner_session
from app.domain.enums import Role
from app.services import notifications

router = APIRouter(tags=["emergency-access"])

MAX_HOURS = 24
REASON_MIN = 20
REASON_MAX = 2000
REFERENCE_MAX = 40
GRANT_NOT_FOUND = "That emergency access grant was not found."
MATTER_NOT_FOUND = "No restricted matter in your entities has that reference."


class EmergencyGrantIn(BaseModel):
    matter_reference: str = ""
    user_id: uuid.UUID | None = None
    hours: int | None = None
    reason: str = ""


class EmergencyRevokeIn(BaseModel):
    reason: str = ""


def grant_errors(payload: EmergencyGrantIn) -> dict[str, str]:
    errors: dict[str, str] = {}
    reference = payload.matter_reference.strip()
    if not reference:
        errors["matter_reference"] = "Enter the matter reference."
    elif len(reference) > REFERENCE_MAX:
        errors["matter_reference"] = f"A matter reference is at most {REFERENCE_MAX} characters."
    if payload.hours is None:
        errors["hours"] = "Choose how many hours the access lasts."
    elif not 1 <= payload.hours <= MAX_HOURS:
        errors["hours"] = f"Emergency access lasts between 1 and {MAX_HOURS} hours."
    reason = payload.reason.strip()
    if len(reason) < REASON_MIN:
        errors["reason"] = f"Give a reason of at least {REASON_MIN} characters."
    elif len(reason) > REASON_MAX:
        errors["reason"] = f"Keep the reason to {REASON_MAX} characters or fewer."
    return errors


def _restricted_matter(
    reference: str, entities: list[str]
) -> tuple[uuid.UUID, str, str, uuid.UUID | None]:
    with owner_session() as owner:
        matter = owner.execute(
            select(Matter).where(Matter.number == reference, Matter.entity.in_(entities))
        ).scalar_one_or_none()
        if matter is None or not matter.restricted:
            raise ValidationFailed(MATTER_NOT_FOUND, {"matter_reference": MATTER_NOT_FOUND})
        return matter.id, matter.number, matter.entity, matter.responsible_lawyer_id


def _row(grant: EmergencyAccess, db, now: datetime) -> dict:
    holder = db.get(User, grant.user_id)
    granter = db.get(User, grant.granted_by_id)
    with owner_session() as owner:
        number = owner.execute(
            select(Matter.number).where(Matter.id == grant.matter_id)
        ).scalar_one_or_none()
    return {
        "id": str(grant.id),
        "entity": grant.entity,
        "matter_id": str(grant.matter_id),
        "matter_reference": number,
        "user_id": str(grant.user_id),
        "user_name": holder.name if holder else None,
        "granted_by": granter.name if granter else None,
        "reason": grant.reason,
        "created_at": grant.created_at,
        "expires_at": grant.expires_at,
        "revoked_at": grant.revoked_at,
        "revoke_reason": grant.revoke_reason,
        "live": grant.live(now),
    }


@router.get("/emergency-access")
def list_grants(db: Db, principal: CurrentUser) -> list[dict]:
    principal.require_role(Role.HEAD_OF_LEGAL)
    now = datetime.now(UTC)
    grants = db.execute(
        select(EmergencyAccess)
        .where(EmergencyAccess.entity.in_(principal.entities))
        .order_by(EmergencyAccess.created_at.desc())
        .limit(200)
    ).scalars()
    return [_row(grant, db, now) for grant in grants]


@router.post("/emergency-access", status_code=201)
def grant(payload: EmergencyGrantIn, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    errors = grant_errors(payload)
    if errors:
        raise ValidationFailed("The emergency access cannot be granted.", errors)
    principal.require_step_up("use emergency access")

    matter_id, number, entity, lawyer_id = _restricted_matter(
        payload.matter_reference.strip(), principal.entities
    )
    holder_id = payload.user_id or uuid.UUID(principal.user_id)
    holder = db.get(User, holder_id)
    if (
        holder is None
        or not holder.active
        or entity not in holder.entity_codes
        or not ({Role.COUNSEL.value, Role.HEAD_OF_LEGAL.value} & set(holder.roles or []))
    ):
        message = "Choose an active Legal Associate or Head of Legal in the matter's entity."
        raise ValidationFailed(message, {"user_id": message})

    now = datetime.now(UTC)
    live = db.execute(
        select(EmergencyAccess).where(
            EmergencyAccess.matter_id == matter_id,
            EmergencyAccess.user_id == holder_id,
            EmergencyAccess.revoked_at.is_(None),
            EmergencyAccess.expires_at > now,
        )
    ).scalar_one_or_none()
    if live is not None:
        raise Conflict("That person already holds live emergency access to this matter.")

    record = EmergencyAccess(
        entity=entity,
        matter_id=matter_id,
        user_id=holder_id,
        granted_by_id=uuid.UUID(principal.user_id),
        reason=payload.reason.strip(),
        created_at=now,
        expires_at=now + timedelta(hours=payload.hours or 0),
    )
    db.add(record)
    db.flush()

    audit.record(
        db,
        action="emergency_access_granted",
        object_type="matter",
        object_id=str(matter_id),
        entity=entity,
        matter_id=matter_id,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={
            "grant_id": str(record.id),
            "user_id": str(holder_id),
            "expires_at": record.expires_at.isoformat(),
        },
        reason=record.reason,
    )
    title = f"Emergency access to restricted matter {number}"
    body = (
        f"{principal.name} granted {holder.name} access until "
        f"{record.expires_at:%Y-%m-%d %H:%M} UTC. Reason: {record.reason}"
    )
    notifications.raise_for_role(
        db,
        role=Role.HEAD_OF_LEGAL.value,
        entity=entity,
        kind="emergency_access",
        title=title,
        body=body,
        href="/workspace/admin",
    )
    if lawyer_id is not None:
        notifications.raise_in_app(
            db,
            recipient_id=lawyer_id,
            entity=entity,
            kind="emergency_access",
            title=title,
            body=body,
            href=f"/workspace/matters/{matter_id}",
        )
    return _row(record, db, now)


@router.post("/emergency-access/{grant_id}/revoke")
def revoke(grant_id: uuid.UUID, payload: EmergencyRevokeIn, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    reason = payload.reason.strip()
    if not REASON_MIN <= len(reason) <= REASON_MAX:
        message = f"Give a reason between {REASON_MIN} and {REASON_MAX} characters."
        raise ValidationFailed(message, {"reason": message})
    record = db.get(EmergencyAccess, grant_id)
    if record is None or record.entity not in principal.entities:
        raise NotFound(GRANT_NOT_FOUND)
    now = datetime.now(UTC)
    if not record.live(now):
        raise Conflict("That grant has already ended.")
    record.revoked_at = now
    record.revoked_by_id = uuid.UUID(principal.user_id)
    record.revoke_reason = reason
    db.flush()
    audit.record(
        db,
        action="emergency_access_revoked",
        object_type="matter",
        object_id=str(record.matter_id),
        entity=record.entity,
        matter_id=record.matter_id,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"grant_id": str(record.id), "user_id": str(record.user_id)},
        reason=reason,
    )
    return _row(record, db, now)
