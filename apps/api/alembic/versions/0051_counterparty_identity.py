"""Counterparty identity on drafts and executed agreements.

A draft records when the counterparty's register details changed under it,
and how that was cleared. An executed agreement keeps a fixed copy of the
party details. Agreements executed before this revision get a copy taken
from the register now, marked as taken at migration rather than at signing.
"""

import json
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def _address(addresses: list | None) -> str | None:
    entries = addresses or []
    if not entries:
        return None
    chosen = next((a for a in entries if a.get("type") == "registered"), entries[0])
    if chosen.get("full"):
        return str(chosen["full"]).strip() or None
    parts = [chosen.get(f) for f in ("line1", "line2", "city", "state", "postcode", "country")]
    return ", ".join(str(p).strip() for p in parts if p) or None


def upgrade() -> None:
    op.add_column("document", sa.Column("party_details_changed", JSONB))
    op.add_column("document", sa.Column("party_details_cleared", JSONB))
    op.add_column("contract", sa.Column("party_snapshot", JSONB))

    bind = op.get_bind()
    taken_at = datetime.now(UTC).isoformat()
    rows = bind.execute(
        sa.text(
            "SELECT c.id, cp.legal_name, cp.counterparty_type, cp.registration_number, "
            "cp.jurisdiction, cp.addresses, d.input_values "
            "FROM contract c JOIN counterparty cp ON cp.id = c.counterparty_id "
            "LEFT JOIN document d ON d.id = c.executed_document_id "
            "WHERE c.party_snapshot IS NULL"
        )
    ).all()
    for row in rows:
        values = row.input_values or {}
        snapshot = {
            "legal_name": row.legal_name,
            "counterparty_type": row.counterparty_type,
            "registration_number": row.registration_number,
            "registered_address": _address(row.addresses),
            "jurisdiction": row.jurisdiction,
            "signatory_name": values.get("counterparty_signatory_name"),
            "signatory_title": values.get("counterparty_signatory_title")
            or values.get("counterparty_signatory_designation"),
            "taken_at": taken_at,
            "source": "migration",
        }
        bind.execute(
            sa.text("UPDATE contract SET party_snapshot = CAST(:s AS jsonb) WHERE id = :id"),
            {"s": json.dumps(snapshot), "id": row.id},
        )


def downgrade() -> None:
    op.drop_column("contract", "party_snapshot")
    op.drop_column("document", "party_details_cleared")
    op.drop_column("document", "party_details_changed")
