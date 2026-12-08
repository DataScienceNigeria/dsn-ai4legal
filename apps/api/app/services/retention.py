"""Legal holds, retention dates and the disposal queue.

Nothing here deletes a database row. An approved disposal deletes stored
file bytes only when DSNLAI_DISPOSAL_DELETE_FILES is "true".
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select

from app.db.models.contract import Contract
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.intake import Attachment
from app.db.models.matter import Matter, MatterTransition
from app.db.models.platform import AuditEvent, RetentionPolicy
from app.db.models.retention import DisposalItem, LegalHold

CLOSED_MATTER_STATES = frozenset(
    {"expired", "terminated", "archived", "closed_without_matter"}
)


def _active_hold(session, object_type: str, object_id) -> bool:
    if object_id is None:
        return False
    if object_type == "counterparty":
        as_uuid = _uuid_or_none(object_id)
        if as_uuid is None:
            return False
        return bool(
            session.execute(select(func.dsnlai_hold_active("counterparty", as_uuid))).scalar()
        )
    return (
        session.execute(
            select(LegalHold.id).where(
                LegalHold.object_type == object_type,
                LegalHold.object_id == object_id,
                LegalHold.released_at.is_(None),
            )
        ).first()
        is not None
    )


def _category_hold(session, category: str | None) -> bool:
    if not category:
        return False
    policy = session.execute(
        select(RetentionPolicy).where(RetentionPolicy.record_class == category)
    ).scalar_one_or_none()
    return bool(policy and policy.legal_hold)


def is_on_hold(session, object_type: str, object_id) -> bool:
    """True when a record, its matter or its category is under legal hold.

    Category mapping, where the seeded categories allow it: a document maps
    to executed_contract, an attachment maps to communication, and a contract
    maps to executed_contract. A matter, counterparty and approval have no
    category mapping of their own, so only an object hold counts for them.
    """
    kind = str(object_type or "")
    oid = object_id
    if isinstance(oid, str):
        try:
            oid = uuid.UUID(oid)
        except ValueError:
            return _active_hold(session, kind, oid) or _category_hold(
                session,
                {
                    "document": "executed_contract",
                    "attachment": "communication",
                    "contract": "executed_contract",
                }.get(kind),
            )
    if kind == "matter":
        if _active_hold(session, "matter", oid):
            return True
        return bool(held_children(session, "matter", oid))
    if kind == "counterparty":
        return _active_hold(session, "counterparty", oid)
    if kind == "contract":
        if _active_hold(session, "contract", oid):
            return True
        contract = session.get(Contract, oid)
        if contract is not None:
            if contract.matter_id and _active_hold(session, "matter", contract.matter_id):
                return True
            if contract.counterparty_id and _active_hold(
                session, "counterparty", contract.counterparty_id
            ):
                return True
        return _category_hold(session, "executed_contract")
    if kind == "document":
        document = session.get(Document, oid)
        if document is not None:
            if document.matter_id and _active_hold(session, "matter", document.matter_id):
                return True
            if document.contract_id and is_on_hold(session, "contract", document.contract_id):
                return True
        return _category_hold(session, "executed_contract")
    if kind == "attachment":
        attachment = session.get(Attachment, oid)
        if attachment is not None and attachment.communication_id:
            from app.db.models.governance import Communication

            message = session.get(Communication, attachment.communication_id)
            if message is not None and message.matter_id:
                if _active_hold(session, "matter", message.matter_id):
                    return True
        return _category_hold(session, "communication")
    if kind == "approval":
        from app.db.models.contract import Approval

        approval = session.get(Approval, oid)
        if approval is not None and approval.matter_id:
            return _active_hold(session, "matter", approval.matter_id)
        return False
    return _active_hold(session, kind, oid)


def _uuid_or_none(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def reference_on_hold(session, object_type: str, object_reference: str) -> bool:
    """Resolve a deletion request reference to a record, then check its hold.

    The reference may be a UUID, a matter number, a contract reference or a
    counterparty reference, depending on who raised the request.
    """
    reference = str(object_reference or "").strip()
    if not reference:
        return False
    kind = str(object_type or "")
    as_uuid = _uuid_or_none(reference)
    if as_uuid is not None:
        if kind in ("matter", "contract", "counterparty", "document", "attachment", "approval"):
            return is_on_hold(session, kind, as_uuid)
        for candidate in ("document", "matter", "contract", "counterparty"):
            row_type = {
                "document": Document,
                "matter": Matter,
                "contract": Contract,
                "counterparty": Counterparty,
            }[candidate]
            if session.get(row_type, as_uuid) is not None:
                return is_on_hold(session, candidate, as_uuid)
        return _active_hold(session, kind, as_uuid)
    matter = session.execute(
        select(Matter).where(Matter.number == reference)
    ).scalar_one_or_none()
    if matter is not None:
        return is_on_hold(session, "matter", matter.id)
    contract = session.execute(
        select(Contract).where(Contract.reference == reference)
    ).scalar_one_or_none()
    if contract is not None:
        return is_on_hold(session, "contract", contract.id)
    counterparty = session.execute(
        select(Counterparty).where(Counterparty.reference == reference)
    ).scalar_one_or_none()
    if counterparty is not None:
        return is_on_hold(session, "counterparty", counterparty.id)
    return False


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def _matter_closed_date(session, matter: Matter) -> date | None:
    occurred = session.execute(
        select(MatterTransition.occurred_at)
        .where(
            MatterTransition.matter_id == matter.id,
            MatterTransition.to_state.in_(CLOSED_MATTER_STATES),
        )
        .order_by(MatterTransition.occurred_at.desc())
    ).scalars().first()
    return occurred.date() if occurred else None


def _candidates(session, policy: RetentionPolicy, entity: str, today: date):
    """Yield (object_type, object_id, trigger_date) for one category."""
    category = policy.record_class
    trigger = policy.trigger_event or "closed"
    if category == "executed_contract":
        for contract in session.execute(
            select(Contract).where(
                Contract.entity == entity, Contract.record_class == "live"
            )
        ).scalars():
            if trigger == "expired":
                when = contract.end_date
            elif trigger == "created":
                when = contract.created_at.date() if contract.created_at else None
            elif contract.closed_at is not None:
                when = contract.closed_at.date()
            elif (
                contract.status in ("executed", "active", "expired", "terminated")
                and contract.executed_at
            ):
                when = contract.executed_at.date()
            else:
                when = None
            if when:
                yield "contract", contract.id, when
    elif category == "matter":
        for matter in session.execute(
            select(Matter).where(Matter.entity == entity, Matter.record_class == "live")
        ).scalars():
            if trigger == "expired":
                when = matter.end_date
            elif trigger == "created":
                when = matter.created_at.date() if matter.created_at else None
            else:
                when = _matter_closed_date(session, matter)
            if when:
                yield "matter", matter.id, when
    elif category == "audit_event":
        for event in session.execute(
            select(AuditEvent).where(AuditEvent.entity == entity)
        ).scalars():
            yield "audit_event", event.id, event.occurred_at.date()
    elif category == "ai_interaction":
        from app.db.models.ai import AIInteraction

        for row in session.execute(
            select(AIInteraction).where(AIInteraction.entity == entity)
        ).scalars():
            if row.created_at:
                yield "ai_interaction", row.id, row.created_at.date()
    elif category == "communication":
        from app.db.models.governance import Communication

        for row in session.execute(
            select(Communication).where(Communication.entity == entity)
        ).scalars():
            if row.received_at:
                yield "communication", row.id, row.received_at.date()


def compute_disposal(session, entity: str, today: date) -> int:
    policies = list(
        session.execute(select(RetentionPolicy).order_by(RetentionPolicy.record_class)).scalars()
    )
    inserted = 0
    for policy in policies:
        due_delta_years = int(policy.retain_years or 0)
        for object_type, object_id, trigger_date in _candidates(
            session, policy, entity, today
        ):
            due = _add_years(trigger_date, due_delta_years)
            if due >= today:
                continue
            if is_on_hold(session, object_type, object_id):
                continue
            existing = session.execute(
                select(DisposalItem.id).where(
                    DisposalItem.object_type == object_type,
                    DisposalItem.object_id == object_id,
                )
            ).first()
            if existing is not None:
                continue
            session.add(
                DisposalItem(
                    id=uuid.uuid4(),
                    entity=entity,
                    object_type=object_type,
                    object_id=object_id,
                    category=policy.record_class,
                    trigger_date=trigger_date,
                    disposal_due=due,
                    status="proposed",
                    created_at=datetime.now(UTC),
                    updated_at=datetime.now(UTC),
                )
            )
            inserted += 1
    if inserted:
        session.flush()
    return inserted


def held_children(session, object_type: str, object_id) -> list[str]:
    """Labels of the records under a matter that carry their own active hold.

    A matter cannot be disposed of while one of its contracts, or the
    counterparty either of them names, is held. Counterparty holds are read
    across entities, because a counterparty is shared master data.
    """
    if object_type != "matter":
        return []
    held: list[str] = []
    matter = session.get(Matter, object_id)
    counterparty_ids = {matter.counterparty_id} if matter and matter.counterparty_id else set()
    for contract in session.execute(
        select(Contract).where(Contract.matter_id == object_id)
    ).scalars():
        if _active_hold(session, "contract", contract.id):
            held.append(f"contract {contract.reference}")
        if contract.counterparty_id:
            counterparty_ids.add(contract.counterparty_id)
    for counterparty_id in sorted(counterparty_ids, key=str):
        if _active_hold(session, "counterparty", counterparty_id):
            held.append(f"counterparty {counterparty_id}")
    return held


def _disposal_documents(session, object_type: str, object_id) -> list[Document]:
    if object_type == "matter":
        return list(
            session.execute(select(Document).where(Document.matter_id == object_id)).scalars()
        )
    if object_type != "contract":
        return []
    documents = {
        d.id: d
        for d in session.execute(
            select(Document).where(Document.contract_id == object_id)
        ).scalars()
    }
    contract = session.get(Contract, object_id)
    if contract is not None and contract.executed_document_id:
        executed = session.get(Document, contract.executed_document_id)
        if executed is not None:
            documents[executed.id] = executed
    return list(documents.values())


def disposal_file_keys(session, object_type: str, object_id) -> list[str]:
    """Stored files a disposal may delete: the record's own documents only.

    A contract disposal never reaches the other documents of its matter, and
    any document that is itself under hold is left alone.
    """
    keys: set[str] = set()
    for document in _disposal_documents(session, object_type, object_id):
        if document.storage_key and not is_on_hold(session, "document", document.id):
            keys.add(document.storage_key)
    return sorted(keys)


def file_deletion_enabled() -> bool:
    return os.environ.get("DSNLAI_DISPOSAL_DELETE_FILES") == "true"


def delete_stored_files(keys: list[str]) -> bool:
    """Delete stored bytes only when the disposal file switch is on.

    Called after the disposal commits, so a rolled back disposal never leaves
    a record whose files are already gone.
    """
    if not file_deletion_enabled():
        return False
    from app.core.config import settings
    from app.services.storage import store

    deleted_any = False
    for key in keys:
        try:
            if store.backend.name == "local":
                import pathlib

                root = pathlib.Path(settings.dsnlai_storage_path).resolve()
                path = (root / key).resolve()
                if root in path.parents and path.is_file():
                    path.unlink()
                    deleted_any = True
            elif store.backend.name == "azure":
                store.backend._client().delete_blob(key)
                deleted_any = True
        except Exception:
            continue
    return deleted_any


def object_reference(session, object_type: str, object_id) -> str | None:
    if object_type == "matter":
        row = session.get(Matter, object_id)
        return row.number if row else None
    if object_type == "contract":
        row = session.get(Contract, object_id)
        return row.reference if row else None
    if object_type == "counterparty":
        row = session.get(Counterparty, object_id)
        return row.legal_name or row.reference if row else None
    return str(object_id) if object_id else None
