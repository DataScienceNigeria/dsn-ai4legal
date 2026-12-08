"""Request drafts.

Revision ID: 0058
Revises: 0057
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "request_draft",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity", sa.String(3), nullable=False),
        sa.Column("request_type_code", sa.String(64), nullable=False),
        sa.Column("answers", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("section", sa.String(64)),
        sa.UniqueConstraint(
            "user_id", "entity", "request_type_code", name="uq_request_draft_user_type"
        ),
    )
    op.create_index("ix_request_draft_user_id", "request_draft", ["user_id"])
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON request_draft TO dsnlai_app")
    op.execute("ALTER TABLE request_draft ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE request_draft FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY request_draft_owner ON request_draft
        USING (
            dsnlai_bypass()
            OR (entity = ANY (dsnlai_entities()) AND user_id = dsnlai_current_user())
        )
        WITH CHECK (
            dsnlai_bypass()
            OR (entity = ANY (dsnlai_entities()) AND user_id = dsnlai_current_user())
        )
        """
    )


def downgrade() -> None:
    op.drop_table("request_draft")
