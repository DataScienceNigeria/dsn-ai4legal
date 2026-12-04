"""Document Drive link: where the team reviews a generated agreement.

A document records the Google Drive link it is reviewed at, and a copy pulled
back from Drive records the file's version and modified time at that moment.
"""

import sqlalchemy as sa

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("drive_url", sa.String(2048)))
    op.add_column("document", sa.Column("drive_file_id", sa.String(128)))
    op.add_column("document", sa.Column("drive_version", sa.String(32)))
    op.add_column("document", sa.Column("drive_modified_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("document", "drive_modified_at")
    op.drop_column("document", "drive_version")
    op.drop_column("document", "drive_file_id")
    op.drop_column("document", "drive_url")
