"""Commit step progress, usage, dispositions and terminal state together."""

from __future__ import annotations

from dataclasses import dataclass

from personal_agent.application.conversation.artifact_sources import (
    input_resource_refs,
    trace_resource_refs,
)
from personal_agent.application.conversation.deferred_results import DeferredWait
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
    parent_task,
)
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationSteeringPending,
)
from personal_agent.application.conversation.mcp_approvals import MCPApprovalOperation
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeOperation
from personal_agent.application.conversation.model_history import (
    input_identity,
    recorded_history_artifact_refs,
)
from personal_agent.application.conversation.models import (
    ArtifactSourceInput,
    CommittedUsage,
    DecisionFeedback,
    FinalMessage,
    InteractionInput,
    InteractionTrace,
    ModelCallDisposition,
    ModelDecisionRecord,
    SubmittedFinal,
    ToolCallInterval,
    TurnContextComposition,
)
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.capabilities.contracts.model import StructuredModelResponse
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.session_data.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.plugins.core.tools.control_tools import ControlToolResult

SERVICE_ARTIFACT_UNAVAILABLE_TEXT = 'The committed original is currently unavailable: {resource}. It was not re-executed or replaced.'

SERVICE_ARTIFACT_UNAVAILABLE_REPAIR = (
    'Continue using the originals that remain available, or state the missing material honestly. '
    'The original may be read again after it is restored; do not guess its contents.'
)


@dataclass(slots=True)
class TurnProgress:
    """Transient working set of the sole writer. Identity and dispatch groups stay in the journal."""

    turn_id: str
    inputs: list[InteractionInput]
    usage: CommittedUsage
    execution_order: list[str]
    composition: list[TurnContextComposition]

    @classmethod
    def resume(cls, trace: InteractionTrace) -> TurnProgress:
        return cls(trace.turn_id, list(trace.inputs), trace.usage, list(trace.execution_order),
                   list(trace.context_composition))


