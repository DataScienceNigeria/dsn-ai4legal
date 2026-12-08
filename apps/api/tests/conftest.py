"""Test fixtures.

The isolation tests need a real PostgreSQL with the policies applied, because
the control being tested is the database policy rather than any application
code. They are skipped when no database is reachable.
"""

import pytest
from sqlalchemy import text

from app.db.session import app_engine


def _database_available() -> bool:
    try:
        with app_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


needs_database = pytest.mark.skipif(
    not _database_available(), reason="No database is reachable."
)


SEEDED_EAI_DRAFT = (
    "select d.id from document d join matter m on m.id = d.matter_id "
    "where d.entity = 'EAI' and d.document_type = 'draft' and not d.immutable "
    "and m.record_class <> 'test' and d.version = (select max(o.version) "
    "from document o where o.matter_id = d.matter_id) order by d.id limit 1"
)


def _columns(connection, table: str, skip: set[str]) -> list[str]:
    names = connection.execute(
        text(
            "select column_name from information_schema.columns "
            "where table_schema = 'public' and table_name = :t order by ordinal_position"
        ),
        {"t": table},
    ).scalars()
    return [n for n in names if n not in skip]


@pytest.fixture
def own_eai_draft():
    """A private copy of a seeded EAI draft and its matter, removed afterwards.

    Tests that pull, approve or invalidate work on this copy, so two of them
    running at once never touch the same seeded document.
    """
    import uuid

    from app.db.session import owner_engine

    with owner_engine.begin() as connection:
        source = connection.execute(text(SEEDED_EAI_DRAFT)).scalar()
        if source is None:
            pytest.skip("No EAI draft is seeded in this database.")
        matter_id, document_id = uuid.uuid4(), uuid.uuid4()
        matter_cols = _columns(connection, "matter", {"id", "number", "title", "record_class"})
        connection.execute(
            text(
                f"insert into matter (id, number, title, record_class, {', '.join(matter_cols)}) "
                f"select :id, :number, 'TEST drive fixture matter', 'test', "
                f"{', '.join(matter_cols)} from matter "
                "where id = (select matter_id from document where id = :source)"
            ),
            {"id": matter_id, "number": f"TEST-{matter_id.hex[:10]}", "source": source},
        )
        document_cols = _columns(
            connection,
            "document",
            {"id", "matter_id", "name", "record_class", "version", "supersedes_id",
             "revises_document_id", "contract_id"},
        )
        connection.execute(
            text(
                f"insert into document (id, matter_id, name, record_class, version, "
                f"{', '.join(document_cols)}) select :id, :matter, 'TEST drive fixture draft', "
                f"'test', 1, {', '.join(document_cols)} from document where id = :source"
            ),
            {"id": document_id, "matter": matter_id, "source": source},
        )
    try:
        yield document_id, matter_id
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("delete from matter where id = :m"), {"m": matter_id})
