"""Execution constraints that apply even when a preset has no cumulative quota."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Self

from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import ParentTaskBinding

from .bash_authorization import require_bash_authorization
from .execution_time import execution_budget
from personal_agent.plugins.core.session_data.deferred_journal import DeferredConversationJournal
from .deferred_results import DeferredBudgetLimits, DeferredReservation, DeferredTurnState, parent_task
from .errors import ConversationFailure
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from .models import ActionObservation, CommittedUsage, DecisionFeedback, DelegatedTurnSource, InteractionTrace, ToolCallProposal
from .resource_policy import DispatchDenied, ResultAllowance
from personal_agent.plugins.core.agent_loop.turn_policy import StopTurn

SERVICE_EXECUTION_BUDGET_LIMITATION_TEXT = (
    'This interaction has reached its execution budget; no substitute answer was generated. '
    'Increase the budget to continue from committed results.'
)

SERVICE_RUN_DEADLINE_LIMITATION_TEXT = (
    "This task's runtime limit has been reached. Committed artifacts are preserved; unfinished "
    'work does not count as complete delivery.'
)

SERVICE_MODEL_DEADLINE_EXCEEDED_TEXT = "This task's runtime limit has been reached; no new work can start. Committed results are preserved."

SERVICE_MODEL_BUDGET_EXHAUSTED_TEXT = (
    "Known model usage has reached this task's allowance; no new work can start. Committed "
    'results are preserved.'
)

SERVICE_UNSETTLED_EXECUTION_TEXT = 'This analysis task still has unsettled tool executions; restore their execution state first.'


def tighter(first: int | None, second: int | None) -> int | None:
    if first is None:
        return second
    return first if second is None else min(first, second)


def remaining(limit: int | None, consumed: int) -> int | None:
    return None if limit is None else max(0, limit - consumed)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionResources:
    parallelism: int
    config: DeferredWorkConfig
    journal: ReadonlySessionData
    deliveries: DeferredConversationJournal
    bash_authorization: BashExecutionAuthorization | None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    def for_child(self, parent: ParentTaskBinding, *, unscoped: bool) -> Self:
        limits = self.deliveries.budget_limits(parent)
        if limits is None:
            raise PermissionError("子会话缺少原任务的激活许可")
        return replace(self, bash_authorization=self.bash_authorization if unscoped else None)

    def _expired(self, trace: InteractionTrace) -> bool:
        return trace.run_deadline_at is not None and self.now() >= trace.run_deadline_at

    def _step_limit(self, trace: InteractionTrace) -> int | None:
        return trace.job_result.remaining_steps if trace.job_result is not None else None

    def _token_limit(self, trace: InteractionTrace) -> int | None:
        return trace.job_result.remaining_tokens if trace.job_result is not None else None

    def _require_bash_binding(self, trace: InteractionTrace) -> None:
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self.bash_authorization, self.journal)

    def pre_step(self, trace: InteractionTrace, usage: CommittedUsage, *, claiming: bool = False) -> StopTurn | None:
        self._require_bash_binding(trace)
        expired = self._expired(trace)
        if expired and not claiming:
            return StopTurn(SERVICE_RUN_DEADLINE_LIMITATION_TEXT)
        if (expired or remaining(self._step_limit(trace), usage.model_turns) == 0
                or remaining(self._token_limit(trace), usage.total_tokens) == 0):
            return StopTurn(SERVICE_EXECUTION_BUDGET_LIMITATION_TEXT)
        return None

    def output_limit(self, trace: InteractionTrace, usage: CommittedUsage) -> int | None:
        if not isinstance(trace.input_source, DelegatedTurnSource) and trace.job_result is None:
            return None
        self._require_bash_binding(trace)
        available = remaining(self._token_limit(trace), usage.total_tokens)
        return None if available is None else max(1, min(32_768, available))

    def before_send(self, trace: InteractionTrace, usage: CommittedUsage, *, main_step: bool) -> None:
        if usage.total_tokens < trace.usage.total_tokens:
            usage = usage.model_copy(update={"total_tokens": trace.usage.total_tokens})
        if main_step and remaining(self._step_limit(trace), usage.model_turns) == 0:
            raise ConversationFailure(SERVICE_EXECUTION_BUDGET_LIMITATION_TEXT,
                                      reason_code="model_step_budget_exhausted", failure_stage="application_budget")
        if self._expired(trace):
            raise ConversationFailure(SERVICE_MODEL_DEADLINE_EXCEEDED_TEXT,
                                      reason_code="run_deadline_exceeded", failure_stage="application_budget")
        if remaining(self._token_limit(trace), usage.total_tokens) == 0:
            raise ConversationFailure(SERVICE_MODEL_BUDGET_EXHAUSTED_TEXT,
                                      reason_code="model_token_budget_exhausted", failure_stage="application_budget")
        self._require_bash_binding(trace)
        if trace.bash_authorization_digest is not None and execution_budget(trace, self.journal).unsettled_action_ids:
            raise ConversationFailure(SERVICE_UNSETTLED_EXECUTION_TEXT,
                                      reason_code="dependency_unavailable", failure_stage="application_budget")

    def permits_dispatch(self, trace: InteractionTrace) -> bool:
        self._require_bash_binding(trace)
        return remaining(self._token_limit(trace), trace.usage.total_tokens) != 0 and not self._expired(trace)

    def before_dispatch(self, trace: InteractionTrace, usage: CommittedUsage, actions: Sequence[ToolCallProposal],
                        reconcile: Callable[[InteractionTrace], InteractionTrace]) -> DispatchDenied | None:
        if trace.bash_authorization_digest is not None:
            trace = reconcile(trace)
            self.before_send(trace, usage, main_step=False)
        if self.permits_dispatch(trace):
            return None
        message = SERVICE_EXECUTION_BUDGET_LIMITATION_TEXT
        return DispatchDenied(message, tuple(
            DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                             reason_code="budget_exhausted", message=message, disposition="fail_closed").before_dispatch()
            for action in actions
        ))

    def tools_available(self, trace: InteractionTrace, usage: CommittedUsage) -> bool:
        return True

    def allocate(self, trace: InteractionTrace, usage: CommittedUsage,
                 actions: Sequence[ToolCallProposal]) -> tuple[list[ToolCallProposal], list[DecisionFeedback]]:
        return list(actions), []

    def after_tool(self, usage: CommittedUsage, result: ActionObservation | DecisionFeedback) -> CommittedUsage:
        return usage.after_tool(activation=isinstance(result, ActionObservation) and result.activation is not None)

    def deferred_deadline(self, start: datetime) -> datetime:
        return start + timedelta(seconds=self.config.deadline_seconds)

    def may_resume(self, trace: InteractionTrace) -> bool:
        limits = self.deliveries.budget_limits(parent_task(trace))
        return (limits is None or self.now() < limits.deadline_at
                or not self.deliveries.active_work(parent_task(trace)))

    def deferred_limits(self, trace: InteractionTrace) -> DeferredBudgetLimits:
        deadline = trace.deferred_deadline_at or self.deferred_deadline(self.now())
        if trace.run_deadline_at is not None:
            deadline = min(deadline, trace.run_deadline_at)
        self._require_bash_binding(trace)
        return DeferredBudgetLimits(
            max_total_tokens=self._token_limit(trace),
            max_steps=self._step_limit(trace),
            max_total_activations=0 if isinstance(trace.input_source, DelegatedTurnSource) else None,
            max_activations=self.config.max_active_agents,
            max_jobs=self.config.max_active_jobs, deadline_at=deadline,
            job_result_delivery=self.config.job_result_delivery if self.config.max_result_wakeups else "quiet",
        )

    def admits_reservation(self, state: DeferredTurnState, limits: DeferredBudgetLimits,
                           candidate: DeferredReservation) -> bool:
        # Called under the journal write lock. Only read the supplied snapshot.
        kind = candidate.work.kind
        matching = [item for item in state.reservations if item.work.kind == kind]
        active = {item.child_ref or item.work.id for item in matching if state.holds_capacity(item)}
        active.add(candidate.child_ref or candidate.work.id)
        if (kind == "activation" and limits.max_total_activations is not None
                and len(matching) >= limits.max_total_activations):
            return False
        slots = limits.max_activations if kind == "activation" else limits.max_jobs
        return len(active) <= slots and self.now() < limits.deadline_at

    def result_allowance(self, origin: InteractionTrace) -> ResultAllowance | None:
        self._require_bash_binding(origin)
        parent = parent_task(origin)
        limits = self.deliveries.budget_limits(parent)
        if limits is None or limits.deadline_at <= self.now():
            return None
        history = self.journal.session_runs(principal=origin.principal, session_id=origin.session_id)
        wakeups = 0
        for turn in reversed(history):
            if turn.messages[-1].role == "user" and turn.usage.model_turns:
                break
            wakeups += turn.job_result is not None
        if wakeups >= self.config.max_result_wakeups:
            return None
        related = (turn for turn in history if turn.job_result is not None and turn.job_result.origin == parent)
        consumed = tuple(turn.usage for turn in (origin, *related))
        tokens = remaining(limits.max_total_tokens, sum(usage.total_tokens for usage in consumed))
        steps = remaining(limits.max_steps, sum(usage.model_turns for usage in consumed))
        if tokens == 0 or steps == 0:
            return None
        tools = remaining(limits.max_tool_calls, sum(usage.tool_calls for usage in consumed))
        return ResultAllowance(limits.deadline_at, tokens, steps, tools)
