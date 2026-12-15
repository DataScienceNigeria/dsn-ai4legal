"""Raising a new request again from one Legal closed without a matter."""

import json
import uuid
from datetime import date, timedelta

from tests.conftest import needs_database
from tests.test_request_edits import PDF, _answers, _submit, raised  # noqa: F401
from tests.test_triage_classification import _client

REQUESTER = "tunde.bakare@dsn.example"
OTHER_REQUESTER = "segun.lawal@dsn.example"
LEGAL = "adaeze.okafor@dsn.example"


def _raise(
    client, answers, raised_from, *, type_code="engage_consultant", entity="DSN", files=None
):
    if files is None:
        files = [("supporting_documents", ("again.pdf", PDF, "application/pdf"))]
    return client.post(
        "/api/v1/requests/intake",
        data={
            "request_type_code": type_code,
            "entity": entity,
            "answers": json.dumps(answers),
            "raised_from": str(raised_from),
        },
        files=files,
    )


def _close(legal, request_id):
    reply = legal.post(
        f"/api/v1/triage/{request_id}/close", json={"reason": "TEST", "revision": 1}
    )
    assert reply.status_code == 200, reply.text


def _mine(client):
    reply = client.get("/api/v1/requests/mine")
    assert reply.status_code == 200, reply.text
    return {item["id"]: item for item in reply.json()}


@needs_database
def test_closed_request_can_be_raised_again_and_the_old_one_is_unchanged(raised):  # noqa: F811
    requester, legal = _client(REQUESTER), _client(LEGAL)
    answers = _answers("engage_consultant")
    old = _submit(requester, answers)
    old_id, old_reference = old["id"], old["reference"]
    raised.append(old_id)
    assert _mine(requester)[old_id]["can_raise_again"] is False

    _close(legal, old_id)
    assert _mine(requester)[old_id]["can_raise_again"] is True

    before = requester.get(f"/api/v1/requests/{old_id}").json()
    assert before["status"] == "Closed"

    reply = _raise(requester, answers, old_id)
    assert reply.status_code in (200, 201), reply.text
    new = reply.json()
    raised.append(new["id"])
    assert new["id"] != old_id
    assert new["reference"] != old_reference
    assert [item["filename"] for item in new["attachments"]] == ["again.pdf"]

    shown = legal.get(f"/api/v1/triage/{new['id']}").json()["request"]
    assert shown["raised_from_id"] == old_id
    assert shown["raised_from_reference"] == old_reference

    after = requester.get(f"/api/v1/requests/{old_id}").json()
    assert after["reference"] == before["reference"]
    assert after["status"] == before["status"]
    assert after["answers"] == before["answers"]
    assert after["attachments"] == before["attachments"]
    old_shown = legal.get(f"/api/v1/triage/{old_id}").json()["request"]
    assert old_shown["status"] == "closed_without_matter"
    assert [item["filename"] for item in old_shown["attachments"]] == ["old.pdf"]

    second = _raise(requester, answers, old_id)
    assert second.status_code in (200, 201), second.text
    raised.append(second.json()["id"])
    assert second.json()["id"] not in (old_id, new["id"])

    mine = _mine(requester)
    assert mine[old_id]["can_raise_again"] is True
    assert mine[new["id"]]["can_raise_again"] is False
    assert mine[second.json()["id"]]["can_raise_again"] is False


@needs_database
def test_what_cannot_be_raised_again_and_normal_validation_still_applies(raised):  # noqa: F811
    requester = _client(REQUESTER)
    other = _client(OTHER_REQUESTER)
    legal = _client(LEGAL)
    answers = _answers("engage_consultant")

    closed_id = _submit(requester, answers)["id"]
    raised.append(closed_id)
    _close(legal, closed_id)

    open_id = _submit(requester, answers)["id"]
    raised.append(open_id)

    others_id = _submit(other, answers)["id"]
    raised.append(others_id)
    _close(legal, others_id)

    refused = _raise(requester, answers, open_id)
    assert refused.status_code == 409, refused.text
    assert "closed" in refused.json()["message"].lower()

    assert _raise(other, answers, closed_id).status_code == 404
    assert _raise(requester, answers, others_id).status_code == 404
    assert _raise(legal, answers, closed_id).status_code == 404
    assert _raise(requester, answers, uuid.uuid4()).status_code == 404
    assert _raise(requester, answers, "not-a-uuid").status_code == 422

    wrong_type = _raise(requester, answers, closed_id, type_code="buy_goods_services")
    assert wrong_type.status_code == 422, wrong_type.text
    assert "request_type_code" in wrong_type.json()["field_errors"]

    wrong_entity = _raise(requester, answers, closed_id, entity="EAI")
    assert wrong_entity.status_code == 422, wrong_entity.text
    assert "entity" in wrong_entity.json()["field_errors"]

    before_ids = set(_mine(requester))
    no_files = _raise(requester, answers, closed_id, files=[])
    assert no_files.status_code == 422, no_files.text
    assert set(_mine(requester)) == before_ids

    past = {**answers, "legal_completion_date": (date.today() - timedelta(days=1)).isoformat()}
    assert _raise(requester, past, closed_id).status_code == 422
    assert set(_mine(requester)) == before_ids

    mine = _mine(requester)
    assert mine[closed_id]["can_raise_again"] is True
    assert mine[open_id]["can_raise_again"] is False
