"""The document review agent, blockers 18, 19 and 20.

A review run and its findings are stored per matter, scoped to the entity and
to the matter's visibility like every other matter-dependent row. Values Legal
has confirmed are kept on the matter, each with the value that was confirmed,
so an edit to the value makes it unconfirmed again. The agent is registered as
a capability so its calls pass through the gateway and are measured.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("generation_review", "generation_finding")


def _user(name: str) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey("app_user.id", ondelete="SET NULL")
    )


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column(
            "matter_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("matter.id", ondelete="CASCADE"),
            index=True,
        ),
    ]


def upgrade() -> None:
    op.add_column(
        "matter",
        sa.Column(
            "confirmed_values",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_table(
        "generation_review",
        *_base(),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document.id", ondelete="CASCADE"),
            index=True,
        ),
        sa.Column("stage", sa.String(8), nullable=False),
        sa.Column("template_reference", sa.String(40)),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("document_hash", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("agent_outcome", sa.String(16), nullable=False),
        sa.Column("agent_error", sa.Text()),
        sa.Column("model", sa.String(80)),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("interaction_id", sa.String(64)),
        sa.Column("finding_count", sa.Integer(), nullable=False, server_default="0"),
        _user("run_by_id"),
        sa.Column("run_by_name", sa.String(255)),
        sa.Column("override_reason", sa.Text()),
        _user("override_by_id"),
        sa.Column("override_by_name", sa.String(255)),
        sa.Column("override_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "generation_finding",
        *_base(),
        sa.Column(
            "review_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("generation_review.id", ondelete="CASCADE"),
            index=True,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document.id", ondelete="CASCADE"),
        ),
        sa.Column("stage", sa.String(8), nullable=False),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("category", sa.String(32), nullable=False, index=True),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("field", sa.String(64)),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("values", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("location", sa.String(255)),
        sa.Column("suggested_fix", sa.Text()),
        sa.Column("fingerprint", sa.String(64), nullable=False, index=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        sa.Column(
            "carried_from_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("generation_finding.id", ondelete="SET NULL"),
        ),
        sa.Column("dismissal_reason", sa.Text()),
        _user("dismissed_by_id"),
        sa.Column("dismissed_by_name", sa.String(255)),
        sa.Column("dismissed_at", sa.DateTime(timezone=True)),
    )

    for table in TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO dsnlai_app")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_entity_scope ON {table}
            USING (
                dsnlai_bypass() OR (
                    entity = ANY (dsnlai_entities())
                    AND dsnlai_can_see_matter(matter_id)
                )
            )
            WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
            """
        )

    op.execute(
        """
        INSERT INTO capability (
            id, created_at, updated_at, code, name, module, purpose, owner_id,
            max_data_class, tier_ceiling, human_requirement, confirming_role,
            state, disabled_for_types, metric_name, gate_expression,
            gate_threshold, gate_enforced, prompt_reference, tools_allowed
        )
        SELECT
            gen_random_uuid(), now(), now(),
            'document_review_agent', 'Document review agent', 'M04',
            'Checks the values a template will be filled with, and the filled document, '
            'for unusable values, conflicts between sources and leftover drafting material. '
            'It reports findings only and never writes contract text.',
            (SELECT owner_id FROM capability WHERE code = 'clause_retrieval_answer'),
            'confidential', 'tier_4',
            'Every finding is fixed or dismissed by Legal with a reason before generation, '
            'approval or signature.',
            'counsel', 'enabled', '[]'::jsonb,
            'Dismissal rate per finding type', 'measured from dismissals, not gated',
            NULL, false, 'prompts/document_review_agent@v1', '[]'::jsonb
        WHERE NOT EXISTS (SELECT 1 FROM capability WHERE code = 'document_review_agent')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM capability WHERE code = 'document_review_agent'")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_entity_scope ON {table}")
        op.drop_table(table)
    op.drop_column("matter", "confirmed_values")
