"""Connector register administration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.core import audit
from app.core.config import settings
from app.core.deps import CurrentUser, Db
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.db.models.organisation import User
from app.db.models.platform import Connector, EgressLog
from app.domain.enums import Role
from app.services.connectors import check_production_settings

router = APIRouter(tags=["connectors"])

CONNECTOR_NOT_FOUND = "That connector was not found."
ENVIRONMENTS = ("all", "development", "production")


def _connector(db, code: str) -> Connector:
    row = db.execute(select(Connector).where(Connector.code == code)).scalar_one_or_none()
    if row is None:
        raise NotFound(CONNECTOR_NOT_FOUND)
    return row


def _review_overdue(row: Connector) -> bool:
    if row.review_date is None:
        return False
    review = row.review_date
    if review.tzinfo is None:
        review = review.replace(tzinfo=UTC)
    return review < datetime.now(UTC)


def _connector_out(db, row: Connector, owners: dict, counts: dict) -> dict:
    return {
        "id": str(row.id),
        "code": row.code,
        "name": row.name,
        "purpose": row.purpose,
        "provider": row.provider,
        "data_scope": row.data_scope,
        "retention": row.retention,
        "sub_processors": row.sub_processors or [],
        "environment": row.environment,
        "revoked_at": row.revoked_at,
        "revoked_by_id": str(row.revoked_by_id) if row.revoked_by_id else None,
        "revocation_reason": row.revocation_reason,
        "direction": row.direction,
        "permitted_data_classes": row.permitted_data_classes,
        "scopes": row.scopes,
        "review_date": row.review_date,
        "review_overdue": _review_overdue(row),
        "owner_id": str(row.owner_id) if row.owner_id else None,
        "owner": owners.get(row.owner_id),
        "calls": counts.get(row.code, 0),
        "active": row.active,
    }


@router.get("/connectors")
def list_connectors(db: Db, principal: CurrentUser) -> list[dict]:
    principal.require_role(Role.ADMIN, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    owners = {user.id: user.name for user in db.execute(select(User)).scalars()}
    counts = dict(
        db.execute(
            select(EgressLog.connector_code, func.count(EgressLog.id)).group_by(
                EgressLog.connector_code
            )
        ).all()
    )
    return [
        _connector_out(db, c, owners, counts)
        for c in db.execute(select(Connector).order_by(Connector.name)).scalars()
    ]


@router.get("/connectors/egress")
def list_egress(
    db: Db,
    principal: CurrentUser,
    connector: str | None = None,
    limit: int = Query(default=50, le=200),
) -> list[dict]:
    principal.require_role(Role.ADMIN, Role.HEAD_OF_LEGAL, Role.AUDITOR)
    statement = select(EgressLog).order_by(EgressLog.occurred_at.desc()).limit(limit)
    if connector:
        statement = statement.where(EgressLog.connector_code == connector)
    return [
        {
            "id": str(row.id),
            "occurred_at": row.occurred_at,
            "connector_code": row.connector_code,
            "purpose": row.purpose,
            "record_reference": row.record_reference,
            "data_class": row.data_class,
            "result": row.result,
            "detail": row.detail,
        }
        for row in db.execute(statement).scalars()
    ]


@router.get("/connectors/health")
def connectors_health(principal: CurrentUser) -> dict:
    principal.require_role(Role.ADMIN)
    return {
        "environment": settings.dsnlai_env,
        "problems": check_production_settings(settings),
    }


class ConnectorUpdate(BaseModel):
    purpose: str | None = None
    scopes: list[str] | None = None
    provider: str | None = None
    data_scope: str | None = None
    retention: str | None = None
    sub_processors: list[str] | None = None
    owner_id: uuid.UUID | None = None
    review_date: datetime | None = None
    environment: str | None = None


@router.patch("/connectors/{code}")
def update_connector(code: str, payload: ConnectorUpdate, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.ADMIN)
    principal.require_step_up("change a connector")
    row = _connector(db, code)
    changes = payload.model_dump(exclude_unset=True)
    errors: dict[str, str] = {}
    cleaned: dict = {}
    if "purpose" in changes:
        value = (changes["purpose"] or "").strip()
        if not (2 <= len(value) <= 2000):
            errors["purpose"] = "Give a purpose between 2 and 2000 characters."
        else:
            cleaned["purpose"] = value
    if "provider" in changes:
        value = (changes["provider"] or "").strip() or None
        if value is not None and len(value) > 128:
            errors["provider"] = "Keep the provider to 128 characters or fewer."
        else:
            cleaned["provider"] = value
    for field in ("data_scope", "retention"):
        if field in changes:
            value = (changes[field] or "").strip() or None
            if value is not None and len(value) > 2000:
                errors[field] = "Keep this to 2000 characters or fewer."
            else:
                cleaned[field] = value
    if "scopes" in changes:
        values = [str(v).strip() for v in (changes["scopes"] or [])]
        if len(values) > 20 or any(not (1 <= len(v) <= 255) for v in values):
            errors["scopes"] = "Give up to 20 scopes, each between 1 and 255 characters."
        else:
            cleaned["scopes"] = values
    if "sub_processors" in changes:
        values = [str(v).strip() for v in (changes["sub_processors"] or [])]
        if len(values) > 20 or any(not (1 <= len(v) <= 255) for v in values):
            errors["sub_processors"] = (
                "Give up to 20 sub-processors, each between 1 and 255 characters."
            )
        else:
            cleaned["sub_processors"] = values
    if "environment" in changes:
        value = (changes["environment"] or "").strip()
        if value not in ENVIRONMENTS:
            errors["environment"] = "Choose all, development or production."
        else:
            cleaned["environment"] = value
    if "owner_id" in changes:
        owner_id = changes["owner_id"]
        if owner_id is not None and db.get(User, owner_id) is None:
            errors["owner_id"] = "That owner was not found."
        else:
            cleaned["owner_id"] = owner_id
    if "review_date" in changes:
        cleaned["review_date"] = changes["review_date"]
    if errors:
        raise ValidationFailed("Check the connector details.", errors)

    before = {field: getattr(row, field) for field in cleaned}
    for field, value in cleaned.items():
        setattr(row, field, value)
    audit.record(
        db,
        action="connector_updated",
        object_type="connector",
        object_id=row.code,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=_audit_state(before),
        after_state=_audit_state(cleaned),
    )
    db.flush()
    owners = {user.id: user.name for user in db.execute(select(User)).scalars()}
    return _connector_out(db, row, owners, {})


class ConnectorReason(BaseModel):
    reason: str


def _checked_reason(payload: ConnectorReason) -> str:
    reason = (payload.reason or "").strip()
    if not (10 <= len(reason) <= 2000):
        raise ValidationFailed(
            "Give a reason.",
            {"reason": "Give a reason between 10 and 2000 characters."},
        )
    return reason


def _audit_state(values: dict) -> dict:
    result = {}
    for key, value in values.items():
        if isinstance(value, datetime):
            result[key] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            result[key] = str(value)
        else:
            result[key] = value
    return result


def _principal_uuid(principal) -> uuid.UUID | None:
    try:
        return uuid.UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


@router.post("/connectors/{code}/revoke")
def revoke_connector(code: str, payload: ConnectorReason, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.ADMIN, Role.HEAD_OF_LEGAL)
    principal.require_step_up("revoke a connector")
    reason = _checked_reason(payload)
    row = _connector(db, code)
    if not row.active and row.revoked_at is not None:
        raise Conflict("That connector is already revoked.")
    before = {
        "active": row.active,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
    }
    row.active = False
    row.revoked_at = datetime.now(UTC)
    row.revoked_by_id = _principal_uuid(principal)
    row.revocation_reason = reason
    audit.record(
        db,
        action="connector_revoked",
        object_type="connector",
        object_id=row.code,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=before,
        after_state={"active": False, "revoked_at": row.revoked_at.isoformat(), "reason": reason},
    )
    db.flush()
    owners = {user.id: user.name for user in db.execute(select(User)).scalars()}
    return _connector_out(db, row, owners, {})


@router.post("/connectors/{code}/restore")
def restore_connector(code: str, payload: ConnectorReason, db: Db, principal: CurrentUser) -> dict:
    principal.require_role(Role.ADMIN)
    principal.require_step_up("restore a connector")
    reason = _checked_reason(payload)
    row = _connector(db, code)
    before = {
        "active": row.active,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
    }
    row.active = True
    row.revoked_at = None
    row.revoked_by_id = None
    row.revocation_reason = None
    audit.record(
        db,
        action="connector_restored",
        object_type="connector",
        object_id=row.code,
        actor_id=principal.user_id,
        actor_label=principal.name,
        before_state=before,
        after_state={"active": True, "reason": reason},
    )
    db.flush()
    owners = {user.id: user.name for user in db.execute(select(User)).scalars()}
    return _connector_out(db, row, owners, {})
