"""Open proposals on a clause or template, and the ways past one.

Only one proposal may be open on a clause, a clause variant or a template at
a time, so two people never publish over each other. When a second person
wants a change, they are shown the open proposal and can add their change to
it, withdraw it (their own, or with a reason if they lead the team), or, with
Head of Legal or admin authority and a reason, replace it with a new one.
Nothing is deleted: a withdrawn or replaced proposal is kept with who closed it
and why, and its proposer is told.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core import audit
from app.core.errors import Conflict, Forbidden, ProposalOpen, ValidationFailed
from app.core.security import Principal
from app.db.models.library import ClauseVersion, TemplateVersion
from app.db.models.organisation import User
from app.domain.enums import Role, VersionStatus
from app.services import notifications

PROPOSAL_ROLES = (Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
OVERRIDE_ROLES = (Role.HEAD_OF_LEGAL, Role.ADMIN)
REASON_MIN = 3
REASON_MAX = 500
SUMMARY_MAX = 1000


@dataclass(frozen=True)
class Item:
    """The clause, clause variant or template a proposal belongs to."""

    kind: str
    code: str
    name: str
    page_key: str

    @property
    def href(self) -> str:
        return self.link_for(None).href

    def link_for(self, draft) -> notifications.Target:
        route = "template_version" if self.kind == "template" else "clause_version"
        draft_id = draft.id if draft is not None else uuid.UUID(int=0)
        return notifications.Target(route, draft_id, key=self.page_key)


def open_draft(versions) -> ClauseVersion | TemplateVersion | None:
    return next((v for v in versions if v.status == VersionStatus.DRAFT.value), None)


def checked_reason(reason: str | None, field: str = "reason") -> str:
    text = (reason or "").strip()
    if len(text) < REASON_MIN:
        raise ValidationFailed(
            "Give a reason.", {field: f"Say why, at least {REASON_MIN} characters."}
        )
    if len(text) > REASON_MAX:
        raise ValidationFailed(
            "The reason is too long.", {field: f"Keep the reason to {REASON_MAX} characters."}
        )
    return text


def checked_summary(summary: str | None) -> str:
    text = (summary or "").strip()
    if not text:
        raise ValidationFailed(
            "The change has problems.", {"change_summary": "Say what changes and why."}
        )
    if len(text) > SUMMARY_MAX:
        raise ValidationFailed(
            "The change has problems.",
            {"change_summary": f"Keep the summary to {SUMMARY_MAX} characters."},
        )
    return text


def _person(db: Session, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    return user.name if user else None


def _base_reference(db: Session, draft) -> str | None:
    if draft.supersedes_id is None:
        return None
    base = db.get(type(draft), draft.supersedes_id)
    return base.reference if base else None


def _yours(draft, principal: Principal) -> bool:
    return draft.proposed_by_id is not None and str(draft.proposed_by_id) == principal.user_id


def describe(db: Session, item: Item, draft, principal: Principal) -> dict:
    yours = _yours(draft, principal)
    lead = principal.has_role(*OVERRIDE_ROLES)
    legal = principal.has_role(*PROPOSAL_ROLES)
    return {
        "kind": item.kind,
        "code": item.code,
        "reference": draft.reference,
        "status": draft.status,
        "proposed_by_id": str(draft.proposed_by_id) if draft.proposed_by_id else None,
        "proposed_by": _person(db, draft.proposed_by_id),
        "created_at": draft.created_at.isoformat(),
        "change_summary": draft.change_summary or draft.provenance,
        "base_reference": _base_reference(db, draft),
        "href": item.href,
        "yours": yours,
        "can_add": legal,
        "can_withdraw": legal and (yours or lead),
        "withdraw_needs_reason": not yours,
        "can_replace": lead,
        "wording": _wording(draft),
    }


def _wording(draft) -> dict | None:
    if not isinstance(draft, ClauseVersion):
        return None
    return {
        "house_position": draft.house_position,
        "standard_position": draft.standard_position,
        "unacceptable_position": draft.unacceptable_position,
        "fallbacks": draft.fallbacks or [],
    }


def refuse_while_open(db: Session, item: Item, draft, principal: Principal) -> None:
    owner = _person(db, draft.proposed_by_id) or "another member of the legal team"
    raise ProposalOpen(
        f"{item.name} already has an open proposal, {draft.reference}, from {owner}. "
        "Add your change to it, ask for it to be withdrawn, or ask Head of Legal to "
        "replace it.",
        describe(db, item, draft, principal),
    )


def _notify(
    db: Session,
    draft,
    principal: Principal,
    entity: str,
    kind: str,
    title: str,
    body: str | None,
    item: Item,
) -> None:
    if draft.proposed_by_id is None or _yours(draft, principal):
        return
    notifications.raise_in_app(
        db,
        recipient_id=draft.proposed_by_id,
        entity=entity,
        kind=kind,
        title=title,
        body=(body or "")[:400] or None,
        target=item.link_for(draft),
        reference=draft.reference,
    )


def _object_type(draft) -> str:
    return "clause_version" if isinstance(draft, ClauseVersion) else "template_version"


def record_addition(
    db: Session,
    item: Item,
    draft,
    principal: Principal,
    entity: str,
    summary: str,
    detail: dict | None = None,
) -> None:
    audit.record(
        db,
        action="proposal_change_added",
        object_type=_object_type(draft),
        object_id=draft.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"summary": summary, **(detail or {})},
    )
    _notify(
        db,
        draft,
        principal,
        entity,
        "proposal_change_added",
        f"{principal.name} added a change to {draft.reference}",
        summary,
        item,
    )


def append_summary(draft, principal: Principal, summary: str) -> None:
    previous = draft.change_summary or draft.provenance or ""
    addition = f"{principal.name}: {summary}"
    draft.change_summary = f"{previous}\n\n{addition}".strip() if previous else addition


def require_open(draft) -> None:
    if draft.status != VersionStatus.DRAFT.value:
        raise Conflict(
            f"{draft.reference} is no longer open, it is {draft.status}. "
            "Reload the page to see the current proposal."
        )


def withdraw(
    db: Session, item: Item, draft, principal: Principal, entity: str, reason: str | None
) -> None:
    require_open(draft)
    principal.require_role(*PROPOSAL_ROLES)
    if _yours(draft, principal):
        text = (reason or "").strip()[:REASON_MAX] or None
    else:
        if not principal.has_role(*OVERRIDE_ROLES):
            raise Forbidden(
                f"Only the person who proposed {draft.reference}, Head of Legal or an admin "
                "can withdraw it."
            )
        text = checked_reason(reason)
    draft.status = VersionStatus.WITHDRAWN.value
    draft.closed_by_id = uuid.UUID(principal.user_id)
    draft.closed_reason = text
    audit.record(
        db,
        action="version_rejected",
        object_type=_object_type(draft),
        object_id=draft.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state={"status": VersionStatus.DRAFT.value},
        after_state={"status": VersionStatus.WITHDRAWN.value, "reason": text},
    )
    _notify(
        db,
        draft,
        principal,
        entity,
        "proposal_withdrawn",
        f"{principal.name} withdrew your proposal {draft.reference}",
        text,
        item,
    )


def replacement_reason(item: Item, draft, payload, principal: Principal) -> str:
    """Check a request to replace the open proposal, and return its reason."""
    if not principal.has_role(*OVERRIDE_ROLES):
        raise Forbidden(
            f"Only Head of Legal or an admin can replace {draft.reference} with a new "
            "proposal. Add your change to it instead."
        )
    if payload.replaces != draft.reference:
        raise Conflict(
            f"The open proposal on {item.name} is now {draft.reference}. "
            "Reload the page and check it before replacing it."
        )
    return checked_reason(payload.replace_reason, "replace_reason")


def close_as_replaced(
    db: Session, item: Item, draft, replacement, principal: Principal, entity: str, reason: str
) -> None:
    draft.status = VersionStatus.SUPERSEDED.value
    draft.closed_by_id = uuid.UUID(principal.user_id)
    draft.closed_reason = reason
    draft.replaced_by_id = replacement.id
    audit.record(
        db,
        action="proposal_replaced",
        object_type=_object_type(draft),
        object_id=draft.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state={"status": VersionStatus.DRAFT.value},
        after_state={
            "status": VersionStatus.SUPERSEDED.value,
            "replaced_by": replacement.reference,
            "reason": reason,
        },
    )
    _notify(
        db,
        draft,
        principal,
        entity,
        "proposal_replaced",
        f"{principal.name} replaced your proposal {draft.reference} with {replacement.reference}",
        reason,
        item,
    )


def gate(db: Session, item: Item, draft, payload, principal: Principal) -> str | None:
    """Refuse a new proposal while one is open, unless it replaces it.

    Returns the reason for replacing, when the caller is replacing the open
    proposal, so it can be closed once the new one exists.
    """
    if draft is None:
        return None
    if not payload.replaces:
        refuse_while_open(db, item, draft, principal)
    return replacement_reason(item, draft, payload, principal)
