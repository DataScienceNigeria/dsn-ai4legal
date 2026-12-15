"""Application entry point."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core import context
from app.core.config import DEVELOPMENT_SECRET_KEY, DEVELOPMENT_WEBHOOK_SECRET, settings
from app.core.deps import client_ip
from app.core.errors import PlatformError, ValidationFailed

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Refuse to start on anything that would be a defect in production.

    A platform that comes up with its document store unreachable accepts
    uploads it cannot keep, and one running on the signing key that ships with
    the repository will accept a token anybody could have minted. Both stop it
    here rather than at the first signed agreement.
    """
    from app.services.storage import store

    log = logging.getLogger(__name__)

    if not settings.is_development and settings.dsnlai_secret_key == DEVELOPMENT_SECRET_KEY:
        raise RuntimeError(
            "DSNLAI_SECRET_KEY is still the one in the repository, so anybody "
            f"holding it could sign a token for any role. Set it before running a "
            f"{settings.dsnlai_env} deployment."
        )

    if not settings.is_development:
        webhook_secret = settings.dsnlai_webhook_secret
        if not webhook_secret:
            raise RuntimeError(
                "DSNLAI_WEBHOOK_SECRET is not set, so no webhook can be verified. "
                f"Set it before running a {settings.dsnlai_env} deployment."
            )
        if webhook_secret in (settings.dsnlai_secret_key, DEVELOPMENT_SECRET_KEY):
            raise RuntimeError(
                "DSNLAI_WEBHOOK_SECRET is the token signing key. Whatever holds the "
                "webhook secret, n8n among them, could then sign a session for any "
                "role. Give it a value of its own."
            )
        if webhook_secret == DEVELOPMENT_WEBHOOK_SECRET:
            raise RuntimeError(
                "DSNLAI_WEBHOOK_SECRET is still the one in the repository, so anybody "
                "holding it could forge mail and signature callbacks. Set it before "
                f"running a {settings.dsnlai_env} deployment."
            )

    store.verify()
    log.info("Documents are kept in the %s store.", store.backend.name)

    if not settings.is_development and not settings.allowed_origins:
        log.warning(
            "DSNLAI_ALLOWED_ORIGINS is empty, so no browser origin may call this "
            "API. Set it to the address the interface is served from, unless one "
            "address fronts both."
        )

    if settings.dsnlai_env == "production":
        from app.services.connectors import check_production_settings

        for problem in check_production_settings(settings):
            log.warning("Production settings: %s", problem)
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Legal Operations Platform",
    version="1.0.0",
    description=(
        "DSN and EqualyzAI legal staff. AI may recommend, an authorised human "
        "must confirm. The API is the only write path."
    ),
    # The schema is a map of every route and parameter, which is a reference
    # for development and a reconnaissance aid anywhere else.
    openapi_url="/api/v1/openapi.json" if settings.is_development else None,
    docs_url="/api/v1/docs" if settings.is_development else None,
    redoc_url="/api/v1/redoc" if settings.is_development else None,
)

@app.middleware("http")
async def carry_the_request_context(request: Request, call_next):
    """Hold where a request came from, so the audit does not have to be asked.

    Every service that appends to the trail would otherwise need a ``Request``
    parameter it has no other use for, and eleven of a hundred and twelve call
    sites had one. Set here, read in ``audit.record``, reset on the way out.
    """
    token = context.set_context(
        context.RequestContext(
            ip_address=client_ip(request),
            user_agent=(request.headers.get("user-agent") or None),
        )
    )
    try:
        return await call_next(request)
    finally:
        context.reset_context(token)


