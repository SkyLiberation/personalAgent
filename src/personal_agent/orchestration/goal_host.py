"""Drive armed Web sessions after the submitting or resumed Turn releases its writer."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from threading import Condition

from personal_agent.application.conversation.agent_events import PromptExtension
from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.goal_rounds import GoalRounds
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.session_goal import GoalScope, SessionGoalService
from personal_agent.application.conversation.session_goal_tools import SESSION_GOAL_TOOLS, SessionGoalTools
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.prompt_registry import PromptCatalog

from .conversation_tools import PluginContribution

logger = logging.getLogger(__name__)


class GoalRoundHost:
    def __init__(
        self, goals: SessionGoalService, advance: Callable[[AuthenticatedPrincipal, SessionId], bool]
    ):
        self._goals = goals
        self._advance = advance
        self._changed = Condition()
        self._jobs: dict[GoalScope, Future[None]] = {}
        self._wakeups: set[GoalScope] = set()
        self._workers = ThreadPoolExecutor(thread_name_prefix="goal-round")
        self._closed = False

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify_all()
        self._workers.shutdown(wait=True)

    def wake(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        scope = (principal, session_id)
        with self._changed:
            if self._closed or scope not in self._goals.armed_sessions():
                return
            self._wakeups.add(scope)
            if scope not in self._jobs:
                self._jobs[scope] = self._workers.submit(self._drive, scope)

    def _drive(self, scope: GoalScope) -> None:
        try:
            while True:
                with self._changed:
                    if self._closed or scope not in self._goals.armed_sessions():
                        return
                    self._wakeups.discard(scope)
                try:
                    started = self._advance(*scope)
                except ConversationWriterBusy:
                    with self._changed:
                        self._changed.wait(timeout=0.25)
                    continue
                with self._changed:
                    if not started and scope not in self._wakeups:
                        return
        except Exception:
            logger.exception("Goal round failed for session %s", scope[1])
        finally:
            with self._changed:
                self._jobs.pop(scope)
                if scope in self._wakeups:
                    self._wakeups.discard(scope)
                    self.wake(*scope)
                self._changed.notify_all()


@dataclass(frozen=True, slots=True)
class InstalledGoal:
    service: SessionGoalService | None

    def allows_parent(self, trace: InteractionTrace, name: str) -> bool | None:
        """Only decide Goal operations, including a denial when the feature is disabled."""
        if name not in SESSION_GOAL_TOOLS:
            return None
        return self.service is not None and trace.source_platform == "web"

    def bind_host(
        self, resources: ExitStack, advance: Callable[[AuthenticatedPrincipal, SessionId], bool]
    ) -> GoalRoundHost | None:
        if self.service is None:
            return None
        host = GoalRoundHost(self.service, advance)
        resources.callback(host.close)
        return host


def goal_tools(goal: InstalledGoal, journal: SqliteInteractionJournal, prompts: PromptCatalog) -> PluginContribution:
    if goal.service is None:
        return PluginContribution()
    goals = SessionGoalTools(goal.service, journal, prompts)
    capabilities = tuple(("conversation_control", op) for op in goals.capabilities)
    return PluginContribution(
        local=((goals.handler, capabilities),), hooks=(PromptExtension(goals.system_guidance),),
        parent=ParentServices(rounds=GoalRounds(goal.service, prompts)),
    )


def goal_commands(goal: InstalledGoal) -> PluginContribution:
    return PluginContribution(parent=ParentServices(goal_commands=goal.service))
