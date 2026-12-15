"""Versions of a request edited before acceptance, and files it replaced.

Revision ID: 0076
Revises: 0075
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0076"
down_revision: str | Sequence[str] | None = "0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "request", sa.Column("revision", sa.Integer, nullable=False, server_default="1")
    )
    op.add_column(
        "request",
        sa.Column("edit_conflicts", postgresql.JSONB, nullable=False, server_default="[]"),
    )
    op.add_column("attachment", sa.Column("replaced_at", sa.DateTime(timezone=True)))
    op.create_table(
        "request_version",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "request_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("request.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity", sa.String(3), nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("answers", postgresql.JSONB, nullable=False),
        sa.Column("files", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.UniqueConstraint("request_id", "number", name="uq_request_version_number"),
    )
    op.create_index("ix_request_version_entity", "request_version", ["entity"])
    op.execute("REVOKE ALL ON request_version FROM dsnlai_app")
    op.execute("GRANT SELECT, INSERT ON request_version TO dsnlai_app")
    op.execute("ALTER TABLE request_version ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE request_version FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY request_version_entity_scope ON request_version
        USING (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
        WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))
        """
    )


def downgrade() -> None:
    op.drop_table("request_version")
    op.drop_column("attachment", "replaced_at")
    op.drop_column("request", "edit_conflicts")
    op.drop_column("request", "revision")
