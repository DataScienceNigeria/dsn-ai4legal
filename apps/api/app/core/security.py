"""Authentication, roles and step-up.

In production Keycloak federates Microsoft Entra ID and Google Workspace, and
the API verifies the resulting OIDC token. For a self-contained deployment the
API can issue its own tokens instead, selected by ``DSNLAI_AUTH_MODE``. The claim
shape is identical in both modes, so nothing downstream changes.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from app.core.config import settings
from app.core.errors import Forbidden, StepUpRequired, Unauthenticated
from app.domain.enums import Role

ALGORITHM = "HS256"

ROLE_LABELS = {
    "requester": "Requester",
    "management": "Management",
    "counsel": "Legal Associate",
    "head_of_legal": "Head of Legal",
    "finance": "Finance",
    "procurement": "Procurement",
    "consultant": "Consultant",
    "admin": "Admin",
    "auditor": "Auditor",
}


def _prepare(raw: str) -> bytes:
    """bcrypt truncates at 72 bytes, so the password is digested first.

    Without this a long passphrase silently loses everything past the 72nd
    byte, which weakens it without telling anyone.
    """
    return base64.b64encode(hashlib.sha256(raw.encode("utf-8")).digest())


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(_prepare(raw), bcrypt.gensalt()).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_prepare(raw), hashed.encode("utf-8"))
    except ValueError:
        return False

@dataclass
class Principal:
    """The authenticated caller. Effective permission is the intersection of
    role, entity and matter access (PRD section 5.2)."""

    user_id: str
    subject: str
    name: str
    email: str
    roles: list[str]
    entities: list[str]
    authenticated_at: datetime
    session_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def has_role(self, *roles: Role | str) -> bool:
        wanted = {r.value if isinstance(r, Role) else r for r in roles}
        return bool(wanted & set(self.roles))

    def require_role(self, *roles: Role | str) -> None:
        if not self.has_role(*roles):
            names = ", ".join(
                sorted(
                    ROLE_LABELS.get(value, value)
                    for value in (r.value if isinstance(r, Role) else r for r in roles)
                )
            )
            raise Forbidden(f"This action requires one of these roles: {names}.")

    def in_entity(self, entity: str) -> bool:
        return entity in self.entities

    @property
    def is_admin(self) -> bool:
        return self.has_role(Role.ADMIN)

    @property
    def is_head_of_legal(self) -> bool:
        return self.has_role(Role.HEAD_OF_LEGAL)

    @property
    def mfa_satisfied(self) -> bool:
        return bool(self.extra.get("mfa"))

    def require_step_up(self, action: str) -> None:
        """Signature, clause publication, restricted access and administrative
        changes all need a fresh authentication (LOP-M15-US-02).

        Where the role carries a second-factor requirement, fresh means the
        factor as well as the password. Those roles also show the factor at
        sign-in, so their sessions normally arrive here already satisfied.

        A session that proved the second factor to this platform, at sign-in
        or at a step-up, has done everything a step-up would ask for, so it is
        not asked again for the life of the token. A federated session whose
        provider reported the factor counts only inside the window, because
        the provider's token can outlive the moment the factor was shown.
        """
        window = timedelta(minutes=settings.dsnlai_step_up_window_minutes)
        fresh = datetime.now(UTC) - self.authenticated_at <= window
        if self.mfa_satisfied and (fresh or not self.extra.get("federated")):
            return
        if not fresh:
            raise StepUpRequired(action)

        from app.core import mfa

        if mfa.is_required_for(self.roles) and not self.mfa_satisfied:
            # StepUpRequired ends the sentence itself, so this one does not.
            raise StepUpRequired(f"{action} with your second factor, which this role requires")

def create_access_token(
    *,
    subject: str,
    user_id: str,
    name: str,
    email: str,
    roles: list[str],
    entities: list[str],
    session_id: str,
    authenticated_at: datetime | None = None,
    mfa_satisfied: bool = False,
    expires_at: datetime | None = None,
    bridged: bool = False,
) -> str:
    now = datetime.now(UTC)
    auth_time = authenticated_at or now
    claims = {
        "sub": subject,
        "uid": user_id,
        "name": name,
        "email": email,
        "roles": roles,
        "entities": entities,
        "sid": session_id,
        "auth_time": int(auth_time.timestamp()),
        "mfa": mfa_satisfied,
        "iat": int(now.timestamp()),
        "iat_ms": int(now.timestamp() * 1000),
        "exp": int(
            (expires_at or now + timedelta(minutes=settings.dsnlai_access_token_minutes))
            .timestamp()
        ),
        "aud": settings.dsnlai_oidc_audience,
    }
    if bridged:
        claims["bridged"] = True
    return jwt.encode(claims, settings.dsnlai_secret_key, algorithm=ALGORITHM)


ENROLMENT_SCOPE = "mfa_enrolment"
ENROLMENT_MINUTES = 10


class MfaEnrolmentRequired(Unauthenticated):
    code = "mfa_enrolment_required"


def create_enrolment_token(
    *, subject: str, user_id: str, name: str, email: str, session_id: str
) -> str:
    """A ten-minute token that reaches only the sign-in enrolment endpoints.

    Issued in place of a session when a role requires the second factor and
    the account has not enrolled one. It proves the password and nothing more.
    """
    now = datetime.now(UTC)
    claims = {
        "sub": subject,
        "uid": user_id,
        "name": name,
        "email": email,
        "sid": session_id,
        "scope": ENROLMENT_SCOPE,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ENROLMENT_MINUTES)).timestamp()),
        "aud": settings.dsnlai_oidc_audience,
    }
    return jwt.encode(claims, settings.dsnlai_secret_key, algorithm=ALGORITHM)


def _claims(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.dsnlai_secret_key,
            algorithms=[ALGORITHM],
            audience=settings.dsnlai_oidc_audience,
        )
    except jwt.PyJWTError as exc:
        raise Unauthenticated("The session token is not valid.") from exc


def decode_enrolment_token(token: str) -> Principal:
    claims = _claims(token)
    if claims.get("scope") != ENROLMENT_SCOPE:
        raise Unauthenticated("This endpoint takes only the enrolment token issued at sign-in.")
    return Principal(
        user_id=claims.get("uid", ""),
        subject=claims.get("sub", ""),
        name=claims.get("name", ""),
        email=claims.get("email", ""),
        roles=[],
        entities=[],
        authenticated_at=datetime.fromtimestamp(claims.get("iat", 0), tz=UTC),
        session_id=claims.get("sid", ""),
    )

def decode_token(token: str) -> Principal:
    claims = _claims(token)
    if claims.get("scope") == ENROLMENT_SCOPE:
        raise MfaEnrolmentRequired(
            "Your role requires two-step verification. Finish setting up an "
            "authenticator on the sign-in page before you continue."
        )

    return Principal(
        user_id=claims.get("uid", ""),
        subject=claims.get("sub", ""),
        name=claims.get("name", ""),
        email=claims.get("email", ""),
        roles=list(claims.get("roles", [])),
        entities=list(claims.get("entities", [])),
        authenticated_at=datetime.fromtimestamp(claims.get("auth_time", 0), tz=UTC),
        session_id=claims.get("sid", ""),
        extra={
            "mfa": bool(claims.get("mfa")),
            "bridged": bool(claims.get("bridged")),
            "issued_ms": int(claims.get("iat_ms") or 0),
        },
    )

def sign_webhook(payload: bytes, secret: str | None = None) -> str:
    """Webhooks are signed and replay-protected (PRD section 12.1).

    The key is DSNLAI_WEBHOOK_SECRET, never the token signing key. That key
    used to be the fallback, and it was handed to n8n to sign with, so anything
    that could read n8n's environment could mint a session for any role.
    """
    key = secret if secret is not None else settings.dsnlai_webhook_secret
    if not key:
        raise ValueError("DSNLAI_WEBHOOK_SECRET is not set, so nothing can be signed.")
    return hmac.new(key.encode(), payload, hashlib.sha256).hexdigest()

def verify_webhook(payload: bytes, signature: str, secret: str | None = None) -> bool:
    """False for a missing key as well as a wrong signature: an unset secret
    must refuse every callback rather than accept one signed with nothing."""
    key = secret if secret is not None else settings.dsnlai_webhook_secret
    if not key or not signature:
        return False
    return hmac.compare_digest(sign_webhook(payload, key), signature)
