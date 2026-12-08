"""Execution records: verification before an agreement is active.

Revision ID: 0059
Revises: 0058
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("agreement_subtype", sa.String(128)),
    ("signing_date", sa.Date()),
    ("start_date", sa.Date()),
    ("renewal_date", sa.Date()),
    ("verified_at", sa.DateTime(timezone=True)),
    ("template_version_ref", sa.String(64)),
    ("clause_versions", postgresql.JSONB()),
    ("playbook_version_ref", sa.String(64)),
)

STATUSES = (
    "verification_required",
    "active",
    "executed",
    "expired",
    "terminated",
    "superseded",
    "in_closure",
    "closed",
    "lapsed",
)


def _uuid(name: str, target: str) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey(target, ondelete="SET NULL")
    )


def upgrade() -> None:
    bind = op.get_bind()
    values = bind.execute(sa.text("SELECT DISTINCT status FROM contract")).scalars().all()
    stray = [v for v in values if v not in STATUSES]
    duplicates = bind.execute(
        sa.text(
            "SELECT matter_id FROM contract WHERE authoritative AND matter_id IS NOT NULL "
            "AND status <> 'superseded' GROUP BY matter_id HAVING count(*) > 1"
        )
    ).scalars().all()
    # Stray statuses and duplicate authoritative contracts are reported in
    # REPORT-A.md by the migration author after inspecting the database.
    for name, kind in COLUMNS:
        op.add_column("contract", sa.Column(name, kind))
    op.add_column("contract", _uuid("recorded_by_id", "app_user.id"))
    op.add_column("contract", _uuid("verified_by_id", "app_user.id"))
    op.add_column("contract", _uuid("approved_document_id", "document.id"))
    op.add_column(
        "contract",
        sa.Column("verification", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    if not stray:
        listing = ", ".join(f"'{v}'" for v in STATUSES)
        op.create_check_constraint(op.f("ck_contract_status"), "contract", f"status IN ({listing})")
    if not duplicates:
        op.create_index(
            "uq_contract_one_authoritative_per_matter",
            "contract",
            ["matter_id"],
            unique=True,
            postgresql_where=sa.text(
                "authoritative AND matter_id IS NOT NULL AND status <> 'superseded'"
            ),
        )
    op.execute(
        """
        INSERT INTO capability (
            id, created_at, updated_at, code, name, module, purpose, owner_id,
            max_data_class, tier_ceiling, human_requirement, confirming_role,
            state, disabled_for_types, metric_name, gate_expression,
            gate_threshold, gate_enforced, prompt_reference, tools_allowed
        )
        SELECT
            gen_random_uuid(), now(), now(),
            'execution_details_agent', 'Execution details agent', 'M07',
            'Proposes signing and term dates from an executed file for a person to confirm. '
            'It never saves a value.',
            (SELECT owner_id FROM capability WHERE code = 'document_review_agent'),
            'confidential', 'tier_4',
            'A Legal person confirms every proposed date before anything is saved.',
            'counsel', 'enabled', '[]'::jsonb,
            'Proposal acceptance rate', 'measured from confirmations, not gated',
            NULL, false, 'prompts/execution_details_agent@v1', '[]'::jsonb
        WHERE NOT EXISTS (SELECT 1 FROM capability WHERE code = 'execution_details_agent')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM capability WHERE code = 'execution_details_agent'")
    op.drop_index("uq_contract_one_authoritative_per_matter", table_name="contract", if_exists=True)
    op.drop_constraint(op.f("ck_contract_status"), "contract", type_="check", if_exists=True)
    for name in (
        "verification",
        "approved_document_id",
        "verified_by_id",
        "recorded_by_id",
        "playbook_version_ref",
        "clause_versions",
        "template_version_ref",
        "verified_at",
        "renewal_date",
        "start_date",
        "signing_date",
        "agreement_subtype",
    ):
        op.drop_column("contract", name)
