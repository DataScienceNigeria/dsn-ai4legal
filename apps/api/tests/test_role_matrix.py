"""The Head of Legal's revised role matrix, 2026-12-11.

Each test is one rule the matrix states and the failure path that breaks it:
an administrator reaching Legal work or granting themselves a role, a Legal
Associate changing a matter that is not theirs, somebody approving their own
request, external counsel keeping access after the work, an auditor reading
outside the agreed audit, a signer our side never authorised, and a second
factor reset that leaves the old session alive.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select, text

from app.api.v1.admin import decide_export
from app.api.v1.approvals import _check_signers, _interested, _resolve_approver
from app.api.v1.exports import MatterExportRequest, export_matter
from app.core import access
from app.core.access import sees_portfolio
from app.core.assignment import ensure_assigned
from app.core.errors import Forbidden, ValidationFailed
from app.core.security import Principal, hash_password
from app.db.models.document import Document
from app.db.models.matter import AuditEngagement, Matter, MatterAccess
from app.db.models.organisation import User, UserEntity
from app.db.models.platform import ExportRequest
from app.db.session import AppSession, apply_security_context
from app.domain.enums import AUTHORITY_MATRIX, AuthorityLevel, MatterState, Role
from app.main import app
from app.schemas.governance import SecondApproval
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"


def _principal(roles, user_id=None, entities=("DSN",)) -> Principal:
    return Principal(
        user_id=str(user_id or uuid.uuid4()),
        subject="t",
        name="Test",
        email="t@example.test",
        roles=list(roles),
        entities=list(entities),
        authenticated_at=datetime.now(UTC),
    )


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _user(session, roles, email=None) -> User:
    user = User(
        subject=email or f"test-{uuid.uuid4().hex[:8]}@matrix.test",
        name="TEST-MATRIX person",
        work_email=email or f"test-{uuid.uuid4().hex[:8]}@matrix.test",
        password_hash=hash_password(PASSWORD),
        roles=list(roles),
        active=True,
    )
    session.add(user)
    session.flush()
    session.add(UserEntity(user_id=user.id, entity_code="DSN"))
    session.flush()
    return user


def _matter(session, **fields) -> Matter:
    matter = Matter(
        number=f"TEST-{uuid.uuid4().hex[:8]}",
        title="TEST-MATRIX matter",
        entity="DSN",
        status=MatterState.DRAFTING.value,
        **fields,
    )
    session.add(matter)
    session.flush()
    return matter


def _headers(client: TestClient, email: str) -> dict:
    token = client.post(
        "/api/v1/auth/token", json={"email": email, "password": PASSWORD}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Entity": "DSN"}


@needs_database
def test_admin_reaches_only_technical_screens_and_business_roles_never_reach_matters(
    monkeypatch,
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "", raising=False)
    client = TestClient(app)
    admin = _headers(client, "emeka.obi@dsn.example")
    management = _headers(client, "chioma.nwankwo@dsn.example")

    assert client.get("/api/v1/users", headers=admin).status_code == 200
    assert client.get("/api/v1/audit/events?result=failure", headers=admin).status_code == 200
    assert client.get("/api/v1/matters", headers=admin).status_code == 403
    assert client.get("/api/v1/triage", headers=admin).status_code == 403
    assert client.get("/api/v1/contracts", headers=admin).status_code == 403
    assert client.post("/api/v1/ai/ask", headers=admin, json={"question": "x"}).status_code == 403
    assert client.get("/api/v1/matters", headers=management).status_code == 404


@needs_database
def test_nobody_changes_their_own_roles_and_the_lead_manages_legal_roles_only(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "", raising=False)
    client = TestClient(app)
    session = _bypass()
    try:
        admin_id = session.execute(
            select(User.id).where(User.work_email == "emeka.obi@dsn.example")
        ).scalar_one()
    finally:
        session.close()
    admin = _headers(client, "emeka.obi@dsn.example")
    lead = _headers(client, "adaeze.okafor@dsn.example")
    chidi = client.get("/api/v1/users", headers=admin).json()
    chidi_id = next(u["id"] for u in chidi if u["work_email"] == "chidi.nwosu@dsn.example")

    own = client.patch(
        f"/api/v1/users/{admin_id}",
        headers=admin,
        json={"roles": ["admin", "head_of_legal"], "reason": "TEST-MATRIX"},
    )
    assert own.status_code == 403
    widen = client.patch(
        f"/api/v1/users/{chidi_id}",
        headers=lead,
        json={"roles": ["counsel", "admin"], "reason": "TEST-MATRIX"},
    )
    assert widen.status_code == 403
    assert "Legal roles only" in widen.json()["message"]


@needs_database
def test_an_associate_changes_only_assigned_matters_and_nobody_approves_their_own():
    session = _bypass()
    try:
        lawyer = _user(session, ["counsel"])
        other = _user(session, ["counsel"])
        requester = _user(session, ["requester", "finance"])
        finance = _user(session, ["finance"])
        matter = _matter(session, responsible_lawyer_id=lawyer.id, requester_id=requester.id)

        ensure_assigned(session, _principal(["counsel"], lawyer.id), matter.id)
        ensure_assigned(session, _principal(["head_of_legal"], other.id), matter.id)
        with pytest.raises(Forbidden):
            ensure_assigned(session, _principal(["counsel"], other.id), matter.id)

        excluded = _interested(session, matter, None)
        assert requester.id in excluded
        chosen = _resolve_approver(session, "DSN", excluded)({"role": "finance"})
        assert chosen is not None and chosen not in excluded
        assert finance.id not in excluded
    finally:
        session.rollback()
        session.close()


@needs_database
def test_consultant_access_ends_with_the_work_and_auditors_read_only_inside_an_engagement():
    session = _bypass()
    try:
        consultant = _user(session, ["consultant"])
        auditor = _user(session, ["auditor"])
        lead = _user(session, ["head_of_legal"])
        matter = _matter(session)
        grant = MatterAccess(
            matter_id=matter.id,
            user_id=consultant.id,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        session.add(grant)
        session.flush()

        def sees(principal) -> bool:
            stmt = access.matters_of(principal).where(Matter.id == matter.id)
            return session.execute(stmt).first() is not None

        external = _principal(["consultant"], consultant.id)
        assert sees(external)
        grant.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.flush()
        assert not sees(external)

        reader = _principal(["auditor"], auditor.id)
        assert not access.sees_portfolio(reader)
        assert not sees(reader)
        session.add(
            AuditEngagement(
                entity="DSN",
                auditor_id=auditor.id,
                granted_by_id=lead.id,
                reason="TEST-MATRIX engagement",
                period_from=date.today() - timedelta(days=1),
                period_to=date.today(),
                matter_ids=[matter.id],
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        session.flush()
        assert sees(reader)
    finally:
        session.rollback()
        session.close()


@needs_database
def test_our_signers_are_management_the_lead_or_a_delegate():
    session = _bypass()
    try:
        manager = _user(session, ["management"])
        associate = _user(session, ["counsel"])
        matter = _matter(session)
        document = Document(
            entity="DSN", matter_id=matter.id, name="TEST-MATRIX", content_hash="h" * 64
        )
        session.add(document)
        session.flush()

        _check_signers(
            session,
            matter,
            document,
            [
                {"name": "Our Signer", "email": manager.work_email, "party": "us"},
                {"name": "Their Signer", "email": "them@cp.test", "party": "counterparty"},
            ],
        )
        for signers, field in (
            ([], "signers"),
            ([{"name": "Ours", "email": associate.work_email, "party": "us"}], "signers.0.email"),
            ([{"name": "Ours", "email": "not-an-email", "party": "us"}], "signers.0.email"),
            ([{"name": "Them", "email": "t@c.test", "party": "counterparty"}], "signers"),
        ):
            with pytest.raises(ValidationFailed) as refused:
                _check_signers(session, matter, document, signers)
            assert field in refused.value.field_errors
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_matter_export_waits_for_a_second_approver_who_is_not_the_requester():
    session = _bypass()
    try:
        lawyer = _user(session, ["counsel"])
        manager = _user(session, ["management"])
        matter = _matter(session, responsible_lawyer_id=lawyer.id)
        asker = _principal(["counsel"], lawyer.id)
        with pytest.raises(PydanticValidationError):
            MatterExportRequest(reason="short")
        created = export_matter(
            matter.id, MatterExportRequest(reason="TEST-MATRIX export reason"), session, asker
        )
        assert created["status"] == "pending"
        record = session.get(ExportRequest, uuid.UUID(created["id"]))
        assert record.file_key is None

        with pytest.raises(Forbidden):
            decide_export(
                record.id,
                SecondApproval(approve=True, reason="TEST-MATRIX own"),
                session,
                _principal(["counsel", "head_of_legal"], lawyer.id),
            )
        approver = _principal(["management"], manager.id)
        approver.extra["mfa"] = True
        decide_export(
            record.id, SecondApproval(approve=True, reason="TEST-MATRIX ok"), session, approver
        )
        assert record.status == "approved"
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_factor_reset_needs_an_identity_check_ends_sessions_and_failures_are_recorded(
    monkeypatch,
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "", raising=False)
    client = TestClient(app)
    email = f"test-{uuid.uuid4().hex[:8]}@matrix.test"
    session = _bypass()
    try:
        person = _user(session, ["requester"], email)
        person_id = person.id
        session.commit()
    finally:
        session.close()
    try:
        theirs = _headers(client, email)
        admin = _headers(client, "emeka.obi@dsn.example")
        url = f"/api/v1/users/{person_id}/mfa/reset"
        missing = client.post(url, headers=admin, json={"reason": "TEST-MATRIX lost phone"})
        assert missing.status_code == 422
        done = client.post(
            url,
            headers=admin,
            json={
                "reason": "TEST-MATRIX lost phone",
                "identity_check": "video_call",
                "identity_note": "Matched face to the HR photo on a call.",
            },
        )
        assert done.status_code == 200
        assert client.get("/api/v1/auth/me", headers=theirs).status_code == 401

        refused = client.post(
            f"/api/v1/approvals/{uuid.uuid4()}/decision",
            headers=_headers(client, email),
            json={"decision": "approved"},
        )
        assert refused.status_code in (403, 404)
        check = _bypass()
        try:
            recorded = check.execute(
                text(
                    "SELECT result FROM audit_event WHERE action = 'approval_attempt_failed' "
                    "AND actor_id = :id"
                ),
                {"id": person_id},
            ).scalars().all()
        finally:
            check.close()
        assert recorded == ["failure"]
    finally:
        cleanup = _bypass()
        try:
            cleanup.execute(text("DELETE FROM user_entity WHERE user_id = :id"), {"id": person_id})
            cleanup.execute(
                text("UPDATE app_user SET active = false WHERE id = :id"), {"id": person_id}
            )
            cleanup.commit()
        except Exception:
            cleanup.rollback()
        finally:
            cleanup.close()


@pytest.mark.parametrize("roles", [[], ["superuser"]])
def test_no_role_or_an_unknown_role_grants_nothing(roles):
    principal = _principal(roles)
    assert not principal.is_admin
    assert not principal.is_head_of_legal
    assert not sees_portfolio(principal)
    for role in Role:
        assert not principal.has_role(role)
        with pytest.raises(Forbidden):
            principal.require_role(role)
    assert not _principal(["admin"]).has_role("superuser")


def test_any_one_listed_role_passes_and_a_refusal_names_the_roles():
    lead = _principal(["head_of_legal"])
    assert lead.has_role(Role.ADMIN, "head_of_legal")
    lead.require_role(Role.ADMIN, Role.HEAD_OF_LEGAL)
    with pytest.raises(Forbidden) as refused:
        _principal(["requester"]).require_role(Role.HEAD_OF_LEGAL, Role.COUNSEL)
    assert refused.value.status_code == 403
    assert refused.value.detail == (
        "This action requires one of these roles: Head of Legal, Legal Associate."
    )


def test_portfolio_and_negotiation_authority_follow_the_matrix():
    for role in Role:
        expected = role in (Role.COUNSEL, Role.HEAD_OF_LEGAL, Role.CONSULTANT)
        assert sees_portfolio(_principal([role.value])) is expected, role
    assert set(AUTHORITY_MATRIX) == set(AuthorityLevel)
    lead_only = {AuthorityLevel.FALLBACK_2, AuthorityLevel.FALLBACK_3, AuthorityLevel.OUTSIDE}
    for level, rule in AUTHORITY_MATRIX.items():
        allowed = rule["roles"]
        assert _principal(["head_of_legal"]).has_role(*allowed)
        assert _principal(["counsel"]).has_role(*allowed) is (level not in lead_only)
        for role in Role:
            if role not in (Role.COUNSEL, Role.HEAD_OF_LEGAL):
                assert not _principal([role.value]).has_role(*allowed), (level, role)

