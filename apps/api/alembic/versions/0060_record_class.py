"""Record class for every operational record.

Revision ID: 0060
Revises: 0059
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

TABLES = ("request", "matter", "contract", "document", "counterparty", "template")
VALUES = "('live', 'test', 'demo', 'training', 'precedent', 'historical')"


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column(
                "record_class", sa.String(16), nullable=False, server_default="live"
            ),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_record_class"),
            table,
            f"record_class IN {VALUES}",
        )
    op.execute("UPDATE matter SET record_class = 'test' WHERE title LIKE 'TEST%'")
    op.execute("UPDATE request SET record_class = 'test' WHERE subject LIKE 'TEST%'")
    op.execute(
        "UPDATE matter SET record_class = 'test' WHERE record_class = 'live' AND request_id IN "
        "(SELECT id FROM request WHERE subject LIKE 'TEST%')"
    )
    op.execute(
        "UPDATE document SET record_class = 'test' WHERE matter_id IN "
        "(SELECT id FROM matter WHERE title LIKE 'TEST%' OR record_class = 'test')"
    )
    op.execute(
        "UPDATE contract SET record_class = 'test' WHERE record_class = 'live' AND matter_id IN "
        "(SELECT id FROM matter WHERE record_class = 'test')"
    )
    op.create_index("ix_matter_record_class", "matter", ["record_class"])
    op.create_index("ix_contract_record_class", "contract", ["record_class"])


def downgrade() -> None:
    op.drop_index("ix_contract_record_class", table_name="contract", if_exists=True)
    op.drop_index("ix_matter_record_class", table_name="matter", if_exists=True)
    for table in reversed(TABLES):
        op.drop_constraint(op.f(f"ck_{table}_record_class"), table, type_="check", if_exists=True)
        op.drop_column(table, "record_class")
