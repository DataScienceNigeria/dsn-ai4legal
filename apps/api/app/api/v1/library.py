"""Template and clause library, M03."""

from __future__ import annotations

import difflib
import hashlib
import logging
import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import audit
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import (
    Conflict,
    Forbidden,
    NotFound,
    Refused,
    TemplateRejected,
    ValidationFailed,
)
from app.db.models.library import (
    Clause,
    ClauseVariant,
    ClauseVersion,
    Playbook,
    PlaybookVersion,
    Template,
    TemplateImport,
    TemplateVersion,
)
from app.db.models.organisation import User
from app.domain import library_mapping, template_fields
from app.domain.enums import Role, VersionStatus
from app.schemas.common import Ack
from app.schemas.matters import (
    ClauseCreate,
    ClauseOut,
    ClauseVariantOut,
    ClauseVersionOut,
    DraftAddition,
    ImportAcceptance,
    ImportCandidateAcceptance,
    OpenDraftOut,
    TemplateOut,
    TemplatePlaceholder,
    TemplateVersionOut,
    VersionDiff,
    VersionDiffLine,
    VersionProposal,
    WithdrawProposal,
)
from app.services import (
    docx_import,
    library_workbook,
    memory,
    placeholders,
    proposals,
    retirement,
    storage,
    template_check,
)
from app.services.generation import GeneratedBlock, GenerationResult, render_docx

router = APIRouter(tags=["library"])

logger = logging.getLogger(__name__)

TEMPLATE_NOT_FOUND = "That template was not found."
IMPORT_NOT_FOUND = "That import was not found."
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _current_of(versions) -> ClauseVersion | None:
    today = date.today()
    approved = [
        v
        for v in versions
        if v.status == VersionStatus.APPROVED.value
        and (v.effective_date is None or v.effective_date <= today)
    ]
    return max(approved, key=lambda v: (v.major, v.minor), default=None)


def _current_clause_version(clause: Clause) -> ClauseVersion | None:
    """The clause's own line of versions. A variant's versions are its own."""
    return _current_of(v for v in clause.versions if v.variant_id is None)


def _clause_out(clause: Clause, entity: str | None) -> ClauseOut:
    model = ClauseOut.model_validate(clause)
    own = [v for v in clause.versions if v.variant_id is None]
    current = _current_of(own)
    model.current = ClauseVersionOut.model_validate(current) if current else None
    model.versions = [ClauseVersionOut.model_validate(v) for v in own]
    model.variants = []
    for variant in clause.variants:
        if entity and entity not in variant.entities:
            continue
        out = ClauseVariantOut.model_validate(variant)
        chosen = _current_of(variant.versions)
        out.current = ClauseVersionOut.model_validate(chosen) if chosen else None
        out.versions = [ClauseVersionOut.model_validate(v) for v in variant.versions]
        model.variants.append(out)
    return model


def _current_template_version(template: Template) -> TemplateVersion | None:
    today = date.today()
    approved = [
        v
        for v in template.versions
        if v.status == VersionStatus.APPROVED.value
        and (v.effective_date is None or v.effective_date <= today)
    ]
    return max(approved, key=lambda v: (v.major, v.minor), default=None)



def _refuse_retired(item, label: str) -> None:
    if item is not None and item.retired_at is not None:
        raise Conflict(f"{label} is retired. Head of Legal or an admin can restore it from Admin.")

@router.get("/clauses")
def list_clauses(db: Db, principal: CurrentUser, entity: WorkingEntity) -> list[ClauseOut]:
    """A requester never sees the clause library (PRD section 5.2)."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    clauses = list(
        db.execute(
            select(Clause).where(Clause.retired_at.is_(None)).order_by(Clause.category)
        ).scalars()
    )
    return [
        _clause_out(clause, entity)
        for clause in clauses
        if entity in (clause.entity_applicability or [])
    ]


@router.get("/clauses/{category}")
def get_clause(category: str, db: Db, principal: CurrentUser, entity: WorkingEntity) -> ClauseOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    clause = db.execute(
        select(Clause).where(Clause.category == category.upper())
    ).scalar_one_or_none()
    if clause is None:
        raise NotFound("That clause category was not found.")
    return _clause_out(clause, entity)


@router.post("/clauses", response_model=ClauseOut, status_code=201)
def create_clause(payload: ClauseCreate, db: Db, principal: CurrentUser) -> Clause:
    """A category the library does not hold yet, with its first draft.

    Proposing a version needs a clause to propose it against, so without this
    the library could only ever be revised, never extended. The first version
    is a draft like any other and still has to be published by someone with
    the authority to do it.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    category = payload.category.strip().upper()
    existing = db.execute(select(Clause).where(Clause.category == category)).scalar_one_or_none()
    _refuse_retired(existing, f"{category}")
    if existing is not None:
        raise Conflict(
            f"{category} already exists as {existing.name}. Propose a version on it "
            "rather than creating it again."
        )

    clause = Clause(
        category=category,
        name=payload.name.strip(),
        owner_id=uuid.UUID(principal.user_id),
        entity_applicability=payload.entity_applicability,
        jurisdiction=payload.jurisdiction,
        required_for_types=payload.required_for_types,
    )
    db.add(clause)
    db.flush()

    version = ClauseVersion(
        clause_id=clause.id,
        reference=f"CLS-{category}-v1.0",
        major=1,
        minor=0,
        status=VersionStatus.DRAFT.value,
        house_position=payload.house_position,
        fallbacks=[f.model_dump() for f in payload.fallbacks],
        unacceptable_position=payload.unacceptable_position,
        effective_date=payload.effective_date,
        review_date=payload.review_date,
        provenance=payload.change_summary or "First version of a new clause.",
        change_summary=payload.change_summary or "First version of a new clause.",
        proposed_by_id=uuid.UUID(principal.user_id),
    )
    db.add(version)
    db.flush()

    audit.record(
        db,
        action="clause_created",
        object_type="clause",
        object_id=category,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"name": clause.name, "first_version": version.reference},
    )
    return clause


