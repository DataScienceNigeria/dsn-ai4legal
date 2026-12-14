"""What the request knew, available to code that was never handed the request.

``audit.record`` is called from a hundred and twelve places, most of them
services that have no business taking a ``Request`` parameter just so a column
can be filled. Eleven of those call sites passed an IP address and the rest
did not, so the trail could say what was done and by whom but only rarely from
where, which is the question asked first when an account is suspected.

A context variable set once per request answers it everywhere without a single
service learning about HTTP. It is per task, so concurrent requests do not see
each other's, and it is reset when the request ends.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class RequestContext:
    """Deliberately mutable.

    FastAPI runs a synchronous dependency in a worker thread, and a context
    variable set inside that thread does not propagate back to the request that
    started it. The middleware's value is copied in, so reads work and writes
    are lost, which is why the session identifier the token dependency learns
    has to be written into this object rather than into a replacement for it.
    """

    ip_address: str | None = None
    session_id: str | None = None
    user_agent: str | None = None
    entities: list[str] | None = None
    roles: list[str] | None = None


_OUTSIDE_A_REQUEST = RequestContext()
_current: ContextVar[RequestContext] = ContextVar("request_context", default=_OUTSIDE_A_REQUEST)


def set_context(context: RequestContext):
    return _current.set(context)


def reset_context(token) -> None:
    _current.reset(token)


def current() -> RequestContext:
    return _current.get()


def attach_session(session_id: str | None) -> None:
    """Add the session to the context once the token has been read.

    The middleware runs before anything has decoded a token, so the session
    identifier arrives here rather than there. It is written into the object
    the middleware put in the variable, not into a new one, because this runs
    in a worker thread and a rebound variable would not survive the return.
    """
    if session_id:
        _current.get().session_id = session_id


def attach_entities(entities: list[str]) -> None:
    """Record which entities the caller belongs to, for the object store.

    Outside a request there is no caller, and the shared default must not
    start refusing background work because one direct call wrote into it.
    """
    held = _current.get()
    if held is not _OUTSIDE_A_REQUEST:
        held.entities = list(entities)


HASH_ROLES = frozenset({"head_of_legal", "auditor"})


def attach_roles(roles: list[str]) -> None:
    held = _current.get()
    if held is not _OUTSIDE_A_REQUEST:
        held.roles = list(roles)


def sees_hashes() -> bool:
    """Whether the caller is shown raw hashes. Work outside a signed-in request keeps them."""
    roles = _current.get().roles
    return roles is None or bool(HASH_ROLES & set(roles))
