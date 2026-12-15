"""Requests and intake, M01."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from sqlalchemy import select, union

from app.core import audit
from app.core.deps import CurrentUser, Db, client_ip
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.portal import is_legal, shaped
from app.db import search as like
from app.db.models.contract import Approval, Contract
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.intake import Attachment, RequestType
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import CompletionDateChange, Matter, MatterChangeRequest
from app.db.models.organisation import User
from app.db.preload import by_id
from app.domain import brief, intake_form, requester_status
from app.domain.enums import ApprovalDecision, MatterState, Role
from app.schemas.intake import (
    AttachmentOut,
    AwaitingConfirmation,
    DraftBlock,
    DraftForConfirmation,
    ExecutedAgreement,
    PendingConfirmation,
    RequestCreate,
    RequestOut,
    RequestStatusOut,
    RequestTypeOut,
    TimelineEntry,
)
from app.schemas.portal import PortalLegacyRequest, PortalRequest
from app.schemas.requested_changes import RequestedChangeOut
from app.services import (
    executed_agreements,
    notifications,
    request_edits,
    requested_changes,
    sequences,
    storage,
)
from app.services.hashing import file_hash

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

REQUEST_NOT_FOUND = "That request was not found."

router = APIRouter(prefix="/requests", tags=["requests"])

NOTE_STATES = {
    MatterState.RETURNED_FOR_INFORMATION.value,
    MatterState.CLOSED_WITHOUT_MATTER.value,
}


@router.get("/brief-sections")
def brief_sections(principal: CurrentUser) -> list[dict]:
    """The Contract Brief's groups, served rather than duplicated in the form.

    A list written twice disagrees with itself the first time either copy is
    edited, which is the same reason the DPIA form and the agreement types are
    served rather than restated.
    """
    return [dict(section) for section in brief.SECTIONS]


@router.get("/form")
def intake_definition(principal: CurrentUser) -> dict:
    """The guided intake: its sections, questions, options and conditions.

    The form renders from this and the server validates against it, so the two
    cannot drift.
    """
    return intake_form.definition()


def _known_counterparty_ids(entity: str):
    return union(
        select(Contract.counterparty_id).where(
            Contract.entity == entity, Contract.counterparty_id.is_not(None)
        ),
        select(Matter.counterparty_id).where(
            Matter.entity == entity, Matter.counterparty_id.is_not(None)
        ),
    )


@router.get("/counterparty-names")
def counterparty_names(
    db: Db,
    principal: CurrentUser,
    entity: str,
    search: Annotated[str, Query(max_length=100)] = "",
) -> list[dict]:
    """Names of counterparties the organisation has worked with, for a requester
    to pick from. Names only: addresses, risk and contract data stay with Legal."""
    if not principal.in_entity(entity):
        raise NotFound("That entity is not available to you.")
    stmt = select(Counterparty.id, Counterparty.legal_name).where(
        Counterparty.merged_into_id.is_(None),
        Counterparty.id.in_(_known_counterparty_ids(entity)),
    )
    if search.strip():
        pattern = like.contains(search.strip())
        stmt = stmt.where(Counterparty.legal_name.ilike(pattern, escape=like.ESCAPE))
    rows = db.execute(stmt.order_by(Counterparty.legal_name).limit(50)).all()
    return [{"id": str(row.id), "legal_name": row.legal_name} for row in rows]


@router.get("/agreement-names", response_model=list[ExecutedAgreement])
def agreement_names(
    db: Db,
    principal: CurrentUser,
    entity: str,
    search: Annotated[str, Query(max_length=100)] = "",
) -> list[dict]:
    """The organisation's signed agreements, by name, reference and date only."""
    if not principal.in_entity(entity):
        raise NotFound("That entity is not available to you.")
    return executed_agreements.search(db, entity, search)


@router.get("/types", response_model=list[RequestTypeOut])
def list_request_types(
    db: Db,
    principal: CurrentUser,
    retired: Annotated[str | None, Query(max_length=64)] = None,
) -> list[RequestType]:
    """Request types in business language, so a requester need not know legal
    categories (LOP-M01-US-01). ``retired`` adds one retired type by code, so a
    request raised on it before the guided intake can still be answered."""
    shown = RequestType.active.is_(True)
    if retired:
        shown = shown | (RequestType.code == retired)
    return list(
        db.execute(
            select(RequestType)
            .where(shown)
            .order_by(RequestType.sort_order, RequestType.business_label)
        ).scalars()
    )


def validate_mandatory(request_type: RequestType, payload: RequestCreate) -> dict[str, str]:
    """Submission is blocked while any mandatory field is empty, and the errors
    are field level rather than a generic failure (LOP-M01-US-03)."""
    errors: dict[str, str] = {}
    supplied = {
        "subject": payload.subject,
        "purpose": payload.purpose,
        "counterparty": payload.proposed_counterparty,
        "required_date": payload.required_date,
        "value_amount": payload.value_amount,
        **payload.answers,
    }
    labels = {f["name"]: f.get("label", f["name"]) for f in (request_type.fields or [])}

    for name in request_type.mandatory_fields or []:
        value = supplied.get(name)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors[name] = f"{labels.get(name, name)} is required for this request type."

    numbers = {f["name"] for f in (request_type.fields or []) if f.get("type") == "number"}
    checks = [(name, supplied.get(name)) for name in numbers]
    checks.append(("value_amount", payload.value_amount))
    for name, value in checks:
        if name in errors:
            continue
        problem = number_problem(value)
        if problem:
            errors[name] = f"{labels.get(name, 'Value')} {problem}"
    return errors


