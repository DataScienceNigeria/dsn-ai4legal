"""Why a request needs privacy or confidentiality review, in plain labels.

Kept on the request when it is submitted or resubmitted, and copied to the
matter when triage accepts it, so Legal reads the reasons rather than a bare
flag. An "I do not know" answer is stored as an "Uncertain" reason.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("request", "matter"):
        op.add_column(
            table,
            sa.Column(
                "privacy_reasons", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
            ),
        )


def downgrade() -> None:
    for table in ("matter", "request"):
        op.drop_column(table, "privacy_reasons")
