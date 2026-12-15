"""Editing a request between submission and acceptance."""

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.db.session import owner_engine
from app.domain import intake_form
from tests.conftest import needs_database
from tests.test_triage_classification import _client

REQUESTER = "tunde.bakare@dsn.example"
LEGAL = "adaeze.okafor@dsn.example"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _answers(type_code: str) -> dict:
    """The fewest answers the form accepts, worked out from the form itself."""
    later = date.today() + timedelta(days=30)
    known = {
        "project_name": "TEST-EDIT original name",
        "counterparty_legal_name": "TEST Edit Party Limited",
        "contract_value": "1000000",
    }
    answers: dict = dict(known)
    files = {"counterparty_draft": 1, "supporting_documents": 1}
    for _ in range(12):
        _, errors = intake_form.validate(type_code, answers, files, date.today())
        for name in list(errors):
            question = intake_form.QUESTION_BY_NAME.get(name)
            if question is None or question["type"] == "file":
                files.pop(name, None)
                continue
            options = [o["value"] for o in question.get("options", [])]
            answers[name] = known.get(name) or {
                "choice": "no" if "no" in options else (options or [""])[0],
                "multi": options[:1],
                "date": later.isoformat(),
                "email": "someone@example.test",
                "number": "1000000",
            }.get(question["type"], "TEST answer")
        if not errors:
            return answers
    raise AssertionError(errors)


def _submit(client, answers: dict) -> dict:
    reply = client.post(
        "/api/v1/requests/intake",
        data={
            "request_type_code": "engage_consultant",
            "entity": "DSN",
            "answers": json.dumps(answers),
        },
        files=[("supporting_documents", ("old.pdf", PDF, "application/pdf"))],
    )
    assert reply.status_code in (200, 201), reply.text
    return reply.json()


def _edit(client, request_id, answers, revision=1, files=None, **extra):
    return client.put(
        f"/api/v1/requests/{request_id}/intake",
        data={"answers": json.dumps(answers), "revision": revision, **extra},
        files=files,
    )


@pytest.fixture
def raised():
    made: list[str] = []
    yield made
    with owner_engine.begin() as connection:
        for request_id in made:
            where = {"id": request_id}
            connection.execute(
                text("UPDATE request SET record_class = 'test' WHERE id = :id"), where
            )
            connection.execute(
                text("UPDATE matter SET record_class = 'test' WHERE request_id = :id"), where
            )
            if not connection.execute(
                text("SELECT 1 FROM matter WHERE request_id = :id"), where
            ).scalar():
                connection.execute(text("DELETE FROM notification WHERE target_id = :id"), where)
                connection.execute(text("DELETE FROM request WHERE id = :id"), where)


