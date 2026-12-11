"""Counterparty paper review route, blocker 22.

The version timeline with sides, the compare, DSN revisions and what blocks
their approval, the cleaned copy for the counterparty, the confirmed review
playbook, and the markup response agent. Legal only: a portal account gets
404 from the portal guard before any of this runs.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import select

from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, Refused, ValidationFailed
from app.db.models.counterparty_round import MarkupOutcome, MarkupResponse
from app.db.models.document import Document
from app.db.models.library import Playbook
from app.db.models.matter import Matter
from app.domain.enums import DocumentType, Role
from app.schemas.counterparty_paper import (
    AdoptOut,
    CompareOut,
    MarkSent,
    OutcomeConfirm,
    OutcomeOut,
    PaperRouteOut,
    PendingResponse,
    PlaybookChange,
    PlaybookState,
    ResponseRunOut,
    RevisionOut,
    VersionOut,
)
from app.services import approval_invalidation
from app.services import counterparty_route as route
from app.services import triage_classification as classifying

router = APIRouter(tags=["counterparty paper"])

LEGAL = (Role.COUNSEL, Role.HEAD_OF_LEGAL)
MATTER_NOT_FOUND = "That matter was not found."
DOCUMENT_NOT_FOUND = "That document was not found."
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _matter(db, principal, matter_id: uuid.UUID) -> Matter:
    principal.require_role(*LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    return matter


def _document(db, principal, document_id: uuid.UUID) -> Document:
    principal.require_role(*LEGAL)
    document = db.get(Document, document_id)
    if document is None or document.matter_id is None or not principal.in_entity(document.entity):
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    return document


def _revision(db, principal, document_id: uuid.UUID) -> Document:
    document = _document(db, principal, document_id)
    if document.document_type != DocumentType.DSN_REVISION.value:
        raise Conflict("Only a DSN revision of counterparty paper has a copy for the counterparty.")
    return document


def _version_out(document: Document) -> VersionOut:
    return VersionOut(
        id=document.id,
        label=route.label(document),
        side=route.side_of(document),
        version=document.version,
        document_type=document.document_type,
        name=document.name,
        created_at=document.created_at,
        revises_document_id=document.revises_document_id,
        sent_at=document.sent_at,
        sent_how=document.sent_how,
        drive_url=document.drive_url,
    )


def _revision_out(db, document: Document) -> RevisionOut:
    base = db.get(Document, document.revises_document_id) if document.revises_document_id else None
    _, copy_problems = route.outgoing_copy(db, document)
    return RevisionOut(
        document_id=document.id,
        label=route.label(document),
        base_label=route.label(base) if base else None,
        resolution=route.resolution(db, base),
        blocks=route.revision_blocks(db, document, "routed for approval"),
        copy_ready=not copy_problems,
        copy_problems=copy_problems,
        sent_at=document.sent_at,
        sent_how=document.sent_how,
        approval_open=bool(
            approval_invalidation.live_approvals(db, document.matter_id, document.content_hash)
        ),
    )


def _run_out(db, run: MarkupResponse) -> ResponseRunOut:
    outcomes = db.execute(
        select(MarkupOutcome)
        .where(MarkupOutcome.response_id == run.id)
        .order_by(MarkupOutcome.position)
    ).scalars()
    out = ResponseRunOut.model_validate(run)
    out.outcomes = [OutcomeOut.model_validate(o) for o in outcomes]
    return out


def _playbook_state(db, matter: Matter) -> PlaybookState:
    from app.api.v1.ai import _review_playbooks

    proposed = (
        db.get(Playbook, matter.proposed_playbook_id) if matter.proposed_playbook_id else None
    )
    confirmed = db.get(Playbook, matter.review_playbook_id) if matter.review_playbook_id else None
    return PlaybookState(
        proposed_id=proposed.id if proposed else None,
        proposed_name=proposed.name if proposed else None,
        confirmed_id=confirmed.id if confirmed else None,
        confirmed_name=confirmed.name if confirmed else None,
        change_reason=matter.playbook_change_reason,
        options=[
            {"id": str(p.id), "name": p.name, "subtype": p.subtype, "version": p.version}
            for p in _review_playbooks(db, matter)
        ],
        reason_min=classifying.PLAYBOOK_REASON_MIN,
        reason_limit=classifying.REASON_LIMIT,
    )


@router.get("/matters/{matter_id}/paper-route", response_model=PaperRouteOut)
def paper_route(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> PaperRouteOut:
    matter = _matter(db, principal, matter_id)
    record = route.matter_request(db, matter)
    documents = route.versions(db, matter.id)
    revisions = [d for d in documents if d.document_type == DocumentType.DSN_REVISION.value]
    pending = route.pending_response(db, matter.id)
    latest_run = None
    if pending is not None:
        run = (
            db.execute(
                select(MarkupResponse)
                .where(
                    MarkupResponse.revision_document_id == pending[0].id,
                    MarkupResponse.response_document_id == pending[1].id,
                )
                .order_by(MarkupResponse.created_at.desc())
            )
            .scalars()
            .first()
        )
        latest_run = _run_out(db, run) if run else None
    return PaperRouteOut(
        paper_matter=route.is_paper_request(record)
        or any(d.document_type == DocumentType.COUNTERPARTY.value for d in documents),
        draft_needed=route.draft_needed(db, matter),
        request_drafts=len(route.request_drafts(db, record)) if record else 0,
        versions=[_version_out(d) for d in documents],
        revisions=[_revision_out(db, d) for d in revisions[-1:]],
        pending_response=PendingResponse(
            revision_id=pending[0].id,
            revision_label=route.label(pending[0]),
            answer_id=pending[1].id,
            answer_label=route.label(pending[1]),
        )
        if pending
        else None,
        response=latest_run,
        playbook=_playbook_state(db, matter),
    )


@router.post(
    "/matters/{matter_id}/paper/from-request",
    response_model=AdoptOut,
    dependencies=[Assigned],
)
def adopt_from_request(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> AdoptOut:
    """Adopt the requester's attached draft again, for a matter accepted before it arrived."""
    matter = _matter(db, principal, matter_id)
    outcome = route.adopt_request_drafts(db, matter, principal, "adopt from request")
    db.flush()
    return AdoptOut(adopted=[d.id for d in outcome["adopted"]], failed=outcome["failed"])


