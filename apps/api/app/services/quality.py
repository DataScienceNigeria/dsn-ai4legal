"""Quality sampling selection and review, item 37."""

from __future__ import annotations

import random
import re
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import select

from app.core import audit
from app.core.errors import NotFound, ValidationFailed
from app.db.models.ai import AIInteraction
from app.db.models.contract import Contract
from app.db.models.document import Document, ReviewFinding
from app.db.models.intake import RequestType
from app.db.models.matter import Matter, MatterTransition
from app.db.models.organisation import User
from app.db.models.platform import QualitySample
from app.db.models.quality import QualityChecklist, QualityFinding
from app.domain.enums import MatterState, Role

COMPLETED_STATES = [
    MatterState.EXECUTED.value,
    MatterState.ACTIVE.value,
    MatterState.AMENDED.value,
]
DEFAULT_FINANCE_THRESHOLD = 5_000_000.0
PERIOD_RE = re.compile(r"^\d{4}-\d{2}$")


def _parse_period(period: str) -> tuple[int, int]:
    if not period or not PERIOD_RE.match(period.strip()):
        raise ValidationFailed(
            "Give the month as YYYY-MM.",
            {"period": "Use a month such as 2026-12."},
        )
    year, month = period.strip().split("-")
    y, m = int(year), int(month)
    if m < 1 or m > 12:
        raise ValidationFailed(
            "Give the month as YYYY-MM.", {"period": "That month does not exist."}
        )
    return y, m


def _in_period(value, year: int, month: int) -> bool:
    return value is not None and value.year == year and value.month == month


def _matter_completed_date(session, matter: Matter):
    row = session.execute(
        select(MatterTransition.occurred_at)
        .where(
            MatterTransition.matter_id == matter.id,
            MatterTransition.to_state == MatterState.EXECUTED.value,
        )
        .order_by(MatterTransition.occurred_at)
    ).first()
    if row:
        return row[0]
    return matter.updated_at or matter.created_at


def _dismissed_matter_ids(session, matter_ids) -> set:
    if not matter_ids:
        return set()
    rows = session.execute(
        select(ReviewFinding.matter_id).where(
            ReviewFinding.matter_id.in_(matter_ids),
            ReviewFinding.decision.in_(["rejected", "dismissed"]),
        )
    ).all()
    return {r[0] for r in rows}


def _finance_threshold(session, matter: Matter) -> float:
    if matter.request_type_id:
        req_type = session.get(RequestType, matter.request_type_id)
        if req_type and req_type.value_threshold is not None:
            return float(req_type.value_threshold)
    return DEFAULT_FINANCE_THRESHOLD


def population_counts(session, entity: str, period: str) -> dict:
    year, month = _parse_period(period)
    completed = []
    for matter in session.execute(
        select(Matter).where(
            Matter.entity == entity,
            Matter.record_class == "live",
            Matter.status.in_(COMPLETED_STATES),
        )
    ).scalars():
        if _in_period(_matter_completed_date(session, matter), year, month):
            completed.append(matter)

    dismissed = _dismissed_matter_ids(session, [m.id for m in completed])

    def is_high_risk(matter: Matter) -> bool:
        if matter.risk_tier == "tier_3":
            return True
        if matter.value_amount is not None and float(matter.value_amount) > _finance_threshold(
            session, matter
        ):
            return True
        return matter.id in dismissed

    high_risk = [m for m in completed if is_high_risk(m)]
    random_pool = [m for m in completed if m not in high_risk]

    ai_rows = []
    for row in session.execute(
        select(AIInteraction).where(AIInteraction.entity == entity)
    ).scalars():
        if not _in_period(row.created_at, year, month):
            continue
        if row.matter_id:
            matter = session.get(Matter, row.matter_id)
            if matter is not None and matter.record_class != "live":
                continue
        ai_rows.append(row)

    contracts = []
    for row in session.execute(
        select(Contract).where(Contract.entity == entity, Contract.record_class == "live")
    ).scalars():
        when = row.executed_at or row.updated_at or row.created_at
        if _in_period(when, year, month):
            contracts.append(row)

    documents = []
    for row in session.execute(select(Document).where(Document.entity == entity)).scalars():
        if getattr(row, "record_class", "live") != "live":
            continue
        when = row.generated_at or row.created_at
        if _in_period(when, year, month):
            documents.append(row)

    return {
        "completed_matter": completed,
        "high_risk": high_risk,
        "random_pool": random_pool,
        "ai_output": ai_rows,
        "executed_contract": contracts,
        "generated_document": documents,
    }


