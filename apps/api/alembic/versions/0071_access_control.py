"""Access control, item 30: entity-scoped reads, delegation expiry, emergency access.

Revision ID: 0071
Revises: 0070
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0071"
down_revision: str | Sequence[str] | None = "0070"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAFF = "ARRAY['counsel','head_of_legal','admin','auditor','management']"

SCOPED = {
    "ai_interaction": (
        "dsnlai_bypass() OR (entity = ANY (dsnlai_entities()) "
        "AND (matter_id IS NULL OR dsnlai_can_see_matter(matter_id)))",
        "dsnlai_bypass() OR entity = ANY (dsnlai_entities())",
    ),
    "attachment": (
        "dsnlai_bypass() OR EXISTS (SELECT 1 FROM request r WHERE r.id = attachment.request_id) "
        "OR EXISTS (SELECT 1 FROM communication c WHERE c.id = attachment.communication_id)",
        None,
    ),
    "extracted_value": (
        "dsnlai_bypass() "
        "OR EXISTS (SELECT 1 FROM document d WHERE d.id = extracted_value.document_id) "
        "OR EXISTS (SELECT 1 FROM communication c WHERE c.id = extracted_value.communication_id)",
        None,
    ),
    "clause_variant": (
        "dsnlai_bypass() OR entity_scope = 'BOTH' OR entity_scope = ANY (dsnlai_entities())",
        None,
    ),
    "clause_precedent": (
        "dsnlai_bypass() OR entity_scope = 'BOTH' OR entity_scope = ANY (dsnlai_entities())",
        None,
    ),
    "golden_set": (f"dsnlai_bypass() OR dsnlai_roles() && {STAFF}", None),
    "golden_case": (f"dsnlai_bypass() OR dsnlai_roles() && {STAFF}", None),
}

AUDIT_READ = (
    "dsnlai_bypass() OR actor_id = dsnlai_current_user() OR ("
    "(entity IS NULL OR entity = ANY (dsnlai_entities())) "
    "AND (matter_id IS NULL OR dsnlai_can_see_matter(matter_id)))"
)

NAMED_ON_BEFORE = """
CREATE OR REPLACE FUNCTION dsnlai_named_on(p_matter uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM matter_access ma
        WHERE ma.matter_id = p_matter
          AND ma.user_id = dsnlai_current_user()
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
    ) OR EXISTS (
        SELECT 1 FROM emergency_access ea
        WHERE ea.matter_id = p_matter
          AND ea.user_id = dsnlai_current_user()
          AND ea.revoked_at IS NULL
          AND ea.expires_at > now()
    )
$$
"""

AUDIT_HEAD = """
CREATE OR REPLACE FUNCTION dsnlai_audit_head() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
SET row_security = off AS $$
    SELECT digest FROM audit_event ORDER BY sequence DESC LIMIT 1
$$
"""


def upgrade() -> None:
    for table, (using, check) in SCOPED.items():
        op.execute(f"DROP POLICY IF EXISTS {table}_shared ON {table}")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO dsnlai_app")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_entity_scope ON {table} "
            f"USING ({using}) WITH CHECK ({check or using})"
        )

    op.execute("DROP POLICY IF EXISTS audit_event_read ON audit_event")
    op.execute(f"CREATE POLICY audit_event_read ON audit_event FOR SELECT USING ({AUDIT_READ})")
    op.execute(AUDIT_HEAD)
    op.execute("GRANT EXECUTE ON FUNCTION dsnlai_audit_head() TO dsnlai_app")

    op.add_column("app_user", sa.Column("delegate_until", sa.DateTime(timezone=True)))
    op.execute(
        "UPDATE app_user SET delegate_id = NULL "
        "WHERE delegate_id IS NOT NULL AND delegate_until IS NULL"
    )
    op.create_check_constraint(
        "ck_app_user_delegate_has_end",
        "app_user",
        "delegate_id IS NULL OR delegate_until IS NOT NULL",
    )

    op.create_table(
        "emergency_access",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("entity", sa.String(3), nullable=False, index=True),
        sa.Column(
            "matter_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("matter.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "granted_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("app_user.id"),
            nullable=False,
        ),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("app_user.id")),
        sa.Column("revoke_reason", sa.Text),
        sa.CheckConstraint("char_length(reason) BETWEEN 20 AND 2000", name="ck_emergency_reason"),
        sa.CheckConstraint(
            "expires_at <= created_at + interval '24 hours'", name="ck_emergency_max_24h"
        ),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON emergency_access TO dsnlai_app")
    op.execute("ALTER TABLE emergency_access ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE emergency_access FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY emergency_access_entity_scope ON emergency_access "
        "USING (dsnlai_bypass() OR entity = ANY (dsnlai_entities())) "
        "WITH CHECK (dsnlai_bypass() OR entity = ANY (dsnlai_entities()))"
    )
    op.execute(NAMED_ON_AFTER)


def downgrade() -> None:
    op.execute(NAMED_ON_BEFORE)
    op.drop_table("emergency_access")
    op.drop_constraint("ck_app_user_delegate_has_end", "app_user", type_="check")
    op.drop_column("app_user", "delegate_until")

    op.execute("DROP FUNCTION IF EXISTS dsnlai_audit_head()")
    op.execute("DROP POLICY IF EXISTS audit_event_read ON audit_event")
    op.execute("CREATE POLICY audit_event_read ON audit_event FOR SELECT USING (true)")

    for table in SCOPED:
        op.execute(f"DROP POLICY IF EXISTS {table}_entity_scope ON {table}")
        op.execute(f"CREATE POLICY {table}_shared ON {table} USING (true) WITH CHECK (true)")
        if table in ("golden_set", "golden_case"):
            op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
