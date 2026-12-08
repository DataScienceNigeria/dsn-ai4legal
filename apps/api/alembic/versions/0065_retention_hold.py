"""Retention, legal hold, disposal queue and export file reference.

Revision ID: 0065
Revises: 0064
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0065"
down_revision: str | None = "0064"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _entity_rls(table: str) -> None:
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


def upgrade() -> None:
    op.create_table(
        "legal_hold",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column("object_type", sa.String(16), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("issued_by_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("released_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column("release_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(
            "object_type IN ('matter', 'contract', 'counterparty')",
            name="ck_legal_hold_object_type",
        ),
    )
    op.create_index(
        "ix_legal_hold_object", "legal_hold", ["object_type", "object_id"]
    )
    op.create_index(
        "uq_legal_hold_active_object",
        "legal_hold",
        ["object_type", "object_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    _entity_rls("legal_hold")

    op.create_table(
        "disposal_item",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column("object_type", sa.String(16), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("trigger_date", sa.Date()),
        sa.Column("disposal_due", sa.Date()),
        sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("decided_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_reason", sa.Text()),
        sa.Column("disposed_at", sa.DateTime(timezone=True)),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected', 'disposed')",
            name="ck_disposal_item_status",
        ),
        sa.UniqueConstraint(
            "object_type", "object_id", name="uq_disposal_item_object"
        ),
    )
    _entity_rls("disposal_item")

    op.add_column(
        "retention_policy",
        sa.Column(
            "trigger_event", sa.String(32), nullable=False, server_default="closed"
        ),
    )
    op.create_check_constraint(
        "ck_retention_policy_trigger_event",
        "retention_policy",
        "trigger_event IN ('closed', 'expired', 'created')",
    )

    existing = {
        row[0]
        for row in op.get_bind()
        .execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'export_request'"
            )
        )
        .fetchall()
    }
    if "file_key" not in existing:
        op.add_column("export_request", sa.Column("file_key", sa.String(512)))
    if "expires_at" not in existing:
        op.add_column(
            "export_request", sa.Column("expires_at", sa.DateTime(timezone=True))
        )


def downgrade() -> None:
    op.drop_column("export_request", "expires_at")
    op.drop_column("export_request", "file_key")
    op.drop_constraint(
        "ck_retention_policy_trigger_event", "retention_policy", type_="check"
    )
    op.drop_column("retention_policy", "trigger_event")
    op.drop_table("disposal_item")
    op.drop_table("legal_hold")
