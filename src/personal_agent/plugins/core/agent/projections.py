"""Committed Web turn boundaries and per-revision lifecycle events."""

from pydantic import TypeAdapter

from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.core.session_data.commits import (
    Change,
    SessionCommit,
    TurnChange,
)
from personal_agent.plugins.session.session_projection.cache import StateSchema
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.session.session_projection.replay import (
    CommitWindow,
    ProjectionLog,
)
from personal_agent.plugins.session.session_projection.state import (
    ProjectionDefinition,
    ProjectionSnapshot,
)

TurnHeads = dict[TurnId, TurnChange]
LifecycleHeads = dict[tuple[TurnId, int], TurnChange]


def _turn(state: TurnHeads, item: Change) -> TurnHeads:
    if isinstance(item, TurnChange):
        state[item.turn_id] = item
    return state


def _lifecycle(state: LifecycleHeads, item: Change) -> LifecycleHeads:
    # Different revisions of one turn may each close a step.
    if isinstance(item, TurnChange) and item.affects_lifecycle:
        state[item.turn_id, item.revision] = item
    return state


TURN_HEADS = ProjectionDefinition("agent.turns", dict, _turn, StateSchema(1, TypeAdapter(TurnHeads)))
REVISIONS = ProjectionDefinition("agent.lifecycle", dict, _lifecycle)


class AgentTurns:
    def __init__(self, registry: ProjectionRegistry) -> None:
        self._registry = registry
        self.heads = registry.handle(TURN_HEADS)
        self._revisions = registry.handle(REVISIONS)

    def latest(self, snapshot: ProjectionSnapshot) -> tuple[TurnChange, ...]:
        return tuple(self.heads.state_of(snapshot).values())

    def history(self, log: ProjectionLog) -> tuple[TurnChange, ...]:
        return self.latest(self._registry.project(log, self.heads))

    def lifecycle(self, after: int, commits: tuple[SessionCommit, ...]) -> tuple[TurnChange, ...]:
        page = self._registry.project(CommitWindow(after, commits), self._revisions)
        return tuple(self._revisions.state_of(page).values())
