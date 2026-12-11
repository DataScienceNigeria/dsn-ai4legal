"""The document review agent's endpoints, blockers 18, 19 and 20.

Legal only. A requester never reaches these routes: the portal allow-list does
not name them, so the portal guard answers not found before the handler runs.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.v1.counterparties import registered_address
from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db
from app.core.errors import NotFound, Refused, ValidationFailed
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.library import Template, TemplateVersion
from app.db.models.matter import Matter
from app.db.models.organisation import Organisation
from app.db.models.review_check import GenerationFinding, GenerationReview
from app.domain.enums import DocumentType, Role
from app.services import approvals as approval_service
from app.services import document_review as review_service
from app.services import external_copy, merge_fields

router = APIRouter(tags=["document-review"])

MATTER_NOT_FOUND = "That matter was not found."
DOCUMENT_NOT_FOUND = "That document was not found."
TEMPLATE_NOT_FOUND = "That template version was not found."
FINDING_NOT_FOUND = "That finding was not found."
REVIEW_NOT_FOUND = "That review was not found."
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
LEGAL = (Role.COUNSEL, Role.HEAD_OF_LEGAL)


class CheckRequest(BaseModel):
    template_reference: str = Field(min_length=1, max_length=40)
    facts: dict = Field(default_factory=dict)


class ConfirmValue(BaseModel):
    template_reference: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=64)


class ReasonBody(BaseModel):
    reason: str = Field(default="", max_length=4000)


def _reason(body: ReasonBody) -> str:
    reason = (body.reason or "").strip()
    if len(reason) < review_service.MIN_REASON:
        raise ValidationFailed(
            "A reason is required.",
            {
                "reason": f"Give a reason of at least {review_service.MIN_REASON} characters "
                "so the next reviewer knows why."
            },
        )
    if len(reason) > review_service.MAX_REASON:
        raise ValidationFailed(
            "The reason is too long.",
            {"reason": f"Keep the reason under {review_service.MAX_REASON} characters."},
        )
    return reason


def _matter(db, principal, matter_id: uuid.UUID) -> Matter:
    principal.require_role(*LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None or not principal.in_entity(matter.entity):
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    return matter


def _document(db, principal, document_id: uuid.UUID) -> Document:
    principal.require_role(*LEGAL)
    document = db.get(Document, document_id)
    if document is None or not principal.in_entity(document.entity):
        raise NotFound(DOCUMENT_NOT_FOUND)
    access.ensure_document(db, principal, document, DOCUMENT_NOT_FOUND)
    return document


def template_for(db, matter: Matter, reference: str) -> TemplateVersion:
    """A template version the matter's entity may use, or not found.

    A version of a template that does not apply to the matter's entity reads as
    absent, the same answer as a reference that does not exist.
    """
    version = db.execute(
        select(TemplateVersion).where(TemplateVersion.reference == reference)
    ).scalar_one_or_none()
    if version is None:
        raise NotFound(TEMPLATE_NOT_FOUND)
    template = db.get(Template, version.template_id)
    if template is None or matter.entity not in (template.entity_applicability or []):
        raise NotFound(TEMPLATE_NOT_FOUND)
    return version


def _records(db, matter: Matter) -> tuple[Organisation | None, Counterparty | None]:
    organisation = db.execute(
        select(Organisation).where(Organisation.entity_code == matter.entity)
    ).scalar_one_or_none()
    counterparty = db.get(Counterparty, matter.counterparty_id) if matter.counterparty_id else None
    return organisation, counterparty


def base_facts(
    matter: Matter, organisation: Organisation | None, counterparty: Counterparty | None
) -> tuple[dict, dict]:
    """The facts every generation starts from, and the record each one came from."""
    facts = {
        "matter_number": matter.number,
        "our_entity": organisation.legal_name if organisation else matter.entity,
        "our_trading_name": organisation.trading_name if organisation else None,
        "our_address": organisation.registered_address if organisation else None,
        "our_registration_number": organisation.registration_number if organisation else None,
        "our_tax_identification_number": (
            organisation.tax_identification_number if organisation else None
        ),
        "our_signatory": organisation.signatory_name if organisation else None,
        "our_signatory_title": organisation.signatory_title if organisation else None,
        "counterparty": counterparty.legal_name if counterparty else None,
        "counterparty_jurisdiction": counterparty.jurisdiction if counterparty else None,
        "counterparty_address": (
            registered_address(counterparty.addresses) if counterparty else None
        ),
        "counterparty_registration_number": (
            counterparty.registration_number if counterparty else None
        ),
        "effective_date": date.today().isoformat(),
        "governing_law": organisation.default_jurisdiction if organisation else "Nigeria",
        "value_amount": float(matter.value_amount) if matter.value_amount else None,
        "value_currency": matter.value_currency,
        "privacy_flag": matter.privacy_flag,
    }
    sources = {}
    for name in facts:
        if name.startswith("our_") or name == "governing_law":
            sources[name] = "organisation"
        elif name.startswith("counterparty"):
            sources[name] = "counterparty"
        else:
            sources[name] = "matter"
    return facts, sources


def hard_blocks(db, matter: Matter, counterparty: Counterparty | None) -> list[str]:
    blocks = []
    if counterparty is None:
        blocks.append("The matter has no counterparty. Link one before generating.")
    dpia = review_service.dpia_block(db, matter)
    if dpia:
        blocks.append(dpia)
    return blocks


def _finding_out(item: GenerationFinding) -> dict:
    return {
        "id": str(item.id),
        "stage": item.stage,
        "origin": item.origin,
        "category": item.category,
        "severity": item.severity,
        "field": item.field,
        "title": item.title,
        "values": [
            {
                **value,
                "source_label": review_service.SOURCE_LABELS.get(
                    value.get("source", ""), value.get("source")
                ),
            }
            for value in item.values or []
        ],
        "location": item.location,
        "suggested_fix": item.suggested_fix,
        "status": item.status,
        "carried": item.carried_from_id is not None,
        "dismissal_reason": item.dismissal_reason,
        "dismissed_by": item.dismissed_by_name,
        "dismissed_at": item.dismissed_at.isoformat() if item.dismissed_at else None,
    }


def _review_out(review: GenerationReview | None) -> dict | None:
    if review is None:
        return None
    return {
        "id": str(review.id),
        "stage": review.stage,
        "status": review.status,
        "agent_outcome": review.agent_outcome,
        "agent_error": review.agent_error,
        "model": review.model,
        "prompt_version": review.prompt_version,
        "latency_ms": review.latency_ms,
        "run_by": review.run_by_name,
        "run_at": review.created_at.isoformat() if review.created_at else None,
        "override_reason": review.override_reason,
        "override_by": review.override_by_name,
    }


def _pre_payload(state: dict) -> dict:
    return {
        "fields": state["fields"],
        "hard_blocks": state["hard_blocks"],
        "unconfirmed": state["unconfirmed"],
        "review": _review_out(state["review"]),
        "stale": state["stale"],
        "findings": [_finding_out(f) for f in state["findings"]],
        "agent_blocks": state["agent_blocks"],
        "can_generate": not (state["hard_blocks"] or state["unconfirmed"] or state["agent_blocks"]),
    }


def generation_state(db, matter: Matter, version: TemplateVersion, facts: dict) -> dict:
    organisation, counterparty = _records(db, matter)
    inputs = review_service.pre_inputs(
        db,
        matter=matter,
        version=version,
        organisation=organisation,
        counterparty=counterparty,
        facts=facts,
        address_of=registered_address,
        base=base_facts(matter, organisation, counterparty),
    )
    return review_service.pre_state(
        db,
        matter=matter,
        version=version,
        inputs=inputs,
        hard_blocks=hard_blocks(db, matter, counterparty),
    )


@router.post("/matters/{matter_id}/generation-check", dependencies=[Assigned])
def generation_check(
    matter_id: uuid.UUID, payload: CheckRequest, db: Db, principal: CurrentUser
) -> dict:
    """Every field grouped by state, the hard blocks and the last review, without running it."""
    matter = _matter(db, principal, matter_id)
    version = template_for(db, matter, payload.template_reference)
    from app.services.record_class import guard_usable_on_matter

    _template = db.get(Template, version.template_id)
    guard_usable_on_matter(
        matter,
        _template,
        field="template_reference",
        name=_template.name if _template else payload.template_reference,
    )
    return _pre_payload(generation_state(db, matter, version, payload.facts))


@router.post("/matters/{matter_id}/generation-review", dependencies=[Assigned])
def run_generation_review(
    matter_id: uuid.UUID, payload: CheckRequest, db: Db, principal: CurrentUser
) -> dict:
    matter = _matter(db, principal, matter_id)
    version = template_for(db, matter, payload.template_reference)
    organisation, counterparty = _records(db, matter)
    inputs = review_service.pre_inputs(
        db,
        matter=matter,
        version=version,
        organisation=organisation,
        counterparty=counterparty,
        facts=payload.facts,
        address_of=registered_address,
        base=base_facts(matter, organisation, counterparty),
    )
    review = review_service.run_pre(
        db,
        matter=matter,
        version=version,
        inputs=inputs,
        counterparty=counterparty,
        principal=principal,
        address_of=registered_address,
    )
    audit.record(
        db,
        action="generation_review_run",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        detail=(
            f"Pre-generation review of {version.reference}: {review.finding_count} findings, "
            f"agent {review.agent_outcome}."
        ),
    )
    state = review_service.pre_state(
        db,
        matter=matter,
        version=version,
        inputs=inputs,
        hard_blocks=hard_blocks(db, matter, counterparty),
    )
    return _pre_payload(state)


@router.post("/matters/{matter_id}/confirmed-values", dependencies=[Assigned])
def confirm_value(
    matter_id: uuid.UUID, payload: ConfirmValue, db: Db, principal: CurrentUser
) -> dict:
    """Legal confirms a value the requester supplied, exactly as it stands now."""
    matter = _matter(db, principal, matter_id)
    version = template_for(db, matter, payload.template_reference)
    organisation, counterparty = _records(db, matter)
    inputs = review_service.pre_inputs(
        db,
        matter=matter,
        version=version,
        organisation=organisation,
        counterparty=counterparty,
        facts={},
        address_of=registered_address,
        base=base_facts(matter, organisation, counterparty),
    )
    row = next((r for r in inputs["rows"] if r["name"] == payload.name), None)
    if row is None:
        raise ValidationFailed(
            "That field is not in the template.", {"name": "Choose a field the template uses."}
        )
    if row["value"] in (None, ""):
        raise ValidationFailed(
            "There is no value to confirm.", {"name": "Enter a value before confirming it."}
        )
    if row["source"] != "intake":
        raise ValidationFailed(
            "Only a value from the request needs confirming.",
            {"name": "This value comes from a record, not from the requester."},
        )
    record = review_service.confirm_value(matter, payload.name, row["value"], principal.name)
    audit.record(
        db,
        action="generation_value_confirmed",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        detail=f"{row['label']} confirmed as supplied by the requester.",
    )
    return {"name": payload.name, **record}


@router.post("/generation-findings/{finding_id}/dismiss")
def dismiss_finding(
    finding_id: uuid.UUID, payload: ReasonBody, db: Db, principal: CurrentUser
) -> dict:
    principal.require_role(*LEGAL)
    finding = db.get(GenerationFinding, finding_id)
    if finding is None or not principal.in_entity(finding.entity):
        raise NotFound(FINDING_NOT_FOUND)
    matter = db.get(Matter, finding.matter_id)
    if matter is None:
        raise NotFound(FINDING_NOT_FOUND)
    access.ensure_matter(db, principal, matter, FINDING_NOT_FOUND)
    reason = _reason(payload)
    if finding.status != review_service.OPEN:
        raise Refused(
            "Only an open finding can be dismissed.",
            [f"This finding is {finding.status}. Run the review again to see the current ones."],
        )
    finding.status = review_service.DISMISSED
    finding.dismissal_reason = reason
    finding.dismissed_by_id = uuid.UUID(principal.user_id)
    finding.dismissed_by_name = principal.name
    finding.dismissed_at = datetime.now(UTC)
    audit.record(
        db,
        action="generation_finding_dismissed",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        reason=reason,
        detail=f"{finding.category} on {finding.field or 'document'} dismissed: {reason}",
    )
    db.flush()
    return _finding_out(finding)


@router.post("/generation-reviews/{review_id}/override")
def override_review(
    review_id: uuid.UUID, payload: ReasonBody, db: Db, principal: CurrentUser
) -> dict:
    """Legal proceeds without the agent when it could not run, with a recorded reason."""
    principal.require_role(*LEGAL)
    review = db.get(GenerationReview, review_id)
    if review is None or not principal.in_entity(review.entity):
        raise NotFound(REVIEW_NOT_FOUND)
    matter = db.get(Matter, review.matter_id)
    if matter is None:
        raise NotFound(REVIEW_NOT_FOUND)
    access.ensure_matter(db, principal, matter, REVIEW_NOT_FOUND)
    reason = _reason(payload)
    if review.agent_outcome == "ok":
        raise Refused(
            "The review ran, so there is nothing to override.",
            ["Fix or dismiss its findings instead."],
        )
    review.override_reason = reason
    review.override_by_id = uuid.UUID(principal.user_id)
    review.override_by_name = principal.name
    review.override_at = datetime.now(UTC)
    audit.record(
        db,
        action="generation_review_overridden",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        reason=reason,
        detail=f"{review.stage} review proceeded without the agent: {reason}",
    )
    return _review_out(review)


def _current_values(db, matter: Matter) -> tuple[dict, dict]:
    from app.db.models.intake import Request

    organisation, counterparty = _records(db, matter)
    request = db.get(Request, matter.request_id) if matter.request_id else None
    base, base_sources = base_facts(matter, organisation, counterparty)
    values, sources = merge_fields.collect(
        matter=matter,
        organisation=organisation,
        counterparty=counterparty,
        answers=request.answers if request else None,
        today=datetime.now(UTC).date(),
        address_of=registered_address,
    )
    for name, value in base.items():
        if name not in values and value not in (None, ""):
            values[name] = value
            sources[name] = base_sources[name]
    return values, sources


NO_EXTERNAL = "Only a Word document has an external copy."


def _external(document: Document) -> tuple[external_copy.ExternalCopy | None, str | None]:
    from app.api.v1.approvals import _internal_file

    data = _internal_file(document)
    if data is None or not data.startswith(b"PK"):
        return None, NO_EXTERNAL
    try:
        return external_copy.make(data), None
    except external_copy.ExternalCopyFailed as exc:
        return None, str(exc)


def _post_payload(db, document: Document) -> dict:
    review, findings = review_service.post_review(db, document)
    generated = (
        bool(document.template_version_ref)
        or document.document_type == DocumentType.DSN_REVISION.value
    )
    blocks = review_service.post_blocks(db, document, "approve or sign") if generated else []
    matter = db.get(Matter, document.matter_id) if review and document.matter_id else None
    values_hash = (
        review_service.values_fingerprint(review_service.current_compared(db, matter))
        if matter
        else None
    )
    return {
        "generated": generated,
        "review": _review_out(review),
        "stale": review_service.post_stale(review, document, values_hash),
        "findings": [_finding_out(f) for f in findings],
        "blocks": blocks,
        "party_details_changed": bool(document.party_details_changed),
    }


def run_document_review(db, document: Document, principal) -> GenerationReview:
    matter = db.get(Matter, document.matter_id)
    current, sources = _current_values(db, matter)
    review, party_changed, material_changed = review_service.run_post(
        db,
        matter=matter,
        document=document,
        current=current,
        current_sources=sources,
        principal=principal,
    )
    reasons = []
    _, counterparty = _records(db, matter)
    register = {
        "legal_name": counterparty.legal_name if counterparty else None,
        "registration_number": counterparty.registration_number if counterparty else None,
        "registered_address": (
            registered_address(counterparty.addresses) if counterparty else None
        ),
    }
    confirmed = (document.party_details_cleared or {}).get("register") == register
    if party_changed and not document.party_details_changed and not confirmed:
        document.party_details_changed = {
            "fields": party_changed,
            "at": datetime.now(UTC).isoformat(),
            "by": principal.name,
            "register": register,
        }
        reasons.append("the counterparty's details changed")
    if material_changed:
        reasons.append("material values changed: " + ", ".join(material_changed))
    if reasons:
        invalidated = approval_service.invalidate_for_hash(
            db,
            matter.id,
            document.content_hash,
            f"The document review found that {'; '.join(reasons)}.",
        )
        if invalidated:
            audit.record(
                db,
                action="approvals_invalidated",
                object_type="matter",
                object_id=matter.number,
                actor_id=principal.user_id,
                actor_label=principal.name,
                entity=matter.entity,
                detail=f"{len(invalidated)} approvals invalidated by the document review.",
            )
    audit.record(
        db,
        action="document_review_run",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        detail=(
            f"Post-generation review: {review.finding_count} findings, "
            f"agent {review.agent_outcome}."
        ),
    )
    return review


@router.get("/documents/{document_id}/review")
def document_review_state(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    document = _document(db, principal, document_id)
    payload = _post_payload(db, document)
    copy, problem = _external(document)
    payload["external"] = (
        {"available": True, "removed": copy.removed, "paragraphs": copy.paragraphs, "error": None}
        if copy
        else {"available": False, "removed": [], "paragraphs": 0, "error": problem}
    )
    return payload


@router.post("/documents/{document_id}/review", dependencies=[Assigned])
def rerun_document_review(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    document = _document(db, principal, document_id)
    if document.matter_id is None:
        raise Refused("Only a document generated on a matter can be reviewed.")
    run_document_review(db, document, principal)
    db.flush()
    return document_review_state(document_id, db, principal)


@router.get("/documents/{document_id}/external-copy")
def download_external_copy(document_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    """The copy that leaves the platform, with the internal drafting material removed."""
    document = _document(db, principal, document_id)
    review_service.refuse_unaccepted_ai_draft(document, "send an external copy")
    copy, problem = _external(document)
    if copy is None:
        raise Refused("There is no external copy for this document.", [problem or NO_EXTERNAL])
    audit.record(
        db,
        action="external_copy_downloaded",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=document.entity,
        detail=f"{len(copy.removed)} internal items removed.",
    )
    filename = "".join(c if c.isalnum() or c in " -_," else "_" for c in document.name)
    return Response(
        content=copy.data,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename} (external).docx"'},
    )