def _already_sampled(session, entity: str, period: str) -> set[tuple[str, str]]:
    rows = session.execute(
        select(QualitySample.object_type, QualitySample.object_reference).where(
            QualitySample.entity == entity, QualitySample.period == period
        )
    ).all()
    existing = {(r[0], r[1]) for r in rows}
    return existing


def _sample_count(population: int, rate: float, minimum: int, maximum: int | None) -> int:
    if population <= 0:
        return 0
    count = int(population * rate)
    if count < minimum:
        count = minimum
    if maximum is not None:
        count = min(count, maximum)
    return min(count, population)


def select_samples(session, entity: str, period: str, seed=None) -> dict:
    _parse_period(period)
    pops = population_counts(session, entity, period)
    seed_value = str(seed) if seed is not None else f"{entity}-{period}"
    rng = random.Random(seed_value)
    already = _already_sampled(session, entity, period)

    selected: dict[str, list[str]] = {
        "high_risk": [],
        "random": [],
        "ai_output": [],
        "executed_contract": [],
        "generated_document": [],
    }
    inserted = {k: 0 for k in selected}

    def add(object_type: str, reference: str, selection: str, reason: str, stratum: str) -> None:
        if (object_type, reference) in already:
            return
        session.add(
            QualitySample(
                entity=entity,
                period=period,
                object_type=object_type,
                object_reference=reference,
                reason=reason,
                selection=selection,
            )
        )
        already.add((object_type, reference))
        selected[stratum].append(reference)
        inserted[stratum] += 1

    for matter in sorted(pops["high_risk"], key=lambda m: str(m.id)):
        add(
            "matter",
            matter.number,
            "high_risk",
            f"High-risk completed matter {matter.number} selected for quality review.",
            "high_risk",
        )

    pool = sorted(pops["random_pool"], key=lambda m: str(m.id))
    pool_refs = [m.number for m in pool]
    rng.shuffle(pool_refs)
    random_n = _sample_count(len(pool), 0.10, 3, 20)
    for ref in pool_refs[:random_n]:
        add("matter", ref, "random", f"Random sample of completed matters for {period}.", "random")

    ai_refs = sorted(str(r.interaction_id) for r in pops["ai_output"])
    rng.shuffle(ai_refs)
    for ref in ai_refs[: _sample_count(len(ai_refs), 0.05, 2, None)]:
        add(
            "ai_interaction",
            ref,
            "random",
            f"Random sample of AI outputs for {period}.",
            "ai_output",
        )

    contract_refs = sorted(c.reference for c in pops["executed_contract"])
    rng.shuffle(contract_refs)
    for ref in contract_refs[: _sample_count(len(contract_refs), 0.05, 2, None)]:
        add(
            "contract",
            ref,
            "random",
            f"Random sample of executed contracts for {period}.",
            "executed_contract",
        )

    doc_refs = sorted(str(d.id) for d in pops["generated_document"])
    rng.shuffle(doc_refs)
    for ref in doc_refs[: _sample_count(len(doc_refs), 0.05, 2, None)]:
        add(
            "document",
            ref,
            "random",
            f"Random sample of generated documents for {period}.",
            "generated_document",
        )

    session.flush()
    population = {
        "completed_matter": len(pops["completed_matter"]),
        "high_risk": len(pops["high_risk"]),
        "random_pool": len(pops["random_pool"]),
        "random": len(pops["random_pool"]),
        "ai_output": len(pops["ai_output"]),
        "executed_contract": len(pops["executed_contract"]),
        "generated_document": len(pops["generated_document"]),
    }
    total_inserted = sum(inserted.values())
    return {
        "entity": entity,
        "period": period,
        "seed": seed_value,
        "population": population,
        "counts": {**inserted, "total": total_inserted},
        "selected": selected,
    }


def monthly_quality_sampling(session, entity: str, *, today: date | None = None) -> dict:
    """Worker job for Phase 3 to register: monthly on the 1st, previous month."""
    reference = today or date.today()
    month = reference.month - 1
    year = reference.year
    if month == 0:
        month = 12
        year -= 1
    return select_samples(session, entity, f"{year:04d}-{month:02d}")


