"""Triage and matters, M02."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from datetime import date as DateType
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.core import access, audit
from app.core.assignment import Assigned
from app.core.deps import CurrentUser, Db, WorkingEntity, client_ip
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.db.models.counterparty import Counterparty
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import (
    CompletionDateChange,
    DecisionRecord,
    Matter,
    MatterAccess,
    MatterLink,
    MatterTransition,
)
from app.db.models.organisation import User
from app.domain import intake_form, terms, tiering
from app.domain.enums import AUTHORITY_MATRIX, AuthorityLevel, MatterState, RiskTier, Role
from app.domain.sla import ClockSegment, evaluate
from app.domain.state_machine import (
    CONCLUDED_STATES,
    IllegalTransition,
    assert_transition,
    permitted_next,
)
from app.schemas.common import Ack, DecisionOut, DecisionRequest, TransitionRequest
from app.schemas.intake import (
    AcceptRequest,
    AttachmentBrief,
    CloseRequest,
    RequestAnswer,
    RequestDetail,
    ReturnRequest,
    SettleConflict,
    TriageProposal,
)
from app.schemas.matters import (
    CounterpartyLink,
    LinkRequest,
    MatterListItem,
    MatterOut,
    MatterUpdate,
    ReassignRequest,
    RequestRename,
    RestrictRequest,
    SlaOut,
    TierOverride,
)
from app.services import (
    approval_invalidation,
    counterparty_route,
    executed_agreements,
    memory,
    notifications,
    request_edits,
    sequences,
)
from app.services import triage_classification as classifying

MATTER_NOT_FOUND = "That matter was not found."
REQUEST_NOT_FOUND = "That request was not found."

router = APIRouter(tags=["matters"])


def _triage_record(
    db, request_id: uuid.UUID, principal, *, lock: bool = False
) -> RequestRecord:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    record = (
        request_edits.lock(db, request_id) if lock else db.get(RequestRecord, request_id)
    )
    if record is None or not principal.in_entity(record.entity):
        raise NotFound(REQUEST_NOT_FOUND)
    return record


def _legal_owner(db, owner_id: uuid.UUID, entity: str) -> User:
    owner = db.get(User, owner_id)
    if owner is None:
        raise NotFound("That user was not found.")
    legal = {Role.COUNSEL.value, Role.HEAD_OF_LEGAL.value}
    if not legal & set(owner.roles or []):
        raise ValidationFailed(
            f"{owner.name} cannot own a matter.",
            {"owner_id": "Choose a Legal Associate or the Head of Legal."},
        )
    if entity not in (owner.entity_codes or []):
        raise ValidationFailed(
            f"{owner.name} does not work for {entity}.",
            {"owner_id": f"Choose a lawyer who works for {entity}."},
        )
    return owner


def _tier_inputs(record: RequestRecord, counterparty: Counterparty | None) -> tiering.TierInputs:
    request_type = record.request_type
    return tiering.TierInputs(
        agreement_type=request_type.agreement_type,
        value_amount=float(record.value_amount) if record.value_amount else None,
        value_threshold=float(request_type.value_threshold)
        if request_type.value_threshold
        else None,
        counterparty_class=counterparty.relationship_class if counterparty else None,
        personal_data=record.personal_data,
        special_category_data=record.special_category_data,
        cross_border_transfer=record.leaves_nigeria,
        deviates_from_template=bool(record.answers.get("their_paper"))
        or request_type.code == intake_form.COUNTERPARTY_REVIEW
        or record.answers.get("draft_provided") == intake_form.YES,
        no_approved_position=bool(record.answers.get("no_approved_position")),
        long_term_or_exclusive=bool(record.answers.get("exclusivity"))
        or record.answers.get("exclusive") == intake_form.YES,
    )


def _propose_owner(db, record: RequestRecord, tier: RiskTier) -> tuple[User | None, str]:
    """Propose an owner from workload and specialism (LOP-M02-US-02)."""
    specialism = record.request_type.practice_code.lower()
    needs_counsel = tier in {RiskTier.TIER_3, RiskTier.TIER_4}
    wanted = (
        [Role.COUNSEL.value, Role.HEAD_OF_LEGAL.value]
        if needs_counsel
        else [
            Role.COUNSEL.value,
            Role.COUNSEL.value,
        ]
    )

    candidates = [
        user
        for user in db.execute(select(User).where(User.active.is_(True))).scalars()
        if set(user.roles or []) & set(wanted) and record.entity in user.entity_codes
    ]
    if not candidates:
        return None, "No eligible owner is available in this entity."

    def rank(user: User) -> tuple[int, int]:
        matches_specialism = specialism in [s.lower() for s in (user.specialisms or [])]
        return (0 if matches_specialism else 1, user.workload)

    best = sorted(candidates, key=rank)[0]
    matched = specialism in [s.lower() for s in (best.specialisms or [])]
    reason = f"Workload {best.workload} of {best.workload_ceiling}"
    if matched:
        reason += f", {record.request_type.practice_code} specialism"
    if needs_counsel:
        reason += ", tier requires legal staff"
    return best, reason


@router.get("/triage")
def triage_queue(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    _: Any = None,
    record_class: str | None = Query(default=None),
) -> list[dict]:
    """New requests, sorted by declared deadline then derived urgency."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    stmt = select(RequestRecord).where(
        RequestRecord.entity == entity,
        RequestRecord.status.in_(
            [MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value]
        ),
    )
    if record_class:
        stmt = stmt.where(
            RequestRecord.record_class.in_(
                [c.strip() for c in record_class.split(",") if c.strip()]
            )
        )
    records = list(
        db.execute(
            stmt
            .order_by(
                RequestRecord.urgent.desc(),
                RequestRecord.required_date.asc().nulls_last(),
                RequestRecord.created_at,
            )
        ).scalars()
    )

    queue = []
    for record in records:
        counterparty = (
            db.get(Counterparty, record.counterparty_id) if record.counterparty_id else None
        )
        outcome = tiering.derive_tier(_tier_inputs(record, counterparty))
        age = datetime.now(UTC) - record.created_at
        queue.append(
            {
                "request_id": str(record.id),
                "reference": record.reference,
                "entity": record.entity,
                "request_type": record.request_type.business_label,
                "counterparty": record.proposed_counterparty
                or (counterparty.legal_name if counterparty else None),
                "privacy_flag": record.privacy_flag,
                "age_hours": round(age.total_seconds() / 3600, 1),
                "suggested_tier": outcome.tier.value,
                "required_date": record.required_date,
                "counterparty_deadline": record.counterparty_deadline,
                "urgent": record.urgent,
                "requester_department": record.requester_department,
                "subject": record.subject,
            }
        )
    return queue


