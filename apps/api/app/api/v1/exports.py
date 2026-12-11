"""Matter export and signed short lived downloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core import access, audit
from app.core.assignment import Assigned
from app.core.config import settings
from app.core.deps import CurrentUser, Db
from app.core.errors import NotFound
from app.db.models.matter import Matter
from app.db.models.platform import ExportRequest
from app.domain.enums import Role
from app.services import matter_export, storage
from app.services.connectors import ensure_active

router = APIRouter(tags=["exports"])

EXPORT_NOT_FOUND = "That export was not found."
BULK_BUILD_WINDOW = timedelta(hours=24)


def _download_payload(record: ExportRequest, principal) -> dict:
    expires_at = record.expires_at or (
        datetime.now(UTC) + timedelta(minutes=15)
    )
    token = storage.make_signed_link(str(record.id), principal.user_id)
    return {
        "export_id": str(record.id),
        "token": token,
        "download_url": f"/exports/download/{token}",
        "expires_at": expires_at,
    }


def _expired(record: ExportRequest) -> bool:
    if record.expires_at is None:
        return False
    expires = record.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return expires <= datetime.now(UTC)


def _is_bulk(record: ExportRequest) -> bool:
    return record.record_class != "matter_export" or bool((record.scope or {}).get("bulk"))


def _buildable(record: ExportRequest) -> bool:
    decided = record.decided_at
    if decided is not None and decided.tzinfo is None:
        decided = decided.replace(tzinfo=UTC)
    return (
        record.status == "approved"
        and decided is not None
        and datetime.now(UTC) - decided <= BULK_BUILD_WINDOW
    )


def downloadable(record: ExportRequest) -> bool:
    if record.file_key and not _expired(record):
        return True
    return _buildable(record)


def _build_bulk(db, record: ExportRequest, principal) -> None:
    if not _buildable(record):
        raise NotFound(EXPORT_NOT_FOUND)
    principal.require_step_up("download a bulk export")
    data, count = matter_export.build_bulk_export(db, record, principal)
    if settings.dsnlai_storage_backend == "azure":
        ensure_active(db, "object_storage")
    file_key = f"exports/{record.entity}/{uuid.uuid4()}.zip"
    storage.store.put(file_key, data, "application/zip")
    now = datetime.now(UTC)
    record.file_key = file_key
    record.row_count = count
    record.status = "completed"
    record.completed_at = now
    record.expires_at = now + timedelta(minutes=15)
    record.scope = {**(record.scope or {}), "bulk": True}
    audit.record(
        db,
        action="export_built",
        object_type="export_request",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"file_key": file_key, "matters": count},
    )
    db.flush()


class MatterExportRequest(BaseModel):
    reason: str = Field(min_length=10, max_length=500)


@router.post("/matters/{matter_id}/export", status_code=201, dependencies=[Assigned])
def export_matter(
    matter_id: uuid.UUID, payload: MatterExportRequest, db: Db, principal: CurrentUser
) -> dict:
    """Ask to export a matter. Nothing leaves until a second person approves.

    Another Head of Legal or a member of Management grants it, never the
    person who asked. The requester then downloads it from the exports list.
    """
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    record = ExportRequest(
        entity=matter.entity,
        record_class="matter_export",
        scope={"matter_id": str(matter.id), "matter_number": matter.number},
        reason=payload.reason.strip(),
        data_classes=["confidential"],
        requested_by_id=uuid.UUID(principal.user_id),
        status="pending",
    )
    db.add(record)
    db.flush()
    audit.record(
        db,
        action="export_requested",
        object_type="export_request",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={
            "record_class": "matter_export",
            "matter_id": str(matter.id),
            "matter_number": matter.number,
            "reason": record.reason,
        },
    )
    return {
        "id": str(record.id),
        "status": record.status,
        "matter_id": str(matter.id),
        "matter_number": matter.number,
        "message": (
            "The export waits for a second approval from another Head of Legal or a "
            "member of Management. Download it from Exports once it is approved."
        ),
    }


def _build_matter(db, record: ExportRequest, principal) -> None:
    if not _buildable(record):
        raise NotFound(EXPORT_NOT_FOUND)
    matter = db.get(Matter, uuid.UUID((record.scope or {}).get("matter_id", "")))
    if matter is None:
        raise NotFound(EXPORT_NOT_FOUND)
    access.ensure_matter(db, principal, matter, EXPORT_NOT_FOUND)
    data = matter_export.build_matter_export(db, matter, principal)
    if settings.dsnlai_storage_backend == "azure":
        ensure_active(db, "object_storage")
    file_key = f"exports/{record.entity}/{uuid.uuid4()}.zip"
    storage.store.put(file_key, data, "application/zip")
    now = datetime.now(UTC)
    record.file_key = file_key
    record.row_count = 1
    record.status = "completed"
    record.completed_at = now
    record.expires_at = now + timedelta(minutes=15)
    audit.record(
        db,
        action="matter_exported",
        object_type="export_request",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"matter_id": str(matter.id), "file_key": file_key},
    )
    db.flush()


@router.get("/exports/{export_id}/download-link")
def export_download_link(export_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    record = db.get(ExportRequest, export_id)
    if (
        record is None
        or not principal.in_entity(record.entity)
        or record.requested_by_id is None
        or str(record.requested_by_id) != principal.user_id
    ):
        raise NotFound(EXPORT_NOT_FOUND)
    if not record.file_key or _expired(record):
        if _is_bulk(record):
            _build_bulk(db, record, principal)
        elif record.status == "approved":
            _build_matter(db, record, principal)
        else:
            raise NotFound(EXPORT_NOT_FOUND)
    return _download_payload(record, principal)


@router.get("/exports/download/{token}")
def download_export(token: str, db: Db, principal: CurrentUser) -> Response:
    payload = storage.verify_signed_link(token, principal.user_id)
    if payload is None:
        raise NotFound(EXPORT_NOT_FOUND)
    try:
        export_id = uuid.UUID(str(payload.get("export_id")))
    except (TypeError, ValueError):
        raise NotFound(EXPORT_NOT_FOUND) from None
    record = db.get(ExportRequest, export_id)
    if (
        record is None
        or not record.file_key
        or not principal.in_entity(record.entity)
        or record.requested_by_id is None
        or str(record.requested_by_id) != principal.user_id
    ):
        raise NotFound(EXPORT_NOT_FOUND)
    if _expired(record):
        raise NotFound(EXPORT_NOT_FOUND)
    if _is_bulk(record):
        principal.require_step_up("download a bulk export")
    try:
        data = storage.store.get(record.file_key)
    except Exception:
        raise NotFound(EXPORT_NOT_FOUND) from None
    audit.record(
        db,
        action="export_downloaded",
        object_type="export_request",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=record.entity,
        after_state={"file_key": record.file_key},
    )
    db.flush()
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="export-{record.id}.zip"'
        },
    )