#: Amounts are NUMERIC(18, 2) but arrive as floats, and Postgres converts a
#: float to numeric at fifteen significant digits. Thirteen whole digits and two
#: decimals is the most that survives that exactly.
AMOUNT_LIMIT = Decimal("1e13")


def number_problem(value: object) -> str | None:
    """Why a number answer cannot be accepted, or None when it can.

    The form sends digits only, but the API is the check that counts: a negative
    fee was being stored, and a large one overflowed the column and came back as
    a server error.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        return "must be a number."
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        return "must be a number."
    if not amount.is_finite():
        return "must be a number."
    if amount < 0:
        return "cannot be negative."
    if amount >= AMOUNT_LIMIT:
        return "is too large. Use at most thirteen digits before the decimal point."
    if amount.as_tuple().exponent < -2:
        return "can have at most two decimal places."
    return None


MAX_INTAKE_FILES = 20

Uploads = Annotated[list[UploadFile] | None, File()]


def _read_answers(raw: str) -> dict:
    try:
        answers = json.loads(raw)
    except ValueError:
        answers = None
    if not isinstance(answers, dict):
        raise ValidationFailed(
            "The answers could not be read.", {"answers": "Send the answers as a JSON object."}
        )
    return answers


def _check_files(uploads: dict[str, list[UploadFile]]) -> tuple[dict, dict[str, str]]:
    """Every file checked before any is stored, with each problem named."""
    accepted: dict[str, list[tuple[str, str, bytes]]] = {}
    errors: dict[str, str] = {}
    if sum(len(files) for files in uploads.values()) > MAX_INTAKE_FILES:
        errors["supporting_documents"] = f"Attach at most {MAX_INTAKE_FILES} files in total."
        return accepted, errors
    for name, files in uploads.items():
        problems = []
        for upload in files:
            data = upload.file.read()
            filename = upload.filename or ""
            content_type = upload.content_type or "application/octet-stream"
            try:
                storage.validate_upload(filename, content_type, data)
            except ValidationFailed as exc:
                problems.append(f"{filename or 'A file'}: {' '.join(exc.field_errors.values())}")
                continue
            accepted.setdefault(name, []).append((filename, content_type, data))
        if problems:
            errors[name] = " ".join(problems)
    return accepted, errors


def _scan_files(accepted: dict, principal, entity: str, reference: str) -> None:
    refused: dict[str, list[str]] = {}
    for name, files in accepted.items():
        for filename, _, data in files:
            clean, detail = storage.scan_upload(data)
            if clean:
                continue
            audit.record_refusal(
                action="upload_quarantined",
                object_type="request",
                object_id=reference,
                actor_id=principal.user_id,
                actor_label=principal.name,
                entity=entity,
                detail=detail,
            )
            refused.setdefault(name, []).append(filename)
    if refused:
        raise ValidationFailed(
            "A file was refused by the scan and nothing was stored.",
            {name: f"Refused: {', '.join(files)}." for name, files in refused.items()},
        )


def _store_files(db, record: RequestRecord, accepted: dict, principal) -> None:
    for name, files in accepted.items():
        for filename, content_type, data in files:
            key = storage.upload_key(record.entity, f"requests/{record.reference}", filename)
            storage.store.put(key, data, content_type)
            db.add(
                Attachment(
                    request_id=record.id,
                    filename=storage.sanitize_filename(filename, "attachment"),
                    content_type=content_type,
                    size_bytes=len(data),
                    storage_key=key,
                    content_hash=file_hash(data),
                    scan_status="clean",
                    purpose=name,
                    uploaded_by_id=uuid.UUID(principal.user_id),
                )
            )
    db.flush()


def _picked_counterparty(db, entity: str, value: str | None) -> tuple[str | None, str | None]:
    """The picked register name, or the problem with the pick. Only a counterparty
    the requester's own organisation has worked with can be picked."""
    if not value or value == intake_form.NOT_LISTED["value"]:
        return None, None
    try:
        chosen = uuid.UUID(value)
    except ValueError:
        return None, "Choose a counterparty from the list."
    known = db.execute(
        select(Counterparty.legal_name, Counterparty.record_class).where(
            Counterparty.id == chosen,
            Counterparty.merged_into_id.is_(None),
            Counterparty.id.in_(_known_counterparty_ids(entity)),
        )
    ).first()
    if known is None:
        return None, "Choose a counterparty from the list."
    if known.record_class != "live":
        from app.domain.enums import RECORD_CLASS_LABELS

        label = RECORD_CLASS_LABELS.get(known.record_class, known.record_class)
        return None, (
            f"{known.legal_name} is marked {label} and cannot be used on a live matter."
        )
    return known.legal_name, None


def _validated_intake(
    db, principal, request_type: RequestType, entity: str, raw: str, uploads: dict, held: dict
) -> tuple[dict, dict]:
    """The clean answers and the files to store, or every problem at once."""
    answers = _read_answers(raw)
    accepted, errors = _check_files(uploads)
    counts = {name: held.get(name, 0) + len(files) for name, files in uploads.items()}
    counts.update({name: n for name, n in held.items() if name not in counts})
    clean, answer_errors = intake_form.validate(request_type.code, answers, counts, date.today())
    errors = {**answer_errors, **errors}
    picked, problem = _picked_counterparty(db, entity, clean.get("existing_counterparty"))
    if problem:
        errors["existing_counterparty"] = problem
    if picked:
        clean["counterparty_legal_name"] = picked
    chosen = clean.get("existing_contract")
    if (
        chosen
        and chosen != intake_form.CANNOT_FIND_AGREEMENT["value"]
        and executed_agreements.find(db, entity, chosen) is None
    ):
        errors["existing_contract"] = "Choose an agreement from the list."
    if errors:
        raise ValidationFailed(
            "This request cannot be submitted until the highlighted answers are fixed.", errors
        )
    return clean, accepted


