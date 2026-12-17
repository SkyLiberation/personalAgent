"""Read committed session state through one projection and cursor boundary."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.observation.lifecycle_reader import LifecycleReader, LifecycleSource
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursors, SessionObservation, SessionObservationPort, project_observed_turn,
)
from personal_agent.application.conversation.observation.task_outcome import TaskOutcomeReader, TaskOutcomes
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import EventSelection

from .session_host import SessionHost


class SessionProjections:
    def __init__(
        self, journal: InMemoryInteractionJournal, artifacts: ArtifactService, prompts: PromptCatalog,
        storage: SessionObservationPort, outcomes: TaskOutcomeReader, cursors: ObservationCursors,
        lifecycle: LifecycleSource, host: SessionHost,
    ) -> None:
        project = partial(
            project_observed_turn, read_artifact=artifacts.resource_item,
            read_todo=partial(todo_for_turn, journal=journal),
        )
        self.observation = SessionObservation(storage, cursors=cursors, project=project)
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
            authorize=authorize, selection=selection,
        )
        try:
            yield reader
        finally:
            reader.close()
