from datetime import date

from app.domain import intake_form

TODAY = date(2026, 12, 4)


def test_conditional_questions_are_required_only_when_shown():
    _, errors = intake_form.validate(
        "share_confidential",
        {"urgent": "yes", "counterparty_deadline_given": "yes", "counterparty_kind": "individual"},
        {},
        TODAY,
    )
    assert "urgency_reason" in errors
    assert "counterparty_deadline" in errors
    assert "contact_address" in errors
    assert "registered_address" not in errors
    assert "service_levels" not in errors
    assert "supporting_documents" in errors

    _, errors = intake_form.validate(
        "share_confidential",
        {"counterparty_deadline_given": "yes", "counterparty_deadline": "2026-12-03"},
        {},
        TODAY,
    )
    assert errors["counterparty_deadline"] == "This date cannot be in the past."

    route = intake_form.propose_route(
        "share_confidential", "nda_mutual", {"nda_direction": "one_side"}, "EAI"
    )
    assert route["template"] == "One-sided Non-Disclosure Agreement"
    sla = intake_form.propose_route("provide_services", "service_agreement", {}, "DSN")
    assert sla["template"] == "DSN Service Level Agreement"
