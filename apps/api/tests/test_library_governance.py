"""Library governance: the review step, playbook versions, and drafting sources."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.db.session import owner_session
from app.main import app
from app.services.library_workbook import _record_playbook_version
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"


def _headers(client: TestClient, email: str) -> dict:
    token = client.post(
        "/api/v1/auth/token", json={"email": email, "password": PASSWORD}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Entity": "DSN"}


@needs_database
def test_a_template_version_is_submitted_reviewed_and_published_only_by_the_lead(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "", raising=False)
    client = TestClient(app)
    lead = _headers(client, "adaeze.okafor@dsn.example")
    counsel = _headers(client, "chidi.nwosu@dsn.example")

    templates = client.get("/api/v1/templates", headers=lead).json()
    usable = [
        template
        for template in templates
        if not any(version.get("status") == "draft" for version in template.get("versions", []))
    ]
    if not usable:
        pytest.skip("Every seeded template already has an open draft.")
    template = usable[0]

    created = client.post(
        f"/api/v1/templates/{template['code']}/versions",
        headers=counsel,
        json={"change_summary": "Governance test proposal"},
    )
    assert created.status_code == 201, created.text
    reference = created.json()["reference"]

    assert (
        client.post(f"/api/v1/versions/{reference}/submit", headers=counsel).status_code == 200
    )
    self_review = client.post(
        f"/api/v1/versions/{reference}/review",
        headers=counsel,
        json={"decision": "approve"},
    )
    assert self_review.status_code in (403, 409, 422)
    reviewed = client.post(
        f"/api/v1/versions/{reference}/review",
        headers=lead,
        json={"decision": "approve", "note": "Checked"},
    )
    assert reviewed.status_code == 200, reviewed.text

    without_date = client.post(f"/api/v1/versions/{reference}/publish", headers=lead)
    assert without_date.status_code == 422
    assert "review_date" in without_date.json()["field_errors"]

    assert client.post(f"/api/v1/versions/{reference}/publish", headers=counsel).status_code == 403


def test_a_playbook_keeps_each_version_and_an_older_one_stays_readable():
    with owner_session() as db:
        from sqlalchemy import text

        from app.db.models.library import Playbook, PlaybookVersion

        user_id = db.execute(text("select id from app_user limit 1")).scalar_one()
        playbook = Playbook(
            agreement_type="test_type",
            entity="DSN",
            subtype="",
            name="Versioned test playbook",
            version=1,
            required_clauses=[],
            active=False,
            status="approved",
            owner_id=user_id,
        )
        db.add(playbook)
        db.flush()
        record = SimpleNamespace(id=uuid.uuid4(), filename="test.xlsx")

        first = _record_playbook_version(db, playbook, user_id, record)
        playbook.version = 2
        playbook.required_clauses = [{"variant": "TEST-1", "position": "required"}]
        second = _record_playbook_version(db, playbook, user_id, record)

        assert second.version == 2
        assert playbook.current_version_id == second.id
        kept = db.get(PlaybookVersion, first.id)
        assert kept is not None
        assert kept.snapshot["required_clauses"] == []
        db.rollback()


def test_drafting_never_reads_precedents_or_signed_agreements():
    from app.api.v1.ai import DRAFTING_SOURCE_TYPES

    assert "precedent" not in DRAFTING_SOURCE_TYPES
    assert "contract" not in DRAFTING_SOURCE_TYPES
    assert {"clause", "template", "playbook"} <= set(DRAFTING_SOURCE_TYPES)
