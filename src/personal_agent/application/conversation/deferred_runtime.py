"""Turn integration for deferred results, independent from their producing execution systems."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope

from personal_agent.kernel.prompt_registry import PromptCatalog

from .deferred_controls import AwaitResults, pending_results_feedback
from .model_invocations import ConversationModelInvocations
from .budget import ConversationBudget
from .deferred_results import AWAIT_RESULTS, can_finish_with_jobs
from .deferred_results import DeferredBudgetLimits, DeferredWait, parent_task, result_owner
from .models import ActionObservation, CommittedUsage, DecisionFeedback, InteractionInput, InteractionTrace


@dataclass(frozen=True, slots=True)
class DeferredStep:
    parent: ParentTaskBinding
    notices: tuple[CompletionNotice, ...]
    inputs: tuple[ActionObservation, ...]


class DeferredConversation:
    def __init__(self, journal, config: DeferredWorkConfig, budget: ConversationBudget) -> None:
        self.journal = journal
        self.config = config
        self.budget = budget

    def parent_for(self, scope: ExecutionScope) -> ParentTaskBinding:
        trace = self.journal.get(scope.turn_id)
        if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
            raise PermissionError("Deferred work requires its original parent task")
        return parent_task(trace)

    def parent_trace(self, parent: ParentTaskBinding) -> InteractionTrace:
        trace = self.journal.get(parent.turn_id)
        if trace is None or (trace.principal, trace.session_id) != (parent.principal, parent.session_id):
            raise PermissionError("Deferred work requires its original parent turn")
        return trace

    def read_only(self, parent: ParentTaskBinding) -> bool:
        return bool(self.parent_trace(parent).execution_restrictions)

    def step(self, trace: InteractionTrace) -> DeferredStep:
        parent = result_owner(trace)
        notices = self.journal.pending_deliveries(parent, consumer=trace.turn_id)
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
        parent_limits = self.budget.limits
        # Freeze the available session allowance at the first reservation. The Journal
        # subsequently subtracts all sibling reservations and the parent's own usage.
        token_limit = min(parent_limits.max_total_tokens, trace.usage.total_tokens +
                          self.budget.remaining_model_tokens(trace, trace.usage))
        return DeferredBudgetLimits(max_total_tokens=token_limit,
            max_steps=parent_limits.max_model_turns, max_activations=self.config.max_active_agents,
            max_total_activations=parent_limits.max_agent_calls,
            max_jobs=self.config.max_active_jobs, deadline_at=deadline, max_tool_calls=parent_limits.max_tool_calls,
            job_result_delivery=self.config.job_result_delivery if self.config.max_result_wakeups else "quiet")

    def reserve(self, parent: ParentTaskBinding, work: DeferredWorkRef, *, tokens: int = 0, steps: int = 0,
                child_ref: str | None = None, output_paths: tuple[str, ...] = ()) -> bool:
        return self.journal.reserve_work(parent, work=work, limits=self.limits(parent), tokens=tokens, steps=steps,
                                         child_ref=child_ref, output_paths=output_paths)

    def delivery_feedback(self, trace: InteractionTrace, usage: CommittedUsage,
                          invocations: ConversationModelInvocations, prompts: PromptCatalog) -> DecisionFeedback | None:
        if not self._blocks_delivery(trace):
            return None
        actions = ()
        if not self.budget.tool_calls_exhausted(usage, trace):
            record = next((item for item in reversed(trace.responded_steps)
                           if item.step_no == trace.current_step_no), None)
            if record is not None:
                actions = invocations.model_request(trace.turn_id, record).action_definitions
        return pending_results_feedback(actions, prompts)

    def _blocks_delivery(self, trace: InteractionTrace) -> bool:
        parent = result_owner(trace)
        if self.journal.pending_deliveries(parent, consumer=trace.turn_id):
            return True
        return trace.job_result is None and any(
            work.kind != "job" or not can_finish_with_jobs(trace) for work in self.journal.active_work(parent)
        )

    @staticmethod
    def record_wait(trace: InteractionTrace, start: int, ready: bool) -> InteractionTrace:
        recorded = tuple(item.model_copy(update={"payload": {**item.payload, "data": {
            **item.payload["data"], "wait_status": "ready" if ready else "registered",
        }}}) if isinstance(item, ActionObservation) and item.capability_id == AWAIT_RESULTS
            and item.status == "succeeded" else item for item in trace.inputs[start:])
        return trace.model_copy(update={"inputs": (*trace.inputs[:start], *recorded)})

    def wait_from(self, inputs: Sequence[InteractionInput], *, now: datetime) -> DeferredWait | None:
        for item in inputs:
            if (isinstance(item, ActionObservation) and item.capability_id == AWAIT_RESULTS
                    and item.status == "succeeded"):
                arguments = AwaitResults.model_validate(item.payload["data"])
                deadline = None
                if arguments.timeout_ms is not None:
                    timeout_ms = min(arguments.timeout_ms, self.config.deadline_seconds * 1000)
                    deadline = now + timedelta(milliseconds=timeout_ms)
                return DeferredWait(refs=arguments.refs, progress=arguments.progress, deadline=deadline)
        return None
