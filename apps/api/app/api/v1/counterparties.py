"""Counterparty and vendor governance, M13."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import cast, func, or_, select
from sqlalchemy.dialects.postgresql import TEXT

from app.core import audit
from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db import search as like
from app.db.models.contract import Contract
from app.db.models.counterparty import (
    Counterparty,
    CounterpartyMergeRequest,
    CounterpartyVersion,
    Vendor,
)
from app.db.models.matter import DecisionRecord, Matter
from app.db.models.organisation import User
from app.db.preload import preload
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
from app.services import party_details, request_edits, sequences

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


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _principal_uuid(principal) -> uuid.UUID | None:
    try:
        return uuid.UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


def _clean_former_names(raw) -> tuple[list[str], str | None]:
    names = [str(name).strip() for name in (raw or [])]
    if len(names) > 20 or any(not (2 <= len(name) <= 255) for name in names):
        return [], "Give up to 20 former names, each between 2 and 255 characters."
    return names, None


def _clean_signatories(raw) -> tuple[list[dict], str | None]:
    items = list(raw or [])
    if len(items) > 10:
        return [], "Give up to 10 signatories."
    cleaned: list[dict] = []
    for item in items:
        data = item.model_dump() if hasattr(item, "model_dump") else dict(item)
        name = str(data.get("name") or "").strip()
        title = str(data.get("title") or "").strip()
        email = (str(data.get("email")).strip() or None) if data.get("email") else None
        if not (2 <= len(name) <= 255):
            return [], "Each signatory needs a name between 2 and 255 characters."
        if not (2 <= len(title) <= 255):
            return [], "Each signatory needs a title between 2 and 255 characters."
        if email is not None and not EMAIL_RE.match(email):
            return [], "Each signatory email must be valid, or empty."
        cleaned.append({"name": name, "title": title, "email": email})
    return cleaned, None


def find_duplicates(
    db, payload: CounterpartyCreate, include_non_live: bool = False
) -> list[DuplicateWarning]:
    """Fuzzy matching on name, registration number and domain."""
    warnings: list[DuplicateWarning] = []

    def _live(stmt):
        return stmt if include_non_live else stmt.where(Counterparty.record_class == "live")

    if payload.registration_number:
        for row in db.execute(
            _live(
                select(Counterparty).where(
                    Counterparty.registration_number == payload.registration_number
                )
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
            _live(select(Counterparty).where(Counterparty.domain == payload.domain))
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
    stmt = (
        select(Counterparty, similarity)
        .where(similarity > DUPLICATE_THRESHOLD)
        .order_by(similarity.desc())
        .limit(5)
    )
    if not include_non_live:
        stmt = stmt.where(Counterparty.record_class == "live")
    for row, score in db.execute(stmt):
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
        pattern = like.contains(search)
        stmt = stmt.where(
            or_(
                Counterparty.legal_name.ilike(pattern, escape=like.ESCAPE),
                Counterparty.short_name.ilike(pattern, escape=like.ESCAPE),
                cast(Counterparty.aliases, TEXT).ilike(pattern, escape=like.ESCAPE),
                cast(Counterparty.trading_names, TEXT).ilike(pattern, escape=like.ESCAPE),
                cast(Counterparty.former_names, TEXT).ilike(pattern, escape=like.ESCAPE),
            )
        )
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
    payload.short_name = (payload.short_name or "").strip() or None
    problems = identity_problems(payload)
    former_names, former_error = _clean_former_names(payload.former_names)
    if former_error:
        problems["former_names"] = former_error
    signatories, signatory_error = _clean_signatories(payload.signatories)
    if signatory_error:
        problems["signatories"] = signatory_error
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
        short_name=payload.short_name,
        former_names=former_names,
        signatories=signatories,
        verification_status="unverified",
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
        created=_with_address(record),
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
    model.verification_status = party_details.verification_state(record)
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
    snapshot_before = party_details.snapshot_dict(record)
    changes = payload.model_dump(exclude_unset=True)
    address = changes.pop("registered_address", None)
    reason_raw = changes.pop("reason", None)
    reason = reason_raw.strip() if isinstance(reason_raw, str) else None

    cleaned = {
        field: (value.strip() or None) if isinstance(value, str) else value
        for field, value in changes.items()
    }
    problems: dict[str, str] = {}
    if "legal_name" in cleaned and not cleaned["legal_name"]:
        problems["legal_name"] = "It is what an agreement names this party by."
    if "former_names" in cleaned:
        former_names, former_error = _clean_former_names(cleaned["former_names"])
        if former_error:
            problems["former_names"] = former_error
        else:
            cleaned["former_names"] = former_names
    if "signatories" in cleaned:
        signatories, signatory_error = _clean_signatories(cleaned["signatories"])
        if signatory_error:
            problems["signatories"] = signatory_error
        else:
            cleaned["signatories"] = signatories
    if reason is not None and len(reason) > 2000:
        problems["reason"] = "Keep the reason to 2000 characters or fewer."
    if address is not None and len(address.strip()) > ADDRESS_LIMIT:
        problems["registered_address"] = (
            f"Keep the address to {ADDRESS_LIMIT} characters or fewer."
        )
    if problems:
        detail = (
            "A counterparty needs a legal name."
            if "legal_name" in problems and len(problems) == 1
            else "Check the counterparty's details."
        )
        raise ValidationFailed(detail, problems)

    identity_changed = any(
        field in cleaned and cleaned[field] != identity_before.get(field)
        for field in ("legal_name", "registration_number")
    )
    before = {field: getattr(record, field) for field in cleaned}
    for field, value in cleaned.items():
        setattr(record, field, value)
    if identity_changed and snapshot_before.get("verification_status") == "verified":
        record.verification_status = "unverified"
        before["verification_status"] = "verified"
        cleaned["verification_status"] = "unverified"
    next_version = (
        db.execute(
            select(func.coalesce(func.max(CounterpartyVersion.version), 0)).where(
                CounterpartyVersion.counterparty_id == record.id
            )
        ).scalar_one()
        + 1
    )
    db.add(
        CounterpartyVersion(
            counterparty_id=record.id,
            version=int(next_version),
            snapshot=snapshot_before,
            changed_by_id=_principal_uuid(principal),
            reason=reason or None,
            created_at=datetime.now(UTC),
        )
    )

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


class VerifyCounterparty(BaseModel):
    source: str = Field(min_length=2, max_length=255)
    verified_on: date


@router.post("/counterparties/{counterparty_id}/verify", response_model=CounterpartyOut)
def verify_counterparty(
    counterparty_id: uuid.UUID,
    payload: VerifyCounterparty,
    db: Db,
    principal: CurrentUser,
) -> CounterpartyOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    source = payload.source.strip()
    errors: dict[str, str] = {}
    if not (2 <= len(source) <= 255):
        errors["source"] = "Give the verification source, between 2 and 255 characters."
    today = datetime.now(ZoneInfo("Africa/Lagos")).date()
    if payload.verified_on > today:
        errors["verified_on"] = "The verification date cannot be in the future."
    if errors:
        raise ValidationFailed("Check the verification details.", errors)
    before = {
        "verification_status": party_details.verification_state(record),
        "verified_source": record.verified_source,
        "verified_on": record.verified_on.isoformat() if record.verified_on else None,
    }
    record.verification_status = "verified"
    record.verified_source = source
    record.verified_on = payload.verified_on
    record.verified_by_id = _principal_uuid(principal)
    audit.record(
        db,
        action="counterparty_verified",
        object_type="counterparty",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=before,
        after_state={
            "verification_status": "verified",
            "verified_source": source,
            "verified_on": payload.verified_on.isoformat(),
        },
    )
    db.flush()
    return _with_address(record)


@router.get("/counterparties/{counterparty_id}/versions")
def counterparty_versions(counterparty_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    rows = list(
        db.execute(
            select(CounterpartyVersion)
            .where(CounterpartyVersion.counterparty_id == record.id)
            .order_by(CounterpartyVersion.version.desc())
        ).scalars()
    )
    names = {
        user.id: user.name
        for user in db.execute(
            select(User).where(User.id.in_([r.changed_by_id for r in rows if r.changed_by_id]))
        ).scalars()
    } if rows else {}
    return [
        {
            "id": str(row.id),
            "counterparty_id": str(row.counterparty_id),
            "version": row.version,
            "snapshot": row.snapshot,
            "changed_by_id": str(row.changed_by_id) if row.changed_by_id else None,
            "changed_by": names.get(row.changed_by_id),
            "reason": row.reason,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/counterparties/{counterparty_id}/relationship")
def counterparty_relationship(
    counterparty_id: uuid.UUID, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(Counterparty, counterparty_id)
    if record is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    matters_by_status: dict[str, int] = {}
    for status, count in db.execute(
        select(Matter.status, func.count(Matter.id))
        .where(
            Matter.counterparty_id == record.id,
            Matter.entity == entity,
            Matter.record_class == "live",
        )
        .group_by(Matter.status)
    ).all():
        matters_by_status[str(status)] = int(count)
    contracts = list(
        db.execute(
            select(Contract).where(
                Contract.counterparty_id == record.id,
                Contract.entity == entity,
                Contract.record_class == "live",
            )
        ).scalars()
    )
    buckets = {"active": 0, "expired": 0, "terminated": 0}
    by_status: dict[str, int] = {}
    totals: dict[str, float] = {}
    executed_dates = []
    for contract in contracts:
        status = str(contract.status or "")
        by_status[status] = by_status.get(status, 0) + 1
        if status in ("active", "executed"):
            buckets["active"] += 1
            if contract.value_amount is not None:
                currency = contract.value_currency or "NGN"
                totals[currency] = totals.get(currency, 0.0) + float(contract.value_amount)
        elif status == "expired":
            buckets["expired"] += 1
        elif status == "terminated":
            buckets["terminated"] += 1
        if contract.executed_at is not None:
            executed_dates.append(contract.executed_at)
    return {
        "counterparty_id": str(record.id),
        "reference": record.reference,
        "legal_name": record.legal_name,
        "entity": entity,
        "matters_by_status": matters_by_status,
        "contracts": {**buckets, "by_status": by_status, "total": len(contracts)},
        "active_contract_value_by_currency": totals or None,
        "first_executed_at": min(executed_dates) if executed_dates else None,
        "latest_executed_at": max(executed_dates) if executed_dates else None,
    }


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
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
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


def _apply_merge(db, source: Counterparty, target: Counterparty, principal, reason: str) -> None:
    target.aliases = sorted(
        set(target.aliases or [])
        | set(source.aliases or [])
        | {source.legal_name, source.reference}
    )
    former = list(target.former_names or [])
    if source.legal_name not in former and source.legal_name != target.legal_name:
        former.append(source.legal_name)
    target.former_names = former
    source.merged_into_id = target.id
    db.flush()
    moved = db.execute(
        select(func.dsnlai_reassign_counterparty(source.id, target.id))
    ).scalar_one()
    db.expire_all()

    audit.record(
        db,
        action="counterparty_merged",
        object_type="counterparty",
        object_id=source.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={"into": target.reference, "reason": reason, "records_moved": moved},
    )


@router.post("/counterparties/{counterparty_id}/merge")
def merge(
    counterparty_id: uuid.UUID,
    payload: MergeRequest,
    db: Db,
    principal: CurrentUser,
) -> Ack:
    """Propose a merge. A different Legal person must approve it."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    target_id = payload.resolved_target_id
    if target_id is None:
        raise ValidationFailed(
            "Choose the counterparty to merge into.",
            {"target_id": "Choose the surviving record."},
        )
    reason = (payload.reason or "").strip()
    if not (10 <= len(reason) <= 2000):
        raise ValidationFailed(
            "Give a reason for the merge.",
            {"reason": "Give a reason between 10 and 2000 characters."},
        )
    source = db.get(Counterparty, counterparty_id)
    target = db.get(Counterparty, target_id)
    if source is None or target is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    if source.id == target.id:
        raise Conflict("A counterparty cannot be merged into itself.")
    if source.merged_into_id is not None or target.merged_into_id is not None:
        raise Conflict("One of these counterparties has already been merged.")
    pending = db.execute(
        select(CounterpartyMergeRequest).where(
            CounterpartyMergeRequest.source_id == source.id,
            CounterpartyMergeRequest.status == "pending",
        )
    ).scalar_one_or_none()
    if pending is not None:
        raise Conflict("A merge for this counterparty is already waiting for approval.")

    request_row = CounterpartyMergeRequest(
        source_id=source.id,
        target_id=target.id,
        reason=reason,
        proposed_by_id=_principal_uuid(principal) or uuid.UUID(int=0),
        status="pending",
        created_at=datetime.now(UTC),
    )
    db.add(request_row)
    db.flush()
    audit.record(
        db,
        action="counterparty_merge_proposed",
        object_type="counterparty_merge_request",
        object_id=str(request_row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        after_state={
            "source": source.reference,
            "target": target.reference,
            "reason": reason,
        },
    )
    return Ack(
        message=(
            f"Merge proposed: {source.reference} into {target.reference}. "
            "Another Legal person must approve it."
        )
    )


def _merge_request_out(db, row: CounterpartyMergeRequest) -> dict:
    source = db.get(Counterparty, row.source_id)
    target = db.get(Counterparty, row.target_id)
    proposer = db.get(User, row.proposed_by_id) if row.proposed_by_id else None
    decider = db.get(User, row.decided_by_id) if row.decided_by_id else None
    return {
        "id": str(row.id),
        "source_id": str(row.source_id),
        "source_reference": source.reference if source else None,
        "source_legal_name": source.legal_name if source else None,
        "target_id": str(row.target_id),
        "target_reference": target.reference if target else None,
        "target_legal_name": target.legal_name if target else None,
        "reason": row.reason,
        "proposed_by_id": str(row.proposed_by_id),
        "proposed_by": proposer.name if proposer else None,
        "status": row.status,
        "decided_by_id": str(row.decided_by_id) if row.decided_by_id else None,
        "decided_by": decider.name if decider else None,
        "decided_at": row.decided_at,
        "decision_reason": row.decision_reason,
        "created_at": row.created_at,
    }


@router.get("/counterparty-merges")
def list_merge_requests(
    db: Db, principal: CurrentUser, status: str = Query(default="all")
) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    stmt = select(CounterpartyMergeRequest).order_by(
        CounterpartyMergeRequest.created_at.desc()
    )
    if status != "all":
        if status not in ("pending", "approved", "rejected"):
            raise ValidationFailed(
                "Choose a merge request status.",
                {"status": "Choose all, pending, approved or rejected."},
            )
        stmt = stmt.where(CounterpartyMergeRequest.status == status)
    rows = list(db.execute(stmt).scalars())
    _parties = preload(db, Counterparty, [r.source_id for r in rows] + [r.target_id for r in rows])
    _users = preload(db, User, [r.proposed_by_id for r in rows] + [r.decided_by_id for r in rows])
    return [_merge_request_out(db, row) for row in rows]


class MergeDecision(BaseModel):
    decision: str
    reason: str


def _locked(db, model, row_id):
    return db.execute(
        select(model)
        .where(model.id == row_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


@router.post("/counterparty-merges/{merge_id}/decision")
def decide_merge(
    merge_id: uuid.UUID,
    payload: MergeDecision,
    db: Db,
    principal: CurrentUser,
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    row = db.get(CounterpartyMergeRequest, merge_id)
    if row is None:
        raise NotFound("That merge request was not found.")
    decision = (payload.decision or "").strip()
    reason = (payload.reason or "").strip()
    errors: dict[str, str] = {}
    if decision not in ("approved", "rejected"):
        errors["decision"] = "Choose approved or rejected."
    if not (10 <= len(reason) <= 2000):
        errors["reason"] = "Give a reason between 10 and 2000 characters."
    if errors:
        raise ValidationFailed("Check the merge decision.", errors)
    if row.status != "pending":
        raise Conflict(f"That merge request is already {row.status}.")
    if str(row.proposed_by_id) == principal.user_id:
        raise Conflict("A different Legal person must approve this merge.")
    principal.require_step_up("approve a counterparty merge")

    row = _locked(db, CounterpartyMergeRequest, merge_id)
    if row is None:
        raise NotFound("That merge request was not found.")
    if row.status != "pending":
        raise Conflict(f"That merge request is already {row.status}.")
    first, second = sorted([row.source_id, row.target_id], key=str)
    locked = {first: _locked(db, Counterparty, first), second: _locked(db, Counterparty, second)}
    source = locked[row.source_id]
    target = locked[row.target_id]
    if source is None or target is None:
        raise NotFound(COUNTERPARTY_NOT_FOUND)
    if decision == "approved":
        if source.merged_into_id is not None or target.merged_into_id is not None:
            raise Conflict("One of these counterparties has already been merged.")
        target_pending = db.execute(
            select(CounterpartyMergeRequest.id).where(
                CounterpartyMergeRequest.source_id == target.id,
                CounterpartyMergeRequest.status == "pending",
            )
        ).first()
        if target_pending is not None:
            raise Conflict(
                "The surviving counterparty has its own merge waiting. Decide that one first."
            )
    before_status = row.status
    if decision == "approved":
        _apply_merge(db, source, target, principal, reason)
    row.status = decision
    row.decided_by_id = _principal_uuid(principal)
    row.decided_at = datetime.now(UTC)
    row.decision_reason = reason
    audit.record(
        db,
        action="counterparty_merge_decided",
        object_type="counterparty_merge_request",
        object_id=str(row.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state={"status": before_status},
        after_state={
            "status": decision,
            "reason": reason,
            "source": source.reference,
            "target": target.reference,
        },
    )
    db.flush()
    return _merge_request_out(db, row)


@router.get("/vendors")
def list_vendors(db: Db, principal: CurrentUser) -> list[VendorOut]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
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
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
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

    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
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
    request_edits.lock(db, request_id)
    if record.status not in TRIAGE_STATES:
        raise Conflict(
            "This request has left triage. Link the counterparty on the matter instead."
        )
    request_edits.ensure_read(record, payload.revision)
    counterparty = db.get(Counterparty, payload.counterparty_id)
    if counterparty is None or counterparty.merged_into_id is not None:
        raise ValidationFailed(
            "Choose a counterparty from the register.",
            {"counterparty_id": "That record was not found or was merged into another."},
        )
    before = str(record.counterparty_id) if record.counterparty_id else None
    record.counterparty_id = counterparty.id
    request_edits.settle(record, request_edits.COUNTERPARTY)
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
