"""Read committed, principal-scoped session views without opening a writer."""

from collections.abc import Callable
from dataclasses import dataclass

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.models import ConversationSessionSummary
from personal_agent.application.conversation.observation.session_observation import (
    ObservedTurn,
    SessionObservation,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskOutcomePage,
    TaskOutcomes,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData


@dataclass(frozen=True, slots=True)
class SessionQueries:
    _preflight: Callable[[AuthenticatedPrincipal], None]
    _journal: ReadonlySessionData
    _observation: SessionObservation
    _outcomes: TaskOutcomes

    def list_sessions(self, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        self._preflight(principal)
        return self._journal.list_sessions(principal=principal)

    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[ObservedTurn, ...]:
        self._preflight(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        return self._observation.history(principal, session_id)

    def read_task_outcome(
        self, task: ParentTaskBinding, *, at: str | None, after: str | None, limit: int
    ) -> TaskOutcomePage:
        self._preflight(task.principal)
        return self._outcomes.read(task, at=at, after=after, limit=limit)
