"""Who last changed the Drive file when a copy was pulled from it."""

import sqlalchemy as sa

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("drive_modified_by_name", sa.String(256)))
    op.add_column("document", sa.Column("drive_modified_by_email", sa.String(320)))


def downgrade() -> None:
    op.drop_column("document", "drive_modified_by_email")
    op.drop_column("document", "drive_modified_by_name")
