"""Delete in the library retires an item and never erases it.

Only Head of Legal or an admin may do it, the item leaves the library at once,
and a restore puts it back as it was.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ValidationFailed
from app.main import app
from app.services.retirement import REASON_MAX, REASON_MIN, clean_reason
from tests.conftest import needs_database


def test_a_reason_is_required_and_bounded():
    assert clean_reason("a" * REASON_MIN) == "a" * REASON_MIN
    assert clean_reason("a" * REASON_MAX) == "a" * REASON_MAX
    for bad in ("", "  ", "a" * (REASON_MIN - 1), "a" * (REASON_MAX + 1)):
        with pytest.raises(ValidationFailed):
            clean_reason(bad)


def _headers(client: TestClient, email: str) -> dict:
    token = client.post(
        "/api/v1/auth/token", json={"email": email, "password": "Lop-Demo-2026"}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Entity": "EAI"}


@needs_database
def test_only_the_legal_lead_retires_and_a_restore_brings_it_back():
    client = TestClient(app)
    lead = _headers(client, "adaeze.okafor@dsn.example")
    counsel = _headers(client, "ifeoma.chukwu@dsn.example")
    clauses = client.get("/api/v1/clauses", headers=lead).json()
    if not clauses:
        pytest.skip("No clause is seeded in this database.")
    clause = clauses[0]
    path = f"/api/v1/library/clause/{clause['id']}"

    refused = client.post(f"{path}/retire", headers=counsel, json={"reason": "Out of date"})
    assert refused.status_code == 403

    retired = client.post(f"{path}/retire", headers=lead, json={"reason": "Out of date"})
    try:
        assert retired.status_code == 200
        listed = {c["id"] for c in client.get("/api/v1/clauses", headers=lead).json()}
        assert clause["id"] not in listed
        again = client.post(f"{path}/retire", headers=lead, json={"reason": "Again"})
        assert again.status_code == 409
    finally:
        client.post(f"{path}/restore", headers=lead)

    listed = {c["id"] for c in client.get("/api/v1/clauses", headers=lead).json()}
    assert clause["id"] in listed
