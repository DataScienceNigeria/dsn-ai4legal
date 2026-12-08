"""Google Drive review: the link rule, and what a pull refuses.

The link decides which file the service account reads, so a host or path
that only looks like Google must never pass. A pull must never store
something that is not a Word document, whatever Drive sends back.
"""

import uuid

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


def _client_and_headers():
    from app.main import app

    client = TestClient(app)
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "adaeze.okafor@dsn.example", "password": "Lop-Demo-2026"},
    )
    if token.status_code != 200:
        pytest.skip("The demo account is not seeded in this database.")
    return client, {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": "EAI"}


def _first(sql: str):
    from sqlalchemy import text

    from app.db.session import owner_engine

    with owner_engine.connect() as connection:
        return connection.execute(text(sql)).first()


def _meta(version: str) -> drive.DriveMeta:
    return drive.DriveMeta(
        name="Agreement",
        mime_type=drive.DOCX,
        version=version,
        modified_at="2026-12-04T10:00:00Z",
        modified_by_name="Ngozi Eze",
        modified_by_email="ngozi.eze@dsn.example",
        trashed=False,
        size=100,
    )


@needs_database
def test_a_failed_pull_stores_nothing_and_quotes_a_reference(monkeypatch, own_eai_draft):
    from sqlalchemy import select, text
    from sqlalchemy.orm import Session

    from app.db.models.document import Document
    from app.db.session import owner_engine

    client, headers = _client_and_headers()
    document_id, _ = own_eai_draft

    def sign_in_page(file_id: str, meta: drive.DriveMeta, **kw) -> drive.DriveFile:
        return drive.DriveFile(data=b"<!DOCTYPE html><html><body>Sign in</body></html>", meta=meta)

    def must_not_download(file_id: str, meta: drive.DriveMeta, **kw) -> drive.DriveFile:
        raise AssertionError("An unchanged Drive revision must not be downloaded.")

    saved = client.put(
        f"/api/v1/documents/{document_id}/drive-link",
        json={"url": f"https://docs.google.com/document/d/{FILE_ID}/edit"},
        headers=headers,
    )
    assert saved.status_code == 200

    monkeypatch.setattr(drive, "metadata", lambda file_id, **kw: _meta("7"))
    monkeypatch.setattr(drive, "download", sign_in_page)
    pulled = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=headers)
    assert pulled.status_code == 422
    assert "Reference: " in pulled.json()["message"]

    with owner_engine.begin() as connection:
        connection.execute(
            text("update document set drive_version = '7' where id = :id"),
            {"id": document_id},
        )
    monkeypatch.setattr(drive, "download", must_not_download)
    unchanged = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=headers)
    assert unchanged.status_code == 200
    assert unchanged.json()["id"] == str(document_id)
    assert unchanged.json()["drive_modified_by_email"] == "ngozi.eze@dsn.example"

    with Session(owner_engine) as session:
        newer = session.execute(
            select(Document.id).where(Document.supersedes_id == document_id)
        ).all()
    assert not newer


@needs_database
def test_signed_and_superseded_copies_refuse_a_pull_and_source_saves_are_closed(own_eai_draft):
    from sqlalchemy.orm import Session

    from app.db.models.document import Document
    from app.db.session import owner_engine

    client, headers = _client_and_headers()
    signed = _first(
        "select id from document where entity = 'EAI' and immutable "
        "and document_type = 'executed' limit 1"
    )
    draft = own_eai_draft
    if signed is None:
        pytest.skip("No signed copy or open draft is seeded for EAI in this database.")

    refused = client.post(f"/api/v1/documents/{signed[0]}/drive-pull", headers=headers)
    assert refused.status_code == 409
    assert refused.json()["message"].startswith("Signed copy.")
    shown = client.get(f"/api/v1/documents/{signed[0]}", headers=headers).json()
    assert shown["drive_closed"].startswith("Signed copy.")

    with Session(owner_engine) as session:
        original = session.get(Document, draft[0])
        successor = Document(
            matter_id=original.matter_id,
            entity=original.entity,
            name=original.name,
            version=original.version + 1,
            content_hash=uuid.uuid4().hex * 2,
            supersedes_id=original.id,
        )
        session.add(successor)
        session.commit()
        successor_id = successor.id
    try:
        refused = client.post(f"/api/v1/documents/{draft[0]}/drive-pull", headers=headers)
        assert refused.status_code == 409
        assert refused.json()["message"].startswith("Superseded by version")
    finally:
        with Session(owner_engine) as session:
            session.delete(session.get(Document, successor_id))
            session.commit()

    saved = client.put(
        f"/api/v1/documents/{draft[0]}/source",
        files={"file": ("x.docx", b"x", drive.DOCX)},
        headers=headers,
    )
    assert saved.status_code == 409
    assert "Google Drive" in saved.json()["message"]
