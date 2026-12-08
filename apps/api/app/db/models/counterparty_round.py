"""What the counterparty did with our markup, blocker 22.

When their next version arrives after a DSN revision, an agent proposes for
each of our markups whether they accepted, rejected or reworded it. Every item
stays Proposed until Legal confirms it.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, EntityScoped, Timestamped, UUIDPrimaryKey


class MarkupResponse(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    __tablename__ = "markup_response"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    revision_document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    response_document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    interaction_id: Mapped[str | None] = mapped_column(String(64))
    run_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )


class MarkupOutcome(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    __tablename__ = "markup_outcome"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    response_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("markup_response.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    location: Mapped[str | None] = mapped_column(String(255))
    before_text: Mapped[str | None] = mapped_column(Text)
    dsn_text: Mapped[str | None] = mapped_column(Text)
    their_text: Mapped[str | None] = mapped_column(Text)
    proposed: Mapped[str] = mapped_column(String(16), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    confirmed: Mapped[str | None] = mapped_column(String(16))
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    confirmed_by_name: Mapped[str | None] = mapped_column(String(255))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