def _apply_answers(record: RequestRecord, request_type: RequestType, clean: dict) -> None:
    def yes(name: str) -> bool:
        return clean.get(name) == intake_form.YES

    def as_date(name: str) -> date | None:
        return date.fromisoformat(clean[name]) if clean.get(name) else None

    chosen = clean.get("existing_counterparty")
    value = clean.get("contract_value")
    record.subject = clean["project_name"]
    record.purpose = clean["agreement_purpose"]
    record.proposed_counterparty = clean["counterparty_legal_name"]
    record.counterparty_id = (
        uuid.UUID(chosen) if chosen and chosen != intake_form.NOT_LISTED["value"] else None
    )
    record.required_date = as_date("legal_completion_date")
    record.value_amount = (
        Decimal(value) if value and value != intake_form.NOT_YET_KNOWN["value"] else None
    )
    record.value_currency = clean.get("contract_currency") or "NGN"
    record.personal_data = yes("personal_data_access")
    record.special_category_data = bool(
        set(clean.get("data_types") or []) & intake_form.SPECIAL_CATEGORY_DATA
    )
    record.third_party_confidential = yes("confidential_info")
    record.leaves_nigeria = yes("outside_nigeria")
    record.privacy_reasons = intake_form.privacy_reasons(clean, request_type.code)
    record.privacy_flag = bool(record.privacy_reasons) or any(
        [
            record.personal_data,
            record.special_category_data,
            record.third_party_confidential,
            record.leaves_nigeria,
        ]
    )
    record.requester_department = clean["department"]
    record.urgent = yes("urgent")
    record.urgency_reason = clean.get("urgency_reason")
    record.counterparty_deadline = as_date("counterparty_deadline")
    contract = clean.get("existing_contract")
    record.existing_contract_id = (
        uuid.UUID(contract)
        if contract and contract != intake_form.CANNOT_FIND_AGREEMENT["value"]
        else None
    )
    record.answers = clean
    record.proposed_route = intake_form.propose_route(
        request_type.code, request_type.agreement_type, clean, record.entity
    )


def _raise_urgent(db, record: RequestRecord, principal) -> None:
    notifications.raise_for_role(
        db,
        role=Role.COUNSEL.value,
        entity=record.entity,
        kind="urgent_request",
        title=f"Urgent request {record.reference}",
        body=f"{principal.name} marked {record.subject} as urgent: {record.urgency_reason}",
        target=notifications.Target("request", record.id),
        reference=record.reference,
    )


def _raise_privacy(db, record: RequestRecord) -> None:
    notifications.raise_for_role(
        db,
        role=Role.COUNSEL.value,
        entity=record.entity,
        kind="privacy_flag",
        title=f"Privacy flag raised on {record.reference}",
        body=(
            f"Request {record.reference} declares personal data, special-category "
            "data, third-party confidential information, or a transfer out of "
            "Nigeria. A privacy review is required."
        ),
        target=notifications.Target("request", record.id, section="privacy"),
        reference=record.reference,
    )


def _raise_changed(db, record: RequestRecord, principal, *, answered: bool) -> None:
    """One open notification per request, however many times it is edited."""
    notifications.resolve(db, kinds=["request_resubmitted"], target_id=record.id)
    notifications.raise_for_role(
        db,
        role=Role.COUNSEL.value,
        entity=record.entity,
        kind="request_resubmitted",
        title=f"{record.reference} {'resubmitted' if answered else 'edited'}",
        body=(
            f"{principal.name} answered the request for information on {record.subject}."
            if answered
            else f"{principal.name} changed their answers on {record.subject}."
        ),
        target=notifications.Target("request", record.id),
        reference=record.reference,
    )


def _own_editable(
    db, request_id: uuid.UUID, principal, revision: int, answering_return: bool
) -> RequestRecord:
    """The caller's own request, locked, if they may still change this version."""
    record = request_edits.lock(db, request_id)
    if record is None or str(record.requester_id) != principal.user_id:
        raise NotFound(REQUEST_NOT_FOUND)
    if record.status not in request_edits.OPEN_STATES:
        outcome = (
            "closed" if record.status == MatterState.CLOSED_WITHOUT_MATTER.value else "accepted"
        )
        raise Conflict(
            f"Legal has {outcome} {record.reference}, so it can no longer be edited and "
            "your changes were not saved. Contact the Legal team about the change."
        )
    if not request_edits.may_edit(record):
        raise Conflict(
            "This request was raised through the earlier form and can be edited only when "
            "Legal returns it to you for information."
        )
    if record.revision != revision:
        raise request_edits.RequestChanged(
            f"{record.reference} was changed after you opened this form. Reload the page "
            "to start from the latest version."
        )
    if request_edits.is_returned(record) and not answering_return:
        raise request_edits.RequestChanged(
            f"Legal has returned {record.reference} with a note for you. Reload the page "
            "to read it before you send your changes."
        )
    return record


