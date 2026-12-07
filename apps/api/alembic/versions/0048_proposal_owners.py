"""Who proposed each library draft, what it changes, who closed it and why.

Existing rows are backfilled from what the record already holds: the audit
events that name the proposer of a clause version or the first version of a
new clause, the clause import that created a version, and the Word upload a
template's first version came from. Rows with no such trace stay empty.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

SET_NULL = "SET NULL"
TABLES = ("clause_version", "template_version")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "proposed_by_id",
                UUID(as_uuid=True),
                sa.ForeignKey("app_user.id", ondelete=SET_NULL),
            ),
        )
        op.add_column(
            table,
            sa.Column(
                "closed_by_id",
                UUID(as_uuid=True),
                sa.ForeignKey("app_user.id", ondelete=SET_NULL),
            ),
        )
        op.add_column(table, sa.Column("closed_reason", sa.String(500)))
        op.add_column(
            table,
            sa.Column(
                "replaced_by_id",
                UUID(as_uuid=True),
                sa.ForeignKey(f"{table}.id", ondelete=SET_NULL),
            ),
        )

    op.add_column("clause_version", sa.Column("change_summary", sa.Text()))

    op.execute(
        """
        UPDATE clause_version cv
        SET proposed_by_id = a.actor_id, change_summary = a.after_state ->> 'summary'
        FROM audit_event a
        WHERE a.action = 'clause_version_proposed'
          AND a.object_id = cv.reference
          AND a.actor_id IS NOT NULL
          AND cv.proposed_by_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE clause_version cv SET proposed_by_id = a.actor_id
        FROM audit_event a
        WHERE a.action = 'clause_created'
          AND a.after_state ->> 'first_version' = cv.reference
          AND a.actor_id IS NOT NULL
          AND cv.proposed_by_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE clause_version cv
        SET proposed_by_id = COALESCE(li.applied_by_id, li.uploaded_by_id)
        FROM library_import li
        WHERE cv.library_import_id = li.id AND cv.proposed_by_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE template_version tv SET proposed_by_id = ti.uploaded_by_id
        FROM template_import ti,
             (SELECT DISTINCT ON (import_id) id, import_id FROM template_version
              WHERE import_id IS NOT NULL ORDER BY import_id, created_at) first
        WHERE first.id = tv.id AND ti.id = first.import_id
          AND tv.proposed_by_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_column("clause_version", "change_summary")
    for table in TABLES:
        op.drop_column(table, "replaced_by_id")
        op.drop_column(table, "closed_reason")
        op.drop_column(table, "closed_by_id")
        op.drop_column(table, "proposed_by_id")
