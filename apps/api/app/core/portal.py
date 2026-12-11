"""What a requester or an external party may reach, and in what shape.

Requesters and external counsel use the portal and the consultant page. Both
sit outside the legal department, so neither may see how Legal works a matter:
risk tier, rationales, owner reasoning, privacy flags, playbook positions,
internal remarks, other approvers' discussion, AI findings or content hashes.

Two controls do that. The route allow-list below refuses every endpoint the
portal does not call, so a Legal endpoint that a requester could read because
the row was theirs (their matter's findings, its approvals, its documents) is
no longer reachable at all. And the endpoints the portal does call answer
these callers with an explicit allow-list schema, so a field added to a Legal
schema later is never sent to them by default.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotFound
from app.core.security import Principal
from app.db.models.contract import Approval
from app.db.models.organisation import User
from app.domain.enums import ApprovalDecision, Role

PORTAL_ROLES = frozenset({Role.REQUESTER.value, Role.CONSULTANT.value})
LEGAL_ROLES = (Role.COUNSEL, Role.HEAD_OF_LEGAL)

SHARED_PREFIXES: tuple[str, ...] = ("/auth/", "/workspace/notifications")
REQUESTER_PREFIXES: tuple[str, ...] = (*SHARED_PREFIXES, "/requests")

PORTAL_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/approvals/awaiting"),
        ("POST", "/approvals/{approval_id}/decision"),
        ("GET", "/documents/{document_id}/download"),
        ("GET", "/contracts/mine"),
        ("GET", "/lifecycle/vocabulary"),
        ("POST", "/contracts/{contract_id}/evidence"),
        ("GET", "/contracts/{contract_id}/issues"),
        ("POST", "/contracts/{contract_id}/issues"),
        ("GET", "/contracts/{contract_id}/change-requests"),
        ("POST", "/contracts/{contract_id}/change-requests"),
        ("GET", "/assessments/form/dpia"),
        ("GET", "/assessments/mine"),
        ("POST", "/assessments/dpia"),
        ("POST", "/assessments/dpia/read-template"),
        ("POST", "/assessments/dpia/import"),
        ("GET", "/assessments/{assessment_id}"),
        ("PATCH", "/assessments/{assessment_id}/answers"),
        ("POST", "/assessments/{assessment_id}/submit"),
        ("GET", "/requests/drafts/{request_type_code}"),
        ("PUT", "/requests/drafts/{request_type_code}"),
        ("DELETE", "/requests/drafts/{request_type_code}"),
    }
)

CONSULTANT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/consultant-reviews/mine"),
        ("POST", "/consultant-reviews/{review_id}/comments"),
    }
)


ADMIN_PREFIXES: tuple[str, ...] = (
    *SHARED_PREFIXES,
    "/scim/",
    "/webhooks/",
    "/admin/",
    "/audit/",
    "/capabilities",
    "/users",
    "/organisations",
    "/retention",
    "/deletions",
    "/exports",
    "/connectors",
)

ADMIN_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/workspace/counts"),
        ("GET", "/reports/ai-quality"),
        ("POST", "/obligations/run-reminders"),
    }
)

ADMIN_NOT_LEGAL = (
    "Administrators run the platform and do not take legal actions. "
    "Ask the Legal team to do this."
)

ADMIN_NO_CONTENT = "Administrators run the platform and do not open matters or Legal content."


def technical_only(principal: Principal) -> bool:
    """An administrator with no role that carries legal or business authority."""
    if not principal.is_admin or principal.has_role(*LEGAL_ROLES):
        return False
    return set(principal.roles) <= {Role.ADMIN.value, Role.AUDITOR.value}


#: Matters and triage are Legal's working space. Management, Finance and
#: Procurement read reports and the documents sent to them, never the matter.
LEGAL_WORK_PREFIXES: tuple[str, ...] = ("/matters", "/triage")
INTERNAL_ROLES = (*LEGAL_ROLES, Role.AUDITOR, Role.CONSULTANT)


def business_only(principal: Principal) -> bool:
    """An account with no Legal, audit or external-counsel role."""
    return bool(principal.roles) and not principal.has_role(*INTERNAL_ROLES)


def admin_only(principal: Principal) -> bool:
    """An administrator and nothing else: they reach the technical screens only."""
    return bool(principal.roles) and set(principal.roles) == {Role.ADMIN.value}


def _admin_listed(method: str, path: str) -> bool:
    path = path.removeprefix("/api/v1")
    return _under(path, ADMIN_PREFIXES) or (method.upper(), path) in ADMIN_ROUTES


def admin_route_allowed(method: str, path: str) -> bool:
    if method.upper() in ("GET", "HEAD", "OPTIONS"):
        return True
    return _admin_listed(method, path)


def portal_only(principal: Principal) -> bool:
    """True for an account that holds no role beyond requester or consultant."""
    return bool(principal.roles) and set(principal.roles) <= PORTAL_ROLES


def is_legal(principal: Principal) -> bool:
    """Whether the caller reads Legal's full view of a record."""
    return principal.has_role(*LEGAL_ROLES)