@router.post("/clauses/{category}/versions", response_model=ClauseVersionOut, status_code=201)
def propose_clause_version(
    category: str, payload: VersionProposal, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> ClauseVersion:
    """Proposals create a draft version rather than editing in place."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    clause = db.execute(
        select(Clause).where(Clause.category == category.upper())
    ).scalar_one_or_none()
    if clause is None:
        raise NotFound("That clause category was not found.")
    _refuse_retired(clause, clause.category)
    if clause.variants and not any(v.variant_id is None for v in clause.versions):
        raise Conflict(
            f"{clause.category} is held as variants, one per entity and agreement type. "
            "Propose the change on the variant it applies to."
        )

    item = _clause_item(clause)
    draft = proposals.open_draft(v for v in clause.versions if v.variant_id is None)
    replace_reason = proposals.gate(db, item, draft, payload, principal)

    current = _current_clause_version(clause)
    major, minor = library_workbook.next_number(
        [v for v in clause.versions if v.variant_id is None], current
    )

    version = ClauseVersion(
        clause_id=clause.id,
        reference=f"CLS-{clause.category}-v{major}.{minor}",
        major=major,
        minor=minor,
        status=VersionStatus.DRAFT.value,
        house_position=payload.house_position or (current.house_position if current else ""),
        fallbacks=[f.model_dump() for f in (payload.fallbacks or [])]
        or (current.fallbacks if current else []),
        unacceptable_position=payload.unacceptable_position
        or (current.unacceptable_position if current else None),
        effective_date=payload.effective_date,
        review_date=payload.review_date,
        supersedes_id=current.id if current else None,
        provenance=payload.change_summary,
        change_summary=payload.change_summary.strip(),
        proposed_by_id=uuid.UUID(principal.user_id),
    )
    db.add(version)
    db.flush()
    if replace_reason:
        proposals.close_as_replaced(db, item, draft, version, principal, entity, replace_reason)

    audit.record(
        db,
        action="clause_version_proposed",
        object_type="clause_version",
        object_id=version.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"summary": payload.change_summary},
    )
    return version


CHANGE_SUMMARY_MAX = 1000


def _checked_proposal(payload: VersionProposal) -> None:
    errors: dict[str, str] = {}
    if not payload.change_summary.strip():
        errors["change_summary"] = "Say what changes and why."
    elif len(payload.change_summary) > CHANGE_SUMMARY_MAX:
        errors["change_summary"] = f"Keep the summary to {CHANGE_SUMMARY_MAX} characters."
    for name, value, limit in (
        ("house_position", payload.house_position, 20000),
        ("standard_position", payload.standard_position, 4000),
        ("unacceptable_position", payload.unacceptable_position, 4000),
    ):
        if value is not None and len(value) > limit:
            errors[name] = f"This is {len(value)} characters; the limit is {limit}."
        elif value is not None and name == "house_position" and not value.strip():
            errors[name] = "The wording cannot be empty."
    for index, fallback in enumerate(payload.fallbacks or []):
        if not fallback.text.strip() or len(fallback.text) > 4000:
            errors[f"fallbacks.{index}"] = "Each fallback needs text of at most 4000 characters."
    if errors:
        raise ValidationFailed("The proposal has problems.", errors)


@router.post(
    "/clause-variants/{code}/versions", response_model=ClauseVersionOut, status_code=201
)
def propose_variant_version(
    code: str, payload: VersionProposal, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> ClauseVersion:
    """A change to one variant, as a draft that supersedes only that variant."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    _checked_proposal(payload)
    variant = db.execute(
        select(ClauseVariant).where(ClauseVariant.code == code.upper())
    ).scalar_one_or_none()
    if variant is None or entity not in variant.entities:
        raise NotFound("That clause variant was not found.")

    item = _variant_item(variant)
    draft = proposals.open_draft(variant.versions)
    replace_reason = proposals.gate(db, item, draft, payload, principal)

    current = _current_of(variant.versions)
    major, minor = library_workbook.next_number(variant.versions, current)
    version = ClauseVersion(
        clause_id=variant.clause_id,
        variant_id=variant.id,
        reference=f"{variant.code}-v{major}.{minor}",
        major=major,
        minor=minor,
        status=VersionStatus.DRAFT.value,
        house_position=payload.house_position or (current.house_position if current else ""),
        standard_position=payload.standard_position
        or (current.standard_position if current else None),
        fallbacks=[f.model_dump() for f in (payload.fallbacks or [])]
        or (current.fallbacks if current else []),
        unacceptable_position=payload.unacceptable_position
        or (current.unacceptable_position if current else None),
        effective_date=payload.effective_date,
        review_date=payload.review_date,
        supersedes_id=current.id if current else None,
        provenance=payload.change_summary.strip(),
        change_summary=payload.change_summary.strip(),
        proposed_by_id=uuid.UUID(principal.user_id),
    )
    if not version.house_position.strip():
        raise ValidationFailed(
            "The proposal has problems.", {"house_position": "The wording cannot be empty."}
        )
    db.add(version)
    db.flush()
    if replace_reason:
        proposals.close_as_replaced(db, item, draft, version, principal, entity, replace_reason)

    audit.record(
        db,
        action="clause_version_proposed",
        object_type="clause_version",
        object_id=version.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"variant": variant.code, "summary": payload.change_summary},
    )
    return version


@router.get("/clauses/{category}/diff")
def clause_diff(
    category: str,
    db: Db,
    principal: CurrentUser,
    from_reference: str = Query(alias="from"),
    to_reference: str = Query(alias="to"),
) -> VersionDiff:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    versions = {
        v.reference: v
        for v in db.execute(
            select(ClauseVersion).where(ClauseVersion.reference.in_([from_reference, to_reference]))
        ).scalars()
    }
    if from_reference not in versions or to_reference not in versions:
        raise NotFound("One of those versions was not found.")

    lines = []
    for line in difflib.unified_diff(
        versions[from_reference].house_position.split("\n"),
        versions[to_reference].house_position.split("\n"),
        lineterm="",
        n=2,
    ):
        if line.startswith("+++") or line.startswith("---"):
            continue
        kind = (
            "added"
            if line.startswith("+")
            else "removed"
            if line.startswith("-")
            else "context"
            if not line.startswith("@@")
            else "hunk"
        )
        lines.append(VersionDiffLine(kind=kind, text=line.lstrip("+-")))

    return VersionDiff(from_reference=from_reference, to_reference=to_reference, lines=lines)


@router.post("/versions/{reference}/publish")
def publish_version(reference: str, db: Db, principal: CurrentUser) -> Ack:
    """Publication is a controlled act.

    It requires the Head of Legal, a reviewed version, an owner, a review
    date and a source, and a fresh authentication, and it supersedes the
    previous version atomically.
    """
    principal.require_role(Role.HEAD_OF_LEGAL)
    principal.require_step_up("publish a library version")

    clause_version = db.execute(
        select(ClauseVersion).where(ClauseVersion.reference == reference)
    ).scalar_one_or_none()
    template_version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == reference)
    ).scalar_one_or_none()

    version = clause_version or template_version
    if version is None:
        raise NotFound("That version was not found.")
    owner = (
        db.get(Clause, clause_version.clause_id)
        if clause_version
        else db.get(Template, template_version.template_id)
    )
    _refuse_retired(owner, reference)
    if version.status == VersionStatus.UNDER_REVIEW.value:
        raise Conflict("This version is still under review.")
    if version.status == VersionStatus.DRAFT.value:
        raise Conflict("Submit this version for review first.")
    if version.status != VersionStatus.REVIEWED.value:
        raise Conflict(f"{reference} is {version.status} and cannot be published again.")

    errors: dict[str, str] = {}
    if owner is None or not owner.owner_id:
        errors["owner_id"] = "Name the owner of this clause or template before publishing."
    today = date.today()
    if version.review_date is None:
        errors["review_date"] = "Set the review date before publishing."
    elif not (today < version.review_date <= _months_later(today, 36)):
        errors["review_date"] = "The review date must be between tomorrow and three years ahead."
    if template_version is not None:
        if not template_version.source_key:
            errors["source"] = "Upload the Word source file before publishing."
    elif clause_version is not None and clause_version.variant_id is not None:
        variant = clause_version.variant
        if variant is None or not variant.source_url:
            errors["source"] = "Add the source link for this wording before publishing."
    elif clause_version is not None:
        if not (clause_version.provenance or "").strip():
            errors["source"] = "Record where this wording came from before publishing."
    if errors:
        raise ValidationFailed("This version cannot be published yet.", errors)

    flags: list[str] = []
    if template_version is not None:
        _require_clean_placeholders(template_version)
    model = ClauseVersion if clause_version else TemplateVersion
    _approve(db, model, version, uuid.UUID(principal.user_id))

    if clause_version is not None and clause_version.variant_id is not None:
        memory.index_variant_versions(db, [clause_version])
    elif clause_version is not None:
        clause = db.get(Clause, clause_version.clause_id)
        entities = (clause.entity_applicability if clause else None) or ["EAI"]
        for entity in entities:
            memory.index_clause_version(
                db,
                clause_version,
                category=clause.category if clause else "Clause",
                entity=entity,
            )

    audit.record(
        db,
        action="version_published",
        object_type="clause_version" if clause_version else "template_version",
        object_id=reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"status": VersionStatus.APPROVED.value, "flags": flags},
    )
    return Ack(
        message=f"{reference} published. The previous version is superseded and remains readable."
    )


class ReviewDecision(BaseModel):
    decision: str
    note: str | None = None


class ReasonIn(BaseModel):
    reason: str = ""


def _version_by_reference(db, reference: str):
    clause_version = db.execute(
        select(ClauseVersion).where(ClauseVersion.reference == reference)
    ).scalar_one_or_none()
    if clause_version is not None:
        return clause_version, "clause_version"
    template_version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == reference)
    ).scalar_one_or_none()
    if template_version is not None:
        return template_version, "template_version"
    if "-v" in reference:
        playbook_id, _, number = reference.rpartition("-v")
        try:
            playbook_uuid = uuid.UUID(playbook_id)
            version_number = int(number)
        except ValueError:
            return None, ""
        playbook_version = db.execute(
            select(PlaybookVersion).where(
                PlaybookVersion.playbook_id == playbook_uuid,
                PlaybookVersion.version == version_number,
            )
        ).scalar_one_or_none()
        if playbook_version is not None:
            return playbook_version, "playbook_version"
    return None, ""