def _files_to_replace(record: RequestRecord, raw: str) -> list[Attachment]:
    problem = ValidationFailed(
        "The list of files to replace could not be read.",
        {"supporting_documents": "Choose files that are attached to this request."},
    )
    try:
        asked = json.loads(raw)
    except ValueError as exc:
        raise problem from exc
    if not isinstance(asked, list) or not all(isinstance(item, str) for item in asked):
        raise problem
    held = {str(item.id): item for item in request_edits.current_files(record)}
    if not set(asked) <= set(held):
        raise problem
    return [held[item] for item in dict.fromkeys(asked)]


def _raised_from_record(
    db, principal, raised_from: uuid.UUID | None, request_type: RequestType, entity: str
) -> RequestRecord | None:
    """The closed request a new one is raised from, checked before any file is touched."""
    if raised_from is None:
        return None
    prior = db.get(RequestRecord, raised_from)
    if prior is None or str(prior.requester_id) != principal.user_id:
        raise NotFound(REQUEST_NOT_FOUND)
    if prior.original_answers is None or prior.status != MatterState.CLOSED_WITHOUT_MATTER.value:
        raise Conflict("Only a closed request can be raised again.")
    errors: dict[str, str] = {}
    if prior.request_type_id != request_type.id:
        errors["request_type_code"] = (
            "Raise it again as the same request type as the closed request."
        )
    if prior.entity != entity:
        errors["entity"] = "Raise it again for the same organisation as the closed request."
    if errors:
        raise ValidationFailed("This request cannot be raised again from that request.", errors)
    return prior


@router.post("/intake", response_model=RequestOut, status_code=201)
def submit_intake(
    db: Db,
    principal: CurrentUser,
    http_request: Request,
    request_type_code: Annotated[str, Form(max_length=64)],
    entity: Annotated[str, Form(max_length=3)],
    answers: Annotated[str, Form(max_length=200_000)],
    raised_from: Annotated[uuid.UUID | None, Form()] = None,
    counterparty_draft: Uploads = None,
    supporting_documents: Uploads = None,
) -> RequestRecord:
    """The guided intake, answers and documents together in one call.

    Everything is checked before anything is stored, so a request is never
    left half made, and a request number exists only for a request that was
    accepted.
    """
    request_type = db.execute(
        select(RequestType).where(
            RequestType.code == request_type_code, RequestType.active.is_(True)
        )
    ).scalar_one_or_none()
    if request_type is None or request_type.code not in intake_form.TYPE_CODES:
        raise NotFound("That request type is not available.")
    prior = _raised_from_record(db, principal, raised_from, request_type, entity)
    if not principal.in_entity(entity):
        raise NotFound("That entity is not available to you.")

    uploads = {
        "counterparty_draft": counterparty_draft or [],
        "supporting_documents": supporting_documents or [],
    }
    clean, accepted = _validated_intake(db, principal, request_type, entity, answers, uploads, {})
    _scan_files(accepted, principal, entity, "new request")

    record = RequestRecord(
        reference=sequences.new_request_reference(db),
        entity=entity,
        request_type_id=request_type.id,
        requester_id=uuid.UUID(principal.user_id),
        status=MatterState.SUBMITTED.value,
        acknowledged_at=datetime.now(UTC),
        raised_from_id=prior.id if prior else None,
    )
    _apply_answers(record, request_type, clean)
    record.original_answers = clean
    db.add(record)
    db.flush()
    _store_files(db, record, accepted, principal)
    privacy_flag = record.privacy_flag

    if record.urgent:
        _raise_urgent(db, record, principal)

    notifications.notify(
        db,
        connector_code="mail_administrative",
        recipients=[principal.email],
        subject=f"We have your request, {record.reference}",
        body=(
            f"Thank you. Your request {record.reference} has been received.\n\n"
            f"What happens next: Legal will assess it and either accept it as a matter, "
            "answer it and close it, or come back to you for more information.\n\n"
            "This message is administrative. It contains no legal position or advice."
        ),
        record_reference=record.reference,
        target=notifications.Target("portal_request", record.id),
    )

    if privacy_flag:
        _raise_privacy(db, record)

    audit.record(
        db,
        action="request_submitted",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={
            "status": record.status,
            "privacy_flag": privacy_flag,
            **({"raised_from": prior.reference} if prior else {}),
        },
        ip_address=client_ip(http_request),
        session_id=principal.session_id,
    )
    return for_caller(db, record, principal)