@router.patch("/triage/{request_id}")
def rename_request(
    request_id: uuid.UUID, payload: RequestRename, db: Db, principal: CurrentUser
) -> TriageProposal:
    """Correct the subject a request arrived under, before it becomes a matter.

    Requesters describe their own problem, and the description is often the
    counterparty's name or a sentence of context rather than the piece of work.
    Triage is where that is put right, because the subject becomes the matter
    title at acceptance and everything downstream reads it.

    Only while it is still a request. Once accepted, the matter carries the
    name and is renamed there, so the two cannot drift apart.
    """
    record = _triage_record(db, request_id, principal, lock=True)

    if record.status not in (MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value):
        raise Conflict(
            f"{record.reference} has already left triage. Rename the matter it became, "
            "so the request and the matter cannot disagree about what this is."
        )
    request_edits.ensure_read(record, payload.revision)

    subject = payload.subject.strip()
    if not subject:
        raise ValidationFailed(
            "A request needs a subject.",
            {"subject": "Give it something a colleague could recognise it by."},
        )

    before = record.subject
    record.subject = subject
    request_edits.settle(record, request_edits.SUBJECT)

    audit.record(
        db,
        action="request_renamed",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        before_state={"subject": before},
        after_state={"subject": subject, "reason": payload.reason},
    )
    return triage_detail(request_id, db, principal)


@router.get("/triage/{request_id}")
def triage_detail(request_id: uuid.UUID, db: Db, principal: CurrentUser) -> TriageProposal:
    record = _triage_record(db, request_id, principal)

    counterparty = db.get(Counterparty, record.counterparty_id) if record.counterparty_id else None
    outcome = tiering.derive_tier(_tier_inputs(record, counterparty))
    owner, owner_reason = _propose_owner(db, record, outcome.tier)

    record.suggested_tier = outcome.tier.value
    record.tier_rationale = outcome.reasons
    record.suggested_owner_id = owner.id if owner else None
    record.owner_rationale = owner_reason
    if record.status == MatterState.SUBMITTED.value:
        _transition_request(db, record, MatterState.IN_TRIAGE, principal, None)

    return TriageProposal(
        tier=outcome.tier.value,
        tier_rationale=outcome.reasons,
        tier_1_eligible=outcome.tier_1_eligible,
        triggers_privacy_assessment=outcome.triggers_privacy_assessment,
        proposed_owner=owner.id if owner else None,
        owner_rationale=owner_reason,
        request=_request_detail(db, record),
        classification=classifying.options(db, record)
        if record.status in {MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value}
        else None,
    )


@router.post("/triage/{request_id}/conflicts/{field}")
def settle_conflict(
    request_id: uuid.UUID,
    field: str,
    payload: SettleConflict,
    db: Db,
    principal: CurrentUser,
) -> TriageProposal:
    """Legal keeps its correction or takes the requester's newer answer."""
    record = _triage_record(db, request_id, principal, lock=True)
    if record.status not in (MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value):
        raise Conflict(f"This request is {record.status.replace('_', ' ')} and has left triage.")
    request_edits.ensure_read(record, payload.revision)
    if field not in record.edit_conflicts:
        raise NotFound("There is nothing to settle for that field.")

    settled = next(
        item for item in request_edits.conflicts_of(db, record) if item["field"] == field
    )
    if payload.use == "requester":
        request_edits.use_answer(record, field)
    else:
        request_edits.settle(record, field)
    audit.record(
        db,
        action="request_conflict_settled",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        before_state=settled,
        after_state={"field": field, "used": payload.use},
    )
    db.flush()
    return triage_detail(request_id, db, principal)


def _answer_labels(record: RequestRecord) -> list[RequestAnswer]:
    """The requester's answers, each under the question they were asked.

    A field defined on the type but never answered is left out. A field the
    form no longer defines is still shown, under its own name, because the
    request was made under the form as it stood.
    """
    labels = {
        field.get("name"): field.get("label", field.get("name", ""))
        for field in (record.request_type.fields or [])
        if isinstance(field, dict)
    }
    answers: list[RequestAnswer] = []
    for name, value in (record.answers or {}).items():
        if value in (None, "", []):
            continue
        answers.append(
            RequestAnswer(
                name=name,
                label=labels.get(name) or name.replace("_", " ").capitalize(),
                value=_readable(value),
            )
        )
    return answers


def _readable(value: object) -> str:
    """A stored answer as the requester would recognise it.

    The form posts booleans as the strings "true" and "false", and a triage
    screen reading `False` is asking the reader to translate.
    """
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return "Yes" if value.lower() == "true" else "No"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def _guided_sections(db, record: RequestRecord, answers: dict | None) -> list[dict]:
    if not answers:
        return []
    sections = intake_form.answer_sections(record.request_type.code, answers)
    chosen = answers.get("existing_counterparty")
    counterparty = None
    if chosen and chosen != intake_form.NOT_LISTED["value"]:
        counterparty = db.get(Counterparty, uuid.UUID(chosen))
    agreement = executed_agreements.find(db, record.entity, answers.get("existing_contract"))
    for section in sections:
        for answer in section["answers"]:
            if answer["name"] == "existing_counterparty" and counterparty:
                answer["value"] = counterparty.legal_name
            if answer["name"] == "existing_contract" and agreement:
                answer["value"] = (
                    f"{executed_agreements.name_of(db, agreement)}, {agreement.reference}"
                )
    return sections


