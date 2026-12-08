"""Notifications name the record they are about, and whether it still needs action.

A notification carried only a link, and most links pointed at a general page:
the triage queue, the assessment list, the lifecycle board. The target is now
stored as a type and an id with the tab and section to open, so the link can
be rebuilt, the recipient's access can be checked before anything is shown,
and the notification can be resolved when the underlying action is done.

Existing rows are backfilled where the record can be derived from the link,
the matter or the reference already held. Rows where it cannot stay as they
were and keep working on their stored link. Action-required kinds are marked
outstanding only while the underlying work is still open.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

UUID_PATTERN = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

REQUEST_KINDS = "('urgent_request', 'privacy_flag', 'request_resubmitted')"
TRIAGE_STATES = "('submitted', 'in_triage')"


def upgrade() -> None:
    op.add_column("notification", sa.Column("target_type", sa.String(32)))
    op.add_column("notification", sa.Column("target_id", UUID(as_uuid=True)))
    op.add_column("notification", sa.Column("tab", sa.String(32)))
    op.add_column("notification", sa.Column("section", sa.String(80)))
    op.add_column(
        "notification",
        sa.Column("action_required", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("notification", sa.Column("resolved_at", sa.DateTime(timezone=True)))
    op.add_column("notification", sa.Column("dismissed_at", sa.DateTime(timezone=True)))
    op.create_index("ix_notification_target_id", "notification", ["target_id"])

    # The person who closes the work is rarely the person the notification was
    # addressed to, and the read policy narrows this table to the recipient. A
    # SECURITY DEFINER function settles the rows for everyone without widening
    # that policy, and only inside the caller's own entities.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dsnlai_resolve_notifications(
            p_target uuid, p_kinds text[], p_section text
        ) RETURNS integer
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            WITH settled AS (
                UPDATE notification SET resolved_at = now(), updated_at = now()
                WHERE action_required AND resolved_at IS NULL
                    AND kind = ANY (p_kinds)
                    AND (p_target IS NULL OR target_id = p_target)
                    AND (p_section IS NULL OR section = p_section)
                    AND entity = ANY (dsnlai_entities())
                RETURNING 1
            )
            SELECT count(*)::integer FROM settled
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION dsnlai_resolve_notifications(uuid, text[], text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION dsnlai_resolve_notifications(uuid, text[], text) TO dsnlai_app"
    )

    op.execute(
        f"""
        UPDATE notification n SET target_type = 'request', target_id = r.id,
            href = '/workspace/triage/' || r.id,
            action_required = true,
            resolved_at = CASE WHEN r.status IN {TRIAGE_STATES} THEN NULL ELSE now() END
        FROM request r
        WHERE n.kind IN {REQUEST_KINDS} AND r.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'assessment', target_id = a.id,
            href = '/workspace/assessments/' || a.id,
            action_required = true,
            resolved_at = CASE WHEN a.final_decision IS NULL THEN NULL ELSE now() END
        FROM assessment a
        WHERE n.kind = 'dpia_submitted' AND a.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'portal_assessment', target_id = a.id
        FROM assessment a
        WHERE n.kind = 'dpia_decided' AND a.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'contract', target_id = i.contract_id,
            tab = 'issues', section = 'issue-' || i.id,
            href = '/workspace/agreements/' || i.contract_id || '/issues#issue-' || i.id,
            action_required = true,
            resolved_at = CASE WHEN i.resolved_at IS NULL THEN NULL ELSE now() END
        FROM contract_issue i
        WHERE n.kind = 'contract_issue' AND i.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'portal_contract', target_id = i.contract_id,
            section = 'issue-' || i.id,
            href = '/portal/contracts#issue-' || i.id
        FROM contract_issue i
        WHERE n.kind = 'contract_issue_resolved' AND i.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'contract', target_id = c.contract_id,
            tab = 'changes', section = 'change-' || c.id,
            href = '/workspace/agreements/' || c.contract_id || '/changes#change-' || c.id,
            action_required = true,
            resolved_at = CASE WHEN c.decision = 'pending' THEN NULL ELSE now() END
        FROM contract_change_request c
        WHERE n.kind = 'change_request' AND c.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'portal_contract', target_id = c.contract_id,
            section = 'change-' || c.id,
            href = '/portal/contracts#change-' || c.id
        FROM contract_change_request c
        WHERE n.kind = 'change_determined' AND c.reference = n.reference
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'contract',
            tab = CASE WHEN n.section LIKE 'issue-%' THEN 'issues' ELSE 'changes' END,
            href = '/workspace/agreements/' || n.target_id || '/'
                || CASE WHEN n.section LIKE 'issue-%' THEN 'issues' ELSE 'changes' END
                || '#' || n.section
        FROM app_user u
        WHERE n.target_type = 'portal_contract' AND u.id = n.recipient_id
            AND u.roles && ARRAY['counsel', 'head_of_legal', 'admin']::varchar[]
        """
    )
    op.execute(
        f"""
        UPDATE notification SET target_type = 'approval',
            target_id = substring(href from '{UUID_PATTERN}')::uuid,
            section = 'approval-' || substring(href from '{UUID_PATTERN}')
        WHERE target_type IS NULL AND href ~ '^/portal/confirmations/{UUID_PATTERN}'
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'matter', target_id = n.matter_id,
            tab = 'approvals', section = 'approval-' || a.id,
            href = '/workspace/matters/' || n.matter_id || '?tab=approvals#approval-' || a.id
        FROM (
            SELECT DISTINCT ON (matter_id, approver_id) id, matter_id, approver_id
            FROM approval ORDER BY matter_id, approver_id, created_at DESC
        ) a
        WHERE n.target_type IS NULL AND n.kind IN ('approval_waiting', 'approval_decided')
            AND a.matter_id = n.matter_id
            AND (a.approver_id = n.recipient_id OR n.kind = 'approval_decided')
            AND n.href LIKE '/workspace/%'
        """
    )
    op.execute(
        """
        UPDATE notification n SET target_type = 'portal_draft', target_id = m.request_id,
            href = '/portal/status/' || m.request_id
        FROM matter m
        WHERE n.target_type IS NULL AND n.href LIKE '/portal/status%' AND m.id = n.matter_id
            AND m.request_id IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE notification SET target_type = 'matter_review', target_id = matter_id,
            href = '/workspace/review?matter=' || matter_id,
            action_required = true
        WHERE target_type IS NULL AND kind = 'findings_raised' AND matter_id IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE notification SET target_type = 'matter', target_id = matter_id,
            tab = CASE WHEN kind LIKE 'approval%' THEN 'approvals' END,
            href = '/workspace/matters/' || matter_id
                || CASE WHEN kind LIKE 'approval%' THEN '?tab=approvals' ELSE '' END
        WHERE target_type IS NULL AND matter_id IS NOT NULL
            AND (href IS NULL OR href LIKE '/workspace/%')
        """
    )
    for table in ("clause_version", "template_version"):
        op.execute(
            f"""
            UPDATE notification n SET target_type = '{table}', target_id = v.id
            FROM {table} v
            WHERE n.target_type IS NULL AND n.kind LIKE 'proposal_%'
                AND v.reference = n.reference
            """
        )
    op.execute(
        "UPDATE notification SET action_required = true "
        "WHERE kind IN ('approval_waiting', 'consultant_review')"
    )
    op.execute(
        """
        UPDATE notification n SET resolved_at = now()
        WHERE n.kind = 'approval_waiting' AND n.resolved_at IS NULL
            AND n.matter_id IS NOT NULL
            AND NOT EXISTS (
                SELECT 1 FROM approval a
                WHERE a.matter_id = n.matter_id AND a.decision = 'pending'
            )
        """
    )
    op.execute(
        """
        UPDATE notification n SET resolved_at = now()
        WHERE n.kind = 'approval_waiting' AND n.resolved_at IS NULL
            AND n.target_type IN ('portal_draft', 'matter')
            AND NOT EXISTS (
                SELECT 1 FROM approval a
                WHERE a.matter_id = n.matter_id AND a.decision = 'pending'
                    AND a.approver_id = n.recipient_id
            )
        """
    )
    op.execute(
        """
        UPDATE notification n SET resolved_at = now()
        FROM approval a
        WHERE n.kind = 'approval_waiting' AND n.resolved_at IS NULL
            AND n.target_type = 'approval' AND a.id = n.target_id
            AND a.decision <> 'pending'
        """
    )
    op.execute(
        """
        UPDATE notification n SET resolved_at = now()
        WHERE n.kind = 'findings_raised' AND n.resolved_at IS NULL
            AND n.matter_id IS NOT NULL
            AND NOT EXISTS (
                SELECT 1 FROM review_finding f
                WHERE f.matter_id = n.matter_id AND f.decision = 'pending'
            )
        """
    )
    op.execute(
        """
        UPDATE notification n SET resolved_at = now()
        WHERE n.kind = 'consultant_review' AND n.resolved_at IS NULL
            AND NOT EXISTS (
                SELECT 1 FROM consultant_review c
                WHERE c.consultant_id = n.recipient_id AND c.status = 'requested'
            )
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS dsnlai_resolve_notifications(uuid, text[], text)")
    op.drop_index("ix_notification_target_id", table_name="notification")
    for column in (
        "dismissed_at",
        "resolved_at",
        "action_required",
        "section",
        "tab",
        "target_id",
        "target_type",
    ):
        op.drop_column("notification", column)
