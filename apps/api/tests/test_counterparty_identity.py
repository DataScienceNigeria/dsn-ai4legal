import uuid
from datetime import date

import pytest

from app.api.v1.requests import _picked_counterparty
from app.core.errors import Refused
from app.db.models.contract import Approval, Contract
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.session import AppSession, apply_security_context
from app.domain import intake_form
from app.domain.enums import ApprovalDecision, MatterState
from app.services import party_details
from tests.conftest import needs_database


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _counterparty(session, name: str) -> Counterparty:
    record = Counterparty(
        reference=f"TCP-{uuid.uuid4().hex[:8]}",
        legal_name=name,
        registration_number="RC-TEST-1",
        addresses=[{"type": "registered", "full": "1 Test Street, Lagos"}],
    )
    session.add(record)
    session.flush()
    return record


def test_drafting_is_refused_without_a_linked_counterparty_and_not_found_needs_a_name():
    with pytest.raises(Refused) as refused:
        party_details.require_linked_counterparty(Matter(number="X", title="X"))
    assert "Link a counterparty" in refused.value.detail

    _, errors = intake_form.validate("provide_services", {}, {}, date.today())
    assert errors["counterparty_legal_name"] == "This question needs an answer."
    clean, errors = intake_form.validate(
        "provide_services", {"counterparty_legal_name": "x" * 256}, {}, date.today()
    )
    assert clean["existing_counterparty"] == intake_form.NOT_LISTED["value"]
    assert "counterparty_legal_name" in errors


@needs_database
def test_a_requester_cannot_pick_a_counterparty_their_entity_has_not_worked_with():
    session = _bypass()
    try:
        stranger = _counterparty(session, "TEST-CP Stranger Limited")
        name, problem = _picked_counterparty(session, "DSN", str(stranger.id))
        assert name is None
        assert problem == "Choose a counterparty from the list."
        assert _picked_counterparty(session, "DSN", "not-a-uuid")[1] is not None
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_name_change_flags_the_live_draft_invalidates_its_approval_and_spares_the_snapshot():
    session = _bypass()
    try:
        party = _counterparty(session, "TEST-CP Identity Limited")
        matter = Matter(
            number=f"TEST-{uuid.uuid4().hex[:8]}",
            title="TEST-CP matter",
            entity="DSN",
            status=MatterState.IN_APPROVAL.value,
            counterparty_id=party.id,
        )
        session.add(matter)
        session.flush()
        draft = Document(
            matter_id=matter.id, entity="DSN", name="TEST-CP draft", content_hash="a" * 64
        )
        session.add(draft)
        session.flush()
        approval = Approval(
            matter_id=matter.id, document_hash=draft.content_hash, step_name="Legal"
        )
        session.add(approval)
        executed = Contract(
            reference=f"TEST-{uuid.uuid4().hex[:8]}",
            entity="DSN",
            agreement_type="service_agreement",
            counterparty_id=party.id,
        )
        party_details.take_snapshot(session, executed, None)
        session.add(executed)
        session.flush()

        before = party_details.identity(party)
        party.legal_name = "TEST-CP Identity Renamed Limited"
        fields = party_details.changed_fields(before, party_details.identity(party))
        summary = party_details.flag_drafts(session, party, fields, "Test")
        session.flush()

        assert summary["drafts"] == 1 and summary["approvals"] == 1
        assert draft.party_details_changed["fields"] == ["legal_name"]
        assert approval.decision == ApprovalDecision.INVALIDATED.value
        assert approval.invalidated_by_event
        with pytest.raises(Refused):
            party_details.refuse_if_flagged(draft, "open approvals")
        assert executed.party_snapshot["legal_name"] == "TEST-CP Identity Limited"
        assert executed.party_snapshot["source"] == "execution"
    finally:
        session.rollback()
        session.close()


@needs_database
def test_counsel_outside_the_request_entity_cannot_read_or_link_its_counterparty():
    from datetime import UTC, datetime

    from app.api.v1.counterparties import link_request_counterparty, request_counterparty
    from app.core.errors import NotFound
    from app.core.security import Principal
    from app.db.models.intake import Request as RequestRecord
    from app.schemas.governance import RequestCounterpartyLink

    session = _bypass()
    try:
        record = session.query(RequestRecord).filter(RequestRecord.entity == "EAI").first()
        if record is None:
            pytest.skip("No EAI request in this database.")
        party = _counterparty(session, "TEST-CP Scope Limited")
        dsn_counsel = Principal(
            user_id=str(uuid.uuid4()),
            subject="t",
            name="Test",
            email="t@example.test",
            roles=["counsel"],
            entities=["DSN"],
            authenticated_at=datetime.now(UTC),
        )
        with pytest.raises(NotFound):
            request_counterparty(record.id, session, dsn_counsel)
        with pytest.raises(NotFound):
            link_request_counterparty(
                record.id, RequestCounterpartyLink(counterparty_id=party.id), session, dsn_counsel
            )
    finally:
        session.rollback()
        session.close()
