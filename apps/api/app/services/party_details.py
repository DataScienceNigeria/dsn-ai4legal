"""Counterparty identity on drafts and executed agreements, blocker 13.

A draft names the other party from the register at the moment it is generated.
When the register's legal name, registration number or address changes under a
live draft, the draft may name the wrong party, so it is flagged and the
approvals on it stop counting. An executed agreement keeps its own fixed copy of
the party details, so a later register edit never rewrites who signed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Refused
from app.db.models.contract import Approval, Contract
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.domain.enums import ApprovalDecision, DocumentType, MatterState

IDENTITY_FIELDS = ("legal_name", "registration_number", "registered_address")
FIELD_LABELS = {
    "legal_name": "legal name",
    "registration_number": "registration number",
    "registered_address": "registered address",
}
CLOSED_STATES = frozenset(
    {
        MatterState.EXECUTED.value,
        MatterState.ACTIVE.value,
        MatterState.AMENDED.value,
        MatterState.EXPIRED.value,
        MatterState.TERMINATED.value,
        MatterState.ARCHIVED.value,
        MatterState.CLOSED_WITHOUT_MATTER.value,
    }
)
NO_COUNTERPARTY = (
    "Link a counterparty from the register before drafting. Legal links it on "
    "the triage page or the matter page."
)


def require_linked_counterparty(matter: Matter) -> None:
    if matter.counterparty_id is None:
        raise Refused(NO_COUNTERPARTY)


def _address(addresses: list[dict] | None) -> str | None:
    from app.api.v1.counterparties import registered_address

    return registered_address(addresses)


def identity(counterparty: Counterparty) -> dict:
    return {
        "legal_name": counterparty.legal_name,
        "registration_number": counterparty.registration_number,
        "registered_address": _address(counterparty.addresses),
    }


def changed_fields(before: dict, after: dict) -> list[str]:
    return [
        field
        for field in IDENTITY_FIELDS
        if field in after and before.get(field) != after[field]
    ]


def current_drafts(session: Session, counterparty_id: uuid.UUID) -> list[tuple[Matter, Document]]:
    """The latest editable draft of each open matter with this counterparty."""
    matters = session.execute(
        select(Matter).where(
            Matter.counterparty_id == counterparty_id,
            Matter.status.not_in(CLOSED_STATES),
        )
    ).scalars().all()
    found: list[tuple[Matter, Document]] = []
    for matter in matters:
        draft = session.execute(
            select(Document)
            .where(
                Document.matter_id == matter.id,
                Document.document_type.in_(
                    [DocumentType.DRAFT.value, DocumentType.REDLINE.value]
                ),
                Document.immutable.is_(False),
            )
            .order_by(Document.version.desc(), Document.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if draft is not None:
            found.append((matter, draft))
    return found


def _live_approvals(session: Session, draft: Document) -> list[Approval]:
    return list(
        session.execute(
            select(Approval).where(
                Approval.matter_id == draft.matter_id,
                Approval.document_hash == draft.content_hash,
                Approval.decision.in_(
                    [ApprovalDecision.PENDING.value, ApprovalDecision.APPROVED.value]
                ),
            )
        ).scalars()
    )


def impact(session: Session, counterparty: Counterparty, fields: list[str]) -> dict:
    """What a change to these identity fields would touch, without touching it."""
    open_matters = session.execute(
        select(Matter.id, Matter.number).where(
            Matter.counterparty_id == counterparty.id,
            Matter.status.not_in(CLOSED_STATES),
        )
    ).all()
    drafts = current_drafts(session, counterparty.id) if fields else []
    approvals = sum(len(_live_approvals(session, draft)) for _, draft in drafts)
    return {
        "fields": fields,
        "matters": len(open_matters) if fields else 0,
        "drafts": len(drafts),
        "approvals": approvals,
        "matter_numbers": [matter.number for matter, _ in drafts],
    }


def flag_drafts(
    session: Session, counterparty: Counterparty, fields: list[str], actor: str
) -> dict:
    """Flag every live draft and invalidate the approvals that relied on it."""
    from app.services.approvals import invalidate_for_hash

    summary = impact(session, counterparty, fields)
    if not fields:
        return summary
    labels = ", ".join(FIELD_LABELS[field] for field in fields)
    reason = f"The counterparty's {labels} changed in the register."
    invalidated = 0
    for matter, draft in current_drafts(session, counterparty.id):
        draft.party_details_changed = {
            "fields": fields,
            "at": datetime.now(UTC).isoformat(),
            "by": actor,
            "register": identity(counterparty),
        }
        draft.party_details_cleared = None
        count = len(invalidate_for_hash(session, matter.id, draft.content_hash, reason))
        invalidated += count
    summary["approvals"] = invalidated
    return summary


def clear_flag(document: Document, how: str, actor: str, reason: str | None) -> dict:
    cleared = {
        "how": how,
        "at": datetime.now(UTC).isoformat(),
        "by": actor,
        "reason": reason,
        "fields": (document.party_details_changed or {}).get("fields", []),
    }
    document.party_details_changed = None
    document.party_details_cleared = cleared
    return cleared


def clear_superseded(session: Session, matter_id: uuid.UUID, keep: uuid.UUID, actor: str) -> None:
    for document in session.execute(
        select(Document).where(
            Document.matter_id == matter_id,
            Document.id != keep,
            Document.party_details_changed.is_not(None),
        )
    ).scalars():
        clear_flag(document, "regenerated", actor, None)


def refuse_if_flagged(document: Document, act: str) -> None:
    if document.party_details_changed:
        fields = ", ".join(
            FIELD_LABELS.get(field, field)
            for field in document.party_details_changed.get("fields", [])
        )
        raise Refused(
            f"You cannot {act} on this draft yet. The counterparty's {fields} changed in "
            "the register after it was generated. Regenerate the draft, or confirm on the "
            "document page that the party details are still correct."
        )


def snapshot(
    session: Session,
    *,
    counterparty_id: uuid.UUID | None,
    document: Document | None,
    signers: list[dict] | None,
    source: str,
) -> dict | None:
    counterparty = session.get(Counterparty, counterparty_id) if counterparty_id else None
    if counterparty is None:
        return None
    values = (document.input_values if document else None) or {}
    signatory = next(
        (s for s in (signers or []) if s.get("party") == "counterparty" and s.get("name")),
        None,
    )
    return {
        "legal_name": counterparty.legal_name,
        "counterparty_type": counterparty.counterparty_type,
        "registration_number": counterparty.registration_number,
        "registered_address": _address(counterparty.addresses),
        "jurisdiction": counterparty.jurisdiction,
        "signatory_name": (signatory or {}).get("name")
        or values.get("counterparty_signatory_name"),
        "signatory_title": values.get("counterparty_signatory_title")
        or values.get("counterparty_signatory_designation"),
        "taken_at": datetime.now(UTC).isoformat(),
        "source": source,
    }


def take_snapshot(
    session: Session,
    contract: Contract,
    document: Document | None,
    signers: list[dict] | None = None,
) -> None:
    contract.party_snapshot = snapshot(
        session,
        counterparty_id=contract.counterparty_id,
        document=document,
        signers=signers,
        source="execution",
    )
