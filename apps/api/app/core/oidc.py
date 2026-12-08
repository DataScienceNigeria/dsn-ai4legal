"""OIDC token verification, PRD section 5.1.

In production Keycloak federates Microsoft Entra ID and Google Workspace, and
this is the half that lives here: verifying the token the provider issued
against its published keys and mapping its claims onto the platform's role
model. Nothing downstream can tell the difference between a token verified here
and one this API issued itself, because the Principal is the same shape.

The key set is fetched over the network and cached. A key that has rotated is
picked up on the next miss rather than on a schedule, so a rotation does not
need a restart.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt
from fastapi import status

from app.core.config import settings
from app.core.errors import PlatformError, Unauthenticated
from app.core.security import ALGORITHM, Principal, decode_token

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_cache: dict[str, Any] = {"keys": None, "fetched_at": 0.0}

SUPPORTED_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384"]

NOT_CONFIGURED = (
    "This deployment is set to authenticate at the identity provider, but no "
    "key set is configured. Set DSNLAI_OIDC_JWKS_URL, or set "
    "DSNLAI_AUTH_MODE back to local."
)


def _discover_jwks_url() -> str:
    """Fall back to the issuer's discovery document when no URL is given."""
    if settings.dsnlai_oidc_jwks_url:
        return settings.dsnlai_oidc_jwks_url
    if not settings.dsnlai_oidc_issuer:
        raise Unauthenticated(NOT_CONFIGURED)

    url = settings.dsnlai_oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
    try:
        response = httpx.get(url, timeout=10.0)
        response.raise_for_status()
        jwks_url = response.json().get("jwks_uri")
    except (httpx.HTTPError, ValueError) as exc:
        raise Unauthenticated(
            "The identity provider's discovery document could not be read."
        ) from exc
    if not jwks_url:
        raise Unauthenticated("The discovery document names no key set.")
    return str(jwks_url)


def jwks(force: bool = False) -> dict[str, Any]:
    """The issuer's key set, cached for the configured window."""
    age = time.monotonic() - _cache["fetched_at"]
    if not force and _cache["keys"] is not None and age < settings.dsnlai_oidc_jwks_cache_seconds:
        return _cache["keys"]

    with _lock:
        url = _discover_jwks_url()
        try:
            response = httpx.get(url, timeout=10.0)
            response.raise_for_status()
            keys = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            if _cache["keys"] is not None:
                # A provider that is briefly unreachable should not sign
                # everyone out, so the last good key set stands.
                logger.warning("The key set could not be refreshed. The cached one stands.")
                return _cache["keys"]
            raise Unauthenticated(
                "The identity provider's key set could not be read."
            ) from exc
        _cache["keys"] = keys
        _cache["fetched_at"] = time.monotonic()
        return keys


#: Authentication method references (RFC 8176) that name a second factor.
MFA_METHODS = frozenset({"mfa", "otp", "hwk", "swk", "fido", "sms", "totp"})


class _FactorRefusal(PlatformError):
    """A 401 that the local-token fallback must not swallow."""

    def __init__(self, detail: str):
        super().__init__(detail, status.HTTP_401_UNAUTHORIZED)


class MfaCodeRequired(_FactorRefusal):
    code = "mfa_code_required"


class MfaNotShownAtProvider(_FactorRefusal):
    code = "mfa_required_at_provider"


def provider_mfa(claims: dict[str, Any]) -> bool:
    """Whether the identity provider says the person showed a second factor."""
    amr = claims.get("amr") or []
    if isinstance(amr, str):
        amr = amr.split()
    if MFA_METHODS & {str(method).lower() for method in amr}:
        return True
    wanted = settings.dsnlai_oidc_mfa_acr.strip()
    return bool(wanted) and str(claims.get("acr") or "") == wanted


