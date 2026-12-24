"""Allocate a durable identity without starting an agent or accepting input."""

from collections.abc import Callable
from dataclasses import dataclass

from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.plugins.core.session_data.identity import SessionIdentities

from .contracts import CreatedSession, CreateSession


@dataclass(frozen=True, slots=True)
class SessionLifecycle:
    _authorize: Callable[[AuthenticatedPrincipal], None]
    _identities: SessionIdentities

    def create(self, principal: AuthenticatedPrincipal, request: CreateSession) -> CreatedSession:
        self._authorize(principal)
        header = self._identities.create(principal, "web", request.client_request_id, preset=request.preset)
        return CreatedSession(
            session_id=header.session_id, preset=header.agent_preset.id, created_at=header.created_at
        )
