"""Merge the item 31 to 38 track branches.

Revision ID: 0070
Revises: 0065, 0067, 0069
"""

from collections.abc import Sequence

revision: str = "0070"
down_revision: str | Sequence[str] | None = ("0065", "0067", "0069")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
