"""AI governance: entity-scoped retrieval and proposed draft acceptance."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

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
