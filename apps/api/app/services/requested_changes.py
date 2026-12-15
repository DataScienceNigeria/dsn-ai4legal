"""Who may ask for a change on an accepted matter, and what an open one holds up.

A request stops being editable when Legal accepts it. From then until the
agreement is signed, its requester asks for a change and the assigned lawyer
applies it on the matter or declines it. What was first asked is never altered.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound
from app.core.security import Principal
from app.db.models.contract import SignatureRequest
from app.db.models.intake import Request
from app.db.models.matter import Matter, MatterChangeRequest
from app.domain.enums import MatterState

PENDING = "pending"
APPLIED = "applied"
DECLINED = "declined"
WITHDRAWN = "withdrawn"

OUT_FOR_SIGNATURE = "out_for_signature"
FINISHED = "finished"

CHANGEABLE = frozenset(
    {
        MatterState.ACCEPTED.value,
        MatterState.DRAFTING.value,
        MatterState.IN_REVIEW.value,
        MatterState.ESCALATED.value,
        MatterState.IN_APPROVAL.value,
        MatterState.AWAITING_SIGNATURE.value,
        MatterState.ON_HOLD.value,
    }
)


def is_changeable(matter: Matter | None) -> bool:
    return matter is not None and matter.status in CHANGEABLE


def out_for_signature(db: Session, matter_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The matters whose agreement is with its signers now."""
    wanted = list(matter_ids)
    if not wanted:
        return set()
    return set(
        db.execute(
            select(SignatureRequest.matter_id).where(
                SignatureRequest.matter_id.in_(wanted), SignatureRequest.status == "sent"
            )
        ).scalars()
    )


def hold_on(change: MatterChangeRequest, matter: Matter | None, sent: bool) -> str | None:
    """Why an open change cannot be applied yet, or at all."""
    if change.status != PENDING:
        return None
    if not is_changeable(matter):
        return FINISHED
    return OUT_FOR_SIGNATURE if sent else None


def lock_matter(db: Session, matter_id: uuid.UUID) -> Matter | None:
    return db.get(Matter, matter_id, populate_existing=True, with_for_update={"of": Matter})


def own_request(db: Session, request_id: uuid.UUID, principal: Principal) -> Request:
    """The caller's own request. Legal reads a request, but only its requester
    asks for a change to it."""
    record = db.get(Request, request_id)
    if record is None or str(record.requester_id) != principal.user_id:
        raise NotFound("That request was not found.")
    return record


def matter_to_change(db: Session, record: Request) -> Matter:
    """The matter the request became, locked, if a change can still be asked."""
    matter_id = db.execute(
        select(Matter.id)
        .where(Matter.request_id == record.id)
        .order_by(Matter.created_at, Matter.id)
        .limit(1)
    ).scalar()
    matter = lock_matter(db, matter_id) if matter_id else None
    if matter is None:
        raise Conflict(
            f"{record.reference} has no matter you can ask to change. Contact the Legal team."
        )
    if not is_changeable(matter):
        raise Conflict(
            f"{record.reference} is signed or finished, so a change cannot be asked for here. "
            "Use My agreements to ask for a change to a signed agreement."
        )
    return matter


def open_change(db: Session, matter_id: uuid.UUID) -> MatterChangeRequest | None:
    return db.execute(
        select(MatterChangeRequest).where(
            MatterChangeRequest.matter_id == matter_id, MatterChangeRequest.status == PENDING
        )
    ).scalar_one_or_none()


def refuse_signature_while_open(db: Session, matter_id: uuid.UUID) -> None:
    """Nothing goes out for signature while the requester's change is undecided.

    The matter is locked so a change cannot arrive between this check and the
    signature request.
    """
    lock_matter(db, matter_id)
    waiting = open_change(db, matter_id)
    if waiting is not None:
        raise Conflict(
            f"The requester has asked for a change, {waiting.reference}, that is not decided. "
            "Apply or decline it on the matter before sending for signature."
        )
