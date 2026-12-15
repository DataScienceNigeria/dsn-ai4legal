"""Asking for a change after Legal accepts a request, until signature."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from app.core.errors import Conflict
from app.db.session import OwnerSession, owner_engine
from app.services.requested_changes import refuse_signature_while_open
from tests.conftest import needs_database
from tests.test_request_edits import LEGAL, REQUESTER, _answers, _submit, raised
from tests.test_triage_classification import _client

# The raised fixture, kept named here so pytest registers it for these tests.
_registered_raised = raised

OTHER_REQUESTER = "segun.lawal@dsn.example"
COUNSEL_A = "ifeoma.chukwu@dsn.example"
COUNSEL_B = "chidi.nwosu@dsn.example"
PROPOSED = "TEST please change the completion date on this matter"
REASON = "TEST the counterparty deadline has moved earlier than planned"


def _accepted(requester, legal, raised):
    request_id = _submit(requester, _answers("engage_consultant"))["id"]
    raised.append(request_id)
    reply = legal.post(f"/api/v1/triage/{request_id}/accept", json={"revision": 1})
    assert reply.status_code == 201, reply.text
    return request_id, reply.json()


def _payload(proposed=PROPOSED, reason=REASON):
    return {"proposed_change": proposed, "reason": reason}


def _ask(client, request_id, proposed=PROPOSED, reason=REASON):
    return client.post(
        f"/api/v1/requests/{request_id}/changes", json=_payload(proposed, reason)
    )


def _decide(client, matter_id, change_id, decision, response="TEST done as asked here"):
    return client.post(
        f"/api/v1/matters/{matter_id}/requested-changes/{change_id}/decision",
        json={"decision": decision, "response": response},
    )


def _status(requester, request_id):
    reply = requester.get(f"/api/v1/requests/{request_id}/status")
    assert reply.status_code == 200, reply.text
    return reply.json()


def _notifications(reference, kind):
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT recipient_id, kind, title, body, matter_id, target_type, "
                "target_id, section, resolved_at FROM notification "
                "WHERE reference = :reference AND kind = :kind"
            ),
            {"reference": reference, "kind": kind},
        ).mappings()
        return [dict(row) for row in rows]


def _user_id(email):
    with owner_engine.connect() as connection:
        return connection.execute(
            text("SELECT id FROM app_user WHERE work_email = :email"), {"email": email}
        ).scalar()


def _unassigned_counsel(matter):
    responsible = matter.get("responsible_lawyer_id")
    for email in (COUNSEL_A, COUNSEL_B):
        if str(_user_id(email)) != str(responsible):
            return _client(email)
    raise AssertionError("Both counsels are the responsible lawyer.")


@needs_database
def test_applied_and_declined_cycles_notify_and_show_in_the_status_list(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    request_id, matter = _accepted(requester, legal, raised)
    assert _status(requester, request_id)["can_request_change"] is True
    assert _status(requester, request_id)["changes"] == []

    applied = _ask(requester, request_id)
    assert applied.status_code == 201, applied.text
    first = applied.json()
    assert (first["status"], first["requested_by_name"], first["decided_by_name"]) == (
        "pending",
        "Tunde Bakare",
        None,
    )
    legal_notes = _notifications(first["reference"], "change_request")
    assert legal_notes, "No notification reached Legal."
    assert all(row["title"] == f"Change requested on {matter['number']}" for row in legal_notes)
    assert all("Tunde Bakare" in (row["body"] or "") for row in legal_notes)
    if matter["responsible_lawyer_id"]:
        assert any(
            str(row["recipient_id"]) == str(matter["responsible_lawyer_id"])
            and str(row["matter_id"]) == str(matter["id"])
            for row in legal_notes
        )
    pending_status = _status(requester, request_id)
    assert pending_status["can_request_change"] is False
    assert [change["status"] for change in pending_status["changes"]] == ["pending"]

    decided = _decide(legal, matter["id"], first["id"], "applied", "TEST applied on the matter")
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert (body["status"], body["response"], body["decided_by_name"]) == (
        "applied",
        "TEST applied on the matter",
        "Adaeze Okafor",
    )
    assert body["decided_at"] is not None
    determined = _notifications(first["reference"], "change_determined")
    assert len(determined) == 1
    assert str(determined[0]["recipient_id"]) == str(_user_id(REQUESTER))
    assert determined[0]["title"] == f"{first['reference']}: change applied"
    assert determined[0]["body"] == "TEST applied on the matter"
    assert (determined[0]["target_type"], str(determined[0]["target_id"])) == (
        "portal_request",
        request_id,
    )
    assert _notifications(first["reference"], "change_request")[0]["resolved_at"] is not None
    with owner_engine.connect() as connection:
        actions = set(
            connection.execute(
                text(
                    "SELECT action FROM audit_event WHERE object_type = "
                    "'matter_change_request' AND object_id = :reference"
                ),
                {"reference": first["reference"]},
            ).scalars()
        )
    assert {"matter_change_requested", "matter_change_applied"} <= actions

    second = _ask(requester, request_id, "TEST change the value on this matter please").json()
    declined = _decide(
        legal, matter["id"], second["id"], "declined", "TEST not agreed for the stated reason"
    )
    assert declined.status_code == 200, declined.text
    assert (declined.json()["status"], declined.json()["decided_by_name"]) == (
        "declined",
        "Adaeze Okafor",
    )
    refused = _notifications(second["reference"], "change_determined")
    assert refused[0]["title"] == f"{second['reference']}: change declined"

    third = _ask(requester, request_id, "TEST change the parties named please").json()
    withdrawn = requester.post(f"/api/v1/requests/{request_id}/changes/{third['id']}/withdraw")
    assert withdrawn.status_code == 200, withdrawn.text
    assert (withdrawn.json()["status"], withdrawn.json()["decided_by_name"]) == ("withdrawn", None)
    assert _notifications(third["reference"], "change_request")[0]["resolved_at"] is not None

    listed = legal.get(f"/api/v1/matters/{matter['id']}/requested-changes")
    assert listed.status_code == 200, listed.text
    assert [row["reference"] for row in listed.json()] == [
        third["reference"],
        second["reference"],
        first["reference"],
    ]
    assert [row["requested_by_name"] for row in listed.json()] == ["Tunde Bakare"] * 3

    final_status = _status(requester, request_id)
    assert final_status["can_request_change"] is True
    assert [change["reference"] for change in final_status["changes"]] == [
        third["reference"],
        second["reference"],
        first["reference"],
    ]


@needs_database
def test_refusals_validation_access_and_pairings(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    unaccepted = _submit(requester, _answers("engage_consultant"))["id"]
    raised.append(unaccepted)
    early = _ask(requester, unaccepted)
    assert early.status_code == 409, early.text

    request_id, matter = _accepted(requester, legal, raised)
    bad_values = ["", "x" * 9, "x" * 2001, " \t\n ", "TEST bad\x00change in here"]
    for bad in bad_values:
        refused = _ask(requester, request_id, proposed=bad)
        assert refused.status_code == 422, refused.text
        assert "proposed_change" in refused.json()["field_errors"]
        refused = _ask(requester, request_id, reason=bad)
        assert refused.status_code == 422, refused.text
        assert "reason" in refused.json()["field_errors"]

    for good in ("x" * 10, "y" * 2000):
        made = _ask(requester, request_id, proposed=good, reason="z" * 10)
        assert made.status_code == 201, made.text[:200]
        taken_back = requester.post(
            f"/api/v1/requests/{request_id}/changes/{made.json()['id']}/withdraw"
        )
        assert taken_back.status_code == 200, taken_back.text
    long_reason = _ask(requester, request_id, reason="r" * 2000)
    assert long_reason.status_code == 201, long_reason.text[:200]
    assert (
        requester.post(
            f"/api/v1/requests/{request_id}/changes/{long_reason.json()['id']}/withdraw"
        ).status_code
        == 200
    )

    assert _ask(_client(OTHER_REQUESTER), request_id).status_code == 404
    assert _ask(legal, request_id).status_code == 404
    assert requester.get(f"/api/v1/matters/{uuid.uuid4()}/requested-changes").status_code == 404

    open_change = _ask(requester, request_id).json()
    second_try = _ask(requester, request_id, "TEST another change on top of the open one")
    assert second_try.status_code == 409, second_try.text
    assert open_change["reference"] in second_try.json()["message"]
    assert "Withdraw" in second_try.json()["message"]

    unassigned = _unassigned_counsel(matter)
    assert _decide(unassigned, matter["id"], open_change["id"], "applied").status_code == 403

    other_id, other_matter = _accepted(requester, legal, raised)
    wrong_withdraw = requester.post(
        f"/api/v1/requests/{other_id}/changes/{open_change['id']}/withdraw"
    )
    assert wrong_withdraw.status_code == 404, wrong_withdraw.text
    assert _decide(legal, other_matter["id"], open_change["id"], "applied").status_code == 404
    assert _decide(legal, uuid.uuid4(), open_change["id"], "applied").status_code == 404
    bogus_withdraw = requester.post(
        f"/api/v1/requests/{request_id}/changes/{uuid.uuid4()}/withdraw"
    )
    assert bogus_withdraw.status_code == 404, bogus_withdraw.text

    decided = _decide(legal, matter["id"], open_change["id"], "applied")
    assert decided.status_code == 200, decided.text
    again = _decide(legal, matter["id"], open_change["id"], "declined")
    assert again.status_code == 409, again.text
    assert "applied" in again.json()["message"]
    late_withdraw = requester.post(
        f"/api/v1/requests/{request_id}/changes/{open_change['id']}/withdraw"
    )
    assert late_withdraw.status_code == 409, late_withdraw.text
    assert "applied" in late_withdraw.json()["message"]


@needs_database
def test_a_signed_matter_refuses_asking_and_applying_but_allows_declining(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    request_id, matter = _accepted(requester, legal, raised)
    change = _ask(requester, request_id).json()

    with OwnerSession() as db, pytest.raises(Conflict, match=change["reference"]):
        refuse_signature_while_open(db, uuid.UUID(matter["id"]))

    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE matter SET status = 'executed' WHERE id = :id"), {"id": matter["id"]}
        )

    refused_ask = _ask(requester, request_id, "TEST a change after signature please")
    assert refused_ask.status_code == 409, refused_ask.text
    assert "signed" in refused_ask.json()["message"]

    refused_apply = _decide(legal, matter["id"], change["id"], "applied")
    assert refused_apply.status_code == 409, refused_apply.text
    assert "signed" in refused_apply.json()["message"]
    assert "Decline" in refused_apply.json()["message"]

    declined = _decide(
        legal, matter["id"], change["id"], "declined", "TEST the agreement is signed already"
    )
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "declined"
    with OwnerSession() as db:
        refuse_signature_while_open(db, uuid.UUID(matter["id"]))

    assert _ask(requester, request_id, "TEST another change after signature").status_code == 409
    signed_status = _status(requester, request_id)
    assert signed_status["can_request_change"] is False
    assert [row["status"] for row in signed_status["changes"]] == ["declined"]


@needs_database
def test_concurrent_asks_and_a_withdraw_against_a_decision_leave_one_winner(raised):
    requester, legal = _client(REQUESTER), _client(LEGAL)
    request_id, matter = _accepted(requester, legal, raised)

    def ask(client, text_value, barrier):
        barrier.wait(timeout=30)
        return client.post(
            f"/api/v1/requests/{request_id}/changes",
            json=_payload(f"TEST {text_value} please change this now"),
        )

    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(ask, _client(REQUESTER), "race A", barrier),
            pool.submit(ask, _client(REQUESTER), "race B", barrier),
        ]
        replies = [future.result() for future in futures]
    assert sorted(reply.status_code for reply in replies) == [201, 409], [
        reply.text for reply in replies
    ]
    changes = _status(requester, request_id)["changes"]
    pending = [row for row in changes if row["status"] == "pending"]
    assert len(pending) == 1, pending
    change = pending[0]

    def withdraw(client, gate):
        gate.wait(timeout=30)
        return client.post(f"/api/v1/requests/{request_id}/changes/{change['id']}/withdraw")

    def decide(client, gate):
        gate.wait(timeout=30)
        return _decide(client, matter["id"], change["id"], "applied", "TEST raced decision wins")

    gate = threading.Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        withdrawn_future = pool.submit(withdraw, _client(REQUESTER), gate)
        decided_future = pool.submit(decide, _client(LEGAL), gate)
        withdrawn_reply = withdrawn_future.result()
        decided_reply = decided_future.result()
    assert sorted([withdrawn_reply.status_code, decided_reply.status_code]) == [200, 409], [
        withdrawn_reply.text,
        decided_reply.text,
    ]
    final = legal.get(f"/api/v1/matters/{matter['id']}/requested-changes").json()[0]
    if withdrawn_reply.status_code == 200:
        assert final["status"] == "withdrawn"
    else:
        assert final["status"] == "applied"
