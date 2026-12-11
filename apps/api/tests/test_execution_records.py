"""Execution records: a signed agreement waits for a Legal person to verify it."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core.security import Principal
from app.db.models.contract import Contract
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.organisation import User
from app.db.session import owner_session
from app.services.execution import create_executed_record
from tests.conftest import needs_database


def _matter_and_draft(db):
    matters = db.execute(
        select(Matter).where(
            Matter.id.not_in(
                select(Contract.matter_id).where(
                    Contract.authoritative.is_(True),
                    Contract.status != "superseded",
                    Contract.matter_id.is_not(None),
                )
            )
        )
    ).scalars()
    for matter in matters:
        approved = db.execute(
            select(Document).where(Document.matter_id == matter.id).limit(1)
        ).scalar_one_or_none()
        if approved is not None:
            return matter, approved
    return None, None


@needs_database
def test_execution_creates_a_verification_required_record():
    with owner_session() as db:
        matter, approved = _matter_and_draft(db)
        if matter is None:
            pytest.skip("No matter without an executed agreement has a document.")
        contract = create_executed_record(
            db,
            matter=matter,
            approved_document=approved,
            executed_file=None,
            executed_filename="signed.pdf",
            executed_mime="application/pdf",
            signing_date=None,
            signatories=["A Signatory"],
            recorded_by=None,
            source="wet_ink",
            certificate=None,
        )
        assert contract.status == "verification_required"
        assert contract.executed_document_id is None
        assert contract.record_class == matter.record_class
        assert contract.template_version_ref == approved.template_version_ref

        from app.api.v1.contracts import _verification_out

        recorder = db.execute(
            select(User).where(User.work_email == "chidi.nwosu@dsn.example")
        ).scalar_one()
        contract.recorded_by_id = recorder.id

        def caller(user_id, roles):
            return Principal(
                user_id=str(user_id),
                subject="t",
                name="T",
                email="t@example.test",
                roles=roles,
                entities=[matter.entity],
                authenticated_at=datetime.now(UTC),
            )

        assert _verification_out(db, contract, caller(recorder.id, ["counsel"])).can_verify
        admin = _verification_out(db, contract, caller(uuid.uuid4(), ["admin"]))
        assert not admin.can_verify
        assert "Legal Associate or the Head of Legal" in admin.cannot_verify_reason
        db.rollback()


@needs_database
def test_the_checklist_names_what_is_still_missing():
    from app.api.v1.contracts import _checklist

    with owner_session() as db:
        matter, approved = _matter_and_draft(db)
        if matter is None:
            pytest.skip("No matter without an executed agreement has a document.")
        contract = create_executed_record(
            db,
            matter=matter,
            approved_document=approved,
            executed_file=None,
            executed_filename="signed.pdf",
            executed_mime="application/pdf",
            signing_date=None,
            signatories=["A Signatory"],
            recorded_by=None,
            source="wet_ink",
            certificate=None,
        )
        checks = {check.key: check for check in _checklist(db, contract)}
        assert {"signed_file", "parties", "classification", "dates"} <= set(checks)
        assert checks["signed_file"].ok is False
        assert checks["dates"].ok is False
        db.rollback()


@needs_database
def test_a_wet_ink_execution_with_a_signed_file_is_recorded():
    import io
    import uuid
    from datetime import UTC, date, datetime

    from fastapi import UploadFile
    from sqlalchemy import text

    from app.api.v1.approvals import wet_ink
    from app.core.security import Principal
    from app.db.models.contract import Approval
    from app.db.session import AppSession, apply_security_context
    from app.domain.enums import ApprovalDecision, MatterState

    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    try:
        user_id = session.execute(
            text("SELECT id FROM app_user WHERE work_email = 'chidi.nwosu@dsn.example'")
        ).scalar()
        if user_id is None:
            pytest.skip("The demo accounts are not seeded in this database.")
        matter = Matter(
            number=f"TEST-{uuid.uuid4().hex[:8]}",
            title="TEST-EXEC wet ink",
            entity="DSN",
            status=MatterState.IN_APPROVAL.value,
            agreement_type="service_agreement",
        )
        session.add(matter)
        session.flush()
        approved = Document(
            matter_id=matter.id, entity="DSN", name="TEST-EXEC draft", content_hash="c" * 64
        )
        session.add(approved)
        session.add(
            Approval(
                matter_id=matter.id,
                document_hash=approved.content_hash,
                step_name="Legal",
                decision=ApprovalDecision.APPROVED.value,
            )
        )
        session.flush()
        counsel = Principal(
            user_id=str(user_id),
            subject="t",
            name="Test",
            email="t@example.test",
            roles=["counsel"],
            entities=["DSN"],
            authenticated_at=datetime.now(UTC),
            extra={"mfa": True},
        )
        pdf = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
        )
        wet_ink(
            matter.id,
            session,
            counsel,
            approved_document_id=approved.id,
            signed_file=UploadFile(filename="signed.pdf", file=io.BytesIO(pdf)),
            signature_date=date.today(),
            signatories="Ada Lovelace",
            reason="Signed in person at the counterparty office.",
        )
        contract = session.execute(
            select(Contract).where(Contract.matter_id == matter.id)
        ).scalar_one()
        executed = session.get(Document, contract.executed_document_id)
        assert executed.immutable is True
        assert executed.contract_id == contract.id
        assert contract.executed_outside_platform is True
    finally:
        session.rollback()
        session.close()
