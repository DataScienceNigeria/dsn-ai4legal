"""Quality review: checklists, sampling selection and findings (track E).

Revision ID: 0069
Revises: 0068
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0069"
down_revision: str | None = "0068"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("quality_checklist", "quality_finding")


def _rls(table: str) -> None:
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO dsnlai_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY {table}_entity_scope ON {table}
        USING (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
        WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
        """
    )


_SEED = [
    (
        "completed",
        "Completed matter check",
        [
            ("correct_party", "Are the parties named correctly and completely?"),
            ("correct_terms", "Do the terms match what was agreed?"),
            ("correct_dates", "Are the key dates correct?"),
            ("approvals_done", "Were the required approvals obtained before signing?"),
            ("file_complete", "Is the executed copy filed and readable?"),
            ("obligations_recorded", "Were the obligations recorded with owners and dates?"),
        ],
    ),
    (
        "generated_document",
        "Generated document check",
        [
            ("template_correct", "Was the approved template used?"),
            ("values_correct", "Do the inserted values match the answers given?"),
            ("parties_correct", "Are the parties correct?"),
            ("dates_correct", "Are the dates correct?"),
            ("no_placeholders", "Are there no empty placeholders left?"),
            ("clauses_checked", "Were clauses checked against the approved position?"),
        ],
    ),
    (
        "ai_output",
        "AI output check",
        [
            ("answer_supported", "Is the output supported by the sources used?"),
            ("no_invented_terms", "Does the output contain no invented terms?"),
            ("legal_review_done", "Did Legal review the output before use?"),
            ("data_class_ok", "Was the data class correct for this use?"),
            ("limitations_noted", "Are any limitations recorded?"),
        ],
    ),
    (
        "executed",
        "Executed contract check",
        [
            ("signed_copy_filed", "Is the signed copy filed?"),
            ("signatories_correct", "Did the correct signatories sign?"),
            ("dates_recorded", "Are the signing and effective dates recorded?"),
            ("metadata_complete", "Is the register metadata complete?"),
            ("obligations_recorded", "Are obligations recorded with owners and dates?"),
            ("counterparty_correct", "Is the counterparty correct?"),
        ],
    ),
]


def upgrade() -> None:
    op.create_table(
        "quality_checklist",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("agreement_type", sa.String(64)),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("items", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.UniqueConstraint(
            "entity", "name", "version", name="uq_quality_checklist_entity_name_version"
        ),
    )
    _rls("quality_checklist")

    op.add_column(
        "quality_sample",
        sa.Column("selection", sa.String(16), nullable=False, server_default="random"),
    )
    op.create_check_constraint(
        "ck_quality_sample_selection",
        "quality_sample",
        "selection IN ('high_risk','random','targeted','auto_issue')",
    )
    op.add_column(
        "quality_sample",
        sa.Column(
            "checklist_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quality_checklist.id", ondelete="SET NULL"),
        ),
    )
    op.add_column(
        "quality_sample",
        sa.Column("answers", postgresql.JSONB(), nullable=False, server_default="{}"),
    )

    op.create_table(
        "quality_finding",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "sample_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quality_sample.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.CheckConstraint("severity IN ('minor','material')", name="ck_quality_finding_severity"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.CheckConstraint(
            "status IN ('open','action_done','verified','closed')", name="ck_quality_finding_status"
        ),
        sa.Column(
            "action_done_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.Column("action_done_at", sa.DateTime(timezone=True)),
        sa.Column(
            "verified_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
    )
    _rls("quality_finding")

    import json

    for entity in ("DSN", "EAI"):
        for stage, name, items in _SEED:
            payload = json.dumps([{"code": c, "question": q} for c, q in items])
            op.execute(
                f"""
                INSERT INTO quality_checklist
                    (id, created_at, updated_at, entity, name, version,
                     agreement_type, stage, items, active)
                VALUES (gen_random_uuid(), now(), now(), '{entity}', '{name}', 1, NULL,
                        '{stage}', '{payload}'::jsonb, true)
                ON CONFLICT (entity, name, version) DO NOTHING
                """
            )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS quality_finding_entity_scope ON quality_finding")
    op.drop_table("quality_finding")
    op.drop_column("quality_sample", "answers")
    op.drop_column("quality_sample", "checklist_id")
    op.drop_constraint("ck_quality_sample_selection", "quality_sample", type_="check")
    op.drop_column("quality_sample", "selection")
    op.execute("DROP POLICY IF EXISTS quality_checklist_entity_scope ON quality_checklist")
    op.drop_table("quality_checklist")
