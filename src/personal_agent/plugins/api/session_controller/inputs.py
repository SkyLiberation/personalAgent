"""Narrow view of the existing loop inbox. No second queue or receipt store."""

from typing import Protocol

from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.plugins.core.session_data.identity import RequestId


class SessionInputController(Protocol):
    def submit(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput
    ) -> SessionInputReceipt: ...

    def list_inputs(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int
    ) -> tuple[SessionInputReceipt, ...]: ...

    def receipt(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: RequestId
    ) -> SessionInputReceipt: ...

    def withdraw(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: RequestId
    ) -> SessionInputReceipt: ...
