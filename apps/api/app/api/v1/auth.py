"""Authentication.

Production federates Microsoft Entra ID and Google Workspace through Keycloak.
This endpoint group serves the local mode, where the API issues its own token
with the same claim shape.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import audit, mfa
from app.core.config import settings
from app.core.deps import AnonDb, CurrentUser, client_ip
from app.core.errors import Conflict, Unauthenticated, ValidationFailed
from app.core.security import (
    ENROLMENT_MINUTES,
    Principal,
    create_access_token,
    create_enrolment_token,
    decode_enrolment_token,
    hash_password,
    verify_password,
)
from app.db.models.organisation import User
from app.db.session import owner_session
from app.schemas.common import Ack

router = APIRouter(prefix="/auth", tags=["auth"])


CODE_LIMIT = 32


class LoginRequest(BaseModel):
    email: str
    password: str
    code: str | None = Field(default=None, max_length=CODE_LIMIT)
    """The second factor, where the account has one enrolled."""


class MfaEnrolment(BaseModel):
    secret: str
    provisioning_uri: str
    #: The same URI as a scannable SVG, so nobody has to type the secret.
    provisioning_qr: str
    recovery_codes: list[str]


class MfaConfirm(BaseModel):
    code: str = Field(max_length=CODE_LIMIT)


class MfaStatus(BaseModel):
    #: Whether the module is in force at all. Off is off: an account that
    #: enrolled while it was on is not asked for a code, and no account can
    #: enrol while it is off. Without this the interface would keep offering
    #: enrolment for a factor nothing will ever check.
    enabled: bool
    enrolled: bool
    required: bool
    recovery_codes_remaining: int


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    #: "session" for a working session. "mfa_enrolment" for the ten-minute
    #: token that reaches only the sign-in enrolment endpoints.
    scope: str = "session"


class MfaCodeRequired(ValidationFailed):
    code = "mfa_code_required"


class SecondFactor(BaseModel):
    code: str = Field(min_length=1, max_length=CODE_LIMIT)


class MeResponse(BaseModel):
    id: str
    name: str
    email: str
    initials: str
    roles: list[str]
    entities: list[str]
    step_up_valid: bool
    mfa_enrolled: bool = False
    mfa_required: bool = False
    mfa_enabled: bool = False
    password_must_change: bool = False


#: The same floor an administrator's password for somebody else must meet.
MINIMUM_PASSWORD = 12
MAXIMUM_PASSWORD = 200


class PasswordChange(BaseModel):
    current_password: str = ""
    new_password: str = ""


def new_password_problem(new: str, current: str, email: str) -> str | None:
    """Why a chosen password cannot be used, or None. Mirrored in the browser."""
    if not new:
        return "Choose a new password."
    if len(new) < MINIMUM_PASSWORD:
        return f"Use at least {MINIMUM_PASSWORD} characters."
    if len(new) > MAXIMUM_PASSWORD:
        return f"Use at most {MAXIMUM_PASSWORD} characters."
    if new == current:
        return "Choose a password different from the current one."
    if new.strip().lower() == email.strip().lower():
        return "Your email address cannot be your password."
    return None


def _consume_recovery_code(user: User, code: str) -> bool:
    """A recovery code works once and is then gone from the record."""
    remaining = list(user.mfa_recovery_codes or [])
    candidate = (code or "").strip().lower()
    if candidate not in remaining:
        return False
    remaining.remove(candidate)
    user.mfa_recovery_codes = remaining
    return True


def _refuse_when_disabled() -> None:
    """One switch, one meaning.

    ``DSNLAI_MFA_ENABLED=false`` turns the module off everywhere, whether or
    not an account already holds a secret. Enrolment is refused as well as
    verification, because a factor enrolled while nothing will check it is
    worse than none: it looks like protection, and it is the state that locked
    the only administrator out of this platform once already.
    """
    if not mfa.enabled():
        raise Conflict(
            "The second factor module is switched off on this deployment. "
            "Nothing will ask for a code, so there is nothing to enrol."
        )


def _last_counter(user: User) -> int | None:
    """Replay protection, waived only for the shared development secret."""
    return None if mfa.is_demo_secret(user.mfa_secret) else user.mfa_last_used_counter


def _check_second_factor(
    db, user: User, code: str | None, request: Request
) -> bool:
    """Whether a second factor was actually presented and accepted.

    Enforce the factor where the account has one. An account whose role
    requires the factor and has none enrolled never reaches here at sign-in:
    ``issue_token`` sends it to enrolment first.
    """
    if not mfa.enabled():
        # Turned off wholesale. An account that enrolled while it was on is
        # not asked for a code, because the module being off has to mean off
        # rather than off for some people.
        return False

    if not user.mfa_enrolled:
        return False

    if not code:
        raise MfaCodeRequired(
            "This account requires a second factor.",
            {"code": "Enter the six-digit code from your authenticator."},
        )

    counter = mfa.verify(user.mfa_secret or "", code, _last_counter(user))
    if counter is None:
        if _consume_recovery_code(user, code):
            audit.record(
                db,
                action="mfa_recovery_code_used",
                object_type="app_user",
                object_id=str(user.id),
                actor_id=user.id,
                actor_label=user.name,
                ip_address=client_ip(request),
                detail=f"{len(user.mfa_recovery_codes or [])} codes remain.",
            )
            return True
        audit.record_refusal(
            action="mfa_failed",
            object_type="app_user",
            object_id=str(user.id),
            actor_id=user.id,
            actor_label=user.name,
            ip_address=client_ip(request),
            detail="The code did not match and was not a recovery code.",
        )
        raise ValidationFailed(
            "That code was not accepted.",
            {"code": "Enter the current six-digit code, or one of your recovery codes."},
        )

    user.mfa_last_used_counter = counter
    return True


LOCKED_OUT = "Too many failed sign-in attempts. Try again later."


def _locked(user: User) -> bool:
    return bool(user.locked_until and user.locked_until > datetime.now(UTC))


def _count_failure(user: User) -> None:
    """Count a failed attempt against the account, and lock it at the limit.

    Written on its own connection, because the refusal that follows rolls the
    request's transaction back and a count that is rolled back never reaches
    the limit. Failing to write it never turns the refusal into a 500.
    """
    try:
        with owner_session() as session:
            record = session.get(User, user.id)
            if record is None:
                return
            record.failed_login_count = (record.failed_login_count or 0) + 1
            if record.failed_login_count >= settings.dsnlai_login_max_failures:
                record.locked_until = datetime.now(UTC) + timedelta(
                    minutes=settings.dsnlai_login_lockout_minutes
                )
                record.failed_login_count = 0
    except Exception:
        import logging

        logging.getLogger(__name__).exception("The failed sign-in could not be counted.")


@router.post("/token")
def issue_token(payload: LoginRequest, db: AnonDb, request: Request) -> TokenResponse:
    if settings.dsnlai_auth_mode != "local":
        raise Unauthenticated(
            "This deployment authenticates at the identity provider. "
            "Present an OIDC bearer token instead."
        )

    user = db.execute(
        select(User).where(User.work_email == payload.email.lower())
    ).scalar_one_or_none()

    if user is None or not user.password_hash:
        raise Unauthenticated("Those credentials were not recognised.")
    # Checked before the password, so a locked account answers nothing about
    # whether a guess was right.
    if _locked(user):
        audit.record_refusal(
            action="authentication_locked_out",
            object_type="app_user",
            object_id=str(user.id),
            actor_label=payload.email,
            ip_address=client_ip(request),
            detail=f"Locked until {user.locked_until.isoformat()}.",
        )
        raise Unauthenticated(LOCKED_OUT)
    if not verify_password(payload.password, user.password_hash):
        # On its own connection: the refusal below rolls this transaction back,
        # and a failed password that leaves no trace is the one that matters.
        audit.record_refusal(
            action="authentication_failed",
            object_type="app_user",
            object_id=str(user.id),
            actor_label=payload.email,
            ip_address=client_ip(request),
        )
        _count_failure(user)
        raise Unauthenticated("Those credentials were not recognised.")
    # Said only after the password matched, so it confirms nothing to somebody
    # guessing which addresses hold an account.
    if not user.active:
        raise Unauthenticated(
            "This account has been suspended. Contact your administrator "
            "or the legal operations team to have it reinstated."
        )

    if _needs_enrolment(user):
        return _enrolment_token(user, request)

    try:
        factor_presented = _check_second_factor(db, user, payload.code, request)
    except ValidationFailed:
        # A wrong code counts like a wrong password, or six digits could be
        # walked once the password was known. A missing code does not.
        if payload.code:
            _count_failure(user)
        else:
            audit.record_refusal(
                action="mfa_required_at_sign_in",
                object_type="app_user",
                object_id=str(user.id),
                actor_id=user.id,
                actor_label=user.name,
                ip_address=client_ip(request),
                detail="Password accepted. The second factor was asked for.",
            )
        raise

    return _open_session(db, user, request, factor_presented)


def _needs_enrolment(user: User) -> bool:
    return (
        mfa.enabled()
        and mfa.is_required_for(list(user.roles or []))
        and not user.mfa_enrolled
    )


def _enrolment_token(user: User, request: Request) -> TokenResponse:
    """The password was right, and the role needs a factor the account lacks."""
    session_id = uuid.uuid4().hex
    audit.record_refusal(
        action="mfa_enrolment_required_at_sign_in",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        session_id=session_id,
        ip_address=client_ip(request),
        detail="Password accepted. An enrolment-only token was issued in place of a session.",
    )
    token = create_enrolment_token(
        subject=user.subject,
        user_id=str(user.id),
        name=user.name,
        email=user.work_email,
        session_id=session_id,
    )
    return TokenResponse(
        access_token=token, expires_in=ENROLMENT_MINUTES * 60, scope="mfa_enrolment"
    )


def _open_session(db, user: User, request: Request, factor_presented: bool) -> TokenResponse:
    session_id = uuid.uuid4().hex
    user.last_login = datetime.now(UTC)
    user.failed_login_count = 0
    user.locked_until = None

    audit.record(
        db,
        action="authenticated",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        session_id=session_id,
        ip_address=client_ip(request),
    )

    token = create_access_token(
        subject=user.subject,
        user_id=str(user.id),
        name=user.name,
        email=user.work_email,
        roles=list(user.roles or []),
        entities=user.entity_codes,
        session_id=session_id,
        mfa_satisfied=factor_presented,
    )
    return TokenResponse(
        access_token=token, expires_in=settings.dsnlai_access_token_minutes * 60
    )


@router.get("/me")
def me(principal: CurrentUser, db: AnonDb) -> MeResponse:
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    parts = [p for p in principal.name.split() if p]
    step_up_age = datetime.now(UTC) - principal.authenticated_at
    return MeResponse(
        id=principal.user_id,
        name=principal.name,
        email=principal.email,
        initials="".join(p[0].upper() for p in parts[:2]) or "?",
        roles=principal.roles,
        entities=principal.entities,
        step_up_valid=principal.mfa_satisfied
        or step_up_age.total_seconds() < settings.dsnlai_step_up_window_minutes * 60,
        mfa_enrolled=bool(user and user.mfa_enrolled),
        mfa_required=mfa.is_required_for(principal.roles),
        mfa_enabled=mfa.enabled(),
        password_must_change=bool(
            settings.dsnlai_auth_mode == "local" and user and user.password_must_change
        ),
    )


@router.post("/password")
def change_password(
    payload: PasswordChange, principal: CurrentUser, db: AnonDb, request: Request
) -> Ack:
    """Change your own password, knowing the current one.

    The only call an account whose password somebody else set may make. The
    current password is asked for even then: a session left open is not the
    person, and a wrong one counts towards the lockout like a wrong sign-in.
    """
    if settings.dsnlai_auth_mode != "local":
        raise Conflict("Passwords are managed by your organisation's sign-in provider.")

    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    if user is None or not user.password_hash:
        raise Unauthenticated("That account was not found.")
    if _locked(user):
        raise Unauthenticated(LOCKED_OUT)

    errors: dict[str, str] = {}
    if not payload.current_password:
        errors["current_password"] = "Enter your current password."
    elif not verify_password(payload.current_password, user.password_hash):
        _count_failure(user)
        errors["current_password"] = "That is not your current password."
    problem = new_password_problem(
        payload.new_password, payload.current_password, user.work_email
    )
    if problem:
        errors["new_password"] = problem
    if errors:
        raise ValidationFailed("Your password was not changed.", errors)

    was_required = bool(user.password_must_change)
    user.password_hash = hash_password(payload.new_password)
    user.password_must_change = False
    user.failed_login_count = 0
    audit.record(
        db,
        action="user_password_changed",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=principal.user_id,
        actor_label=principal.name,
        ip_address=client_ip(request),
        after_state={"subject": user.work_email, "replaced_assigned_password": was_required},
    )
    return Ack(message="Your password has been changed.")


@router.post("/step-up")
def step_up(
    payload: LoginRequest,
    principal: CurrentUser,
    db: AnonDb,
    request: Request,
) -> TokenResponse:
    """Re-authentication for signature, publication, restricted access and
    administration (LOP-M15-US-02)."""
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()

    # Three different failures, and answering all of them with one sentence is
    # how a stale session came to look like a mistyped password. Each says what
    # the person can actually do about it.
    if user is None or not user.active:
        raise Unauthenticated(
            "This session belongs to an account that is no longer active. "
            "Sign in again."
        )
    if not user.password_hash:
        raise Unauthenticated(
            "This account signs in through the directory and has no password here, "
            "so it cannot re-authenticate this way."
        )
    if not verify_password(payload.password, user.password_hash):
        # Written on its own connection, because the refusal below rolls this
        # request's transaction back and would take the row with it. A failed
        # re-authentication in front of a privileged act is precisely the event
        # a trail exists to hold.
        audit.record_refusal(
            action="step_up_failed",
            object_type="app_user",
            object_id=str(user.id),
            actor_id=user.id,
            actor_label=user.name,
            session_id=principal.session_id,
            ip_address=client_ip(request),
            detail="The password did not match.",
        )
        raise Unauthenticated("That password was not accepted.")

    # Step-up is the moment the factor matters most, so it is demanded here
    # even where sign-in let it pass.
    factor_presented = _check_second_factor(db, user, payload.code, request)

    audit.record(
        db,
        action="step_up_authentication",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        session_id=principal.session_id,
        ip_address=client_ip(request),
    )
    token = create_access_token(
        subject=user.subject,
        user_id=str(user.id),
        name=user.name,
        email=user.work_email,
        roles=list(user.roles or []),
        entities=user.entity_codes,
        session_id=principal.session_id,
        authenticated_at=datetime.now(UTC),
        mfa_satisfied=factor_presented,
    )
    return TokenResponse(
        access_token=token, expires_in=settings.dsnlai_access_token_minutes * 60
    )


@router.get("/mfa")
def mfa_status(principal: CurrentUser, db: AnonDb) -> MfaStatus:
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    if user is None:
        raise Unauthenticated("That account was not found.")
    return MfaStatus(
        enabled=mfa.enabled(),
        # An enrolment that survives the module being switched off is reported
        # as what it is: a stored secret nothing consults. Saying "enrolled"
        # while no code is ever demanded would be a claim about protection
        # that is not there.
        enrolled=user.mfa_enrolled and mfa.enabled(),
        required=mfa.is_required_for(list(user.roles or [])),
        recovery_codes_remaining=len(user.mfa_recovery_codes or []),
    )


@router.post("/mfa/enrol")
def enrol_mfa(
    principal: CurrentUser, db: AnonDb, request: Request, restart: bool = False
) -> MfaEnrolment:
    """Start enrolment. The factor is not active until a code confirms it.

    Activating on issue would lock someone out of their own account whenever
    the QR code failed to scan, so the secret sits unconfirmed until proven.
    """
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    if user is None:
        raise Unauthenticated("That account was not found.")
    return _start_enrolment(db, user, request, restart)


def _start_enrolment(db, user: User, request: Request, restart: bool) -> MfaEnrolment:
    _refuse_when_disabled()
    if user.mfa_enrolled:
        raise Conflict(
            "A second factor is already enrolled. Remove it before enrolling another."
        )

    # An enrolment already under way is offered again rather than replaced.
    # Rotating the secret every time the dialog opened silently invalidated
    # whatever the authenticator had already been given, and left a second
    # entry on the phone under the same name as the first, so the obvious
    # recovery from a failed attempt, opening it again, was the thing that
    # guaranteed the next attempt failed too.
    if restart or not user.mfa_secret:
        user.mfa_secret = mfa.generate_secret()
        user.mfa_recovery_codes = mfa.generate_recovery_codes()
        user.mfa_last_used_counter = None
    secret = user.mfa_secret
    codes = list(user.mfa_recovery_codes or [])
    user.mfa_enrolled_at = None
    uri = mfa.provisioning_uri(secret, user.work_email)

    audit.record(
        db,
        action="mfa_enrolment_started",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        ip_address=client_ip(request),
    )
    return MfaEnrolment(
        secret=secret,
        provisioning_uri=uri,
        provisioning_qr=mfa.provisioning_qr(uri),
        recovery_codes=codes,
    )


def _why_rejected(user: User, code: str) -> str:
    """Tell the difference between a slow clock and the wrong entry.

    "That code was not accepted" is true of both and useful for neither. A
    code that belongs to this secret but to another minute is a clock; a code
    that belongs to no minute at all is a different secret, which is what a
    stale authenticator entry looks like.
    """
    drift = mfa.drift_windows(user.mfa_secret or "", code)
    if drift is None:
        return (
            "That code does not belong to this secret. If your authenticator holds more than "
            "one entry for this platform, an older one is being read: delete them, scan the "
            "code above again, and use the entry it creates."
        )
    seconds = abs(drift) * 30
    how_far = f"{seconds} seconds" if seconds < 120 else f"{round(seconds / 60)} minutes"
    direction = "behind" if drift < 0 else "ahead of"
    return (
        f"That code belongs to this secret but to a different minute: the device is roughly "
        f"{how_far} {direction} this server. Turn on automatic time on the device, wait for the "
        "next code, and try again."
    )


@router.post("/mfa/confirm")
def confirm_mfa(
    payload: MfaConfirm, principal: CurrentUser, db: AnonDb, request: Request
) -> MfaStatus:
    """Prove the authenticator holds the secret, and the factor goes live."""
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    return _confirm_enrolment(db, user, payload.code, request)


def _confirm_enrolment(db, user: User | None, code: str, request: Request) -> MfaStatus:
    _refuse_when_disabled()
    if user is None or not user.mfa_secret:
        raise ValidationFailed(
            "There is no enrolment to confirm.",
            {"code": "Start enrolment before confirming it."},
        )

    if user.mfa_enrolled:
        raise Conflict("A second factor is already enrolled.")
    counter = mfa.verify(user.mfa_secret, code, _last_counter(user))
    if counter is None:
        # Not Unauthenticated. The session is perfectly good; it is the six
        # digits that are wrong, and answering with a 401 told every client
        # that the caller had been signed out mid-enrolment.
        raise ValidationFailed(
            "That code was not accepted.",
            {"code": _why_rejected(user, code)},
        )

    user.mfa_enrolled_at = datetime.now(UTC)
    user.mfa_last_used_counter = counter

    audit.record(
        db,
        action="mfa_enrolled",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        ip_address=client_ip(request),
    )
    return MfaStatus(
        enabled=mfa.enabled(),
        enrolled=True,
        required=mfa.is_required_for(list(user.roles or [])),
        recovery_codes_remaining=len(user.mfa_recovery_codes or []),
    )


@router.delete("/mfa")
def remove_mfa(
    payload: LoginRequest, principal: CurrentUser, db: AnonDb, request: Request
) -> Ack:
    """Removing the factor needs the password and the factor itself.

    Anything less would make the factor removable by whoever already holds the
    session, which is the case it exists to defend against.
    """
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    if user is None or not user.password_hash or not verify_password(
        payload.password, user.password_hash
    ):
        raise Unauthenticated("Re-authentication failed.")
    if user.mfa_enrolled:
        _check_second_factor(db, user, payload.code, request)
    if mfa.is_required_for(list(user.roles or [])):
        raise Conflict(
            "This role requires a second factor, so it cannot be removed. "
            "Enrol a new authenticator instead."
        )

    user.mfa_secret = None
    user.mfa_enrolled_at = None
    user.mfa_recovery_codes = []
    user.mfa_last_used_counter = None

    audit.record(
        db,
        action="mfa_removed",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        ip_address=client_ip(request),
    )
    return Ack(message="The second factor is removed from this account.")


_bearer = HTTPBearer(auto_error=False)


def _enrolment_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise Unauthenticated("Sign in again to set up two-step verification.")
    return decode_enrolment_token(credentials.credentials)


EnrolmentPrincipal = Annotated[Principal, Depends(_enrolment_principal)]


def _enrolling_user(db, principal: Principal) -> User:
    user = db.execute(
        select(User).where(User.id == uuid.UUID(principal.user_id))
    ).scalar_one_or_none()
    if user is None or not user.active:
        raise Unauthenticated("Sign in again to set up two-step verification.")
    return user


@router.post("/sign-in/mfa/enrol")
def sign_in_enrol(
    principal: EnrolmentPrincipal, db: AnonDb, request: Request, restart: bool = False
) -> MfaEnrolment:
    """Enrolment for an account the sign-in sent here, on its enrolment token."""
    return _start_enrolment(db, _enrolling_user(db, principal), request, restart)


@router.post("/sign-in/mfa/confirm")
def sign_in_confirm(
    payload: MfaConfirm, principal: EnrolmentPrincipal, db: AnonDb, request: Request
) -> TokenResponse:
    """The first code proves the authenticator, and the session opens with it."""
    user = _enrolling_user(db, principal)
    _confirm_enrolment(db, user, payload.code, request)
    return _open_session(db, user, request, factor_presented=True)


@router.post("/federated/second-factor")
def federated_second_factor(
    payload: SecondFactor,
    db: AnonDb,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> TokenResponse:
    """A federated person whose provider showed no factor gives the local code.

    Only for someone already enrolled here. The session that comes back is
    signed by the platform and ends no later than the provider's token.
    """
    if settings.dsnlai_auth_mode != "oidc" or credentials is None:
        raise Unauthenticated("Present the identity provider's token with the code.")
    from app.core import oidc

    federated = oidc.verify(credentials.credentials, require_factor=False)
    user = db.execute(
        select(User).where(User.subject == federated.subject)
    ).scalar_one_or_none() or db.execute(
        select(User).where(User.work_email == federated.email)
    ).scalar_one_or_none()
    if user is None or not user.active or not user.mfa_enrolled:
        raise Unauthenticated(
            "No authenticator is enrolled here for this account. Sign in again at "
            "the identity provider and complete its second step."
        )
    if _locked(user):
        raise Unauthenticated(LOCKED_OUT)
    try:
        _check_second_factor(db, user, payload.code, request)
    except ValidationFailed:
        _count_failure(user)
        raise
    user.failed_login_count = 0
    audit.record(
        db,
        action="federated_second_factor_accepted",
        object_type="app_user",
        object_id=str(user.id),
        actor_id=user.id,
        actor_label=user.name,
        session_id=federated.session_id,
        ip_address=client_ip(request),
    )
    provider_expiry = datetime.fromtimestamp(federated.extra.get("expires_at") or 0, tz=UTC)
    session_expiry = datetime.now(UTC) + timedelta(minutes=settings.dsnlai_access_token_minutes)
    expires_at = min(provider_expiry, session_expiry)
    token = create_access_token(
        subject=user.subject,
        user_id=str(user.id),
        name=user.name,
        email=user.work_email,
        roles=list(user.roles or []),
        entities=user.entity_codes,
        session_id=federated.session_id or uuid.uuid4().hex,
        authenticated_at=federated.authenticated_at,
        mfa_satisfied=True,
        expires_at=expires_at,
        bridged=True,
    )
    return TokenResponse(
        access_token=token,
        expires_in=max(0, int((expires_at - datetime.now(UTC)).total_seconds())),
    )
