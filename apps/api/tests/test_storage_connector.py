"""The object storage connector switch is enforced inside the Azure backend itself."""

import pytest
from sqlalchemy import text

from app.core.errors import Refused
from app.services import storage
from tests.conftest import needs_database


def _set_active(active: bool) -> None:
    from app.db.session import owner_engine

    with owner_engine.begin() as connection:
        connection.execute(
            text("update connector set active = :active where code = 'object_storage'"),
            {"active": active},
        )


@needs_database
def test_a_switched_off_connector_stops_every_azure_read_and_write(monkeypatch):
    calls: list[str] = []

    class FakeContainer:
        def upload_blob(self, key, *a, **kw):
            calls.append(f"upload {key}")

        def download_blob(self, key):
            calls.append(f"download {key}")
            raise AssertionError("Azure must not be read while the connector is off")

        def list_blobs(self):
            calls.append("list")
            return []

    store = storage.AzureStore()
    monkeypatch.setattr(store, "_client", lambda: FakeContainer())
    storage.connector_switch.reset()
    _set_active(False)
    try:
        attempts = [
            lambda: store.put("EAI/a.docx", b"x", "application/octet-stream"),
            lambda: store.put_immutable("EAI/b.pdf", b"x", "application/pdf", 7),
            lambda: store.get("EAI/a.docx"),
            lambda: store.keys(),
        ]
        for attempt in attempts:
            with pytest.raises(Refused):
                attempt()
        assert calls == []
    finally:
        _set_active(True)
        storage.connector_switch.reset()

    assert store.put("EAI/a.docx", b"x", "application/octet-stream") == "EAI/a.docx"
    assert calls == ["upload EAI/a.docx"]