def _proposed_route(record: RequestRecord):
    from app.domain.agreements import AGREEMENT_TYPES

    raw = record.proposed_route
    if not isinstance(raw, dict) or not raw:
        return {
            "agreement_type": "",
            "agreement_label": "Not proposed",
            "template": None,
            "template_candidates": [],
            "also_consider": [],
            "reasons": [],
        }
    route = dict(raw)
    route.setdefault("template", None)
    route.setdefault("template_candidates", [])
    route.setdefault("also_consider", [])
    route.setdefault("reasons", [])
    agreement_type = route.get("agreement_type") or ""
    route["agreement_type"] = agreement_type
    if not route.get("agreement_label"):
        route["agreement_label"] = AGREEMENT_TYPES.get(agreement_type, "Not proposed")
    return route


def _request_detail(db, record: RequestRecord) -> RequestDetail:
    requester = db.get(User, record.requester_id)
    raised_from = (
        db.get(RequestRecord, record.raised_from_id) if record.raised_from_id else None
    )
    sections = _guided_sections(db, record, record.answers if record.guided else None)
    original = _guided_sections(db, record, record.original_answers)
    return RequestDetail(
        id=record.id,
        reference=record.reference,
        entity=record.entity,
        request_type=record.request_type.business_label,
        subject=record.subject,
        purpose=record.purpose,
        requester_name=requester.name if requester else None,
        requester_email=requester.work_email if requester else None,
        requester_department=record.requester_department,
        urgent=record.urgent,
        urgency_reason=record.urgency_reason,
        counterparty_deadline=record.counterparty_deadline,
        proposed_counterparty=record.proposed_counterparty,
        required_date=record.required_date,
        value_amount=float(record.value_amount) if record.value_amount is not None else None,
        value_currency=record.value_currency,
        personal_data=record.personal_data,
        special_category_data=record.special_category_data,
        third_party_confidential=record.third_party_confidential,
        leaves_nigeria=record.leaves_nigeria,
        privacy_reasons=list(record.privacy_reasons or []),
        status=record.status,
        submitted_at=record.created_at,
        answers=[] if record.guided else _answer_labels(record),
        sections=sections,
        original_sections=original if original != sections else [],
        proposed_route=_proposed_route(record),
        attachments=[
            AttachmentBrief(
                id=attachment.id,
                filename=attachment.filename,
                content_type=attachment.content_type,
                size_bytes=attachment.size_bytes,
                scan_status=attachment.scan_status,
                purpose=attachment.purpose,
                replaced_at=attachment.replaced_at,
            )
            for attachment in record.attachments
        ],
        revision=record.revision,
        raised_from_id=record.raised_from_id,
        raised_from_reference=raised_from.reference if raised_from else None,
        edits=request_edits.history(
            db,
            record,
            lambda answers: _guided_sections(db, record, answers if record.guided else None),
        ),
        edit_conflicts=request_edits.conflicts_of(db, record),
    )


REQUEST_ACTION_KINDS = ["urgent_request", "privacy_flag", "request_resubmitted"]


def _transition_request(
    db, record: RequestRecord, target: MatterState, principal, reason: str | None
) -> None:
    record.status = target.value
    if target not in (MatterState.SUBMITTED, MatterState.IN_TRIAGE):
        notifications.resolve(db, kinds=REQUEST_ACTION_KINDS, target_id=record.id)
    audit.record(
        db,
        action="request_transition",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"status": target.value, "reason": reason},
    )


