"""Counterparty and vendor governance, M13."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.core import audit
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.contract import Contract
from app.db.models.counterparty import Counterparty, Vendor
from app.db.models.matter import DecisionRecord, Matter
from app.domain.enums import Role
from app.schemas.common import Ack
from app.schemas.governance import (
    CounterpartyCreate,
    CounterpartyCreateResult,
    CounterpartyOut,
    CounterpartyUpdate,
    DuplicateWarning,
    MergeRequest,
    PartyChangeImpact,
    RequestCounterpartyLink,
    RequestCounterpartyMatch,
    VendorOut,
)
from app.services import party_details, sequences

COUNTERPARTY_NOT_FOUND = "That counterparty was not found."

router = APIRouter(tags=["counterparties"])

DUPLICATE_THRESHOLD = 0.45


NAME_LIMIT = 255
REGISTRATION_LIMIT = 64
ADDRESS_LIMIT = 500
COUNTERPARTY_TYPES = ("company", "individual", "government", "ngo", "academic")


def identity_problems(payload: CounterpartyCreate) -> dict[str, str]:
    """The same rules the browser applies in lib/counterparty.ts."""
    problems: dict[str, str] = {}
    if len(payload.legal_name) < 2:
        problems["legal_name"] = "Enter the counterparty's full legal name."
    elif len(payload.legal_name) > NAME_LIMIT:
        problems["legal_name"] = f"Keep the legal name to {NAME_LIMIT} characters or fewer."
    if payload.registration_number and len(payload.registration_number) > REGISTRATION_LIMIT:
        problems["registration_number"] = (
            f"Keep the registration number to {REGISTRATION_LIMIT} characters or fewer."
        )
    if payload.registered_address and len(payload.registered_address) > ADDRESS_LIMIT:
        problems["registered_address"] = (
            f"Keep the address to {ADDRESS_LIMIT} characters or fewer."
        )
    if payload.counterparty_type not in COUNTERPARTY_TYPES:
        problems["counterparty_type"] = "Choose one of the counterparty types given."
    return problems


def find_duplicates(db, payload: CounterpartyCreate) -> list[DuplicateWarning]:
    """Fuzzy matching on name, registration number and domain."""
    warnings: list[DuplicateWarning] = []

    if payload.registration_number:
        for row in db.execute(
            select(Counterparty).where(
                Counterparty.registration_number == payload.registration_number
            )
        ).scalars():
            warnings.append(
                DuplicateWarning(
                    id=row.id,
                    reference=row.reference,
                    legal_name=row.legal_name,
                    similarity=1.0,
                    matched_on="registration number",
                )
            )

    if payload.domain:
        for row in db.execute(
            select(Counterparty).where(Counterparty.domain == payload.domain)
        ).scalars():
            if not any(w.id == row.id for w in warnings):
                warnings.append(
                    DuplicateWarning(
                        id=row.id,
                        reference=row.reference,
                        legal_name=row.legal_name,
                        similarity=1.0,
                        matched_on="domain",
                    )
                )

    similarity = func.similarity(Counterparty.legal_name, payload.legal_name)
    for row, score in db.execute(
        select(Counterparty, similarity)
        .where(similarity > DUPLICATE_THRESHOLD)
        .order_by(similarity.desc())
        .limit(5)
    ):
        if not any(w.id == row.id for w in warnings):
            warnings.append(
                DuplicateWarning(
                    id=row.id,
                    reference=row.reference,
                    legal_name=row.legal_name,
                    similarity=round(float(score), 3),
                    matched_on="legal name",
                )
            )
    return warnings


@router.get("/counterparties", response_model=list[CounterpartyOut])
def list_counterparties(
    db: Db,
    principal: CurrentUser,
    search: str | None = Query(default=None),
    include_non_live: bool = Query(default=False),
    record_class: str | None = Query(default=None),
) -> list[CounterpartyOut]:
    stmt = select(Counterparty).where(Counterparty.merged_into_id.is_(None))
    if record_class:
        classes = [c.strip() for c in record_class.split(",") if c.strip()]
        stmt = stmt.where(Counterparty.record_class.in_(classes))
    elif not include_non_live:
        stmt = stmt.where(Counterparty.record_class == "live")
    if search:
        stmt = stmt.where(Counterparty.legal_name.ilike(f"%{search}%"))
    rows = db.execute(stmt.order_by(Counterparty.legal_name).limit(200)).scalars()
    return [_with_address(row) for row in rows]


@router.post("/counterparties", status_code=201)
def create_counterparty(
    payload: CounterpartyCreate, db: Db, principal: CurrentUser
) -> CounterpartyCreateResult:
    """Creation warns on likely duplicates and offers merge instead."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    payload.legal_name = " ".join(payload.legal_name.split())
    payload.registration_number = (payload.registration_number or "").strip() or None
    payload.registered_address = (payload.registered_address or "").strip() or None
    problems = identity_problems(payload)
    if problems:
        raise ValidationFailed("Check the counterparty's details.", problems)

    duplicates = find_duplicates(db, payload)
    if duplicates and not payload.confirm_despite_duplicates:
        return CounterpartyCreateResult(
            duplicates=duplicates,
            message=(
                f"{len(duplicates)} existing counterparties look like this one. "
                "Merge into one of them, or confirm that this is a separate entity."
            ),
        )

    record = Counterparty(
        reference=sequences.new_counterparty_reference(db),
        legal_name=payload.legal_name,
        counterparty_type=payload.counterparty_type,
        registration_number=payload.registration_number,
        domain=payload.domain,
        jurisdiction=payload.jurisdiction,
        relationship_class=payload.relationship_class,
        contacts=payload.contacts,
        addresses=[{"type": "registered", "full": payload.registered_address}]
        if payload.registered_address
        else [],
    )
    db.add(record)
    db.flush()

    audit.record(
        db,
        action="counterparty_created",
        object_type="counterparty",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"legal_name": record.legal_name},
    )
    return CounterpartyCreateResult(
        created=CounterpartyOut.model_validate(record),
        message=f"{record.reference} created.",
    )


