"""Workspace navigation: what is waiting, and where a record lives.

Two questions the interface could not answer before. How much work is behind
each menu item, and where is the record I can already name. Both are read-only
and both go through the same row-level security as the screens they point at,
so neither can surface a matter the caller cannot open.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.core import access
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, NotFound
from app.db import search as like
from app.db.models.contract import Contract, ContractChangeRequest, ContractIssue, Obligation
from app.db.models.counterparty import Counterparty
from app.db.models.document import ReviewFinding
from app.db.models.governance import Assessment, Communication, ComplianceItem
from app.db.models.intake import Request as RequestRecord
from app.db.models.library import Template
from app.db.models.matter import Matter
from app.db.models.platform import Notification
from app.domain.enums import (
    AssessmentStage,
    MatterState,
    ObligationStatus,
    Role,
)
from app.domain.lifecycle import ISSUE_SETTLED
from app.schemas.workspace import (
    NavCounts,
    NotificationOut,
    NotificationPage,
    SearchHit,
    SearchResults,
)
from app.services import notifications

router = APIRouter(prefix="/workspace", tags=["workspace"])

LEGAL = (Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)

OPEN_MATTER_STATES = [
    MatterState.ACCEPTED.value,
    MatterState.DRAFTING.value,
    MatterState.IN_REVIEW.value,
    MatterState.ESCALATED.value,
    MatterState.IN_APPROVAL.value,
    MatterState.AWAITING_SIGNATURE.value,
    MatterState.ON_HOLD.value,
]

TRIAGE_STATES = [MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value]

CLOSED_ASSESSMENT_STAGES = [AssessmentStage.CLOSED.value]


def _count(db, stmt) -> int:
    return int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0)


def _compliance_due(db, entity: str, today: date) -> int:
    """Filings due soon or already overdue.

    The window is a share of each filing's own cycle rather than a flat number
    of days, so it has to be worked out per row. The table holds one entry per
    statutory duty the organisation has, which is tens of rows, not thousands.
    """
    due = 0
    for item in db.execute(
        select(ComplianceItem).where(
            ComplianceItem.entity == entity,
            ComplianceItem.status == "open",
            ComplianceItem.next_due_date.is_not(None),
        )
    ).scalars():
        if (item.next_due_date - today).days <= item.due_soon_days:
            due += 1
    return due


@router.get("/counts")
def nav_counts(
    db: Db, principal: CurrentUser, entity: WorkingEntity, include_non_live: bool = False
) -> NavCounts:
    """What is waiting behind each menu item, for this entity.

    A badge answers "is there work here" without a visit, so every count is
    work outstanding rather than a total. A screen showing 248 records tells
    nobody anything; a screen showing 12 awaiting a decision does.
    """
    if not principal.has_role(*LEGAL):
        return NavCounts()

    today = date.today()

    live_matters = select(Matter.id).where(Matter.record_class == "live")
    live_contracts = select(Contract.id).where(Contract.record_class == "live")

    open_matters = select(Matter.id).where(
        Matter.entity == entity, Matter.status.in_(OPEN_MATTER_STATES)
    )
    triage_stmt = select(RequestRecord.id).where(
        RequestRecord.entity == entity, RequestRecord.status.in_(TRIAGE_STATES)
    )
    review_stmt = (
        select(ReviewFinding.id)
        .join(Matter, Matter.id == ReviewFinding.matter_id)
        .where(Matter.entity == entity, ReviewFinding.decision == "pending")
    )
    obligations_stmt = select(Obligation.id).where(
        Obligation.entity == entity,
        Obligation.status.in_([ObligationStatus.PROPOSED.value, ObligationStatus.OPEN.value]),
    )
    lifecycle_stmt = select(ContractIssue.id).where(
        ContractIssue.entity == entity,
        ContractIssue.status.notin_(list(ISSUE_SETTLED)),
    )
    if not include_non_live:
        open_matters = open_matters.where(Matter.record_class == "live")
        triage_stmt = triage_stmt.where(RequestRecord.record_class == "live")
        review_stmt = review_stmt.where(Matter.record_class == "live")
        obligations_stmt = obligations_stmt.where(
            or_(
                Obligation.matter_id.in_(live_matters),
                Obligation.matter_id.is_(None),
            )
        )
        lifecycle_stmt = lifecycle_stmt.where(ContractIssue.contract_id.in_(live_contracts))

    return NavCounts(
        triage=_count(db, triage_stmt),
        matters=_count(db, open_matters),
        review=_count(db, review_stmt),
        obligations=_count(db, obligations_stmt),
        inbox=_count(
            db,
            select(Communication.id).where(
                Communication.entity == entity, Communication.handled.is_(False)
            ),
        ),
        assessments=_count(
            db,
            select(Assessment.id).where(
                Assessment.entity == entity,
                Assessment.stage.notin_(CLOSED_ASSESSMENT_STAGES),
            ),
        ),
        compliance=_compliance_due(db, entity, today),
        # An issue nobody has settled and a change nobody has determined are
        # both somebody in Legal not having answered yet.
        lifecycle=_count(db, lifecycle_stmt)
        + _count(
            db,
            select(ContractChangeRequest.id).where(
                ContractChangeRequest.entity == entity,
                ContractChangeRequest.decision == "pending",
                *(
                    []
                    if include_non_live
                    else [ContractChangeRequest.contract_id.in_(live_contracts)]
                ),
            ),
        ),
    )


UNAVAILABLE = "A record is no longer available to you"


def _present(db, principal, row: Notification) -> NotificationOut:
    """One notification as its recipient may see it now.

    Access is checked again on every listing, because it can change after the
    notification was written. A record the person can no longer open keeps its
    place in the bell but loses its title, body, reference and link, so the
    bell never discloses what the record's own page would refuse.
    """
    out = NotificationOut.model_validate(row)
    if not access.can_open_target(db, principal, row.target_type, row.target_id):
        return out.model_copy(
            update={
                "title": UNAVAILABLE,
                "body": None,
                "reference": None,
                "href": None,
                "tab": None,
                "section": None,
                "available": False,
            }
        )
    update: dict = {"outstanding": row.action_required and row.resolved_at is None}
    target = notifications.current_target(db, row)
    if target is not None and target.type != row.target_type:
        update |= {"href": target.href, "target_type": target.type, "tab": None, "section": None}
    return out.model_copy(update=update)


def _mine(principal, entity) -> tuple:
    return (
        Notification.recipient_id == uuid.UUID(principal.user_id),
        Notification.entity == entity,
        Notification.dismissed_at.is_(None),
    )


@router.get("/notifications")
def list_notifications(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=30, le=100),
) -> NotificationPage:
    """This person's notifications in this organisation.

    Work still waiting on them comes first and stays there, read or not, until
    the action behind it is done. The rest follows, newest first. Row-level
    security narrows the table to the recipient, so the filter here is a
    convenience rather than the control.
    """
    scope = _mine(principal, entity)
    waiting = Notification.action_required.is_(True) & Notification.resolved_at.is_(None)

    pinned = list(
        db.execute(
            select(Notification).where(*scope, waiting).order_by(Notification.created_at.desc())
        ).scalars()
    )
    rest_stmt = select(Notification).where(*scope, ~waiting)
    if unread_only:
        rest_stmt = rest_stmt.where(Notification.read_at.is_(None))
    rest = list(
        db.execute(rest_stmt.order_by(Notification.created_at.desc()).limit(limit)).scalars()
    )

    shown = [_present(db, principal, row) for row in pinned + rest]
    shown.sort(key=lambda item: not item.outstanding)
    unread = _count(db, select(Notification.id).where(*scope, Notification.read_at.is_(None)))
    return NotificationPage(
        unread=unread,
        outstanding=sum(1 for item in shown if item.outstanding),
        notifications=shown,
    )


def _own(db, principal, notification_id: uuid.UUID) -> Notification:
    record = db.get(Notification, notification_id)
    if record is None or str(record.recipient_id) != principal.user_id:
        # Absent rather than forbidden. Confirming that somebody else's
        # notification exists is itself a disclosure.
        raise NotFound("That notification was not found.")
    return record


@router.post("/notifications/{notification_id}/read")
def mark_read(
    notification_id: uuid.UUID, db: Db, principal: CurrentUser
) -> NotificationOut:
    """Called by the page the notification opened, once that page has loaded.

    The answer says whether the record is still there for this person, so the
    page can show a plain fallback rather than a bare refusal.
    """
    record = _own(db, principal, notification_id)
    if record.read_at is None:
        record.read_at = datetime.now(UTC)
    db.flush()
    return _present(db, principal, record)


@router.post("/notifications/{notification_id}/dismiss")
def dismiss(notification_id: uuid.UUID, db: Db, principal: CurrentUser) -> NotificationOut:
    """Put an informational notification away. Work still waiting cannot be."""
    record = _own(db, principal, notification_id)
    if record.action_required and record.resolved_at is None:
        raise Conflict(
            "This one stays until the work behind it is done. It can be marked read."
        )
    now = datetime.now(UTC)
    record.read_at = record.read_at or now
    record.dismissed_at = now
    db.flush()
    return _present(db, principal, record)


@router.post("/notifications/read-all")
def mark_all_read(db: Db, principal: CurrentUser, entity: WorkingEntity) -> NotificationPage:
    """Mark the bell read for this organisation only.

    Entity-scoped on purpose. Work still waiting stays pinned: reading about it
    is not doing it.
    """
    now = datetime.now(UTC)
    rows = list(
        db.execute(
            select(Notification).where(
                *_mine(principal, entity), Notification.read_at.is_(None)
            )
        ).scalars()
    )
    for row in rows:
        row.read_at = now
    db.flush()
    return list_notifications(db, principal, entity, False, 30)


def _like(term: str) -> str:
    return like.contains(term.lower())


@router.get("/search")
def search(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    q: str = Query(min_length=2, max_length=120),
    limit: int = Query(default=6, le=20),
) -> SearchResults:
    """Find a record the caller can already name.

    Deliberately not the grounded answer that Ask memory gives. This resolves
    an identifier or a name to the screen that holds it, and states nothing
    about the record beyond what the list screens already show. Row-level
    security applies, so a restricted matter the caller is not named on is
    absent rather than redacted.
    """
    principal.require_role(*LEGAL)
    term = _like(q.strip())
    hits: list[SearchHit] = []

    for matter in db.execute(
        select(Matter)
        .where(
            Matter.entity == entity,
            or_(
                func.lower(Matter.number).like(term, escape="\\"),
                func.lower(Matter.title).like(term, escape="\\"),
            ),
        )
        .order_by(Matter.created_at.desc())
        .limit(limit)
    ).scalars():
        hits.append(
            SearchHit(
                kind="matter",
                label=matter.title,
                reference=matter.number,
                detail=matter.status.replace("_", " "),
                href=f"/workspace/matters/{matter.id}",
            )
        )

    for record in db.execute(
        select(RequestRecord)
        .where(
            RequestRecord.entity == entity,
            or_(
                func.lower(RequestRecord.reference).like(term, escape="\\"),
                func.lower(RequestRecord.subject).like(term, escape="\\"),
            ),
        )
        .order_by(RequestRecord.created_at.desc())
        .limit(limit)
    ).scalars():
        hits.append(
            SearchHit(
                kind="request",
                label=record.subject,
                reference=record.reference,
                detail=record.status.replace("_", " "),
                href="/workspace/triage",
            )
        )

    for contract in db.execute(
        select(Contract)
        .where(
            Contract.entity == entity,
            or_(
                func.lower(Contract.reference).like(term, escape="\\"),
                func.lower(Contract.agreement_type).like(term, escape="\\"),
            ),
        )
        .order_by(Contract.created_at.desc())
        .limit(limit)
    ).scalars():
        hits.append(
            SearchHit(
                kind="contract",
                label=contract.agreement_type.replace("_", " "),
                reference=contract.reference,
                detail="executed" if contract.authoritative else "not executed",
                href="/workspace/archive",
            )
        )

    for template in db.execute(
        select(Template)
        .where(
            or_(
                func.lower(Template.code).like(term, escape="\\"),
                func.lower(Template.name).like(term, escape="\\"),
            ),
            Template.retired_at.is_(None),
        )
        .order_by(Template.code)
        .limit(limit)
    ).scalars():
        if entity not in (template.entity_applicability or []):
            continue
        hits.append(
            SearchHit(
                kind="template",
                label=template.name,
                reference=template.code,
                detail=template.agreement_type.replace("_", " "),
                href=f"/workspace/library/{template.code}",
            )
        )

    for party in db.execute(
        select(Counterparty)
        .where(
            or_(
                func.lower(Counterparty.reference).like(term, escape="\\"),
                func.lower(Counterparty.legal_name).like(term, escape="\\"),
            )
        )
        .order_by(Counterparty.legal_name)
        .limit(limit)
    ).scalars():
        hits.append(
            SearchHit(
                kind="counterparty",
                label=party.legal_name,
                reference=party.reference,
                detail=party.jurisdiction,
                href="/workspace/counterparties",
            )
        )

    for obligation in db.execute(
        select(Obligation)
        .where(
            Obligation.entity == entity,
            or_(
                func.lower(Obligation.reference).like(term, escape="\\"),
                func.lower(Obligation.name).like(term, escape="\\"),
            ),
        )
        .order_by(Obligation.due_date.asc().nulls_last())
        .limit(limit)
    ).scalars():
        hits.append(
            SearchHit(
                kind="obligation",
                label=obligation.name,
                reference=obligation.reference,
                detail=obligation.status.replace("_", " "),
                href="/workspace/obligations",
            )
        )

    return SearchResults(query=q, hits=hits, searched_at=datetime.now(UTC))
