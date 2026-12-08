"""The document review agent's runs and findings, blockers 18, 19 and 20.

Generation stays deterministic. A review reads the values a template is about
to be filled with (``pre``) or the filled document (``post``) and reports what
looks wrong. A finding blocks generation, approval and signature until it is
fixed or Legal dismisses it with a reason. A dismissal holds only while the
values it was about are unchanged, which is what the fingerprint records.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, EntityScoped, Timestamped, UUIDPrimaryKey


class GenerationReview(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    __tablename__ = "generation_review"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(String(8), nullable=False)
    template_reference: Mapped[str | None] = mapped_column(String(40))
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    values_hash: Mapped[str | None] = mapped_column(String(64))
    document_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    agent_outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    agent_error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    interaction_id: Mapped[str | None] = mapped_column(String(64))
    finding_count: Mapped[int] = mapped_column(Integer, default=0)
    run_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    run_by_name: Mapped[str | None] = mapped_column(String(255))
    override_reason: Mapped[str | None] = mapped_column(Text)
    override_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    override_by_name: Mapped[str | None] = mapped_column(String(255))
    override_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GenerationFinding(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    __tablename__ = "generation_finding"

    review_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("generation_review.id", ondelete="CASCADE"), index=True
    )
    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE")
    )
    stage: Mapped[str] = mapped_column(String(8), nullable=False)
    origin: Mapped[str] = mapped_column(String(8), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    field: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    values: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    location: Mapped[str | None] = mapped_column(String(255))
    suggested_fix: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open")
    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("generation_finding.id", ondelete="SET NULL")
    )
    dismissal_reason: Mapped[str | None] = mapped_column(Text)
    dismissed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    dismissed_by_name: Mapped[str | None] = mapped_column(String(255))
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentChange(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    """What differs between the last approved version and a later one, blocker 21."""

    __tablename__ = "document_change"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    from_document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE")
    )
    to_document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    from_version: Mapped[int] = mapped_column(Integer, nullable=False)
    to_version: Mapped[int] = mapped_column(Integer, nullable=False)
    from_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    to_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger: Mapped[str] = mapped_column(String(32), nullable=False)
    paragraphs: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    material_count: Mapped[int] = mapped_column(Integer, default=0)
    trivial_count: Mapped[int] = mapped_column(Integer, default=0)
    only_trivial: Mapped[bool] = mapped_column(Boolean, default=False)
    approvals_invalidated: Mapped[int] = mapped_column(Integer, default=0)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_by_name: Mapped[str | None] = mapped_column(String(255))
    carry_reason: Mapped[str | None] = mapped_column(Text)
    carried_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    carried_by_name: Mapped[str | None] = mapped_column(String(255))
    carried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary_status: Mapped[str] = mapped_column(String(16), default="none")
    summary: Mapped[str | None] = mapped_column(Text)
    summary_points: Mapped[list[str]] = mapped_column(JSONB, default=list)
    summary_error: Mapped[str | None] = mapped_column(Text)
    summary_model: Mapped[str | None] = mapped_column(String(80))
    summary_prompt_version: Mapped[str | None] = mapped_column(String(40))
    summary_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    summary_interaction_id: Mapped[str | None] = mapped_column(String(64))
