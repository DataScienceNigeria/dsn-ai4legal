"""A Legal Associate changes only the matters assigned to them.

Every Legal Associate reads the entity's unrestricted matters, so cover and
triage work across the team. Changing one is the assigned lawyer's, or the
Head of Legal's, or whoever the assigned lawyer has delegated to. The check
runs before the endpoint, from the identifiers in the path, so each route
opts in with one line and none can forget the matter it acts on.
"""

from __future__ import annotations

import uuid

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, Db
from app.core.errors import Forbidden
from app.core.security import Principal
from app.db.models.contract import Contract, Obligation
from app.db.models.document import Document, ReviewFinding
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.domain.enums import Role

NOT_ASSIGNED = (
    "Only the lawyer assigned to this matter or the Head of Legal can change it. "
    "Ask the Head of Legal to assign it to you."
)

_PATH_MODELS = (
    ("matter_id", None),
    ("document_id", Document),
    ("contract_id", Contract),
    ("finding_id", ReviewFinding),
    ("obligation_id", Obligation),
)


def bound(principal: Principal) -> bool:
    """Whether the assignment rule applies to this caller at all."""
    return principal.has_role(Role.COUNSEL) and not principal.is_head_of_legal


def ensure_assigned(db: Session, principal: Principal, matter_id: uuid.UUID | None) -> None:
    if matter_id is None or not bound(principal):
        return
    matter = db.get(Matter, matter_id)
    if matter is None:
        return
    lawyer = matter.responsible_lawyer_id
    if lawyer is not None and str(lawyer) == principal.user_id:
        return
    if lawyer is not None:
        assigned = db.get(User, lawyer)
        if assigned is not None and str(assigned.active_delegate_id or "") == principal.user_id:
            return
    raise Forbidden(NOT_ASSIGNED)


def _matter_from_path(db: Session, params: dict) -> uuid.UUID | None:
    for name, model in _PATH_MODELS:
        raw = params.get(name)
        if raw is None:
            continue
        try:
            key = uuid.UUID(str(raw))
        except ValueError:
            return None
        if model is None:
            return key
        record = db.get(model, key)
        return getattr(record, "matter_id", None) if record is not None else None
    return None


def _assigned(request: Request, db: Db, principal: CurrentUser) -> None:
    if bound(principal):
        ensure_assigned(db, principal, _matter_from_path(db, request.path_params))


Assigned = Depends(_assigned)
