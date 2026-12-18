"""Read committed session state through one projection and cursor boundary."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.observation.lifecycle_reader import (
    LifecycleReader,
    LifecycleSource,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursors,
    SessionObservation,
    SessionObservationPort,
    project_observed_turn,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskOutcomeReader,
    TaskOutcomes,
)
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import EventSelection
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData

from .cache import ProjectionCache
from .commit_views import FIELDS, REVISIONS, CommitViews, commit_views
from .registry import ProjectionCatalog, ProjectionRegistry
from .replay import ProjectionSource


def projection_registry(
    source: ProjectionSource, host: SessionHost, catalog: ProjectionCatalog, cache: ProjectionCache,
) -> Iterator[ProjectionRegistry]:
    registry = ProjectionRegistry(source, host.preflight_web, catalog, cache)
    try:
        yield registry
    finally:
        registry.close()


class SessionProjections:
    def __init__(
        self, journal: ReadonlySessionData, artifacts: ArtifactService, prompts: PromptCatalog,
        storage: SessionObservationPort, outcomes: TaskOutcomeReader, cursors: ObservationCursors,
        lifecycle: LifecycleSource, host: SessionHost, views: CommitViews,
    ) -> None:
        project = partial(
            project_observed_turn, read_artifact=artifacts.resource_item,
            read_todo=partial(todo_for_turn, journal=journal),
        )
        self._views = views
        self.observation = SessionObservation(storage, cursors=cursors, project=project, select=views.changes)
        self.outcomes = TaskOutcomes(outcomes, cursors, project)
        self._lifecycle = lifecycle
        self._prompts = prompts
        self._authorize = host.preflight_web

    @contextmanager
    def reader(
        self, principal: AuthenticatedPrincipal, consumers: tuple[SessionConsumer, ...], *, selection: EventSelection,
    ) -> Iterator[LifecycleReader]:
        authorize = partial(self._authorize, principal)
        authorize()
        reader = LifecycleReader(
            self._lifecycle, principal, consumers=consumers, prompts=self._prompts,
            authorize=authorize, selection=selection, select=self._views.lifecycle,
        )
        try:
            yield reader
        finally:
            reader.close()


PLUGIN = Plugin(
    host_services=(projection_registry, commit_views, SessionProjections),
    session_projections=(FIELDS, REVISIONS),
)
