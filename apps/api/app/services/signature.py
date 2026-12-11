"""Who actually collects the signatures.

One interface, and one provider behind it today: the internal simulation. It
is not a stub in the dismissive sense: it exercises the whole control path,
binding to an approved hash, refusing an unapproved one, and completing
through the same webhook. What it does not do is put a document in front of a
person outside this organisation, which is the part an external provider adds
when one is configured.

Cancellation is part of the interface because a signature request that is void
here and live at the provider is worse than no integration at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import settings


class ProviderRefused(RuntimeError):
    """The signature provider would not accept the request."""


@dataclass
class SignatureIssued:
    provider: str
    external_reference: str
    signing_urls: dict[str, str] = field(default_factory=dict)
    detail: str = ""


class SignatureProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def issue(
        self, document_name: str, document_hash: str, signers: list[dict], pdf: bytes | None
    ) -> SignatureIssued: ...

    def cancel(self, external_reference: str, reason: str) -> str: ...

    def state_of(self, external_reference: str) -> dict | None:
        """Where a request has got to, for a provider that cannot call back.

        Optional. A provider that pushes completion does not implement it, and
        the sweep asks the question of whoever answers.
        """
        del external_reference
        return None


class InternalProvider:
    """The built-in simulation.

    It issues a reference and nothing else leaves the platform. Completion
    arrives through the same signed webhook a real provider would call, so the
    archive path is the one that runs in production.
    """

    name = "internal"

    def available(self) -> bool:
        return True

    def issue(
        self,
        document_name: str,
        document_hash: str,
        signers: list[dict],
        pdf: bytes | None,
    ) -> SignatureIssued:
        # The arguments are part of the interface every provider implements.
        # This one reaches nothing, so it uses none of them, and says so here
        # rather than by silently dropping them from the signature.
        del document_name, document_hash, signers, pdf
        return SignatureIssued(
            provider=self.name,
            external_reference=f"SIG-{uuid.uuid4().hex[:12]}",
            detail=(
                "Issued internally. No external signing service is configured, so "
                "nothing was sent to the signers."
            ),
        )

    def cancel(self, external_reference: str, reason: str) -> str:
        del external_reference, reason
        return "Cancelled. Nothing had been sent, so there is nothing to withdraw."


PROVIDERS: dict[str, SignatureProvider] = {
    "internal": InternalProvider(),
}


def selected() -> SignatureProvider:
    provider = PROVIDERS.get(settings.dsnlai_signature_provider)
    if provider is None or not provider.available():
        return PROVIDERS["internal"]
    return provider