@dataclass(frozen=True, slots=True)
class StepSettlement:
    journal: SessionData
    deliveries: DeferredConversationJournal
    model_invocations: ConversationModelInvocations
    artifact_port: InteractionArtifactPort | None

    def append_artifact_sources(self, run_ref: str, inputs: list[InteractionInput]) -> None:
        artifacts = self.artifact_port
        if artifacts is None:
            return
        trace = self.journal.get(run_ref)
        existing = set(input_resource_refs(inputs))
        refs = list(trace_resource_refs(trace))
        control_refs = set(recorded_history_artifact_refs((trace,)))

        def read_text(ref: ResourceRef) -> str:
            return artifacts.read_snapshot(ref, principal=trace.principal, owner=trace.principal).content

        for request in trace.accepted_tool_requests:
            refs.extend(request.child_resources(read_text))
        for ref in dict.fromkeys(refs):
            if ref in control_refs:
                continue
            if ref not in existing:
                try:
                    resource = artifacts.resource_item(ref, principal=trace.principal, owner=trace.principal)
                except FileNotFoundError:
                    action_id = f"artifact-unavailable:{ref.resource_id}:{ref.revision}"
                    if not any(isinstance(item, DecisionFeedback) and item.action_id == action_id for item in inputs):
                        inputs.append(DecisionFeedback(action_id=action_id, reason_code="artifact_unavailable",
                            message=SERVICE_ARTIFACT_UNAVAILABLE_TEXT.format(resource=ref.model_dump_json()),
                            required_repair=SERVICE_ARTIFACT_UNAVAILABLE_REPAIR))
                    continue
                inputs.append(ArtifactSourceInput(resource=resource))
                existing.add(ref)

    def commit(
        self, work: TurnProgress, *,
        final_message: FinalMessage | None = None,
        control: ControlToolResult | None = None,
        approval: MCPApprovalOperation | WorkspaceChangeOperation | None = None,
        model_response: StructuredModelResponse | None = None,
        tool_intervals: tuple[ToolCallInterval, ...] = (),
        deferred_wait: DeferredWait | None = None,
        consume_step: bool = True,
    ) -> None:
        run_ref, inputs, usage = work.turn_id, work.inputs, work.usage
        prior = self.journal.get(run_ref)
        if prior is None:
            raise ConversationOperationNotFound("interaction run not found")
        updates = {"total_tokens": max(prior.usage.total_tokens, usage.total_tokens)}
        for name in ("model_calls", "input_tokens", "output_tokens"):
            old, new = getattr(prior.usage, name), getattr(usage, name)
            updates[name] = None if old is None or new is None else max(old, new)
        updates["provider_usage_complete"] = prior.usage.provider_usage_complete and usage.provider_usage_complete
        usage = usage.model_copy(update=updates)
        self.append_artifact_sources(run_ref, inputs)
        step_no = prior.current_step_no
        call_dispositions = (control.disposition,) if control is not None and control.disposition is not None else ()
        if model_response is None:
            main = next((record for record in reversed(prior.model_decisions)
                         if record.step_no == step_no and record.assistant is not None), None)
            if (main is not None and len(main.assistant.call_ids) == 1
                    and any(action.kind == "answer_result" for action in self.model_invocations.model_request(run_ref, main).action_definitions
                            if action.name == main.assistant.payload["tool_calls"][0].get("function", {}).get("name"))
                    and (any(isinstance(item, SubmittedFinal) for item in inputs[main.input_start:])
                         or final_message is not None)
                    and not any(isinstance(item, DecisionFeedback) for item in inputs[main.input_start:])
                    and not main.dispositions):
                call_dispositions = (*call_dispositions, ModelCallDisposition(
                    call_id=main.assistant.call_ids[0], operation="answer_result", status="accepted"))
        # Bind feedback to the model step that produced the rejected action.
        for index in range(len(prior.inputs), len(inputs)):
            item = inputs[index]
            if isinstance(item, DecisionFeedback):
                inputs[index] = item.model_copy(
                    update={"decision_turn": step_no or None}
                )
        decisions = _update_decisions(
            prior, inputs=inputs, step_no=step_no, dispositions=call_dispositions, tool_intervals=tool_intervals)
        projected = control.project(prior) if control is not None else prior
        next_trace = InteractionTrace.model_validate({
            **dict(projected),
            "revision": prior.revision + 1,
            "inputs": tuple(inputs),
            "usage": usage,
            "execution_order": tuple(work.execution_order),
            "context_composition": tuple(work.composition),
            "model_decisions": tuple(record.consume()
                if consume_step and record.status != "pending" and record.step_no is not None and record.step_no <= step_no and (
                    final_message is not None or record.blocked_by is not None
                    or len(inputs) > record.input_start
                    or (record.assistant is not None and bool(record.assistant.call_ids)
                        and len(record.assistant.call_ids) == len(record.dispositions)))
                else record for record in decisions),
            "final_message": final_message,
            "preparing_model_step": None if final_message is not None else prior.preparing_model_step,
            "timing": prior.timing.finish() if final_message is not None and prior.timing else prior.timing,
        })
        if approval is not None:
            next_trace = approval.project(next_trace)
        try:
            if deferred_wait is not None:
                wait_start = next(record.input_start for record in next_trace.model_decisions if record.step_no == step_no)

                def commit_wait(_current: InteractionTrace, ready: bool) -> InteractionTrace:
                    return DeferredConversation.record_wait(next_trace, wait_start, ready)

                self.deliveries.register_wait(prior.turn_scope,
                    parent_task(prior), deferred_wait, commit_wait)
            else:
                self.journal.put(next_trace)
        except ConversationSteeringPending:
            self.journal.put(next_trace.model_copy(update={
                "final_message": None,
                "timing": prior.timing,
            }))
            raise


def _update_decisions(
    trace: InteractionTrace, *, inputs: list[InteractionInput], step_no: int,
    dispositions: tuple[ModelCallDisposition, ...] = (),
    tool_intervals: tuple[ToolCallInterval, ...] = (),
) -> tuple[ModelDecisionRecord, ...]:
    records = list(trace.model_decisions)
    index = next((i for i in range(len(records) - 1, -1, -1)
                  if records[i].step_no == step_no), None)
    if index is None:
        if dispositions or tool_intervals:
            raise ConversationOperationConflict("控制处置缺少同轮原生模型响应")
        return tuple(records)
    record = records[index]
    current = {item.call_id: item for item in record.dispositions}
    for item in dispositions:
        if record.assistant is None or item.call_id not in record.assistant.call_ids:
            raise ConversationOperationConflict("控制处置未绑定原调用")
        if item.call_id in current and current[item.call_id] != item:
            raise ConversationOperationConflict("已提交控制处置不能改写")
        current[item.call_id] = item
    blocked_by = record.blocked_by
    if blocked_by is None:
        feedback = next((item for item in inputs if isinstance(item, DecisionFeedback)
                         and item.decision_turn == step_no), None)
        blocked_by = input_identity(feedback) if feedback is not None else None
    records[index] = record.with_tool_intervals(tool_intervals).model_copy(update={
        "dispositions": tuple(current.values()), "blocked_by": blocked_by,
    })
    return tuple(records)
