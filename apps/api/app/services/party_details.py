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

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.errors import Refused
from app.db.models.contract import Contract
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.domain.enums import MatterState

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


def impact(session: Session, counterparty: Counterparty, fields: list[str]) -> dict:
    """What a change to these identity fields would touch, without touching it.

    Counted across every entity, because the register is shared and the drafts
    are not. Matter numbers are listed only where the caller can see the matter.
    """
    rows = (
        session.execute(
            text("SELECT * FROM dsnlai_party_draft_impact(:counterparty)"),
            {"counterparty": counterparty.id},
        ).all()
        if fields
        else []
    )
    drafts = [row for row in rows if row.has_draft]
    return {
        "fields": fields,
        "matters": len(rows),
        "drafts": len(drafts),
        "approvals": sum(row.approvals for row in drafts),
        "matter_numbers": [row.number for row in drafts if row.visible],
    }


def flag_drafts(
    session: Session, counterparty: Counterparty, fields: list[str], actor: str
) -> dict:
    """Flag every live draft in every entity and invalidate the approvals on it."""
    summary = impact(session, counterparty, fields)
    if not fields:
        return summary
    labels = ", ".join(FIELD_LABELS[field] for field in fields)
    reason = f"The counterparty's {labels} changed in the register."
    flag = {
        "fields": fields,
        "at": datetime.now(UTC).isoformat(),
        "by": actor,
        "register": identity(counterparty),
    }
    session.flush()
    flagged = session.execute(
        text("SELECT * FROM dsnlai_flag_party_drafts(:counterparty, :flag, :reason)").bindparams(
            bindparam("flag", type_=JSONB)
        ),
        {"counterparty": counterparty.id, "flag": flag, "reason": reason},
    ).all()
    session.expire_all()
    summary["drafts"] = len(flagged)
    summary["approvals"] = sum(row.approvals for row in flagged)
    summary["matter_numbers"] = [row.number for row in flagged if row.visible]
    summary["flagged"] = [
        {"matter_id": str(row.matter_id), "number": row.number, "entity": row.entity}
        for row in flagged
    ]
    return summary


def clear_flag(document: Document, how: str, actor: str, reason: str | None) -> dict:
    cleared = {
        "how": how,
        "at": datetime.now(UTC).isoformat(),
        "by": actor,
        "reason": reason,
        "fields": (document.party_details_changed or {}).get("fields", []),
        "register": (document.party_details_changed or {}).get("register"),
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
