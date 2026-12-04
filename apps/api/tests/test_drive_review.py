"""Google Drive review: the link rule, and what a pull refuses.

The link decides which file the service account reads, so a host or path
that only looks like Google must never pass. A pull must never store
something that is not a Word document, whatever Drive sends back.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.errors import ValidationFailed
from app.services import drive
from tests.conftest import needs_database

FILE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123"


def test_only_a_google_docs_or_drive_file_link_is_accepted():
    accepted = [
        f"https://docs.google.com/document/d/{FILE_ID}/edit?usp=sharing",
        f"https://drive.google.com/file/d/{FILE_ID}/view",
        f"https://drive.google.com/open?id={FILE_ID}",
        f"  https://docs.google.com/document/d/{FILE_ID}  ",
    ]
    for link in accepted:
        assert drive.file_id_from_link(link) == FILE_ID

    refused = [
        "",
        f"http://docs.google.com/document/d/{FILE_ID}",
        f"https://docs.google.com.evil.example/document/d/{FILE_ID}",
        f"https://docs.google.com/spreadsheets/d/{FILE_ID}",
        f"https://drive.google.com/document/d/{FILE_ID}",
        "https://docs.google.com/document/d/short",
        f"https://docs.google.com/document/d/{FILE_ID}?x=" + "a" * 2048,
    ]
    for link in refused:
        with pytest.raises(ValidationFailed) as refusal:
            drive.file_id_from_link(link)
        assert "url" in refusal.value.field_errors


@needs_database
def test_a_pull_that_returns_something_other_than_a_docx_stores_nothing(monkeypatch):
    from app.main import app

    client = TestClient(app)
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "adaeze.okafor@dsn.example", "password": "Lop-Demo-2026"},
    )
    if token.status_code != 200:
        pytest.skip("The demo account is not seeded in this database.")
    headers = {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": "EAI"}

    from sqlalchemy import select, text

    from app.db.models.document import Document
    from app.db.session import owner_engine

    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "select d.id, d.matter_id from document d where d.entity = 'EAI' "
                "and d.document_type = 'draft' and not d.immutable and d.matter_id is not null "
                "and d.version = (select max(o.version) from document o "
                "where o.matter_id = d.matter_id) limit 1"
            )
        ).first()
    if row is None:
        pytest.skip("No latest EAI draft is seeded in this database.")
    document_id = row[0]

    def sign_in_page(file_id: str) -> drive.DriveFile:
        return drive.DriveFile(
            data=b"<!DOCTYPE html><html><body>Sign in</body></html>",
            name="Agreement",
            mime_type=drive.DOCX,
            version="7",
            modified_at="2026-12-04T10:00:00Z",
        )

    monkeypatch.setattr(drive, "fetch", sign_in_page)
    saved = client.put(
        f"/api/v1/documents/{document_id}/drive-link",
        json={"url": f"https://docs.google.com/document/d/{FILE_ID}/edit"},
        headers=headers,
    )
    assert saved.status_code == 200

    pulled = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=headers)
    assert pulled.status_code == 422

    from sqlalchemy.orm import Session

    with Session(owner_engine) as session:
        newer = session.execute(
            select(Document.id).where(Document.supersedes_id == document_id)
        ).all()
    assert not newer
