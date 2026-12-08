"""Counterparty paper review route, blocker 22.

Every document carries a side, counterparty or DSN. A DSN revision records
the counterparty version it marks up, and a copy sent to the counterparty is
recorded against the version. The matter keeps the playbook triage proposed
and the one Legal confirmed. markup_response and markup_outcome hold what the
agent proposed the counterparty did with each DSN markup, and what Legal
confirmed.

Revision ID: 0057
Revises: 0056
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("markup_response", "markup_outcome")


def _uuid(name: str, target: str, ondelete: str = "SET NULL", **kw) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey(target, ondelete=ondelete), **kw
    )


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        _uuid("matter_id", "matter.id", "CASCADE", index=True),
    ]


def upgrade() -> None:
    op.add_column(
        "document", sa.Column("side", sa.String(16), nullable=False, server_default="dsn")
    )
    op.execute("UPDATE document SET side = 'counterparty' WHERE document_type = 'counterparty'")
    op.add_column("document", _uuid("revises_document_id", "document.id"))
    op.create_index("ix_document_revises_document_id", "document", ["revises_document_id"])
    op.add_column("document", sa.Column("sent_at", sa.DateTime(timezone=True)))
    op.add_column("document", _uuid("sent_by_id", "app_user.id"))
    op.add_column("document", sa.Column("sent_how", sa.String(16)))

    op.add_column("matter", _uuid("proposed_playbook_id", "playbook.id"))
    op.add_column("matter", _uuid("review_playbook_id", "playbook.id"))
    op.add_column("matter", sa.Column("playbook_change_reason", sa.String(500)))

    op.create_table(
        "markup_response",
        *_base(),
        _uuid("revision_document_id", "document.id", "CASCADE", nullable=False, index=True),
        _uuid("response_document_id", "document.id", "CASCADE", nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("model", sa.String(80)),
        sa.Column("prompt_version", sa.String(40), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("interaction_id", sa.String(64)),
        _uuid("run_by_id", "app_user.id"),
    )
    op.create_table(
        "markup_outcome",
        *_base(),
        _uuid("response_id", "markup_response.id", "CASCADE", nullable=False, index=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("location", sa.String(255)),
        sa.Column("before_text", sa.Text()),
        sa.Column("dsn_text", sa.Text()),
        sa.Column("their_text", sa.Text()),
        sa.Column("proposed", sa.String(16), nullable=False),
        sa.Column("rationale", sa.Text()),
        sa.Column("confirmed", sa.String(16)),
        _uuid("confirmed_by_id", "app_user.id"),
        sa.Column("confirmed_by_name", sa.String(255)),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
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
            'markup_response_agent', 'Markup response agent', 'M06',
            'Reads the counterparty''s returned version against each DSN markup and proposes '
            'whether they accepted, rejected or reworded it. It never changes a document.',
            (SELECT owner_id FROM capability WHERE code = 'clause_retrieval_answer'),
            'confidential', 'tier_4',
            'Every item stays Proposed until Legal confirms it.',
            'counsel', 'enabled', '[]'::jsonb,
            'Confirmation rate per outcome', 'measured from confirmations, not gated',
            NULL, false, 'prompts/markup_response_agent@v1', '[]'::jsonb
        WHERE NOT EXISTS (SELECT 1 FROM capability WHERE code = 'markup_response_agent')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM capability WHERE code = 'markup_response_agent'")
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY IF EXISTS {table}_entity_scope ON {table}")
        op.drop_table(table)
    op.drop_column("matter", "playbook_change_reason")
    op.drop_column("matter", "review_playbook_id")
    op.drop_column("matter", "proposed_playbook_id")
    op.drop_column("document", "sent_how")
    op.drop_column("document", "sent_by_id")
    op.drop_column("document", "sent_at")
    op.drop_index("ix_document_revises_document_id", table_name="document")
    op.drop_column("document", "revises_document_id")
    op.drop_column("document", "side")
