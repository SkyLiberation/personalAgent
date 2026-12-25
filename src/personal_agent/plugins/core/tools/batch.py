"""Resume a sealed batch and settle business and control segments in order."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Protocol

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.conversation.deferred_results import DeferredWait
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.model_actions import DecodedToolBatch
from personal_agent.application.conversation.models import (
    ActionObservation,
    ConversationTurnView,
    DecisionFeedback,
    FinalMessage,
    ModelCallDisposition,
    InteractionInput,
    InteractionTrace,
    ModelDecisionRecord,
    ToolCallInterval,
    ToolCallProposal,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.task_context import task_inputs, task_turns
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.plugins.core.agent_loop.step_settlement import (
    StepSettlement,
    TurnProgress,
)
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData

from .control_tools import ControlToolCall, ControlToolResult
from .execution import ToolExecution
from .scheduler import DISPATCH_UNSETTLED_TEXT, ActionResult



@dataclass(frozen=True, slots=True)
class _Batch:
    decision: DecodedToolBatch
    origin: ModelToolOrigin
    record: ModelDecisionRecord
    ordered_review: bool
    pending_intervals: dict[str, ToolCallInterval]
    sent: dict[str, ContentDigest]
    interrupted: dict[str, ToolCallInterval]
    settled_ids: set[str]
    committed_call_ids: frozenset[str]
    batch_rejections: dict[str, DecisionFeedback]


class BatchWait(Protocol):
    def wait_from(self, inputs: Sequence[InteractionInput], *, now: datetime) -> DeferredWait | None: ...


@dataclass(frozen=True, slots=True)
class ToolBatch:
    journal: ReadonlySessionData
    settlement: StepSettlement
    delivery: FinalDelivery
    execution: ToolExecution
    reconcile: Callable[[InteractionTrace], InteractionTrace]
    resources: ResourcePolicy
    deferred: BatchWait | None

    def recover(self, work: TurnProgress, trace: InteractionTrace) -> None:
        self.execution.recover_accepted_requests(work, trace)

    def run(
        self, work: TurnProgress, trace: InteractionTrace, decision: DecodedToolBatch,
        origin: ModelToolOrigin,
    ) -> ConversationTurnView | None:
        run_ref, inputs = trace.turn_id, work.inputs
        control = decision.control
        ordered_review = control is not None and control.review_in_order
        record = next(item for item in trace.responded_steps if item.invocation_id == origin.invocation_id)
        settled_ids = {item.call_id for item in record.dispositions}
        settled_ids.update(item.action_id for item in inputs[record.input_start:]
                           if isinstance(item, (ActionObservation, DecisionFeedback)))
        pending_intervals = {interval.call_id: interval for interval in record.tool_intervals
                             if interval.settled_at is None and interval.call_id not in settled_ids}
        sent = self.execution.dispatch_digests(trace, origin)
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
        batch_rejections = self.execution.tools.batch_rejections(decision.actions)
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
                    control, latest, record.prepared_composition,
                    step_no=record.step_no, committed_call_ids=committed_call_ids, has_business_calls=bool(decision.actions),
                )
                if effect.feedback is not None:
                    inputs.append(effect.feedback.before_dispatch(batch=None if ordered_review else (
                        control.call_id, *(item.action_id for item in remaining))))
                finish = effect.suspends or (effect.feedback is not None and not ordered_review)
                intervals = ToolCallInterval.settle_batch(
                    (action.action_id for action in remaining), datetime.now(UTC), pending=pending_intervals,
                ) if finish else ()
                self.settlement.commit(work, control=effect, consume_step=finish, tool_intervals=intervals)
                if finish:
                    return self.delivery.recorded_turn_view(self.journal.get(run_ref)) if effect.suspends else None
        outcome = self._segment(work, trace, batch, remaining, complete=True, preceding=preceding)
        if outcome is None:
            work.inputs = list(self.journal.get(run_ref).inputs)
        return outcome

    def _persist_result(self, work: TurnProgress, result: ActionResult, interval: ToolCallInterval) -> None:
        response = result.interaction_input
        if isinstance(response, FinalMessage):
            effect = ControlToolResult(disposition=ModelCallDisposition(
                call_id=result.action_id, operation="answer_result", status="accepted",
            ))
            self.settlement.commit(work, control=effect, consume_step=False, tool_intervals=(interval,))
            self.delivery.submit(work, self.journal.get(work.turn_id), response)
            return
        if isinstance(response, ControlToolCall):
            current = self.journal.get(work.turn_id)
            record = current.pending_main_decision
            effect = self.execution.settle_control_tool(
                response, current, record.prepared_composition, step_no=record.step_no,
                committed_call_ids=self.execution.committed_call_ids(current), has_business_calls=False,
            )
            if effect.feedback is not None:
                work.inputs.append(effect.feedback.before_dispatch())
            self.settlement.commit(work, control=effect, consume_step=False, tool_intervals=(interval,))
            return
        work.inputs.append(response)
        if isinstance(response, ActionObservation):
            work.execution_order.append(result.action_id)
        work.usage = self.resources.after_tool(work.usage, response)
        self.settlement.commit(work, consume_step=False, tool_intervals=(interval,))

    def _segment(
        self, work: TurnProgress, trace: InteractionTrace, batch: _Batch,
        actions: tuple[ToolCallProposal, ...], *, complete: bool, preceding: tuple[ToolCallProposal, ...] = (),
    ) -> ConversationTurnView | None:
        run_ref = trace.turn_id
        inputs = work.inputs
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
                    execution_request_digest=batch.sent.get(action.action_id),
                    payload={"ok": False, "error_kind": "unknown",
                             "error": DISPATCH_UNSETTLED_TEXT,
                             "dispatch_settled": False},
                ))
                work.execution_order.append(action.action_id)
                intervals.append(marker.settle(datetime.now(UTC)))
                work.usage = work.usage.after_tool()
            else:
                runnable.append(action)
        if (batch.interrupted or any(isinstance(item, ActionObservation)
                and item.payload.get("dispatch_settled") is False
                for item in inputs[batch.record.input_start:])):
            rejected_at = datetime.now(UTC)
            for action in runnable:
                inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                    reason_code="prior_dispatch_unsettled",
                    message=DISPATCH_UNSETTLED_TEXT).before_dispatch())
            intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), rejected_at,
                                                         pending=batch.pending_intervals))
            runnable.clear()

        denial = self.resources.before_dispatch(latest, work.usage, runnable, self.reconcile) if runnable else None
        if denial is not None:
            inputs.extend(denial.feedback)
            intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), datetime.now(UTC),
                                                         pending=batch.pending_intervals))
            if not batch.ordered_review:
                return self.delivery.limitation(work, denial.message, tool_intervals=tuple(intervals))
            runnable.clear()

        latest = self.journal.get(run_ref)
        observed_ids = {item.action_id for item in inputs[batch.record.input_start:]
                        if isinstance(item, ActionObservation)}
        rejected, pending_approval = self.execution.execute_actions(
            tuple(runnable), trace=trace, origin=batch.origin, usage=work.usage,
            committed_action_ids=batch.committed_call_ids,
            committed_inputs=task_inputs(task_turns(self.journal, run_ref), inputs),
            call_count=len(batch.decision.calls), track_dispatch=batch.ordered_review,
            batch_rejections=batch.batch_rejections, pending_intervals=batch.pending_intervals, persist_result=partial(self._persist_result, work),
            earlier_requests=tuple(action for action in (*preceding, *actions) if action.action_id in observed_ids),
        )
        inputs.extend(item.interaction_input for item in rejected)
        current = self.journal.get(run_ref)
        if current.final_message is not None:
            return self.delivery.recorded_turn_view(current)
        wait = (self.deferred.wait_from(inputs[batch.record.input_start:], now=datetime.now(UTC))
                if self.deferred is not None and complete and pending_approval is None else None)
        self.settlement.commit(work, deferred_wait=wait, approval=pending_approval,
            consume_step=complete and pending_approval is None,
            tool_intervals=(*intervals, *(item.interval for item in rejected if item.interval is not None)),
        )
        if pending_approval is not None:
            return self.delivery.interaction_view(latest, pending_approval.public_request)
        if complete:
            return self.delivery.recorded_turn_view(self.journal.get(run_ref))
        return None
