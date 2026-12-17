"""Read-only usage and execution facts shared by the journal and execution adapters."""

from datetime import UTC, datetime

from .analysis_tasks import TaskHistorySource, budget_traces
from .models import CommittedUsage, InteractionTrace, RunExecutionBudget
from .records.base import DeferredCharge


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
    trace: InteractionTrace, history_source: TaskHistorySource, *, deferred: DeferredCharge | None = None,
) -> RunExecutionBudget:
    """Both execution consumers derive allowance from the same committed facts."""
    consumed = 0.0
    unsettled: list[str] = []
    for source in budget_traces(trace, history_source):
        for item in source.accepted_tool_requests:
            charge = item.charge(source.dispatch_cancelled, deferred)
            if charge is None:
                continue
            consumed += charge.seconds
            # Reservations count across sessions. Only the owning session reconciles.
            if charge.pending and source.session_id == trace.session_id:
                unsettled.append(f"{source.turn_id}:{item.action_id}"
                                 if trace.bash_authorization_digest is not None else item.action_id)
    return RunExecutionBudget(
        consumed_seconds=consumed,
        remaining_seconds=max(0.0, (trace.max_execution_seconds or 0.0) - consumed),
        unsettled_action_ids=tuple(unsettled),
    )

def deadline_elapsed(deadline_at: datetime | None) -> bool:
    return deadline_at is not None and datetime.now(UTC) >= deadline_at


def execution_available(trace: InteractionTrace, execution: RunExecutionBudget) -> bool:
    return (trace.run_deadline_at is not None
            and not deadline_elapsed(trace.run_deadline_at)
            and execution.remaining_seconds > 0 and not execution.unsettled_action_ids)
