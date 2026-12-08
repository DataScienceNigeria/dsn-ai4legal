"""Counterparty identity on drafts and executed agreements, blocker 13.

A draft names the other party from the register at the moment it is generated.
When the register's legal name, registration number or address changes under a
live draft, the draft may name the wrong party, so it is flagged and the
approvals on it stop counting. An executed agreement keeps its own fixed copy of
the party details, so a later register edit never rewrites who signed.
"""

from __future__ import annotations

import copy
import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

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


def verification_state(counterparty: Counterparty, today: date | None = None) -> str:
    stored = getattr(counterparty, "verification_status", "unverified") or "unverified"
    if stored != "verified":
        return stored
    verified_on = getattr(counterparty, "verified_on", None)
    if verified_on is None:
        return "verified"
    if today is None:
        today = datetime.now(ZoneInfo("Africa/Lagos")).date()
    return "expired" if (today - verified_on).days > 365 else "verified"


def snapshot_dict(counterparty: Counterparty) -> dict:
    return {
        "legal_name": counterparty.legal_name,
        "short_name": getattr(counterparty, "short_name", None),
        "former_names": copy.deepcopy(getattr(counterparty, "former_names", []) or []),
        "signatories": copy.deepcopy(getattr(counterparty, "signatories", []) or []),
        "registration_number": counterparty.registration_number,
        "domain": counterparty.domain,
        "jurisdiction": counterparty.jurisdiction,
        "counterparty_type": counterparty.counterparty_type,
        "relationship_class": counterparty.relationship_class,
        "risk_class": counterparty.risk_class,
        "aliases": copy.deepcopy(counterparty.aliases or []),
        "trading_names": copy.deepcopy(counterparty.trading_names or []),
        "addresses": copy.deepcopy(counterparty.addresses or []),
        "contacts": copy.deepcopy(counterparty.contacts or []),
        "registered_address": _address(counterparty.addresses),
        "verification_status": verification_state(counterparty),
        "verified_source": getattr(counterparty, "verified_source", None),
        "verified_on": (
            counterparty.verified_on.isoformat()
            if getattr(counterparty, "verified_on", None)
            else None
        ),
    }


def our_party(session: Session, entity: str | None) -> dict | None:
    if not entity:
        return None
    from app.db.models.organisation import Organisation, OrganisationSignatory

    org = session.execute(
        select(Organisation).where(Organisation.entity_code == entity)
    ).scalar_one_or_none()
    if org is None:
        return None
    signatory = session.execute(
        select(OrganisationSignatory)
        .where(OrganisationSignatory.entity_code == entity, OrganisationSignatory.active.is_(True))
        .order_by(OrganisationSignatory.created_at, OrganisationSignatory.id)
    ).scalars().first()
    return {
        "entity_code": org.entity_code,
        "legal_name": org.legal_name,
        "registration_number": org.registration_number,
        "registered_address": org.registered_address,
        "signatory_name": signatory.name if signatory else org.signatory_name,
        "signatory_title": signatory.title if signatory else org.signatory_title,
    }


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
    entity: str | None = None,
) -> dict | None:
    counterparty = session.get(Counterparty, counterparty_id) if counterparty_id else None
    if counterparty is None:
        return None
    values = (document.input_values if document else None) or {}
    signatory = next(
        (s for s in (signers or []) if s.get("party") == "counterparty" and s.get("name")),
        None,
    )
    result = {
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
    ours = our_party(session, entity or (document.entity if document else None))
    if ours is not None:
        result["our_party"] = ours
    return result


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
        entity=contract.entity,
    )
