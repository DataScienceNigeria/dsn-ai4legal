"""The Legal Consultant, stage 3 of the guide.

Legal shares a draft with external counsel, reads what comes back, and records
what it did with it. The consultant leads legal review alongside Legal in the
guide's responsibility matrix, which is a reader's authority and not a
decision-maker's: nothing here lets them approve, publish, sign or alter a
document. They write, Legal decides.

Access is granted one matter at a time. Asking for a review names the consultant
on that matter through ``matter_access``, and the row-level security rule added
in ``0028`` makes that grant their whole permission, so a consultant engaged on
one negotiation cannot read the rest of the portfolio.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter
from sqlalchemy import select

from app.core import assignment, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.portal import shaped
from app.db.models.document import Document
from app.db.models.matter import ConsultantReview, Matter, MatterAccess
from app.db.models.organisation import User
from app.db.preload import preload
from app.domain.enums import Role
from app.schemas.lifecycle import (
    ConsultantAssessment,
    ConsultantComments,
    ConsultantExtension,
    ConsultantReviewOut,
    ConsultantReviewRequest,
)
from app.schemas.portal import PortalConsultantReview
from app.services import notifications

router = APIRouter(tags=["consultants"])

NOT_FOUND = "That review was not found."
LEGAL = (Role.COUNSEL, Role.HEAD_OF_LEGAL)


MAX_REVIEW_DAYS = 180


def _end_of(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)


def _grant_until(db, matter_id, consultant_id, due: date, principal, reason: str) -> None:
    """Name the consultant on the matter until the end of the due date."""
    grant = db.execute(
        select(MatterAccess).where(
            MatterAccess.matter_id == matter_id, MatterAccess.user_id == consultant_id
        )
    ).scalar_one_or_none()
    if grant is None:
        grant = MatterAccess(matter_id=matter_id, user_id=consultant_id)
        db.add(grant)
    grant.granted_by_id = uuid.UUID(principal.user_id)
    grant.reason = f"Consultant review: {reason.strip()}"[:500]
    grant.expires_at = _end_of(due)
    grant.revoked_at = None


def _end_access_if_done(db, review: ConsultantReview) -> bool:
    """Revoke the grant once none of this consultant's reviews on the matter are open."""
    still_open = db.execute(
        select(ConsultantReview.id).where(
            ConsultantReview.matter_id == review.matter_id,
            ConsultantReview.consultant_id == review.consultant_id,
            ConsultantReview.status != "assessed",
        )
    ).first()
    if still_open is not None:
        return False
    grant = db.execute(
        select(MatterAccess).where(
            MatterAccess.matter_id == review.matter_id,
            MatterAccess.user_id == review.consultant_id,
            MatterAccess.revoked_at.is_(None),
        )
    ).scalar_one_or_none()
    if grant is None:
        return False
    grant.revoked_at = datetime.now(UTC)
    return True


def _decorate(db, review: ConsultantReview) -> ConsultantReviewOut:
    model = ConsultantReviewOut.model_validate(review)
    matter = db.get(Matter, review.matter_id)
    if matter:
        model.matter_number = matter.number
        model.matter_title = matter.title
    if review.document_id:
        document = db.get(Document, review.document_id)
        model.document_name = document.name if document else None
    return model


def _decorate_all(db, reviews: list[ConsultantReview]) -> list[ConsultantReviewOut]:
    _matters = preload(db, Matter, [r.matter_id for r in reviews])
    _documents = preload(db, Document, [r.document_id for r in reviews])
    return [_decorate(db, review) for review in reviews]


