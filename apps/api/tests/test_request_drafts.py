"""A request draft belongs to its owner, one entity and one request type."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from app.api.v1.request_drafts import _draft_body, delete_draft, get_draft, save_draft
from app.core.errors import NotFound, ValidationFailed
from app.core.security import Principal
from app.db.models.intake import RequestType
from app.db.session import AppSession, apply_security_context
from app.schemas.request_drafts import DraftPut
from tests.conftest import needs_database


class _StreamedRequest:
    headers: dict = {}

    def __init__(self, body: bytes):
        self.body = body

    async def stream(self):
        for start in range(0, len(self.body), 65536):
            yield self.body[start : start + 65536]


def _principal(user_id, roles: list[str], entities: list[str]) -> Principal:
    return Principal(
        user_id=str(user_id),
        subject="t",
        name="Test",
        email="t@example.test",
        roles=roles,
        entities=entities,
        authenticated_at=datetime.now(UTC),
    )


def _bypass() -> AppSession:
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    return session


def _user_id(session, email: str):
    row = session.execute(
        text("SELECT id FROM app_user WHERE work_email = :e"), {"e": email}
    ).first()
    if row is None:
        pytest.skip("The demo accounts are not seeded in this database.")
    return row[0]


def _type_code(session) -> str:
    code = session.execute(
        select(RequestType.code).where(
            RequestType.code == "engage_consultant", RequestType.active.is_(True)
        )
    ).scalars().first()
    if code is None:
        code = session.execute(
            select(RequestType.code).where(RequestType.active.is_(True)).limit(1)
        ).scalars().first()
    if code is None:
        pytest.skip("No active request type is seeded in this database.")
    return code


@needs_database
def test_draft_round_trip_is_owner_only_and_file_answers_are_stripped():
    session = _bypass()
    try:
        code = _type_code(session)
        owner = _principal(_user_id(session, "tunde.bakare@dsn.example"), ["requester"], ["DSN"])
        other = _principal(_user_id(session, "chidi.nwosu@dsn.example"), ["counsel"], ["DSN"])

        assert delete_draft(code, session, owner, "DSN").status_code == 204
        with pytest.raises(NotFound):
            get_draft(code, session, owner, "DSN")

        saved = save_draft(
            DraftPut(
                answers={
                    "department": "TEST draft department",
                    "data_types": ["contact"],
                    "supporting_documents": "never stored",
                },
                section="about",
            ),
            code,
            session,
            owner,
            "DSN",
        )
        assert saved.updated_at is not None

        found = get_draft(code, session, owner, "DSN")
        assert found.answers["department"] == "TEST draft department"
        assert found.answers["data_types"] == ["contact"]
        assert "supporting_documents" not in found.answers
        assert found.section == "about"

        with pytest.raises(NotFound):
            get_draft(code, session, other, "DSN")

        assert delete_draft(code, session, owner, "DSN").status_code == 204
        assert delete_draft(code, session, owner, "DSN").status_code == 204
        with pytest.raises(NotFound):
            get_draft(code, session, owner, "DSN")
    finally:
        session.rollback()
        session.close()


@needs_database
def test_draft_answers_are_validated_and_unknown_types_are_not_found():
    session = _bypass()
    try:
        code = _type_code(session)
        owner = _principal(_user_id(session, "tunde.bakare@dsn.example"), ["requester"], ["DSN"])

        with pytest.raises(NotFound):
            get_draft("no_such_type_xyz", session, owner, "DSN")

        with pytest.raises(ValidationFailed) as unknown:
            save_draft(DraftPut(answers={"nope_field": "x"}), code, session, owner, "DSN")
        assert "nope_field" in unknown.value.field_errors["answers"]

        with pytest.raises(ValidationFailed) as wrong_shape:
            save_draft(
                DraftPut(answers={"department": {"nested": "x"}}), code, session, owner, "DSN"
            )
        assert "department" in wrong_shape.value.field_errors["answers"]

        big = DraftPut(answers={"department": "x" * (300 * 1024)}).model_dump_json().encode()
        with pytest.raises(ValidationFailed) as oversized:
            asyncio.run(_draft_body(_StreamedRequest(big)))
        assert "256 KB" in oversized.value.field_errors["answers"]

        with pytest.raises(ValidationFailed) as bad_section:
            save_draft(DraftPut(answers={}, section="nope"), code, session, owner, "DSN")
        assert "section" in bad_section.value.field_errors
    finally:
        session.rollback()
        session.close()
