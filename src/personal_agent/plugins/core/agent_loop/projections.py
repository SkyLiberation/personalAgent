"""Read committed user input, plan selection and goal progress without claiming work."""

from dataclasses import dataclass

from pydantic import TypeAdapter

from personal_agent.application.conversation.plan_mode import (
    PlanChange,
    PlanModeSelection,
)
from personal_agent.plugins.core.session_data.commits import (
    Change,
    GoalChange,
    InputChange,
)
from personal_agent.plugins.session.session_projection.cache import StateSchema
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.session.session_projection.state import (
    Handles,
    ProjectionDefinition,
    ProjectionSnapshot,
)

InputHeads = dict[str, InputChange]


def _input(state: InputHeads, item: Change) -> InputHeads:
    if isinstance(item, InputChange):
        state[item.client_request_id] = item
    return state


def _plan(state: PlanModeSelection | None, item: Change) -> PlanModeSelection | None:
    if isinstance(item, PlanChange) and item.selection is not None:
        return item.selection
    return state


def _goal(state: GoalChange | None, item: Change) -> GoalChange | None:
    return item if isinstance(item, GoalChange) else state


INPUT_HEADS = ProjectionDefinition("agent-loop.inputs", dict, _input, StateSchema(1, TypeAdapter(InputHeads)))
PLAN: ProjectionDefinition[PlanModeSelection | None] = ProjectionDefinition(
    "agent-loop.plan", lambda: None, _plan, StateSchema(1, TypeAdapter(PlanModeSelection | None)),
)
GOAL: ProjectionDefinition[GoalChange | None] = ProjectionDefinition(
    "agent-loop.goal", lambda: None, _goal, StateSchema(1, TypeAdapter(GoalChange | None)),
)


@dataclass(frozen=True, slots=True)
class LoopState:
    inputs: tuple[InputChange, ...]
    plan: PlanModeSelection | None
    goal: GoalChange | None


class LoopProjections:
    def __init__(self, registry: ProjectionRegistry) -> None:
        self._inputs = registry.handle(INPUT_HEADS)
        self._plan = registry.handle(PLAN)
        self._goal = registry.handle(GOAL)

    @property
    def handles(self) -> Handles:
        return self._inputs, self._plan, self._goal

    def state(self, snapshot: ProjectionSnapshot) -> LoopState:
        return LoopState(tuple(self._inputs.state_of(snapshot).values()),
                         self._plan.state_of(snapshot), self._goal.state_of(snapshot))
