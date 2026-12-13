"""Resume a sealed batch and settle business and control segments in order."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog

from .budget import ConversationBudget
from .deferred_controls import deferred_batch_rejections
from .deferred_runtime import DeferredConversation
from .final_delivery import FinalDelivery
from .interaction_views import ApprovalRequest
from .journal import InMemoryInteractionJournal
from .model_actions import DecodedToolBatch
from .model_calls import ModelCalls
from .models import (
    ActionObservation,
    ConversationTurnView,
    DecisionFeedback,
    InteractionTrace,
    MCPWriteDispatch,
    ModelDecisionRecord,
    ToolCallInterval,
    ToolCallProposal,
)
from .step_settlement import StepSettlement, TurnProgress
from .task_context import TaskContext
from .todo_tools import active_todo_item
from .tool_execution import ToolExecution
from .tool_scheduler import ActionResult


@dataclass(frozen=True, slots=True)
class _Batch:
    decision: DecodedToolBatch
    origin: ModelToolOrigin
    record: ModelDecisionRecord
    ordered_review: bool
    pending_intervals: dict[str, ToolCallInterval]
    sent: dict[str, MCPWriteDispatch]
    interrupted: dict[str, ToolCallInterval]
    settled_ids: set[str]
    committed_call_ids: frozenset[str]
    batch_rejections: dict[str, DecisionFeedback]


@dataclass(frozen=True, slots=True)
class ToolBatch:
    journal: InMemoryInteractionJournal
    settlement: StepSettlement
    delivery: FinalDelivery
    execution: ToolExecution
    task: TaskContext
    calls: ModelCalls
    budget: ConversationBudget
    prompts: PromptCatalog
    deferred: DeferredConversation | None

    def recover(self, work: TurnProgress, trace: InteractionTrace) -> None:
        self.execution.recover_accepted_requests(work, trace)

    def run(
        self, work: TurnProgress, trace: InteractionTrace, decision: DecodedToolBatch,
        origin: ModelToolOrigin,
    ) -> ConversationTurnView | None:
        run_ref, inputs, todo = trace.turn_id, work.inputs, work.todo
        control = decision.control
        ordered_review = control is not None and control.review_in_order
        record = next(item for item in trace.responded_steps if item.invocation_id == origin.invocation_id)
        settled_ids = {item.call_id for item in record.dispositions}
        settled_ids.update(item.action_id for item in inputs[record.input_start:]
                           if isinstance(item, (ActionObservation, DecisionFeedback)))
        pending_intervals = {interval.call_id: interval for interval in record.tool_intervals
                             if interval.settled_at is None and interval.call_id not in settled_ids}
        sent = {item.action_id: item for item in trace.mcp_write_dispatches if item.origin == origin}
        interrupted = {call_id: interval for call_id, interval in pending_intervals.items()
                       if interval.dispatch_protection == "may_have_dispatched" or call_id in sent}
        pending_rejections = {
            item.action_id: item.before_dispatch() for item in decision.calls
            if isinstance(item, DecisionFeedback) and item.action_id not in settled_ids
        }
        if pending_rejections:
            inputs.extend(pending_rejections.values())
            self.settlement.commit(work, consume_step=False,
                         tool_intervals=ToolCallInterval.settle_batch(
                             pending_rejections, datetime.now(UTC), pending=pending_intervals))
        committed_call_ids = self.execution.committed_call_ids(trace)
        batch_rejections = deferred_batch_rejections(decision.actions, self.prompts)
        batch = _Batch(decision, origin, record, ordered_review, pending_intervals, sent, interrupted,
                       settled_ids, committed_call_ids, batch_rejections)
        remaining = decision.actions
        preceding = ()
        if control is not None:
            if ordered_review:
                control_index = decision.calls.index(control)
                preceding = tuple(item for item in decision.calls[:control_index] if isinstance(item, ToolCallProposal))
                remaining = remaining[len(preceding):]
                if preceding:
                    result = self._segment(work, trace, batch, preceding, complete=False)
                    if result is not None:
                        return result

            if control.call_id not in settled_ids:
                latest = self.journal.get(run_ref)
                effect = self.execution.settle_control_tool(
                    control, latest, todo, record.prepared_composition.todo_ref if record.prepared_composition else None,
                    step_no=record.step_no, committed_call_ids=committed_call_ids, has_business_calls=bool(decision.actions),
                )
                if effect.feedback is not None:
                    inputs.append(effect.feedback.before_dispatch(batch=None if ordered_review else (
                        control.call_id, *(item.action_id for item in remaining))))
                if effect.todo is not None:
                    work.todo = todo = effect.todo
                if effect.question is not None or (effect.feedback is not None and not ordered_review):
                    self.settlement.commit(work, plan_mode=effect.plan_mode, question=effect.question,
                        call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                        tool_intervals=ToolCallInterval.settle_batch(
                            (action.action_id for action in remaining), datetime.now(UTC), pending=pending_intervals),
                    )
                    if effect.question is not None:
                        return self.delivery.recorded_turn_view(self.journal.get(run_ref), todo)
                    return None
                self.settlement.commit(work, plan_mode=effect.plan_mode, consume_step=False,
                    call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                )
        outcome = self._segment(work, trace, batch, remaining, complete=True, preceding=preceding)
        if outcome is None:
            work.inputs = list(self.journal.get(run_ref).inputs)
        return outcome

    def _persist_result(self, work: TurnProgress, result: ActionResult, interval: ToolCallInterval) -> None:
        response = result.interaction_input
        work.inputs.append(response)
        if isinstance(response, ActionObservation):
            work.execution_order.append(result.action_id)
        started_agent = (isinstance(response, ActionObservation) and response.status == "succeeded"
                         and isinstance(data := response.payload.get("data"), dict) and "activation_ref" in data)
        usage = work.usage
        work.usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1,
                                         "agent_calls": usage.agent_calls + int(started_agent)})
        self.settlement.commit(work, consume_step=False, tool_intervals=(interval,))

    def _segment(
        self, work: TurnProgress, trace: InteractionTrace, batch: _Batch,
        actions: tuple[ToolCallProposal, ...], *, complete: bool, preceding: tuple[ToolCallProposal, ...] = (),
    ) -> ConversationTurnView | None:
        run_ref = trace.turn_id
        inputs, todo = work.inputs, work.todo
        latest = self.journal.get(run_ref)
        intervals = []
        runnable = []
        for action in actions:
            if action.action_id in batch.settled_ids:
                continue
            if (marker := batch.interrupted.get(action.action_id)) is not None:
                inputs.append(ActionObservation(
                    kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                    status="unknown", evidence_eligible=False,
                    execution_request_digest=batch.sent[action.action_id].request_digest if action.action_id in batch.sent else None,
                    payload={"ok": False, "error_kind": "unknown",
                             "error": self.prompts.get("conversation.dispatch.unsettled").template,
                             "dispatch_settled": False},
                ))
                work.execution_order.append(action.action_id)
                intervals.append(marker.settle(datetime.now(UTC)))
                work.usage = work.usage.model_copy(update={"tool_calls": work.usage.tool_calls + 1})
            else:
                runnable.append(action)
        if (batch.interrupted or any(isinstance(item, ActionObservation)
                and item.payload.get("dispatch_settled") is False
                for item in inputs[batch.record.input_start:])):
            rejected_at = datetime.now(UTC)
            for action in runnable:
                inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                    reason_code="prior_dispatch_unsettled",
                    message=self.prompts.get("conversation.dispatch.unsettled").template).before_dispatch())
            intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), rejected_at,
                                                         pending=batch.pending_intervals))
            runnable.clear()

        if runnable and latest.bash_authorization_digest is not None:
            self.calls.admit_research_model_call(run_ref, work.usage)
            latest = self.journal.get(run_ref)
        if runnable and self.budget.action_dispatch_exhausted(latest):
            budget_message = self.prompts.get("conversation.service.execution_budget_limitation").template
            if not batch.ordered_review:
                return self.delivery.budget_exhausted(work, actions=tuple(runnable), rejected_intervals=(*intervals, *ToolCallInterval.settle_batch(
                        (x.action_id for x in runnable), datetime.now(UTC), pending=batch.pending_intervals)),
                )
            for action in runnable:
                inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                    reason_code="budget_exhausted", message=budget_message, disposition="fail_closed").before_dispatch())
            intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), datetime.now(UTC),
                                                         pending=batch.pending_intervals))
            runnable.clear()

        if not self.budget.tool_calls_exhausted(work.usage, trace):
            for approval in self.execution.approvals(
                latest, tuple(runnable), batch.origin, len(batch.decision.calls),
                batch.committed_call_ids, active_todo_item(todo)):
                if isinstance(approval, ApprovalRequest):
                    return self.delivery.interaction_view(latest, approval, todo)
                denied = (approval.action,) if batch.ordered_review else tuple(runnable)
                inputs.append(approval.feedback.before_dispatch(
                    batch=None if batch.ordered_review else tuple(item.action_id for item in denied)))
                intervals.extend(ToolCallInterval.settle_batch((item.action_id for item in denied),
                    approval.started_at, pending=batch.pending_intervals))
                runnable = [item for item in runnable if item not in denied]
                if not batch.ordered_review:
                    break

        observed_ids = {item.action_id for item in inputs[batch.record.input_start:]
                        if isinstance(item, ActionObservation)}
        rejected, pending_approval = self.execution.execute_actions(
            tuple(runnable), trace=trace, origin=batch.origin, usage=work.usage,
            committed_action_ids=batch.committed_call_ids,
            committed_inputs=self.task.task_inputs(self.task.task_turns(run_ref), inputs),
            todo_item=active_todo_item(todo), track_dispatch=batch.ordered_review,
            batch_rejections=batch.batch_rejections, pending_intervals=batch.pending_intervals, persist_result=partial(self._persist_result, work),
            earlier_requests=tuple(action for action in (*preceding, *actions) if action.action_id in observed_ids),
        )
        inputs.extend(item.interaction_input for item in rejected)
        wait = (self.deferred.wait_from(inputs[batch.record.input_start:], now=datetime.now(UTC))
                if self.deferred is not None and complete and pending_approval is None else None)
        self.settlement.commit(work, deferred_wait=wait, mcp_approval=pending_approval,
            consume_step=complete and pending_approval is None,
            tool_intervals=(*intervals, *(item.interval for item in rejected if item.interval is not None)),
        )
        if pending_approval is not None:
            return self.delivery.interaction_view(latest, pending_approval.public_request, todo)
        if complete:
            return self.delivery.recorded_turn_view(self.journal.get(run_ref), todo)
        return None
