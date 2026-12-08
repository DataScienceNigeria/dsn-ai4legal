"""Legal confirms the classification at triage.

The requester's answers only propose an agreement type, sub-type and
template. The matter keeps what was proposed next to what Legal confirmed,
and why they differ. A request to amend, renew or terminate names the
executed agreement it is about, or Legal records why it is not on the
platform.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

SET_NULL = "SET NULL"


def upgrade() -> None:
    op.add_column(
        "request",
        sa.Column(
            "existing_contract_id",
            UUID(as_uuid=True),
            sa.ForeignKey("contract.id", ondelete=SET_NULL),
        ),
    )
    op.add_column("matter", sa.Column("agreement_type", sa.String(64)))
    op.add_column("matter", sa.Column("agreement_subtype", sa.String(128)))
    op.add_column(
        "matter",
        sa.Column(
            "template_id", UUID(as_uuid=True), sa.ForeignKey("template.id", ondelete=SET_NULL)
        ),
    )
    op.add_column("matter", sa.Column("proposed_classification", JSONB))
    op.add_column("matter", sa.Column("classification_change_reason", sa.String(500)))
    op.add_column(
        "matter",
        sa.Column(
            "related_contract_id",
            UUID(as_uuid=True),
            sa.ForeignKey("contract.id", ondelete=SET_NULL),
        ),
    )
    op.create_index("ix_matter_related_contract_id", "matter", ["related_contract_id"])
    op.add_column("matter", sa.Column("contract_unlisted_reason", sa.String(500)))


def downgrade() -> None:
    op.drop_index("ix_matter_related_contract_id", table_name="matter")
    for column in (
        "contract_unlisted_reason",
        "related_contract_id",
        "classification_change_reason",
        "proposed_classification",
        "template_id",
        "agreement_subtype",
        "agreement_type",
    ):
        op.drop_column("matter", column)
    op.drop_column("request", "existing_contract_id")