@router.put("/{request_id}", response_model=RequestOut)
def resubmit_request(
    request_id: uuid.UUID,
    payload: RequestCreate,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
) -> RequestRecord:
    """The requester answers what Legal asked for and sends the request back.

    Only the requester, and only while the request is waiting on them. Once
    Legal holds it again, or has accepted or closed it, the brief is part of
    the record and changes go through the matter.
    """
    record = _own_editable(db, request_id, principal, payload.revision, True)
    if record.original_answers is not None:
        raise ValidationFailed(
            "This request was raised through the guided intake.",
            {"status": "Update it through the guided intake form."},
        )
    request_type = db.get(RequestType, record.request_type_id)
    if request_type is None or payload.request_type_code != request_type.code:
        raise ValidationFailed(
            "The request type cannot be changed.",
            {"request_type_code": "Raise a new request for a different type."},
        )
    if payload.entity != record.entity:
        raise ValidationFailed(
            "The organisation cannot be changed after submission.",
            {"entity": "Raise a new request for the other organisation."},
        )

    errors = validate_mandatory(request_type, payload)
    if errors:
        raise ValidationFailed(
            "This request cannot be resubmitted while required information is missing.",
            errors,
        )

    if payload.counterparty_id is not None:
        from app.services.record_class import guard_usable_on_matter

        counterparty = db.get(Counterparty, payload.counterparty_id)
        if counterparty is None:
            raise ValidationFailed(
                "Check the counterparty before resubmitting.",
                {"counterparty_id": "Choose a counterparty from the list."},
            )
        guard_usable_on_matter(
            record, counterparty, field="counterparty_id", name=counterparty.legal_name
        )

    before = {"subject": record.subject, "answers": record.answers}
    request_edits.archive(db, record)
    record.subject = payload.subject
    record.purpose = payload.purpose
    record.proposed_counterparty = payload.proposed_counterparty
    record.counterparty_id = payload.counterparty_id
    record.required_date = payload.required_date
    record.value_amount = payload.value_amount
    record.value_currency = payload.value_currency
    record.personal_data = payload.personal_data
    record.special_category_data = payload.special_category_data
    record.third_party_confidential = payload.third_party_confidential
    record.leaves_nigeria = payload.leaves_nigeria
    record.privacy_flag = any(
        [
            payload.personal_data,
            payload.special_category_data,
            payload.third_party_confidential,
            payload.leaves_nigeria,
        ]
    )
    record.privacy_reasons = [
        label
        for flagged, label in (
            (payload.personal_data, "Personal information involved"),
            (payload.special_category_data, "Sensitive personal information"),
            (payload.third_party_confidential, "Confidential information shared"),
            (payload.leaves_nigeria, "Leaves Nigeria"),
        )
        if flagged
    ]
    record.answers = payload.answers
    record.status = MatterState.IN_TRIAGE.value

    _raise_changed(db, record, principal, answered=True)
    audit.record(
        db,
        action="request_resubmitted",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        before_state=before,
        after_state={
            "status": record.status,
            "subject": record.subject,
            "answers": record.answers,
            "privacy_flag": record.privacy_flag,
        },
        ip_address=client_ip(http_request),
        session_id=principal.session_id,
    )
    db.flush()
    return for_caller(db, record, principal)


@router.put("/{request_id}/intake", response_model=RequestOut)
def edit_intake(
    request_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    http_request: Request,
    answers: Annotated[str, Form(max_length=200_000)],
    revision: Annotated[int, Form(ge=1)] = 1,
    answering_return: Annotated[bool, Form()] = False,
    replaced_files: Annotated[str, Form(max_length=10_000)] = "[]",
    counterparty_draft: Uploads = None,
    supporting_documents: Uploads = None,
):
    """The requester changes a guided request that Legal has not accepted.

    ``revision`` is the version the form was loaded from; a caller who names
    none is taken to hold the first. A returned request goes back to triage,
    and any other keeps its place. The answers as first submitted stay in
    ``original_answers`` and every later version is archived.
    """
    record = _own_editable(db, request_id, principal, revision, answering_return)
    if record.original_answers is None:
        raise ValidationFailed(
            "This request predates the guided intake.",
            {"status": "Update it through the earlier form."},
        )
    request_type = db.get(RequestType, record.request_type_id)
    answered = request_edits.is_returned(record)

    replacing = _files_to_replace(record, replaced_files)
    uploads = {
        "counterparty_draft": counterparty_draft or [],
        "supporting_documents": supporting_documents or [],
    }
    staying = [item for item in request_edits.current_files(record) if item not in replacing]
    if len(staying) + sum(len(files) for files in uploads.values()) > MAX_INTAKE_FILES:
        raise ValidationFailed(
            "This request has too many files.",
            {"supporting_documents": f"Attach at most {MAX_INTAKE_FILES} files in total."},
        )
    held: dict[str, int] = {}
    for attachment in staying:
        if attachment.purpose:
            held[attachment.purpose] = held.get(attachment.purpose, 0) + 1
    clean, accepted = _validated_intake(
        db, principal, request_type, record.entity, answers, uploads, held
    )
    if not answered and clean == record.answers and not accepted and not replacing:
        raise ValidationFailed("Nothing has changed, so nothing was sent to Legal.")
    _scan_files(accepted, principal, record.entity, record.reference)

    before = {
        "subject": record.subject,
        "answers": record.answers,
        "revision": record.revision,
    }
    was_urgent, was_flagged = record.urgent, record.privacy_flag
    kept, conflicts = request_edits.corrections(record, clean)
    request_edits.archive(db, record)
    _apply_answers(record, request_type, clean)
    request_edits.restore(record, kept, conflicts)
    for attachment in replacing:
        attachment.replaced_at = datetime.now(UTC)
    if answered:
        record.status = MatterState.IN_TRIAGE.value
    _store_files(db, record, accepted, principal)
    db.expire(record, ["attachments"])

    _raise_changed(db, record, principal, answered=answered)
    if record.urgent and not was_urgent:
        _raise_urgent(db, record, principal)
    if record.privacy_flag and not was_flagged:
        _raise_privacy(db, record)
    audit.record(
        db,
        action="request_resubmitted" if answered else "request_edited",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        before_state=before,
        after_state={
            "status": record.status,
            "subject": record.subject,
            "answers": record.answers,
            "privacy_flag": record.privacy_flag,
            "revision": record.revision,
            "files_replaced": [item.filename for item in replacing],
            "edit_conflicts": conflicts,
        },
        ip_address=client_ip(http_request),
        session_id=principal.session_id,
    )
    db.flush()
    return for_caller(db, record, principal)


