"""Expose the committed sandbox choice independently of the active execution policy."""

from pydantic import TypeAdapter

from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.plugins.core.session_data.commits import (
    Change,
    SessionSandboxModeChanged,
)
from personal_agent.plugins.session.session_projection.cache import StateSchema
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.session.session_projection.state import (
    ProjectionDefinition,
    ProjectionSnapshot,
)


def _sandbox(state: SandboxSelection | None, item: Change) -> SandboxSelection | None:
    return item.selection if isinstance(item, SessionSandboxModeChanged) else state


SANDBOX: ProjectionDefinition[SandboxSelection | None] = ProjectionDefinition(
    "session-store.sandbox", lambda: None, _sandbox, StateSchema(1, TypeAdapter(SandboxSelection | None)),
)


class SessionSettings:
    def __init__(self, registry: ProjectionRegistry) -> None:
        self.sandbox = registry.handle(SANDBOX)

    def selection(self, snapshot: ProjectionSnapshot) -> SandboxSelection | None:
        return self.sandbox.state_of(snapshot)