def _require_factor(principal: Principal) -> None:
    """Refuse a federated session that a factor-requiring role needs and lacks.

    The platform's own record decides the roles, as it does for everything
    else. Someone enrolled here as well may present the local code instead,
    through the second-factor endpoint; anyone else signs in again at the
    provider with the factor.
    """
    from sqlalchemy import or_, select

    from app.core import audit, mfa
    from app.db.models.organisation import User
    from app.db.session import owner_session

    with owner_session() as session:
        user = session.execute(
            select(User).where(
                or_(User.subject == principal.subject, User.work_email == principal.email)
            )
        ).scalars().first()
        if user is None:
            return
        roles = list(user.roles or []) or principal.roles
        if not mfa.is_required_for(roles):
            return
        if user.mfa_enrolled:
            raise MfaCodeRequired(
                "Your role requires two-step verification and the identity provider did not "
                "report one. Enter the code from your authenticator to continue."
            )
        user_id, name = str(user.id), user.name
    audit.record_refusal(
        action="federated_sign_in_refused_no_mfa",
        object_type="app_user",
        object_id=user_id,
        actor_id=user_id,
        actor_label=name,
        session_id=principal.session_id,
        detail="The provider's token reported no second factor, and the role requires one.",
    )
    raise MfaNotShownAtProvider(
        "Your role requires two-step verification. Sign in again at your organisation's "
        "identity provider and complete its second step."
    )


def _claim_list(claims: dict[str, Any], path: str) -> list[str]:
    """Read a claim that may be nested, as Keycloak's realm_access.roles is."""
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, dict):
            return []
        node = node.get(part)
    if isinstance(node, str):
        return [item.strip() for item in node.split() if item.strip()]
    if isinstance(node, list):
        return [str(item) for item in node]
    return []


def _decode(token: str, keys: dict[str, Any]) -> dict[str, Any]:
    kid = jwt.get_unverified_header(token).get("kid")
    key_set = jwt.PyJWKSet.from_dict(keys)
    candidates = [key for key in key_set.keys if kid is None or key.key_id == kid]
    if not candidates:
        raise jwt.InvalidKeyError("No key in the issuer's key set matches the token.")
    return jwt.decode(
        token,
        candidates[0],
        algorithms=SUPPORTED_ALGORITHMS,
        audience=settings.dsnlai_oidc_audience,
        issuer=settings.dsnlai_oidc_issuer or None,
    )


def verify(token: str, require_factor: bool = True) -> Principal:
    """Verify a federated token and map it onto the platform's principal.

    Roles and entities come from the claims the provider was configured to
    send. A token that carries neither authenticates the person and authorises
    nothing, which is the correct outcome for an account the directory has not
    yet placed in a group.
    """
    if _is_bridged(token):
        bridged = decode_token(token)
        if not bridged.extra.get("bridged"):
            raise Unauthenticated("That token was not accepted by this deployment.")
        return bridged

    try:
        claims = _decode(token, jwks())
    except jwt.PyJWTError:
        # A rotated key looks exactly like a bad signature, so try once more
        # with a fresh key set before rejecting the caller.
        try:
            claims = _decode(token, jwks(force=True))
        except jwt.PyJWTError as exc:
            raise Unauthenticated("That token was not accepted by this deployment.") from exc

    auth_time = claims.get("auth_time") or claims.get("iat") or 0
    principal = Principal(
        user_id=str(claims.get("uid") or claims.get("oid") or claims.get("sub", "")),
        subject=str(claims.get("sub", "")),
        name=str(claims.get("name") or claims.get("preferred_username") or ""),
        email=str(claims.get("email") or claims.get("upn") or "").lower(),
        roles=_claim_list(claims, settings.dsnlai_oidc_roles_claim),
        entities=_claim_list(claims, settings.dsnlai_oidc_entities_claim),
        authenticated_at=datetime.fromtimestamp(int(auth_time), tz=UTC),
        session_id=str(claims.get("sid") or claims.get("jti") or ""),
        extra={
            "issuer": str(claims.get("iss", "")),
            "federated": True,
            "mfa": provider_mfa(claims),
            "expires_at": int(claims.get("exp") or 0),
        },
    )
    if require_factor and not principal.mfa_satisfied:
        _require_factor(principal)
    return principal


def _is_bridged(token: str) -> bool:
    """A platform-signed session issued after a federated person gave the local code."""
    try:
        return jwt.get_unverified_header(token).get("alg") == ALGORITHM
    except jwt.PyJWTError:
        return False
