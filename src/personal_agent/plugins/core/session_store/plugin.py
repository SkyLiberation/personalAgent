"""Publish the live session store and invalidate active session handles on host shutdown."""

from collections.abc import Iterator

from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.journal import SessionData

from .projections import SANDBOX, SessionSettings
from .store import SessionHooks, SessionStore


def session_store(data: SessionData, hooks: list[SessionHooks]) -> Iterator[SessionStore]:
    store = SessionStore(data, tuple(hooks))
    try:
        yield store
    finally:
        store.close()


PLUGIN = Plugin(host_services=(session_store, SessionSettings), session_projections=(SANDBOX,))