@router.get("/matters/{matter_id}/compare", response_model=CompareOut)
def compare_versions(
    matter_id: uuid.UUID, from_id: uuid.UUID, to_id: uuid.UUID, db: Db, principal: CurrentUser
) -> CompareOut:
    matter = _matter(db, principal, matter_id)
    if from_id == to_id:
        raise ValidationFailed(
            "Choose two different versions.", {"to_id": "Choose a different version to compare."}
        )
    old, new = db.get(Document, from_id), db.get(Document, to_id)
    if old is None or old.matter_id != matter.id:
        raise NotFound(DOCUMENT_NOT_FOUND)
    if new is None or new.matter_id != matter.id:
        raise NotFound(DOCUMENT_NOT_FOUND)
    return CompareOut(
        from_label=route.label(old), to_label=route.label(new), changes=route.compare(old, new)
    )


@router.post("/documents/{document_id}/dsn-revision", status_code=201, dependencies=[Assigned])
def create_dsn_revision(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> VersionOut:
    base = _document(db, principal, document_id)
    revision = route.create_revision(db, base, principal)
    db.flush()
    return _version_out(revision)


@router.get("/documents/{document_id}/revision-state", response_model=RevisionOut)
def revision_state(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> RevisionOut:
    return _revision_out(db, _revision(db, principal, document_id))


@router.get("/documents/{document_id}/counterparty-copy")
def download_counterparty_copy(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    revision = _revision(db, principal, document_id)
    copy, problems = route.outgoing_copy(db, revision)
    if copy is None:
        raise Refused("The copy for the counterparty cannot be made.", problems)
    audit.record(
        db,
        action="counterparty_copy_downloaded",
        object_type="document",
        object_id=str(revision.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=revision.entity,
        after_state={
            "version": revision.version,
            "hash": revision.content_hash,
            "removed": copy.removed,
        },
    )
    safe = "".join(c for c in revision.name if c.isalnum() or c in " -_")[:80].strip() or "copy"
    return Response(
        content=copy.data,
        media_type=DOCX,
        headers={"Content-Disposition": f'attachment; filename="{safe}.docx"'},
    )


@router.post(
    "/documents/{document_id}/mark-sent",
    response_model=VersionOut,
    dependencies=[Assigned],
)
def mark_sent(
    document_id: uuid.UUID, payload: MarkSent, db: Db, principal: CurrentUser
) -> VersionOut:
    revision = _revision(db, principal, document_id)
    _, problems = route.outgoing_copy(db, revision)
    if problems:
        raise Refused("This revision cannot be marked as sent.", problems)
    route.mark_sent(db, revision, principal, payload.how)
    db.flush()
    return _version_out(revision)


@router.put(
    "/matters/{matter_id}/review-playbook",
    response_model=PlaybookState,
    dependencies=[Assigned],
)
def change_review_playbook(
    matter_id: uuid.UUID, payload: PlaybookChange, db: Db, principal: CurrentUser
) -> PlaybookState:
    matter = _matter(db, principal, matter_id)
    if payload.playbook_id == matter.review_playbook_id:
        return _playbook_state(db, matter)
    chosen, reason, problems = classifying.check_playbook_change(
        db,
        matter.entity,
        matter.agreement_type,
        matter.review_playbook_id or matter.proposed_playbook_id,
        payload.playbook_id,
        payload.reason,
    )
    if problems:
        raise ValidationFailed(
            "Check the playbook change.",
            {("reason" if k == "playbook_change_reason" else k): v for k, v in problems.items()},
        )
    route.change_playbook(db, matter, principal, chosen, reason)
    db.flush()
    return _playbook_state(db, matter)


@router.post(
    "/matters/{matter_id}/markup-response",
    response_model=ResponseRunOut,
    dependencies=[Assigned],
)
def run_markup_response(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> ResponseRunOut:
    matter = _matter(db, principal, matter_id)
    pending = route.pending_response(db, matter.id)
    if pending is None:
        raise Conflict("No counterparty version has arrived after a DSN revision yet.")
    run = route.run_agent(db, pending[0], pending[1], principal)
    db.flush()
    return _run_out(db, run)


@router.post("/markup-outcomes/{outcome_id}/confirm", response_model=OutcomeOut)
def confirm_markup_outcome(
    outcome_id: uuid.UUID, payload: OutcomeConfirm, db: Db, principal: CurrentUser
) -> OutcomeOut:
    principal.require_role(*LEGAL)
    outcome = db.get(MarkupOutcome, outcome_id)
    if outcome is None:
        raise NotFound("That item was not found.")
    _matter(db, principal, outcome.matter_id)
    reason = (payload.reason or "").strip() or None
    if payload.outcome != outcome.proposed and (
        not reason or len(reason) < classifying.PLAYBOOK_REASON_MIN
    ):
        raise ValidationFailed(
            "State why the agent's proposal is changed.",
            {
                "reason": (
                    "Give a reason of at least "
                    f"{classifying.PLAYBOOK_REASON_MIN} characters when you change the outcome."
                )
            },
        )
    route.confirm_outcome(db, outcome, principal, payload.outcome, reason)
    db.flush()
    return OutcomeOut.model_validate(outcome)
