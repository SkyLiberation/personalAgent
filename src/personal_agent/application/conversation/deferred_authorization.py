"""Decide whether deferred work may still run from committed turn facts and entry policy."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from personal_agent.application.bash_execution.models import BashJobOperation
from personal_agent.kernel.contracts.background import DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope

from .deferred_results import parent_task
from .models import InteractionTrace


class DeferredTurnJournal(Protocol):
    """Committed turn facts the authorization reads without writing."""

    def get(self, turn_id: str) -> InteractionTrace | None: ...

    def open_parent_trace(self, parent: ParentTaskBinding) -> InteractionTrace | None: ...

    def job_execution_allowed(self, parent: ParentTaskBinding) -> bool: ...


class DeferredWorkAuthorization:
    """Own when a parent turn counts as closed and who may operate its background jobs."""

    def __init__(self, journal: DeferredTurnJournal, *,
                 entry_allowed: Callable[[AuthenticatedPrincipal, str], bool]) -> None:
        self._journal = journal
        self._entry_allowed = entry_allowed

    def authorized_parent(self, binding: ParentTaskBinding) -> InteractionTrace | None:
        trace = self._journal.open_parent_trace(binding)
        if trace is None or not self._entry_allowed(binding.principal, trace.source_platform):
            return None
        return trace

    def parent_closed(self, binding: ParentTaskBinding) -> bool:
        return self.authorized_parent(binding) is None

    def bash_parent_closed(self, binding: ParentTaskBinding) -> bool:
        trace = self._journal.get(binding.turn_id)
        return (trace is None or not self._journal.job_execution_allowed(binding)
                or not self._entry_allowed(binding.principal, trace.source_platform))

    def authorize_job(self, scope: ExecutionScope, parent: ParentTaskBinding, work: DeferredWorkRef,
                      operation: BashJobOperation) -> bool:
        trace = self._journal.get(scope.turn_id)
        if (trace is None or trace.principal != scope.principal or trace.session_id != scope.session_id
                or (parent.principal, parent.session_id) != (scope.principal, scope.session_id)
                or not self._entry_allowed(scope.principal, trace.source_platform)):
            return False
        if trace.job_result is not None:
            return operation != "kill" and parent == trace.job_result.origin and work in trace.job_result.works
        if trace.goal_job_origin == parent:
            return operation != "kill" and not self.bash_parent_closed(parent)
        if operation == "kill" and trace.execution_restrictions:
            return False
        return parent == parent_task(trace) or (
            trace.source_platform == "web" and trace.goal_round is None and trace.messages[-1].role == "user")
