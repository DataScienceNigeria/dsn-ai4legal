"""Audit history and AI governance (track D).

Adds nullable context columns to audit_event. The digest covers a fixed set of
fields and does not include these columns, so existing rows keep verifying.
No foreign key on matter_id: matters must never be blocked by audit rows.

Revision ID: 0066
Revises: 0061
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0066"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = ("track_d",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audit_event", sa.Column("actor_role", sa.String(32), nullable=True))
    op.add_column("audit_event", sa.Column("reason", sa.Text(), nullable=True))
    op.add_column("audit_event", sa.Column("related_type", sa.String(32), nullable=True))
    op.add_column("audit_event", sa.Column("related_id", sa.String(64), nullable=True))
    op.add_column(
        "audit_event",
        sa.Column("matter_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_audit_event_matter_id", "audit_event", ["matter_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    indexes = {index["name"] for index in inspector.get_indexes("audit_event")}
    if "ix_audit_event_matter_id" in indexes:
        op.drop_index("ix_audit_event_matter_id", table_name="audit_event")
    columns = {column["name"] for column in inspector.get_columns("audit_event")}
    for name in ("matter_id", "related_id", "related_type", "reason", "actor_role"):
        if name in columns:
            op.drop_column("audit_event", name)
