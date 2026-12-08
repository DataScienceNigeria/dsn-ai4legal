"""Change proposals: one open at a time, with a way past it that is recorded.

A second proposal is refused with the open one named. Others add to it, the
proposer withdraws it, or Head of Legal withdraws or replaces it with a reason.
The proposer is told when someone else touches their proposal.
"""

import io
import uuid
import zipfile

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import needs_database

LEAD = "adaeze.okafor@dsn.example"
COUNSEL = "chidi.nwosu@dsn.example"


def _headers(client: TestClient, email: str) -> dict:
    token = client.post(
        "/api/v1/auth/token", json={"email": email, "password": "Lop-Demo-2026"}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Entity": "DSN"}


def _clause(client: TestClient, lead: dict) -> tuple[str, str]:
    category = f"TPR{uuid.uuid4().hex[:6].upper()}"
    made = client.post(
        "/api/v1/clauses",
        headers=lead,
        json={
            "category": category,
            "name": f"TEST-PROPOSAL {category}",
            "house_position": "Original wording.",
            "change_summary": "TEST-PROPOSAL first version",
        },
    )
    assert made.status_code == 201, made.text
    return category, made.json()["id"]


def _retire(client: TestClient, lead: dict, kind: str, item_id: str) -> None:
    client.post(
        f"/api/v1/library/{kind}/{item_id}/retire",
        headers=lead,
        json={"reason": "TEST-PROPOSAL clean up"},
    )


@needs_database
def test_refusal_names_the_draft_and_additions_notify_the_proposer():
    client = TestClient(app)
    lead, counsel = _headers(client, LEAD), _headers(client, COUNSEL)
    category, clause_id = _clause(client, lead)
    try:
        refused = client.post(
            f"/api/v1/clauses/{category}/versions",
            headers=counsel,
            json={"change_summary": "A second proposal", "house_position": "Other."},
        )
        assert refused.status_code == 409
        body = refused.json()
        reference = f"CLS-{category}-v1.0"
        assert body["code"] == "proposal_open"
        assert reference in body["message"] and "Adaeze Okafor" in body["message"]
        assert body["open_draft"]["reference"] == reference
        assert body["open_draft"]["can_add"] and not body["open_draft"]["can_withdraw"]

        added = client.put(
            f"/api/v1/versions/{reference}/draft",
            headers=counsel,
            json={"change_summary": "Adds a cure period", "house_position": "Revised."},
        )
        assert added.status_code == 200, added.text
        assert added.json()["house_position"] == "Revised."
        assert "Chidi Nwosu: Adds a cure period" in added.json()["change_summary"]

        bell = client.get("/api/v1/workspace/notifications", headers=lead).json()["notifications"]
        assert any(
            n["kind"] == "proposal_change_added" and n["reference"] == reference for n in bell
        )
    finally:
        _retire(client, lead, "clause", clause_id)


@needs_database
def test_withdraw_and_replace_need_the_right_person_and_a_reason():
    client = TestClient(app)
    lead, counsel = _headers(client, LEAD), _headers(client, COUNSEL)
    admin = _headers(client, "emeka.obi@dsn.example")
    other = _headers(client, "amaka.eze@dsn.example")
    category, clause_id = _clause(client, counsel)
    first = f"CLS-{category}-v1.0"
    try:
        assert client.post(f"/api/v1/versions/{first}/reject", headers=other).status_code == 403
        assert (
            client.post(
                f"/api/v1/versions/{first}/reject", headers=admin, json={"reason": "Admin tidy"}
            ).status_code
            == 403
        )
        missing = client.post(f"/api/v1/versions/{first}/reject", headers=lead, json={})
        assert missing.status_code == 422
        assert "reason" in missing.json()["field_errors"]

        proposal = {"change_summary": "A fresh approach", "house_position": "New."}
        not_lead = client.post(
            f"/api/v1/clauses/{category}/versions",
            headers=other,
            json={**proposal, "replaces": first, "replace_reason": "Better"},
        )
        assert not_lead.status_code == 403
        no_reason = client.post(
            f"/api/v1/clauses/{category}/versions",
            headers=lead,
            json={**proposal, "replaces": first},
        )
        assert no_reason.status_code == 422
        replaced = client.post(
            f"/api/v1/clauses/{category}/versions",
            headers=lead,
            json={**proposal, "replaces": first, "replace_reason": "Board asked for a rewrite"},
        )
        assert replaced.status_code == 201, replaced.text
        second = replaced.json()["reference"]

        versions = client.get(f"/api/v1/clauses/{category}", headers=lead).json()["versions"]
        old = next(v for v in versions if v["reference"] == first)
        assert old["status"] == "superseded"
        assert old["closed_reason"] == "Board asked for a rewrite"

        withdrawn = client.post(
            f"/api/v1/versions/{second}/reject",
            headers=lead,
            json={"reason": "Not needed after all"},
        )
        assert withdrawn.status_code == 200
    finally:
        _retire(client, lead, "clause", clause_id)


def _docx(text: str) -> bytes:
    body = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>1. Services. The supplier provides the services.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Override PartName="/word/document.xml" ContentType="'
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        archive.writestr("word/document.xml", body)
    return buffer.getvalue()


@needs_database
def test_a_revised_word_file_with_a_broken_placeholder_is_refused():
    client = TestClient(app)
    lead = _headers(client, LEAD)
    code = f"TPRT{uuid.uuid4().hex[:6].upper()}"
    docx_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    imported = client.post(
        "/api/v1/templates/import",
        headers=lead,
        files={"file": ("t.docx", _docx("Between {{entity_name}} and us."), docx_type)},
        data={
            "name": f"TEST-PROPOSAL {code}",
            "code": code,
            "agreement_type": "service_agreement",
            "applies_to": "DSN",
            "jurisdiction": "Nigeria",
            "source_url": "https://dsn.sharepoint.com/sites/legal/test.docx",
        },
    )
    assert imported.status_code == 201, imported.text
    template_id = client.get(f"/api/v1/templates/{code}", headers=lead).json()["id"]
    try:
        broken = client.put(
            f"/api/v1/templates/{code}/source",
            headers=lead,
            files={"file": ("t.docx", _docx("Between {{Entity Name}} and us."), docx_type)},
            data={"change_summary": "Renames the parties"},
        )
        assert broken.status_code == 422
        assert broken.json()["problems"]
    finally:
        _retire(client, lead, "template", template_id)
