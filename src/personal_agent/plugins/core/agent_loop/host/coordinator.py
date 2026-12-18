"""Own the deployment's input, wakeup and resumption paths for the agent loop."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.turn_interactions import TurnInteractions
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.orchestration.goal_host import InstalledGoal
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.agent.plugin import Agents
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.session_data.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.plugins.core.session_data.operations import (
    PlanModeStore,
    SessionInputs,
    SessionRecoverySource,
)
from personal_agent.plugins.core.session_store.store import SessionStore

from .drive import SessionDrive
from .inbox import LoopInbox
from .scheduler import LoopScheduler


@dataclass(frozen=True, slots=True)
class LoopStorage:
    """Deployment-scoped bindings shared by root and child driver factories."""

    journal: SessionData
    recovery: SessionRecoverySource
    inputs: SessionInputs
    plans: PlanModeStore
    deliveries: DeferredConversationJournal
    interactions: TurnInteractions
    invocations: ConversationModelInvocations


class AgentLoop:
    """Own the inbox and the only background driver for this deployment."""

    def __init__(
        self, sessions: SessionStore, storage: LoopStorage, agents: Agents, artifacts: ArtifactService,
        goal: InstalledGoal, host: SessionHost, *, goal_presets: frozenset[PluginName], test_mode: bool,
    ) -> None:
        self._scheduler: LoopScheduler | None = None
        self.inbox = LoopInbox(
            storage.journal.readonly, storage.inputs, storage.plans, agents, artifacts, goal.service, host,
            wake=self._wake, goal_presets=goal_presets, test_mode=test_mode,
        )
        self.drive = SessionDrive(
            sessions, agents, self.inbox, goal.service, host, storage.inputs, storage.plans,
            storage.recovery, storage.deliveries, storage.interactions,
        )

    @contextmanager
    def host(
        self, *, web_sessions: bool, pump_agents: Callable[[], int] | None, start_jobs: Callable[[], None] | None,
    ) -> Iterator[None]:
        if self._scheduler is not None:
            raise RuntimeError("会话调度器已装配")
        if not web_sessions and pump_agents is None and start_jobs is None:
            yield
            return
        scheduler = LoopScheduler(self.drive, pump_agents=pump_agents, start_jobs=start_jobs)
        self._scheduler = scheduler
        try:
            yield
        finally:
            scheduler.close()

    def startup(self) -> None:
        if self._scheduler is not None:
            self._scheduler.start()

    def _wake(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if self._scheduler is not None:
            self._scheduler.wake(principal, session_id)
