"""Dates, contract value and payment terms on the matter.

Revision ID: 0052
Revises: 0051

The intake answers already hold these, but only as the requester gave them.
The matter gets its own working copy for Legal to correct, filled here from
the answers of the request each existing matter came from. The answers
themselves are not touched. Corrections Legal makes during triage, before
there is a matter, are kept beside the answers on the request and carried
onto the matter at acceptance.
"""

from datetime import date

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

DATES = {
    "requested_completion_date": "legal_completion_date",
    "start_date": "start_date",
    "end_date": "end_date",
}
CHOICES = {
    "tax_treatment": ("tax_treatment", {"inclusive", "exclusive", "unknown"}),
    "payment_structure": (
        "payment_method",
        {
            "one_payment",
            "instalments",
            "milestones",
            "recurring",
            "reimbursement",
            "no_payment",
            "unknown",
        },
    ),
    "payment_on_acceptance": ("payment_on_acceptance", {"yes", "no", "unknown"}),
    "finance_budget_status": ("finance_budget", {"yes", "no", "not_yet"}),
    "purchase_order_required": ("purchase_order", {"yes", "no", "unknown"}),
}
TEXTS = {"payment_schedule": "payment_schedule", "milestones_note": "milestones"}


def _date(value):
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _from_answers(answers: dict) -> dict:
    row = {column: _date(answers.get(key)) for column, key in DATES.items()}
    row["counterparty_deadline"] = (
        _date(answers.get("counterparty_deadline"))
        if answers.get("counterparty_deadline_given") == "yes"
        else None
    )
    for column, (key, allowed) in CHOICES.items():
        value = answers.get(key)
        row[column] = value if value in allowed else None
    for column, key in TEXTS.items():
        row[column] = _text(answers.get(key))
    return row


def upgrade() -> None:
    for column in (*DATES, "counterparty_deadline"):
        op.add_column("matter", sa.Column(column, sa.Date()))
    op.add_column("matter", sa.Column("tax_treatment", sa.String(16)))
    op.add_column("matter", sa.Column("payment_structure", sa.String(24)))
    op.add_column("matter", sa.Column("payment_schedule", sa.Text()))
    op.add_column("matter", sa.Column("milestones_note", sa.Text()))
    op.add_column("matter", sa.Column("payment_on_acceptance", sa.String(8)))
    op.add_column("matter", sa.Column("finance_budget_status", sa.String(8)))
    op.add_column("matter", sa.Column("purchase_order_required", sa.String(8)))
    op.add_column(
        "matter",
        sa.Column("milestones", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.add_column("request", sa.Column("terms_overrides", JSONB()))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT m.id, r.answers FROM matter m JOIN request r ON r.id = m.request_id "
            "WHERE r.answers IS NOT NULL"
        )
    ).fetchall()
    columns = [*DATES, "counterparty_deadline", *CHOICES, *TEXTS]
    assignments = ", ".join(f"{column} = :{column}" for column in columns)
    update = sa.text(f"UPDATE matter SET {assignments} WHERE id = :id")
    for matter_id, answers in rows:
        bind.execute(update, {"id": matter_id, **_from_answers(answers or {})})


def downgrade() -> None:
    op.drop_column("request", "terms_overrides")
    for column in (
        "milestones",
        "purchase_order_required",
        "finance_budget_status",
        "payment_on_acceptance",
        "milestones_note",
        "payment_schedule",
        "payment_structure",
        "tax_treatment",
        "counterparty_deadline",
        "end_date",
        "start_date",
        "requested_completion_date",
    ):
        op.drop_column("matter", column)
