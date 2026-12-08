"""Records reached by id stay inside the caller's matter and entity.

Each test names one hole the December sweep closed: a document from another
matter routed through this one, a matter handed to someone who cannot own it,
a triage request read across entities, a portal prefix that matched a longer
path, a search term whose wildcards matched everything, a notification sweep
with no target, and a counterparty edit that stopped at the editor's entity.
"""

import io
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import UploadFile
from sqlalchemy import text

from app.api.v1.approvals import open_approvals, wet_ink
from app.api.v1.matters import reassign, triage_detail
from app.core.errors import NotFound, ValidationFailed
from app.core.portal import portal_route_allowed
from app.core.security import Principal
from app.db.models.contract import Approval
from app.db.models.counterparty import Counterparty
from app.db.models.document import Document
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import Matter
from app.db.session import AppSession, apply_security_context
from app.domain.enums import ApprovalDecision, MatterState
from app.schemas.matters import ReassignRequest, SignatureRequestCreate
from app.services import executed_agreements, party_details
from tests.conftest import needs_database


def _principal(roles: list[str], entities: list[str]) -> Principal:
    return Principal(
        user_id=str(uuid.uuid4()),
        subject="t",
        name="Test",
        email="t@example.test",
        roles=roles,
        entities=entities,
        authenticated_at=datetime.now(UTC),
    )


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _matter(session, entity: str, counterparty_id=None) -> Matter:
    matter = Matter(
        number=f"TEST-{uuid.uuid4().hex[:8]}",
        title="TEST-SWEEP matter",
        entity=entity,
        status=MatterState.IN_APPROVAL.value,
        counterparty_id=counterparty_id,
    )
    session.add(matter)
    session.flush()
    return matter


def _draft(session, matter: Matter) -> Document:
    draft = Document(
        matter_id=matter.id, entity=matter.entity, name="TEST-SWEEP draft", content_hash="b" * 64
    )
    session.add(draft)
    session.flush()
    return draft


def test_a_portal_prefix_matches_only_on_a_path_segment():
    requester = _principal(["requester"], ["DSN"])
    assert portal_route_allowed(requester, "GET", "/requests")
    assert portal_route_allowed(requester, "GET", "/requests/form")
    assert not portal_route_allowed(requester, "GET", "/requests-admin")
    assert not portal_route_allowed(requester, "GET", "/workspace/notificationsx")


@needs_database
def test_a_document_from_another_matter_is_refused_for_approval_and_wet_ink():
    session = _bypass()
    try:
        here, there = _matter(session, "DSN"), _matter(session, "DSN")
        elsewhere = _draft(session, there)
        counsel = _principal(["counsel"], ["DSN"])
        with pytest.raises(NotFound):
            open_approvals(
                here.id, SignatureRequestCreate(document_id=elsewhere.id), session, counsel
            )
        signed = UploadFile(filename="signed.pdf", file=io.BytesIO(b"%PDF-1.4 test"))
        with pytest.raises(NotFound):
            wet_ink(
                here.id,
                approved_document_id=elsewhere.id,
                signed_file=signed,
                signature_date=date.today(),
                signatories="Ada Lovelace",
                reason="Signed outside the platform for this test.",
                db=session,
                principal=counsel,
            )
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_matter_cannot_go_to_an_owner_without_a_legal_role_or_outside_its_entity():
    session = _bypass()
    try:

        def user(email: str):
            row = session.execute(
                text("SELECT id FROM app_user WHERE work_email = :e"), {"e": email}
            ).first()
            if row is None:
                pytest.skip("The demo accounts are not seeded in this database.")
            return row[0]

        matter = _matter(session, "EAI")
        head = _principal(["head_of_legal"], ["DSN", "EAI"])
        for email in ("tunde.bakare@dsn.example", "chidi.nwosu@dsn.example"):
            with pytest.raises(ValidationFailed) as refused:
                reassign(
                    matter.id, ReassignRequest(owner_id=user(email), reason="x"), session, head
                )
            assert "owner_id" in refused.value.field_errors
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_triage_request_outside_the_caller_entity_is_not_found():
    session = _bypass()
    try:
        record = session.query(RequestRecord).filter(RequestRecord.entity == "EAI").first()
        if record is None:
            pytest.skip("No EAI request in this database.")
        with pytest.raises(NotFound):
            triage_detail(record.id, session, _principal(["counsel"], ["DSN"]))
    finally:
        session.rollback()
        session.close()


