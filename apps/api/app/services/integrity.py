"""Whether a document is still exactly what the record says it is.

A held file (an upload, a pull from Drive, counterparty paper, a signed copy)
is verified by hashing the stored bytes. A document assembled by the platform
is verified by hashing its stored wording the way generation did. Either way
the answer is computed on the server, so a reader sees a plain result and
never has to compare hashes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.db.models.document import Document
from app.services import storage
from app.services.hashing import content_hash, file_hash

GENERATED_FILE = "/generated/"

VERIFIED = "verified"
CHANGED = "changed"
UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Integrity:
    status: str
    basis: str
    detail: str
    checked_at: datetime


def _wording_hashes(document: Document) -> set[str]:
    blocks = document.blocks or []
    wording = [{"n": b.get("number"), "h": b.get("heading"), "t": b.get("text")} for b in blocks]
    return {
        content_hash(document.template_version_ref, list(document.clause_versions or []), wording),
        content_hash(blocks),
    }


def check(document: Document) -> Integrity:
    now = datetime.now(UTC)
    key = document.storage_key or ""
    if key and GENERATED_FILE not in key:
        try:
            data = storage.store.get(key)
        except Exception:
            return Integrity(
                UNAVAILABLE, "file", "The stored file could not be read just now.", now
            )
        if file_hash(data) == document.content_hash:
            return Integrity(VERIFIED, "file", "The stored file matches the record.", now)
        if not document.blocks:
            return Integrity(CHANGED, "file", "The stored file does not match the record.", now)
    if not document.blocks:
        return Integrity(UNAVAILABLE, "wording", "There is no stored wording to check.", now)
    if document.content_hash in _wording_hashes(document):
        return Integrity(VERIFIED, "wording", "The stored wording matches the record.", now)
    return Integrity(CHANGED, "wording", "The stored wording does not match the record.", now)
