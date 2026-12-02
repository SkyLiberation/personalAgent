"""Read one step's tool calls from authorized, committed evidence."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
import json
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from personal_agent.capabilities.contracts.model import ModelActionDefinition, ModelActionInvocation, ModelToolExchange
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.contracts.tool import ToolAuditSummary, ToolAuditUnavailable
from personal_agent.kernel.llm_schemas import model_tool_wire_name
from personal_agent.kernel.mcp_names import mcp_tool_name

from .errors import ConversationOperationConflict, ConversationOperationNotFound
from .model_actions import DecodedToolBatch, decode_model_action_invocations
from .model_history import decision_input_indices, input_identity
from .models import (
    OFFLOADED_OUTPUT_REFETCH,
    ActionObservation,
    DecisionFeedback,
    InteractionTrace,
    ModelDecisionRecord,
    StoredModelRequest,
    ToolCallInterval,
    ToolCallProposal,
)
from .workspace_changes import WORKSPACE_CHANGES, WORKSPACE_CHANGE_HANDLER, ReceiptStatus, WorkspaceChangeOperation


ModelRequestReader = Callable[[str, ModelDecisionRecord], StoredModelRequest]


class StepToolAuditReader(Protocol):
    def __call__(
        self, *, principal_id: str, session_id: str, turn_id: str, invocation_id: str, call_ids: tuple[str, ...],
    ) -> tuple[ToolAuditSummary, ...]: ...


RequestEvidence = Literal["available", "missing", "corrupt", "unavailable"]
CallClassification = Literal["tool", "control", "undeclared", "unknown"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StepToolGateway(_View):
    status: Literal[
        "unauthorized", "unavailable", "not_found", "local_handled", "recorded", "binding_unverified", "ambiguous",
    ]
    attempts: int | None = None
    audit_ids: tuple[int, ...] = ()
    expected_names: tuple[str, ...] = ()


class StepToolConversation(_View):
    status: Literal["observed", "rejected_before_dispatch", "feedback", "not_seen"]
    observation_status: Literal["succeeded", "failed", "running", "cancelled", "unknown"] | None = None
    result_failed: bool | None = None
    reason_code: str | None = None
    result_validation_failed: bool = False
    local_processing: bool = False
    workspace_receipt_status: ReceiptStatus | None = None


class StepToolNextRequest(_View):
    status: Literal["included", "not_included", "no_next_step", "insufficient_evidence"]
    step_no: int | None = None
    request_evidence: RequestEvidence | None = None
    reason: Literal["ambiguous_assistant"] | None = None
    result_chars: int | None = Field(default=None, ge=0)


class StepToolCall(_View):
    model_tool_name: str | None
    call_id: str
    classification: CallClassification
    gateway: StepToolGateway
    conversation: StepToolConversation
    next_request: StepToolNextRequest
    interval: ToolCallInterval | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> "StepToolCall":
        if self.interval is not None and self.interval.call_id != self.call_id:
            raise ValueError("tool interval belongs to a different call")
        return self


class StepToolView(_View):
    turn_id: TurnId
    step_no: int
    invocation_id: str
    trace_revision: int
    step_status: Literal["pending", "decoded", "invalid", "failed"]
    call_list_status: Literal["available", "missing"]
    declaration_evidence: RequestEvidence | None = None
    calls: tuple[StepToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class _NativeCall:
    call_id: str
    name: str | None
    classification: CallClassification
    definition: ModelActionDefinition | None
    arguments: Any


_PROTOCOL_REJECTIONS = frozenset({
    "provider_action_type_unsupported",
    "provider_action_call_id_missing",
    "provider_action_call_id_invalid",
    "provider_action_call_id_duplicate",
    "provider_action_unknown",
    "provider_action_arguments_invalid_json",
    "provider_action_arguments_not_object",
    "provider_action_working_plan_payload_invalid",
    "provider_action_tool_payload_invalid",
    "provider_action_agent_payload_invalid",
    "provider_action_answer_result_payload_invalid",
    "provider_action_clarification_payload_invalid",
    "provider_action_restriction_payload_invalid",
    "provider_action_multiple_working_plans",
    "provider_action_exclusive",
    "provider_action_definition_invalid",
})
_PRE_DISPATCH_REJECTIONS = _PROTOCOL_REJECTIONS | {
    "goal_round_inactive", "goal_round_superseded", "execution_restricted",
    "application_operation_rejected", "artifact_reference_invalid", "budget_exhausted",
    "capability_missing", "duplicate_action_id", "duplicate_action_request", "invalid_arguments",
    "duplicate_await_results", "mcp_load_selection_unavailable", "prior_dispatch_unsettled", OFFLOADED_OUTPUT_REFETCH,
}
_PLAN_REJECTIONS = frozenset({
    "working_plan_required_for_wait", "working_plan_review_too_late", "working_plan_review_required",
    "continue_turn_no_progress",
})


def _read_request(
    load: ModelRequestReader, turn_id: str, record: ModelDecisionRecord,
) -> tuple[StoredModelRequest | None, RequestEvidence]:
    try:
        return load(turn_id, record), "available"
    except (FileNotFoundError, KeyError):
        return None, "missing"
    except (ConversationOperationConflict, ValidationError, UnicodeError):
        return None, "corrupt"
    except OSError:
        return None, "unavailable"


def _native_calls(record: ModelDecisionRecord, request: StoredModelRequest | None) -> tuple[_NativeCall, ...]:
    if record.assistant is None:
        return ()
    definitions = {item.name: item for item in request.action_definitions} if request is not None else {}
    result = []
    for raw in record.assistant.payload.get("tool_calls") or ():
        function = raw.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if not (isinstance(name, str) and 0 < len(name) <= 64 and name.isascii() and model_tool_wire_name(name) == name):
            name = None
        definition = definitions.get(name) if name is not None else None
        if definition is not None and definition.kind != "tool":
            continue
        classification: CallClassification = "unknown"
        if definition is not None:
            classification = "control" if definition.control is not None else "tool"
        elif request is not None and name is not None:
            classification = "undeclared"
        arguments = (function.get("arguments", "{}")
                     if isinstance(function, dict) and (raw.get("type") or "function") == "function" else None)
        result.append(_NativeCall(raw["id"], name, classification, definition, arguments))
    return tuple(result)


def _conversation_evidence(
    call_id: str, inputs: tuple[ActionObservation | DecisionFeedback, ...], batch_rejection: DecisionFeedback | None,
) -> StepToolConversation:
    for item in reversed(inputs):
        if item.action_id != call_id:
            continue
        if isinstance(item, ActionObservation):
            return StepToolConversation(
                status="observed", observation_status=item.status,
                result_failed=not item.payload["ok"] if isinstance(item.payload.get("ok"), bool) else None,
                result_validation_failed=item.payload.get("error_kind") == "invalid_result",
                local_processing=item.mcp_load_receipt is not None,
            )
        status = ("rejected_before_dispatch"
                  if item.reason_code in _PRE_DISPATCH_REJECTIONS or item is batch_rejection else "feedback")
        return StepToolConversation(status=status, reason_code=item.reason_code)
    if batch_rejection is not None:
        return StepToolConversation(status="rejected_before_dispatch", reason_code=batch_rejection.reason_code)
    return StepToolConversation(status="not_seen")


def _sealed_tool(call: _NativeCall) -> ToolCallProposal | None:
    if call.definition is None or call.definition.control is not None or call.name is None:
        return None
    try:
        raw = call.arguments
        arguments = json.loads(raw) if isinstance(raw, str) else raw
        invocation = ModelActionInvocation(call_id=call.call_id, name=call.name, arguments=arguments)
        proposal = decode_model_action_invocations((invocation,), (call.definition,))
    except ValueError:
        return None
    if isinstance(proposal, DecodedToolBatch) and len(proposal.actions) == 1:
        return proposal.actions[0]
    return None


def _batch_rejection(
    record: ModelDecisionRecord, inputs: tuple[ActionObservation | DecisionFeedback, ...], calls: tuple[_NativeCall, ...],
) -> DecisionFeedback | None:
    feedback = next((item for item in inputs if isinstance(item, DecisionFeedback)
                     and input_identity(item) == record.blocked_by), None)
    if feedback is None or record.assistant is None:
        return None
    if feedback.reason_code in _PROTOCOL_REJECTIONS and feedback.action_id not in record.assistant.call_ids:
        return feedback
    # A call-specific rejection in a send-for-review step never settles its siblings.
    if any(item.plan_waiting for item in record.dispositions):
        return None
    if feedback.reason_code in _PLAN_REJECTIONS:
        return feedback
    if feedback.reason_code == "application_operation_rejected":
        source = next((call for call in calls if call.call_id == feedback.action_id), None)
        action = _sealed_tool(source) if source is not None else None
        if action is not None and action.tool_name == WORKSPACE_CHANGES and action.handler_key == WORKSPACE_CHANGE_HANDLER:
            return feedback
    return None


def _gateway_evidence(
    call: _NativeCall, conversation: StepToolConversation, events: tuple[ToolAuditSummary, ...] | None, *,
    authorized: bool, workspace_change: WorkspaceChangeOperation | None,
) -> StepToolGateway:
    if not authorized:
        return StepToolGateway(status="unauthorized")
    before_dispatch = (conversation.status == "rejected_before_dispatch"
                       or conversation.workspace_receipt_status == "rejected")
    if events is None:
        return StepToolGateway(status="unavailable", attempts=0 if before_dispatch or conversation.local_processing else None)
    if not events:
        status = "local_handled" if conversation.local_processing else "not_found"
        return StepToolGateway(status=status, attempts=0 if before_dispatch or conversation.local_processing else None)
    matched = _matching_audit_events(_sealed_tool(call), events, workspace_change)
    audit_ids = tuple(event.audit_id for event in matched)
    if len(matched) != len(events):
        return StepToolGateway(status="binding_unverified", audit_ids=audit_ids)
    attempts = _audited_attempts(matched, workspace_change)
    if attempts is None or conversation.local_processing or (before_dispatch and attempts != 0):
        return StepToolGateway(status="ambiguous", audit_ids=audit_ids)
    return StepToolGateway(status="recorded", attempts=attempts, audit_ids=audit_ids)


def _audited_attempts(
    events: tuple[ToolAuditSummary, ...], workspace_change: WorkspaceChangeOperation | None,
) -> int | None:
    if any(event.observed_attempt_count is None for event in events):
        # An unfinished gateway call can precede the first worker's durable entry.
        return None
    if workspace_change is None or len(workspace_change.physical_bindings) == 1:
        return events[0].attempts if len(events) == 1 else None
    receipt = workspace_change.receipt
    if (receipt is None or receipt.status != "applied"
            or receipt.outcomes != ("applied",) * len(workspace_change.physical_bindings)):
        return None
    expected = set(workspace_change.physical_bindings)
    observed = {event.binding.stable_contract() for event in events}
    if len(expected) == len(events) == len(workspace_change.physical_bindings) and expected == observed:
        return sum(event.attempts for event in events)
    return None


def _matching_audit_events(
    action: ToolCallProposal | None, events: tuple[ToolAuditSummary, ...],
    workspace_change: WorkspaceChangeOperation | None,
) -> tuple[ToolAuditSummary, ...]:
    if action is None:
        return ()
    if action.tool_name != WORKSPACE_CHANGES:
        return tuple(event for event in events if event.tool_name == action.tool_name
                     and event.binding.accepts_recorded(action.binding))
    if workspace_change is None:
        return ()
    # A workspace approval has a virtual model declaration. Its committed
    # command records the exact stable contracts for the authorized subcalls.
    physical_tools = {
        mcp_tool_name(binding.server_id, binding.remote_name): binding
        for binding in workspace_change.physical_bindings
        if binding.server_id is not None and binding.remote_name is not None
    }
    return tuple(event for event in events if event.tool_name in physical_tools
                 and event.binding.has_same_contract(physical_tools[event.tool_name]))


def _read_audit(
    load: StepToolAuditReader | None, trace: InteractionTrace, record: ModelDecisionRecord, calls: tuple[_NativeCall, ...],
) -> dict[str, tuple[ToolAuditSummary, ...]] | None:
    if load is None:
        return None
    call_ids = tuple(call.call_id for call in calls if "\x00" not in call.call_id)
    try:
        rows = load(principal_id=trace.principal.principal_id, session_id=trace.session_id, turn_id=trace.turn_id,
                    invocation_id=record.invocation_id, call_ids=call_ids)
    except ToolAuditUnavailable:
        return None
    selected = frozenset(call_ids)
    grouped: dict[str, list[ToolAuditSummary]] = defaultdict(list)
    for row in sorted(rows, key=lambda item: item.audit_id):
        if row.invocation_id == record.invocation_id and row.tool_call_id in selected:
            grouped[row.tool_call_id].append(row)
    return {call_id: tuple(events) for call_id, events in grouped.items()}


def _next_request(
    load: ModelRequestReader, trace: InteractionTrace, record: ModelDecisionRecord, following: ModelDecisionRecord | None,
) -> tuple[StepToolNextRequest, dict[str, int]]:
    if following is None:
        return StepToolNextRequest(status="no_next_step"), {}
    request, evidence = _read_request(load, trace.turn_id, following)
    if request is None:
        return StepToolNextRequest(status="insufficient_evidence", step_no=following.step_no, request_evidence=evidence), {}
    current_user = trace.messages[-1].model_dump(mode="json") if trace.messages else None
    user_positions = tuple(index for index, message in enumerate(request.messages) if message == current_user)
    # Predecessor exchanges are positioned before their answer, at or before
    # the current user message even when the answer's redundant rendering is omitted.
    matches = tuple(
        exchange for exchange in request.model_history
        if isinstance(exchange, ModelToolExchange) and exchange.assistant == record.assistant
        and (exchange.before_message_index is None or not user_positions or exchange.before_message_index > user_positions[0])
    )
    if not matches:
        return StepToolNextRequest(
            status="not_included", step_no=following.step_no, request_evidence=evidence,
        ), {}
    # Another byte-equivalent assistant can survive selection even if the
    # queried step was omitted. Neither exchange carries an invocation ID.
    earlier = tuple(other for other in trace.model_decisions
                    if other.step_no is not None and other.step_no < record.step_no)
    repeated = any(other.assistant == record.assistant for other in earlier) or any(
        exchange.assistant == record.assistant
        for source in (*earlier, record) for exchange in source.protocol_exchanges
    )
    position = matches[0].before_message_index
    uncertain_turn = position is not None and (not user_positions or position <= user_positions[-1])
    if len(matches) > 1 or repeated or uncertain_turn:
        return StepToolNextRequest(status="insufficient_evidence", step_no=following.step_no,
                                   request_evidence=evidence, reason="ambiguous_assistant"), {}
    # The upstream JavaScript text length counts UTF-16 code units.
    return StepToolNextRequest(status="not_included", step_no=following.step_no, request_evidence=evidence), {
        result.call_id: len(result.content.encode("utf-16-le", errors="surrogatepass")) // 2
        for result in matches[0].results
    }


def _paired_next_result(evidence: StepToolNextRequest, sizes: dict[str, int], call_id: str) -> StepToolNextRequest:
    # The sealed ModelToolExchange contract requires one result for each assistant call.
    if call_id in sizes:
        return evidence.model_copy(update={"status": "included", "result_chars": sizes[call_id]})
    if evidence.status == "not_included" and evidence.request_evidence == "available":
        return evidence.model_copy(update={"result_chars": 0})
    return evidence


def build_step_tool_view(
    trace: InteractionTrace, step_no: int, *, load_model_request: ModelRequestReader,
    load_audit: StepToolAuditReader | None = None,
) -> StepToolView:
    """Project a previously authorized Trace without reissuing a model or tool call."""
    steps = {record.step_no: record for record in trace.model_decisions if record.step_no is not None}
    record = steps.get(step_no)
    if record is None:
        raise ConversationOperationNotFound("conversation step not found")
    view = StepToolView(
        turn_id=trace.turn_id, step_no=step_no, invocation_id=record.invocation_id, trace_revision=trace.revision,
        step_status=record.status, call_list_status="available" if record.assistant is not None else "missing",
    )
    if record.assistant is None:
        return view

    request, declaration_evidence = _read_request(load_model_request, trace.turn_id, record)
    calls = _native_calls(record, request)
    if not calls:
        return view.model_copy(update={"declaration_evidence": declaration_evidence})

    selected = (trace.inputs[index] for index in decision_input_indices(trace, record))
    inputs = tuple(item for item in selected if isinstance(item, DecisionFeedback)
                   or (isinstance(item, ActionObservation) and item.kind == "tool_result"))
    batch_rejection = _batch_rejection(record, inputs, calls)
    dispositions = {item.call_id: item for item in record.dispositions}
    following = next((candidate for number, candidate in steps.items() if number > step_no), None)
    next_request, result_sizes = _next_request(load_model_request, trace, record, following)
    intervals = {interval.call_id: interval for interval in record.tool_intervals}
    audited = _read_audit(load_audit, trace, record, calls)
    workspace_changes = {operation.command.scope.task_id: operation for operation in trace.workspace_changes
                         if operation.origin.invocation_id == record.invocation_id
                         and operation.command.decision_turn == step_no
                         and operation.command.scope.turn_id == trace.turn_id
                         and operation.command.scope.session_id == trace.session_id
                         and operation.command.scope.principal == trace.principal}
    rows = []
    for call in calls:
        conversation = _conversation_evidence(call.call_id, inputs, batch_rejection)
        interval = intervals.get(call.call_id)
        if call.classification == "control":
            disposition = dispositions.get(call.call_id)
            if disposition is not None:
                conversation = StepToolConversation(status="observed", observation_status="succeeded",
                                                    result_failed=False, local_processing=True)
            else:
                conversation = conversation.model_copy(update={"local_processing": True})
        if interval is not None and interval.local_handler:
            conversation = conversation.model_copy(update={"local_processing": True})
        workspace_change = workspace_changes.get(call.call_id)
        if workspace_change is not None and workspace_change.receipt is not None:
            conversation = conversation.model_copy(update={"workspace_receipt_status": workspace_change.receipt.status})
        gateway = _gateway_evidence(call, conversation, audited.get(call.call_id, ()) if audited is not None else None,
                                    authorized=load_audit is not None, workspace_change=workspace_change)
        if load_audit is not None and gateway.attempts is None and (action := _sealed_tool(call)) is not None:
            names = ((action.tool_name,) if workspace_change is None else tuple(
                mcp_tool_name(binding.server_id, binding.remote_name) for binding in workspace_change.physical_bindings
                if binding.server_id is not None and binding.remote_name is not None
            ))
            gateway = gateway.model_copy(update={"expected_names": names})
        rows.append(StepToolCall(
            model_tool_name=call.name, call_id=call.call_id, classification=call.classification,
            gateway=gateway, conversation=conversation, interval=interval,
            next_request=_paired_next_result(next_request, result_sizes, call.call_id),
        ))
    return view.model_copy(update={"declaration_evidence": declaration_evidence, "calls": tuple(rows)})
