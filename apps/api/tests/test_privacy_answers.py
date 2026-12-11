import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import AppSession, apply_security_context
from app.domain import dpia, intake_form
from app.main import app
from tests.conftest import needs_database

TODAY = date(2026, 12, 7)


def test_an_unknown_answer_triggers_privacy_review_with_a_reason():
    answers = {
        "personal_data_access": "yes",
        "data_types": ["children", "unknown"],
        "outside_nigeria": "unknown",
        "data_third_parties": "no",
        "ai_processing": "unknown",
        "confidential_info": "no",
    }
    reasons = intake_form.privacy_reasons(answers, "provide_services")
    assert "Children's information" in reasons
    assert "Uncertain: leaves Nigeria" in reasons
    assert "Uncertain: type of information" in reasons
    assert "Uncertain: AI or automated decisions" in reasons
    assert not any("subcontractor" in reason for reason in reasons)

    assert intake_form.privacy_reasons({"personal_data_access": "unknown"}, "provide_services") == [
        "Uncertain: personal information"
    ]
    assert intake_form.privacy_reasons({"personal_data_access": "no"}, "provide_services") == []


def test_who_shares_is_asked_only_when_confidential_information_is_shared():
    question = intake_form.QUESTION_BY_NAME["confidential_direction"]
    assert intake_form.shown(question, {"confidential_info": "yes"}, "provide_services")
    assert not intake_form.shown(question, {"confidential_info": "unknown"}, "provide_services")
    assert not intake_form.shown(question, {"confidential_info": "yes"}, "share_confidential")

    _, errors = intake_form.validate(
        "provide_services",
        {"confidential_info": "yes", "confidential_direction": "everyone"},
        {},
        TODAY,
    )
    assert "confidential_direction" in errors


def test_an_unanswered_yes_or_no_is_missing_and_never_read_as_no():
    question = dpia.QUESTIONS_BY_KEY["cyber_assessment"][1]
    assert dpia.state(question, {}) == "unanswered"
    assert dpia.state(question, {"cyber_assessment": False}) == "answered"
    assert dpia.state(question, {"cyber_assessment": "unknown"}) == "unknown"
    assert any("cybersecurity" in label for label in dpia.completeness({}).missing)

    summary = dpia.summary({"cyber_assessment": "unknown", "schedule_update": "not_applicable"})
    assert "Has a cybersecurity assessment been carried out?" in summary["uncertain"]
    assert summary["review_flags"] == ["Uncertain: security assessment"]
    assert "Has a cybersecurity assessment been carried out?" not in summary["unanswered"]


def test_not_applicable_on_a_material_question_needs_a_reason():
    unexplained = {"transfers_abroad": "not_applicable"}
    assert dpia.validate(unexplained, unexplained) == {
        "transfers_abroad": "Say why this does not apply."
    }
    explained = {**unexplained, dpia.REASONS_KEY: {"transfers_abroad": "All hosting is in Lagos."}}
    assert dpia.validate(explained, explained) == {}
    assert "cyber_assessment" in dpia.validate({"cyber_assessment": "maybe"}, {})


def _bypass():
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


@needs_database
def test_closing_is_refused_while_unanswered_and_each_answer_change_is_audited():
    client = TestClient(app)

    def headers_for(email: str) -> dict:
        token = client.post(
            "/api/v1/auth/token", json={"email": email, "password": "Lop-Demo-2026"}
        ).json()["access_token"]
        return {"Authorization": f"Bearer {token}", "X-Entity": "DSN"}

    raiser = headers_for("chidi.nwosu@dsn.example")
    headers = headers_for("adaeze.okafor@dsn.example")
    created = client.post(
        "/api/v1/assessments/dpia", headers=raiser, json={"project_name": "TEST-PRIV pytest"}
    ).json()
    url = f"/api/v1/assessments/{created['id']}"
    try:
        refused = client.patch(
            f"{url}/answers", headers=headers, json={"answers": {"rights_impact": "not_applicable"}}
        )
        saved = client.patch(
            f"{url}/answers", headers=headers, json={"answers": {"cyber_assessment": False}}
        )
        closed = client.post(
            f"{url}/close",
            headers=headers,
            json={
                "residual_risk_decision": "accept",
                "residual_risk_reason": "TEST-PRIV",
                "residual_risk_owner_id": str(uuid.uuid4()),
            },
        )

        assert refused.status_code == 422
        assert refused.json()["field_errors"]["rights_impact"] == "Say why this does not apply."
        assert saved.status_code == 200
        assert saved.json()["answer_summary"]["unanswered"]
        assert closed.status_code == 409

        check = _bypass()
        try:
            row = check.execute(
                text(
                    "SELECT before_state, after_state FROM audit_event "
                    "WHERE action = 'dpia_answers_changed' AND object_id = :ref"
                ),
                {"ref": created["reference"]},
            ).one()
        finally:
            check.close()
        assert row.before_state == {"source": "user_edit", "answers": {"cyber_assessment": None}}
        assert row.after_state == {"source": "user_edit", "answers": {"cyber_assessment": False}}
    finally:
        cleanup = _bypass()
        cleanup.execute(text("DELETE FROM assessment WHERE id = :id"), {"id": created["id"]})
        cleanup.commit()
        cleanup.close()
