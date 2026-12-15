"""A change the requester asks for after Legal accepts the request.

Legal accepts a request and it becomes a matter, and what was first asked
stays as written. Until the agreement is signed the requester may ask for
one change at a time here, and the assigned lawyer applies it on the matter
or declines it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db, client_ip
from app.core.errors import Conflict, NotFound
from app.db.models.matter import Matter, MatterChangeRequest
from app.db.models.organisation import User
from app.db.preload import by_id
from app.domain.enums import Role
from app.schemas.requested_changes import (
    RequestedChangeCreate,
    RequestedChangeDecision,
    RequestedChangeOut,
)
from app.services import notifications, sequences
from app.services.requested_changes import (
    APPLIED,
    PENDING,
    WITHDRAWN,
    hold_on,
    is_changeable,
    lock_matter,
    matter_to_change,
    open_change,
    out_for_signature,
    own_request,
)

router = APIRouter(tags=["matters"])

MATTER_NOT_FOUND = "That matter was not found."
CHANGE_NOT_FOUND = "That change request was not found."


def _out(
    change: MatterChangeRequest, users: dict, matter: Matter, sent: bool
) -> RequestedChangeOut:
    out = RequestedChangeOut.model_validate(change)
    requested = users.get(change.requested_by_id)
    decided = users.get(change.decided_by_id) if change.decided_by_id else None
    out.requested_by_name = requested.name if requested else None
    out.decided_by_name = decided.name if decided else None
    out.hold = hold_on(change, matter, sent)
    return out


def _single(db, change: MatterChangeRequest, matter: Matter) -> RequestedChangeOut:
    users = by_id(db, User, {change.requested_by_id, change.decided_by_id})
    return _out(change, users, matter, bool(out_for_signature(db, [matter.id])))


def _pending_or_conflict(change: MatterChangeRequest) -> None:
    if change.status != PENDING:
        raise Conflict(f"{change.reference} has already been {change.status}.")


def _audit(db, principal, http_request, *, action, change, matter, before, after) -> None:
    audit.record(
        db,
        action=action,
        object_type="matter_change_request",
        object_id=change.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        before_state=before,
        after_state=after,
        ip_address=client_ip(http_request),
        session_id=principal.session_id,
    )


def _notify_legal(db, matter: Matter, change: MatterChangeRequest, actor_name: str) -> None:
    title = f"Change requested on {matter.number}"
    body = f"{actor_name} asked for a change on this matter. {change.reference}."
    if out_for_signature(db, [matter.id]):
        body += " The agreement is already out for signature."
    target = notifications.Target("matter", matter.id, section=f"change-{change.id}")
    if matter.responsible_lawyer_id is not None:
        notifications.raise_in_app(
            db,
            recipient_id=matter.responsible_lawyer_id,
            entity=matter.entity,
            kind="change_request",
            title=title,
            body=body,
            target=target,
            reference=change.reference,
            matter_id=matter.id,
        )
    else:
        notifications.raise_for_role(
            db,
            role=Role.COUNSEL.value,
            entity=matter.entity,
            kind="change_request",
            title=title,
            body=body,
            target=target,
            reference=change.reference,
        )


@router.post("/requests/{request_id}/changes", response_model=RequestedChangeOut, status_code=201)
def ask_for_change(
    request_id: uuid.UUID,
    payload: RequestedChangeCreate,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
) -> RequestedChangeOut:
    """Ask for one change while the matter that came from this request is open."""
    record = own_request(db, request_id, principal)
    matter = matter_to_change(db, record)
    waiting = open_change(db, matter.id)
    if waiting is not None:
        raise Conflict(
            f"{waiting.reference} is already open on this matter. "
            "Withdraw it or wait for Legal to decide it before asking for another change."
        )

    change = MatterChangeRequest(
        entity=matter.entity,
        reference=sequences.new_change_request_reference(db),
        matter_id=matter.id,
        request_id=record.id,
        proposed_change=payload.proposed_change,
        reason=payload.reason,
        status=PENDING,
        requested_by_id=uuid.UUID(principal.user_id),
    )
    db.add(change)
    db.flush()

    _notify_legal(db, matter, change, principal.name)
    _audit(
        db,
        principal,
        http_request,
        action="matter_change_requested",
        change=change,
        matter=matter,
        before=None,
        after={"status": PENDING, "matter": matter.number},
    )
    return _single(db, change, matter)


@router.post(
    "/requests/{request_id}/changes/{change_id}/withdraw",
    response_model=RequestedChangeOut,
)
def withdraw_change(
    request_id: uuid.UUID,
    change_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
) -> RequestedChangeOut:
    """Take back a change Legal has not decided yet."""
    record = own_request(db, request_id, principal)
    change = db.get(MatterChangeRequest, change_id)
    if change is None or change.request_id != record.id:
        raise NotFound(CHANGE_NOT_FOUND)
    matter = lock_matter(db, change.matter_id)
    change = db.get(MatterChangeRequest, change_id, populate_existing=True, with_for_update=True)
    _pending_or_conflict(change)

    change.status = WITHDRAWN
    change.decided_at = datetime.now(UTC)
    db.flush()
    notifications.resolve(db, kinds=["change_request"], section=f"change-{change.id}")
    _audit(
        db,
        principal,
        http_request,
        action="matter_change_withdrawn",
        change=change,
        matter=matter,
        before={"status": PENDING},
        after={"status": WITHDRAWN},
    )
    return _single(db, change, matter)


@router.get("/matters/{matter_id}/requested-changes", response_model=list[RequestedChangeOut])
def list_requested_changes(
    matter_id: uuid.UUID, db: Db, principal: CurrentUser
) -> list[RequestedChangeOut]:
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    rows = list(
        db.execute(
            select(MatterChangeRequest)
            .where(MatterChangeRequest.matter_id == matter_id)
            .order_by(MatterChangeRequest.created_at.desc(), MatterChangeRequest.id.desc())
        ).scalars()
    )
    users = by_id(
        db,
        User,
        {row.requested_by_id for row in rows} | {row.decided_by_id for row in rows},
    )
    sent = bool(out_for_signature(db, [matter_id]))
    return [_out(row, users, matter, sent) for row in rows]


@router.post(
    "/matters/{matter_id}/requested-changes/{change_id}/decision",
    response_model=RequestedChangeOut,
    dependencies=[Assigned],
)
def decide_change(
    matter_id: uuid.UUID,
    change_id: uuid.UUID,
    payload: RequestedChangeDecision,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
) -> RequestedChangeOut:
    """Apply the asked change on the matter, or decline it with a reason."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = lock_matter(db, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    change = db.get(MatterChangeRequest, change_id, populate_existing=True, with_for_update=True)
    if change is None or change.matter_id != matter.id:
        raise NotFound(CHANGE_NOT_FOUND)
    _pending_or_conflict(change)
    if payload.decision == APPLIED and not is_changeable(matter):
        raise Conflict(
            "This agreement is signed or finished, so this change cannot be applied. "
            "Decline the change instead."
        )
    if payload.decision == APPLIED and out_for_signature(db, [matter.id]):
        raise Conflict(
            "The agreement is out for signature, so this change cannot be applied to it. "
            "Cancel the signature request first, or decline the change."
        )

    change.status = payload.decision
    change.response = payload.response
    change.decided_by_id = uuid.UUID(principal.user_id)
    change.decided_at = datetime.now(UTC)
    db.flush()

    notifications.resolve(db, kinds=["change_request"], section=f"change-{change.id}")
    title = (
        f"{change.reference}: change applied"
        if payload.decision == APPLIED
        else f"{change.reference}: change declined"
    )
    notifications.raise_in_app(
        db,
        recipient_id=change.requested_by_id,
        entity=change.entity,
        kind="change_determined",
        title=title,
        body=payload.response[:400],
        target=notifications.Target("portal_request", change.request_id),
        reference=change.reference,
    )
    _audit(
        db,
        principal,
        http_request,
        action="matter_change_applied" if payload.decision == APPLIED else "matter_change_declined",
        change=change,
        matter=matter,
        before={"status": PENDING},
        after={"status": payload.decision},
    )
    return _single(db, change, matter)
