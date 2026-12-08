"""Dates, contract value and Finance routing on the matter (blocker 14).

The working copy starts from the requester's answers. Finance is asked to
confirm the money for every reason the guide gives, not only a value above
zero, and a signature waits while the budget is unconfirmed and Finance has
not approved. Dates in the wrong order are refused; milestone totals that do
not match the value only warn.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.errors import Refused
from app.db.models.contract import Approval
from app.db.session import AppSession, apply_security_context
from app.domain import terms
from app.domain.enums import ApprovalDecision
from app.services import approvals as service
from tests.conftest import needs_database

HASH = "a" * 64


def test_accept_copies_the_answers_and_triage_corrections_win():
    answers = {
        "legal_completion_date": "2027-01-15",
        "counterparty_deadline_given": "yes",
        "counterparty_deadline": "2027-01-20",
        "start_date": "2027-02-01",
        "end_date": "2028-01-31",
        "tax_treatment": "unknown",
        "payment_method": "milestones",
        "payment_schedule": "Thirty days from invoice",
        "milestones": "Kick-off, then delivery",
        "payment_on_acceptance": "yes",
        "finance_budget": "not_yet",
        "purchase_order": "no",
    }

    copied = terms.for_request(answers, {"tax_treatment": "exclusive"})

    assert copied["requested_completion_date"] == date(2027, 1, 15)
    assert copied["counterparty_deadline"] == date(2027, 1, 20)
    assert copied["start_date"] == date(2027, 2, 1)
    assert copied["end_date"] == date(2028, 1, 31)
    assert copied["tax_treatment"] == "exclusive"
    assert copied["payment_structure"] == "milestones"
    assert copied["payment_schedule"] == "Thirty days from invoice"
    assert copied["milestones_note"] == "Kick-off, then delivery"
    assert copied["finance_budget_status"] == "not_yet"
    assert copied["purchase_order_required"] == "no"
    assert answers["tax_treatment"] == "unknown"


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"value_amount": None, "value_currency": "USD"}, "USD, not naira"),
        ({"value_currency": "NGN", "payment_structure": "reimbursement"}, "reimbursement"),
        ({"value_currency": "NGN", "finance_budget_status": "not_yet"}, "not yet confirmed"),
    ],
)
def test_finance_step_is_added_for_each_trigger_and_the_note_names_it(values, expected):
    reasons = terms.finance_reasons(values, "something_else", "other")
    context = service.ChainContext(
        entity="DSN",
        agreement_type="other",
        risk_tier="tier_2",
        value_amount=None,
        finance_reasons=reasons,
    )

    _, steps, notes = service.derive_chain(context)

    assert service.FINANCE_STEP in steps
    assert any(expected in note for note in notes)
    quiet = terms.finance_reasons({"value_currency": "NGN"}, "something_else", "other")
    assert quiet == []


def _finance(decision: str) -> Approval:
    return Approval(
        id=uuid.uuid4(),
        document_hash=HASH,
        step_index=0,
        step_name="Finance confirms the money",
        approver_role="finance",
        decision=decision,
    )


def test_signature_is_refused_on_an_unconfirmed_budget_until_finance_approves():
    with pytest.raises(Refused) as refused:
        service.assert_budget_cleared([_finance(ApprovalDecision.PENDING.value)], HASH, "not_yet")
    assert "not yet confirmed" in refused.value.reasons[0]

    service.assert_budget_cleared([_finance(ApprovalDecision.APPROVED.value)], HASH, "not_yet")
    service.assert_budget_cleared([], HASH, "yes")


def test_dates_in_the_wrong_order_are_refused_and_bad_values_named():
    current = {"start_date": date(2027, 2, 1), "end_date": None, "milestones": []}

    _, errors = terms.clean(
        {
            "end_date": "2027-01-01",
            "milestones": [{"label": "Late", "date": "2026-12-31", "amount": "-5"}],
            "value_currency": "JPY",
            "payment_schedule": "x" * (terms.TEXT_LIMIT + 1),
        },
        current,
    )

    assert errors["end_date"] == "The end date cannot be before the start date."
    assert "before the start date" in errors["milestones.0.date"]
    assert errors["milestones.0.amount"] == "The amount cannot be negative."
    assert "value_currency" in errors
    assert "payment_schedule" in errors


def test_milestone_totals_that_differ_from_the_value_warn_and_do_not_block():
    current = {"value_amount": None, "value_currency": "NGN", "milestones": []}
    cleaned, errors = terms.clean(
        {
            "value_amount": "1000000",
            "milestones": [
                {"label": "Kick-off", "date": None, "amount": "400000"},
                {"label": "Delivery", "date": None, "amount": "500000"},
            ],
        },
        current,
    )

    assert errors == {}
    warnings = terms.milestone_warnings({**current, **cleaned})
    assert warnings == [
        "The milestone amounts add up to NGN 900,000.00, but the contract value "
        "is NGN 1,000,000.00."
    ]


@needs_database
def test_counsel_outside_the_entity_cannot_read_or_edit_its_request_terms():
    from app.main import app

    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    try:
        row = session.execute(
            text("SELECT id::text FROM request WHERE entity = 'EAI' LIMIT 1")
        ).first()
    finally:
        session.close()
    if row is None:
        pytest.skip("No EAI request is seeded in this database.")

    client = TestClient(app)
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "chidi.nwosu@dsn.example", "password": "Lop-Demo-2026"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "X-Entity": "DSN"}
    read = client.get(f"/api/v1/triage/{row[0]}/terms", headers=headers)
    edit = client.patch(
        f"/api/v1/triage/{row[0]}/terms", headers=headers, json={"tax_treatment": "exclusive"}
    )

    assert read.status_code == 404
    assert edit.status_code == 404
