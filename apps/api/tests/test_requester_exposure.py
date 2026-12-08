"""Requesters and external counsel never receive internal Legal information.

Every GET a requester can reach is called with their real records, and the
whole JSON body is searched for field names that belong to Legal. A route the
portal does not use answers as not found. The requester status mapping is
checked on its own, because it is the one place the portal explains progress.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import AppSession, apply_security_context
from app.domain import requester_status as rs
from app.domain.enums import MatterState as S
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"
REQUESTERS = ("tunde.bakare@dsn.example", "ngozi.adeyemi@dsn.example")

FORBIDDEN = {
    "suggested_tier",
    "risk_tier",
    "tier",
    "tier_rationale",
    "suggested_owner_id",
    "owner_rationale",
    "privacy_flag",
    "privacy_reasons",
    "special_category_data",
    "third_party_confidential",
    "leaves_nigeria",
    "trigger_reasons",
    "acknowledged_at",
    "triage_notes",
    "content_hash",
    "document_hash",
    "remarks",
    "origin",
    "authoritative",
    "novel_clause_count",
    "playbook",
    "fallback",
    "findings",
    "score",
    "risks",
    "residual_risk_decision",
    "stage_records",
    "assessment",
    "negotiation_notes",
    "risk_class",
    "model",
    "trace",
    "chain_snapshot",
    "responsible_lawyer_id",
    "matter_id",
}

LEGAL_ONLY = (
    "/api/v1/matters",
    "/api/v1/contracts",
    "/api/v1/counterparties",
    "/api/v1/compliance",
    "/api/v1/obligations",
    "/api/v1/workspace/counts",
)


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _keys(value, found: set[str]) -> set[str]:
    if isinstance(value, dict):
        for key, inner in value.items():
            found.add(key)
            _keys(inner, found)
    elif isinstance(value, list):
        for inner in value:
            _keys(inner, found)
    return found


def _paths(session, user_id: str) -> list[str]:
    def ids(sql: str) -> list[str]:
        return [row[0] for row in session.execute(text(sql), {"user": user_id})]

    requests = ids("SELECT id::text FROM request WHERE requester_id = :user")
    contracts = ids(
        "SELECT c.id::text FROM contract c JOIN matter m ON m.id = c.matter_id "
        "WHERE m.requester_id = :user"
    )
    assessments = ids("SELECT id::text FROM assessment WHERE raised_by_id = :user")
    paths = [
        "/api/v1/auth/me",
        "/api/v1/requests/mine",
        "/api/v1/requests/types",
        "/api/v1/requests/form",
        "/api/v1/requests/brief-sections",
        "/api/v1/approvals/awaiting",
        "/api/v1/contracts/mine",
        "/api/v1/assessments/mine",
        "/api/v1/workspace/notifications",
    ]
    for request in requests:
        paths += [
            f"/api/v1/requests/{request}",
            f"/api/v1/requests/{request}/status",
            f"/api/v1/requests/{request}/draft",
        ]
    for contract in contracts:
        paths += [
            f"/api/v1/contracts/{contract}/issues",
            f"/api/v1/contracts/{contract}/change-requests",
        ]
    paths += [f"/api/v1/assessments/{assessment}" for assessment in assessments]
    return paths


def _pending_confirmation(session, user_id: str) -> uuid.UUID | None:
    """A confirmation step waiting on the requester, added for this test only."""
    row = session.execute(
        text(
            "SELECT d.matter_id, d.id, d.content_hash FROM document d "
            "JOIN matter m ON m.id = d.matter_id WHERE m.requester_id = :user "
            "AND m.request_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM approval a WHERE a.matter_id = m.id) LIMIT 1"
        ),
        {"user": user_id},
    ).first()
    if row is None:
        return None
    approval = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO approval (id, matter_id, document_id, document_hash, chain_snapshot, "
            "step_index, step_name, step_mode, approver_id, approver_role, decision, "
            "reminders_sent) VALUES (:id, :matter, :document, :hash, '{}'::jsonb, 0, "
            "'Requester confirms', 'sequential', :user, 'requester', 'pending', 0)"
        ),
        {"id": approval, "matter": row[0], "document": row[1], "hash": row[2], "user": user_id},
    )
    return approval


@needs_database
@pytest.mark.parametrize("email", REQUESTERS)
def test_no_requester_response_carries_an_internal_field(email):
    from app.main import app

    setup = _bypass()
    user_id = setup.execute(
        text("SELECT id::text FROM app_user WHERE work_email = :email"), {"email": email}
    ).scalar()
    if user_id is None:
        setup.close()
        pytest.skip("The demo accounts are not seeded in this database.")
    approval = _pending_confirmation(setup, user_id)
    setup.commit()
    paths = _paths(setup, user_id)
    setup.close()

    try:
        client = TestClient(app)
        token = client.post("/api/v1/auth/token", json={"email": email, "password": PASSWORD})
        headers = {"Authorization": f"Bearer {token.json()['access_token']}"}

        leaks: dict[str, set[str]] = {}
        read = 0
        for path in paths:
            response = client.get(path, headers=headers)
            assert response.status_code in (200, 404), (path, response.status_code)
            if response.status_code == 200:
                read += 1
                found = _keys(response.json(), set()) & FORBIDDEN
                if found:
                    leaks[path] = found
        assert read >= 9
        assert not leaks, leaks

        if approval is not None:
            waiting = client.get("/api/v1/approvals/awaiting", headers=headers).json()
            mine = next(row for row in waiting if row["approval_id"] == str(approval))
            download = client.get(
                f"/api/v1/documents/{mine['document_id']}/download", headers=headers
            )
            assert download.status_code == 200
            assert "x-content-hash" not in download.headers
            unexplained = client.post(
                f"/api/v1/approvals/{approval}/decision",
                json={"decision": "changes_requested"},
                headers=headers,
            )
            assert unexplained.status_code == 422, unexplained.text

        for path in LEGAL_ONLY:
            assert client.get(path, headers=headers).status_code == 404, path
    finally:
        if approval is not None:
            cleanup = _bypass()
            cleanup.execute(text("DELETE FROM approval WHERE id = :id"), {"id": approval})
            cleanup.commit()
            cleanup.close()


@needs_database
def test_external_counsel_reach_only_their_reviews():
    from app.main import app

    client = TestClient(app)
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "olumide.fashola@chambers.example", "password": PASSWORD},
    )
    if token.status_code != 200:
        pytest.skip("The demo consultant is not seeded in this database.")
    headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
    reviews = client.get("/api/v1/consultant-reviews/mine", headers=headers)
    assert reviews.status_code == 200
    assert not _keys(reviews.json(), set()) & FORBIDDEN
    for path in ("/api/v1/requests/mine", "/api/v1/approvals/awaiting", "/api/v1/contracts/mine"):
        assert client.get(path, headers=headers).status_code == 404, path


def test_every_state_maps_to_a_controlled_status_and_who_acts_next():
    for state in S:
        view = rs.resolve(S.ACCEPTED.value, state.value)
        assert view.status in rs.STATUSES, state

    assert rs.resolve(S.RETURNED_FOR_INFORMATION.value, None) == rs.RequesterView(
        rs.INFORMATION_REQUIRED, rs.YOU
    )
    assert rs.resolve(S.IN_TRIAGE.value, None).status == rs.UNDER_REVIEW
    assert rs.resolve(S.ACCEPTED.value, S.RETURNED_FOR_INFORMATION.value).status != (
        rs.INFORMATION_REQUIRED
    )
    assert rs.resolve(S.ACCEPTED.value, S.IN_APPROVAL.value).next_action_by == rs.APPROVER
    assert (
        rs.resolve(S.ACCEPTED.value, S.IN_APPROVAL.value, waiting_on_requester=True).next_action_by
        == rs.YOU
    )
    assert rs.resolve(S.ACCEPTED.value, S.AWAITING_SIGNATURE.value).next_action_by == rs.SIGNATORY
    assert rs.resolve(S.CLOSED_WITHOUT_MATTER.value, None) == rs.RequesterView(rs.CLOSED, None)
    assert rs.resolve(S.ACCEPTED.value, S.EXECUTED.value).status == rs.COMPLETED
