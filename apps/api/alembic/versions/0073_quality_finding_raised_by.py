"""Quality findings record who raised them, so verification is barred for that reviewer.

Revision ID: 0073
Revises: 0072
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0073"
down_revision: str | Sequence[str] | None = "0072"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "quality_finding",
        sa.Column(
            "raised_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.execute(
        "UPDATE quality_finding f SET raised_by_id = s.reviewer_id "
        "FROM quality_sample s WHERE s.id = f.sample_id AND f.raised_by_id IS NULL"
    )


def downgrade() -> None:
    op.drop_column("quality_finding", "raised_by_id")
