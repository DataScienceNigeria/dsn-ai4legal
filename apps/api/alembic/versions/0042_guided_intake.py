"""The guided intake: twelve request types, and what a request now records.

The portal asks "How can Legal help you?" with twelve plain choices. They
replace the six earlier types, which stay in the table, inactive, because
requests already raised point at them. The earlier "something else" row is
renamed so the new one can take its code, which the legal inbox relies on.

A request now records the requester's department, whether it is urgent and
why, any deadline the counterparty set, the route the platform proposed, and
the answers exactly as first submitted. An attachment records which question
it answers.

Revision ID: 0042
Revises: 0041
"""

import json
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

OLD_CODES = [
    "nda_mutual",
    "consultant_engagement",
    "their_paper",
    "data_sharing",
    "partnership",
    "something_else",
]
LEGACY_FALLBACK = "something_else_legacy"

ROWS = [
    {
        "practice_code": "EMP",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 1,
        "code": "engage_consultant",
        "business_label": "We want to engage a consultant",
        "agreement_type": "consultancy_agreement",
        "description": "Technical Individual Consultancy Agreement, DSN Content Development "
        "Consultancy Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 2,
        "code": "buy_goods_services",
        "business_label": "We are buying goods or services",
        "agreement_type": "vendor_supplier_agreement",
        "description": "DSN Service Level Agreement, EqualyzAI Service Level Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 3,
        "code": "provide_services",
        "business_label": "We will provide services for another organisation",
        "agreement_type": "service_agreement",
        "description": "DSN Service Level Agreement, EqualyzAI Service Level Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 4,
        "code": "work_with_partner",
        "business_label": "We want to work with a partner",
        "agreement_type": "partnership_agreement",
        "description": "DSN Product Partnership Agreement, DSN Distributor Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 8,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": True,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 5,
        "code": "share_confidential",
        "business_label": "We want to share confidential information",
        "agreement_type": "nda_mutual",
        "description": "Mutual Non-Disclosure Agreement, One-sided Non-Disclosure Agreement",
    },
    {
        "practice_code": "DPR",
        "sla_hours": 72,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 6,
        "code": "personal_data",
        "business_label": "We will share or process personal data",
        "agreement_type": "data_sharing_agreement",
        "description": "Data Sharing or Data Processing Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 7,
        "code": "funding",
        "business_label": "We are providing or receiving funding",
        "agreement_type": "grant_agreement",
        "description": "Sub-Grant Agreement, DSN Bootcamp Sponsorship Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 8,
        "code": "research_collaboration",
        "business_label": "We are collaborating on research",
        "agreement_type": "research_collaboration_agreement",
        "description": "Research or Collaboration Agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": True,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 9,
        "code": "memorandum_of_understanding",
        "business_label": "We need a memorandum of understanding",
        "agreement_type": "memorandum_of_understanding",
        "description": "DSN Memorandum of Understanding",
    },
    {
        "practice_code": "COM",
        "sla_hours": 72,
        "value_threshold": 5000000,
        "drafting_enabled": False,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 10,
        "code": "counterparty_review",
        "business_label": "A counterparty has sent us an agreement to review",
        "agreement_type": "other",
        "description": "The counterparty's own agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": False,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 11,
        "code": "change_existing",
        "business_label": "We need to amend, renew or terminate an existing agreement",
        "agreement_type": "other",
        "description": "The existing agreement",
    },
    {
        "practice_code": "COM",
        "sla_hours": 48,
        "value_threshold": 5000000,
        "drafting_enabled": False,
        "tier_1_auto_issue": False,
        "fields": [],
        "mandatory_fields": [],
        "active": True,
        "sort_order": 12,
        "code": "something_else",
        "business_label": "We need something else",
        "agreement_type": "other",
        "description": "DSN Volunteer Agreement (Project Support), DSN Fixed-Term Employment "
        "Agreement",
    },
]


def upgrade() -> None:
    op.add_column("request", sa.Column("original_answers", postgresql.JSONB()))
    op.add_column("request", sa.Column("requester_department", sa.String(255)))
    op.add_column(
        "request",
        sa.Column("urgent", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column("request", sa.Column("urgency_reason", sa.Text()))
    op.add_column("request", sa.Column("counterparty_deadline", sa.Date()))
    op.add_column("request", sa.Column("proposed_route", postgresql.JSONB()))
    op.add_column("attachment", sa.Column("purpose", sa.String(48)))

    bind = op.get_bind()
    bind.execute(
        sa.text("UPDATE request_type SET code = :new WHERE code = 'something_else'"),
        {"new": LEGACY_FALLBACK},
    )
    bind.execute(
        sa.text("UPDATE request_type SET active = false WHERE code = ANY(:codes)"),
        {"codes": [*OLD_CODES, LEGACY_FALLBACK]},
    )
    for row in ROWS:
        exists = bind.execute(
            sa.text("SELECT 1 FROM request_type WHERE code = :code"), {"code": row["code"]}
        ).first()
        if exists:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO request_type (id, code, business_label, description, "
                "agreement_type, practice_code, fields, mandatory_fields, sla_hours, "
                "value_threshold, active, sort_order, drafting_enabled, tier_1_auto_issue, "
                "created_at, updated_at) VALUES (:id, :code, :business_label, :description, "
                ":agreement_type, :practice_code, CAST(:fields AS jsonb), "
                "CAST(:mandatory_fields AS jsonb), :sla_hours, :value_threshold, :active, "
                ":sort_order, :drafting_enabled, :tier_1_auto_issue, now(), now())"
            ),
            {
                **row,
                "id": uuid.uuid4(),
                "fields": json.dumps(row["fields"]),
                "mandatory_fields": json.dumps(row["mandatory_fields"]),
            },
        )


def downgrade() -> None:
    bind = op.get_bind()
    codes = [row["code"] for row in ROWS]
    bind.execute(
        sa.text(
            "DELETE FROM request_type WHERE code = ANY(:codes) "
            "AND NOT EXISTS (SELECT 1 FROM request r WHERE r.request_type_id = request_type.id) "
            "AND NOT EXISTS (SELECT 1 FROM matter m WHERE m.request_type_id = request_type.id)"
        ),
        {"codes": codes},
    )
    bind.execute(
        sa.text("UPDATE request_type SET active = false WHERE code = ANY(:codes)"),
        {"codes": codes},
    )
    bind.execute(
        sa.text(
            "UPDATE request_type SET code = :code WHERE code = :legacy "
            "AND NOT EXISTS (SELECT 1 FROM request_type WHERE code = :code)"
        ),
        {"code": "something_else", "legacy": LEGACY_FALLBACK},
    )
    bind.execute(
        sa.text("UPDATE request_type SET active = true WHERE code = ANY(:codes)"),
        {"codes": OLD_CODES},
    )
    op.drop_column("attachment", "purpose")
    for column in (
        "proposed_route",
        "counterparty_deadline",
        "urgency_reason",
        "urgent",
        "requester_department",
        "original_answers",
    ):
        op.drop_column("request", column)
