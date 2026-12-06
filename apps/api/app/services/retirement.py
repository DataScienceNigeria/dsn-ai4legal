"""Retiring and restoring clauses, templates and playbooks.

Retiring takes an item out of the library, search and drafting. Nothing is
erased: agreements name the versions they were built from, so the rows stay,
the audit trail records who retired what and why, and Head of Legal or an
admin can restore it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.library import Clause, Playbook, Template, TemplateVersion
from app.db.models.organisation import User
from app.db.models.platform import MemoryChunk
from app.domain.enums import VersionStatus
from app.services import memory

KINDS: dict[str, type] = {"clause": Clause, "template": Template, "playbook": Playbook}

REASON_MIN = 3
REASON_MAX = 500


def _label(kind: str, item) -> str:
    if kind == "clause":
        return f"{item.category}, {item.name}"
    if kind == "template":
        return f"{item.code}, {item.name}"
    return item.name


def _model(kind: str) -> type:
    model = KINDS.get(kind)
    if model is None:
        raise NotFound("Only a clause, template or playbook can be retired.")
    return model


def clean_reason(reason: str | None) -> str:
    text = " ".join((reason or "").split())
    if len(text) < REASON_MIN:
        raise ValidationFailed(
            "The retirement has problems.",
            {"reason": f"Say why it is being retired, at least {REASON_MIN} characters."},
        )
    if len(text) > REASON_MAX:
        raise ValidationFailed(
            "The retirement has problems.",
            {"reason": f"Keep the reason to {REASON_MAX} characters or fewer."},
        )
    return text


def _templates_using(db: Session, clause: Clause) -> list[str]:
    references = {version.reference for version in clause.versions}
    if not references:
        return []
    codes = set()
    for version in db.execute(
        select(TemplateVersion).where(TemplateVersion.status == VersionStatus.APPROVED.value)
    ).scalars():
        if references & set(version.clause_references or []):
            template = db.get(Template, version.template_id)
            if template is not None and template.retired_at is None:
                codes.add(template.code)
    return sorted(codes)


def _unindex_clause(db: Session, clause: Clause) -> None:
    references = [version.reference for version in clause.versions]
    if references:
        db.execute(
            delete(MemoryChunk).where(
                MemoryChunk.source_type == "clause",
                MemoryChunk.source_reference.in_(references),
            )
        )


def _reindex_clause(db: Session, clause: Clause) -> None:
    approved = [v for v in clause.versions if v.status == VersionStatus.APPROVED.value]
    variant_versions = [v for v in approved if v.variant_id is not None]
    if variant_versions:
        memory.index_variant_versions(db, variant_versions)
    for version in approved:
        if version.variant_id is None:
            for entity in clause.entity_applicability or ["EAI"]:
                memory.index_clause_version(db, version, category=clause.category, entity=entity)


def retire(db: Session, kind: str, item_id: uuid.UUID, reason: str | None, principal) -> str:
    """Retire the item and say what that changes."""
    model = _model(kind)
    text = clean_reason(reason)
    item = db.get(model, item_id, with_for_update=True)
    if item is None:
        raise NotFound(f"That {kind} was not found.")
    label = _label(kind, item)
    if item.retired_at is not None:
        raise Conflict(f"{label} is already retired.")

    affected: list[str] = []
    if kind == "clause":
        affected = _templates_using(db, item)
        _unindex_clause(db, item)

    item.retired_at = datetime.now(UTC)
    item.retired_by_id = uuid.UUID(principal.user_id)
    item.retired_reason = text
    audit.record(
        db,
        action=f"{kind}_retired",
        object_type=kind,
        object_id=str(item.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"label": label, "reason": text, "templates_affected": affected},
    )
    db.flush()

    message = (
        f"{label} is retired. It is out of the library and drafting, "
        "and can be restored from Admin."
    )
    if affected:
        message += (
            f" These templates use it and will not generate until they are updated: "
            f"{', '.join(affected)}."
        )
    return message


def restore(db: Session, kind: str, item_id: uuid.UUID, principal) -> str:
    model = _model(kind)
    item = db.get(model, item_id, with_for_update=True)
    if item is None:
        raise NotFound(f"That {kind} was not found.")
    label = _label(kind, item)
    if item.retired_at is None:
        raise Conflict(f"{label} is not retired.")

    before = {"retired_at": item.retired_at.isoformat(), "reason": item.retired_reason}
    item.retired_at = None
    item.retired_by_id = None
    item.retired_reason = None
    if kind == "clause":
        _reindex_clause(db, item)
    audit.record(
        db,
        action=f"{kind}_restored",
        object_type=kind,
        object_id=str(item.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=before,
        after_state={"label": label},
    )
    db.flush()
    return f"{label} is restored to the library."


def retired_items(db: Session) -> list[dict]:
    rows: list[dict] = []
    for kind, model in KINDS.items():
        for item in db.execute(select(model).where(model.retired_at.is_not(None))).scalars():
            retired_by = db.get(User, item.retired_by_id) if item.retired_by_id else None
            rows.append(
                {
                    "kind": kind,
                    "id": str(item.id),
                    "label": _label(kind, item),
                    "retired_at": item.retired_at,
                    "retired_by": retired_by.name if retired_by else None,
                    "reason": item.retired_reason,
                }
            )
    rows.sort(key=lambda row: row["retired_at"], reverse=True)
    return rows

