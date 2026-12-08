"""MFA at sign-in for the roles that require it (item 30)."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import mfa, oidc
from app.core.config import settings
from app.core.errors import PlatformError
from app.core.security import create_access_token
from app.db.models.organisation import User
from app.db.session import owner_session
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"


@pytest.fixture
def client(monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "dsnlai_auth_mode", "local")
    monkeypatch.setattr(settings, "dsnlai_mfa_enabled", True)
    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "admin,head_of_legal,counsel")
    return TestClient(app)


def _token(client: TestClient, email: str, code: str | None = None):
    body = {"email": email, "password": PASSWORD}
    if code:
        body["code"] = code
    return client.post("/api/v1/auth/token", json=body)


def _factor(email: str) -> tuple:
    with owner_session() as session:
        user = session.execute(select(User).where(User.work_email == email)).scalar_one_or_none()
        if user is None:
            pytest.skip("The demo accounts are not seeded in this database.")
        return (
            user.mfa_secret,
            user.mfa_enrolled_at,
            list(user.mfa_recovery_codes or []),
            user.mfa_last_used_counter,
            list(user.roles or []),
        )


def _restore(email: str, saved: tuple) -> None:
    with owner_session() as session:
        user = session.execute(select(User).where(User.work_email == email)).scalar_one()
        (
            user.mfa_secret,
            user.mfa_enrolled_at,
            user.mfa_recovery_codes,
            user.mfa_last_used_counter,
            _,
        ) = saved
        user.failed_login_count = 0
        user.locked_until = None
        session.commit()


@needs_database
def test_required_role_without_factor_is_held_to_enrolment(client, monkeypatch):
    email = "ngozi.adeyemi@dsn.example"
    saved = _factor(email)
    if saved[1] is not None:
        pytest.skip("This account already has a factor enrolled.")
    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "requester")
    try:
        issued = _token(client, email)
        assert issued.status_code == 200
        assert issued.json()["scope"] == "mfa_enrolment"
        assert issued.json()["expires_in"] == 600
        held = {"Authorization": f"Bearer {issued.json()['access_token']}"}

        for path in ("/api/v1/matters", "/api/v1/auth/me"):
            refused = client.get(path, headers=held)
            assert refused.status_code == 401
            assert refused.json()["code"] == "mfa_enrolment_required"

        session_token = create_access_token(
            subject=email, user_id="0", name="", email=email, roles=[], entities=[], session_id="s"
        )
        wrong_token = client.post(
            "/api/v1/auth/sign-in/mfa/enrol",
            headers={"Authorization": f"Bearer {session_token}"},
        )
        assert wrong_token.status_code == 401

        started = client.post("/api/v1/auth/sign-in/mfa/enrol", headers=held)
        assert started.status_code == 200
        enrolment = started.json()
        bad = client.post(
            "/api/v1/auth/sign-in/mfa/confirm", headers=held, json={"code": "000000"}
        )
        assert bad.status_code == 422 and "code" in bad.json()["field_errors"]
        too_long = client.post(
            "/api/v1/auth/sign-in/mfa/confirm", headers=held, json={"code": "1" * 33}
        )
        assert too_long.status_code == 422

        confirmed = client.post(
            "/api/v1/auth/sign-in/mfa/confirm",
            headers=held,
            json={"code": mfa.current_code(enrolment["secret"])},
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["scope"] == "session"
        me = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {confirmed.json()['access_token']}"},
        )
        assert me.status_code == 200 and me.json()["step_up_valid"] is True

        missing = _token(client, email)
        assert missing.status_code == 422
        assert missing.json()["code"] == "mfa_code_required"
        assert "code" in missing.json()["field_errors"]
        wrong = _token(client, email, "123456")
        assert wrong.status_code == 422
        recovered = _token(client, email, enrolment["recovery_codes"][0])
        assert recovered.status_code == 200 and recovered.json()["scope"] == "session"
    finally:
        _restore(email, saved)


@needs_database
def test_requester_without_factor_signs_in_normally(client):
    saved = _factor("tunde.bakare@dsn.example")
    if saved[1] is not None:
        pytest.skip("This account has a factor enrolled.")
    issued = _token(client, "tunde.bakare@dsn.example")
    assert issued.status_code == 200
    assert issued.json()["scope"] == "session"
    matters = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {issued.json()['access_token']}"}
    )
    assert matters.status_code == 200


def _federated(monkeypatch, email: str, **claims) -> None:
    now = datetime.now(UTC)
    base = {
        "sub": f"idp|{email}",
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
        "sid": "federated-session",
    }
    monkeypatch.setattr(oidc, "jwks", lambda force=False: {"keys": []})
    monkeypatch.setattr(oidc, "_decode", lambda token, keys: {**base, **claims})


@needs_database
def test_federated_counsel_needs_the_provider_factor(monkeypatch):
    monkeypatch.setattr(settings, "dsnlai_mfa_enabled", True)
    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "admin,head_of_legal,counsel")
    email = "chidi.nwosu@dsn.example"
    _factor(email)

    _federated(monkeypatch, email, amr=["pwd", "otp"])
    assert oidc.verify("provider-token").mfa_satisfied is True

    _federated(monkeypatch, email, amr=["pwd"])
    with pytest.raises(PlatformError) as refused:
        oidc.verify("provider-token")
    assert refused.value.status_code == 401
    assert refused.value.code in {"mfa_required_at_provider", "mfa_code_required"}

    monkeypatch.setattr(settings, "dsnlai_oidc_mfa_acr", "urn:dsn:loa:mfa")
    _federated(monkeypatch, email, amr=["pwd"], acr="urn:dsn:loa:mfa")
    assert oidc.verify("provider-token").mfa_satisfied is True

    monkeypatch.setattr(settings, "dsnlai_mfa_required_roles", "requester")
    _federated(monkeypatch, "tunde.bakare@dsn.example", amr=["pwd"])
    with pytest.raises(PlatformError) as unenrolled:
        oidc.verify("provider-token")
    assert unenrolled.value.code == "mfa_required_at_provider"
