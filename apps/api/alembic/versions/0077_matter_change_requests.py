"""Changes a requester asks for on an accepted matter, and raising again.

Revision ID: 0077
Revises: 0076
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0077"
down_revision: str | Sequence[str] | None = "0076"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "matter_change_request",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("entity", sa.String(3), nullable=False),
        sa.Column("reference", sa.String(32), nullable=False),
        sa.Column(
            "matter_id", UUID, sa.ForeignKey("matter.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "request_id", UUID, sa.ForeignKey("request.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("proposed_change", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("response", sa.Text),
        sa.Column(
            "requested_by_id",
            UUID,
            sa.ForeignKey("app_user.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("decided_by_id", UUID, sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'declined', 'withdrawn')",
            name="matter_change_request_status",
        ),
    )
    op.create_index(
        "ix_matter_change_request_reference", "matter_change_request", ["reference"], unique=True
    )
    for column in ("entity", "matter_id", "request_id"):
        op.create_index(f"ix_matter_change_request_{column}", "matter_change_request", [column])
    op.create_index(
        "uq_matter_change_request_open",
        "matter_change_request",
        ["matter_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.execute("REVOKE ALL ON matter_change_request FROM dsnlai_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON matter_change_request TO dsnlai_app")
    op.execute("ALTER TABLE matter_change_request ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE matter_change_request FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY matter_change_request_scope ON matter_change_request
        USING (
            dsnlai_bypass()
            OR (entity = ANY (dsnlai_entities()) AND dsnlai_can_see_matter(matter_id))
        )
        WITH CHECK (
            dsnlai_bypass()
            OR (entity = ANY (dsnlai_entities()) AND dsnlai_can_see_matter(matter_id))
        )
        """
    )
    op.add_column(
        "request",
        sa.Column("raised_from_id", UUID, sa.ForeignKey("request.id", ondelete="SET NULL")),
    )


def downgrade() -> None:
    op.drop_column("request", "raised_from_id")
    op.drop_table("matter_change_request")