@router.post("/{request_id}/attachments", response_model=AttachmentOut, status_code=201)
def add_attachment(
    request_id: uuid.UUID,
    db: Db,
    principal: CurrentUser,
    file: Annotated[UploadFile, File()],
) -> Attachment:
    # The same rule as reading the request: its requester or legal staff.
    record = get_request(request_id, db, principal)
    request_edits.lock(db, request_id)

    data = file.file.read()
    content_type = file.content_type or "application/octet-stream"
    storage.validate_upload(file.filename or "", content_type, data)

    clean, scan_detail = storage.scan_upload(data)
    if not clean:
        # On its own connection: the refusal below rolls this transaction
        # back, and a quarantined upload that leaves no trace is the one
        # upload anybody would want a record of.
        audit.record_refusal(
            action="upload_quarantined",
            object_type="request",
            object_id=record.reference,
            actor_id=principal.user_id,
            actor_label=principal.name,
            entity=record.entity,
            detail=scan_detail,
        )
        raise ValidationFailed(
            "This file was refused and has been quarantined.", {"file": scan_detail}
        )

    if str(record.requester_id) == principal.user_id:
        if record.status == MatterState.IN_TRIAGE.value:
            request_edits.archive(db, record)
            _raise_changed(db, record, principal, answered=False)
        elif request_edits.is_returned(record):
            request_edits.archive(db, record)

    key = storage.upload_key(record.entity, f"requests/{record.reference}", file.filename)
    storage.store.put(key, data, content_type)

    attachment = Attachment(
        request_id=record.id,
        filename=file.filename or "attachment",
        content_type=content_type,
        size_bytes=len(data),
        storage_key=key,
        content_hash=file_hash(data),
        scan_status="clean",
        uploaded_by_id=uuid.UUID(principal.user_id),
    )
    db.add(attachment)
    db.flush()

    audit.record(
        db,
        action="attachment_added",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"filename": attachment.filename, "bytes": attachment.size_bytes},
    )
    return attachment


@router.get("/{request_id}/attachments/{attachment_id}")
def get_attachment(
    request_id: uuid.UUID, attachment_id: uuid.UUID, db: Db, principal: CurrentUser
) -> Response:
    """The stored file itself, for reading rather than saving.

    The request is loaded first so the caller's visibility of it is what
    decides access. An attachment carries no entity of its own, and reading it
    by its own identifier alone would step around the separation the request
    is subject to.
    """
    record = get_request(request_id, db, principal)

    attachment = db.get(Attachment, attachment_id)
    if attachment is None or attachment.request_id != record.id:
        raise NotFound("That attachment is not on this request.")

    try:
        data = storage.store.get(attachment.storage_key)
    except FileNotFoundError as exc:
        raise NotFound(
            "The record is here but the file is not in the object store. "
            "Report this: an attachment should never outlive its bytes."
        ) from exc

    audit.record(
        db,
        action="attachment_read",
        object_type="request",
        object_id=record.reference,
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"filename": attachment.filename},
    )
    return Response(
        content=data,
        media_type=attachment.content_type,
        headers={
            # inline, because the point is to read it without leaving the
            # matter. A type the browser cannot render still downloads.
            "Content-Disposition": f'inline; filename="{attachment.filename}"',
            "X-Content-Hash": attachment.content_hash,
        },
    )


@router.get("/mine")
def my_requests(db: Db, principal: CurrentUser) -> list[RequestStatusOut]:
    """A requester sees their own requests and nothing else (LOP-M01-US-06)."""
    records = list(
        db.execute(
            select(RequestRecord)
            .where(RequestRecord.requester_id == uuid.UUID(principal.user_id))
            .order_by(RequestRecord.created_at.desc())
        ).scalars()
    )
    return _statuses_for(db, records)


def get_request(request_id: uuid.UUID, db: Db, principal: CurrentUser) -> RequestRecord:
    record = db.get(RequestRecord, request_id)
    if record is None:
        raise NotFound(REQUEST_NOT_FOUND)
    owns_it = str(record.requester_id) == principal.user_id
    if not owns_it and not principal.has_role(Role.COUNSEL, Role.HEAD_OF_LEGAL):
        raise NotFound(REQUEST_NOT_FOUND)
    return record


@router.get("/{request_id}", response_model=RequestOut)
def read_request(request_id: uuid.UUID, db: Db, principal: CurrentUser):
    """Legal reads the full record. The requester reads what they wrote."""
    return for_caller(db, get_request(request_id, db, principal), principal)


def for_caller(db, record: RequestRecord, principal):
    """The request in the shape this caller may see."""
    out = RequestOut.model_validate(record)
    out.returned = request_edits.is_returned(record)
    out.editable = str(record.requester_id) == principal.user_id and request_edits.may_edit(record)
    if is_legal(principal):
        return out
    view = requester_status.resolve(record.status, _matter_status(db, record))
    data = out.model_dump()
    data["status"] = view.status
    data["attachments"] = [item for item in data["attachments"] if item["replaced_at"] is None]
    return shaped(PortalRequest if data["guided"] else PortalLegacyRequest, data)


def _matter_status(db, record: RequestRecord) -> str | None:
    matter = _matters_for(db, [record]).get(record.id)
    return matter.status if matter else None


