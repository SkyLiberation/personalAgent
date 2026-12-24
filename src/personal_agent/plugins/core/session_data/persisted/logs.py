"""Append-only session persistence boundary."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Protocol

from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session_data.commits import Scope

from .events import Frame, SessionView


class SessionLogs(Protocol):
    def view(self, scope: Scope) -> SessionView: ...
    def scan(self) -> Iterator[SessionView]: ...
    def owner(self, turn_id: TurnId) -> Scope | None: ...
    def guard(self, keys: tuple[str, ...]) -> AbstractContextManager[None]: ...
    def publish(self, view: SessionView, frame: Frame, live: dict[TurnId, InteractionTrace]) -> None: ...
    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AbstractContextManager[None]: ...
    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...
