"""Conversation quota decisions derived from committed run facts."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .analysis_tasks import TaskHistorySource, budget_traces
from .models import (
    AcceptedBashToolRequest, ActionProposal, CommittedUsage, DecisionFeedback, InteractionTrace, LoopBudgetPolicy,
    RunExecutionBudget, ToolCallProposal,
)
from .bash_authorization import require_bash_authorization


def conversation_usage(trace: InteractionTrace, history_source: TaskHistorySource) -> CommittedUsage:
    usages = tuple(item.usage for item in budget_traces(trace, history_source))
    complete = all(item.provider_usage_complete for item in usages)
    return CommittedUsage(
        provider_usage_complete=complete,
        model_calls=sum(item.model_calls for item in usages) if all(item.model_calls is not None for item in usages) else None,
        input_tokens=sum(item.input_tokens for item in usages) if all(item.input_tokens is not None for item in usages) else None,
        output_tokens=sum(item.output_tokens for item in usages) if all(item.output_tokens is not None for item in usages) else None,
        total_tokens=sum(item.total_tokens for item in usages),
        model_turns=sum(item.model_turns for item in usages),
        tool_calls=sum(item.tool_calls for item in usages),
        agent_calls=sum(item.agent_calls for item in usages),
    )

def execution_budget(
    trace: InteractionTrace, history_source: TaskHistorySource, *, bash_jobs: BashBackgroundJobPort | None = None,
) -> RunExecutionBudget:
    """Both execution consumers derive allowance from the same committed facts."""
    consumed = 0.0
    unsettled: list[str] = []
    records = ((source, record) for source in budget_traces(trace, history_source)
               for record in (*source.experiment_records, *(item for item in source.accepted_tool_requests
                               if isinstance(item, AcceptedBashToolRequest))))
    for source, record in records:
        if record.command is None:
            continue
        if record.execution is None and source.dispatch_cancelled(record.action_id, record.request_digest):
            continue
        if isinstance(record, AcceptedBashToolRequest) and record.command.background_parent is not None:
            job = bash_jobs.get(record.command.command_digest) if bash_jobs is not None else None
            if job is not None and job.admission == "rejected":
                continue
            receipt = job.receipt if job is not None else None
            consumed += (receipt.elapsed_seconds if receipt is not None and receipt.elapsed_seconds is not None
                         else record.command.reserved_seconds)
            continue
        fact = record.execution
        if fact is None or fact.status in {"dispatching", "unknown"}:
            consumed += record.command.reserved_seconds
            # Another worker owns reconciliation in its own session. Its full reservation
            # still counts until a definitive process outcome releases the unused time.
            if source.session_id == trace.session_id:
                unsettled.append(f"{source.turn_id}:{record.action_id}"
                                 if trace.bash_authorization_digest is not None else record.action_id)
        else:
            consumed += (
                fact.elapsed_seconds if fact.elapsed_seconds is not None
                else record.command.reserved_seconds
            )
    return RunExecutionBudget(
        consumed_seconds=consumed,
        remaining_seconds=max(0.0, (trace.max_execution_seconds or 0.0) - consumed),
        unsettled_action_ids=tuple(unsettled),
    )

def deadline_elapsed(deadline_at: datetime | None) -> bool:
    return deadline_at is not None and datetime.now(UTC) >= deadline_at


@dataclass(frozen=True, slots=True)
class ConversationBudget:
    limits: LoopBudgetPolicy
    journal: TaskHistorySource
    bash_authorization: BashExecutionAuthorization | None = None

    def remaining_model_tokens(self, trace: InteractionTrace, usage: CommittedUsage) -> int:
        token_limit = self.limits.max_total_tokens
        if trace.job_result is not None:
            token_limit = min(token_limit, trace.job_result.remaining_tokens)
        remaining = token_limit - usage.total_tokens
        if trace.bash_authorization_digest is not None:
            authorization = require_bash_authorization(trace, self.bash_authorization, self.journal)
            consumed = conversation_usage(trace, self.journal).total_tokens
            consumed += max(0, usage.total_tokens - trace.usage.total_tokens)
            remaining = min(remaining, authorization.max_total_tokens - consumed)
        return max(0, remaining)

    def _tool_limit(self, trace: InteractionTrace | None) -> int | None:
        limit = self.limits.max_tool_calls
        inherited = trace.job_result.remaining_tool_calls if trace is not None and trace.job_result else None
        return min(limit, inherited) if limit is not None and inherited is not None else limit if inherited is None else inherited

    def tool_calls_exhausted(self, usage: CommittedUsage, trace: InteractionTrace | None = None) -> bool:
        limit = self._tool_limit(trace)
        return limit is not None and usage.tool_calls >= limit

    def counted_tool_quota_exhausted(self, usage: CommittedUsage) -> bool:
        # Zero disables ordinary tools while leaving built-in goal and verification operations available.
        limit = self.limits.max_tool_calls
        return limit is not None and 0 < limit <= usage.tool_calls

    def new_decision_exhausted(self, trace: InteractionTrace, usage: CommittedUsage) -> bool:
        step_limit = self.limits.max_model_turns
        if trace.job_result is not None:
            step_limit = min(step_limit, trace.job_result.remaining_steps)
        return usage.model_turns >= step_limit or self.remaining_model_tokens(trace, usage) <= 0

    def model_send_rejection(
        self, trace: InteractionTrace, usage: CommittedUsage,
    ) -> Literal["run_deadline_exceeded", "model_token_budget_exhausted"] | None:
        if deadline_elapsed(trace.run_deadline_at):
            return "run_deadline_exceeded"
        if self.remaining_model_tokens(trace, usage) <= 0:
            return "model_token_budget_exhausted"
        return None

    def action_dispatch_exhausted(self, trace: InteractionTrace) -> bool:
        return (self.remaining_model_tokens(trace, trace.usage) <= 0
                or deadline_elapsed(trace.run_deadline_at))

    @staticmethod
    def execution_available(trace: InteractionTrace, execution: RunExecutionBudget) -> bool:
        return (trace.run_deadline_at is not None
                and not deadline_elapsed(trace.run_deadline_at)
                and execution.remaining_seconds > 0 and not execution.unsettled_action_ids)

    @staticmethod
    def action_limit_feedback(action: ActionProposal, *, prompts: PromptCatalog) -> DecisionFeedback:
        if isinstance(action, ToolCallProposal):
            message = prompts.get("conversation.context.tool_call_limit_rejected").template
            repair = prompts.get("conversation.context.tool_call_limit_repair").template
        else:
            message = "The committed agent call budget is exhausted."
            repair = "Stop or request additional budget."
        return DecisionFeedback(
            action_id=action.action_id,
            reason_code="budget_exhausted",
            message=message,
            immutable_fields=("action_id",),
            required_repair=repair,
            disposition="fail_closed",
        )

    def allocate_actions(
        self, actions: Iterable[ActionProposal], usage: CommittedUsage, *, prompts: PromptCatalog = DEFAULT_PROMPTS,
        trace: InteractionTrace | None = None,
    ) -> tuple[list[ActionProposal], list[DecisionFeedback]]:
        tool_limit = self._tool_limit(trace)
        remaining: dict[Literal["tool", "agent"], int | None] = {
            "tool": None if tool_limit is None else max(0, tool_limit - usage.tool_calls),
            "agent": max(0, self.limits.max_agent_calls - usage.agent_calls),
        }
        runnable, denied = [], []
        for action in actions:
            kind: Literal["tool", "agent"] = "tool" if isinstance(action, ToolCallProposal) else "agent"
            available = remaining[kind]
            if available == 0:
                denied.append(self.action_limit_feedback(action, prompts=prompts))
                continue
            if available is not None:
                remaining[kind] = available - 1
            runnable.append(action)
        return runnable, denied
