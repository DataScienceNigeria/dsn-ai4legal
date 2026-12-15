"""Dates, contract value and payment terms on a matter.

The requester's answers stay as they were given. Legal corrects the working
copy here, and every change is written to the audit trail with the values it
replaced.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter

from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed, WarningsNotAcknowledged
from app.db.models.intake import Request as RequestRecord
from app.db.models.intake import RequestType
from app.db.models.matter import Matter
from app.domain import terms
from app.domain.enums import MatterState, Role
from app.schemas.terms import MatterTerms, RequestTermsUpdate, TermsUpdate
from app.services import approval_invalidation, request_edits

router = APIRouter(tags=["matters"])

MATTER_NOT_FOUND = "That matter was not found."
REQUEST_NOT_FOUND = "That request was not found."
TRIAGE_STATES = frozenset({MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value})

SETTLED = frozenset(
    {
        MatterState.EXECUTED.value,
        MatterState.ACTIVE.value,
        MatterState.AMENDED.value,
        MatterState.EXPIRED.value,
        MatterState.TERMINATED.value,
        MatterState.ARCHIVED.value,
    }
)


def _type_codes(db, request_type_id: uuid.UUID | None) -> tuple[str | None, str | None]:
    record = db.get(RequestType, request_type_id) if request_type_id else None
    return (record.code, record.agreement_type) if record else (None, None)


def finance_reasons_for(db, matter: Matter) -> list[str]:
    code, agreement = _type_codes(db, matter.request_type_id)
    return terms.finance_reasons(terms.values_of(matter), code, agreement)


SHAPED = ("value_amount", "milestones")
CENTS = Decimal("0.01")


def _out(values: dict, reasons: list[str]) -> MatterTerms:
    amount = values.get("value_amount")
    return MatterTerms(
        **{key: values.get(key) for key in terms.FIELDS if key not in SHAPED},
        value_amount=None if amount is None else str(Decimal(str(amount)).quantize(CENTS)),
        milestones=values.get("milestones") or [],
        finance_reasons=reasons,
        warnings=terms.milestone_warnings(values),
    )


@router.get("/matters/{matter_id}/terms", response_model=MatterTerms)
def matter_terms(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> MatterTerms:
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    values = terms.values_of(matter)
    if not values.get("value_currency"):
        values["value_currency"] = "NGN"
    return _out(values, finance_reasons_for(db, matter))


def _checked(payload: TermsUpdate, current: dict) -> tuple[dict, list[str]]:
    cleaned, errors = terms.clean(payload.changes(), current)
    if errors:
        raise ValidationFailed("Some of these values cannot be saved.", errors)
    warnings = terms.milestone_warnings({**current, **cleaned})
    if warnings and not payload.acknowledge_warnings:
        raise WarningsNotAcknowledged("These values can be saved, but check them first.", warnings)
    changed = {field: value for field, value in cleaned.items() if current.get(field) != value}
    return changed, warnings


def _audit(db, principal, *, object_type, object_id, entity, before, changed, warnings) -> None:
    if not changed:
        return
    audit.record(
        db,
        action=f"{object_type}_terms_updated",
        object_type=object_type,
        object_id=object_id,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=entity,
        before_state=terms.stored({field: before.get(field) for field in changed}),
        after_state=terms.stored(changed),
        detail="Saved with the warning acknowledged: " + " ".join(warnings) if warnings else None,
    )


@router.patch("/matters/{matter_id}/terms", response_model=MatterTerms, dependencies=[Assigned])
def update_terms(
    matter_id: uuid.UUID, payload: TermsUpdate, db: Db, principal: CurrentUser
) -> MatterTerms:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    if matter.status in SETTLED:
        raise Conflict(
            f"This matter is {matter.status.replace('_', ' ')}. Its dates and money are "
            "settled in the signed agreement and are changed by an amendment, not here."
        )

    current = terms.values_of(matter)
    changed, warnings = _checked(payload, current)
    before = approval_invalidation.material_snapshot(db, matter) if changed else (None, {})
    for field, value in changed.items():
        setattr(matter, field, value)
    _audit(
        db,
        principal,
        object_type="matter",
        object_id=matter.number,
        entity=matter.entity,
        before=current,
        changed=changed,
        warnings=warnings,
    )
    db.flush()
    approval_invalidation.after_record_edit(db, matter, before, principal, "terms edit")
    return _out(terms.values_of(matter), finance_reasons_for(db, matter))


def _triage_record(db, request_id: uuid.UUID, principal) -> RequestRecord:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = db.get(RequestRecord, request_id)
    if record is None or not principal.in_entity(record.entity):
        raise NotFound(REQUEST_NOT_FOUND)
    return record


def _request_values(record: RequestRecord) -> dict:
    return {
        **terms.for_request(record.answers, record.terms_overrides),
        "value_amount": record.value_amount,
        "value_currency": record.value_currency or "NGN",
    }


def _request_out(db, record: RequestRecord) -> MatterTerms:
    values = _request_values(record)
    code, agreement = _type_codes(db, record.request_type_id)
    return _out(values, terms.finance_reasons(values, code, agreement))


@router.get("/triage/{request_id}/terms", response_model=MatterTerms)
def request_terms(request_id: uuid.UUID, db: Db, principal: CurrentUser) -> MatterTerms:
    return _request_out(db, _triage_record(db, request_id, principal))


@router.patch("/triage/{request_id}/terms", response_model=MatterTerms)
def update_request_terms(
    request_id: uuid.UUID, payload: RequestTermsUpdate, db: Db, principal: CurrentUser
) -> MatterTerms:
    record = _triage_record(db, request_id, principal)
    request_edits.lock(db, request_id)
    if record.status not in TRIAGE_STATES:
        raise Conflict(
            f"This request is {record.status.replace('_', ' ')}. Correct its dates and "
            "money on the matter instead."
        )
    request_edits.ensure_read(record, payload.revision)

    current = _request_values(record)
    changed, warnings = _checked(payload, current)
    overrides = dict(record.terms_overrides or {})
    for field, value in changed.items():
        if field == "value_amount":
            record.value_amount = value
        elif field == "value_currency":
            record.value_currency = value
        else:
            overrides[field] = value
    record.terms_overrides = terms.stored(overrides)
    request_edits.settle(record, *changed)
    _audit(
        db,
        principal,
        object_type="request",
        object_id=record.reference,
        entity=record.entity,
        before=current,
        changed=changed,
        warnings=warnings,
    )
    db.flush()
    return _request_out(db, record)
