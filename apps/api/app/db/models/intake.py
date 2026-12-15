"""Legal portal and guided intake, M01."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, EntityScoped, Timestamped, UUIDPrimaryKey
from app.domain.enums import MatterState, RecordClass


class RequestType(UUIDPrimaryKey, Timestamped, Base):
    """A request type in business language, mapped to an internal type.

    The mandatory field set is configurable per request type by the Head of
    Legal without a code change (PRD LOP-M01-US-03).
    """

    __tablename__ = "request_type"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    business_label: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    agreement_type: Mapped[str] = mapped_column(String(64), nullable=False)
    practice_code: Mapped[str] = mapped_column(String(3), default="COM")
    fields: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    mandatory_fields: Mapped[list[str]] = mapped_column(JSONB, default=list)
    sla_hours: Mapped[int] = mapped_column(Integer, default=48)
    value_threshold: Mapped[float | None] = mapped_column(Numeric(18, 2))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(default=0)
    drafting_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    tier_1_auto_issue: Mapped[bool] = mapped_column(Boolean, default=False)


class Request(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    """A request remains a request until Legal accepts it (PRD section 7.1)."""

    __tablename__ = "request"

    reference: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    request_type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("request_type.id", ondelete="RESTRICT"), nullable=False
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=False
    )
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    purpose: Mapped[str | None] = mapped_column(Text)
    proposed_counterparty: Mapped[str | None] = mapped_column(String(255))
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("counterparty.id", ondelete="SET NULL")
    )
    required_date: Mapped[date | None] = mapped_column(Date)
    value_amount: Mapped[float | None] = mapped_column(Numeric(18, 2))
    value_currency: Mapped[str] = mapped_column(String(3), default="NGN")

    personal_data: Mapped[bool] = mapped_column(Boolean, default=False)
    special_category_data: Mapped[bool] = mapped_column(Boolean, default=False)
    third_party_confidential: Mapped[bool] = mapped_column(Boolean, default=False)
    leaves_nigeria: Mapped[bool] = mapped_column(Boolean, default=False)
    privacy_flag: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    privacy_reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)

    answers: Mapped[dict] = mapped_column(JSONB, default=dict)
    original_answers: Mapped[dict | None] = mapped_column(JSONB)
    """The answers exactly as first submitted. Never rewritten, so a resubmission
    after a request for information cannot erase what was originally said."""
    terms_overrides: Mapped[dict | None] = mapped_column(JSONB)
    """Legal's corrections to the dates and payment terms during triage. Kept
    apart from the answers, which stay as the requester gave them."""
    requester_department: Mapped[str | None] = mapped_column(String(255))
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    urgency_reason: Mapped[str | None] = mapped_column(Text)
    counterparty_deadline: Mapped[date | None] = mapped_column(Date)
    proposed_route: Mapped[dict | None] = mapped_column(JSONB)
    existing_contract_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("contract.id", ondelete="SET NULL")
    )
    """The executed agreement a request to amend, renew or terminate is about,
    as the requester picked it. Empty when they could not find it."""
    status: Mapped[str] = mapped_column(
        String(40), default=MatterState.SUBMITTED.value, nullable=False, index=True
    )
    triage_notes: Mapped[str | None] = mapped_column(Text)
    suggested_tier: Mapped[str | None] = mapped_column(String(16))
    tier_rationale: Mapped[list[str]] = mapped_column(JSONB, default=list)
    suggested_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    owner_rationale: Mapped[str | None] = mapped_column(Text)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    record_class: Mapped[str] = mapped_column(
        String(16), default=RecordClass.LIVE.value, nullable=False, index=True
    )

    raised_from_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("request.id", ondelete="SET NULL")
    )
    """The closed request this one was raised again from, if any."""
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    edit_conflicts: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    """Fields where the requester's latest answer disagrees with a correction
    Legal made at triage. Acceptance waits until Legal has settled each one."""

    request_type: Mapped[RequestType] = relationship()

    @property
    def guided(self) -> bool:
        return self.original_answers is not None

    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )


class RequestVersion(UUIDPrimaryKey, EntityScoped, Base):
    """A version of a request its requester has since replaced. Never rewritten."""

    __tablename__ = "request_version"
    __table_args__ = (
        UniqueConstraint("request_id", "number", name="uq_request_version_number"),
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("request.id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    answers: Mapped[dict] = mapped_column(JSONB, nullable=False)
    files: Mapped[list[dict]] = mapped_column(JSONB, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Attachment(UUIDPrimaryKey, Timestamped, Base):
    """Supporting documents, virus scanned before storage (PRD LOP-M01-US-04)."""

    __tablename__ = "attachment"

    request_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("request.id", ondelete="CASCADE")
    )
    communication_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("communication.id", ondelete="CASCADE"), index=True
    )
    """An attachment that arrived on a message rather than on a request.

    The same table, because the thing being held is the same: a file somebody
    outside sent, scanned before it was stored and addressable afterwards. A
    second table would mean a second scan path and a second retention rule for
    no difference anybody can point at.
    """
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scan_status: Mapped[str] = mapped_column(String(24), default="clean")
    purpose: Mapped[str | None] = mapped_column(String(48))
    """Which intake question the file answers, such as ``counterparty_draft``."""
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the requester marked the file as replaced. The file stays on record."""
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )

    request: Mapped[Request | None] = relationship(back_populates="attachments")
