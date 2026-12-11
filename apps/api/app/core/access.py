"""Which records inside an entity a caller may read.

Row-level security separates the entities and hides restricted matters. It
does not separate people inside an entity: a requester in DSN could list and
download every agreement DSN holds, which is the whole legal portfolio and not
theirs to read. The rule here is the one the portal already states for
``/requests/mine`` and ``/contracts/mine``, applied to the shared endpoints.

Legal staff read the entity's portfolio. An auditor reads the matters an open
audit engagement covers. Management reads reports and the agreements they are
party to. Administrators run the platform and see no matter content. A
consultant reads the portfolio too, because row-level security already narrows
them to the matters they are named on. Everyone else
reads what they are party to: a matter they asked for, own, are named on or
have an approval step on (their own or one delegated to them), the agreement
that matter produced or that they own, and the documents and obligations that
hang off those.

A record outside that is answered with 404, not 403, so the response does not
confirm that it exists.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Select, and_, any_, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.core.security import Principal
from app.db.models.contract import Approval, Contract, Obligation
from app.db.models.document import Document
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import AuditEngagement, Matter, MatterAccess
from app.db.models.organisation import User
from app.domain.enums import Role

#: Roles that read the entity's whole portfolio.
PORTFOLIO_ROLES: tuple[Role, ...] = (
    Role.COUNSEL,
    Role.HEAD_OF_LEGAL,
    Role.CONSULTANT,
)


def sees_portfolio(principal: Principal) -> bool:
    return principal.has_role(*PORTFOLIO_ROLES)


def _me(principal: Principal) -> uuid.UUID:
    return uuid.UUID(principal.user_id)


def in_engagement(me: uuid.UUID):
    """A matter inside one of this auditor's open engagements."""
    return (
        select(AuditEngagement.id)
        .where(
            AuditEngagement.auditor_id == me,
            AuditEngagement.live(),
            AuditEngagement.entity == Matter.entity,
            or_(
                and_(
                    Matter.id == any_(AuditEngagement.matter_ids),
                    or_(Matter.restricted.is_(False), AuditEngagement.includes_restricted),
                ),
                and_(
                    func.cardinality(AuditEngagement.matter_ids) == 0,
                    Matter.restricted.is_(False),
                    func.date(Matter.created_at).between(
                        AuditEngagement.period_from, AuditEngagement.period_to
                    ),
                ),
            ),
        )
        .exists()
    )


def matters_of(principal: Principal) -> Select:
    """The ids of the matters the caller is party to."""
    me = _me(principal)
    acting_for = select(User.id).where(or_(User.id == me, User.delegating_to(me)))
    audited = [in_engagement(me)] if principal.has_role(Role.AUDITOR) else []
    return select(Matter.id).where(
        or_(
            *audited,
            Matter.requester_id == me,
            Matter.business_owner_id == me,
            Matter.responsible_lawyer_id == me,
            Matter.request_id.in_(
                select(RequestRecord.id).where(RequestRecord.requester_id == me)
            ),
            Matter.id.in_(
                select(MatterAccess.matter_id).where(
                    MatterAccess.user_id == me, MatterAccess.live()
                )
            ),
            Matter.id.in_(
                select(Approval.matter_id).where(Approval.approver_id.in_(acting_for))
            ),
        )
    )


def contracts_of(principal: Principal) -> Select:
    """The ids of the agreements the caller is party to."""
    return select(Contract.id).where(
        or_(
            Contract.contract_owner_id == _me(principal),
            Contract.matter_id.in_(matters_of(principal)),
        )
    )


def scope_matters(stmt: Select, principal: Principal) -> Select:
    if sees_portfolio(principal):
        return stmt
    return stmt.where(Matter.id.in_(matters_of(principal)))


def scope_contracts(stmt: Select, principal: Principal) -> Select:
    if sees_portfolio(principal):
        return stmt
    return stmt.where(Contract.id.in_(contracts_of(principal)))


def scope_obligations(stmt: Select, principal: Principal) -> Select:
    if sees_portfolio(principal):
        return stmt
    return stmt.where(
        or_(
            Obligation.owner_id == _me(principal),
            Obligation.matter_id.in_(matters_of(principal)),
            Obligation.contract_id.in_(contracts_of(principal)),
        )
    )


def _matter_visible(db: Session, principal: Principal, matter_id: uuid.UUID) -> bool:
    return (
        db.execute(matters_of(principal).where(Matter.id == matter_id)).first() is not None
    )


def _contract_visible(db: Session, principal: Principal, contract_id: uuid.UUID) -> bool:
    return (
        db.execute(contracts_of(principal).where(Contract.id == contract_id)).first()
        is not None
    )


def ensure_matter(db: Session, principal: Principal, matter: Matter, message: str) -> None:
    if sees_portfolio(principal) or _matter_visible(db, principal, matter.id):
        return
    raise NotFound(message)


def ensure_contract(
    db: Session, principal: Principal, contract: Contract, message: str
) -> None:
    if sees_portfolio(principal) or _contract_visible(db, principal, contract.id):
        return
    raise NotFound(message)


