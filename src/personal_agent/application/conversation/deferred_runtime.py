"""Turn integration for deferred results, independent from their producing execution systems."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope

from .deferred_controls import AWAIT_RESULTS, AwaitResults
from .deferred_results import DeferredBudgetLimits, DeferredWait, parent_task
from .models import ActionObservation, InteractionTrace, LoopBudgetPolicy


@dataclass(frozen=True, slots=True)
class DeferredStep:
    parent: ParentTaskBinding
    notices: tuple[CompletionNotice, ...]
    inputs: tuple[ActionObservation, ...]


class DeferredConversation:
    def __init__(self, journal, config: DeferredWorkConfig, budget: LoopBudgetPolicy) -> None:
        self.journal = journal
        self.config = config
        self.budget = budget

    def parent_for(self, scope: ExecutionScope) -> ParentTaskBinding:
        trace = self.journal.get(scope.turn_id)
        if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
            raise PermissionError("Deferred work requires its original parent task")
        return parent_task(trace)

    def read_only(self, parent: ParentTaskBinding) -> bool:
        trace = self.journal.get(parent.turn_id)
        if trace is None or (trace.principal, trace.session_id) != (parent.principal, parent.session_id):
            raise PermissionError("Deferred work requires its original parent turn")
        return bool(trace.execution_restrictions)

    def step(self, trace: InteractionTrace) -> DeferredStep:
        parent = parent_task(trace)
        notices = self.journal.pending_deliveries(parent)
        inputs = tuple(ActionObservation(kind="context_evidence", action_id=f"delivery:{notice.delivery_id}",
            capability_id=f"deferred_{notice.work.kind}", status=(notice.status if notice.status in
                {"succeeded", "cancelled", "unknown"} else "failed"), deferred_notice=notice,
            evidence_eligible=notice.status == "succeeded") for notice in notices)
        return DeferredStep(parent, notices, inputs)

    def limits(self, parent: ParentTaskBinding) -> DeferredBudgetLimits:
        trace = self.journal.get(parent.turn_id)
        deadline = trace.deferred_deadline_at or datetime.now(UTC) + timedelta(seconds=self.config.deadline_seconds)
        if trace.run_deadline_at is not None:
            deadline = min(deadline, trace.run_deadline_at)
        return DeferredBudgetLimits(max_total_tokens=self.budget.max_total_tokens,
            max_steps=self.budget.max_model_turns, max_activations=self.config.max_active_agents,
            max_total_activations=self.budget.max_agent_calls,
            max_jobs=self.config.max_active_jobs, deadline_at=deadline)

    def reserve(self, parent: ParentTaskBinding, work: DeferredWorkRef, *, tokens: int = 0, steps: int = 0,
                child_ref: str | None = None, output_paths: tuple[str, ...] = ()) -> bool:
        return self.journal.reserve_work(parent, work=work, limits=self.limits(parent), tokens=tokens, steps=steps,
                                         child_ref=child_ref, output_paths=output_paths)

    def wait_from(self, inputs) -> DeferredWait | None:
        for item in inputs:
            if (isinstance(item, ActionObservation) and item.capability_id == AWAIT_RESULTS
                    and item.status == "succeeded"):
                arguments = AwaitResults.model_validate(item.payload["data"])
                return DeferredWait(refs=arguments.refs, progress=arguments.progress)
        return None
