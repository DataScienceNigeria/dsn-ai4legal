"""Counterparty and vendor governance, M13."""

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamped, UUIDPrimaryKey
from app.domain.enums import RecordClass


class Counterparty(UUIDPrimaryKey, Timestamped, Base):
    """One permanent identity per counterparty, PRD LOP-M13-US-01.

    Name changes update the record without changing the identifier, and merged
    identifiers are retained as aliases.
    """

    __tablename__ = "counterparty"

    reference: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    trading_names: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    counterparty_type: Mapped[str] = mapped_column(String(64), default="company")
    registration_number: Mapped[str | None] = mapped_column(String(64), index=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="Nigeria")
    addresses: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    contacts: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    relationship_class: Mapped[str] = mapped_column(String(64), default="commercial")
    short_name: Mapped[str | None] = mapped_column(String(128))
    former_names: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    signatories: Mapped[list[dict]] = mapped_column(JSONB, default=list, nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(16), default="unverified", nullable=False
    )
    verified_source: Mapped[str | None] = mapped_column(String(255))
    verified_on: Mapped[date | None] = mapped_column(Date)
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    risk_class: Mapped[str] = mapped_column(String(32), default="standard")
    negotiation_notes: Mapped[str | None] = mapped_column(Text)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("counterparty.id", ondelete="SET NULL")
    )
    record_class: Mapped[str] = mapped_column(
        String(16), default=RecordClass.LIVE.value, nullable=False, index=True
    )

    vendor: Mapped["Vendor | None"] = relationship(
        back_populates="counterparty", uselist=False, cascade="all, delete-orphan"
    )

class CounterpartyVersion(UUIDPrimaryKey, Base):
    __tablename__ = "counterparty_version"

    counterparty_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("counterparty.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    changed_by_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CounterpartyMergeRequest(UUIDPrimaryKey, Base):
    __tablename__ = "counterparty_merge_request"

    source_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("counterparty.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("counterparty.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_by_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Vendor(UUIDPrimaryKey, Timestamped, Base):
    """Vendor governance in one record, PRD LOP-M13-US-03."""

    __tablename__ = "vendor"

    counterparty_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("counterparty.id", ondelete="CASCADE"), unique=True
    )
    service_owner_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    security_review_status: Mapped[str] = mapped_column(String(32), default="not_started")
    security_review_date: Mapped[date | None] = mapped_column(Date)
    open_security_findings: Mapped[int] = mapped_column(default=0)
    data_processing_terms: Mapped[str | None] = mapped_column(Text)
    subprocessors: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    hosting_locations: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    renewal_date: Mapped[date | None] = mapped_column(Date)
    spend_band: Mapped[str | None] = mapped_column(String(32))
    performance_notes: Mapped[str | None] = mapped_column(Text)
    assessment_expired: Mapped[bool] = mapped_column(Boolean, default=False)

    counterparty: Mapped[Counterparty] = relationship(back_populates="vendor")
