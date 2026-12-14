"""AI governance: entity-scoped retrieval and proposed draft acceptance."""

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.ai.retrieval import retrieve
from app.api.v1.ai import DraftDecision, decide_ai_draft
from app.core.errors import ValidationFailed
from app.core.security import Principal
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.models.platform import MemoryChunk
from app.db.session import AppSession, apply_security_context
from app.domain.enums import MatterState
from tests.conftest import needs_database


def _principal(roles: list[str], entities: list[str]) -> Principal:
    return Principal(
        user_id=str(uuid.uuid4()),
        subject="t",
        name="Test Actor",
        email="t@example.test",
        roles=roles,
        entities=entities,
        authenticated_at=datetime.now(UTC),
    )


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _matter(session, entity: str = "DSN") -> Matter:
    matter = Matter(
        number=f"TEST-{uuid.uuid4().hex[:8]}",
        title="TEST-AI matter",
        entity=entity,
        status=MatterState.ACCEPTED.value,
        record_class="test",
    )
    session.add(matter)
    session.flush()
    return matter


def _chunk(session, entity: str, word: str) -> MemoryChunk:
    chunk = MemoryChunk(
        entity=entity,
        source_type="clause",
        source_reference=f"TEST-{entity}-{uuid.uuid4().hex[:8]}",
        title=f"TEST {word}",
        body=f"A clause mentioning {word} for retrieval testing.",
    )
    session.add(chunk)
    session.flush()
    return chunk


@needs_database
def test_retrieval_for_one_entity_never_returns_the_other_entity():
    session = _bypass()
    try:
        word = f"Zqxwv{uuid.uuid4().hex[:8]}"
        _chunk(session, "EAI", word)
        _chunk(session, "DSN", word)
        results = retrieve(session, word, "DSN", limit=8)
        assert results, "the DSN chunk should be found"
        assert all(item.chunk.entity == "DSN" for item in results)
    finally:
        session.rollback()
        session.close()


@needs_database
def test_ai_draft_stays_proposed_until_legal_accepts_it():
    session = _bypass()
    try:
        matter = _matter(session)
        draft = Document(
            matter_id=matter.id,
            entity=matter.entity,
            name="TEST-AI first draft",
            content_hash="b" * 64,
            version=1,
            record_class="test",
            ai_proposed=True,
        )
        session.add(draft)
        session.flush()
        counsel_row = session.execute(
            select(User).where(User.work_email == "chidi.nwosu@dsn.example")
        ).scalar_one()
        counsel = Principal(
            user_id=str(counsel_row.id),
            subject="t",
            name=counsel_row.name,
            email=counsel_row.work_email,
            roles=["counsel"],
            entities=["DSN"],
            authenticated_at=datetime.now(UTC),
        )

        assert matter.status == MatterState.ACCEPTED.value

        with pytest.raises(ValidationFailed):
            decide_ai_draft(
                draft.id,
                DraftDecision(decision="reject", reason="short"),
                session,
                counsel,
            )

        result = decide_ai_draft(
            draft.id,
            DraftDecision(decision="accept"),
            session,
            counsel,
        )
        session.flush()
        assert result["ai_proposed"] is False
        assert draft.ai_proposed is False
        assert draft.accepted_by_id is not None
        assert draft.accepted_at is not None
        assert matter.status == MatterState.DRAFTING.value
    finally:
        session.rollback()
        session.close()


def _head_headers(client: TestClient) -> dict | None:
    token = client.post(
        "/api/v1/auth/token",
        json={"email": "adaeze.okafor@dsn.example", "password": "Lop-Demo-2026"},
    )
    if token.status_code != 200:
        return None
    return {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": "EAI"}


@needs_database
def test_rejecting_an_ai_draft_stores_the_decision_and_blocks_the_next_steps(own_eai_draft):
    from app.db.session import owner_engine
    from app.main import app

    document_id, matter_id = own_eai_draft
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "update document set ai_proposed = true, accepted_at = null, "
                "accepted_by_id = null, "
                "input_values = coalesce(input_values, '{}'::jsonb) - 'ai_rejected' "
                "where id = :d"
            ),
            {"d": document_id},
        )
        head_id = connection.execute(
            text("select id from app_user where work_email = 'adaeze.okafor@dsn.example'")
        ).scalar()
    if head_id is None:
        pytest.skip("The demo accounts are not seeded in this database.")

    client = TestClient(app)
    headers = _head_headers(client)
    if headers is None:
        pytest.skip("The demo accounts are not seeded in this database.")

    reason = "TEST rejection: the draft invents a liability cap with no source."
    url = f"/api/v1/ai/drafts/{document_id}/accept"
    rejected = client.post(url, json={"decision": "reject", "reason": reason}, headers=headers)
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["decision"] == "reject"
    assert rejected.json()["document_id"] == str(document_id)

    with owner_engine.connect() as connection:
        stored = connection.execute(
            text(
                "select ai_proposed, accepted_at, input_values, open_items "
                "from document where id = :d"
            ),
            {"d": document_id},
        ).first()
        audit = connection.execute(
            text(
                "select actor_id, reason from audit_event where action = 'ai_draft_rejected' "
                "and object_type = 'document' and object_id = :d "
                "order by sequence desc limit 1"
            ),
            {"d": str(document_id)},
        ).first()
    assert stored is not None
    values = stored[2] or {}
    assert stored[0] is True
    assert stored[1] is None
    assert values["ai_rejected"] is True
    assert values["ai_rejection_reason"] == reason
    assert values["ai_rejected_by_id"] == str(head_id)
    assert values["ai_rejected_at"]
    assert any(reason in item for item in stored[3])
    assert audit is not None
    assert str(audit[0]) == str(head_id)
    assert audit[1] == reason

    for payload in ({"decision": "accept"}, {"decision": "reject", "reason": reason}):
        again = client.post(url, json=payload, headers=headers)
        assert again.status_code == 409, again.text
        assert again.json()["code"] == "conflict"

    blocked = client.post(
        f"/api/v1/matters/{matter_id}/approvals",
        json={"document_id": str(document_id)},
        headers=headers,
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "refused"
    assert "open approvals" in blocked.json()["message"]


@needs_database
def test_gateway_refuses_an_inactive_connector_without_calling_a_model(monkeypatch):
    from app.ai.gateway import CapabilityCall, invoke
    from app.ai.providers import PROVIDERS
    from app.core.errors import Refused
    from app.db.models.platform import Connector
    from app.domain.enums import DataClass

    called = []

    def bomb(request, route):
        called.append(route)
        raise AssertionError("An outbound model call was made for a switched-off connector.")

    monkeypatch.setattr(PROVIDERS["openai"], "complete", bomb)
    monkeypatch.setattr("app.ai.gateway.available_routes", lambda: {"enterprise-lg"})

    session = _bypass()
    try:
        connector = session.execute(
            select(Connector).where(Connector.code == "ai_hosted")
        ).scalar_one_or_none()
        if connector is None:
            pytest.skip("No ai_hosted connector is seeded in this database.")
        connector.active = False
        session.flush()
        with pytest.raises(Refused) as exc:
            invoke(
                session,
                CapabilityCall(
                    capability_code="ai_first_draft",
                    entity="DSN",
                    data_class=DataClass.PUBLIC,
                    system="TEST system prompt.",
                    user_content="TEST user content for the connector guard.",
                    output_schema={
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                    },
                ),
            )
        assert exc.value.status_code == 409
        assert connector.name in exc.value.reasons[0]
        assert "not active" in exc.value.reasons[0]
        assert called == []
    finally:
        session.rollback()
        session.close()