@router.post("/triage/{request_id}/accept", response_model=MatterOut, status_code=201)
def accept_request(
    request_id: uuid.UUID,
    payload: AcceptRequest,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
) -> Matter:
    """Accepting a request generates a matter number and starts the clock.

    A matter number is issued at acceptance, not at submission.
    """
    record = _triage_record(db, request_id, principal, lock=True)
    if record.status not in {MatterState.SUBMITTED.value, MatterState.IN_TRIAGE.value}:
        raise Conflict(f"This request is {record.status.replace('_', ' ')} and cannot be accepted.")
    request_edits.ensure_read(record, payload.revision)
    if record.edit_conflicts:
        raise ValidationFailed(
            "The requester changed answers Legal had corrected. Choose which to use first.",
            {
                "edit_conflicts": "Still to settle: "
                + ", ".join(request_edits.LABELS[field] for field in record.edit_conflicts)
                + "."
            },
        )

    counterparty = db.get(Counterparty, record.counterparty_id) if record.counterparty_id else None
    outcome = tiering.derive_tier(_tier_inputs(record, counterparty))
    tier = outcome.tier
    rationale = list(outcome.reasons)
    overridden = False

    if payload.tier and payload.tier != outcome.tier.value:
        proposed = RiskTier(payload.tier)
        lowering = proposed.value < outcome.tier.value
        if lowering and not tiering.may_lower_tier(
            principal.is_head_of_legal, payload.tier_change_reason
        ):
            raise Forbidden("A tier may only be lowered by the legal lead, with a recorded reason.")
        if not payload.tier_change_reason:
            raise ValidationFailed(
                "A tier change must be recorded with a reason.",
                {"tier_change_reason": "State why the derived tier does not apply."},
            )
        tier = proposed
        overridden = True
        rationale.append(
            f"Overridden to {tier.value} by {principal.name}: {payload.tier_change_reason}"
        )

    if payload.restricted:
        principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)

    owner_id = payload.owner_id or record.suggested_owner_id
    if owner_id is not None:
        owner_id = _legal_owner(db, owner_id, record.entity).id

    proposal, confirmed, link, problems = classifying.confirm(db, record, payload)
    from app.db.models.library import Template
    from app.services.record_class import guard_usable_on_matter

    template = (
        db.get(Template, uuid.UUID(confirmed["template_id"]))
        if confirmed.get("template_id")
        else None
    )
    for field, item, label in (
        ("counterparty_id", counterparty, getattr(counterparty, "legal_name", "")),
        ("template_id", template, getattr(template, "name", "")),
    ):
        try:
            guard_usable_on_matter(record, item, field=field, name=label)
        except ValidationFailed as refused:
            problems.update(refused.field_errors)
    paper = counterparty_route.is_paper_request(record)
    proposed_playbook = playbook = playbook_reason = None
    if paper and "agreement_type" not in problems:
        proposed_playbook = classifying.proposed_playbook(
            db, record.entity, confirmed["agreement_type"], confirmed["agreement_subtype"]
        )
        proposed_id = proposed_playbook.id if proposed_playbook else None
        chosen_id = (
            payload.playbook_id if "playbook_id" in payload.model_fields_set else proposed_id
        )
        playbook, playbook_reason, playbook_problems = classifying.check_playbook_change(
            db,
            record.entity,
            confirmed["agreement_type"],
            proposed_id,
            chosen_id,
            payload.playbook_change_reason,
        )
        problems.update(playbook_problems)
    if problems:
        raise ValidationFailed("Check the classification before accepting.", problems)

    practice = (payload.practice_code or record.request_type.practice_code).upper()

    now = datetime.now(UTC)
    matter = Matter(
        number=sequences.new_matter_number(db, record.entity, practice),
        entity=record.entity,
        request_id=record.id,
        request_type_id=record.request_type_id,
        practice_code=practice,
        title=record.subject,
        counterparty_id=record.counterparty_id,
        requester_id=record.requester_id,
        responsible_lawyer_id=owner_id,
        priority=payload.priority,
        risk_tier=tier.value,
        tier_rationale=rationale,
        tier_overridden=overridden,
        tier_override_reason=payload.tier_change_reason,
        classification="restricted" if payload.restricted else "confidential",
        status=MatterState.ACCEPTED.value,
        next_action="Assign work and begin drafting",
        due_date=record.required_date,
        sla_target_hours=record.request_type.sla_hours,
        sla_started_at=now,
        privacy_flag=record.privacy_flag,
        privacy_reasons=list(record.privacy_reasons or []),
        value_amount=record.value_amount,
        value_currency=record.value_currency,
        **terms.for_request(record.answers, record.terms_overrides),
        restricted=payload.restricted,
        agreement_type=confirmed["agreement_type"],
        agreement_subtype=confirmed["agreement_subtype"],
        template_id=uuid.UUID(confirmed["template_id"]) if confirmed["template_id"] else None,
        proposed_classification=proposal,
        classification_change_reason=confirmed["reason"],
        related_contract_id=link["related_contract_id"],
        contract_unlisted_reason=link["contract_unlisted_reason"],
        proposed_playbook_id=proposed_playbook.id if proposed_playbook else None,
        review_playbook_id=playbook.id if playbook else None,
        playbook_change_reason=playbook_reason if playbook != proposed_playbook else None,
    )
    from app.services.record_class import inherit_record_class

    inherit_record_class(matter, record)
    db.add(matter)
    db.flush()

    db.add(
        MatterTransition(
            matter_id=matter.id,
            from_state=None,
            to_state=MatterState.ACCEPTED.value,
            actor_id=uuid.UUID(principal.user_id),
            occurred_at=now,
            clock_running=True,
        )
    )

    if payload.restricted:
        db.add(
            MatterAccess(
                matter_id=matter.id,
                user_id=uuid.UUID(principal.user_id),
                granted_by_id=uuid.UUID(principal.user_id),
            )
        )
        if owner_id:
            db.add(
                MatterAccess(
                    matter_id=matter.id,
                    user_id=owner_id,
                    granted_by_id=uuid.UUID(principal.user_id),
                )
            )

    record.status = MatterState.ACCEPTED.value
    notifications.resolve(db, kinds=REQUEST_ACTION_KINDS, target_id=record.id)
    if owner_id:
        owner = db.get(User, owner_id)
        if owner:
            owner.workload += 1
        notifications.raise_in_app(
            db,
            recipient_id=owner_id,
            entity=matter.entity,
            kind="matter_assigned",
            title=f"{matter.number} assigned to you",
            body=f"{matter.title}. {matter.next_action}.",
            target=notifications.Target("matter", matter.id),
            reference=matter.number,
            matter_id=matter.id,
        )

    audit.record(
        db,
        action="matter_created",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"tier": tier.value, "owner": str(owner_id), "restricted": payload.restricted},
        ip_address=client_ip(http_request),
        session_id=principal.session_id,
    )
    if classifying.changed(proposal, confirmed):
        audit.record(
            db,
            action="classification_changed",
            object_type="matter",
            object_id=matter.number,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter.entity,
            before_state={key: proposal[key] for key in classifying.KEYS},
            after_state={key: confirmed[key] for key in classifying.KEYS}
            | {"reason": confirmed["reason"]},
            detail=confirmed["reason"],
            ip_address=client_ip(http_request),
            session_id=principal.session_id,
        )
    if paper:
        counterparty_route.after_accept(db, matter, principal, proposed_playbook, playbook)
    return matter


@router.post("/triage/{request_id}/return")
def return_for_information(
    request_id: uuid.UUID, payload: ReturnRequest, db: Db, principal: CurrentUser
) -> Ack:
    record = _triage_record(db, request_id, principal, lock=True)
    if record.status not in request_edits.OPEN_STATES:
        raise Conflict(f"This request is {record.status.replace('_', ' ')} and has left triage.")
    request_edits.ensure_read(record, payload.revision)

    reason = payload.reason.strip()
    if not reason:
        raise ValidationFailed(
            "Say what is missing.",
            {"reason": "The requester is sent this wording verbatim."},
        )

    record.triage_notes = reason
    _transition_request(db, record, MatterState.RETURNED_FOR_INFORMATION, principal, reason)
    requester = db.get(User, record.requester_id)
    if requester:
        missing = "\n".join(f"- {item}" for item in payload.missing_information)
        notifications.notify(
            db,
            connector_code="mail_administrative",
            recipients=[requester.work_email],
            subject=f"More information needed on {record.reference}",
            body=(
                f"{reason}\n\n{missing}\n\n"
                "No matter number has been issued yet. This message is administrative."
            ),
            record_reference=record.reference,
            target=notifications.Target("portal_request", record.id),
        )
    return Ack(
        message="Returned for information. The requester has been notified and no "
        "matter number was issued."
    )


