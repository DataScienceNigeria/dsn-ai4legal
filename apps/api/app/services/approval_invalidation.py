"""Post-approval changes invalidate approval, blocker 21.

Approval binds to one exact document hash. When a new version replaces the one
approvers decided on, or a matter value the document was filled from changes,
the live approvals on that hash are invalidated with a reason naming the event,
the matter goes back to In review, and the approvers and the responsible lawyer
are told. The whole chain then restarts against the new hash.

The only exception is a non-material correction: every difference between the
two versions is punctuation, spacing or case. Head of Legal may then keep the
approvals with a recorded reason. The server recomputes the difference before
it carries anything, so a wording change can never be carried over.

The review agent writes a short summary of what changed for the approvers. It
is informational only. It never decides materiality and never carries approvals.
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.envelope import Source
from app.ai.gateway import CapabilityCall, invoke
from app.core import audit
from app.core.errors import CapabilityDisabled, Conflict, Refused
from app.db.models.contract import Approval
from app.db.models.document import Document
from app.db.models.matter import Matter, MatterTransition
from app.db.models.review_check import DocumentChange
from app.domain.enums import ApprovalDecision, DataClass, MatterState, Role
from app.domain.state_machine import assert_transition
from app.services import notifications
from app.services.approvals import invalidate_for_hash
from app.services.document_review import CAPABILITY, normalise

SUMMARY_PROMPT_VERSION = "change_summary@v1"
LIVE = (ApprovalDecision.PENDING.value, ApprovalDecision.APPROVED.value)
MAX_PARAGRAPHS = 200
MAX_TEXT = 4000
MAX_PROMPT_CHARS = 40_000
CARRY_EVENT = "Carried over to version {version} as a non-material correction."
TRIVIAL_MARKS = set(".,;:!?'\"`()[]{}-/‘’“”–—…")
NUMBER = re.compile(r"\d[\d.,]*\d|\d")


def _paragraphs(blocks: list[dict] | None) -> list[tuple[str, str]]:
    out = []
    for block in blocks or []:
        head = f"{block.get('number', '')} {block.get('heading', '')}".strip()
        if head:
            out.append((head, head))
        for line in re.split(r"\n\s*\n|\n", block.get("text") or ""):
            if line.strip():
                out.append((head, line.strip()))
    return out


def _trivial_key(text: str) -> str:
    """Equal keys mean the texts differ only in punctuation, spacing or case.

    The words come from the review normaliser. Numbers keep their separators
    and any symbol outside plain punctuation (currency, percent) is kept, so
    1,000 against 1.000 or $ against EUR sign is never treated as trivial.
    """
    symbols = sorted(
        c for c in text if not c.isalnum() and not c.isspace() and c not in TRIVIAL_MARKS
    )
    return f"{normalise(text)}|{' '.join(NUMBER.findall(text))}|{''.join(symbols)}"


def _entry(kind: str, position: int, before: tuple | None, after: tuple | None, trivial: bool):
    return {
        "kind": kind,
        "position": position,
        "where": (after or before)[0] or None,
        "before": before[1][:MAX_TEXT] if before else None,
        "after": after[1][:MAX_TEXT] if after else None,
        "trivial": trivial,
    }


def diff_paragraphs(old_blocks: list[dict] | None, new_blocks: list[dict] | None) -> list[dict]:
    old, new = _paragraphs(old_blocks), _paragraphs(new_blocks)
    matcher = SequenceMatcher(
        a=[_trivial_key(t) for _, t in old], b=[_trivial_key(t) for _, t in new], autojunk=False
    )
    out: list[dict] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                if old[i1 + k][1] != new[j1 + k][1]:
                    out.append(_entry("changed", j1 + k + 1, old[i1 + k], new[j1 + k], True))
            continue
        before, after = old[i1:i2], new[j1:j2]
        for k in range(max(len(before), len(after))):
            was = before[k] if k < len(before) else None
            now = after[k] if k < len(after) else None
            kind = "changed" if was and now else "added" if now else "removed"
            out.append(_entry(kind, (j1 + k + 1) if now else j1, was, now, False))
    return out


def live_approvals(db: Session, matter_id: uuid.UUID, document_hash: str) -> list[Approval]:
    return list(
        db.execute(
            select(Approval).where(
                Approval.matter_id == matter_id,
                Approval.document_hash == document_hash,
                Approval.decision.in_(LIVE),
            )
        ).scalars()
    )


def latest_document(db: Session, matter_id: uuid.UUID) -> Document | None:
    return db.execute(
        select(Document)
        .where(Document.matter_id == matter_id)
        .order_by(Document.version.desc())
        .limit(1)
    ).scalar_one_or_none()


def _ever_approved(db: Session, matter_id: uuid.UUID, document_hash: str) -> bool:
    rows = db.execute(
        select(Approval.decision, Approval.decision_before_invalidation).where(
            Approval.matter_id == matter_id, Approval.document_hash == document_hash
        )
    ).all()
    approved = ApprovalDecision.APPROVED.value
    return any(approved in (decision, before) for decision, before in rows)


def _baseline(db: Session, matter_id: uuid.UUID, before_version: int) -> Document | None:
    earlier = db.execute(
        select(Document)
        .where(Document.matter_id == matter_id, Document.version < before_version)
        .order_by(Document.version.desc())
    ).scalars()
    for document in earlier:
        if _ever_approved(db, matter_id, document.content_hash):
            return document
    return None


def _transition(db, matter: Matter, target: MatterState, reason: str, actor_id, count: int):
    current = MatterState(matter.status)
    assert_transition(current, target, None, reason)
    matter.status = target.value
    db.add(
        MatterTransition(
            matter_id=matter.id,
            from_state=current.value,
            to_state=target.value,
            reason=reason,
            actor_id=actor_id,
            occurred_at=datetime.now(UTC),
            invalidated_approvals=count,
            clock_running=True,
        )
    )


def return_to_review(db: Session, matter: Matter, principal, reason: str, count: int) -> None:
    """Back to In review through the permitted transitions only."""
    actor = uuid.UUID(principal.user_id) if principal else None
    held = {MatterState.IN_APPROVAL.value, MatterState.AWAITING_SIGNATURE.value}
    if matter.status == MatterState.ON_HOLD.value and matter.state_before_hold in held:
        matter.state_before_hold = MatterState.IN_REVIEW.value
        return
    if matter.status == MatterState.AWAITING_SIGNATURE.value:
        _transition(db, matter, MatterState.IN_APPROVAL, reason, actor, count)
        count = 0
    if matter.status == MatterState.IN_APPROVAL.value:
        _transition(db, matter, MatterState.IN_REVIEW, reason, actor, count)
        matter.next_action = "Re-approval needed after a change"


def _notify(db: Session, matter: Matter, approvals: list[Approval], reason: str) -> None:
    from app.api.v1.approvals import _matter_approvals

    told: set[uuid.UUID] = set()
    for approval in approvals:
        if approval.approver_role == Role.REQUESTER.value or approval.approver_id is None:
            continue
        if approval.approver_id in told:
            continue
        told.add(approval.approver_id)
        notifications.raise_in_app(
            db,
            recipient_id=approval.approver_id,
            entity=matter.entity,
            kind="approval_invalidated",
            title=f"Approval invalidated on {matter.number}",
            body=f"{approval.step_name}: {reason}",
            target=_matter_approvals(matter, approval),
            reference=matter.number,
            matter_id=matter.id,
        )
    lawyer = matter.responsible_lawyer_id
    if lawyer and lawyer not in told and approvals:
        notifications.raise_in_app(
            db,
            recipient_id=lawyer,
            entity=matter.entity,
            kind="approval_invalidated",
            title=f"{len(approvals)} approvals invalidated on {matter.number}",
            body=f"{reason} Open the approvals again against the current version.",
            target=_matter_approvals(matter, approvals[0]),
            reference=matter.number,
            matter_id=matter.id,
        )


def invalidate(
    db: Session,
    matter: Matter,
    document_hash: str,
    reason: str,
    principal,
    *,
    change: DocumentChange | None = None,
    detail: dict | None = None,
) -> list[Approval]:
    """Invalidate the live approvals on one hash, move the matter, notify, audit."""
    affected = invalidate_for_hash(
        db,
        matter.id,
        document_hash,
        reason,
        actor_name=principal.name if principal else None,
        change_id=change.id if change else None,
    )
    if not affected:
        return affected
    return_to_review(db, matter, principal, reason, len(affected))
    _notify(db, matter, affected, reason)
    audit.record(
        db,
        action="approvals_invalidated",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id if principal else None,
        actor_label=principal.name if principal else "system",
        entity=matter.entity,
        before_state={
            "approvals": [
                {
                    "id": str(a.id),
                    "step": a.step_name,
                    "decision": a.decision_before_invalidation,
                    "hash": a.document_hash,
                }
                for a in affected
            ]
        },
        after_state={"reason": reason, "status": matter.status, **(detail or {})},
        detail=f"{len(affected)} approvals invalidated. {reason}",
    )
    return affected


def on_new_version(
    db: Session,
    matter: Matter,
    previous: Document,
    document: Document,
    principal,
    *,
    trigger: str,
    reason: str,
) -> DocumentChange | None:
    """A new version replaced `previous`. Invalidate its approvals and record the change."""
    live = live_approvals(db, matter.id, previous.content_hash)
    baseline = previous if live else _baseline(db, matter.id, document.version)
    if baseline is None or baseline.content_hash == document.content_hash:
        return None
    paragraphs = diff_paragraphs(baseline.blocks, document.blocks)
    material = sum(1 for p in paragraphs if not p["trivial"])
    change = DocumentChange(
        id=uuid.uuid4(),
        entity=matter.entity,
        matter_id=matter.id,
        from_document_id=baseline.id,
        to_document_id=document.id,
        from_version=baseline.version,
        to_version=document.version,
        from_hash=baseline.content_hash,
        to_hash=document.content_hash,
        trigger=trigger,
        paragraphs=paragraphs[:MAX_PARAGRAPHS],
        material_count=material,
        trivial_count=len(paragraphs) - material,
        only_trivial=material == 0,
        approvals_invalidated=0,
        created_by_id=uuid.UUID(principal.user_id) if principal else None,
        created_by_name=principal.name if principal else None,
        summary_status="none",
    )
    db.add(change)
    db.flush()
    if live:
        affected = invalidate(
            db,
            matter,
            previous.content_hash,
            reason,
            principal,
            change=change,
            detail={
                "from_version": previous.version,
                "from_hash": previous.content_hash,
                "to_version": document.version,
                "to_hash": document.content_hash,
                "change_id": str(change.id),
            },
        )
        change.approvals_invalidated = len(affected)
    db.flush()
    return change


def material_snapshot(db: Session, matter: Matter) -> tuple[Document | None, dict[str, str]]:
    """The compared values of a matter whose current document has live approvals."""
    from app.services import document_review

    document = latest_document(db, matter.id)
    if document is None or not live_approvals(db, matter.id, document.content_hash):
        return document, {}
    return document, document_review.current_compared(db, matter)


def after_record_edit(
    db: Session,
    matter: Matter,
    before: tuple[Document | None, dict[str, str]],
    principal,
    event: str,
) -> list[Approval]:
    """Invalidate live approvals when an edit changed a value the review compares."""
    from app.services import document_review

    document, snapshot = before
    if document is None or not snapshot:
        return []
    db.flush()
    after = document_review.current_compared(db, matter)
    changed = sorted(n for n in set(snapshot) | set(after) if snapshot.get(n) != after.get(n))
    if not changed:
        return []
    labels = ", ".join(dict.fromkeys(document_review.field_label(n) for n in changed))
    reason = f"{labels} changed on the matter by {principal.name} ({event})."
    return invalidate(
        db,
        matter,
        document.content_hash,
        reason,
        principal,
        detail={"fields": changed, "version": document.version, "hash": document.content_hash},
    )


def carry_refusal(db: Session, change: DocumentChange) -> str | None:
    """Why the approvals cannot be kept as a non-material correction, or None."""
    if change.carried_at:
        return "The approvals were already kept as a non-material correction."
    if not change.approvals_invalidated:
        return "This version did not invalidate any approvals, so there is nothing to keep."
    current = latest_document(db, change.matter_id)
    if current is None or current.id != change.to_document_id:
        return "A later version replaced this one. Only the current version can keep approvals."
    if not change.only_trivial:
        return (
            "The wording changed. Only a difference in punctuation, spacing or case "
            "can be kept as a non-material correction."
        )
    if live_approvals(db, change.matter_id, change.to_hash):
        return "A new approval chain is already open on this version."
    return None


def carry_over(db: Session, change: DocumentChange, principal, reason: str) -> list[Approval]:
    db.execute(select(DocumentChange).where(DocumentChange.id == change.id).with_for_update())
    refusal = carry_refusal(db, change)
    if refusal:
        raise Conflict(refusal)
    source = db.get(Document, change.from_document_id)
    target = db.get(Document, change.to_document_id)
    if source is None or target is None or target.content_hash != change.to_hash:
        raise Conflict("The versions compared are no longer available.")
    paragraphs = diff_paragraphs(source.blocks, target.blocks)
    material = [p for p in paragraphs if not p["trivial"]]
    if material:
        raise Refused(
            "The approvals cannot be kept. The wording changed.",
            [
                f"Paragraph {p['position']}: {p['kind']}"
                + (f" ({p['where']})" if p["where"] else "")
                for p in material[:10]
            ],
        )
    matter = db.get(Matter, change.matter_id)
    old = list(
        db.execute(
            select(Approval)
            .where(Approval.invalidated_by_change_id == change.id)
            .order_by(Approval.step_index)
        ).scalars()
    )
    now = datetime.now(UTC)
    copies = []
    for approval in old:
        copy = Approval(
            matter_id=approval.matter_id,
            contract_id=approval.contract_id,
            document_id=target.id,
            document_hash=target.content_hash,
            chain_definition_id=approval.chain_definition_id,
            chain_snapshot=approval.chain_snapshot,
            step_index=approval.step_index,
            step_name=approval.step_name,
            step_mode=approval.step_mode,
            approver_id=approval.approver_id,
            approver_role=approval.approver_role,
            delegate_used_id=approval.delegate_used_id,
            decision=approval.decision_before_invalidation or ApprovalDecision.PENDING.value,
            comments=approval.comments,
            decided_at=approval.decided_at,
            due_at=approval.due_at,
            carried_from_id=approval.id,
            carry_reason=reason,
            carried_by_name=principal.name,
            carried_at=now,
        )
        db.add(copy)
        copies.append(copy)
        approval.invalidated_by_event = CARRY_EVENT.format(version=target.version)
    change.carry_reason = reason
    change.carried_by_id = uuid.UUID(principal.user_id)
    change.carried_by_name = principal.name
    change.carried_at = now
    db.flush()
    _resume(db, matter, copies, principal, reason)
    audit.record(
        db,
        action="approvals_carried_over",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state={"approvals": [str(a.id) for a in old], "hash": change.from_hash},
        after_state={
            "approvals": [str(a.id) for a in copies],
            "hash": change.to_hash,
            "from_version": change.from_version,
            "to_version": change.to_version,
            "reason": reason,
            "trivial_paragraphs": len(paragraphs),
        },
        detail=f"Approvals kept as a non-material correction on version {target.version}.",
    )
    return copies


def _resume(db: Session, matter: Matter, copies: list[Approval], principal, reason: str) -> None:
    from app.api.v1.approvals import _approver_target
    from app.services.approvals import current_step, fully_approved

    if not copies:
        return
    actor = uuid.UUID(principal.user_id)
    note = f"Non-material correction: {reason}"[:2000]
    if matter.status == MatterState.IN_REVIEW.value:
        _transition(db, matter, MatterState.IN_APPROVAL, note, actor, 0)
    if fully_approved(copies, copies[0].document_hash):
        if matter.status == MatterState.IN_APPROVAL.value:
            _transition(db, matter, MatterState.AWAITING_SIGNATURE, note, actor, 0)
        matter.next_action = "Ready for signature"
        return
    waiting = current_step(copies)
    matter.next_action = f"Approval: {waiting[0].step_name}" if waiting else matter.next_action
    for approval in waiting:
        notifications.raise_in_app(
            db,
            recipient_id=approval.approver_id,
            entity=matter.entity,
            kind="approval_waiting",
            title=f"{approval.step_name} on {matter.number}",
            body="The approvals were kept after a non-material correction. Your step is waiting.",
            target=_approver_target(approval, matter),
            reference=matter.number,
            matter_id=matter.id,
        )


class SummaryOutput(BaseModel):
    summary: str = Field(max_length=1500)
    points: list[str] = Field(default_factory=list, max_length=12)


SUMMARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "points": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "points"],
    "additionalProperties": False,
}

SUMMARY_SYSTEM = """You summarise what changed between two versions of a contract
for the approvers who must decide on the new version. You receive the changed
paragraphs as BEFORE and AFTER pairs. Describe in plain words what each change
does to the deal: who, what, how much, when, obligations, liability, termination.
Do not judge whether a change is material and do not recommend approving or
rejecting. Do not invent changes that are not in the pairs. Return JSON with a
one to three sentence "summary" and up to twelve short "points"."""


def _pairs_text(paragraphs: list[dict]) -> str:
    lines = []
    for p in paragraphs:
        where = p.get("where") or f"paragraph {p.get('position')}"
        lines.append(f"[{where}] {p['kind']}")
        lines.append(f"BEFORE: {p.get('before') or '(none)'}")
        lines.append(f"AFTER: {p.get('after') or '(none)'}")
    return "\n".join(lines)[:MAX_PROMPT_CHARS]


MARKER = re.compile(r"\s*\[(?:BEFORE|AFTER|CHANGED PARAGRAPHS)\]")


def _without_markers(text: str) -> str:
    return MARKER.sub("", text or "").strip()


def _invoke_summary(db: Session, change: DocumentChange, matter: Matter, principal):
    return invoke(
        db,
        CapabilityCall(
            capability_code=CAPABILITY,
            entity=matter.entity,
            data_class=DataClass.CONFIDENTIAL,
            system=SUMMARY_SYSTEM,
            user_content="Summarise the changes as JSON.",
            output_schema=SUMMARY_SCHEMA,
            schema_name="change_summary",
            untrusted=[("CHANGED PARAGRAPHS", _pairs_text(change.paragraphs))],
            matter_id=matter.id,
            user_id=uuid.UUID(principal.user_id),
            input_summary=f"What changed from version {change.from_version} to {change.to_version}",
            subject=Source(
                reference=f"DOC-{str(change.to_document_id)[:8].upper()}",
                kind="document",
                detail=f"Version {change.to_version}",
            ),
        ),
    )


def summarise(db: Session, change: DocumentChange, principal) -> DocumentChange:
    """Ask the review agent for a what-changed summary. A failure never blocks."""
    matter = db.get(Matter, change.matter_id)
    started = time.perf_counter()
    change.summary_prompt_version = SUMMARY_PROMPT_VERSION
    if not change.paragraphs:
        change.summary_status = "ready"
        change.summary = "No wording changed. The file differs in formatting or layout only."
        change.summary_points = []
        return change
    try:
        with db.begin_nested():
            envelope = _invoke_summary(db, change, matter, principal)
    except CapabilityDisabled as exc:
        change.summary_status = "failed"
        change.summary_error = f"The review agent is switched off. {exc.detail}"
        change.summary_latency_ms = int((time.perf_counter() - started) * 1000)
        return change
    except Exception as exc:
        change.summary_status = "failed"
        change.summary_error = f"The review agent could not be reached ({type(exc).__name__})."
        change.summary_latency_ms = int((time.perf_counter() - started) * 1000)
        return change
    change.summary_latency_ms = envelope.cost.latency_ms or int(
        (time.perf_counter() - started) * 1000
    )
    change.summary_model = envelope.route.model
    change.summary_interaction_id = envelope.interaction_id
    if envelope.refused:
        change.summary_status = "failed"
        change.summary_error = envelope.refusal_reason or "The review agent did not answer."
        return change
    try:
        parsed = SummaryOutput.model_validate(envelope.output)
    except ValidationError:
        change.summary_status = "failed"
        change.summary_error = (
            "The review agent returned a summary that does not match its contract."
        )
        return change
    change.summary_status = "ready"
    change.summary = _without_markers(parsed.summary)
    change.summary_points = [_without_markers(p) for p in parsed.points if _without_markers(p)]
    change.summary_error = None
    return change