@needs_database
def test_wildcards_in_an_agreement_search_are_taken_literally():
    session = _bypass()
    try:
        assert executed_agreements.search(session, "DSN", "%") == []
        assert executed_agreements.search(session, "DSN", "_") == []
    finally:
        session.rollback()
        session.close()


@needs_database
def test_settling_notifications_with_no_target_and_no_section_does_nothing():
    session = _bypass()
    try:
        settled = session.execute(
            text("SELECT dsnlai_resolve_notifications(NULL, ARRAY['approval_waiting'], NULL)")
        ).scalar_one()
        assert settled == 0
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_counterparty_edit_by_single_entity_counsel_flags_the_other_entity_draft():
    session = _bypass()
    try:
        party = Counterparty(
            reference=f"TCP-{uuid.uuid4().hex[:8]}",
            legal_name="TEST-SWEEP Shared Limited",
            registration_number="RC-SWEEP-1",
            addresses=[{"type": "registered", "full": "1 Test Street, Lagos"}],
        )
        session.add(party)
        session.flush()
        matter = _matter(session, "EAI", party.id)
        draft = _draft(session, matter)
        approval = Approval(
            matter_id=matter.id, document_hash=draft.content_hash, step_name="Legal"
        )
        session.add(approval)
        session.flush()
        number, draft_id, approval_id = matter.number, draft.id, approval.id

        apply_security_context(
            session, user_id=None, entities=["DSN"], roles=["counsel"], bypass=False
        )
        before = party_details.identity(party)
        party.legal_name = "TEST-SWEEP Shared Renamed Limited"
        fields = party_details.changed_fields(before, party_details.identity(party))
        summary = party_details.flag_drafts(session, party, fields, "Test")

        assert summary["drafts"] == 1 and summary["approvals"] == 1
        assert number not in summary["matter_numbers"]

        apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
        session.expire_all()
        assert session.get(Document, draft_id).party_details_changed["fields"] == ["legal_name"]
        assert session.get(Approval, approval_id).decision == ApprovalDecision.INVALIDATED.value
    finally:
        session.rollback()
        session.close()


def test_an_administrator_takes_no_legal_decision_and_a_delegation_needs_a_near_end_date():
    from datetime import timedelta

    from app.api.v1.admin import delegation_errors
    from app.core.portal import admin_route_allowed, technical_only
    from app.db.models.organisation import User, UserEntity

    admin = _principal(["admin"], ["DSN", "EAI"])
    assert technical_only(admin)
    assert not technical_only(_principal(["admin", "head_of_legal"], ["DSN"]))
    for method, path in (
        ("POST", "/approvals/{approval_id}/decision"),
        ("POST", "/contracts/{contract_id}/verify"),
        ("POST", "/emergency-access"),
        ("PATCH", "/records/{kind}/{record_id}/record-class"),
    ):
        assert not admin_route_allowed(method, path), path
    assert admin_route_allowed("PATCH", "/users/{user_id}")
    assert admin_route_allowed("GET", "/matters/{matter_id}")

    now = datetime.now(UTC)
    person = User(id=uuid.uuid4(), name="A", work_email="a@x.test", roles=["counsel"])
    person.entities = [UserEntity(entity_code="DSN")]
    stand_in = User(
        id=uuid.uuid4(), name="B", work_email="b@x.test", roles=["counsel"], active=True
    )
    stand_in.entities = [UserEntity(entity_code="DSN")]

    class _Db:
        def get(self, _model, key):
            return {stand_in.id: stand_in, person.id: person}.get(key)

    assert delegation_errors(_Db(), person, stand_in.id, None, now) == {
        "delegate_until": "Set the date the delegation ends."
    }
    assert "delegate_until" in delegation_errors(
        _Db(), person, stand_in.id, now - timedelta(minutes=1), now
    )
    assert "delegate_until" in delegation_errors(
        _Db(), person, stand_in.id, now + timedelta(days=90, minutes=1), now
    )
    assert delegation_errors(_Db(), person, stand_in.id, now + timedelta(days=90), now) == {}
    assert "delegate_id" in delegation_errors(
        _Db(), person, person.id, now + timedelta(days=1), now
    )

    person.delegate_id = stand_in.id
    person.delegate_until = now + timedelta(days=1)
    assert person.active_delegate_id == stand_in.id
    person.delegate_until = now - timedelta(seconds=1)
    assert person.active_delegate_id is None
