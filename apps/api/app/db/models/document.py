"""Documents, M04 and M06.

Every generated document records the template and clause versions used, the
exact input values, the generating user, the timestamp and a content hash.
Regeneration with the same inputs produces an identical file.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, EntityScoped, Timestamped, UUIDPrimaryKey
from app.domain.enums import DataClass, DocumentSide, DocumentType, RecordClass


class Document(UUIDPrimaryKey, Timestamped, EntityScoped, Base):
    __tablename__ = "document"

    matter_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("matter.id", ondelete="CASCADE"), index=True
    )
    contract_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("contract.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type: Mapped[str] = mapped_column(
        String(24), default=DocumentType.DRAFT.value, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    template_version_ref: Mapped[str | None] = mapped_column(String(40))
    clause_versions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    input_values: Mapped[dict] = mapped_column(JSONB, default=dict)
    input_sources: Mapped[dict | None] = mapped_column(JSONB)
    """Where each inserted value came from: organisation, counterparty, intake,
    matter, derived, signing or legal."""
    blocks: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    storage_key: Mapped[str | None] = mapped_column(String(512))
    classification: Mapped[str] = mapped_column(String(16), default=DataClass.CONFIDENTIAL.value)
    generated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    immutable: Mapped[bool] = mapped_column(Boolean, default=False)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="SET NULL")
    )
    novel_clause_count: Mapped[int] = mapped_column(Integer, default=0)
    open_items: Mapped[list[str]] = mapped_column(JSONB, default=list)
    style_report: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    consistency_checks: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    drive_url: Mapped[str | None] = mapped_column(String(2048))
    drive_file_id: Mapped[str | None] = mapped_column(String(128))
    drive_version: Mapped[str | None] = mapped_column(String(32))
    """The Drive file's version number when this copy was pulled from it."""
    drive_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    drive_modified_by_name: Mapped[str | None] = mapped_column(String(256))
    drive_modified_by_email: Mapped[str | None] = mapped_column(String(320))
    party_details_changed: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    """Set when the counterparty's register record changed under this draft:
    which fields, when, and by whom. Cleared by regeneration or a recorded
    Legal confirmation, both kept in party_details_cleared."""
    party_details_cleared: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    side: Mapped[str] = mapped_column(String(16), default=DocumentSide.DSN.value, nullable=False)
    """Whose version this is in the negotiation: counterparty or DSN."""
    revises_document_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="SET NULL"), index=True
    )
    """For a DSN revision, the counterparty version it marks up."""
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    sent_how: Mapped[str | None] = mapped_column(String(16))
    record_class: Mapped[str] = mapped_column(
        String(16), default=RecordClass.LIVE.value, nullable=False, index=True
    )
    playbook_version_ref: Mapped[str | None] = mapped_column(String(64))
    ai_proposed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    accepted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class ReviewFinding(UUIDPrimaryKey, Timestamped, Base):
    """A deviation between counterparty paper and the playbook, M06."""

    __tablename__ = "review_finding"

    matter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("matter.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("document.id", ondelete="SET NULL")
    )
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    their_reference: Mapped[str | None] = mapped_column(String(64))
    clause_absent: Mapped[bool] = mapped_column(Boolean, default=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    clause_category: Mapped[str | None] = mapped_column(String(16))
    clause_version_ref: Mapped[str | None] = mapped_column(String(32))
    their_text: Mapped[str | None] = mapped_column(Text)
    house_position: Mapped[str | None] = mapped_column(Text)
    suggested_redline: Mapped[str | None] = mapped_column(Text)
    required_authority: Mapped[str] = mapped_column(String(24), default="fallback_1")
    matches_preapproved_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    decision: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clearance_rule: Mapped[str | None] = mapped_column(Text)
    edited_text: Mapped[str | None] = mapped_column(Text)
    interaction_id: Mapped[str | None] = mapped_column(String(64))

    round: Mapped[int] = mapped_column(Integer, default=1, index=True)
    """Which pass over their paper raised this.

    Negotiation is rounds. Their draft comes back changed, and the question is
    never "what is wrong with it" but "what did they fix, what is still open,
    and what did they change that nobody asked about". That last one is what a
    reviewer working from a checklist cannot see, so the review is re-run
    against the returned version and the rounds are compared.
    """

    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("review_finding.id", ondelete="SET NULL")
    )
    """The same point, raised again in an earlier round. Set where a finding in
    this round matches one already raised, so a point that survives negotiation
    reads as one argument rather than as a new complaint each time."""

    settled_in_round: Mapped[int | None] = mapped_column(Integer)
    """The round whose paper no longer carries this. Closed by reading the
    returned document rather than by anyone ticking it off, which is the only
    way it stays true when the work happened somewhere else."""

    block_key: Mapped[str | None] = mapped_column(String(64))
    """Which block of their draft this finding is about.

    A finding knows what is wrong. A tracked change needs to know what to
    replace. Without this the accepted wording had nowhere to go, so a review
    ended at a record of decisions while the marked-up draft was retyped by
    hand in the editor.

    Null where the clause is absent altogether, and null where the block could
    not be told from its neighbours. Neither is silently skipped when the
    redline is produced: see services/redline.py.
    """