@app.middleware("http")
async def unhandled_error_to_problem(request: Request, call_next):
    """Turn an unhandled failure into a response the browser can read.

    Starlette's own handler for an unhandled exception sits outside the CORS
    layer, so a 500 reaches the browser with no CORS header and is reported as
    a CORS failure. The real error then never appears in the console. This
    catches first, inside CORS, so the status and reason survive the trip.
    """
    try:
        return await call_next(request)
    except Exception:
        logging.getLogger(__name__).exception("Unhandled error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "code": "internal_error",
                "message": "Something failed on the server. The error has been logged.",
            },
        )


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.is_development else settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Template-Version", "X-Template-Source"],
)


_REFUSAL_LOG: dict[tuple[str, str], float] = {}

#: Refused attempts an auditor reviews, whatever the reason they failed.
_SENSITIVE_ATTEMPTS: dict[tuple[str, str], str] = {
    ("POST", "/approvals/{id}/decision"): "approval_attempt_failed",
    ("POST", "/matters/{id}/approvals"): "approval_attempt_failed",
    ("POST", "/signature/requests"): "signature_attempt_failed",
    ("POST", "/signature/requests/{id}/cancel"): "signature_attempt_failed",
    ("POST", "/matters/{id}/execute-wet-ink"): "signature_attempt_failed",
    ("POST", "/matters/{id}/export"): "export_attempt_failed",
    ("POST", "/exports"): "export_attempt_failed",
    ("POST", "/exports/{id}/decision"): "export_attempt_failed",
    ("GET", "/exports/{id}/download-link"): "export_attempt_failed",
    ("POST", "/deletions"): "deletion_attempt_failed",
    ("POST", "/deletions/{id}/decision"): "deletion_attempt_failed",
}


