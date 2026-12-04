"""Template placeholders: source traceability and value sources.

A template version records the SharePoint link and filename it was imported
from and the placeholder check its upload passed. A generated document records
where each inserted value came from, beside the values themselves.

Revision ID: 0043
Revises: 0042
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("template_version", sa.Column("source_url", sa.String(2048)))
    op.add_column("template_version", sa.Column("source_filename", sa.String(255)))
    op.add_column("template_version", sa.Column("check_report", postgresql.JSONB()))
    op.add_column("document", sa.Column("input_sources", postgresql.JSONB()))


def downgrade() -> None:
    op.drop_column("document", "input_sources")
    op.drop_column("template_version", "check_report")
    op.drop_column("template_version", "source_filename")
    op.drop_column("template_version", "source_url")
