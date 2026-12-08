"""Review fixes for items 31 to 35: hold scope, matter-aware RLS, audit digest version.

Revision ID: 0072
Revises: 0071
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0072"
down_revision: str | Sequence[str] | None = "0071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITY = "dsnlai_bypass() OR entity = ANY (dsnlai_entities())"

MATTER_OBJECT = "object_type <> 'matter' OR dsnlai_can_see_matter(object_id)"

MATTER_AWARE = {
    "legal_hold": MATTER_OBJECT,
    "disposal_item": MATTER_OBJECT,
    "export_request": (
        "record_class <> 'matter_export' OR NOT (scope ? 'matter_id') "
        "OR dsnlai_can_see_matter((scope->>'matter_id')::uuid)"
    ),
}

HOLD_ACTIVE = """
CREATE OR REPLACE FUNCTION dsnlai_hold_active(p_type text, p_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM legal_hold h
        WHERE h.object_type = p_type
          AND h.object_id = p_id
          AND h.released_at IS NULL
    )
$$
"""

REASSIGN = """
CREATE OR REPLACE FUNCTION dsnlai_reassign_counterparty(p_source uuid, p_target uuid)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    moved integer := 0;
    n integer;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM counterparty WHERE id = p_source AND merged_into_id = p_target
    ) THEN
        RAISE EXCEPTION 'counterparty % is not merged into %', p_source, p_target;
    END IF;
    UPDATE matter SET counterparty_id = p_target WHERE counterparty_id = p_source;
    GET DIAGNOSTICS n = ROW_COUNT;
    moved := moved + n;
    UPDATE contract SET counterparty_id = p_target WHERE counterparty_id = p_source;
    GET DIAGNOSTICS n = ROW_COUNT;
    moved := moved + n;
    RETURN moved;
END
$$
"""


def _policy(table: str, expression: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {table}_entity_scope ON {table}")
    op.execute(
        f"CREATE POLICY {table}_entity_scope ON {table} "
        f"USING ({expression}) WITH CHECK ({expression})"
    )


def upgrade() -> None:
    op.drop_index("uq_legal_hold_active_object", table_name="legal_hold")
    op.create_index(
        "uq_legal_hold_active_object",
        "legal_hold",
        ["entity", "object_type", "object_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.execute(HOLD_ACTIVE)
    op.execute("REVOKE ALL ON FUNCTION dsnlai_hold_active(text, uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION dsnlai_hold_active(text, uuid) TO dsnlai_app")
    op.execute(REASSIGN)
    op.execute("REVOKE ALL ON FUNCTION dsnlai_reassign_counterparty(uuid, uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION dsnlai_reassign_counterparty(uuid, uuid) TO dsnlai_app"
    )
    for table, extra in MATTER_AWARE.items():
        _policy(table, f"dsnlai_bypass() OR (entity = ANY (dsnlai_entities()) AND ({extra}))")
    op.add_column("audit_event", sa.Column("digest_version", sa.SmallInteger()))


def downgrade() -> None:
    op.drop_column("audit_event", "digest_version")
    for table in MATTER_AWARE:
        _policy(table, ENTITY)
    op.execute("DROP FUNCTION IF EXISTS dsnlai_reassign_counterparty(uuid, uuid)")
    op.execute("DROP FUNCTION IF EXISTS dsnlai_hold_active(text, uuid)")
    op.drop_index("uq_legal_hold_active_object", table_name="legal_hold")
    op.create_index(
        "uq_legal_hold_active_object",
        "legal_hold",
        ["object_type", "object_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