def _audit_access_refusal(request: Request, exc: PlatformError) -> None:
    try:
        from app.core.errors import Forbidden, NotFound

        path = request.url.path
        if not path.startswith("/api/v1/"):
            return
        import re
        import time
        import uuid

        segments = [part for part in path.split("/") if part]
        uuid_re = re.compile(
            r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        )
        object_type = None
        object_id = None
        matter_id = None
        template_parts: list[str] = []
        for index, part in enumerate(segments):
            if uuid_re.match(part):
                template_parts.append("{id}")
                previous = segments[index - 1] if index else ""
                if previous == "matters":
                    object_type, object_id, matter_id = "matter", part, part
                elif previous == "documents":
                    object_type, object_id = "document", part
                elif previous == "contracts":
                    object_type, object_id = "contract", part
            else:
                template_parts.append(part)
        template = "/" + "/".join(template_parts)
        sensitive = _SENSITIVE_ATTEMPTS.get((request.method, template.removeprefix("/api/v1")))
        if sensitive is not None:
            action = sensitive
            if object_type is None:
                object_type = template_parts[2] if len(template_parts) > 2 else "request"
                object_id = next((p for p in segments if uuid_re.match(p)), None)
        elif object_type is not None and isinstance(exc, (Forbidden, NotFound)):
            action = "access_refused"
        else:
            return

        header = request.headers.get("authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not token:
            return
        from app.core import audit
        from app.core.security import decode_token

        try:
            principal = decode_token(token)
        except Exception:
            return
        if not principal.user_id:
            return

        key = (str(principal.user_id), template)
        now = time.monotonic()
        if now - _REFUSAL_LOG.get(key, -60.0) < 60:
            return
        _REFUSAL_LOG[key] = now

        from app.db.models.contract import Contract
        from app.db.models.document import Document
        from app.db.models.matter import Matter
        from app.db.session import owner_session

        model = {"matter": Matter, "document": Document, "contract": Contract}.get(object_type)
        object_entity = None
        if model is not None and object_id:
            with owner_session() as lookup:
                target = lookup.get(model, uuid.UUID(object_id))
                object_entity = target.entity if target is not None else None
        if object_entity is None and principal.entities:
            object_entity = principal.entities[0]

        audit.record_refusal(
            action=action,
            object_type=object_type,
            object_id=object_id,
            actor_id=principal.user_id,
            actor_label=principal.name or "system",
            entity=object_entity,
            result="failure",
            detail=f"{request.method} {template}: {exc.detail}"[:500],
            matter_id=matter_id,
            principal=principal,
        )
    except Exception:
        logging.getLogger(__name__).warning(
            "The access refusal audit write failed.", exc_info=True
        )


@app.exception_handler(PlatformError)
def platform_error_handler(request: Request, exc: PlatformError) -> JSONResponse:
    _audit_access_refusal(request, exc)
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


_REQUEST_LOCATIONS = {"body", "query", "path", "header", "cookie"}


def _plain_validation_message(error: dict) -> str:
    kind = error.get("type", "")
    ctx = error.get("ctx") or {}
    if kind == "missing":
        return "This field is required."
    if kind == "string_too_long":
        return f"Use {ctx.get('max_length')} characters or fewer."
    if kind == "string_too_short":
        return f"Use at least {ctx.get('min_length')} characters."
    if kind.startswith("date") or kind.startswith("datetime"):
        return "Choose a real calendar date in the form YYYY-MM-DD."
    if kind.startswith("uuid"):
        return "This reference is not valid."
    if kind in {"int_parsing", "float_parsing", "decimal_parsing", "int_type", "float_type"}:
        return "Enter a number."
    if kind in {"greater_than", "greater_than_equal", "less_than", "less_than_equal"}:
        return "This number is out of the allowed range."
    if kind in {"literal_error", "enum"}:
        return "Choose one of the allowed values."
    return "This value is not valid."


@app.exception_handler(RequestValidationError)
def request_validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    field_errors: dict[str, str] = {}
    for error in exc.errors():
        loc = list(error.get("loc") or ())
        if loc and loc[0] in _REQUEST_LOCATIONS:
            loc = loc[1:]
        key = ".".join(str(part) for part in loc) or "form"
        field_errors.setdefault(key, _plain_validation_message(error))
    failure = ValidationFailed("Some fields need attention.", field_errors)
    return JSONResponse(status_code=422, content=failure.payload())


def _health() -> dict[str, str]:
    return {
        "status": "ok",
        "environment": settings.dsnlai_env,
        "storage": settings.dsnlai_storage_backend,
    }


@app.get("/health", tags=["platform"])
def health() -> dict[str, str]:
    """For the container's own probe, which reaches the port directly."""
    return _health()


@app.get("/api/v1/health", tags=["platform"])
def health_through_the_proxy() -> dict[str, str]:
    """The same answer, where a proxy can reach it.

    A reverse proxy routes ``/api/`` here and everything else to the interface,
    so a checker asking the public address for ``/health`` gets the interface's
    404 and reports the platform down while it is serving perfectly well.
    """
    return _health()


def register_routers() -> None:
    from app.api.v1 import (
        admin,
        ai,
        approval_changes,
        approvals,
        assessments,
        audit_engagements,
        auth,
        connectors,
        consultants,
        contracts,
        counterparties,
        counterparty_paper,
        document_review,
        documents,
        emergency_access,
        exports,
        history,
        library,
        library_imports,
        lifecycle,
        matters,
        obligations,
        quality,
        reports,
        request_drafts,
        requested_changes,
        requests,
        retention,
        scim,
        signing_delegations,
        terms,
        webhooks,
        workspace,
    )

    prefix = "/api/v1"
    for module in (
        approval_changes,
        auth,
        requests,
        request_drafts,
        matters,
        library,
        library_imports,
        documents,
        emergency_access,
        signing_delegations,
        audit_engagements,
        history,
        document_review,
        counterparty_paper,
        approvals,
        contracts,
        obligations,
        lifecycle,
        consultants,
        counterparties,
        connectors,
        retention,
        exports,
        ai,
        assessments,
        quality,
        reports,
        admin,
        workspace,
        terms,
        requested_changes,
        scim,
        webhooks,
    ):
        app.include_router(module.router, prefix=prefix)


register_routers()