@router.post(
    "/matters/{matter_id}/consultant-review",
    response_model=ConsultantReviewOut,
    status_code=201,
    dependencies=[Assigned],
)
def request_review(
    matter_id: uuid.UUID,
    payload: ConsultantReviewRequest,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> ConsultantReviewOut:
    """Send a draft to external counsel and say what you want read.

    Granting access is part of asking. A consultant who has not been asked about
    a matter cannot open it, so there is no separate step to forget.
    """
    principal.require_role(*LEGAL)

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")

    consultant = db.get(User, payload.consultant_id)
    if consultant is None or Role.CONSULTANT.value not in (consultant.roles or []):
        raise ValidationFailed(
            "That person is not a legal consultant.",
            {"consultant_id": "Choose somebody who holds the consultant role."},
        )
    if matter.entity not in consultant.entity_codes:
        raise ValidationFailed(
            f"{consultant.name} is not engaged for {matter.entity}.",
            {"consultant_id": "Engage them for this organisation first."},
        )

    if payload.due_date < date.today():
        raise ValidationFailed(
            "The review cannot be sent yet.",
            {"due_date": "Choose today or a later date."},
        )
    if payload.due_date > date.today() + timedelta(days=MAX_REVIEW_DAYS):
        raise ValidationFailed(
            "The review cannot be sent yet.",
            {"due_date": f"Choose a date within {MAX_REVIEW_DAYS} days."},
        )

    if payload.document_id:
        document = db.get(Document, payload.document_id)
        if document is None or document.matter_id != matter.id:
            raise NotFound("That document was not found.")

    review = ConsultantReview(
        entity=matter.entity,
        matter_id=matter.id,
        document_id=payload.document_id,
        consultant_id=consultant.id,
        requested_by_id=uuid.UUID(principal.user_id),
        brief=payload.brief,
        due_date=payload.due_date,
        status="requested",
    )
    db.add(review)

    _grant_until(db, matter.id, consultant.id, payload.due_date, principal, payload.brief)
    db.flush()

    notifications.raise_in_app(
        db,
        recipient_id=consultant.id,
        entity=matter.entity,
        kind="consultant_review",
        title=f"A draft to read on {matter.number}",
        body=payload.brief[:400],
        target=notifications.Target("consultant_review", review.id, section=f"review-{review.id}"),
        reference=matter.number,
    )

    audit.record(
        db,
        action="consultant_review_requested",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"consultant": consultant.name, "brief": payload.brief},
    )
    return _decorate(db, review)


@router.get("/consultant-reviews", response_model=list[ConsultantReviewOut])
def list_reviews(
    db: Db, principal: CurrentUser, entity: WorkingEntity, matter_id: uuid.UUID | None = None
) -> list[ConsultantReviewOut]:
    """Legal's view of what is out with counsel."""
    principal.require_role(*LEGAL)
    stmt = select(ConsultantReview).where(ConsultantReview.entity == entity)
    if matter_id:
        stmt = stmt.where(ConsultantReview.matter_id == matter_id)
    rows = list(db.execute(stmt.order_by(ConsultantReview.created_at.desc())).scalars())
    return _decorate_all(db, rows)


@router.get("/consultant-reviews/mine", response_model=list[ConsultantReviewOut])
def my_reviews(db: Db, principal: CurrentUser) -> list[ConsultantReviewOut]:
    """What this consultant has been asked to read.

    Theirs and nothing else, and no entity filter: a consultant is engaged by
    matter rather than by organisation, and the row-level security rule already
    limits this to matters they were named on.
    """
    principal.require_role(Role.CONSULTANT)
    rows = list(
        db.execute(
            select(ConsultantReview)
            .where(ConsultantReview.consultant_id == uuid.UUID(principal.user_id))
            .order_by(ConsultantReview.created_at.desc())
        ).scalars()
    )
    return _for_caller(principal, _decorate_all(db, rows))


def _for_caller(principal, value):
    """External counsel read their brief and their own answer, not Legal's assessment."""
    return shaped(PortalConsultantReview, value)


