"""Execution constraints that apply even when a preset has no cumulative quota."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Self

from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.prompt_registry import PromptCatalog

from .bash_authorization import require_bash_authorization
from .budget import conversation_usage, execution_budget
from .deferred_results import DeferredBudgetLimits, DeferredReservation, DeferredTurnState, DeferredUsage, parent_task
from .errors import ConversationFailure
from .journal import InMemoryInteractionJournal
from .models import ActionObservation, CommittedUsage, DecisionFeedback, InteractionTrace, ToolCallProposal
from .resource_policy import DispatchDenied, ResultAllowance
from .turn_policy import StopTurn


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
    journal: InMemoryInteractionJournal
    prompts: PromptCatalog
    bash_authorization: BashExecutionAuthorization | None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    child: DeferredUsage | None = None

    def for_child(self, allowance: DeferredUsage, *, unscoped: bool) -> Self:
        return replace(self, child=allowance, bash_authorization=self.bash_authorization if unscoped else None)

    def _expired(self, trace: InteractionTrace) -> bool:
        return trace.run_deadline_at is not None and self.now() >= trace.run_deadline_at

    def _step_limit(self, trace: InteractionTrace) -> int | None:
        if trace.job_result is not None:
            return trace.job_result.remaining_steps
        return self.child.steps if self.child is not None else None

    def _token_limit(self, trace: InteractionTrace) -> int | None:
        if trace.job_result is not None:
            return trace.job_result.remaining_tokens
        return self.child.tokens if self.child is not None else None

    def _remaining_tokens(self, trace: InteractionTrace, usage: CommittedUsage) -> int | None:
        available = remaining(self._token_limit(trace), usage.total_tokens)
        if trace.bash_authorization_digest is not None:
            authorization = require_bash_authorization(trace, self.bash_authorization, self.journal)
            consumed = conversation_usage(trace, self.journal).total_tokens
            consumed += max(0, usage.total_tokens - trace.usage.total_tokens)
            available = tighter(available, remaining(authorization.max_total_tokens, consumed))
        return available

    def pre_step(self, trace: InteractionTrace, usage: CommittedUsage, *, claiming: bool = False) -> StopTurn | None:
        expired = self._expired(trace)
        if expired and not claiming:
            return StopTurn(self.prompts.render("conversation.service.run_deadline_limitation"))
        steps = self._step_limit(trace)
        if expired or (steps is not None and usage.model_turns >= steps) or self._remaining_tokens(trace, usage) == 0:
            return StopTurn(self.prompts.render("conversation.service.execution_budget_limitation"))
        return None

    def _shared(self, trace: InteractionTrace) -> DeferredBudgetLimits | None:
        if trace.deferred_deadline_at is None or trace.job_result is not None:
            return None
        return self.journal.budget_limits(parent_task(trace))

    def output_limit(self, trace: InteractionTrace, usage: CommittedUsage) -> int:
        limit = 32_768
        if self.child is not None or trace.job_result is not None:
            available = self._remaining_tokens(trace, usage)
            return limit if available is None else max(1, min(limit, available))
        limits = self._shared(trace)
        if limits is not None and limits.max_total_tokens is not None:
            charge = self.journal.budget_charge(parent_task(trace))
            return max(1, min(limit, limits.max_total_tokens - usage.total_tokens - charge.tokens))
        return limit

    def before_send(self, trace: InteractionTrace, usage: CommittedUsage, *, main_step: bool) -> None:
        if usage.total_tokens < trace.usage.total_tokens:
            usage = usage.model_copy(update={"total_tokens": trace.usage.total_tokens})
        if (limits := self._shared(trace)) is not None:
            charge = self.journal.budget_charge(parent_task(trace))
            if ((limits.max_total_tokens is not None and usage.total_tokens + charge.tokens >= limits.max_total_tokens)
                    or (main_step and limits.max_steps is not None and usage.model_turns + charge.steps >= limits.max_steps)
                    or self.now() >= limits.deadline_at):
                raise ConversationFailure("当前任务已达到共享执行额度。", reason_code="deferred_root_budget_exhausted",
                                          failure_stage="application_budget")
        if self._expired(trace):
            raise ConversationFailure(self.prompts.render("conversation.service.model_deadline_exceeded"),
                                      reason_code="run_deadline_exceeded", failure_stage="application_budget")
        if self._remaining_tokens(trace, usage) == 0:
            raise ConversationFailure(self.prompts.render("conversation.service.model_budget_exhausted"),
                                      reason_code="model_token_budget_exhausted", failure_stage="application_budget")
        if trace.bash_profile_digest is None:
            return
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self.bash_authorization, self.journal)
            if execution_budget(trace, self.journal).unsettled_action_ids:
                raise ConversationFailure(self.prompts.render('conversation.service.unsettled_execution'),
                    reason_code="dependency_unavailable", failure_stage="application_budget")

    def permits_dispatch(self, trace: InteractionTrace) -> bool:
        return self._remaining_tokens(trace, trace.usage) != 0 and not self._expired(trace)

    def before_dispatch(self, trace: InteractionTrace, usage: CommittedUsage, actions: Sequence[ToolCallProposal],
                        reconcile: Callable[[InteractionTrace], InteractionTrace]) -> DispatchDenied | None:
        if trace.bash_authorization_digest is not None:
            trace = reconcile(trace)
            self.before_send(trace, usage, main_step=False)
        if self.permits_dispatch(trace):
            return None
        message = self.prompts.render("conversation.service.execution_budget_limitation")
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
        limits = self._shared(trace)
        return (limits is None or self.now() < limits.deadline_at
                or not self.journal.active_work(parent_task(trace)))

    def shared_limits(self, trace: InteractionTrace) -> DeferredBudgetLimits:
        deadline = trace.deferred_deadline_at or self.deferred_deadline(self.now())
        if trace.run_deadline_at is not None:
            deadline = min(deadline, trace.run_deadline_at)
        # The first reservation freezes the session allowance. The journal subtracts siblings atomically.
        available = self._remaining_tokens(trace, trace.usage)
        return DeferredBudgetLimits(
            max_total_tokens=None if available is None else trace.usage.total_tokens + available,
            max_steps=self._step_limit(trace), max_total_activations=0 if self.child is not None else None,
            max_activations=self.config.max_active_agents,
            max_jobs=self.config.max_active_jobs, deadline_at=deadline,
            job_result_delivery=self.config.job_result_delivery if self.config.max_result_wakeups else "quiet",
        )

    def child_allowance(self) -> DeferredUsage:
        return DeferredUsage(tokens=self.config.child_tokens, steps=self.config.child_steps)

    def admits_reservation(self, usage: CommittedUsage, state: DeferredTurnState, limits: DeferredBudgetLimits,
                           candidate: DeferredReservation) -> bool:
        # Called under the journal write lock. Only read the supplied snapshot.
        kind = candidate.work.kind
        matching = [item for item in state.reservations if item.work.kind == kind]
        active = {item.child_ref or item.work.id for item in matching if item.actual is None}
        active.add(candidate.child_ref or candidate.work.id)
        if (kind == "activation" and limits.max_total_activations is not None
                and len(matching) >= limits.max_total_activations):
            return False
        slots = limits.max_activations if kind == "activation" else limits.max_jobs
        if len(active) > slots or self.now() >= limits.deadline_at:
            return False
        charge = state.budget_charge()
        tokens = usage.total_tokens + charge.tokens + candidate.allowance.tokens + limits.parent_tokens
        steps = usage.model_turns + charge.steps + candidate.allowance.steps + limits.parent_steps
        return ((limits.max_total_tokens is None or tokens <= limits.max_total_tokens)
                and (limits.max_steps is None or steps <= limits.max_steps))

    def child_charge(self, reserved: DeferredUsage, actual: DeferredUsage | None) -> DeferredUsage:
        return actual if actual is not None else reserved

    def result_allowance(self, origin: InteractionTrace) -> ResultAllowance | None:
        parent = parent_task(origin)
        limits = self.journal.budget_limits(parent)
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
        charge = self.journal.budget_charge(parent)
        tokens = remaining(limits.max_total_tokens, charge.tokens + sum(usage.total_tokens for usage in consumed))
        tokens = tighter(tokens, self._remaining_tokens(origin, origin.usage))
        steps = remaining(limits.max_steps, charge.steps + sum(usage.model_turns for usage in consumed))
        if tokens == 0 or steps == 0:
            return None
        tools = remaining(limits.max_tool_calls, sum(usage.tool_calls for usage in consumed))
        return ResultAllowance(limits.deadline_at, tokens, steps, tools)
