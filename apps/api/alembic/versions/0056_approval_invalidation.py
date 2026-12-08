"""Post-approval changes invalidate approval, blocker 21.

A document_change row records what differed between the last approved version
and a version pulled after it: the paragraphs that changed, whether every
difference is punctuation, spacing or case only, the review agent's summary
and any non-material carry-over Head of Legal recorded. Approvals keep who
invalidated them, when, what they were before, and where a carried-over row
came from. A post-generation review keeps a fingerprint of the matter values
it compared, so a later edit to one of them makes the review stale.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str, target: str, ondelete: str = "SET NULL", **kw) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey(target, ondelete=ondelete), **kw
    )


def upgrade() -> None:
    op.create_table(
        "document_change",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        _uuid("matter_id", "matter.id", "CASCADE", nullable=False, index=True),
        _uuid("from_document_id", "document.id", "CASCADE", nullable=False),
        _uuid("to_document_id", "document.id", "CASCADE", nullable=False, index=True),
        sa.Column("from_version", sa.Integer(), nullable=False),
        sa.Column("to_version", sa.Integer(), nullable=False),
        sa.Column("from_hash", sa.String(64), nullable=False),
        sa.Column("to_hash", sa.String(64), nullable=False),
        sa.Column("trigger", sa.String(32), nullable=False),
        sa.Column("paragraphs", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("material_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("trivial_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("only_trivial", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("approvals_invalidated", sa.Integer(), nullable=False, server_default="0"),
        _uuid("created_by_id", "app_user.id"),
        sa.Column("created_by_name", sa.String(255)),
        sa.Column("carry_reason", sa.Text()),
        _uuid("carried_by_id", "app_user.id"),
        sa.Column("carried_by_name", sa.String(255)),
        sa.Column("carried_at", sa.DateTime(timezone=True)),
        sa.Column("summary_status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("summary", sa.Text()),
        sa.Column("summary_points", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("summary_error", sa.Text()),
        sa.Column("summary_model", sa.String(80)),
        sa.Column("summary_prompt_version", sa.String(40)),
        sa.Column("summary_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary_interaction_id", sa.String(64)),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON document_change TO dsnlai_app")
    op.execute("ALTER TABLE document_change ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_change FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY document_change_entity_scope ON document_change
        USING (
            dsnlai_bypass() OR (
                entity = ANY (dsnlai_entities())
                AND dsnlai_can_see_matter(matter_id)
            )
        )
        WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
        """
    )

    op.add_column("approval", sa.Column("decision_before_invalidation", sa.String(16)))
    op.add_column("approval", sa.Column("invalidated_at", sa.DateTime(timezone=True)))
    op.add_column("approval", sa.Column("invalidated_by_name", sa.String(255)))
    op.add_column("approval", _uuid("invalidated_by_change_id", "document_change.id", index=True))
    op.add_column("approval", _uuid("carried_from_id", "approval.id"))
    op.add_column("approval", sa.Column("carry_reason", sa.Text()))
    op.add_column("approval", sa.Column("carried_by_name", sa.String(255)))
    op.add_column("approval", sa.Column("carried_at", sa.DateTime(timezone=True)))
    op.add_column("generation_review", sa.Column("values_hash", sa.String(64)))


def downgrade() -> None:
    op.drop_column("generation_review", "values_hash")
    for column in (
        "carried_at",
        "carried_by_name",
        "carry_reason",
        "carried_from_id",
        "invalidated_by_change_id",
        "invalidated_by_name",
        "invalidated_at",
        "decision_before_invalidation",
    ):
        op.drop_column("approval", column)
    op.execute("DROP POLICY IF EXISTS document_change_entity_scope ON document_change")
    op.drop_table("document_change")