@router.post("/consultant-reviews/{review_id}/comments", response_model=ConsultantReviewOut)
def return_comments(
    review_id: uuid.UUID, payload: ConsultantComments, db: Db, principal: CurrentUser
) -> ConsultantReviewOut:
    """The consultant's answer.

    Comments, not changes. The draft is not theirs to edit, and a review that
    could rewrite the document would put wording into an agreement that no
    clause owner ever cleared.
    """
    principal.require_role(Role.CONSULTANT)
    review = db.get(ConsultantReview, review_id)
    if review is None:
        raise NotFound(NOT_FOUND)
    if str(review.consultant_id) != principal.user_id:
        raise Forbidden("That review was asked of somebody else.")
    if review.status == "assessed":
        raise Conflict("Legal has already assessed this review.")

    review.comments = payload.comments
    review.status = "returned"
    review.returned_at = datetime.now(UTC)
    notifications.resolve(db, kinds=["consultant_review"], target_id=review.id)

    if review.requested_by_id:
        matter = db.get(Matter, review.matter_id)
        notifications.raise_in_app(
            db,
            recipient_id=review.requested_by_id,
            entity=review.entity,
            kind="consultant_returned",
            title=f"Counsel has come back on {matter.number if matter else 'a matter'}",
            body=payload.comments[:400],
            target=notifications.Target(
                "matter", review.matter_id, section=f"consultant-{review.id}"
            ),
            reference=matter.number if matter else None,
        )

    audit.record(
        db,
        action="consultant_review_returned",
        object_type="consultant_review",
        object_id=str(review.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=review.entity,
        after_state={"status": review.status},
    )
    return _for_caller(principal, _decorate(db, review))


@router.post("/consultant-reviews/{review_id}/assessment", response_model=ConsultantReviewOut)
def assess(
    review_id: uuid.UUID, payload: ConsultantAssessment, db: Db, principal: CurrentUser
) -> ConsultantReviewOut:
    """What Legal did with the comments.

    The guide says Legal assesses the comments and incorporates the appropriate
    amendments while maintaining the organisation's position. Writing down which
    were taken and which were not is what makes the second half of that sentence
    auditable rather than aspirational, and it is the record somebody reads in
    two years when the clause is argued about.
    """
    principal.require_role(*LEGAL)
    review = db.get(ConsultantReview, review_id)
    if review is None:
        raise NotFound(NOT_FOUND)
    if review.status == "requested":
        raise Conflict("Counsel has not come back on this yet.")

    review.assessment = payload.assessment
    review.assessed_at = datetime.now(UTC)
    review.assessed_by_id = uuid.UUID(principal.user_id)
    review.status = "assessed"
    db.flush()
    if _end_access_if_done(db, review):
        audit.record(
            db,
            action="consultant_access_ended",
            object_type="matter",
            object_id=str(review.matter_id),
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=review.entity,
            after_state={"consultant_id": str(review.consultant_id), "reason": "review assessed"},
        )

    audit.record(
        db,
        action="consultant_review_assessed",
        object_type="consultant_review",
        object_id=str(review.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=review.entity,
        after_state={"assessment": payload.assessment},
    )
    return _decorate(db, review)


@router.post("/consultant-reviews/{review_id}/extend", response_model=ConsultantReviewOut)
def extend_review(
    review_id: uuid.UUID, payload: ConsultantExtension, db: Db, principal: CurrentUser
) -> ConsultantReviewOut:
    """Give external counsel more time. Their access runs to the new date."""
    principal.require_role(*LEGAL)
    review = db.get(ConsultantReview, review_id)
    if review is None:
        raise NotFound(NOT_FOUND)
    assignment.ensure_assigned(db, principal, review.matter_id)
    if review.status == "assessed":
        raise Conflict("This review is finished, so there is nothing to extend.")
    today = date.today()
    if not today <= payload.due_date <= today + timedelta(days=MAX_REVIEW_DAYS):
        raise ValidationFailed(
            "The review cannot be extended.",
            {"due_date": f"Choose a date from today to {MAX_REVIEW_DAYS} days ahead."},
        )
    before = review.due_date
    review.due_date = payload.due_date
    _grant_until(
        db, review.matter_id, review.consultant_id, payload.due_date, principal, review.brief
    )
    audit.record(
        db,
        action="consultant_review_extended",
        object_type="consultant_review",
        object_id=str(review.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=review.entity,
        before_state={"due_date": before.isoformat() if before else None},
        after_state={"due_date": payload.due_date.isoformat(), "reason": payload.reason},
    )
    return _decorate(db, review)
