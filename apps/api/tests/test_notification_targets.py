"""Notifications open the exact record, settle when the work is done, and keep secrets.

Three rules from the Legal team's report. A notification names its record and
the link is built from that name, so it opens the assessment or the request
rather than a general list. Work that needs doing stays outstanding until the
action behind it happens, for every recipient at once. And a record the person
can no longer open is shown only as that, with no title, body or reference.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import AppSession, apply_security_context
from app.services import notifications
from tests.conftest import needs_database

PASSWORD = "Lop-Demo-2026"


def test_the_link_is_built_from_the_record_for_a_dpia_and_a_triage_request():
    assessment = uuid.uuid4()
    request = uuid.uuid4()

    dpia = notifications.Target("assessment", assessment)
    triage = notifications.Target("request", request, section="privacy")

    assert dpia.href == f"/workspace/assessments/{assessment}"
    assert triage.href == f"/workspace/triage/{request}#privacy"
    assert notifications.Target("matter", request, tab="approvals", section="approval-1").href == (
        f"/workspace/matters/{request}?tab=approvals#approval-1"
    )
    assert {"dpia_submitted", "privacy_flag"} <= notifications.ACTION_KINDS
    assert "matter_assigned" not in notifications.ACTION_KINDS


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _user(session, email: str) -> tuple[str, str]:
    row = session.execute(
        text(
            "SELECT u.id::text, ue.entity_code FROM app_user u "
            "JOIN user_entity ue ON ue.user_id = u.id WHERE u.work_email = :email LIMIT 1"
        ),
        {"email": email},
    ).first()
    if row is None:
        pytest.skip("The demo accounts are not seeded in this database.")
    return row[0], row[1]


def _insert(session, recipient: str, entity: str, kind: str, target_type: str, target_id):
    note = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO notification (id, recipient_id, entity, kind, title, body, reference, "
            "href, target_type, target_id, action_required) VALUES (:id, :recipient, :entity, "
            ":kind, 'Secret title', 'Secret body', 'SECRET-REF', '/x', :type, :target, :action)"
        ),
        {
            "id": note,
            "recipient": recipient,
            "entity": entity,
            "kind": kind,
            "type": target_type,
            "target": target_id,
            "action": kind in notifications.ACTION_KINDS,
        },
    )
    return note


@needs_database
def test_outstanding_work_settles_for_every_recipient_when_the_action_happens():
    setup = _bypass()
    try:
        lead, entity = _user(setup, "adaeze.okafor@dsn.example")
        admin, _ = _user(setup, "emeka.obi@dsn.example")
        target = uuid.uuid4()
        mine = _insert(setup, lead, entity, "privacy_flag", "request", target)
        theirs = _insert(setup, admin, entity, "privacy_flag", "request", target)
        other = _insert(setup, lead, entity, "privacy_flag", "request", uuid.uuid4())
        setup.commit()
    finally:
        setup.close()

    actor = AppSession()
    try:
        apply_security_context(actor, user_id=lead, entities=[entity], roles=["head_of_legal"])
        settled = notifications.resolve(actor, kinds=["privacy_flag"], target_id=target)
        actor.commit()
    finally:
        actor.close()

    check = _bypass()
    try:
        rows = dict(
            check.execute(
                text("SELECT id, resolved_at IS NOT NULL FROM notification WHERE id = ANY(:ids)"),
                {"ids": [mine, theirs, other]},
            ).all()
        )
        assert settled == 2
        assert rows[mine] and rows[theirs]
        assert not rows[other]
    finally:
        check.execute(
            text("DELETE FROM notification WHERE id = ANY(:ids)"), {"ids": [mine, theirs, other]}
        )
        check.commit()
        check.close()


@needs_database
def test_a_record_the_person_cannot_open_is_shown_without_its_details():
    from app.main import app

    setup = _bypass()
    try:
        requester, entity = _user(setup, "tunde.bakare@dsn.example")
        hidden = setup.execute(
            text("SELECT id FROM request WHERE entity = :entity LIMIT 1"), {"entity": entity}
        ).scalar()
        if hidden is None:
            pytest.skip("No request is seeded in this entity.")
        note = _insert(setup, requester, entity, "privacy_flag", "request", hidden)
        setup.commit()
    finally:
        setup.close()

    try:
        client = TestClient(app)
        token = client.post(
            "/api/v1/auth/token", json={"email": "tunde.bakare@dsn.example", "password": PASSWORD}
        )
        headers = {"Authorization": f"Bearer {token.json()['access_token']}", "X-Entity": entity}
        page = client.get("/api/v1/workspace/notifications", headers=headers).json()
        shown = next(n for n in page["notifications"] if n["id"] == str(note))
        assert shown["available"] is False
        assert shown["title"] == "A record is no longer available to you"
        assert shown["body"] is None and shown["reference"] is None and shown["href"] is None
        assert "Secret" not in str(page)
    finally:
        cleanup = _bypass()
        cleanup.execute(text("DELETE FROM notification WHERE id = :id"), {"id": note})
        cleanup.commit()
        cleanup.close()