def ensure_document(
    db: Session, principal: Principal, document: Document, message: str
) -> None:
    if sees_portfolio(principal):
        return
    if document.matter_id and _matter_visible(db, principal, document.matter_id):
        return
    if document.contract_id and _contract_visible(db, principal, document.contract_id):
        return
    if (
        document.matter_id is None
        and document.contract_id is None
        and document.generated_by_id is not None
        and str(document.generated_by_id) == principal.user_id
    ):
        return
    if _delegated_to_sign(db, principal, document):
        return
    raise NotFound(message)


def _delegated_to_sign(db: Session, principal: Principal, document: Document) -> bool:
    from app.db.models.matter import SigningDelegation

    return (
        db.execute(
            select(SigningDelegation.id).where(
                SigningDelegation.document_id == document.id,
                SigningDelegation.document_hash == document.content_hash,
                SigningDelegation.delegate_id == _me(principal),
                SigningDelegation.live(),
            )
        ).first()
        is not None
    )


LEGAL_ROLES = (Role.COUNSEL, Role.HEAD_OF_LEGAL)
LEGAL_READ_ROLES = LEGAL_ROLES


def _matter_open(db: Session, principal: Principal, matter_id: uuid.UUID) -> bool:
    if db.get(Matter, matter_id) is None:
        return False
    return sees_portfolio(principal) or _matter_visible(db, principal, matter_id)


def _contract_open(db: Session, principal: Principal, contract_id: uuid.UUID) -> bool:
    if db.get(Contract, contract_id) is None:
        return False
    return sees_portfolio(principal) or _contract_visible(db, principal, contract_id)


def _request_open(db: Session, principal: Principal, request_id: uuid.UUID, portal: bool) -> bool:
    record = db.get(RequestRecord, request_id)
    if record is None:
        return False
    if portal and str(record.requester_id) == principal.user_id:
        return True
    return principal.has_role(*LEGAL_READ_ROLES)


def _assessment_open(
    db: Session, principal: Principal, assessment_id: uuid.UUID, portal: bool
) -> bool:
    from app.db.models.governance import Assessment

    record = db.get(Assessment, assessment_id)
    if record is None:
        return False
    if portal and str(record.raised_by_id) == principal.user_id:
        return True
    return principal.has_role(*LEGAL_READ_ROLES)


def _approval_open(db: Session, principal: Principal, approval_id: uuid.UUID) -> bool:
    approval = db.get(Approval, approval_id)
    if approval is None:
        return False
    if str(approval.approver_id) == principal.user_id:
        return True
    return _matter_open(db, principal, approval.matter_id)


def _consultant_review_open(db: Session, principal: Principal, review_id: uuid.UUID) -> bool:
    from app.db.models.matter import ConsultantReview

    review = db.get(ConsultantReview, review_id)
    if review is None:
        return False
    return str(review.consultant_id) == principal.user_id


def _library_open(db: Session, principal: Principal, model, version_id: uuid.UUID) -> bool:
    """A retired clause or template is no longer on the library page a link opens."""
    from app.db.models.library import Clause, Template

    if not principal.has_role(*LEGAL_READ_ROLES):
        return False
    version = db.get(model, version_id)
    if version is None:
        return False
    parent = (
        db.get(Template, version.template_id)
        if hasattr(version, "template_id")
        else db.get(Clause, version.clause_id)
    )
    return parent is not None and parent.retired_at is None


def can_open_target(
    db: Session, principal: Principal, target_type: str | None, target_id: uuid.UUID | None
) -> bool:
    """Whether the person can still open what a notification points at.

    A notification with no stored target predates targets and keeps its link.
    Every other kind is answered by the same rule the record's own page uses,
    so a bell never shows what the page would refuse.
    """
    if target_type is None or target_id is None:
        return True
    from app.db.models.library import ClauseVersion, TemplateVersion

    checks = {
        "matter": lambda: _matter_open(db, principal, target_id),
        "matter_review": lambda: principal.has_role(*LEGAL_READ_ROLES)
        and _matter_open(db, principal, target_id),
        "request": lambda: _request_open(db, principal, target_id, portal=False),
        "portal_request": lambda: _request_open(db, principal, target_id, portal=True),
        "portal_draft": lambda: _request_open(db, principal, target_id, portal=True),
        "assessment": lambda: _assessment_open(db, principal, target_id, portal=False),
        "portal_assessment": lambda: _assessment_open(db, principal, target_id, portal=True),
        "contract": lambda: _contract_open(db, principal, target_id),
        "portal_contract": lambda: _contract_open(db, principal, target_id),
        "approval": lambda: _approval_open(db, principal, target_id),
        "consultant_review": lambda: _consultant_review_open(db, principal, target_id),
        "clause_version": lambda: _library_open(db, principal, ClauseVersion, target_id),
        "template_version": lambda: _library_open(db, principal, TemplateVersion, target_id),
    }
    check = checks.get(target_type)
    return bool(check and check())
