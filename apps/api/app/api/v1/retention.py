"""Legal holds and the disposal queue."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core import access, audit
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, Forbidden, NotFound, Refused, ValidationFailed
from app.db.models.contract import Contract
from app.db.models.counterparty import Counterparty
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.models.retention import DisposalItem, LegalHold
from app.db.preload import preload
from app.domain.enums import Role
from app.services import retention as retention_service

router = APIRouter(tags=["retention"])

HOLD_NOT_FOUND = "That legal hold was not found."
OBJECT_TYPES = ("matter", "contract", "counterparty")


def _principal_uuid(principal) -> uuid.UUID | None:
    try:
        return uuid.UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


def _reason(payload_reason: str | None, field: str = "reason") -> str:
    reason = (payload_reason or "").strip()
    if not (10 <= len(reason) <= 2000):
        raise ValidationFailed(
            "Give a reason.",
            {field: "Give a reason between 10 and 2000 characters."},
        )
    return reason


def _display_reference(db, object_type: str, object_id) -> str | None:
    return retention_service.object_reference(db, object_type, object_id)


HELD_MODELS = (("matter", Matter), ("contract", Contract), ("counterparty", Counterparty))


def _preload_objects(db, rows) -> list:
    held = []
    for object_type, model in HELD_MODELS:
        held += preload(db, model, [r.object_id for r in rows if r.object_type == object_type])
    return held


def _hold_out(db, row: LegalHold) -> dict:
    issued_by = db.get(User, row.issued_by_id) if row.issued_by_id else None
    released_by = db.get(User, row.released_by_id) if row.released_by_id else None
    return {
        "id": str(row.id),
        "entity": row.entity,
        "object_type": row.object_type,
        "object_id": str(row.object_id),
        "object_reference": _display_reference(db, row.object_type, row.object_id),
        "reason": row.reason,
        "issued_by_id": str(row.issued_by_id),
        "issued_by": issued_by.name if issued_by else None,
        "issued_at": row.issued_at,
        "released_by_id": str(row.released_by_id) if row.released_by_id else None,
        "released_by": released_by.name if released_by else None,
        "released_at": row.released_at,
        "release_reason": row.release_reason,
        "status": "released" if row.released_at is not None else "active",
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class HoldCreate(BaseModel):
    object_type: str
    object_id: uuid.UUID
    reason: str


@router.post("/holds", status_code=201)
def place_hold(payload: HoldCreate, db: Db, principal: CurrentUser, entity: WorkingEntity) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    object_type = (payload.object_type or "").strip()
    if object_type not in OBJECT_TYPES:
        raise ValidationFailed(
            "Choose the kind of record to hold.",
            {"object_type": "Choose matter, contract or counterparty."},
        )
    reason = _reason(payload.reason)
    object_entity = entity
    if object_type == "matter":
        matter = db.get(Matter, payload.object_id)
        if matter is None or not principal.in_entity(matter.entity):
            raise NotFound("That matter was not found.")
        access.ensure_matter(db, principal, matter, "That matter was not found.")
        object_entity = matter.entity
    elif object_type == "contract":
        contract = db.get(Contract, payload.object_id)
        if contract is None or not principal.in_entity(contract.entity):
            raise NotFound("That contract was not found.")
        access.ensure_contract(db, principal, contract, "That contract was not found.")
        object_entity = contract.entity
    else:
        if db.get(Counterparty, payload.object_id) is None:
            raise NotFound("That counterparty was not found.")
    existing = db.execute(
        select(LegalHold).where(
            LegalHold.entity == object_entity,
            LegalHold.object_type == object_type,
            LegalHold.object_id == payload.object_id,
            LegalHold.released_at.is_(None),
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict("That record is already under a legal hold.")
    now = datetime.now(UTC)
    row = LegalHold(
        id=uuid.uuid4(),
        entity=object_entity,
        object_type=object_type,
        object_id=payload.object_id,
        reason=reason,
        issued_by_id=_principal_uuid(principal) or uuid.UUID(int=0),
        issued_at=now,
        created_at=now,
        updated_at=now,
    )
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        raise Conflict("That record is already under a legal hold.") from None
    audit.record(
        db,
        action="legal_hold_placed",
        object_type="legal_hold",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=object_entity,
        after_state={
            "object_type": object_type,
            "object_id": str(payload.object_id),
            "object_reference": _display_reference(db, object_type, payload.object_id),
            "reason": reason,
        },
    )
    return _hold_out(db, row)


class HoldRelease(BaseModel):
    reason: str


@router.post("/holds/{hold_id}/release")
def release_hold(hold_id: uuid.UUID, payload: HoldRelease, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    reason = _reason(payload.reason)
    row = db.get(LegalHold, hold_id)
    if row is None or not principal.in_entity(row.entity):
        raise NotFound(HOLD_NOT_FOUND)
    principal.require_step_up("release a legal hold")
    if row.released_at is not None:
        raise Conflict("That legal hold has already been released.")
    before = {"released_at": None, "release_reason": None}
    row.released_by_id = _principal_uuid(principal)
    row.released_at = datetime.now(UTC)
    row.release_reason = reason
    audit.record(
        db,
        action="legal_hold_released",
        object_type="legal_hold",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        before_state=before,
        after_state={"released_at": row.released_at.isoformat(), "reason": reason},
    )
    db.flush()
    return _hold_out(db, row)


@router.get("/holds")
def list_holds(
    db: Db, principal: CurrentUser, entity: WorkingEntity, status: str = Query(default="all")
) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    if status not in ("all", "active", "released"):
        raise ValidationFailed(
            "Choose a hold status.",
            {"status": "Choose all, active or released."},
        )
    stmt = select(LegalHold).where(LegalHold.entity == entity)
    if status == "active":
        stmt = stmt.where(LegalHold.released_at.is_(None))
    elif status == "released":
        stmt = stmt.where(LegalHold.released_at.is_not(None))
    rows = list(db.execute(stmt.order_by(LegalHold.issued_at.desc())).scalars())
    _users = preload(db, User, [r.issued_by_id for r in rows] + [r.released_by_id for r in rows])
    _objects = _preload_objects(db, rows)
    return [_hold_out(db, row) for row in rows]


def _disposal_out(db, row: DisposalItem) -> dict:
    decided_by = db.get(User, row.decided_by_id) if row.decided_by_id else None
    return {
        "id": str(row.id),
        "entity": row.entity,
        "object_type": row.object_type,
        "object_id": str(row.object_id),
        "object_reference": _display_reference(db, row.object_type, row.object_id),
        "category": row.category,
        "trigger_date": row.trigger_date,
        "disposal_due": row.disposal_due,
        "status": row.status,
        "decided_by_id": str(row.decided_by_id) if row.decided_by_id else None,
        "decided_by": decided_by.name if decided_by else None,
        "decided_at": row.decided_at,
        "decision_reason": row.decision_reason,
        "disposed_at": row.disposed_at,
        "evidence": row.evidence,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.get("/disposals")
def list_disposals(
    db: Db, principal: CurrentUser, entity: WorkingEntity, status: str = Query(default="all")
) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    if status not in ("all", "proposed", "approved", "rejected", "disposed"):
        raise ValidationFailed(
            "Choose a disposal status.",
            {"status": "Choose all, proposed, approved, rejected or disposed."},
        )
    stmt = select(DisposalItem).where(DisposalItem.entity == entity)
    if status != "all":
        stmt = stmt.where(DisposalItem.status == status)
    rows = list(
        db.execute(stmt.order_by(DisposalItem.disposal_due, DisposalItem.created_at)).scalars()
    )
    _users = preload(db, User, [r.decided_by_id for r in rows])
    _objects = _preload_objects(db, rows)
    return [_disposal_out(db, row) for row in rows]


@router.post("/disposals/compute")
def compute_disposals(db: Db, principal: CurrentUser, entity: WorkingEntity) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    today = datetime.now(ZoneInfo("Africa/Lagos")).date()
    count = retention_service.compute_disposal(db, entity, today)
    audit.record(
        db,
        action="disposal_computed",
        object_type="disposal_item",
        object_id="compute",
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"inserted": count, "entity": entity, "today": today.isoformat()},
    )
    db.flush()
    return {"entity": entity, "inserted": count, "count": count}


class DisposalDecision(BaseModel):
    decision: str
    reason: str


def _disposal_row(db, principal, disposal_id: uuid.UUID) -> DisposalItem:
    row = db.execute(
        select(DisposalItem)
        .where(DisposalItem.id == disposal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if row is None or not principal.in_entity(row.entity):
        raise NotFound("That disposal item was not found.")
    return row


@router.post("/disposals/{disposal_id}/decision")
def decide_disposal(
    disposal_id: uuid.UUID, payload: DisposalDecision, db: Db, principal: CurrentUser
) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    decision = (payload.decision or "").strip()
    reason = _reason(payload.reason)
    if decision not in ("approved", "rejected"):
        raise ValidationFailed(
            "Choose the disposal decision.",
            {"decision": "Choose approved or rejected."},
        )
    row = _disposal_row(db, principal, disposal_id)
    if row.status != "proposed":
        raise Conflict(f"That disposal item is already {row.status}.")
    if decision == "approved" and retention_service.is_on_hold(
        db, row.object_type, row.object_id
    ):
        raise Refused("This record is under a legal hold and cannot be deleted.")
    principal.require_step_up("decide a disposal")
    before = {"status": row.status}
    row.status = decision
    row.decided_by_id = _principal_uuid(principal)
    row.decided_at = datetime.now(UTC)
    row.decision_reason = reason
    audit.record(
        db,
        action="disposal_decided",
        object_type="disposal_item",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        before_state=before,
        after_state={"status": decision, "reason": reason},
    )
    db.flush()
    return _disposal_out(db, row)


@router.post("/disposals/{disposal_id}/dispose")
def dispose_item(disposal_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    """The second person: another Head of Legal or Management, never the approver."""
    principal.require_role(Role.HEAD_OF_LEGAL, Role.MANAGEMENT)
    row = _disposal_row(db, principal, disposal_id)
    if row.status != "approved":
        raise Conflict("Only an approved disposal item can be disposed of.")
    if row.decided_by_id is not None and str(row.decided_by_id) == principal.user_id:
        raise Forbidden(
            "You approved this disposal, so another Head of Legal or a member of Management "
            "carries it out. Deletion needs a second person."
        )
    if retention_service.is_on_hold(db, row.object_type, row.object_id):
        raise Refused("This record is under a legal hold and cannot be deleted.")
    principal.require_step_up("dispose of a record")
    file_keys = retention_service.disposal_file_keys(db, row.object_type, row.object_id)
    files_deleted = retention_service.file_deletion_enabled() and bool(file_keys)
    now = datetime.now(UTC)
    reference = _display_reference(db, row.object_type, row.object_id)
    row.status = "disposed"
    row.disposed_at = now
    row.evidence = {
        "by": principal.user_id,
        "by_name": principal.name,
        "at": now.isoformat(),
        "object_reference": reference,
        "object_type": row.object_type,
        "object_id": str(row.object_id),
        "file_keys": file_keys,
        "files_deleted": bool(files_deleted),
    }
    audit.record(
        db,
        action="disposal_disposed",
        object_type="disposal_item",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=row.entity,
        after_state={"status": "disposed", "evidence": row.evidence},
    )
    db.flush()
    out = _disposal_out(db, row)
    db.commit()
    if files_deleted:
        retention_service.delete_stored_files(file_keys)
    return out
