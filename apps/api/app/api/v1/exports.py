"""Matter export and signed short lived downloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from fastapi.responses import Response

from app.core import access, audit
from app.core.config import settings
from app.core.deps import CurrentUser, Db
from app.core.errors import NotFound
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.models.platform import ExportRequest
from app.domain.enums import Role
from app.services import matter_export, storage
from app.services.connectors import ensure_active

router = APIRouter(tags=["exports"])

EXPORT_NOT_FOUND = "That export was not found."


def _principal_uuid(principal) -> uuid.UUID | None:
    try:
        return uuid.UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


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
        "file_key": record.file_key,
    }


@router.post("/matters/{matter_id}/export")
def export_matter(matter_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.COUNSEL, Role.HEAD_OF_LEGAL)
    matter = db.get(Matter, matter_id)
    if matter is None:
        raise NotFound("That matter was not found.")
    access.ensure_matter(db, principal, matter, "That matter was not found.")
    data = matter_export.build_matter_export(db, matter, principal)
    if settings.dsnlai_storage_backend == "azure":
        ensure_active(db, "object_storage")
    key = f"exports/{matter.entity}/{uuid.uuid4()}.zip"
    storage.store.put(key, data, "application/zip")
    now = datetime.now(UTC)
    record = ExportRequest(
        id=uuid.uuid4(),
        entity=matter.entity,
        record_class="matter_export",
        scope={"matter_id": str(matter.id), "matter_number": matter.number},
        reason="Matter export",
        data_classes=["confidential"],
        requested_by_id=(
            _principal_uuid(principal)
            if _principal_uuid(principal) is not None
            and db.get(User, _principal_uuid(principal)) is not None
            else None
        ),
        status="completed",
        row_count=1,
        completed_at=now,
        file_key=key,
        expires_at=now + timedelta(minutes=15),
        created_at=now,
        updated_at=now,
    )
    db.add(record)
    db.flush()
    audit.record(
        db,
        action="matter_exported",
        object_type="export_request",
        object_id=str(record.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        entity=matter.entity,
        after_state={
            "matter_id": str(matter.id),
            "matter_number": matter.number,
            "file_key": key,
        },
    )
    db.flush()
    payload = _download_payload(record, principal)
    payload["matter_id"] = str(matter.id)
    payload["matter_number"] = matter.number
    return payload


@router.get("/exports/{export_id}/download-link")
def export_download_link(export_id: uuid.UUID, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.ADMIN, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    record = db.get(ExportRequest, export_id)
    if record is None or not record.file_key or not principal.in_entity(record.entity):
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
    if record is None or not record.file_key or not principal.in_entity(record.entity):
        raise NotFound(EXPORT_NOT_FOUND)
    if record.expires_at is not None:
        expires = record.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise NotFound(EXPORT_NOT_FOUND)
    if record.record_class == "bulk_export" or (record.scope or {}).get("bulk"):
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