def _with_address(record: Counterparty) -> CounterpartyOut:
    """The record, with its registered address surfaced as one line.

    Addresses are held as a list because a counterparty has several over time
    and the history matters. An agreement names one of them, so the one it
    names is lifted out rather than left for every caller to dig for.
    """
    model = CounterpartyOut.model_validate(record)
    model.registered_address = registered_address(record.addresses)
    return model


def registered_address(addresses: list[dict] | None) -> str | None:
    entries = addresses or []
    if not entries:
        return None
    chosen = next((a for a in entries if a.get("type") == "registered"), entries[0])
    if chosen.get("full"):
        return str(chosen["full"]).strip() or None
    parts = [
        chosen.get(field)
        for field in ("line1", "line2", "city", "state", "postcode", "country")
    ]
    joined = ", ".join(str(part).strip() for part in parts if part)
    return joined or None


@router.get("/counterparties/{counterparty_id}", response_model=CounterpartyOut)
def get_counterparty(
    counterparty_id: uuid.UUID, db: Db, principal: CurrentUser
) -> CounterpartyOut:
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    return _with_address(record)


@router.patch("/counterparties/{counterparty_id}", response_model=CounterpartyOut)
def update_counterparty(
    counterparty_id: uuid.UUID,
    payload: CounterpartyUpdate,
    db: Db,
    principal: CurrentUser,
) -> CounterpartyOut:
    """Correct or complete what we hold about a counterparty.

    There was no way to do this at all, so an address an agreement needs could
    only be typed into each document, and a registration number learned during
    diligence had nowhere to live. Changes are audited with both states,
    because a counterparty's legal name and registration number are what an
    executed contract names, and a correction after execution is a different
    conversation from a correction before it.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)

    identity_before = party_details.identity(record)
    changes = payload.model_dump(exclude_unset=True)
    address = changes.pop("registered_address", None)

    cleaned = {
        field: (value.strip() or None) if isinstance(value, str) else value
        for field, value in changes.items()
    }
    if "legal_name" in cleaned and not cleaned["legal_name"]:
        raise ValidationFailed(
            "A counterparty needs a legal name.",
            {"legal_name": "It is what an agreement names this party by."},
        )
    if address is not None and len(address.strip()) > ADDRESS_LIMIT:
        raise ValidationFailed(
            "Check the counterparty's details.",
            {"registered_address": f"Keep the address to {ADDRESS_LIMIT} characters or fewer."},
        )

    before = {field: getattr(record, field) for field in cleaned}
    for field, value in cleaned.items():
        setattr(record, field, value)

    if address is not None:
        before["registered_address"] = registered_address(record.addresses)
        # Replaced in place rather than appended, so the record holds one
        # registered address and not a pile of them in an order nobody set.
        others = [a for a in (record.addresses or []) if a.get("type") != "registered"]
        line = address.strip()
        record.addresses = (
            [*others, {"type": "registered", "full": line}] if line else others
        )
        cleaned["registered_address"] = line or None

    audit.record(
        db,
        action="counterparty_updated",
        object_type="counterparty",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=before,
        after_state=cleaned,
    )
    fields = party_details.changed_fields(identity_before, party_details.identity(record))
    affected = party_details.flag_drafts(db, record, fields, principal.name)
    flagged = affected.pop("flagged", [])
    if affected["drafts"]:
        audit.record(
            db,
            action="counterparty_change_flagged_drafts",
            object_type="counterparty",
            object_id=record.reference,
            actor_id=principal.user_id,
            actor_label=principal.name,
            after_state=affected,
        )
    for matter in flagged:
        audit.record(
            db,
            action="party_details_flagged",
            object_type="matter",
            object_id=matter["number"],
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter["entity"],
            after_state={"counterparty": record.reference, "fields": fields},
        )
    db.flush()
    out = _with_address(record)
    out.impact = PartyChangeImpact(**affected)
    return out


@router.post("/counterparties/{counterparty_id}/impact", response_model=PartyChangeImpact)
def preview_change_impact(
    counterparty_id: uuid.UUID,
    payload: CounterpartyUpdate,
    db: Db,
    principal: CurrentUser,
) -> PartyChangeImpact:
    """What saving this change would flag, before anything is saved."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    proposed = {
        field: (value.strip() or None) if isinstance(value, str) else value
        for field, value in payload.model_dump(exclude_unset=True).items()
        if field in party_details.IDENTITY_FIELDS
    }
    fields = party_details.changed_fields(party_details.identity(record), proposed)
    return PartyChangeImpact(**party_details.impact(db, record, fields))


