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


class _FakeGoogle:
    """Answers the Drive calls the push makes, and records them."""

    def __init__(self, folders: list[dict], create_status: int = 200):
        self.folders = folders
        self.create_status = create_status
        self.calls: list[tuple[str, str, dict, bytes]] = []

    def __call__(self, method, url, params=None, headers=None, timeout=None, **kw):
        import httpx

        body = kw.get("content") or (str(kw.get("json")).encode() if kw.get("json") else b"")
        self.calls.append((method, url, params or {}, body))
        request = httpx.Request(method, url)
        if method == "GET":
            return httpx.Response(200, json={"files": self.folders}, request=request)
        if url == drive.FILES:
            return httpx.Response(200, json={"id": "new-folder"}, request=request)
        if self.create_status != 200:
            return httpx.Response(
                self.create_status, json={"error": {"errors": [{}]}}, request=request
            )
        return httpx.Response(
            200,
            json={
                "id": FILE_ID,
                "webViewLink": f"https://docs.google.com/document/d/{FILE_ID}/edit",
                "mimeType": drive.GOOGLE_DOC,
                "version": "3",
                "modifiedTime": "2026-12-11T09:00:00Z",
                "lastModifyingUser": {"displayName": "Platform", "emailAddress": "sa@x.example"},
            },
            request=request,
        )


def test_a_push_reuses_the_matter_folder_or_makes_one_and_uploads_a_google_doc(monkeypatch):
    import json

    import httpx

    from app.core.config import settings

    monkeypatch.setattr(settings, "google_drive_shared_drive_id", "shared-drive-1")
    monkeypatch.setattr(drive, "_access_token", lambda: "token")

    existing = _FakeGoogle([{"id": "old-folder"}])
    monkeypatch.setattr(httpx, "request", existing)
    assert drive.matter_folder("MAT-2026-0001") == "old-folder"
    assert [c[0] for c in existing.calls] == ["GET"]
    assert "'MAT-2026-0001'" in existing.calls[0][2]["q"]
    assert existing.calls[0][2]["driveId"] == "shared-drive-1"

    empty = _FakeGoogle([])
    monkeypatch.setattr(httpx, "request", empty)
    assert drive.matter_folder("O'Brien") == "new-folder"
    assert "'O\\'Brien'" in empty.calls[0][2]["q"]
    assert [c[0] for c in empty.calls] == ["GET", "POST"]

    uploaded = drive.upload_google_doc("new-folder", "NDA (version 2)", b"PK\x03\x04docx")
    method, url, params, body = empty.calls[-1]
    assert (method, url, params["uploadType"]) == ("POST", drive.UPLOAD, "multipart")
    metadata = json.loads(body.split(b"\r\n\r\n", 2)[1].split(b"\r\n", 1)[0])
    assert metadata == {
        "name": "NDA (version 2)",
        "mimeType": drive.GOOGLE_DOC,
        "parents": ["new-folder"],
    }
    assert b"PK\x03\x04docx" in body
    assert (uploaded.file_id, uploaded.meta.version) == (FILE_ID, "3")

    monkeypatch.setattr(httpx, "request", _FakeGoogle([], create_status=403))
    with pytest.raises(drive.DriveRefused, match="Contributor"):
        drive.upload_google_doc("new-folder", "NDA", b"PK")

    monkeypatch.setattr(settings, "google_drive_shared_drive_id", "")
    with pytest.raises(drive.DriveUnavailable, match="GOOGLE_DRIVE_SHARED_DRIVE_ID"):
        drive.matter_folder("MAT-2026-0001")


@needs_database
def test_push_links_the_draft_once_and_a_failed_upload_changes_nothing(monkeypatch, own_eai_draft):
    from sqlalchemy import text

    from app.db.session import owner_engine

    client, headers = _client_and_headers()
    document_id, matter_id = own_eai_draft
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "update document set drive_url = null, drive_file_id = null, "
                "drive_version = null where id = :id"
            ),
            {"id": document_id},
        )
    number = _first(f"select number from matter where id = '{matter_id}'")[0]

    def no_upload(*a, **kw):
        raise drive.DriveUnavailable("Google Drive could not be reached. Try again shortly.")

    monkeypatch.setattr(drive, "matter_folder", lambda name: "folder-1")
    monkeypatch.setattr(drive, "upload_google_doc", no_upload)
    failed = client.post(f"/api/v1/documents/{document_id}/drive-push", headers=headers)
    assert failed.status_code == 503
    assert "Reference: " in failed.json()["message"]
    assert _first(f"select drive_url from document where id = '{document_id}'")[0] is None

    folders: list[str] = []

    def to_folder(name):
        folders.append(name)
        return "folder-1"

    def upload(folder, name, data, **kw):
        assert data[:4] == b"PK\x03\x04"
        return drive.Uploaded(
            file_id=FILE_ID,
            url=f"https://docs.google.com/document/d/{FILE_ID}/edit",
            meta=_meta("3"),
        )

    monkeypatch.setattr(drive, "matter_folder", to_folder)
    monkeypatch.setattr(drive, "upload_google_doc", upload)
    pushed = client.post(f"/api/v1/documents/{document_id}/drive-push", headers=headers)
    assert pushed.status_code == 200, pushed.text
    assert folders == [number]
    assert pushed.json()["drive_url"].endswith(f"{FILE_ID}/edit")
    assert pushed.json()["drive_version"] == "3"

    again = client.post(f"/api/v1/documents/{document_id}/drive-push", headers=headers)
    assert again.status_code == 409

    monkeypatch.setattr(drive, "metadata", lambda file_id, **kw: _meta("3"))
    untouched = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=headers)
    assert untouched.status_code == 200
    assert untouched.json()["id"] == str(document_id)

    converted = drive.DriveMeta(**{**_meta("4").__dict__, "modified_by_email": "SA@x.example"})
    monkeypatch.setattr(drive, "service_account_email", lambda: "sa@x.example")
    monkeypatch.setattr(drive, "metadata", lambda file_id, **kw: converted)
    status = client.get(f"/api/v1/documents/{document_id}/drive-status", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["newer_in_drive"] is False
    synced = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=headers)
    assert synced.status_code == 200
    assert (synced.json()["id"], synced.json()["drive_version"]) == (str(document_id), "4")

    monkeypatch.setattr(drive, "metadata", lambda file_id, **kw: _meta("5"))
    edited = client.get(f"/api/v1/documents/{document_id}/drive-status", headers=headers)
    assert edited.json()["newer_in_drive"] is True


