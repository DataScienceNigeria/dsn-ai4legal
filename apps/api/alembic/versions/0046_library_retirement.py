"""Retiring clauses, templates and playbooks.

Delete in the library retires an item rather than erasing it: agreements record
the versions they were built from, so the row stays and can be restored.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

TABLES = ("clause", "template", "playbook")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("retired_at", sa.DateTime(timezone=True)))
        op.add_column(
            table,
            sa.Column(
                "retired_by_id",
                UUID(as_uuid=True),
                sa.ForeignKey("app_user.id", ondelete="SET NULL"),
            ),
        )
        op.add_column(table, sa.Column("retired_reason", sa.String(500)))
        op.create_index(f"ix_{table}_retired_at", table, ["retired_at"])


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(f"ix_{table}_retired_at", table_name=table)
        op.drop_column(table, "retired_reason")
        op.drop_column(table, "retired_by_id")
        op.drop_column(table, "retired_at")