@router.post("/triage/{request_id}/close")
def close_without_matter(
    request_id: uuid.UUID, payload: CloseRequest, db: Db, principal: CurrentUser
) -> Ack:
    """A preliminary enquiry may be answered and closed without a matter.

    The reason is demanded rather than defaulted. Closing is the one triage
    outcome that produces no matter to carry an explanation, so if the reason
    is not written here it is not written anywhere.
    """
    record = _triage_record(db, request_id, principal, lock=True)
    if record.status not in request_edits.OPEN_STATES:
        raise Conflict(f"This request is {record.status.replace('_', ' ')} and has left triage.")
    request_edits.ensure_read(record, payload.revision)

    reason = payload.reason.strip()
    if not reason:
        raise ValidationFailed(
            "Say why this is being closed.",
            {
                "reason": (
                    "The requester is told, and this is the only place the reason is "
                    "recorded, because closing creates no matter to hold it."
                )
            },
        )

    record.triage_notes = "\n\n".join(part for part in (reason, payload.answer) if part)
    _transition_request(db, record, MatterState.CLOSED_WITHOUT_MATTER, principal, reason)

    requester = db.get(User, record.requester_id)
    if requester:
        answer = f"\n\n{payload.answer}" if payload.answer else ""
        notifications.notify(
            db,
            connector_code="mail_administrative",
            recipients=[requester.work_email],
            subject=f"{record.reference} has been answered and closed",
            body=(
                f"{reason}{answer}\n\n"
                "No matter number was issued. This message is administrative. "
                "Raise a new request if the position changes."
            ),
            record_reference=record.reference,
            target=notifications.Target("portal_request", record.id),
        )
    return Ack(
        message="Answered and closed without a matter. The reason is on the request "
        "record and the requester has been told."
    )


def _transitions_by_matter(db, matter_ids: list) -> dict:
    grouped: dict = {matter_id: [] for matter_id in matter_ids}
    if not matter_ids:
        return grouped
    rows = db.execute(
        select(MatterTransition)
        .where(MatterTransition.matter_id.in_(matter_ids))
        .order_by(MatterTransition.matter_id, MatterTransition.occurred_at)
    ).scalars()
    for transition in rows:
        grouped[transition.matter_id].append(transition)
    return grouped


def _sla_for(db, matter: Matter, transitions: list | None = None) -> SlaOut | None:
    if transitions is None:
        transitions = _transitions_by_matter(db, [matter.id])[matter.id]
    if not transitions:
        return None

    segments: list[ClockSegment] = []
    for index, transition in enumerate(transitions):
        ends_at = transitions[index + 1].occurred_at if index + 1 < len(transitions) else None
        segments.append(
            ClockSegment(
                state=MatterState(transition.to_state),
                started_at=transition.occurred_at,
                ended_at=ends_at,
            )
        )

    status = evaluate(segments, matter.sla_target_hours, MatterState(matter.status))
    return SlaOut(
        target_hours=matter.sla_target_hours,
        elapsed_hours=round(status.elapsed_hours, 2),
        running=status.running,
        breached=status.breached,
        near_breach=status.near_breach,
        remaining_hours=round(status.remaining.total_seconds() / 3600, 2)
        if status.remaining
        else None,
    )


def _decorate(db, matter: Matter, transitions: list) -> MatterListItem:
    item = MatterListItem.model_validate(matter)
    item.days_open = (datetime.now(UTC) - matter.created_at).days
    item.sla = _sla_for(db, matter, transitions)
    return item


@router.get("/matters")
def list_matters(
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
    mine: bool = Query(default=False),
    status: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    record_class: str | None = Query(default=None),
    limit: int = Query(default=100, le=500),
) -> list[MatterListItem]:
    """Row-level security already scopes this to the caller's entities and
    excludes restricted matters they are not named on.

    ``stage`` is "open" for work in hand and "concluded" for matters that have
    reached execution or beyond. Executed matters used to sit in the same list
    as live work, so the count on the navigation counted finished things and a
    matter nobody could act on stayed at the top of the list forever.
    """
    concluded = [state.value for state in CONCLUDED_STATES]
    stmt = access.scope_matters(select(Matter).where(Matter.entity == entity), principal)
    if mine:
        stmt = stmt.where(Matter.responsible_lawyer_id == uuid.UUID(principal.user_id))
    if stage == "open":
        stmt = stmt.where(Matter.status.notin_(concluded))
    elif stage == "concluded":
        stmt = stmt.where(Matter.status.in_(concluded))
    if status:
        stmt = stmt.where(Matter.status == status)
    if tier:
        stmt = stmt.where(Matter.risk_tier == tier)
    if record_class:
        stmt = stmt.where(
            Matter.record_class.in_([c.strip() for c in record_class.split(",") if c.strip()])
        )
    stmt = stmt.order_by(Matter.created_at.desc()).limit(limit)

    matters = list(db.execute(stmt).scalars())
    history = _transitions_by_matter(db, [matter.id for matter in matters])
    return [_decorate(db, matter, history[matter.id]) for matter in matters]


@router.get("/matters/{matter_id}")
def get_matter(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> MatterOut:
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)

    out = MatterOut.model_validate(matter)
    out.days_open = (datetime.now(UTC) - matter.created_at).days
    out.sla = _sla_for(db, matter)
    previous = MatterState(matter.state_before_hold) if matter.state_before_hold else None
    out.permitted_transitions = sorted(
        state.value for state in permitted_next(MatterState(matter.status), previous)
    )
    if matter.restricted:
        audit.record(
            db,
            action="restricted_matter_read",
            object_type="matter",
            object_id=matter.number,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter.entity,
        )
    return out


