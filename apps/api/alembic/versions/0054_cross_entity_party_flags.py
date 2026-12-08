"""Notification settling needs a target, and party edits flag every entity.

``dsnlai_resolve_notifications`` with neither a target nor a section settled
every outstanding notification of the given kinds in the caller's entities. The
service layer refused that call, but the function did not, so it now refuses it
too.

A counterparty is shared by both entities, but the drafts that name it are not.
Flagging ran under the editor's row-level security, so a lawyer who works for
one entity changed the register without flagging the other entity's drafts or
invalidating the approvals on them. Two narrow functions run as the owner: one
reports the drafts a change would touch in every entity, and one flags them,
invalidates their live approvals, settles the approval notifications and tells
the owners of matters in the entities the editor does not work for.

Revision ID: 0054
Revises: 0053
"""

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

CLOSED_STATES = (
    "('executed', 'active', 'amended', 'expired', 'terminated', 'archived', "
    "'closed_without_matter')"
)

RESOLVE_SIGNATURE = "dsnlai_resolve_notifications(uuid, text[], text)"
IMPACT_SIGNATURE = "dsnlai_party_draft_impact(uuid)"
FLAG_SIGNATURE = "dsnlai_flag_party_drafts(uuid, jsonb, text)"


def _resolve(guard: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION dsnlai_resolve_notifications(
            p_target uuid, p_kinds text[], p_section text
        ) RETURNS integer
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            WITH settled AS (
                UPDATE notification SET resolved_at = now(), updated_at = now()
                WHERE action_required AND resolved_at IS NULL
                    AND kind = ANY (p_kinds)
                    AND (p_target IS NULL OR target_id = p_target)
                    AND (p_section IS NULL OR section = p_section){guard}
                    AND entity = ANY (dsnlai_entities())
                RETURNING 1
            )
            SELECT count(*)::integer FROM settled
        $$
        """


CURRENT_DRAFTS = f"""
    SELECT m.id AS matter_id, m.number, m.entity, m.responsible_lawyer_id,
        d.id AS document_id, d.content_hash,
        dsnlai_can_see_matter(m.id) AS visible
    FROM matter m
    LEFT JOIN LATERAL (
        SELECT doc.id, doc.content_hash FROM document doc
        WHERE doc.matter_id = m.id
            AND doc.document_type IN ('draft', 'redline')
            AND NOT doc.immutable
        ORDER BY doc.version DESC, doc.created_at DESC
        LIMIT 1
    ) d ON true
    WHERE m.counterparty_id = p_counterparty
        AND m.status NOT IN {CLOSED_STATES}
"""


def upgrade() -> None:
    op.execute(_resolve("\n          AND (p_target IS NOT NULL OR p_section IS NOT NULL)"))
    op.execute(f"REVOKE ALL ON FUNCTION {RESOLVE_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RESOLVE_SIGNATURE} TO dsnlai_app")

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION dsnlai_party_draft_impact(p_counterparty uuid)
        RETURNS TABLE (number text, has_draft boolean, approvals integer, visible boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT c.number::text, c.document_id IS NOT NULL,
                (SELECT count(*)::integer FROM approval a
                 WHERE a.matter_id = c.matter_id
                     AND a.document_hash = c.content_hash
                     AND a.decision IN ('pending', 'approved')),
                c.visible
            FROM ({CURRENT_DRAFTS}) c
            WHERE dsnlai_bypass() OR cardinality(dsnlai_entities()) > 0
        $$
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION dsnlai_flag_party_drafts(
            p_counterparty uuid, p_flag jsonb, p_reason text
        ) RETURNS TABLE (matter_id uuid, number text, entity text, approvals integer,
            visible boolean)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $$
        #variable_conflict use_column
        DECLARE
            draft record;
            settled uuid[];
        BEGIN
            IF NOT dsnlai_bypass() AND cardinality(dsnlai_entities()) = 0 THEN
                RETURN;
            END IF;
            FOR draft IN
                SELECT * FROM ({CURRENT_DRAFTS}) c WHERE c.document_id IS NOT NULL
            LOOP
                UPDATE document SET party_details_changed = p_flag,
                    party_details_cleared = NULL, updated_at = now()
                WHERE id = draft.document_id;

                WITH changed AS (
                    UPDATE approval a SET decision = 'invalidated',
                        invalidated_by_event = left(p_reason, 255), updated_at = now()
                    WHERE a.matter_id = draft.matter_id
                        AND a.document_hash = draft.content_hash
                        AND a.decision IN ('pending', 'approved')
                    RETURNING a.id
                )
                SELECT coalesce(array_agg(id), ARRAY[]::uuid[]) INTO settled FROM changed;

                UPDATE notification SET resolved_at = now(), updated_at = now()
                WHERE action_required AND resolved_at IS NULL
                    AND kind = 'approval_waiting' AND entity = draft.entity
                    AND section = ANY (
                        SELECT 'approval-' || s FROM unnest(settled) AS s
                    );

                IF NOT dsnlai_bypass() AND NOT draft.entity = ANY (dsnlai_entities())
                    AND draft.responsible_lawyer_id IS NOT NULL THEN
                    INSERT INTO notification (
                        id, created_at, updated_at, recipient_id, entity, kind, title,
                        body, href, reference, matter_id, target_type, target_id
                    ) VALUES (
                        gen_random_uuid(), now(), now(), draft.responsible_lawyer_id,
                        draft.entity, 'party_details_changed',
                        left('Counterparty details changed on ' || draft.number, 255),
                        p_reason || ' Check the draft before it goes further.',
                        '/workspace/matters/' || draft.matter_id, draft.number,
                        draft.matter_id, 'matter', draft.matter_id
                    );
                END IF;

                matter_id := draft.matter_id;
                number := draft.number;
                entity := draft.entity;
                approvals := cardinality(settled);
                visible := draft.visible;
                RETURN NEXT;
            END LOOP;
        END
        $$
        """
    )
    for signature in (IMPACT_SIGNATURE, FLAG_SIGNATURE):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO dsnlai_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FLAG_SIGNATURE}")
    op.execute(f"DROP FUNCTION IF EXISTS {IMPACT_SIGNATURE}")
    op.execute(_resolve(""))
    op.execute(f"REVOKE ALL ON FUNCTION {RESOLVE_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RESOLVE_SIGNATURE} TO dsnlai_app")
