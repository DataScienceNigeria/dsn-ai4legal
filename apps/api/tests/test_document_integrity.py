"""A reader sees "verified" worked out on the server; only Head of Legal and Auditor see hashes."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core import context
from app.schemas.matters import DocumentOut
from tests.conftest import needs_database


def _document_out() -> DocumentOut:
    return DocumentOut.model_construct(
        id=uuid.uuid4(),
        matter_id=None,
        name="NDA",
        document_type="draft",
        version=1,
        template_version_ref=None,
        clause_versions=[],
        content_hash="a" * 64,
        classification="confidential",
        immutable=False,
        novel_clause_count=0,
    )


def test_the_document_hash_is_sent_only_to_head_of_legal_and_auditor():
    shown = {}
    for roles in (["counsel"], ["management"], ["head_of_legal", "counsel"], ["auditor"]):
        token = context.set_context(context.RequestContext(roles=roles))
        try:
            shown[roles[0]] = _document_out().model_dump(include={"content_hash"})["content_hash"]
        finally:
            context.reset_context(token)
    assert shown == {
        "counsel": None,
        "management": None,
        "head_of_legal": "a" * 64,
        "auditor": "a" * 64,
    }


@needs_database
def test_integrity_is_checked_on_the_server_and_a_change_is_audited(own_eai_draft):
    from app.db.session import owner_engine
    from app.main import app

    document_id, _ = own_eai_draft
    client = TestClient(app)
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "adaeze.okafor@dsn.example", "password": "Lop-Demo-2026"},
    )
    headers = {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": "EAI"}
    url = f"/api/v1/documents/{document_id}/integrity"

    from app.db.models.document import Document
    from app.db.session import OwnerSession
    from app.services.integrity import _wording_hashes

    with OwnerSession() as session, session.begin():
        document = session.get(Document, document_id)
        document.storage_key = None
        document.content_hash = sorted(_wording_hashes(document))[0]

    first = client.get(url, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "verified"

    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "update document set storage_key = null, blocks = jsonb_set(blocks, '{0,text}', "
                "'\"TEST wording changed outside the platform.\"') where id = :id"
            ),
            {"id": document_id},
        )
    changed = client.get(url, headers=headers)
    assert changed.json()["status"] == "changed"
    with owner_engine.connect() as connection:
        logged = connection.execute(
            text(
                "select count(*) from audit_event where action = 'document_integrity_failed' "
                "and object_id = :id"
            ),
            {"id": str(document_id)},
        ).scalar()
    assert logged == 1
