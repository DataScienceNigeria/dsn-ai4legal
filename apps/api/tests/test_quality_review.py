"""QA sampling selection and material finding verification (item 37)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.api.v1.quality import NoteRequest, ReasonRequest, action_done, verify_finding
from app.core.errors import Conflict, Forbidden
from app.core.security import Principal
from app.db.models.matter import Matter
from app.db.models.organisation import User, UserEntity
from app.db.models.platform import QualitySample
from app.db.models.quality import QualityFinding
from app.db.session import AppSession, apply_security_context
from app.domain.enums import MatterState
from app.services import quality as quality_service
from tests.conftest import needs_database


def _principal(user):
    return Principal(
        user_id=str(user.id),
        subject="t",
        name=user.name,
        email=user.work_email,
        roles=list(user.roles or []),
        entities=["DSN"],
        authenticated_at=datetime.now(UTC),
    )


def _bypass():
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _user(session, stamp, label, roles):
    user = User(
        subject=f"test-{label}-{stamp}",
        name=f"TEST {label}",
        work_email=f"test-{label}-{stamp}@example.test",
        roles=roles,
    )
    session.add(user)
    session.flush()
    session.add(UserEntity(user_id=user.id, entity_code="DSN"))
    session.flush()
    return user


def _matter(session, stamp, label, **kw):
    matter = Matter(
        number=f"TEST-{stamp}-{label}",
        title=f"TEST quality {label}",
        entity="DSN",
        status=MatterState.EXECUTED.value,
        record_class="live",
        **kw,
    )
    session.add(matter)
    session.flush()
    return matter


@needs_database
def test_selection_is_reproducible_and_live_only():
    session = _bypass()
    try:
        stamp = uuid.uuid4().hex[:8]
        now = datetime.now(UTC)
        period = f"{now.year:04d}-{now.month:02d}"
        high = _matter(session, stamp, "high", risk_tier="tier_3")
        _matter(session, stamp, "live2", risk_tier="tier_2")
        non_live = _matter(session, stamp, "nonlive", risk_tier="tier_3")
        non_live.record_class = "test"
        session.flush()

        before = {
            (r.object_type, r.object_reference)
            for r in session.execute(
                select(QualitySample).where(
                    QualitySample.entity == "DSN", QualitySample.period == period
                )
            ).scalars()
        }
        first = quality_service.select_samples(session, "DSN", period, seed="test-seed")
        session.flush()
        after_first = {
            (r.object_type, r.object_reference)
            for r in session.execute(
                select(QualitySample).where(
                    QualitySample.entity == "DSN", QualitySample.period == period
                )
            ).scalars()
        }
        inserted_first = after_first - before
        assert ("matter", high.number) in inserted_first
        assert ("matter", non_live.number) not in inserted_first
        assert first["counts"]["high_risk"] >= 1

        for row in list(
            session.execute(
                select(QualitySample).where(
                    QualitySample.entity == "DSN", QualitySample.period == period
                )
            ).scalars()
        ):
            if (row.object_type, row.object_reference) in inserted_first:
                session.delete(row)
        session.flush()

        second = quality_service.select_samples(session, "DSN", period, seed="test-seed")
        session.flush()
        after_second = {
            (r.object_type, r.object_reference)
            for r in session.execute(
                select(QualitySample).where(
                    QualitySample.entity == "DSN", QualitySample.period == period
                )
            ).scalars()
        }
        assert after_second - before == inserted_first
        assert second["selected"]["high_risk"] or ("matter", high.number) in (after_second - before)
    finally:
        session.rollback()
        session.close()


@needs_database
def test_material_finding_needs_independent_verification():
    session = _bypass()
    try:
        stamp = uuid.uuid4().hex[:8]
        owner = _user(session, stamp, "owner", ["counsel"])
        reviewer = _user(session, stamp, "reviewer", ["head_of_legal"])
        verifier = _user(session, stamp, "verifier", ["counsel"])
        now = datetime.now(UTC)
        period = f"{now.year:04d}-{now.month:02d}"
        sample = QualitySample(
            entity="DSN",
            period=period,
            object_type="matter",
            object_reference=f"TEST-{stamp}",
            reason="TEST quality review sample",
            selection="random",
        )
        session.add(sample)
        session.flush()

        quality_service.review_sample(
            session,
            _principal(reviewer),
            sample,
            outcome="material_issue",
            findings=[
                {
                    "category": "dates",
                    "severity": "material",
                    "description": "The completion date was recorded incorrectly.",
                    "action": "Correct the date and tell the requester.",
                    "owner_id": owner.id,
                    "due_date": date.today() + timedelta(days=7),
                }
            ],
        )
        finding = session.execute(
            select(QualityFinding).where(QualityFinding.sample_id == sample.id)
        ).scalar_one()
        assert finding.status == "open"
        assert finding.raised_by_id == reviewer.id

        with pytest.raises(Conflict):
            quality_service.review_sample(
                session, _principal(verifier), sample, outcome="sound", findings=[]
            )
        assert sample.reviewer_id == reviewer.id

        with pytest.raises(Forbidden):
            verify_finding(
                finding.id,
                ReasonRequest(reason="I have checked this correction."),
                session,
                _principal(owner),
                "DSN",
            )

        done = action_done(
            finding.id,
            NoteRequest(note="The date has been corrected."),
            session,
            _principal(owner),
            "DSN",
        )
        assert done["status"] == "action_done"

        with pytest.raises(Forbidden):
            verify_finding(
                finding.id,
                ReasonRequest(reason="I have checked this correction."),
                session,
                _principal(reviewer),
                "DSN",
            )

        verified = verify_finding(
            finding.id,
            ReasonRequest(reason="I have checked this correction."),
            session,
            _principal(verifier),
            "DSN",
        )
        assert verified["status"] == "closed"
        assert verified["verified_by_id"] == str(verifier.id)
    finally:
        session.rollback()
        session.close()
