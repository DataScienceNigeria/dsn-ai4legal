"""Editing a request between submission and acceptance.

The requester may change their answers until Legal accepts the request. Each
version they replace is kept, Legal acts only on the version it has read, and
a value Legal corrected at triage is never overwritten: where the requester's
new answer disagrees with the correction, Legal chooses before accepting.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.db.models.counterparty import Counterparty
from app.db.models.intake import Request, RequestVersion
from app.domain import intake_form, terms
from app.domain.enums import MatterState

OPEN_STATES = frozenset(
    {
        MatterState.SUBMITTED.value,
        MatterState.IN_TRIAGE.value,
        MatterState.RETURNED_FOR_INFORMATION.value,
    }
)

SUBJECT = "subject"
COUNTERPARTY = "counterparty"
VALUE = "contract_value"
MILESTONES = "milestones"
VALUE_FIELDS = frozenset({"value_amount", "value_currency"})
LABELS = {
    SUBJECT: "Request name",
    COUNTERPARTY: "Counterparty",
    VALUE: "Contract value",
    **{field: terms.LABELS[field] for field in terms.from_answers({})},
    MILESTONES: terms.LABELS[MILESTONES],
}


class RequestChanged(Conflict):
    """The request is no longer the version the caller was looking at."""

    code = "request_changed"


def is_returned(record: Request) -> bool:
    return record.status == MatterState.RETURNED_FOR_INFORMATION.value


def may_edit(record: Request) -> bool:
    """A request from before the guided intake is editable only when returned."""
    return is_returned(record) or (record.guided and record.status in OPEN_STATES)


def lock(db: Session, request_id: uuid.UUID) -> Request | None:
    """Locked and read again, so a copy loaded before the wait is never acted on."""
    return db.get(Request, request_id, populate_existing=True, with_for_update=True)


def ensure_read(record: Request, revision: int) -> None:
    if record.revision != revision:
        raise RequestChanged(
            f"{record.reference} was changed by the requester after you opened it. "
            "Load the latest version and check it first."
        )


def current_files(record: Request) -> list:
    return [item for item in record.attachments if item.replaced_at is None]


def archive(db: Session, record: Request) -> None:
    """Keep the version about to be replaced, and number the next one."""
    db.add(
        RequestVersion(
            request_id=record.id,
            entity=record.entity,
            number=record.revision,
            answers=record.answers or {},
            files=[
                {"id": str(item.id), "filename": item.filename} for item in current_files(record)
            ],
        )
    )
    record.revision += 1


def versions(db: Session, record: Request) -> list[RequestVersion]:
    return list(
        db.execute(
            select(RequestVersion)
            .where(RequestVersion.request_id == record.id)
            .order_by(RequestVersion.number)
        ).scalars()
    )


def asked(answers: dict | None) -> dict:
    """What a set of answers says for each value Legal can correct at triage."""
    answers = answers or {}
    picked = answers.get("existing_counterparty")
    if picked == intake_form.NOT_LISTED["value"]:
        picked = None
    amount = answers.get("contract_value")
    if amount == intake_form.NOT_YET_KNOWN["value"]:
        amount = None
    return {
        SUBJECT: answers.get("project_name"),
        COUNTERPARTY: (
            uuid.UUID(picked) if picked else None,
            None if picked else (answers.get("counterparty_legal_name") or "").strip(),
        ),
        VALUE: (
            Decimal(str(amount)) if amount else None,
            answers.get("contract_currency") or "NGN",
        ),
        **terms.from_answers(answers),
        MILESTONES: answers.get("milestones") or None,
    }


def _held(record: Request) -> dict:
    """The working value of each field, as Legal would accept it now."""
    overrides = terms.unstored(record.terms_overrides)
    return {
        SUBJECT: record.subject,
        COUNTERPARTY: record.counterparty_id,
        VALUE: (record.value_amount, record.value_currency or "NGN"),
        **overrides,
    }


def _matches(field: str, held: object, answer: object) -> bool:
    if field == MILESTONES:
        return False
    if field == COUNTERPARTY:
        return held == answer[0]
    return held == answer


def corrections(record: Request, clean: dict) -> tuple[dict, list[str]]:
    """Legal's corrections to keep through an edit, and those now in dispute."""
    before, after = asked(record.answers), asked(clean)
    disputed = set(record.edit_conflicts or [])
    kept: dict = {}
    conflicts: list[str] = []
    for field, value in _held(record).items():
        if _matches(field, value, before[field]):
            continue
        if _matches(field, value, after[field]):
            continue
        kept[field] = value
        if after[field] != before[field] or field in disputed:
            conflicts.append(field)
    return kept, conflicts