@router.get("/matters/{matter_id}/request")
def matter_request(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> RequestDetail | None:
    """What the requester actually asked for, on the matter it became.

    A matter carries the legal position. The request carries what a colleague
    said they needed and in what words, and that is what a reader has to check
    the position against. Null where a matter was opened directly rather than
    from a request.
    """
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    if matter.request_id is None:
        return None

    record = db.get(RequestRecord, matter.request_id)
    return _request_detail(db, record) if record else None


@router.patch("/matters/{matter_id}", dependencies=[Assigned])
def update_matter(
    matter_id: uuid.UUID, payload: MatterUpdate, db: Db, principal: CurrentUser
) -> MatterOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    before = {
        "title": matter.title,
        "priority": matter.priority,
        "next_action": matter.next_action,
        "due_date": matter.due_date,
        "blocker": matter.blocker,
    }
    changes = payload.model_dump(exclude_unset=True)
    if "title" in changes:
        title = (changes["title"] or "").strip()
        if not title:
            raise ValidationFailed(
                "A matter needs a name.",
                {"title": "Give it something a colleague could recognise it by."},
            )
        changes["title"] = title

    for field, value in changes.items():
        setattr(matter, field, value)

    # A rename is recorded as a rename. The matter number does not change, so
    # the audit trail and every document reference still resolve, but somebody
    # reading the history later needs to see that the name they are looking for
    # used to be something else.
    if "title" in changes and changes["title"] != before["title"]:
        audit.record(
            db,
            action="matter_renamed",
            object_type="matter",
            object_id=matter.number,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=matter.entity,
            before_state={"title": before["title"]},
            after_state={"title": matter.title},
        )

    audit.record(
        db,
        action="matter_updated",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state=before,
        after_state=changes,
    )
    return get_matter(matter_id, db, principal)


class CompletionDateRequest(BaseModel):
    date: DateType | str | None = None
    agreed_completion_date: DateType | str | None = None
    new_date: DateType | str | None = None
    reason: str = ""


def _completion_date_value(raw: DateType | str | None) -> DateType | None:
    if raw is None or isinstance(raw, DateType):
        return raw
    text = raw.strip()
    if text == "":
        return None
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError(text)
    return DateType.fromisoformat(text)


def _completion_changes(db, matter: Matter) -> list[dict]:
    rows = list(
        db.execute(
            select(CompletionDateChange)
            .where(CompletionDateChange.matter_id == matter.id)
            .order_by(CompletionDateChange.created_at)
        ).scalars()
    )
    return [
        {
            "id": str(row.id),
            "old_date": row.old_date.isoformat() if row.old_date else None,
            "new_date": row.new_date.isoformat() if row.new_date else None,
            "reason": row.reason,
            "changed_by_id": str(row.changed_by_id),
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@router.get("/matters/{matter_id}/completion-date-changes")
def completion_date_changes(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[dict]:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)
    return _completion_changes(db, matter)


@router.post("/matters/{matter_id}/completion-date", dependencies=[Assigned])
def set_completion_date(
    matter_id: uuid.UUID, payload: CompletionDateRequest, db: Db, principal: CurrentUser
) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)
    access.ensure_matter(db, principal, matter, MATTER_NOT_FOUND)

    errors: dict[str, str] = {}
    reason = (payload.reason or "").strip()
    if len(reason) < 10 or len(reason) > 2000:
        errors["reason"] = "Write between 10 and 2000 characters explaining this date."
    fields_set = payload.model_fields_set
    new_date: DateType | None = None
    chosen = next(
        (f for f in ("date", "agreed_completion_date", "new_date") if f in fields_set), None
    )
    if chosen is None:
        errors["date"] = "Choose a date, or clear it by sending null."
    else:
        try:
            new_date = _completion_date_value(getattr(payload, chosen))
        except ValueError:
            errors["date"] = "Choose a real calendar date in the form YYYY-MM-DD."
    if errors:
        raise ValidationFailed("Check the completion date and reason.", errors)

    request_date = matter.created_at.date() if matter.created_at else None
    if matter.request_id:
        record = db.get(RequestRecord, matter.request_id)
        if record and record.created_at:
            request_date = record.created_at.date()
    if new_date is not None and request_date is not None and new_date < request_date:
        raise ValidationFailed(
            "That date is before the request was made.",
            {"date": "Choose the request date or a later date."},
        )

    old_date = matter.agreed_completion_date
    change = CompletionDateChange(
        matter_id=matter.id,
        entity=matter.entity,
        old_date=old_date,
        new_date=new_date,
        reason=reason,
        changed_by_id=uuid.UUID(principal.user_id),
    )
    db.add(change)
    db.flush()
    matter.agreed_completion_date = new_date
    matter.agreed_by_id = uuid.UUID(principal.user_id)
    matter.agreed_at = datetime.now(UTC)

    audit.record(
        db,
        action="completion_date_changed",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state={"agreed_completion_date": old_date.isoformat() if old_date else None},
        after_state={
            "agreed_completion_date": new_date.isoformat() if new_date else None,
            "old_date": old_date.isoformat() if old_date else None,
            "new_date": new_date.isoformat() if new_date else None,
            "reason": reason,
        },
        detail=reason,
    )

    requester_id = matter.requester_id
    if requester_id is None and matter.request_id:
        record = db.get(RequestRecord, matter.request_id)
        requester_id = record.requester_id if record else None
    if requester_id:
        label = (
            f"Agreed completion date: {new_date.isoformat()}."
            if new_date
            else "Completion date not yet confirmed."
        )
        notifications.raise_in_app(
            db,
            recipient_id=requester_id,
            entity=matter.entity,
            kind="completion_date_changed",
            title=f"Completion date for {matter.number}",
            body=label,
            target=notifications.Target("portal_request", matter.request_id or matter.id),
            reference=matter.number,
            matter_id=matter.id,
        )
        requester = db.get(User, requester_id)
        if requester:
            try:
                notifications.notify(
                    db,
                    connector_code="mail_administrative",
                    recipients=[requester.work_email],
                    subject=f"Completion date for {matter.number}",
                    body=label,
                    record_reference=matter.number,
                    matter_id=matter.id,
                    target=notifications.Target("portal_request", matter.request_id or matter.id),
                )
            except Exception:
                pass

    out = get_matter(matter_id, db, principal).model_dump(mode="json")
    out["agreed_completion_date"] = new_date.isoformat() if new_date else None
    out["agreed_date"] = new_date.isoformat() if new_date else None
    out["completion_date_changes"] = _completion_changes(db, matter)
    return out


@router.post("/matters/{matter_id}/transitions", dependencies=[Assigned])
def transition_matter(
    matter_id: uuid.UUID, payload: TransitionRequest, db: Db, principal: CurrentUser
) -> MatterOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    current = MatterState(matter.status)
    target = MatterState(payload.to_state)
    previous = MatterState(matter.state_before_hold) if matter.state_before_hold else None
    if target is MatterState.DRAFTING:
        from app.services.party_details import require_linked_counterparty

        require_linked_counterparty(matter)

    try:
        rules = assert_transition(current, target, previous, payload.reason)
    except IllegalTransition as exc:
        raise Conflict(str(exc)) from exc

    invalidated = 0
    if rules.invalidates_approvals:
        from app.services.approvals import invalidate_for_hash

        latest_hash = matter.next_action or ""
        invalidated = len(
            invalidate_for_hash(db, matter.id, latest_hash, f"The matter moved to {target.value}.")
        )

    now = datetime.now(UTC)
    if target is MatterState.ON_HOLD:
        matter.state_before_hold = current.value
    elif current is MatterState.ON_HOLD:
        matter.state_before_hold = None

    matter.status = target.value
    if payload.next_action:
        matter.next_action = payload.next_action

    db.add(
        MatterTransition(
            matter_id=matter.id,
            from_state=current.value,
            to_state=target.value,
            reason=payload.reason,
            actor_id=uuid.UUID(principal.user_id),
            occurred_at=now,
            invalidated_approvals=invalidated,
            clock_running=not rules.pauses_clock,
        )
    )
    audit.record(
        db,
        action="matter_transition",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        matter_id=matter.id,
        principal=principal,
        reason=payload.reason or None,
        before_state={"status": current.value},
        after_state={"status": target.value, "reason": payload.reason},
    )
    return get_matter(matter_id, db, principal)


@router.post(
    "/matters/{matter_id}/decisions",
    response_model=DecisionOut,
    status_code=201,
    dependencies=[Assigned],
)
def record_decision(
    matter_id: uuid.UUID, payload: DecisionRequest, db: Db, principal: CurrentUser
) -> DecisionRecord:
    """A decision and its reason, so the memory survives the individual.

    The authority matrix in PRD section 14.3 decides who may record which
    position, and what has to be recorded alongside it.
    """
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    level = AuthorityLevel(payload.authority_level)
    rule = AUTHORITY_MATRIX[level]
    if not principal.has_role(*rule["roles"]):
        raise Forbidden(f"Accepting {level.value.replace('_', ' ')} requires {rule['label']}.")
    if rule["residual_risk"] and not payload.residual_risk_accepted:
        raise ValidationFailed(
            f"Accepting {level.value.replace('_', ' ')} requires explicit residual-risk "
            "acceptance.",
            {"residual_risk_accepted": "Record the residual-risk acceptance."},
        )
    if level is AuthorityLevel.FALLBACK_2 and not payload.commercial_rationale:
        raise ValidationFailed(
            "Fallback 2 requires a commercial rationale alongside the reason.",
            {"commercial_rationale": "State the commercial rationale."},
        )

    record = DecisionRecord(
        sequence=sequences.new_decision_sequence(db),
        matter_id=matter.id,
        entity=matter.entity,
        decision=payload.decision,
        reason=payload.reason,
        alternatives_considered=payload.alternatives_considered,
        clause_references=payload.clause_references,
        authority_level=level.value,
        residual_risk_accepted=payload.residual_risk_accepted,
        commercial_rationale=payload.commercial_rationale,
        decided_by_id=uuid.UUID(principal.user_id),
        decided_at=datetime.now(UTC),
        counterparty_id=payload.counterparty_id or matter.counterparty_id,
    )
    db.add(record)
    db.flush()

    # Written into memory here, because this is the record people come to
    # memory for. "Have we ever accepted uncapped liability, and who approved
    # it" is answerable only if the concession was indexed when it was made.
    memory.index_decision(db, record, matter=matter)

    if rule["library_review"]:
        notifications.notify(
            db,
            connector_code="mail_administrative",
            recipients=["headoflegal@dsn.example"],
            subject=f"Clause library review raised by decision {record.sequence}",
            body=(
                "A position outside every approved fallback was accepted on matter "
                f"{matter.number}. The clause library needs review."
            ),
            record_reference=matter.number,
        )

    audit.record(
        db,
        action="decision_recorded",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"authority": level.value, "decision": payload.decision},
    )
    return record


@router.get("/matters/{matter_id}/decisions", response_model=list[DecisionOut])
def list_decisions(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> list[DecisionRecord]:
    return list(
        db.execute(
            select(DecisionRecord)
            .where(DecisionRecord.matter_id == matter_id)
            .order_by(DecisionRecord.decided_at.desc())
        ).scalars()
    )


@router.post("/matters/{matter_id}/counterparty", dependencies=[Assigned])
def link_counterparty(
    matter_id: uuid.UUID, payload: CounterpartyLink, db: Db, principal: CurrentUser
) -> MatterOut:
    """Attach a counterparty to a matter that has none.

    A matter can be opened before anyone knows who the other side is, and until
    it is linked the counterparty record carries none of this matter's history.
    Replacing an existing link needs a reason, because that is a change of fact
    rather than the filling in of a blank.

    A counterparty is one permanent identity across both organisations rather
    than a per-entity record, so there is no entity to check it against. What
    is separated is the matter, not the company it is with.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    counterparty = db.get(Counterparty, payload.counterparty_id)
    if counterparty is None:
        raise NotFound("That counterparty was not found.")
    from app.services.record_class import guard_usable_on_matter

    guard_usable_on_matter(
        matter, counterparty, field="counterparty_id", name=counterparty.legal_name
    )

    previous = matter.counterparty_id
    if previous == counterparty.id:
        return get_matter(matter_id, db, principal)
    if previous is not None and not (payload.reason or "").strip():
        raise ValidationFailed(
            "Say why the counterparty is changing.",
            {"reason": "This matter is already linked, so replacing the link is a change of fact."},
        )

    snapshot = approval_invalidation.material_snapshot(db, matter)
    matter.counterparty_id = counterparty.id
    approval_invalidation.after_record_edit(db, matter, snapshot, principal, "counterparty link")
    audit.record(
        db,
        action="matter_counterparty_linked",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state={"counterparty_id": str(previous) if previous else None},
        after_state={
            "counterparty_id": str(counterparty.id),
            "reference": counterparty.reference,
            "reason": payload.reason,
        },
    )
    return get_matter(matter_id, db, principal)


@router.post("/matters/{matter_id}/reassign")
def reassign(
    matter_id: uuid.UUID, payload: ReassignRequest, db: Db, principal: CurrentUser
) -> MatterOut:
    """Reassignment records both owners, the reason and the time, and retains
    the full history on the matter (LOP-M02-US-07)."""
    principal.require_role(Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    previous_id = matter.responsible_lawyer_id
    previous = db.get(User, previous_id) if previous_id else None
    incoming = _legal_owner(db, payload.owner_id, matter.entity)

    matter.responsible_lawyer_id = incoming.id
    if previous:
        previous.workload = max(0, previous.workload - 1)
    incoming.workload += 1

    for user in filter(None, [previous, incoming]):
        notifications.notify(
            db,
            connector_code="mail_administrative",
            recipients=[user.work_email],
            subject=f"Matter {matter.number} reassigned",
            body=(
                f"{matter.number} moved from "
                f"{previous.name if previous else 'unassigned'} to {incoming.name}. "
                f"Reason: {payload.reason}"
            ),
            record_reference=matter.number,
            matter_id=matter.id,
            target=notifications.Target("matter", matter.id),
        )
        # In-app as well as out. Work landing on somebody's desk should be
        # visible when they open the platform, not only if the mail connector
        # is configured and cleared to carry it.
        notifications.raise_in_app(
            db,
            recipient_id=user.id,
            entity=matter.entity,
            kind="matter_assigned" if user is incoming else "matter_reassigned",
            title=(
                f"{matter.number} is now yours"
                if user is incoming
                else f"{matter.number} moved to {incoming.name}"
            ),
            body=payload.reason,
            target=notifications.Target("matter", matter.id),
            reference=matter.number,
            matter_id=matter.id,
        )

    audit.record(
        db,
        action="matter_reassigned",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state={"owner": str(previous_id)},
        after_state={"owner": str(incoming.id), "reason": payload.reason},
    )
    return get_matter(matter_id, db, principal)


@router.post("/matters/{matter_id}/restrict", dependencies=[Assigned])
def set_restricted(
    matter_id: uuid.UUID, payload: RestrictRequest, db: Db, principal: CurrentUser
) -> Ack:
    """A matter can be marked restricted by legal staff or above."""
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    principal.require_step_up("change the restriction on a matter")

    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    if payload.restricted:
        named = set(payload.named_users) | {uuid.UUID(principal.user_id)}
        if matter.responsible_lawyer_id:
            named.add(matter.responsible_lawyer_id)
        existing = {
            grant.user_id
            for grant in db.execute(
                select(MatterAccess).where(MatterAccess.matter_id == matter.id)
            ).scalars()
        }
        for user_id in named - existing:
            db.add(
                MatterAccess(
                    matter_id=matter.id,
                    user_id=user_id,
                    granted_by_id=uuid.UUID(principal.user_id),
                )
            )
        db.flush()
    matter.restricted = payload.restricted
    matter.classification = "restricted" if payload.restricted else "confidential"

    audit.record(
        db,
        action="matter_restriction_changed",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"restricted": payload.restricted, "reason": payload.reason},
    )
    return Ack(
        message=(
            "The matter is restricted and is now visible only to the named users."
            if payload.restricted
            else "The restriction has been lifted."
        )
    )


@router.post("/matters/{matter_id}/tier", dependencies=[Assigned])
def override_tier(
    matter_id: uuid.UUID, payload: TierOverride, db: Db, principal: CurrentUser
) -> MatterOut:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound(MATTER_NOT_FOUND)

    proposed = RiskTier(payload.tier)
    lowering = proposed.value < matter.risk_tier
    if lowering and not tiering.may_lower_tier(principal.is_head_of_legal, payload.reason):
        raise Forbidden("A tier may only be lowered by the legal lead, with a recorded reason.")

    before = matter.risk_tier
    matter.risk_tier = proposed.value
    matter.tier_overridden = True
    matter.tier_override_reason = payload.reason
    matter.tier_rationale = list(matter.tier_rationale) + [
        f"Changed from {before} to {proposed.value} by {principal.name}: {payload.reason}"
    ]

    audit.record(
        db,
        action="matter_tier_changed",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        before_state={"tier": before},
        after_state={"tier": proposed.value, "reason": payload.reason},
    )
    return get_matter(matter_id, db, principal)


@router.post("/matters/{matter_id}/links", status_code=201, dependencies=[Assigned])
def link_matter(matter_id: uuid.UUID, payload: LinkRequest, db: Db, principal: CurrentUser) -> Ack:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    target = db.get(Matter, payload.linked_matter_id)
    if matter is None or target is None:
        raise NotFound(MATTER_NOT_FOUND)

    db.add(
        MatterLink(
            matter_id=matter.id,
            linked_matter_id=target.id,
            link_type=payload.link_type,
        )
    )
    audit.record(
        db,
        action="matter_linked",
        object_type="matter",
        object_id=matter.number,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={"linked_matter": target.number, "link_type": payload.link_type},
    )
    return Ack(message=f"{matter.number} is now linked to {target.number}.")