def _under(path: str, prefixes: Iterable[str]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)


def portal_route_allowed(principal: Principal, method: str, path: str) -> bool:
    """``path`` is the route template, with or without the ``/api/v1`` prefix.

    A requester reaches the portal. External counsel reach only their reviews.
    """
    path = path.removeprefix("/api/v1")
    route = (method.upper(), path)
    if principal.has_role(Role.REQUESTER):
        if _under(path, REQUESTER_PREFIXES) or route in PORTAL_ROUTES:
            return True
    if principal.has_role(Role.CONSULTANT):
        if _under(path, SHARED_PREFIXES) or route in CONSULTANT_ROUTES:
            return True
    return False


def guard(principal: Principal, request: Request) -> Principal:
    """Refuse a portal account anything the portal does not use.

    A refusal reads as not found, the same answer a record outside the
    caller's reach gets, so it says nothing about what exists behind it.
    """
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    if admin_only(principal) and not _admin_listed(request.method, path):
        raise Forbidden(ADMIN_NO_CONTENT)
    if business_only(principal) and _under(path.removeprefix("/api/v1"), LEGAL_WORK_PREFIXES):
        raise NotFound("That was not found.")
    if technical_only(principal) and not admin_route_allowed(request.method, path):
        raise Forbidden(ADMIN_NOT_LEGAL)
    if not portal_only(principal):
        return principal
    if not portal_route_allowed(principal, request.method, path):
        raise NotFound("That was not found.")
    return principal


def shaped(model: type[BaseModel], value: Any) -> JSONResponse:
    """Answer with only the fields ``model`` lists, for one record or many."""
    if isinstance(value, Iterable) and not isinstance(value, (dict, BaseModel)):
        content = [_one(model, item) for item in value]
    else:
        content = _one(model, value)
    return JSONResponse(content=jsonable_encoder(content))


def _one(model: type[BaseModel], item: Any) -> Any:
    if isinstance(item, BaseModel):
        item = item.model_dump()
    return model.model_validate(item).model_dump(mode="json")


def ensure_waiting_document(
    db: Session, principal: Principal, document_id: uuid.UUID, message: str
) -> None:
    """A portal account may download a document only while it waits on them.

    The draft they were asked to confirm is the one file the portal offers.
    Everything else on their matter (the counterparty's paper, review copies,
    internal drafts) stays with Legal.
    """
    if not portal_only(principal):
        return
    caller = uuid.UUID(principal.user_id)
    for_whom = {caller} | set(
        db.execute(select(User.id).where(User.delegating_to(caller))).scalars()
    )
    waiting = db.execute(
        select(Approval.id).where(
            Approval.document_id == document_id,
            Approval.approver_id.in_(for_whom),
            Approval.decision == ApprovalDecision.PENDING.value,
            Approval.invalidated_by_event.is_(None),
        )
    ).first()
    if waiting is None:
        raise NotFound(message)
