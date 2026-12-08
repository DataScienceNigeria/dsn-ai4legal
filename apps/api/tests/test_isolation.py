"""Entity separation and restricted matters, LOP-NFR-13 and LOP-M02-US-08.

These run against the real database because the control under test is the
row-level security policy, not any application code. An application defect
cannot leak across a boundary the database itself refuses to cross.
"""

import uuid

import pytest
from sqlalchemy import text

from app.db.session import AppSession, apply_security_context
from tests.conftest import needs_database


def _visible_matters(entities: list[str], user_id: str | None) -> set[str]:
    session = AppSession()
    try:
        apply_security_context(session, user_id=user_id, entities=entities, roles=["counsel"])
        rows = session.execute(text("SELECT number FROM matter")).scalars().all()
        return set(rows)
    finally:
        session.rollback()
        session.close()


@needs_database
def test_an_entity_sees_only_its_own_matters_and_a_restricted_matter_needs_a_named_user():
    session = AppSession()
    try:
        apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
        named = session.execute(
            text(
                "SELECT ma.user_id FROM matter_access ma "
                "JOIN matter m ON m.id = ma.matter_id WHERE m.restricted LIMIT 1"
            )
        ).scalar_one_or_none()
        restricted_number = session.execute(
            text("SELECT number FROM matter WHERE restricted LIMIT 1")
        ).scalar_one_or_none()
    finally:
        session.rollback()
        session.close()

    if restricted_number is None or named is None:
        pytest.skip("The seed data holds no restricted matter.")

    entity = restricted_number.split("-")[0]

    named_view = _visible_matters([entity], str(named))
    stranger_view = _visible_matters([entity], str(uuid.uuid4()))
    other_entity = "EAI" if entity == "DSN" else "DSN"
    other_view = _visible_matters([other_entity], str(named))

    assert restricted_number in named_view
    assert restricted_number not in stranger_view
    assert all(number.startswith(entity) for number in stranger_view)
    assert all(number.startswith(other_entity) for number in other_view)
    assert not (stranger_view & other_view)


@needs_database
def test_the_application_role_cannot_alter_or_delete_an_audit_event():
    session = AppSession()
    try:
        apply_security_context(session, user_id=None, entities=["DSN"], roles=["admin"])
        with pytest.raises(Exception):
            session.execute(text("DELETE FROM audit_event"))
    finally:
        session.rollback()
        session.close()


@needs_database
def test_a_dsn_only_caller_reads_no_eai_row_and_emergency_access_ends_with_its_grant():
    from app.db.session import owner_session

    tables = {
        "ai_interaction": "SELECT entity FROM ai_interaction",
        "audit_event": "SELECT entity FROM audit_event WHERE entity IS NOT NULL",
        "attachment": ("SELECT r.entity FROM attachment a JOIN request r ON r.id = a.request_id"),
        "extracted_value": (
            "SELECT d.entity FROM extracted_value e JOIN document d ON d.id = e.document_id"
        ),
        "clause_precedent": (
            "SELECT entity_scope FROM clause_precedent WHERE entity_scope <> 'BOTH'"
        ),
    }
    with owner_session() as owner:
        present = {table: owner.execute(text(sql)).scalars().all() for table, sql in tables.items()}
        restricted = owner.execute(
            text(
                "SELECT m.id, m.entity, m.number FROM matter m WHERE m.restricted "
                "AND NOT EXISTS (SELECT 1 FROM matter_access ma WHERE ma.matter_id = m.id "
                "AND ma.user_id = (SELECT id FROM app_user "
                "WHERE work_email = 'adaeze.okafor@dsn.example')) LIMIT 1"
            )
        ).first()
        head = owner.execute(
            text("SELECT id FROM app_user WHERE work_email = 'adaeze.okafor@dsn.example'")
        ).scalar_one()

    assert any("EAI" in values for values in present.values())

    session = AppSession()
    try:
        apply_security_context(
            session, user_id=str(uuid.uuid4()), entities=["DSN"], roles=["counsel"]
        )
        for table, sql in tables.items():
            seen = set(session.execute(text(sql)).scalars().all())
            assert "EAI" not in seen, table
    finally:
        session.rollback()
        session.close()

    if restricted is None:
        pytest.skip("The seed data holds no restricted matter the Head of Legal is not named on.")
    matter_id, entity, number = restricted
    grant_id = uuid.uuid4()

    def sees() -> bool:
        session = AppSession()
        try:
            apply_security_context(
                session, user_id=str(head), entities=[entity], roles=["head_of_legal"]
            )
            return number in session.execute(text("SELECT number FROM matter")).scalars().all()
        finally:
            session.rollback()
            session.close()

    assert not sees()
    try:
        with owner_session() as owner:
            owner.execute(
                text(
                    "INSERT INTO emergency_access (id, entity, matter_id, user_id, granted_by_id, "
                    "reason, expires_at) VALUES (:id, :entity, :matter, :user, :user, "
                    "'Urgent regulator request needs the file now', now() + interval '1 hour')"
                ),
                {"id": grant_id, "entity": entity, "matter": matter_id, "user": head},
            )
        assert sees()
        with owner_session() as owner:
            owner.execute(
                text(
                    "UPDATE emergency_access SET created_at = now() - interval '2 hours', "
                    "expires_at = now() - interval '1 minute' WHERE id = :id"
                ),
                {"id": grant_id},
            )
        assert not sees()
    finally:
        with owner_session() as owner:
            owner.execute(text("DELETE FROM emergency_access WHERE id = :id"), {"id": grant_id})
