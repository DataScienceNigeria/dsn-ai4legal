"""Master data: merge second person review, PATCH version and verification."""

import uuid
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import delete, select

from app.api.v1.counterparties import MergeDecision, decide_merge, merge, update_counterparty
from app.core.errors import Conflict
from app.core.security import Principal
from app.db.models.counterparty import Counterparty, CounterpartyMergeRequest, CounterpartyVersion
from app.db.models.matter import Matter
from app.db.session import AppSession, apply_security_context
from app.schemas.governance import CounterpartyUpdate, MergeRequest
from tests.conftest import needs_database


def _principal(roles, entities, user_id=None):
    return Principal(
        user_id=str(user_id or uuid.uuid4()),
        subject="t",
        name="Test",
        email="t@example.test",
        roles=roles,
        entities=entities,
        authenticated_at=datetime.now(UTC),
        extra={"mfa": True},
    )


def _bypass():
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _counterparty(session, name, **kwargs):
    row = Counterparty(
        reference=f"TCP-{uuid.uuid4().hex[:8]}",
        legal_name=name,
        record_class="test",
        **kwargs,
    )
    session.add(row)
    session.flush()
    return row


@needs_database
def test_merge_needs_a_second_person_and_repoints_matters():
    session = _bypass()
    try:
        source = _counterparty(session, "TEST-MASTER Source Limited")
        target = _counterparty(session, "TEST-MASTER Target Limited")
        matter = Matter(
            number=f"TEST-{uuid.uuid4().hex[:8]}",
            title="TEST-MASTER merge matter",
            entity="DSN",
            counterparty_id=source.id,
            record_class="test",
        )
        session.add(matter)
        session.flush()

        proposer = _principal(["counsel"], ["DSN"])
        merge(
            source.id,
            MergeRequest(target_id=target.id, reason="These are the same company."),
            session,
            proposer,
        )
        request_row = session.execute(
            select(CounterpartyMergeRequest).where(
                CounterpartyMergeRequest.source_id == source.id
            )
        ).scalar_one()
        target_id = target.id
        third = _counterparty(session, "TEST-MASTER Third Limited")
        merge(
            target.id,
            MergeRequest(target_id=third.id, reason="Chain check for the merge review."),
            session,
            proposer,
        )
        with pytest.raises(Conflict):
            decide_merge(
                request_row.id,
                MergeDecision(decision="approved", reason="Confirmed same company."),
                session,
                _principal(["counsel"], ["DSN"]),
            )
        session.execute(
            delete(CounterpartyMergeRequest).where(
                CounterpartyMergeRequest.source_id == target.id
            )
        )

        with pytest.raises(Conflict):
            decide_merge(
                request_row.id,
                MergeDecision(decision="approved", reason="Confirmed same company."),
                session,
                proposer,
            )

        approver = _principal(["counsel"], ["DSN"])
        result = decide_merge(
            request_row.id,
            MergeDecision(decision="approved", reason="Confirmed same company."),
            session,
            approver,
        )
        session.flush()
        session.expire_all()
        assert result["status"] == "approved"
        assert session.get(Matter, matter.id).counterparty_id == target_id
        assert session.get(Counterparty, source.id).merged_into_id == target_id
        assert "TEST-MASTER Source Limited" in (
            session.get(Counterparty, target_id).former_names or []
        )
    finally:
        session.rollback()
        session.close()


@needs_database
def test_patch_writes_a_version_and_resets_verification():
    session = _bypass()
    try:
        record = _counterparty(
            session,
            "TEST-MASTER Verified Limited",
            registration_number="RC-TEST-MASTER-1",
            verification_status="verified",
            verified_source="CAC search",
            verified_on=date.today(),
        )
        result = update_counterparty(
            record.id,
            CounterpartyUpdate(
                legal_name="TEST-MASTER Renamed Limited",
                reason="Correction from the register search.",
            ),
            session,
            _principal(["counsel"], ["DSN"]),
        )
        session.flush()
        session.expire_all()
        version = session.execute(
            select(CounterpartyVersion).where(
                CounterpartyVersion.counterparty_id == record.id
            )
        ).scalar_one()
        assert version.version == 1
        assert version.snapshot["legal_name"] == "TEST-MASTER Verified Limited"
        assert version.reason == "Correction from the register search."
        assert session.get(Counterparty, record.id).verification_status == "unverified"
        assert result.verification_status == "unverified"
    finally:
        session.rollback()
        session.close()
