"""Matter history: plain descriptions, role filling and technical gating."""

import uuid
from datetime import UTC, datetime

import pytest

from app.api.v1.history import matter_history
from app.core import audit
from app.core.errors import NotFound
from app.core.security import Principal
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.session import AppSession, apply_security_context
from app.domain.enums import MatterState
from app.services import audit_text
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
        title="TEST-AUDIT matter",
        entity=entity,
        status=MatterState.ACCEPTED.value,
        record_class="test",
    )
    session.add(matter)
    session.flush()
    return matter


@needs_database
def test_history_describes_events_and_gates_technical_details():
    session = _bypass()
    try:
        matter = _matter(session)
        document = Document(
            matter_id=matter.id,
            entity=matter.entity,
            name="TEST-AUDIT draft",
            content_hash="a" * 64,
            version=3,
            record_class="test",
        )
        session.add(document)
        session.flush()
        counsel = _principal(["counsel"], ["DSN"])
        audit.record(
            session,
            action="approval_decided",
            object_type="approval",
            object_id=str(uuid.uuid4()),
            actor_id=counsel.user_id,
            actor_label=counsel.name,
            entity=matter.entity,
            matter_id=matter.id,
            principal=counsel,
            reason="Checked with the requester on a call.",
            related_type="document",
            related_id=str(document.id),
            after_state={"decision": "approved"},
        )
        session.flush()

        as_counsel = matter_history(matter.id, session, counsel)
        assert as_counsel["items"], "history should carry the recorded event"
        first = as_counsel["items"][0]
        assert first["technical"] is None
        assert first["actor_role"] == "counsel"
        assert matter.number in first["description"]
        assert str(document.id) not in first["description"]
        assert first["related_version"] == "version 3"

        head = _principal(["head_of_legal"], ["DSN"])
        as_head = matter_history(matter.id, session, head)
        assert as_head["items"][0]["technical"] is not None
        assert as_head["items"][0]["technical"]["action"] == "approval_decided"
    finally:
        session.rollback()
        session.close()


@needs_database
def test_history_is_not_found_across_entities_and_describe_hides_uuids():
    session = _bypass()
    try:
        matter = _matter(session)
        outsider = _principal(["requester"], ["EAI"])
        with pytest.raises(NotFound):
            matter_history(matter.id, session, outsider)

        raw_id = str(uuid.uuid4())
        event = audit.record(
            session,
            action="something_new_happened",
            object_type="document",
            object_id=raw_id,
            actor_label="Test Actor",
            entity=matter.entity,
            matter_id=matter.id,
        )
        session.flush()
        described = audit_text.describe_many(session, [event])[event.id]
        assert raw_id not in described
        assert event.digest not in described
        assert "Test Actor" in described
    finally:
        session.rollback()
        session.close()