def _legal_owner(session, owner_id, entity: str, field: str = "owner_id") -> User:
    user = session.get(User, owner_id) if owner_id else None
    if user is None:
        raise ValidationFailed(
            "Choose who owns this finding.", {field: "Choose a person in the register."}
        )
    legal = {Role.COUNSEL.value, Role.HEAD_OF_LEGAL.value}
    if not legal & set(user.roles or []):
        raise ValidationFailed(
            "The owner must be Legal.",
            {field: "Choose somebody who holds the counsel or head of legal role."},
        )
    if entity not in (user.entity_codes or []):
        raise ValidationFailed(
            "The owner must work for this entity.",
            {field: f"Choose a lawyer who works for {entity}."},
        )
    return user


def review_sample(
    session,
    principal,
    sample: QualitySample,
    *,
    checklist_id=None,
    answers=None,
    outcome=None,
    findings=None,
    notes=None,
) -> QualitySample:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    if outcome not in {"sound", "minor_issue", "material_issue"}:
        raise ValidationFailed(
            "Record the outcome.",
            {"outcome": "Choose sound, minor_issue or material_issue."},
        )
    answers = answers or {}
    findings = findings or []

    checklist = None
    if checklist_id:
        checklist = session.get(QualityChecklist, checklist_id)
        if checklist is None or checklist.entity != sample.entity:
            raise NotFound("That checklist was not found.")
        allowed = {item.get("code") for item in (checklist.items or [])}
        for code, value in answers.items():
            if code not in allowed:
                raise ValidationFailed(
                    "That answer is not on the checklist.",
                    {"answers": "Answer only the questions on the checklist."},
                )
            if value not in {"yes", "no", "na"}:
                raise ValidationFailed(
                    "Answers must be yes, no or not applicable.",
                    {"answers": "Use yes, no or na for each answer."},
                )
        sample.checklist_id = checklist.id

    today = date.today()
    created = []
    for finding in findings:
        data = finding if isinstance(finding, dict) else finding.model_dump()
        severity = data.get("severity")
        if severity not in {"minor", "material"}:
            raise ValidationFailed("Choose a severity.", {"severity": "Use minor or material."})
        description = (data.get("description") or "").strip()
        action = (data.get("action") or "").strip()
        category = (data.get("category") or "").strip()
        if not (2 <= len(category) <= 32):
            raise ValidationFailed(
                "Give a finding category.", {"category": "Write 2 to 32 characters."}
            )
        if not (10 <= len(description) <= 2000):
            raise ValidationFailed(
                "Describe the finding.", {"description": "Write between 10 and 2000 characters."}
            )
        if not (10 <= len(action) <= 2000):
            raise ValidationFailed(
                "Write the corrective action.", {"action": "Write between 10 and 2000 characters."}
            )
        due = data.get("due_date")
        if isinstance(due, str):
            try:
                due = date.fromisoformat(due)
            except ValueError:
                raise ValidationFailed(
                    "Give a valid due date.", {"due_date": "Use a date such as 2026-12-31."}
                ) from None
        if due is None or due < today:
            raise ValidationFailed(
                "The due date must not be in the past.",
                {"due_date": "Choose today or a future date."},
            )
        owner = _legal_owner(session, data.get("owner_id"), sample.entity)
        row = QualityFinding(
            sample_id=sample.id,
            entity=sample.entity,
            category=category,
            severity=severity,
            description=description,
            action=action,
            owner_id=owner.id,
            due_date=due,
            status="open",
        )
        session.add(row)
        created.append(row)

    sample.reviewed = True
    sample.reviewer_id = uuid.UUID(principal.user_id)
    sample.reviewed_at = datetime.now(UTC)
    sample.outcome = outcome
    sample.notes = notes
    sample.answers = dict(answers)
    session.flush()

    audit.record(
        session,
        action="quality_sample_reviewed",
        object_type="quality_sample",
        object_id=str(sample.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=sample.entity,
        after_state={
            "outcome": outcome,
            "checklist_id": str(checklist.id) if checklist else None,
            "findings": len(created),
        },
    )
    return sample


def sample_status(sample: QualitySample) -> str:
    return "reviewed" if sample.reviewed else "pending"