@needs_database
def test_an_edit_keeps_legals_corrections_and_must_be_read_before_acceptance(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    answers = _answers("engage_consultant")
    request_id = _submit(requester, answers)["id"]
    raised.append(request_id)
    triage = f"/api/v1/triage/{request_id}"

    assert legal.get(triage).json()["request"]["revision"] == 1
    assert legal.patch(triage, json={"subject": "Legal name"}).status_code == 200
    assert legal.patch(f"{triage}/terms", json={"value_amount": "2000000"}).status_code == 200

    quiet = _edit(requester, request_id, {**answers, "department": "TEST Operations"})
    assert quiet.status_code == 200, quiet.text
    shown = legal.get(triage).json()["request"]
    assert shown["subject"] == "Legal name"
    assert shown["edit_conflicts"] == []
    assert [c["after"] for c in shown["edits"][0]["changes"]] == ["TEST Operations"]

    renamed = {**answers, "department": "TEST Operations", "project_name": "TEST-EDIT renamed"}
    changed = {**renamed, "contract_value": "3000000"}
    assert _edit(requester, request_id, changed, revision=2).status_code == 200

    stale = legal.post(f"{triage}/accept", json={"revision": 2})
    assert (stale.status_code, stale.json()["code"]) == (409, "request_changed")
    disputed = legal.post(f"{triage}/accept", json={"revision": 3})
    assert disputed.status_code == 422
    assert "edit_conflicts" in disputed.json()["field_errors"]

    shown = legal.get(triage).json()["request"]
    assert {c["field"] for c in shown["edit_conflicts"]} == {"subject", "contract_value"}
    settle = f"{triage}/conflicts"
    assert (
        legal.post(f"{settle}/subject", json={"use": "legal", "revision": 2}).status_code == 409
    )
    assert (
        legal.post(f"{settle}/subject", json={"use": "legal", "revision": 3}).status_code == 200
    )
    taken = legal.post(f"{settle}/contract_value", json={"use": "requester", "revision": 3})
    assert taken.json()["request"]["edit_conflicts"] == []

    accepted = legal.post(f"{triage}/accept", json={"revision": 3})
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["title"] == "Legal name"
    assert float(accepted.json()["value_amount"]) == 3_000_000
    late = _edit(requester, request_id, answers, revision=3)
    assert late.status_code == 409
    assert "accepted" in late.json()["message"]


@needs_database
def test_who_may_edit_and_what_is_refused(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    answers = _answers("engage_consultant")
    request_id = _submit(requester, answers)["id"]
    own = _submit(legal, answers)["id"]
    raised.extend([request_id, own])
    changed = {**answers, "department": "TEST Operations"}

    assert _edit(legal, request_id, changed).status_code == 404
    assert legal.get(f"/api/v1/requests/{request_id}").json()["editable"] is False
    assert _edit(requester, request_id, answers).status_code == 422
    blank = _edit(requester, request_id, {**changed, "project_name": " "})
    assert "project_name" in blank.json()["field_errors"]
    long = {**changed, "project_name": "x" * (intake_form.TEXT_LIMIT + 1)}
    assert "project_name" in _edit(requester, request_id, long).json()["field_errors"]
    for bad in ("0", "-1", "abc"):
        assert _edit(requester, request_id, changed, revision=bad).status_code == 422
    assert requester.get(f"/api/v1/requests/{request_id}").json()["revision"] == 1

    returned = legal.post(f"/api/v1/triage/{own}/return", json={"reason": "TEST more detail"})
    assert returned.status_code == 200
    mine = legal.get(f"/api/v1/requests/{own}").json()
    assert (mine["editable"], mine["returned"]) == (True, True)
    unread = _edit(legal, own, changed)
    assert unread.json()["code"] == "request_changed"
    assert _edit(legal, own, changed, answering_return=True).status_code == 200
    assert legal.get(f"/api/v1/requests/{own}").json()["status"] == "in_triage"

    closed = legal.post(f"/api/v1/triage/{own}/close", json={"reason": "TEST", "revision": 2})
    assert closed.status_code == 200
    assert "closed" in _edit(legal, own, answers, revision=2).json()["message"]


@needs_database
def test_replaced_files_stay_on_record_and_only_own_files_can_be_replaced(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    answers = _answers("engage_consultant")
    first = _submit(requester, answers)
    request_id = first["id"]
    raised.append(request_id)
    [old] = first["attachments"]
    assert old["purpose"] == "supporting_documents"

    for bad in ("nope", "{}", "[1]", json.dumps([str(uuid.uuid4())])):
        refused = _edit(requester, request_id, answers, replaced_files=bad)
        assert "supporting_documents" in refused.json()["field_errors"]
    emptied = _edit(requester, request_id, answers, replaced_files=json.dumps([old["id"]]))
    assert "supporting_documents" in emptied.json()["field_errors"]
    too_many = [
        ("supporting_documents", (f"{n}.pdf", PDF, "application/pdf")) for n in range(20)
    ]
    assert _edit(requester, request_id, answers, files=too_many).status_code == 422

    swapped = _edit(
        requester,
        request_id,
        answers,
        files=[("supporting_documents", ("new.pdf", PDF, "application/pdf"))],
        replaced_files=json.dumps([old["id"]]),
    )
    assert [f["filename"] for f in swapped.json()["attachments"]] == ["new.pdf"]
    shown = legal.get(f"/api/v1/triage/{request_id}").json()["request"]
    assert {f["filename"]: bool(f["replaced_at"]) for f in shown["attachments"]} == {
        "old.pdf": True,
        "new.pdf": False,
    }
    assert shown["edits"][0]["files_replaced"] == ["old.pdf"]
    again = _edit(
        requester, request_id, answers, revision=2, replaced_files=json.dumps([old["id"]])
    )
    assert again.status_code == 422


@needs_database
def test_an_edit_and_an_acceptance_at_once_leave_one_winner(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    answers = _answers("engage_consultant")
    for attempt in range(4):
        request_id = _submit(requester, answers)["id"]
        raised.append(request_id)
        with ThreadPoolExecutor(3) as pool:
            edits = [
                pool.submit(_edit, requester, request_id, {**answers, "department": name})
                for name in (f"TEST A{attempt}", f"TEST B{attempt}")
            ]
            accept = pool.submit(
                legal.post, f"/api/v1/triage/{request_id}/accept", json={"revision": 1}
            )
            codes = sorted([*(e.result().status_code for e in edits), accept.result().status_code])
        assert codes in ([200, 409, 409], [201, 409, 409])
