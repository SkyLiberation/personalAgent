"""Drive armed Web sessions after the submitting or resumed Turn releases its writer."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import logging
from threading import Condition

from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.application.conversation.session_goal import GoalScope, SessionGoalService
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

logger = logging.getLogger(__name__)


class GoalRoundHost:
    def __init__(self, goals: SessionGoalService, advance: Callable[[AuthenticatedPrincipal, SessionId], bool]):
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
