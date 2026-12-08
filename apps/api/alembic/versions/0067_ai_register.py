"""AI register fields and AI proposal acceptance (track D).

Revision ID: 0067
Revises: 0066
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0067"
down_revision: str | None = "0066"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("capability", sa.Column("provider", sa.String(64), nullable=True))
    op.add_column("capability", sa.Column("model", sa.String(128), nullable=True))
    op.add_column("capability", sa.Column("region", sa.String(64), nullable=True))
    op.add_column("capability", sa.Column("retention", sa.Text(), nullable=True))
    op.add_column("capability", sa.Column("approved_use", sa.Text(), nullable=True))
    op.add_column("capability", sa.Column("permitted_data", sa.Text(), nullable=True))
    op.add_column("capability", sa.Column("reviewer_role", sa.String(32), nullable=True))
    op.add_column("capability", sa.Column("last_reviewed_on", sa.Date(), nullable=True))

    op.execute(
        """
        UPDATE capability
        SET provider = 'openai',
            model = 'gpt-5',
            region = 'Provider default, not pinned',
            retention = 'Zero retention requested'
        WHERE max_data_class <> 'restricted'
        """
    )
    op.execute(
        """
        UPDATE capability
        SET provider = 'self_hosted',
            model = 'local-open-weights',
            region = 'On premises',
            retention = 'Zero retention requested'
        WHERE max_data_class = 'restricted'
        """
    )

    op.add_column(
        "document",
        sa.Column("ai_proposed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "document",
        sa.Column(
            "accepted_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "document",
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("document", "accepted_at")
    op.drop_column("document", "accepted_by_id")
    op.drop_column("document", "ai_proposed")
    op.drop_column("capability", "last_reviewed_on")
    op.drop_column("capability", "reviewer_role")
    op.drop_column("capability", "permitted_data")
    op.drop_column("capability", "approved_use")
    op.drop_column("capability", "retention")
    op.drop_column("capability", "region")
    op.drop_column("capability", "model")
    op.drop_column("capability", "provider")
