"""Combine plugin-owned state for the public Web frame and task read contracts."""

from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursors,
    ObservationRefs,
    SessionObservation,
    SessionObservationPort,
    project_observed_turn,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskOutcomeReader,
    TaskOutcomes,
)
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.plugins.core.agent.projections import AgentTurns
from personal_agent.plugins.core.agent_loop.projections import LoopProjections
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_store.projections import SessionSettings
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.session.session_projection.replay import (
    CommitWindow,
    ProjectionLog,
)


class WebSessionViews:
    def __init__(
        self,
        journal: ReadonlySessionData,
        artifacts: ArtifactService,
        storage: SessionObservationPort,
        outcomes: TaskOutcomeReader,
        cursors: ObservationCursors,
        registry: ProjectionRegistry,
        turns: AgentTurns,
        loop: LoopProjections,
        settings: SessionSettings,
    ) -> None:
        def select(source: ProjectionLog | CommitWindow) -> ObservationRefs:
            snapshot = registry.project(source, turns.heads, *loop.handles, settings.sandbox)
            state = loop.state(snapshot)
            return ObservationRefs(
                turns.latest(snapshot), state.inputs, state.goal, state.plan, settings.selection(snapshot)
            )

        project = partial(
            project_observed_turn,
            read_artifact=artifacts.resource_item,
            read_todo=partial(todo_for_turn, journal=journal),
        )
        self.observation = SessionObservation(
            storage,
            cursors=cursors,
            project=project,
            select=select,
            history=turns.history,
        )
        self.outcomes = TaskOutcomes(outcomes, cursors, project)
