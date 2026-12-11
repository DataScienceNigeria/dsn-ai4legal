"""Legal hold blocks deletion and disposal, signed links are user bound."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.api.v1.admin import request_deletion
from app.api.v1.exports import download_export, export_download_link
from app.api.v1.retention import DisposalDecision, HoldCreate, decide_disposal, place_hold
from app.core.errors import NotFound, Refused
from app.core.security import Principal
from app.db.models.contract import Contract
from app.db.models.document import Document
from app.db.models.matter import Matter
from app.db.models.platform import ExportRequest
from app.db.models.retention import DisposalItem
from app.db.session import AppSession, apply_security_context
from app.schemas.governance import DeletionRequestCreate
from app.services import retention, storage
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


@needs_database
def test_a_matter_hold_blocks_a_deletion_request_and_a_disposal():
    session = _bypass()
    try:
        matter = Matter(
            number=f"TEST-{uuid.uuid4().hex[:8]}",
            title="TEST-RETENTION held matter",
            entity="DSN",
            record_class="test",
        )
        session.add(matter)
        session.flush()
        document = Document(
            matter_id=matter.id,
            entity="DSN",
            name="TEST-RETENTION document",
            content_hash="c" * 64,
            record_class="test",
        )
        session.add(document)
        session.flush()
        contract = Contract(
            reference=f"TEST-{uuid.uuid4().hex[:8]}",
            entity="DSN",
            agreement_type="service_agreement",
            matter_id=matter.id,
            record_class="test",
        )
        session.add(contract)
        session.flush()
        own = Document(
            matter_id=matter.id,
            contract_id=contract.id,
            entity="DSN",
            name="TEST-RETENTION contract document",
            content_hash="d" * 64,
            storage_key="test/retention/contract.pdf",
            record_class="test",
        )
        document.storage_key = "test/retention/matter.pdf"
        session.add(own)
        session.flush()
        assert retention.disposal_file_keys(session, "contract", contract.id) == [
            "test/retention/contract.pdf"
        ]

        holder = _principal(["head_of_legal"], ["DSN"])
        place_hold(
            HoldCreate(
                object_type="contract",
                object_id=contract.id,
                reason="Hold for the retention test contract dispute.",
            ),
            session,
            holder,
            "DSN",
        )
        assert retention.is_on_hold(session, "matter", matter.id)
        assert retention.disposal_file_keys(session, "matter", matter.id) == [
            "test/retention/matter.pdf"
        ]
        place_hold(
            HoldCreate(
                object_type="matter",
                object_id=matter.id,
                reason="Hold for the retention test dispute.",
            ),
            session,
            holder,
            "DSN",
        )
        assert retention.is_on_hold(session, "document", document.id)

        head = _principal(["head_of_legal"], ["DSN"])
        with pytest.raises(Refused):
            request_deletion(
                DeletionRequestCreate(
                    record_class="executed_contract",
                    object_type="document",
                    object_reference=str(document.id),
                    reason="Test deletion request for a held document.",
                ),
                session,
                head,
                "DSN",
            )

        item = DisposalItem(
            id=uuid.uuid4(),
            entity="DSN",
            object_type="matter",
            object_id=matter.id,
            category="executed_contract",
            status="proposed",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(item)
        session.flush()
        with pytest.raises(Refused):
            decide_disposal(
                item.id,
                DisposalDecision(decision="approved", reason="Test disposal approval."),
                session,
                head,
            )
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_signed_export_link_is_refused_for_another_user_and_after_expiry():
    session = _bypass()
    try:
        now = datetime.now(UTC)
        owner = _principal(["counsel"], ["DSN"])
        other = _principal(["counsel"], ["DSN"])
        export_id = uuid.uuid4()
        record = ExportRequest(
            id=export_id,
            entity="DSN",
            record_class="matter_export",
            scope={},
            reason="TEST-RETENTION signed link test",
            data_classes=["confidential"],
            requested_by_id=None,
            status="completed",
            file_key="exports/DSN/test-missing.zip",
            expires_at=now + timedelta(minutes=15),
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()

        token = storage.make_signed_link(str(export_id), owner.user_id, now=now)
        assert storage.verify_signed_link(token, owner.user_id, now=now) is not None
        assert storage.verify_signed_link(token, other.user_id, now=now) is None
        assert (
            storage.verify_signed_link(token, owner.user_id, now=now + timedelta(minutes=16))
            is None
        )
        with pytest.raises(NotFound):
            download_export(token, session, other)

        users = dict(
            session.execute(
                text(
                    "select work_email, id from app_user where work_email in "
                    "('chidi.nwosu@dsn.example', 'emeka.obi@dsn.example')"
                )
            ).all()
        )
        if len(users) < 2:
            pytest.skip("The demo accounts are not seeded in this database.")
        requester = _principal(["counsel"], ["DSN"], users["chidi.nwosu@dsn.example"])
        other = _principal(["auditor"], ["DSN"], users["emeka.obi@dsn.example"])
        record.requested_by_id = users["chidi.nwosu@dsn.example"]
        session.flush()
        assert export_download_link(export_id, session, requester)["export_id"] == str(export_id)
        with pytest.raises(NotFound):
            export_download_link(export_id, session, other)

        bulk = ExportRequest(
            id=uuid.uuid4(),
            entity="DSN",
            record_class="matter",
            scope={"bulk": True, "matter_ids": []},
            reason="TEST-RETENTION bulk rebuild window",
            data_classes=["internal"],
            requested_by_id=users["chidi.nwosu@dsn.example"],
            status="completed",
            decided_at=now,
            file_key="exports/DSN/test-bulk.zip",
            expires_at=now - timedelta(minutes=1),
            created_at=now,
            updated_at=now,
        )
        session.add(bulk)
        session.flush()
        with pytest.raises(NotFound):
            export_download_link(bulk.id, session, requester)
        bulk.status = "approved"
        bulk.file_key = None
        bulk.decided_at = now - timedelta(hours=25)
        session.flush()
        with pytest.raises(NotFound):
            export_download_link(bulk.id, session, requester)
    finally:
        session.rollback()
        session.close()
