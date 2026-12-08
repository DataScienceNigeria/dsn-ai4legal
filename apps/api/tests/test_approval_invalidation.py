"""Post-approval changes invalidate approval, blocker 21."""

import io
import uuid

import pytest
from fastapi.testclient import TestClient

from app.services import approval_invalidation as service
from app.services import drive
from tests.conftest import needs_database


def _blocks(*texts: str) -> list[dict]:
    return [{"number": str(i + 1), "heading": "", "text": t} for i, t in enumerate(texts)]


def test_only_punctuation_spacing_or_case_is_trivial_and_numbers_never_are():
    old = _blocks("The Supplier shall deliver the goods.", "The fee is NGN 1,000,000.")
    trivial = service.diff_paragraphs(
        old, _blocks("the supplier  shall deliver the goods;", "The fee is NGN 1,000,000.")
    )
    assert [p["trivial"] for p in trivial] == [True]

    reworded = service.diff_paragraphs(
        old, _blocks("The Supplier may deliver the goods.", "The fee is NGN 1,000,000.")
    )
    assert [p["trivial"] for p in reworded] == [False]

    renumbered = service.diff_paragraphs(
        old, _blocks("The Supplier shall deliver the goods.", "The fee is NGN 1.000.000.")
    )
    assert [p["trivial"] for p in renumbered] == [False]


def _login(client: TestClient, email: str) -> dict:
    token = client.post("/api/v1/auth/token", json={"email": email, "password": "Lop-Demo-2026"})
    if token.status_code != 200:
        pytest.skip("The demo accounts are not seeded in this database.")
    return {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": "EAI"}


def _docx(*paragraphs: str) -> bytes:
    from docx import Document as Docx

    word = Docx()
    for paragraph in paragraphs:
        word.add_paragraph(paragraph)
    out = io.BytesIO()
    word.save(out)
    return out.getvalue()


BASE = (
    "The Supplier shall deliver the goods within thirty days of each order.",
    "The fee is NGN 1,000,000 payable monthly in arrears.",
)


@needs_database
def test_a_changed_pull_invalidates_and_only_a_trivial_change_can_be_carried(
    monkeypatch, own_eai_draft
):
    from sqlalchemy import text

    from app.db.session import owner_engine
    from app.main import app

    document_id, matter_id = own_eai_draft
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "update document set drive_file_id = 'blocker21fixturefile0000000001' "
                "where id = :d and drive_file_id is null"
            ),
            {"d": document_id},
        )
        head = connection.execute(
            text("select id from app_user where work_email = 'adaeze.okafor@dsn.example'")
        ).scalar()
    if head is None:
        pytest.skip("The demo accounts are not seeded in this database.")
    approval_ids = [uuid.uuid4(), uuid.uuid4()]
    client = TestClient(app)
    head_headers = _login(client, "adaeze.okafor@dsn.example")

    def serve(version: str, data: bytes) -> None:
        monkeypatch.setattr(drive, "metadata", lambda file_id, **kw: _meta(version))
        monkeypatch.setattr(
            drive, "download", lambda file_id, meta, **kw: drive.DriveFile(data, meta)
        )

    try:
        serve("blocker-21-base", _docx(*BASE))
        based = client.post(f"/api/v1/documents/{document_id}/drive-pull", headers=head_headers)
        assert based.status_code == 200, based.text
        base_id = based.json()["id"]
        with owner_engine.connect() as connection:
            digest = connection.execute(
                text("select content_hash from document where id = :id"), {"id": base_id}
            ).scalar()
        with owner_engine.begin() as connection:
            for index, decision in enumerate(("approved", "pending")):
                connection.execute(
                    text(
                        "insert into approval (id, matter_id, document_id, document_hash, "
                        "chain_snapshot, "
                        "reminders_sent, step_index, step_name, step_mode, approver_id, "
                        "approver_role, decision, created_at, updated_at) values (:id, :matter, "
                        ":doc, :hash, '{}', 0, :i, :name, 'sequential', :who, 'head_of_legal', "
                        ":decision, now(), now())"
                    ),
                    {
                        "id": approval_ids[index],
                        "matter": matter_id,
                        "doc": base_id,
                        "hash": digest,
                        "i": index,
                        "name": f"Test step {index + 1}",
                        "who": head,
                        "decision": decision,
                    },
                )
            connection.execute(
                text("update matter set status = 'in_approval' where id = :id"), {"id": matter_id}
            )

        serve(
            "blocker-21-a",
            _docx(
                "the supplier shall deliver the goods within thirty days of each order;", BASE[1]
            ),
        )
        pulled = client.post(f"/api/v1/documents/{base_id}/drive-pull", headers=head_headers)
        assert pulled.status_code == 200, pulled.text
        new_id = pulled.json()["id"]
        assert new_id != base_id

        approvals = client.get(f"/api/v1/matters/{matter_id}/approvals", headers=head_headers)
        mine = [a for a in approvals.json() if a["id"] in {str(i) for i in approval_ids}]
        assert {a["decision"] for a in mine} == {"invalidated"}
        assert all("pulled from Drive by" in a["invalidated_by_event"] for a in mine)
        matter = client.get(f"/api/v1/matters/{matter_id}", headers=head_headers).json()
        assert matter["status"] == "in_review"

        changes = client.get(f"/api/v1/documents/{new_id}/document-changes", headers=head_headers)
        change = changes.json()[0]
        assert change["only_trivial"] and change["carry_offered"]

        counsel = _login(client, "amaka.eze@dsn.example")
        url = f"/api/v1/document-changes/{change['id']}/carry-over"
        assert client.post(url, json={"reason": "x" * 20}, headers=counsel).status_code == 403
        outsider = _login(client, "chidi.nwosu@dsn.example") | {"X-Entity": "DSN"}
        assert client.post(url, json={"reason": "x" * 20}, headers=outsider).status_code == 404
        short = client.post(url, json={"reason": "too short"}, headers=head_headers)
        assert short.status_code == 422 and "reason" in short.json()["field_errors"]

        kept = client.post(
            url, json={"reason": "Capitalisation fixed in one word only."}, headers=head_headers
        )
        assert kept.status_code == 200, kept.text
        assert all(a["carried_from_id"] for a in kept.json())

        serve(
            "blocker-21-b",
            _docx("The Supplier may deliver the goods within sixty days of each order.", BASE[1]),
        )
        second = client.post(f"/api/v1/documents/{new_id}/drive-pull", headers=head_headers)
        assert second.status_code == 200, second.text
        latest = second.json()["id"]
        material = client.get(
            f"/api/v1/documents/{latest}/document-changes", headers=head_headers
        ).json()[0]
        assert not material["carry_offered"]
        with owner_engine.begin() as connection:
            connection.execute(
                text("update document_change set only_trivial = true where id = :id"),
                {"id": material["id"]},
            )
        forced = client.post(
            f"/api/v1/document-changes/{material['id']}/carry-over",
            json={"reason": "Pretending this is only punctuation."},
            headers=head_headers,
        )
        assert forced.status_code == 409 and "wording changed" in forced.json()["message"]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("delete from approval where id = any(:ids) or carried_from_id = any(:ids)"),
                {"ids": approval_ids},
            )


def _meta(version: str) -> drive.DriveMeta:
    return drive.DriveMeta(
        name="Agreement",
        mime_type=drive.DOCX,
        version=version,
        modified_at="2026-12-08T10:00:00Z",
        modified_by_name="Ngozi Eze",
        modified_by_email="ngozi.eze@dsn.example",
        trashed=False,
        size=100,
    )