def restore(record: Request, kept: dict, conflicts: list[str]) -> None:
    """Put Legal's corrections back after the new answers were applied."""
    if SUBJECT in kept:
        record.subject = kept[SUBJECT]
    if COUNTERPARTY in kept:
        record.counterparty_id = kept[COUNTERPARTY]
    if VALUE in kept:
        record.value_amount, record.value_currency = kept[VALUE]
    overrides = {
        field: value
        for field, value in kept.items()
        if field not in (SUBJECT, COUNTERPARTY, VALUE)
    }
    record.terms_overrides = terms.stored(overrides) or None
    record.edit_conflicts = conflicts


def settle(record: Request, *fields: str) -> None:
    """Legal has decided these fields, so they are no longer in dispute."""
    decided = {VALUE if field in VALUE_FIELDS else field for field in fields}
    if decided & set(record.edit_conflicts or []):
        record.edit_conflicts = [f for f in record.edit_conflicts if f not in decided]


def use_answer(record: Request, field: str) -> None:
    """Drop Legal's correction in favour of the requester's latest answer."""
    answer = asked(record.answers)[field]
    if field == SUBJECT:
        record.subject = answer
    elif field == COUNTERPARTY:
        record.counterparty_id = answer[0]
    elif field == VALUE:
        record.value_amount, record.value_currency = answer
    else:
        overrides = dict(record.terms_overrides or {})
        overrides.pop(field, None)
        record.terms_overrides = overrides or None
    settle(record, field)


def _name_of(db: Session, counterparty_id: uuid.UUID | None) -> str | None:
    found = db.get(Counterparty, counterparty_id) if counterparty_id else None
    return found.legal_name if found else None


def _shown(db: Session, field: str, value: object) -> str:
    if field == COUNTERPARTY:
        if isinstance(value, tuple):
            return _name_of(db, value[0]) or f"{value[1]} (not matched to the register)"
        return _name_of(db, value) or "Not matched to the register"
    if field == VALUE:
        amount, currency = value
        return "Not stated" if amount is None else f"{currency} {Decimal(amount):,.2f}"
    if field == MILESTONES and isinstance(value, list):
        return "; ".join(row["label"] for row in value) or "None recorded"
    if value in (None, ""):
        return "Not answered"
    if isinstance(value, date):
        return value.strftime("%-d %b %Y")
    if field in terms.CHOICE_FIELDS:
        return str(value).replace("_", " ").capitalize()
    return str(value)


def conflicts_of(db: Session, record: Request) -> list[dict]:
    if not record.edit_conflicts:
        return []
    held, answers = _held(record), asked(record.answers)
    return [
        {
            "field": field,
            "label": LABELS[field],
            "legal_value": _shown(db, field, held.get(field)),
            "requester_value": _shown(db, field, answers[field]),
        }
        for field in record.edit_conflicts
    ]


def _rows(sections: list[dict]) -> dict[str, tuple[str, str]]:
    return {
        answer["name"]: (answer["label"], answer["value"])
        for section in sections
        for answer in section["answers"]
    }


def _changed(before: list[dict], after: list[dict]) -> list[dict]:
    old, new = _rows(before), _rows(after)
    return [
        {
            "label": (new.get(name) or old.get(name))[0],
            "before": old[name][1] if name in old else "Not asked",
            "after": new[name][1] if name in new else "No longer asked",
        }
        for name in [*new, *(name for name in old if name not in new)]
        if old.get(name, (None, None))[1] != new.get(name, (None, None))[1]
    ]


def history(db: Session, record: Request, read) -> list[dict]:
    """Each edit, newest first, with the answers and files it changed.

    ``read`` turns a set of answers into the sections Legal sees.
    """
    kept = versions(db, record)
    if not kept:
        return []
    states = [(read(item.answers), item.files) for item in kept]
    states.append(
        (
            read(record.answers),
            [{"id": str(f.id), "filename": f.filename} for f in current_files(record)],
        )
    )
    edits = []
    for item, (old, old_files), (new, new_files) in zip(
        kept, states[:-1], states[1:], strict=True
    ):
        held, now = {f["id"] for f in old_files}, {f["id"] for f in new_files}
        edits.append(
            {
                "number": item.number + 1,
                "saved_at": item.created_at,
                "changes": _changed(old, new),
                "files_added": [f["filename"] for f in new_files if f["id"] not in held],
                "files_replaced": [f["filename"] for f in old_files if f["id"] not in now],
            }
        )
    return edits[::-1]
