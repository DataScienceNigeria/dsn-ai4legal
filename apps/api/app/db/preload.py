"""Load the rows a page will look up by id, in one query per table.

A list endpoint that decorates each row with ``db.get`` would otherwise ask the
database once per row. Loading them first puts them in the session's identity
map, so each ``db.get`` is answered from memory. The session holds those rows
only weakly, which is why the caller keeps the returned list until it is done.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key


def preload(db: Session, model, ids) -> list:
    return list(by_id(db, model, ids).values())


def by_id(db: Session, model, ids) -> dict:
    """The rows with these ids, keyed by id. Rows the session already holds are
    reused, so a page of one costs nothing when its rows are loaded."""
    found: dict = {}
    missing = set()
    for value in {value for value in ids if value is not None}:
        held = db.identity_map.get(identity_key(model, value))
        if held is not None:
            found[value] = held
        else:
            missing.add(value)
    if missing:
        for row in db.execute(select(model).where(model.id.in_(missing))).scalars():
            found[row.id] = row
    return found
