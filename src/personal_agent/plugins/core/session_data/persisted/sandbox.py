"""Persist explicit sandbox selections as ordinary session events."""

from typing import TYPE_CHECKING

from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.plugins.core.session_data.commits import (
    SessionSandboxModeChanged,
    scope_key,
)

if TYPE_CHECKING:
    from .persistence import PersistedSessions


class SessionSandboxStore:
    def __init__(self, store: "PersistedSessions") -> None:
        self._store = store

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SandboxSelection | None:
        return self._store.readonly.logs.view(scope_key(principal, session_id)).sandbox

    def save(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        selection: SandboxSelection,
        *,
        expected_revision: int,
    ) -> bool:
        if selection.revision != expected_revision + 1 or expected_revision < 0:
            raise ValueError("会话沙箱模式修订号必须逐次递增。")
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=True, scope=scope) as tx:
            tx.require_session(principal, session_id)
            current = tx.view.sandbox
            if expected_revision != (current.revision if current else 0):
                return False
            tx.session(scope).append(SessionSandboxModeChanged(selection=selection))
        return True
