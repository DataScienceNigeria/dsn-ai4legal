"""Connector register fields and rows.

Revision ID: 0064
Revises: 0063
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0064"
down_revision: str | None = "0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROWS = [
    (
        "google_drive",
        "Google Drive",
        "Reads a reviewed agreement file from a Shared Drive through a read only service account.",
        "Google",
        "drive.readonly, service account",
        "Files in a Shared Drive the service account is a member of.",
        "The original stays in Google Drive. A pulled file is stored as a document version.",
        "inbound",
        ["public", "internal", "confidential"],
        ["drive.readonly"],
    ),
    (
        "smtp_mail",
        "SMTP mail",
        "Sends administrative notifications by SMTP with STARTTLS.",
        "Configured SMTP server",
        "SMTP submission",
        "Recipient addresses, subject and templated administrative body.",
        "Delivered mail is held by the receiving server."
        "The platform keeps the outbox and egress log.",
        "outbound",
        ["public", "internal"],
        ["smtp"],
    ),
    (
        "outbound_webhook",
        "Outbound webhook",
        "Delivers signed notification events to a configured webhook endpoint.",
        "Configured webhook endpoint",
        "Signed HTTP POST",
        "Connector code, recipient addresses, subject and templated body.",
        "The receiving endpoint holds what it receives."
        "The platform keeps the outbox and egress log.",
        "outbound",
        ["public", "internal", "confidential"],
        ["webhook"],
    ),
    (
        "ai_hosted",
        "Hosted AI",
        "Calls an OpenAI compatible hosted model through the AI gateway.",
        "OpenAI compatible provider",
        "Hosted model API",
        "Capability prompts and inputs permitted for the route data class.",
        "zero_retention on the hosted enterprise route in app/ai/routing.py."
        "The platform keeps AIInteraction records.",
        "outbound",
        ["public", "internal", "confidential"],
        ["model.invoke"],
    ),
    (
        "ai_self_hosted",
        "Self hosted AI",
        "Calls a self hosted model route through the AI gateway.",
        "Self hosted",
        "Self hosted model API",
        "Capability prompts and inputs permitted for the route data class.",
        "zero_retention on self hosted routes in app/ai/routing.py."
        "The platform keeps AIInteraction records.",
        "outbound",
        ["public", "internal", "confidential", "restricted"],
        ["model.invoke"],
    ),
    (
        "object_storage",
        "Object storage",
        "Stores document bytes in the configured local folder or Azure Blob Storage.",
        "Local file system or Azure Blob Storage",
        "Blob read and write",
        "Document and export file bytes.",
        "Executed copies are written immutable for their retention period "
        "where the store supports it.",
        "outbound",
        ["public", "internal", "confidential", "restricted"],
        ["object.read", "object.write"],
    ),
    (
        "malware_scan",
        "Malware scan",
        "Scans uploaded files with ClamAV before they are stored.",
        "ClamAV",
        "ClamAV daemon",
        "Uploaded file bytes sent for scanning.",
        "Scan verdict is recorded on the upload. Infected files are quarantined by the caller.",
        "outbound",
        ["public", "internal", "confidential", "restricted"],
        ["clamav.scan"],
    ),
    (
        "scim_provisioning",
        "SCIM provisioning",
        "Provisions and deprovisions accounts from the identity directory by SCIM.",
        "Configured identity directory",
        "SCIM 2.0",
        "Names, work emails, roles and entity memberships.",
        "Provisioned accounts remain platform user records held under retention policy.",
        "inbound",
        ["public", "internal", "confidential"],
        ["scim.provision"],
    ),
    (
        "n8n_mailbox",
        "n8n mailbox",
        "Hands approved mailbox messages from n8n into the platform inbox.",
        "n8n",
        "Webhook hand off",
        "Approved named mailbox messages and attachments.",
        "Messages are stored as platform communications under retention policy.",
        "inbound",
        ["public", "internal", "confidential"],
        ["mailbox.ingest"],
    ),
]


def upgrade() -> None:
    op.add_column("connector", sa.Column("provider", sa.String(128)))
    op.add_column("connector", sa.Column("data_scope", sa.Text()))
    op.add_column("connector", sa.Column("retention", sa.Text()))
    op.add_column(
        "connector",
        sa.Column(
            "sub_processors",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    op.add_column(
        "connector",
        sa.Column("environment", sa.String(16), nullable=False, server_default="all"),
    )
    op.create_check_constraint(
        "ck_connector_environment",
        "connector",
        "environment IN ('all', 'development', 'production')",
    )
    op.add_column("connector", sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.add_column("connector", sa.Column("revoked_by_id", postgresql.UUID(as_uuid=True)))
    op.add_column("connector", sa.Column("revocation_reason", sa.Text()))

    bind = op.get_bind()
    for (
        code,
        name,
        purpose,
        provider,
        scope_text,
        data_scope,
        retention,
        direction,
        permitted,
        scopes,
    ) in ROWS:
        bind.execute(
            sa.text(
                """
                INSERT INTO connector (
                    id, created_at, updated_at, code, name, purpose, provider, data_scope,
                    retention, sub_processors, environment, direction,
                    permitted_data_classes, scopes, active
                )
                SELECT gen_random_uuid(), now(), now(),
                       CAST(:code AS varchar), CAST(:name AS varchar),
                       CAST(:purpose AS text), CAST(:provider AS varchar),
                       CAST(:data_scope AS text), CAST(:retention AS text),
                       '[]'::jsonb, 'all', CAST(:direction AS varchar),
                       CAST(:permitted AS jsonb), CAST(:scopes AS jsonb), true
                WHERE NOT EXISTS (SELECT 1 FROM connector WHERE code = CAST(:code AS varchar))
                """
            ),
            {
                "code": code,
                "name": name,
                "purpose": purpose,
                "provider": provider,
                "data_scope": f"{scope_text}. {data_scope}",
                "retention": retention,
                "direction": direction,
                "permitted": json.dumps(permitted),
                "scopes": json.dumps(scopes),
            },
        )


def downgrade() -> None:
    codes = ", ".join("'" + row[0] + "'" for row in ROWS)
    op.execute(f"DELETE FROM connector WHERE code IN ({codes})")
    op.drop_column("connector", "revocation_reason")
    op.drop_column("connector", "revoked_by_id")
    op.drop_column("connector", "revoked_at")
    op.drop_constraint("ck_connector_environment", "connector", type_="check")
    op.drop_column("connector", "environment")
    op.drop_column("connector", "sub_processors")
    op.drop_column("connector", "retention")
    op.drop_column("connector", "data_scope")
    op.drop_column("connector", "provider")
