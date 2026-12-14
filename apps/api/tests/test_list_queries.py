from datetime import UTC, datetime

import pytest
from sqlalchemy import event, func, select

from app.api.v1.contracts import search_contracts
from app.api.v1.matters import list_matters
from app.api.v1.requests import _statuses_for
from app.core.security import Principal
from app.db.models.contract import Contract
from app.db.models.intake import Request as RequestRecord
from app.db.models.matter import Matter
from app.db.session import AppSession, app_engine, apply_security_context
from tests.conftest import needs_database


def _queries(call) -> int:
    count = 0

    def tick(*_):
        nonlocal count
        count += 1

    event.listen(app_engine, "before_cursor_execute", tick)
    try:
        call()
    finally:
        event.remove(app_engine, "before_cursor_execute", tick)
    return count


@needs_database
@pytest.mark.parametrize("model", [Matter, Contract, RequestRecord])
def test_list_query_count_does_not_grow_with_rows(model):
    """On a cold session, a page of 200 costs at most the few optional lookups
    more than a page of one."""
    session = AppSession()
    apply_security_context(session, user_id=None, entities=[], roles=[], bypass=True)
    try:
        entity = session.execute(
            select(model.entity).group_by(model.entity).order_by(func.count().desc())
        ).scalar()
        if entity is None or session.execute(
            select(func.count()).where(model.entity == entity)
        ).scalar() < 5:
            pytest.skip("Needs at least five rows in one entity.")
        principal = Principal(
            user_id="00000000-0000-0000-0000-000000000000",
            subject="t",
            name="TEST user",
            email="t@example.test",
            roles=["head_of_legal"],
            entities=[entity],
            authenticated_at=datetime.now(UTC),
        )

        def page(limit: int):
            if model is Matter:
                return list_matters(
                    session, principal, entity, mine=False, status=None, tier=None,
                    stage=None, record_class=None, limit=limit,
                )
            if model is RequestRecord:
                records = list(
                    session.execute(
                        select(RequestRecord)
                        .where(RequestRecord.entity == entity)
                        .order_by(RequestRecord.created_at.desc())
                        .limit(limit)
                    ).scalars()
                )
                return _statuses_for(session, records)
            return search_contracts(
                session, principal, entity, q=None, agreement_type=None,
                counterparty_id=None, matter_id=None, value_min=None, value_max=None,
                effective_from=None, effective_to=None, obligation_status=None,
                record_class=None, limit=limit,
            )

        def cold(limit: int):
            session.expunge_all()
            return _queries(lambda: page(limit))

        rows = len(page(200))
        one, many = cold(1), cold(200)
        assert many <= one + 3 < one + rows
    finally:
        session.rollback()
        session.close()
