"""Revised role matrix: recorded delegation, ending sessions, consultant expiry,
signing delegation and audit engagements.

Revision ID: 0074
Revises: 0073
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0074"
down_revision: str | Sequence[str] | None = "0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMED_ON_BEFORE = """
CREATE OR REPLACE FUNCTION dsnlai_named_on(p_matter uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM matter_access ma
        WHERE ma.matter_id = p_matter
          AND ma.user_id = dsnlai_current_user()
    ) OR EXISTS (
        SELECT 1 FROM emergency_access ea
        WHERE ea.matter_id = p_matter
          AND ea.user_id = dsnlai_current_user()
          AND ea.revoked_at IS NULL
          AND ea.expires_at > now()
    )
$$
"""

NAMED_ON_AFTER = """
CREATE OR REPLACE FUNCTION dsnlai_named_on(p_matter uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM matter_access ma
        WHERE ma.matter_id = p_matter
          AND ma.user_id = dsnlai_current_user()
          AND ma.revoked_at IS NULL
          AND (ma.expires_at IS NULL OR ma.expires_at > now())
    ) OR EXISTS (
        SELECT 1 FROM emergency_access ea
        WHERE ea.matter_id = p_matter
          AND ea.user_id = dsnlai_current_user()
          AND ea.revoked_at IS NULL
          AND ea.expires_at > now()
    ) OR EXISTS (
        SELECT 1 FROM signing_delegation sd
        WHERE sd.matter_id = p_matter
          AND sd.delegate_id = dsnlai_current_user()
          AND sd.revoked_at IS NULL
          AND sd.expires_at > now()
    ) OR EXISTS (
        SELECT 1 FROM audit_engagement ae
        WHERE p_matter = ANY (ae.matter_ids)
          AND ae.includes_restricted
          AND ae.auditor_id = dsnlai_current_user()
          AND ae.revoked_at IS NULL
          AND ae.expires_at > now()
    )
$$
"""

ENTITY_POLICY = (
    "USING (dsnlai_bypass() OR entity = ANY (dsnlai_entities())) "
    "WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))"
)


def _user(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey("app_user.id"), nullable=nullable
    )


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
    ]


def _scoped(table: str) -> None:
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO dsnlai_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY {table}_entity_scope ON {table} {ENTITY_POLICY}")


def upgrade() -> None:
    op.add_column("app_user", sa.Column("delegate_reason", sa.String(500)))
    op.add_column(
        "app_user",
        sa.Column(
            "delegate_granted_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id", ondelete="SET NULL"),
        ),
    )
    op.add_column("app_user", sa.Column("sessions_revoked_at", sa.DateTime(timezone=True)))

    op.add_column("matter_access", sa.Column("reason", sa.String(500)))
    op.add_column("matter_access", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("matter_access", sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.execute(
        """
        UPDATE matter_access ma
        SET revoked_at = now()
        FROM app_user u
        WHERE u.id = ma.user_id
          AND 'consultant' = ANY (u.roles)
          AND NOT EXISTS (
              SELECT 1 FROM consultant_review cr
              WHERE cr.matter_id = ma.matter_id
                AND cr.consultant_id = ma.user_id
                AND cr.status <> 'assessed'
          )
        """
    )

    op.create_table(
        "signing_delegation",
        *_stamps(),
        sa.Column(
            "matter_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("matter.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("document_hash", sa.String(128), nullable=False),
        _user("delegate_id", nullable=False),
        _user("granted_by_id", nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _user("revoked_by_id"),
        sa.Column("revoke_reason", sa.Text),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 10 AND 500", name="ck_signing_delegation_reason"
        ),
        sa.CheckConstraint("delegate_id <> granted_by_id", name="ck_signing_delegation_not_self"),
    )
    op.create_index("ix_signing_delegation_delegate_id", "signing_delegation", ["delegate_id"])
    _scoped("signing_delegation")

    op.create_table(
        "audit_engagement",
        *_stamps(),
        _user("auditor_id", nullable=False),
        _user("granted_by_id", nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("period_from", sa.Date, nullable=False),
        sa.Column("period_to", sa.Date, nullable=False),
        sa.Column(
            "matter_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("includes_restricted", sa.Boolean, server_default="false", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        _user("revoked_by_id"),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 10 AND 500", name="ck_audit_engagement_reason"
        ),
        sa.CheckConstraint("period_from <= period_to", name="ck_audit_engagement_period"),
    )
    op.create_index("ix_audit_engagement_auditor_id", "audit_engagement", ["auditor_id"])
    _scoped("audit_engagement")

    op.execute(NAMED_ON_AFTER)


def downgrade() -> None:
    op.execute(NAMED_ON_BEFORE)
    op.drop_table("audit_engagement")
    op.drop_table("signing_delegation")
    op.drop_column("matter_access", "revoked_at")
    op.drop_column("matter_access", "expires_at")
    op.drop_column("matter_access", "reason")
    op.drop_column("app_user", "sessions_revoked_at")
    op.drop_column("app_user", "delegate_granted_by_id")
    op.drop_column("app_user", "delegate_reason")
