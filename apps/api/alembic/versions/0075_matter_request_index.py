"""Index matter.request_id, looked up once per request on the requester's list.

Revision ID: 0075
Revises: 0074
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0075"
down_revision: str | Sequence[str] | None = "0074"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_matter_request_id",
            "matter",
            ["request_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_matter_request_id",
            table_name="matter",
            postgresql_concurrently=True,
            if_exists=True,
        )
