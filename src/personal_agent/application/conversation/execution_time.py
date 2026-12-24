"""Deadlines and execution seconds derived from committed tool receipts."""

from datetime import UTC, datetime

from .analysis_tasks import TaskHistorySource, analysis_traces
from .models import InteractionTrace, RunExecutionBudget
from .records.base import DeferredCharge


def execution_budget(
    trace: InteractionTrace, history_source: TaskHistorySource, *, deferred: DeferredCharge | None = None,
) -> RunExecutionBudget:
    """Both execution consumers derive allowance from the same committed facts."""
    consumed = 0.0
    unsettled: list[str] = []
    for source in analysis_traces(trace, history_source):
        for item in source.accepted_tool_requests:
            charge = item.charge(source.dispatch_cancelled, deferred)
            if charge is None:
                continue
            consumed += charge.seconds
            if charge.pending:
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