@router.get("/{request_id}/status")
def request_status(request_id: uuid.UUID, db: Db, principal: CurrentUser) -> RequestStatusOut:
    record = get_request(request_id, db, principal)
    return _status_for(db, record)


def _draft_waiting_on(db, principal, record: RequestRecord) -> AwaitingConfirmation:
    """The draft this caller is being asked to confirm, or nothing.

    Two conditions, and both are needed. There has to be a step open on the
    requester, and the caller has to be that requester. `get_request` lets
    Legal read any request, which is right for a status screen and wrong here:
    this endpoint says a draft is waiting on you, and it should be reachable
    only by the person it is waiting on. Legal reads the same document from the
    matter, where it belongs to them.
    """
    matter = _matters_for(db, [record]).get(record.id)
    waiting = _pending_for(db, [record], {record.id: matter} if matter else {}).get(record.id)
    if waiting is None or str(record.requester_id) != principal.user_id:
        raise NotFound("There is no draft waiting on you for this request.")
    return waiting


def _matters_for(db, records: list[RequestRecord]) -> dict:
    """The matter each request became, keyed by request id.

    Should two matters ever carry one request, the first opened is the one the
    requester is shown, on the status list and on the draft alike.
    """
    matters: dict = {}
    if not records:
        return matters
    for matter in db.execute(
        select(Matter)
        .where(Matter.request_id.in_([record.id for record in records]))
        .order_by(Matter.created_at, Matter.id)
    ).scalars():
        matters.setdefault(matter.request_id, matter)
    return matters


def _pending_for(db, records: list[RequestRecord], matters: dict) -> dict:
    """The approval step waiting on each requester, keyed by request id.

    Scoped by the approver on the row rather than by role, so a requester sees
    the step that is theirs and nothing else about the chain. What the Head of
    Legal is deciding is not their business, and the fact that a step exists
    above theirs is not something the portal needs to say.
    """
    requester_of = {
        matters[record.id].id: record for record in records if record.id in matters
    }
    if not requester_of:
        return {}

    first: dict = {}
    for approval in db.execute(
        select(Approval)
        .where(
            Approval.matter_id.in_(list(requester_of)),
            Approval.approver_id.in_({record.requester_id for record in requester_of.values()}),
            Approval.decision == ApprovalDecision.PENDING.value,
            Approval.invalidated_by_event.is_(None),
        )
        .order_by(Approval.matter_id, Approval.step_index)
    ).scalars():
        if approval.approver_id == requester_of[approval.matter_id].requester_id:
            first.setdefault(approval.matter_id, approval)

    documents = by_id(db, Document, {approval.document_id for approval in first.values()})
    pending: dict = {}
    for matter_id, approval in first.items():
        document = documents.get(approval.document_id)
        if document is None:
            continue
        pending[requester_of[matter_id].id] = AwaitingConfirmation(
            approval_id=approval.id,
            document_id=document.id,
            document_name=document.name,
            step_name=approval.step_name,
            due_at=approval.due_at,
            changes_requested=approval.comments,
        )
    return pending


@router.get("/{request_id}/draft")
def draft_for_confirmation(
    request_id: uuid.UUID, db: Db, principal: CurrentUser
) -> DraftForConfirmation:
    """The draft, for the person who asked for the work.

    Reachable only while a step on it is assigned to them and undecided. Once
    they have confirmed, the draft is Legal's again: a requester holding an
    open window onto every document on their matter is a wider grant than the
    one act they were asked to perform.
    """
    record = get_request(request_id, db, principal)
    waiting = _draft_waiting_on(db, principal, record)

    document = db.get(Document, waiting.document_id)
    audit.record(
        db,
        action="draft_read_by_requester",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"request": record.reference, "hash": document.content_hash},
    )

    return DraftForConfirmation(
        reference=record.reference,
        subject=record.subject,
        document_name=document.name,
        generated_at=document.generated_at,
        blocks=[
            DraftBlock(
                number=str(block.get("number", "")),
                heading=block.get("heading", ""),
                text=block.get("text", ""),
            )
            for block in document.blocks or []
        ],
        approval_id=waiting.approval_id,
        step_name=waiting.step_name,
        changes_requested=waiting.changes_requested,
    )


def _held_file(document) -> bytes | None:
    if not document.storage_key:
        return None
    from app.services import storage

    try:
        return storage.store.get(document.storage_key)
    except storage.DocumentMissing:
        return None


@router.get("/{request_id}/draft/file")
def draft_file(request_id: uuid.UUID, db: Db, principal: CurrentUser) -> Response:
    """The draft as the file, so the requester reads it as the document it is.

    Served from the generated Word file where one is held, which is the same
    file the workspace download serves, and rendered from the stored blocks
    for a document generated before Word files were kept. Reachable only while
    a step on it is theirs and undecided, and
    served inline rather than as an attachment, because they are reading it in
    the platform and not taking a copy of a confidential agreement away.
    """
    record = get_request(request_id, db, principal)
    waiting = _draft_waiting_on(db, principal, record)

    document = db.get(Document, waiting.document_id)

    from app.services.generation import GeneratedBlock, GenerationResult, render_docx

    data = _held_file(document)
    data = data or render_docx(
        GenerationResult(
            blocks=[
                GeneratedBlock(
                    key=block.get("key", ""),
                    number=str(block.get("number", "")),
                    heading=block.get("heading", ""),
                    text=block.get("text", ""),
                    provenance=block.get("provenance", "template_text"),
                    source_reference=block.get("source_reference"),
                )
                for block in document.blocks or []
            ],
            values=document.input_values,
            checks=[],
            content_hash=document.content_hash,
            template_reference=document.template_version_ref or "",
            clause_references=document.clause_versions,
        ),
        document.name,
    )

    audit.record(
        db,
        action="draft_read_by_requester",
        object_type="document",
        object_id=str(document.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"request": record.reference, "hash": document.content_hash, "as": "docx"},
    )

    return Response(
        content=data,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'inline; filename="{document.name}.docx"',
        },
    )


