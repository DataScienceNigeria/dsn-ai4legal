"""The signed agreements a request to amend, renew or terminate can point at.

A requester sees only what identifies an agreement: a name built from its type
and counterparty, its reference and its effective date. Nothing on a restricted
matter is offered, and nothing from another organisation.
"""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select

from app.db import search as like
from app.db.models.contract import Contract
from app.db.models.counterparty import Counterparty
from app.db.models.matter import Matter
from app.domain import agreements
from app.domain.lifecycle import CONTRACT_LIVE


def _offered(entity: str):
    restricted = select(Matter.id).where(Matter.restricted.is_(True))
    return select(Contract).where(
        Contract.entity == entity,
        Contract.status.in_(CONTRACT_LIVE),
        or_(Contract.matter_id.is_(None), Contract.matter_id.not_in(restricted)),
    )


def name_of(db, contract: Contract) -> str:
    counterparty = (
        db.get(Counterparty, contract.counterparty_id) if contract.counterparty_id else None
    )
    kind = agreements.label(contract.agreement_type)
    return f"{kind} with {counterparty.legal_name}" if counterparty else kind


def brief(db, contract: Contract) -> dict:
    return {
        "id": str(contract.id),
        "name": name_of(db, contract),
        "reference": contract.reference,
        "effective_date": contract.effective_date.isoformat() if contract.effective_date else None,
    }


def search(db, entity: str, text: str, limit: int = 50) -> list[dict]:
    stmt = _offered(entity)
    words = text.strip()
    if words:
        pattern = like.contains(words)
        named = select(Counterparty.id).where(
            Counterparty.legal_name.ilike(pattern, escape=like.ESCAPE)
        )
        types = [
            code
            for code, label in agreements.AGREEMENT_TYPES.items()
            if words.lower() in label.lower()
        ]
        stmt = stmt.where(
            or_(
                Contract.reference.ilike(pattern, escape=like.ESCAPE),
                Contract.counterparty_id.in_(named),
                Contract.agreement_type.in_(types),
            )
        )
    rows = db.execute(stmt.order_by(Contract.effective_date.desc().nulls_last()).limit(limit))
    return [brief(db, contract) for contract in rows.scalars()]


def find(db, entity: str, value: str | uuid.UUID | None) -> Contract | None:
    if not value:
        return None
    try:
        chosen = value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        return None
    return db.execute(_offered(entity).where(Contract.id == chosen)).scalar_one_or_none()
