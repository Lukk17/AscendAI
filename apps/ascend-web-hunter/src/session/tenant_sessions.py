"""Which tenant may use the stored sessions.

Stored sessions are keyed by site and profile, not by tenant, so until tenant isolation exists only
the tenant ``default`` reads or writes them. Work done for another tenant runs inside
``stored_sessions_for``, where the cookie manager finds no stored session and saves none.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from src.tenant import DEFAULT_TENANT

_sessions_off: ContextVar[bool] = ContextVar("stored_sessions_off", default=False)


def stored_sessions_serve(tenant_id: str) -> bool:
    """Whether the stored sessions serve *tenant_id*."""
    return tenant_id == DEFAULT_TENANT


@contextmanager
def stored_sessions_for(tenant_id: str) -> Iterator[None]:
    """Run the block with stored sessions on for the tenant ``default`` and off for every other tenant."""
    token = _sessions_off.set(not stored_sessions_serve(tenant_id))
    try:
        yield
    finally:
        _sessions_off.reset(token)


def stored_sessions_allowed() -> bool:
    """Whether the current context may read and write stored sessions."""
    return not _sessions_off.get()
