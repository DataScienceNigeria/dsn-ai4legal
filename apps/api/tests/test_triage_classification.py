"""Legal confirms the classification at triage, blocker 12."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import AppSession, apply_security_context
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _client(email: str) -> TestClient:
    from app.main import app

    client = TestClient(app)
    reply = client.post("/api/v1/auth/token", json={"email": email, "password": PASSWORD})
    if reply.status_code != 200:
        pytest.skip("The demo accounts are not seeded in this database.")
    client.headers["Authorization"] = f"Bearer {reply.json()['access_token']}"
    return client


def _request(session, type_code: str, route: dict | None) -> uuid.UUID:
    requester = session.execute(
        text("SELECT id FROM app_user WHERE work_email = 'tunde.bakare@dsn.example'")
    ).scalar()
    type_id = session.execute(
        text("SELECT id FROM request_type WHERE code = :code"), {"code": type_code}
    ).scalar()
    if requester is None or type_id is None:
        pytest.skip("The demo data is not seeded in this database.")
    record = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO request (id, reference, entity, request_type_id, requester_id, subject, "
            "value_currency, personal_data, special_category_data, third_party_confidential, "
            "leaves_nigeria, privacy_flag, answers, status, tier_rationale, proposed_route, "
            "record_class) "
            "VALUES (:id, :ref, 'DSN', :type, :requester, :subject, 'NGN', false, false, "
            "false, false, false, '{}', 'submitted', '[]', CAST(:route AS jsonb), 'test')"
        ),
        {
            "id": record,
            "ref": f"TC-{record.hex[:10]}",
            "type": type_id,
            "requester": requester,
            "subject": f"TEST-CLASSIFY {type_code}",
            "route": None if route is None else json.dumps(route),
        },
    )
    return record


def _audit(session, number: str) -> list:
    return session.execute(
        text(
            "SELECT before_state, after_state FROM audit_event "
            "WHERE action = 'classification_changed' AND object_id = :number"
        ),
        {"number": number},
    ).all()


@needs_database
def test_confirming_as_proposed_records_no_change_and_a_changed_one_is_audited():
    setup = _bypass()
    route = {"agreement_type": "service_agreement", "template": None}
    same = _request(setup, "provide_services", route)
    changed = _request(setup, "provide_services", route)
    setup.commit()
    setup.close()

    client = _client("adaeze.okafor@dsn.example")
    kept = client.post(f"/api/v1/triage/{same}/accept", json={})
    assert kept.status_code in (200, 201), kept.text

    too_long = client.post(
        f"/api/v1/triage/{changed}/accept",
        json={"agreement_type": "nda_mutual", "classification_change_reason": "x" * 501},
    )
    assert too_long.status_code == 422
    assert "classification_change_reason" in too_long.json()["field_errors"]

    moved = client.post(
        f"/api/v1/triage/{changed}/accept",
        json={"agreement_type": "nda_mutual", "classification_change_reason": "It is an NDA."},
    )
    assert moved.status_code in (200, 201), moved.text

    check = _bypass()
    try:
        assert _audit(check, kept.json()["number"]) == []
        [(before, after)] = _audit(check, moved.json()["number"])
        assert before["agreement_type"] == "service_agreement"
        assert after["agreement_type"] == "nda_mutual"
        assert after["reason"] == "It is an NDA."
        stored = check.execute(
            text("SELECT agreement_type FROM matter WHERE number = :n"),
            {"n": moved.json()["number"]},
        ).scalar()
        assert stored == "nda_mutual"
    finally:
        check.close()


@needs_database
def test_a_change_to_an_existing_agreement_needs_the_agreement_or_a_reason():
    setup = _bypass()
    record = _request(setup, "change_existing", {"agreement_type": "other", "template": None})
    elsewhere = setup.execute(
        text("SELECT id FROM contract WHERE entity = 'EAI' AND status = 'active' LIMIT 1")
    ).scalar()
    setup.commit()
    setup.close()

    client = _client("adaeze.okafor@dsn.example")
    bare = client.post(f"/api/v1/triage/{record}/accept", json={})
    assert bare.status_code == 422
    assert {"related_contract_id", "contract_unlisted_reason"} <= set(bare.json()["field_errors"])

    if elsewhere:
        foreign = client.post(
            f"/api/v1/triage/{record}/accept", json={"related_contract_id": str(elsewhere)}
        )
        assert foreign.status_code == 422
        assert "related_contract_id" in foreign.json()["field_errors"]

    reasoned = client.post(
        f"/api/v1/triage/{record}/accept",
        json={"contract_unlisted_reason": "Signed on paper in 2019, never uploaded."},
    )
    assert reasoned.status_code in (200, 201), reasoned.text


@needs_database
def test_a_requester_sees_only_their_own_organisations_agreements():
    eai = _client("ngozi.adeyemi@dsn.example")
    assert eai.get("/api/v1/requests/agreement-names", params={"entity": "DSN"}).status_code == 404
    response = eai.get("/api/v1/requests/agreement-names", params={"entity": "EAI"})
    assert response.status_code == 200, response.text
    rows = response.json()
    assert all(set(row) == {"id", "name", "reference", "effective_date"} for row in rows)

    check = _bypass()
    try:
        entities = {
            check.execute(
                text("SELECT entity FROM contract WHERE id = :id"), {"id": row["id"]}
            ).scalar()
            for row in rows
        }
    finally:
        check.close()
    assert entities <= {"EAI"}