def _submit(db, version, kind: str, principal) -> Ack:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    if version.status != VersionStatus.DRAFT.value:
        raise Conflict(
            f"Only a draft can be submitted for review. This version is {version.status}."
        )
    version.status = VersionStatus.UNDER_REVIEW.value
    version.submitted_by_id = uuid.UUID(principal.user_id)
    version.submitted_at = datetime.now(UTC)
    label = getattr(version, "reference", str(version.id))
    audit.record(
        db,
        action="version_submitted",
        object_type=kind,
        object_id=label,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"status": version.status},
    )
    return Ack(message=f"{label} submitted for review.")


def _prepared_by_head_of_legal(db, preparers: set) -> bool:
    for user_id in preparers - {None}:
        user = db.get(User, user_id)
        if user is not None and Role.HEAD_OF_LEGAL.value in (user.roles or []):
            return True
    return False


def _review(db, version, kind: str, payload: ReviewDecision, principal) -> Ack:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    label = getattr(version, "reference", str(version.id))
    if version.status != VersionStatus.UNDER_REVIEW.value:
        raise Conflict("Only a version under review can be reviewed.")
    me = uuid.UUID(principal.user_id)
    preparers = {
        getattr(version, "submitted_by_id", None),
        getattr(version, "proposed_by_id", None),
    }
    if me in preparers:
        raise Refused(
            "This version cannot be reviewed yet.",
            ["The person who prepared this version cannot review it."],
        )
    if not principal.is_head_of_legal and not _prepared_by_head_of_legal(db, preparers):
        raise Forbidden(
            "The Head of Legal approves templates, clauses and playbooks. A Legal Associate "
            "reviews only a version the Head of Legal prepared."
        )
    errors: dict[str, str] = {}
    note = (payload.note or "").strip()
    if payload.decision not in {"approve", "return"}:
        errors["decision"] = "Choose approve or return."
    if payload.decision == "return" and not (10 <= len(note) <= 2000):
        errors["note"] = "Give a note between 10 and 2000 characters when returning a version."
    if errors:
        raise ValidationFailed("This version cannot be reviewed yet.", errors)
    version.reviewed_by_id = me
    version.reviewed_at = datetime.now(UTC)
    version.review_note = note or None
    version.status = (
        VersionStatus.REVIEWED.value if payload.decision == "approve" else VersionStatus.DRAFT.value
    )
    audit.record(
        db,
        action="version_reviewed",
        object_type=kind,
        object_id=label,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"status": version.status, "decision": payload.decision},
    )
    outcome = "approved for publication" if payload.decision == "approve" else "returned"
    return Ack(message=f"{label} {outcome}.")


def _suspend(db, version, kind: str, payload: ReasonIn, principal) -> Ack:
    principal.require_role(Role.HEAD_OF_LEGAL)
    label = getattr(version, "reference", str(version.id))
    reason = (payload.reason or "").strip()
    if not (10 <= len(reason) <= 2000):
        raise ValidationFailed(
            "This version cannot be suspended yet.",
            {"reason": "Give a reason between 10 and 2000 characters."},
        )
    if version.status != VersionStatus.APPROVED.value:
        raise Conflict("Only a published version can be suspended.")
    version.status = VersionStatus.SUSPENDED.value
    version.suspended_by_id = uuid.UUID(principal.user_id)
    version.suspended_at = datetime.now(UTC)
    version.suspension_reason = reason
    audit.record(
        db,
        action="version_suspended",
        object_type=kind,
        object_id=label,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"status": version.status, "reason": reason},
    )
    return Ack(message=f"{label} suspended.")


def _reinstate(db, version, kind: str, payload: ReasonIn, principal) -> Ack:
    principal.require_role(Role.HEAD_OF_LEGAL)
    label = getattr(version, "reference", str(version.id))
    reason = (payload.reason or "").strip()
    if not (1 <= len(reason) <= 2000):
        raise ValidationFailed(
            "This version cannot be reinstated yet.",
            {"reason": "Give a reason."},
        )
    if version.status != VersionStatus.SUSPENDED.value:
        raise Conflict("Only a suspended version can be reinstated.")
    version.status = VersionStatus.APPROVED.value
    audit.record(
        db,
        action="version_reinstated",
        object_type=kind,
        object_id=label,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"status": version.status, "reason": reason},
    )
    return Ack(message=f"{label} reinstated.")


def _by_reference(db, reference: str):
    version, kind = _version_by_reference(db, reference)
    if version is None:
        raise NotFound("That version was not found.")
    return version, kind


@router.post("/versions/{reference}/submit")
def submit_version(reference: str, db: Db, principal: CurrentUser) -> Ack:
    version, kind = _by_reference(db, reference)
    return _submit(db, version, kind, principal)


@router.post("/versions/{reference}/review")
def review_version(reference: str, payload: ReviewDecision, db: Db, principal: CurrentUser) -> Ack:
    version, kind = _by_reference(db, reference)
    return _review(db, version, kind, payload, principal)


@router.post("/versions/{reference}/suspend")
def suspend_version(reference: str, payload: ReasonIn, db: Db, principal: CurrentUser) -> Ack:
    version, kind = _by_reference(db, reference)
    return _suspend(db, version, kind, payload, principal)


@router.post("/versions/{reference}/reinstate")
def reinstate_version(reference: str, payload: ReasonIn, db: Db, principal: CurrentUser) -> Ack:
    version, kind = _by_reference(db, reference)
    return _reinstate(db, version, kind, payload, principal)


def _playbook_version(db, playbook_id: uuid.UUID, version_number: int) -> PlaybookVersion:
    found = db.execute(
        select(PlaybookVersion).where(
            PlaybookVersion.playbook_id == playbook_id,
            PlaybookVersion.version == version_number,
        )
    ).scalar_one_or_none()
    if found is None:
        raise NotFound("That playbook version was not found.")
    return found


@router.post("/playbooks/{playbook_id}/versions/{version}/submit")
def submit_playbook_version(
    playbook_id: uuid.UUID, version: int, db: Db, principal: CurrentUser
) -> Ack:
    return _submit(db, _playbook_version(db, playbook_id, version), "playbook_version", principal)


