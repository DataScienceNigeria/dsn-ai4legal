"""Requester dates: overdue, not confirmed, revised and on hold (item 36)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.api.v1.matters import CompletionDateRequest, set_completion_date
from app.api.v1.requests import _status_for
from app.core.errors import ValidationFailed
from app.core.security import Principal
from app.db.models.intake import Request as RequestRecord
from app.db.models.intake import RequestType
from app.db.models.matter import CompletionDateChange, Matter
from app.db.models.organisation import User, UserEntity
from app.db.session import AppSession, apply_security_context
from app.domain import requester_status
from app.domain.enums import MatterState
from tests.conftest import needs_database


def _principal(user_id, roles, entities):
    return Principal(
        user_id=str(user_id),
        subject="t",
        name="TEST user",
        email="t@example.test",
        roles=roles,
        entities=entities,
        authenticated_at=datetime.now(UTC),
    )


def _bypass():
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def test_overdue_not_confirmed_and_on_hold_statuses():
    today = date(2026, 12, 8)
    overdue = requester_status.resolve(
        MatterState.ACCEPTED.value,
        MatterState.ACCEPTED.value,
        requested_date=date(2026, 12, 1),
        agreed_date=date(2026, 12, 5),
        today=today,
    )
    assert overdue.status != requester_status.COMPLETED
    assert overdue.date_state == "overdue"
    assert overdue.overdue_since == date(2026, 12, 5)
    assert overdue.requested_date == date(2026, 12, 1)

    unconfirmed = requester_status.resolve(
        MatterState.ACCEPTED.value,
        MatterState.ACCEPTED.value,
        agreed_date=None,
        today=today,
    )
    assert unconfirmed.date_state == "not_confirmed"
    assert unconfirmed.overdue_since is None

    completed = requester_status.resolve(
        MatterState.EXECUTED.value,
        MatterState.EXECUTED.value,
        agreed_date=date(2026, 12, 5),
        today=today,
    )
    assert completed.status == requester_status.COMPLETED
    assert completed.date_state != "overdue"

    on_hold = requester_status.resolve(
        MatterState.ACCEPTED.value,
        MatterState.ON_HOLD.value,
    )
    assert on_hold.status == "On hold"
    assert on_hold.next_action_by == "Legal"


@needs_database
def test_changed_completion_date_records_reason_and_marks_revised():
    session = _bypass()
    try:
        request_type = session.execute(select(RequestType)).scalars().first()
        assert request_type is not None
        stamp = uuid.uuid4().hex[:8]
        counsel_user = User(
            subject=f"test-counsel-{stamp}",
            name="TEST counsel",
            work_email=f"test-counsel-{stamp}@example.test",
            roles=["counsel"],
        )
        requester_user = User(
            subject=f"test-requester-{stamp}",
            name="TEST requester",
            work_email=f"test-requester-{stamp}@example.test",
            roles=["requester"],
        )
        session.add_all([counsel_user, requester_user])
        session.flush()
        for user in (counsel_user, requester_user):
            session.add(UserEntity(user_id=user.id, entity_code="DSN"))
        session.flush()

        record = RequestRecord(
            reference=f"TEST-REQ-{stamp}",
            request_type_id=request_type.id,
            requester_id=requester_user.id,
            subject="TEST requester dates",
            entity="DSN",
            status=MatterState.ACCEPTED.value,
            required_date=date.today() - timedelta(days=2),
            record_class="test",
        )
        session.add(record)
        session.flush()
        matter = Matter(
            number=f"TEST-{stamp}",
            title="TEST requester dates matter",
            entity="DSN",
            status=MatterState.ACCEPTED.value,
            request_id=record.id,
            requester_id=requester_user.id,
            record_class="test",
        )
        session.add(matter)
        session.flush()

        counsel = _principal(counsel_user.id, ["counsel"], ["DSN"])
        with pytest.raises(ValidationFailed) as refused:
            set_completion_date(
                matter.id,
                CompletionDateRequest(date="2026-02-30", reason="x" * 2001),
                session,
                counsel,
            )
        assert set(refused.value.field_errors) == {"date", "reason"}
        first = date.today() + timedelta(days=3)
        second = date.today() + timedelta(days=7)
        set_completion_date(
            matter.id,
            CompletionDateRequest(
                date=first, reason="Legal has confirmed this date with the team."
            ),
            session,
            counsel,
        )
        set_completion_date(
            matter.id,
            CompletionDateRequest(
                date=second, reason="The date moved because the counterparty asked for more time."
            ),
            session,
            counsel,
        )

        changes = list(
            session.execute(
                select(CompletionDateChange)
                .where(CompletionDateChange.matter_id == matter.id)
                .order_by(CompletionDateChange.created_at)
            ).scalars()
        )
        assert len(changes) == 2
        assert changes[0].reason.startswith("Legal has confirmed")
        assert changes[1].new_date == second
        assert matter.agreed_completion_date == second

        view = _status_for(session, record)
        assert view.agreed_date == second
        assert view.requested_date == record.required_date
        assert view.revised is True
        assert view.revised_at is not None
        assert view.date_state == "on_track"
    finally:
        session.rollback()
        session.close()