@router.get("/counterparties/{counterparty_id}/history")
def counterparty_history(
    counterparty_id: uuid.UUID, db: Db, principal: CurrentUser
) -> dict:
    """All matters, contracts, positions and concessions, in date order."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)

    matters = list(
        db.execute(
            select(Matter)
            .where(Matter.counterparty_id == counterparty_id)
            .order_by(Matter.created_at.desc())
        ).scalars()
    )
    contracts = list(
        db.execute(
            select(Contract)
            .where(Contract.counterparty_id == counterparty_id)
            .order_by(Contract.executed_at.desc().nulls_last())
        ).scalars()
    )
    decisions = list(
        db.execute(
            select(DecisionRecord)
            .where(DecisionRecord.counterparty_id == counterparty_id)
            .order_by(DecisionRecord.decided_at.desc())
        ).scalars()
    )

    return {
        "counterparty": CounterpartyOut.model_validate(record).model_dump(),
        "matters": [
            {
                "number": m.number,
                "title": m.title,
                "status": m.status,
                "tier": m.risk_tier,
                "created_at": m.created_at,
            }
            for m in matters
        ],
        "contracts": [
            {
                "reference": c.reference,
                "agreement_type": c.agreement_type,
                "executed_at": c.executed_at,
                "value_amount": float(c.value_amount) if c.value_amount else None,
            }
            for c in contracts
        ],
        "concessions": [
            {
                "sequence": d.sequence,
                "decision": d.decision,
                "reason": d.reason,
                "authority_level": d.authority_level,
                "decided_at": d.decided_at,
            }
            for d in decisions
        ],
        "negotiation_notes": record.negotiation_notes,
    }


@router.post("/counterparties/{counterparty_id}/merge")
def merge(
    counterparty_id: uuid.UUID,
    payload: MergeRequest,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    """Merges retain both prior identifiers as aliases."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    source = db.get(Counterparty, counterparty_id)
    target = db.get(Counterparty, payload.into_id)
    if source is None or target is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    if source.id == target.id:
        raise Conflict("A counterparty cannot be merged into itself.")

    target.aliases = sorted(
        set(target.aliases or [])
        | set(source.aliases or [])
        | {source.legal_name, source.reference}
    )
    source.merged_into_id = target.id

    for matter in db.execute(
        select(Matter).where(Matter.counterparty_id == source.id)
    ).scalars():
        matter.counterparty_id = target.id
    for contract in db.execute(
        select(Contract).where(Contract.counterparty_id == source.id)
    ).scalars():
        contract.counterparty_id = target.id

    audit.record(
        db,
        action="counterparty_merged",
        object_type="counterparty",
        object_id=source.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"into": target.reference, "reason": payload.reason},
    )
    return Ack(
        message=(
            f"{source.reference} merged into {target.reference}. Both identifiers are "
            "retained as aliases."
        )
    )