@router.post("/playbooks/{playbook_id}/versions/{version}/review")
def review_playbook_version(
    playbook_id: uuid.UUID,
    version: int,
    payload: ReviewDecision,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    return _review(
        db, _playbook_version(db, playbook_id, version), "playbook_version", payload, principal
    )


@router.post("/playbooks/{playbook_id}/versions/{version}/suspend")
def suspend_playbook_version(
    playbook_id: uuid.UUID,
    version: int,
    payload: ReasonIn,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    found = _playbook_version(db, playbook_id, version)
    ack = _suspend(db, found, "playbook_version", payload, principal)
    playbook = db.get(Playbook, playbook_id)
    if playbook is not None and playbook.current_version_id == found.id:
        playbook.active = False
        playbook.status = VersionStatus.SUSPENDED.value
    return ack


@router.post("/playbooks/{playbook_id}/versions/{version}/reinstate")
def reinstate_playbook_version(
    playbook_id: uuid.UUID,
    version: int,
    payload: ReasonIn,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    found = _playbook_version(db, playbook_id, version)
    ack = _reinstate(db, found, "playbook_version", payload, principal)
    playbook = db.get(Playbook, playbook_id)
    if playbook is not None and playbook.current_version_id == found.id:
        playbook.active = True
        playbook.status = VersionStatus.APPROVED.value
    return ack


def _require_clean_placeholders(version: TemplateVersion) -> None:
    if not any("source" in item for item in version.variables or []):
        return
    source = None
    if version.source_key:
        try:
            source = storage.store.get(version.source_key)
        except storage.DocumentMissing:
            source = None
    problems = template_check.rehearse(version.body or [], version.variables or [], source)
    if problems:
        raise Refused(
            f"{version.reference} did not fill every placeholder in a trial run, so it "
            "has not been published.",
            problems,
        )


NO_WORD_SOURCE = (
    "This version has no Word file, so documents generated from it are rebuilt from "
    "saved text without the template's styles, numbering, tables, headers or footers. "
    "Upload the Word template to keep them."
)


def _flag_missing_word_source(version: TemplateVersion) -> list[str]:
    if version.source_key:
        return []
    report = dict(version.check_report or {})
    warnings = [w for w in report.get("warnings", []) if w.get("kind") != "no_word_source"]
    warnings.append(
        {
            "severity": "warning",
            "kind": "no_word_source",
            "message": NO_WORD_SOURCE,
            "location": version.reference,
            "excerpt": "",
            "name": None,
        }
    )
    report["warnings"] = warnings
    report.setdefault("errors", [])
    report.setdefault("placeholders", [])
    version.check_report = report
    return [NO_WORD_SOURCE]


def _require_sources(versions: list[ClauseVersion]) -> None:
    """Approved wording is published only once it cites where it came from."""
    unsourced = sorted({v.variant.code for v in versions if v.variant and not v.variant.source_url})
    if unsourced:
        raise Refused(
            "Wording with no source link cannot be published.",
            [
                f"{code} has no Source. Add the SharePoint link in the workbook and import "
                "it again."
                for code in unsourced
            ],
        )


def _approve(db, model, version, approver: uuid.UUID) -> None:
    """Approve one draft and supersede what it replaces, atomically."""
    today = date.today()
    if version.supersedes_id:
        previous = db.get(model, version.supersedes_id)
        if previous:
            previous.status = VersionStatus.SUPERSEDED.value
            # The old position stays in memory and is marked. A question about
            # a position we used to hold has a real answer, and the reference
            # the model cites has to keep resolving; what it must not do is
            # present it as current.
            memory.supersede(db, "clause", previous.reference, version.reference)

    version.status = VersionStatus.APPROVED.value
    version.published_by_id = approver
    version.published_at = datetime.now(UTC)
    version.approved_by_id = approver
    version.approval_date = today
    version.effective_date = version.effective_date or today
    if getattr(version, "variant_id", None) and version.review_date is None:
        version.review_date = _months_later(today, library_mapping.REVIEW_MONTHS)


_months_later = library_mapping.months_later


@router.post("/versions/{reference}/reject")
def reject_version(
    reference: str,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    payload: WithdrawProposal | None = None,
) -> Ack:
    """Withdraw an open proposal.

    The proposer may withdraw their own. Head of Legal may withdraw
    someone else's, with a reason the proposer is told.
    """
    principal.require_role(*proposals.PROPOSAL_ROLES)
    version, item = _proposal_by_reference(db, reference, entity)
    proposals.withdraw(db, item, version, principal, entity, payload.reason if payload else None)
    return Ack(message=f"{reference} withdrawn. The current version is unchanged.")


def _clause_item(clause: Clause) -> proposals.Item:
    return proposals.Item(
        kind="clause",
        code=clause.category,
        name=clause.name,
        page_key=clause.category,
    )


def _variant_item(variant: ClauseVariant) -> proposals.Item:
    return proposals.Item(
        kind="variant",
        code=variant.code,
        name=variant.title,
        page_key=variant.clause.category,
    )


def _template_item(template: Template) -> proposals.Item:
    return proposals.Item(
        kind="template",
        code=template.code,
        name=template.name,
        page_key=template.code,
    )


def _proposal_by_reference(db, reference: str, entity: str):
    clause_version = db.execute(
        select(ClauseVersion).where(ClauseVersion.reference == reference)
    ).scalar_one_or_none()
    if clause_version is not None:
        if clause_version.variant is not None:
            if entity not in clause_version.variant.entities:
                raise NotFound("That version was not found.")
            return clause_version, _variant_item(clause_version.variant)
        return clause_version, _clause_item(clause_version.clause)
    template_version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == reference)
    ).scalar_one_or_none()
    if template_version is None:
        raise NotFound("That version was not found.")
    return template_version, _template_item(template_version.template)


@router.get("/library/{kind}/{code}/open-draft", response_model=OpenDraftOut | None)
def get_open_draft(
    kind: str, code: str, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict | None:
    """The proposal already open on a clause, clause variant or template.

    Shown before a new proposal is written, so nobody starts one only to have
    it refused.
    """
    principal.require_role(*proposals.PROPOSAL_ROLES)
    if kind == "clause":
        clause = db.execute(
            select(Clause).where(Clause.category == code.upper())
        ).scalar_one_or_none()
        if clause is None:
            raise NotFound("That clause category was not found.")
        item = _clause_item(clause)
        draft = proposals.open_draft(v for v in clause.versions if v.variant_id is None)
    elif kind == "variant":
        variant = db.execute(
            select(ClauseVariant).where(ClauseVariant.code == code.upper())
        ).scalar_one_or_none()
        if variant is None or entity not in variant.entities:
            raise NotFound("That clause variant was not found.")
        item = _variant_item(variant)
        draft = proposals.open_draft(variant.versions)
    elif kind == "template":
        template = db.execute(
            select(Template).where(Template.code == code)
        ).scalar_one_or_none()
        if template is None:
            raise NotFound(TEMPLATE_NOT_FOUND)
        item = _template_item(template)
        draft = proposals.open_draft(template.versions)
    else:
        raise NotFound("Choose a clause, a clause variant or a template.")
    return proposals.describe(db, item, draft, principal) if draft else None


@router.put("/versions/{reference}/draft", response_model=ClauseVersionOut)
def add_to_clause_draft(
    reference: str,
    payload: DraftAddition,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> ClauseVersion:
    """Add a change to a clause proposal that is already open.

    Any member of the legal team may, rather than opening a competing
    proposal. The wording is replaced, the summary keeps every contributor's
    note under their name, and the proposer is told.
    """
    principal.require_role(*proposals.PROPOSAL_ROLES)
    version, item = _proposal_by_reference(db, reference, entity)
    if not isinstance(version, ClauseVersion):
        raise Conflict(
            "A template proposal is changed by uploading a revised Word file to it."
        )
    proposals.require_open(version)
    summary = proposals.checked_summary(payload.change_summary)
    _checked_proposal(
        VersionProposal(
            change_summary=summary,
            house_position=payload.house_position,
            standard_position=payload.standard_position,
            fallbacks=payload.fallbacks,
            unacceptable_position=payload.unacceptable_position,
        )
    )
    before = {
        "house_position": version.house_position,
        "fallbacks": version.fallbacks,
        "unacceptable_position": version.unacceptable_position,
    }
    if payload.house_position is not None:
        version.house_position = payload.house_position
    if payload.standard_position is not None:
        version.standard_position = payload.standard_position
    if payload.fallbacks is not None:
        version.fallbacks = [f.model_dump() for f in payload.fallbacks]
    if payload.unacceptable_position is not None:
        version.unacceptable_position = payload.unacceptable_position
    proposals.append_summary(version, principal, summary)
    db.flush()
    proposals.record_addition(
        db, item, version, principal, entity, summary, {"before": before}
    )
    return version


@router.get("/templates")
def list_templates(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    include_non_live: bool = Query(default=False),
    record_class: str | None = Query(default=None),
) -> list[TemplateOut]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    out = []
    classes = [c.strip() for c in record_class.split(",") if c.strip()] if record_class else []
    for template in db.execute(
        select(Template).where(Template.retired_at.is_(None)).order_by(Template.name)
    ).scalars():
        if classes:
            if template.record_class not in classes:
                continue
        elif not include_non_live and template.record_class != "live":
            continue
        if entity not in (template.entity_applicability or []):
            continue
        model = TemplateOut.model_validate(template)
        current = _current_template_version(template)
        model.current = _template_version_out(current) if current else None
        model.versions = [_template_version_out(v) for v in template.versions]
        out.append(model)
    return out


def _template_version_out(version) -> TemplateVersionOut:
    """The version, with the blanks its body actually contains.

    Derived rather than stored. A template imported from Word declares no
    variables, so the interface had nothing to ask for and generation refused
    on blanks nobody was given the chance to fill.
    """
    model = TemplateVersionOut.model_validate(version)
    model.placeholders = [
        TemplatePlaceholder(**found) for found in placeholders.in_body(version.body or [])
    ]
    return model


@router.get("/templates/fields")
def template_field_dictionary(principal: CurrentUser) -> list[dict]:
    """The field dictionary: every placeholder a template may use."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    return [field.as_dict() for field in template_fields.FIELDS.values()]


@router.get("/templates/{code}")
def get_template(code: str, db: Db, principal: CurrentUser) -> TemplateOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    template = db.execute(select(Template).where(Template.code == code)).scalar_one_or_none()
    if template is None:
        raise NotFound(TEMPLATE_NOT_FOUND)

    model = TemplateOut.model_validate(template)
    current = _current_template_version(template)
    model.current = _template_version_out(current) if current else None
    model.versions = [_template_version_out(v) for v in template.versions]
    return model


@router.post("/templates/import", status_code=201)
def import_agreement_template(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    file: Annotated[UploadFile | None, File()] = None,
    name: Annotated[str, Form()] = "",
    agreement_type: Annotated[str, Form()] = "",
    code: Annotated[str | None, Form()] = None,
    applies_to: Annotated[str | None, Form()] = None,
    jurisdiction: Annotated[str | None, Form()] = None,
    subtype: Annotated[str | None, Form()] = None,
    source_url: Annotated[str | None, Form()] = None,
    version_label: Annotated[str | None, Form(alias="version")] = None,
) -> dict:
    """Take a Word agreement and make it a template, as a draft.

    The document is kept as the document, so it can be read and edited as
    itself, and the same file is split into blocks so generation has something
    deterministic to assemble from. Both come out of one upload, because
    asking someone to supply the paper twice is asking them to let the two
    disagree.

    It lands as a draft. Publishing it is the existing, separately authorised
    step, so importing a file still cannot put anything into production.
    """
    principal.require_role(Role.HEAD_OF_LEGAL, Role.COUNSEL)
    entities, place, sub, source = _template_metadata(
        name,
        agreement_type,
        applies_to,
        jurisdiction,
        subtype,
        file is not None,
        source_url,
        version_label,
    )

    data = file.file.read()
    filename = file.filename or "template.docx"
    digest = storage.validate_upload(filename, DOCX_MEDIA_TYPE, data)

    clean, scan_detail = storage.scan_upload(data)
    if not clean:
        raise ValidationFailed(
            "This file was refused and has been quarantined.", {"file": scan_detail}
        )

    try:
        report = template_check.scan(data)
        candidates, provenance = docx_import.extract(data)
    except docx_import.NotADocx as exc:
        raise ValidationFailed(str(exc), {"file": str(exc)}) from exc
    if report.errors:
        count = len(report.errors)
        raise TemplateRejected(
            f"This file has {count} problem{'s' if count > 1 else ''} that would stop it "
            "generating correctly. Correct them in Word and upload it again.",
            [problem.as_dict() for problem in report.problems],
        )

    template_code = (code or _code_from(name)).strip().upper()
    template = db.execute(
        select(Template).where(Template.code == template_code)
    ).scalar_one_or_none()
    _refuse_retired(template, template_code)
    if template is not None:
        open_draft = next(
            (v for v in template.versions if v.status == VersionStatus.DRAFT.value), None
        )
        if open_draft is not None:
            proposals.refuse_while_open(db, _template_item(template), open_draft, principal)
    major, minor = _next_version(template, version_label)

    key = storage.upload_key(None, f"templates/{entity}", filename)
    storage.store.put(key, data, DOCX_MEDIA_TYPE)

    record = TemplateImport(
        filename=filename,
        entity=entity,
        agreement_type=agreement_type,
        storage_key=key,
        source_hash=digest,
        uploaded_by_id=uuid.UUID(principal.user_id),
        proposed_clauses=[candidate.as_dict() for candidate in candidates],
        provenance={
            **provenance,
            "filename": filename,
            "uploaded_by": principal.name,
            "source_url": source,
        },
    )
    db.add(record)

    if template is None:
        template = Template(
            code=template_code,
            name=name.strip(),
            agreement_type=agreement_type,
            subtype=sub,
            entity_applicability=entities,
            jurisdiction=place,
            owner_id=uuid.UUID(principal.user_id),
        )
        db.add(template)
        db.flush()
        previous = None
    else:
        previous = _current_template_version(template)

    # A new file never overwrites a version already in use. It becomes the
    # next draft, and the earlier versions keep their documents and history.
    version = TemplateVersion(
        template_id=template.id,
        reference=f"{template_code}-v{major}.{minor}",
        major=major,
        minor=minor,
        status=VersionStatus.DRAFT.value,
        body=[_block_from(candidate) for candidate in candidates],
        variables=template_fields.declarations(report.placeholders),
        clause_references=[],
        supersedes_id=previous.id if previous else None,
        change_summary=f"Imported from {filename}.",
        provenance=f"Imported from {filename}, {len(candidates)} blocks.",
        source_key=key,
        source_hash=digest,
        source_url=source,
        source_filename=filename,
        check_report=report.as_dict(),
        import_id=record.id,
        proposed_by_id=uuid.UUID(principal.user_id),
    )
    db.add(version)
    db.flush()

    audit.record(
        db,
        action="template_imported",
        object_type="template",
        object_id=template_code,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        after_state={
            "filename": filename,
            "source_url": source,
            "blocks": len(candidates),
            "placeholders": len(report.placeholders),
            "version": version.reference,
        },
    )
    return {
        "code": template.code,
        "name": template.name,
        "version": version.reference,
        "blocks": len(candidates),
        "placeholders": len(report.placeholders),
        "warnings": [problem.as_dict() for problem in report.warnings],
        "message": (
            f"{template.name} is a draft at {version.reference}. Read it, change it, and "
            "publish it when it is right. Nothing generates from a draft."
        ),
    }


def _next_version(template: Template | None, label: str | None) -> tuple[int, int]:
    taken = {(v.major, v.minor) for v in (template.versions if template else [])}
    if label and label.strip():
        major, minor = (int(part) for part in label.strip().split("."))
        if (major, minor) in taken or (taken and (major, minor) < max(taken)):
            raise ValidationFailed(
                f"Version {label.strip()} is not newer than the versions this template has.",
                {"version": "Give a version newer than the latest one, for example 1.1."},
            )
        return major, minor
    if not taken:
        return 1, 0
    major, minor = max(taken)
    return major, minor + 1


TEMPLATE_ENTITIES = {"DSN": ["DSN"], "EAI": ["EAI"], "BOTH": ["DSN", "EAI"]}
SHAREPOINT_LINK = re.compile(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.sharepoint\.com/\S*", re.I)
VERSION_LABEL = re.compile(r"\d{1,3}\.\d{1,3}")
JURISDICTION = re.compile(r"[A-Za-z][A-Za-z .,'()-]{1,63}")


def _template_metadata(
    name: str,
    agreement_type: str,
    applies_to: str | None,
    jurisdiction: str | None,
    subtype: str | None,
    has_file: bool,
    source_url: str | None = None,
    version_label: str | None = None,
) -> tuple[list[str], str, str, str]:
    """Check what the template is for before the file is read."""
    from app.domain import agreements

    errors: dict[str, str] = {}
    if not name.strip():
        errors["name"] = "Give the template a name."
    elif len(name.strip()) > 255:
        errors["name"] = "Keep the name to 255 characters."
    if not agreements.is_known(agreement_type.strip()):
        errors["agreement_type"] = "Choose an agreement type from the list."
    entities = TEMPLATE_ENTITIES.get((applies_to or "").strip().upper())
    if entities is None:
        errors["applies_to"] = "Choose DSN, EqualyzAI or both."
    place = " ".join((jurisdiction or "").split())
    if not place:
        errors["jurisdiction"] = "Name the jurisdiction, for example Nigeria."
    elif not JURISDICTION.fullmatch(place):
        errors["jurisdiction"] = "Use letters, spaces and basic punctuation, up to 64 characters."
    sub = " ".join((subtype or "").split())
    if len(sub) > 128:
        errors["subtype"] = "Keep the sub-type to 128 characters."
    source = (source_url or "").strip()
    if not source:
        errors["source_url"] = "Paste the SharePoint link to the Word file."
    elif len(source) > 2048:
        errors["source_url"] = "Keep the link to 2,048 characters."
    elif not SHAREPOINT_LINK.fullmatch(source):
        errors["source_url"] = (
            "Use the SharePoint link to the file, starting https:// and on sharepoint.com."
        )
    if version_label and version_label.strip() and not VERSION_LABEL.fullmatch(
        version_label.strip()
    ):
        errors["version"] = "Write the version as two numbers, for example 1.0."
    if not has_file:
        errors["file"] = "Choose the Word document."
    if errors:
        raise ValidationFailed("The template details have problems.", errors)
    return entities, place, sub, source


def _code_from(name: str) -> str:
    """A template code from its name, when the caller does not supply one."""
    words = [word for word in re.split(r"[^A-Za-z0-9]+", name) if word]
    stem = "-".join(word[:4].upper() for word in words[:3]) or "TPL"
    return f"TPL-{stem}"[:32]


def _block_from(candidate) -> dict:
    return {
        "key": (candidate.heading or candidate.number or "block").lower().replace(" ", "_")[:40],
        "number": candidate.number,
        "heading": candidate.heading,
        "text": candidate.text,
        "role": candidate.role,
    }


def _variables_in(candidates) -> list[dict]:
    """Merge variables the imported paper already declares as {{tokens}}."""
    found: dict[str, dict] = {}
    for candidate in candidates:
        for token in re.findall(r"\{\{\s*([a-z0-9_]+)\s*\}\}", candidate.text or "", re.I):
            key = token.lower()
            found.setdefault(
                key, {"name": key, "label": key.replace("_", " ").capitalize(), "mandatory": True}
            )
    return list(found.values())


@router.get("/templates/{code}/preview")
def preview_template(
    code: str, db: Db, principal: CurrentUser, version: str | None = None
) -> Response:
    """The template as the document it produces, in Word.

    A version is proposed against a template, so the template has to be
    readable before anyone can sensibly propose anything. Merge variables are
    left as their tokens rather than filled with sample values, because a
    preview that invents a counterparty is a different document from the one
    the template describes. Clause blocks are resolved to the text of the
    clause version the template pins, so what is read is what would issue.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    template = db.execute(select(Template).where(Template.code == code)).scalar_one_or_none()
    if template is None:
        raise NotFound(TEMPLATE_NOT_FOUND)

    if version:
        chosen = next((v for v in template.versions if v.reference == version), None)
        if chosen is None:
            raise NotFound(f"{version} is not a version of this template.")
    else:
        chosen = _current_template_version(template) or next(iter(template.versions), None)
    if chosen is None:
        raise NotFound("That template has no version to read yet.")

    source = "blocks"
    if chosen.source_key:
        # Imported paper is served as the paper. When the file has gone from
        # the store, the version is rebuilt from its saved text so it can still
        # be read, and the response says so: the reader shows a banner, and the
        # editor refuses to open it, because saving over a rebuilt copy would
        # replace the paper with an approximation of it.
        try:
            return Response(
                content=storage.store.get(chosen.source_key),
                media_type=DOCX_MEDIA_TYPE,
                headers={
                    "Content-Disposition": f'inline; filename="{template.code}.docx"',
                    "X-Template-Version": chosen.reference,
                    "X-Template-Source": "original",
                },
            )
        except storage.DocumentMissing:
            logger.error(
                "Storage incident: %s %s points at %s, which is not in the document store. "
                "Served a copy rebuilt from the saved text.",
                template.code,
                chosen.reference,
                chosen.source_key,
            )
            source = "rebuilt"

    return Response(
        content=_render_version(db, template, chosen),
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'inline; filename="{template.code}-{chosen.reference}.docx"',
            "X-Template-Version": chosen.reference,
            "X-Template-Source": source,
        },
    )


def _render_version(db, template: Template, version: TemplateVersion) -> bytes:
    """A version as Word, assembled from its saved blocks."""
    result = GenerationResult(
        blocks=[_preview_block(db, entry) for entry in (version.body or [])],
        values={},
        checks=[],
        content_hash="",
        template_reference=version.reference,
        clause_references=list(version.clause_references or []),
    )
    return render_docx(result, f"{template.name} ({version.reference})")


def _source_missing(version: TemplateVersion) -> bool:
    if not version.source_key:
        return False
    try:
        storage.store.get(version.source_key)
    except storage.DocumentMissing:
        return True
    return False


def _preview_block(db, entry: dict) -> GeneratedBlock:
    """One block of the preview, with a pinned clause resolved to its text."""
    reference = entry.get("clause")
    text = entry.get("text", "")
    provenance = "template_text"

    if reference:
        pinned = db.execute(
            select(ClauseVersion).where(ClauseVersion.reference == reference)
        ).scalar_one_or_none()
        if pinned is None:
            text = (
                f"[{reference} is pinned here but is not in the library. "
                "Generation would refuse rather than emit this.]"
            )
            provenance = "missing_clause"
        else:
            text = pinned.house_position
            provenance = "approved_clause"

    condition = entry.get("condition")
    if condition:
        text = f"[Included only when {condition}.] {text}"

    return GeneratedBlock(
        key=entry.get("key", ""),
        number=str(entry.get("number", "")),
        heading=entry.get("heading", ""),
        text=text,
        provenance=provenance,
        source_reference=reference,
    )


@router.put("/templates/{code}/source")
def save_template_source(
    code: str,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    file: Annotated[UploadFile, File()],
    change_summary: Annotated[str, Form()] = "",
) -> dict:
    """Add a change to the template's open draft by uploading a revised Word file.

    Only a draft. An approved version is what documents were generated from
    and what approvals were bound to, so editing one in place would change the
    past. The file is scanned and checked like an import, and refused with
    each problem when it would not generate. The draft's blocks and fields
    are rebuilt from the new file, and the proposer is told.
    """
    principal.require_role(*proposals.PROPOSAL_ROLES)
    summary = proposals.checked_summary(change_summary)
    template = db.execute(select(Template).where(Template.code == code)).scalar_one_or_none()
    if template is None:
        raise NotFound(TEMPLATE_NOT_FOUND)
    _refuse_retired(template, template.code)

    draft = proposals.open_draft(template.versions)
    if draft is None:
        raise Conflict(
            f"{template.name} has no open proposal to add to. Propose a change first, "
            "which opens one."
        )

    data = file.file.read()
    filename = file.filename or f"{code}.docx"
    digest = storage.validate_upload(filename, DOCX_MEDIA_TYPE, data)
    if digest == draft.source_hash:
        raise ValidationFailed(
            "This file is the same as the one already on the proposal.",
            {"file": "Choose the revised Word file."},
        )

    clean, scan_detail = storage.scan_upload(data)
    if not clean:
        raise ValidationFailed(
            "That file was refused and has not been saved.", {"file": scan_detail}
        )

    try:
        report = template_check.scan(data)
        candidates, _ = docx_import.extract(data)
    except docx_import.NotADocx as exc:
        raise ValidationFailed(str(exc), {"file": str(exc)}) from exc
    if report.errors:
        count = len(report.errors)
        raise TemplateRejected(
            f"This file has {count} problem{'s' if count > 1 else ''} that would stop it "
            "generating correctly, and has not been saved. Correct them in Word and upload "
            "it again.",
            [problem.as_dict() for problem in report.problems],
        )

    before = {"file": draft.source_key, "hash": draft.source_hash}
    draft.source_key = f"templates/{template.code}/{draft.reference}-{digest[:12]}.docx"
    draft.source_hash = digest
    draft.source_filename = filename
    draft.check_report = report.as_dict()
    draft.body = [_block_from(candidate) for candidate in candidates]
    draft.variables = template_fields.declarations(report.placeholders)
    storage.store.put(draft.source_key, data, DOCX_MEDIA_TYPE)
    proposals.append_summary(draft, principal, summary)
    db.flush()

    proposals.record_addition(
        db,
        _template_item(template),
        draft,
        principal,
        entity,
        summary,
        {"before": before, "file": filename, "hash": digest},
    )
    return {
        "revision": draft.reference,
        "saved": True,
        "saved_at": datetime.now(UTC).isoformat(),
        "message": f"Your change was added to {draft.reference}.",
    }


@router.post("/templates/{code}/source/rebuild")
def rebuild_template_source(code: str, db: Db, principal: CurrentUser) -> dict:
    """Replace a draft's missing file with one rebuilt from its saved text.

    Deliberate and recorded. The rebuilt file is an approximation of the
    paper, so it only ever replaces the original when somebody chooses to, and
    only when the original is actually gone.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    template = db.execute(select(Template).where(Template.code == code)).scalar_one_or_none()
    if template is None:
        raise NotFound(TEMPLATE_NOT_FOUND)
    _refuse_retired(template, template.code)

    draft = next(
        (v for v in template.versions if v.status == VersionStatus.DRAFT.value), None
    )
    if draft is None:
        raise Conflict("This template has no open draft to rebuild.")
    if not _source_missing(draft):
        raise Conflict(
            "The original file of this draft is in the document store, so there is "
            "nothing to rebuild."
        )

    data = _render_version(db, template, draft)
    digest = hashlib.sha256(data).hexdigest()
    missing_key = draft.source_key
    draft.source_key = f"templates/{template.code}/{draft.reference}-rebuilt-{digest[:12]}.docx"
    draft.source_hash = digest
    storage.store.put(draft.source_key, data, DOCX_MEDIA_TYPE)

    audit.record(
        db,
        action="template_source_rebuilt",
        object_type="template",
        object_id=template.code,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state={"version": draft.reference, "missing_file": missing_key},
        after_state={"version": draft.reference, "file": draft.source_key, "hash": digest},
        detail="The original file was missing. Replaced with a copy rebuilt from the saved text.",
    )
    return {"revision": draft.reference, "rebuilt": True}


@router.post("/templates/{code}/versions", response_model=TemplateVersionOut, status_code=201)
def propose_template_version(
    code: str, payload: VersionProposal, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> TemplateVersion:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    template = db.execute(select(Template).where(Template.code == code)).scalar_one_or_none()
    if template is None:
        raise NotFound(TEMPLATE_NOT_FOUND)

    _refuse_retired(template, template.code)
    item = _template_item(template)
    draft = proposals.open_draft(template.versions)
    replace_reason = proposals.gate(db, item, draft, payload, principal)

    current = _current_template_version(template)
    major, minor = library_workbook.next_number(template.versions, current)

    version = TemplateVersion(
        template_id=template.id,
        reference=f"{template.code}-v{major}.{minor}",
        major=major,
        minor=minor,
        status=VersionStatus.DRAFT.value,
        body=payload.body if payload.body is not None else (current.body if current else []),
        variables=[v.model_dump() for v in (payload.variables or [])]
        or (current.variables if current else []),
        clause_references=current.clause_references if current else [],
        effective_date=payload.effective_date,
        review_date=payload.review_date,
        supersedes_id=current.id if current else None,
        change_summary=payload.change_summary,
        # The draft starts as a copy of the document in force, so editing a
        # proposal begins from what is actually in use rather than from blank.
        source_key=current.source_key if current else None,
        source_hash=current.source_hash if current else None,
        import_id=current.import_id if current else None,
        proposed_by_id=uuid.UUID(principal.user_id),
    )
    db.add(version)
    db.flush()
    if replace_reason:
        proposals.close_as_replaced(db, item, draft, version, principal, entity, replace_reason)
    audit.record(
        db,
        action="template_version_proposed",
        object_type="template_version",
        object_id=version.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"summary": payload.change_summary},
    )
    return version


@router.get("/library/review-due")
def review_due(db: Db, principal: CurrentUser, within_days: int = 30) -> list[dict]:
    """Owners are notified 30 days before a review date, and overdue reviews
    appear on the dashboard (LOP-M03-US-05)."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    from datetime import timedelta

    horizon = date.today() + timedelta(days=within_days)
    due: list[dict] = []

    for version in db.execute(
        select(ClauseVersion).where(
            ClauseVersion.status == VersionStatus.APPROVED.value,
            ClauseVersion.review_date.is_not(None),
            ClauseVersion.review_date <= horizon,
        )
    ).scalars():
        due.append(
            {
                "reference": version.reference,
                "kind": "clause",
                "review_date": version.review_date,
                "overdue": version.review_date < date.today(),
            }
        )

    for version in db.execute(
        select(TemplateVersion).where(
            TemplateVersion.status == VersionStatus.APPROVED.value,
            TemplateVersion.review_date.is_not(None),
            TemplateVersion.review_date <= horizon,
        )
    ).scalars():
        due.append(
            {
                "reference": version.reference,
                "kind": "template",
                "review_date": version.review_date,
                "overdue": version.review_date < date.today(),
            }
        )

    return sorted(due, key=lambda row: row["review_date"])


def playbook_version_out(version: PlaybookVersion) -> dict:
    return {
        "id": str(version.id),
        "version": version.version,
        "reference": version.reference,
        "status": version.status,
        "owner_id": str(version.owner_id) if version.owner_id else None,
        "source": version.source,
        "review_date": str(version.review_date) if version.review_date else None,
        "submitted_by_id": str(version.submitted_by_id) if version.submitted_by_id else None,
        "submitted_at": version.submitted_at.isoformat() if version.submitted_at else None,
        "reviewed_by_id": str(version.reviewed_by_id) if version.reviewed_by_id else None,
        "reviewed_at": version.reviewed_at.isoformat() if version.reviewed_at else None,
        "review_note": version.review_note,
        "published_by_id": str(version.published_by_id) if version.published_by_id else None,
        "published_at": version.published_at.isoformat() if version.published_at else None,
        "snapshot": version.snapshot,
    }


def playbook_out(playbook: Playbook, db=None) -> dict:
    out = {
        "id": str(playbook.id),
        "agreement_type": playbook.agreement_type,
        "entity": playbook.entity,
        "subtype": playbook.subtype,
        "name": playbook.name,
        "version": playbook.version,
        "active": playbook.active,
        "required_clauses": playbook.required_clauses,
        "owner_id": str(playbook.owner_id) if playbook.owner_id else None,
        "source": playbook.source,
        "review_date": str(playbook.review_date) if playbook.review_date else None,
        "status": playbook.status,
        "current_version_id": (
            str(playbook.current_version_id) if playbook.current_version_id else None
        ),
    }
    if db is not None:
        out["drafts"] = len(_playbook_drafts(db, playbook))
        versions = list(
            db.execute(
                select(PlaybookVersion)
                .where(PlaybookVersion.playbook_id == playbook.id)
                .order_by(PlaybookVersion.version)
            ).scalars()
        )
        out["versions"] = [playbook_version_out(v) for v in versions]
        current = next((v for v in versions if v.id == playbook.current_version_id), None)
        out["current_version"] = playbook_version_out(current) if current else None
    return out


def _playbook_variants(db, playbook: Playbook) -> list[ClauseVariant]:
    codes = [r.get("variant") for r in playbook.required_clauses or [] if r.get("variant")]
    if not codes:
        return []
    return list(db.execute(select(ClauseVariant).where(ClauseVariant.code.in_(codes))).scalars())


def _playbook_drafts(db, playbook: Playbook) -> list[ClauseVersion]:
    return [
        version
        for variant in _playbook_variants(db, playbook)
        for version in variant.versions
        if version.status == VersionStatus.DRAFT.value
    ]


def playbooks_for(db, agreement_type: str | None, entity: str) -> list[Playbook]:
    """The playbooks that can apply to an agreement type in an entity."""
    return list(
        db.execute(
            select(Playbook)
            .where(
                Playbook.agreement_type == agreement_type,
                Playbook.retired_at.is_(None),
                (Playbook.entity == entity) | Playbook.entity.is_(None),
            )
            .order_by(Playbook.subtype)
        ).scalars()
    )


@router.get("/playbooks")
def list_playbooks(db: Db, principal: CurrentUser, entity: WorkingEntity) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    return [
        playbook_out(playbook, db)
        for playbook in db.execute(
            select(Playbook)
            .where(
                (Playbook.entity == entity) | Playbook.entity.is_(None),
                Playbook.retired_at.is_(None),
            )
            .order_by(Playbook.agreement_type, Playbook.subtype)
        ).scalars()
    ]


@router.get("/playbooks/{agreement_type}")
def get_playbook(
    agreement_type: str, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict:
    """Every playbook for the type in this entity, one per sub-type."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    found = playbooks_for(db, agreement_type, entity)
    if not found:
        raise NotFound("No playbook is published for that agreement type.")
    return {
        "agreement_type": agreement_type,
        "playbooks": [playbook_out(playbook, db) for playbook in found],
    }


@router.post("/playbooks/{playbook_id}/publish")
def publish_playbook(playbook_id: uuid.UUID, db: Db, principal: CurrentUser) -> Ack:
    """Publish the reviewed current version and the clause versions it relies on."""
    principal.require_role(Role.HEAD_OF_LEGAL)
    principal.require_step_up("publish a playbook")

    playbook = db.get(Playbook, playbook_id, with_for_update=True)
    if playbook is None:
        raise NotFound("That playbook was not found.")
    _refuse_retired(playbook, playbook.name)

    current = (
        db.get(PlaybookVersion, playbook.current_version_id)
        if playbook.current_version_id
        else None
    )
    if current is None:
        raise Conflict("Submit this version for review first.")
    if current.status == VersionStatus.UNDER_REVIEW.value:
        raise Conflict("This version is still under review.")
    if current.status == VersionStatus.DRAFT.value:
        raise Conflict("Submit this version for review first.")
    if current.status != VersionStatus.REVIEWED.value:
        raise Conflict(f"This playbook version is {current.status} and cannot be published again.")

    errors: dict[str, str] = {}
    if not (current.owner_id or playbook.owner_id):
        errors["owner_id"] = "Name the owner of this playbook before publishing."
    today = date.today()
    review_date = current.review_date or playbook.review_date
    if review_date is None:
        errors["review_date"] = "Set the review date before publishing."
    elif not (today < review_date <= _months_later(today, 36)):
        errors["review_date"] = "The review date must be between tomorrow and three years ahead."
    if not ((current.source or "").strip() or (playbook.source or "").strip()):
        errors["source"] = "Record where this playbook came from before publishing."
    if errors:
        raise ValidationFailed("This playbook cannot be published yet.", errors)

    variants = _playbook_variants(db, playbook)
    codes = {r.get("variant") for r in playbook.required_clauses or [] if r.get("variant")}
    if not playbook.required_clauses:
        raise Refused(
            "This playbook cannot be published.",
            [
                f"{playbook.name} has no approved clauses yet. Its wording is still reference "
                "wording; mark the chosen versions as approved template wording and import "
                "the workbook again."
            ],
        )
    unreviewed = sorted(
        version.reference
        for variant in variants
        for version in variant.versions
        if version.status in (VersionStatus.DRAFT.value, VersionStatus.UNDER_REVIEW.value)
    )
    if unreviewed:
        raise Refused(
            "This playbook cannot be published until its clause versions are reviewed.",
            [f"{reference} has not been reviewed." for reference in unreviewed],
        )
    missing = sorted(codes - {v.code for v in variants})
    unusable = sorted(
        v.code
        for v in variants
        if not any(
            x.status in (VersionStatus.REVIEWED.value, VersionStatus.APPROVED.value)
            for x in v.versions
        )
    )
    if missing or unusable:
        raise Refused(
            "This playbook cannot be published.",
            [f"{code} has no version to publish." for code in [*missing, *unusable]],
        )

    drafts = [
        version
        for variant in variants
        for version in variant.versions
        if version.status == VersionStatus.REVIEWED.value
    ]
    _require_sources(drafts)
    approver = uuid.UUID(principal.user_id)
    for version in drafts:
        _approve(db, ClauseVersion, version, approver)
        audit.record(
            db,
            action="version_published",
            object_type="clause_version",
            object_id=version.reference,
            actor_id=principal.user_id,
            actor_label=principal.name,
            after_state={"status": VersionStatus.APPROVED.value, "playbook": playbook.name},
        )
    db.flush()
    memory.index_variant_versions(db, drafts)

    was_active = playbook.active
    current.status = VersionStatus.APPROVED.value
    current.published_by_id = approver
    current.published_at = datetime.now(UTC)
    playbook.status = VersionStatus.APPROVED.value
    playbook.active = True
    audit.record(
        db,
        action="playbook_published",
        object_type="playbook",
        object_id=str(playbook.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=playbook.entity,
        before_state={"active": was_active},
        after_state={
            "active": True,
            "version": current.version,
            "versions_published": [v.reference for v in drafts],
        },
    )
    db.commit()
    return Ack(
        message=(
            f"{playbook.name} is in use. {len(drafts)} clause versions were published with it."
        )
    )


@router.get("/template-imports/{import_id}")
def get_import(import_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    """One import with its candidate clauses, so each can be decided on."""
    principal.require_role(Role.HEAD_OF_LEGAL, Role.COUNSEL)
    record = db.get(TemplateImport, import_id)
    if record is None:
        raise NotFound(IMPORT_NOT_FOUND)
    return {
        "id": str(record.id),
        "filename": record.filename,
        "agreement_type": record.agreement_type,
        "status": record.status,
        "source_hash": record.source_hash,
        "accepted_count": record.accepted_count,
        "created_at": record.created_at,
        "candidates": record.proposed_clauses or [],
    }


def _clause_for_category(
    db, principal, record: TemplateImport, candidate: dict, category: str
) -> Clause:
    clause = db.execute(select(Clause).where(Clause.category == category)).scalar_one_or_none()
    if clause is not None:
        return clause

    clause = Clause(
        category=category,
        name=candidate.get("heading") or category,
        owner_id=uuid.UUID(principal.user_id),
        entity_applicability=[record.entity],
    )
    db.add(clause)
    db.flush()
    return clause


def _draft_from_candidate(
    db,
    principal,
    record: TemplateImport,
    candidate: dict,
    accepted: ImportCandidateAcceptance,
) -> ClauseVersion:
    """Create the draft version a single accepted candidate becomes.

    The provenance line names the file, the paragraph range and the source hash,
    so the imported text can always be traced back to the document it came from.
    """
    category = accepted.category or candidate.get("proposed_category")
    if not category:
        raise ValidationFailed(
            "A candidate needs a clause category before it can be accepted.",
            {"category": f"Candidate {accepted.index} has no category."},
        )

    clause = _clause_for_category(db, principal, record, candidate, category)
    major = max((v.major for v in clause.versions), default=0) + 1
    version = ClauseVersion(
        clause_id=clause.id,
        reference=f"CLS-{category}-v{major}.0",
        major=major,
        minor=0,
        status=VersionStatus.DRAFT.value,
        house_position=accepted.text or candidate.get("text", ""),
        provenance=(
            f"Imported from {record.filename}, paragraphs "
            f"{candidate.get('first_paragraph')} to {candidate.get('last_paragraph')}, "
            f"source hash {record.source_hash[:12]}."
        ),
    )
    db.add(version)
    candidate["decision"] = "accepted"
    candidate["created_version"] = version.reference
    return version


@router.post("/template-imports/{import_id}/accept")
def accept_import_candidates(
    import_id: uuid.UUID,
    payload: ImportAcceptance,
    db: Db,
    principal: CurrentUser,
) -> dict:
    """Turn accepted candidates into draft clause versions, never approved ones."""
    principal.require_role(Role.HEAD_OF_LEGAL)

    record = db.get(TemplateImport, import_id)
    if record is None:
        raise NotFound(IMPORT_NOT_FOUND)

    candidates = list(record.proposed_clauses or [])
    created: list[str] = []

    for accepted in payload.accepted:
        if accepted.index >= len(candidates):
            raise ValidationFailed(
                "That candidate is not in this import.",
                {"index": f"The import holds {len(candidates)} candidates."},
            )
        version = _draft_from_candidate(db, principal, record, candidates[accepted.index], accepted)
        created.append(version.reference)

    rejected = set(payload.rejected)
    for index, candidate in enumerate(candidates):
        if candidate.get("decision") == "pending" and index in rejected:
            candidate["decision"] = "rejected"

    record.proposed_clauses = candidates
    record.accepted_count = sum(1 for c in candidates if c.get("decision") == "accepted")
    record.decided_by_id = uuid.UUID(principal.user_id)
    if all(c.get("decision") != "pending" for c in candidates):
        record.status = "decided"

    audit.record(
        db,
        action="template_import_decided",
        object_type="template_import",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"created": created, "rejected": payload.rejected},
    )

    return {
        "created_versions": created,
        "message": (
            f"{len(created)} draft versions were created. Each is a draft until it is "
            "published, so nothing imported is house position yet."
        ),
    }


class RetireIn(BaseModel):
    reason: str = Field(default="", max_length=4000)


@router.post("/library/{kind}/{item_id}/retire")
def retire_item(
    kind: str, item_id: uuid.UUID, payload: RetireIn, db: Db, principal: CurrentUser
) -> Ack:
    """Delete in the library. The item is retired, never erased."""
    principal.require_role(Role.HEAD_OF_LEGAL)
    return Ack(message=retirement.retire(db, kind, item_id, payload.reason, principal))


@router.post("/library/{kind}/{item_id}/restore")
def restore_item(kind: str, item_id: uuid.UUID, db: Db, principal: CurrentUser) -> Ack:
    principal.require_role(Role.HEAD_OF_LEGAL)
    return Ack(message=retirement.restore(db, kind, item_id, principal))


@router.get("/library/retired")
def list_retired(db: Db, principal: CurrentUser) -> list[dict]:
    """The admin panel's record of everything retired from the library."""
    principal.require_role(Role.HEAD_OF_LEGAL)
    return retirement.retired_items(db)
