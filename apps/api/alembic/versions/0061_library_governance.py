"""Library governance: review step, suspension and playbook versions.

Revision ID: 0061
Revises: 0060
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0061"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GOVERNANCE = (
    ("submitted_by_id", "app_user.id"),
    ("reviewed_by_id", "app_user.id"),
    ("published_by_id", "app_user.id"),
    ("suspended_by_id", "app_user.id"),
)


def _uuid(name: str, target: str) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey(target, ondelete="SET NULL")
    )


def _governance_columns() -> list[sa.Column]:
    columns = [_uuid(name, target) for name, target in GOVERNANCE]
    columns += [
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("review_note", sa.Text()),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("suspended_at", sa.DateTime(timezone=True)),
        sa.Column("suspension_reason", sa.Text()),
    ]
    return columns


def upgrade() -> None:
    for table in ("template_version", "clause_version"):
        for column in _governance_columns():
            op.add_column(table, column)

    op.add_column("playbook", _uuid("owner_id", "app_user.id"))
    op.add_column("playbook", sa.Column("source", sa.Text()))
    op.add_column("playbook", sa.Column("review_date", sa.Date()))
    op.add_column(
        "playbook",
        sa.Column("status", sa.String(16), nullable=False, server_default="approved"),
    )
    op.create_table(
        "playbook_version",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "playbook_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("playbook.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        _uuid("owner_id", "app_user.id"),
        sa.Column("source", sa.Text()),
        sa.Column("review_date", sa.Date()),
        sa.Column("entity", sa.String(3), index=True),
        *_governance_columns(),
        sa.UniqueConstraint("playbook_id", "version", name="uq_playbook_version_number"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON playbook_version TO dsnlai_app")
    op.execute("ALTER TABLE playbook_version ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE playbook_version FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY playbook_version_entity_scope ON playbook_version
        USING (dsnlai_bypass() OR entity IS NULL OR entity = ANY (dsnlai_entities()))
        WITH CHECK (dsnlai_bypass() OR entity IS NULL OR entity = ANY (dsnlai_entities()))
        """
    )

    op.execute(
        """
        UPDATE playbook SET status = CASE
            WHEN retired_at IS NOT NULL THEN 'withdrawn'
            WHEN active THEN 'approved'
            ELSE 'draft'
        END
        """
    )
    op.execute(
        """
        INSERT INTO playbook_version (
            id, created_at, updated_at, playbook_id, version, snapshot, status,
            owner_id, source, review_date, entity, published_at
        )
        SELECT
            gen_random_uuid(), now(), now(), p.id, COALESCE(p.version, 1),
            jsonb_build_object(
                'name', p.name,
                'agreement_type', p.agreement_type,
                'entity', p.entity,
                'subtype', p.subtype,
                'version', p.version,
                'required_clauses', p.required_clauses,
                'active', p.active
            ),
            CASE
                WHEN p.retired_at IS NOT NULL THEN 'withdrawn'
                WHEN p.active THEN 'approved'
                ELSE 'draft'
            END,
            p.owner_id, p.source, p.review_date, p.entity,
            CASE WHEN p.active AND p.retired_at IS NULL THEN now() END
        FROM playbook p
        """
    )
    op.add_column("playbook", _uuid("current_version_id", "playbook_version.id"))
    op.execute(
        """
        UPDATE playbook p SET current_version_id = v.id
        FROM playbook_version v
        WHERE v.playbook_id = p.id AND v.version = COALESCE(p.version, 1)
        """
    )

    op.add_column(
        "document", sa.Column("playbook_version_ref", sa.String(64))
    )


def downgrade() -> None:
    op.drop_column("document", "playbook_version_ref")
    op.drop_column("playbook", "current_version_id")
    op.execute("DROP POLICY IF EXISTS playbook_version_entity_scope ON playbook_version")
    op.drop_table("playbook_version")
    op.drop_column("playbook", "status")
    op.drop_column("playbook", "review_date")
    op.drop_column("playbook", "source")
    op.drop_column("playbook", "owner_id")
    names = [c.name for c in _governance_columns()]
    for table in ("clause_version", "template_version"):
        for name in reversed(names):
            op.drop_column(table, name)