def _statuses_for(db, records: list[RequestRecord]) -> list[RequestStatusOut]:
    if not records:
        return []
    matters = _matters_for(db, records)
    matter_ids = [matter.id for matter in matters.values()]
    request_types = by_id(db, RequestType, {record.request_type_id for record in records})
    owners = by_id(db, User, {matter.responsible_lawyer_id for matter in matters.values()})
    pending = _pending_for(db, records, matters)

    changes: dict = {matter_id: [] for matter_id in matter_ids}
    if matter_ids:
        for change in db.execute(
            select(CompletionDateChange)
            .where(CompletionDateChange.matter_id.in_(matter_ids))
            .order_by(CompletionDateChange.matter_id, CompletionDateChange.created_at)
        ).scalars():
            changes[change.matter_id].append(change)

    asked: dict = {}
    for change in db.execute(
        select(MatterChangeRequest)
        .where(MatterChangeRequest.request_id.in_([record.id for record in records]))
        .order_by(MatterChangeRequest.created_at.desc())
    ).scalars():
        asked.setdefault(change.request_id, []).append(change)

    sent = requested_changes.out_for_signature(db, matter_ids)

    statuses = []
    for record in records:
        matter = matters.get(record.id)
        owner = owners.get(matter.responsible_lawyer_id) if matter else None
        statuses.append(
            _status_view(
                record,
                matter,
                request_types.get(record.request_type_id),
                owner.first_name if owner else None,
                pending.get(record.id),
                changes[matter.id] if matter else [],
                asked.get(record.id, []),
                matter is not None and matter.id in sent,
            )
        )
    return statuses


def _status_for(db, record: RequestRecord) -> RequestStatusOut:
    return _statuses_for(db, [record])[0]


def _status_view(
    record: RequestRecord,
    matter,
    request_type,
    owner_first_name: str | None,
    pending: AwaitingConfirmation | None,
    changes: list,
    asked: list[MatterChangeRequest],
    sent: bool,
) -> RequestStatusOut:
    change_count = len(changes)
    revised_at = changes[-1].created_at if changes else None
    view = requester_status.resolve(
        record.status,
        matter.status if matter else None,
        waiting_on_requester=pending is not None,
        requested_date=record.required_date
        or (matter.requested_completion_date if matter else None),
        agreed_date=matter.agreed_completion_date if matter else None,
        change_count=change_count,
        revised_at=revised_at,
    )
    return RequestStatusOut(
        id=record.id,
        reference=record.reference,
        subject=record.subject,
        status=view.status,
        next_action_by=view.next_action_by,
        owner_first_name=owner_first_name,
        requested_date=view.requested_date,
        agreed_date=view.agreed_date,
        date_state=view.date_state,
        overdue_since=view.overdue_since,
        revised=view.revised,
        revised_at=view.revised_at,
        last_update=matter.updated_at if matter else record.updated_at,
        matter_number=matter.number if matter else None,
        awaiting_confirmation=(
            PendingConfirmation(
                approval_id=pending.approval_id,
                document_name=pending.document_name,
                due_at=pending.due_at,
                changes_requested=pending.changes_requested,
            )
            if pending
            else None
        ),
        timeline=_timeline(view.status, record, owner_first_name, closed_early=matter is None),
        request_type_code=request_type.code if request_type else None,
        legal_note=record.triage_notes if record.status in NOTE_STATES else None,
        editable=request_edits.may_edit(record),
        returned=request_edits.is_returned(record),
        can_request_change=requested_changes.is_changeable(matter)
        and not any(change.status == requested_changes.PENDING for change in asked),
        can_raise_again=record.guided
        and record.status == MatterState.CLOSED_WITHOUT_MATTER.value
        and bool(request_type and request_type.active),
        out_for_signature=sent,
        changes=[
            RequestedChangeOut.model_validate(change).model_copy(
                update={"hold": requested_changes.hold_on(change, matter, sent)}
            )
            for change in asked
        ],
    )


def _timeline(
    status: str, record: RequestRecord, owner_first_name: str | None, *, closed_early: bool
) -> list[TimelineEntry]:
    """The requester's path, with the current status marked.

    A return for information sits after Received, and a request Legal answered
    without opening a matter closes after Under review, so neither shows steps
    that were never going to happen.
    """
    path = list(requester_status.PATH)
    if status == requester_status.INFORMATION_REQUIRED:
        path.insert(1, status)
    elif status == requester_status.ON_HOLD:
        path.insert(path.index(requester_status.IN_PROGRESS) + 1, status)
    elif status == requester_status.CLOSED:
        path = path[:2] + [status] if closed_early else path + [status]
    current = path.index(status)
    return [
        TimelineEntry(
            stage=label.lower().replace(" ", "_"),
            label=label,
            occurred_at=record.created_at if index == 0 else None,
            current=index == current,
            done=index < current,
            owner_first_name=owner_first_name if index == current else None,
        )
        for index, label in enumerate(path)
    ]
