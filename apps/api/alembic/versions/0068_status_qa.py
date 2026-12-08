"""Requester status, metrics and QA sampling (track E).

Revision ID: 0068
Revises: 0061
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0068"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = ("track_e",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("matter", sa.Column("agreed_completion_date", sa.Date()))
    op.add_column(
        "matter",
        sa.Column(
            "agreed_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
    )
    op.add_column("matter", sa.Column("agreed_at", sa.DateTime(timezone=True)))

    op.create_table(
        "completion_date_change",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "matter_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("matter.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column("old_date", sa.Date()),
        sa.Column("new_date", sa.Date()),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "changed_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON completion_date_change TO dsnlai_app")
    op.execute("ALTER TABLE completion_date_change ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE completion_date_change FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY completion_date_change_entity_scope ON completion_date_change
        USING (dsnlai_bypass() OR dsnlai_can_see_matter(matter_id))
        WITH CHECK (dsnlai_bypass() OR dsnlai_can_see_matter(matter_id))
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP POLICY IF EXISTS completion_date_change_entity_scope "
        "ON completion_date_change"
    )
    op.execute("DROP TABLE IF EXISTS completion_date_change")
    op.execute("ALTER TABLE matter DROP COLUMN IF EXISTS agreed_at")
    op.execute("ALTER TABLE matter DROP COLUMN IF EXISTS agreed_by_id")
    op.execute("ALTER TABLE matter DROP COLUMN IF EXISTS agreed_completion_date")
