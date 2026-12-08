"""Drafts of the guided intake form, kept per user, entity and request type."""

from __future__ import annotations

import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.deps import CurrentUser, Db, WorkingEntity
from app.core.errors import NotFound, ValidationFailed
from app.db.models.intake import RequestType
from app.db.models.request_draft import RequestDraft
from app.domain import intake_form
from app.schemas.request_drafts import DraftOut, DraftPut, DraftSavedOut

router = APIRouter(prefix="/requests/drafts", tags=["requests"])

MAX_BODY_BYTES = 256 * 1024
MAX_STRING_LENGTH = 10_000
SECTION_KEYS = frozenset(section["key"] for section in intake_form.SECTIONS)

TOO_LARGE = ValidationFailed(
    "The draft is too large.",
    {"answers": "The draft is larger than 256 KB and was not saved."},
)


async def _draft_body(request: Request) -> DraftPut:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise TOO_LARGE
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise TOO_LARGE
    try:
        return DraftPut.model_validate_json(bytes(body) or b"{}")
    except ValidationError:
        raise ValidationFailed(
            "The draft could not be read.",
            {"answers": "Send the answers as a JSON object."},
        ) from None


def _ensure_type(db, code: str) -> RequestType:
    request_type = db.execute(
        select(RequestType).where(RequestType.code == code, RequestType.active.is_(True))
    ).scalar_one_or_none()
    if request_type is None:
        raise NotFound("That request type is not available.")
    return request_type


def _user_id(principal) -> uuid.UUID:
    try:
        return uuid.UUID(principal.user_id)
    except (TypeError, ValueError):
        raise NotFound("That was not found.") from None


def _own_draft(db, principal, entity: str, code: str) -> RequestDraft | None:
    return db.execute(
        select(RequestDraft).where(
            RequestDraft.user_id == _user_id(principal),
            RequestDraft.entity == entity,
            RequestDraft.request_type_code == code,
        )
    ).scalar_one_or_none()


def _clean_answers(answers: dict) -> dict:
    unknown = sorted(name for name in answers if name not in intake_form.QUESTION_BY_NAME)
    if unknown:
        raise ValidationFailed(
            "Some answers do not belong to this form.",
            {"answers": f"Unknown questions: {', '.join(unknown)}"},
        )
    cleaned: dict = {}
    for name, value in answers.items():
        if name in intake_form.FILE_FIELDS:
            continue
        if value is None or isinstance(value, bool):
            cleaned[name] = value
        elif isinstance(value, str):
            if len(value) > MAX_STRING_LENGTH:
                raise ValidationFailed(
                    "One answer is too long.",
                    {"answers": f"The answer for {name} is too long."},
                )
            cleaned[name] = value
        elif isinstance(value, int):
            cleaned[name] = value
        elif isinstance(value, float) and math.isfinite(value):
            cleaned[name] = value
        elif isinstance(value, list) and all(isinstance(item, str) for item in value):
            if any(len(item) > MAX_STRING_LENGTH for item in value):
                raise ValidationFailed(
                    "One answer is too long.",
                    {"answers": f"The answer for {name} is too long."},
                )
            cleaned[name] = list(value)
        else:
            raise ValidationFailed(
                "One answer has the wrong shape.",
                {
                    "answers": (
                        f"The answer for {name} must be text, a number, a true or false "
                        "value, empty, or a list of text."
                    )
                },
            )
    return cleaned


@router.get("/{request_type_code}", response_model=DraftOut)
def get_draft(
    request_type_code: str, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> DraftOut:
    _ensure_type(db, request_type_code)
    row = _own_draft(db, principal, entity, request_type_code)
    if row is None:
        raise NotFound("No draft was found for that request type.")
    return DraftOut.model_validate(row)


@router.put("/{request_type_code}", response_model=DraftSavedOut)
def save_draft(
    payload: Annotated[DraftPut, Depends(_draft_body)],
    request_type_code: str,
    db: Db,
    principal: CurrentUser,
    entity: WorkingEntity,
) -> DraftSavedOut:
    _ensure_type(db, request_type_code)
    cleaned = _clean_answers(payload.answers)
    section = (payload.section or "").strip() or None
    if section is not None and section not in SECTION_KEYS:
        raise ValidationFailed(
            "The draft could not be saved.", {"section": "That section is not part of the form."}
        )
    statement = insert(RequestDraft).values(
        id=uuid.uuid4(),
        user_id=_user_id(principal),
        entity=entity,
        request_type_code=request_type_code,
        answers=cleaned,
        section=section,
    )
    updated_at = db.execute(
        statement.on_conflict_do_update(
            constraint="uq_request_draft_user_type",
            set_={"answers": cleaned, "section": section, "updated_at": func.now()},
        ).returning(RequestDraft.updated_at)
    ).scalar_one()
    return DraftSavedOut(updated_at=updated_at)


@router.delete("/{request_type_code}", status_code=204)
def delete_draft(
    request_type_code: str, db: Db, principal: CurrentUser, entity: WorkingEntity
) -> Response:
    _ensure_type(db, request_type_code)
    row = _own_draft(db, principal, entity, request_type_code)
    if row is not None:
        db.delete(row)
        db.flush()
    return Response(status_code=204)
