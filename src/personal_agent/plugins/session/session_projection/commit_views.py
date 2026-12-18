"""Domain projections shared by Web deltas and committed event readers."""

from dataclasses import dataclass, replace

from pydantic import TypeAdapter

from personal_agent.application.conversation.observation.session_observation import (
    ObservationDelta,
)
from personal_agent.application.conversation.plan_mode import (
    PlanChange,
    PlanModeSelection,
)
from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.core.session_data.commits import (
    Change,
    GoalChange,
    InputChange,
    SessionCommit,
    SessionSandboxModeChanged,
    TurnChange,
)

from .cache import StateSchema
from .registry import ProjectionRegistry
from .state import ProjectionDefinition, ProjectionHandle

TurnHeads = dict[TurnId, TurnChange]
InputHeads = dict[str, InputChange]
LifecycleHeads = dict[tuple[TurnId, int], TurnChange]


def _turn(state: TurnHeads, item: Change) -> TurnHeads:
    if isinstance(item, TurnChange):
        state[item.turn_id] = item
    return state


def _input(state: InputHeads, item: Change) -> InputHeads:
    if isinstance(item, InputChange):
        state[item.client_request_id] = item
    return state


def _lifecycle(state: LifecycleHeads, item: Change) -> LifecycleHeads:
    # Different revisions of one turn may each close a step.
    if isinstance(item, TurnChange) and item.affects_lifecycle:
        state[item.turn_id, item.revision] = item
    return state


@dataclass(frozen=True, slots=True)
class SessionFields:
    goal: GoalChange | None = None
    plan: PlanModeSelection | None = None
    sandbox: SandboxSelection | None = None

    def apply(self, item: Change) -> "SessionFields":
        if isinstance(item, GoalChange):
            return replace(self, goal=item)
        if isinstance(item, PlanChange) and item.selection is not None:
            return replace(self, plan=item.selection)
        if isinstance(item, SessionSandboxModeChanged):
            return replace(self, sandbox=item.selection)
        return self


TURN_HEADS = ProjectionDefinition("agent.turns", dict, _turn, StateSchema(1, TypeAdapter(TurnHeads)))
INPUT_HEADS = ProjectionDefinition("agent-loop.inputs", dict, _input, StateSchema(1, TypeAdapter(InputHeads)))
FIELDS = ProjectionDefinition("session-projection.fields", SessionFields, SessionFields.apply)
REVISIONS = ProjectionDefinition("session-projection.lifecycle", dict, _lifecycle)


@dataclass(frozen=True, slots=True)
class CommitViews:
    registry: ProjectionRegistry
    turns: ProjectionHandle[TurnHeads]
    inputs: ProjectionHandle[InputHeads]
    fields: ProjectionHandle[SessionFields]
    revisions: ProjectionHandle[LifecycleHeads]

    def changes(self, after: int, commits: tuple[SessionCommit, ...]) -> ObservationDelta:
        page = self.registry.window(after, commits, self.turns, self.inputs, self.fields)
        fields = self.fields.state_of(page)
        return ObservationDelta(
            tuple(self.turns.state_of(page).values()), tuple(self.inputs.state_of(page).values()),
            fields.goal, fields.plan, fields.sandbox,
        )

    def lifecycle(self, after: int, commits: tuple[SessionCommit, ...]) -> tuple[TurnChange, ...]:
        page = self.registry.window(after, commits, self.revisions)
        return tuple(self.revisions.state_of(page).values())


def commit_views(registry: ProjectionRegistry) -> CommitViews:
    return CommitViews(
        registry, registry.handle(TURN_HEADS), registry.handle(INPUT_HEADS),
        registry.handle(FIELDS), registry.handle(REVISIONS),
    )
