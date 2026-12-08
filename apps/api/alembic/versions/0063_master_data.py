"""Master data: organisation particulars and counterparty verification.

Revision ID: 0063
Revises: 0061
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0063"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = ("track_c",)
depends_on: str | Sequence[str] | None = None


def _shared(table: str) -> None:
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO dsnlai_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_shared ON {table} USING (true) WITH CHECK (true)"
    )


def upgrade() -> None:
    op.add_column("organisation", sa.Column("short_name", sa.String(64)))
    op.add_column(
        "organisation",
        sa.Column(
            "former_names",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    has_address = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'organisation' AND column_name = 'registered_address'"
        )
    ).first()
    if has_address is None:
        op.add_column("organisation", sa.Column("registered_address", sa.Text()))

    op.create_table(
        "organisation_signatory",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "entity_code",
            sa.String(3),
            sa.ForeignKey("organisation.entity_code", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("email", sa.String(255)),
        sa.Column("authority_limit_ngn", sa.Numeric(18, 2)),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.execute(
        """
        INSERT INTO organisation_signatory (
            id, entity_code, name, title, active, created_at, updated_at
        )
        SELECT gen_random_uuid(), entity_code, signatory_name, signatory_title, true, now(), now()
        FROM organisation
        WHERE signatory_name IS NOT NULL AND signatory_title IS NOT NULL
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON organisation_signatory TO dsnlai_app")
    op.execute("ALTER TABLE organisation_signatory ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organisation_signatory FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY organisation_signatory_entity_scope ON organisation_signatory
        USING (dsnlai_bypass() OR entity_code = ANY (dsnlai_entities()))
        WITH CHECK (dsnlai_bypass() OR entity_code = ANY (dsnlai_entities()))
        """
    )

    op.add_column("counterparty", sa.Column("short_name", sa.String(128)))
    op.add_column(
        "counterparty",
        sa.Column(
            "former_names",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    op.add_column(
        "counterparty",
        sa.Column(
            "signatories",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    op.add_column(
        "counterparty",
        sa.Column(
            "verification_status",
            sa.String(16),
            nullable=False,
            server_default="unverified",
        ),
    )
    op.add_column("counterparty", sa.Column("verified_source", sa.String(255)))
    op.add_column("counterparty", sa.Column("verified_on", sa.Date()))
    op.add_column(
        "counterparty",
        sa.Column(
            "verified_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
    )
    op.create_check_constraint(
        "ck_counterparty_verification_status",
        "counterparty",
        "verification_status IN ('unverified', 'verified', 'expired')",
    )

    op.create_table(
        "counterparty_version",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "counterparty_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("counterparty.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("changed_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("counterparty_id", "version", name="uq_counterparty_version"),
    )
    _shared("counterparty_version")

    op.create_table(
        "counterparty_merge_request",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("counterparty.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "target_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("counterparty.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("proposed_by_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("decided_by_id", postgresql.UUID(as_uuid=True)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decision_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_counterparty_merge_request_status",
        ),
    )
    op.create_index(
        "uq_counterparty_merge_pending_source",
        "counterparty_merge_request",
        ["source_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    _shared("counterparty_merge_request")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS counterparty_merge_request")
    op.execute("DROP TABLE IF EXISTS counterparty_version")
    op.execute(
        "ALTER TABLE counterparty DROP CONSTRAINT IF EXISTS ck_counterparty_verification_status"
    )
    for column in (
        "verified_by_id",
        "verified_on",
        "verified_source",
        "verification_status",
        "signatories",
        "former_names",
        "short_name",
    ):
        op.execute(f"ALTER TABLE counterparty DROP COLUMN IF EXISTS {column}")
    op.execute("DROP TABLE IF EXISTS organisation_signatory")
    for column in ("former_names", "short_name"):
        op.execute(f"ALTER TABLE organisation DROP COLUMN IF EXISTS {column}")
