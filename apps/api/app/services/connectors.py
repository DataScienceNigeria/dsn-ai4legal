"""Runtime switch for external connectors: a revoked or inactive connector is not called."""

from __future__ import annotations

import os
from urllib.parse import urlparse

from sqlalchemy import select

from app.core.errors import Refused
from app.db.models.platform import Connector


def ensure_active(session, code: str) -> None:
    row = session.execute(select(Connector).where(Connector.code == code)).scalar_one_or_none()
    if row is not None and not row.active:
        raise Refused(
            "This connection is switched off. Ask an administrator to turn it back on.",
            [f"Connector {row.name} is not active."],
        )


def _truthy(value) -> bool:
    return value is True or (
        isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "on")
    )


def check_production_settings(settings) -> list[str]:
    problems: list[str] = []
    base_url = ""
    endpoint = getattr(settings, "openai_endpoint", None)
    if callable(endpoint):
        try:
            base_url = str(endpoint())
        except Exception:
            base_url = ""
    if not base_url:
        base_url = str(getattr(settings, "openai_base_url", "") or "")
    host = (urlparse(base_url).hostname or "").lower() if base_url else ""
    if host in ("localhost", "127.0.0.1", "::1"):
        problems.append(
            "The AI base URL points to localhost, which is not a production AI endpoint."
        )
    if len(getattr(settings, "dsnlai_webhook_secret", "") or "") < 32:
        problems.append("DSNLAI_WEBHOOK_SECRET is shorter than 32 characters.")
    if getattr(settings, "dsnlai_notify_transport", "") == "log":
        problems.append("The notify transport is log, so notifications are not delivered.")
    if getattr(settings, "dsnlai_demo_totp_secret", ""):
        problems.append(
            "DSNLAI_DEMO_TOTP_SECRET is set. "
            "Demo second factor secrets must not be used in production."
        )
    seed_flags = (
        "dsnlai_seed_on_startup",
        "dsnlai_seed_demo",
        "dsnlai_demo_mode",
        "dsnlai_seed",
        "seed_on_startup",
        "seed_demo",
        "demo_mode",
    )
    if any(_truthy(getattr(settings, name, None)) for name in seed_flags) or _truthy(
        os.environ.get("DSNLAI_SEED_ON_STARTUP")
    ) or _truthy(os.environ.get("DSNLAI_DEMO_MODE")):
        problems.append("A seed or demo flag is on. Seed and demo modes must be off in production.")
    if getattr(settings, "dsnlai_storage_backend", "") == "local":
        problems.append("The storage backend is local while the environment is production.")
    return problems
