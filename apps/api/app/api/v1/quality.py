"""Quality review: checklists, samples, findings and trend report, item 37."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import audit
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.db.models.platform import QualitySample
from app.db.models.quality import QualityChecklist, QualityFinding
from app.domain.enums import Role
from app.services import quality as quality_service

router = APIRouter(prefix="/quality", tags=["quality"])

READ_ROLES = (Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.AUDITOR, Role.ADMIN)
STAGES = {"completed", "generated_document", "ai_output", "executed"}


class ChecklistItem(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=3, max_length=500)


class ChecklistCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    agreement_type: str | None = Field(default=None, max_length=64)
    stage: str = Field(min_length=2, max_length=32)
    items: list[ChecklistItem] = Field(min_length=1, max_length=50)
    active: bool = True


class SelectRequest(BaseModel):
    period: str = Field(min_length=7, max_length=7)


class FindingInput(BaseModel):
    category: str = Field(min_length=2, max_length=32)
    severity: str = Field(min_length=2, max_length=16)
    description: str = Field(min_length=10, max_length=2000)
    action: str = Field(min_length=10, max_length=2000)
    owner_id: uuid.UUID
    due_date: date


class ReviewRequest(BaseModel):
    checklist_id: uuid.UUID | None = None
    answers: dict[str, str] = Field(default_factory=dict)
    outcome: str = Field(min_length=2, max_length=32)
    findings: list[FindingInput] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)


class NoteRequest(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


class ReasonRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


def _checklist_out(row: QualityChecklist) -> dict:
    return {
        "id": str(row.id),
        "entity": row.entity,
        "name": row.name,
        "version": row.version,
        "agreement_type": row.agreement_type,
        "stage": row.stage,
        "items": row.items or [],
        "active": row.active,
        "created_by_id": str(row.created_by_id) if row.created_by_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _sample_out(row: QualitySample) -> dict:
    return {
        "id": str(row.id),
        "entity": row.entity,
        "period": row.period,
        "object_type": row.object_type,
        "object_reference": row.object_reference,
        "reason": row.reason,
        "reviewed": row.reviewed,
        "status": "reviewed" if row.reviewed else "pending",
        "reviewer_id": str(row.reviewer_id) if row.reviewer_id else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "outcome": row.outcome,
        "notes": row.notes,
        "selection": row.selection or "random",
        "checklist_id": str(row.checklist_id) if row.checklist_id else None,
        "answers": row.answers or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _finding_out(row: QualityFinding) -> dict:
    return {
        "id": str(row.id),
        "sample_id": str(row.sample_id),
        "entity": row.entity,
        "category": row.category,
        "severity": row.severity,
        "description": row.description,
        "action": row.action,
        "owner_id": str(row.owner_id),
        "raised_by_id": str(row.raised_by_id) if row.raised_by_id else None,
        "due_date": row.due_date.isoformat(),
        "status": row.status,
        "action_done_by_id": str(row.action_done_by_id) if row.action_done_by_id else None,
        "action_done_at": row.action_done_at.isoformat() if row.action_done_at else None,
        "verified_by_id": str(row.verified_by_id) if row.verified_by_id else None,
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "overdue": row.due_date < date.today() and row.status in ("open", "action_done"),
    }


def _validate_items(items) -> list[dict]:
    out = []
    codes = set()
    for item in items:
        data = item if isinstance(item, dict) else item.model_dump()
        code = (data.get("code") or "").strip()
        question = (data.get("question") or "").strip()
        if not code or not question:
            raise ValidationFailed(
                "Each checklist question needs a code and a question.",
                {"items": "Give every item a code and a question."},
            )
        if code in codes:
            raise ValidationFailed(
                "Checklist codes must be unique.", {"items": "Each code can be used once."}
            )
        codes.add(code)
        out.append({"code": code, "question": question})
    return out


@router.get("/checklists")
def list_checklists(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    stage: str | None = None,
    agreement_type: str | None = None,
) -> list[dict]:
    principal.require_role(*READ_ROLES)
    stmt = select(QualityChecklist).where(QualityChecklist.entity == entity)
    if stage and stage != "all":
        stmt = stmt.where(QualityChecklist.stage == stage)
    if agreement_type and agreement_type != "all":
        stmt = stmt.where(QualityChecklist.agreement_type == agreement_type)
    return [
        _checklist_out(r)
        for r in db.execute(
            stmt.order_by(QualityChecklist.name, QualityChecklist.version.desc())
        ).scalars()
    ]


@router.post("/checklists", status_code=201)
def create_checklist(
    payload: ChecklistCreate, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    stage = payload.stage.strip()
    if stage not in STAGES:
        raise ValidationFailed(
            "Choose a stage.",
            {"stage": "Use completed, generated_document, ai_output or executed."},
        )
    items = _validate_items(payload.items)
    name = payload.name.strip()
    existing = list(
        db.execute(
            select(QualityChecklist).where(
                QualityChecklist.entity == entity, QualityChecklist.name == name
            )
        ).scalars()
    )
    version = max((r.version for r in existing), default=0) + 1
    row = QualityChecklist(
        entity=entity,
        name=name,
        version=version,
        agreement_type=payload.agreement_type.strip() if payload.agreement_type else None,
        stage=stage,
        items=items,
        active=payload.active,
        created_by_id=uuid.UUID(principal.user_id),
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="quality_checklist_created",
        object_type="quality_checklist",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"name": name, "version": version, "stage": stage},
    )
    return _checklist_out(row)


@router.put("/checklists/{checklist_id}")
def update_checklist(
    checklist_id: uuid.UUID,
    payload: ChecklistCreate,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    old = db.get(QualityChecklist, checklist_id)
    if old is None or old.entity != entity:
        raise NotFound("That checklist was not found.")
    stage = payload.stage.strip()
    if stage not in STAGES:
        raise ValidationFailed(
            "Choose a stage.",
            {"stage": "Use completed, generated_document, ai_output or executed."},
        )
    items = _validate_items(payload.items)
    name = payload.name.strip()
    existing = list(
        db.execute(
            select(QualityChecklist).where(
                QualityChecklist.entity == entity, QualityChecklist.name == name
            )
        ).scalars()
    )
    version = max((r.version for r in existing), default=old.version) + 1
    old.active = False
    row = QualityChecklist(
        entity=entity,
        name=name,
        version=version,
        agreement_type=payload.agreement_type.strip()
        if payload.agreement_type
        else old.agreement_type,
        stage=stage,
        items=items,
        active=payload.active,
        created_by_id=uuid.UUID(principal.user_id),
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="quality_checklist_updated",
        object_type="quality_checklist",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        before_state={"checklist_id": str(old.id), "version": old.version},
        after_state={"name": name, "version": version, "stage": stage},
    )
    return _checklist_out(row)


@router.delete("/checklists/{checklist_id}")
def deactivate_checklist(
    checklist_id: uuid.UUID, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    row = db.get(QualityChecklist, checklist_id)
    if row is None or row.entity != entity:
        raise NotFound("That checklist was not found.")
    row.active = False
    db.flush()
    audit.record(
        db,
        action="quality_checklist_updated",
        object_type="quality_checklist",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"active": False},
    )
    return _checklist_out(row)


@router.post("/samples/select")
def select_now(
    payload: SelectRequest, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict:
    principal.require_role(Role.HEAD_OF_LEGAL)
    result = quality_service.select_samples(db, entity, payload.period.strip())
    audit.record(
        db,
        action="quality_samples_selected",
        object_type="quality_sample",
        object_id=payload.period.strip(),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"counts": result["counts"], "population": result["population"]},
    )
    return result


@router.get("/samples")
def list_samples(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    period: str | None = None,
    selection: str | None = None,
    status: str | None = None,
) -> list[dict]:
    principal.require_role(*READ_ROLES)
    stmt = select(QualitySample).where(QualitySample.entity == entity)
    if period and period != "all":
        stmt = stmt.where(QualitySample.period == period)
    if selection and selection != "all":
        if selection not in {"high_risk", "random", "targeted", "auto_issue"}:
            raise ValidationFailed(
                "Choose a selection type.",
                {"selection": "Use high_risk, random, targeted or auto_issue."},
            )
        stmt = stmt.where(QualitySample.selection == selection)
    if status and status != "all":
        if status in ("reviewed", "done"):
            stmt = stmt.where(QualitySample.reviewed.is_(True))
        elif status in ("pending", "unreviewed", "open"):
            stmt = stmt.where(QualitySample.reviewed.is_(False))
        else:
            raise ValidationFailed("Choose a status.", {"status": "Use pending or reviewed."})
    return [
        _sample_out(r) for r in db.execute(stmt.order_by(QualitySample.created_at.desc())).scalars()
    ]


@router.post("/samples/{sample_id}/review")
def review_sample(
    sample_id: uuid.UUID,
    payload: ReviewRequest,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    sample = db.get(QualitySample, sample_id)
    if sample is None or sample.entity != entity:
        raise NotFound("That sample was not found.")
    findings = [f.model_dump() for f in payload.findings]
    quality_service.review_sample(
        db,
        principal,
        sample,
        checklist_id=payload.checklist_id,
        answers=payload.answers,
        outcome=payload.outcome.strip(),
        findings=findings,
        notes=payload.notes,
    )
    out = _sample_out(sample)
    out["findings"] = [
        _finding_out(r)
        for r in db.execute(
            select(QualityFinding).where(QualityFinding.sample_id == sample.id)
        ).scalars()
    ]
    return out


@router.get("/findings")
def list_findings(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict]:
    principal.require_role(*READ_ROLES)
    stmt = select(QualityFinding).where(QualityFinding.entity == entity)
    if status and status != "all":
        stmt = stmt.where(QualityFinding.status == status)
    if severity and severity != "all":
        stmt = stmt.where(QualityFinding.severity == severity)
    return [_finding_out(r) for r in db.execute(stmt.order_by(QualityFinding.due_date)).scalars()]


def _finding_in_entity(db, finding_id: uuid.UUID, entity: str) -> QualityFinding:
    row = db.get(QualityFinding, finding_id)
    if row is None or row.entity != entity:
        raise NotFound("That finding was not found.")
    return row


@router.post("/findings/{finding_id}/action-done")
def action_done(
    finding_id: uuid.UUID,
    payload: NoteRequest,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    row = _finding_in_entity(db, finding_id, entity)
    if str(row.owner_id) != principal.user_id:
        raise Forbidden("Only the finding owner can record this action.")
    note = payload.note.strip()
    if len(note) < 3:
        raise ValidationFailed("Write what was done.", {"note": "Write at least 3 characters."})
    if row.status not in ("open", "action_done"):
        raise Conflict("This finding is already closed or verified.")
    row.action_done_by_id = uuid.UUID(principal.user_id)
    row.action_done_at = datetime.now(UTC)
    summaries = note
    row.status = "closed" if row.severity == "minor" else "action_done"
    db.flush()
    audit.record(
        db,
        action="quality_finding_action_done",
        object_type="quality_finding",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"status": row.status, "note": summaries},
    )
    return _finding_out(row)


@router.post("/findings/{finding_id}/verify")
def verify_finding(
    finding_id: uuid.UUID,
    payload: ReasonRequest,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    row = _finding_in_entity(db, finding_id, entity)
    if str(row.owner_id) == principal.user_id:
        raise Forbidden("The finding owner cannot verify this finding.")
    if row.raised_by_id is not None and str(row.raised_by_id) == principal.user_id:
        raise Forbidden("The reviewer who raised this finding cannot verify it.")
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ValidationFailed("Give a reason.", {"reason": "Write at least 3 characters."})
    if row.severity == "minor" and row.status == "closed":
        raise Conflict("This finding is already closed.")
    if row.status != "action_done":
        raise Conflict("Record the corrective action before verification.")
    row.verified_by_id = uuid.UUID(principal.user_id)
    row.verified_at = datetime.now(UTC)
    row.status = "closed"
    db.flush()
    audit.record(
        db,
        action="quality_finding_verified",
        object_type="quality_finding",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={"status": row.status, "reason": reason},
    )
    return _finding_out(row)


@router.get("/report")
def quality_report(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    from_period: str | None = Query(default=None, alias="from"),
    to_period: str | None = Query(default=None, alias="to"),
) -> dict:
    principal.require_role(*READ_ROLES)
    stmt = select(QualitySample).where(QualitySample.entity == entity)
    if from_period:
        stmt = stmt.where(QualitySample.period >= from_period)
    if to_period:
        stmt = stmt.where(QualitySample.period <= to_period)
    samples = list(db.execute(stmt.order_by(QualitySample.period)).scalars())
    periods: dict[str, dict] = {}
    for sample in samples:
        bucket = periods.setdefault(
            sample.period,
            {
                "period": sample.period,
                "population": {},
                "sample_size": 0,
                "samples": 0,
                "findings_by_category": {},
                "findings_by_severity": {},
                "open": 0,
                "overdue": 0,
                "closed": 0,
                "findings_total": 0,
                "samples_by_selection": {},
                "samples_by_type": {},
            },
        )
        bucket["samples"] += 1
        bucket["sample_size"] += 1
        bucket["samples_by_selection"][sample.selection or "random"] = (
            bucket["samples_by_selection"].get(sample.selection or "random", 0) + 1
        )
        bucket["samples_by_type"][sample.object_type] = (
            bucket["samples_by_type"].get(sample.object_type, 0) + 1
        )
    sample_ids = [s.id for s in samples]
    findings_all = (
        list(
            db.execute(
                select(QualityFinding).where(QualityFinding.sample_id.in_(sample_ids))
            ).scalars()
        )
        if sample_ids
        else []
    )
    by_sample = {s.id: s for s in samples}
    today = date.today()
    for finding in findings_all:
        sample = by_sample.get(finding.sample_id)
        if not sample:
            continue
        bucket = periods[sample.period]
        bucket["findings_total"] += 1
        bucket["findings_by_category"][finding.category] = (
            bucket["findings_by_category"].get(finding.category, 0) + 1
        )
        bucket["findings_by_severity"][finding.severity] = (
            bucket["findings_by_severity"].get(finding.severity, 0) + 1
        )
        if finding.status in ("closed", "verified"):
            bucket["closed"] += 1
        elif finding.status == "open":
            bucket["open"] += 1
        if finding.due_date < today and finding.status in ("open", "action_done"):
            bucket["overdue"] += 1
    for period_name, bucket in periods.items():
        try:
            pops = quality_service.population_counts(db, entity, period_name)
            bucket["population"] = {
                "completed_matter": len(pops["completed_matter"]),
                "high_risk": len(pops["high_risk"]),
                "random_pool": len(pops["random_pool"]),
                "ai_output": len(pops["ai_output"]),
                "executed_contract": len(pops["executed_contract"]),
                "generated_document": len(pops["generated_document"]),
            }
        except Exception:
            bucket["population"] = {}
    totals = {
        "samples": sum(b["samples"] for b in periods.values()),
        "findings_total": sum(b["findings_total"] for b in periods.values()),
        "open": sum(b["open"] for b in periods.values()),
        "overdue": sum(b["overdue"] for b in periods.values()),
        "closed": sum(b["closed"] for b in periods.values()),
    }
    return {
        "entity": entity,
        "from": from_period,
        "to": to_period,
        "periods": list(periods.values()),
        "totals": totals,
        "limitations": (
            "Random sample of 10% of other completed matters, minimum 3 and maximum 20. "
            "AI outputs and executed contracts are sampled at 5%, minimum 2. "
            "High-risk records are all included. Results are indicative."
        ),
    }