@needs_database
def test_counterparty_paper_is_fetched_from_a_drive_link_and_checked_like_an_upload(
    monkeypatch, own_eai_draft
):
    from app.services.generation import GeneratedBlock, GenerationResult, render_docx

    client, headers = _client_and_headers()
    _, matter_id = own_eai_draft
    paper = render_docx(
        GenerationResult(
            blocks=[
                GeneratedBlock(
                    key="1",
                    number="1",
                    heading="Confidentiality",
                    text=f"Their clause {uuid.uuid4()}.",
                    provenance="counterparty",
                    source_reference=None,
                )
            ],
            values={},
            checks=[],
            content_hash="x",
            template_reference="",
            clause_references=[],
        ),
        "Their NDA",
    )
    link = f"https://docs.google.com/document/d/{FILE_ID}/edit"

    def their_file(file_id, **kw):
        assert file_id == FILE_ID
        return drive.DriveFile(data=paper, meta=_meta("5"))

    monkeypatch.setattr(drive, "fetch", their_file)
    added = client.post(
        f"/api/v1/matters/{matter_id}/paper/from-drive", json={"url": link}, headers=headers
    )
    assert added.status_code == 201, added.text
    body = added.json()
    assert (body["document_type"], body["name"], body["drive_url"]) == (
        "counterparty",
        "Agreement.docx",
        None,
    )
    source = _first(
        "select after_state->>'source_link' from audit_event "
        f"where action = 'counterparty_paper_added' and object_id = '{body['id']}'"
    )
    assert source[0] == link

    bad = client.post(
        f"/api/v1/matters/{matter_id}/paper/from-drive",
        json={"url": "https://docs.google.com.evil.example/document/d/x"},
        headers=headers,
    )
    assert bad.status_code == 422 and "url" in bad.json()["field_errors"]

    monkeypatch.setattr(
        drive,
        "fetch",
        lambda file_id, **kw: drive.DriveFile(
            data=b"<!DOCTYPE html><html>Sign in</html>", meta=_meta("6")
        ),
    )
    refused = client.post(
        f"/api/v1/matters/{matter_id}/paper/from-drive", json={"url": link}, headers=headers
    )
    assert refused.status_code == 422


@needs_database
def test_a_document_names_the_latest_version_to_open(own_eai_draft):
    from sqlalchemy import text

    from app.db.session import owner_engine

    client, headers = _client_and_headers()
    document_id, _ = own_eai_draft
    newer_id = uuid.uuid4()
    with owner_engine.begin() as connection:
        columns = [
            row[0]
            for row in connection.execute(
                text(
                    "select column_name from information_schema.columns "
                    "where table_name = 'document' and is_generated = 'NEVER' "
                    "and column_name not in ('id', 'version', 'drive_url', 'drive_file_id', "
                    "'content_hash')"
                )
            )
        ]
        listed = ", ".join(columns)
        connection.execute(
            text(
                "insert into document (id, version, drive_url, drive_file_id, content_hash, "
                f"{listed}) "
                f"select :new, 2, :url, :file, :hash, {listed} from document where id = :id"
            ),
            {
                "new": newer_id,
                "id": document_id,
                "url": f"https://docs.google.com/document/d/{FILE_ID}/edit",
                "file": FILE_ID,
                "hash": newer_id.hex,
            },
        )

    path = f"/api/v1/documents/{document_id}"
    latest = client.get(path, headers=headers).json()["latest"]
    assert (latest["id"], latest["version"], latest["signed"]) == (str(newer_id), 2, False)
    assert latest["drive_url"].endswith(f"{FILE_ID}/edit")

    with owner_engine.begin() as connection:
        connection.execute(
            text("update document set document_type = 'executed' where id = :id"), {"id": newer_id}
        )
    assert client.get(path, headers=headers).json()["latest"]["signed"] is True

    with owner_engine.begin() as connection:
        connection.execute(
            text("update document set document_type = 'counterparty' where id = :id"),
            {"id": newer_id},
        )
    assert client.get(path, headers=headers).json()["latest"]["id"] == str(document_id)
    paper = client.get(f"/api/v1/documents/{newer_id}", headers=headers).json()
    assert paper["latest"] is None