@router.get("/vendors")
def list_vendors(db: Db, principal: CurrentUser) -> list[VendorOut]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
    names = {
        row.id: row.legal_name for row in db.execute(select(Counterparty)).scalars()
    }
    rows = []
    for vendor in db.execute(select(Vendor)).scalars():
        model = VendorOut.model_validate(vendor)
        model.legal_name = names.get(vendor.counterparty_id)
        rows.append(model)
    return rows


@router.get("/vendors/{vendor_id}/renewal-risk")
def renewal_risk(vendor_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    """A renewal task surfaces outstanding findings and expired assessments."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
    vendor = db.get(Vendor, vendor_id)
    if vendor is None:
        raise NotFound("That vendor was not found.")

    counterparty = db.get(Counterparty, vendor.counterparty_id)
    blockers: list[str] = []
    if vendor.open_security_findings:
        blockers.append(
            f"{vendor.open_security_findings} outstanding security findings."
        )
    if vendor.assessment_expired:
        blockers.append("The privacy or AI assessment has expired.")
    if vendor.performance_notes:
        blockers.append("Unresolved performance or incident notes are on the record.")

    return {
        "vendor_id": str(vendor.id),
        "counterparty": counterparty.legal_name if counterparty else None,
        "renewal_date": vendor.renewal_date,
        "clear_to_renew": not blockers,
        "blockers": blockers,
    }


TRIAGE_STATES = ("submitted", "in_triage", "returned_for_information")


def _triage_request(db, request_id: uuid.UUID, principal):
    from app.db.models.intake import Request as RequestRecord

    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.ADMIN)
    record = db.get(RequestRecord, request_id)
    if record is None or not principal.in_entity(record.entity):
        raise NotFound("That request was not found.")
    return record


@router.get("/triage/{request_id}/counterparty", response_model=RequestCounterpartyMatch)
def request_counterparty(
    request_id: uuid.UUID, db: Db, principal: CurrentUser
) -> RequestCounterpartyMatch:
    """The requester's pick, or their typed name with the register's likely matches."""
    record = _triage_request(db, request_id, principal)
    answers = record.answers or {}
    linked = db.get(Counterparty, record.counterparty_id) if record.counterparty_id else None
    typed = record.proposed_counterparty
    matches = []
    if linked is None and typed:
        matches = find_duplicates(
            db,
            CounterpartyCreate(
                legal_name=typed,
                registration_number=answers.get("counterparty_registration") or None,
            ),
        )
    return RequestCounterpartyMatch(
        linked=_with_address(linked) if linked else None,
        requester_picked=bool(
            linked and str(linked.id) == str(answers.get("existing_counterparty"))
        ),
        typed_name=typed,
        suggested_registration=answers.get("counterparty_registration") or None,
        suggested_address=answers.get("registered_address")
        or answers.get("contact_address")
        or None,
        suggested_type="individual"
        if answers.get("counterparty_kind") == "individual"
        else "company",
        matches=matches,
        editable=record.status in TRIAGE_STATES,
    )


@router.post("/triage/{request_id}/counterparty", response_model=RequestCounterpartyMatch)
def link_request_counterparty(
    request_id: uuid.UUID, payload: RequestCounterpartyLink, db: Db, principal: CurrentUser
) -> RequestCounterpartyMatch:
    """Legal settles which register record the request is about, before acceptance."""
    record = _triage_request(db, request_id, principal)
    if record.status not in TRIAGE_STATES:
        raise Conflict(
            "This request has left triage. Link the counterparty on the matter instead."
        )
    counterparty = db.get(Counterparty, payload.counterparty_id)
    if counterparty is None or counterparty.merged_into_id is not None:
        raise ValidationFailed(
            "Choose a counterparty from the register.",
            {"counterparty_id": "That record was not found or was merged into another."},
        )
    before = str(record.counterparty_id) if record.counterparty_id else None
    record.counterparty_id = counterparty.id
    audit.record(
        db,
        action="request_counterparty_linked",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        before_state={"counterparty_id": before, "typed_name": record.proposed_counterparty},
        after_state={
            "counterparty_id": str(counterparty.id),
            "legal_name": counterparty.legal_name,
        },
    )
    db.flush()
    return request_counterparty(request_id, db, principal)
