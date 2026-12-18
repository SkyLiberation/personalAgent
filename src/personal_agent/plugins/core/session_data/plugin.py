"""Bind the durable session journal and its model originals once per deployment."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Protocol

from dishka import AnyOf

from personal_agent.application.conversation.observation.lifecycle_reader import (
    LifecycleSource,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursors,
    SessionObservationPort,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskOutcomeReader,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.session_goal import SessionGoalStore
from personal_agent.application.conversation.team_messaging import TeamInbox
from personal_agent.application.conversation.turn_interactions import TurnInteractions
from personal_agent.application.workspace.sandbox import SandboxSelectionStore
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.llm.llm.session_model import SessionModelPort
from personal_agent.plugins.session.session_projection.cache import ProjectionCache
from personal_agent.plugins.session.session_projection.replay import ProjectionSource

from .commits import CommitCodec
from .deferred_journal import DeferredConversationJournal
from .journal import ReadonlySessionData, SessionData, SessionPersistence
from .model_invocations import (
    ConversationModelInvocations,
    ModelInvocationOriginals,
)
from .operations import (
    PlanModeStore,
    SessionInputs,
    SessionRecoverySource,
    StepReservations,
)
from .records import RecordSchemas, RecordSink, SessionRecords


class Journal(SessionPersistence, SessionRecoverySource, Protocol):
    pass


class Inputs(SessionInputs, TeamInbox, Protocol):
    pass


class Steps(SessionModelPort, StepReservations, Protocol):
    pass


class Observations(SessionObservationPort, LifecycleSource, ProjectionSource, Protocol):
    cursors: ObservationCursors


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionBackend:
    """One deployment supplies mutually consistent ports, all in the same commit domain."""

    journal: Journal
    inputs: Inputs
    plans: PlanModeStore
    steps: Steps
    observations: Observations
    projection_cache: ProjectionCache
    records: RecordSink
    tasks: TaskOutcomeReader
    sandbox: SandboxSelectionStore
    goals: Callable[[], SessionGoalStore]
    originals: ModelInvocationOriginals


# Only deployment services can assemble a backend or append a private record.
SESSION_INTERNALS = (SessionBackend, ProjectionCache, RecordSchemas, CommitCodec, SessionRecords)


def persistence(backend: SessionBackend) -> AnyOf[SessionPersistence, SessionRecoverySource]:
    return backend.journal


def session_data(store: SessionPersistence) -> AnyOf[SessionData, ConversationRevisionStore]:
    return SessionData(store)


def session_inputs(backend: SessionBackend) -> AnyOf[SessionInputs, TeamInbox]:
    return backend.inputs


def plans(backend: SessionBackend) -> PlanModeStore:
    return backend.plans


def model_steps(backend: SessionBackend) -> AnyOf[SessionModelPort, StepReservations]:
    return backend.steps


def model_originals(backend: SessionBackend) -> ModelInvocationOriginals:
    return backend.originals


def session_readers(backend: SessionBackend) -> AnyOf[SessionObservationPort, LifecycleSource, ProjectionSource]:
    return backend.observations


def projection_cache(backend: SessionBackend) -> ProjectionCache:
    return backend.projection_cache


def observation_cursors(backend: SessionBackend) -> ObservationCursors:
    return backend.observations.cursors


def task_reader(backend: SessionBackend) -> TaskOutcomeReader:
    return backend.tasks


def readonly_data(store: SessionPersistence) -> ReadonlySessionData:
    return store.readonly


def sandbox_store(backend: SessionBackend) -> SandboxSelectionStore:
    return backend.sandbox


def goal_store(backend: SessionBackend) -> Callable[[], SessionGoalStore]:
    return backend.goals


def session_records(backend: SessionBackend, host: SessionHost) -> Iterator[SessionRecords]:
    records = SessionRecords(backend.records, host.authorize_web)
    try:
        yield records
    finally:
        records.close()


SESSION_DATA_SERVICES = (
    CommitCodec, session_records, persistence, session_data, DeferredConversationJournal, TurnInteractions,
    session_inputs, plans, model_steps, readonly_data, sandbox_store, goal_store, model_originals,
    session_readers, projection_cache, observation_cursors, task_reader, ConversationModelInvocations,
)


PLUGIN = Plugin(host_services=SESSION_DATA_SERVICES)
